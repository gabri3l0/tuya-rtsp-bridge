"""systemd user service for the Linux HDMI-CEC TV input watcher."""

import errno
import os
import shutil
import tempfile
from pathlib import Path

from tuya_rtsp_bridge.runtime import linux_service
from tuya_rtsp_bridge.runtime.bridge_control import request


def locations(directory: Path) -> dict:
    bridge = linux_service.locations(directory)
    key = bridge["label"].removeprefix("tuya-rtsp-bridge-").removesuffix(".service")
    label = f"tuya-rtsp-bridge-tv-{key}.service"
    return {
        **bridge,
        "label": label,
        "unit": bridge["unit"].parent / label,
        "stdout": bridge["logs"] / "tv-stdout.log",
        "stderr": bridge["logs"] / "tv-stderr.log",
    }


def configuration(paths: dict, project: Path, uv: str, arguments: list[str]) -> str:
    command = [
        uv,
        "run",
        "--locked",
        "--no-sync",
        "--extra",
        "media",
        "--project",
        str(project),
        "tuya-rtsp-bridge",
        "--data-dir",
        str(paths["directory"]),
        "tv",
        "watch",
        *arguments,
    ]
    exec_start = " ".join(linux_service._quote_exec_argument(part) for part in command)
    return "\n".join(
        [
            "[Unit]",
            "Description=Tuya RTSP Bridge TV Input Watcher",
            "After=network-online.target",
            "",
            "[Service]",
            "Type=simple",
            f"WorkingDirectory={linux_service._escape_specifiers(str(project))}",
            f"ExecStart={exec_start}",
            f'Environment="PATH={linux_service._escape_specifiers(linux_service.LINUX_PATH)}"',
            "Environment="
            + linux_service._quote_unit_value("TMPDIR=" + tempfile.gettempdir()),
            'Environment="PYTHONUNBUFFERED=1"',
            "Restart=on-failure",
            "RestartSec=10",
            "TimeoutStopSec=45",
            "UMask=0077",
            f"StandardOutput=append:{linux_service._escape_specifiers(str(paths['stdout']))}",
            f"StandardError=append:{linux_service._escape_specifiers(str(paths['stderr']))}",
            "",
            "[Install]",
            "WantedBy=default.target",
            "",
        ]
    )


def install(directory: Path, arguments: list[str]) -> None:
    paths = locations(directory)
    if shutil.which("systemctl") is None:
        raise ValueError("Linux service management requires systemd (systemctl).")
    if shutil.which("cec-ctl") is None:
        raise ValueError(
            "Install v4l-utils (cec-ctl) before installing the TV watcher."
        )
    bridge_paths = linux_service.locations(directory)
    if not bridge_paths["unit"].is_file() or bridge_paths["unit"].is_symlink():
        raise ValueError("Install the bridge service first with service install.")
    if paths["unit"].exists() or paths["unit"].is_symlink():
        raise ValueError(
            "TV watcher is already installed. Uninstall it before replacing it."
        )
    project, uv = linux_service._check_environment()
    content = configuration(paths, project, uv, arguments).encode("utf-8")
    if paths["logs"].is_symlink():
        raise ValueError("Service logs must not use a symbolic link.")
    paths["unit"].parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    paths["logs"].mkdir(mode=0o700, parents=True, exist_ok=True)
    if paths["logs"].is_symlink():
        raise ValueError("Service logs must not use a symbolic link.")
    paths["logs"].chmod(0o700)
    for path in (paths["stdout"], paths["stderr"]):
        fd = os.open(
            path,
            os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW,
            0o600,
        )
        os.fchmod(fd, 0o600)
        os.close(fd)
    fd = os.open(paths["unit"], os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
    except BaseException:
        paths["unit"].unlink(missing_ok=True)
        raise
    try:
        linux_service.systemctl("daemon-reload")
    except ValueError:
        paths["unit"].unlink(missing_ok=True)
        raise
    linux_service.disable_autostart(paths["directory"])


def status(directory: Path) -> dict:
    paths = locations(directory)
    return {
        "installed": paths["unit"].is_file(),
        "enabled": linux_service.systemctl(
            "is-enabled", paths["label"], check=False
        ).returncode
        == 0,
        "active": linux_service.systemctl(
            "is-active", paths["label"], check=False
        ).returncode
        == 0,
        "linger": linux_service.linger_status(),
        "user": linux_service.username(),
        "logs": str(paths["logs"]),
        "bridge": request(paths["directory"], "status"),
    }


def start(directory: Path) -> None:
    paths = locations(directory)
    if not paths["unit"].is_file() or paths["unit"].is_symlink():
        raise ValueError("Install the TV watcher first with tv install.")
    if (
        linux_service.systemctl("is-active", paths["label"], check=False).returncode
        == 0
    ):
        return
    linux_service.systemctl("enable", "--now", paths["label"])


def stop(directory: Path) -> None:
    paths = locations(directory)
    if not paths["unit"].is_file():
        return
    if (
        linux_service.systemctl("is-active", paths["label"], check=False).returncode
        != 0
    ):
        return
    linux_service.systemctl("stop", paths["label"], timeout=50)


def uninstall(directory: Path) -> None:
    paths = locations(directory)
    if paths["logs"].is_symlink():
        raise ValueError("Service logs must not use a symbolic link.")
    stop(directory)
    linux_service.systemctl("disable", paths["label"], check=False)
    paths["unit"].unlink(missing_ok=True)
    linux_service.systemctl("daemon-reload")
    for path in (paths["stdout"], paths["stderr"]):
        path.unlink(missing_ok=True)
    for folder in (paths["logs"], paths["logs"].parent):
        try:
            folder.rmdir()
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):
                raise
