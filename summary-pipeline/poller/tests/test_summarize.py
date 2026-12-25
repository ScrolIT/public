"""Summarizer against fake llama-server and fake Jev verifier."""

import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from poller.message import InvalidMessage, check_summarized
from poller.summarize import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_THINKING_BUDGET,
    PROMPT_VERSION,
    SCHEMA_VERSION,
    SYSTEM_PROMPT,
    THINKING_BUDGET_MESSAGE,
    Summarizer,
    build_user_prompt,
)

# The category codes of the backend's category table (V2__domain_tables.sql).
CATEGORIES = ("ai", "dev", "tech", "hardware", "security", "policy", "biz")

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

SUMMARY_SOFT = {
    "title_ko": "일부 게시물 제목",
    "summary": "기사의 첫 번째 문단과 두 번째 문단을 요약한 내용이다.",
    "category": "dev",
    "key_points": [
        # Minor wording diff ("this article" vs "the article") rescued only in step 3 soft mode.
        {"text": "첫 번째 문단 핵심 내용", "evidence": ["First paragraph of this article."]},
        {"text": "두 번째 문단 핵심 내용", "evidence": ["Second paragraph of the article."]},
        {"text": "게시물 핵심 제목", "evidence": ["Some post title"]},
    ],
}


class FakeVerifier:
    def __init__(self, score_plan=None, error=None, model="typesafe/jev-1.14"):
        self.model = model
        self.score_plan = list(score_plan) if score_plan is not None else [[0.95, 0.92, 0.90]]
        self.error = error
        self.calls = []

    def score_lines(self, key_points, *, deadline=None, published_date=None):
        self.calls.append(key_points)
        if self.error:
            raise self.error
        idx = min(len(self.calls) - 1, len(self.score_plan) - 1)
        return self.score_plan[idx]


def fake_server(
    token_count=100,
    n_ctx=32768,
    finish_reason="stop",
    calls=None,
    requests=None,
    responses=None,
    verifier=None,
    reasoning=None,
):
    """Return a Summarizer whose HTTP client talks to a fake llama-server."""
    seq = list(responses) if responses is not None else None

    def handler(request):
        if calls is not None:
            calls.append(request.url.path)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "gemma-4-26b-a4b-it-qat-q4_0"}]})
        if request.url.path == "/health":
            return httpx.Response(200)
        if request.url.path == "/props":
            return httpx.Response(200, json={"default_generation_settings": {"n_ctx": n_ctx}, "total_slots": 1})
        if request.url.path == "/tokenize":
            # Like llama-server: the text is read from "content" only, and a
            # request without it gets an empty list, not an error.
            body = json.loads(request.content)
            tokens = list(range(token_count)) if "content" in body else []
            return httpx.Response(200, json={"tokens": tokens})
        if request.url.path == "/v1/chat/completions":
            if requests is not None:
                requests.append(json.loads(request.content))
            if seq is not None:
                item = seq.pop(0)
                if isinstance(item, tuple):
                    fr, content = item
                else:
                    fr, content = "stop", json.dumps(item)
            else:
                fr, content = finish_reason, json.dumps(SUMMARY)
            return httpx.Response(
                200,
                json={
                    "choices": [{"finish_reason": fr, "message": {"content": content, "reasoning_content": reasoning}}],
                    "usage": {"prompt_tokens": 332, "completion_tokens": 178},
                },
            )
        return httpx.Response(404)

    summarizer = Summarizer("http://llm", verifier=verifier or FakeVerifier())
    summarizer.http = httpx.Client(base_url="http://llm", transport=httpx.MockTransport(handler))
    return summarizer


