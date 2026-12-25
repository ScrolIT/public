"""Verify generated summaries against the article source and Jev verifier."""

import json
import re
import time

import httpx

from .errors import JevAuthError, JevBillingError, JevHTTPError, JevInvalidResponse
from .rules import ArticleRules, terms as rule_terms

VERIFIER_VERSION = 2
DEFAULT_VERIFIER_MODEL = "typesafe/jev-1.14"
DEFAULT_DECISIONS_URL = "https://openrouter.ai/api/alpha/decisions"
PASS_THRESHOLD = 0.5
QUOTE_MISMATCH_PENALTY = PASS_THRESHOLD
SCHEDULE = (
    (1, 0.2, "strict"),
    (2, 0.2, "strict"),
    (3, 0.5, "soft"),
)

JEV_QUESTION = (
    "Do the supplied evidence excerpts, taken together, support the entire summary sentence? "
    "Consider only the supplied article date and excerpts. Accept accurate paraphrases and translations. "
    "Check the entity, number, unit, scope, and whether something happened or is only planned. "
    "Answer no when any material claim is contradicted or not established by the excerpts. "
    "If an excerpt states a future prediction, plan, or claim, answer no when the Korean noun phrase "
    "states it as a completed fact without a marker such as 전망, 예측, 예정, 계획, or 주장. "
    "Conversely, if an excerpt states an event that already happened, was approved, or was decided, "
    "answer no when the Korean noun phrase frames it as future or planned with a marker such as 예정, 계획, 전망, or 예측."
)

BULLET_RE = re.compile(r"(?m)^[ \t]*[-*•][ \t]+")
QUOTE_TRANS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
LATIN_WORD_RE = re.compile(r"[a-z0-9]+")
KOREAN_WORD_RE = re.compile(r"[가-힣]{2,}")


def norm_preserve_case(text):
    """Strip markdown list prefixes and normalize quotes/whitespace while preserving case."""
    text = BULLET_RE.sub("", text)
    return " ".join(text.translate(QUOTE_TRANS).split())


def norm_strict(text):
    """Strip markdown list prefixes, normalize quotes/whitespace, and casefold."""
    return norm_preserve_case(text).casefold()


def strict_quote_match(quote, title, body):
    """Return True if the normalized quote appears verbatim in title or body."""
    nq = norm_strict(quote)
    if not nq:
        return False
    return nq in norm_strict(title) or nq in norm_strict(body)


