"""Term writer against a fake llama-server."""

import json

import httpx

from poller.main import summarize_article
from poller.message import check_summarized, validate_terms
from poller.terms import (
    EXTRACT_TERMS_PROMPT,
    FILTER_TERMS_PROMPT,
    TERMS_EXPLAIN_SCHEMA,
    TERMS_EXTRACT_SCHEMA,
    TERMS_FILTER_SCHEMA,
    TERMS_PROMPT,
    TermWriter,
    base_name,
    check_candidates,
    check_terms,
    find_disallowed_chars,
    format_term_name,
    select_filtered_terms,
    validate_explain,
    validate_extract,
    validate_filter,
)

TERMS = [
    {
        "name": "MiB (메비바이트)",
        "category": "tech",
        "definition": "데이터 크기를 2의 거듭제곱으로 세는 단위예요. 1 MiB는 1,048,576바이트예요.",
        "example": "파일 크기가 1 MiB를 넘으면 나눠서 보내야 해요.",
    },
    {
        "name": "리전",
        "category": "dev",
        "definition": "클라우드 서비스가 서버를 두는 지역 단위예요.",
        "example": "서울 리전에 서버를 두면 국내 사용자에게 더 빨라요.",
    },
]

EXPLAIN_OK = {
    "terms": [
        {
            "name": "MiB",
            "expansion": "메비바이트",
            "category": "tech",
            "definition": TERMS[0]["definition"],
            "example": TERMS[0]["example"],
        },
        {
            "name": "리전",
            "expansion": "",
            "category": "dev",
            "definition": TERMS[1]["definition"],
            "example": TERMS[1]["example"],
        },
    ]
}

EXTRACT_OK = {"candidates": ["MiB", "리전"]}
FILTER_OK = {
    "decisions": [
        {"candidate": "MiB", "reason": "이진 접두어 단위", "decision": "keep", "name": "MiB"},
        {"candidate": "리전", "reason": "클라우드 인프라 개념", "decision": "keep", "name": "리전"},
    ]
}


class FakeSummarizer:
    """The parts of Summarizer the writer uses: its HTTP client and model name."""

    def __init__(self, handler, result=None):
        self.http = httpx.Client(base_url="http://llm", transport=httpx.MockTransport(handler))
        self.model = "gemma-4-26b-a4b-it-q6_k"
        self.result = result

    def summarize(self, article):
        return self.result


def server(responses=None, requests=None):
    """Serve a sequence of (status, finish_reason, content) tuples, or default 3-step responses."""
    queue = list(
        responses
        if responses is not None
        else [
            (200, "stop", EXTRACT_OK),
            (200, "stop", FILTER_OK),
            (200, "stop", EXPLAIN_OK),
        ]
    )

    def handler(request):
        if requests is not None:
            requests.append(json.loads(request.content))
        status, finish_reason, content = queue.pop(0) if queue else (500, "stop", "")
        if status != 200:
            return httpx.Response(status)
        body = content if isinstance(content, str) else json.dumps(content)
        return httpx.Response(200, json={"choices": [{"finish_reason": finish_reason, "message": {"content": body}}]})

    return handler


def test_writes_the_terms(crawled, summarized):
    requests = []
    writer = TermWriter(FakeSummarizer(server(requests=requests)))

    assert writer.write(crawled, summarized["summary"]) == TERMS
    assert len(requests) == 3

    extract_req, filter_req, explain_req = requests
    for req in requests:
        assert req["model"] == "gemma-4-26b-a4b-it-q6_k"
        assert req["chat_template_kwargs"] == {"enable_thinking": False}

    assert extract_req["messages"][0]["content"] == EXTRACT_TERMS_PROMPT
    assert summarized["summary"]["key_points"][0]["text"] in extract_req["messages"][1]["content"]
    assert crawled["content"]["text"] not in extract_req["messages"][1]["content"]
    assert extract_req["response_format"]["json_schema"]["schema"] == TERMS_EXTRACT_SCHEMA

    assert filter_req["messages"][0]["content"] == FILTER_TERMS_PROMPT
    assert "Candidates:\n- MiB\n- 리전" in filter_req["messages"][1]["content"]
    assert crawled["content"]["text"] not in filter_req["messages"][1]["content"]
    assert filter_req["response_format"]["json_schema"]["schema"] == TERMS_FILTER_SCHEMA

    assert explain_req["messages"][0]["content"] == TERMS_PROMPT
    assert "Approved terms:\n- MiB\n- 리전" in explain_req["messages"][1]["content"]
    assert crawled["content"]["text"] in explain_req["messages"][1]["content"]
    assert explain_req["response_format"]["json_schema"]["schema"] == TERMS_EXPLAIN_SCHEMA


