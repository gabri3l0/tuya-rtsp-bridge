"""ICE conversion and negotiation lifecycle without native imports or network."""

import asyncio
import json
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from tuya_rtsp_bridge.logging import configure_logging
from tuya_rtsp_bridge.media.webrtc import webrtc_peer, webrtc_signaling
from tuya_rtsp_bridge.signaling import mqtt_transport
from tuya_rtsp_bridge.signaling.messages import new_session
from tuya_rtsp_bridge.streaming import recovery


def test_ice_uri_conversion_and_secret_escaping():
    settings = webrtc_peer.ice_settings(
        [
            {"urls": "stun:stun.invalid:3478"},
            {"urls": "stun:second.invalid:3478"},
            {
                "urls": "turn:turn.invalid:3478?transport=tcp",
                "username": "dummy:user",
                "credential": "dummy@pass/word",
            },
            {"urls": "turns://turn.invalid:5349", "username": "u", "credential": "p"},
        ]
    )
    assert settings == {
        "stun": "stun://stun.invalid:3478",
        "turn": [
            "turn://dummy%3Auser:dummy%40pass%2Fword@turn.invalid:3478?transport=tcp",
            "turns://u:p@turn.invalid:5349",
        ],
    }


@pytest.mark.parametrize(
    "server",
    [
        None,
        {},
        {"urls": "https://dummy-secret"},
        {"urls": "stun:"},
        {"urls": "stun:dummy.invalid:99999"},
        {"urls": "stun:user:dummy-secret@host.invalid"},
        {"urls": "stun:host.invalid/path"},
        {"urls": "stuns:host.invalid"},
        {"urls": "turn:host.invalid?transport=other"},
        {"urls": "turn:host.invalid"},
        {"urls": "turn:host.invalid", "username": "u", "credential": None},
    ],
)
def test_invalid_ice_does_not_echo_credentials(server):
    with pytest.raises(ValueError) as error:
        webrtc_peer.ice_settings([server])
    assert "dummy-secret" not in str(error.value)


