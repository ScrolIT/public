"""Receive crawled articles from SQS, summarize them with the model server
(llama-server, llm/) and send the results to the summarized queue.

    python -m poller                 # run the loop
    python -m poller --file msg.json # summarize one message file, print the result
"""

import argparse
import json
import logging
import os
import signal
import sys
import time

from botocore.exceptions import BotoCoreError, ClientError

from .backend import (
    DEFAULT_OPENROUTER_BASE_URL,
    DEFAULT_OPENROUTER_CONTEXT_SIZE,
    DEFAULT_OPENROUTER_MODEL,
    DEFAULT_OPENROUTER_PROVIDER_ORDER,
    LlamaServerBackend,
    OpenRouterBackend,
)
from .impacts import ImpactWriter
from .message import InvalidMessage, check_summarized, parse_crawled
from .summarize import DEFAULT_DEADLINE_SECONDS, DEFAULT_MAX_TOKENS, DEFAULT_THINKING_BUDGET, Summarizer
from .terms import TermWriter
from .verify import DEFAULT_DECISIONS_URL, DEFAULT_VERIFIER_MODEL, JevVerifier

log = logging.getLogger("poller")

# Wait before checking the model server again while it is down.
HEALTH_RETRY_SECONDS = 10

# Wait before receiving again after an SQS call fails. boto3 has already
# retried the call by then. A message left unacknowledged becomes visible
# again after its visibility timeout, so nothing is lost.
SQS_RETRY_SECONDS = 10

# A failed summary becomes visible again after 30 s, then 60 s, then 120 s.
# The third failure moves it to the DLQ (maxReceiveCount = 3).
RETRY_BASE_SECONDS = 30


def summarize_article(article, summarizer, impact_writer=None, term_writer=None):
    result = summarizer.summarize(article)
    if impact_writer is not None:
        impacts = impact_writer.write(article, result["summary"])
        if impacts:
            result["impacts"] = impacts
        log.info("impacts %s domains=%s", article["article_id"], sorted(impacts or {}))
    if term_writer is not None:
        terms = term_writer.write(article, result["summary"])
        if terms:
            result["terms"] = terms
        log.info("terms %s names=%s", article["article_id"], [term["name"] for term in terms or []])
    check_summarized(result)
    for line, entry in enumerate(result["verification"]["lines"], start=1):
        rule = entry["rule"]
        if rule["context_terms"] or rule["unseen"]:
            log.info(
                "rule check %s line=%d context_terms=%s unseen=%s",
                article["article_id"],
                line,
                rule["context_terms"],
                rule["unseen"],
            )
    v = result["verification"]
    scores = [round(entry["score"], 2) for entry in v["lines"]]
    log.info(
        "verified %s status=%s attempts=%d selected=%d mode=%s scores=%s",
        article["article_id"],
        v["status"],
        v["attempts"],
        v["selected_attempt"],
        v["match_mode"],
        scores,
    )
    return result


