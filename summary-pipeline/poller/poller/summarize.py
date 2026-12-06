"""Summarize one article with the model server through its OpenAI-compatible
HTTP API and verify it with the v3 verification loop.

The model server is llama.cpp's llama-server (llm/). API reference:
https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
"""

import json
import logging
import time
from datetime import datetime, timezone

import httpx

from .message import SUMMARY_SCHEMA, InvalidMessage, validate_summary
from .rules import ArticleRules
from .verify import (
    SCHEDULE,
    build_feedback,
    select_best_attempt,
    to_schema_verification,
    verify_summary,
)

log = logging.getLogger("poller")

# Bump whenever SYSTEM_PROMPT, build_user_prompt, or the thinking setting changes.
# 4: the same prompt as 3, with thinking on (2026-12-05).
PROMPT_VERSION = 4

# Version of the summarized message (common/news-summarized-message.schema.json).
SCHEMA_VERSION = 3

# The category codes match the backend's category table and the enum in the
# output schema; the rules below decide the articles that fit two of them.
SYSTEM_PROMPT = """\
You summarize IT news articles for Korean readers.
Answer only with a JSON object that matches the given schema.
- title_ko: the article title in natural Korean.
- summary: two or three Korean sentences on what happened and why it matters,
  including key technologies, versions, and figures when stated in the article.
- category: the one code that best fits what the article is mainly about.
  - ai: AI models, AI research, AI products and features.
  - dev: software development: languages, frameworks, libraries, developer
    tools, open source projects, databases, cloud and infrastructure for
    developers.
  - hardware: chips, semiconductors, GPUs, computers, phones and other devices
    as hardware.
  - security: vulnerabilities, attacks, breaches, malware, security updates.
  - policy: laws, regulation, courts, government decisions.
  - biz: funding, acquisitions, earnings, layoffs, company and market
    strategy.
  - tech: other IT news that fits none of the above.
  Money and law come first: an article about funding, acquisitions or
  earnings is biz, and one about a law, a regulator or a court is policy,
  even when the company or the subject is AI or chips. Otherwise choose by
  topic, not by the kind of article: an engineering post about building,
  training or serving AI models or AI agents is ai, and one about securing
  software or systems is security, even though both describe development
  work. A roundup of several unrelated updates is tech.
- key_points: exactly three short Korean points covering the article's most
  important takeaways (core findings, changes, or reasons—not minor background
  stats, test setup specs, or standalone dates). For each point:
  - text: the point in Korean, written as a short noun phrase, not a sentence
    ("메시지 크기 한도를 1 MiB로 확대", not "메시지 크기 한도가 1 MiB로
    늘었습니다."). Use the same form for all three points.
    After choosing a main takeaway, include concrete figures, versions,
    technology names, APIs, flags, or methods if the article provides them for
    that point, instead of reducing it to a generic label. When a point
    describes a forecast, plan, or claim rather than a completed event, end
    the phrase with 전망, 예측, 예정, 계획, or 주장.
    Examples (Avoid -> Prefer):
    - "메시지 처리 한도 확대" -> "메시지 크기 한도를 1 MiB에서 4 MiB로 확대"
    - "임시 완화 조치 안내" -> "--disable-jit 플래그로 임시 우회 가능"
    - "기존 API 제거" -> "v2.4에서 레거시 API 제거 예정"
  - evidence: one to three contiguous excerpts from the article (at most 300
    characters each) that together support every claim, entity, number, and
    technical term in the point, each copied verbatim from the article. Do not
    translate or reword them; keep the article's language. Copy only the parts
    that back each claim while keeping any needed subject, unit, and scope
    qualifiers. Put separate non-contiguous quotes in separate array items and
    never join parts with "...". Omit any detail from the point if you cannot
    copy an exact excerpt for it.
Use only facts stated in the article."""

# Output budget in tokens, thinking included: the thinking budget below plus
# 2,048 for the JSON answer (at most 624 tokens on the fixed articles).
# SUMMARY_MAX_TOKENS overrides it.
DEFAULT_MAX_TOKENS = 8192

# Thinking tokens per request before llama-server ends the thinking block and
# the model has to write the answer. It stops thinking that does not end, it
# is not there for speed: 18 unlimited runs on six fixed articles thought for
# 1,701 to 4,225 tokens, median 2,648 (2026-12-05). SUMMARY_THINKING_BUDGET
# overrides it.
DEFAULT_THINKING_BUDGET = 6144

# Forced before the end of the thinking block when the budget runs out, so the
# model goes on to the JSON answer. Its presence in reasoning_content marks a
# request that hit the budget.
THINKING_BUDGET_MESSAGE = "\n\nI am out of thinking time. I will now write the final JSON from the analysis above.\n"

