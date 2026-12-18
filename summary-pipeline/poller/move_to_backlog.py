"""Move crawled articles from the news queue to the backlog queue.

The poller summarizes one article at a time, so a burst of thousands (or days
of a stopped poller) would keep new articles waiting behind the old ones. This
moves every message the news queue received before a cutoff to the backlog
queue, where a separate summarizer can read it with NEWS_QUEUE_NAME, and leaves
the news queue to new articles. A moved message is a new message in the backlog
queue, so its 14-day retention starts again.

Run it from summary-pipeline/poller with credentials that may receive and delete
on the news queue and send to the backlog queue (the operator's, not the
poller's):

    uv run python move_to_backlog.py                  # everything before now
    uv run python move_to_backlog.py --limit 10       # try a few first
    uv run python move_to_backlog.py --before 2026-12-06T12:00:00+09:00

Stop the poller first: a message it holds is invisible and is not moved.
Messages received after the cutoff are hidden until the end and then made
visible again, which counts one receive toward the news queue's maxReceiveCount.
"""

import argparse
import logging
import os
import sys
from datetime import datetime, timezone

log = logging.getLogger("move_to_backlog")

# Long polling asks every SQS server, so two empty receives in a row mean the
# queue holds no visible message.
EMPTY_RECEIVES_TO_STOP = 2
# Long enough to send and delete a batch of ten; a message whose send or delete
# fails becomes visible again in the news queue after it.
HOLD_SECONDS = 300


def clean_attributes(attributes):
    """Message attributes as send_message accepts them (received ones carry empty list fields)."""
    cleaned = {}
    for name, value in (attributes or {}).items():
        kept = {"DataType": value["DataType"]}
        for key in ("StringValue", "BinaryValue"):
            if key in value:
                kept[key] = value[key]
        cleaned[name] = kept
    return cleaned


def move(sqs, source_url, backlog_url, cutoff_ms, limit=None):
    """Move messages sent to source_url before cutoff_ms (epoch ms) to backlog_url.

    Returns the counts {"moved", "kept", "send_failed", "delete_failed"}. A message
    whose send fails stays in the source queue. One whose delete fails after a
    successful send is in both queues and would be summarized twice; it is logged.
    """
    counts = {"moved": 0, "kept": 0, "send_failed": 0, "delete_failed": 0}
    kept_receipts = []
    empty = 0
    while empty < EMPTY_RECEIVES_TO_STOP and (limit is None or counts["moved"] < limit):
        want = 10 if limit is None else min(10, limit - counts["moved"])
        response = sqs.receive_message(
            QueueUrl=source_url,
            MaxNumberOfMessages=want,
            WaitTimeSeconds=20,
            VisibilityTimeout=HOLD_SECONDS,
            MessageSystemAttributeNames=["SentTimestamp"],
            MessageAttributeNames=["All"],
        )
        messages = response.get("Messages", [])
        if not messages:
            empty += 1
            continue
        empty = 0

        to_delete = []
        for m in messages:
            if int(m["Attributes"]["SentTimestamp"]) >= cutoff_ms:
                kept_receipts.append(m["ReceiptHandle"])
                counts["kept"] += 1
                continue
            try:
                kwargs = {"QueueUrl": backlog_url, "MessageBody": m["Body"]}
                attributes = clean_attributes(m.get("MessageAttributes"))
                if attributes:
                    kwargs["MessageAttributes"] = attributes
                sqs.send_message(**kwargs)
            except Exception:
                log.exception("send failed for %s; it stays in the news queue", m["MessageId"])
                counts["send_failed"] += 1
                continue
            to_delete.append(m)

        if to_delete:
            result = sqs.delete_message_batch(
                QueueUrl=source_url,
                Entries=[{"Id": str(i), "ReceiptHandle": m["ReceiptHandle"]} for i, m in enumerate(to_delete)],
            )
            for failure in result.get("Failed", []):
                m = to_delete[int(failure["Id"])]
                log.error("delete failed for %s after it was copied to the backlog: %s", m["MessageId"], failure)
                counts["delete_failed"] += 1
            counts["moved"] += len(to_delete) - len(result.get("Failed", []))
            if counts["moved"] // 500 != (counts["moved"] - len(to_delete)) // 500:
                log.info("moved %d so far", counts["moved"])

    # Give the poller back what arrived after the cutoff.
    for start in range(0, len(kept_receipts), 10):
        chunk = kept_receipts[start : start + 10]
        result = sqs.change_message_visibility_batch(
            QueueUrl=source_url,
            Entries=[{"Id": str(i), "ReceiptHandle": r, "VisibilityTimeout": 0} for i, r in enumerate(chunk)],
        )
        for failure in result.get("Failed", []):
            log.warning("could not release a message after the cutoff, visible again in %d s: %s", HOLD_SECONDS, failure)
    return counts


def parse_cutoff(value):
    if value is None:
        return datetime.now(timezone.utc)
    cutoff = datetime.fromisoformat(value)
    if cutoff.tzinfo is None:
        raise argparse.ArgumentTypeError("--before needs a time zone, for example 2026-12-06T12:00:00+09:00")
    return cutoff


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--before", help="move messages sent before this ISO time with offset (default: now)")
    parser.add_argument("--limit", type=int, help="move at most this many messages")
    parser.add_argument("--source", default=os.environ.get("NEWS_QUEUE_NAME", "scrolit-dev-news-crawled"))
    parser.add_argument("--backlog", default="scrolit-dev-news-crawled-backlog")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    import boto3

    cutoff = parse_cutoff(args.before)
    sqs = boto3.client("sqs", region_name=os.environ.get("AWS_REGION", "ap-northeast-2"))
    source_url = sqs.get_queue_url(QueueName=args.source)["QueueUrl"]
    backlog_url = sqs.get_queue_url(QueueName=args.backlog)["QueueUrl"]
    log.info("moving messages sent before %s from %s to %s", cutoff.isoformat(), args.source, args.backlog)
    counts = move(sqs, source_url, backlog_url, int(cutoff.timestamp() * 1000), args.limit)
    log.info("done: %s", counts)
    return 1 if counts["send_failed"] or counts["delete_failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
