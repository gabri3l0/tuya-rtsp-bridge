"""Show a three-lens camera's existing RTSP feed in one local player."""

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from tuya_rtsp_bridge.display import mpv_status, recovery
from tuya_rtsp_bridge.logging import log_event
from tuya_rtsp_bridge.runtime.status_format import bridge_error_lines

HEARTBEAT_FILTER = "showinfo@tuya_display_watch=checksum=0"
HW_DOWNLOAD_FILTER = "hwdownload,format=yuv420p"
NATIVE_FAILURE_GRACE = 1.0
RECONNECTING_TITLE = "Reconnecting to camera..."
DISPLAY_ERROR_TITLE = "Camera display error"


def layout_filter(fit: str = "fill") -> str:
    """Show the top source large on the left; middle/bottom sources stack right."""
    if fit not in ("fill", "contain"):
        raise ValueError("Display fit must be fill or contain.")
    filters = ["split=3[main][top][bottom]"]
    # Output is 1280x720: the main view is 854x720 and each right view
    # is 426x360. Keep the source crop offsets unchanged; they select views.
    regions = (
        ("main", "m", "0", 854, 720),
        ("top", "t", "ih/3", 426, 360),
        ("bottom", "b", "2*ih/3", 426, 360),
    )
    for source, output, y, width, height in regions:
        aspect = "increase" if fit == "fill" else "decrease"
        sizing = f"scale={width}:{height}:force_original_aspect_ratio={aspect},"
        # Keep the top edge, where the camera embeds its timestamp. Fill mode
        # trims excess height from the bottom rather than cutting off that clock.
        sizing += (
            f"crop={width}:{height}:(iw-ow)/2:0"
            if fit == "fill"
            else f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"
        )
        filters.append(f"[{source}]crop=iw:ih/3:0:{y},{sizing}[{output}]")
    filters.extend(("[t][b]vstack=inputs=2[right]", "[m][right]hstack=inputs=2"))
    return ";".join(filters)


def _base_display_filter(fit: str, layout: str) -> str:
    if layout == "source":
        graph = HEARTBEAT_FILTER
    elif layout == "three":
        graph = layout_filter(fit) + "," + HEARTBEAT_FILTER
    else:
        raise ValueError("Display layout must be three or source.")
    return graph


def display_filter(
    fit: str = "fill",
    layout: str = "three",
    *,
    hwdecode: bool = False,
) -> str:
    """Build ffplay's output filter, keeping a low-cost original-frame option."""
    graph = _base_display_filter(fit, layout)
    # ffplay's DRM hardware frames crash its Vulkan renderer unless they are
    # downloaded to software frames before filters and display.
    return HW_DOWNLOAD_FILTER + "," + graph if hwdecode else graph


def mpv_display_filter(
    fit: str = "fill",
    layout: str = "three",
    *,
    hwdecode: bool = False,
) -> str:
    """Build mpv's lavfi graph without copying frames for source monitoring."""
    graph = _base_display_filter(fit, layout)
    # showinfo only inspects DRM frames, so source layout stays on the GPU.
    # Rearrangement filters need software frames to split, crop and scale.
    if hwdecode and layout == "three":
        return HW_DOWNLOAD_FILTER + "," + graph
    return graph