@pytest.fixture
def fake(monkeypatch):
    state = SimpleNamespace(
        sent=[],
        applied=[],
        registered=False,
        closed=False,
        removed=False,
        mode="success",
        idle=False,
        idle_seen=False,
    )

    @asynccontextmanager
    async def open_peer(servers, **options):
        assert servers == []
        state.hevc = options["hevc"]
        state.channel_sent = []
        state.peer = {
            "events": asyncio.Queue(maxsize=4),
            "queue_size": 4,
            "failure": asyncio.get_running_loop().create_future(),
        }
        state.remote = asyncio.Queue()
        try:
            yield state.peer
        finally:
            state.closed = True

    async def create_offer(peer):
        if state.mode == "offer_error":
            raise RuntimeError("Synthetic offer failure")
        peer["events"].put_nowait(
            {"type": "ice", "candidate": "candidate:dummy-local", "index": 0}
        )
        return "dummy-local-sdp"

    async def set_answer(peer, answer):
        state.applied.append(("answer", answer))
        if state.mode == "answer_error":
            raise RuntimeError("Synthetic answer failure")
        peer["events"].put_nowait({"type": "state", "state": "connected"})
        if state.hevc:
            peer["events"].put_nowait({"type": "channel-open"})

    async def send_binary(peer, payload):
        message = json.loads(payload)
        state.channel_sent.append(message)
        if state.mode == "complete_error" and message["type"] == "complete":
            raise RuntimeError("Synthetic completion failure")
        if state.mode == "codec_timeout":
            return
        if message["type"] == "codec":
            text = json.dumps({"type": "codec", "msg": "dummy-format"})
        elif message["type"] == "start":
            text = json.dumps(
                {
                    "type": "recv",
                    "msg": json.dumps({"video": {"ssrc": 0}, "audio": {"ssrc": 123}}),
                }
            )
        else:
            return
        peer["events"].put_nowait({"type": "text", "data": text})

    async def add_candidate(peer, candidate):
        state.applied.append(("candidate", candidate))

    def add_session(transport, session):
        state.registered = True

    def remove_session(transport, session_id):
        state.removed = True

    async def publish_message(transport, sid, packet):
        state.sent.append(packet)
        if packet["data"]["header"]["type"] == "offer":
            if state.mode == "publish_error":
                raise RuntimeError("Synthetic publish failure")
            if state.mode == "peer_error":
                state.peer["events"].put_nowait({"type": "error"})
            if state.mode == "candidate_overflow":
                for _ in range(5):
                    state.remote.put_nowait(
                        {"type": "candidate", "candidate": "candidate:dummy-early"}
                    )
            if state.mode not in ("timeout", "peer_error", "candidate_overflow"):
                state.remote.put_nowait(
                    {"type": "candidate", "candidate": "candidate:dummy-remote"}
                )
                state.remote.put_nowait({"type": "answer", "sdp": "dummy-remote-sdp"})

    async def next_event(transport, sid):
        if state.idle and not state.idle_seen:
            state.idle_seen = True
            raise RuntimeError("MQTT camera event timed out.")
        return await state.remote.get()

    monkeypatch.setattr(webrtc_signaling.webrtc_peer, "open_peer", open_peer)
    monkeypatch.setattr(webrtc_signaling.webrtc_peer, "create_offer", create_offer)
    monkeypatch.setattr(webrtc_signaling.webrtc_peer, "set_answer", set_answer)
    monkeypatch.setattr(webrtc_signaling.webrtc_peer, "send_binary", send_binary)
    monkeypatch.setattr(webrtc_signaling.webrtc_peer, "add_candidate", add_candidate)
    monkeypatch.setattr(webrtc_signaling.mqtt_transport, "add_session", add_session)
    monkeypatch.setattr(
        webrtc_signaling.mqtt_transport, "remove_session", remove_session
    )
    monkeypatch.setattr(
        webrtc_signaling.mqtt_transport, "publish_message", publish_message
    )
    monkeypatch.setattr(webrtc_signaling.mqtt_transport, "next_event", next_event)
    return state


def camera_session():
    return new_session(
        "dummy-msid",
        "dummy-device",
        {"motoId": "dummy-moto", "auth": "dummy-auth", "p2pConfig": {"ices": []}},
    )


def test_default_peer_queues_are_larger_and_bounded(monkeypatch):
    @asynccontextmanager
    async def runtime(timeout=10):
        yield {"loop": asyncio.get_running_loop()}

    async def invoke(runtime, function, *args):
        return None

    monkeypatch.setattr(webrtc_peer, "open_runtime", runtime)
    monkeypatch.setattr(webrtc_peer, "invoke", invoke)

    async def scenario():
        async with webrtc_peer.open_peer([]) as peer:
            assert webrtc_peer.DEFAULT_QUEUE_SIZE == 512
            assert peer["queue_size"] == peer["events"].maxsize == 512

    asyncio.run(scenario())


