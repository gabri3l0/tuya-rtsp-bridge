"""Show a three-lens camera's existing RTSP feed in one local player."""

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from tuya_rtsp_bridge.display import recovery
from tuya_rtsp_bridge.logging import log_event

HEARTBEAT_FILTER = "showinfo@tuya_display_watch=checksum=0"
HW_DOWNLOAD_FILTER = "hwdownload,format=yuv420p"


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
        "--geometry=1280x720",
        "--keepaspect-window=no",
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


def play_attempt(command: list[str], attempt: int) -> dict:
    """Own one child and its status reader; finish cleanup before any retry."""
    try:
        # mpv writes terminal logs to stdout while ffplay uses stderr; merge both.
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


def play(
    url: str,
    *,
    fullscreen: bool = False,
    fit: str = "fill",
    layout: str = "three",
    hwdecode: bool = False,
) -> None:
    command = player_command(
        url,
        fullscreen=fullscreen,
        fit=fit,
        layout=layout,
        hwdecode=hwdecode,
    )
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
