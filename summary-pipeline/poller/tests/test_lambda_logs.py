"""The JSON lines the summarizer Lambda logs: one summarizer_failure per failed
record, and what the metric filters in infra/dev/runtime_errors.tf match."""

import json
import logging

import httpx
import pytest
from test_failure_logs import API_KEY, FILTERS as POLLER_FILTERS, jev_status, matches
from test_lambda_handler import FakeContext, FakeSQS, FakeSummarizer
from test_summarize import FakeVerifier, fake_server

from poller import lambda_handler
from poller.backend import OpenRouterBackend
from poller.logs import configure_lambda_logging
from poller.message import ContextLimitExceeded
from poller.summarize import Summarizer

QUEUE_ARN = "arn:aws:sqs:ap-northeast-2:000000000000:scrolit-dev-news-crawled"

# The conditions of the Lambda's patterns in infra/dev/runtime_errors.tf. The
# local poller's are in test_failure_logs.py.
FILTERS = {
    "summarizer_generation_auth": ("summarizer_failure", "LLM_AUTH_FAILED"),
    "summarizer_verification_auth": ("summarizer_failure", "JEV_AUTH_FAILED"),
}


class RuntimeHandler(logging.Handler):
    """Like awslambdaric's LambdaLoggerHandler: writes the formatted record as
    is, with no newline of its own, and sets the request ID in a filter."""

    def __init__(self):
        super().__init__()
        self.output = ""
        self.addFilter(self.add_request_id)

    @staticmethod
    def add_request_id(record):
        record.aws_request_id = "req-1"
        return True

    def emit(self, record):
        self.output += self.format(record)

    @property
    def entries(self):
        return [json.loads(line) for line in self.output.splitlines()]

    def events(self, name):
        return [e for e in self.entries if e["event"] == name]


@pytest.fixture
def logs(monkeypatch):
    handler = RuntimeHandler()
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [handler])
    monkeypatch.setattr(lambda_handler, "_formatter", configure_lambda_logging("summarizer"))
    return handler


@pytest.fixture
def invoke(crawled, monkeypatch):
    def run(summarizer, body=None, receive_count=1, sqs=None):
        sqs = sqs or FakeSQS()
        monkeypatch.setenv("SUMMARIZED_QUEUE_URL", "result-url")
        monkeypatch.setattr(lambda_handler, "_get_sqs", lambda: sqs)
        monkeypatch.setattr(lambda_handler, "_get_summarizer", lambda: summarizer)
        monkeypatch.setattr(lambda_handler, "_get_writers", lambda s: (None, None))
        record = {
            "messageId": "msg-1",
            "body": json.dumps(crawled) if body is None else body,
            "attributes": {"ApproximateReceiveCount": str(receive_count)},
            "eventSourceARN": QUEUE_ARN,
        }
        return lambda_handler.handler({"Records": [record]}, FakeContext())

    return run


FAILED = {"batchItemFailures": [{"itemIdentifier": "msg-1"}]}


def openrouter(status, body="error"):
    """A Summarizer on the real OpenRouter backend, whose API answers status."""
    http = httpx.Client(
        base_url="https://openrouter.test/api",
        headers={"Authorization": f"Bearer {API_KEY}"},
        transport=httpx.MockTransport(lambda request: httpx.Response(status, text=body)),
    )
    backend = OpenRouterBackend(None, http=http, sleep=lambda s: None)
    return Summarizer(backend=backend, verifier=FakeVerifier())


def only_failure(logs):
    """The single summarizer_failure, after checking the fields every failure has."""
    [failure] = logs.events("summarizer_failure")
    assert logs.events("article_processed") == []
    assert failure["level"] == "ERROR"
    assert (failure["environment"], failure["service"]) == ("dev", "summarizer")
    assert (failure["message_id"], failure["source_queue"]) == ("msg-1", "scrolit-dev-news-crawled")
    assert failure["request_id"] == "req-1"
    assert failure["duration_seconds"] >= 0
    # Not a single account ID, and nothing outside the JSON lines.
    assert "000000000000" not in logs.output and logs.output.endswith("}\n")
    return failure


@pytest.mark.parametrize("receive_count", [1, 3])
def test_generation_401_is_one_llm_auth_failure(crawled, logs, invoke, receive_count):
    assert invoke(openrouter(401), receive_count=receive_count) == FAILED

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"], failure["http_status"]) == ("generation", "LLM_AUTH_FAILED", 401)
    assert failure["article_id"] == crawled["article_id"]
    assert failure["receive_count"] == receive_count


