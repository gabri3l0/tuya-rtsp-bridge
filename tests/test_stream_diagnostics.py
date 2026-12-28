"""Disconnection evidence stays useful during silence and excludes protocol data."""

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from tuya_rtsp_bridge.logging import configure_logging, record_failure
from tuya_rtsp_bridge.media.webrtc import webrtc_peer
from tuya_rtsp_bridge.signaling.session_diagnostics import log_config_lifetime
from tuya_rtsp_bridge.streaming import stream_diagnostics as diagnostics


def progress():
    return {
        "started": time.monotonic() - 1,
        "counts": {"audio": 0, "video": 0},
        "last": {},
        "max_audio_gap": 0.0,
    }


def test_packet_received_accumulates_rtc_download_traffic(monkeypatch):
    state = progress()
    state["traffic"] = diagnostics.new_traffic()
    now = 100.0
    monkeypatch.setattr(diagnostics.time, "monotonic", lambda: now)
    diagnostics.packet_received(state, "video")
    diagnostics.packet_received(state, "video", 2000)
    now = 102.0
    diagnostics.packet_received(state, "audio", 1000)
    assert diagnostics.traffic_snapshot(state["traffic"], now=102.0) == {
        "total_bytes": 3000,
        "video_bytes": 2000,
        "audio_bytes": 1000,
        "elapsed_seconds": 2.0,
        "average_bps": 12000.0,
    }


def test_traffic_snapshot_without_media_is_zero_and_finite():
    traffic = diagnostics.new_traffic()
    assert diagnostics.traffic_snapshot(traffic, now=50.0) == {
        "total_bytes": 0,
        "video_bytes": 0,
        "audio_bytes": 0,
        "elapsed_seconds": 0.0,
        "average_bps": 0.0,
    }


def test_summary_continues_during_silence_and_cancels_cleanly(monkeypatch):
    async def scenario():
        before = set(asyncio.all_tasks())
        state = progress()
        records = []
        received = asyncio.Event()

        def log(_level, event, **fields):
            records.append((event, fields))
            if len(records) == 2:
                received.set()

        monkeypatch.setattr(diagnostics, "log_event", log)
        diagnostics.packet_received(state, "video")
        monitor = asyncio.create_task(
            diagnostics.periodic_summary(state, interval=0.002)
        )
        try:
            await asyncio.wait_for(received.wait(), 1)
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        assert records[0][0] == records[1][0] == "camera_packet_summary"
        assert records[1][1]["video_packets"] == 1
        assert records[1][1]["audio_packets"] == 0
        assert records[1][1]["audio_idle_ms"] is None
        assert records[1][1]["video_idle_ms"] >= records[0][1]["video_idle_ms"]
        count = len(records)
        await asyncio.sleep(0.005)
        assert len(records) == count
        assert set(asyncio.all_tasks()) == before

    asyncio.run(scenario())


def test_first_failure_survives_later_errors_and_summary_omits_exception_text(capsys):
    configure_logging("DEBUG")
    state = progress()
    peer = {"started": state["started"]}
    transport = {"started": state["started"]}
    record_failure(peer, "data_channel_closed")
    record_failure(peer, "signaling_error")
    record_failure(transport, "mqtt_failure")
    state.update(peer=peer, transport=transport)
    diagnostics.terminal_summary(
        state, "failed", "media_receive", RuntimeError("dummy-private")
    )
    output = capsys.readouterr().err
    assert "dummy-private" not in output
    records = [json.loads(line) for line in output.splitlines()]
    assert len(records) == 3
    assert records[-1]["fields"]["category"] == "data_channel_closed"
    assert records[-1]["fields"]["error_type"] == "RuntimeError"
    assert records[-1]["level"] == "ERROR"


def test_expected_shutdown_does_not_report_failure(capsys):
    configure_logging()
    state = progress()
    record_failure({"closed": True}, "mqtt_failure")
    diagnostics.terminal_summary(state, "cancelled", "media_receive")
    record = json.loads(capsys.readouterr().err)
    assert record["level"] == "INFO"
    assert record["fields"]["category"] is None
    assert record["fields"]["shutdown_requested"] is True


