"""Shared RTP parsing, SSRC routing, payload normalization, and packet delivery."""

import asyncio
import math
import struct

from tuya_rtsp_bridge.media.audio import swap_pcm_samples
from tuya_rtsp_bridge.signaling.messages import MAX_MESSAGE_BYTES


def parse_rtp(data: bytes) -> dict:
    """Validate RTP v2 including CSRCs, header extensions, and padding."""
    if not isinstance(data, bytes) or not 12 <= len(data) <= MAX_MESSAGE_BYTES:
        raise ValueError("Invalid RTP packet size or type.")
    first, second, sequence, timestamp, ssrc = struct.unpack_from("!BBHII", data)
    if first >> 6 != 2:
        raise ValueError("Unsupported RTP version.")
    offset = 12 + (first & 15) * 4
    if offset > len(data):
        raise ValueError("Truncated RTP source list.")
    if first & 0x10:
        if offset + 4 > len(data):
            raise ValueError("Truncated RTP extension header.")
        words = struct.unpack_from("!H", data, offset + 2)[0]
        offset += 4 + words * 4
        if offset > len(data):
            raise ValueError("Truncated RTP extension data.")
    end = len(data)
    if first & 0x20:
        padding = data[-1]
        if not padding or padding > end - offset:
            raise ValueError("Invalid RTP padding.")
        end -= padding
    return {
        "payload_type": second & 127,
        "marker": bool(second & 128),
        "sequence": sequence,
        "timestamp": timestamp,
        "ssrc": ssrc,
        "payload_start": offset,
        "payload_end": end,
    }


def route_packet(data: bytes, streams: dict, formats: dict) -> dict | None:
    """Use SSRC, rewrite advertised PT, and byteswap PCM payload only."""
    header = parse_rtp(data)
    if header["ssrc"] == streams["video_ssrc"]:
        kind, media = "video", formats["video"]
    elif header["ssrc"] == streams["audio_ssrc"]:
        kind, media = "audio", formats["audio"]
        if media is None:
            return None
    else:
        return None
    start, end = header["payload_start"], header["payload_end"]
    packet = bytearray(data)
    packet[1] = (packet[1] & 128) | media["payload_type"]
    if kind == "audio" and media["swap_samples"]:
        packet[start:end] = swap_pcm_samples(data[start:end], media["channels"])
    return {
        "type": kind,
        "rtp": bytes(packet),
        "ssrc": header["ssrc"],
        "sequence": header["sequence"],
        "timestamp": header["timestamp"],
        "marker": header["marker"],
    }


MAX_PACKET_BATCH = 32


def _route_event(connection: dict, formats: dict, event: dict) -> dict | None:
    counters = connection.setdefault(
        "packet_counts", {"video": 0, "audio": 0, "malformed": 0, "unmatched": 0}
    )
    if event["type"] != "data":
        return None
    try:
        packet = route_packet(event["data"], connection["streams"], formats)
    except ValueError:
        counters["malformed"] += 1
        return None
    if packet is None:
        counters["unmatched"] += 1
        return None
    counters[packet["type"]] += 1
    return packet


async def next_packet(connection: dict, formats: dict, *, timeout: float = 30) -> dict:
    """Read one HEVC-channel RTP event; malformed/unmatched packets are counted."""
    if (
        not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError("Media timeout must be positive and finite.")
    if "streams" not in connection:
        raise ValueError("HEVC stream metadata is unavailable.")
    try:
        async with asyncio.timeout(timeout):
            while True:
                if connection["failure"].done():
                    raise RuntimeError("WebRTC media connection failed.")
                try:
                    event = connection["events"].get_nowait()
                except asyncio.QueueEmpty:
                    future = asyncio.create_task(connection["events"].get())
                    try:
                        await asyncio.wait(
                            (future, connection["failure"]),
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if connection["failure"].done():
                            raise RuntimeError("WebRTC media connection failed.")
                        event = future.result()
                    finally:
                        if not future.done():
                            future.cancel()
                            await asyncio.gather(future, return_exceptions=True)
                packet = _route_event(connection, formats, event)
                if packet is not None:
                    return packet
    except TimeoutError:
        raise RuntimeError("Camera media packet timed out.") from None


async def next_packets(
    connection: dict, formats: dict, *, timeout: float = 30
) -> list[dict]:
    """Wait for one packet, then drain at most 31 queued events without delay."""
    packets = [await next_packet(connection, formats, timeout=timeout)]
    for _ in range(MAX_PACKET_BATCH - 1):
        if connection["failure"].done():
            raise RuntimeError("WebRTC media connection failed.")
        try:
            event = connection["events"].get_nowait()
        except asyncio.QueueEmpty:
            break
        packet = _route_event(connection, formats, event)
        if packet is not None:
            packets.append(packet)
    return packets
