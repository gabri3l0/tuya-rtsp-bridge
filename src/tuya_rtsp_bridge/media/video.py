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


def map_timestamp(
    clock: dict,
    rtp_timestamp: int,
    *,
    start_pts: int,
    clock_rate: int = 90000,
) -> int:
    """Map camera RTP ticks to PTS so bursty delivery keeps frame spacing."""
    if "rtp" not in clock:
        clock.update(rtp=rtp_timestamp, ticks=0, start_pts=start_pts)
    else:
        delta = (rtp_timestamp - clock["rtp"]) & 0xFFFFFFFF
        if delta < 0x80000000:
            clock["rtp"] = rtp_timestamp
            clock["ticks"] += delta
    return clock["start_pts"] + clock["ticks"] * 1_000_000_000 // clock_rate


def rtsp_pipeline(video: dict, *, max_buffers: int, max_bytes: int) -> str:
    if video["encoding"] not in ("H264", "H265"):
        raise ValueError("Unsupported RTSP video encoding.")
    codec = video["encoding"].lower()
    depay = (
        "rtph265depay wait-for-keyframe=true "
        "! capsfilter name=video_alignment caps=video/x-h265,alignment=nal"
        if codec == "h265"
        else "rtph264depay"
    )
    launch = (
        "appsrc name=video_src is-live=true format=time "
        "do-timestamp=true block=false "
        f"max-buffers={max_buffers} max-bytes={max_bytes} "
        f'caps="application/x-rtp,media=video,encoding-name={video["encoding"]},'
        'clock-rate=90000,payload=96" '
        f"! {depay} ! rtp{codec}pay name=pay0 pt=96 config-interval=-1 "
    )
    return launch


def recovery_parameters(gate: dict, data: bytes) -> bool:
    """After replacement, admit video pictures only after fresh VPS/SPS/PPS.

    Parameter fragments go to GStreamer unchanged; only complete contiguous
    parameter NALs count. GStreamer assembles access units and waits for a keyframe.
    No encoded frames or samples are buffered here.
    """
    if gate["seen"] == {32, 33, 34}:
        return True
    header = parse_rtp(data)
    payload = data[header["payload_start"] : header["payload_end"]]
    if len(payload) < 2 or payload[0] & 128 or not payload[1] & 7:
        return False
    kind = (payload[0] >> 1) & 63
    seen = gate["seen"]
    if kind == 49:
        if len(payload) < 4:
            return False
        nal = payload[2] & 63
        if nal in (32, 33, 34):
            previous = gate.get("fragment")
            start, end = bool(payload[2] & 128), bool(payload[2] & 64)
            suffix = (header["timestamp"], header["ssrc"])
            contiguous = previous == (nal, (header["sequence"] - 1) & 0xFFFF, *suffix)
            gate["fragment"] = (
                (nal, header["sequence"], *suffix) if start or contiguous else None
            )
            if end and not start and contiguous:
                seen.add(nal)
                gate["fragment"] = None
            return True
        return seen == {32, 33, 34}
    gate["fragment"] = None
    kinds = {kind}
    if kind == 48:
        kinds = set()
        offset = 2
        while offset + 2 <= len(payload):
            length = struct.unpack_from("!H", payload, offset)[0]
            offset += 2
            if length < 2 or offset + length > len(payload):
                return False
            kinds.add((payload[offset] >> 1) & 63)
            offset += length
        if offset != len(payload) or not kinds:
            return False
    updated = seen | (kinds & {32, 33, 34})
    if any(nal < 32 for nal in kinds) and updated != {32, 33, 34}:
        return False
    seen.update(updated)
    return True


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
