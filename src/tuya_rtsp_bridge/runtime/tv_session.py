"""Linux HDMI-CEC watcher for on-demand bridge and display sessions."""

import logging
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from tuya_rtsp_bridge.display import mpv_status
from tuya_rtsp_bridge.logging import log_event
from tuya_rtsp_bridge.runtime import linux_service
from tuya_rtsp_bridge.runtime.bridge_control import request
from tuya_rtsp_bridge.runtime.status_format import bridge_error_lines

DEFAULT_DEVICE = "/dev/cec0"
DEFAULT_PHYSICAL_ADDRESS = "1.0.0.0"
DEFAULT_OSD_NAME = "Raspberry Pi"
LOADING_STARTING = "Starting camera..."
LOADING_CONNECTING = "Connecting to camera..."
LOADING_RECONNECTING = "Reconnecting to camera..."
LOADING_VIDEO = "Starting video..."


def cec_ctl() -> str:
    executable = shutil.which("cec-ctl")
    if executable is None:
        raise ValueError("cec-ctl is unavailable. Install v4l-utils first.")
    return executable


def configure_playback(device: str, osd_name: str = DEFAULT_OSD_NAME) -> None:
    """Register the Pi as a CEC playback device before monitoring the bus."""
    command = [
        cec_ctl(),
        "-d",
        str(device),
        "--playback",
        "--osd-name",
        osd_name,
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("CEC playback setup timed out.") from None
    if result.returncode:
        raise ValueError("CEC playback setup failed. Check the HDMI-CEC adapter.")


def monitor_command(device: str) -> list[str]:
    return [cec_ctl(), "-d", str(device), "--monitor"]


def parse_cec_line(
    raw: str,
    block: str | None,
    physical_address: str = DEFAULT_PHYSICAL_ADDRESS,
) -> tuple[str | None, str | None]:
    """Parse one cec-ctl monitor line into a start/stop transition."""
    line = raw.strip()
    if not line:
        return block, None
    if line.startswith(("Received ", "Transmitted ", "Event:", "Initial Event:")):
        block = None
    if "ROUTING_CHANGE" in line:
        return "routing", None
    if "SET_STREAM_PATH" in line:
        return "stream_path", None
    if "REPORT_POWER_STATUS" in line or "GIVE_DEVICE_POWER_STATUS" in line:
        return "power", None
    if "State Change:" in line:
        if "pa: f.f.f.f" in line.lower():
            return None, "stop"
        return None, None
    wanted = physical_address.strip().lower()
    if block == "routing" and line.lower().startswith("new-phys-addr:"):
        address = line.split(":", 1)[1].strip().lower()
        return None, "start" if address == wanted else "stop"
    if block == "stream_path" and line.lower().startswith("phys-addr:"):
        address = line.split(":", 1)[1].strip().lower()
        return None, "start" if address == wanted else "stop"
    if block == "power" and line.lower().startswith("pwr-state:"):
        state = line.split(":", 1)[1].strip().lower().split()[0]
        return None, "stop" if state == "standby" else None
    return block, None


def cec_events(lines, physical_address: str = DEFAULT_PHYSICAL_ADDRESS):
    block = None
    for line in lines:
        block, event = parse_cec_line(line, block, physical_address)
        if event:
            yield event


def select_hd_url(urls: list[str]) -> str:
    for url in urls:
        if urlsplit(url).path.rstrip("/").endswith("/hd"):
            return url
    if urls:
        return urls[-1]
    raise ValueError("The bridge did not report an RTSP URL.")


def display_command(
    directory: Path,
    url: str,
    *,
    layout: str = "source",
    fit: str = "fill",
    hwdecode: bool = True,
    fullscreen: bool = False,
) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "tuya_rtsp_bridge",
        "--data-dir",
        str(directory),
        "display",
        url,
        "--layout",
        layout,
        "--fit",
        fit,
    ]
    if hwdecode:
        command.append("--hwdecode")
    if fullscreen:
        command.append("--fullscreen")
    return command


def display_environment(base: dict[str, str] | None = None) -> dict[str, str]:
    """Supply the Wayland socket when the daemon starts outside labwc."""
    env = dict(os.environ if base is None else base)
    runtime = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    env.setdefault("XDG_RUNTIME_DIR", str(runtime))
    if not env.get("WAYLAND_DISPLAY"):
        sockets = sorted(
            path
            for path in runtime.glob("wayland-*")
            if path.exists() and not path.name.endswith(".lock")
        )
        if sockets:
            env["WAYLAND_DISPLAY"] = sockets[0].name
    return env


