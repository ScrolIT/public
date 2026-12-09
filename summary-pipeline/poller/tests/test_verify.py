import json

import httpx
import pytest

from poller.rules import ArticleRules
from poller.verify import (
    JevVerifier,
    select_best_attempt,
    soft_quote_match,
    strict_quote_match,
)


def test_strict_quote_match_normalizes_bullets_quotes_and_whitespace():
    title = "Docker patches ‘Java4Shell’ in DHI"
    body = "- Until your image runs a fixed build,\n  start Java with “-XX:-UseBASE64Intrinsics”."
    assert strict_quote_match("docker patches 'java4shell' in dhi", title, body)
    assert strict_quote_match('Until your image runs a fixed build, start Java with "-XX:-UseBASE64Intrinsics".', title, body)
    assert not strict_quote_match("Until your image runs a broken build", title, body)
    assert not strict_quote_match("   ", title, body)


def test_soft_quote_match_allows_minor_copy_diff_and_blocks_ellipsis_and_mutations():
    title = "Soket AI funding"
    body = (
        "The round comprises about $21 million in government support and $6 million from Pennant Technologies. "
        "We replaced most of our custom decoding code with speculative decoding, reducing p50 latency from 3.5 s to 240 ms."
    )
    rules = ArticleRules(title, body)

    ok, kind, _ = soft_quote_match(
        "We replaced most of the custom decoding code with speculative decoding, reducing p50 latency from 3.5 s to 240 ms.",
        title,
        body,
        rules,
    )
    assert ok and kind == "soft"

    ok, kind, _ = soft_quote_match(
        "The round comprises about $21 million... reducing p50 latency from 3.5 s to 240 ms.",
        title,
        body,
        rules,
    )
    assert not ok and kind == "reject_ellipsis"

    ok, kind, _ = soft_quote_match(
        "The round comprises about $210 million in government support.",
        title,
        body,
        rules,
    )
    assert not ok and kind == "reject_unseen"

    ok, kind, _ = soft_quote_match(
        "The round comprises about $6 million from Pennant Airlines.",
        title,
        body,
        rules,
    )
    assert not ok and kind == "reject_unseen"

    ok, kind, _ = soft_quote_match(
        "Apple completely discontinued Safari on macOS due to battery issues.",
        title,
        body,
        rules,
    )
    assert not ok and kind == "reject_unseen"


def test_soft_quote_match_checks_600_char_locality_across_step_boundaries():
    title = "Test"
    prefix = " ".join(["padding"] * 90)
    target = "the quick brown fox jumps over the lazy dog near the quiet river bank"
    suffix = " ".join(["trailing"] * 90)
    body = f"{prefix} {target} {suffix}"
    rules = ArticleRules(title, body)

    # Slightly altered word within <=300 chars around boundary (>150 offset) must fit inside one 600-char window.
    altered_target = target.replace("quiet", "calm")
    ok, kind, _ = soft_quote_match(altered_target, title, body, rules)
    assert ok and kind == "soft"

    # Tokens scattered >600 chars apart fail locality.
    distant_body = f"startalpha startbeta {' '.join(['filler']*140)} endgamma enddelta"
    ok, kind, _ = soft_quote_match("startalpha startbeta endgamma enddelta", title, distant_body, ArticleRules(title, distant_body))
    assert not ok and kind == "reject_locality"


