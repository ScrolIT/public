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
        "schema_version": 3,
        "article": {"article_id": article_id, "crawled_at": ago(crawled_ago)},
        "summarization": {"summarized_at": ago(summarized_ago)},
    })


def v3_message(
    article_id: str,
    *,
    summarized_at: str = "2026-12-06T03:04:05Z",
    analysis: dict | None = None,
) -> str:
    payload = {
        "schema_version": 3,
        "article": {
            "schema_version": 1,
            "article_id": article_id,
            "url": "https://example.com/posts/1",
            "source": {"site_name": "Example News", "feed_url": "https://example.com/feed.xml"},
            "title": "Example Title",
            "author": None,
            "published_at": "2026-12-05T10:00:00Z",
            "crawled_at": "2026-12-06T01:00:00Z",
            "content": {
                "text": "Sentence one. Sentence two. Sentence three.",
                "char_count": 43,
                "truncated": False,
                "original_char_count": 43,
            },
        },
        "summary": {
            "title_ko": "예시 제목",
            "summary": "요약 본문입니다.",
            "category": "dev",
            "key_points": [
                {"text": "첫째 줄", "evidence": ["Sentence one."]},
                {"text": "둘째 줄", "evidence": ["Sentence two."]},
                {"text": "셋째 줄", "evidence": ["Sentence three."]},
            ],
        },
        "summarization": {
            "model": "gemma-4-26b-a4b-it-q6_k",
            "prompt_version": 4,
            "summarized_at": summarized_at,
            "prompt_tokens": 500,
            "completion_tokens": 200,
        },
        "verification": {
            "status": "verified",
            "verifier_model": "typesafe/jev-1.14",
            "verifier_version": 1,
            "attempts": 2 if analysis else 1,
            "selected_attempt": 2 if analysis else 1,
            "match_mode": "strict",
            "lines": [
                {"passed": True, "quote_match": "strict", "score": 0.91, "rule": {"context_terms": [], "unseen": []}},
                {"passed": True, "quote_match": "strict", "score": 0.92, "rule": {"context_terms": [], "unseen": []}},
                {"passed": True, "quote_match": "strict", "score": 0.93, "rule": {"context_terms": [], "unseen": []}},
            ],
        },
    }
    if analysis is not None:
        payload["analysis"] = analysis
    return json.dumps(payload, ensure_ascii=False)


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
    card_ids: dict[str, int] = {}
    received: list[dict] = []
    next_id = 100

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            nonlocal next_id
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            received.append({"path": self.path, "headers": dict(self.headers), "body": body})
            aid = None
            if self.headers.get("X-Internal-Token") != TOKEN:
                status = 401
            else:
                aid = json.loads(body)["article"]["article_id"]
                status = statuses.get(aid, 201)
            self.send_response(status)
            if 200 <= status < 300 and aid is not None:
                if aid not in card_ids:
                    card_ids[aid] = next_id
                    next_id += 1
                resp = json.dumps({"id": card_ids[aid]}).encode("utf-8")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)
            else:
                self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("API_URL", f"http://127.0.0.1:{server.server_port}/internal/news")
    monkeypatch.setenv("TOKEN_HEADER", "X-Internal-Token")
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "2")
    monkeypatch.delenv("ARCHIVE_BUCKET", raising=False)
    monkeypatch.delenv("ARCHIVE_PREFIX", raising=False)
    monkeypatch.setattr(store, "_token", TOKEN)
    monkeypatch.setattr(store, "_s3", None)
    yield statuses, received
    server.shutdown()


class FakeClientError(Exception):
    def __init__(self, code: str, http_status: int):
        super().__init__(f"{code} ({http_status})")
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": http_status}}


class FakeS3:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.puts: list[dict] = []
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, **kwargs):
        if self.error is not None:
            raise self.error
        key = (kwargs["Bucket"], kwargs["Key"])
        if kwargs.get("IfNoneMatch") == "*" and key in self.objects:
            raise FakeClientError("PreconditionFailed", 412)
        self.objects[key] = kwargs["Body"]
        self.puts.append(kwargs)