def loading_message(state: str | None, status: dict | None = None) -> str:
    if state == "connecting":
        title = LOADING_CONNECTING
    elif state == "reconnecting":
        title = LOADING_RECONNECTING
    else:
        title = LOADING_STARTING
    return "\n".join([title, *bridge_error_lines(status)])


def start_loading_screen(fullscreen: bool) -> mpv_status.StatusScreen | None:
    try:
        return mpv_status.StatusScreen(
            fullscreen=fullscreen,
            env=display_environment(),
        ).start()
    except (OSError, RuntimeError) as exc:
        log_event(
            logging.WARNING,
            "tv_loading_screen_failed",
            error_type=type(exc).__name__,
        )
        return None


def launch_display(
    directory: Path,
    url: str,
    *,
    layout: str,
    fit: str,
    hwdecode: bool,
    fullscreen: bool,
) -> subprocess.Popen:
    command = display_command(
        directory,
        url,
        layout=layout,
        fit=fit,
        hwdecode=hwdecode,
        fullscreen=fullscreen,
    )
    try:
        return subprocess.Popen(
            command,
            env=display_environment(),
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        raise RuntimeError("Unable to start the local display.") from None


def stop_display(process: subprocess.Popen | None, timeout: float = 5.0) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    except OSError:
        pass


def _safe_service_stop(directory: Path) -> None:
    try:
        linux_service.stop(directory)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log_event(
            logging.WARNING,
            "tv_bridge_stop_failed",
            error_type=type(exc).__name__,
        )


def watch(
    directory: Path,
    *,
    device: str = DEFAULT_DEVICE,
    physical_address: str = DEFAULT_PHYSICAL_ADDRESS,
    osd_name: str = DEFAULT_OSD_NAME,
    layout: str = "source",
    fit: str = "fill",
    hwdecode: bool = True,
    fullscreen: bool = False,
    startup_timeout: float = 60.0,
    display_stop_timeout: float = 5.0,
) -> None:
    """Start the bridge/display on the Pi's CEC input and stop when hidden."""
    if not sys.platform.startswith("linux"):
        raise ValueError("TV input watching is supported on Linux only.")
    paths = linux_service.locations(directory)
    if not paths["unit"].is_file() or paths["unit"].is_symlink():
        raise ValueError("Install the bridge service first with service install.")
    executable = cec_ctl()
    # A previous boot/manual start must not keep streaming before the TV asks.
    _safe_service_stop(paths["directory"])
    try:
        configure_playback(device, osd_name)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log_event(
            logging.WARNING,
            "tv_cec_setup_failed",
            error_type=type(exc).__name__,
        )
    try:
        monitor = subprocess.Popen(
            monitor_command(device),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
    except OSError:
        raise RuntimeError("Unable to start cec-ctl in monitor mode.") from None

    events: queue.Queue = queue.Queue()

    def read_monitor() -> None:
        try:
            for line in monitor.stdout:
                events.put(line)
        finally:
            events.put(None)

    reader = threading.Thread(target=read_monitor, daemon=True)
    reader.start()
    stop_requested = threading.Event()

    def request_stop(_signum, _frame) -> None:
        stop_requested.set()

    previous_handlers = {}
    if threading.current_thread() is threading.main_thread():
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.getsignal(signum)
            signal.signal(signum, request_stop)

    desired = False
    service_started = False
    display = None
    loading = None
    loading_text = None
    start_deadline = 0.0
    startup_timed_out = False
    session_error = False
    block = None
    monitor_ended = False
    monitor_code = None

    def set_loading(text: str) -> None:
        nonlocal loading_text
        if loading is not None and text != loading_text:
            loading_text = text
            loading.show(text)

    def stop_loading() -> None:
        nonlocal loading, loading_text
        if loading is not None:
            loading.stop()
            loading = None
            loading_text = None

    def show_session_error(text: str, *, stop_bridge: bool = False) -> None:
        nonlocal loading, loading_text, session_error, service_started
        if loading is None:
            loading = start_loading_screen(fullscreen)
            loading_text = None
        if loading is not None:
            loading_text = text
            loading.show(text)
        session_error = True
        if stop_bridge and service_started:
            _safe_service_stop(paths["directory"])
            service_started = False

    try:
        while not stop_requested.is_set():
            try:
                line = events.get(timeout=0.25)
            except queue.Empty:
                line = ""
            if line is None:
                monitor_ended = True
                monitor_code = monitor.poll()
                if monitor_code is None:
                    try:
                        monitor_code = monitor.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        monitor_code = -1
                break
            if line:
                block, event = parse_cec_line(line, block, physical_address)
                if event == "start" and not desired:
                    desired = True
                    session_error = False
                    startup_timed_out = False
                    log_event(logging.INFO, "tv_input_active")
                    loading = start_loading_screen(fullscreen)
                    set_loading(LOADING_STARTING)
                elif event == "stop":
                    if desired or display is not None or service_started:
                        log_event(logging.INFO, "tv_input_inactive")
                    desired = False

            if desired:
                if display is None and not service_started and not session_error:
                    try:
                        linux_service.start(paths["directory"], enable=False)
                    except (
                        OSError,
                        ValueError,
                        subprocess.SubprocessError,
                    ) as exc:
                        log_event(
                            logging.ERROR,
                            "tv_bridge_start_failed",
                            error_type=type(exc).__name__,
                        )
                        show_session_error(
                            "Unable to start the bridge service.\n"
                            "Check the service installation and logs."
                        )
                    else:
                        service_started = True
                        start_deadline = time.monotonic() + startup_timeout
                        startup_timed_out = False
                if desired and display is None and not session_error:
                    try:
                        status = request(paths["directory"], "status")
                    except (OSError, ValueError) as exc:
                        log_event(
                            logging.WARNING,
                            "tv_bridge_status_failed",
                            error_type=type(exc).__name__,
                        )
                        status = {"state": "unavailable", "urls": []}
                    if status.get("state") == "streaming":
                        set_loading(LOADING_VIDEO)
                        stop_loading()
                        try:
                            url = select_hd_url(status.get("urls", []))
                            display = launch_display(
                                paths["directory"],
                                url,
                                layout=layout,
                                fit=fit,
                                hwdecode=hwdecode,
                                fullscreen=fullscreen,
                            )
                        except (OSError, ValueError, RuntimeError) as exc:
                            log_event(
                                logging.ERROR,
                                "tv_display_start_failed",
                                error_type=type(exc).__name__,
                            )
                            show_session_error(
                                "Unable to start the local display.\n"
                                "Check mpv and the bridge logs.",
                                stop_bridge=True,
                            )
                        else:
                            log_event(logging.INFO, "tv_display_started")
                    else:
                        if not startup_timed_out and time.monotonic() >= start_deadline:
                            log_event(logging.ERROR, "tv_bridge_start_timeout")
                            startup_timed_out = True
                        text = loading_message(status.get("state"), status)
                        if startup_timed_out:
                            text += "\nCamera unavailable. Still retrying..."
                        set_loading(text)
                if display is not None and desired:
                    code = display.poll()
                    if code is not None:
                        log_event(
                            logging.INFO if code == 0 else logging.WARNING,
                            "tv_display_exited",
                            exit_code=code,
                        )
                        display = None
                        if code == 0:
                            desired = False
                        else:
                            show_session_error(
                                "Camera display stopped unexpectedly.\n"
                                f"Exit code: {code}",
                                stop_bridge=True,
                            )
            else:
                stop_loading()
                if display is not None:
                    stop_display(display, timeout=display_stop_timeout)
                    display = None
                    log_event(logging.INFO, "tv_display_stopped")
                if service_started:
                    _safe_service_stop(paths["directory"])
                    service_started = False
                    log_event(logging.INFO, "tv_session_stopped")
    finally:
        stop_loading()
        if display is not None:
            stop_display(display, timeout=display_stop_timeout)
        if service_started:
            _safe_service_stop(paths["directory"])
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
        if monitor.poll() is None:
            try:
                monitor.terminate()
                monitor.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                monitor.kill()
                monitor.wait()
        if monitor_code is None:
            monitor_code = monitor.poll()
        reader.join(timeout=3)
        if monitor.stdout is not None:
            monitor.stdout.close()
    if monitor_ended and not stop_requested.is_set():
        if monitor_code:
            raise ValueError(
                "CEC monitor exited with an error. For monitor mode grant "
                "CAP_NET_ADMIN to cec-ctl (sudo setcap cap_net_admin+ep "
                f"{executable}) and check {device}."
            )
        raise RuntimeError("CEC monitor stopped unexpectedly.")
