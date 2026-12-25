"""Poller against a fake SQS client and a fake summarizer: no AWS, no model server."""

import json

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from poller import main
from poller.errors import ModelServerUnhealthy
from poller.main import Poller
from poller.message import InvalidMessage


class FakeSQS:
    """Records the calls the poller makes, in order."""

    # Set by make_poller once the Poller exists.
    poller: Poller

    def __init__(self, messages=(), fail_send=False, receive_errors=(), delete_error=None):
        self.calls = []
        self.sent = []
        self.messages = list(messages)
        self.fail_send = fail_send
        # Raised by the first receives, one each, before a receive succeeds.
        self.receive_errors = list(receive_errors)
        self.delete_error = delete_error

    def receive_message(self, **kwargs):
        self.calls.append(("receive", kwargs["QueueUrl"]))
        if self.receive_errors:
            raise self.receive_errors.pop(0)
        # One batch, then stop the loop.
        self.poller.stopping = True
        return {"Messages": self.messages} if self.messages else {}

    def send_message(self, **kwargs):
        self.calls.append(("send", kwargs["QueueUrl"]))
        if self.fail_send:
            raise RuntimeError("AccessDenied")
        self.sent.append(kwargs["MessageBody"])

    def delete_message(self, **kwargs):
        self.calls.append(("delete", kwargs["ReceiptHandle"]))
        if self.delete_error:
            raise self.delete_error

    def change_message_visibility(self, **kwargs):
        self.calls.append(("visibility", kwargs["VisibilityTimeout"]))


class FakeSummarizer:
    base_url = "http://llm"

    def __init__(self, result=None, error=None, healthy=True):
        self.result = result
        self.error = error
        self._healthy = healthy
        self.summarized = 0

    def check_health(self):
        if not self._healthy:
            raise ModelServerUnhealthy("/health answered HTTP 503", 503)

    def summarize(self, article):
        self.summarized += 1
        if self.error:
            raise self.error
        return self.result


def sqs_message(body, receive_count=1):
    return {
        "MessageId": "6f1c2a9e-0b7d-4e1a-9c55-3d2e8f1a7b40",
        "ReceiptHandle": "receipt-1",
        "Body": body,
        "Attributes": {"ApproximateReceiveCount": str(receive_count)},
    }


def make_poller(sqs, summarizer):
    poller = Poller(sqs, "source-url", "result-url", summarizer)
    sqs.poller = poller
    return poller


def test_success_sends_the_result_then_deletes(crawled, summarized):
    sqs = FakeSQS()
    make_poller(sqs, FakeSummarizer(result=summarized)).handle(sqs_message(json.dumps(crawled)))

    assert sqs.calls == [("send", "result-url"), ("delete", "receipt-1")]
    # Korean stays as is in the body instead of \uXXXX escapes.
    assert summarized["summary"]["title_ko"] in sqs.sent[0]
    assert json.loads(sqs.sent[0]) == summarized


def test_suspect_lines_are_logged_before_delivery(summarized, caplog):
    crawled = summarized["article"]
    summarized["verification"]["lines"][1]["rule"] = {"context_terms": [], "unseen": ["CUDA"]}
    sqs = FakeSQS()
    with caplog.at_level("INFO", logger="poller"):
        make_poller(sqs, FakeSummarizer(result=summarized)).handle(sqs_message(json.dumps(crawled)))

    assert f"rule check {crawled['article_id']} line=1 context_terms=['1 MiB'] unseen=[]" in caplog.messages
    assert f"rule check {crawled['article_id']} line=2 context_terms=[] unseen=['CUDA']" in caplog.messages
    assert sqs.calls == [("send", "result-url"), ("delete", "receipt-1")]
    assert json.loads(sqs.sent[0]) == summarized


@pytest.mark.parametrize("body", ["not json", '{"schema_version": 2}'])
def test_invalid_message_becomes_visible_at_once(body):
    sqs = FakeSQS()
    summarizer = FakeSummarizer()
    make_poller(sqs, summarizer).handle(sqs_message(body))

    assert sqs.calls == [("visibility", 0)]
    assert summarizer.summarized == 0


def test_text_over_the_context_becomes_visible_at_once(crawled):
    sqs = FakeSQS()
    error = InvalidMessage("text is 33333 tokens, over the 31231-token budget of the model context")
    make_poller(sqs, FakeSummarizer(error=error)).handle(sqs_message(json.dumps(crawled)))

    assert sqs.calls == [("visibility", 0)]


@pytest.mark.parametrize("receive_count, delay", [(1, 30), (2, 60), (3, 120)])
def test_failed_summary_backs_off(crawled, receive_count, delay):
    sqs = FakeSQS()
    summarizer = FakeSummarizer(error=ValueError("generation ended with 'length'"))
    make_poller(sqs, summarizer).handle(sqs_message(json.dumps(crawled), receive_count))

    assert sqs.calls == [("visibility", delay)]


def test_result_that_does_not_match_the_schema_backs_off(crawled, summarized):
    del summarized["summary"]["key_points"]
    sqs = FakeSQS()
    make_poller(sqs, FakeSummarizer(result=summarized)).handle(sqs_message(json.dumps(crawled)))

    assert sqs.calls == [("visibility", 30)]


def test_failed_send_keeps_the_message(crawled, summarized):
    sqs = FakeSQS(fail_send=True)
    make_poller(sqs, FakeSummarizer(result=summarized)).handle(sqs_message(json.dumps(crawled)))

    # No delete: the message comes back and is summarized again.
    assert sqs.calls == [("send", "result-url"), ("visibility", 30)]