@pytest.fixture
def s3_archive(monkeypatch):
    fake = FakeS3()
    monkeypatch.setenv("ARCHIVE_BUCKET", "scrolit-dev-summary-archive-test")
    monkeypatch.setattr(store, "_s3", fake)
    return fake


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


# S3 archiving for Athena analysis.

def test_archives_v3_message_without_analysis_to_s3(backend, s3_archive):
    aid = "a" * 64
    raw = v3_message(aid, summarized_at="2026-12-06T03:04:05Z")
    response = store.handler(sqs_event(raw), None)

    assert failed_ids(response) == []
    assert len(s3_archive.puts) == 1
    put = s3_archive.puts[0]
    assert put["Bucket"] == "scrolit-dev-summary-archive-test"
    assert put["Key"] == f"summarized/v3/dt=2026-12-06/{aid}.json"
    assert put["ContentType"] == "application/x-ndjson"

    body_text = put["Body"].decode("utf-8")
    assert body_text.endswith("\n")
    assert body_text.count("\n") == 1  # single-line NDJSON for OpenX JsonSerDe
    row = json.loads(body_text)
    assert row["news_card_id"] == 100
    assert row["article_id"] == aid
    assert row["summarized_at"] == "2026-12-06T03:04:05Z"
    assert row["stored_at"].endswith("Z")
    assert row["published_at"] == "2026-12-05T10:00:00Z"
    assert row["category"] == "dev"
    assert row["site_name"] == "Example News"
    assert row["url"] == "https://example.com/posts/1"
    assert row["char_count"] == 43
    assert row["schema_version"] == 3
    assert row["model"] == "gemma-4-26b-a4b-it-q6_k"
    assert row["prompt_version"] == 4
    assert row["prompt_tokens"] == 500
    assert row["completion_tokens"] == 200
    assert row["verifier_model"] == "typesafe/jev-1.14"
    assert row["verifier_version"] == 1
    assert row["status"] == "verified"
    assert row["attempts"] == 1
    assert row["selected_attempt"] == 1
    assert row["match_mode"] == "strict"
    assert row["message"] == raw
    assert row["lines"] == [
        {
            "attempt": 1, "selected": True, "line": 1,
            "text": "첫째 줄", "evidence": ["Sentence one."],
            "score": 0.91, "passed": True, "quote_match": "strict",
        },
        {
            "attempt": 1, "selected": True, "line": 2,
            "text": "둘째 줄", "evidence": ["Sentence two."],
            "score": 0.92, "passed": True, "quote_match": "strict",
        },
        {
            "attempt": 1, "selected": True, "line": 3,
            "text": "셋째 줄", "evidence": ["Sentence three."],
            "score": 0.93, "passed": True, "quote_match": "strict",
        },
    ]


def test_archives_all_attempts_from_analysis_block(backend, s3_archive):
    aid = "b" * 64
    analysis = {
        "attempts": [
            {
                "attempt": 1,
                "key_points": [
                    {"text": "초안 1", "evidence": ["Sentence one."]},
                    {"text": "초안 2", "evidence": ["Sentence two."]},
                    {"text": "초안 3", "evidence": ["Sentence three."]},
                ],
                "scores": [0.42, 0.81, 0.90],
            },
            {
                "attempt": 2,
                "key_points": [
                    {"text": "첫째 줄", "evidence": ["Sentence one."]},
                    {"text": "둘째 줄", "evidence": ["Sentence two."]},
                    {"text": "셋째 줄", "evidence": ["Sentence three."]},
                ],
                "scores": [0.91, 0.92, 0.93],
            },
            {
                "attempt": 3,
                "error": "invalid summary schema: key_points too short",
            },
        ]
    }
    raw = v3_message(aid, analysis=analysis)
    assert failed_ids(store.handler(sqs_event(raw), None)) == []

    row = json.loads(s3_archive.puts[0]["Body"].decode("utf-8"))
    assert len(row["lines"]) == 6
    assert row["lines"][0] == {
        "attempt": 1, "selected": False, "line": 1,
        "text": "초안 1", "evidence": ["Sentence one."],
        "score": 0.42, "passed": None, "quote_match": None,
    }
    assert row["lines"][3] == {
        "attempt": 2, "selected": True, "line": 1,
        "text": "첫째 줄", "evidence": ["Sentence one."],
        "score": 0.91, "passed": True, "quote_match": "strict",
    }
    assert json.loads(row["message"])["analysis"]["attempts"][2]["error"] == "invalid summary schema: key_points too short"


