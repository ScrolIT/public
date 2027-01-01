"""Run saved crawled messages through the poller's real pipeline on Claude,
without SQS, and report the result and estimated cost of each article.

    # Check the article files; sends nothing and needs no key.
    uv run python model-eval/try_claude.py --articles /tmp/eval/articles --out /tmp/eval/claude \
        --model claude-haiku-5-5

    # Call the paid APIs.
    export ANTHROPIC_API_KEY=... OPENROUTER_API_KEY=...
    uv run python model-eval/try_claude.py --articles /tmp/eval/articles --out /tmp/eval/claude \
        --model claude-haiku-5-5 --limit 3 --spend

It builds the summarizer from the environment as the poller does, with
LLM_BACKEND=claude, so SUMMARY_MAX_TOKENS, SUMMARY_IMPACTS, SUMMARY_TERMS and
the other settings apply. Each article gets up to three summary attempts with
Jev verification, then one impacts and up to three terms requests.

The cost covers every Claude request that returned a response, failed attempts
included. A request that timed out or errored has no token counts, and Jev
verification is billed by OpenRouter; neither is in the figure.
"""

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

# Import the poller package from summary-pipeline/poller/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from poller.claude_backend import EFFORT_LEVELS  # noqa: E402
from poller.main import (  # noqa: E402
    build_summarizer_from_env,
    impact_writer_from_env,
    summarize_article,
    term_writer_from_env,
)
from poller.message import InvalidMessage, parse_crawled  # noqa: E402

