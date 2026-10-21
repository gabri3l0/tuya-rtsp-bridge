"""Verify redaction at the output boundary using dummy credentials only."""

import copy
import json
import logging

import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.logging import (
    REDACTED,
    configure_logging,
    log_event,
    redact,
)
from tuya_rtsp_bridge.runtime import diagnostics


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "passwd",
        "access_token",
        "refreshToken",
        "qrCodeToken",
        "Cookie",
        "Set-Cookie",
        "Authorization",
        "auth",
        "sid",
        "localKey",
        "ice-pwd",
        "SDP",
        "candidate",
        "sessionData",
    ],
)
def test_secret_fields_are_masked(key):
    assert redact({key: "dummy-sensitive-value"}) == {key: REDACTED}


@pytest.mark.parametrize(
    "text",
    [
        '{"token": "dummy-token"}',
        "Cookie: sid=dummy-session",
        "Bearer dummy-token",
        "request failed: password=dummy-password",
        "https://user:dummy-password@host/path",
        "https://host/path?token=dummy-token",
        "v=0\r\na=ice-pwd:dummy-ice-password",
        "a=candidate:dummy-private-address",
    ],
)
def test_sensitive_text_is_omitted(text):
    assert redact(text) == REDACTED


def test_nested_data_is_redacted_without_mutation():
    fields = {"attempt": 2, "items": [{"cookie": "dummy-cookie", "online": True}]}
    before = copy.deepcopy(fields)
    assert redact(fields) == {
        "attempt": 2,
        "items": [{"cookie": REDACTED, "online": True}],
    }
    assert fields == before


def test_emitted_json_contains_no_dummy_secrets(capsys):
    configure_logging()
    log_event(
        logging.INFO,
        "session_checked",
        password="dummy-password",
        details={"cookie": "dummy-cookie"},
        error=RuntimeError("dummy-exception-secret"),
        attempt=1,
    )
    output = capsys.readouterr()
    assert output.out == ""
    assert "dummy-" not in output.err
    record = json.loads(output.err)
    assert record["level"] == "INFO"
    assert record["event"] == "session_checked"
    assert record["fields"]["attempt"] == 1
    assert record["fields"]["error"] == "[RuntimeError]"


def test_level_filter_and_reconfiguration(capsys):
    configure_logging("ERROR")
    log_event(logging.INFO, "suppressed_event")
    assert capsys.readouterr().err == ""
    configure_logging()
    configure_logging()
    log_event(logging.INFO, "single_event")
    assert len(capsys.readouterr().err.splitlines()) == 1


def test_cli_keeps_result_on_stdout_and_logs_on_stderr(monkeypatch):
    monkeypatch.setattr(
        diagnostics,
        "check_media",
        lambda: {"ok": True, "messages": ["Media dependencies available."]},
    )
    result = CliRunner().invoke(main, ["--log-level", "DEBUG", "doctor"])
    assert result.exit_code == 0
    assert result.stdout == "Media dependencies available.\n"
    events = [json.loads(line) for line in result.stderr.splitlines()]
    assert [entry["event"] for entry in events] == [
        "media_check_started",
        "media_check_completed",
    ]
    assert events[-1]["fields"] == {"available": True}
