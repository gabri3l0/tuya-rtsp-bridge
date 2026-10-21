"""Synthetic HEVC control replies and handshake lifetimes, no native dependency."""

import asyncio
import json

import pytest

from tuya_rtsp_bridge.media.webrtc import hevc_channel


def recv(video=0, audio=123):
    return json.dumps(
        {
            "type": "recv",
            "msg": json.dumps({"video": {"ssrc": video}, "audio": {"ssrc": audio}}),
        }
    )


def test_exact_go_control_bytes_and_nested_recv_string():
    assert hevc_channel.control_message("codec") == b'{"type":"codec","msg":""}'
    assert hevc_channel.reply_to('{"type":"codec","msg":"dummy-format"}') == (
        b'{"type":"start","msg":"frame"}',
        None,
    )
    assert hevc_channel.reply_to(recv(0, 0xFFFFFFFF)) == (
        b'{"type":"complete","msg":""}',
        {"video_ssrc": 0, "audio_ssrc": 0xFFFFFFFF},
    )
    assert hevc_channel.reply_to('{"type":"heartbeat","msg":""}') == (None, None)


@pytest.mark.parametrize(
    "video,audio",
    [
        (None, 1),
        (-1, 1),
        (2**32, 1),
        (True, 1),
        ("123", 1),
        (1, None),
        (1, -1),
        (1, False),
        (123, 123),
    ],
)
def test_invalid_or_ambiguous_ssrc_is_rejected(video, audio):
    with pytest.raises(ValueError, match="Invalid HEVC"):
        hevc_channel.reply_to(recv(video, audio))


@pytest.mark.parametrize(
    "text",
    [
        None,
        "dummy-secret",
        "null",
        "[]",
        "{}",
        '{"type":"recv","msg":{}}',
        '{"type":"recv","msg":"dummy-secret"}',
        '{"type":"recv","msg":"{}"}',
        '{"type":"codec","msg":null}',
        '{"type":"recv","msg":"\\ud800"}',
        "x" * (hevc_channel.MAX_CONTROL_BYTES + 1),
    ],
)
def test_malformed_control_reply_does_not_echo_payload(text):
    with pytest.raises(ValueError) as error:
        hevc_channel.reply_to(text)
    assert "dummy-secret" not in str(error.value)


def test_handshake_waits_for_open_ignores_noise_and_acknowledges_recv(monkeypatch):
    async def scenario():
        events = asyncio.Queue()
        connection = {
            "peer": {},
            "events": events,
            "failure": asyncio.get_running_loop().create_future(),
        }
        sent = []

        async def send(peer, payload):
            assert peer is connection["peer"]
            request = json.loads(payload)
            sent.append(request)
            if request["type"] == "codec":
                events.put_nowait(
                    {"type": "channel-open"}
                )  # duplicate open must not resend codec
                events.put_nowait(
                    {"type": "text", "data": '{"type":"heartbeat","msg":""}'}
                )
                events.put_nowait({"type": "text", "data": '{"type":"codec","msg":""}'})
            elif request["type"] == "start":
                events.put_nowait({"type": "data", "data": b"early-unclassified-media"})
                events.put_nowait({"type": "text", "data": recv()})

        monkeypatch.setattr(hevc_channel.webrtc_peer, "send_binary", send)
        events.put_nowait({"type": "channel-open"})
        streams = await hevc_channel.handshake(connection, timeout=0.2)
        assert streams == {"video_ssrc": 0, "audio_ssrc": 123}
        assert sent == [
            {"type": "codec", "msg": ""},
            {"type": "start", "msg": "frame"},
            {"type": "complete", "msg": ""},
        ]

    asyncio.run(scenario())


@pytest.mark.parametrize("failed_send", ["codec", "start", "complete"])
def test_failed_control_send_never_returns_readiness(monkeypatch, failed_send):
    async def scenario():
        events = asyncio.Queue()
        connection = {
            "peer": {},
            "events": events,
            "failure": asyncio.get_running_loop().create_future(),
        }

        async def send(peer, payload):
            request = json.loads(payload)
            if request["type"] == failed_send:
                raise RuntimeError("Synthetic send failure")
            if request["type"] == "codec":
                events.put_nowait({"type": "text", "data": '{"type":"codec","msg":""}'})
            elif request["type"] == "start":
                events.put_nowait({"type": "text", "data": recv()})

        monkeypatch.setattr(hevc_channel.webrtc_peer, "send_binary", send)
        events.put_nowait({"type": "channel-open"})
        with pytest.raises(RuntimeError, match="Synthetic send failure"):
            await hevc_channel.handshake(connection, timeout=0.2)

    asyncio.run(scenario())


def test_peer_failure_wakes_handshake(monkeypatch):
    async def scenario():
        connection = {
            "peer": {},
            "events": asyncio.Queue(),
            "failure": asyncio.get_running_loop().create_future(),
        }
        task = asyncio.create_task(hevc_channel.handshake(connection, timeout=1))
        await asyncio.sleep(0)
        connection["failure"].set_result("dummy-secret")
        with pytest.raises(RuntimeError, match="WebRTC failed") as error:
            await asyncio.wait_for(task, 0.2)
        assert "dummy-secret" not in str(error.value)

    asyncio.run(scenario())


def test_handshake_deadline_and_cancellation_release_queue_waiters():
    async def scenario():
        connection = {
            "peer": {},
            "events": asyncio.Queue(),
            "failure": asyncio.get_running_loop().create_future(),
        }
        before = set(asyncio.all_tasks())
        with pytest.raises(RuntimeError, match="timed out"):
            await hevc_channel.handshake(connection, timeout=0.001)
        task = asyncio.create_task(hevc_channel.handshake(connection, timeout=1))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)
        assert set(asyncio.all_tasks()) == before

    asyncio.run(scenario())


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_invalid_deadlines_fail_without_waiting(timeout):
    async def scenario():
        with pytest.raises(ValueError):
            await hevc_channel.handshake({}, timeout=timeout)

    asyncio.run(scenario())
