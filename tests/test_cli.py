"""Check that the installed package exposes both command-line entry points."""

import subprocess
import sys
from importlib.metadata import version

import pytest


@pytest.mark.parametrize(
    "command",
    [["tuya-rtsp-bridge"], [sys.executable, "-m", "tuya_rtsp_bridge"]],
)
def test_installed_entry_points(command):
    result = subprocess.run(
        [*command, "--version"], capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0, result.stderr
    assert version("tuya-rtsp-bridge") in result.stdout

    result = subprocess.run(
        [*command, "--help"], capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0, result.stderr
    assert "Bridge Tuya camera streams to RTSP" in result.stdout
