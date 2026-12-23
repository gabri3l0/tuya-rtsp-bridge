"""Upstream RTP origins change without resetting the downstream media stream."""

import asyncio
import copy
import json
import os
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from tuya_rtsp_bridge.media import continuity, video
from tuya_rtsp_bridge.media.rtp import parse_rtp
from tuya_rtsp_bridge.streaming import rtsp_server

FORMATS = {
    "video": {"encoding": "H265", "clock_rate": 90000, "payload_type": 96},
    "audio": {
        "encoding": "L16",
        "clock_rate": 8000,
        "channels": 1,
        "payload_type": 97,
    },
}


def packet(seq=1, timestamp=1, ssrc=1, payload=b"\x26\x01dummy", marker=True):
    return (
        struct.pack("!BBHII", 128, 96 | (128 if marker else 0), seq, timestamp, ssrc)
        + payload
    )


@pytest.mark.parametrize("encoding,width", [("L16", 2), ("PCMU", 1), ("PCMA", 1)])
def test_replacement_preserves_samples_and_relative_clock_with_wrap(encoding, width):
    media = {**FORMATS["audio"], "encoding": encoding}
    state = continuity.new_continuity()
    continuity.begin_attempt(state, 1)
    first = packet(65534, 0xFFFFFF00, payload=b"x" * (320 * width))
    assert continuity.map_packet(state, "audio", first, media, 0) == first
    before = packet(65535, 64, payload=b"y" * (320 * width))
    assert continuity.map_packet(state, "audio", before, media, 0.04) == before
    assert continuity.begin_attempt(state, 2)
    resumed = packet(42, 999999, 99, b"z" * (320 * width))
    mapped = continuity.map_packet(state, "audio", resumed, media, 1.04)
    header = parse_rtp(mapped)
    assert (header["ssrc"], header["sequence"], header["timestamp"]) == (1, 0, 8064)
    assert mapped[12:] == resumed[12:]
    next_packet = packet(43, 1000319, 99, b"a" * (320 * width))
    next_mapped = continuity.map_packet(state, "audio", next_packet, media, 1.04)
    assert parse_rtp(next_mapped)["timestamp"] == 8384
    assert parse_rtp(next_mapped)["sequence"] == 1
    assert next_mapped[12:] == next_packet[12:]


def test_short_recovery_gap_does_not_overlap_previous_audio_samples():
    state = continuity.new_continuity()
    continuity.begin_attempt(state, 1)
    continuity.map_packet(
        state, "audio", packet(payload=bytes(640)), FORMATS["audio"], 0
    )
    continuity.begin_attempt(state, 2)
    mapped = continuity.map_packet(
        state, "audio", packet(ssrc=2), FORMATS["audio"], 0.001
    )
    assert parse_rtp(mapped)["timestamp"] == 321


def test_initial_headers_extensions_padding_and_reordering_are_preserved():
    state = continuity.new_continuity()
    continuity.begin_attempt(state, 1)
    raw = struct.pack("!BBHII", 0xB1, 96, 65535, 0xFFFFFFF0, 7)
    raw += struct.pack("!IHHI", 8, 0xBEDE, 1, 123) + b"\x26\x01data\x00\x02"
    assert continuity.map_packet(state, "video", raw, FORMATS["video"], 0) == raw
    latest = packet(0, 100, 7)
    assert (
        continuity.map_packet(state, "video", latest, FORMATS["video"], 0.04) == latest
    )
    continuity.map_packet(state, "video", raw, FORMATS["video"], 0.05)
    continuity.begin_attempt(state, 2)
    result = continuity.map_packet(
        state, "video", packet(7, 0, 9), FORMATS["video"], 1.04
    )
    assert parse_rtp(result)["sequence"] == 1
    assert parse_rtp(result)["timestamp"] == 90100


def test_fresh_parameters_required_including_complete_contiguous_fragments():
    gate = {"seen": set()}
    assert not video.recovery_parameters(gate, packet())
    assert video.recovery_parameters(gate, packet(payload=b"\x40\x01vps"))
    assert video.recovery_parameters(gate, packet(payload=b"\x42\x01sps"))
    assert video.recovery_parameters(gate, packet(65535, payload=b"\x62\x01\xa2start"))
    assert video.recovery_parameters(gate, packet(1, payload=b"\x62\x01\x62end"))
    assert 34 not in gate["seen"], "Missing FU fragment must not unlock pictures"
    video.recovery_parameters(gate, packet(65535, payload=b"\x62\x01\xa2start"))
    video.recovery_parameters(gate, packet(0, payload=b"\x62\x01\x62end"))
    assert video.recovery_parameters(gate, packet())


def test_aggregated_fresh_parameters_and_truncated_aggregation():
    gate = {"seen": set()}
    payload = b"\x60\x01" + b"".join(
        b"\x00\x03" + bytes([kind << 1, 1, 0]) for kind in (32, 33, 34)
    )
    assert not video.recovery_parameters(gate, packet(payload=payload[:-1]))
    assert gate["seen"] == set()
    assert video.recovery_parameters(gate, packet(payload=payload))
    assert gate["seen"] == {32, 33, 34}


