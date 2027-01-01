"""AWS Lambda entrypoint for SQS-triggered article summarization.

Consumes batches from an SQS event source mapping (configured with
ReportBatchItemFailures and batch_size=1), summarizes each article via
``build_summarizer_from_env`` (defaulting to OpenRouter in Lambda), optionally
adds per-domain impacts and glossary terms, and sends the v3 result message to
``SUMMARIZED_QUEUE_URL``.

A failed record is only reported back to SQS, so Lambda's ``Errors`` metric
stays at zero. The metric filters in infra/dev/runtime_errors.tf count the
``summarizer_failure`` log lines instead.
"""

import json
import logging
import os
import time

import boto3

from .errors import failure_stage
from .logs import configure_lambda_logging, log_event
from .main import (
    build_summarizer_from_env,
    impact_writer_from_env,
    log_failure,
    summarize_article,
    term_writer_from_env,
)
from .message import parse_crawled

log = logging.getLogger("poller")
log.setLevel(logging.INFO)
logging.Formatter.converter = time.gmtime
logging.getLogger("httpx").setLevel(logging.WARNING)

# The runtime has installed its root handler by the time it imports this
# module. Outside Lambda (tests) the handlers are someone else's.
_formatter = configure_lambda_logging("summarizer") if "AWS_LAMBDA_FUNCTION_NAME" in os.environ else None

_api_key: str | None = None
_summarizer = None
_impact_writer = None
_term_writer = None
_writers_initialized = False
_sqs = None

# Reserve 30s before the Lambda timeout so SQS send and response serialization
# finish cleanly instead of hitting a hard Lambda timeout.
LAMBDA_DEADLINE_BUFFER_SECONDS = 30.0
MIN_WRITER_BUDGET_SECONDS = 1.0


def _resolve_openrouter_api_key() -> str | None:
    """Read the OpenRouter key from SSM once per Lambda execution environment."""
    global _api_key
    if _api_key is not None:
        return _api_key

    param_name = os.environ.get("OPENROUTER_API_KEY_PARAMETER")
    if param_name:
        value = boto3.client("ssm").get_parameter(Name=param_name, WithDecryption=True)["Parameter"]["Value"]
        if not value or not value.strip() or value.strip() == "unset":
            raise RuntimeError(f"SSM parameter {param_name} is unset")
        _api_key = value.strip()
        if _formatter is not None:
            _formatter.add_secret(_api_key)
        return _api_key

    env_key = os.environ.get("OPENROUTER_API_KEY")
    if env_key and env_key.strip():
        _api_key = env_key.strip()
    return _api_key


def _get_summarizer():
    global _summarizer
    if _summarizer is None:
        _summarizer = build_summarizer_from_env(openrouter_api_key=_resolve_openrouter_api_key())
    return _summarizer


def _get_writers(summarizer):
    global _impact_writer, _term_writer, _writers_initialized
    if not _writers_initialized:
        _impact_writer = impact_writer_from_env(summarizer)
        _term_writer = term_writer_from_env(summarizer)
        _writers_initialized = True
    return _impact_writer, _term_writer


def _get_sqs():
    global _sqs
    if _sqs is None:
        _sqs = boto3.client("sqs", region_name=os.environ.get("AWS_REGION", "ap-northeast-2"))
    return _sqs


def _remaining_budget(context) -> float | None:
    remaining_fn = getattr(context, "get_remaining_time_in_millis", None)
    if remaining_fn is None:
        return None
    return remaining_fn() / 1000.0 - LAMBDA_DEADLINE_BUFFER_SECONDS


def _effective_deadline(base_deadline: float, context) -> float:
    remaining_s = _remaining_budget(context)
    if remaining_s is None:
        return base_deadline
    return min(base_deadline, max(MIN_WRITER_BUDGET_SECONDS, remaining_s))


class _BudgetedWriter:
    """Recomputes remaining Lambda budget right before an optional writer runs."""

    def __init__(self, writer, context, stage: str):
        self._writer = writer
        self._context = context
        self._stage = stage

    def write(self, article, summary):
        remaining_s = _remaining_budget(self._context)
        if remaining_s is not None and remaining_s < MIN_WRITER_BUDGET_SECONDS:
            log.warning(
                "skipping %s for %s: %.1f s left before %ds Lambda buffer",
                self._stage,
                article["article_id"],
                max(0.0, remaining_s),
                int(LAMBDA_DEADLINE_BUFFER_SECONDS),
            )
            return None

        base_timeout = self._writer.timeout
        if remaining_s is not None:
            self._writer.timeout = min(base_timeout, remaining_s)
        try:
            return self._writer.write(article, summary)
        finally:
            self._writer.timeout = base_timeout


def _record_fields(record):
    """The fields that identify a received message in every log line about it."""
    receive_count = (record.get("attributes") or {}).get("ApproximateReceiveCount")
    return {
        "message_id": record["messageId"],
        # The ARN holds the AWS account ID; the name is enough for the logs.
        "source_queue": record.get("eventSourceARN", "").rsplit(":", 1)[-1] or None,
        "receive_count": int(receive_count) if receive_count is not None else None,
        "article_id": None,
    }


def _process_record(record: dict, fields: dict, summarizer, impact_writer, term_writer, sqs, result_url: str, context) -> dict:
    with failure_stage("parse"):
        article = parse_crawled(record["body"])
    fields["article_id"] = article["article_id"]

    base_deadline = summarizer.deadline_seconds
    summarizer.deadline_seconds = _effective_deadline(base_deadline, context)
    budgeted_impact = _BudgetedWriter(impact_writer, context, "impacts") if impact_writer is not None else None
    budgeted_term = _BudgetedWriter(term_writer, context, "terms") if term_writer is not None else None
    try:
        result = summarize_article(article, summarizer, budgeted_impact, budgeted_term)
    finally:
        summarizer.deadline_seconds = base_deadline

    with failure_stage("send_result"):
        sqs.send_message(QueueUrl=result_url, MessageBody=json.dumps(result, ensure_ascii=False))
    return result


def handler(event, context):
    """Process SQS records and report failed message IDs for partial batch retry.

    Logs exactly one "summarizer_failure" or "article_processed" per record:
    the metric filters count failures by line.
    """
    result_url = os.environ["SUMMARIZED_QUEUE_URL"]
    summarizer = _get_summarizer()
    impact_writer, term_writer = _get_writers(summarizer)
    sqs = _get_sqs()

    batch_item_failures = []
    for record in event.get("Records", []):
        fields = _record_fields(record)
        started = time.monotonic()
        try:
            result = _process_record(record, fields, summarizer, impact_writer, term_writer, sqs, result_url, context)
        except Exception as e:
            # Set by parse_crawled when only the schema was wrong.
            fields["article_id"] = fields["article_id"] or getattr(e, "article_id", None)
            log_failure(
                logging.ERROR, "summarizer_failure", "summarize", e, "lambda summarization failed",
                **fields, duration_seconds=round(time.monotonic() - started, 3),
            )
            batch_item_failures.append({"itemIdentifier": fields["message_id"]})
            continue

        s = result["summarization"]
        duration = time.monotonic() - started
        log_event(
            log, logging.INFO, "article_processed", f"summarized in {duration:.1f} s",
            **fields,
            duration_seconds=round(duration, 3),
            prompt_tokens=s["prompt_tokens"],
            completion_tokens=s["completion_tokens"],
            verification_status=result["verification"]["status"],
            attempts=result["verification"]["attempts"],
        )

    return {"batchItemFailures": batch_item_failures}
