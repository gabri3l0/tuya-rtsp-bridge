"""Fixed RTP header offsets at upstream boundaries; media samples stay intact."""

import struct

from tuya_rtsp_bridge.media.rtp import parse_rtp


def new_continuity() -> dict:
    return {"attempt": 0, "tracks": {}}


def begin_attempt(state: dict, attempt: int) -> bool:
    if type(attempt) is not int or attempt <= state["attempt"]:
        raise ValueError("Upstream attempt must increase.")
    replacement = state["attempt"] > 0
    state["attempt"] = attempt
    for track in state["tracks"].values():
        track["pending"] = True
    return replacement


def map_packet(state: dict, kind: str, data: bytes, media: dict, now: float) -> bytes:
    """Preserve initial RTP; later attempts use one fixed offset per track."""
    header = parse_rtp(data)
    duration = 1
    if kind == "audio":
        sample_bytes = (2 if media["encoding"] == "L16" else 1) * media["channels"]
        duration = max(
            1, (header["payload_end"] - header["payload_start"]) // sample_bytes
        )
    track = state["tracks"].get(kind)
    if track is None:
        track = {
            "ssrc": header["ssrc"],
            "sequence_offset": 0,
            "timestamp_offset": 0,
            "pending": False,
        }
        state["tracks"][kind] = track
    elif track["pending"]:
        gap = max(
            track["duration"],
            round(max(0, now - track["received_at"]) * media["clock_rate"]),
        )
        track.update(
            sequence_offset=(track["sequence"] + 1 - header["sequence"]) & 0xFFFF,
            timestamp_offset=(track["timestamp"] + gap - header["timestamp"])
            & 0xFFFFFFFF,
            pending=False,
        )
    sequence = (header["sequence"] + track["sequence_offset"]) & 0xFFFF
    timestamp = (header["timestamp"] + track["timestamp_offset"]) & 0xFFFFFFFF
    # A late packet must not move the boundary reference backwards.
    if "sequence" not in track or 0 < (sequence - track["sequence"]) & 0xFFFF < 0x8000:
        track.update(
            sequence=sequence, timestamp=timestamp, received_at=now, duration=duration
        )
    if (
        sequence == header["sequence"]
        and timestamp == header["timestamp"]
        and track["ssrc"] == header["ssrc"]
    ):
        return data
    mapped = bytearray(data)
    struct.pack_into("!HII", mapped, 2, sequence, timestamp, track["ssrc"])
    return bytes(mapped)