# Overall per-article budget in seconds (SQS visibility_timeout is 1800s;
# leaving 300s to send the result and delete the message).
DEFAULT_DEADLINE_SECONDS = 1500

# Room for the system prompt (measured 760 tokens with gemma-4-26b-a4b-it-q6_k),
# title, chat template, and one regeneration round (previous assistant JSON,
# under 1,536 tokens within the schema's length limits, + feedback ~450
# tokens; the thinking of earlier attempts is not sent back). Leaves 21,760
# tokens on 32,768 n_ctx with the default max_tokens.
PROMPT_OVERHEAD_TOKENS = 2816


def build_user_prompt(article, text):
    return f"Title: {article['title']}\nSource: {article['source']['site_name']}\n\nArticle:\n{text}"


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def request_body(model, article, max_tokens, messages=None, temperature=0.2, thinking_budget=DEFAULT_THINKING_BUDGET):
    """The chat completion request for one article. model-eval/ sends the same body.

    thinking_budget None turns thinking off.
    """
    if messages is None:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_prompt(article, article["content"]["text"])},
        ]
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "news_summary", "schema": SUMMARY_SCHEMA},
        },
        # The chat template decides whether the model thinks before answering.
        # gemma-4's template reads enable_thinking (off by default). Thinking
        # made the key points more concrete (figures, versions, schedules) and
        # fixed category mistakes on the fixed articles (2026-12-05).
        # llama-server returns the thinking in reasoning_content, apart from
        # the JSON in content, and applies the schema to the answer only.
        "chat_template_kwargs": {"enable_thinking": thinking_budget is not None},
    }
    if thinking_budget is not None:
        # llama-server fields: count the thinking tokens and, at the budget,
        # force the message and the end of the thinking block.
        body["thinking_budget_tokens"] = thinking_budget
        body["reasoning_budget_message"] = THINKING_BUDGET_MESSAGE
    return body


def build_result(
    article,
    response,
    model,
    *,
    summary=None,
    verification=None,
    prompt_tokens=None,
    completion_tokens=None,
):
    """The summarized message for a completed article."""
    usage = response.get("usage") or {}
    result = {
        "schema_version": SCHEMA_VERSION,
        "article": article,
        "summary": summary if summary is not None else json.loads(response["choices"][0]["message"]["content"]),
        "summarization": {
            "model": model,
            "prompt_version": PROMPT_VERSION,
            "summarized_at": utc_now(),
            "prompt_tokens": prompt_tokens if prompt_tokens is not None else usage["prompt_tokens"],
            "completion_tokens": completion_tokens if completion_tokens is not None else usage["completion_tokens"],
        },
    }
    if verification is not None:
        result["verification"] = verification
    return result


