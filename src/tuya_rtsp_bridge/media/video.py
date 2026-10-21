"""Camera video selection, compressed RTSP pipeline, and parameter packets."""

import struct

from tuya_rtsp_bridge.media.rtp import parse_rtp


def select_video(videos: list[dict], resolution: str) -> dict:
    """Select the highest/lowest pixel area without guessing missing formats."""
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
    }


def rtsp_pipeline(video: dict, *, max_buffers: int, max_bytes: int) -> str:
    if video["encoding"] not in ("H264", "H265"):
        raise ValueError("Unsupported RTSP video encoding.")
    codec = video["encoding"].lower()
    launch = (
        "appsrc name=video_src is-live=true format=time "
        "do-timestamp=true block=false "
        f"max-buffers={max_buffers} max-bytes={max_bytes} "
        f'caps="application/x-rtp,media=video,encoding-name={video["encoding"]},'
        'clock-rate=90000,payload=96" '
        f"! rtp{codec}depay ! rtp{codec}pay name=pay0 pt=96 config-interval=-1 "
    )
    return launch


def cache_parameters(parameters: dict, data: bytes, encoding: str) -> None:
    header = parse_rtp(data)
    payload = data[header["payload_start"] : header["payload_end"]]
    if encoding == "H265" and len(payload) >= 2:
        kind = (payload[0] >> 1) & 63
        if kind in (32, 33, 34):
            parameters[kind] = data
        elif kind == 48:
            offset = 2
            while offset + 2 <= len(payload):
                length = struct.unpack_from("!H", payload, offset)[0]
                offset += 2
                if length < 2 or offset + length > len(payload):
                    break
                if (payload[offset] >> 1) & 63 in (32, 33, 34):
                    parameters[48] = data
                    break
                offset += length
    elif encoding == "H264" and payload:
        kind = payload[0] & 31
        if kind in (7, 8, 24):
            parameters[kind] = data
