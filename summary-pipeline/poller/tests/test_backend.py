"""Unit tests for SummaryBackend implementations (LlamaServerBackend and OpenRouterBackend)."""

import json

import httpx
import pytest

from poller.backend import (
    DEFAULT_OPENROUTER_CONTEXT_SIZE,
    DEFAULT_OPENROUTER_MODEL,
    DEFAULT_OPENROUTER_PROVIDER_ORDER,
    THINKING_BUDGET_MESSAGE,
    LlamaServerBackend,
    OpenRouterBackend,
    SummaryBackend,
)
from poller.message import InvalidMessage, check_summarized
from poller.summarize import Summarizer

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


def test_concrete_backends_implement_summary_backend():
    assert issubclass(LlamaServerBackend, SummaryBackend)
    assert issubclass(OpenRouterBackend, SummaryBackend)


def test_llama_server_backend_direct_operations():
    def handler(request):
        if request.url.path == "/health":
            return httpx.Response(200)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "gemma-local"}]})
        if request.url.path == "/props":
            return httpx.Response(200, json={"default_generation_settings": {"n_ctx": 32768}})
        if request.url.path == "/tokenize":
            return httpx.Response(200, json={"tokens": [1, 2, 3]})
        if request.url.path == "/v1/chat/completions":
            body = json.loads(request.content)
            assert body["chat_template_kwargs"] == {"enable_thinking": True}
            assert body["thinking_budget_tokens"] == 6144
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "content": json.dumps(SUMMARY),
                                "reasoning_content": "thought" + THINKING_BUDGET_MESSAGE,
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                },
            )
        return httpx.Response(404)

    backend = LlamaServerBackend(
        "http://llm:8000",
        http=httpx.Client(base_url="http://llm:8000", transport=httpx.MockTransport(handler)),
    )
    assert backend.healthy()
    assert backend.model == "gemma-local"
    assert backend.context_size == 32768
    assert backend.count_tokens("hello") == 3
    resp = backend.complete([{"role": "user", "content": "hi"}], max_tokens=8192, temperature=0.2, thinking_budget=6144, timeout=60)
    choice = resp["choices"][0]
    assert backend.hit_thinking_budget(choice, 6144)
    assert not backend.hit_thinking_budget(choice, None)


def test_openrouter_backend_requires_api_key_when_creating_client():
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY is required"):
        OpenRouterBackend(api_key="")


def test_openrouter_backend_request_body_and_reasoning_extraction():
    captured = []

    def handler(request):
        assert request.headers["Authorization"] == "Bearer sk-or-test"
        captured.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "provider": "PrimeIntellect",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(SUMMARY),
                            "reasoning": "step-by-step analysis",
                        },
                    }
                ],
                "usage": {"prompt_tokens": 400, "completion_tokens": 220},
            },
        )

    backend = OpenRouterBackend(api_key="sk-or-test")
    backend.http = httpx.Client(
        base_url=backend.base_url,
        headers={"Authorization": "Bearer sk-or-test"},
        transport=httpx.MockTransport(handler),
    )

    assert backend.healthy()
    assert backend.model == DEFAULT_OPENROUTER_MODEL
    assert backend.context_size == DEFAULT_OPENROUTER_CONTEXT_SIZE

    resp = backend.complete(
        [{"role": "user", "content": "hi"}],
        max_tokens=8192,
        temperature=0.2,
        thinking_budget=6144,
        timeout=120,
    )
    req = captured[0]
    assert req["reasoning"] == {"enabled": True, "max_tokens": 6144}
    assert "chat_template_kwargs" not in req
    assert "thinking_budget_tokens" not in req
    assert req["provider"] == {
        "order": list(DEFAULT_OPENROUTER_PROVIDER_ORDER),
        "only": list(DEFAULT_OPENROUTER_PROVIDER_ORDER),
        "allow_fallbacks": True,
        "require_parameters": True,
    }
    assert backend.extract_reasoning(resp["choices"][0]) == "step-by-step analysis"
    assert not backend.hit_thinking_budget(resp["choices"][0], 6144)

    body_no_think = backend.build_request_body(
        [{"role": "user", "content": "hi"}],
        max_tokens=2048,
        temperature=0.2,
        thinking_budget=None,
    )
    assert body_no_think["reasoning"] == {"enabled": False}


def test_openrouter_backend_omits_provider_when_order_empty():
    backend = OpenRouterBackend(
        api_key="sk-or-test",
        provider_order=(),
        http=httpx.Client(base_url="https://openrouter.ai/api", transport=httpx.MockTransport(lambda r: httpx.Response(200))),
    )
    body = backend.build_request_body([], max_tokens=100, temperature=0.2, thinking_budget=None)
    assert "provider" not in body


def test_openrouter_backend_retries_transient_errors_and_respects_retry_after():
    attempts = []
    sleeps = []

    def handler(request):
        attempts.append(request.url.path)
        if len(attempts) == 1:
            return httpx.Response(429, headers={"Retry-After": "3"}, text="rate limited")
        if len(attempts) == 2:
            return httpx.Response(503, text="upstream unavailable")
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(SUMMARY)}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    backend = OpenRouterBackend(
        api_key="sk-or-test",
        http=httpx.Client(base_url="https://openrouter.ai/api", transport=httpx.MockTransport(handler)),
        sleep=sleeps.append,
        monotonic=lambda: 0.0,
    )
    resp = backend.complete([], max_tokens=100, temperature=0.2, thinking_budget=6144, timeout=60)
    assert len(attempts) == 3
    assert sleeps == [3.0, 2.0]
    assert resp["choices"][0]["finish_reason"] == "stop"


