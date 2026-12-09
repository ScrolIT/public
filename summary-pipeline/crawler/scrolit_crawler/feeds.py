import csv
from dataclasses import dataclass
from pathlib import Path

DEFAULT_FEEDS_PATH = Path(__file__).resolve().parents[3] / "rss-list" / "feeds.csv"


@dataclass(frozen=True)
class Feed:
    site_name: str
    rss_link: str
    language: str


def load_feeds(path: Path = DEFAULT_FEEDS_PATH) -> list[Feed]:
    """Feeds to crawl: rows of feeds.csv whose status is include."""
    with open(path, newline="", encoding="utf-8") as f:
        return [
            Feed(row["site_name"], row["rss_link"], row["language"])
            for row in csv.DictReader(f)
            if row["status"] == "include"
        ]
