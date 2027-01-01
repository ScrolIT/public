"""Per-source rules: where an entry's URL and body come from, and which entries to skip.

crawl_feed() asks a feed's SourceRules at a few fixed points instead of
branching on site names itself. A feed without rules of its own gets
SourceRules, the general behavior. To change how one source is crawled, add a
subclass that overrides only the points that differ and register it in
_RULES; the crawl loop stays the same for every source.
"""

import re
from urllib.parse import urlsplit, urlunsplit

from .extract import MIN_FEED_CHARS
from .feeds import Feed
from .message import article_id


class SourceRules:
    """The general behavior, used for every feed without rules of its own."""

    # A feed whose newest entry is older than this many days is logged as
    # stale and counted in stale_feed: it has usually moved or stopped (the
    # old Google AI Blog address had nothing after 2024-03). The slowest
    # included feed had gone 130 days without a post on 2026-11-22, so a
    # rarely updated blog should override this rather than lower the default.
    stale_after_days = 180

    # Whether a blocked article page (HTTP 401/403/429/451) counts in
    # page_blocked (and therefore in the FetchBlocked metric and alarm).
    count_page_blocked = True

    def article_link(self, entry) -> str | None:
        """The URL the message points to, and the page fetched when the feed holds a teaser."""
        return entry.get("link")

    def clean_feed_body(self, text: str) -> str:
        """Removes what a source adds to every feed body and is not part of the article."""
        return text

    def feed_is_article(self, feed_text: str) -> bool:
        """Whether the feed body is the whole article, so the page is not fetched.

        A shorter feed body is taken as a teaser and is never sent on its own.
        """
        return len(feed_text) >= MIN_FEED_CHARS

    def skip_reason(self, url: str, seen) -> str | None:
        """A reason to skip url before fetching anything, or None to crawl it.

        A skipped entry is logged at INFO and recorded as seen, so later runs
        count it as skipped_seen.
        """
        return None


_HNRSS_FOOTER = re.compile(r"\s*Comments URL: \S+\s+Points: \d+\s+# Comments: \d+\s*$")


class HnRssRules(SourceRules):
    """hnrss.org feeds, which carry the whole Hacker News post in <description>.

    <link> is whatever the post links to, often the product's homepage, and it
    can change between runs, so it would send the same post twice under two
    URLs. <comments> is the post's own URL on news.ycombinator.com and never
    changes. The post is the article whatever its length; the 500-character
    minimum still applies.
    """

    # Whether a blocked article page (HTTP 401/403/429/451) counts in
    # page_blocked (and therefore in the FetchBlocked metric and alarm).
    count_page_blocked = True

    def article_link(self, entry) -> str | None:
        return entry.get("comments") or entry.get("link")

    def clean_feed_body(self, text: str) -> str:
        # hnrss ends every description with "Comments URL: ...", "Points: N"
        # and "# Comments: N".
        return _HNRSS_FOOTER.sub("", text)

    def feed_is_article(self, feed_text: str) -> bool:
        return True


_NUMBERED_PATH = re.compile(r"^(?P<base>.+)-\d+(?P<slash>/?)$")


def numbered_variant_of(url: str) -> str | None:
    """For a URL whose path ends in "-<number>", the URL without that suffix; otherwise None."""
    parts = urlsplit(url)
    m = _NUMBERED_PATH.match(parts.path)
    if not m:
        return None
    return urlunsplit(parts._replace(path=m["base"] + m["slash"]))


class SkHynixNewsroomRules(SourceRules):
    """SK hynix Newsroom, which posts each photo of an article as its own post.

    The photo posts share the article's title and sit at the article's slug
    plus "-<number>" (sc26-ai-hpc-exhibition/, then -1/, -2/, ...). Their pages
    hold only the repeated title and links to other articles, yet can pass the
    length check. One is skipped only when the article itself was already
    sent; a photo post seen before its article is left to the summarizer's
    suitability check. Other WordPress sites are not covered, since WordPress
    also adds "-2" to the slug of a real post whose slug is taken.
    """

    def skip_reason(self, url: str, seen) -> str | None:
        base = numbered_variant_of(url)
        if base and seen.contains(article_id(base)):
            return f"numbered variant of {base}"
        return None


class ShowHnRules(SourceRules):
    """Hacker News: Show HN, whose <link> points to arbitrary external sites.

    Each entry links to a different author's project website rather than one
    subscribed publication. A 401/403/429/451 from one of those sites is not
    a feed-level block we can act on, so page blocks are still logged and
    counted toward the article failure limit, but excluded from page_blocked
    (and therefore from the FetchBlocked metric and alarm). Feed-level blocks
    on hnrss.org/show itself still count in feed_blocked.
    """

    count_page_blocked = False


# (host, path or None for any path, rules), matched against a feed's rss_link.
# Hosts are matched rather than site_name, which is only the display name in
# feeds.csv and could change without anyone noticing a rule stopped applying.
_RULES: list[tuple[str, str | None, SourceRules]] = [
    ("hnrss.org", "/launches", HnRssRules()),
    ("hnrss.org", "/show", ShowHnRules()),
    ("news.skhynix.com", None, SkHynixNewsroomRules()),
]
_DEFAULT = SourceRules()


def rules_for(feed: Feed) -> SourceRules:
    parts = urlsplit(feed.rss_link)
    host, path = parts.netloc.lower(), parts.path.rstrip("/")
    for rule_host, rule_path, rules in _RULES:
        if host == rule_host and (rule_path is None or path == rule_path):
            return rules
    return _DEFAULT
