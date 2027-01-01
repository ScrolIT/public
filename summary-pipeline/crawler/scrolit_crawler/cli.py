"""Reads the feeds, builds one v1 message per new article and writes them as JSON lines.

Sending to SQS is not wired in yet; this writes the messages to a file or stdout.
"""

import argparse
import calendar
import json
import logging
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import feedparser

from .extract import MIN_ARTICLE_CHARS, extract_article, feed_body
from .feeds import DEFAULT_FEEDS_PATH, Feed, load_feeds
from .fetch import Fetcher, FetchError
from .message import article_id, build_message, normalize_url, utc_iso, validation_errors
from .seen import SeenStore
from .sources import SourceRules, rules_for

log = logging.getLogger("scrolit_crawler")

DEFAULT_MAX_FAIL_ATTEMPTS = 3


def entry_published(entry, feed_version: str):
    # RSS pubDate maps to published, Atom updated to updated. Fall back to the other.
    order = ("updated_parsed", "published_parsed") if feed_version.startswith("atom") else (
        "published_parsed", "updated_parsed")
    for key in order:
        if entry.get(key):
            return entry[key]
    return None


def newest_entry_date(parsed) -> datetime | None:
    """The date of the feed's newest entry, over all entries, or None if none is dated."""
    version = parsed.get("version", "")
    dates = [entry_published(e, version) for e in parsed.entries]
    dates = [d for d in dates if d]
    if not dates:
        return None
    return datetime.fromtimestamp(calendar.timegm(max(dates, key=calendar.timegm)), timezone.utc)


def article_text(fetcher: Fetcher, entry, link: str, stats: Counter,
                 rules: SourceRules = SourceRules()) -> tuple[str, str]:
    """Returns (text, where it came from): "feed", "page" or "teaser".

    Unless the source's rules say the feed body is the whole article (by
    default, MIN_FEED_CHARS or longer), it is a teaser, often the subtitle and
    the first paragraph, and is never used as the article. When the page gives
    nothing longer, "teaser" is returned with the teaser text and the caller
    drops the article. Counts a blocked page fetch in stats.
    """
    from_feed = rules.clean_feed_body(feed_body(entry))
    if rules.feed_is_article(from_feed):
        return from_feed, "feed"
    try:
        page = fetcher.get(link)
        from_page = extract_article(page.content, page.url)
    except FetchError as e:
        if e.blocked:
            log.warning("  page blocked: %s", e)
            if rules.count_page_blocked:
                stats["page_blocked"] += 1
        else:
            log.warning("  page fetch failed: %s", e)
        from_page = ""
    if len(from_page) > len(from_feed):
        return from_page, "page"
    return from_feed, "teaser"


def _record_failure_note(
    seen: SeenStore | None,
    aid: str,
    url: str,
    site_name: str,
    reason: str,
    failed_at: str,
    max_fail_attempts: int,
    current_count: int,
) -> str:
    if not seen or max_fail_attempts <= 0:
        return ""
    count, abandoned = seen.record_failure(
        aid, url, site_name, reason, failed_at, max_fail_attempts, current_count=current_count
    )
    if count <= 0:
        return ""
    if abandoned:
        return f" (attempt {count}/{max_fail_attempts}, giving up)"
    return f" (attempt {count}/{max_fail_attempts})"


