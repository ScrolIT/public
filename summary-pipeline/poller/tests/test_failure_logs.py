"""The JSON lines the poller logs: one poller_failure per failed receive, the
error codes, and what the metric filters of GitHub issue #87 match."""

import json
import logging
from pathlib import Path

import httpx
import pytest
from botocore.exceptions import EndpointConnectionError
from test_main import FakeSQS, FakeSummarizer, access_denied, make_poller, sqs_message
from test_summarize import FakeVerifier, fake_server

from poller import main
from poller.backend import LlamaServerBackend
from poller.errors import KnownFailure, classify_failure
from poller.logs import JsonFormatter
from poller.message import ContextLimitExceeded
from poller.verify import JevVerifier

MESSAGE_ID = sqs_message("")["MessageId"]
API_KEY = "sk-or-v1-0123456789abcdef"

# The local poller's patterns in infra/dev/runtime_errors.tf, as the fields
# each one compares.
FILTERS = {
    "paused": {"event": "poller_paused"},
    "unknown": {"event": "poller_failure", "error_code": "UNKNOWN"},
}


def matches(entry, name):
    return all(entry.get(field) == value for field, value in FILTERS[name].items())


class Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.setFormatter(JsonFormatter(secrets=[API_KEY]))
        self.lines = []

    def emit(self, record):
        self.lines.append(self.format(record))

    def events(self, name):
        return [e for e in map(json.loads, self.lines) if e["event"] == name]


@pytest.fixture
def logs():
    handler = Lines()
    logger = logging.getLogger("poller")
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    yield handler
    logger.removeHandler(handler)
    logger.setLevel(level)


@pytest.fixture(autouse=True)
def slept(monkeypatch):
    calls = []
    monkeypatch.setattr(main.time, "sleep", calls.append)
    return calls


def only_failure(logs):
    """The single poller_failure, after checking the fields every failure has."""
    [failure] = logs.events("poller_failure")
    assert logs.events("article_processed") == []
    assert failure["level"] == "ERROR"
    assert failure["timestamp"].endswith("Z")
    assert (failure["environment"], failure["service"]) == ("dev", "poller")
    assert failure["message_id"] == MESSAGE_ID
    assert failure["source_queue"] == "source-url"
    assert failure["duration_seconds"] >= 0
    assert all("\n" not in line for line in logs.lines)
    return failure


def jev(handler):
    http = httpx.Client(transport=httpx.MockTransport(handler), headers={"Authorization": f"Bearer {API_KEY}"})
    return JevVerifier(API_KEY, http=http, sleep=lambda s: None)


def jev_status(status, body="error"):
    return jev(lambda request: httpx.Response(status, text=body))


def raising(error):
    def handler(request):
        raise error

    return handler


@pytest.mark.parametrize("receive_count, delay", [(1, 30), (2, 60), (3, 120)])
def test_jev_401_is_one_auth_failure_and_still_backs_off(crawled, logs, receive_count, delay):
    sqs = FakeSQS()
    summarizer = fake_server(verifier=jev_status(401, '{"error":{"message":"API key expired","code":401}}'))
    make_poller(sqs, summarizer).handle(sqs_message(json.dumps(crawled), receive_count))

    failure = only_failure(logs)
    assert failure["stage"] == "verification"
    assert failure["error_code"] == "JEV_AUTH_FAILED"
    assert failure["http_status"] == 401
    assert failure["article_id"] == crawled["article_id"]
    assert failure["receive_count"] == receive_count
    assert failure["retry_in_seconds"] == delay
    assert "API key expired" in failure["error"]
    assert "JevAuthError" in failure["traceback"]
    assert sqs.calls == [("visibility", delay)]