def _korean_token_in(word, text):
    if word in text:
        return True
    # Allow particle/ending variation if a contiguous stem of >= ceil(len/2) chars matches.
    min_len = max(2, (len(word) + 1) // 2)
    for length in range(len(word) - 1, min_len - 1, -1):
        for start in range(len(word) - length + 1):
            if word[start : start + length] in text:
                return True
    return False


def _token_match_ratio(lat_words, ko_words, text):
    total = len(lat_words) + len(ko_words)
    if total == 0:
        return 0.0
    text_lat = set(LATIN_WORD_RE.findall(text))
    hits = sum(w in text_lat for w in lat_words) + sum(_korean_token_in(w, text) for w in ko_words)
    return hits / total


def _material_keys(text, *, source=False):
    keys = []
    for spelling, key, needs_context in rule_terms(text, source=source):
        if needs_context or any(c.isupper() for c in spelling):
            keys.append(key)
    return keys


def _is_ordered_subsequence(needles, haystack):
    it = iter(haystack)
    return all(k in it for k in needles)


def soft_quote_match(quote, title, body, rules):
    """Check quote match allowing minor copy diffs within a 600-char ordered window.

    Returns (matched: bool, kind: str, detail: str).
    """
    if strict_quote_match(quote, title, body):
        return True, "strict", "exact_norm"

    if "..." in quote:
        return False, "reject_ellipsis", "ellipsis_join"

    bad_unseen = []
    for spelling, key, needs_context in rule_terms(quote):
        if key not in rules.source_terms:
            is_proper = any(c.isupper() for c in spelling)
            if needs_context or is_proper:
                bad_unseen.append(spelling)
    if bad_unseen:
        return False, "reject_unseen", f"unseen={bad_unseen}"

    nq = norm_strict(quote)
    lat_words = LATIN_WORD_RE.findall(nq)
    ko_words = KOREAN_WORD_RE.findall(nq)
    if len(lat_words) + len(ko_words) < 2:
        return False, "reject_short", "too_few_tokens"

    src_cased = norm_preserve_case(title) + " " + norm_preserve_case(body)
    src_lower = src_cased.casefold()
    global_ratio = _token_match_ratio(lat_words, ko_words, src_lower)
    if global_ratio < 0.75:
        return False, "reject_overlap", f"global={global_ratio:.2f}"

    quote_keys = _material_keys(quote, source=False)
    win = 600
    step = 150
    windows = (
        [src_cased]
        if len(src_cased) <= win
        else [src_cased[pos : pos + win] for pos in range(0, len(src_cased), step)]
    )
    best_local = 0.0
    order_failed = False
    for raw_chunk in windows:
        r = _token_match_ratio(lat_words, ko_words, raw_chunk.casefold())
        if r > best_local:
            best_local = r
        if r >= 0.70:
            if _is_ordered_subsequence(quote_keys, _material_keys(raw_chunk, source=True)):
                return True, "soft", f"global={global_ratio:.2f},local={r:.2f}"
            order_failed = True

    if best_local < 0.70:
        return False, "reject_locality", f"global={global_ratio:.2f},local={best_local:.2f}"
    if order_failed:
        return False, "reject_order", f"global={global_ratio:.2f},local={best_local:.2f}"
    return False, "reject_locality", f"global={global_ratio:.2f},local={best_local:.2f}"


def _article_date_line(article):
    published = article.get("published_at")
    if published:
        return f"Article published date: {published[:10]}"
    crawled = article.get("crawled_at")
    if crawled:
        return f"Article crawled date: {crawled[:10]}"
    return None


class JevVerifier:
    """Scores all 3 key points in one OpenRouter Decisions API call."""

    def __init__(
        self,
        api_key,
        model=DEFAULT_VERIFIER_MODEL,
        url=DEFAULT_DECISIONS_URL,
        timeout=45.0,
        http=None,
        sleep=time.sleep,
        monotonic=time.monotonic,
    ):
        self.model = model
        self.url = url
        self.timeout = timeout
        self.sleep = sleep
        self._monotonic = monotonic
        if http is None:
            if not api_key or not str(api_key).strip():
                raise ValueError("OPENROUTER_API_KEY is required")
            self.http = httpx.Client(
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=timeout,
                follow_redirects=False,
            )
        else:
            self.http = http

    def score_lines(self, key_points, *, deadline=None, published_date=None):
        """Return the 3 noul scores for key_points, retrying transient errors within deadline."""
        ev_blocks = []
        sum_lines = []
        for i, kp in enumerate(key_points, 1):
            ev_text = "\n".join(f"  - {q}" for q in kp["evidence"])
            ev_blocks.append(f"[{i}]\n{ev_text}")
            sum_lines.append(f"[{i}] {kp['text']}")

        questions = {
            f"line_{i}": {
                "type": "noul",
                "instructions": f"Judge summary [{i}] using only evidence [{i}]. {JEV_QUESTION}",
            }
            for i in range(1, 4)
        }
        state_parts = []
        if published_date:
            state_parts.append(published_date)
        state_parts.append("Evidence excerpts by line:\n" + "\n\n".join(ev_blocks))
        state_parts.append("Summary lines:\n" + "\n".join(sum_lines))
        payload = {
            "model": self.model,
            "questions": questions,
            "state": "\n\n".join(state_parts),
        }

        for attempt in range(4):
            if deadline is not None:
                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    raise TimeoutError("verifier deadline exceeded")
                req_timeout = min(self.timeout, remaining)
            else:
                req_timeout = self.timeout

            try:
                r = self.http.post(self.url, json=payload, timeout=req_timeout)
                if r.status_code == 200:
                    d = r.json()
                    return [float(d["answers"][f"line_{i}"]["noul"]) for i in range(1, 4)]
                if r.status_code == 401:
                    raise JevAuthError(r.status_code, r.text[:200])
                if r.status_code == 402:
                    raise JevBillingError(r.status_code, r.text[:200])
                if r.status_code not in (429, 500, 502, 503, 504) or attempt == 3:
                    raise JevHTTPError(r.status_code, r.text[:200])
            except httpx.TransportError:
                if attempt == 3:
                    raise
            except (ValueError, KeyError, TypeError) as e:
                if attempt == 3:
                    raise JevInvalidResponse(f"unexpected Jev response: {type(e).__name__}: {e}") from e

            if deadline is not None:
                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    raise TimeoutError("verifier deadline exceeded")
                self.sleep(min(2**attempt, remaining))
            else:
                self.sleep(2**attempt)
        raise RuntimeError("Jev retry exhausted")


def verify_summary(article, summary, match_mode, verifier, rules=None, *, deadline=None):
    """Verify a summary's 3 key points using quote matching, rules, and verifier."""
    title = article["title"]
    body = article["content"]["text"]
    rules = rules or ArticleRules(title, body)
    published_date = _article_date_line(article)
    if deadline is not None:
        scores = verifier.score_lines(summary["key_points"], deadline=deadline, published_date=published_date)
    else:
        scores = verifier.score_lines(summary["key_points"], published_date=published_date)

    lines = []
    for i, kp in enumerate(summary["key_points"], 1):
        ev = kp["evidence"]
        strict_flags = [strict_quote_match(q, title, body) for q in ev]
        if match_mode == "strict":
            match_flags = strict_flags
            quote_match = "strict" if all(strict_flags) else "mismatch"
        else:
            res = [soft_quote_match(q, title, body, rules) for q in ev]
            match_flags = [r[0] for r in res]
            if all(strict_flags):
                quote_match = "strict"
            elif all(match_flags):
                quote_match = "soft"
            else:
                quote_match = "mismatch"

        chk = rules.check(kp["text"])
        score = float(scores[i - 1])
        passed = (quote_match != "mismatch") and (score >= PASS_THRESHOLD)
        lines.append(
            {
                "line": i,
                "text": kp["text"],
                "evidence": ev,
                "passed": passed,
                "quote_match": quote_match,
                "score": score,
                "rule": {
                    "context_terms": list(chk.context_terms),
                    "unseen": list(chk.unseen),
                },
                "has_ellipsis_join": any("..." in q and not ok for q, ok in zip(ev, match_flags)),
            }
        )

    passed_count = sum(1 for r in lines if r["passed"])
    strict_count = sum(1 for r in lines if r["quote_match"] == "strict")
    avg_score = sum(r["score"] for r in lines) / len(lines)
    return {
        "all_passed": passed_count == len(lines),
        "passed_count": passed_count,
        "strict_count": strict_count,
        "avg_score": avg_score,
        "match_mode": match_mode,
        "failed_lines": [r["line"] for r in lines if not r["passed"]],
        "lines": lines,
    }


def to_schema_verification(verify_res, verifier_model, attempts, selected_attempt, status):
    """Project an internal verification report into the v3 message verification block."""
    return {
        "status": status,
        "verifier_model": verifier_model,
        "verifier_version": VERIFIER_VERSION,
        "attempts": attempts,
        "selected_attempt": selected_attempt,
        "match_mode": verify_res["match_mode"],
        "lines": [
            {
                "passed": line["passed"],
                "quote_match": line["quote_match"],
                "score": line["score"],
                "rule": line["rule"],
            }
            for line in verify_res["lines"]
        ],
    }


def build_feedback(verify_res):
    """Build targeted regeneration instructions for failed key_points."""
    passed_lines = [r for r in verify_res["lines"] if r["passed"]]
    failed_lines = [r for r in verify_res["lines"] if not r["passed"]]

    parts = [
        "Revise the summary JSON to fix the failed key_points listed below, while keeping the already passed key_points accurate and consistent with the article."
    ]

    if passed_lines:
        parts.append("\nPassed key_points (keep accurate / do not repeat):")
        for r in passed_lines:
            parts.append(f"- Line {r['line']}: {r['text']}")

    parts.append("\nFailed key_points to fix:")
    for r in failed_lines:
        parts.append(f"- Line {r['line']}:")
        parts.append(f"  - Previous text: {r['text']}")
        parts.append(f"  - Previous evidence: {json.dumps(r['evidence'], ensure_ascii=False)}")
        issues = []
        if r["quote_match"] == "mismatch":
            if r["has_ellipsis_join"]:
                issues.append(
                    'Quote mismatch: evidence contains "..." joining non-contiguous text. Never join parts with "..."; copy each contiguous excerpt verbatim as a separate array item.'
                )
            else:
                issues.append(
                    "Quote mismatch: one or more evidence items do not appear verbatim in the article. Copy contiguous excerpts word-for-word from the article."
                )
        if r["score"] < PASS_THRESHOLD:
            issues.append(
                "Unsupported or conflicting claim: the provided evidence does not establish every detail in the text, or contradicts the article (check subject, entity, number, unit, scope, and planned/predicted vs completed status)."
            )
        terms = r["rule"]["context_terms"] + r["rule"]["unseen"]
        if terms:
            issues.append(f"Verify exact value, unit, entity, and context for: {', '.join(terms)}")
        parts.append("  - Issues:")
        for iss in issues:
            parts.append(f"    - {iss}")

    parts.append(
        "\nRules for each rewritten point:\n"
        "- Write text in Korean as a short noun phrase (same style as the other points).\n"
        "- Focus on the article's main takeaways; include concrete numbers, versions, technology names, flags, or methods if they belong to that point, instead of generalizing into generic labels.\n"
        "- If the excerpt describes a forecast, plan, or claim, end the phrase with 전망, 예측, 예정, 계획, or 주장; do not add 전망, 예측, 예정, or 계획 to an event already completed, approved, or decided.\n"
        "- Provide 1 to 3 contiguous verbatim excerpts (at most 300 characters each) from the article that together support every claim, entity, number, and technical term in text.\n"
        '- Never join parts with "..." and never paraphrase or translate evidence.\n'
        "- Keep any needed subject, unit, and scope qualifiers; omit any detail you cannot back with an exact excerpt.\n"
        "- If the previous point cannot be grounded accurately, replace it with another factual point from the article that does not overlap the passed points."
    )
    return "\n".join(parts)


def effective_selection_score(verify_res):
    """Mean score used only for ranking attempts, penalizing quote mismatches."""
    lines = verify_res["lines"]
    return sum(
        max(0.0, line["score"] - QUOTE_MISMATCH_PENALTY)
        if line["quote_match"] == "mismatch"
        else line["score"]
        for line in lines
    ) / len(lines)


def select_best_attempt(candidates):
    """Pick the best (attempt_no, summary, verify_res) candidate across attempts."""
    return max(
        candidates,
        key=lambda item: (
            item[2]["passed_count"],
            effective_selection_score(item[2]),
            item[2]["strict_count"],
            -item[0],
        ),
    )
