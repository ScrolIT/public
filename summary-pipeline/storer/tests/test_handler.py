"""Posts SQS messages to a local HTTP server standing in for the backend."""

import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from storer import handler as store

TOKEN = "test-token"


def message(article_id: str, crawled_ago: float = 600, summarized_ago: float = 60) -> str:
    def ago(seconds: float) -> str:
        return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")

    return json.dumps({
        "schema_version": 1,
        "article": {"article_id": article_id, "crawled_at": ago(crawled_ago)},
        "summarization": {"summarized_at": ago(summarized_ago)},
    })


def sqs_event(*bodies: str, receive_count: int = 1) -> dict:
    return {"Records": [
        {
            "messageId": f"m{i}",
            "receiptHandle": f"r{i}",
            "body": body,
            "attributes": {"ApproximateReceiveCount": str(receive_count), "SentTimestamp": "0",
                           "SenderId": "s", "ApproximateFirstReceiveTimestamp": "0"},
            "messageAttributes": {},
            "md5OfBody": "",
            "eventSource": "aws:sqs",
            "eventSourceARN": "arn:aws:sqs:ap-northeast-2:000000000000:news-summarized",
            "awsRegion": "ap-northeast-2",
        }
        for i, body in enumerate(bodies)
    ]}


@pytest.fixture
def backend(monkeypatch):
    """Answers with the status set per article_id (201 by default) and records requests."""
    statuses: dict[str, int] = {}
    received: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            received.append({"path": self.path, "headers": dict(self.headers), "body": body})
            if self.headers.get("X-Internal-Token") != TOKEN:
                status = 401
            else:
                status = statuses.get(json.loads(body)["article"]["article_id"], 201)
            self.send_response(status)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("API_URL", f"http://127.0.0.1:{server.server_port}/internal/news")
    monkeypatch.setenv("TOKEN_HEADER", "X-Internal-Token")
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "2")
    monkeypatch.setattr(store, "_token", TOKEN)
    yield statuses, received
    server.shutdown()


def failed_ids(response: dict) -> list[str]:
    return [f["itemIdentifier"] for f in response["batchItemFailures"]]


def test_each_message_is_posted_unchanged_with_the_token(backend):
    _, received = backend
    bodies = [message("a" * 64), message("b" * 64)]
    response = store.handler(sqs_event(*bodies), None)

    assert failed_ids(response) == []
    assert [r["body"] for r in received] == bodies
    assert all(r["path"] == "/internal/news" for r in received)
    assert all(r["headers"]["X-Internal-Token"] == TOKEN for r in received)
    assert all(r["headers"]["Content-Type"] == "application/json" for r in received)


def test_an_article_already_stored_counts_as_success(backend):
    statuses, _ = backend
    statuses["a" * 64] = 200
    assert failed_ids(store.handler(sqs_event(message("a" * 64)), None)) == []


@pytest.mark.parametrize("status", [400, 404, 500, 502, 503])
def test_only_the_failed_message_is_reported(backend, status):
    statuses, _ = backend
    statuses["b" * 64] = status
    response = store.handler(sqs_event(message("a" * 64), message("b" * 64), message("c" * 64)), None)
    assert failed_ids(response) == ["m1"]


def test_a_batch_where_everything_fails_is_reported_not_raised(backend, monkeypatch):
    monkeypatch.setenv("API_URL", "http://127.0.0.1:9/internal/news")  # nothing listens
    response = store.handler(sqs_event(message("a" * 64), message("b" * 64)), None)
    assert failed_ids(response) == ["m0", "m1"]


def test_a_rejected_token_is_read_again_on_the_next_call(backend, monkeypatch):
    monkeypatch.setattr(store, "_token", "stale-token")
    assert failed_ids(store.handler(sqs_event(message("a" * 64)), None)) == ["m0"]
    assert store._token is None  # the next post reads SSM again


def test_a_body_that_is_not_json_is_still_posted_and_its_failure_reported(backend):
    _, received = backend
    response = store.handler(sqs_event("not json"), None)
    # The fake backend cannot parse it and drops the connection; either way it fails.
    assert failed_ids(response) == ["m0"]
    assert received and received[0]["body"] == "not json"


# Metrics and logs. Powertools prints each EMF event as one JSON line.

def emf_events(capsys) -> list[dict]:
    """EMF events, with each metric's list of values unwrapped when it holds one."""
    lines = capsys.readouterr().out.splitlines()
    events = [e for e in map(json.loads, (l for l in lines if l.startswith("{"))) if "_aws" in e]
    for event in events:
        for metric in event["_aws"]["CloudWatchMetrics"][0]["Metrics"]:
            values = event[metric["Name"]]
            if isinstance(values, list) and len(values) == 1:
                event[metric["Name"]] = values[0]
    return events


def dimensions(event: dict) -> list[list[str]]:
    return event["_aws"]["CloudWatchMetrics"][0]["Dimensions"]


