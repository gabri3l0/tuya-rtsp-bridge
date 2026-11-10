"""Show a three-lens camera's existing RTSP feed in one local player."""

import logging
import shutil
import subprocess
import threading
import time
from urllib.parse import urlsplit

from tuya_rtsp_bridge.display import recovery
from tuya_rtsp_bridge.logging import log_event


def layout_filter(fit: str = "fill") -> str:
    """Top source -> large bottom; middle/bottom sources -> upper left/right."""
    if fit not in ("fill", "contain"):
        raise ValueError("Display fit must be fill or contain.")
    filters = ["format=rgba,split=3[main][left][right]"]
    # Each tuple ends with output width, height in pixels. To change the split,
    # keep both side heights equal and main height + one side height = 720.
    # Example: 360/360 is 50/50; main=480 and sides=240 is two-thirds/one-third.
    # Leave the crop offsets ("0", "ih/3", "2*ih/3") unchanged: they select views.
    regions = (
        ("main", "m", "0", 1280, 360),
        ("left", "l", "ih/3", 640, 360),
        ("right", "r", "2*ih/3", 640, 360),
    )
    for source, output, y, width, height in regions:
        aspect = "increase" if fit == "fill" else "decrease"
        sizing = (
            f"scale={width}:{height}:force_original_aspect_ratio={aspect}:reset_sar=1,"
        )
        # Keep the top edge, where the camera embeds its timestamp. Fill mode
        # trims excess height from the bottom rather than cutting off that clock.
        sizing += (
            f"crop={width}:{height}:(iw-ow)/2:0"
            if fit == "fill"
            else f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"
        )
        filters.append(f"[{source}]crop=iw:ih/3:0:{y},{sizing}[{output}]")
    filters.extend(("[l][r]hstack=inputs=2[top]", "[top][m]vstack=inputs=2"))
    return ";".join(filters)


def player_command(
    url: str, *, fullscreen: bool = False, fit: str = "fill"
) -> list[str]:
    """Build arguments without a shell, accepting only an explicit RTSP feed."""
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
        layout_filter(fit) + ",showinfo@tuya_display_watch=checksum=0",
    ]
    if fullscreen:
        command.append("-fs")
    return [*command, "-i", url]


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
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError:
        raise RuntimeError(
            "Unable to start ffplay. Check the FFmpeg installation."
        ) from None
    state = {"started": time.monotonic(), "lock": threading.Lock()}
    reader = threading.Thread(
        target=recovery.collect_status, args=(process.stderr, state), daemon=True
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
        process.stderr.close()
    status = recovery.snapshot(state)
    return {
        "failure": reason or recovery.exit_failure(status, process.returncode),
        "healthy_seconds": status.get("last_frame", 0) - status.get("first_frame", 0),
    }


def play(url: str, *, fullscreen: bool = False, fit: str = "fill") -> None:
    command = player_command(url, fullscreen=fullscreen, fit=fit)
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
