"""Retry policy and cancellation helpers; no connection ownership or credentials."""

import asyncio
import random

from tuya_rtsp_bridge.cloud.tuya_http import TuyaRequestError
from tuya_rtsp_bridge.streaming.stream_diagnostics import first_failure

VIDEO_STALL_SECONDS = 5
HEALTHY_SECONDS = 60
RECOVERABLE = {
    "http_network",
    "http_timeout",
    "mqtt_failure",
    "mqtt_timeout",
    "peer_state",
    "dtls_closed",
    "dtls_failed",
    "data_channel_closed",
    "data_channel_error",
    "remote_disconnect",
    "webrtc_timeout",
    "callback_queue_overflow",
    "peer_queue_overflow",
    "packet_timeout",
    "video_timeout",
    "video_stall",
}


def classify_failure(progress: dict, error: Exception) -> dict:
    rtsp = progress.get("rtsp", {})
    failed = rtsp.get("failure")
    components = [progress.get(name, {}) for name in ("peer", "transport")]
    if progress.get("cleanup_failed") or any(
        component.get("cleanup_failed")
        or component.get("runtime", {}).get("cleanup_failed")
        for component in components
    ):
        return {"category": "cleanup_failure", "retryable": False}
    if failed is not None and failed.done():
        return {
            "category": rtsp.get("failure_category", "rtsp_failure"),
            "retryable": False,
        }
    if isinstance(error, TuyaRequestError):
        return {"category": error.category, "retryable": error.retryable}
    category = first_failure(progress) or progress["stage"]
    retryable = isinstance(error, RuntimeError) and category in RECOVERABLE
    return {"category": category, "retryable": retryable}


def retry_delay(failures: int) -> float:
    base = min(30, 2 ** min(max(0, failures - 1), 5))
    return round(min(30, base * random.uniform(0.8, 1.2)), 2)


async def while_rtsp_available(operation, rtsp: dict | None):
    """Watch persistent RTSP failure even during HTTP setup and retry backoff."""
    if rtsp is None:
        return await operation
    task = asyncio.create_task(operation)
    try:
        await asyncio.wait((task, rtsp["failure"]), return_when=asyncio.FIRST_COMPLETED)
        if rtsp["failure"].done():
            raise RuntimeError("RTSP server is unavailable.")
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        elif not task.cancelled():
            # Consume errors if RTSP failure/cancellation won the race.
            task.exception()
