"""crawl_feed against canned feeds and pages, no network."""

import csv
import logging
import sqlite3

import pytest

from scrolit_crawler.cli import crawl_feed
from scrolit_crawler.extract import html_to_text
from scrolit_crawler.feeds import Feed, load_feeds
from scrolit_crawler.fetch import FetchError, Fetcher, Page
from scrolit_crawler.message import article_id, validation_errors
from scrolit_crawler.seen import SeenStore
from scrolit_crawler.sources import (HnRssRules, ShowHnRules, SkHynixNewsroomRules, SourceRules,
                                     numbered_variant_of, rules_for)

LONG = " ".join(["This sentence is part of a long article body."] * 60)

RSS_FULL = f"""<?xml version="1.0"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>Full</title>
<item>
  <title>Full post</title>
  <link>https://Full.example/post?utm_source=rss&amp;id=7#top</link>
  <pubDate>Sun, 25 Oct 2026 18:00:00 +0900</pubDate>
  <description>short teaser</description>
  <content:encoded><![CDATA[<p>{LONG}</p><p>Second paragraph.</p>
  <p>Full post was originally published in Some Pub on Medium, where people are continuing the conversation by highlighting and responding to this story.</p>]]></content:encoded>
</item>
<item><title></title><link>https://full.example/untitled</link></item>
</channel></rss>"""

ATOM_TEASER = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Teaser</title>
<entry>
  <title>Teaser post</title>
  <link rel="alternate" href="https://teaser.example/a"/>
  <link rel="self" href="https://teaser.example/a.atom"/>
  <updated>2026-10-24T01:02:03Z</updated>
  <author><name>Lee</name></author>
  <summary>Only a teaser.</summary>
</entry>
<entry>
  <title>Blocked post</title>
  <link rel="alternate" href="https://teaser.example/blocked"/>
  <summary>Only a teaser.</summary>
</entry>
</feed>"""

ARTICLE_PAGE = f"""<html><head><title>Teaser post</title></head><body>
<nav>Home | About</nav>
<article><h1>Teaser post</h1><p>{LONG}</p><p>{LONG}</p></article>
<footer>Copyright</footer></body></html>"""


class FakeFetcher:
    def __init__(self, pages: dict[str, str], status: int = 403):
        self.pages = pages
        self.status = status  # returned for every URL not in pages
        self.requested: list[str] = []

    def get(self, url: str) -> Page:
        self.requested.append(url)
        if url not in self.pages:
            raise FetchError(f"HTTP {self.status} for {url}", self.status)
        return Page(url=url, content=self.pages[url].encode())


FULL = Feed("Full", "https://full.example/feed", "en")
TEASER = Feed("Teaser", "https://teaser.example/feed", "en")


def test_full_feed_body_is_used_without_fetching_the_page():
    fetcher = FakeFetcher({FULL.rss_link: RSS_FULL})
    messages, stats = crawl_feed(FULL, fetcher, None, max_per_feed=5)

    assert fetcher.requested == [FULL.rss_link]
    assert stats["from_feed"] == 1 and stats["skipped_no_link_or_title"] == 1
    [m] = messages
    assert validation_errors(m) == []
    assert m["url"] == "https://full.example/post?id=7"
    assert m["published_at"] == "2026-10-25T09:00:00Z"
    assert m["author"] is None
    assert m["content"]["text"].endswith("Second paragraph.")  # Medium footer removed
    assert "<p>" not in m["content"]["text"]


def test_teaser_feed_falls_back_to_article_page():
    fetcher = FakeFetcher({TEASER.rss_link: ATOM_TEASER, "https://teaser.example/a": ARTICLE_PAGE})
    messages, stats = crawl_feed(TEASER, fetcher, None, max_per_feed=5)

    assert stats["from_page"] == 1
    assert stats["teaser_only"] == 1 and stats["too_short"] == 0  # the blocked page leaves only the teaser
    assert stats["page_blocked"] == 1
    [m] = messages
    assert m["url"] == "https://teaser.example/a"
    assert m["author"] == "Lee"
    assert m["published_at"] == "2026-10-24T01:02:03Z"
    assert "This sentence is part of a long article body." in m["content"]["text"]
    assert "Home | About" not in m["content"]["text"]


def test_feed_fetch_error_is_counted_not_raised():
    messages, stats = crawl_feed(FULL, FakeFetcher({}), None, max_per_feed=5)
    assert messages == [] and stats["feed_error"] == 1
    assert stats["feed_blocked"] == 1


def test_missing_pages_are_not_counted_as_blocked():
    _, stats = crawl_feed(FULL, FakeFetcher({}, status=404), None, max_per_feed=5)
    assert stats["feed_error"] == 1 and stats["feed_blocked"] == 0

    fetcher = FakeFetcher({TEASER.rss_link: ATOM_TEASER}, status=404)
    _, stats = crawl_feed(TEASER, fetcher, None, max_per_feed=5)
    assert stats["teaser_only"] == 2 and stats["page_blocked"] == 0


MEDIUM = " ".join(["A teaser sentence that runs a little long."] * 20)  # 500 to 1,499 chars

RSS_LONG_TEASER = f"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Lead</title>
<item>
  <title>Lead post</title>
  <link>https://lead.example/post</link>
  <description>{MEDIUM}</description>
</item>
</channel></rss>"""

