"""Unit tests for ClaudeBackend. The SDK is real, its HTTP transport is fake."""

import copy
import json
import logging

import anthropic
import httpx
import httpx2
import pytest

from poller import main
from poller.backend import SummaryBackend
from poller.claude_backend import (
    DEFAULT_CLAUDE_CONTEXT_SIZE,
    DEFAULT_CLAUDE_MAX_TOKENS,
    MIN_MAX_TOKENS_WITHOUT_THINKING,
    ClaudeBackend,
    ClaudeBackendError,
)
from poller.errors import SummaryAttemptsFailed, classify_failure
from poller.impacts import ImpactWriter
from poller.logs import _formatter_from_env
from poller.message import IMPACTS_SCHEMA, SUMMARY_SCHEMA, check_summarized
from poller.summarize import SYSTEM_PROMPT, Summarizer
from poller.terms import TERMS_EXPLAIN_SCHEMA, TERMS_EXTRACT_SCHEMA, TERMS_FILTER_SCHEMA, TermWriter

MODEL = "claude-sonnet-5-6"
LOW_CREDIT = "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing."
KEY = "sk-ant-test-secret"

SUMMARY = {
    "title_ko": "일부 게시물 제목",
    "summary": "기사의 첫 번째 문단과 두 번째 문단을 요약한 내용이다.",
    "category": "dev",
    "key_points": [
        {"text": "게시물 핵심 제목", "evidence": ["Some post title"]},
        {"text": "첫 번째 문단 핵심 내용", "evidence": ["First paragraph of the article."]},
        {"text": "두 번째 문단 핵심 내용", "evidence": ["Second paragraph of the article."]},
    ],
}


class FakeVerifier:
    model = "typesafe/jev-1.14"

    def score_lines(self, key_points, *, deadline=None, published_date=None):
        return [0.95, 0.92, 0.90]


