"""Small launchd adapter; camera streaming stays independent of the OS service."""

import errno
import hashlib
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from tuya_rtsp_bridge.runtime.bridge_control import request


def locations(directory: Path) -> dict:
    if sys.platform != "darwin":
        raise ValueError("Service management currently supports macOS only.")
    directory = directory.expanduser().resolve()
    key = hashlib.sha256(os.fsencode(directory)).hexdigest()[:12]
    label = f"io.github.gabri3l0.tuya-rtsp-bridge.{key}"
    return {
        "directory": directory,
        "label": label,
        "domain": f"gui/{os.getuid()}",
        "target": f"gui/{os.getuid()}/{label}",
        "plist": Path.home() / "Library" / "LaunchAgents" / f"{label}.plist",
        "logs": Path.home() / "Library" / "Logs" / "tuya-rtsp-bridge" / key,
    }


def launchctl(*arguments: str, check: bool = True):
    try:
        result = subprocess.run(
            ["/bin/launchctl", *arguments],
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Unable to communicate with macOS launchd.") from None
    if check and result.returncode:
        raise ValueError(
            "macOS could not change the service. Use your logged-in Mac account "
            "and check service status."
        )
    return result


def loaded(paths: dict) -> bool:
    result = launchctl("print", paths["target"], check=False)
    if result.returncode == 0:
        return True
    # launchctl uses ESRCH for a missing service/domain.
    if result.returncode in (3, 113):
        return False
    raise ValueError("Unable to inspect the Mac user service.")


def configuration(paths: dict, project: Path, uv: str, arguments: list[str]) -> dict:
    """Use explicit paths/environment: launchd does not load shell startup files."""
    return {
        "Label": paths["label"],
        "ProgramArguments": [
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
        ],
        "WorkingDirectory": str(project),
        "EnvironmentVariables": {
            "PATH": os.defpath,
            # Match foreground status/stop socket discovery on macOS.
            "TMPDIR": tempfile.gettempdir(),
            "PYTHONUNBUFFERED": "1",
        },
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 30,
        "ExitTimeOut": 30,
        "Umask": 0o077,
        "StandardOutPath": str(paths["logs"] / "stdout.log"),
        "StandardErrorPath": str(paths["logs"] / "stderr.log"),
    }


def install(directory: Path, arguments: list[str]) -> None:
    paths = locations(directory)
    if paths["plist"].exists() or paths["plist"].is_symlink():
        raise ValueError(
            "Service is already installed. Uninstall it before replacing it."
        )
    uv = shutil.which("uv")
    project = Path(__file__).resolve().parents[3]
    if uv is None or not (project / "pyproject.toml").is_file():
        raise ValueError("Install the service from the uv project checkout.")
    python = project / ".venv" / "bin" / "python"
    if not python.is_file():
        raise ValueError("Prepare the environment with uv sync --locked --extra media.")
    result = subprocess.run(
        [str(python), "-c", "import gi"], capture_output=True, timeout=10
    )
    if result.returncode:
        raise ValueError(
            "Prepare media dependencies with uv sync --locked --extra media."
        )
    content = plistlib.dumps(configuration(paths, project, uv, arguments))
    paths["plist"].parent.mkdir(mode=0o700, parents=True, exist_ok=True)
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
    # Exclusive creation preserves any existing configuration on a repeated install.
    fd = os.open(paths["plist"], os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(content)


def status(directory: Path) -> dict:
    paths = locations(directory)
    return {
        "installed": paths["plist"].is_file(),
        "loaded": loaded(paths),
        "bridge": request(paths["directory"], "status"),
    }


def start(directory: Path) -> None:
    paths = locations(directory)
    if not paths["plist"].is_file() or paths["plist"].is_symlink():
        raise ValueError("Install the service first with service install.")
    is_loaded = loaded(paths)
    bridge = request(paths["directory"], "status")
    if bridge["state"] != "stopped":
        if not is_loaded:
            raise ValueError(
                "A foreground bridge is running. Stop it before service start."
            )
        return
    if is_loaded:
        launchctl("kickstart", paths["target"])
    else:
        launchctl("bootstrap", paths["domain"], str(paths["plist"]))


def stop(directory: Path) -> None:
    paths = locations(directory)
    if not loaded(paths):
        return  # Never stop an unrelated foreground bridge.
    launchctl("bootout", paths["target"])
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if request(paths["directory"], "status")["state"] == "stopped":
            return
        time.sleep(0.2)
    raise ValueError("Service unloaded; bridge shutdown is still in progress.")


def uninstall(directory: Path) -> None:
    paths = locations(directory)
    if paths["logs"].is_symlink():
        raise ValueError("Service logs must not use a symbolic link.")
    stop(directory)
    paths["plist"].unlink(missing_ok=True)
    for name in ("stdout.log", "stderr.log"):
        (paths["logs"] / name).unlink(missing_ok=True)
    # Remove only empty app-owned folders, preserving other service instances
    # and any files the user placed there. Never delete Library/Logs itself.
    for folder in (paths["logs"], paths["logs"].parent):
        try:
            folder.rmdir()
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):
                raise
