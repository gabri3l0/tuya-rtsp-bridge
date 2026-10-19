"""Saved-camera bootstrap and RTSP launch checks; native delivery is opt-in."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge import camera_stream, storage
from tuya_rtsp_bridge.cli import main
from tuya_rtsp_bridge.rtp_media import select_media
from tuya_rtsp_bridge.rtsp_server import (
    _cache_parameters,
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
    assert "rtph265depay ! rtph265pay name=pay0 pt=96" in launch
    assert "rtppassthroughpay name=pay1 pt=97" in launch
    assert "decodebin" not in launch and "enc " not in launch
    assert "max-buffers=64" in launch and "block=false" in launch
    for codec, pt in ((105, 0), (106, 8)):
        assert f"rtppassthroughpay name=pay1 pt={pt}" in launch_description(
            select_media(skill(audio=codec), "hd")
        )


def test_parameter_cache_does_not_replace_aggregation_with_unrelated_frames():
    import struct

    state = {"formats": select_media(skill(), "hd"), "parameters": {}}

    def packet(payload):
        return struct.pack("!BBHII", 0x80, 96, 1, 1, 0) + payload

    vps = packet(bytes([32 << 1, 1]) + b"dummy")
    _cache_parameters(state, vps)
    assert state["parameters"][32] == vps
    aggregation = packet(
        bytes([48 << 1, 1]) + b"\x00\x04" + bytes([33 << 1, 1]) + b"xx"
    )
    _cache_parameters(state, aggregation)
    unrelated = packet(bytes([48 << 1, 1]) + b"\x00\x04\x02\x01xx")
    _cache_parameters(state, unrelated)
    assert state["parameters"][48] == aggregation


@pytest.fixture
def bootstrap(saved, monkeypatch):
    directory, camera = saved
    trace = []
    state = {"trace": trace, "codec": 4, "mode": "success", "packets": 0}

    @asynccontextmanager
    async def http(region, data):
        trace.append("http-open")
        yield object()
        trace.append("http-close")

    async def app_info(client):
        return {}

    async def credentials(client):
        return {"msid": "dummy-msid", "password": "dummy-secret"}

    async def config(client, device):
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
            yield {"urls": ["rtsp://127.0.0.1:8554/Security_Camera/hd"]}
        finally:
            trace.append("rtsp-close")

    @asynccontextmanager
    async def mqtt(settings, **options):
        assert settings["username"] == "web_dummy-msid"
        trace.append("mqtt-open")
        try:
            if state["mode"] == "mqtt-error":
                raise RuntimeError("MQTT failed.")
            yield {}
        finally:
            trace.append("mqtt-close")

    @asynccontextmanager
    async def peer(transport, session, **options):
        assert options["hevc"] and options["resolution"] == "hd"
        trace.append("peer-open")
        try:
            yield {}
        finally:
            trace.append("peer-close")

    async def next_packet(connection, formats, **options):
        state["packets"] += 1
        if state["mode"] == "media-error":
            raise RuntimeError("Camera media packet timed out.")
        if state["packets"] > 1:
            raise asyncio.CancelledError
        return {"type": "video", "rtp": b"synthetic"}

    async def push(rtsp, packet):
        trace.append("push")

    for name, value in {
        "create_client": http,
        "get_app_info": app_info,
        "get_mqtt_config": credentials,
        "get_webrtc_config": config,
        "open_rtsp": rtsp,
        "open_mqtt": mqtt,
        "signaled_peer": peer,
        "next_packet": next_packet,
        "push_packet": push,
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


@pytest.mark.parametrize("mode", ["bind-error", "mqtt-error", "media-error"])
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


def test_rtsp_cli_dispatch_and_keyboard_interrupt(monkeypatch):
    async def serve(directory, selector, user, **options):
        assert selector == "dummy-camera" and options["port"] == 8555
        options["ready"](["rtsp://127.0.0.1:8555/Test/hd"])
        raise KeyboardInterrupt

    monkeypatch.setattr(camera_stream, "serve_camera", serve)
    result = CliRunner().invoke(
        main, ["rtsp", "start", "dummy-camera", "--port", "8555"]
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