def test_model_schema_requires_every_field():
    assert validate_extract(EXTRACT_OK) is None
    assert validate_extract({"candidates": []}) is None
    assert validate_extract({"candidates": [f"term{i}" for i in range(8)]}) is None
    assert validate_extract({"candidates": [f"term{i}" for i in range(9)]}) is not None
    assert validate_extract({"candidates": ["a"]}) is not None
    assert validate_extract({}) is not None

    assert validate_filter(FILTER_OK) is None
    assert validate_filter({"decisions": []}) is None
    eight_decisions = [
        {"candidate": f"term{i}", "reason": "ok", "decision": "keep", "name": f"term{i}"} for i in range(8)
    ]
    assert validate_filter({"decisions": eight_decisions}) is None
    assert validate_filter({"decisions": eight_decisions + [eight_decisions[0]]}) is not None
    assert validate_filter({"decisions": [{"candidate": "MiB", "decision": "keep"}]}) is not None

    assert validate_terms({"terms": TERMS}) is None
    assert validate_terms({"terms": []}) is None
    assert validate_terms({"terms": [{k: v for k, v in TERMS[0].items() if k != "example"}]}) is not None
    assert validate_terms({"terms": [{**TERMS[0], "category": "science"}]}) is not None
    assert validate_terms({"terms": TERMS * 3}) is not None

    assert validate_explain(EXPLAIN_OK) is None
    assert validate_explain({"terms": []}) is None
    assert validate_explain({"terms": [{k: v for k, v in EXPLAIN_OK["terms"][0].items() if k != "expansion"}]}) is not None
    assert validate_explain({"terms": [{**EXPLAIN_OK["terms"][0], "category": "science"}]}) is not None
    assert validate_explain({"terms": EXPLAIN_OK["terms"] * 3}) is not None


def test_base_name_drops_the_expansion():
    assert base_name("LLM (대규모 언어 모델)") == "LLM"
    assert base_name("리전") == "리전"


def test_format_term_name_merges_and_guards_edges():
    assert format_term_name("로컬 우선", "Local-first") == "로컬 우선 (Local-first)"
    assert format_term_name("로컬 우선", "(Local-first)") == "로컬 우선 (Local-first)"
    assert format_term_name("Markdown", "") == "Markdown"
    assert format_term_name("CGO", "cgo") == "CGO"
    assert format_term_name("TTFB (old)", "Time To First Byte") == "TTFB (Time To First Byte)"
    assert format_term_name("용어", "nested (parens)") == "용어"
    assert format_term_name("전사", "तranscription") == "전사"
    assert format_term_name("a" * 95, "b" * 10) == "a" * 95


def test_find_disallowed_chars():
    assert find_disallowed_chars("로컬 우선 (Local-first), Güntner, 5μs, 1,024바이트!") == []
    assert find_disallowed_chars("음성이나 오디오 데이터를 듣고 이를 텍िस्ट트 형태의 문자로 변환하는 작업을 의미해요.") == ["ि", "स", "्", "ट"]
    assert find_disallowed_chars("키릴 Д, 한자 漢字, 가나 あカ, 단독 자모 ㄱ, 제어\x00문자") == ["Д", "漢", "字", "あ", "カ", "ㄱ", "\x00"]


def test_drops_terms_with_disallowed_characters():
    summary = {"key_points": [{"text": "음성 전사와 리전 확장"}]}
    terms = [
        {
            "name": "전사",
            "expansion": "Transcription",
            "category": "ai",
            "definition": "음성이나 오디오 데이터를 듣고 이를 텍िस्ट트 형태의 문자로 변환하는 작업을 의미해요.",
            "example": "AI 기술을 활용하면 긴 인터뷰 영상도 몇 초 만에 자동으로 전사할 수 있어요.",
        },
        {
            **EXPLAIN_OK["terms"][1],
            "example": "서울 리전에 서버를 두면 빠르고 Д 안정적이에요.",
        },
    ]

    assert check_terms(terms, summary) == []


