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
from .breaker import CircuitBreaker
from .errors import ModelServerUnhealthy, classify_failure, failure_stage
from .impacts import ImpactWriter
from .logs import configure_logging, log_event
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

# How long one sleep lasts while the circuit breaker is open. time.sleep goes
# on after a signal handler returns, so this bounds the reaction to SIGTERM.
PAUSE_POLL_SECONDS = 1


def summarize_article(article, summarizer, impact_writer=None, term_writer=None):
    result = summarizer.summarize(article)
    if impact_writer is not None:
        with failure_stage("impacts"):
            impacts = impact_writer.write(article, result["summary"])
        if impacts:
            result["impacts"] = impacts
        log.info("impacts %s domains=%s", article["article_id"], sorted(impacts or {}))
    if term_writer is not None:
        with failure_stage("terms"):
            terms = term_writer.write(article, result["summary"])
        if terms:
            result["terms"] = terms
        log.info("terms %s names=%s", article["article_id"], [term["name"] for term in terms or []])
    with failure_stage("result_validation"):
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
        # The URL holds the AWS account ID; the name is enough for the logs.
        self.source_queue = source_url.rsplit("/", 1)[-1]
        self.summarizer = summarizer
        self.impact_writer = impact_writer
        self.term_writer = term_writer
        self.stopping = False
        self.breaker = CircuitBreaker()

    def stop(self, signum, frame):
        log.info("received signal %d, stopping after the current message", signum)
        self.stopping = True

    def run(self):
        while not self.stopping:
            # Receive nothing while every article fails, except for one after
            # each pause.
            if self.breaker.is_open:
                self.breaker.heartbeat()
                wait = self.breaker.seconds_until_probe()
                if wait > 0:
                    time.sleep(min(wait, PAUSE_POLL_SECONDS))
                    continue
            # Receive nothing while the model server is down: the messages stay in the
            # queue instead of failing their way into the DLQ.
            try:
                self.summarizer.check_health()
            except ModelServerUnhealthy as e:
                log_failure(
                    logging.WARNING, "health_check_failed", "health_check", e,
                    f"model server is not healthy, retrying in {HEALTH_RETRY_SECONDS} s",
                )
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
            except (BotoCoreError, ClientError) as e:
                log_failure(
                    logging.ERROR, "sqs_error", "receive_message", e,
                    f"receive failed, retrying in {SQS_RETRY_SECONDS} s",
                    source_queue=self.source_queue,
                )
                time.sleep(SQS_RETRY_SECONDS)
                continue
            for sqs_message in response.get("Messages", []):
                try:
                    self.handle(sqs_message)
                except (BotoCoreError, ClientError):
                    # Already logged where it was raised.
                    time.sleep(SQS_RETRY_SECONDS)
                    break

    def handle(self, sqs_message):
        """Process one received message.

        Logs exactly one "poller_failure" or "article_processed" per receive:
        the metric filters count failures by line. The circuit breaker is told
        the same outcome.
        """
        started = time.monotonic()
        receipt = sqs_message["ReceiptHandle"]
        receive_count = int(sqs_message["Attributes"]["ApproximateReceiveCount"])
        context = {
            "message_id": sqs_message["MessageId"],
            "source_queue": self.source_queue,
            "receive_count": receive_count,
            "article_id": None,
        }

        def fail(stage, exc, message, **fields):
            failure = log_failure(
                logging.ERROR, "poller_failure", stage, exc, message,
                **context, duration_seconds=round(time.monotonic() - started, 3), **fields,
            )
            self.breaker.record_failure(failure, context["message_id"])

        try:
            article = parse_crawled(sqs_message["Body"])
        except InvalidMessage as e:
            context["article_id"] = e.article_id
            # Retrying cannot help; let it reach the DLQ without waiting.
            fail("parse", e, "invalid message", retry_in_seconds=0)
            self.retry_later(receipt, 0, context)
            return
        except Exception as e:
            fail("parse", e, "could not parse the message")
            raise

        context["article_id"] = article["article_id"]
        try:
            result = summarize_article(article, self.summarizer, self.impact_writer, self.term_writer)
        except InvalidMessage as e:
            # Too long for the model context: as hopeless as an invalid message.
            fail("summarize", e, "cannot summarize", retry_in_seconds=0)
            self.retry_later(receipt, 0, context)
            return
        except Exception as e:
            delay = RETRY_BASE_SECONDS * 2 ** (receive_count - 1)
            fail("summarize", e, f"summary failed, retrying in {delay} s", retry_in_seconds=delay)
            self.retry_later(receipt, delay, context)
            return

        # Send before deleting: if the delete fails, the article is summarized
        # again and the store drops the duplicate by article_id.
        try:
            self.sqs.send_message(QueueUrl=self.result_url, MessageBody=json.dumps(result, ensure_ascii=False))
        except Exception as e:
            fail(
                "send_result", e, f"could not send the result, retrying in {RETRY_BASE_SECONDS} s",
                retry_in_seconds=RETRY_BASE_SECONDS,
            )
            self.retry_later(receipt, RETRY_BASE_SECONDS, context)
            return
        try:
            self.sqs.delete_message(QueueUrl=self.source_url, ReceiptHandle=receipt)
        except Exception as e:
            fail("delete_message", e, "sent the result but could not delete the message")
            raise

        s = result["summarization"]
        duration = time.monotonic() - started
        log_event(
            log, logging.INFO, "article_processed", f"summarized in {duration:.1f} s",
            **context,
            duration_seconds=round(duration, 3),
            prompt_tokens=s["prompt_tokens"],
            completion_tokens=s["completion_tokens"],
            verification_status=result["verification"]["status"],
            attempts=result["verification"]["attempts"],
        )
        self.breaker.record_success()

    def retry_later(self, receipt, seconds, context):
        try:
            self.sqs.change_message_visibility(QueueUrl=self.source_url, ReceiptHandle=receipt, VisibilityTimeout=seconds)
        except Exception as e:
            # Not a second poller_failure: this receive has already logged one.
            log_failure(
                logging.ERROR, "sqs_error", "change_visibility", e,
                "could not set the retry delay; the message comes back after its visibility timeout",
                **context,
            )
            raise


