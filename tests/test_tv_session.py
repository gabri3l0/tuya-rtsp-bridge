"""Unit tests for the Linux HDMI-CEC TV input watcher."""

import subprocess
import sys

import pytest

from tuya_rtsp_bridge.runtime import linux_service, tv_session


def test_parse_cec_events_routes_input_and_power():
    lines = [
        "Initial Event: State Change: PA: 1.0.0.0, LA mask: 0x0010",
        "Received from TV to all (0 to 15): DEVICE_VENDOR_ID (0x87):",
        "\tvendor-id: 0x00e091 (LG)",
        "Received from TV to all (0 to 15): REPORT_POWER_STATUS (0x90):",
        "\tpwr-state: on (0x00)",
        "Received from TV to all (0 to 15): ROUTING_CHANGE (0x80):",
        "\torig-phys-addr: 0.0.0.0",
        "\tnew-phys-addr: 1.0.0.0",
        "Received from TV to all (0 to 15): ROUTING_CHANGE (0x80):",
        "\torig-phys-addr: 1.0.0.0",
        "\tnew-phys-addr: 0.0.0.0",
        "Received from TV to all (0 to 15): REPORT_POWER_STATUS (0x90):",
        "\tpwr-state: standby (0x01)",
        "Event: State Change: PA: f.f.f.f, LA mask: 0x0000",
    ]
    assert list(tv_session.cec_events(lines)) == [
        "start",
        "stop",
        "stop",
        "stop",
    ]


def test_parse_cec_events_supports_set_stream_path():
    lines = [
        "Received from TV to all (0 to 15): SET_STREAM_PATH (0x86):",
        "\tphys-addr: 1.0.0.0",
    ]
    assert list(tv_session.cec_events(lines, "1.0.0.0")) == ["start"]
    assert list(tv_session.cec_events(lines, "2.0.0.0")) == ["stop"]


def test_select_hd_url_prefers_hd_alias():
    urls = [
        "rtsp://127.0.0.1:8554/Security_Camera",
        "rtsp://127.0.0.1:8554/Security_Camera/hd",
    ]
    assert tv_session.select_hd_url(urls) == urls[1]
    assert tv_session.select_hd_url([urls[0]]) == urls[0]
    with pytest.raises(ValueError, match="RTSP URL"):
        tv_session.select_hd_url([])


def test_display_command_matches_requested_pi_command(tmp_path):
    command = tv_session.display_command(
        tmp_path / "data",
        "rtsp://127.0.0.1:8554/Security_Camera/hd",
    )
    assert command[:4] == [sys.executable, "-m", "tuya_rtsp_bridge", "--data-dir"]
    assert command[4] == str(tmp_path / "data")
    assert command[5:] == [
        "display",
        "rtsp://127.0.0.1:8554/Security_Camera/hd",
        "--layout",
        "source",
        "--fit",
        "fill",
        "--hwdecode",
    ]


def test_display_command_can_request_fullscreen(tmp_path):
    command = tv_session.display_command(
        tmp_path / "data",
        "rtsp://127.0.0.1:8554/Security_Camera/hd",
        fullscreen=True,
    )
    assert command[-1] == "--fullscreen"


def test_display_environment_discovers_labwc_wayland_socket(tmp_path):
    (tmp_path / "wayland-0").write_text("", encoding="utf-8")
    (tmp_path / "wayland-0.lock").write_text("", encoding="utf-8")
    env = tv_session.display_environment(
        {"XDG_RUNTIME_DIR": str(tmp_path), "PATH": "/usr/bin"}
    )
    assert env["XDG_RUNTIME_DIR"] == str(tmp_path)
    assert env["WAYLAND_DISPLAY"] == "wayland-0"

    kept = tv_session.display_environment(
        {"XDG_RUNTIME_DIR": str(tmp_path), "WAYLAND_DISPLAY": "wayland-9"}
    )
    assert kept["WAYLAND_DISPLAY"] == "wayland-9"


class FakeStream:
    def __init__(self, lines):
        self._lines = iter(lines)
        self.closed = False

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._lines)

    def close(self):
        self.closed = True


class FakeMonitor:
    def __init__(self, lines, code=0):
        self.stdout = FakeStream(lines)
        self.returncode = None
        self.final_code = code
        self.terminated = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = self.final_code
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.returncode = -9


