"""JsonFormatter, secret masking and the rotated files Fluent Bit reads."""

import json
import logging

import pytest

from poller.logs import JsonFormatter, RotatingLogFiles, configure_logging, redact


def record(message="hello", exc_info=None, **extra):
    r = logging.LogRecord("poller", logging.INFO, __file__, 1, message, None, exc_info)
    r.__dict__.update(extra)
    return r


def test_line_is_utf8_json_with_the_timestamp_first():
    line = JsonFormatter().format(record("첫 줄\n둘째 줄"))
    assert "첫 줄" in line and "\n" not in line
    entry = json.loads(line)
    assert list(entry)[:2] == ["timestamp", "level"]
    assert entry["event"] == "log"
    assert entry["message"] == "첫 줄\n둘째 줄"


def test_lone_surrogate_stays_valid_json():
    line = JsonFormatter().format(record("bad \ud800 char"))
    line.encode("utf-8")
    assert json.loads(line)["message"] == "bad \ud800 char"


def test_traceback_is_one_masked_field():
    try:
        raise RuntimeError("Authorization: Bearer abcdefghijkl")
    except RuntimeError as e:
        line = JsonFormatter().format(record(exc_info=(type(e), e, e.__traceback__)))
    assert "\n" not in line and "abcdefghijkl" not in line
    assert "RuntimeError" in json.loads(line)["traceback"]


@pytest.mark.parametrize(
    "text",
    [
        "Authorization: Bearer topsecretvalue",
        "{'authorization': 'Bearer topsecretvalue'}",
        '"api_key": "topsecretvalue"',
        '{\\"api_key\\": \\"topsecretvalue\\"}',
        "OPENROUTER_API_KEY=topsecretvalue",
        "x-api-key: topsecretvalue",
        "bearer topsecretvalue",
        "key sk-or-v1-topsecretvalue",
    ],
)
def test_credentials_are_masked(text):
    masked = redact(text)
    assert "topsecretvalue" not in masked and "[REDACTED]" in masked


def test_known_secret_is_masked_before_the_text_is_cut():
    text = "x" * 1995 + "plainsecret"
    message = json.loads(JsonFormatter(secrets=["plainsecret"]).format(record(text)))["message"]
    assert "plain" not in message


def test_ordinary_text_and_token_counts_are_kept():
    assert redact("Jev HTTP 401: API key expired") == "Jev HTTP 401: API key expired"
    entry = json.loads(
        JsonFormatter().format(record(fields={"prompt_tokens": 1740, "headers": {"Authorization": "x", "Host": "h"}}))
    )
    assert entry["prompt_tokens"] == 1740
    assert entry["headers"] == {"Authorization": "[REDACTED]", "Host": "h"}


def files_handler(path, **kwargs):
    handler = RotatingLogFiles(path, "poller", **kwargs)
    handler.setFormatter(logging.Formatter("%(message)s"))
    return handler


def test_rotation_never_renames_and_keeps_every_line(tmp_path):
    handler = files_handler(tmp_path, max_bytes=20, max_files=100)
    seen = {}
    for i in range(12):
        handler.emit(record(f"line {i:02}"))
        for f in tmp_path.iterdir():
            text = f.read_text()
            # A path only ever grows, so Fluent Bit's saved offset stays right.
            assert text.startswith(seen.get(f.name, ""))
            seen[f.name] = text
    files = sorted(tmp_path.iterdir())
    assert len(files) == 6
    assert "".join(f.read_text() for f in files) == "".join(f"line {i:02}\n" for i in range(12))


def test_only_the_newest_files_are_kept(tmp_path):
    handler = files_handler(tmp_path, max_bytes=10, max_files=3)
    for i in range(8):
        handler.emit(record(f"line {i:02}"))
    assert [f.read_text() for f in sorted(tmp_path.iterdir())] == ["line 05\n", "line 06\n", "line 07\n"]


def test_restart_appends_to_the_newest_file(tmp_path):
    for i in range(2):
        handler = files_handler(tmp_path)
        handler.emit(record(f"run {i}"))
        handler.close()
    [only] = tmp_path.iterdir()
    assert only.read_text() == "run 0\nrun 1\n"


def test_unwritable_directory_does_not_stop_the_poller(tmp_path, capsys):
    (tmp_path / "file").write_text("")
    files_handler(tmp_path / "file").emit(record())
    assert "Logging error" in capsys.readouterr().err


def test_configure_logging_writes_json_files_when_a_directory_is_set(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("POLLER_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("OPENROUTER_API_KEY", "plainsecret")
    monkeypatch.setenv("APP_ENV", "prod")
    root = logging.getLogger()
    before, level = root.handlers[:], root.level
    root.handlers.clear()
    try:
        configure_logging()
        logging.getLogger("poller").warning("key plainsecret")
        for handler in root.handlers:
            handler.close()
    finally:
        root.handlers[:] = before
        root.setLevel(level)
    [path] = tmp_path.iterdir()
    assert path.read_text() == capsys.readouterr().err
    entry = json.loads(path.read_text())
    assert (entry["environment"], entry["message"]) == ("prod", "key [REDACTED]")