# US dollars per million input and output tokens, checked 2026-12-22 at
# https://platform.claude.com/docs/en/about-claude/pricing
PRICES = {
    "claude-opus-5-6": (4.00, 20.00),
    "claude-sonnet-5-6": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
# Haiku 5.5 charges more for a request whose prompt is over 100,000 tokens.
HAIKU_LONG_PROMPT_TOKENS = 100_000
HAIKU_LONG_PRICES = (0.50, 2.50)


def call_cost(model, prompt_tokens, completion_tokens):
    """Estimated US dollars for one request."""
    price_in, price_out = PRICES[model]
    if model == "claude-haiku-5-5" and prompt_tokens > HAIKU_LONG_PROMPT_TOKENS:
        price_in, price_out = HAIKU_LONG_PRICES
    return (prompt_tokens * price_in + completion_tokens * price_out) / 1_000_000


def record_calls(backend):
    """Wrap backend.complete and return the list its calls are recorded in.

    The result message only counts the summary attempts' tokens, and a failed
    article has no result message at all.
    """
    calls = []
    complete = backend.complete

    def recording_complete(messages, **kwargs):
        # Only the summary attempts leave the output schema to the backend.
        response_format = kwargs.get("response_format")
        call = {"step": response_format["json_schema"]["name"] if response_format else "summary"}
        calls.append(call)
        try:
            response = complete(messages, **kwargs)
        except Exception as e:
            call["error"] = (str(e) or type(e).__name__)[:300]
            raise
        call["finish_reason"] = response["choices"][0]["finish_reason"]
        call.update(response["usage"])
        return response

    backend.complete = recording_complete
    return calls


def run_article(article, summarizer, calls, impact_writer=None, term_writer=None):
    """Summarize one article and return its record; a failure is recorded, not raised."""
    calls.clear()
    rec = {"article_id": article["article_id"], "title": article["title"], "model": summarizer.model}
    started = time.monotonic()
    try:
        result = summarize_article(article, summarizer, impact_writer, term_writer)
        rec["passed"] = True
        rec["status"] = result["verification"]["status"]
        rec["result"] = result
    except Exception as e:  # record and keep going with the other articles
        rec["passed"] = False
        rec["status"] = "failed"
        rec["error"] = f"{type(e).__name__}: {str(e)[:300]}"
    rec["seconds"] = round(time.monotonic() - started, 1)
    counted = [c for c in calls if "prompt_tokens" in c]
    rec["attempts"] = sum(c["step"] == "summary" for c in calls)
    rec["prompt_tokens"] = sum(c["prompt_tokens"] for c in counted)
    rec["completion_tokens"] = sum(c["completion_tokens"] for c in counted)
    rec["cost_usd"] = sum(call_cost(summarizer.model, c["prompt_tokens"], c["completion_tokens"]) for c in counted)
    rec["calls_without_usage"] = len(calls) - len(counted)
    rec["calls"] = list(calls)
    return rec


def load_articles(directory, limit):
    """Return [(file stem, article)] for the first `limit` files, or raise InvalidMessage."""
    files = sorted(directory.glob("*.json"), key=lambda p: (len(p.stem), p.stem))[:limit]
    articles = []
    for path in files:
        try:
            articles.append((path.stem, parse_crawled(path.read_text(encoding="utf-8"))))
        except InvalidMessage as e:
            raise InvalidMessage(f"{path}: {e}") from e
    return articles


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--articles", type=Path, required=True, help="directory of news-crawled message files")
    parser.add_argument("--out", type=Path, required=True, help="directory for one JSON record per article")
    parser.add_argument("--model", choices=sorted(PRICES), required=True)
    parser.add_argument("--effort", choices=EFFORT_LEVELS, help="like LLM_EFFORT, which it overrides")
    parser.add_argument("--limit", type=int, default=3, help="articles to run (default: %(default)s)")
    parser.add_argument("--max-usd", type=float, default=1.0,
                        help="start no further article once the estimated Claude cost reaches this; "
                             "the running article can go over it (default: %(default)s)")
    parser.add_argument("--spend", action="store_true", help="really call the paid APIs; without it nothing is sent")
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be at least 1")
    if args.max_usd <= 0:
        parser.error("--max-usd must be above 0")

    try:
        articles = load_articles(args.articles, args.limit)
    except InvalidMessage as e:
        parser.error(str(e))
    if not articles:
        parser.error(f"no *.json files in {args.articles}")

    if not args.spend:
        for name, article in articles:
            print(f"{name}: {len(article['content']['text'])} chars | {article['title'][:70]}")
        print(f"dry run: {len(articles)} articles are valid, nothing was sent. Add --spend to run them on {args.model}.")
        return 0

    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    os.environ["LLM_BACKEND"] = "claude"
    os.environ["LLM_MODEL"] = args.model
    if args.effort:
        os.environ["LLM_EFFORT"] = args.effort
    try:
        summarizer = build_summarizer_from_env()
    except ValueError as e:  # a missing key or a bad setting
        parser.error(str(e))
    calls = record_calls(summarizer.backend)
    impact_writer = impact_writer_from_env(summarizer)
    term_writer = term_writer_from_env(summarizer)

    args.out.mkdir(parents=True, exist_ok=True)
    records = []
    total = 0.0
    for name, article in articles:
        if total >= args.max_usd:
            print(f"stopped before {name}: ${total:.4f} reached --max-usd {args.max_usd}")
            break
        rec = run_article(article, summarizer, calls, impact_writer, term_writer)
        records.append(rec)
        total += rec["cost_usd"]
        path = args.out / f"{args.model}__{name}.json"
        path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
        result = rec.get("result", {})
        print(
            f"{name} {'PASS' if rec['passed'] else 'FAIL'} {rec['status']} attempts={rec['attempts']} "
            f"in={rec['prompt_tokens']} out={rec['completion_tokens']} cost=${rec['cost_usd']:.4f} {rec['seconds']}s "
            f"impacts={len(result.get('impacts', {}))} terms={len(result.get('terms', []))}"
            + (f" calls_without_usage={rec['calls_without_usage']}" if rec["calls_without_usage"] else "")
            + (f" | {rec['error']}" if "error" in rec else ""),
            flush=True,
        )

    passed = sum(rec["passed"] for rec in records)
    print(f"{passed}/{len(records)} passed, ${total:.4f} estimated, ${total / len(records):.4f} per article")
    return 0 if passed == len(records) else 1


if __name__ == "__main__":
    sys.exit(main())
