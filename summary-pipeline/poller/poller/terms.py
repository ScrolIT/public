"""Pick the technical terms of a summarized article and explain them.

Runs after the summary is verified, in three steps using the model server:
1. Extract candidate terms from the verified key points.
2. Filter out everyday or basic words and shorten overly long phrases.
3. Explain only the approved terms with category, definition and example.

An article whose terms fail or yield no approved terms is still published,
only without them.
"""

import json
import logging
import re
import time
import unicodedata

import httpx
from jsonschema import Draft202012Validator

from .message import TERMS_SCHEMA

log = logging.getLogger("poller")

# Bump whenever the prompts or prompt builders change.
TERMS_PROMPT_VERSION = 3

EXTRACT_MAX_CANDIDATES = 8
MAX_TERMS = 5
EXTRACT_MAX_TOKENS = 384
FILTER_MAX_TOKENS = 1024
# Up to five short entries; thinking is off, so this is the JSON answer only.
DEFAULT_MAX_TOKENS = 1536

# Total seconds allowed across the extract, filter and explain requests.
DEFAULT_TIMEOUT_SECONDS = 120

# Names too common to explain, compared case-insensitively.
COMMON_TERMS = {"ai", "it", "앱", "인터넷", "소프트웨어", "컴퓨터"}

_EXPANSION = re.compile(r"\s*\([^()]*\)\s*$")

TERMS_EXTRACT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["candidates"],
    "properties": {
        "candidates": {
            "type": "array",
            "maxItems": EXTRACT_MAX_CANDIDATES,
            "items": {"type": "string", "minLength": 2, "maxLength": 100},
        }
    },
}
_extract_validator = Draft202012Validator(TERMS_EXTRACT_SCHEMA)

TERMS_FILTER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["decisions"],
    "properties": {
        "decisions": {
            "type": "array",
            "maxItems": EXTRACT_MAX_CANDIDATES,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["candidate", "reason", "decision", "name"],
                "properties": {
                    "candidate": {"type": "string", "minLength": 1, "maxLength": 100},
                    "reason": {"type": "string", "minLength": 1, "maxLength": 200},
                    "decision": {"enum": ["keep", "drop"]},
                    "name": {"type": "string", "maxLength": 100},
                },
            },
        }
    },
}
_filter_validator = Draft202012Validator(TERMS_FILTER_SCHEMA)

_explain_item = TERMS_SCHEMA["properties"]["terms"]["items"]
TERMS_EXPLAIN_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["terms"],
    "properties": {
        "terms": {
            **TERMS_SCHEMA["properties"]["terms"],
            "items": {
                **_explain_item,
                "required": ["name", "expansion", "category", "definition", "example"],
                "properties": {
                    **_explain_item["properties"],
                    "expansion": {"type": "string", "maxLength": 100},
                },
            },
        }
    },
}
_explain_validator = Draft202012Validator(TERMS_EXPLAIN_SCHEMA)

EXTRACT_TERMS_PROMPT = """\
You extract candidate technical or domain terms from a three-point Korean IT
news summary so a second review step can decide which ones need a glossary
entry.
Answer only with a JSON object matching the schema.
Rules:
- Pick up to eight candidate terms written in the summary points, most
  important first, or return an empty list [] when there are none.
- Copy each term verbatim as a substring that appears in the summary points.
- Prefer the minimal standard technical term rather than a long descriptive
  phrase or modifier (for example, copy "CGO" instead of "CGO 미사용 구현").
- Do not add parenthetical expansions.
- Include borderline technical terms so the review step can evaluate them, but
  skip company, product, person or place names, version numbers, and obvious
  everyday words."""

