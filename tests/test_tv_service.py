"""Unit tests for the Linux TV watcher systemd user service."""

import stat
import subprocess
import sys

import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cli import tv as tv_cli
from tuya_rtsp_bridge.runtime import linux_service, tv_service


def result(returncode=0, stdout=""):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")


@pytest.fixture
def linux_env(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(linux_service, "username", lambda: "pi")
    return tmp_path


@pytest.fixture
def bridge_unit(linux_env, tmp_path):
    paths = linux_service.locations(tmp_path / "data")
    paths["unit"].parent.mkdir(parents=True)
    paths["unit"].write_text("unit", encoding="utf-8")
    return paths


@pytest.fixture
def tv_unit(bridge_unit, tmp_path):
    paths = tv_service.locations(tmp_path / "data")
    paths["unit"].write_text("unit", encoding="utf-8")
    return paths


def test_locations_use_separate_watcher_unit_and_logs(linux_env, tmp_path):
    bridge = linux_service.locations(tmp_path / "data")
    tv = tv_service.locations(tmp_path / "data")
    assert tv["label"].startswith("tuya-rtsp-bridge-tv-")
    assert tv["label"] != bridge["label"]
    assert tv["unit"] == bridge["unit"].parent / tv["label"]
    assert tv["logs"] == bridge["logs"]
    assert tv["stdout"] == bridge["logs"] / "tv-stdout.log"
    assert tv["stderr"] == bridge["logs"] / "tv-stderr.log"


def test_configuration_runs_tv_watch_with_options(linux_env, tmp_path, monkeypatch):
    monkeypatch.setattr(linux_service.tempfile, "gettempdir", lambda: "/tmp/test")
    paths = tv_service.locations(tmp_path / "data")
    project = tmp_path / "project with space"
    unit = tv_service.configuration(
        paths, project, "/usr/bin/uv", ["--device", "/dev/cec0", "--fullscreen"]
    )
    assert f"\nWorkingDirectory={project}\n" in unit
    assert (
        'ExecStart="/usr/bin/uv" "run" "--locked" "--no-sync" "--extra" "media" '
        f'"--project" "{project}" "tuya-rtsp-bridge" "--data-dir" '
        f'"{paths["directory"]}" "tv" "watch" "--device" "/dev/cec0" '
        '"--fullscreen"'
    ) in unit
    assert "Restart=on-failure" in unit
    assert "TimeoutStopSec=45" in unit
    assert f"StandardOutput=append:{paths['stdout']}" in unit
    assert f"StandardError=append:{paths['stderr']}" in unit


def test_install_writes_private_unit_and_disables_bridge_boot(
    bridge_unit, monkeypatch, tmp_path
):
    project = tmp_path / "project"
    (project / ".venv" / "bin").mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    python = project / ".venv" / "bin" / "python"
    python.write_text("", encoding="utf-8")
    calls = []

    def fake_which(name):
        return {
            "uv": "/usr/bin/uv",
            "systemctl": "/usr/bin/systemctl",
            "cec-ctl": "/usr/bin/cec-ctl",
        }.get(name)

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[0] == str(python):
            return result()
        if command[:2] == ["systemctl", "--user"]:
            return result()
        raise AssertionError(command)

    monkeypatch.setattr(tv_service.shutil, "which", fake_which)
    monkeypatch.setattr(linux_service.shutil, "which", fake_which)
    monkeypatch.setattr(linux_service, "project_directory", lambda: project)
    monkeypatch.setattr(linux_service.subprocess, "run", fake_run)
    tv_service.install(tmp_path / "data", ["--layout", "source"])

    paths = tv_service.locations(tmp_path / "data")
    assert paths["unit"].is_file()
    assert stat.S_IMODE(paths["unit"].stat().st_mode) == 0o600
    assert stat.S_IMODE(paths["logs"].stat().st_mode) == 0o700
    for path in (paths["stdout"], paths["stderr"]):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    content = paths["unit"].read_text(encoding="utf-8")
    assert '"tv" "watch" "--layout" "source"' in content
    assert ["systemctl", "--user", "daemon-reload"] in calls
    assert ["systemctl", "--user", "disable", bridge_unit["label"]] in calls
    assert not any("enable" in call for call in calls)
    with pytest.raises(ValueError, match="already installed"):
        tv_service.install(tmp_path / "data", [])


def test_install_requires_bridge_unit(linux_env, tmp_path, monkeypatch):
    monkeypatch.setattr(
        tv_service.shutil,
        "which",
        lambda name: f"/usr/bin/{name}",
    )
    with pytest.raises(ValueError, match="Install the bridge service first"):
        tv_service.install(tmp_path / "data", [])


def test_install_requires_cec_ctl(bridge_unit, tmp_path, monkeypatch):
    monkeypatch.setattr(
        tv_service.shutil,
        "which",
        lambda name: "/usr/bin/systemctl" if name == "systemctl" else None,
    )
    with pytest.raises(ValueError, match="cec-ctl"):
        tv_service.install(tmp_path / "data", [])


def test_start_enables_and_starts_watcher(tv_unit, monkeypatch, tmp_path):
    calls = []

    def fake_systemctl(*args, **kwargs):
        calls.append(args)
        return result(3 if args[0] == "is-active" else 0)

    monkeypatch.setattr(linux_service, "systemctl", fake_systemctl)
    tv_service.start(tmp_path / "data")
    label = tv_service.locations(tmp_path / "data")["label"]
    assert ("enable", "--now", label) in calls


def test_start_requires_installed_watcher(linux_env, tmp_path, monkeypatch):
    monkeypatch.setattr(linux_service, "systemctl", lambda *a, **k: result(3))
    with pytest.raises(ValueError, match="tv install"):
        tv_service.start(tmp_path / "data")


def test_stop_stops_active_watcher(tv_unit, monkeypatch, tmp_path):
    calls = []

    def fake_systemctl(*args, **kwargs):
        calls.append((args, kwargs))
        return result(0)

    monkeypatch.setattr(linux_service, "systemctl", fake_systemctl)
    tv_service.stop(tmp_path / "data")
    label = tv_service.locations(tmp_path / "data")["label"]
    assert calls[0][0] == ("is-active", label)
    assert calls[1][0] == ("stop", label)
    assert calls[1][1] == {"timeout": 50}


def test_uninstall_stops_disables_and_removes_watcher_files(
    bridge_unit, monkeypatch, tmp_path
):
    calls = []
    paths = tv_service.locations(tmp_path / "data")
    monkeypatch.setattr(
        tv_service, "stop", lambda directory: calls.append(("stop", directory))
    )
    monkeypatch.setattr(
        linux_service,
        "systemctl",
        lambda *args, **kwargs: calls.append(args) or result(0),
    )
    paths["logs"].mkdir(parents=True)
    paths["stdout"].write_text("log", encoding="utf-8")
    paths["stderr"].write_text("log", encoding="utf-8")
    bridge_log = paths["logs"] / "stdout.log"
    bridge_log.write_text("bridge", encoding="utf-8")
    tv_service.uninstall(tmp_path / "data")
    assert ("stop", tmp_path / "data") in calls
    assert ("disable", paths["label"]) in calls
    assert not paths["unit"].exists()
    assert not paths["stdout"].exists()
    assert not paths["stderr"].exists()
    assert bridge_log.read_text(encoding="utf-8") == "bridge"


def test_status_reports_watcher_and_bridge(tv_unit, monkeypatch, tmp_path):
    def fake_systemctl(*args, **kwargs):
        return result(0 if args[0] in ("is-enabled", "is-active") else 3)

    monkeypatch.setattr(linux_service, "systemctl", fake_systemctl)
    monkeypatch.setattr(linux_service, "linger_status", lambda: "no")
    monkeypatch.setattr(
        tv_service,
        "request",
        lambda directory, command: {
            "state": "streaming",
            "uptime_seconds": 5,
            "attempt": 1,
            "urls": ["rtsp://127.0.0.1:8554/Camera/hd"],
        },
    )
    status = tv_service.status(tmp_path / "data")
    assert status["installed"] is True
    assert status["enabled"] is True
    assert status["active"] is True
    assert status["linger"] == "no"
    assert status["user"] == "pi"
    assert status["bridge"]["state"] == "streaming"


def test_cli_watch_forwards_display_and_cec_options(monkeypatch, tmp_path):
    calls = []

    def fake_watch(directory, **options):
        calls.append((directory, options))

    monkeypatch.setattr("tuya_rtsp_bridge.runtime.tv_session.watch", fake_watch)
    result = CliRunner().invoke(
        tv_cli.tv,
        [
            "watch",
            "--device",
            "/dev/cec1",
            "--physical-address",
            "2.0.0.0",
            "--layout",
            "three",
            "--fullscreen",
            "--no-hwdecode",
            "--startup-timeout",
            "20",
        ],
        obj={"data_dir": tmp_path / "data"},
    )
    assert result.exit_code == 0, result.output
    assert calls == [
        (
            tmp_path / "data",
            {
                "device": "/dev/cec1",
                "physical_address": "2.0.0.0",
                "osd_name": "Raspberry Pi",
                "layout": "three",
                "fit": "fill",
                "hwdecode": False,
                "fullscreen": True,
                "startup_timeout": 20.0,
            },
        )
    ]


def test_cli_install_prints_cec_and_linger_hints(monkeypatch, tmp_path):
    calls = []

    class FakeTV:
        @staticmethod
        def install(directory, arguments):
            calls.append((directory, arguments))

        @staticmethod
        def status(directory):
            return {"linger": "no", "user": "pi"}

    monkeypatch.setattr(tv_cli, "backend", lambda: FakeTV)
    monkeypatch.setattr(tv_cli.shutil, "which", lambda name: "/usr/bin/cec-ctl")
    result = CliRunner().invoke(
        tv_cli.tv,
        ["install", "--fullscreen", "--startup-timeout", "30"],
        obj={"data_dir": tmp_path / "data"},
    )
    assert result.exit_code == 0, result.output
    assert "setcap cap_net_admin+ep /usr/bin/cec-ctl" in result.output
    assert "sudo loginctl enable-linger pi" in result.output
    assert "--fullscreen" in calls[0][1]
    assert calls[0][1][calls[0][1].index("--startup-timeout") + 1] == "30"


def test_cli_status_prints_bridge_telemetry(monkeypatch, tmp_path):
    class FakeTV:
        @staticmethod
        def locations(directory):
            return {"label": "tuya-rtsp-bridge-tv-abc.service"}

        @staticmethod
        def status(directory):
            return {
                "installed": True,
                "enabled": True,
                "active": False,
                "linger": "yes",
                "user": "pi",
                "logs": "/home/pi/.local/state/tuya-rtsp-bridge/abc",
                "bridge": {
                    "state": "streaming",
                    "uptime_seconds": 5,
                    "attempt": 1,
                    "urls": ["rtsp://127.0.0.1:8554/Camera/hd"],
                    "traffic": {
                        "total_bytes": 1_500_000,
                        "video_bytes": 1_400_000,
                        "audio_bytes": 100_000,
                        "elapsed_seconds": 10.0,
                        "average_bps": 1_200_000.0,
                    },
                },
            }

    monkeypatch.setattr(tv_cli, "backend", lambda: FakeTV)
    result = CliRunner().invoke(
        tv_cli.tv, ["status"], obj={"data_dir": tmp_path / "data"}
    )
    assert result.exit_code == 0, result.output
    assert "TV watcher label: tuya-rtsp-bridge-tv-abc.service" in result.output
    assert "Active: no" in result.output
    assert "Bridge: streaming" in result.output
    assert "RTC download: 1.5 MB (video 1.4 MB, audio 100.0 kB)" in result.output
    assert "RTC average download: 1.20 Mbps" in result.output
