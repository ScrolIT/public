"""Unit tests for the AWS Lambda SQS summarization handler."""

import json

import pytest

from poller import lambda_handler
from poller.message import InvalidMessage


class FakeSQS:
    def __init__(self, fail_send=False):
        self.sent = []
        self.fail_send = fail_send

    def send_message(self, **kwargs):
        if self.fail_send:
            raise RuntimeError("SQS unavailable")
        self.sent.append(kwargs)


class FakeSummarizer:
    def __init__(self, result=None, error=None, deadline_seconds=1500.0):
        self.result = result
        self.error = error
        self.deadline_seconds = deadline_seconds
        self.seen_deadlines = []

    def summarize(self, article):
        self.seen_deadlines.append(self.deadline_seconds)
        if self.error:
            raise self.error
        return self.result


class FakeContext:
    def __init__(self, remaining_ms=250_000):
        self._remaining_ms = remaining_ms

    def get_remaining_time_in_millis(self):
        return self._remaining_ms


def _record(message_id, body, receive_count="1"):
    return {
        "messageId": message_id,
        "body": body,
        "attributes": {"ApproximateReceiveCount": receive_count},
    }


@pytest.fixture(autouse=True)
def _reset_lambda_globals(monkeypatch):
    monkeypatch.setattr(lambda_handler, "_api_key", None)
    monkeypatch.setattr(lambda_handler, "_summarizer", None)
    monkeypatch.setattr(lambda_handler, "_impact_writer", None)
    monkeypatch.setattr(lambda_handler, "_term_writer", None)
    monkeypatch.setattr(lambda_handler, "_writers_initialized", False)
    monkeypatch.setattr(lambda_handler, "_sqs", None)
    monkeypatch.setattr(lambda_handler, "_get_writers", lambda s: (None, None))
    monkeypatch.setenv("SUMMARIZED_QUEUE_URL", "https://sqs.ap-northeast-2.amazonaws.com/000000000000/summarized")


def test_handler_summarizes_record_and_sends_to_result_queue(crawled, summarized, monkeypatch):
    sqs = FakeSQS()
    summarizer = FakeSummarizer(result=summarized, deadline_seconds=1500.0)
    monkeypatch.setattr(lambda_handler, "_get_sqs", lambda: sqs)
    monkeypatch.setattr(lambda_handler, "_get_summarizer", lambda: summarizer)

    resp = lambda_handler.handler(
        {"Records": [_record("msg-1", json.dumps(crawled))]},
        FakeContext(remaining_ms=200_000),
    )

    assert resp == {"batchItemFailures": []}
    assert len(sqs.sent) == 1
    assert sqs.sent[0]["QueueUrl"] == "https://sqs.ap-northeast-2.amazonaws.com/000000000000/summarized"
    assert json.loads(sqs.sent[0]["MessageBody"]) == summarized
    # Capped to remaining_ms/1000 - 30s = 170s, then restored.
    assert summarizer.seen_deadlines == [170.0]
    assert summarizer.deadline_seconds == 1500.0


def test_handler_reports_partial_batch_failures_for_bad_and_failed_records(crawled, summarized, monkeypatch):
    sqs = FakeSQS()

    class MixedSummarizer:
        deadline_seconds = 270.0

        def summarize(self, article):
            if article["title"] == "boom":
                raise RuntimeError("transient error")
            if article["title"] == "too-long":
                raise InvalidMessage("over context")
            return summarized

    bad_json = _record("msg-bad", "not json")
    too_long_article = json.loads(json.dumps(crawled))
    too_long_article["title"] = "too-long"
    boom_article = json.loads(json.dumps(crawled))
    boom_article["title"] = "boom"

    monkeypatch.setattr(lambda_handler, "_get_sqs", lambda: sqs)
    monkeypatch.setattr(lambda_handler, "_get_summarizer", lambda: MixedSummarizer())

    resp = lambda_handler.handler(
        {
            "Records": [
                bad_json,
                _record("msg-ok", json.dumps(crawled)),
                _record("msg-long", json.dumps(too_long_article)),
                _record("msg-boom", json.dumps(boom_article)),
            ]
        },
        FakeContext(),
    )

    assert resp == {
        "batchItemFailures": [
            {"itemIdentifier": "msg-bad"},
            {"itemIdentifier": "msg-long"},
            {"itemIdentifier": "msg-boom"},
        ]
    }
    assert len(sqs.sent) == 1


