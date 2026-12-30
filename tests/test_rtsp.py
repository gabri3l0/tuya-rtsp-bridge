"""Saved-camera bootstrap and RTSP launch checks; native delivery is opt-in."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.cloud.tuya_http import TuyaRequestError
from tuya_rtsp_bridge.data import storage
from tuya_rtsp_bridge.logging import record_failure
from tuya_rtsp_bridge.media.formats import select_media
from tuya_rtsp_bridge.streaming import camera_stream, stream_diagnostics
from tuya_rtsp_bridge.streaming.rtsp_server import (
    MAX_BUFFERS,
    MAX_BYTES,
    launch_description,
)


def skill(codec=4, audio=101):
    return json.dumps(
        {
            "videos": [
                {"codecType": codec, "streamType": 2, "width": 1280, "height": 720}
            ],
            "audios": [
                {"codecType": audio, "dataBit": 16, "sampleRate": 8000, "channels": 1}
            ],
        }
    )


@pytest.fixture
def saved(tmp_path):
    email = "dummy@example.com"
    key = storage.user_key("us-west", email)
    storage.save_user(
        tmp_path,
        "us-west",
        email,
        {
            "loginResult": {
                "uid": "dummy",
                "email": email,
                "domain": {"mobileMqttsUrl": "broker.example.com"},
            },
            "region": "us-west",
            "cookies": [],
        },
    )
    camera = {
        "userKey": key,
        "deviceId": "dummy-camera",
        "deviceName": "Security Camera",
        "rtspPath": "/Security_Camera",
    }
    storage.save_camera_registry(tmp_path, [camera])
    return tmp_path, camera


def test_camera_selection_by_id_path_name_and_single_default(saved):
    directory, camera = saved
    for selector in (
        None,
        camera["deviceId"],
        camera["rtspPath"],
        camera["deviceName"],
    ):
        assert camera_stream.select_camera(directory, selector, None) == camera
    storage.save_camera_registry(
        directory, [camera, {**camera, "userKey": "another-account"}]
    )
    with pytest.raises(ValueError, match="multiple accounts"):
        camera_stream.select_camera(directory, "dummy-camera", None)
    assert (
        camera_stream.select_camera(directory, "dummy-camera", camera["userKey"])
        == camera
    )


def test_rtsp_launch_is_compressed_with_correct_payloaders():
    formats = select_media(skill(), "hd")
    launch = launch_description(formats)
    assert "rtph265depay wait-for-keyframe=true" in launch
    assert "capsfilter name=video_alignment caps=video/x-h265,alignment=nal" in launch
    assert "rtph265pay name=pay0 pt=96" in launch
    assert "alignment=au" not in launch  # Enabled only at a replacement boundary.
    assert "rtppassthroughpay name=pay1 pt=97" in launch
    assert "decodebin" not in launch and "enc " not in launch
    assert f"max-buffers={MAX_BUFFERS}" in launch
    assert f"max-bytes={MAX_BYTES}" in launch and "block=false" in launch
    for codec, pt in ((105, 0), (106, 8)):
        assert f"rtppassthroughpay name=pay1 pt={pt}" in launch_description(
            select_media(skill(audio=codec), "hd")
        )


@pytest.fixture
def bootstrap(saved, monkeypatch):
    directory, camera = saved
    trace = []
    state = {
        "trace": trace,
        "codec": 4,
        "mode": "success",
        "packets": 0,
        "http_clients": [],
        "sessions": [],
        "transports": [],
        "peers": [],
    }

    @asynccontextmanager
    async def http(region, data):
        trace.append("http-open")
        client = object()
        state["http_clients"].append(client)
        try:
            yield client
        finally:
            trace.append("http-close")

    async def app_info(client):
        return {}

    async def credentials(client, *, attempt):
        return {"msid": f"dummy-msid-{attempt}", "password": f"dummy-secret-{attempt}"}

    async def config(client, device, *, attempt):
        assert device == "dummy-camera"
        return {
            "skill": skill(state["codec"]),
            "auth": "dummy-auth",
            "motoId": "dummy-moto",
            "p2pConfig": {"ices": []},
        }

    @asynccontextmanager
    async def rtsp(formats, path, **options):
        trace.append("rtsp-open")
        if state["mode"] == "bind-error":
            raise RuntimeError("RTSP bind failed.")
        try:
            yield {
                "urls": ["rtsp://127.0.0.1:8554/Security_Camera/hd"],
                "formats": formats,
                "lock": threading.RLock(),
                "parameters": {},
                "groups": [],
                "clients": set(),
                "closed": False,
                "failure": asyncio.get_running_loop().create_future(),
            }
        finally:
            trace.append("rtsp-close")

    @asynccontextmanager
    async def mqtt(settings, **options):
        assert settings["username"].startswith("web_dummy-msid-")
        transport = {
            "closed": False,
            "failure": asyncio.get_running_loop().create_future(),
        }
        state["transports"].append(transport)
        trace.append("mqtt-open")
        try:
            if state["mode"] == "mqtt-error":
                raise RuntimeError("MQTT failed.")
            yield transport
        finally:
            transport["closed"] = True
            trace.append("mqtt-close")

    @asynccontextmanager
    async def peer(transport, session, **options):
        assert options["hevc"] and options["resolution"] == "hd"
        state["sessions"].append(session)
        peer = {
            "closed": False,
            "failure": asyncio.get_running_loop().create_future(),
            "events": asyncio.Queue(),
        }
        state["peers"].append(peer)
        options["diagnostics"]["peer"] = peer
        trace.append("peer-open")
        try:
            if state["mode"] == "peer-error":
                raise RuntimeError("Peer negotiation failed.")
            yield {"failure": peer["failure"], "events": asyncio.Queue()}
        finally:
            peer["closed"] = True
            trace.append("peer-close")

    async def next_packets(connection, formats, **options):
        state["packets"] += 1
        if state["mode"] == "media-error":
            raise RuntimeError("Camera media packet timed out.")
        if state["packets"] > 1:
            raise asyncio.CancelledError
        return [{"type": "video", "rtp": b"synthetic"}]

    async def push(rtsp, packet, **options):
        trace.append("push")

    for name, value in {
        "create_client": http,
        "get_app_info": app_info,
        "get_mqtt_config": credentials,
        "get_webrtc_config": config,
        "open_rtsp": rtsp,
        "open_mqtt": mqtt,
        "signaled_peer": peer,
        "next_packets": next_packets,
        "push_packets": push,
    }.items():
        monkeypatch.setattr(camera_stream, name, value)
    return directory, state


def test_full_bootstrap_ready_after_packet_and_reverse_cleanup(bootstrap):
    directory, state = bootstrap
    before = {p.name: p.read_bytes() for p in directory.glob("*.json")}

    def ready(urls):
        assert state["trace"][-1] == "push"
        state["trace"].append("ready")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            camera_stream.serve_camera(
                directory,
                None,
                None,
                resolution="hd",
                host="127.0.0.1",
                port=8554,
                timeout=5,
                ready=ready,
            )
        )
    assert state["trace"][-3:] == ["peer-close", "mqtt-close", "rtsp-close"]
    assert "ready" in state["trace"]
    assert {p.name: p.read_bytes() for p in directory.glob("*.json")} == before


@pytest.mark.parametrize(
    "mode,category",
    [
        ("media-error", "packet_timeout"),
        ("push-error", "rtsp_delivery_failure"),
        ("success", None),
    ],
)
def test_stream_terminal_evidence_precedes_cleanup_and_monitor_exits(
    bootstrap, monkeypatch, mode, category
):
    directory, state = bootstrap
    state["mode"] = mode
    records = []

    def log(level, event, **fields):
        records.append((level, event, fields))
        if event == "camera_attempt_ended":
            state["trace"].append("terminal-summary")

    async def broken_push(*args, **options):
        raise RuntimeError("dummy-private-native-error")

    if mode == "push-error":
        monkeypatch.setattr(camera_stream, "push_packets", broken_push)
    monkeypatch.setattr(stream_diagnostics, "log_event", log)

    async def scenario():
        before = set(asyncio.all_tasks())
        with pytest.raises(
            asyncio.CancelledError if mode == "success" else RuntimeError
        ):
            camera = camera_stream.select_camera(directory, None, None)
            account = camera_stream.select_account(directory, camera)
            prepared = await camera_stream.prepare_upstream(
                account, camera, resolution="hd", attempt=1
            )
            progress = camera_stream.stream_progress(1)
            async with camera_stream.open_rtsp(
                prepared["formats"], camera["rtspPath"]
            ) as rtsp:
                progress["rtsp"] = rtsp
                await camera_stream.run_attempt(
                    rtsp,
                    prepared,
                    progress,
                    resolution="hd",
                    timeout=5,
                    ready=lambda urls: None,
                )
        assert set(asyncio.all_tasks()) == before

    asyncio.run(scenario())
    assert state["trace"][-4:] == [
        "terminal-summary",
        "peer-close",
        "mqtt-close",
        "rtsp-close",
    ]
    terminal = [item for item in records if item[1] == "camera_attempt_ended"]
    assert len(terminal) == 1
    fields = terminal[0][2]
    assert fields["category"] == category
    assert fields["outcome"] == ("cancelled" if mode == "success" else "failed")
    assert fields["shutdown_requested"] == (mode == "success")
    assert "dummy-private" not in str(records)


@pytest.mark.parametrize("mode", ["bind-error", "mqtt-error", "peer-error"])
def test_bootstrap_failures_do_not_announce_readiness(bootstrap, mode):
    directory, state = bootstrap
    state["mode"] = mode

    def ready(urls):
        pytest.fail("Failed camera must not announce readiness")

    with pytest.raises(RuntimeError):
        asyncio.run(
            camera_stream.serve_camera(
                directory,
                None,
                None,
                resolution="hd",
                host="127.0.0.1",
                port=8554,
                timeout=5,
                ready=ready,
            )
        )
    if mode != "bind-error":
        assert state["trace"][-1] == "rtsp-close"


def test_sequential_upstream_attempts_leave_rtsp_open_and_use_fresh_state(bootstrap):
    directory, state = bootstrap
    before_files = {p.name: p.read_bytes() for p in directory.glob("*.json")}
    camera = camera_stream.select_camera(directory, None, None)
    account = camera_stream.select_account(directory, camera)

    async def scenario():
        before_tasks = set(asyncio.all_tasks())
        first = await camera_stream.prepare_upstream(
            account, camera, resolution="hd", attempt=1
        )
        async with camera_stream.open_rtsp(
            first["formats"], camera["rtspPath"]
        ) as rtsp:
            old_progress = camera_stream.stream_progress(1)
            old_progress["rtsp"] = rtsp
            with pytest.raises(RuntimeError, match="Synthetic upstream failure"):
                async with camera_stream.open_upstream(
                    first, old_progress, resolution="hd", timeout=5
                ) as old_connection:
                    old_progress["stage"] = "media_receive"
                    raise RuntimeError("Synthetic upstream failure")
            assert state["trace"][-2:] == ["peer-close", "mqtt-close"]
            assert not rtsp.get("shutdown_requested")
            assert "rtsp-close" not in state["trace"]

            second = await camera_stream.prepare_upstream(
                account, camera, resolution="hd", attempt=2
            )
            assert second["session"]["session_id"] != first["session"]["session_id"]
            assert second["settings"]["password"] != first["settings"]["password"]
            new_progress = camera_stream.stream_progress(2)
            new_progress["rtsp"] = rtsp
            async with camera_stream.open_upstream(
                second, new_progress, resolution="hd", timeout=5
            ) as connection:
                assert connection is not old_connection
                assert new_progress["peer"] is not old_progress["peer"]
                assert new_progress["transport"] is not old_progress["transport"]
                assert connection["events"] is not old_connection["events"]
                assert old_progress["peer"]["closed"]
                assert old_progress["transport"]["closed"]
                # Simulate a late callback referencing an obsolete attempt.
                old_connection["failure"].set_result("Synthetic stale callback")
                old_connection["events"].put_nowait({"type": "error"})
                assert not connection["failure"].done()
                assert connection["events"].empty()
                assert new_progress["rtsp"] is old_progress["rtsp"] is rtsp
            assert "rtsp-close" not in state["trace"]
            assert not rtsp.get("shutdown_requested")
        assert state["trace"].count("rtsp-open") == 1
        assert state["trace"].count("rtsp-close") == 1
        assert state["trace"].count("mqtt-open") == 2
        assert state["trace"].count("mqtt-close") == 2
        assert state["trace"].count("peer-open") == 2
        assert state["trace"].count("peer-close") == 2
        assert len(state["http_clients"]) == 2
        assert state["http_clients"][0] is not state["http_clients"][1]
        assert set(asyncio.all_tasks()) == before_tasks

    asyncio.run(scenario())
    assert {p.name: p.read_bytes() for p in directory.glob("*.json")} == before_files


def test_upstream_setup_cancellation_preserves_the_rtsp_owner(bootstrap, monkeypatch):
    directory, state = bootstrap
    camera = camera_stream.select_camera(directory, None, None)
    account = camera_stream.select_account(directory, camera)

    async def scenario():
        started = asyncio.Event()

        @asynccontextmanager
        async def blocked_peer(*args, **options):
            try:
                started.set()
                await asyncio.Future()
                yield {}
            finally:
                state["trace"].append("peer-close")

        monkeypatch.setattr(camera_stream, "signaled_peer", blocked_peer)
        prepared = await camera_stream.prepare_upstream(
            account, camera, resolution="hd", attempt=1
        )
        async with camera_stream.open_rtsp(
            prepared["formats"], camera["rtspPath"]
        ) as rtsp:
            progress = camera_stream.stream_progress(1)
            progress["rtsp"] = rtsp

            async def owner():
                async with camera_stream.open_upstream(
                    prepared, progress, resolution="hd", timeout=5
                ):
                    pytest.fail("Unfinished negotiation must not yield")

            before = set(asyncio.all_tasks())
            task = asyncio.create_task(owner())
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert state["trace"][-2:] == ["peer-close", "mqtt-close"]
            assert progress["transport"]["closed"]
            assert not rtsp.get("shutdown_requested")
            assert "rtsp-close" not in state["trace"]
            assert set(asyncio.all_tasks()) == before

    asyncio.run(scenario())


def test_h264_rejection_happens_before_mqtt_or_rtsp_start(bootstrap):
    directory, state = bootstrap
    state["codec"] = 2
    with pytest.raises(ValueError, match="H264"):
        asyncio.run(
            camera_stream.serve_camera(
                directory,
                None,
                None,
                resolution="hd",
                host="127.0.0.1",
                port=8554,
                timeout=5,
                ready=lambda urls: None,
            )
        )
    assert state["trace"] == ["http-open", "http-close"]


@pytest.mark.parametrize("silent", [False, True])
def test_automatic_recovery_keeps_rtsp_and_announces_url_only_once(
    bootstrap, monkeypatch, silent
):
    directory, state = bootstrap
    calls, waits, ready_calls = {}, [], []
    before_files = {p.name: p.read_bytes() for p in directory.glob("*.json")}

    async def packets(connection, formats, **options):
        attempt = len(state["peers"])
        calls[attempt] = calls.get(attempt, 0) + 1
        if calls[attempt] == 1:
            return [{"type": "video", "rtp": b"synthetic"}]
        if attempt == 1:
            if silent:
                await asyncio.sleep(0.001)
                return [{"type": "audio", "rtp": b"synthetic"}]
            record_failure(state["peers"][-1], "dtls_closed")
            raise RuntimeError("WebRTC media connection failed.")
        raise asyncio.CancelledError

    def delay(failures):
        assert state["trace"][-1] == "mqtt-close"
        waits.append(failures)
        return 0

    monkeypatch.setattr(camera_stream, "next_packets", packets)
    monkeypatch.setattr(camera_stream.recovery, "retry_delay", delay)
    monkeypatch.setattr(camera_stream.recovery, "VIDEO_STALL_SECONDS", 0.01)

    async def scenario():
        before = set(asyncio.all_tasks())
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(
                camera_stream.serve_camera(
                    directory,
                    None,
                    None,
                    resolution="hd",
                    host="127.0.0.1",
                    port=8554,
                    timeout=5,
                    ready=lambda urls: ready_calls.append(urls),
                ),
                1,
            )
        assert set(asyncio.all_tasks()) == before

    asyncio.run(scenario())
    assert waits == [1]
    assert len(ready_calls) == 1
    assert state["trace"].count("rtsp-open") == state["trace"].count("rtsp-close") == 1
    assert state["trace"].count("mqtt-open") == state["trace"].count("mqtt-close") == 2
    assert all(peer["closed"] for peer in state["peers"])
    assert state["sessions"][0]["session_id"] != state["sessions"][1]["session_id"]
    assert len(state["http_clients"]) == 2
    assert {p.name: p.read_bytes() for p in directory.glob("*.json")} == before_files


def test_camera_reconnecting_reports_safe_stage_and_error_type(bootstrap, monkeypatch):
    directory, state = bootstrap
    records = []

    async def fail(rtsp, prepared, progress, **options):
        if prepared["attempt"] == 2:
            raise asyncio.CancelledError
        progress["stage"] = "media_receive"
        progress["peer"] = {}
        record_failure(progress["peer"], "dtls_closed")
        raise RuntimeError("Synthetic connection loss")

    def log(level, event, **fields):
        if event == "camera_reconnecting":
            records.append(fields)

    monkeypatch.setattr(camera_stream, "run_attempt", fail)
    monkeypatch.setattr(camera_stream.recovery, "retry_delay", lambda n: 0)
    monkeypatch.setattr(camera_stream, "log_event", log)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            camera_stream.serve_camera(
                directory,
                None,
                None,
                resolution="hd",
                host="127.0.0.1",
                port=8554,
                timeout=5,
                ready=lambda urls: None,
            )
        )
    assert records == [
        {
            "attempt": 1,
            "next_attempt": 2,
            "category": "dtls_closed",
            "stage": "media_receive",
            "error_type": "RuntimeError",
            "retry_delay_seconds": 0,
        }
    ]


def test_cleanup_failure_stops_recovery_before_a_second_attempt(bootstrap, monkeypatch):
    directory, state = bootstrap
    peer = camera_stream.signaled_peer

    @asynccontextmanager
    async def broken_cleanup(*args, **options):
        async with peer(*args, **options) as connection:
            try:
                yield connection
            finally:
                raise RuntimeError("dummy-private-cleanup-error")

    monkeypatch.setattr(camera_stream, "signaled_peer", broken_cleanup)
    with pytest.raises(RuntimeError, match="cleanup failed; stopping recovery"):
        asyncio.run(
            camera_stream.serve_camera(
                directory,
                None,
                None,
                resolution="hd",
                host="127.0.0.1",
                port=8554,
                timeout=5,
                ready=lambda urls: None,
            )
        )
    assert state["trace"].count("peer-open") == 1
    assert state["trace"][-1] == "rtsp-close"


def test_backoff_resets_after_sixty_seconds_of_healthy_video(bootstrap, monkeypatch):
    directory, state = bootstrap
    delays = []

    async def fail(rtsp, prepared, progress, **options):
        if prepared["attempt"] == 4:
            raise asyncio.CancelledError
        progress["stage"] = "media_receive"
        progress["last"]["video"] = 100
        progress["healthy_since"] = 39 if prepared["attempt"] == 3 else 100
        progress["peer"] = {}
        record_failure(progress["peer"], "dtls_closed")
        raise RuntimeError("Synthetic connection loss")

    def delay(failures):
        delays.append(failures)
        return 0

    monkeypatch.setattr(camera_stream, "run_attempt", fail)
    monkeypatch.setattr(camera_stream.recovery, "retry_delay", delay)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            camera_stream.serve_camera(
                directory,
                None,
                None,
                resolution="hd",
                host="127.0.0.1",
                port=8554,
                timeout=5,
                ready=lambda urls: None,
            )
        )
    assert delays == [1, 2, 1]
    assert state["trace"].count("rtsp-open") == 1


@pytest.mark.parametrize("rejected", [False, True])
def test_cancel_backoff_or_reject_access_without_restarting_login(
    bootstrap, monkeypatch, rejected
):
    directory, state = bootstrap

    async def failure(client):
        raise TuyaRequestError(
            "dummy-safe",
            category="access_rejected" if rejected else "http_network",
            retryable=not rejected,
        )

    monkeypatch.setattr(camera_stream, "get_app_info", failure)

    async def scenario():
        waiting = asyncio.Event()
        monkeypatch.setattr(
            camera_stream.recovery, "retry_delay", lambda n: waiting.set() or 60
        )
        task = asyncio.create_task(
            camera_stream.serve_camera(
                directory,
                None,
                None,
                resolution="hd",
                host="127.0.0.1",
                port=8554,
                timeout=5,
                ready=lambda urls: pytest.fail("Not connected"),
            )
        )
        if rejected:
            with pytest.raises(RuntimeError, match="auth refresh REGION EMAIL"):
                await task
        else:
            await asyncio.wait_for(waiting.wait(), 1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert len(state["http_clients"]) == 1
        assert state["trace"] == ["http-open", "http-close"]

    asyncio.run(scenario())


def test_status_traffic_accumulates_across_upstream_attempts(bootstrap, monkeypatch):
    directory, state = bootstrap
    calls = {}
    control_state = {"state": "connecting", "attempt": 0, "urls": []}

    async def packets(connection, formats, **options):
        attempt = len(state["peers"])
        calls[attempt] = calls.get(attempt, 0) + 1
        if calls[attempt] == 1:
            if attempt == 1:
                return [{"type": "video", "rtp": b"12345"}]
            return [{"type": "audio", "rtp": b"123"}]
        if attempt == 1:
            record_failure(state["peers"][-1], "dtls_closed")
            raise RuntimeError("WebRTC media connection failed.")
        raise asyncio.CancelledError

    monkeypatch.setattr(camera_stream, "next_packets", packets)
    monkeypatch.setattr(camera_stream.recovery, "retry_delay", lambda n: 0)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            camera_stream.serve_camera(
                directory,
                None,
                None,
                resolution="hd",
                host="127.0.0.1",
                port=8554,
                timeout=5,
                ready=lambda urls: None,
                control_state=control_state,
            )
        )
    traffic = control_state["traffic"]
    assert traffic["video_bytes"] == 5
    assert traffic["audio_bytes"] == 3
    assert traffic["started"] is not None
    snapshot = stream_diagnostics.traffic_snapshot(traffic)
    assert snapshot["total_bytes"] == 8
    assert snapshot["video_bytes"] == 5
    assert snapshot["audio_bytes"] == 3
    assert snapshot["elapsed_seconds"] >= 0


def test_rtsp_cli_status_prints_rtc_download(monkeypatch, tmp_path):
    from tuya_rtsp_bridge.runtime import bridge_control

    monkeypatch.setattr(
        bridge_control,
        "request",
        lambda directory, command: {
            "state": "streaming",
            "uptime_seconds": 65,
            "attempt": 1,
            "urls": ["rtsp://127.0.0.1:8554/Test/hd"],
            "last_error_category": "http_network",
            "last_error_stage": "config_fetch",
            "retry_delay_seconds": 5,
            "traffic": {
                "total_bytes": 1_500_000,
                "video_bytes": 1_400_000,
                "audio_bytes": 100_000,
                "elapsed_seconds": 10.0,
                "average_bps": 1_200_000.0,
            },
        },
    )
    result = CliRunner().invoke(main, ["--data-dir", str(tmp_path), "rtsp", "status"])
    assert result.exit_code == 0, result.output
    assert "Bridge: streaming" in result.output
    assert "Attempt: 1" in result.output
    assert "Cannot reach Tuya over the network." in result.output
    assert "category: http_network | stage: config_fetch | retry in 5s" in result.output
    assert "RTC download: 1.5 MB (video 1.4 MB, audio 100.0 kB)" in result.output
    assert "RTC average download: 1.20 Mbps" in result.output
    assert "rtsp://127.0.0.1:8554/Test/hd" in result.output


def test_control_state_publishes_safe_reconnecting_error(bootstrap, monkeypatch):
    directory, state = bootstrap
    control_state = {"state": "connecting", "attempt": 0, "urls": []}

    async def fail(rtsp, prepared, progress, **options):
        progress["stage"] = "media_receive"
        progress["peer"] = {}
        record_failure(progress["peer"], "dtls_closed")
        raise RuntimeError("Synthetic private native detail")

    monkeypatch.setattr(camera_stream, "run_attempt", fail)

    async def scenario():
        waiting = asyncio.Event()
        monkeypatch.setattr(
            camera_stream.recovery,
            "retry_delay",
            lambda n: waiting.set() or 60,
        )
        task = asyncio.create_task(
            camera_stream.serve_camera(
                directory,
                None,
                None,
                resolution="hd",
                host="127.0.0.1",
                port=8554,
                timeout=5,
                ready=lambda urls: pytest.fail("Not connected"),
                control_state=control_state,
            )
        )
        await asyncio.wait_for(waiting.wait(), 1)
        assert control_state["state"] == "reconnecting"
        assert control_state["last_error_category"] == "dtls_closed"
        assert control_state["last_error_stage"] == "media_receive"
        assert control_state["retry_delay_seconds"] == 60
        assert "Synthetic private native detail" not in str(control_state)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_rtsp_cli_missing_camera_safe_error_and_help(tmp_path):
    runner = CliRunner()
    result = runner.invoke(main, ["rtsp", "start", "--help"])
    assert (
        result.exit_code == 0
        and "127.0.0.1" in result.output
        and "8554" in result.output
    )
    result = runner.invoke(
        main, ["--data-dir", str(tmp_path / "missing"), "rtsp", "start"]
    )
    assert result.exit_code == 1 and "Run cameras refresh" in result.output
    assert not (tmp_path / "missing").exists()


def test_rtsp_cli_dispatch_and_keyboard_interrupt(monkeypatch, tmp_path):
    async def serve(directory, selector, user, **options):
        assert selector == "dummy-camera" and options["port"] == 8555
        options["ready"](["rtsp://127.0.0.1:8555/Test/hd"])
        raise KeyboardInterrupt

    monkeypatch.setattr(camera_stream, "serve_camera", serve)
    result = CliRunner().invoke(
        main,
        [
            "--data-dir",
            str(tmp_path),
            "rtsp",
            "start",
            "dummy-camera",
            "--port",
            "8555",
        ],
    )
    assert result.exit_code == 0, result.output
    assert (
        "rtsp://127.0.0.1:8555/Test/hd" in result.output and "Stopped." in result.output
    )


@pytest.mark.skipif(
    os.environ.get("TUYA_NATIVE_TESTS") != "1"
    or not shutil.which("ffprobe")
    or not shutil.which("ffmpeg"),
    reason="Opt-in GStreamer/FFmpeg RTSP check",
)
def test_native_rtsp_tcp_udp_and_decoded_generated_audio_video():
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("native_rtsp_probe.py"))],
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stderr[-1800:]
    assert json.loads(result.stdout) == {
        "rtsp_transports": ["tcp", "udp"],
        "video": "hevc",
        "audio": "pcm_s16be/8000/1",
        "decoded_both": True,
    }

    events = [
        json.loads(line)["event"]
        for line in result.stderr.splitlines()
        if line.startswith('{"timestamp":')
    ]
    for event in (
        "rtsp_client_connected",
        "rtsp_describe_request",
        "rtsp_setup_request",
        "rtsp_play_request",
        "rtsp_client_disconnected",
    ):
        assert event in events


@pytest.mark.skipif(
    os.environ.get("TUYA_NATIVE_TESTS") != "1",
    reason="Opt-in native bursty audio timing check",
)
def test_native_bursty_audio_preserves_samples_and_playback_spacing():
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("native_audio_probe.py"))],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr[-1800:]
    assert json.loads(result.stdout) == {
        "encodings": ["L16", "PCMU", "PCMA"],
        "packets_per_codec": 30,
        "rtp_spacing_ms": 40,
        "rtp_packets_unchanged": True,
        "samples_preserved": True,
    }


@pytest.mark.skipif(
    os.environ.get("TUYA_NATIVE_TESTS") != "1",
    reason="Opt-in RTSP wire audio latency check",
)
def test_native_rtsp_bursts_have_no_missing_audio_or_added_sample_pacing():
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("native_rtsp_audio_probe.py"))],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr[-1800:]
    report = json.loads(result.stdout)
    assert report["received"] >= 90
    assert report["missing"] == 0
    assert report["max_delivery_ms"] < 200