def log_failure(level, event, stage, exc, message, **fields):
    """Log an exception with its stage and error_code (errors.py) as one JSON line,
    and return them."""
    failure = classify_failure(exc, stage)
    log_event(
        log, level, event, message,
        exc_info=exc,
        stage=failure.stage,
        error_code=failure.error_code,
        http_status=failure.http_status,
        **({"aws_error_code": failure.aws_error_code} if failure.aws_error_code else {}),
        error=f"{type(exc).__name__}: {exc}",
        **fields,
    )
    return failure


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
    default_max_tokens = DEFAULT_MAX_TOKENS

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
    elif backend_name == "claude":
        # Imported here so the other backends run without loading the SDK.
        from .claude_backend import (
            DEFAULT_CLAUDE_CONTEXT_SIZE,
            DEFAULT_CLAUDE_EFFORT,
            DEFAULT_CLAUDE_MAX_TOKENS,
            ClaudeBackend,
        )

        timeout = float(os.environ.get("LLM_TIMEOUT_SECONDS", "600"))
        default_max_tokens = DEFAULT_CLAUDE_MAX_TOKENS
        # LLM_BASE_URL is not read: compose.yml points it at llama-server,
        # which must not receive the Anthropic key.
        backend = ClaudeBackend(
            api_key=os.environ.get("ANTHROPIC_API_KEY"),
            model=os.environ.get("LLM_MODEL"),
            context_size=int(os.environ.get("LLM_CONTEXT_SIZE", DEFAULT_CLAUDE_CONTEXT_SIZE)),
            effort=(os.environ.get("LLM_EFFORT") or DEFAULT_CLAUDE_EFFORT).strip().lower(),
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
        max_tokens=int(os.environ.get("SUMMARY_MAX_TOKENS", default_max_tokens)),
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

    configure_logging()
    try:
        run(args)
    except Exception as e:
        # A Python traceback on stderr would be one log event per line, and
        # would not reach the log file.
        log_failure(logging.CRITICAL, "poller_crashed", "run", e, "the poller stopped")
        raise SystemExit(1) from None


def run(args):
    summarizer = build_summarizer_from_env()

    impact_writer = impact_writer_from_env(summarizer)
    term_writer = term_writer_from_env(summarizer)

    if args.file:
        summarize_file(args.file, summarizer, impact_writer, term_writer)
        return

    import boto3

    sqs = boto3.client("sqs", region_name=os.environ.get("AWS_REGION", "ap-northeast-2"))
    with failure_stage("get_queue_url"):
        source_url = sqs.get_queue_url(QueueName=os.environ.get("NEWS_QUEUE_NAME", "scrolit-dev-news-crawled"))["QueueUrl"]
        result_url = sqs.get_queue_url(QueueName=os.environ.get("SUMMARIZED_QUEUE_NAME", "scrolit-dev-news-summarized"))["QueueUrl"]

    poller = Poller(sqs, source_url, result_url, summarizer, impact_writer, term_writer)
    signal.signal(signal.SIGTERM, poller.stop)
    signal.signal(signal.SIGINT, poller.stop)
    log.info(
        "polling %s, results to %s, backend %s at %s",
        poller.source_queue,
        result_url.rsplit("/", 1)[-1],
        type(summarizer.backend).__name__,
        summarizer.base_url,
    )
    poller.run()
    log.info("stopped")
