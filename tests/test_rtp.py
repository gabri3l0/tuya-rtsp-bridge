"""Synthetic RTP fixtures verify video preservation and camera audio conversion."""

import asyncio
import json
import struct

import pytest

from tuya_rtsp_bridge.media.formats import select_media
from tuya_rtsp_bridge.media.rtp import next_packet, parse_rtp, route_packet

STREAMS = {"video_ssrc": 0, "audio_ssrc": 123}


def skill(codec=101, channels=1, rate=8000, bits=16):
    return json.dumps(
        {
            "webrtc": 1,
            "audios": [
                {
                    "codecType": codec,
                    "channels": channels,
                    "sampleRate": rate,
                    "dataBit": bits,
                }
            ],
            "videos": [
                {"streamType": 2, "codecType": 4, "width": 1280, "height": 720},
                {"streamType": 4, "codecType": 2, "width": 640, "height": 360},
            ],
        }
    )


def rtp(ssrc, payload, pt=95, marker=True, extras=False):
    header = struct.pack(
        "!BBHII",
        0xB1 if extras else 0x80,
        pt | (128 if marker else 0),
        65535,
        0x12345678,
        ssrc,
    )
    if extras:
        header += b"csrc" + struct.pack("!HH", 0xBEDE, 1) + b"ext!"
        return header + payload + b"\x00\x00\x00\x04"
    return header + payload


def test_selects_go_resolution_and_explicit_audio_format():
    hd, sd = select_media(skill(), "hd"), select_media(skill(), "sd")
    assert hd["stream_type"] == 2 and hd["hevc"]
    assert sd["stream_type"] == 4 and not sd["hevc"]
    assert hd["video"]["encoding"] == "H265" and sd["video"]["encoding"] == "H264"
    assert hd["audio"] == {
        "encoding": "L16",
        "payload_type": 97,
        "clock_rate": 8000,
        "channels": 1,
        "swap_samples": True,
    }


@pytest.mark.parametrize("codec,pt,name", [(105, 0, "PCMU"), (106, 8, "PCMA")])
def test_g711_rewrites_pt_without_changing_payload(codec, pt, name):
    formats = select_media(skill(codec), "hd")
    packet = rtp(123, b"\x01\x80\xff", pt=99)
    out = route_packet(packet, STREAMS, formats)
    assert out["rtp"][1] == 128 | pt
    assert out["rtp"][12:] == packet[12:]
    assert formats["audio"]["encoding"] == name


@pytest.mark.parametrize("extras", [False, True])
def test_pcm_swaps_only_samples_preserving_header_extensions_padding(extras):
    original = rtp(123, b"\x34\x12\x00\x80\xff\x7f", extras=extras)
    metadata = parse_rtp(original)
    out = route_packet(original, STREAMS, select_media(skill(), "hd"))
    start, end = metadata["payload_start"], metadata["payload_end"]
    assert out["rtp"][start:end] == b"\x12\x34\x80\x00\x7f\xff"
    assert out["rtp"][:1] == original[:1]
    assert out["rtp"][2:start] == original[2:start]
    assert out["rtp"][end:] == original[end:]
    assert out["rtp"][1] == 128 | 97
    assert out["sequence"] == 65535 and out["timestamp"] == 0x12345678
    assert out["ssrc"] == 123 and out["marker"]
    assert original[start:end] == b"\x34\x12\x00\x80\xff\x7f"


def test_video_zero_ssrc_payload_preserved_and_pt_95_becomes_96():
    original = rtp(0, b"synthetic-compressed-video", extras=True)
    out = route_packet(original, STREAMS, select_media(skill(), "hd"))
    assert out["type"] == "video" and out["rtp"][1] == 128 | 96
    assert out["rtp"][:1] + out["rtp"][2:] == original[:1] + original[2:]
    assert (
        route_packet(rtp(999, b"unknown"), STREAMS, select_media(skill(), "hd")) is None
    )


@pytest.mark.parametrize(
    "packet",
    [
        b"",
        b"\x80" * 11,
        b"\x40" + b"\x00" * 11,
        b"\x8f" + b"\x00" * 11,
        b"\x90" + b"\x00" * 11,
        b"\x90" + b"\x00" * 11 + struct.pack("!HH", 0, 5),
        b"\xa0" + b"\x00" * 12,
        b"\xa0" + b"\x00" * 11 + b"\x03",
    ],
)
def test_malformed_rtp_is_rejected(packet):
    with pytest.raises(ValueError):
        parse_rtp(packet)


@pytest.mark.parametrize(
    "options",
    [
        {"codec": 999},
        {"channels": 0},
        {"rate": 0},
        {"bits": 8},
        {"codec": 105, "rate": 16000},
        {"codec": 106, "channels": 2},
    ],
)
def test_unsupported_audio_has_no_silent_pcmu_fallback(options):
    with pytest.raises(ValueError):
        select_media(skill(**options), "hd")


def test_video_only_and_bad_video_metadata():
    raw = json.loads(skill())
    raw["audios"] = []
    formats = select_media(json.dumps(raw), "hd")
    assert formats["audio"] is None
    assert route_packet(rtp(123, b"ignored"), STREAMS, formats) is None
    raw["videos"][0]["width"] = 0
    with pytest.raises(ValueError):
        select_media(json.dumps(raw), "hd")
    with pytest.raises(ValueError):
        select_media(skill(), "invalid")


def test_incomplete_pcm_frame_is_rejected():
    with pytest.raises(ValueError, match="Incomplete PCM"):
        route_packet(rtp(123, b"odd"), STREAMS, select_media(skill(), "hd"))
    with pytest.raises(ValueError, match="Incomplete PCM"):
        route_packet(
            rtp(123, b"\x01\x00"), STREAMS, select_media(skill(channels=2), "hd")
        )


def test_reader_skips_invalid_unknown_and_controls_without_resetting_deadline():
    async def scenario():
        queue = asyncio.Queue()
        connection = {
            "events": queue,
            "failure": asyncio.get_running_loop().create_future(),
            "streams": STREAMS,
        }
        for event in (
            {"type": "text", "data": "ignored-control"},
            {"type": "data", "data": b"bad"},
            {"type": "data", "data": rtp(999, b"unknown")},
            {"type": "data", "data": rtp(123, b"\x34\x12")},
        ):
            queue.put_nowait(event)
        packet = await next_packet(connection, select_media(skill(), "hd"), timeout=0.1)
        assert packet["type"] == "audio" and packet["rtp"][12:] == b"\x12\x34"
        assert connection["packet_counts"] == {
            "video": 0,
            "audio": 1,
            "malformed": 1,
            "unmatched": 1,
        }
        with pytest.raises(RuntimeError, match="timed out"):
            await next_packet(connection, select_media(skill(), "hd"), timeout=0.001)

    asyncio.run(scenario())


def test_reader_failure_and_cancellation_release_waiters():
    async def scenario():
        before = set(asyncio.all_tasks())
        connection = {
            "events": asyncio.Queue(),
            "failure": asyncio.get_running_loop().create_future(),
            "streams": STREAMS,
        }
        task = asyncio.create_task(next_packet(connection, select_media(skill(), "hd")))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        connection["failure"].set_result("dummy-private-error")
        with pytest.raises(RuntimeError, match="media connection failed") as error:
            await next_packet(connection, select_media(skill(), "hd"))
        assert "dummy-private-error" not in str(error.value)
        await asyncio.sleep(0)
        assert set(asyncio.all_tasks()) == before

    asyncio.run(scenario())
