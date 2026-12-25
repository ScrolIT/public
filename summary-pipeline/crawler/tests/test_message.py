import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scrolit_crawler.message import (
    MAX_CHARS,
    article_id,
    build_content,
    build_message,
    normalize_url,
    utc_iso,
    validation_errors,
)

EXAMPLES = Path(__file__).resolve().parents[2] / "common" / "examples"


def test_normalize_lowercases_scheme_and_host_only():
    assert normalize_url("HTTPS://Blog.Example.COM/Some/Path") == "https://blog.example.com/Some/Path"


def test_normalize_drops_fragment_and_tracking_params_keeping_order():
    url = "https://a.com/p?b=2&utm_source=rss&a=1&fbclid=xyz&UTM_medium=x#section"
    assert normalize_url(url) == "https://a.com/p?b=2&a=1"


def test_normalize_keeps_trailing_slash_and_encoding():
    assert normalize_url("https://a.com/p/") == "https://a.com/p/"
    assert normalize_url("https://a.com/p") == "https://a.com/p"
    assert normalize_url("https://a.com/%ED%95%9C?q=%20x") == "https://a.com/%ED%95%9C?q=%20x"


def test_normalize_removes_empty_query():
    assert normalize_url("https://a.com/p?utm_source=rss") == "https://a.com/p"


def test_article_id_matches_schema_example():
    example = json.loads((EXAMPLES / "news-crawled.json").read_text())
    assert article_id(example["url"]) == example["article_id"]


def test_utc_iso_converts_offsets_and_struct_time():
    kst = timezone(timedelta(hours=9))
    assert utc_iso(datetime(2026, 10, 25, 9, 0, tzinfo=kst)) == "2026-10-25T00:00:00Z"
    assert utc_iso(time.struct_time((2026, 10, 25, 3, 4, 5, 0, 0, 0))) == "2026-10-25T03:04:05Z"
    assert utc_iso(None) is None


def test_content_under_limit_is_untouched():
    c = build_content("가" * 10)
    assert c == {"text": "가" * 10, "char_count": 10, "truncated": False, "original_char_count": 10}


def test_content_over_limit_is_cut_by_code_points():
    c = build_content("😀" * (MAX_CHARS + 5))
    assert c["char_count"] == MAX_CHARS
    assert c["truncated"] is True
    assert c["original_char_count"] == MAX_CHARS + 5


def _message(**overrides):
    fields = dict(
        url="https://a.com/p",
        site_name="A",
        feed_url="https://a.com/feed",
        title="T",
        author=None,
        published_at=None,
        crawled_at="2026-10-25T00:00:00Z",
        text="body",
    )
    fields.update(overrides)
    return build_message(**fields)


def test_built_messages_pass_the_schema():
    assert validation_errors(_message()) == []
    assert validation_errors(_message(text="x" * (MAX_CHARS + 1), author="Kim")) == []


def test_schema_examples_pass():
    for path in EXAMPLES.glob("news-crawled*.json"):
        example = json.loads(path.read_text())
        if not example["content"]["truncated"]:  # the truncated example shortens text on purpose
            assert validation_errors(example) == [], path.name


def test_schema_rejects_empty_title():
    message = _message()
    message["title"] = ""
    assert validation_errors(message)