LEAD = Feed("Lead", "https://lead.example/feed", "en")


def test_long_teaser_is_not_sent_when_the_page_is_blocked():
    assert 500 <= len(MEDIUM) < 1500
    fetcher = FakeFetcher({LEAD.rss_link: RSS_LONG_TEASER})
    messages, stats = crawl_feed(LEAD, fetcher, None, max_per_feed=5)

    assert fetcher.requested == [LEAD.rss_link, "https://lead.example/post"]
    assert messages == []
    assert stats["teaser_only"] == 1 and stats["page_blocked"] == 1
    assert stats["from_feed"] == 0 and stats["too_short"] == 0


def test_long_teaser_is_not_sent_when_the_page_has_less_text():
    short_page = "<html><body><article><p>Subscribe to read.</p></article></body></html>"
    fetcher = FakeFetcher({LEAD.rss_link: RSS_LONG_TEASER, "https://lead.example/post": short_page})
    messages, stats = crawl_feed(LEAD, fetcher, None, max_per_feed=5)

    assert messages == []
    assert stats["teaser_only"] == 1 and stats["page_blocked"] == 0


SKH = Feed("SK hynix Newsroom", "https://news.skhynix.com/en/feed/", "en")
SKH_POST = "https://news.skhynix.com/en/sc26-ai-hpc-exhibition/"
SKH_PHOTO = "https://news.skhynix.com/en/sc26-ai-hpc-exhibition-3/"

RSS_SKH_PHOTO = f"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>SK hynix</title>
<item>
  <title>SK hynix Presents Its Technology Vision</title>
  <link>{SKH_PHOTO}</link>
  <description>Photo caption only.</description>