def test_drops_a_term_the_summary_lacks():
    summary = {"key_points": [{"text": "메시지 크기 한도를 1 MiB로 확대"}]}
    terms = [EXPLAIN_OK["terms"][0], {**EXPLAIN_OK["terms"][1], "name": "샤딩"}]

    assert [t["name"] for t in check_terms(terms, summary)] == ["MiB (메비바이트)"]


def test_drops_common_and_repeated_terms():
    summary = {"key_points": [{"text": "AI 기능이 늘고 리전도 늘었다"}]}
    terms = [{**TERMS[1], "name": "AI"}, TERMS[1], {**TERMS[1], "name": "리전 (region)"}]

    assert [t["name"] for t in check_terms(terms, summary)] == ["리전"]


def test_drops_unapproved_terms_in_check_terms():
    summary = {"key_points": [{"text": "메시지 크기 한도를 1 MiB로 확대하고 리전에 적용"}]}

    assert [t["name"] for t in check_terms(EXPLAIN_OK["terms"], summary, allowed=["MiB"])] == ["MiB (메비바이트)"]


def test_stops_after_extract_when_no_candidates(crawled, summarized):
    for extract_body in ({"candidates": []}, {"candidates": ["AI", "없는단어"]}):
        requests = []
        writer = TermWriter(FakeSummarizer(server([(200, "stop", extract_body)], requests=requests)))
        assert writer.write(crawled, summarized["summary"]) is None
        assert len(requests) == 1


def test_stops_after_filter_when_all_dropped(crawled, summarized):
    requests = []
    drop_all = {
        "decisions": [
            {"candidate": "MiB", "reason": "기초 단위", "decision": "drop", "name": ""},
            {"candidate": "리전", "reason": "일반 개념", "decision": "drop", "name": ""},
        ]
    }
    writer = TermWriter(FakeSummarizer(server([(200, "stop", EXTRACT_OK), (200, "stop", drop_all)], requests=requests)))
    assert writer.write(crawled, summarized["summary"]) is None
    assert len(requests) == 2


def test_shortens_long_candidate_in_filter(crawled):
    summary = {
        "key_points": [
            {"text": "CGO 미사용 구현을 통해 크로스 컴파일 단순화"},
            {"text": "메모리 안전성 개선"},
            {"text": "빌드 속도 향상"},
        ]
    }
    requests = []
    cgo_term = {
        "name": "CGO",
        "category": "dev",
        "definition": "Go 코드에서 C 언어로 작성된 함수를 호출할 수 있게 해주는 기능이에요.",
        "example": "순수 Go 환경에서는 CGO를 끄고 정적 바이너리를 빌드하기도 해요.",
    }
    responses = [
        (200, "stop", {"candidates": ["CGO 미사용 구현"]}),
        (
            200,
            "stop",
            {
                "decisions": [
                    {
                        "candidate": "CGO 미사용 구현",
                        "reason": "핵심 기술 용어만 남김",
                        "decision": "keep",
                        "name": "CGO",
                    }
                ]
            },
        ),
        (
            200,
            "stop",
            {"terms": [{**cgo_term, "expansion": ""}]},
        ),
    ]
    writer = TermWriter(FakeSummarizer(server(responses, requests=requests)))

    assert writer.write(crawled, summary) == [cgo_term]
    assert "Approved terms:\n- CGO" in requests[2]["messages"][1]["content"]


def test_check_candidates_and_select_filtered_terms():
    summary = {"key_points": [{"text": "AI와 CGO 미사용 구현에 리전 적용"}]}
    assert check_candidates(["AI", "CGO 미사용 구현 (desc)", "리전", "리전", "없는용어"], summary) == [
        "CGO 미사용 구현",
        "리전",
    ]
    decisions = [
        {"candidate": "CGO 미사용 구현", "reason": "핵심만 추출", "decision": "keep", "name": "CGO"},
        {"candidate": "리전", "reason": "일반 개념", "decision": "drop", "name": ""},
    ]
    assert select_filtered_terms(decisions, summary) == ["CGO"]


