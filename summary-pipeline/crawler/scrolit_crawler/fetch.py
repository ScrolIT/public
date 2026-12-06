"""HTTP fetching that follows robots.txt and spaces out requests per host."""

import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

USER_AGENT = "Mozilla/5.0 (compatible; ScrollITCrawler/0.1; +https://scroll-it.site)"
ROBOTS_NAME = "ScrollITCrawler"  # the token robots.txt rules are matched against
TIMEOUT_SECONDS = 20
MAX_BYTES = 5_000_000
# Statuses that usually mean the site refuses this client rather than lacks the
# page. They cannot tell an IP block from a User-Agent block; comparing with a
# run from outside AWS can.
BLOCKED_STATUSES = frozenset({401, 403, 429, 451})


class FetchError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status  # HTTP status, or None when no response came back

    @property
    def blocked(self) -> bool:
        return self.status in BLOCKED_STATUSES


@dataclass(frozen=True)
class Page:
    url: str  # after redirects
    content: bytes


class Fetcher:
    def __init__(self, min_interval: float = 1.0):
        self.min_interval = min_interval
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self._robots: dict[str, RobotFileParser | None] = {}
        self._host_locks: dict[str, threading.Lock] = {}
        self._last_request: dict[str, float] = {}
        self._lock = threading.Lock()

    def _host_lock(self, host: str) -> threading.Lock:
        with self._lock:
            return self._host_locks.setdefault(host, threading.Lock())

    def _wait_turn(self, host: str) -> None:
        # Called with the host lock held, so requests to one host never overlap.
        wait = self._last_request.get(host, 0) + self.min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last_request[host] = time.monotonic()

    def _allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            parser = RobotFileParser()
            try:
                resp = self.session.get(f"{origin}/robots.txt", timeout=TIMEOUT_SECONDS)
            except requests.RequestException:
                resp = None
            if resp is None or resp.status_code >= 500:
                # robots.txt itself is unreachable; treat as allowed, like most crawlers.
                parser = None
            elif resp.status_code >= 400:
                parser.allow_all = True
            else:
                parser.parse(resp.text.splitlines())
            self._robots[origin] = parser
        parser = self._robots[origin]
        return parser is None or parser.can_fetch(ROBOTS_NAME, url)

    def get(self, url: str) -> Page:
        host = urlsplit(url).netloc.lower()
        with self._host_lock(host):
            if not self._allowed(url):
                raise FetchError(f"robots.txt disallows {url}")
            self._wait_turn(host)
            try:
                with self.session.get(url, timeout=TIMEOUT_SECONDS, stream=True) as resp:
                    if resp.status_code >= 400:
                        raise FetchError(f"HTTP {resp.status_code} for {url}", resp.status_code)
                    chunks, size = [], 0
                    for chunk in resp.iter_content(64 * 1024):
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise FetchError(f"response over {MAX_BYTES} bytes for {url}")
                        chunks.append(chunk)
                    return Page(url=resp.url, content=b"".join(chunks))
            except requests.RequestException as e:
                raise FetchError(f"{type(e).__name__}: {e}") from e