</item>
</channel></rss>"""


@pytest.mark.parametrize("url, expected", [
    (SKH_PHOTO, SKH_POST),
    ("https://news.skhynix.com/en/sc26-ai-hpc-exhibition-12/", SKH_POST),
    ("https://news.skhynix.com/en/sc26-ai-hpc-exhibition-1", "https://news.skhynix.com/en/sc26-ai-hpc-exhibition"),
    (SKH_POST, None),                                     # no number suffix
])
def test_numbered_variant_of(url, expected):
    assert numbered_variant_of(url) == expected


def test_numbered_variant_of_a_sent_post_is_skipped_and_recorded(tmp_path):
    seen = SeenStore(tmp_path / "seen.db")
    seen.add(article_id(SKH_POST), SKH_POST, SKH.site_name, "2026-11-20T06:00:00Z")
    fetcher = FakeFetcher({SKH.rss_link: RSS_SKH_PHOTO})

    messages, stats = crawl_feed(SKH, fetcher, seen, max_per_feed=5)
    assert messages == [] and sum(stats.values()) == 0  # logged only, no counter
    assert fetcher.requested == [SKH.rss_link]          # the photo page is not fetched
    assert seen.contains(article_id(SKH_PHOTO))

    _, stats = crawl_feed(SKH, fetcher, seen, max_per_feed=5)
    assert stats["skipped_seen"] == 1


def test_numbered_variant_rule_applies_only_to_sk_hynix(tmp_path):
    other = Feed("Other WordPress", "https://other.example/feed/", "en")
    rss = RSS_SKH_PHOTO.replace("news.skhynix.com", "other.example")
    seen = SeenStore(tmp_path / "seen.db")
    post = SKH_POST.replace("news.skhynix.com", "other.example")
    seen.add(article_id(post), post, other.site_name, "2026-11-20T06:00:00Z")
    fetcher = FakeFetcher({other.rss_link: rss})

    _, stats = crawl_feed(other, fetcher, seen, max_per_feed=5)
    assert fetcher.requested[-1] == SKH_PHOTO.replace("news.skhynix.com", "other.example")
    assert stats["teaser_only"] == 1


def test_numbered_variant_is_crawled_when_its_post_was_not_sent(tmp_path):
    seen = SeenStore(tmp_path / "seen.db")
    fetcher = FakeFetcher({SKH.rss_link: RSS_SKH_PHOTO})

    _, stats = crawl_feed(SKH, fetcher, seen, max_per_feed=5)
    assert fetcher.requested == [SKH.rss_link, SKH_PHOTO]
    assert stats["teaser_only"] == 1
    assert not seen.contains(article_id(SKH_PHOTO))



HN = Feed("Hacker News: Launches", "https://hnrss.org/launches", "en")
HN_ITEM = "https://news.ycombinator.com/item?id=50176908"
HN_POST = " ".join(["We are building access control for agents that act for many users."] * 12)  # 500 to 1,499 chars
HN_FOOTER = (f'<hr><p>Comments URL: <a href="{HN_ITEM}">{HN_ITEM}</a></p>'
             "<p>Points: 69</p><p># Comments: 63</p>")


def hnrss(link: str, post: str = HN_POST) -> str:
    return f"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Launches</title>
<item>
  <title>Launch HN: Alter (YC S25) - Access control for multi-user agents</title>
  <description><![CDATA[<p>{post}</p><p><a href="{link}">{link}</a></p>{HN_FOOTER}]]></description>
  <link>{link}</link>
  <comments>{HN_ITEM}</comments>
</item>
</channel></rss>"""


@pytest.mark.parametrize("rss_link, expected", [
    ("https://hnrss.org/launches", HnRssRules),
    ("https://hnrss.org/launches/", HnRssRules),
    ("http://hnrss.org/show", ShowHnRules),
    ("https://hnrss.org/show/", ShowHnRules),
    ("https://news.skhynix.com/en/feed/", SkHynixNewsroomRules),
    ("https://full.example/feed", SourceRules),
])
def test_rules_for_picks_rules_by_feed_url(rss_link, expected):
    assert type(rules_for(Feed("x", rss_link, "en"))) is expected


def test_show_hn_page_blocked_is_excluded_from_metric_but_feed_blocked_still_counts(caplog):
    caplog.set_level(logging.WARNING, logger="scrolit_crawler")
    show_hn = Feed("Hacker News: Show HN", "http://hnrss.org/show", "en")
    rss = """<?xml version="1.0"?><rss version="2.0"><channel><title>Show HN</title>
    <item><title>Show HN: Tool</title><link>https://author-site.example/app</link>
    <description>Short description.</description></item></channel></rss>"""

    # Blocked external page: logged and dropped as teaser_only, not counted in page_blocked.
    _, stats = crawl_feed(show_hn, FakeFetcher({show_hn.rss_link: rss}, status=403), None, max_per_feed=5)
    assert stats["teaser_only"] == 1
    assert stats["page_blocked"] == 0
    assert any("page blocked: HTTP 403" in r.getMessage() for r in caplog.records)

    # Blocked feed itself: still counted in feed_error and feed_blocked.
    _, stats = crawl_feed(show_hn, FakeFetcher({}, status=403), None, max_per_feed=5)
    assert stats["feed_error"] == 1 and stats["feed_blocked"] == 1