class Poller:
    def __init__(self, sqs, source_url, result_url, summarizer, impact_writer=None, term_writer=None):
        self.sqs = sqs
        self.source_url = source_url
        self.result_url = result_url
        self.summarizer = summarizer
        self.impact_writer = impact_writer
        self.term_writer = term_writer
        self.stopping = False

    def stop(self, signum, frame):
        log.info("received signal %d, stopping after the current message", signum)
        self.stopping = True

    def run(self):
        while not self.stopping:
            # Receive nothing while the model server is down: the messages stay in the
            # queue instead of failing their way into the DLQ.
            if not self.summarizer.healthy():
                log.warning("model server is not healthy, retrying in %d s", HEALTH_RETRY_SECONDS)
                time.sleep(HEALTH_RETRY_SECONDS)
                continue
            # A network outage or an AWS error must not end the loop: receive,
            # delete and change_message_visibility all raise once boto3 gives
            # up retrying.
            try:
                response = self.sqs.receive_message(
                    QueueUrl=self.source_url,
                    MaxNumberOfMessages=1,
                    WaitTimeSeconds=20,
                    MessageSystemAttributeNames=["ApproximateReceiveCount"],
                )
                for sqs_message in response.get("Messages", []):
                    self.handle(sqs_message)
            except (BotoCoreError, ClientError):
                log.exception("SQS call failed, retrying in %d s", SQS_RETRY_SECONDS)
                time.sleep(SQS_RETRY_SECONDS)

    def handle(self, sqs_message):
        receipt = sqs_message["ReceiptHandle"]
        receive_count = int(sqs_message["Attributes"]["ApproximateReceiveCount"])
        try:
            article = parse_crawled(sqs_message["Body"])
        except InvalidMessage as e:
            # Retrying cannot help; let it reach the DLQ without waiting.
            log.error("invalid message %s (receive %d): %s", sqs_message["MessageId"], receive_count, e)
            self.retry_later(receipt, 0)
            return

        article_id = article["article_id"]
        started = time.monotonic()
        try:
            result = summarize_article(article, self.summarizer, self.impact_writer, self.term_writer)
        except InvalidMessage as e:
            # Too long for the model context: as hopeless as an invalid message.
            log.error("cannot summarize %s (receive %d): %s", article_id, receive_count, e)
            self.retry_later(receipt, 0)
            return
        except Exception:
            delay = RETRY_BASE_SECONDS * 2 ** (receive_count - 1)
            log.exception("summary failed for %s (receive %d), retrying in %d s", article_id, receive_count, delay)
            self.retry_later(receipt, delay)
            return

        # Send before deleting: if the delete fails, the article is summarized
        # again and the store drops the duplicate by article_id.
        try:
            self.sqs.send_message(QueueUrl=self.result_url, MessageBody=json.dumps(result, ensure_ascii=False))
        except Exception:
            log.exception("could not send the result for %s, retrying in %d s", article_id, RETRY_BASE_SECONDS)
            self.retry_later(receipt, RETRY_BASE_SECONDS)
            return
        self.sqs.delete_message(QueueUrl=self.source_url, ReceiptHandle=receipt)
        s = result["summarization"]
        log.info(
            "summarized %s in %.1f s (%d prompt + %d completion tokens)",
            article_id,
            time.monotonic() - started,
            s["prompt_tokens"],
            s["completion_tokens"],
        )

    def retry_later(self, receipt, seconds):
        self.sqs.change_message_visibility(QueueUrl=self.source_url, ReceiptHandle=receipt, VisibilityTimeout=seconds)


def env(name, old_name):
    """Read a setting, falling back to the name it had while the server was vLLM."""
    value = os.environ.get(name)
    if value is None and os.environ.get(old_name) is not None:
        log.warning("%s is deprecated, use %s", old_name, name)
        value = os.environ[old_name]
    return value


def thinking_budget_from_env():
    """The thinking budget in tokens, or None when SUMMARY_THINKING turns thinking off."""
    if os.environ.get("SUMMARY_THINKING", "on").strip().lower() in ("off", "false", "0", "no"):
        return None
    return int(os.environ.get("SUMMARY_THINKING_BUDGET", DEFAULT_THINKING_BUDGET))


def impact_writer_from_env(summarizer):
    """The impact writer, or None when SUMMARY_IMPACTS turns the per-domain impact lines off."""
    if os.environ.get("SUMMARY_IMPACTS", "on").strip().lower() in ("off", "false", "0", "no"):
        return None
    return ImpactWriter(summarizer)


def term_writer_from_env(summarizer):
    """The term writer, or None when SUMMARY_TERMS turns the glossary terms off."""
    if os.environ.get("SUMMARY_TERMS", "on").strip().lower() in ("off", "false", "0", "no"):
        return None
    return TermWriter(summarizer)


def parse_bool_env(name, default=True):
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("off", "false", "0", "no")


def parse_provider_order(raw):
    if raw is None:
        return DEFAULT_OPENROUTER_PROVIDER_ORDER
    stripped = raw.strip()
    if not stripped:
        return ()
    return tuple(item.strip() for item in stripped.split(",") if item.strip())