class Clock:
    """A clock that only moves when told to, or when the backend sleeps."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def answer(content=None, stop_reason="end_turn", input_tokens=500, output_tokens=300, **extra):
    """A Messages API response body, with a thinking block first as the API sends it."""
    if content is None:
        content = [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "text", "text": json.dumps(SUMMARY, ensure_ascii=False)},
        ]
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": MODEL,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "output_tokens_details": {"thinking_tokens": 120},
        },
        **extra,
    }


def api_error(status, type_="api_error", message="failed", headers=None):
    body = {"type": "error", "error": {"type": type_, "message": message}, "request_id": "req_1"}
    return httpx2.Response(status, json=body, headers={"request-id": "req_1", **(headers or {})})


def make_backend(handler, clock=None, **kwargs):
    """A ClaudeBackend whose HTTP requests go to handler(request)."""
    clock = clock or Clock()
    client = anthropic.Anthropic(
        api_key=KEY,
        base_url="https://api.anthropic.com",
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return ClaudeBackend(None, model=MODEL, client=client, sleep=clock.sleep, monotonic=clock.monotonic, **kwargs)


def replying(*responses, requests=None):
    """A handler that returns the responses in order and keeps the request bodies."""
    queue = list(responses)

    def handler(request):
        if requests is not None:
            requests.append(json.loads(request.content))
        response = queue.pop(0)
        if isinstance(response, Exception):
            raise response
        return response if isinstance(response, httpx2.Response) else httpx2.Response(200, json=response)

    return handler


def complete(backend, messages=None, **kwargs):
    args = {"max_tokens": 16000, "temperature": 0.5, "thinking_budget": 6144, "timeout": 60, **kwargs}
    return backend.complete(messages or [{"role": "user", "content": "hi"}], **args)


def schema_keywords(schema):
    """Every keyword used anywhere in a JSON schema."""
    found = set(schema)
    for child in [*schema.get("properties", {}).values(), *([schema["items"]] if "items" in schema else [])]:
        found |= schema_keywords(child)
    return found


# --- request ---


def test_request_moves_system_and_drops_sampling_and_budget():
    requests = []
    backend = make_backend(replying(answer(), requests=requests), effort="high")
    complete(
        backend,
        [
            {"role": "system", "content": "rules"},
            {"role": "user", "content": "article"},
            {"role": "assistant", "content": "{}"},
            {"role": "user", "content": "feedback"},
        ],
    )
    body = requests[0]
    assert body["model"] == MODEL
    assert body["max_tokens"] == 16000
    assert body["system"] == "rules"
    assert body["messages"] == [
        {"role": "user", "content": "article"},
        {"role": "assistant", "content": "{}"},
        {"role": "user", "content": "feedback"},
    ]
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"]["effort"] == "high"
    assert body["output_config"]["format"]["type"] == "json_schema"
    # Exactly these: no temperature, no thinking budget, no refusal fallbacks.
    assert set(body) == {"model", "max_tokens", "system", "messages", "thinking", "output_config"}


def test_no_thinking_caller_gets_low_effort_and_room_to_think():
    backend = make_backend(replying(), effort="xhigh")
    body = backend.build_request_body([], max_tokens=384, temperature=0.1, thinking_budget=None)
    assert body["output_config"]["effort"] == "low"
    assert body["max_tokens"] == MIN_MAX_TOKENS_WITHOUT_THINKING
    # A larger limit is left alone, so it never exceeds what check_context reserved.
    body = backend.build_request_body([], max_tokens=16000, temperature=0.1, thinking_budget=None)
    assert body["max_tokens"] == 16000


@pytest.mark.parametrize(
    "schema",
    [SUMMARY_SCHEMA, IMPACTS_SCHEMA, TERMS_EXTRACT_SCHEMA, TERMS_FILTER_SCHEMA, TERMS_EXPLAIN_SCHEMA],
    ids=["summary", "impacts", "extract", "filter", "explain"],
)
def test_schema_is_converted_on_a_copy(schema):
    before = copy.deepcopy(schema)
    body = make_backend(replying()).build_request_body(
        [],
        max_tokens=16000,
        temperature=0.2,
        thinking_budget=None,
        response_format={"type": "json_schema", "json_schema": {"name": "x", "schema": schema}},
    )
    sent = body["output_config"]["format"]["schema"]
    assert schema == before
    assert schema_keywords(schema) & {"minLength", "maxLength", "maxItems"}
    supported = {"type", "description", "properties", "required", "additionalProperties", "items", "enum", "minItems"}
    assert schema_keywords(sent) <= supported
    assert sent["required"] == schema["required"]


def test_summary_schema_is_the_default_and_keeps_its_limits_as_text():
    body = make_backend(replying()).build_request_body([], max_tokens=1, temperature=0.2, thinking_budget=1)
    points = body["output_config"]["format"]["schema"]["properties"]["key_points"]
    assert "minItems" not in points and "maxItems" not in points
    assert "maxItems: 3" in points["description"]


# --- response ---


def test_response_is_converted_past_the_thinking_block():
    response = complete(make_backend(replying(answer())))
    choice = response["choices"][0]
    assert choice["finish_reason"] == "stop"
    assert json.loads(choice["message"]["content"]) == SUMMARY
    assert response["usage"] == {
        "prompt_tokens": 500,
        "completion_tokens": 300,
        "completion_tokens_details": {"reasoning_tokens": 120},
    }


@pytest.mark.parametrize(
    "stop_reason",
    ["max_tokens", "refusal", "schema_enforcement_failed", "model_context_window_exceeded", "pause_turn", "tool_use",
     "stop_sequence", "a_future_reason", None],
)
def test_other_stop_reasons_are_not_stop(stop_reason):
    choice = complete(make_backend(replying(answer(stop_reason=stop_reason))))["choices"][0]
    assert choice["finish_reason"] == str(stop_reason)


def test_empty_content_gives_empty_text():
    response = complete(make_backend(replying(answer(content=[], stop_reason="refusal"))))
    assert response["choices"][0]["message"]["content"] == ""


def test_refusal_category_is_logged(caplog):
    details = {"type": "refusal", "category": "cyber", "explanation": None}
    complete(make_backend(replying(answer(content=[], stop_reason="refusal", stop_details=details))))
    assert "category cyber" in caplog.text


# --- errors, retries and the deadline ---


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 413])
def test_client_errors_are_translated_without_retry(status):
    requests = []
    backend = make_backend(replying(api_error(status, "some_error", "what went wrong"), requests=requests))
    with pytest.raises(httpx.HTTPError, match=f"HTTP {status} some_error: what went wrong .request req_1") as e:
        complete(backend)
    assert isinstance(e.value, ClaudeBackendError)
    assert len(requests) == 1


@pytest.mark.parametrize(
    ("reply", "error_code", "http_status"),
    [
        (api_error(401), "LLM_AUTH_FAILED", 401),
        (api_error(402, "billing_error"), "LLM_BILLING_FAILED", 402),
        (api_error(402), "LLM_BILLING_FAILED", 402),
        (api_error(400, "invalid_request_error", LOW_CREDIT), "LLM_BILLING_FAILED", 400),
        # The same words elsewhere, or another bad request, are not about credit.
        (api_error(429, "rate_limit_error", LOW_CREDIT), "LLM_HTTP_ERROR", 429),
        (api_error(400, "invalid_request_error", "max_tokens: too large"), "LLM_HTTP_ERROR", 400),
        (api_error(403, "permission_error"), "LLM_HTTP_ERROR", 403),
        (api_error(400), "LLM_HTTP_ERROR", 400),
        (httpx2.ConnectError("no route"), "LLM_CONNECTION_ERROR", None),
    ],
)
def test_errors_carry_the_error_code_to_log(reply, error_code, http_status):
    with pytest.raises(ClaudeBackendError) as e:
        complete(make_backend(replying(reply), max_retries=0))
    failed = SummaryAttemptsFailed("all summary attempts failed")
    failed.__cause__ = e.value
    failure = classify_failure(failed, "generation")
    assert (failure.stage, failure.error_code, failure.http_status) == ("generation", error_code, http_status)


def test_transient_errors_are_retried_and_retry_after_is_kept():
    clock = Clock()
    backend = make_backend(
        replying(
            api_error(429, headers={"retry-after": "3"}),
            api_error(529),
            httpx2.ConnectError("no route"),
            answer(),
        ),
        clock,
    )
    assert complete(backend)["choices"][0]["finish_reason"] == "stop"
    assert clock.sleeps == [3.0, 2.0, 4.0]


def test_server_can_forbid_a_retry():
    requests = []
    backend = make_backend(replying(api_error(429, headers={"x-should-retry": "false"}), requests=requests))
    with pytest.raises(ClaudeBackendError, match="HTTP 429"):
        complete(backend)
    assert len(requests) == 1


def test_retries_end_after_max_retries():
    requests = []
    backend = make_backend(replying(*[api_error(500)] * 3, requests=requests), max_retries=2)
    with pytest.raises(ClaudeBackendError, match="HTTP 500"):
        complete(backend)
    # The SDK's own retries are off, or there would be more requests.
    assert len(requests) == 3


def test_connection_error_is_translated():
    backend = make_backend(replying(httpx2.ConnectError("no route")), max_retries=0)
    with pytest.raises(ClaudeBackendError, match="APIConnectionError"):
        complete(backend)


def test_deadline_covers_all_attempts():
    clock = Clock()
    timeouts = []

    def handler(request):
        timeouts.append(request.extensions["timeout"])
        clock.now += 20
        return api_error(503)

    with pytest.raises(ClaudeBackendError, match="HTTP 503"):
        complete(make_backend(handler, clock), timeout=43)
    # 20 s + 1 s wait + 20 s leaves 2 s, no more than the next wait: no third request.
    assert [t["read"] for t in timeouts] == [43, 22]
    assert [t["connect"] for t in timeouts] == [10, 10]
    assert clock.now == 41


def test_retry_after_beyond_the_deadline_fails_without_waiting():
    clock = Clock()
    backend = make_backend(replying(api_error(429, headers={"retry-after": "3600"})), clock)
    with pytest.raises(ClaudeBackendError, match="HTTP 429"):
        complete(backend)
    assert clock.sleeps == []


def test_read_timeout_at_the_deadline_is_a_timeout_error():
    clock = Clock()

    def handler(request):
        clock.now += request.extensions["timeout"]["read"]
        raise httpx2.ReadTimeout("slow", request=request)

    with pytest.raises(TimeoutError):
        complete(make_backend(handler, clock))
    assert clock.now == 60


def test_no_request_is_sent_without_time_left():
    requests = []
    with pytest.raises(TimeoutError):
        complete(make_backend(replying(requests=requests)), timeout=0)
    assert requests == []


# --- with the summarizer, impacts and terms ---


def test_summarizer_retries_a_refusal_and_an_api_error(crawled):
    requests = []
    handler = replying(
        answer(content=[], stop_reason="refusal", input_tokens=400, output_tokens=5),
        api_error(400, "invalid_request_error"),
        answer(),
        requests=requests,
    )
    result = Summarizer(backend=make_backend(handler), verifier=FakeVerifier(), max_tokens=16000).summarize(crawled)
    check_summarized(result)
    assert result["summarization"]["model"] == MODEL
    assert result["summarization"]["prompt_tokens"] == 900
    assert result["summarization"]["completion_tokens"] == 305
    assert result["verification"]["attempts"] == 3
    errors = [a.get("error", "") for a in result["analysis"]["attempts"]]
    assert "'refusal'" in errors[0] and "HTTP 400" in errors[1]
    assert requests[0]["system"] == SYSTEM_PROMPT


def test_impacts_and_terms_survive_api_errors(crawled):
    backend = make_backend(replying(api_error(400), api_error(400)))
    summarizer = Summarizer(backend=backend, verifier=FakeVerifier())
    assert ImpactWriter(summarizer).write(crawled, SUMMARY) is None
    assert TermWriter(summarizer).write(crawled, SUMMARY) is None


def test_impacts_use_their_own_schema(crawled):
    impacts = {
        "developer": "첫 번째 문단의 변경을 확인하세요.",
        "it_professional": "두 번째 문단 일정을 점검하세요.",
        "student": "첫 번째 문단 개념을 익혀 두세요.",
    }
    requests = []
    backend = make_backend(replying(answer([{"type": "text", "text": json.dumps(impacts)}]), requests=requests))
    summarizer = Summarizer(backend=backend, verifier=FakeVerifier())
    assert ImpactWriter(summarizer).write(crawled, SUMMARY) == impacts
    assert set(requests[0]["output_config"]["format"]["schema"]["properties"]) == set(impacts)


# --- construction and environment ---


def test_construction_checks_model_key_and_effort():
    assert issubclass(ClaudeBackend, SummaryBackend)
    for model in (None, "", "  "):
        with pytest.raises(ValueError, match="LLM_MODEL is required"):
            ClaudeBackend(KEY, model=model)
    with pytest.raises(ValueError, match="LLM_EFFORT must be one of"):
        ClaudeBackend(KEY, model=MODEL, effort="maximum")


def test_bad_key_is_rejected_without_showing_it():
    with pytest.raises(ValueError) as e:
        ClaudeBackend("sk-ant-secret\nX: y", model=MODEL)
    assert "secret" not in str(e.value)


@pytest.fixture
def claude_env(monkeypatch):
    for name in ("LLM_EFFORT", "LLM_CONTEXT_SIZE", "LLM_TIMEOUT_SECONDS", "SUMMARY_MAX_TOKENS", "VLLM_MODEL",
                 "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LLM_BACKEND", "claude")
    monkeypatch.setenv("LLM_MODEL", MODEL)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    return monkeypatch


def test_environment_selects_claude(claude_env):
    # compose.yml always sets this to llama-server; the key must not go there.
    claude_env.setenv("LLM_BASE_URL", "http://llm:8000")
    summarizer = main.build_summarizer_from_env()
    backend = summarizer.backend
    assert isinstance(backend, ClaudeBackend)
    assert summarizer.model == MODEL
    assert summarizer.max_tokens == DEFAULT_CLAUDE_MAX_TOKENS
    assert summarizer.timeout == 600
    assert backend.effort == "medium"
    assert backend.context_size == DEFAULT_CLAUDE_CONTEXT_SIZE
    assert backend.base_url == "https://api.anthropic.com"
    assert str(backend.client.base_url).startswith("https://api.anthropic.com")
    assert backend.client.max_retries == 0


def test_environment_overrides(claude_env):
    claude_env.setenv("LLM_EFFORT", "Low")
    claude_env.setenv("SUMMARY_MAX_TOKENS", "12000")
    summarizer = main.build_summarizer_from_env()
    assert summarizer.backend.effort == "low"
    assert summarizer.max_tokens == 12000


@pytest.mark.parametrize(
    "name, message",
    [
        ("LLM_MODEL", "LLM_MODEL is required"),
        ("ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY is required"),
        ("OPENROUTER_API_KEY", "OPENROUTER_API_KEY is required"),
    ],
)
def test_missing_setting_is_a_clear_error(claude_env, name, message):
    claude_env.delenv(name)
    # Another credential on the machine must not be used instead of the key.
    claude_env.setenv("ANTHROPIC_AUTH_TOKEN", "other-credential")
    with pytest.raises(ValueError, match=message):
        main.build_summarizer_from_env()


def test_other_backends_keep_their_output_budget(claude_env):
    claude_env.setenv("LLM_BACKEND", "openrouter")
    assert main.build_summarizer_from_env().max_tokens == 8192


def test_key_is_never_logged(caplog):
    caplog.set_level(logging.DEBUG)
    backend = make_backend(replying(api_error(500), api_error(401, "authentication_error", "invalid x-api-key")))
    with pytest.raises(ClaudeBackendError) as e:
        complete(backend)
    assert KEY not in caplog.text
    assert KEY not in str(e.value)


def test_key_is_masked_in_the_json_logs(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "plainsecret")
    record = logging.LogRecord("poller", logging.ERROR, "", 0, "rejected plainsecret", None, None)
    assert "plainsecret" not in _formatter_from_env().format(record)
