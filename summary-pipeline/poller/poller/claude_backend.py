"""Claude backend for the news summarizer, through the official ``anthropic`` SDK.

``Summarizer``, ``ImpactWriter`` and ``TermWriter`` speak the OpenAI chat
completions shape. This module converts their calls to the Messages API and
the answers back, so they stay unchanged. It is separate from backend.py so
the other backends do not import the SDK.
"""

import logging
import math
import time

import anthropic
import httpx

from .backend import SummaryBackend, _json_response_format, _parse_retry_after
from .errors import UNKNOWN, KnownFailure

log = logging.getLogger("poller")

DEFAULT_CLAUDE_BASE_URL = "https://api.anthropic.com"
# claude-opus-5-6, claude-sonnet-5-6 and claude-haiku-5-5 all have a 1M window.
DEFAULT_CLAUDE_CONTEXT_SIZE = 1_000_000

EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
DEFAULT_CLAUDE_EFFORT = "medium"
# Opus 5.6 and Sonnet 5.6 cannot turn thinking off, so a caller that asks for
# no thinking (impacts, terms) gets the lowest effort instead.
NO_THINKING_EFFORT = "low"

# Summary output budget, thinking included. Higher than the llama-server
# default because effort does not cap the thinking tokens the way
# thinking_budget_tokens does.
DEFAULT_CLAUDE_MAX_TOKENS = 16000
# Callers that ask for no thinking size max_tokens for the JSON answer alone
# (384 to 1,536). The model still thinks and that counts, so raise their limit.
MIN_MAX_TOKENS_WITHOUT_THINKING = 8192

CONNECT_TIMEOUT_SECONDS = 10.0


class ClaudeBackendError(KnownFailure, httpx.HTTPError):
    """A failed Claude call, as a type the summarizer, impacts and terms already catch.

    The SDK's own exceptions derive from neither ``httpx`` (it is built on
    ``httpx2``) nor ``ValueError`` and would escape their retry handling.
    It carries the error_code to log, as errors.py cannot tell these apart.
    """

    def __init__(self, message, *, error_code=UNKNOWN, http_status=None):
        super().__init__(message)
        self.error_code = error_code
        self.http_status = http_status


def _status_error_code(e):
    if e.status_code == 401:
        return "LLM_AUTH_FAILED"
    # The documented answer to a billing problem is 402 billing_error. A used-up
    # prepaid balance has also been reported as 400 invalid_request_error, which
    # has no code of its own, so only the message tells it from a bad request.
    if (
        e.status_code == 402
        or e.type == "billing_error"
        or (
            e.status_code == 400
            and e.type == "invalid_request_error"
            and "credit balance is too low" in str(e.api_message or "").lower()
        )
    ):
        return "LLM_BILLING_FAILED"
    return "LLM_HTTP_ERROR"


def _translate_error(e):
    if isinstance(e, anthropic.APITimeoutError):
        return TimeoutError("Claude request timed out")
    if isinstance(e, anthropic.APIStatusError):
        detail = (e.api_message or "")[:200]
        return ClaudeBackendError(
            f"Claude API HTTP {e.status_code} {e.type}: {detail} (request {e.request_id})",
            error_code=_status_error_code(e),
            http_status=e.status_code,
        )
    return ClaudeBackendError(
        f"Claude API {type(e).__name__}: {str(e)[:200]}",
        error_code="LLM_CONNECTION_ERROR" if isinstance(e, anthropic.APIConnectionError) else UNKNOWN,
    )


def _is_transient(e):
    """The SDK's own retry rule; its retry loop is off because it ignores the deadline."""
    if isinstance(e, anthropic.APIStatusError):
        should_retry = e.response.headers.get("x-should-retry")
        if should_retry in ("true", "false"):
            return should_retry == "true"
        return e.status_code in (408, 409, 429) or e.status_code >= 500
    return isinstance(e, anthropic.APIConnectionError)