def test_openrouter_backend_does_not_retry_client_errors():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(401, text="invalid key")

    backend = OpenRouterBackend(
        api_key="bad",
        http=httpx.Client(base_url="https://openrouter.ai/api", transport=httpx.MockTransport(handler)),
        sleep=lambda _: None,
    )
    with pytest.raises(httpx.HTTPStatusError):
        backend.complete([], max_tokens=100, temperature=0.2, thinking_budget=6144, timeout=60)
    assert len(calls) == 1


def test_openrouter_backend_with_summarizer_runs_full_v3_flow(crawled, caplog):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps(SUMMARY), "reasoning": "verified facts"},
                    }
                ],
                "usage": {"prompt_tokens": 510, "completion_tokens": 390},
            },
        )

    backend = OpenRouterBackend(
        api_key="sk-or-test",
        http=httpx.Client(base_url="https://openrouter.ai/api", transport=httpx.MockTransport(handler)),
    )
    summarizer = Summarizer(backend=backend, verifier=FakeVerifier())

    with caplog.at_level("INFO", logger="poller"):
        result = summarizer.summarize(crawled)

    check_summarized(result)
    assert result["summarization"]["model"] == DEFAULT_OPENROUTER_MODEL
    assert result["verification"]["status"] == "verified"
    assert any("thinking 14 chars" in m for m in caplog.messages)


def test_openrouter_count_tokens_conservative_upper_bound(crawled):
    backend = OpenRouterBackend(
        api_key="sk-or-test",
        context_size=12000,
        http=httpx.Client(base_url="https://openrouter.ai/api", transport=httpx.MockTransport(lambda r: httpx.Response(404))),
    )
    # 12000 - 8192 - 2816 = 992 budget; 2000 Korean chars -> 1200 est tokens > 992
    summarizer = Summarizer(backend=backend, verifier=FakeVerifier())
    crawled["content"]["text"] = "가" * 2000
    with pytest.raises(InvalidMessage, match="over the 992-token budget"):
        summarizer.summarize(crawled)


def test_impact_writer_and_term_writer_use_openrouter_backend(crawled):
    from poller.impacts import ImpactWriter
    from poller.message import IMPACTS_SCHEMA
    from poller.terms import (
        TERMS_EXPLAIN_SCHEMA,
        TERMS_EXTRACT_SCHEMA,
        TERMS_FILTER_SCHEMA,
        TermWriter,
    )

    impacts_resp = {
        "developer": "첫 번째 문단의 변경을 확인하세요.",
        "it_professional": "두 번째 문단 일정을 점검하세요.",
        "student": "첫 번째 문단 개념을 익혀 두세요.",
    }
    extract_resp = {"candidates": ["paragraph"]}
    filter_resp = {
        "decisions": [
            {
                "candidate": "paragraph",
                "reason": "문단 개념",
                "decision": "keep",
                "name": "paragraph",
            }
        ]
    }
    explain_resp = {
        "terms": [
            {
                "name": "paragraph",
                "expansion": "",
                "category": "dev",
                "definition": "문서를 이루는 문단 단위예요.",
                "example": "첫 번째 문단을 읽어 보세요.",
            }
        ]
    }
    summary = {
        "title_ko": "제목",
        "summary": "요약 문장이다.",
        "category": "dev",
        "key_points": [
            {"text": "First paragraph 핵심 요약", "evidence": ["First paragraph of the article."]},
            {"text": "Second paragraph 핵심 요약", "evidence": ["Second paragraph of the article."]},
            {"text": "Some post title 핵심 요약", "evidence": ["Some post title"]},
        ],
    }

    captured = []
    responses = [impacts_resp, extract_resp, filter_resp, explain_resp]

    def handler(request):
        captured.append(json.loads(request.content))
        body = responses.pop(0)
        return httpx.Response(
            200,
            json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(body)}}]},
        )

    backend = OpenRouterBackend(
        api_key="sk-or-test",
        http=httpx.Client(base_url="https://openrouter.ai/api", transport=httpx.MockTransport(handler)),
    )
    summarizer = Summarizer(backend=backend, verifier=FakeVerifier())

    impacts = ImpactWriter(summarizer).write(crawled, summary)
    terms = TermWriter(summarizer).write(crawled, summary)

    assert impacts == impacts_resp
    assert len(terms) == 1 and terms[0]["name"] == "paragraph"
    assert len(captured) == 4
    expected_schemas = [
        IMPACTS_SCHEMA,
        TERMS_EXTRACT_SCHEMA,
        TERMS_FILTER_SCHEMA,
        TERMS_EXPLAIN_SCHEMA,
    ]
    for req, schema in zip(captured, expected_schemas):
        assert req["reasoning"] == {"enabled": False}
        assert req["response_format"]["json_schema"]["schema"] == schema
        assert req["provider"]["order"] == list(DEFAULT_OPENROUTER_PROVIDER_ORDER)
