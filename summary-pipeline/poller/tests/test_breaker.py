"""The circuit breaker: when the poller stops receiving, and what it logs meanwhile.

The clock is fake and moves only when the poller sleeps or an article is handled.
"""

import itertools
import json

import pytest
from test_failure_logs import http_status_error, jev_status, logs, raising  # noqa: F401
from test_main import FakeSummarizer, access_denied, sqs_message
from test_summarize import fake_server

from poller import main
from poller.breaker import HEARTBEAT_SECONDS, INITIAL_PAUSE_SECONDS, MAX_PAUSE_SECONDS, CircuitBreaker
from poller.errors import Failure, JevAuthError, JevBillingError, JevHTTPError, ModelServerUnhealthy
from poller.main import Poller
from poller.message import ContextLimitExceeded, InvalidMessage

MINUTE = 60
AUTH = JevAuthError(401, "API key expired")


class Clock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class Queue:
    """Always has another article until stop_after receives or stop_at seconds.

    ids are the message IDs in order, by default a new one for each receive.
    """

    def __init__(self, clock, body, stop_after=None, stop_at=None, ids=None):
        self.clock, self.body = clock, body
        self.ids = iter(ids or itertools.count())
        self.stop_after, self.stop_at = stop_after, stop_at
        self.received_at = []
        self.empty_until = 0

    def receive_message(self, **kwargs):
        assert kwargs["MaxNumberOfMessages"] == 1
        if self.clock.now < self.empty_until:
            self.clock.now += kwargs["WaitTimeSeconds"]
            return {}
        self.received_at.append(self.clock.now)
        if self.stop_after and len(self.received_at) >= self.stop_after:
            self.poller.stopping = True
        return {"Messages": [{**sqs_message(self.body), "MessageId": f"msg-{next(self.ids)}"}]}

    def send_message(self, **kwargs):
        pass

    delete_message = change_message_visibility = send_message


class Outcomes(FakeSummarizer):
    """Each article ends with the next error, or succeeds on None. The last one repeats."""

    def __init__(self, result, *errors):
        super().__init__(result=result)
        self.errors = list(errors)

    def summarize(self, article):
        self.error = self.errors.pop(0) if len(self.errors) > 1 else self.errors[0]
        return super().summarize(article)


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(main.time, "sleep", clock.sleep)
    return clock


@pytest.fixture
def run(clock, crawled, summarized):
    def run(*errors, summarizer=None, prepare=None, body=None, **options):
        queue = Queue(clock, json.dumps(crawled) if body is None else body, **options)
        poller = Poller(queue, "source-url", "result-url", summarizer or Outcomes(summarized, *errors))
        poller.breaker = CircuitBreaker(monotonic=clock.monotonic)
        queue.poller = poller
        if prepare:
            prepare(queue, poller)
        if queue.stop_at:
            tick = clock.sleep

            def sleep(seconds):
                tick(seconds)
                if clock.now >= queue.stop_at:
                    poller.stop(15, None)

            main.time.sleep = sleep  # undone by the clock fixture's monkeypatch
        poller.run()
        return queue

    return run


def minutes(times):
    return [t / MINUTE for t in times]


def generation(monkeypatch, status):
    server = fake_server()
    monkeypatch.setattr(server.backend, "complete", lambda *args, **kwargs: raising(http_status_error(status))(None))
    return server


@pytest.mark.parametrize(
    "side, status, code",
    [
        ("generation", 401, "LLM_AUTH_FAILED"),
        ("generation", 402, "LLM_BILLING_FAILED"),
        ("verification", 401, "JEV_AUTH_FAILED"),
        ("verification", 402, "JEV_BILLING_FAILED"),
    ],
)
def test_opens_on_the_first_refusal(run, logs, monkeypatch, side, status, code):  # noqa: F811
    server = generation(monkeypatch, status) if side == "generation" else fake_server(verifier=jev_status(status))
    queue = run(summarizer=server, stop_at=INITIAL_PAUSE_SECONDS - 1)

    assert queue.received_at == [0]
    [failure] = logs.events("poller_failure")
    [paused] = logs.events("poller_paused")
    for event in (failure, paused):
        assert (event["stage"], event["error_code"], event["http_status"]) == (side, code, status)
    assert (paused["level"], paused["next_probe_in_seconds"]) == ("WARNING", INITIAL_PAUSE_SECONDS)


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("deadline"),
        ZeroDivisionError("bug"),
        JevHTTPError(403, "key limit"),
        JevHTTPError(429, "slow down"),
        ContextLimitExceeded("too long"),
    ],
)
def test_opens_when_the_sixth_message_in_a_row_fails(run, logs, error):  # noqa: F811
    queue = run(error, stop_after=7)

    assert minutes(queue.received_at) == [0, 0, 0, 0, 0, 0, 5]
    assert logs.events("poller_paused")[0]["next_probe_in_seconds"] == INITIAL_PAUSE_SECONDS


