"""Tuya media selection, RTP validation/routing, and RTSP payload normalization."""

import asyncio
import math
import struct

from tuya_rtsp_bridge.camera_config import parse_skill
from tuya_rtsp_bridge.signaling import MAX_MESSAGE_BYTES


def audio_format(audio: dict) -> dict:
    codec, rate, channels = audio["codecType"], audio["sampleRate"], audio["channels"]
    if rate <= 0 or channels <= 0:
        raise ValueError("Camera audio rate and channels must be positive.")
    if codec == 101:
        if audio["dataBit"] != 16:
            raise ValueError("Only 16-bit camera PCM audio is supported.")
        encoding, payload, swap = "L16", 97, True
    elif codec in (105, 106):
        if rate != 8000 or channels != 1:
            raise ValueError("Camera G.711 audio requires 8 kHz mono.")
        encoding, payload, swap = (
            ("PCMU", 0, False) if codec == 105 else ("PCMA", 8, False)
        )
    else:
        raise ValueError("Unsupported camera audio codec.")
    return {
        "encoding": encoding,
        "payload_type": payload,
        "clock_rate": rate,
        "channels": channels,
        "swap_samples": swap,
    }


def select_media(skill_text: str, resolution: str) -> dict:
    """Select highest/lowest pixel area like Go, without guessing missing formats."""
    if resolution not in ("hd", "sd"):
        raise ValueError("Camera resolution must be hd or sd.")
    skill = parse_skill(skill_text)
    videos = skill["videos"]
    if not videos or any(
        video["width"] <= 0 or video["height"] <= 0 for video in videos
    ):
        raise ValueError("Camera video dimensions are unavailable.")
    choose = max if resolution == "hd" else min
    video = choose(videos, key=lambda item: item["width"] * item["height"])
    if video["codecType"] not in (2, 4):
        raise ValueError("Unsupported camera video codec.")
    return {
        "stream_type": video["streamType"],
        "hevc": video["codecType"] == 4,
        "video": {
            "encoding": "H265" if video["codecType"] == 4 else "H264",
            "payload_type": 96,
            "clock_rate": 90000,
            "width": video["width"],
            "height": video["height"],
        },
        "audio": audio_format(skill["audios"][0]) if skill["audios"] else None,
    }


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
        payload = data[start:end]
        if len(payload) % (2 * media["channels"]):
            raise ValueError("Incomplete PCM audio sample frame.")
        swapped = bytearray(len(payload))
        swapped[0::2], swapped[1::2] = payload[1::2], payload[0::2]
        packet[start:end] = swapped
    return {
        "type": kind,
        "rtp": bytes(packet),
        "ssrc": header["ssrc"],
        "sequence": header["sequence"],
        "timestamp": header["timestamp"],
        "marker": header["marker"],
    }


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
    counters = connection.setdefault(
        "packet_counts", {"video": 0, "audio": 0, "malformed": 0, "unmatched": 0}
    )
    try:
        async with asyncio.timeout(timeout):
            while True:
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
                if event["type"] != "data":
                    continue
                try:
                    packet = route_packet(event["data"], connection["streams"], formats)
                except ValueError:
                    counters["malformed"] += 1
                    continue
                if packet is None:
                    counters["unmatched"] += 1
                    continue
                counters[packet["type"]] += 1
                return packet
    except TimeoutError:
        raise RuntimeError("Camera media packet timed out.") from None