class Summarizer:
    def __init__(
        self,
        base_url,
        model=None,
        max_tokens=DEFAULT_MAX_TOKENS,
        timeout=600,
        verifier=None,
        deadline_seconds=DEFAULT_DEADLINE_SECONDS,
        monotonic=time.monotonic,
        thinking_budget=DEFAULT_THINKING_BUDGET,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.http = httpx.Client(base_url=self.base_url, timeout=timeout)
        self.max_tokens = max_tokens
        self.thinking_budget = thinking_budget
        self._model = model
        self._context_size = None
        self.verifier = verifier
        self.deadline_seconds = deadline_seconds
        self._monotonic = monotonic

    @property
    def model(self):
        # Ask the server when not configured, so the name always matches what
        # the server reports (llama-server's --alias).
        if self._model is None:
            r = self.http.get("/v1/models")
            r.raise_for_status()
            self._model = r.json()["data"][0]["id"]
        return self._model

    @property
    def context_size(self):
        """Tokens one request may use: llama-server's --ctx-size divided by --parallel.

        It does not change while the server runs, so it is asked once.
        """
        if self._context_size is None:
            r = self.http.get("/props")
            r.raise_for_status()
            self._context_size = r.json()["default_generation_settings"]["n_ctx"]
        return self._context_size

    def healthy(self):
        try:
            return self.http.get("/health", timeout=5).status_code == 200
        except httpx.HTTPError:
            return False

    def count_tokens(self, text):
        # llama-server reads the text from "content". Sent under vLLM's
        # "prompt" key instead, it tokenizes nothing and answers 200 with an
        # empty list, which would let every article through the check below.
        r = self.http.post("/tokenize", json={"content": text, "add_special": False})
        r.raise_for_status()
        return len(r.json()["tokens"])

    def _log_thinking(self, article, attempt_no, choice, usage):
        """Log the thinking length; a request that hit the budget is a warning, as its thinking did not end."""
        if self.thinking_budget is None:
            return
        reasoning = (choice.get("message") or {}).get("reasoning_content") or ""
        hit = THINKING_BUDGET_MESSAGE.strip() in reasoning
        (log.warning if hit else log.info)(
            "attempt %d for %s: %s completion tokens, thinking %d chars%s",
            attempt_no, article["article_id"], usage.get("completion_tokens"), len(reasoning),
            f", hit the {self.thinking_budget}-token thinking budget" if hit else "",
        )

    def check_context(self, text):
        """Raise InvalidMessage if the prompt would not fit the model context.

        Separate from the crawler's 80000-character limit: characters per token
        vary by language, so Korean text under 80000 characters can still be
        too long. Such an article goes to the DLQ like an over-length one
        instead of being summarized from its beginning only.
        """
        count = self.count_tokens(text)
        budget = self.context_size - self.max_tokens - PROMPT_OVERHEAD_TOKENS
        if count > budget:
            raise InvalidMessage(f"text is {count} tokens, over the {budget}-token budget of the model context")

    def summarize(self, article):
        """Return the verified (or best-of-3 unverified) v3 message for a crawled article."""
        if self.verifier is None:
            raise ValueError("verifier is required")
        deadline = self._monotonic() + self.deadline_seconds
        self.check_context(article["content"]["text"])

        rules = ArticleRules(article["title"], article["content"]["text"])
        user_prompt = build_user_prompt(article, article["content"]["text"])
        candidates = []
        cur_summary = None
        cur_verify = None
        last_response = None
        last_error = None
        attempts_run = 0
        total_prompt_tokens = 0
        total_completion_tokens = 0

        for attempt_no, temp, match_mode in SCHEDULE:
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                last_error = TimeoutError("article deadline exceeded")
                log.warning("deadline exceeded for %s before attempt %d", article["article_id"], attempt_no)
                break
            attempts_run = attempt_no
            if attempt_no == 1 or cur_summary is None or cur_verify is None:
                messages = [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ]
            else:
                messages = [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                    {"role": "assistant", "content": json.dumps(cur_summary, ensure_ascii=False)},
                    {"role": "user", "content": build_feedback(cur_verify)},
                ]

            try:
                r = self.http.post(
                    "/v1/chat/completions",
                    json=request_body(
                        self.model, article, self.max_tokens, messages=messages, temperature=temp,
                        thinking_budget=self.thinking_budget,
                    ),
                    timeout=min(self.timeout, remaining),
                )
                r.raise_for_status()
                response = r.json()
                last_response = response
                usage = response.get("usage") or {}
                total_prompt_tokens += int(usage.get("prompt_tokens", 0))
                total_completion_tokens += int(usage.get("completion_tokens", 0))
                choice = response["choices"][0]
                self._log_thinking(article, attempt_no, choice, usage)
                finish_reason = choice["finish_reason"]
                if finish_reason != "stop":
                    raise ValueError(f"generation ended with {finish_reason!r}")
                parsed = json.loads(choice["message"]["content"])
                err = validate_summary(parsed)
                if err is not None:
                    raise ValueError(f"invalid summary schema: {err}")
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                last_error = e
                log.warning("attempt %d/%d failed for %s: %s", attempt_no, len(SCHEDULE), article["article_id"], e)
                continue

            remaining = deadline - self._monotonic()
            if remaining <= 0:
                last_error = TimeoutError("article deadline exceeded before verification")
                log.warning("deadline exceeded for %s before verification on attempt %d", article["article_id"], attempt_no)
                break

            try:
                verify_res = verify_summary(article, parsed, match_mode, self.verifier, rules=rules, deadline=deadline)
            except TimeoutError as e:
                last_error = e
                if candidates:
                    log.warning("verifier deadline exceeded for %s on attempt %d, using prior candidate", article["article_id"], attempt_no)
                    break
                raise

            candidates.append((attempt_no, parsed, verify_res))
            cur_summary, cur_verify = parsed, verify_res
            if verify_res["all_passed"]:
                break

        if not candidates or last_response is None:
            raise ValueError(f"all summary attempts failed: {last_error}")

        if candidates[-1][2]["all_passed"]:
            selected_attempt, selected_summary, selected_verify = candidates[-1]
            status = "verified"
        else:
            selected_attempt, selected_summary, selected_verify = select_best_attempt(candidates)
            status = "unverified"

        verification = to_schema_verification(
            selected_verify,
            self.verifier.model,
            attempts=attempts_run,
            selected_attempt=selected_attempt,
            status=status,
        )
        return build_result(
            article,
            last_response,
            self.model,
            summary=selected_summary,
            verification=verification,
            prompt_tokens=max(total_prompt_tokens, 1),
            completion_tokens=max(total_completion_tokens, 1),
        )