def test_five_failed_messages_do_not_open(run, logs):  # noqa: F811
    run(TimeoutError("deadline"), stop_after=5)

    assert len(logs.events("poller_failure")) == 5
    assert logs.events("poller_paused") == []


@pytest.mark.parametrize(
    "body, code", [("not json", "MESSAGE_JSON_INVALID"), ('{"schema_version": 2}', "MESSAGE_SCHEMA_INVALID")]
)
def test_bad_messages_count(run, logs, body, code):  # noqa: F811
    queue = run(None, body=body, stop_after=7)

    assert minutes(queue.received_at) == [0, 0, 0, 0, 0, 0, 5]
    assert logs.events("poller_paused")[0]["error_code"] == code


def test_repeated_failures_of_the_same_messages_count_once(run, logs):  # noqa: F811
    run(None, body="not json", ids=[1, 2, 3, 4, 5] * 3, stop_after=15)

    assert len(logs.events("poller_failure")) == 15
    assert logs.events("poller_paused") == []


def test_different_error_codes_count_together(run, logs):  # noqa: F811
    errors = [TimeoutError("deadline"), ZeroDivisionError("bug"), JevHTTPError(503, "down")]
    queue = run(*errors, *errors, stop_after=7)

    assert minutes(queue.received_at) == [0, 0, 0, 0, 0, 0, 5]
    # The latest failure is the one logged.
    assert logs.events("poller_paused")[0]["error_code"] == "JEV_HTTP_ERROR"


def test_a_success_in_between_starts_the_count_again(run, logs):  # noqa: F811
    down = TimeoutError("deadline")
    queue = run(*[down] * 5, None, down, stop_after=13)

    # Five failures, a success, then six more before the pause.
    assert minutes(queue.received_at) == [0] * 12 + [5]


def test_the_count_starts_again_after_a_pause(run, logs):  # noqa: F811
    down = TimeoutError("deadline")
    queue = run(*[down] * 6, None, down, stop_after=14)

    assert minutes(queue.received_at) == [0] * 6 + [5] * 7 + [10]


def test_a_refusal_opens_at_once_after_other_failures(run):
    queue = run(TimeoutError("deadline"), AUTH, stop_after=3)

    assert minutes(queue.received_at) == [0, 0, 5]


def test_pause_doubles_up_to_the_cap_with_one_probe_each(run, logs):  # noqa: F811
    queue = run(AUTH, stop_after=8)

    assert minutes(queue.received_at) == [0, 5, 15, 35, 75, 135, 195, 255]
    assert len(logs.events("poller_failure")) == 8
    assert logs.events("poller_resumed") == []


def test_a_day_with_a_bad_key_costs_few_receives(run):
    queue = run(AUTH, stop_at=24 * 60 * MINUTE)

    # maxReceiveCount is 3, so at most 9 articles can reach the DLQ.
    assert len(queue.received_at) == 27


def test_success_closes_and_resets_the_pause(run, logs):  # noqa: F811
    queue = run(AUTH, AUTH, None, None, AUTH, None, stop_after=6)

    # Probes at 5 and 15 minutes; the second succeeds and the next two articles
    # follow at once. The later refusal starts again from five minutes.
    assert minutes(queue.received_at) == [0, 5, 15, 15, 15, 20]
    resumed = logs.events("poller_resumed")
    assert [(e["level"], e["error_code"], e["paused_seconds"]) for e in resumed] == [
        ("INFO", "JEV_AUTH_FAILED", 15 * MINUTE),
        ("INFO", "JEV_AUTH_FAILED", 5 * MINUTE),
    ]
    assert len(logs.events("article_processed")) == 3