FILTER_TERMS_PROMPT = """\
You review candidate glossary terms for Korean readers of IT news (students and
non-developer IT workers).
Keep only standard technical or domain-specific terms whose meaning a reader
might stop to look up while reading the summary. Be strict: dropping every
candidate is a normal, good outcome when none qualify.
Judge each candidate by how it is actually used in the summary: keep a term
only when it carries a real technical or domain-specific meaning in context
(for example, keep "교차 검증" when used as a machine learning evaluation
method, and drop general cross-checking wording).

Drop a candidate (decision: "drop", name: "") if it falls into any of these:
1. Everyday words, non-IT words, or common consumer app features:
   공개 계정, 콜라주, 비디오 리캡, 애니메이션, 점유율, 워터마크, 인앱 결제,
   급속 충전, 구독 모델, RSVP
2. Basic IT concepts or well-known names that IT news readers already know:
   AI, IT, 앱, 인터넷, 반도체, GPU, Python, Rust, API, 커넥터, 암호학,
   수학 모델, 프레임워크, 센서 데이터
3. Article-specific descriptive phrases or event phrases rather than an
   established standard term:
   AI 네이티브 실험 장비, 도메인 권한 탈취, AI 생성 콘텐츠, AI 모델 학습,
   AI 활용, 인터랙티브 가이드, 추론 비용, 컴퓨팅 자원
4. Company, product, person, or place names, and version numbers.

Shorten & Keep:
- If a candidate attaches extra modifiers or implementation wording around a
  real technical term, keep ONLY the core standard term that appears verbatim
  in the summary points:
  "CGO 미사용 구현" -> decision: "keep", name: "CGO"
  "WSL Native 모드" -> decision: "keep", name: "WSL"
  "npm 의존성" -> decision: "keep", name: "npm"

Keep (examples of qualifying standard technical/domain terms, including
practical developer/infrastructure terms and abbreviations for students and
non-developers):
- CGO, TTFB, BLAS, LAPACK, LaTeX, WebAssembly, WebSocket, MCP, TOPS, MiB,
  CLI, WSL, 엔드포인트, npm, Markdown, 유닛 테스트, 린트 스크립트, 그리드 서치,
  교차 검증, 가상 데스크톱 인프라, 마이그레이션, 텔레메트리, 컨텍스트 창,
  Pre-Series A, 시리즈 A, MIT 라이선스

For each candidate in the input list, write a concise one-sentence reason in
Korean or English first, then set decision ("keep" or "drop") and name (exact
substring from the summary points if "keep", or "" if "drop").
Answer only with a JSON object matching the schema."""

TERMS_PROMPT = """\
You write glossary entries for Korean readers of IT news, from students to
non-developer IT workers. You get an article, its verified three-point summary,
and the list of approved terms to explain.
Answer only with a JSON object that matches the given schema.
Write an entry ONLY for each term in Approved terms, in order. Do not add any
other terms.
For each term:
- name: copy the approved term verbatim as it is written in the summary, without
  adding parentheses, so it can be found there.
- expansion: plain string without parentheses giving the standard English
  original, abbreviation, or full name when helpful, or "" when unnecessary:
  - For Korean translated IT terms, provide the standard English original or
    abbreviation (e.g. "로컬 우선" -> "Local-first", "종단간 암호화" -> "E2EE",
    "가상 데스크톱 인프라" -> "VDI", "교차 검증" -> "cross-validation",
    "그리드 서치" -> "grid search").
  - For English abbreviations, provide the full name or Korean expansion (e.g.
    "TTFB" -> "Time To First Byte", "BLAS" -> "Basic Linear Algebra Subprograms",
    "WSL" -> "Windows Subsystem for Linux").
  - For standalone English technical names (e.g. "Markdown", "WebSocket",
    "inode", "Qi2"), leave expansion as "" rather than adding an awkward
    Korean transliteration (such as "마크다운" or "웹소켓").
  - Never repeat the same string as name.
- category: the category code the term itself belongs to, not the article's:
  - ai: AI models, AI research, AI products and agents.
  - dev: programming languages, compilers/runtimes, frameworks, libraries,
    developer tools, web/network protocols, databases, cloud and developer
    infrastructure.
  - hardware: chips, semiconductors, GPUs, processors, sensors, devices and
    physical hardware.
  - security: vulnerabilities, attacks, encryption, authentication, privacy and
    security mechanisms.
  - policy: laws, regulation, courts, government policy and compliance.
  - biz: startup funding rounds (e.g. Pre-Series A, Series A/B), business
    metrics (e.g. ARR), markets and strategy.
  - tech: other IT and consumer technology terms that fit none of the above.
- definition: one or two accurate, typo-free Korean sentences in the polite
  해요 style explaining what the term means in general, for someone who has
  never heard it. Do not describe the article.
- example: one short, natural Korean sentence in the 해요 style showing where
  the term is used."""


def base_name(name):
    """The name without a trailing expansion in parentheses: "LLM (대규모 언어 모델)" -> "LLM"."""
    return _EXPANSION.sub("", name).strip()


def find_disallowed_chars(text):
    """Return disallowed characters (non-Hangul/Latin/Greek scripts, non-ASCII digits, or control chars)."""
    bad = []
    for ch in unicodedata.normalize("NFC", text):
        cat = unicodedata.category(ch)
        if ch == "\ufffd" or cat[0] == "C":
            bad.append(ch)
            continue
        if cat == "Nd" and not ch.isascii():
            bad.append(ch)
            continue
        if cat[0] in ("L", "M"):
            if "\uac00" <= ch <= "\ud7a3":
                continue
            uname = unicodedata.name(ch, "")
            if "LATIN" in uname or "GREEK" in uname:
                continue
            bad.append(ch)
    return bad


