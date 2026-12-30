"""Small player recovery policy and private, bounded native status parsing."""

import random
import re
import time

STARTUP_TIMEOUT = 30
VIDEO_TIMEOUT = 15
HEALTHY_SECONDS = 60
HEARTBEAT_TAG = "showinfo@tuya_display_watch"
FRAME_NUMBER = re.compile(r"\bn:\s*(\d+)\s+pts:")


def retry_delay(failures: int) -> float:
    base = min(30, 2 ** min(max(0, failures - 1), 5))
    return round(min(30, base * random.uniform(0.8, 1.2)), 2)


def failure(category: str, message: str, *, retryable: bool = True) -> dict:
    return {"category": category, "message": message, "retryable": retryable}


def native_failure(text: str) -> dict | None:
    """Recognize fixed hints; never return the native text or stream address."""
    fatal = (
        (
            ("404 not found", "server returned 404"),
            "endpoint_not_found",
            "RTSP endpoint not found. Copy the exact HD URL printed by the bridge.",
        ),
        (
            ("401 unauthorized", "403 forbidden"),
            "access_rejected",
            "The RTSP server rejected access to this endpoint.",
        ),
        (
            (
                "no such filter",
                "error initializing filter",
                "option not found",
                "error opening filters",
                "failed to configure output pad",
                "parsing the filter graph failed",
                "failed to configure the filter graph",
                "filter not found or failed to allocate",
                "could not initialize filter pads",
            ),
            "layout_error",
            "FFmpeg could not create the display layout. Check its filter support.",
        ),
        (
            (
                "failed to initialize",
                "could not initialize",
                "failed to create window",
                "error opening/initializing",
                "failed to open codec",
                "decoder not found",
            ),
            "player_setup",
            "The player could not initialize decoding, video or audio output.",
        ),
    )
    for patterns, category, message in fatal:
        if any(pattern in text for pattern in patterns):
            return failure(category, message, retryable=False)
    if any(
        pattern in text
        for pattern in (
            "connection refused",
            "connection reset",
            "connection timed out",
            "operation timed out",
            "network is unreachable",
            "no route to host",
            "broken pipe",
            "input/output error",
            "end of file",
            "server returned 5",
            "error opening input",
            "failed to open file",
            "failed to open rtsp://",
            "failed to recognize file format",
            "failed to resolve hostname",
        )
    ):
        return failure("stream_unavailable", "RTSP playback was interrupted.")
    return None


def collect_status(stream, state: dict) -> None:
    """Drain bounded chunks, retaining only progress times and safe failure hints."""
    while chunk := stream.readline(4096):
        text = chunk.decode("utf-8", errors="replace")
        number = FRAME_NUMBER.search(text) if HEARTBEAT_TAG in text else None
        with state["lock"]:
            if not state.get("active", True):
                continue
            if number is not None and number[1] != state.get("frame_number"):
                now = time.monotonic()
                state.setdefault("first_frame", now)
                state.update(last_frame=now, frame_number=number[1])
                previous = state.get("failure")
                if previous and previous["retryable"]:
                    state.pop("failure")
                    state.pop("failure_at", None)
            # ffplay prefixes levels, while mpv terminal errors have no level
            # tag. Match fixed failure hints on every line and never keep text.
            observed = native_failure(text.lower())
            previous = state.get("failure")
            if observed and (previous is None or previous["retryable"]):
                state["failure"] = observed
                state["failure_at"] = time.monotonic()


def snapshot(state: dict) -> dict:
    with state["lock"]:
        return {key: value for key, value in state.items() if key != "lock"}


def watch(state: dict, now: float) -> dict | None:
    observed = state.get("failure")
    if observed and not observed["retryable"]:
        return observed
    if "last_frame" not in state:
        if now - state["started"] >= STARTUP_TIMEOUT:
            return failure("startup_timeout", "No camera video arrived during startup.")
    elif now - state["last_frame"] >= VIDEO_TIMEOUT:
        return failure("video_stall", "Camera display video stopped advancing.")
    return None


def exit_failure(state: dict, code: int) -> dict | None:
    observed = state.get("failure")
    if observed:
        return observed
    # A replacement player can exit successfully while RTSP is still recovering.
    # Only interpret a clean exit as a window close after video actually arrived.
    if code == 0 and "first_frame" in state:
        return None
    if "first_frame" not in state:
        return failure(
            "startup_exit", "The camera display exited before video arrived."
        )
    return failure("player_exit", "The camera display player exited unexpectedly.")
