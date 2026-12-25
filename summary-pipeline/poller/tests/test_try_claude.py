"""Tests for model-eval/try_claude.py with a fake backend; nothing is sent."""

import importlib.util
import json
from pathlib import Path

import pytest

from poller.backend import SummaryBackend
from poller.summarize import Summarizer

MOD_PATH = Path(__file__).resolve().parents[1] / "model-eval" / "try_claude.py"
spec = importlib.util.spec_from_file_location("try_claude", MOD_PATH)
try_claude = importlib.util.module_from_spec(spec)
spec.loader.exec_module(try_claude)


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


class FakeBackend(SummaryBackend):
    base_url = "http://fake"
    model = "claude-opus-5-6"
    context_size = 1_000_000

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)

    def check_health(self):
        pass

    def count_tokens(self, text):
        return len(text)

    def build_request_body(self, messages, **kwargs):
        return {}

    def complete(self, messages, **kwargs):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return {
            "choices": [{"finish_reason": outcome, "message": {"content": json.dumps(SUMMARY)}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
        }


@pytest.fixture
def articles(tmp_path, crawled):
    directory = tmp_path / "articles"
    directory.mkdir()
    for n in range(1, 4):
        (directory / f"{n}.json").write_text(json.dumps(crawled), encoding="utf-8")
    return directory


@pytest.fixture
def use_backend(monkeypatch):
    # main() sets these; have monkeypatch restore them afterwards.
    for name in ("LLM_BACKEND", "LLM_MODEL"):
        monkeypatch.setenv(name, "unset")
    monkeypatch.setenv("SUMMARY_IMPACTS", "off")
    monkeypatch.setenv("SUMMARY_TERMS", "off")

    def use(backend):
        monkeypatch.setattr(
            try_claude, "build_summarizer_from_env", lambda: Summarizer(backend=backend, verifier=FakeVerifier())
        )

    return use


def argv(articles, tmp_path, *extra):
    return ["--articles", str(articles), "--out", str(tmp_path / "out"), "--model", "claude-opus-5-6", *extra]


def test_call_cost():
    assert try_claude.call_cost("claude-opus-5-6", 1_000_000, 1_000_000) == 24.0
    assert try_claude.call_cost("claude-haiku-5-5", 100_000, 0) == pytest.approx(0.01)
    assert try_claude.call_cost("claude-haiku-5-5", 100_001, 0) == pytest.approx(0.0500005)


def test_nothing_is_built_or_sent_without_spend(articles, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(try_claude, "build_summarizer_from_env", lambda: pytest.fail("must not build a backend"))
    assert try_claude.main(argv(articles, tmp_path)) == 0
    assert "nothing was sent" in capsys.readouterr().out
    assert not (tmp_path / "out").exists()


def test_model_is_required(articles, tmp_path):
    with pytest.raises(SystemExit):
        try_claude.main(["--articles", str(articles), "--out", str(tmp_path), "--spend"])


def test_reports_pass_fail_attempts_tokens_and_cost(articles, tmp_path, use_backend, capsys):
    # Article 1 passes on its second attempt, article 2 fails all three.
    use_backend(FakeBackend("refusal", "stop", "max_tokens", TimeoutError("late"), "refusal"))
    assert try_claude.main(argv(articles, tmp_path, "--spend", "--limit", "2")) == 1
    first = json.loads((tmp_path / "out" / "claude-opus-5-6__1.json").read_text(encoding="utf-8"))
    second = json.loads((tmp_path / "out" / "claude-opus-5-6__2.json").read_text(encoding="utf-8"))
    assert (first["passed"], first["status"], first["attempts"]) == (True, "verified", 2)
    assert (first["prompt_tokens"], first["completion_tokens"]) == (2000, 1000)
    assert first["cost_usd"] == pytest.approx(0.028)
    # The failed article still shows what it cost, less the call without usage.
    assert (second["passed"], second["attempts"], second["calls_without_usage"]) == (False, 3, 1)
    assert second["cost_usd"] == pytest.approx(0.028)
    out = capsys.readouterr().out
    assert "1 PASS verified attempts=2" in out
    assert "2 FAIL failed attempts=3" in out
    assert "1/2 passed, $0.0560 estimated" in out


def test_stops_at_max_usd(articles, tmp_path, use_backend, capsys):
    backend = FakeBackend("stop", "stop", "stop")
    use_backend(backend)
    assert try_claude.main(argv(articles, tmp_path, "--spend", "--max-usd", "0.02")) == 0
    # $0.014 each: the second article crosses the limit, the third never starts.
    assert len(backend.outcomes) == 1
    assert "stopped before 3" in capsys.readouterr().out


def test_missing_key_is_a_usage_error(articles, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LLM_BACKEND", "unset")
    monkeypatch.setenv("LLM_MODEL", "unset")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    with pytest.raises(SystemExit):
        try_claude.main(argv(articles, tmp_path, "--spend"))
    assert "ANTHROPIC_API_KEY is required" in capsys.readouterr().err
