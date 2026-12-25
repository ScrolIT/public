"""Stores summarized articles by posting each one to the backend's internal API
and archiving the stored result to S3 for Athena analysis.

The SQS event source mapping on the news-summarized queue hands over a batch
of messages. Each message is posted on its own, unchanged, and the backend
writes news_card and news_source_link from it. After a 2xx response, when
ARCHIVE_BUCKET is set, the handler writes one NDJSON row (including the
returned news_card_id and the original message) to S3. A message whose post or
archive write fails is reported back (ReportBatchItemFailures), so only that
message becomes visible again and is retried; after maxReceiveCount failures
SQS moves it to the DLQ.

The API answers 201 for a new article and 200 for an article_id it already
has, returning {"id": <news_card_id>} in both cases, so a message delivered
twice or retried after an S3 failure is idempotent. See GitHub issues #21 and #63.

Each invocation publishes CloudWatch metrics through Embedded Metric Format
logs (Powertools Metrics). See GitHub issue #27 and the README for what each
one counts.
"""

import http.client
import json
import logging
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from aws_lambda_powertools.metrics import Metrics, MetricUnit, single_metric
from aws_lambda_powertools.utilities.batch import BatchProcessor, EventType, process_partial_response

log = logging.getLogger("storer")
log.setLevel(logging.INFO)

# When every message fails (the instance is down, say), report them all as
# failed instead of raising, so a whole-batch failure is handled the same way
# as a partial one.
processor = BatchProcessor(event_type=EventType.SQS, raise_on_entire_batch_failure=False)


# Metric names, all in one place. EMF does not check names, so a metric
# renamed here but not in infra/dev (news_store.tf, pipeline_dashboard.tf)
# leaves the alarm and the graphs empty without any error.
NAMESPACE = "ScrolIT/NewsStore"
STORED = "Stored"
STORE_FAILED = "StoreFailed"
API_LATENCY = "ApiLatency"
END_TO_END_LATENCY = "EndToEndLatency"
SUMMARY_TO_STORE_LATENCY = "SummaryToStoreLatency"
DLQ_BOUND = "DlqBound"

# StoreFailed is also published per failure with this dimension.
REASON = "Reason"
REASON_4XX = "4xx"
REASON_5XX = "5xx"
REASON_NETWORK = "network"
# Anything else: a status outside 4xx and 5xx, or an error before the request
# was sent, such as failing to read the token from SSM. It keeps the total
# StoreFailed complete.
REASON_OTHER = "other"

# FunctionName is the only dimension besides Reason, as in the crawler's
# metrics, so article IDs never create series; they go in as properties.
DIMENSIONS = {"FunctionName": os.environ.get("AWS_LAMBDA_FUNCTION_NAME", "local")}

metrics = Metrics(namespace=NAMESPACE)
metrics.set_default_dimensions(**DIMENSIONS)

# Counts for the invocation in progress, published once by handler().
_counts: dict[str, int] = {}

_token: str | None = None
_s3 = None


class StoreFailed(Exception):
    pass


def token() -> str:
    """Reads the shared API token from SSM once per execution environment."""
    global _token
    if _token is None:
        import boto3  # in the Lambda runtime; tests set the token directly

        _token = boto3.client("ssm").get_parameter(
            Name=os.environ["TOKEN_PARAMETER"], WithDecryption=True
        )["Parameter"]["Value"]
    return _token


def s3_client():
    """Creates the S3 client once per execution environment."""
    global _s3
    if _s3 is None:
        import boto3  # in the Lambda runtime; tests replace _s3 directly

        _s3 = boto3.client("s3")
    return _s3


def post(body: str) -> tuple[int, str]:
    """Posts one message and returns (HTTP status, response body). Network errors raise."""
    request = urllib.request.Request(
        os.environ["API_URL"],
        data=body.encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", os.environ["TOKEN_HEADER"]: token()},
    )
    timeout = float(os.environ.get("REQUEST_TIMEOUT_SECONDS", "8"))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""


def parse_news_card_id(response_body: str) -> int:
    """Extracts the integer news_card id from the backend IdResponse JSON."""
    data = json.loads(response_body)
    if not isinstance(data, dict):
        raise ValueError("API response is not a JSON object")
    card_id = data.get("id")
    if isinstance(card_id, bool) or not isinstance(card_id, int):
        raise ValueError(f"missing integer id in API response: {response_body[:200]!r}")
    return card_id


def archive_dt(message: dict, stored_at: str) -> str:
    """Returns the UTC YYYY-MM-DD partition date from summarized_at (fallback: stored_at)."""
    value = (message.get("summarization") or {}).get("summarized_at")
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return stored_at[:10]