def test_hnrss_post_is_the_article_whatever_its_length():
    assert 500 <= len(HN_POST) < 1500
    fetcher = FakeFetcher({HN.rss_link: hnrss("https://alterauth.com/")})
    [m], stats = crawl_feed(HN, fetcher, None, max_per_feed=5)

    assert fetcher.requested == [HN.rss_link]   # the product homepage is never fetched
    assert stats["from_feed"] == 1
    assert m["url"] == HN_ITEM                   # <comments>, not <link>
    text = m["content"]["text"]
    assert text.startswith("We are building access control")
    assert text.endswith("https://alterauth.com/")
    assert "Comments URL" not in text and "Points:" not in text


def test_hnrss_short_post_is_still_too_short():
    fetcher = FakeFetcher({HN.rss_link: hnrss("https://alterauth.com/", post="Hi HN.")})
    messages, stats = crawl_feed(HN, fetcher, None, max_per_feed=5)
    assert messages == [] and stats["too_short"] == 1
    assert fetcher.requested == [HN.rss_link]


def test_hnrss_post_is_not_sent_again_when_its_link_changes(tmp_path):
    seen = SeenStore(tmp_path / "seen.db")
    [m], _ = crawl_feed(HN, FakeFetcher({HN.rss_link: hnrss("https://alterauth.com/")}), seen, max_per_feed=5)
    seen.add(m["article_id"], m["url"], HN.site_name, m["crawled_at"])

    messages, stats = crawl_feed(HN, FakeFetcher({HN.rss_link: hnrss(HN_ITEM)}), seen, max_per_feed=5)
    assert messages == [] and stats["skipped_seen"] == 1


def rss_dated(*pub_dates: str | None) -> str:
    items = "".join(
        f"<item><title>Post {i}</title><link>https://dated.example/{i}</link>"
        f"<description>teaser</description>{f'<pubDate>{d}</pubDate>' if d else ''}</item>"
        for i, d in enumerate(pub_dates))
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>Dated</title>{items}</channel></rss>'


DATED = Feed("Dated", "https://dated.example/feed", "en")


@pytest.mark.parametrize("pub_dates, stale", [
    (("Fri, 29 Mar 2024 18:03:00 +0000",), 1),                                    # stopped long ago
    (("Fri, 29 Mar 2024 18:03:00 +0000", "Fri, 20 Nov 2026 07:00:00 +0000"), 0),  # newest entry counts
    ((None,), 0),                                                                 # nothing dated
])
def test_stale_feed_is_counted_and_still_crawled(monkeypatch, pub_dates, stale):
    import scrolit_crawler.cli as cli

    class FixedNow(cli.datetime):
        @classmethod
        def now(cls, tz=None):
            return cli.datetime(2026, 11, 22, tzinfo=tz)

    monkeypatch.setattr(cli, "datetime", FixedNow)
    fetcher = FakeFetcher({DATED.rss_link: rss_dated(*pub_dates)})
    _, stats = crawl_feed(DATED, fetcher, None, max_per_feed=1)
    assert stats["stale_feed"] == stale
    assert stats["teaser_only"] == 1   # the entry is still crawled

class _Response:
    def __init__(self, status_code):
        self.status_code = status_code

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.mark.parametrize("status, blocked", [(401, True), (403, True), (429, True), (451, True),
                                             (404, False), (500, False), (503, False)])
