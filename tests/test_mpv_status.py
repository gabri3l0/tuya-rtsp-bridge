"""Unit tests for visible mpv loading text and standalone status screens."""

import json
import os
import shutil
import socket
import tempfile
import threading

import pytest

from tuya_rtsp_bridge.display import mpv_status


def receive_commands(path, count):
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen(count)
    received = []

    def worker():
        try:
            for _ in range(count):
                connection, _ = server.accept()
                with connection:
                    data = b""
                    while b"\n" not in data:
                        chunk = connection.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    received.append(json.loads(data))
                    connection.sendall(b'{"error":"success"}\n')
        finally:
            server.close()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return thread, received


def test_loading_command_uses_idle_mpv_window_with_ipc(monkeypatch):
    monkeypatch.setattr(mpv_status.shutil, "which", lambda name: f"/usr/bin/{name}")
    command = mpv_status.loading_command(
        "/tmp/mpv.sock",
        fullscreen=True,
        executable="/usr/bin/mpv",
    )
    assert command[0] == "/usr/bin/mpv"
    assert "--idle=yes" in command
    assert "--force-window=immediate" in command
    assert "--terminal=no" in command
    assert "--input-ipc-server=/tmp/mpv.sock" in command
    assert "--fullscreen" in command
    assert command[-1] != "--"


def test_loading_command_requires_mpv(monkeypatch):
    monkeypatch.setattr(mpv_status.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="mpv is unavailable"):
        mpv_status.loading_command("/tmp/mpv.sock")


def test_load_and_stop_media_do_not_quit_mpv():
    directory = tempfile.mkdtemp(dir="/tmp", prefix="mpv-status-")
    try:
        socket_path = os.path.join(directory, "mpv.sock")
        thread, received = receive_commands(socket_path, 2)
        assert mpv_status.load_media(
            socket_path, "rtsp://127.0.0.1:8554/Test/hd", timeout=1
        )
        assert mpv_status.stop_media(socket_path, timeout=1)
        thread.join(timeout=2)
        assert received == [
            {"command": ["loadfile", "rtsp://127.0.0.1:8554/Test/hd", "replace"]},
            {"command": ["stop"]},
        ]
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_show_and_clear_loading_text_over_unix_socket():
    directory = tempfile.mkdtemp(dir="/tmp", prefix="mpv-status-")
    try:
        socket_path = os.path.join(directory, "mpv.sock")
        thread, received = receive_commands(socket_path, 2)
        assert mpv_status.show_loading_text(socket_path, "Loading camera...", timeout=1)
        assert mpv_status.clear_loading_text(socket_path, timeout=1)
        thread.join(timeout=2)
        assert received == [
            {
                "command": [
                    "show-text",
                    "Loading camera...",
                    mpv_status.OSD_LOADING_DURATION_MS,
                ]
            },
            {"command": ["show-text", "", 0]},
        ]
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_status_screen_starts_shows_and_stops(monkeypatch, tmp_path):
    class FakeProcess:
        def __init__(self):
            self.returncode = None
            self.terminated = False

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = 0

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            self.returncode = -9

    process = FakeProcess()
    popen_calls = []
    shown = []
    monkeypatch.setattr(mpv_status.shutil, "which", lambda name: "/usr/bin/mpv")
    monkeypatch.setattr(
        mpv_status.subprocess,
        "Popen",
        lambda *args, **kwargs: popen_calls.append((args, kwargs)) or process,
    )
    monkeypatch.setattr(
        mpv_status,
        "show_loading_text",
        lambda path, text: shown.append(text) or True,
    )

    screen = mpv_status.StatusScreen(fullscreen=False, env={"PATH": "/usr/bin"})
    screen.start()
    screen.show("Starting camera...")
    screen.show("Starting camera...")
    screen.show("Starting video...")
    screen.stop()

    assert popen_calls[0][0][0][0] == "/usr/bin/mpv"
    assert process.terminated is True
    assert shown == ["Starting camera...", "Starting video..."]
