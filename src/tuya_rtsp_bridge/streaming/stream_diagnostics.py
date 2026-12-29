"""Low-volume connection diagnostics with no protocol or account contents."""

import asyncio
import logging
import time

from tuya_rtsp_bridge.logging import log_event


def new_traffic() -> dict:
    """Create cumulative RTC media download counters for one bridge process."""
    return {"started": None, "video_bytes": 0, "audio_bytes": 0}


def packet_received(progress: dict, kind: str, size: int = 0) -> None:
    now = time.monotonic()
    previous = progress["last"].get(kind)
    if kind == "audio" and previous is not None:
        progress["max_audio_gap"] = max(progress["max_audio_gap"], now - previous)
    progress["last"][kind] = now
    progress["counts"][kind] += 1
    traffic = progress.get("traffic")
    if traffic is not None and size > 0:
        if traffic["started"] is None:
            traffic["started"] = now
        traffic[kind + "_bytes"] += size


def traffic_snapshot(traffic: dict, *, now: float | None = None) -> dict:
    """Summarize RTC download totals and average rate without exposing raw time."""
    now = time.monotonic() if now is None else now
    video = max(0, int(traffic.get("video_bytes", 0)))
    audio = max(0, int(traffic.get("audio_bytes", 0)))
    total = video + audio
    started = traffic.get("started")
    elapsed = max(0.0, now - started) if started is not None else 0.0
    average = total * 8 / elapsed if elapsed > 0 else 0.0
    return {
        "total_bytes": total,
        "video_bytes": video,
        "audio_bytes": audio,
        "elapsed_seconds": round(elapsed, 3),
        "average_bps": round(average, 1),
    }


def snapshot(progress: dict) -> dict:
    now = time.monotonic()
    connection = progress.get("connection", {})
    counters = connection.get("packet_counts", {})
    fields = {
        "attempt": progress.get("attempt"),
        "elapsed_ms": round((now - progress["started"]) * 1000),
        "max_audio_receive_gap_ms": round(progress["max_audio_gap"] * 1000),
        "malformed": counters.get("malformed", 0),
        "unmatched": counters.get("unmatched", 0),
    }
    for kind in ("audio", "video"):
        fields[kind + "_packets"] = progress["counts"][kind]
        last = progress["last"].get(kind)
        fields[kind + "_idle_ms"] = (
            round((now - last) * 1000) if last is not None else None
        )
    for name, state in (("media", connection), ("peer", progress.get("peer", {}))):
        queue = state.get("events")
        fields[name + "_queue_size"] = queue.qsize() if queue is not None else 0
    transport = progress.get("transport", {})
    fields["mqtt_queue_size"] = sum(
        item["queue"].qsize() for item in transport.get("sessions", {}).values()
    )
    rtsp = progress.get("rtsp", {})
    lock = rtsp.get("lock")
    if lock is not None:
        with lock:
            fields["rtsp_viewers"] = len(rtsp["clients"])
    return fields


async def periodic_summary(progress: dict, *, interval: float = 10) -> None:
    while True:
        await asyncio.sleep(interval)
        log_event(logging.DEBUG, "camera_packet_summary", **snapshot(progress))
        progress["max_audio_gap"] = 0.0


def first_failure(progress: dict) -> str | None:
    states = [progress.get(name, {}) for name in ("peer", "transport", "rtsp")]
    failures = [state for state in states if "failure_category" in state]
    return (
        min(failures, key=lambda state: state["failure_at"])["failure_category"]
        if failures
        else None
    )


def terminal_summary(
    progress: dict,
    outcome: str,
    stage: str,
    error=None,
    *,
    event: str = "camera_stream_ended",
    level: int | None = None,
    category: str | None = None,
) -> None:
    category = category or first_failure(progress)
    if outcome == "failed" and category is None:
        category = stage
    log_event(
        level
        if level is not None
        else logging.ERROR
        if outcome == "failed"
        else logging.INFO,
        event,
        outcome=outcome,
        category=category,
        stage=stage,
        shutdown_requested=outcome != "failed",
        error_type=type(error).__name__ if error is not None else None,
        **snapshot(progress),
    )
