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

# The impacts request's output schema: the result's impacts block with the
# line definition inlined, since the model server gets it without the rest of
# the schema, and every domain required. The rule check may drop lines later.
_impacts_block = SUMMARIZED_SCHEMA["properties"]["impacts"]
IMPACTS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": list(_impacts_block["properties"]),
    "properties": {domain: SUMMARIZED_SCHEMA["$defs"]["impact_line"] for domain in _impacts_block["properties"]},
}
_impacts = Draft202012Validator(IMPACTS_SCHEMA)

# The terms request's output schema: the result's term definition with its
# category reference inlined and every field required, wrapped in an object
# since the model answers with one. The model may find no term; the rule
# check may drop terms later.
_term = SUMMARIZED_SCHEMA["$defs"]["term"]
TERMS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["terms"],
    "properties": {
        "terms": {
            "type": "array",
            "maxItems": SUMMARIZED_SCHEMA["properties"]["terms"]["maxItems"],
            "items": {
                **_term,
                "required": list(_term["properties"]),
                "properties": {**_term["properties"], "category": SUMMARY_SCHEMA["properties"]["category"]},
            },
        }
    },
}
_terms = Draft202012Validator(TERMS_SCHEMA)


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


def validate_impacts(impacts):
    """Return the first schema error message for a model impacts object, or None."""
    return _first_error(_impacts, impacts)


def validate_terms(terms):
    """Return the first schema error message for a model terms object, or None."""
    return _first_error(_terms, terms)


def check_summarized(message):
    """Raise ValueError if a result the poller built does not match the schema."""
    error = _first_error(_summarized, message)
    if error:
        raise ValueError(f"result does not match the schema: {error}")