def test_native_release_closes_channel_then_clears_wrapper_references(monkeypatch):
    calls = []

    class Element:
        def __init__(self, name):
            self.name = name

        def disconnect(self, handler):
            calls.append((self.name, "disconnect", handler))

        def close(self):
            calls.append((self.name, "close"))

        def remove_signal_watch(self):
            calls.append((self.name, "remove-signal-watch"))

        def set_state(self, state):
            calls.append((self.name, "set-state", state))

    channel, bus = Element("channel"), Element("bus")
    webrtc, pipeline = Element("webrtc"), Element("pipeline")
    peer = {
        "handlers": [(channel, 1), (bus, 2)],
        "event": lambda *_: None,
        "channel": channel,
        "bus": bus,
        "webrtc": webrtc,
        "pipeline": pipeline,
    }
    glib = object()
    runtime = {
        "Gst": SimpleNamespace(State=SimpleNamespace(NULL="NULL")),
        "GLib": glib,
    }

    def stabilize(element):
        assert element is webrtc
        calls.append(("webrtc", "stabilize"))
        return True

    def close_ice_agent(element, runtime_glib):
        assert element is webrtc and runtime_glib is glib
        calls.append(("webrtc", "close-ice-agent"))
        return True

    monkeypatch.setattr(webrtc_peer.native_teardown, "stabilize", stabilize)
    monkeypatch.setattr(webrtc_peer.native_teardown, "close_ice_agent", close_ice_agent)

    webrtc_peer._release_peer(runtime, peer)

    assert calls == [
        ("channel", "disconnect", 1),
        ("bus", "disconnect", 2),
        ("webrtc", "stabilize"),
        ("channel", "close"),
        ("bus", "remove-signal-watch"),
        ("pipeline", "set-state", "NULL"),
        ("webrtc", "close-ice-agent"),
    ]
    assert peer == {"handlers": []}


def test_native_release_without_channel_still_closes_ice_agent(monkeypatch):
    calls = []

    class Element:
        def __init__(self, name):
            self.name = name

        def remove_signal_watch(self):
            calls.append((self.name, "remove-signal-watch"))

        def set_state(self, state):
            calls.append((self.name, "set-state", state))

    bus, webrtc, pipeline = Element("bus"), Element("webrtc"), Element("pipeline")
    peer = {"handlers": [], "bus": bus, "webrtc": webrtc, "pipeline": pipeline}
    runtime = {"Gst": SimpleNamespace(State=SimpleNamespace(NULL="NULL"))}

    def stabilize(element):
        assert element is webrtc
        calls.append(("webrtc", "stabilize"))
        return False

    def close_ice_agent(element, runtime_glib):
        assert element is webrtc and runtime_glib is None
        calls.append(("webrtc", "close-ice-agent"))
        return False

    monkeypatch.setattr(webrtc_peer.native_teardown, "stabilize", stabilize)
    monkeypatch.setattr(webrtc_peer.native_teardown, "close_ice_agent", close_ice_agent)

    webrtc_peer._release_peer(runtime, peer)

    assert calls == [
        ("webrtc", "stabilize"),
        ("bus", "remove-signal-watch"),
        ("pipeline", "set-state", "NULL"),
        ("webrtc", "close-ice-agent"),
    ]
    assert peer == {"handlers": []}


def test_watch_dtls_stabilizes_before_reading_transport(monkeypatch):
    calls = []

    class WebRTC:
        def get_property(self, name):
            calls.append(("webrtc", "get-property", name))
            return None

    peer = {"runtime": {}, "handlers": []}

    async def invoke(runtime, function, *args):
        return function(*args)

    def stabilize(element):
        calls.append(("webrtc", "stabilize"))
        return True

    monkeypatch.setattr(webrtc_peer, "invoke", invoke)
    monkeypatch.setattr(webrtc_peer.native_teardown, "stabilize", stabilize)
    peer["webrtc"] = WebRTC()

    asyncio.run(webrtc_peer.watch_dtls(peer))

    assert calls == [
        ("webrtc", "stabilize"),
        ("webrtc", "get-property", "sctp-transport"),
    ]
    assert peer["handlers"] == []


