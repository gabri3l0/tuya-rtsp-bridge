"""Small systemd user-service adapter; camera streaming stays independent."""

import errno
import hashlib
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from tuya_rtsp_bridge.runtime.bridge_control import request

LINUX_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def locations(directory: Path) -> dict:
    if not sys.platform.startswith("linux"):
        raise ValueError("Linux service management requires Linux with systemd.")
    directory = directory.expanduser().resolve()
    key = hashlib.sha256(os.fsencode(directory)).hexdigest()[:12]
    label = f"tuya-rtsp-bridge-{key}.service"
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    state_home = Path(
        os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    )
    return {
        "directory": directory,
        "label": label,
        "unit": config_home.expanduser() / "systemd" / "user" / label,
        "logs": state_home.expanduser() / "tuya-rtsp-bridge" / key,
    }


def systemctl(*arguments: str, check: bool = True, timeout: int = 10):
    try:
        result = subprocess.run(
            ["systemctl", "--user", *arguments],
            capture_output=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Unable to communicate with systemd user services.") from None
    if check and result.returncode:
        raise ValueError(
            "systemd could not change the service. Use your user account "
            "and check service status."
        )
    return result


def username() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return str(os.getuid())


def linger_status() -> str:
    try:
        result = subprocess.run(
            ["loginctl", "show-user", username(), "-p", "Linger", "--value"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    if result.returncode:
        return "unknown"
    value = result.stdout.strip().lower()
    return value if value in ("yes", "no") else "unknown"


def _escape_specifiers(value: str) -> str:
    return value.replace("%", "%%")


def _quote_unit_value(value: str) -> str:
    escaped = _escape_specifiers(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _quote_exec_argument(value: str) -> str:
    return _quote_unit_value(value).replace("$", "$$")


def project_directory() -> Path:
    return Path(__file__).resolve().parents[3]


def _check_environment() -> tuple[Path, str]:
    uv = shutil.which("uv")
    project = project_directory()
    if uv is None or not (project / "pyproject.toml").is_file():
        raise ValueError("Install the service from the uv project checkout.")
    python = project / ".venv" / "bin" / "python"
    if not python.is_file():
        raise ValueError("Prepare the environment with uv sync --locked --extra media.")
    try:
        result = subprocess.run(
            [str(python), "-c", "import gi"], capture_output=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(
            "Prepare media dependencies with uv sync --locked --extra media."
        ) from None
    if result.returncode:
        raise ValueError(
            "Prepare media dependencies with uv sync --locked --extra media."
        )
    return project, uv


def configuration(paths: dict, project: Path, uv: str, arguments: list[str]) -> str:
    """Use explicit paths/environment: systemd does not load shell profiles."""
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
        "rtsp",
        "start",
        *arguments,
    ]
    exec_start = " ".join(_quote_exec_argument(part) for part in command)
    logs = paths["logs"]
    return "\n".join(
        [
            "[Unit]",
            "Description=Tuya RTSP Bridge",
            "After=network-online.target",
            "",
            "[Service]",
            "Type=simple",
            f"WorkingDirectory={_escape_specifiers(str(project))}",
            f"ExecStart={exec_start}",
            f'Environment="PATH={_escape_specifiers(LINUX_PATH)}"',
            f"Environment={_quote_unit_value('TMPDIR=' + tempfile.gettempdir())}",
            'Environment="PYTHONUNBUFFERED=1"',
            "Restart=on-failure",
            "RestartSec=30",
            "TimeoutStopSec=30",
            "UMask=0077",
            f"StandardOutput=append:{_escape_specifiers(str(logs / 'stdout.log'))}",
            f"StandardError=append:{_escape_specifiers(str(logs / 'stderr.log'))}",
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
    if paths["unit"].exists() or paths["unit"].is_symlink():
        raise ValueError(
            "Service is already installed. Uninstall it before replacing it."
        )
    project, uv = _check_environment()
    content = configuration(paths, project, uv, arguments).encode("utf-8")
    if paths["logs"].is_symlink():
        raise ValueError("Service logs must not use a symbolic link.")
    paths["unit"].parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    paths["logs"].mkdir(mode=0o700, parents=True, exist_ok=True)
    if paths["logs"].is_symlink():
        raise ValueError("Service logs must not use a symbolic link.")
    paths["logs"].chmod(0o700)
    for name in ("stdout.log", "stderr.log"):
        fd = os.open(
            paths["logs"] / name,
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
        systemctl("daemon-reload")
    except ValueError:
        paths["unit"].unlink(missing_ok=True)
        raise


def status(directory: Path) -> dict:
    paths = locations(directory)
    return {
        "installed": paths["unit"].is_file(),
        "enabled": systemctl("is-enabled", paths["label"], check=False).returncode == 0,
        "active": systemctl("is-active", paths["label"], check=False).returncode == 0,
        "linger": linger_status(),
        "user": username(),
        "logs": str(paths["logs"]),
        "bridge": request(paths["directory"], "status"),
    }


def start(directory: Path, *, enable: bool = True) -> None:
    paths = locations(directory)
    if not paths["unit"].is_file() or paths["unit"].is_symlink():
        raise ValueError("Install the service first with service install.")
    if systemctl("is-active", paths["label"], check=False).returncode == 0:
        return
    bridge = request(paths["directory"], "status")
    if bridge["state"] != "stopped":
        raise ValueError(
            "A foreground bridge is running. Stop it before service start."
        )
    if enable:
        systemctl("enable", "--now", paths["label"])
    else:
        systemctl("start", paths["label"])


def disable_autostart(directory: Path) -> None:
    paths = locations(directory)
    if not paths["unit"].is_file():
        return
    systemctl("disable", paths["label"], check=False)


def stop(directory: Path) -> None:
    paths = locations(directory)
    if not paths["unit"].is_file():
        return
    if systemctl("is-active", paths["label"], check=False).returncode != 0:
        return
    systemctl("stop", paths["label"], timeout=40)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if request(paths["directory"], "status")["state"] == "stopped":
            return
        time.sleep(0.2)
    raise ValueError("Service stopped; bridge shutdown is still in progress.")


def uninstall(directory: Path) -> None:
    paths = locations(directory)
    if paths["logs"].is_symlink():
        raise ValueError("Service logs must not use a symbolic link.")
    stop(directory)
    systemctl("disable", paths["label"], check=False)
    paths["unit"].unlink(missing_ok=True)
    systemctl("daemon-reload")
    for name in ("stdout.log", "stderr.log"):
        (paths["logs"] / name).unlink(missing_ok=True)
    # Remove only empty app-owned folders, preserving other service instances
    # and any files the user placed there. Never delete .local/state itself.
    for folder in (paths["logs"], paths["logs"].parent):
        try:
            folder.rmdir()
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):
                raise