def archive_key(message: dict, stored_at: str) -> str:
    prefix = os.environ.get("ARCHIVE_PREFIX", "summarized/v3").strip("/")
    aid = article_id(message)
    if not aid or aid == "?" or "/" in aid:
        raise ValueError(f"invalid article_id for archive key: {aid!r}")
    return f"{prefix}/dt={archive_dt(message, stored_at)}/{aid}.json"


def _build_archive_lines(message: dict) -> list[dict]:
    summary = message.get("summary") or {}
    verification = message.get("verification") or {}
    selected_attempt = verification.get("selected_attempt")
    ver_lines = verification.get("lines") or []
    analysis = message.get("analysis") or {}
    attempts = analysis.get("attempts")

    rows: list[dict] = []
    if isinstance(attempts, list) and attempts:
        for att in attempts:
            if not isinstance(att, dict):
                continue
            kps = att.get("key_points")
            if not isinstance(kps, list) or not kps:
                continue
            att_no = att.get("attempt")
            is_selected = att_no == selected_attempt
            att_scores = att.get("scores") if isinstance(att.get("scores"), list) else []
            for idx, kp in enumerate(kps):
                if not isinstance(kp, dict):
                    continue
                v_line = (
                    ver_lines[idx]
                    if is_selected and idx < len(ver_lines) and isinstance(ver_lines[idx], dict)
                    else None
                )
                score = (
                    v_line.get("score")
                    if v_line is not None
                    else (att_scores[idx] if idx < len(att_scores) else None)
                )
                rows.append({
                    "attempt": att_no,
                    "selected": is_selected,
                    "line": idx + 1,
                    "text": kp.get("text"),
                    "evidence": kp.get("evidence"),
                    "score": score,
                    "passed": v_line.get("passed") if v_line is not None else None,
                    "quote_match": v_line.get("quote_match") if v_line is not None else None,
                })
        return rows

    for idx, kp in enumerate(summary.get("key_points") or []):
        if not isinstance(kp, dict):
            continue
        v_line = ver_lines[idx] if idx < len(ver_lines) and isinstance(ver_lines[idx], dict) else None
        rows.append({
            "attempt": selected_attempt,
            "selected": True,
            "line": idx + 1,
            "text": kp.get("text"),
            "evidence": kp.get("evidence"),
            "score": v_line.get("score") if v_line is not None else None,
            "passed": v_line.get("passed") if v_line is not None else None,
            "quote_match": v_line.get("quote_match") if v_line is not None else None,
        })
    return rows


def build_archive_record(raw_body: str, message: dict, news_card_id: int, stored_at: str) -> dict:
    """Projects one stored summary message into the flat Athena table row."""
    article = message.get("article") or {}
    source = article.get("source") or {}
    content = article.get("content") or {}
    summary = message.get("summary") or {}
    summarization = message.get("summarization") or {}
    verification = message.get("verification") or {}

    return {
        "news_card_id": news_card_id,
        "article_id": article.get("article_id"),
        "summarized_at": summarization.get("summarized_at"),
        "stored_at": stored_at,
        "published_at": article.get("published_at"),
        "category": summary.get("category"),
        "site_name": source.get("site_name"),
        "url": article.get("url"),
        "char_count": content.get("char_count"),
        "schema_version": message.get("schema_version"),
        "model": summarization.get("model"),
        "prompt_version": summarization.get("prompt_version"),
        "prompt_tokens": summarization.get("prompt_tokens"),
        "completion_tokens": summarization.get("completion_tokens"),
        "verifier_model": verification.get("verifier_model"),
        "verifier_version": verification.get("verifier_version"),
        "status": verification.get("status"),
        "attempts": verification.get("attempts"),
        "selected_attempt": verification.get("selected_attempt"),
        "match_mode": verification.get("match_mode"),
        "lines": _build_archive_lines(message),
        "message": raw_body,
    }


def _is_precondition_failed(exc: Exception) -> bool:
    """True when boto3/S3 rejected a conditional PutObject because the key already exists."""
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return False
    error = response.get("Error") or {}
    metadata = response.get("ResponseMetadata") or {}
    return error.get("Code") == "PreconditionFailed" or metadata.get("HTTPStatusCode") == 412


def archive_record(
    bucket: str,
    raw_body: str,
    message: dict,
    news_card_id: int,
    stored_at: str,
    *,
    only_if_absent: bool = False,
) -> tuple[str, bool]:
    key = archive_key(message, stored_at)
    record = build_archive_record(raw_body, message, news_card_id, stored_at)
    payload = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
    kwargs = {
        "Bucket": bucket,
        "Key": key,
        "Body": payload,
        "ContentType": "application/x-ndjson",
    }
    if only_if_absent:
        kwargs["IfNoneMatch"] = "*"
    try:
        s3_client().put_object(**kwargs)
    except Exception as e:
        if only_if_absent and _is_precondition_failed(e):
            return key, False
        raise
    return key, True


