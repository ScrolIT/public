import json

import pytest

from poller.message import InvalidMessage, check_summarized, parse_crawled, validate_summary


def test_parse_crawled_accepts_the_example(crawled):
    assert parse_crawled(json.dumps(crawled)) == crawled


@pytest.mark.parametrize(
    "body, reason",
    [
        ("not json", "not JSON"),
        ("[]", "not a JSON object"),
        ('{"schema_version": 2}', "unknown schema_version 2"),
    ],
)
def test_parse_crawled_rejects_unreadable_bodies(body, reason):
    with pytest.raises(InvalidMessage, match=reason):
        parse_crawled(body)


def test_parse_crawled_rejects_a_missing_field(crawled):
    del crawled["article_id"]
    with pytest.raises(InvalidMessage, match="article_id"):
        parse_crawled(json.dumps(crawled))


def test_check_summarized_accepts_the_example(summarized):
    check_summarized(summarized)


def test_check_summarized_rejects_four_key_points(summarized):
    summarized["summary"]["key_points"].append(summarized["summary"]["key_points"][0])
    # A ValueError, not InvalidMessage: the model may do better on a retry.
    with pytest.raises(ValueError, match="key_points"):
        check_summarized(summarized)


def test_check_summarized_checks_the_embedded_article(summarized):
    summarized["article"]["schema_version"] = 2
    with pytest.raises(ValueError, match="article"):
        check_summarized(summarized)


@pytest.mark.parametrize("version", [1, 2, 4])
def test_check_summarized_rejects_non_v3_versions(summarized, version):
    summarized["schema_version"] = version
    with pytest.raises(ValueError, match="schema_version"):
        check_summarized(summarized)


def test_check_summarized_rejects_version_1_key_points(summarized):
    summarized["summary"]["key_points"] = [p["text"] for p in summarized["summary"]["key_points"]]
    with pytest.raises(ValueError, match="key_points"):
        check_summarized(summarized)


@pytest.mark.parametrize("category", [None, "", "science", "AI"])
def test_check_summarized_rejects_unknown_categories(summarized, category):
    summarized["summary"]["category"] = category
    with pytest.raises(ValueError, match="category"):
        check_summarized(summarized)


def test_check_summarized_requires_a_category(summarized):
    del summarized["summary"]["category"]
    with pytest.raises(ValueError, match="category"):
        check_summarized(summarized)


@pytest.mark.parametrize("evidence", [[], ["a", "b", "c", "d"], ["x" * 301], [""]])
def test_check_summarized_limits_evidence(summarized, evidence):
    summarized["summary"]["key_points"][1]["evidence"] = evidence
    with pytest.raises(ValueError, match="key_points/1/evidence"):
        check_summarized(summarized)


def test_check_summarized_accepts_three_evidence_excerpts_of_300_characters(summarized):
    summarized["summary"]["key_points"][0]["evidence"] = ["x" * 300, "y" * 300, "z" * 300]
    check_summarized(summarized)


def test_check_summarized_requires_verification_block(summarized):
    del summarized["verification"]
    with pytest.raises(ValueError, match="verification"):
        check_summarized(summarized)


@pytest.mark.parametrize("status", ["verified", "unverified"])
def test_check_summarized_accepts_valid_verification_statuses(summarized, status):
    summarized["verification"]["status"] = status
    check_summarized(summarized)


@pytest.mark.parametrize("status", ["pending", "passed", "held", ""])
def test_check_summarized_rejects_invalid_verification_status(summarized, status):
    summarized["verification"]["status"] = status
    with pytest.raises(ValueError, match="verification/status"):
        check_summarized(summarized)


@pytest.mark.parametrize("field, val", [("attempts", 0), ("attempts", 4), ("selected_attempt", 0), ("selected_attempt", 4)])
def test_check_summarized_limits_attempt_counts(summarized, field, val):
    summarized["verification"][field] = val
    with pytest.raises(ValueError, match=f"verification/{field}"):
        check_summarized(summarized)


def test_check_summarized_requires_three_verification_lines(summarized):
    summarized["verification"]["lines"].pop()
    with pytest.raises(ValueError, match="verification/lines"):
        check_summarized(summarized)


@pytest.mark.parametrize("score", [-0.1, 1.1, None])
def test_check_summarized_limits_line_scores(summarized, score):
    summarized["verification"]["lines"][1]["score"] = score
    with pytest.raises(ValueError, match="verification/lines/1/score"):
        check_summarized(summarized)


def test_check_summarized_rejects_invalid_quote_match(summarized):
    summarized["verification"]["lines"][0]["quote_match"] = "exact"
    with pytest.raises(ValueError, match="verification/lines/0/quote_match"):
        check_summarized(summarized)


def test_validate_summary_reports_error(summarized):
    assert validate_summary(summarized["summary"]) is None
    bad = dict(summarized["summary"])
    del bad["title_ko"]
    assert "title_ko" in validate_summary(bad)


def test_check_summarized_allows_omitting_optional_analysis(summarized):
    del summarized["analysis"]
    check_summarized(summarized)


def test_check_summarized_accepts_analysis_attempts_with_scores_and_errors(summarized):
    kps = summarized["summary"]["key_points"]
    summarized["analysis"] = {
        "attempts": [
            {"attempt": 1, "key_points": kps, "scores": [0.42, 0.81, 0.90]},
            {"attempt": 2, "error": "invalid summary schema: key_points"},
            {"attempt": 3, "key_points": kps, "error": "article deadline exceeded before verification"},
        ]
    }
    check_summarized(summarized)


@pytest.mark.parametrize(
    "bad_analysis, match",
    [
        ({"attempts": []}, "analysis/attempts"),
        ({"attempts": [{"attempt": 1, "scores": [0.5, 0.5]}]}, "analysis/attempts/0/scores"),
        ({"attempts": [{"attempt": 1, "scores": [0.5, 0.5, 1.2]}]}, "analysis/attempts/0/scores/2"),
        ({"attempts": [{"attempt": 4, "error": "boom"}]}, "analysis/attempts/0/attempt"),
        ({"attempts": [{"attempt": 1, "extra": 1}]}, "analysis/attempts/0"),
    ],
)
def test_check_summarized_rejects_invalid_analysis_entries(summarized, bad_analysis, match):
    summarized["analysis"] = bad_analysis
    with pytest.raises(ValueError, match=match):
        check_summarized(summarized)


def test_summary_schema_stays_self_contained_for_llama_server():
    from poller.message import SUMMARY_SCHEMA

    assert "$ref" not in json.dumps(SUMMARY_SCHEMA)
