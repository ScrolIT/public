"""Summarize saved crawled messages with several models, using the poller's
own prompts and output schema, and save every response. Models are called on
OpenRouter by default, or on a local llama-server with --base-url.

    export OPENROUTER_API_KEY=...
    uv run python model-eval/compare_models.py --articles /tmp/eval/articles --out /tmp/eval/results
    uv run python model-eval/compare_models.py --articles ... --out ... --mode noreason \
        --models qwen/qwen3.8-27b,thinkingmachines/inkling-2-mini
    uv run python model-eval/compare_models.py --articles ... --out ... --models google/gemma-4-26b-a4b-it:free --workers 1
    uv run python model-eval/compare_models.py --articles ... --out ... --models google/gemma-4-26b-a4b-it --quantization fp4
    uv run python model-eval/compare_models.py --articles ... --out ... --base-url http://localhost:8000 \
        --models gemma-4-26b-a4b-it-qat-q4_0 --workers 1

--base-url points at another OpenAI-compatible server, such as the poller's
own llama-server (llm/). OPENROUTER_API_KEY is then not needed; --mode
noreason and --quantization are OpenRouter options and change nothing there.

--quantization pins OpenRouter to providers serving that quantization, with no
fallback. Without it OpenRouter picks a provider per request, so one run can
mix bf16 and fp4 answers.

--mode same sends exactly the body poller/summarize.py sends to the model
server; only `model` differs. OpenRouter does not pass `chat_template_kwargs` or
llama-server's thinking budget on, so whether and how long a model thinks there
may differ from the poller.
--mode noreason adds OpenRouter's `reasoning: {enabled: false}`, the
OpenRouter form of `enable_thinking: False` (the poller's setting before 2026-12-05).

A response passes under the poller's rules: finish_reason "stop", content
that json.loads accepts, and a result that check_summarized accepts. The
/tokenize length check is skipped.
"""

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

# Import the poller package from summary-pipeline/poller/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from poller.message import parse_crawled, validate_summary  # noqa: E402
from poller.summarize import DEFAULT_MAX_TOKENS, build_result, request_body as poller_request_body  # noqa: E402

DEFAULT_MODELS = [
    "qwen/qwen3.8-27b",
    "microsoft/phi-4",
    "qwen/qwen3.6-35b-a3b",
    "thinkingmachines/inkling-2-mini",
    "google/gemma-4-26b-a4b-it:free",
]
OPENROUTER_URL = "https://openrouter.ai/api"
RATE_LIMIT_RETRIES = 5


def request_body(model, article, mode, quantization=None, max_tokens=DEFAULT_MAX_TOKENS):
    """The poller's chat completion body (Summarizer.summarize), for another model.

    `quantization` pins OpenRouter to providers that serve that quantization
    (bf16, fp8, fp4, ...) and forbids falling back to others. It changes only
    the routing, not what the model is asked.
    """
    body = poller_request_body(model, article, max_tokens)
    if mode == "noreason":
        body["reasoning"] = {"enabled": False}
    if quantization:
        body["provider"] = {"quantizations": [quantization], "allow_fallbacks": False}
    return body


def post_with_retry(http, body):
    """POST, waiting 15 s, 30 s, ... while the provider answers 429."""
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        started = time.monotonic()
        r = http.post("/v1/chat/completions", json=body)
        if r.status_code != 429 or attempt == RATE_LIMIT_RETRIES:
            return r, time.monotonic() - started
        time.sleep(15 * (attempt + 1))


def evaluate(http, model, idx, article, mode, quantization=None, max_tokens=DEFAULT_MAX_TOKENS):
    rec = {"model": model, "article": idx, "mode": mode, "quantization": quantization}
    try:
        r, elapsed = post_with_retry(http, request_body(model, article, mode, quantization, max_tokens))
        rec["status"] = r.status_code
        rec["latency_s"] = round(elapsed, 1)
        resp = r.json()
        rec["raw"] = resp
        rec["provider"] = resp.get("provider")
        if r.status_code != 200 or "choices" not in resp:
            rec["outcome"] = "http_error"
            return rec
        choice = resp["choices"][0]
        rec["finish_reason"] = choice.get("finish_reason")
        rec["usage"] = resp.get("usage")
        if choice.get("finish_reason") != "stop":
            rec["outcome"] = f"finish_{choice.get('finish_reason')}"
            return rec
        result = build_result(article, resp, model)
        rec["summary"] = result["summary"]
        err = validate_summary(result["summary"])
        if err is not None:
            raise ValueError(f"summary does not match schema: {err}")
        rec["outcome"] = "ok"
    except Exception as e:  # record and keep going with the other jobs
        rec["outcome"] = f"error: {type(e).__name__}: {str(e)[:200]}"
    return rec


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--articles", type=Path, required=True, help="directory of message bodies from pull_articles.py")
    parser.add_argument("--out", type=Path, required=True, help="directory for one JSON result per model and article")
    parser.add_argument("--mode", choices=["same", "noreason"], default="same")
    parser.add_argument("--models", help="comma-separated OpenRouter model IDs (default: %(default)s)",
                        default=",".join(DEFAULT_MODELS))
    parser.add_argument("--workers", type=int, default=10, help="parallel requests; use 1 for rate-limited free models")
    parser.add_argument("--quantization", help="serve only from providers with this quantization, e.g. bf16 or fp4")
    parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS,
                        help="output budget, like the poller's SUMMARY_MAX_TOKENS (default: %(default)s)")
    parser.add_argument("--base-url", default=OPENROUTER_URL,
                        help="OpenAI-compatible server without /v1 (default: %(default)s)")
    args = parser.parse_args()

    key = os.environ.get("OPENROUTER_API_KEY")
    on_openrouter = args.base_url.rstrip("/") == OPENROUTER_URL
    if on_openrouter and not key:
        parser.error("set OPENROUTER_API_KEY")
    headers = {"Authorization": f"Bearer {key}"} if on_openrouter else {}
    args.out.mkdir(parents=True, exist_ok=True)

    files = sorted(args.articles.glob("*.json"), key=lambda p: (len(p.stem), p.stem))
    articles = [(int(p.stem), parse_crawled(p.read_text(encoding="utf-8"))) for p in files]
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    jobs = [(m, idx, a) for m in models for idx, a in articles]

    http = httpx.Client(base_url=args.base_url.rstrip("/"), timeout=600, headers=headers)
    with ThreadPoolExecutor(args.workers) as ex:
        for rec in ex.map(lambda job: evaluate(http, *job, args.mode, args.quantization, args.max_tokens), jobs):
            name = rec["model"].replace("/", "__").replace(":", "_")
            prefix = f"{args.mode}-{args.quantization}" if args.quantization else args.mode
            path = args.out / f"{prefix}__{name}__{rec['article']}.json"
            path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
            u = rec.get("usage") or {}
            reasoning = (u.get("completion_tokens_details") or {}).get("reasoning_tokens")
            print(f"{rec['model']:34} a{rec['article']} {rec['outcome'][:40]:20} {rec.get('provider')} {rec.get('latency_s')}s "
                  f"in={u.get('prompt_tokens')} out={u.get('completion_tokens')} reasoning={reasoning} "
                  f"cost={u.get('cost')}", flush=True)


if __name__ == "__main__":
    main()
