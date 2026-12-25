"""Remembers which articles were already emitted so they are not fetched again.

This only saves requests. Whatever stores the summaries still drops duplicate
article_ids itself, because this file can be lost and the queue can deliver a
message twice.
"""

import sqlite3
import threading
from pathlib import Path


class SeenStore:
    def __init__(self, path: Path | str):
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen (
                    article_id TEXT PRIMARY KEY,
                    url        TEXT NOT NULL,
                    site_name  TEXT NOT NULL,
                    emitted_at TEXT NOT NULL
                )
                """
            )

    def contains(self, article_id: str) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM seen WHERE article_id = ?", (article_id,)).fetchone()
        return row is not None

    def add(self, article_id: str, url: str, site_name: str, emitted_at: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR IGNORE INTO seen VALUES (?, ?, ?, ?)",
                (article_id, url, site_name, emitted_at),
            )

    def close(self) -> None:
        self._conn.close()
