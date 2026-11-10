"""Show a three-lens camera's existing RTSP feed in one local player."""

import shutil
import subprocess
import threading
from urllib.parse import urlsplit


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
        sizing += (
            f"crop={width}:{height}:(iw-ow)/2:(ih-oh)/2"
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
        "error",
        "-rtsp_transport",
        "tcp",
        "-window_title",
        "Tuya Camera Display",
        "-x",
        "1280",
        "-y",
        "720",
        "-vf",
        layout_filter(fit),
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


def collect_errors(stream, result: dict) -> None:
    """Drain bounded chunks; retain fixed hints rather than raw native output."""
    hints = (
        (
            ("404 not found", "server returned 404"),
            "RTSP endpoint not found. Copy the exact HD URL printed by the bridge.",
        ),
        (
            ("connection refused",),
            "RTSP connection refused. Start the bridge and use its printed HD URL.",
        ),
        (
            ("401 unauthorized", "403 forbidden"),
            "The RTSP server rejected access to this endpoint.",
        ),
        (
            ("no such filter", "error initializing filter", "option not found"),
            "FFmpeg could not create the display layout. Check its filter support.",
        ),
        (
            ("failed to initialize", "could not initialize"),
            "The player could not initialize video or audio output.",
        ),
        (
            ("error opening input", "failed to open file", "error opening filters"),
            "The player could not open the stream or layout. "
            "Check the HD URL and FFmpeg.",
        ),
    )
    while chunk := stream.readline(4096):
        text = chunk.decode("utf-8", errors="replace").lower()
        for patterns, hint in hints:
            if any(pattern in text for pattern in patterns):
                result.setdefault("error", hint)
                break


def play(url: str, *, fullscreen: bool = False, fit: str = "fill") -> None:
    command = player_command(url, fullscreen=fullscreen, fit=fit)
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
    errors = {}
    reader = threading.Thread(
        target=collect_errors, args=(process.stderr, errors), daemon=True
    )
    try:
        reader.start()
        code = process.wait()
    finally:
        stop_player(process)
        reader.join(timeout=3)
        if not reader.is_alive():
            process.stderr.close()
    if errors.get("error"):
        raise RuntimeError(errors["error"])
    if code:
        raise RuntimeError(
            "Display playback failed. Check that the bridge is running, its RTSP URL "
            "is correct, and FFmpeg supports HEVC decoding and the layout filters."
        )