def test_summarize_builds_a_valid_verified_v3_result(crawled):
    requests = []
    verifier = FakeVerifier([[0.94, 0.96, 0.91]])
    result = fake_server(requests=requests, verifier=verifier).summarize(crawled)

    check_summarized(result)
    assert result["schema_version"] == SCHEMA_VERSION == 3
    assert result["summarization"]["prompt_version"] == PROMPT_VERSION == 5
    assert result["article"] == crawled
    assert result["summary"] == SUMMARY
    assert result["summarization"]["model"] == "gemma-4-26b-a4b-it-qat-q4_0"
    assert result["summarization"]["prompt_tokens"] == 332
    assert result["summarization"]["completion_tokens"] == 178
    assert len(requests) == 1
    assert requests[0]["temperature"] == 0.2
    assert result["verification"] == {
        "status": "verified",
        "verifier_model": "typesafe/jev-1.14",
        "verifier_version": 2,
        "attempts": 1,
        "selected_attempt": 1,
        "match_mode": "strict",
        "lines": [
            {"passed": True, "quote_match": "strict", "score": 0.94, "rule": {"context_terms": [], "unseen": []}},
            {"passed": True, "quote_match": "strict", "score": 0.96, "rule": {"context_terms": [], "unseen": []}},
            {"passed": True, "quote_match": "strict", "score": 0.91, "rule": {"context_terms": [], "unseen": []}},
        ],
    }


def test_summarize_regenerates_on_attempt_2_with_feedback_and_sums_tokens(crawled):
    requests = []
    verifier = FakeVerifier([[0.90, 0.20, 0.91], [0.92, 0.88, 0.93]])
    result = fake_server(requests=requests, verifier=verifier).summarize(crawled)

    check_summarized(result)
    assert len(requests) == 2
    assert requests[1]["temperature"] == 0.2
    assert len(requests[1]["messages"]) == 4
    assert requests[1]["messages"][2]["role"] == "assistant"
    assert "Line 2" in requests[1]["messages"][3]["content"]
    assert result["summarization"]["prompt_tokens"] == 664
    assert result["summarization"]["completion_tokens"] == 356
    assert result["verification"]["status"] == "verified"
    assert result["verification"]["attempts"] == 2
    assert result["verification"]["selected_attempt"] == 2
    assert result["verification"]["match_mode"] == "strict"


def test_summarize_uses_soft_match_on_attempt_3(crawled):
    requests = []
    verifier = FakeVerifier([[0.95, 0.95, 0.95]] * 3)
    result = fake_server(
        requests=requests,
        responses=[SUMMARY_SOFT, SUMMARY_SOFT, SUMMARY_SOFT],
        verifier=verifier,
    ).summarize(crawled)

    check_summarized(result)
    assert len(requests) == 3
    assert [r["temperature"] for r in requests] == [0.2, 0.2, 0.5]
    assert result["verification"]["status"] == "verified"
    assert result["verification"]["attempts"] == 3
    assert result["verification"]["selected_attempt"] == 3
    assert result["verification"]["match_mode"] == "soft"
    assert result["verification"]["lines"][0]["quote_match"] == "soft"


def test_summarize_publishes_best_of_3_as_unverified_when_all_attempts_fail(crawled):
    s_att1 = json.loads(json.dumps(SUMMARY))
    s_att1["title_ko"] = "1차"
    s_att2 = json.loads(json.dumps(SUMMARY))
    s_att2["title_ko"] = "2차-최선"
    s_att3 = json.loads(json.dumps(SUMMARY))
    s_att3["title_ko"] = "3차"

    verifier = FakeVerifier(
        [
            [0.80, 0.20, 0.20],  # 1 passed line
            [0.85, 0.78, 0.30],  # 2 passed lines -> best
            [0.95, 0.10, 0.10],  # 1 passed line
        ]
    )
    result = fake_server(responses=[s_att1, s_att2, s_att3], verifier=verifier).summarize(crawled)

    check_summarized(result)
    assert result["summary"]["title_ko"] == "2차-최선"
    assert result["verification"]["status"] == "unverified"
    assert result["verification"]["attempts"] == 3
    assert result["verification"]["selected_attempt"] == 2
    assert result["verification"]["match_mode"] == "strict"
    assert [l["passed"] for l in result["verification"]["lines"]] == [True, True, False]