def test_fetcher_keeps_the_http_status(status, blocked):
    fetcher = Fetcher(min_interval=0)
    fetcher._robots["https://site.example"] = None  # skip robots.txt
    fetcher.session.get = lambda *a, **kw: _Response(status)
    with pytest.raises(FetchError) as e:
        fetcher.get("https://site.example/post")
    assert e.value.status == status and e.value.blocked is blocked


def test_errors_without_a_response_are_not_blocked():
    assert FetchError("ConnectionError: refused").blocked is False


def test_seen_articles_are_skipped_before_fetching(tmp_path):
    seen = SeenStore(tmp_path / "seen.db")
    pages = {TEASER.rss_link: ATOM_TEASER, "https://teaser.example/a": ARTICLE_PAGE}
    [m], _ = crawl_feed(TEASER, FakeFetcher(pages), seen, max_per_feed=5)
    seen.add(m["article_id"], m["url"], m["source"]["site_name"], m["crawled_at"])

    fetcher = FakeFetcher(pages)
    messages, stats = crawl_feed(TEASER, fetcher, seen, max_per_feed=5)
    assert messages == [] and stats["skipped_seen"] == 1
    assert "https://teaser.example/a" not in fetcher.requested


def test_max_per_feed_limits_entries():
    fetcher = FakeFetcher({TEASER.rss_link: ATOM_TEASER, "https://teaser.example/a": ARTICLE_PAGE})
    crawl_feed(TEASER, fetcher, None, max_per_feed=1)
    assert "https://teaser.example/blocked" not in fetcher.requested


def test_load_feeds_reads_only_included_rows(tmp_path):
    path = tmp_path / "feeds.csv"
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["site_name", "rss_link", "section", "language", "status", "note"])
        w.writerow(["A", "https://a/feed", "x", "en", "include", ""])
        w.writerow(["B", "https://b/feed", "x", "ko", "exclude", "dead"])
    assert load_feeds(path) == [Feed("A", "https://a/feed", "en")]


def test_real_feed_list_loads():
    feeds = load_feeds()
    assert feeds and all(f.rss_link.startswith("http") for f in feeds)


@pytest.mark.parametrize(
    "html, expected",
    [
        ("<p>One</p><p>Two <a href='#'>link</a> end</p>", "One\n\nTwo link end"),
        ("line<br>break", "line\nbreak"),
        ("<p>Keep</p><script>drop()</script><img src=x>", "Keep"),
        ("plain &amp; text", "plain & text"),
        ("", ""),
    ],
)
def test_html_to_text(html, expected):
    assert html_to_text(html) == expected


def test_failed_articles_are_abandoned_after_max_attempts_and_skipped(tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger="scrolit_crawler")
    seen = SeenStore(tmp_path / "seen.db")
    short_page = "<html><body><article><p>A bit longer than the teaser, still under five hundred chars.</p></article></body></html>"
    pages = {TEASER.rss_link: ATOM_TEASER, "https://teaser.example/a": short_page}

    for attempt in range(1, 4):
        fetcher = FakeFetcher(pages, status=403)
        messages, stats = crawl_feed(TEASER, fetcher, seen, max_per_feed=5, max_fail_attempts=3)
        assert messages == []
        assert stats["too_short"] == 1 and stats["teaser_only"] == 1
        assert stats["skipped_failed"] == 0
        assert "https://teaser.example/a" in fetcher.requested
        assert "https://teaser.example/blocked" in fetcher.requested

    assert any("(attempt 3/3, giving up)" in r.getMessage() for r in caplog.records)
    assert not seen.contains(article_id("https://teaser.example/a"))
    assert seen.lookup(article_id("https://teaser.example/a")) == ("abandoned", 3)
    assert seen.lookup(article_id("https://teaser.example/blocked")) == ("abandoned", 3)

    # Fourth run skips both without fetching either article page.
    fetcher = FakeFetcher(pages, status=403)
    messages, stats = crawl_feed(TEASER, fetcher, seen, max_per_feed=5, max_fail_attempts=3)
    assert messages == []
    assert stats["skipped_failed"] == 2
    assert stats["too_short"] == 0 and stats["teaser_only"] == 0
    assert fetcher.requested == [TEASER.rss_link]