def _validate_rtsp_url(url: str) -> None:
    try:
        parsed = urlsplit(url)
        valid = (
            parsed.scheme == "rtsp"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and (parsed.port is None or 1 <= parsed.port <= 65535)
            and not any(character.isspace() for character in url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Use the bridge's RTSP URL without embedded credentials.")


def default_player() -> str:
    """Use mpv on Linux for hardware decoding with GPU OpenGL rendering."""
    return "mpv" if sys.platform.startswith("linux") else "ffplay"


def _ffplay_command(
    url: str,
    *,
    fullscreen: bool,
    fit: str,
    layout: str,
    hwdecode: bool,
) -> list[str]:
    executable = shutil.which("ffplay")
    if executable is None:
        raise RuntimeError("ffplay is unavailable. Install FFmpeg with ffplay support.")
    command = [
        executable,
        "-hide_banner",
        "-loglevel",
        "level+info",
        "-nostats",
        "-noautoexit",
        "-rtsp_transport",
        "tcp",
        "-timeout",
        str(recovery.VIDEO_TIMEOUT * 1_000_000),
        "-window_title",
        "Tuya Camera Display",
        "-x",
        "1280",
        "-y",
        "720",
        "-vf",
        # Watch actual frames on the display path. An fps filter duplicates
        # frames across timestamp gaps and can hide a frozen stream.
        display_filter(fit, layout, hwdecode=hwdecode),
    ]
    if hwdecode:
        command.extend(["-hwaccel", "drm"])
    if fullscreen:
        command.append("-fs")
    return [*command, "-i", url]


def _mpv_command(
    url: str,
    *,
    fullscreen: bool,
    fit: str,
    layout: str,
    hwdecode: bool,
) -> list[str]:
    executable = shutil.which("mpv")
    if executable is None:
        raise RuntimeError(
            "mpv is unavailable. Install mpv for Linux display playback."
        )
    command = [
        executable,
        "--no-config",
        "--profile=low-latency",
        "--cache=no",
        "--demuxer-readahead-secs=0",
        "--demuxer-lavf-o=rtsp_transport=tcp",
        f"--hwdec={'auto-safe' if hwdecode else 'no'}",
        "--vo=gpu",
        "--gpu-api=opengl",
        "--gpu-dumb-mode=yes",
        "--force-window=immediate",
        "--geometry=1280x720",
        "--keepaspect-window=no",
        "--osd-font-size=48",
        "--title=Tuya Camera Display",
        # FFmpeg reports showinfo at INFO, which mpv maps to its verbose level.
        # Keep cplayer INFO so a clean remote stream end is distinguishable from
        # a deliberate window close ("Exiting... (End of file)" vs "(Quit)").
        "--msg-level=all=warn,ffmpeg=v,cplayer=info",
        f"--vf=lavfi=[{mpv_display_filter(fit, layout, hwdecode=hwdecode)}]",
    ]
    if fullscreen:
        command.append("--fullscreen")
    return [*command, "--", url]


def player_command(
    url: str,
    *,
    fullscreen: bool = False,
    fit: str = "fill",
    layout: str = "three",
    hwdecode: bool = False,
    backend: str | None = None,
) -> list[str]:
    """Build arguments without a shell, accepting only an explicit RTSP feed."""
    _validate_rtsp_url(url)
    selected = default_player() if backend is None else backend
    if selected == "ffplay":
        return _ffplay_command(
            url,
            fullscreen=fullscreen,
            fit=fit,
            layout=layout,
            hwdecode=hwdecode,
        )
    if selected == "mpv":
        return _mpv_command(
            url,
            fullscreen=fullscreen,
            fit=fit,
            layout=layout,
            hwdecode=hwdecode,
        )
    raise ValueError("Display player must be mpv or ffplay.")


def stop_player(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def mpv_idle_command(command: list[str], socket_path: str) -> list[str]:
    """Keep one mpv window idle across stream attempts via JSON IPC."""
    if "--" in command:
        base = command[: command.index("--")]
    else:
        base = list(command)
    return [*base, "--idle=yes", f"--input-ipc-server={socket_path}"]


def mpv_status_text(
    title: str,
    failure: dict | None = None,
    *,
    attempt: int | None = None,
    delay: float | None = None,
    footer: str | None = None,
    bridge_status: dict | None = None,
) -> str:
    """Build safe multi-line OSD text; never include native player output."""
    lines = [title]
    if failure is not None:
        message = failure.get("message")
        if isinstance(message, str) and message:
            lines.append(message)
        details = []
        category = failure.get("category")
        if isinstance(category, str) and category:
            details.append(f"category: {category}")
        if attempt is not None:
            details.append(f"attempt: {attempt}")
        if delay is not None:
            details.append(f"retry in {delay:g}s")
        if details:
            lines.append(" | ".join(details))
    lines.extend(bridge_error_lines(bridge_status))
    if footer:
        lines.append(footer)
    return "\n".join(lines)


def _current_bridge_status(provider) -> dict | None:
    if provider is None:
        return None
    try:
        result = provider()
    except Exception:
        return None
    return result if isinstance(result, dict) else None


def _reset_attempt(state: dict) -> None:
    with state["lock"]:
        state.update(active=True, started=time.monotonic())
        for key in (
            "first_frame",
            "last_frame",
            "frame_number",
            "failure",
            "failure_at",
        ):
            state.pop(key, None)


def _watch_mpv_attempt(
    process: subprocess.Popen,
    socket_path: str,
    state: dict,
    attempt: int,
) -> dict | None:
    announced = False
    while True:
        if process.poll() is not None:
            return None
        status = recovery.snapshot(state)
        if "first_frame" in status and not announced:
            mpv_status.clear_loading_text(socket_path)
            log_event(
                logging.INFO,
                "camera_display_playing"
                if attempt == 1
                else "camera_display_recovered",
                attempt=attempt,
            )
            announced = True
        reason = recovery.watch(status, time.monotonic())
        failure = status.get("failure")
        if (
            failure is not None
            and failure["retryable"]
            and time.monotonic() - status.get("failure_at", 0) >= NATIVE_FAILURE_GRACE
        ):
            reason = failure
        if reason:
            return reason
        time.sleep(0.25)


def _wait_retry(process: subprocess.Popen, delay: float) -> bool:
    deadline = time.monotonic() + delay
    while True:
        if process.poll() is not None:
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(0.25, remaining))


def _wait_until_closed(process: subprocess.Popen) -> None:
    while process.poll() is None:
        time.sleep(0.25)


def _mpv_attempt_loop(
    url: str,
    process: subprocess.Popen,
    socket_path: str,
    state: dict,
    status_provider=None,
) -> None:
    attempt, failures, previous = 0, 0, None
    while True:
        attempt += 1
        _reset_attempt(state)
        if previous is None:
            text = mpv_status.DEFAULT_LOADING_TEXT
        else:
            text = mpv_status_text(
                RECONNECTING_TITLE,
                previous,
                attempt=attempt,
                bridge_status=_current_bridge_status(status_provider),
            )
        mpv_status.show_loading_text(socket_path, text)
        if process.poll() is not None:
            if process.returncode == 0:
                return
            raise RuntimeError("The camera display player exited unexpectedly.")
        if mpv_status.load_media(socket_path, url):
            observed = _watch_mpv_attempt(process, socket_path, state, attempt)
            if observed is None:
                if process.returncode == 0:
                    return
                raise RuntimeError("The camera display player exited unexpectedly.")
        else:
            if process.poll() is not None:
                if process.returncode == 0:
                    return
                raise RuntimeError("The camera display player exited unexpectedly.")
            observed = recovery.failure(
                "player_setup",
                "Unable to tell mpv to open the camera stream.",
            )
        with state["lock"]:
            state["active"] = False
            healthy = state.get("last_frame", 0) - state.get("first_frame", 0)
        mpv_status.stop_media(socket_path)
        bridge_status = _current_bridge_status(status_provider)
        if not observed["retryable"]:
            text = mpv_status_text(
                DISPLAY_ERROR_TITLE,
                observed,
                attempt=attempt,
                footer="Close this window to stop.",
                bridge_status=bridge_status,
            )
            mpv_status.show_loading_text(socket_path, text)
            _wait_until_closed(process)
            return
        if healthy >= recovery.HEALTHY_SECONDS:
            failures = 0
        failures += 1
        delay = recovery.retry_delay(failures)
        log_event(
            logging.WARNING,
            "camera_display_reconnecting",
            attempt=attempt,
            next_attempt=attempt + 1,
            category=observed["category"],
            retry_delay_seconds=delay,
        )
        text = mpv_status_text(
            RECONNECTING_TITLE,
            observed,
            attempt=attempt,
            delay=delay,
            bridge_status=bridge_status,
        )
        mpv_status.show_loading_text(socket_path, text)
        previous = observed
        if not _wait_retry(process, delay):
            if process.poll() == 0:
                return
            raise RuntimeError("The camera display player exited unexpectedly.")


def play_mpv(url: str, command: list[str], *, status_provider=None) -> None:
    """Keep a single mpv window open and show errors between stream attempts."""
    directory = tempfile.TemporaryDirectory(prefix="tuya-display-")
    socket_path = str(Path(directory.name) / "mpv.sock")
    process = None
    reader = None
    state = {
        "started": time.monotonic(),
        "lock": threading.Lock(),
        "active": False,
    }
    try:
        try:
            process = subprocess.Popen(
                mpv_idle_command(command, socket_path),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError:
            raise RuntimeError("Unable to start mpv. Check its installation.") from None
        reader = threading.Thread(
            target=recovery.collect_status,
            args=(process.stdout, state),
            daemon=True,
        )
        reader.start()
        _mpv_attempt_loop(url, process, socket_path, state, status_provider)
    finally:
        try:
            if process is not None:
                stop_player(process)
            if reader is not None:
                reader.join(timeout=3)
                if reader.is_alive():
                    raise RuntimeError(
                        "Display status reader did not stop; recovery halted."
                    )
            if process is not None and process.stdout is not None:
                process.stdout.close()
        finally:
            directory.cleanup()


def play_attempt(command: list[str], attempt: int) -> dict:
    """Own one child and its status reader; finish cleanup before any retry."""
    try:
        # ffplay writes logs to stderr; merge streams for the status reader.
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError:
        player = os.path.basename(command[0]) if command else "display player"
        raise RuntimeError(
            f"Unable to start {player}. Check its installation."
        ) from None
    state = {"started": time.monotonic(), "lock": threading.Lock()}
    reader = threading.Thread(
        target=recovery.collect_status, args=(process.stdout, state), daemon=True
    )
    reason = None
    announced = False
    try:
        reader.start()
        while True:
            try:
                process.wait(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                pass
            status = recovery.snapshot(state)
            if "first_frame" in status and not announced:
                log_event(
                    logging.INFO,
                    "camera_display_playing"
                    if attempt == 1
                    else "camera_display_recovered",
                    attempt=attempt,
                )
                announced = True
            reason = recovery.watch(status, time.monotonic())
            if reason:
                break
    finally:
        stop_player(process)
        reader.join(timeout=3)
        if reader.is_alive():
            raise RuntimeError("Display status reader did not stop; recovery halted.")
        process.stdout.close()
    status = recovery.snapshot(state)
    return {
        "failure": reason or recovery.exit_failure(status, process.returncode),
        "healthy_seconds": status.get("last_frame", 0) - status.get("first_frame", 0),
    }


def _play_attempts(command: list[str]) -> None:
    attempt, failures = 0, 0
    while True:
        attempt += 1
        result = play_attempt(command, attempt)
        observed = result["failure"]
        if observed is None:
            return  # A clean window close must not open another player.
        if not observed["retryable"]:
            raise RuntimeError(observed["message"])
        if result["healthy_seconds"] >= recovery.HEALTHY_SECONDS:
            failures = 0
        failures += 1
        delay = recovery.retry_delay(failures)
        log_event(
            logging.WARNING,
            "camera_display_reconnecting",
            attempt=attempt,
            next_attempt=attempt + 1,
            category=observed["category"],
            retry_delay_seconds=delay,
        )
        time.sleep(delay)


def play(
    url: str,
    *,
    fullscreen: bool = False,
    fit: str = "fill",
    layout: str = "three",
    hwdecode: bool = False,
    status_provider=None,
) -> None:
    command = player_command(
        url,
        fullscreen=fullscreen,
        fit=fit,
        layout=layout,
        hwdecode=hwdecode,
    )
    if command and os.path.basename(command[0]) == "mpv":
        play_mpv(url, command, status_provider=status_provider)
        return
    _play_attempts(command)