def test_summarize_recovers_after_bad_generation_on_first_attempt(crawled):
    requests = []
    verifier = FakeVerifier([[0.90, 0.90, 0.90]])
    result = fake_server(
        requests=requests,
        responses=[("length", "{}"), SUMMARY],
        verifier=verifier,
    ).summarize(crawled)

    check_summarized(result)
    assert len(requests) == 2
    # Attempt 2 had no prior valid summary, so it sends a fresh [system, user] prompt.
    assert len(requests[1]["messages"]) == 2
    assert result["verification"]["status"] == "verified"
    assert result["verification"]["attempts"] == 2
    assert result["verification"]["selected_attempt"] == 2


def test_verifier_errors_propagate_without_fallback(crawled):
    verifier = FakeVerifier(error=RuntimeError("Jev HTTP 500"))
    with pytest.raises(RuntimeError, match="Jev HTTP 500"):
        fake_server(verifier=verifier).summarize(crawled)


def test_request_asks_for_category_and_evidence(crawled):
    requests = []
    fake_server(requests=requests).summarize(crawled)
    schema = requests[0]["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["category"]["enum"] == list(CATEGORIES)
    assert schema["properties"]["key_points"]["items"]["required"] == ["text", "evidence"]
    assert schema["properties"]["key_points"]["items"]["properties"]["evidence"]["maxItems"] == 3
    assert requests[0]["max_tokens"] == DEFAULT_MAX_TOKENS


def test_request_turns_thinking_on_with_a_budget(crawled):
    requests = []
    fake_server(requests=requests).summarize(crawled)
    assert requests[0]["chat_template_kwargs"] == {"enable_thinking": True}
    assert requests[0]["thinking_budget_tokens"] == DEFAULT_THINKING_BUDGET
    assert requests[0]["reasoning_budget_message"] == THINKING_BUDGET_MESSAGE
    # The answer must fit after a thinking block that used the whole budget.
    assert DEFAULT_MAX_TOKENS - DEFAULT_THINKING_BUDGET >= 1536


def test_thinking_can_be_turned_off(crawled):
    requests = []
    summarizer = fake_server(requests=requests)
    summarizer.thinking_budget = None
    summarizer.summarize(crawled)
    assert requests[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert "thinking_budget_tokens" not in requests[0]
    assert "reasoning_budget_message" not in requests[0]


def test_thinking_that_hit_the_budget_is_a_warning(crawled, caplog):
    reasoning = "Long analysis" + THINKING_BUDGET_MESSAGE
    with caplog.at_level("INFO", logger="poller"):
        fake_server(reasoning=reasoning).summarize(crawled)
    hits = [r for r in caplog.records if "thinking budget" in r.getMessage()]
    assert hits and hits[0].levelname == "WARNING"


def test_thinking_within_the_budget_is_logged_as_info(crawled, caplog):
    with caplog.at_level("INFO", logger="poller"):
        fake_server(reasoning="Short analysis.").summarize(crawled)
    records = [r for r in caplog.records if "thinking" in r.getMessage()]
    assert records and all(r.levelname == "INFO" for r in records)


def test_prompt_explains_every_category_code():
    # The schema's enum and the prompt's list must not drift apart.
    for code in CATEGORIES:
        assert f"  - {code}: " in SYSTEM_PROMPT


def test_model_name_is_asked_once(crawled):
    calls = []
    summarizer = fake_server(calls=calls)
    summarizer.summarize(crawled)
    summarizer.summarize(crawled)
    assert calls.count("/v1/models") == 1


def test_configured_model_name_skips_the_lookup(crawled):
    calls = []
    summarizer = fake_server(calls=calls)
    summarizer._model = "my-model"
    summarizer.summarize(crawled)
    assert "/v1/models" not in calls


# Budget: 32768 n_ctx - 8192 max_tokens - 2816 overhead = 21760.
@pytest.mark.parametrize("count", [100, 21760])
def test_text_within_the_budget_is_summarized(crawled, count):
    fake_server(token_count=count).summarize(crawled)


def test_text_over_the_budget_is_not_summarized(crawled):
    calls = []
    with pytest.raises(InvalidMessage, match="21761 tokens, over the 21760-token budget"):
        fake_server(token_count=21761, calls=calls).summarize(crawled)
    assert "/v1/chat/completions" not in calls


def test_budget_follows_the_context_per_request(crawled):
    # --ctx-size 32768 --parallel 2 gives each request 16384 tokens: 16384 - 8192 - 2816 = 5376.
    with pytest.raises(InvalidMessage, match="over the 5376-token budget"):
        fake_server(token_count=10000, n_ctx=16384).summarize(crawled)


def test_tokens_are_counted_from_the_text(crawled):
    # A request the server cannot read would count 0 tokens and pass every
    # article; the fake server only counts text sent under "content".
    with pytest.raises(InvalidMessage):
        fake_server(token_count=40000).summarize(crawled)


def test_context_size_is_asked_once(crawled):
    calls = []
    summarizer = fake_server(calls=calls)
    summarizer.summarize(crawled)
    summarizer.summarize(crawled)
    assert calls.count("/props") == 1


def test_cut_off_generation_is_an_error_when_all_attempts_fail(crawled):
    with pytest.raises(ValueError, match="length"):
        fake_server(finish_reason="length").summarize(crawled)


def test_healthy_follows_the_health_endpoint():
    assert fake_server().healthy()


def test_unreachable_server_is_not_healthy():
    def refuse(request):
        raise httpx.ConnectError("connection refused")

    down = Summarizer("http://llm")
    down.http = httpx.Client(base_url="http://llm", transport=httpx.MockTransport(refuse))
    assert not down.healthy()


def test_prompt_fits_the_overhead_reserve():
    # SYSTEM_PROMPT v3 measured 3,026 characters / 760 tokens with gemma-4-26b-a4b-it-q6_k.
    assert len(SYSTEM_PROMPT) <= 3200


def test_summarize_stops_retrying_when_deadline_exceeded_with_candidate(crawled):
    now = [0.0]

    def clock():
        return now[0]

    class AdvancingVerifier(FakeVerifier):
        def score_lines(self, key_points, *, deadline=None, published_date=None):
            now[0] += 1600.0
            return super().score_lines(key_points, deadline=deadline, published_date=published_date)

    requests = []
    summarizer = fake_server(requests=requests, verifier=AdvancingVerifier([[0.90, 0.20, 0.90]]))
    summarizer.deadline_seconds = 1500.0
    summarizer._monotonic = clock

    result = summarizer.summarize(crawled)
    check_summarized(result)
    assert len(requests) == 1
    assert result["verification"]["status"] == "unverified"
    assert result["verification"]["attempts"] == 1
    assert result["verification"]["selected_attempt"] == 1


def test_summarize_raises_when_deadline_exceeded_without_candidate(crawled):
    now = [0.0]

    def clock():
        return now[0]

    def slow_fail_handler(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "gemma-4-26b-a4b-it-qat-q4_0"}]})
        if request.url.path == "/props":
            return httpx.Response(200, json={"default_generation_settings": {"n_ctx": 32768}, "total_slots": 1})
        if request.url.path == "/tokenize":
            return httpx.Response(200, json={"tokens": [0] * 100})
        if request.url.path == "/v1/chat/completions":
            now[0] += 1600.0
            return httpx.Response(
                200,
                json={
                    "choices": [{"finish_reason": "length", "message": {"content": "{}"}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                },
            )
        return httpx.Response(404)

    summarizer = Summarizer("http://llm", verifier=FakeVerifier(), deadline_seconds=1500.0, monotonic=clock)
    summarizer.http = httpx.Client(base_url="http://llm", transport=httpx.MockTransport(slow_fail_handler))
    with pytest.raises(ValueError, match="all summary attempts failed"):
        summarizer.summarize(crawled)


def test_compare_models_evaluate_validates_v3_summary(crawled):
    mod_path = Path(__file__).resolve().parents[1] / "model-eval" / "compare_models.py"
    spec = importlib.util.spec_from_file_location("compare_models", mod_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def handler(request):
        return httpx.Response(
            200,
            json={
                "provider": "test-provider",
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(SUMMARY)}}],
                "usage": {"prompt_tokens": 300, "completion_tokens": 150},
            },
        )

    client = httpx.Client(base_url="http://llm", transport=httpx.MockTransport(handler))
    rec = mod.evaluate(client, "test-model", 1, crawled, "same")
    assert rec["outcome"] == "ok"
    assert rec["summary"] == SUMMARY