@pytest.mark.parametrize("hevc", [False, True])
def test_candidate_order_media_handoff_and_cleanup(fake, hevc):
    async def scenario():
        async with webrtc_signaling.signaled_peer(
            {}, camera_session(), resolution="hd", stream_type=2, hevc=hevc, timeout=0.2
        ) as connection:
            assert fake.registered
            if hevc:
                assert connection["streams"] == {"video_ssrc": 0, "audio_ssrc": 123}
                assert [message["type"] for message in fake.channel_sent] == [
                    "codec",
                    "start",
                    "complete",
                ]
            assert fake.applied == [
                ("answer", "dummy-remote-sdp"),
                ("candidate", "candidate:dummy-remote"),
            ]
            assert fake.sent[0]["data"]["header"]["type"] == "offer"
            assert fake.sent[0]["data"]["msg"]["stream_type"] == (0 if hevc else 2)
            fake.peer["events"].put_nowait(
                {"type": "text", "data": "dummy-codec-message"}
            )
            assert await asyncio.wait_for(connection["events"].get(), 0.2) == {
                "type": "text",
                "data": "dummy-codec-message",
            }
            fake.remote.put_nowait(
                {"type": "candidate", "candidate": "candidate:dummy-later"}
            )
            await asyncio.sleep(0)
            assert fake.applied[-1] == ("candidate", "candidate:dummy-later")
        assert fake.removed and fake.closed
        assert fake.sent[-1]["data"]["header"]["type"] == "disconnect"
        controls = [packet["data"]["header"]["type"] for packet in fake.sent]
        assert ("resolution" in controls) is (not hevc)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "mode",
    [
        "timeout",
        "offer_error",
        "answer_error",
        "publish_error",
        "peer_error",
        "candidate_overflow",
        "complete_error",
        "codec_timeout",
    ],
)
def test_negotiation_failures_release_owned_resources(fake, mode):
    fake.mode = mode

    async def scenario():
        with pytest.raises(RuntimeError):
            async with webrtc_signaling.signaled_peer(
                {},
                camera_session(),
                resolution="hd",
                stream_type=2,
                hevc=True,
                timeout=0.02,
            ):
                pytest.fail("Failed negotiation cannot yield a connected peer")
        assert fake.closed and fake.removed

    asyncio.run(scenario())


def test_idle_mqtt_is_not_a_camera_failure(fake):
    fake.idle = True

    async def scenario():
        async with webrtc_signaling.signaled_peer(
            {},
            camera_session(),
            resolution="sd",
            stream_type=4,
            hevc=False,
            timeout=0.2,
        ) as connection:
            assert fake.idle_seen
            assert not connection["failure"].done()

    asyncio.run(scenario())


def test_idle_camera_timeout_does_not_mask_later_real_failure(monkeypatch):
    async def scenario():
        camera = camera_session()
        idle = asyncio.Event()
        real_next_event = mqtt_transport.next_event

        async def short_next_event(state, session_id):
            try:
                return await real_next_event(state, session_id, timeout=0.01)
            except RuntimeError:
                idle.set()
                raise

        monkeypatch.setattr(mqtt_transport, "next_event", short_next_event)
        loop = asyncio.get_running_loop()
        transport = {
            "closed": False,
            "failure": loop.create_future(),
            "sessions": {
                camera["session_id"]: {
                    "queue": asyncio.Queue(),
                    "receiving": False,
                }
            },
        }
        peer = {
            "events": asyncio.Queue(),
            "queue_size": 4,
            "failure": loop.create_future(),
        }
        task = asyncio.create_task(
            webrtc_signaling._remote_events(transport, camera, peer)
        )
        await asyncio.wait_for(idle.wait(), 1)
        assert not task.done()
        assert "failure_category" not in transport
        assert "failure_category" not in peer
        transport["sessions"][camera["session_id"]]["queue"].put_nowait(
            {"type": "disconnect"}
        )
        with pytest.raises(RuntimeError, match="Camera disconnected"):
            await asyncio.wait_for(task, 0.2)
        assert peer["failure_category"] == "remote_disconnect"
        progress = {
            "stage": "media_receive",
            "peer": peer,
            "transport": transport,
        }
        assert recovery.classify_failure(progress, RuntimeError()) == {
            "category": "remote_disconnect",
            "retryable": True,
        }

    asyncio.run(scenario())


def test_disconnect_after_negotiation_is_observable(fake):
    async def scenario():
        async with webrtc_signaling.signaled_peer(
            {}, camera_session(), resolution="hd", stream_type=2, hevc=True, timeout=0.2
        ) as connection:
            fake.remote.put_nowait({"type": "disconnect"})
            assert (
                await asyncio.wait_for(connection["failure"], 0.2)
                == "WebRTC signaling failed."
            )
            assert connection["peer"]["failure_category"] == "remote_disconnect"

    asyncio.run(scenario())