def totals(events: list[dict]) -> dict:
    """The one event per invocation that has no Reason dimension."""
    [event] = [e for e in events if dimensions(e) == [["FunctionName"]]]
    assert event["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "ScrolIT/NewsStore"
    return event


def failures(events: list[dict]) -> list[dict]:
    return [e for e in events if dimensions(e) == [["FunctionName", "Reason"]]]


def test_stored_articles_are_counted_with_their_latencies(backend, capsys):
    statuses, _ = backend
    statuses["b" * 64] = 200  # stored before: a success, but not counted
    store.handler(sqs_event(message("a" * 64, crawled_ago=3600, summarized_ago=120),
                            message("b" * 64)), None)

    events = emf_events(capsys)
    event = totals(events)
    assert (event["Stored"], event["StoreFailed"], event["DlqBound"]) == (1, 0, 0)
    assert len(event["ApiLatency"]) == 2  # one per post, 200 included
    assert 3600 <= event["EndToEndLatency"] < 3660  # only the 201
    assert 120 <= event["SummaryToStoreLatency"] < 180
    assert failures(events) == []


def test_zeros_are_published_when_nothing_is_stored(backend, capsys):
    statuses, _ = backend
    statuses["a" * 64] = 200
    store.handler(sqs_event(message("a" * 64)), None)

    event = totals(emf_events(capsys))
    assert (event["Stored"], event["StoreFailed"], event["DlqBound"]) == (0, 0, 0)
    assert "EndToEndLatency" not in event


@pytest.mark.parametrize("status, reason", [(401, "4xx"), (403, "4xx"), (500, "5xx"), (503, "5xx")])
def test_a_failed_response_is_counted_by_reason_and_logged(backend, capsys, caplog, status, reason):
    statuses, _ = backend
    statuses["b" * 64] = status
    with caplog.at_level(logging.WARNING, logger="storer"):
        store.handler(sqs_event(message("a" * 64), message("b" * 64), receive_count=2), None)

    events = emf_events(capsys)
    event = totals(events)
    assert (event["Stored"], event["StoreFailed"], event["DlqBound"]) == (1, 1, 0)
    [failure] = failures(events)
    assert failure["Reason"] == reason
    assert failure["StoreFailed"] == 1
    assert (failure["article_id"], failure["status"], failure["receive_count"]) == ("b" * 64, status, 2)
    assert failure["message_id"] == "m1"

    [warning] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert "b" * 64 in warning.getMessage()
    assert f"HTTP {status}" in warning.getMessage()
    assert "received 2 of 3 times" in warning.getMessage()


def test_a_network_error_is_counted_without_latency(backend, capsys, caplog, monkeypatch):
    monkeypatch.setenv("API_URL", "http://127.0.0.1:9/internal/news")  # nothing listens
    with caplog.at_level(logging.WARNING, logger="storer"):
        store.handler(sqs_event(message("a" * 64), message("b" * 64)), None)

    events = emf_events(capsys)
    event = totals(events)
    assert (event["Stored"], event["StoreFailed"]) == (0, 2)
    assert "ApiLatency" not in event
    assert [(f["Reason"], f["status"]) for f in failures(events)] == [("network", None)] * 2
    assert all("network error" in r.getMessage() for r in caplog.records if r.levelno == logging.WARNING)


def test_an_error_before_the_request_is_counted_as_other(backend, capsys, monkeypatch):
    def broken_token():
        raise RuntimeError("SSM is unreachable")

    monkeypatch.setattr(store, "token", broken_token)
    response = store.handler(sqs_event(message("a" * 64)), None)

    assert failed_ids(response) == ["m0"]
    events = emf_events(capsys)
    assert totals(events)["StoreFailed"] == 1
    assert [f["Reason"] for f in failures(events)] == ["other"]


def test_a_failure_on_the_last_receive_is_counted_as_dlq_bound(backend, capsys, caplog):
    statuses, _ = backend
    statuses["a" * 64] = 503
    with caplog.at_level(logging.WARNING, logger="storer"):
        store.handler(sqs_event(message("a" * 64), receive_count=3), None)

    event = totals(emf_events(capsys))
    assert (event["StoreFailed"], event["DlqBound"]) == (1, 1)
    assert "moving to the DLQ" in caplog.records[-1].getMessage()


def test_the_dlq_threshold_follows_the_queue_setting(backend, capsys, monkeypatch):
    statuses, _ = backend
    statuses["a" * 64] = 503
    monkeypatch.setenv("MAX_RECEIVE_COUNT", "5")
    store.handler(sqs_event(message("a" * 64), receive_count=3), None)
    assert totals(emf_events(capsys))["DlqBound"] == 0


def test_a_message_without_timestamps_is_stored_without_freshness_metrics(backend, capsys):
    store.handler(sqs_event(json.dumps({"article": {"article_id": "a" * 64}})), None)
    event = totals(emf_events(capsys))
    assert event["Stored"] == 1
    assert "EndToEndLatency" not in event and "SummaryToStoreLatency" not in event