def test_verification_401_is_one_jev_auth_failure(crawled, logs, invoke):
    assert invoke(fake_server(verifier=jev_status(401, "API key expired"))) == FAILED

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"], failure["http_status"]) == ("verification", "JEV_AUTH_FAILED", 401)
    assert failure["article_id"] == crawled["article_id"]
    assert "API key expired" in failure["error"]


@pytest.mark.parametrize(
    "summarizer, stage, code, status",
    [
        (openrouter(402), "generation", "LLM_BILLING_FAILED", 402),
        (fake_server(verifier=jev_status(402)), "verification", "JEV_BILLING_FAILED", 402),
        (fake_server(verifier=jev_status(500)), "verification", "JEV_HTTP_ERROR", 500),
        # Reported to SQS without any log line before.
        (FakeSummarizer(error=ContextLimitExceeded("too long")), "summarize", "CONTEXT_LIMIT_EXCEEDED", None),
        (FakeSummarizer(error=ZeroDivisionError("bug")), "summarize", "UNKNOWN", None),
    ],
)
def test_other_failures(crawled, logs, invoke, summarizer, stage, code, status):
    assert invoke(summarizer) == FAILED

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"], failure["http_status"]) == (stage, code, status)
    assert failure["article_id"] == crawled["article_id"]


def test_failed_send(summarized, logs, invoke):
    assert invoke(FakeSummarizer(result=summarized), sqs=FakeSQS(fail_send=True)) == FAILED
    assert only_failure(logs)["stage"] == "send_result"


@pytest.mark.parametrize(
    "body, code, article_id",
    [
        ("not json", "MESSAGE_JSON_INVALID", None),
        (json.dumps({"schema_version": 1, "article_id": "a" * 64}), "MESSAGE_SCHEMA_INVALID", "a" * 64),
    ],
)
def test_invalid_message(logs, invoke, body, code, article_id):
    assert invoke(FakeSummarizer(), body=body) == FAILED

    failure = only_failure(logs)
    assert (failure["stage"], failure["error_code"]) == ("parse", code)
    assert failure["article_id"] == article_id


def test_success(crawled, logs, invoke):
    assert invoke(fake_server()) == {"batchItemFailures": []}

    [event] = logs.events("article_processed")
    assert (event["level"], event["service"], event["message_id"]) == ("INFO", "summarizer", "msg-1")
    assert event["article_id"] == crawled["article_id"]
    assert event["prompt_tokens"] > 0 and event["completion_tokens"] > 0
    assert event["verification_status"] == "verified"
    assert logs.events("summarizer_failure") == []


def test_credentials_are_not_logged(logs, invoke, monkeypatch):
    # A key only known from SSM and in no recognizable format.
    class SSM:
        def get_parameter(self, **kwargs):
            return {"Parameter": {"Value": "plain-ssm-value"}}

    monkeypatch.setenv("OPENROUTER_API_KEY_PARAMETER", "/param")
    monkeypatch.setattr(lambda_handler, "_api_key", None)
    monkeypatch.setattr(lambda_handler.boto3, "client", lambda name: SSM())
    lambda_handler._resolve_openrouter_api_key()

    body = f"key plain-ssm-value rejected; Authorization: Bearer {API_KEY}"
    invoke(fake_server(verifier=jev_status(401, body)))

    assert only_failure(logs)["error_code"] == "JEV_AUTH_FAILED"
    assert "[REDACTED]" in logs.output
    assert "plain-ssm-value" not in logs.output and API_KEY not in logs.output


def test_metric_filter_patterns_are_exclusive(logs, invoke):
    for summarizer in (
        openrouter(401),
        fake_server(verifier=jev_status(401)),
        openrouter(402),
        FakeSummarizer(error=ZeroDivisionError('"error_code": "JEV_AUTH_FAILED"')),
        fake_server(),
    ):
        invoke(summarizer)

    matched = {
        name: sum((e["event"], e.get("error_code")) == wanted for e in logs.entries)
        for name, wanted in FILTERS.items()
    }
    assert matched == {
        "summarizer_generation_auth": 1,
        "summarizer_verification_auth": 1,
    }
    assert not any(matches(e, name) for e in logs.entries for name in POLLER_FILTERS)
    assert len(logs.events("summarizer_failure")) == 4