@pytest.mark.parametrize("level", ["INFO", "DEBUG"])
def test_native_stats_polling_is_debug_only_and_attempt_is_forwarded(
    fake, monkeypatch, level
):
    configure_logging(level)
    sampled = []

    async def monitor(peer):
        sampled.append(peer["attempt"])
        await asyncio.Future()

    monkeypatch.setattr(webrtc_signaling, "monitor_route", monitor)

    async def scenario():
        before = set(asyncio.all_tasks())
        async with webrtc_signaling.signaled_peer(
            {},
            camera_session(),
            resolution="hd",
            stream_type=2,
            hevc=True,
            timeout=0.2,
            attempt=7,
        ):
            await asyncio.sleep(0)
            assert sampled == ([7] if level == "DEBUG" else [])
        assert set(asyncio.all_tasks()) == before
        assert fake.closed and fake.removed

    try:
        asyncio.run(scenario())
    finally:
        configure_logging()


@pytest.mark.parametrize(
    "event,category",
    [
        ({"type": "state", "state": "disconnected"}, "peer_state"),
        ({"type": "state", "state": "closed"}, "peer_state"),
        ({"type": "error", "category": "data_channel_closed"}, "data_channel_closed"),
        ({"type": "error", "category": "data_channel_error"}, "data_channel_error"),
    ],
)
def test_established_peer_failure_retains_origin(fake, event, category):
    async def scenario():
        diagnostics = {}
        async with webrtc_signaling.signaled_peer(
            {},
            camera_session(),
            resolution="hd",
            stream_type=2,
            hevc=True,
            timeout=0.2,
            diagnostics=diagnostics,
        ) as connection:
            fake.peer["events"].put_nowait(event)
            assert (
                await asyncio.wait_for(connection["failure"], 0.2)
                == "WebRTC signaling failed."
            )
            assert diagnostics["peer"]["failure_category"] == category
        assert fake.closed and fake.removed

    asyncio.run(scenario())


def test_negotiation_cancellation_cleans_up(fake):
    fake.mode = "timeout"

    async def scenario():
        async def owner():
            async with webrtc_signaling.signaled_peer(
                {},
                camera_session(),
                resolution="hd",
                stream_type=2,
                hevc=True,
                timeout=10,
            ):
                pytest.fail("No answer sent")

        task = asyncio.create_task(owner())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert fake.closed and fake.removed

    asyncio.run(scenario())


def test_invalid_selection_allocates_no_peer(fake):
    async def scenario():
        with pytest.raises(ValueError):
            async with webrtc_signaling.signaled_peer(
                {}, camera_session(), resolution="invalid", stream_type=2, hevc=True
            ):
                pytest.fail("Invalid resolution")
        assert not fake.registered and not hasattr(fake, "peer")

    asyncio.run(scenario())


@pytest.mark.skipif(
    os.environ.get("TUYA_NATIVE_TESTS") != "1",
    reason="Opt-in installed GStreamer smoke test",
)
def test_native_offer_answer_local_ice_and_glib_cleanup():
    script = Path(__file__).with_name("native_webrtc_probe.py")
    result = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr[-1500:]
    assert "libnice-WARNING" not in result.stderr
    assert "g_object_unref" not in result.stderr
    assert "CRITICAL" not in result.stderr
    report = json.loads(result.stdout)
    assert report == {
        "selected_route": True,
        "h264_offer": True,
        "hevc_offer": True,
        "hevc_handshake": True,
        "binary_channel": True,
        "rtp_audio_conversion": True,
        "local_peers_connected": True,
        "glib_workers_stopped": True,
        "repeated_cleanup": True,
        "turn_cleanup": True,
    }
