"""Parse and validate queue messages against the schemas in common/."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "common"


def _load(name):
    return json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))


CRAWLED_SCHEMA = _load("news-crawled-message.schema.json")
SUMMARIZED_SCHEMA = _load("news-summarized-message.schema.json")

# The summarized schema refers to the crawled one by its $id.
_registry = Registry().with_resources(
    (schema["$id"], Resource.from_contents(schema))
    for schema in (CRAWLED_SCHEMA, SUMMARIZED_SCHEMA)
)
_crawled = Draft202012Validator(CRAWLED_SCHEMA, registry=_registry)
_summarized = Draft202012Validator(SUMMARIZED_SCHEMA, registry=_registry)

# The part of the result the model writes, given to the model server as the
# output schema.
SUMMARY_SCHEMA = SUMMARIZED_SCHEMA["properties"]["summary"]
_summary = Draft202012Validator(SUMMARY_SCHEMA)


class InvalidMessage(Exception):
    """The message cannot be processed however many times it is retried."""


def _first_error(validator, instance):
    error = next(validator.iter_errors(instance), None)
    if error is None:
        return None
    path = "/".join(str(p) for p in error.absolute_path) or "(root)"
    return f"{path}: {error.message[:200]}"


def parse_crawled(body):
    try:
        message = json.loads(body)
    except json.JSONDecodeError as e:
        raise InvalidMessage(f"not JSON: {e}") from e
    if not isinstance(message, dict):
        raise InvalidMessage("not a JSON object")
    if message.get("schema_version") != 1:
        raise InvalidMessage(f"unknown schema_version {message.get('schema_version')!r}")
    error = _first_error(_crawled, message)
    if error:
        raise InvalidMessage(error)
    return message


def validate_summary(summary):
    """Return the first schema error message for a model summary object, or None."""
    return _first_error(_summary, summary)


def check_summarized(message):
    """Raise ValueError if a result the poller built does not match the schema."""
    error = _first_error(_summarized, message)
    if error:
        raise ValueError(f"result does not match the schema: {error}")