def parse(body: str) -> dict:
    try:
        message = json.loads(body)
    except ValueError:
        return {}
    return message if isinstance(message, dict) else {}


def article_id(message: dict) -> str:
    try:
        return message["article"]["article_id"]
    except (KeyError, TypeError):
        return "?"


def seconds_since(message: dict, *path: str) -> float | None:
    """Seconds from the UTC timestamp at path in the message until now."""
    value = message
    try:
        for key in path:
            value = value[key]
        then = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (KeyError, TypeError, AttributeError, ValueError):
        return None
    if then.tzinfo is None:
        return None
    return (datetime.now(timezone.utc) - then).total_seconds()


def reason_for(status: int) -> str:
    if 400 <= status < 500:
        return REASON_4XX
    if 500 <= status < 600:
        return REASON_5XX
    return REASON_OTHER


def fail(record, message: dict, reason: str, cause: str, status: int | None = None) -> StoreFailed:
    """Logs and counts one failed message, and returns the exception to raise.

    BatchProcessor logs the exception only at DEBUG, so without this warning
    a failure would leave no trace in the logs.
    """
    receive_count = int(record.attributes.approximate_receive_count)
    max_receive_count = int(os.environ.get("MAX_RECEIVE_COUNT", "3"))
    dlq_bound = receive_count >= max_receive_count

    log.warning(
        "store failed for %s: %s (received %d of %d times%s)",
        article_id(message), cause, receive_count, max_receive_count,
        ", moving to the DLQ" if dlq_bound else "",
    )

    _counts[STORE_FAILED] += 1
    if dlq_bound:
        _counts[DLQ_BOUND] += 1

    # One metric event per failure, so the failed article can be found with
    # Logs Insights by its properties.
    with single_metric(
        name=STORE_FAILED, unit=MetricUnit.Count, value=1,
        namespace=NAMESPACE, default_dimensions={**DIMENSIONS, REASON: reason},
    ) as metric:
        metric.add_metadata(key="article_id", value=article_id(message))
        metric.add_metadata(key="status", value=status)
        metric.add_metadata(key="receive_count", value=receive_count)
        metric.add_metadata(key="message_id", value=record.message_id)

    return StoreFailed(f"{cause} for {article_id(message)}")


def record_handler(record) -> None:
    global _token
    message = parse(record.body)
    try:
        token()  # read before timing, so ApiLatency leaves out the SSM call
        started = time.perf_counter()
        status, response_body = post(record.body)
    except (OSError, http.client.HTTPException) as e:
        # URLError, timeouts and dropped connections are all OSError or
        # HTTPException; the request never got an HTTP answer.
        raise fail(record, message, REASON_NETWORK, f"network error {e!r}") from e
    except Exception as e:
        raise fail(record, message, REASON_OTHER, f"error {e!r}") from e

    metrics.add_metric(name=API_LATENCY, unit=MetricUnit.Milliseconds,
                       value=(time.perf_counter() - started) * 1000)

    if 200 <= status < 300:
        bucket = os.environ.get("ARCHIVE_BUCKET", "").strip()
        if bucket:
            try:
                news_card_id = parse_news_card_id(response_body)
                stored_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                key, written = archive_record(
                    bucket,
                    record.body,
                    message,
                    news_card_id,
                    stored_at,
                    only_if_absent=(status != 201),
                )
                if not written:
                    log.info("archive already exists for %s at %s, keeping original", article_id(message), key)
            except Exception as e:
                raise fail(record, message, REASON_OTHER, f"archive error {e!r}", status) from e
        log.info("stored %s (HTTP %d)", article_id(message), status)
        # 200 means the article was stored before, so only 201 counts.
        if status == 201:
            _counts[STORED] += 1
            for name, path in ((END_TO_END_LATENCY, ("article", "crawled_at")),
                               (SUMMARY_TO_STORE_LATENCY, ("summarization", "summarized_at"))):
                seconds = seconds_since(message, *path)
                if seconds is not None:
                    metrics.add_metric(name=name, unit=MetricUnit.Seconds, value=seconds)
        return

    if status == 401:
        # The token may have been rotated in SSM; read it again next time.
        _token = None
    raise fail(record, message, reason_for(status), f"HTTP {status}", status)


@metrics.log_metrics
def handler(event, context):
    _counts.clear()
    _counts.update({STORED: 0, STORE_FAILED: 0, DLQ_BOUND: 0})
    try:
        return process_partial_response(
            event=event, record_handler=record_handler, processor=processor, context=context
        )
    finally:
        # Zeros are published too, so "no failures" can be told apart from
        # "did not run". StoreFailed here carries no Reason: it is the total.
        for name, count in _counts.items():
            metrics.add_metric(name=name, unit=MetricUnit.Count, value=count)
