"""Unit tests for the Linux systemd user-service adapter."""

import stat
import subprocess
import sys

import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cli import service as service_cli
from tuya_rtsp_bridge.runtime import linux_service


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
def installed(linux_env, tmp_path):
    paths = linux_service.locations(tmp_path / "data")
    paths["unit"].parent.mkdir(parents=True)
    paths["unit"].write_text("unit", encoding="utf-8")
    return paths


def test_locations_use_data_directory_key(linux_env, tmp_path):
    data = tmp_path / "data"
    paths = linux_service.locations(data)
    key = paths["label"].removeprefix("tuya-rtsp-bridge-").removesuffix(".service")
    assert len(key) == 12
    assert paths["unit"] == tmp_path / "config" / "systemd" / "user" / paths["label"]
    assert paths["logs"] == tmp_path / "state" / "tuya-rtsp-bridge" / key
    assert paths["directory"] == data.resolve()


def test_locations_default_xdg_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    paths = linux_service.locations(tmp_path / "data")
    assert paths["unit"].parent == tmp_path / ".config" / "systemd" / "user"
    assert paths["logs"].parent == tmp_path / ".local" / "state" / "tuya-rtsp-bridge"


def test_locations_reject_non_linux(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(ValueError, match="requires Linux"):
        linux_service.locations(tmp_path / "data")


def test_configuration_uses_private_paths_and_arguments(
    linux_env, tmp_path, monkeypatch
):
    monkeypatch.setattr(linux_service.tempfile, "gettempdir", lambda: "/tmp/test")
    paths = linux_service.locations(tmp_path / "data")
    project = tmp_path / "project with space"
    unit = linux_service.configuration(
        paths,
        project,
        "/usr/bin/uv",
        ["--resolution", "hd", "--port", "8554", "--", "/Front Door"],
    )
    assert f"\nWorkingDirectory={project}\n" in unit
    assert f'WorkingDirectory="{project}"' not in unit
    assert (
        'ExecStart="/usr/bin/uv" "run" "--locked" "--no-sync" "--extra" "media" '
        f'"--project" "{project}" "tuya-rtsp-bridge" "--data-dir" '
        f'"{paths["directory"]}" "rtsp" "start" "--resolution" "hd" '
        '"--port" "8554" "--" "/Front Door"'
    ) in unit
    expected_path = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    assert f'Environment="PATH={expected_path}"' in unit
    assert 'Environment="TMPDIR=/tmp/test"' in unit
    assert "Restart=on-failure" in unit
    assert "RestartSec=30" in unit
    assert "TimeoutStopSec=30" in unit
    assert f"StandardOutput=append:{paths['logs'] / 'stdout.log'}" in unit
    assert f"StandardError=append:{paths['logs'] / 'stderr.log'}" in unit
    assert "WantedBy=default.target" in unit


def test_configuration_escapes_specifiers_and_dollar(linux_env, tmp_path):
    paths = linux_service.locations(tmp_path / "100%")
    unit = linux_service.configuration(
        paths, tmp_path / "project", "/usr/bin/uv", ["--user", "$HOME"]
    )
    assert "%%" in unit
    assert '"$$HOME"' in unit


def test_systemctl_invokes_user_manager(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return result()

    monkeypatch.setattr(linux_service.subprocess, "run", fake_run)
    assert linux_service.systemctl("daemon-reload").returncode == 0
    assert calls == [
        (
            ["systemctl", "--user", "daemon-reload"],
            {"capture_output": True, "timeout": 10},
        )
    ]


def test_systemctl_errors_are_safe(monkeypatch):
    monkeypatch.setattr(
        linux_service.subprocess, "run", lambda *args, **kwargs: result(1)
    )
    with pytest.raises(ValueError, match="could not change the service"):
        linux_service.systemctl("start", "unit")

    def missing(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(linux_service.subprocess, "run", missing)
    with pytest.raises(ValueError, match="Unable to communicate"):
        linux_service.systemctl("start", "unit")


def test_linger_status_parses_loginctl(monkeypatch):
    monkeypatch.setattr(
        linux_service.subprocess,
        "run",
        lambda *args, **kwargs: result(0, stdout="yes\n"),
    )
    assert linux_service.linger_status() == "yes"

    monkeypatch.setattr(
        linux_service.subprocess,
        "run",
        lambda *args, **kwargs: result(0, stdout="no\n"),
    )
    assert linux_service.linger_status() == "no"

    monkeypatch.setattr(
        linux_service.subprocess,
        "run",
        lambda *args, **kwargs: result(1),
    )
    assert linux_service.linger_status() == "unknown"


def test_install_writes_private_unit_and_logs_without_starting(
    linux_env, tmp_path, monkeypatch
):
    project = tmp_path / "project"
    (project / ".venv" / "bin").mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    python = project / ".venv" / "bin" / "python"
    python.write_text("", encoding="utf-8")
    calls = []

    def fake_which(name):
        return {"uv": "/usr/bin/uv", "systemctl": "/usr/bin/systemctl"}.get(name)

    def fake_run(command, **kwargs):
        calls.append(command)
        if command[0] == str(python):
            return result()
        if command[:2] == ["systemctl", "--user"]:
            return result()
        raise AssertionError(command)

    monkeypatch.setattr(linux_service.shutil, "which", fake_which)
    monkeypatch.setattr(linux_service, "project_directory", lambda: project)
    monkeypatch.setattr(linux_service.subprocess, "run", fake_run)
    linux_service.install(tmp_path / "data", ["--resolution", "hd"])

    paths = linux_service.locations(tmp_path / "data")
    assert paths["unit"].is_file()
    assert stat.S_IMODE(paths["unit"].stat().st_mode) == 0o600
    assert stat.S_IMODE(paths["logs"].stat().st_mode) == 0o700
    for name in ("stdout.log", "stderr.log"):
        assert stat.S_IMODE((paths["logs"] / name).stat().st_mode) == 0o600
    content = paths["unit"].read_text(encoding="utf-8")
    assert '"--resolution" "hd"' in content
    assert ["systemctl", "--user", "daemon-reload"] in calls
    assert not any("enable" in call for call in calls)
    with pytest.raises(ValueError, match="already installed"):
        linux_service.install(tmp_path / "data", [])


def test_install_removes_unit_when_reload_fails(linux_env, tmp_path, monkeypatch):
    project = tmp_path / "project"
    (project / ".venv" / "bin").mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    python = project / ".venv" / "bin" / "python"
    python.write_text("", encoding="utf-8")

    def fake_run(command, **kwargs):
        if command[0] == str(python):
            return result()
        if command[:2] == ["systemctl", "--user"]:
            return result(1)
        raise AssertionError(command)

    monkeypatch.setattr(linux_service.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(linux_service, "project_directory", lambda: project)
    monkeypatch.setattr(linux_service.subprocess, "run", fake_run)
    with pytest.raises(ValueError, match="could not change the service"):
        linux_service.install(tmp_path / "data", [])
    assert not linux_service.locations(tmp_path / "data")["unit"].exists()


def test_install_rejects_symlinked_logs(linux_env, tmp_path, monkeypatch):
    project = tmp_path / "project"
    (project / ".venv" / "bin").mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (project / ".venv" / "bin" / "python").write_text("", encoding="utf-8")
    paths = linux_service.locations(tmp_path / "data")
    paths["logs"].parent.mkdir(parents=True)
    target = tmp_path / "target"
    target.mkdir()
    paths["logs"].symlink_to(target)
    monkeypatch.setattr(linux_service.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(linux_service, "project_directory", lambda: project)
    monkeypatch.setattr(
        linux_service.subprocess, "run", lambda *args, **kwargs: result()
    )
    with pytest.raises(ValueError, match="symbolic link"):
        linux_service.install(tmp_path / "data", [])
    assert list(target.iterdir()) == []


def test_install_requires_media_import(linux_env, tmp_path, monkeypatch):
    project = tmp_path / "project"
    (project / ".venv" / "bin").mkdir(parents=True)
    (project / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (project / ".venv" / "bin" / "python").write_text("", encoding="utf-8")
    monkeypatch.setattr(linux_service.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(linux_service, "project_directory", lambda: project)
    monkeypatch.setattr(
        linux_service.subprocess, "run", lambda *args, **kwargs: result(1)
    )
    with pytest.raises(ValueError, match="media dependencies"):
        linux_service.install(tmp_path / "data", [])


def test_start_enables_and_starts_when_bridge_stopped(installed, monkeypatch, tmp_path):
    calls = []

    def fake_systemctl(*args, **kwargs):
        calls.append(args)
        return result(3 if args[0] == "is-active" else 0)

    monkeypatch.setattr(linux_service, "systemctl", fake_systemctl)
    monkeypatch.setattr(
        linux_service, "request", lambda directory, command: {"state": "stopped"}
    )
    linux_service.start(tmp_path / "data")
    assert ("enable", "--now", installed["label"]) in calls


def test_start_without_enable_does_not_enable_boot_startup(
    installed, monkeypatch, tmp_path
):
    calls = []

    def fake_systemctl(*args, **kwargs):
        calls.append(args)
        return result(3 if args[0] == "is-active" else 0)

    monkeypatch.setattr(linux_service, "systemctl", fake_systemctl)
    monkeypatch.setattr(
        linux_service, "request", lambda directory, command: {"state": "stopped"}
    )
    linux_service.start(tmp_path / "data", enable=False)
    assert ("start", installed["label"]) in calls
    assert not any("enable" in call for call in calls)


def test_disable_autostart_only_when_installed(installed, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(
        linux_service,
        "systemctl",
        lambda *args, **kwargs: calls.append(args) or result(0),
    )
    linux_service.disable_autostart(tmp_path / "data")
    assert calls == [("disable", installed["label"])]


def test_start_rejects_foreground_bridge(installed, monkeypatch, tmp_path):
    monkeypatch.setattr(linux_service, "systemctl", lambda *args, **kwargs: result(3))
    monkeypatch.setattr(
        linux_service, "request", lambda directory, command: {"state": "streaming"}
    )
    with pytest.raises(ValueError, match="foreground bridge"):
        linux_service.start(tmp_path / "data")


def test_start_requires_installed_unit(linux_env, tmp_path, monkeypatch):
    monkeypatch.setattr(linux_service, "systemctl", lambda *args, **kwargs: result(3))
    with pytest.raises(ValueError, match="Install the service first"):
        linux_service.start(tmp_path / "data")


def test_start_is_noop_when_already_active(installed, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(
        linux_service,
        "systemctl",
        lambda *args, **kwargs: calls.append(args) or result(0),
    )
    monkeypatch.setattr(
        linux_service, "request", lambda directory, command: {"state": "stopped"}
    )
    linux_service.start(tmp_path / "data")
    assert calls == [("is-active", installed["label"])]


def test_stop_requests_shutdown_and_waits(installed, monkeypatch, tmp_path):
    calls = []
    states = iter(["stopped"])

    def fake_systemctl(*args, **kwargs):
        calls.append((args, kwargs))
        return result(0)

    monkeypatch.setattr(linux_service, "systemctl", fake_systemctl)
    monkeypatch.setattr(
        linux_service, "request", lambda directory, command: {"state": next(states)}
    )
    linux_service.stop(tmp_path / "data")
    assert calls[0][0] == ("is-active", installed["label"])
    assert calls[1][0] == ("stop", installed["label"])
    assert calls[1][1] == {"timeout": 40}


def test_stop_is_noop_when_inactive(installed, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(
        linux_service,
        "systemctl",
        lambda *args, **kwargs: calls.append(args) or result(3),
    )
    linux_service.stop(tmp_path / "data")
    assert calls == [("is-active", installed["label"])]


def test_uninstall_stops_disables_and_removes_empty_folders(
    installed, monkeypatch, tmp_path
):
    calls = []
    monkeypatch.setattr(
        linux_service, "stop", lambda directory: calls.append(("stop", directory))
    )
    monkeypatch.setattr(
        linux_service,
        "systemctl",
        lambda *args, **kwargs: calls.append(args) or result(0),
    )
    installed["logs"].mkdir(parents=True)
    (installed["logs"] / "stdout.log").write_text("log", encoding="utf-8")
    (installed["logs"] / "stderr.log").write_text("log", encoding="utf-8")
    linux_service.uninstall(tmp_path / "data")
    assert ("stop", tmp_path / "data") in calls
    assert ("disable", installed["label"]) in calls
    assert ("daemon-reload",) in calls
    assert not installed["unit"].exists()
    assert not installed["logs"].exists()
    assert not installed["logs"].parent.exists()


def test_uninstall_preserves_user_files(installed, monkeypatch, tmp_path):
    monkeypatch.setattr(linux_service, "stop", lambda directory: None)
    monkeypatch.setattr(linux_service, "systemctl", lambda *args, **kwargs: result(0))
    installed["logs"].mkdir(parents=True)
    (installed["logs"] / "mine.txt").write_text("keep", encoding="utf-8")
    linux_service.uninstall(tmp_path / "data")
    assert (installed["logs"] / "mine.txt").read_text(encoding="utf-8") == "keep"


def test_uninstall_rejects_symlinked_logs(installed, tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    installed["logs"].parent.mkdir(parents=True)
    installed["logs"].symlink_to(target)
    with pytest.raises(ValueError, match="symbolic link"):
        linux_service.uninstall(tmp_path / "data")


def test_status_reports_systemd_and_bridge_state(installed, monkeypatch, tmp_path):
    def fake_systemctl(*args, **kwargs):
        return result(0 if args[0] in ("is-enabled", "is-active") else 3)

    monkeypatch.setattr(linux_service, "systemctl", fake_systemctl)
    monkeypatch.setattr(linux_service, "linger_status", lambda: "no")
    monkeypatch.setattr(
        linux_service,
        "request",
        lambda directory, command: {
            "state": "streaming",
            "uptime_seconds": 5,
            "attempt": 1,
            "urls": ["rtsp://127.0.0.1:8554/Camera/hd"],
        },
    )
    status = linux_service.status(tmp_path / "data")
    assert status["installed"] is True
    assert status["enabled"] is True
    assert status["active"] is True
    assert status["linger"] == "no"
    assert status["user"] == "pi"
    assert status["logs"] == str(installed["logs"])
    assert status["bridge"]["state"] == "streaming"


def test_cli_backend_selects_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert service_cli.backend() is linux_service


def test_cli_backend_selects_mac(monkeypatch):
    from tuya_rtsp_bridge.runtime import mac_service

    monkeypatch.setattr(sys, "platform", "darwin")
    assert service_cli.backend() is mac_service


def test_cli_backend_rejects_other_platforms(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(ValueError, match="supports macOS and Linux"):
        service_cli.backend()


def test_cli_status_prints_linux_fields(monkeypatch, tmp_path):
    class FakeLinux:
        @staticmethod
        def locations(directory):
            return {"label": "tuya-rtsp-bridge-abc.service"}

        @staticmethod
        def status(directory):
            return {
                "installed": True,
                "enabled": True,
                "active": True,
                "linger": "no",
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

    monkeypatch.setattr(service_cli, "backend", lambda: FakeLinux)
    result = CliRunner().invoke(
        service_cli.service, ["status"], obj={"data_dir": tmp_path / "data"}
    )
    assert result.exit_code == 0, result.output
    assert "Service label: tuya-rtsp-bridge-abc.service" in result.output
    assert "Enabled: yes" in result.output
    assert "Active: yes" in result.output
    assert "Linger: no" in result.output
    assert "sudo loginctl enable-linger pi" in result.output
    assert "Logs: /home/pi/.local/state/tuya-rtsp-bridge/abc" in result.output
    assert "Bridge: streaming" in result.output
    assert "RTC download: 1.5 MB (video 1.4 MB, audio 100.0 kB)" in result.output
    assert "RTC average download: 1.20 Mbps" in result.output
    assert "rtsp://127.0.0.1:8554/Camera/hd" in result.output


def test_cli_install_prints_linger_hint_on_linux(monkeypatch, tmp_path):
    calls = []

    class FakeLinux:
        @staticmethod
        def install(directory, arguments):
            calls.append((directory, arguments))

        @staticmethod
        def status(directory):
            return {"linger": "no", "user": "pi"}

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(service_cli, "backend", lambda: FakeLinux)
    result = CliRunner().invoke(
        service_cli.service,
        ["install", "--port", "8555"],
        obj={"data_dir": tmp_path / "data"},
    )
    assert result.exit_code == 0, result.output
    assert "Installed for automatic startup" in result.output
    assert "sudo loginctl enable-linger pi" in result.output
    assert "--port" in calls[0][1]
    assert calls[0][1][calls[0][1].index("--port") + 1] == "8555"


def test_cli_install_omits_linger_hint_when_enabled(monkeypatch, tmp_path):
    class FakeLinux:
        @staticmethod
        def install(directory, arguments):
            pass

        @staticmethod
        def status(directory):
            return {"linger": "yes", "user": "pi"}

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(service_cli, "backend", lambda: FakeLinux)
    result = CliRunner().invoke(
        service_cli.service, ["install"], obj={"data_dir": tmp_path / "data"}
    )
    assert result.exit_code == 0, result.output
    assert "enable-linger" not in result.output