def test_run_receives_nothing_while_the_model_server_is_down(monkeypatch):
    sqs = FakeSQS()
    poller = make_poller(sqs, FakeSummarizer(healthy=False))
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        poller.stopping = True

    monkeypatch.setattr(main.time, "sleep", sleep)
    poller.run()

    assert sqs.calls == []
    assert slept == [main.HEALTH_RETRY_SECONDS]


def test_run_handles_what_it_receives(crawled, summarized):
    sqs = FakeSQS(messages=[sqs_message(json.dumps(crawled))])
    make_poller(sqs, FakeSummarizer(result=summarized)).run()

    assert sqs.calls == [("receive", "source-url"), ("send", "result-url"), ("delete", "receipt-1")]


def test_run_with_an_empty_queue_handles_nothing():
    sqs = FakeSQS()
    make_poller(sqs, FakeSummarizer()).run()

    assert sqs.calls == [("receive", "source-url")]


def test_stop_ends_the_loop_before_the_next_receive():
    sqs = FakeSQS()
    poller = make_poller(sqs, FakeSummarizer())
    poller.stop(15, None)  # SIGTERM
    poller.run()

    assert sqs.calls == []


def record_sleeps(monkeypatch):
    slept = []
    monkeypatch.setattr(main.time, "sleep", slept.append)
    return slept


def access_denied(operation):
    return ClientError({"Error": {"Code": "AccessDenied", "Message": "denied"}}, operation)


def test_run_keeps_going_after_failed_receives(monkeypatch):
    sqs = FakeSQS(
        receive_errors=[
            EndpointConnectionError(endpoint_url="https://sqs.ap-northeast-2.amazonaws.com"),
            access_denied("ReceiveMessage"),
        ]
    )
    slept = record_sleeps(monkeypatch)
    make_poller(sqs, FakeSummarizer()).run()

    # Two failures, each followed by a wait, then a receive that succeeds.
    assert sqs.calls == [("receive", "source-url")] * 3
    assert slept == [main.SQS_RETRY_SECONDS] * 2


def test_run_keeps_going_after_a_failed_delete(monkeypatch, crawled, summarized):
    sqs = FakeSQS(messages=[sqs_message(json.dumps(crawled))], delete_error=access_denied("DeleteMessage"))
    slept = record_sleeps(monkeypatch)
    make_poller(sqs, FakeSummarizer(result=summarized)).run()

    # The result was sent; the message comes back after its visibility timeout.
    assert sqs.calls == [("receive", "source-url"), ("send", "result-url"), ("delete", "receipt-1")]
    assert slept == [main.SQS_RETRY_SECONDS]


def test_run_does_not_hide_other_errors():
    # Only SQS errors are retried; anything else is a bug and ends the process,
    # which compose.yml then restarts.
    sqs = FakeSQS(receive_errors=[RuntimeError("bug")])
    with pytest.raises(RuntimeError, match="bug"):
        make_poller(sqs, FakeSummarizer()).run()


def test_settings_fall_back_to_the_old_vllm_names(monkeypatch):
    from poller.main import env

    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.setenv("VLLM_BASE_URL", "http://old:8000")
    assert env("LLM_BASE_URL", "VLLM_BASE_URL") == "http://old:8000"
    monkeypatch.setenv("LLM_BASE_URL", "http://new:8000")
    assert env("LLM_BASE_URL", "VLLM_BASE_URL") == "http://new:8000"
    monkeypatch.delenv("LLM_BASE_URL")
    monkeypatch.delenv("VLLM_BASE_URL")
    assert env("LLM_BASE_URL", "VLLM_BASE_URL") is None


def test_thinking_budget_defaults_to_on(monkeypatch):
    monkeypatch.delenv("SUMMARY_THINKING", raising=False)
    monkeypatch.delenv("SUMMARY_THINKING_BUDGET", raising=False)
    assert main.thinking_budget_from_env() == main.DEFAULT_THINKING_BUDGET


def test_thinking_budget_is_read_from_env(monkeypatch):
    monkeypatch.setenv("SUMMARY_THINKING_BUDGET", "4096")
    assert main.thinking_budget_from_env() == 4096


@pytest.mark.parametrize("value", ["off", "OFF", "false", "0", "no"])
def test_thinking_can_be_turned_off_from_env(monkeypatch, value):
    monkeypatch.setenv("SUMMARY_THINKING", value)
    assert main.thinking_budget_from_env() is None


def test_build_summarizer_from_env_defaults_to_llama_server(monkeypatch):
    monkeypatch.delenv("LLM_BACKEND", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("LLM_BASE_URL", "http://llm:8000")

    from poller.backend import LlamaServerBackend

    summarizer = main.build_summarizer_from_env()
    assert isinstance(summarizer.backend, LlamaServerBackend)
    assert summarizer.base_url == "http://llm:8000"


def test_build_summarizer_from_env_configures_openrouter(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "primeintellect/flex, coreweave/bf16")
    monkeypatch.setenv("LLM_PROVIDER_ALLOW_FALLBACKS", "false")

    from poller.backend import DEFAULT_OPENROUTER_MODEL, OpenRouterBackend

    summarizer = main.build_summarizer_from_env()
    assert isinstance(summarizer.backend, OpenRouterBackend)
    assert summarizer.model == DEFAULT_OPENROUTER_MODEL
    assert summarizer.backend.provider_order == ("primeintellect/flex", "coreweave/bf16")
    assert summarizer.backend.allow_fallbacks is False


def test_build_summarizer_from_env_openrouter_empty_provider_order(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "openrouter")
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "")

    summarizer = main.build_summarizer_from_env(openrouter_api_key="sk-or-override")
    assert summarizer.backend.provider_order == ()


def test_build_summarizer_from_env_rejects_unknown_backend(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "unknown")
    with pytest.raises(ValueError, match="unsupported LLM_BACKEND"):
        main.build_summarizer_from_env(openrouter_api_key="sk-or-test")
