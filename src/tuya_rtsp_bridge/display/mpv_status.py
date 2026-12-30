"""Visible mpv loading text through mpv's JSON IPC socket."""

import json
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

DEFAULT_LOADING_TEXT = "Loading camera video..."
IPC_START_TIMEOUT = 2.0
IPC_COMMAND_TIMEOUT = 0.5
# mpv's -1 duration falls back to --osd-duration; use a long finite duration.
OSD_LOADING_DURATION_MS = 2_147_483_647


def mpv_executable() -> str:
    executable = shutil.which("mpv")
    if executable is None:
        raise RuntimeError(
            "mpv is unavailable. Install mpv for Linux display playback."
        )
    return executable


def loading_command(
    socket_path: str,
    *,
    fullscreen: bool = False,
    executable: str | None = None,
) -> list[str]:
    """Build an idle black mpv window used to show startup status text."""
    command = [
        mpv_executable() if executable is None else executable,
        "--no-config",
        "--idle=yes",
        "--force-window=immediate",
        "--geometry=1280x720",
        "--keepaspect-window=no",
        "--title=Tuya Camera Display",
        "--osd-font-size=48",
        "--vo=gpu",
        "--gpu-api=opengl",
        "--gpu-dumb-mode=yes",
        "--terminal=no",
        f"--input-ipc-server={socket_path}",
    ]
    if fullscreen:
        command.append("--fullscreen")
    return command


def _send_command(socket_path: str, command: list, *, timeout: float) -> bool:
    payload = json.dumps({"command": command}, ensure_ascii=False) + "\n"
    encoded = payload.encode("utf-8")
    deadline = time.monotonic() + timeout
    while True:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(IPC_COMMAND_TIMEOUT)
                connection.connect(socket_path)
                connection.sendall(encoded)
                try:
                    connection.recv(1024)
                except OSError:
                    pass
                return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)


def show_loading_text(
    socket_path: str,
    text: str,
    *,
    timeout: float = IPC_START_TIMEOUT,
) -> bool:
    """Show OSD text until it is replaced or cleared."""
    return _send_command(
        socket_path,
        ["show-text", text, OSD_LOADING_DURATION_MS],
        timeout=timeout,
    )


def clear_loading_text(
    socket_path: str,
    *,
    timeout: float = IPC_COMMAND_TIMEOUT,
) -> bool:
    return _send_command(socket_path, ["show-text", "", 0], timeout=timeout)


def load_media(
    socket_path: str,
    url: str,
    *,
    timeout: float = IPC_START_TIMEOUT,
) -> bool:
    """Replace the current media in an idle mpv window without closing it."""
    return _send_command(
        socket_path,
        ["loadfile", url, "replace"],
        timeout=timeout,
    )


def stop_media(
    socket_path: str,
    *,
    timeout: float = IPC_COMMAND_TIMEOUT,
) -> bool:
    """Stop the current media while keeping the mpv window open and idle."""
    return _send_command(socket_path, ["stop"], timeout=timeout)


class StatusScreen:
    """Standalone mpv window that displays a status message while waiting."""

    def __init__(
        self,
        *,
        fullscreen: bool = False,
        env: dict[str, str] | None = None,
    ) -> None:
        executable = mpv_executable()
        self._directory = tempfile.TemporaryDirectory(prefix="tuya-display-status-")
        self.socket_path = str(Path(self._directory.name) / "mpv.sock")
        self._command = loading_command(
            self.socket_path,
            fullscreen=fullscreen,
            executable=executable,
        )
        self._env = env
        self._process: subprocess.Popen | None = None
        self._text: str | None = None

    def start(self) -> "StatusScreen":
        try:
            self._process = subprocess.Popen(
                self._command,
                env=self._env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            self._directory.cleanup()
            raise RuntimeError("Unable to start the mpv loading screen.") from None
        return self

    def show(self, text: str) -> None:
        if self._process is None or self._process.poll() is not None:
            return
        if text == self._text:
            return
        if show_loading_text(self.socket_path, text):
            self._text = text

    def stop(self) -> None:
        process = self._process
        self._process = None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self._directory.cleanup()
