"""Impact writer against a fake llama-server."""

import json

import httpx

from poller.impacts import DOMAINS, IMPACTS_PROMPT, ImpactWriter, check_impacts
from poller.main import summarize_article
from poller.message import IMPACTS_SCHEMA, check_summarized, validate_impacts
from poller.rules import ArticleRules

IMPACTS = {
    "developer": "첫 번째 문단의 변경이 코드에 닿는지 확인해 보세요.",
    "it_professional": "제품 일정에 반영할 변경인지 기획 단계에서 따져 보세요.",
    "student": "두 번째 문단의 개념을 기초부터 익혀 두면 좋아요.",
}


class FakeSummarizer:
    """The parts of Summarizer the writer uses: its HTTP client and model name."""

    def __init__(self, handler, result=None):
        self.http = httpx.Client(base_url="http://llm", transport=httpx.MockTransport(handler))
        self.model = "gemma-4-26b-a4b-it-q6_k"
        self.result = result

    def summarize(self, article):
        return self.result


def server(content=None, finish_reason="stop", status=200, requests=None):
    def handler(request):
        if requests is not None:
            requests.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status)
        body = content if isinstance(content, str) else json.dumps(content if content is not None else IMPACTS)
        return httpx.Response(200, json={"choices": [{"finish_reason": finish_reason, "message": {"content": body}}]})

    return handler


def test_writes_one_line_per_domain(crawled, summarized):
    requests = []
    writer = ImpactWriter(FakeSummarizer(server(requests=requests)))

    assert writer.write(crawled, summarized["summary"]) == IMPACTS
    body = requests[0]
    assert body["model"] == "gemma-4-26b-a4b-it-q6_k"
    assert body["messages"][0]["content"] == IMPACTS_PROMPT
    assert summarized["summary"]["key_points"][0]["text"] in body["messages"][1]["content"]
    assert crawled["content"]["text"] in body["messages"][1]["content"]
    assert body["response_format"]["json_schema"]["schema"] == IMPACTS_SCHEMA
    assert body["chat_template_kwargs"] == {"enable_thinking": False}


def test_model_schema_requires_every_domain():
    assert IMPACTS_SCHEMA["required"] == list(DOMAINS)
    assert validate_impacts(IMPACTS) is None
    assert validate_impacts({"developer": IMPACTS["developer"]}) is not None
    assert validate_impacts({**IMPACTS, "senior": "x"}) is not None
    assert validate_impacts({**IMPACTS, "student": "가" * 201}) is not None


def test_prompt_describes_every_domain():
    for domain in DOMAINS:
        assert f"- {domain}:" in IMPACTS_PROMPT


def test_drops_a_line_with_a_term_the_article_lacks():
    rules = ArticleRules("Some post title", "First paragraph of the article.")
    impacts = {**IMPACTS, "developer": "Kubernetes 1.31로 올리기 전에 API 호환성을 확인하세요."}

    kept = check_impacts(impacts, rules)

    assert "developer" not in kept
    assert kept == {"it_professional": IMPACTS["it_professional"], "student": IMPACTS["student"]}


def test_generic_terms_do_not_drop_a_line():
    rules = ArticleRules("Some post title", "First paragraph of the article.")
    impacts = {**IMPACTS, "developer": "API와 SDK를 쓰는 AI 기능이라면 CI/CD에서 먼저 시험해 보세요."}

    assert check_impacts(impacts, rules)["developer"] == impacts["developer"]


def test_drops_a_line_that_repeats_another_domain():
    rules = ArticleRules("Some post title", "First paragraph of the article.")
    impacts = {**IMPACTS, "student": IMPACTS["developer"]}

    assert set(check_impacts(impacts, rules)) == {"developer", "it_professional"}


def test_failures_return_none(crawled, summarized):
    cases = [
        server(status=500),
        server(finish_reason="length"),
        server(content="not json"),
        server(content={"developer": IMPACTS["developer"]}),
    ]
    for handler in cases:
        assert ImpactWriter(FakeSummarizer(handler)).write(crawled, summarized["summary"]) is None


def test_result_carries_the_impacts_and_matches_the_schema(summarized):
    crawled = summarized["article"]
    writer = ImpactWriter(FakeSummarizer(server()))

    result = summarize_article(crawled, FakeSummarizer(server(), result=summarized), writer)

    assert result["impacts"] == IMPACTS
    check_summarized(result)


def test_result_is_published_without_impacts_when_they_fail(summarized):
    crawled = summarized["article"]
    writer = ImpactWriter(FakeSummarizer(server(status=500)))

    result = summarize_article(crawled, FakeSummarizer(server(), result=summarized), writer)

    assert "impacts" not in result
    check_summarized(result)


def test_summarized_schema_accepts_some_domains_but_not_none(summarized):
    check_summarized({**summarized, "impacts": {"student": IMPACTS["student"]}})
    for bad in ({}, {"senior": "x"}):
        try:
            check_summarized({**summarized, "impacts": bad})
        except ValueError:
            continue
        raise AssertionError(f"accepted impacts {bad}")