def test_select_filtered_terms_caps_at_five():
    summary = {"key_points": [{"text": "alpha bravo charlie delta echo foxtrot"}]}
    decisions = [
        {"candidate": word, "reason": "keep", "decision": "keep", "name": word}
        for word in ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot")
    ]
    assert select_filtered_terms(decisions, summary) == ["alpha", "bravo", "charlie", "delta", "echo"]


def test_failures_return_none(crawled, summarized):
    cases = [
        [(500, "stop", "")],
        [(200, "length", EXTRACT_OK)],
        [(200, "stop", "not json")],
        [(200, "stop", {"wrong": []})],
        [(200, "stop", EXTRACT_OK), (500, "stop", "")],
        [(200, "stop", EXTRACT_OK), (200, "stop", "not json")],
        [(200, "stop", EXTRACT_OK), (200, "stop", {"decisions": [{"candidate": "MiB"}]})],
        [(200, "stop", EXTRACT_OK), (200, "stop", FILTER_OK), (500, "stop", "")],
        [(200, "stop", EXTRACT_OK), (200, "stop", FILTER_OK), (200, "length", {"terms": TERMS})],
        [(200, "stop", EXTRACT_OK), (200, "stop", FILTER_OK), (200, "stop", {"terms": [{"name": "리전"}]})],
        [(200, "stop", EXTRACT_OK), (200, "stop", FILTER_OK), (200, "stop", {"terms": []})],
    ]
    for responses in cases:
        assert TermWriter(FakeSummarizer(server(responses))).write(crawled, summarized["summary"]) is None


def test_timeout_budget_stops_later_step(crawled, summarized):
    ticks = iter([0.0, 121.0])
    writer = TermWriter(FakeSummarizer(server()), timeout=120, monotonic=lambda: next(ticks))
    assert writer.write(crawled, summarized["summary"]) is None


def test_result_carries_the_terms_and_matches_the_schema(summarized):
    crawled = summarized["article"]
    writer = TermWriter(FakeSummarizer(server()))

    result = summarize_article(crawled, FakeSummarizer(server(), result=summarized), term_writer=writer)

    assert result["terms"] == TERMS
    assert all("expansion" not in t for t in result["terms"])
    check_summarized(result)


def test_result_is_published_without_terms_when_they_fail(summarized):
    crawled = summarized["article"]
    writer = TermWriter(FakeSummarizer(server([(500, "stop", "")])))

    result = summarize_article(crawled, FakeSummarizer(server(), result=summarized), term_writer=writer)

    assert "terms" not in result
    check_summarized(result)


def test_summarized_schema_rejects_empty_and_unknown_terms(summarized):
    check_summarized({**summarized, "terms": [{k: v for k, v in TERMS[1].items() if k != "example"}]})
    for bad in ([], [{**TERMS[0], "source": "llm"}]):
        try:
            check_summarized({**summarized, "terms": bad})
        except ValueError:
            continue
        raise AssertionError(f"accepted terms {bad}")


def test_writes_terms_via_backend_complete_across_three_steps(crawled, summarized):
    calls = []
    queued = [EXTRACT_OK, FILTER_OK, EXPLAIN_OK]

    class FakeBackend:
        def complete(self, messages, *, max_tokens, temperature, thinking_budget, timeout, response_format=None):
            calls.append(
                {
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "thinking_budget": thinking_budget,
                    "timeout": timeout,
                    "response_format": response_format,
                }
            )
            payload = queued.pop(0)
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(payload)}}]}

    class BackendSummarizer:
        model = "google/gemma-4-26b-a4b-it"
        backend = FakeBackend()

    writer = TermWriter(BackendSummarizer(), max_tokens=1536, timeout=120)
    assert writer.write(crawled, summarized["summary"]) == TERMS
    assert len(calls) == 3
    assert [c["max_tokens"] for c in calls] == [384, 1024, 1536]
    assert all(c["thinking_budget"] is None for c in calls)
    assert [c["response_format"]["json_schema"]["name"] for c in calls] == [
        "news_term_candidates",
        "news_term_filter",
        "news_terms",
    ]