def test_info_keeps_one_failure_summary_without_component_or_expiry_noise(capsys):
    configure_logging()
    state = progress()
    peer = {"started": state["started"]}
    record_failure(peer, "data_channel_closed")
    log_config_lifetime("mqtt", {"password": "dummy-private"})
    state["peer"] = peer
    diagnostics.terminal_summary(
        state, "failed", "media_receive", RuntimeError("dummy-private")
    )
    output = capsys.readouterr().err
    records = [json.loads(line) for line in output.splitlines()]
    assert len(records) == 1
    assert records[0]["event"] == "camera_stream_ended"
    assert records[0]["fields"]["category"] == "data_channel_closed"
    assert "dummy-private" not in output


def test_debug_lifetime_retains_attempt_and_numbers_without_config_contents(capsys):
    configure_logging("DEBUG")
    config = {
        "expire_time": "dummy-private",
        "auth": "dummy-private",
        "p2pConfig": {
            "ices": [
                {"ttl": 36000, "credential": "dummy-private"},
                {"ttl": True},
                {"ttl": -1},
                {"ttl": "dummy-private"},
            ]
        },
    }
    try:
        log_config_lifetime("webrtc", config, attempt=7)
        output = capsys.readouterr().err
    finally:
        configure_logging()
    record = json.loads(output)
    assert record["level"] == "DEBUG"
    assert record["fields"]["attempt"] == 7
    assert record["fields"]["reported_expire_time"] is None
    assert record["fields"]["ice_ttl_seconds"] == [36000, None, None, None]
    assert "dummy-private" not in output


@pytest.mark.parametrize("domain", ["gst-resource-error-quark", "dummy-private-domain"])
def test_native_error_exposes_only_allowlisted_metadata(domain, capsys):
    async def scenario():
        configure_logging("DEBUG")
        error = SimpleNamespace(domain=domain, code=7, message="dummy-private-message")
        message = SimpleNamespace(parse_error=lambda: (error, "dummy-private-debug"))
        event = webrtc_peer._pipeline_error(message)
        peer = {
            "closed": False,
            "events": asyncio.Queue(maxsize=2),
            "failure": asyncio.get_running_loop().create_future(),
        }
        webrtc_peer._emit_event(peer, event)
        assert peer["failure_category"] == "pipeline_error"
        return event

    event = asyncio.run(scenario())
    output = capsys.readouterr().err
    assert "dummy-private" not in output
    assert event["error_code"] == 7
    assert event["error_domain"] == (domain if domain.startswith("gst-") else "other")


def test_ice_diagnostics_do_not_fill_media_queue_and_peer_overflow_is_categorized():
    async def scenario():
        peer = {
            "closed": False,
            "events": asyncio.Queue(maxsize=1),
            "failure": asyncio.get_running_loop().create_future(),
        }
        for _ in range(3):
            webrtc_peer._emit_event(peer, {"type": "ice-state", "state": "connected"})
        assert peer["events"].empty()
        for _ in range(2):
            webrtc_peer._emit_event(peer, {"type": "data", "data": b"dummy-private"})
        assert peer["failure_category"] == "peer_queue_overflow"
        assert peer["failure"].result() == "WebRTC event queue overflowed."

    asyncio.run(scenario())


def test_channel_close_during_requested_shutdown_is_informational(capsys):
    configure_logging("DEBUG")

    async def scenario():
        peer = {
            "closed": False,
            "shutdown_requested": True,
            "events": asyncio.Queue(maxsize=2),
            "failure": asyncio.get_running_loop().create_future(),
        }
        webrtc_peer._emit_event(
            peer, {"type": "error", "category": "data_channel_closed"}
        )
        assert "failure_category" not in peer
        assert not peer["failure"].done()

    asyncio.run(scenario())
    record = json.loads(capsys.readouterr().err)
    assert record["level"] == "DEBUG"
    assert record["fields"]["shutdown_requested"] is True