def format_term_name(name, expansion=""):
    """Join a term name and optional expansion as 'name (expansion)' within schema bounds."""
    clean_name = base_name(name.strip())
    clean_exp = (expansion or "").strip()
    if len(clean_exp) >= 2 and clean_exp[0] == "(" and clean_exp[-1] == ")":
        clean_exp = clean_exp[1:-1].strip()
    if not clean_exp or find_disallowed_chars(clean_exp):
        return clean_name
    if clean_exp.casefold() == clean_name.casefold() or clean_exp.casefold() in clean_name.casefold():
        return clean_name
    if "(" in clean_exp or ")" in clean_exp:
        return clean_name
    merged = f"{clean_name} ({clean_exp})"
    if len(merged) > 100:
        return clean_name
    return merged


def _first_schema_error(validator, instance):
    error = next(validator.iter_errors(instance), None)
    if error is None:
        return None
    path = "/".join(str(p) for p in error.absolute_path) or "(root)"
    return f"{path}: {error.message[:200]}"


def validate_extract(data):
    return _first_schema_error(_extract_validator, data)


def validate_filter(data):
    return _first_schema_error(_filter_validator, data)


def validate_explain(data):
    return _first_schema_error(_explain_validator, data)


def _summary_points_text(summary):
    return "\n".join(f"- {point['text']}" for point in summary["key_points"])


def build_extract_prompt(article, summary):
    return (
        f"Title: {article['title']}\nSource: {article['source']['site_name']}\n\n"
        f"Summary:\n{_summary_points_text(summary)}"
    )


def build_filter_prompt(article, summary, candidates):
    candidate_lines = "\n".join(f"- {candidate}" for candidate in candidates)
    return (
        f"Title: {article['title']}\nSource: {article['source']['site_name']}\n\n"
        f"Summary:\n{_summary_points_text(summary)}\n\n"
        f"Candidates:\n{candidate_lines}"
    )


def build_terms_prompt(article, summary, approved_terms=None):
    approved_block = ""
    if approved_terms:
        approved_lines = "\n".join(f"- {term}" for term in approved_terms)
        approved_block = f"\n\nApproved terms:\n{approved_lines}"
    return (
        f"Title: {article['title']}\nSource: {article['source']['site_name']}\n\n"
        f"Summary:\n{_summary_points_text(summary)}{approved_block}\n\n"
        f"Article:\n{article['content']['text']}"
    )


def extract_request_body(model, article, summary, max_tokens=EXTRACT_MAX_TOKENS):
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": EXTRACT_TERMS_PROMPT},
            {"role": "user", "content": build_extract_prompt(article, summary)},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.1,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "news_term_candidates", "schema": TERMS_EXTRACT_SCHEMA},
        },
        "chat_template_kwargs": {"enable_thinking": False},
    }


def filter_request_body(model, article, summary, candidates, max_tokens=FILTER_MAX_TOKENS):
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": FILTER_TERMS_PROMPT},
            {"role": "user", "content": build_filter_prompt(article, summary, candidates)},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "news_term_filter", "schema": TERMS_FILTER_SCHEMA},
        },
        "chat_template_kwargs": {"enable_thinking": False},
    }


def terms_request_body(model, article, summary, approved_terms=None, max_tokens=DEFAULT_MAX_TOKENS):
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": TERMS_PROMPT},
            {"role": "user", "content": build_terms_prompt(article, summary, approved_terms)},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "news_terms", "schema": TERMS_EXPLAIN_SCHEMA},
        },
        "chat_template_kwargs": {"enable_thinking": False},
    }


def check_candidates(candidates, summary):
    """Keep candidate names that appear in the summary, dropping common or repeated ones."""
    text = " ".join(point["text"] for point in summary["key_points"]).casefold()
    kept, seen = [], set()
    for raw in candidates:
        name = base_name(raw.strip())
        base = name.casefold()
        if len(base) < 2 or base in COMMON_TERMS:
            log.info("dropped candidate %r: too common", raw)
            continue
        if base not in text:
            log.info("dropped candidate %r: not in the summary", raw)
            continue
        if base in seen:
            log.info("dropped candidate %r: repeated", raw)
            continue
        seen.add(base)
        kept.append(name)
    return kept