def test_summarize_records_analysis_attempts_across_regeneration_and_generation_error(crawled):
    verifier = FakeVerifier([[0.90, 0.20, 0.91], [0.92, 0.88, 0.93]])
    result = fake_server(
        responses=[
            SUMMARY,
            ("stop", '{"title_ko": "broken"}'),
            SUMMARY,
        ],
        verifier=verifier,
    ).summarize(crawled)

    check_summarized(result)
    attempts = result["analysis"]["attempts"]
    assert len(attempts) == 3
    assert attempts[0] == {
        "attempt": 1,
        "key_points": SUMMARY["key_points"],
        "scores": [0.90, 0.20, 0.91],
    }
    assert attempts[1]["attempt"] == 2
    assert "invalid summary schema" in attempts[1]["error"]
    assert "key_points" not in attempts[1]
    assert attempts[2] == {
        "attempt": 3,
        "key_points": SUMMARY["key_points"],
        "scores": [0.92, 0.88, 0.93],
    }


def test_summarize_records_analysis_when_deadline_exceeded_before_verification(crawled):
    now = [0.0]
    completions = [0]

    def clock():
        return now[0]

    def handler(request):
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "gemma-4-26b-a4b-it-q6_k"}]})
        if request.url.path == "/props":
            return httpx.Response(200, json={"default_generation_settings": {"n_ctx": 32768}, "total_slots": 1})
        if request.url.path == "/tokenize":
            return httpx.Response(200, json={"tokens": [0] * 100})
        if request.url.path == "/v1/chat/completions":
            completions[0] += 1
            if completions[0] == 2:
                now[0] += 1600.0
            return httpx.Response(
                200,
                json={
                    "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(SUMMARY)}}],
                    "usage": {"prompt_tokens": 300, "completion_tokens": 150},
                },
            )
        return httpx.Response(404)

    summarizer = Summarizer(
        "http://llm",
        verifier=FakeVerifier([[0.90, 0.20, 0.91]]),
        deadline_seconds=1500.0,
        monotonic=clock,
    )
    summarizer.http = httpx.Client(base_url="http://llm", transport=httpx.MockTransport(handler))
    result = summarizer.summarize(crawled)

    check_summarized(result)
    attempts = result["analysis"]["attempts"]
    assert len(attempts) == 2
    assert attempts[0] == {
        "attempt": 1,
        "key_points": SUMMARY["key_points"],
        "scores": [0.90, 0.20, 0.91],
    }
    assert attempts[1]["attempt"] == 2
    assert attempts[1]["key_points"] == SUMMARY["key_points"]
    assert "deadline" in attempts[1]["error"]
    assert "scores" not in attempts[1]


def test_build_user_prompt_includes_published_or_crawled_date(crawled):
    with_pub = dict(crawled, published_at="2026-12-06T19:30:00Z", crawled_at="2026-12-06T20:36:58Z")
    prompt_pub = build_user_prompt(with_pub, "Body")
    assert "Published: 2026-12-06\n\nArticle:\nBody" in prompt_pub

    no_pub = dict(crawled, published_at=None, crawled_at="2026-12-07T01:00:00Z")
    prompt_crawled = build_user_prompt(no_pub, "Body")
    assert "Crawled: 2026-12-07\n\nArticle:\nBody" in prompt_crawled
    assert "Published:" not in prompt_crawled