def crawl_feed(
    feed: Feed,
    fetcher: Fetcher,
    seen: SeenStore | None,
    max_per_feed: int,
    max_fail_attempts: int = DEFAULT_MAX_FAIL_ATTEMPTS,
) -> tuple[list[dict], Counter]:
    stats = Counter()  # every key is described in RUN_GUIDE.md, "집계 키"
    try:
        page = fetcher.get(feed.rss_link)
    except FetchError as e:
        log.warning("[%s] feed fetch failed: %s", feed.site_name, e)
        stats["feed_error"] += 1
        if e.blocked:
            stats["feed_blocked"] += 1
        return [], stats
    parsed = feedparser.parse(page.content)
    if not parsed.entries:
        log.warning("[%s] feed has no entries (bozo=%s)", feed.site_name, parsed.get("bozo_exception"))
        stats["feed_error"] += 1
        return [], stats

    rules = rules_for(feed)
    # A feed that still answers but has stopped publishing raises no error, so
    # its age is checked on every run. The feed is crawled as usual.
    newest = newest_entry_date(parsed)
    if newest and (age := (datetime.now(timezone.utc) - newest).days) > rules.stale_after_days:
        log.warning("[%s] newest entry is %d days old (%s), the feed may have stopped or moved",
                    feed.site_name, age, newest.date().isoformat())
        stats["stale_feed"] += 1

    messages = []
    for entry in parsed.entries[:max_per_feed]:
        link, title = rules.article_link(entry), (entry.get("title") or "").strip()
        if not link or not title:
            stats["skipped_no_link_or_title"] += 1
            continue
        url = normalize_url(link)
        aid = article_id(url)
        fail_count = 0
        if seen:
            state, fail_count = seen.lookup(aid)
            if state == "sent":
                stats["skipped_seen"] += 1
                continue
            if max_fail_attempts > 0 and (state == "abandoned" or fail_count >= max_fail_attempts):
                stats["skipped_failed"] += 1
                continue
        if seen and (reason := rules.skip_reason(url, seen)):
            # Recorded so later runs skip it as seen instead of logging it again.
            log.info("[%s] %s, skipping %s", feed.site_name, reason, url)
            seen.add(aid, url, feed.site_name, utc_iso(datetime.now(timezone.utc)))
            continue

        text, origin = article_text(fetcher, entry, link, stats, rules)
        crawled_at = utc_iso(datetime.now(timezone.utc))
        if origin == "teaser":
            note = _record_failure_note(
                seen, aid, url, feed.site_name, "teaser_only", crawled_at, max_fail_attempts, fail_count
            )
            log.warning("[%s] only the feed teaser (%d chars), no article text from the page for %s%s",
                        feed.site_name, len(text), url, note)
            stats["teaser_only"] += 1
            continue
        if len(text) < MIN_ARTICLE_CHARS:
            note = _record_failure_note(
                seen, aid, url, feed.site_name, "too_short", crawled_at, max_fail_attempts, fail_count
            )
            log.warning("[%s] body too short (%d chars) for %s%s",
                        feed.site_name, len(text), url, note)
            stats["too_short"] += 1
            continue

        message = build_message(
            url=url,
            site_name=feed.site_name,
            feed_url=feed.rss_link,
            title=title,
            author=entry.get("author"),
            published_at=utc_iso(entry_published(entry, parsed.get("version", ""))),
            crawled_at=crawled_at,
            text=text,
        )
        errors = validation_errors(message)
        if errors:
            log.warning("[%s] invalid message for %s: %s", feed.site_name, url, "; ".join(errors))
            stats["invalid"] += 1
            continue
        stats[f"from_{origin}"] += 1
        if message["content"]["truncated"]:
            stats["truncated"] += 1
        messages.append(message)
    log.info("[%s] %s", feed.site_name, dict(stats))
    return messages, stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scrolit_crawler", description=__doc__)
    ap.add_argument("--feeds", type=Path, default=DEFAULT_FEEDS_PATH, help="feed list CSV (default: rss-list/feeds.csv)")
    ap.add_argument("--only", action="append", default=[], metavar="NAME",
                    help="crawl only feeds whose site_name contains NAME (repeatable, case-insensitive)")
    ap.add_argument("--max-per-feed", type=int, default=3, help="newest entries to look at per feed (default: 3)")
    ap.add_argument("--out", type=Path, help="write JSON lines here instead of stdout")
    ap.add_argument("--seen-db", type=Path, default=Path("seen.db"),
                    help="SQLite file of already emitted articles (default: ./seen.db)")
    ap.add_argument("--no-seen", action="store_true", help="neither read nor update the seen database")
    ap.add_argument("--max-fail-attempts", type=int, default=DEFAULT_MAX_FAIL_ATTEMPTS,
                    help=f"give up on an article after this many failed runs (default: {DEFAULT_MAX_FAIL_ATTEMPTS}; 0 disables)")
    ap.add_argument("--workers", type=int, default=8, help="feeds crawled in parallel (default: 8)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(message)s", stream=sys.stderr)

    feeds = load_feeds(args.feeds)
    if args.only:
        wanted = [o.lower() for o in args.only]
        feeds = [f for f in feeds if any(w in f.site_name.lower() for w in wanted)]
    if not feeds:
        print("no feeds selected", file=sys.stderr)
        return 1

    fetcher = Fetcher()
    seen = None if args.no_seen else SeenStore(args.seen_db)
    out = open(args.out, "w", encoding="utf-8") if args.out else sys.stdout
    total = Counter()
    try:
        with ThreadPoolExecutor(args.workers) as pool:
            results = pool.map(
                lambda f: (f, *crawl_feed(f, fetcher, seen, args.max_per_feed, args.max_fail_attempts)),
                feeds,
            )
            for feed, messages, stats in results:
                total.update(stats)
                for m in messages:
                    out.write(json.dumps(m, ensure_ascii=False) + "\n")
                    # Marked only after the message is written. Once sending to SQS
                    # is added, this moves to after a successful SendMessage.
                    if seen:
                        seen.add(m["article_id"], m["url"], m["source"]["site_name"], m["crawled_at"])
    finally:
        if args.out:
            out.close()
        if seen:
            seen.close()

    emitted = total["from_feed"] + total["from_page"]
    print(f"feeds={len(feeds)} emitted={emitted} {dict(sorted(total.items()))}", file=sys.stderr)
    return 0
