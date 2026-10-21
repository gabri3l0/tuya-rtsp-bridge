"""Exercise diagnostic failures without requiring native media libraries."""

import subprocess

import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.runtime import diagnostics


@pytest.mark.parametrize(
    ("process", "message"),
    [
        (subprocess.CompletedProcess([], -11, "", ""), "exited unexpectedly"),
        (subprocess.CompletedProcess([], 0, "not-json", ""), "unreadable result"),
    ],
)
def test_worker_failure_is_reported(monkeypatch, process, message):
    monkeypatch.setattr(diagnostics.subprocess, "run", lambda *a, **k: process)
    report = diagnostics.check_media()
    assert report["ok"] is False
    assert message in report["messages"][0]


def test_stalled_scan_is_bounded(monkeypatch):
    def stalled(*args, **kwargs):
        assert kwargs["timeout"] == 30
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(diagnostics.subprocess, "run", stalled)
    report = diagnostics.check_media()
    assert report["ok"] is False
    assert "timed out" in report["messages"][0]


@pytest.mark.parametrize("healthy", [True, False])
def test_doctor_exit_status(monkeypatch, healthy):
    monkeypatch.setattr(
        diagnostics,
        "check_media",
        lambda: {"ok": healthy, "messages": ["native dependency result"]},
    )
    result = CliRunner().invoke(main, ["doctor"])
    assert result.exit_code == (0 if healthy else 1)
    assert "native dependency result" in result.output
    if not healthy:
        assert "uv sync --locked --extra media" in result.output
        assert "Homebrew library paths are detected automatically" in result.output