@pytest.mark.parametrize(
    "verifier, code, status",
    [
        (jev_status(402), "JEV_BILLING_FAILED", 402),
        (jev_status(403), "JEV_HTTP_ERROR", 403),
        (jev_status(500), "JEV_HTTP_ERROR", 500),
        (jev_status(200, "{}"), "JEV_INVALID_RESPONSE", None),
        (jev(raising(httpx.ConnectError("refused"))), "JEV_CONNECTION_ERROR", None),
        (jev(raising(httpx.ReadTimeout("slow"))), "JEV_TIMEOUT", None),
        (FakeVerifier(error=TimeoutError("verifier deadline exceeded")), "DEADLINE_EXCEEDED", None),
        (FakeVerifier(error=RuntimeError("bug")), "UNKNOWN", None),
    ],
)
def test_other_verification_failures(crawled, logs, verifier, code, status):
    sqs = FakeSQS()
    make_poller(sqs, fake_server(verifier=verifier)).handle(sqs_message(json.dumps(crawled)))

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"], failure["http_status"]) == ("verification", code, status)
    assert sqs.calls == [("visibility", 30)]


def test_unclassified_exception_is_one_unknown(crawled, logs):
    sqs = FakeSQS()
    make_poller(sqs, FakeSummarizer(error=ZeroDivisionError("bug"))).handle(sqs_message(json.dumps(crawled)))

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"], failure["http_status"]) == ("summarize", "UNKNOWN", None)
    assert "ZeroDivisionError: bug" in failure["traceback"]
    assert sqs.calls == [("visibility", 30)]


def test_invalid_json_is_found_by_message_id(logs):
    sqs = FakeSQS()
    make_poller(sqs, FakeSummarizer()).handle(sqs_message("not json", 2))

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"]) == ("parse", "MESSAGE_JSON_INVALID")
    assert failure["article_id"] is None
    assert failure["receive_count"] == 2
    assert sqs.calls == [("visibility", 0)]


@pytest.mark.parametrize("article_id, logged", [("a" * 64, "a" * 64), ("not an id", None), (7, None), (None, None)])
def test_invalid_schema_keeps_a_readable_article_id(logs, article_id, logged):
    make_poller(FakeSQS(), FakeSummarizer()).handle(
        sqs_message(json.dumps({"schema_version": 1, "article_id": article_id}))
    )

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"]) == ("parse", "MESSAGE_SCHEMA_INVALID")
    assert failure["article_id"] == logged


def test_text_over_the_context_limit(crawled, logs):
    sqs = FakeSQS()
    make_poller(sqs, fake_server(token_count=30000)).handle(sqs_message(json.dumps(crawled)))

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"]) == ("context_limit", "CONTEXT_LIMIT_EXCEEDED")
    assert sqs.calls == [("visibility", 0)]


def test_token_count_request_failure_is_not_a_context_limit(crawled, logs):
    server = fake_server()
    server.http = httpx.Client(
        base_url="http://llm", transport=httpx.MockTransport(lambda request: httpx.Response(500))
    )
    sqs = FakeSQS()
    make_poller(sqs, server).handle(sqs_message(json.dumps(crawled)))

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"], failure["http_status"]) == ("context_limit", "LLM_HTTP_ERROR", 500)
    assert sqs.calls == [("visibility", 30)]


def http_status_error(status):
    request = httpx.Request("POST", "http://llm/v1/chat/completions")
    return httpx.HTTPStatusError("failed", request=request, response=httpx.Response(status, request=request))


@pytest.mark.parametrize(
    "error, code, status",
    [
        (http_status_error(401), "LLM_AUTH_FAILED", 401),
        (http_status_error(402), "LLM_BILLING_FAILED", 402),
        (http_status_error(503), "LLM_HTTP_ERROR", 503),
        (httpx.ReadTimeout("slow"), "LLM_TIMEOUT", None),
        (httpx.ConnectError("refused"), "LLM_CONNECTION_ERROR", None),
        (KeyError("choices"), "UNKNOWN", None),
    ],
)
def test_generation_failures_are_classified_by_the_last_attempt(crawled, logs, monkeypatch, error, code, status):
    server = fake_server()
    monkeypatch.setattr(server.backend, "complete", lambda *args, **kwargs: raising(error)(None))
    sqs = FakeSQS()
    make_poller(sqs, server).handle(sqs_message(json.dumps(crawled)))

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"], failure["http_status"]) == ("generation", code, status)
    assert sqs.calls == [("visibility", 30)]


