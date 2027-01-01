"""Lambda entry point: crawls every included feed and sends new articles to SQS.

EventBridge Scheduler invokes this on a schedule and the event is ignored.
Each run first sends the messages held by earlier runs, then crawls. Each
feed goes through crawl_feed() from the CLI unchanged; only the output
differs. A message is sent to SQS and recorded in DynamoDB, or, when the
send fails, held in the pending table for the next run. A run that leaves
anything held ends in an error, which the alarm in infra/dev/crawler.tf
mails.

Environment:
  NEWS_QUEUE_URL, NEWS_DLQ_URL  queues from infra/dev/sqs.tf
  SEEN_TABLE_NAME               DynamoDB table of articles already sent or held
  PENDING_TABLE_NAME            DynamoDB table of messages waiting to be sent
  MAX_PER_FEED                  newest entries to look at per feed (default 3)
  MAX_FAIL_ATTEMPTS             give up on an article after this many failed runs (default 3; 0 disables)
  WORKERS                       feeds crawled in parallel (default 8)
"""

import logging
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from .aws import DynamoSeenStore, PendingStore, SqsSender
from .cli import DEFAULT_MAX_FAIL_ATTEMPTS, crawl_feed
from .feeds import Feed, load_feeds
from .fetch import Fetcher
from .metrics import emit_metrics

log = logging.getLogger("scrolit_crawler")


class MessagesHeld(Exception):
    """Raised at the end of a run that leaves messages in the pending table."""


def resend_pending(pending: PendingStore, sender: SqsSender, total: Counter) -> bool:
    """Sends the held messages, oldest first. Returns False once a send fails."""
    held = pending.messages()
    for i, m in enumerate(held):
        try:
            where = sender.send(m)
        except Exception as e:  # any botocore error
            log.warning("resend failed for %s, leaving %d messages held: %s", m["url"], len(held) - i, e)
            total["resend_error"] += 1
            total["still_held"] += len(held) - i
            return False
        pending.release(m["article_id"])
        log.info("resent to %s: %s", where, m["url"])
        total[f"resent_{where}"] += 1
    return True


def run(feeds: list[Feed], fetcher: Fetcher, seen, sender: SqsSender, pending: PendingStore,
        max_per_feed: int, workers: int, max_fail_attempts: int = DEFAULT_MAX_FAIL_ATTEMPTS) -> Counter:
    total = Counter()
    # After one failed send, SQS is taken as unreachable for the rest of the
    # run. Every further attempt would spend boto3's retries (up to 5 tries
    # with backoff) and could push the run past its timeout, so the remaining
    # messages go straight to the pending table. Crawling goes on either way:
    # held messages are safe even after newer posts push them out of a feed's
    # newest entries.
    sqs_ok = resend_pending(pending, sender, total)
    with ThreadPoolExecutor(workers) as pool:
        results = pool.map(
            lambda f: (f, *crawl_feed(f, fetcher, seen, max_per_feed, max_fail_attempts)),
            feeds,
        )
        for feed, messages, stats in results:
            total.update(stats)
            for m in messages:
                if sqs_ok:
                    try:
                        where = sender.send(m)
                    except Exception as e:  # any botocore error
                        log.warning("[%s] send failed for %s, holding the rest of this run: %s",
                                    feed.site_name, m["url"], e)
                        total["send_error"] += 1
                        sqs_ok = False
                    else:
                        log.info("[%s] sent to %s: %s", feed.site_name, where, m["url"])
                        total[f"sent_{where}"] += 1
                        seen.add(m["article_id"], m["url"], m["source"]["site_name"], m["crawled_at"])
                        continue
                pending.hold(m)
                total["held"] += 1
    return total


def finish(total: Counter, feed_count: int) -> dict:
    """Logs the counts and raises if messages are left held."""
    summary = dict(sorted(total.items()))
    log.info("feeds=%d %s", feed_count, summary)
    if function_name := os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        emit_metrics(summary, function_name)
    waiting = total["held"] + total["still_held"]
    if waiting:
        raise MessagesHeld(f"{waiting} messages are held for the next run: {summary}")
    return summary


def handler(event, context) -> dict:
    import boto3  # only in the Lambda image; tests call run() with fakes

    log.setLevel(logging.INFO)
    feeds = load_feeds()
    dynamodb = boto3.client("dynamodb")
    seen_table = os.environ["SEEN_TABLE_NAME"]
    total = run(
        feeds,
        Fetcher(),
        DynamoSeenStore(dynamodb, seen_table),
        SqsSender(boto3.client("sqs"), os.environ["NEWS_QUEUE_URL"], os.environ["NEWS_DLQ_URL"]),
        PendingStore(dynamodb, os.environ["PENDING_TABLE_NAME"], seen_table),
        max_per_feed=int(os.environ.get("MAX_PER_FEED", "3")),
        workers=int(os.environ.get("WORKERS", "8")),
        max_fail_attempts=int(os.environ.get("MAX_FAIL_ATTEMPTS", str(DEFAULT_MAX_FAIL_ATTEMPTS))),
    )
    return finish(total, len(feeds))