def test_handler_reports_failure_when_sqs_send_fails(crawled, summarized, monkeypatch):
    sqs = FakeSQS(fail_send=True)
    monkeypatch.setattr(lambda_handler, "_get_sqs", lambda: sqs)
    monkeypatch.setattr(lambda_handler, "_get_summarizer", lambda: FakeSummarizer(result=summarized))

    resp = lambda_handler.handler({"Records": [_record("msg-1", json.dumps(crawled))]}, FakeContext())
    assert resp == {"batchItemFailures": [{"itemIdentifier": "msg-1"}]}


def test_resolve_openrouter_api_key_reads_ssm_once_and_rejects_unset(monkeypatch):
    ssm_calls = []

    class FakeSSM:
        def __init__(self, value):
            self.value = value

        def get_parameter(self, **kwargs):
            ssm_calls.append(kwargs)
            return {"Parameter": {"Value": self.value}}

    import boto3

    monkeypatch.setenv("OPENROUTER_API_KEY_PARAMETER", "/scrolit/dev/openrouter-api-key")
    monkeypatch.setattr(boto3, "client", lambda svc: FakeSSM("sk-or-from-ssm"))

    assert lambda_handler._resolve_openrouter_api_key() == "sk-or-from-ssm"
    assert lambda_handler._resolve_openrouter_api_key() == "sk-or-from-ssm"
    assert len(ssm_calls) == 1
    assert ssm_calls[0] == {"Name": "/scrolit/dev/openrouter-api-key", "WithDecryption": True}

    monkeypatch.setattr(lambda_handler, "_api_key", None)
    monkeypatch.setattr(boto3, "client", lambda svc: FakeSSM("unset"))
    with pytest.raises(RuntimeError, match="is unset"):
        lambda_handler._resolve_openrouter_api_key()


class _SequenceContext:
    def __init__(self, remaining_ms_sequence):
        self._iter = iter(remaining_ms_sequence)

    def get_remaining_time_in_millis(self):
        return next(self._iter)


def _sample_impacts():
    return {
        "developer": "메시지 크기 제한 확대로 분할 저장 로직을 줄일 수 있어요.",
        "it_professional": "기존 클라이언트 호환성 유지로 별도 마이그레이션 없이 전환할 수 있어요.",
        "student": "메시지 큐의 메시지 크기 단위를 이해하는 데 도움이 돼요.",
    }


def _sample_terms():
    return [
        {
            "name": "MiB",
            "category": "tech",
            "definition": "2의 거듭제곱으로 계산하는 데이터 크기 단위예요.",
            "example": "메시지 크기 한도를 1 MiB로 확대했어요.",
        }
    ]


def test_handler_recomputes_budget_sequentially_across_stages(crawled, summarized, monkeypatch):
    sqs = FakeSQS()
    summarizer = FakeSummarizer(result=json.loads(json.dumps(summarized)), deadline_seconds=1500.0)
    seen_timeouts = {}

    class RecordingWriter:
        def __init__(self, name, timeout, payload):
            self.name = name
            self.timeout = timeout
            self.payload = payload

        def write(self, article, summary):
            seen_timeouts[self.name] = self.timeout
            return self.payload

    impact_writer = RecordingWriter("impacts", 120.0, _sample_impacts())
    term_writer = RecordingWriter("terms", 120.0, _sample_terms())

    monkeypatch.setattr(lambda_handler, "_get_sqs", lambda: sqs)
    monkeypatch.setattr(lambda_handler, "_get_summarizer", lambda: summarizer)
    monkeypatch.setattr(lambda_handler, "_get_writers", lambda s: (impact_writer, term_writer))

    # 300s before summarize -> 270s, 80s before impacts -> 50s, 45s before terms -> 15s
    resp = lambda_handler.handler(
        {"Records": [_record("msg-1", json.dumps(crawled))]},
        _SequenceContext([300_000, 80_000, 45_000]),
    )

    assert resp == {"batchItemFailures": []}
    assert summarizer.seen_deadlines == [270.0]
    assert seen_timeouts == {"impacts": 50.0, "terms": 15.0}
    assert impact_writer.timeout == 120.0
    assert term_writer.timeout == 120.0
    assert summarizer.deadline_seconds == 1500.0
    sent_body = json.loads(sqs.sent[0]["MessageBody"])
    assert sent_body["impacts"] == _sample_impacts()
    assert sent_body["terms"] == _sample_terms()