class FakeDisplay:
    def __init__(self):
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def kill(self):
        self.returncode = -9


@pytest.fixture
def linux_env(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(linux_service, "username", lambda: "pi")
    paths = linux_service.locations(tmp_path / "data")
    paths["unit"].parent.mkdir(parents=True)
    paths["unit"].write_text("unit", encoding="utf-8")
    return tmp_path


def test_watch_starts_and_stops_bridge_and_display(linux_env, monkeypatch):
    data = linux_env / "data"
    calls = []
    display = FakeDisplay()
    monitor = FakeMonitor(
        [
            "Received from TV to all (0 to 15): ROUTING_CHANGE (0x80):\n",
            "\tnew-phys-addr: 1.0.0.0\n",
            "Received from TV to all (0 to 15): ROUTING_CHANGE (0x80):\n",
            "\tnew-phys-addr: 0.0.0.0\n",
        ],
        code=0,
    )
    monkeypatch.setattr(tv_session, "cec_ctl", lambda: "cec-ctl")
    monkeypatch.setattr(tv_session, "configure_playback", lambda *args: None)
    monkeypatch.setattr(tv_session.subprocess, "Popen", lambda *a, **k: monitor)
    monkeypatch.setattr(
        linux_service,
        "start",
        lambda directory, enable=True: calls.append(("start", enable)),
    )
    monkeypatch.setattr(
        linux_service,
        "stop",
        lambda directory: calls.append(("stop", directory)),
    )
    monkeypatch.setattr(
        tv_session,
        "request",
        lambda directory, command: {
            "state": "streaming",
            "urls": [
                "rtsp://127.0.0.1:8554/Security_Camera",
                "rtsp://127.0.0.1:8554/Security_Camera/hd",
            ],
        },
    )
    launched = []

    def fake_launch(directory, url, **options):
        launched.append((directory, url, options))
        return display

    monkeypatch.setattr(tv_session, "launch_display", fake_launch)
    with pytest.raises(RuntimeError, match="monitor stopped"):
        tv_session.watch(data)
    assert calls[0] == ("stop", data.resolve())
    assert ("start", False) in calls
    assert calls[-1] == ("stop", data.resolve())
    assert launched == [
        (
            data.resolve(),
            "rtsp://127.0.0.1:8554/Security_Camera/hd",
            {
                "layout": "source",
                "fit": "fill",
                "hwdecode": True,
                "fullscreen": False,
            },
        )
    ]
    assert display.terminated is True


def test_watch_reports_cec_monitor_permission_failure(linux_env, monkeypatch):
    data = linux_env / "data"
    monitor = FakeMonitor(["Failed to select monitor mode\n"], code=1)
    monkeypatch.setattr(tv_session, "cec_ctl", lambda: "/usr/bin/cec-ctl")
    monkeypatch.setattr(tv_session, "configure_playback", lambda *args: None)
    monkeypatch.setattr(tv_session.subprocess, "Popen", lambda *a, **k: monitor)
    monkeypatch.setattr(linux_service, "stop", lambda directory: None)
    with pytest.raises(ValueError, match="CAP_NET_ADMIN"):
        tv_session.watch(data)


def test_watch_requires_installed_bridge_service(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    with pytest.raises(ValueError, match="Install the bridge service"):
        tv_session.watch(tmp_path / "data")


def test_watch_rejects_non_linux(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(ValueError, match="Linux"):
        tv_session.watch(tmp_path / "data")


def test_configure_playback_uses_cec_ctl(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(tv_session, "cec_ctl", lambda: "/usr/bin/cec-ctl")
    monkeypatch.setattr(tv_session.subprocess, "run", fake_run)
    tv_session.configure_playback("/dev/cec0", "Raspberry Pi")
    assert calls[0][0] == [
        "/usr/bin/cec-ctl",
        "-d",
        "/dev/cec0",
        "--playback",
        "--osd-name",
        "Raspberry Pi",
    ]


def test_configure_playback_reports_failure(monkeypatch):
    monkeypatch.setattr(tv_session, "cec_ctl", lambda: "/usr/bin/cec-ctl")
    monkeypatch.setattr(
        tv_session.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess([], 1),
    )
    with pytest.raises(ValueError, match="CEC playback setup failed"):
        tv_session.configure_playback("/dev/cec0")