class ClaudeBackend(SummaryBackend):
    """Claude Messages API backend with structured outputs and adaptive thinking.

    Server-side refusal fallbacks are deliberately not enabled: the result
    message records ``model``, and a fallback would answer with another one.
    """

    def __init__(
        self,
        api_key,
        *,
        model,
        base_url=DEFAULT_CLAUDE_BASE_URL,
        context_size=DEFAULT_CLAUDE_CONTEXT_SIZE,
        effort=DEFAULT_CLAUDE_EFFORT,
        client=None,
        sleep=time.sleep,
        monotonic=time.monotonic,
        max_retries=3,
    ):
        # No default model: prices differ about 40-fold between them.
        if not model or not str(model).strip():
            raise ValueError(
                "LLM_MODEL is required when LLM_BACKEND=claude "
                "(claude-opus-5-6, claude-sonnet-5-6 or claude-haiku-5-5)"
            )
        if effort not in EFFORT_LEVELS:
            raise ValueError(f"LLM_EFFORT must be one of {', '.join(EFFORT_LEVELS)}, not {effort!r}")
        self._model = str(model).strip()
        self._base_url = base_url.rstrip("/")
        self._context_size = int(context_size)
        self.effort = effort
        self.sleep = sleep
        self._monotonic = monotonic
        self.max_retries = int(max_retries)
        if client is None:
            # Checked here so the SDK never falls back to another credential
            # on the machine (ANTHROPIC_AUTH_TOKEN or an `ant` profile).
            key = str(api_key or "").strip()
            if not key:
                raise ValueError("ANTHROPIC_API_KEY is required when LLM_BACKEND=claude")
            # An illegal header value would end up in the HTTP library's error message.
            if not key.isascii() or not key.isprintable() or " " in key:
                raise ValueError("ANTHROPIC_API_KEY contains characters that are not valid in a key")
            client = anthropic.Anthropic(api_key=key, base_url=self._base_url, max_retries=0)
        self.client = client.with_options(max_retries=0)

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def model(self) -> str:
        return self._model

    @property
    def context_size(self) -> int:
        return self._context_size

    def check_health(self) -> None:
        """The Claude API has no server of ours to wait for."""

    def count_tokens(self, text: str) -> int:
        # An offline estimate meant to err high, not a measurement. The
        # count_tokens endpoint is exact, but a network error there would fail
        # the article before its first attempt, and the crawler's 80,000
        # characters are far below the 1M window either way.
        ascii_chars = sum(1 for c in text if ord(c) < 128)
        return math.ceil(ascii_chars * 0.6 + (len(text) - ascii_chars) * 2.0)

    def build_request_body(self, messages, *, max_tokens, temperature, thinking_budget, response_format=None) -> dict:
        """Build the Messages API parameters.

        ``temperature`` is dropped, as current models reject it. Of
        ``thinking_budget`` only None or not None matters: there is no token
        budget for thinking, effort controls it.
        """
        if thinking_budget is None:
            effort = NO_THINKING_EFFORT
            max_tokens = max(max_tokens, MIN_MAX_TOKENS_WITHOUT_THINKING)
        else:
            effort = self.effort
        response_format = response_format if response_format is not None else _json_response_format()
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"],
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": effort,
                "format": {
                    "type": "json_schema",
                    # Returns a converted copy: limits the API rejects or ignores
                    # (maxItems, maxLength, ...) move into the descriptions. The
                    # callers still validate against the original schema.
                    "schema": anthropic.transform_schema(response_format["json_schema"]["schema"]),
                },
            },
        }
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        if system:
            body["system"] = system
        return body

    def complete(self, messages, *, max_tokens, temperature, thinking_budget, timeout, response_format=None) -> dict:
        body = self.build_request_body(
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            thinking_budget=thinking_budget,
            response_format=response_format,
        )
        deadline = self._monotonic() + timeout
        attempt = 0
        while True:
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                raise TimeoutError("Claude completion deadline exceeded")
            try:
                message = self.client.messages.create(
                    **body,
                    timeout=anthropic.Timeout(remaining, connect=min(CONNECT_TIMEOUT_SECONDS, remaining)),
                )
                return self._to_chat_completion(message)
            except anthropic.AnthropicError as e:
                error = _translate_error(e)
                if attempt >= self.max_retries or not _is_transient(e):
                    raise error from e
                response = getattr(e, "response", None)
                retry_after = _parse_retry_after(response.headers.get("retry-after")) if response is not None else None
                wait = retry_after if retry_after is not None else float(2**attempt)
                if wait >= deadline - self._monotonic():
                    # The retry could not start in time, so fail now with the real cause.
                    raise error from e
            attempt += 1
            log.warning("%s, retry %d/%d in %.1fs", error, attempt, self.max_retries, wait)
            self.sleep(wait)

    def _to_chat_completion(self, message) -> dict:
        """Convert a Messages API response to the chat completions shape the callers read."""
        # Thinking blocks come first, and the answer is the last text block.
        texts = [block.text for block in message.content if block.type == "text"]
        details = message.usage.output_tokens_details
        thinking_tokens = details.thinking_tokens if details is not None else None
        log.info(
            "claude %s stop=%s input=%d output=%d thinking=%s tokens",
            self.model, message.stop_reason, message.usage.input_tokens, message.usage.output_tokens, thinking_tokens,
        )
        if message.stop_reason == "refusal" and message.stop_details is not None:
            log.warning("claude refused the request, category %s", message.stop_details.category)
        return {
            "choices": [
                {
                    # Only a normal end is "stop". Every other reason (max_tokens,
                    # refusal, schema_enforcement_failed, ...) keeps its name and
                    # fails the attempt.
                    "finish_reason": "stop" if message.stop_reason == "end_turn" else str(message.stop_reason),
                    "message": {"role": "assistant", "content": texts[-1] if texts else ""},
                }
            ],
            "usage": {
                "prompt_tokens": message.usage.input_tokens,
                "completion_tokens": message.usage.output_tokens,
                "completion_tokens_details": {"reasoning_tokens": thinking_tokens},
            },
        }
