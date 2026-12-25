"""LLM backend abstraction for the news summarizer.

Defines ``SummaryBackend`` and two implementations:
- ``LlamaServerBackend`` for local or self-hosted llama.cpp ``llama-server``.
- ``OpenRouterBackend`` for OpenRouter's Chat Completions API.

``ClaudeBackend`` is in claude_backend.py, which needs the ``anthropic`` SDK.
"""

from abc import ABC, abstractmethod
import logging
import math
import time

import httpx

from .errors import ModelServerUnhealthy
from .message import SUMMARY_SCHEMA

log = logging.getLogger("poller")

# Forced before the end of the thinking block when the llama-server budget runs
# out, so the model goes on to the JSON answer.
THINKING_BUDGET_MESSAGE = "\n\nI am out of thinking time. I will now write the final JSON from the analysis above.\n"

DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api"
DEFAULT_OPENROUTER_MODEL = "google/gemma-4-26b-a4b-it"
DEFAULT_OPENROUTER_CONTEXT_SIZE = 262144
DEFAULT_OPENROUTER_PROVIDER_ORDER = ("primeintellect/flex", "coreweave/bf16")
OPENROUTER_TRANSIENT_STATUSES = (429, 500, 502, 503, 504)


def _json_response_format():
    return {
        "type": "json_schema",
        "json_schema": {"name": "news_summary", "schema": SUMMARY_SCHEMA},
    }


def _parse_retry_after(header_value):
    if not header_value:
        return None
    try:
        seconds = float(header_value)
    except ValueError:
        return None
    return seconds if seconds > 0 else None


class SummaryBackend(ABC):
    """Abstract chat completion backend used by ``Summarizer``."""

    @property
    @abstractmethod
    def base_url(self) -> str:
        """Base URL of the backend endpoint (without /v1)."""

    @property
    @abstractmethod
    def model(self) -> str:
        """Model identifier recorded in summarization metadata."""

    @property
    @abstractmethod
    def context_size(self) -> int:
        """Maximum context tokens allowed per request."""

    @abstractmethod
    def check_health(self) -> None:
        """Raise ModelServerUnhealthy unless the backend is ready to accept requests."""

    def healthy(self) -> bool:
        try:
            self.check_health()
        except ModelServerUnhealthy:
            return False
        return True

    @abstractmethod
    def count_tokens(self, text: str) -> int:
        """Return the token count (or conservative upper bound) for text."""

    @abstractmethod
    def build_request_body(self, messages, *, max_tokens, temperature, thinking_budget, response_format=None) -> dict:
        """Build the OpenAI-compatible /v1/chat/completions payload."""

    @abstractmethod
    def complete(self, messages, *, max_tokens, temperature, thinking_budget, timeout, response_format=None) -> dict:
        """Run one chat completion call and return the decoded JSON response."""

    def extract_reasoning(self, choice: dict) -> str:
        """Extract reasoning text from either llama-server or OpenRouter responses."""
        message = choice.get("message") or {}
        return message.get("reasoning_content") or message.get("reasoning") or ""

    def hit_thinking_budget(self, choice: dict, thinking_budget: int | None) -> bool:
        """Return True if the backend reported cutting off thinking at the budget."""
        return False


class LlamaServerBackend(SummaryBackend):
    """llama.cpp llama-server backend using /health, /props, and /tokenize."""

    def __init__(self, base_url="http://localhost:8000", model=None, timeout=600.0, http=None):
        self._base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.http = http if http is not None else httpx.Client(base_url=self._base_url, timeout=timeout)
        self._model = model
        self._context_size = None

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def model(self) -> str:
        # Ask the server when not configured, so the name always matches what
        # the server reports (llama-server's --alias).
        if self._model is None:
            r = self.http.get("/v1/models")
            r.raise_for_status()
            self._model = r.json()["data"][0]["id"]
        return self._model

    @property
    def context_size(self) -> int:
        """Tokens one request may use: llama-server's --ctx-size divided by --parallel.

        It does not change while the server runs, so it is asked once.
        """
        if self._context_size is None:
            r = self.http.get("/props")
            r.raise_for_status()
            self._context_size = r.json()["default_generation_settings"]["n_ctx"]
        return self._context_size

    def check_health(self) -> None:
        try:
            status = self.http.get("/health", timeout=5).status_code
        except httpx.HTTPError as e:
            raise ModelServerUnhealthy(f"/health did not answer: {type(e).__name__}: {e}") from e
        if status != 200:
            # 503 while the model loads.
            raise ModelServerUnhealthy(f"/health answered HTTP {status}", status)

    def count_tokens(self, text: str) -> int:
        # llama-server reads the text from "content". Sent under vLLM's
        # "prompt" key instead, it tokenizes nothing and answers 200 with an
        # empty list, which would let every article through the context check.
        r = self.http.post("/tokenize", json={"content": text, "add_special": False})
        r.raise_for_status()
        return len(r.json()["tokens"])

    def build_request_body(self, messages, *, max_tokens, temperature, thinking_budget, response_format=None) -> dict:
        body = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "response_format": response_format if response_format is not None else _json_response_format(),
            # The chat template decides whether the model thinks before answering.
            # gemma-4's template reads enable_thinking (off by default).
            "chat_template_kwargs": {"enable_thinking": thinking_budget is not None},
        }
        if thinking_budget is not None:
            # llama-server fields: count the thinking tokens and, at the budget,
            # force the message and the end of the thinking block.
            body["thinking_budget_tokens"] = thinking_budget
            body["reasoning_budget_message"] = THINKING_BUDGET_MESSAGE
        return body

    def complete(self, messages, *, max_tokens, temperature, thinking_budget, timeout, response_format=None) -> dict:
        r = self.http.post(
            "/v1/chat/completions",
            json=self.build_request_body(
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
                thinking_budget=thinking_budget,
                response_format=response_format,
            ),
            timeout=timeout,
        )
        r.raise_for_status()
        return r.json()

    def hit_thinking_budget(self, choice: dict, thinking_budget: int | None) -> bool:
        if thinking_budget is None:
            return False
        return THINKING_BUDGET_MESSAGE.strip() in self.extract_reasoning(choice)