def test_failed_article_that_recovers_before_limit_transitions_to_sent(tmp_path):
    seen = SeenStore(tmp_path / "seen.db")
    # First run fails with 503.
    messages, stats = crawl_feed(TEASER, FakeFetcher({TEASER.rss_link: ATOM_TEASER}, status=503),
                                 seen, max_per_feed=1, max_fail_attempts=3)
    assert messages == [] and stats["teaser_only"] == 1
    aid = article_id("https://teaser.example/a")
    assert seen.lookup(aid) == ("failed", 1)

    # Second run succeeds; recording as sent replaces the failure state.
    pages = {TEASER.rss_link: ATOM_TEASER, "https://teaser.example/a": ARTICLE_PAGE}
    [m], stats = crawl_feed(TEASER, FakeFetcher(pages), seen, max_per_feed=1, max_fail_attempts=3)
    assert stats["from_page"] == 1
    seen.add(m["article_id"], m["url"], m["source"]["site_name"], m["crawled_at"])
    assert seen.lookup(aid) == ("sent", 0)
    assert seen.contains(aid)

    # Third run skips it as seen, not skipped_failed.
    _, stats = crawl_feed(TEASER, FakeFetcher(pages), seen, max_per_feed=1, max_fail_attempts=3)
    assert stats["skipped_seen"] == 1 and stats["skipped_failed"] == 0


def test_legacy_sqlite_seen_db_is_migrated_in_place(tmp_path):
    db = tmp_path / "seen.db"
    conn = sqlite3.connect(str(db))
    with conn:
        conn.execute(
            "CREATE TABLE seen (article_id TEXT PRIMARY KEY, url TEXT NOT NULL, site_name TEXT NOT NULL, emitted_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO seen VALUES (?, ?, ?, ?)",
            ("a" * 64, "https://old.example/1", "Old", "2026-10-25T00:00:00Z"),
        )
    conn.close()

    seen = SeenStore(db)
    assert seen.contains("a" * 64)
    assert seen.lookup("a" * 64) == ("sent", 0)
    # Recording a failure does not violate legacy NOT NULL on emitted_at.
    assert seen.record_failure("b" * 64, "https://new.example/2", "New", "teaser_only", "2026-12-29T00:00:00Z", 3) == (1, False)
    assert seen.lookup("b" * 64) == ("failed", 1)
    # Existing sent record cannot be overwritten by a failure.
    assert seen.record_failure("a" * 64, "https://old.example/1", "Old", "teaser_only", "2026-12-29T00:00:00Z", 3) == (0, False)
    assert seen.lookup("a" * 64) == ("sent", 0)


def test_numbered_variant_is_not_skipped_when_base_article_only_failed(tmp_path):
    seen = SeenStore(tmp_path / "seen.db")
    seen.record_failure(article_id(SKH_POST), SKH_POST, SKH.site_name, "teaser_only", "2026-12-29T00:00:00Z", 3)
    fetcher = FakeFetcher({SKH.rss_link: RSS_SKH_PHOTO})

    _, stats = crawl_feed(SKH, fetcher, seen, max_per_feed=5, max_fail_attempts=3)
    assert fetcher.requested == [SKH.rss_link, SKH_PHOTO]
    assert stats["teaser_only"] == 1


def test_invalid_messages_are_not_recorded_as_failed(tmp_path, monkeypatch):
    import scrolit_crawler.cli as cli

    seen = SeenStore(tmp_path / "seen.db")
    monkeypatch.setattr(cli, "validation_errors", lambda m: ["broken schema"])
    fetcher = FakeFetcher({FULL.rss_link: RSS_FULL})
    messages, stats = crawl_feed(FULL, fetcher, seen, max_per_feed=1, max_fail_attempts=1)
    assert messages == [] and stats["invalid"] == 1
    assert seen.lookup(article_id("https://full.example/post?id=7")) == ("new", 0)