def select_filtered_terms(decisions, summary):
    """Keep terms approved by the filter step after checking summary presence and uniqueness."""
    text = " ".join(point["text"] for point in summary["key_points"]).casefold()
    kept, seen = [], set()
    for item in decisions:
        candidate = item["candidate"].strip()
        reason = item["reason"].strip()
        if item["decision"] != "keep":
            log.info("dropped candidate %r by filter: %s", candidate, reason)
            continue
        chosen = base_name(item["name"].strip() or candidate)
        base = chosen.casefold()
        if len(base) < 2 or base in COMMON_TERMS:
            log.info("dropped filtered term %r: too common", chosen)
            continue
        if base not in text:
            log.info("dropped filtered term %r: not in the summary", chosen)
            continue
        if base in seen:
            log.info("dropped filtered term %r: repeated", chosen)
            continue
        if base != candidate.casefold():
            log.info("shortened candidate %r -> %r: %s", candidate, chosen, reason)
        seen.add(base)
        kept.append(chosen)
    return kept[:MAX_TERMS]


def check_terms(terms, summary, allowed=None):
    """Keep the terms the rule check passes; drop missing, common, repeated, or unapproved ones."""
    text = " ".join(point["text"] for point in summary["key_points"]).casefold()
    allowed_bases = {base_name(item).casefold() for item in allowed} if allowed is not None else None
    kept, seen = [], set()
    for term in terms:
        name = term["name"].strip()
        base = base_name(name).casefold()
        if len(base) < 2 or base in COMMON_TERMS:
            log.info("dropped the term %r: too common", name)
            continue
        if allowed_bases is not None and base not in allowed_bases:
            log.info("dropped the term %r: not in approved terms", name)
            continue
        if base not in text:
            log.info("dropped the term %r: not in the summary", name)
            continue
        if base in seen:
            log.info("dropped the term %r: repeated", name)
            continue
        formatted_name = format_term_name(name, term.get("expansion", ""))
        definition = term["definition"].strip()
        example = term["example"].strip()
        bad = (
            find_disallowed_chars(formatted_name)
            + find_disallowed_chars(definition)
            + find_disallowed_chars(example)
        )
        if bad:
            log.info("dropped the term %r: disallowed characters %r", name, "".join(bad[:8]))
            continue
        seen.add(base)
        kept.append(
            {
                "name": formatted_name,
                "category": term["category"],
                "definition": definition,
                "example": example,
            }
        )
    return kept


class TermWriter:
    """Extracts, filters, and explains technical terms of one summarized article."""

    def __init__(
        self,
        summarizer,
        max_tokens=DEFAULT_MAX_TOKENS,
        timeout=DEFAULT_TIMEOUT_SECONDS,
        monotonic=time.monotonic,
    ):
        self.summarizer = summarizer
        self.max_tokens = max_tokens
        self.timeout = timeout
        self._monotonic = monotonic

    def _call_step(self, body, validate_fn, deadline, step_name):
        remaining = deadline - self._monotonic()
        if remaining <= 0:
            raise TimeoutError(f"terms deadline exceeded before {step_name}")
        backend = getattr(self.summarizer, "backend", None)
        if backend is not None:
            response = backend.complete(
                body["messages"],
                max_tokens=body["max_tokens"],
                temperature=body["temperature"],
                thinking_budget=None,
                timeout=remaining,
                response_format=body["response_format"],
            )
        else:
            r = self.summarizer.http.post(
                "/v1/chat/completions",
                json=body,
                timeout=remaining,
            )
            r.raise_for_status()
            response = r.json()
        choice = response["choices"][0]
        if choice["finish_reason"] != "stop":
            raise ValueError(f"{step_name} ended with {choice['finish_reason']!r}")
        answer = json.loads(choice["message"]["content"])
        err = validate_fn(answer)
        if err is not None:
            raise ValueError(f"invalid {step_name} schema: {err}")
        return answer

    def write(self, article, summary):
        """Return the list of terms that passed, or None when none did.

        Never raises for a model or server failure: the summary is published
        either way.
        """
        deadline = self._monotonic() + self.timeout
        try:
            extracted = self._call_step(
                extract_request_body(self.summarizer.model, article, summary),
                validate_extract,
                deadline,
                "extract",
            )
            candidates = check_candidates(extracted["candidates"], summary)
            if not candidates:
                return None

            filtered = self._call_step(
                filter_request_body(self.summarizer.model, article, summary, candidates),
                validate_filter,
                deadline,
                "filter",
            )
            approved = select_filtered_terms(filtered["decisions"], summary)
            if not approved:
                return None

            explained = self._call_step(
                terms_request_body(self.summarizer.model, article, summary, approved, self.max_tokens),
                validate_explain,
                deadline,
                "terms",
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError, TimeoutError) as e:
            log.warning("terms failed for %s: %s", article["article_id"], e)
            return None

        return check_terms(explained["terms"], summary, allowed=approved) or None