def test_jev_verifier_scores_and_retries_transient_errors():
    calls = []
    sleeps = []

    def handler(request):
        calls.append(json.loads(request.content))
        if len(calls) < 3:
            return httpx.Response(503, text="busy")
        return httpx.Response(
            200,
            json={
                "answers": {
                    "line_1": {"noul": 0.91},
                    "line_2": {"noul": 0.72},
                    "line_3": {"noul": 0.85},
                }
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    verifier = JevVerifier("test-key", http=client, sleep=sleeps.append)
    scores = verifier.score_lines(
        [
            {"text": "요약 1", "evidence": ["ev 1"]},
            {"text": "요약 2", "evidence": ["ev 2"]},
            {"text": "요약 3", "evidence": ["ev 3"]},
        ]
    )
    assert scores == [0.91, 0.72, 0.85]
    assert sleeps == [1, 2]
    assert len(calls) == 3
    assert set(calls[0]["questions"]) == {"line_1", "line_2", "line_3"}


def test_jev_verifier_raises_without_api_key_or_on_persistent_error():
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        JevVerifier("")

    def fail(request):
        return httpx.Response(500, text="server error")

    verifier = JevVerifier("test-key", http=httpx.Client(transport=httpx.MockTransport(fail)), sleep=lambda _: None)
    with pytest.raises(RuntimeError, match="Jev HTTP 500"):
        verifier.score_lines([{"text": "a", "evidence": ["b"]}] * 3)


def _make_verify_res(lines, strict_count):
    return {
        "passed_count": sum(1 for l in lines if l["passed"]),
        "avg_score": sum(l["score"] for l in lines) / len(lines),
        "strict_count": strict_count,
        "lines": lines,
    }


def test_soft_quote_match_rejects_reversed_quantities():
    title = "Throughput update"
    body = "Throughput rose from 10 requests per second to 100 requests per second in testing."
    rules = ArticleRules(title, body)

    ok, kind, _ = soft_quote_match(
        "Throughput rose from 100 requests per second to 10 requests per second in testing.",
        title,
        body,
        rules,
    )
    assert not ok and kind == "reject_order"


def test_select_best_attempt_prefers_passed_count_then_avg_score_then_strict():
    c1 = (
        1,
        {"k": 1},
        _make_verify_res(
            [
                {"passed": True, "quote_match": "strict", "score": 0.70},
                {"passed": True, "quote_match": "strict", "score": 0.70},
                {"passed": False, "quote_match": "strict", "score": 0.40},
            ],
            strict_count=3,
        ),
    )
    c2 = (
        2,
        {"k": 2},
        _make_verify_res(
            [
                {"passed": True, "quote_match": "strict", "score": 0.90},
                {"passed": True, "quote_match": "soft", "score": 0.90},
                {"passed": False, "quote_match": "strict", "score": 0.45},
            ],
            strict_count=2,
        ),
    )
    c3 = (
        3,
        {"k": 3},
        _make_verify_res(
            [
                {"passed": True, "quote_match": "strict", "score": 0.99},
                {"passed": False, "quote_match": "strict", "score": 0.95},
                {"passed": False, "quote_match": "strict", "score": 0.95},
            ],
            strict_count=3,
        ),
    )
    assert select_best_attempt([c1, c2, c3])[0] == 2

    c_strict = (
        1,
        {"k": "s"},
        _make_verify_res(
            [
                {"passed": True, "quote_match": "strict", "score": 0.90},
                {"passed": True, "quote_match": "strict", "score": 0.90},
                {"passed": False, "quote_match": "strict", "score": 0.40},
            ],
            strict_count=3,
        ),
    )
    c_soft = (
        3,
        {"k": "f"},
        _make_verify_res(
            [
                {"passed": True, "quote_match": "soft", "score": 0.90},
                {"passed": True, "quote_match": "soft", "score": 0.90},
                {"passed": False, "quote_match": "soft", "score": 0.40},
            ],
            strict_count=0,
        ),
    )
    assert select_best_attempt([c_soft, c_strict])[0] == 1


def test_select_best_attempt_penalizes_quote_mismatch():
    c1 = (
        1,
        {"k": 1},
        _make_verify_res(
            [
                {"passed": True, "quote_match": "strict", "score": 0.90},
                {"passed": True, "quote_match": "strict", "score": 0.90},
                {"passed": False, "quote_match": "strict", "score": 0.45},
            ],
            strict_count=3,
        ),
    )
    c3 = (
        3,
        {"k": 3},
        _make_verify_res(
            [
                {"passed": True, "quote_match": "strict", "score": 0.90},
                {"passed": True, "quote_match": "strict", "score": 0.90},
                {"passed": False, "quote_match": "mismatch", "score": 0.90},
            ],
            strict_count=2,
        ),
    )
    # Candidate 3 gets 0.90 - 0.50 = 0.40 on line 3, losing to candidate 1's 0.45 without mutating raw score.
    assert select_best_attempt([c1, c3])[0] == 1
    assert c3[2]["lines"][2]["score"] == 0.90


def test_jev_verifier_respects_deadline():
    called = []

    def handler(request):
        called.append(True)
        return httpx.Response(200, json={})

    verifier = JevVerifier(
        "test-key",
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        monotonic=lambda: 100.0,
    )
    with pytest.raises(TimeoutError, match="verifier deadline exceeded"):
        verifier.score_lines([{"text": "a", "evidence": ["b"]}] * 3, deadline=100.0)
    assert called == []


def test_jev_verifier_includes_published_date_in_state():
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "answers": {
                    "line_1": {"noul": 0.9},
                    "line_2": {"noul": 0.9},
                    "line_3": {"noul": 0.9},
                }
            },
        )

    verifier = JevVerifier("test-key", http=httpx.Client(transport=httpx.MockTransport(handler)))
    verifier.score_lines(
        [{"text": "요약 1", "evidence": ["ev 1"]}] * 3,
        published_date="Article published date: 2026-12-06",
    )
    assert calls[0]["state"].startswith("Article published date: 2026-12-06\n\nEvidence excerpts by line:")