def build_summarizer_from_env(*, openrouter_api_key=None):
    """Build a Summarizer and its configured LLM backend from environment variables."""
    resolved_openrouter_key = openrouter_api_key if openrouter_api_key is not None else os.environ.get("OPENROUTER_API_KEY")
    backend_name = os.environ.get("LLM_BACKEND", "llama-server").strip().lower()

    if backend_name == "llama-server":
        timeout = float(os.environ.get("LLM_TIMEOUT_SECONDS", "600"))
        backend = LlamaServerBackend(
            base_url=env("LLM_BASE_URL", "VLLM_BASE_URL") or "http://localhost:8000",
            # Unset, the first model the server lists is used. Setting it only
            # matters when the server lists several models, where the first may
            # not be the right one.
            model=env("LLM_MODEL", "VLLM_MODEL") or None,
            timeout=timeout,
        )
    elif backend_name == "openrouter":
        timeout = float(os.environ.get("LLM_TIMEOUT_SECONDS", "180"))
        backend = OpenRouterBackend(
            api_key=resolved_openrouter_key,
            model=env("LLM_MODEL", "VLLM_MODEL") or DEFAULT_OPENROUTER_MODEL,
            base_url=env("LLM_BASE_URL", "VLLM_BASE_URL") or DEFAULT_OPENROUTER_BASE_URL,
            timeout=timeout,
            context_size=int(os.environ.get("LLM_CONTEXT_SIZE", DEFAULT_OPENROUTER_CONTEXT_SIZE)),
            provider_order=parse_provider_order(os.environ.get("LLM_PROVIDER_ORDER")),
            allow_fallbacks=parse_bool_env("LLM_PROVIDER_ALLOW_FALLBACKS", default=True),
        )
    else:
        raise ValueError(f"unsupported LLM_BACKEND: {backend_name!r}")

    verifier = JevVerifier(
        api_key=resolved_openrouter_key,
        model=os.environ.get("VERIFIER_MODEL") or DEFAULT_VERIFIER_MODEL,
        url=os.environ.get("VERIFIER_URL") or DEFAULT_DECISIONS_URL,
        timeout=float(os.environ.get("VERIFIER_TIMEOUT_SECONDS", "45")),
    )
    return Summarizer(
        base_url=backend.base_url,
        backend=backend,
        max_tokens=int(os.environ.get("SUMMARY_MAX_TOKENS", DEFAULT_MAX_TOKENS)),
        timeout=timeout,
        verifier=verifier,
        deadline_seconds=float(os.environ.get("SUMMARY_DEADLINE_SECONDS", DEFAULT_DEADLINE_SECONDS)),
        thinking_budget=thinking_budget_from_env(),
    )


def summarize_file(path, summarizer, impact_writer=None, term_writer=None):
    with open(path, encoding="utf-8") as f:
        article = parse_crawled(f.read())
    result = summarize_article(article, summarizer, impact_writer, term_writer)
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    print()


def main():
    parser = argparse.ArgumentParser(prog="poller")
    parser.add_argument("--file", help="summarize this news-crawled message file and print the result, without SQS")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.Formatter.converter = time.gmtime
    # httpx logs every request at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    summarizer = build_summarizer_from_env()

    impact_writer = impact_writer_from_env(summarizer)
    term_writer = term_writer_from_env(summarizer)

    if args.file:
        summarize_file(args.file, summarizer, impact_writer, term_writer)
        return

    import boto3

    sqs = boto3.client("sqs", region_name=os.environ.get("AWS_REGION", "ap-northeast-2"))
    source_url = sqs.get_queue_url(QueueName=os.environ.get("NEWS_QUEUE_NAME", "scrolit-dev-news-crawled"))["QueueUrl"]
    result_url = sqs.get_queue_url(QueueName=os.environ.get("SUMMARIZED_QUEUE_NAME", "scrolit-dev-news-summarized"))["QueueUrl"]

    poller = Poller(sqs, source_url, result_url, summarizer, impact_writer, term_writer)
    signal.signal(signal.SIGTERM, poller.stop)
    signal.signal(signal.SIGINT, poller.stop)
    log.info(
        "polling %s, results to %s, backend %s at %s",
        source_url,
        result_url,
        type(summarizer.backend).__name__,
        summarizer.base_url,
    )
    poller.run()
    log.info("stopped")