def test_archives_on_200_duplicate_response_when_object_absent_uses_conditional_write(backend, s3_archive):
    statuses, _ = backend
    aid = "c" * 64
    statuses[aid] = 200
    assert failed_ids(store.handler(sqs_event(v3_message(aid)), None)) == []
    assert len(s3_archive.puts) == 1
    assert s3_archive.puts[0].get("IfNoneMatch") == "*"
    row = json.loads(s3_archive.puts[0]["Body"].decode("utf-8"))
    assert row["news_card_id"] == 100


def test_duplicate_200_does_not_overwrite_existing_archive(backend, s3_archive):
    statuses, _ = backend
    aid = "c" * 64
    first_raw = v3_message(aid, summarized_at="2026-12-06T03:04:05Z")
    second_raw = v3_message(aid, summarized_at="2026-12-06T09:10:11Z").replace("첫째 줄", "재요약 첫째 줄")

    assert failed_ids(store.handler(sqs_event(first_raw), None)) == []
    assert "IfNoneMatch" not in s3_archive.puts[0]

    statuses[aid] = 200
    assert failed_ids(store.handler(sqs_event(second_raw), None)) == []
    assert len(s3_archive.puts) == 1
    stored_body = s3_archive.objects[("scrolit-dev-summary-archive-test", f"summarized/v3/dt=2026-12-06/{aid}.json")]
    row = json.loads(stored_body.decode("utf-8"))
    assert row["lines"][0]["text"] == "첫째 줄"
    assert row["message"] == first_raw


def test_non_precondition_s3_client_error_on_200_still_fails(backend, s3_archive):
    statuses, _ = backend
    aid = "c" * 64
    statuses[aid] = 200
    s3_archive.error = FakeClientError("AccessDenied", 403)
    assert failed_ids(store.handler(sqs_event(v3_message(aid)), None)) == ["m0"]


def test_s3_archive_failure_reports_message_as_failed_and_skips_stored_count(backend, s3_archive, capsys, caplog):
    s3_archive.error = RuntimeError("S3 PutObject denied")
    aid = "d" * 64
    with caplog.at_level(logging.WARNING, logger="storer"):
        response = store.handler(sqs_event(v3_message(aid)), None)

    assert failed_ids(response) == ["m0"]
    events = emf_events(capsys)
    event = totals(events)
    assert (event["Stored"], event["StoreFailed"], event["DlqBound"]) == (0, 1, 0)
    [failure] = failures(events)
    assert failure["Reason"] == "other"
    assert failure["status"] == 201
    assert "archive error" in caplog.records[-1].getMessage()


def test_non_2xx_response_does_not_write_to_s3(backend, s3_archive):
    statuses, _ = backend
    aid = "e" * 64
    statuses[aid] = 500
    assert failed_ids(store.handler(sqs_event(v3_message(aid)), None)) == ["m0"]
    assert s3_archive.puts == []


def test_missing_id_in_api_response_fails_archive(backend, s3_archive, monkeypatch):
    monkeypatch.setattr(store, "post", lambda body: (201, "{}"))
    response = store.handler(sqs_event(v3_message("f" * 64)), None)
    assert failed_ids(response) == ["m0"]
    assert s3_archive.puts == []
