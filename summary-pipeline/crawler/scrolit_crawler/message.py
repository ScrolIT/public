"""Builds v1 messages. Rules come from summary-pipeline/common/README.md."""

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import jsonschema

SCHEMA_VERSION = 1
MAX_CHARS = 80_000

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "common" / "news-crawled-message.schema.json"
_validator = jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text()))


def _is_tracking_param(pair: str) -> bool:
    key = pair.split("=", 1)[0].lower()
    return key.startswith("utm_") or key == "fbclid"


def normalize_url(url: str) -> str:
    """Lowercase scheme and host, drop the fragment and tracking parameters.

    The other query parameters keep their order and encoding, and a trailing
    slash is left as is.
    """
    parts = urlsplit(url.strip())
    query = "&".join(p for p in parts.query.split("&") if p and not _is_tracking_param(p))
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, query, ""))


def article_id(normalized_url: str) -> str:
    return hashlib.sha256(normalized_url.encode("utf-8")).hexdigest()


def utc_iso(value: datetime | time.struct_time | None) -> str | None:
    """Format as UTC ISO 8601 ending in Z. feedparser's struct_time is already UTC."""
    if value is None:
        return None
    if isinstance(value, time.struct_time):
        value = datetime(*value[:6], tzinfo=timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_content(text: str) -> dict:
    original = len(text)  # Unicode code points, as the schema requires
    truncated = original > MAX_CHARS
    text = text[:MAX_CHARS]
    return {
        "text": text,
        "char_count": len(text),
        "truncated": truncated,
        "original_char_count": original,
    }


def build_message(
    *,
    url: str,
    site_name: str,
    feed_url: str,
    title: str,
    author: str | None,
    published_at: str | None,
    crawled_at: str,
    text: str,
) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "article_id": article_id(url),
        "url": url,
        "source": {"site_name": site_name, "feed_url": feed_url},
        "title": title,
        "author": author or None,
        "published_at": published_at,
        "crawled_at": crawled_at,
        "content": build_content(text),
    }


def validation_errors(message: dict) -> list[str]:
    return [f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in _validator.iter_errors(message)]
