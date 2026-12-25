"""Stops the poller from receiving while every article fails.

Going on would move the whole queue to the DLQ. The state is kept in memory
only: restarting the poller, which a new key or a new version needs anyway,
starts it closed.
"""

import logging
import time

from .logs import log_event

log = logging.getLogger("poller")

# A refused key or credit says nothing about the article and does not pass by
# itself, so the first one is enough.
IMMEDIATE_ERROR_CODES = frozenset(
    {"JEV_AUTH_FAILED", "LLM_AUTH_FAILED", "JEV_BILLING_FAILED", "LLM_BILLING_FAILED"}
)

# Any other failure, whatever its code, opens the breaker once this many
# different messages have failed in a row. Bad messages count too: the crawler
# and the poller may disagree on the format. Receives would not do as a count,
# since two bad messages retried without delay make six.
MAX_FAILED_MESSAGES = 6

INITIAL_PAUSE_SECONDS = 5 * 60
MAX_PAUSE_SECONDS = 60 * 60

# The poller-paused alarm in infra/dev/runtime_errors.tf looks back 30 minutes,
# so poller_paused has to repeat well within that to keep it in ALARM.
HEARTBEAT_SECONDS = 5 * 60


class CircuitBreaker:
    """Closed until articles keep failing, then open until one succeeds.

    While open, one article is let through after each pause as a probe.
    """

    def __init__(self, monotonic=time.monotonic):
        self._monotonic = monotonic
        # The latest failure while open; None while closed.
        self.failure = None
        # The messages that failed since the last success, until it opens.
        self._failed_messages = set()
        self.pause_seconds = 0
        self._opened_at = self._probe_at = self._heartbeat_at = 0.0

    @property
    def is_open(self):
        return self.failure is not None

    def seconds_until_probe(self):
        return max(0.0, self._probe_at - self._monotonic())

    def record_failure(self, failure, message_id):
        """Take the outcome of a received message that failed (errors.Failure)."""
        now = self._monotonic()
        if self.is_open:
            self.pause_seconds = min(self.pause_seconds * 2, MAX_PAUSE_SECONDS)
        else:
            self._failed_messages.add(message_id)
            if failure.error_code not in IMMEDIATE_ERROR_CODES and len(self._failed_messages) < MAX_FAILED_MESSAGES:
                return
            self.pause_seconds = INITIAL_PAUSE_SECONDS
            self._opened_at = now
        self.failure = failure
        self._probe_at = now + self.pause_seconds
        self._heartbeat_at = now
        self.heartbeat()

    def record_success(self):
        self._failed_messages.clear()
        if not self.is_open:
            return
        log_event(
            log, logging.INFO, "poller_resumed", "an article succeeded, receiving again",
            stage=self.failure.stage,
            error_code=self.failure.error_code,
            http_status=self.failure.http_status,
            paused_seconds=round(self._monotonic() - self._opened_at, 3),
        )
        self.failure = None

    def heartbeat(self):
        """Log poller_paused if it is due."""
        now = self._monotonic()
        if not self.is_open or now < self._heartbeat_at:
            return
        # Stay on the five-minute grid: every pause is a multiple of it, so
        # the last line comes right before the probe, which can take long.
        self._heartbeat_at += HEARTBEAT_SECONDS * ((now - self._heartbeat_at) // HEARTBEAT_SECONDS + 1)
        wait = round(self.seconds_until_probe())
        when = f"in {wait} s" if wait else "now"
        log_event(
            log, logging.WARNING, "poller_paused",
            f"articles keep failing, last with {self.failure.error_code}; trying one article {when}",
            stage=self.failure.stage,
            error_code=self.failure.error_code,
            http_status=self.failure.http_status,
            next_probe_in_seconds=wait,
        )