def test_fragments_from_different_timestamps_do_not_complete_parameters():
    gate = {"seen": {32, 33}}
    video.recovery_parameters(gate, packet(1, 10, payload=b"\x62\x01\xa2start"))
    video.recovery_parameters(gate, packet(2, 20, payload=b"\x62\x01\x62end"))
    assert gate["seen"] == {32, 33}
    assert not video.recovery_parameters(gate, packet())


def test_pending_native_delivery_cannot_cross_an_attempt_boundary(monkeypatch):
    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()
        state = {
            "formats": copy.deepcopy(FORMATS),
            "closed": False,
            "failure": asyncio.get_running_loop().create_future(),
            "lock": threading.RLock(),
            "groups": [{"sources": {"audio": "audio"}}],
            "parameters": {},
            "runtime": {},
        }
        delivered = []

        async def invoke(runtime, function):
            started.set()
            await release.wait()
            return function()

        monkeypatch.setattr(rtsp_server, "invoke", invoke)
        monkeypatch.setattr(
            rtsp_server, "_push", lambda *args, **kwargs: delivered.append(args)
        )
        rtsp_server.begin_upstream(state, FORMATS, attempt=1)
        task = asyncio.create_task(
            rtsp_server.push_packet(
                state,
                {"type": "audio", "rtp": packet()},
                attempt=1,
            )
        )
        await asyncio.wait_for(started.wait(), 1)
        rtsp_server.begin_upstream(state, FORMATS, attempt=2)
        release.set()
        with pytest.raises(RuntimeError, match="Obsolete upstream"):
            await task
        assert not delivered
        assert state["continuity"]["tracks"] == {}

    asyncio.run(scenario())


def test_boundary_reuses_groups_marks_discontinuity_and_rejects_stale_packets(
    monkeypatch,
):
    async def scenario():
        group = {"sources": {"video": "video", "audio": "audio"}}
        state = {
            "formats": copy.deepcopy(FORMATS),
            "closed": False,
            "failure": asyncio.get_running_loop().create_future(),
            "lock": threading.RLock(),
            "groups": [group],
            "parameters": {},
            "runtime": {},
        }
        received = []

        async def invoke(runtime, function):
            return function()

        def push(state, source, data, *, discontinuity=False, pts=None):
            received.append((source, data, discontinuity, pts))
            return True

        monkeypatch.setattr(rtsp_server, "invoke", invoke)
        monkeypatch.setattr(rtsp_server, "_push", push)
        rtsp_server.begin_upstream(state, FORMATS, attempt=1)
        raw = packet(payload=bytes(640))
        await rtsp_server.push_packet(state, {"type": "audio", "rtp": raw}, attempt=1)
        state["parameters"][32] = b"obsolete"
        rtsp_server.begin_upstream(state, FORMATS, attempt=2)
        assert state["groups"] == [group] and not state["parameters"]
        with pytest.raises(RuntimeError, match="Obsolete upstream"):
            await rtsp_server.push_packet(
                state, {"type": "audio", "rtp": raw}, attempt=1
            )
        resumed = packet(ssrc=99, payload=bytes(640))
        await rtsp_server.push_packet(
            state, {"type": "audio", "rtp": resumed}, attempt=2
        )
        await rtsp_server.push_packet(
            state, {"type": "audio", "rtp": resumed}, attempt=2
        )
        assert [item[2] for item in received] == [False, True, False]
        assert received[0][3] is None  # Audio keeps its original RTP timestamps.
        assert parse_rtp(received[1][1])["ssrc"] == 1
        assert not state["failure"].done()
        before = copy.deepcopy(state["continuity"])
        changed = copy.deepcopy(FORMATS)
        changed["audio"]["clock_rate"] = 16000
        with pytest.raises(ValueError, match="format changed"):
            rtsp_server.begin_upstream(state, changed, attempt=3)
        assert state["continuity"] == before

    asyncio.run(scenario())


@pytest.mark.skipif(
    os.environ.get("TUYA_NATIVE_TESTS") != "1",
    reason="Opt-in native RTSP replacement check",
)
@pytest.mark.parametrize("transport", ["tcp", "udp"])
def test_native_existing_rtsp_client_resumes_audio_and_decoded_video(transport):
    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).with_name("native_recovery_probe.py")),
            transport,
        ],
        capture_output=True,
        text=True,
        timeout=25,
    )
    assert result.returncode == 0, result.stderr[-1800:]
    assert json.loads(result.stdout) == {
        "same_client": True,
        "same_pipeline": True,
        "audio_samples_preserved": True,
        "video_resumed": True,
    }


@pytest.mark.skipif(
    os.environ.get("TUYA_NATIVE_TESTS") != "1",
    reason="Opt-in native RTSP queue overflow recovery check",
)
@pytest.mark.parametrize("transport", ["tcp", "udp"])
def test_native_full_viewer_queue_preserves_server_and_allows_reconnection(transport):
    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).with_name("native_recovery_probe.py")),
            transport,
            "--overflow",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr[-1800:]
    assert json.loads(result.stdout) == {
        "same_client": False,
        "same_pipeline": False,
        "audio_samples_preserved": True,
        "video_resumed": True,
        "viewer_reconnected": True,
    }
    assert '"event": "rtsp_viewers_reset"' in result.stderr