@pytest.mark.parametrize("content, finish", [("{}", "length"), ("not json", "stop"), ("{}", "stop"), (None, "stop")])
def test_unusable_generation(crawled, logs, monkeypatch, content, finish):
    server = fake_server()
    response = {"choices": [{"finish_reason": finish, "message": {"content": content}}], "usage": {}}
    monkeypatch.setattr(server.backend, "complete", lambda *args, **kwargs: response)
    make_poller(FakeSQS(), server).handle(sqs_message(json.dumps(crawled)))

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"]) == ("generation", "GENERATION_INVALID")


def test_invalid_result(crawled, summarized, logs):
    del summarized["summary"]["key_points"]
    make_poller(FakeSQS(), FakeSummarizer(result=summarized)).handle(sqs_message(json.dumps(crawled)))

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"]) == ("result_validation", "RESULT_INVALID")


def test_failed_send(crawled, summarized, logs):
    sqs = FakeSQS()

    def send_message(**kwargs):
        raise access_denied("SendMessage")

    sqs.send_message = send_message
    make_poller(sqs, FakeSummarizer(result=summarized)).handle(sqs_message(json.dumps(crawled)))

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"]) == ("send_result", "AWS_API_ERROR")
    assert failure["aws_error_code"] == "AccessDenied"
    assert sqs.calls == [("visibility", 30)]


def test_failed_delete_is_one_failure_and_the_loop_goes_on(crawled, summarized, logs, slept):
    sqs = FakeSQS(messages=[sqs_message(json.dumps(crawled))], delete_error=access_denied("DeleteMessage"))
    make_poller(sqs, FakeSummarizer(result=summarized)).run()

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"]) == ("delete_message", "AWS_API_ERROR")
    assert failure["article_id"] == crawled["article_id"]
    assert logs.events("sqs_error") == []
    assert slept == [main.SQS_RETRY_SECONDS]


def test_failed_visibility_change_is_not_a_second_failure(crawled, logs, slept):
    sqs = FakeSQS(messages=[sqs_message(json.dumps(crawled))])

    def change_message_visibility(**kwargs):
        raise access_denied("ChangeMessageVisibility")

    sqs.change_message_visibility = change_message_visibility
    make_poller(sqs, FakeSummarizer(error=ZeroDivisionError("bug"))).run()

    assert only_failure(logs)["error_code"] == "UNKNOWN"
    [error] = logs.events("sqs_error")
    assert (error["stage"], error["message_id"]) == ("change_visibility", MESSAGE_ID)
    assert slept == [main.SQS_RETRY_SECONDS]


def test_failed_receives_are_sqs_errors_not_poller_failures(logs, slept):
    unreachable = EndpointConnectionError(endpoint_url="https://sqs.ap-northeast-2.amazonaws.com")
    make_poller(FakeSQS(receive_errors=[unreachable, access_denied("ReceiveMessage")]), FakeSummarizer()).run()

    errors = logs.events("sqs_error")
    assert [(e["level"], e["stage"], e["error_code"], e["aws_error_code"]) for e in errors] == [
        ("ERROR", "receive_message", "AWS_API_ERROR", "EndpointConnectionError"),
        ("ERROR", "receive_message", "AWS_API_ERROR", "AccessDenied"),
    ]
    assert all(e["source_queue"] == "source-url" and "message_id" not in e for e in errors)
    assert logs.events("poller_failure") == []
    assert slept == [main.SQS_RETRY_SECONDS] * 2


@pytest.mark.parametrize(
    "handler, status",
    [(lambda request: httpx.Response(503), 503), (raising(httpx.ConnectError("refused")), None)],
)
def test_failed_health_check(monkeypatch, logs, handler, status):
    http = httpx.Client(base_url="http://llm", transport=httpx.MockTransport(handler))
    sqs = FakeSQS()
    poller = make_poller(sqs, LlamaServerBackend(http=http))
    monkeypatch.setattr(main.time, "sleep", lambda seconds: poller.stop(15, None))
    poller.run()

    [event] = logs.events("health_check_failed")
    assert (event["level"], event["stage"]) == ("WARNING", "health_check")
    assert (event["error_code"], event["http_status"]) == ("MODEL_SERVER_UNHEALTHY", status)
    assert sqs.calls == []


