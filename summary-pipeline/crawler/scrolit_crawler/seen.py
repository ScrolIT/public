"""Remembers emitted articles and failed crawl attempts so they are not fetched again.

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
                    article_id     TEXT PRIMARY KEY,
                    url            TEXT NOT NULL,
                    site_name      TEXT NOT NULL,
                    emitted_at     TEXT NOT NULL DEFAULT '',
                    status         TEXT NOT NULL DEFAULT 'sent',
                    fail_count     INTEGER NOT NULL DEFAULT 0,
                    last_reason    TEXT,
                    last_failed_at TEXT
                )
                """
            )
            self._migrate()

    def _migrate(self) -> None:
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(seen)").fetchall()}
        migrations = (
            ("status", "ALTER TABLE seen ADD COLUMN status TEXT NOT NULL DEFAULT 'sent'"),
            ("fail_count", "ALTER TABLE seen ADD COLUMN fail_count INTEGER NOT NULL DEFAULT 0"),
            ("last_reason", "ALTER TABLE seen ADD COLUMN last_reason TEXT"),
            ("last_failed_at", "ALTER TABLE seen ADD COLUMN last_failed_at TEXT"),
        )
        for col, sql in migrations:
            if col not in columns:
                self._conn.execute(sql)

    def lookup(self, article_id: str) -> tuple[str, int]:
        """Returns (status, fail_count) where status is 'new', 'sent', 'failed' or 'abandoned'."""
        with self._lock:
            row = self._conn.execute(
                "SELECT status, fail_count FROM seen WHERE article_id = ?",
                (article_id,),
            ).fetchone()
        if row is None:
            return "new", 0
        return row[0], int(row[1])

    def contains(self, article_id: str) -> bool:
        return self.lookup(article_id)[0] == "sent"

    def add(self, article_id: str, url: str, site_name: str, emitted_at: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO seen (
                    article_id, url, site_name, emitted_at, status, fail_count, last_reason, last_failed_at
                )
                VALUES (?, ?, ?, ?, 'sent', 0, NULL, NULL)
                ON CONFLICT(article_id) DO UPDATE SET
                    url            = excluded.url,
                    site_name      = excluded.site_name,
                    emitted_at     = excluded.emitted_at,
                    status         = 'sent',
                    fail_count     = 0,
                    last_reason    = NULL,
                    last_failed_at = NULL
                WHERE seen.status != 'sent'
                """,
                (article_id, url, site_name, emitted_at),
            )

    def record_failure(
        self,
        article_id: str,
        url: str,
        site_name: str,
        reason: str,
        failed_at: str,
        max_attempts: int,
        *,
        current_count: int | None = None,
    ) -> tuple[int, bool]:
        """Increments the failure count and returns (new_count, abandoned)."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT status, fail_count FROM seen WHERE article_id = ?",
                (article_id,),
            ).fetchone()
            if row is not None and row[0] == "sent":
                return 0, False
            base = int(row[1]) if row is not None else 0
            new_count = base + 1
            abandoned = new_count >= max_attempts
            status = "abandoned" if abandoned else "failed"
            self._conn.execute(
                """
                INSERT INTO seen (
                    article_id, url, site_name, emitted_at, status, fail_count, last_reason, last_failed_at
                )
                VALUES (?, ?, ?, '', ?, ?, ?, ?)
                ON CONFLICT(article_id) DO UPDATE SET
                    url            = excluded.url,
                    site_name      = excluded.site_name,
                    status         = excluded.status,
                    fail_count     = excluded.fail_count,
                    last_reason    = excluded.last_reason,
                    last_failed_at = excluded.last_failed_at
                WHERE seen.status != 'sent'
                """,
                (article_id, url, site_name, status, new_count, reason, failed_at),
            )
            return new_count, abandoned

    def close(self) -> None:
        self._conn.close()