def test_any_failed_probe_doubles_the_pause(run, logs):  # noqa: F811
    errors = [AUTH, TimeoutError("deadline"), InvalidMessage("bad"), JevBillingError(402, "no credit")]
    queue = run(*errors, stop_after=5)

    assert minutes(queue.received_at) == [0, 5, 15, 35, 75]
    codes = [code for code, _ in itertools.groupby(e["error_code"] for e in logs.events("poller_paused"))]
    assert codes == ["JEV_AUTH_FAILED", "DEADLINE_EXCEEDED", "MESSAGE_SCHEMA_INVALID", "JEV_BILLING_FAILED"]


def test_heartbeat_every_five_minutes(run, logs, monkeypatch, clock):  # noqa: F811
    beats = []
    log_event = main.log_event

    def record(logger, level, event, message, **fields):
        if event == "poller_paused":
            beats.append((clock.now / MINUTE, fields["next_probe_in_seconds"] / MINUTE))
        log_event(logger, level, event, message, **fields)

    monkeypatch.setattr("poller.breaker.log_event", record)
    run(AUTH, stop_after=4)

    # One line on opening, one per five minutes, and one right before and
    # after each probe.
    assert beats == [
        (0, 5), (5, 0),
        (5, 10), (10, 5), (15, 0),
        (15, 20), (20, 15), (25, 10), (30, 5), (35, 0),
        (35, 40),
    ]  # fmt: skip
    # Not one of them counts as a failed receive.
    assert len(logs.events("poller_failure")) == 4


def test_heartbeat_goes_on_while_there_is_nothing_to_probe_with(run, logs):  # noqa: F811
    def prepare(queue, poller):
        queue.empty_until = 0
        handle = poller.handle

        def handle_then_empty(message):
            handle(message)
            queue.empty_until = 60 * MINUTE

        poller.handle = handle_then_empty

    queue = run(AUTH, None, stop_after=2, prepare=prepare)

    assert minutes(queue.received_at) == [0, 60]
    # On opening, then at 5, 10, ..., 60 minutes.
    assert len(logs.events("poller_paused")) == 13
    assert len(logs.events("poller_resumed")) == 1


def test_probe_waits_for_the_model_server(run, logs, summarized):  # noqa: F811
    summarizer = Outcomes(summarized, AUTH, None)

    def prepare(queue, poller):
        def check_health():
            if 0 < queue.clock.now < 20 * MINUTE:
                raise ModelServerUnhealthy("/health answered HTTP 503", 503)

        summarizer.check_health = check_health

    queue = run(summarizer=summarizer, stop_after=2, prepare=prepare)

    assert minutes(queue.received_at) == [0, 20]
    assert len(logs.events("poller_paused")) == 5


def test_opens_even_if_the_retry_delay_cannot_be_set(run, logs):  # noqa: F811
    def prepare(queue, poller):
        def change_message_visibility(**kwargs):
            raise access_denied("ChangeMessageVisibility")

        queue.change_message_visibility = change_message_visibility

    queue = run(AUTH, stop_at=4 * MINUTE, prepare=prepare)

    assert queue.received_at == [0]
    assert len(logs.events("poller_failure")) == 1


def test_sigterm_during_a_pause_stops_within_one_sleep(run, clock):
    # Real sleeps are not cut short by a signal, so each one has to be short.
    queue = run(AUTH, stop_at=100)

    assert queue.received_at == [0]
    assert clock.now == 100
    assert max(clock.slept) <= main.PAUSE_POLL_SECONDS <= 5


def test_heartbeat_keeps_up_after_a_long_probe(logs):  # noqa: F811
    clock = Clock()
    breaker = CircuitBreaker(monotonic=clock.monotonic)
    breaker.record_failure(Failure("verification", "JEV_AUTH_FAILED", 401), "msg-1")
    clock.now = 3.5 * HEARTBEAT_SECONDS
    breaker.heartbeat()
    breaker.heartbeat()
    assert len(logs.events("poller_paused")) == 2  # opening and one, no backlog
    clock.now = 4 * HEARTBEAT_SECONDS
    breaker.heartbeat()
    assert len(logs.events("poller_paused")) == 3
    assert MAX_PAUSE_SECONDS % HEARTBEAT_SECONDS == INITIAL_PAUSE_SECONDS % HEARTBEAT_SECONDS == 0
