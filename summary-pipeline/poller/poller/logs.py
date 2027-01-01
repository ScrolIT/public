"""One JSON object per line, to stderr and to size-rotated files.

Fluent Bit (../fluent-bit/) ships the files, and metric
filters count the lines, so an event must never span two lines: a traceback
goes into one string field. The summarizer Lambda writes the same lines
through its runtime's log handler (configure_lambda_logging).
"""

import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_FILES = 5

MAX_TEXT_CHARS = 2000
MAX_TRACEBACK_CHARS = 8000

REDACTED = "[REDACTED]"
SECRET_ENV_NAMES = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
_SECRET_KEYS = re.compile(r"(?i)^(?:proxy-)?authorization$|api[_-]?key|secret|password|^token$|(?:access|session|bearer)[_-]?token")
_SECRET_PATTERNS = (
    # A header or setting with its value: Authorization: Bearer x, "api_key": "x".
    (
        re.compile(
            r"""(?ix)
            ((?:authorization|x-api-key|api[_-]?key|aws_secret_access_key|aws_session_token)\\*["']?\s*[:=]\s*(?:[bf](?=["']))?\\*["']?)
            (?:(?:bearer|basic)\s+)?[^\s"',}\\]+
            """
        ),
        rf"\1{REDACTED}",
    ),
    (re.compile(r"(?i)\b(bearer\s+)[a-z0-9._~+/=-]{8,}"), rf"\1{REDACTED}"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{6,}"), REDACTED),
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), REDACTED),
)


def redact(text, secrets=()):
    for secret in secrets:
        text = text.replace(secret, REDACTED)
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def log_event(logger, level, event, message, *, exc_info=None, **fields):
    """Log message with a searchable event name and extra JSON fields."""
    logger.log(level, "%s", message, exc_info=exc_info, extra={"event": event, "fields": fields})


class JsonFormatter(logging.Formatter):
    """Formats every record, including those of plain log.info() calls (event "log")."""

    def __init__(self, environment="dev", service="poller", secrets=(), terminator=""):
        super().__init__()
        self.environment = environment
        self.service = service
        self.terminator = terminator
        self.secrets = ()
        for secret in secrets:
            self.add_secret(secret)

    def add_secret(self, secret):
        """Mask a value from now on, such as a key read after logging was set up."""
        # Too short a value would blank out ordinary words.
        if secret and len(secret) >= 6 and secret not in self.secrets:
            self.secrets += (secret,)

    def _clean(self, value):
        if isinstance(value, str):
            # Redact before cutting, so a cut cannot leave part of a secret.
            return redact(value, self.secrets)[:MAX_TEXT_CHARS]
        if isinstance(value, dict):
            return {str(k): REDACTED if _SECRET_KEYS.search(str(k)) else self._clean(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [self._clean(v) for v in value]
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self._clean(str(value))

    def format(self, record):
        entry = {
            # First in the line: Fluent Bit's parser expects it there.
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "environment": self.environment,
            "service": self.service,
            "event": getattr(record, "event", "log"),
            "message": self._clean(record.getMessage()),
        }
        # Set by the Lambda runtime; finds the invocation's REPORT line.
        request_id = getattr(record, "aws_request_id", None)
        if request_id:
            entry["request_id"] = request_id
        entry.update(self._clean(getattr(record, "fields", {})))
        if record.exc_info:
            # The end of a traceback names the error.
            entry["traceback"] = redact(self.formatException(record.exc_info), self.secrets)[-MAX_TRACEBACK_CHARS:]
        line = json.dumps(entry, ensure_ascii=False)
        # A lone surrogate from an article cannot be written as UTF-8. Escaped
        # as \udXXX inside the string, the line is still valid JSON.
        return line.encode("utf-8", "backslashreplace").decode("utf-8") + self.terminator


class RotatingLogFiles(logging.Handler):
    """Appends to <prefix>-<UTC time>.log and starts a new file at max_bytes.

    Files are never renamed. Fluent Bit keeps its read position per inode
    and path (db.compare_filename), so a renamed file may look new and be
    sent again. llm/log-writer.sh follows the same scheme.
    """

    def __init__(self, directory, prefix, max_bytes=DEFAULT_MAX_BYTES, max_files=DEFAULT_MAX_FILES):
        super().__init__()
        self.directory = Path(directory)
        self.prefix = prefix
        self.max_bytes = max_bytes
        self.max_files = max_files
        self._file = None
        self._size = 0

    def _files(self):
        return sorted(self.directory.glob(f"{self.prefix}-*.log"))

    def _open(self, path):
        # Unbuffered: a line is in the file as soon as it is logged.
        self._file = open(path, "ab", buffering=0)
        self._size = self._file.tell()

    def _prepare(self, length):
        if self._file is None:
            self.directory.mkdir(parents=True, exist_ok=True)
            # Go on with the newest file after a restart, so restarts alone
            # do not push older files out.
            files = self._files()
            if files:
                self._open(files[-1])
        if self._file is not None and self._size > 0 and self._size + length > self.max_bytes:
            self._file.close()
            self._file = None
        if self._file is None:
            now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
            self._open(self.directory / f"{self.prefix}-{now}.log")
            for old in self._files()[: -self.max_files]:
                old.unlink(missing_ok=True)

    def emit(self, record):
        # Reports to stderr and goes on: a full disk must not stop summarizing.
        try:
            data = (self.format(record) + "\n").encode("utf-8")
            self._prepare(len(data))
            self._size += self._file.write(data)
        except Exception:
            self.handleError(record)

    def close(self):
        if self._file is not None:
            self._file.close()
            self._file = None
        super().close()


def _formatter_from_env(**kwargs):
    return JsonFormatter(
        environment=os.environ.get("APP_ENV") or "dev",
        secrets=[os.environ.get(name, "").strip() for name in SECRET_ENV_NAMES],
        **kwargs,
    )


def configure_lambda_logging(service):
    """Make the Lambda runtime's own root handler write JSON lines.

    Returns the formatter, so the caller can add a key it reads later. The
    handler is kept because it knows how to hand lines to the platform, but it
    adds no newline: without the terminator, lines would run together into one
    log event that no metric filter can parse.
    """
    formatter = _formatter_from_env(service=service, terminator="\n")
    for handler in logging.getLogger().handlers:
        handler.setFormatter(formatter)
    return formatter


def configure_logging():
    """Send all logs as JSON to stderr, and to POLLER_LOG_DIR when it is set."""
    formatter = _formatter_from_env()
    handlers = [logging.StreamHandler(sys.stderr)]
    log_dir = os.environ.get("POLLER_LOG_DIR")
    if log_dir:
        handlers.append(
            RotatingLogFiles(
                log_dir,
                "poller",
                max_bytes=int(os.environ.get("POLLER_LOG_MAX_BYTES") or DEFAULT_MAX_BYTES),
                max_files=int(os.environ.get("POLLER_LOG_MAX_FILES") or DEFAULT_MAX_FILES),
            )
        )
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=handlers)
    # httpx (and httpx2, under the anthropic SDK) logs every request at INFO.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
