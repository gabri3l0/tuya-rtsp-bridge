"""Tuya fmp4Stream control handshake; binary media interpretation is separate."""

import asyncio
import json
import math

from tuya_rtsp_bridge.media.webrtc import webrtc_peer

MAX_CONTROL_BYTES = 65_536


def control_message(kind: str, message: str = "") -> bytes:
    return json.dumps({"type": kind, "msg": message}, separators=(",", ":")).encode()


def reply_to(text: str) -> tuple[bytes | None, dict | None]:
    """Parse known camera text replies without retaining raw control payloads."""
    if not isinstance(text, str):
        raise ValueError("Invalid HEVC control message size or type.")
    try:
        if len(text.encode("utf-8")) > MAX_CONTROL_BYTES:
            raise ValueError
        outer = json.loads(text)
        if not isinstance(outer, dict) or not isinstance(outer.get("type"), str):
            raise ValueError
        kind = outer["type"]
        if kind not in ("codec", "recv"):
            return None, None
        if not isinstance(outer.get("msg"), str):
            raise ValueError
        if kind == "codec":
            return control_message("start", "frame"), None
        metadata = json.loads(outer["msg"])
        streams = {}
        for media in ("video", "audio"):
            ssrc = metadata[media]["ssrc"]
            if type(ssrc) is not int or not 0 <= ssrc <= 0xFFFFFFFF:
                raise ValueError
            streams[media + "_ssrc"] = ssrc
        if streams["video_ssrc"] == streams["audio_ssrc"]:
            raise ValueError
        return control_message("complete"), streams
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise ValueError("Invalid HEVC camera control reply.") from None


async def _next_event(connection: dict):
    future = asyncio.create_task(connection["events"].get())
    failure = connection["failure"]
    try:
        await asyncio.wait((future, failure), return_when=asyncio.FIRST_COMPLETED)
        if failure.done():
            raise RuntimeError("WebRTC failed during the HEVC handshake.")
        return future.result()
    finally:
        if not future.done():
            future.cancel()
            await asyncio.gather(future, return_exceptions=True)


async def handshake(connection: dict, *, timeout: float = 10) -> dict:
    """Request media metadata, acknowledge it, and return validated SSRCs."""
    if (
        not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError("HEVC handshake timeout must be positive and finite.")
    opened = False
    try:
        async with asyncio.timeout(timeout):
            while True:
                event = await _next_event(connection)
                if event["type"] == "channel-open" and not opened:
                    await webrtc_peer.send_binary(
                        connection["peer"], control_message("codec")
                    )
                    opened = True
                elif event["type"] == "text" and opened:
                    response, streams = reply_to(event["data"])
                    if response is not None:
                        await webrtc_peer.send_binary(connection["peer"], response)
                    if streams is not None:
                        return (
                            streams  # Only ready after complete was sent successfully.
                        )
                elif event["type"] == "error":
                    raise RuntimeError(
                        "WebRTC data channel failed during the HEVC handshake."
                    )
                # Ignore unknown controls and media until valid SSRC metadata arrives.
    except TimeoutError:
        raise RuntimeError("HEVC data-channel handshake timed out.") from None