def test_handler_caps_writer_timeout_at_base_when_ample_time_remains(crawled, summarized, monkeypatch):
    sqs = FakeSQS()
    summarizer = FakeSummarizer(result=json.loads(json.dumps(summarized)), deadline_seconds=270.0)
    seen_timeouts = {}

    class RecordingWriter:
        def __init__(self, name, timeout, payload):
            self.name = name
            self.timeout = timeout
            self.payload = payload

        def write(self, article, summary):
            seen_timeouts[self.name] = self.timeout
            return self.payload

    impact_writer = RecordingWriter("impacts", 120.0, _sample_impacts())
    term_writer = RecordingWriter("terms", 120.0, _sample_terms())

    monkeypatch.setattr(lambda_handler, "_get_sqs", lambda: sqs)
    monkeypatch.setattr(lambda_handler, "_get_summarizer", lambda: summarizer)
    monkeypatch.setattr(lambda_handler, "_get_writers", lambda s: (impact_writer, term_writer))

    resp = lambda_handler.handler(
        {"Records": [_record("msg-1", json.dumps(crawled))]},
        _SequenceContext([290_000, 250_000, 240_000]),
    )

    assert resp == {"batchItemFailures": []}
    assert seen_timeouts == {"impacts": 120.0, "terms": 120.0}
    assert impact_writer.timeout == 120.0
    assert term_writer.timeout == 120.0


def test_handler_skips_optional_writers_when_buffer_reached_and_still_sends_summary(crawled, summarized, monkeypatch):
    sqs = FakeSQS()
    summarizer = FakeSummarizer(result=json.loads(json.dumps(summarized)), deadline_seconds=270.0)
    calls = []

    class RecordingWriter:
        def __init__(self, name, timeout, payload):
            self.name = name
            self.timeout = timeout
            self.payload = payload

        def write(self, article, summary):
            calls.append(self.name)
            return self.payload

    impact_writer = RecordingWriter("impacts", 120.0, _sample_impacts())
    term_writer = RecordingWriter("terms", 120.0, _sample_terms())

    monkeypatch.setattr(lambda_handler, "_get_sqs", lambda: sqs)
    monkeypatch.setattr(lambda_handler, "_get_summarizer", lambda: summarizer)
    monkeypatch.setattr(lambda_handler, "_get_writers", lambda s: (impact_writer, term_writer))

    # Summarize finishes with 25s left (< 30s buffer) -> both writers must be skipped.
    resp = lambda_handler.handler(
        {"Records": [_record("msg-1", json.dumps(crawled))]},
        _SequenceContext([300_000, 25_000, 25_000]),
    )

    assert resp == {"batchItemFailures": []}
    assert calls == []
    assert len(sqs.sent) == 1
    sent_body = json.loads(sqs.sent[0]["MessageBody"])
    assert "impacts" not in sent_body
    assert "terms" not in sent_body


def test_handler_runs_impacts_and_skips_terms_when_budget_exhausted_after_impacts(crawled, summarized, monkeypatch):
    sqs = FakeSQS()
    summarizer = FakeSummarizer(result=json.loads(json.dumps(summarized)), deadline_seconds=270.0)
    calls = []

    class RecordingWriter:
        def __init__(self, name, timeout, payload):
            self.name = name
            self.timeout = timeout
            self.payload = payload

        def write(self, article, summary):
            calls.append((self.name, self.timeout))
            return self.payload

    impact_writer = RecordingWriter("impacts", 120.0, _sample_impacts())
    term_writer = RecordingWriter("terms", 120.0, _sample_terms())

    monkeypatch.setattr(lambda_handler, "_get_sqs", lambda: sqs)
    monkeypatch.setattr(lambda_handler, "_get_summarizer", lambda: summarizer)
    monkeypatch.setattr(lambda_handler, "_get_writers", lambda s: (impact_writer, term_writer))

    # 50s left before impacts -> 20s budget; 30.5s left before terms -> 0.5s < 1.0s -> skip terms.
    resp = lambda_handler.handler(
        {"Records": [_record("msg-1", json.dumps(crawled))]},
        _SequenceContext([300_000, 50_000, 30_500]),
    )

    assert resp == {"batchItemFailures": []}
    assert calls == [("impacts", 20.0)]
    assert len(sqs.sent) == 1
    sent_body = json.loads(sqs.sent[0]["MessageBody"])
    assert sent_body["impacts"] == _sample_impacts()
    assert "terms" not in sent_body
