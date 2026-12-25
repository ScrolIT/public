import json
from pathlib import Path

import pytest

EXAMPLES = Path(__file__).resolve().parents[2] / "common" / "examples"


@pytest.fixture
def crawled():
    """A valid news-crawled message, as a dict."""
    return json.loads((EXAMPLES / "news-crawled.json").read_text(encoding="utf-8"))


@pytest.fixture
def summarized():
    """A valid news-summarized message, as a dict."""
    return json.loads((EXAMPLES / "news-summarized.json").read_text(encoding="utf-8"))