def test_success_logs_duration_and_input_tokens(crawled, logs):
    make_poller(FakeSQS(), fake_server()).handle(sqs_message(json.dumps(crawled)))

    [event] = logs.events("article_processed")
    assert event["level"] == "INFO"
    assert event["article_id"] == crawled["article_id"]
    assert event["message_id"] == MESSAGE_ID
    assert isinstance(event["duration_seconds"], float)
    assert event["prompt_tokens"] > 0 and event["completion_tokens"] > 0
    assert event["verification_status"] == "verified"
    assert logs.events("poller_failure") == []


def test_crash_is_one_json_line(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["poller"])
    monkeypatch.setenv("LLM_BACKEND", "unknown")
    monkeypatch.delenv("POLLER_LOG_DIR", raising=False)
    root = logging.getLogger()
    before = root.handlers[:]
    root.handlers.clear()
    try:
        with pytest.raises(SystemExit) as exit_info:
            main.main()
    finally:
        root.handlers[:] = before
    assert exit_info.value.code == 1
    [line] = capsys.readouterr().err.splitlines()
    event = json.loads(line)
    assert (event["level"], event["event"], event["error_code"]) == ("CRITICAL", "poller_crashed", "UNKNOWN")


def test_jev_key_echoed_in_the_response_is_not_logged(crawled, logs):
    body = f'Authorization: Bearer {API_KEY} rejected'
    make_poller(FakeSQS(), fake_server(verifier=jev_status(401, body))).handle(sqs_message(json.dumps(crawled)))

    assert only_failure(logs)["error_code"] == "JEV_AUTH_FAILED"
    assert all(API_KEY not in line and "0123456789abcdef" not in line for line in logs.lines)


def test_metric_filter_patterns_are_exclusive(crawled, summarized, logs):
    body = json.dumps(crawled)
    for summarizer in (
        fake_server(verifier=jev_status(401)),
        FakeSummarizer(error=ZeroDivisionError("bug")),
        fake_server(verifier=jev_status(500)),
        FakeSummarizer(error=ContextLimitExceeded("too long")),
        # Text that names the event must not count.
        FakeSummarizer(error=ZeroDivisionError('"event": "poller_paused"')),
        fake_server(),
    ):
        make_poller(FakeSQS(), summarizer).handle(sqs_message(body))
    resumed = make_poller(FakeSQS(), fake_server(verifier=jev_status(401)))
    resumed.handle(sqs_message(body))
    resumed.summarizer = FakeSummarizer(result=summarized)
    resumed.handle(sqs_message(body))

    entries = [json.loads(line) for line in logs.lines]
    paused, unknown = ([e for e in entries if matches(e, name)] for name in ("paused", "unknown"))
    assert [(e["event"], e["error_code"]) for e in paused] == [("poller_paused", "JEV_AUTH_FAILED")] * 2
    assert len(unknown) == 2 and all("ZeroDivisionError" in e["error"] for e in unknown)
    assert len(logs.events("poller_failure")) == 6
    assert len(logs.events("poller_resumed")) == 1


def test_filter_patterns_match_the_terraform():
    """The conditions above, written out in CloudWatch's syntax, are in the .tf file."""
    terraform = (Path(__file__).resolve().parents[3] / "infra/dev/runtime_errors.tf").read_text(encoding="utf-8")
    for fields in FILTERS.values():
        condition = " && ".join(f'$.{field} = \\"{value}\\"' for field, value in fields.items())
        assert f'"{{ {condition} }}"' in terraform


def all_codes(cls=KnownFailure):
    return {cls.error_code}.union(*(all_codes(c) for c in cls.__subclasses__()))


def test_known_failures_all_have_their_own_code():
    codes = all_codes() - {"UNKNOWN"}
    assert {"JEV_AUTH_FAILED", "JEV_BILLING_FAILED"} <= codes and "CONTEXT_LIMIT_EXCEEDED" in codes
    assert all(code == code.upper() for code in codes)
    assert classify_failure(ValueError("x"), "parse").error_code == "UNKNOWN"