class OpenRouterBackend(SummaryBackend):
    """OpenRouter Chat Completions backend with provider routing and transient retries."""

    def __init__(
        self,
        api_key,
        *,
        model=DEFAULT_OPENROUTER_MODEL,
        base_url=DEFAULT_OPENROUTER_BASE_URL,
        timeout=180.0,
        context_size=DEFAULT_OPENROUTER_CONTEXT_SIZE,
        provider_order=DEFAULT_OPENROUTER_PROVIDER_ORDER,
        allow_fallbacks=True,
        http=None,
        sleep=time.sleep,
        monotonic=time.monotonic,
        max_retries=3,
    ):
        self._base_url = base_url.rstrip("/")
        if not model or not str(model).strip():
            raise ValueError("LLM_MODEL is required for OpenRouterBackend")
        self._model = str(model).strip()
        self._context_size = int(context_size)
        self.timeout = float(timeout)
        self.provider_order = tuple(p for p in provider_order if p)
        self.allow_fallbacks = bool(allow_fallbacks)
        self.sleep = sleep
        self._monotonic = monotonic
        self.max_retries = int(max_retries)
        if http is None:
            if not api_key or not str(api_key).strip():
                raise ValueError("OPENROUTER_API_KEY is required")
            self.http = httpx.Client(
                base_url=self._base_url,
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=self.timeout,
            )
        else:
            self.http = http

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
        """OpenRouter has no server of ours to wait for."""

    def count_tokens(self, text: str) -> int:
        # OpenRouter has no /tokenize endpoint; use a conservative upper bound
        # (~0.35 tok/ASCII char, ~0.60 tok/non-ASCII char; measured Korean gemma-4
        # ratio is ~0.47 tok/char).
        ascii_chars = sum(1 for c in text if ord(c) < 128)
        non_ascii_chars = len(text) - ascii_chars
        return math.ceil(ascii_chars * 0.35 + non_ascii_chars * 0.60)

    def build_request_body(self, messages, *, max_tokens, temperature, thinking_budget, response_format=None) -> dict:
        reasoning = (
            {"enabled": True, "max_tokens": thinking_budget}
            if thinking_budget is not None
            else {"enabled": False}
        )
        body = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "response_format": response_format if response_format is not None else _json_response_format(),
            "reasoning": reasoning,
        }
        if self.provider_order:
            body["provider"] = {
                "order": list(self.provider_order),
                "only": list(self.provider_order),
                "allow_fallbacks": self.allow_fallbacks,
                "require_parameters": True,
            }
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
        for attempt in range(self.max_retries + 1):
            remaining = deadline - self._monotonic()
            if remaining <= 0:
                raise TimeoutError("OpenRouter completion deadline exceeded")
            req_timeout = min(self.timeout, remaining)
            try:
                r = self.http.post("/v1/chat/completions", json=body, timeout=req_timeout)
                if r.status_code not in OPENROUTER_TRANSIENT_STATUSES:
                    r.raise_for_status()
                    return r.json()
                if attempt == self.max_retries:
                    r.raise_for_status()
                retry_after = _parse_retry_after(r.headers.get("Retry-After")) if r.status_code == 429 else None
                wait = retry_after if retry_after is not None else float(2**attempt)
                log.warning(
                    "OpenRouter HTTP %d on attempt %d/%d, retrying in %.1fs",
                    r.status_code,
                    attempt + 1,
                    self.max_retries + 1,
                    wait,
                )
            except httpx.TransportError as e:
                if attempt == self.max_retries:
                    raise
                wait = float(2**attempt)
                log.warning(
                    "OpenRouter transport error on attempt %d/%d (%s), retrying in %.1fs",
                    attempt + 1,
                    self.max_retries + 1,
                    e,
                    wait,
                )

            remaining = deadline - self._monotonic()
            if remaining <= 0:
                raise TimeoutError("OpenRouter completion deadline exceeded")
            self.sleep(min(wait, remaining))

        raise RuntimeError("OpenRouter retry exhausted")
