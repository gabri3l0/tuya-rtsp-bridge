"""Startup bursts must drain bounded queues without dropping media."""

import asyncio
import struct
import threading

import pytest

from tuya_rtsp_bridge.media.rtp import MAX_PACKET_BATCH, next_packets, route_packet
from tuya_rtsp_bridge.media.webrtc.webrtc_peer import _schedule_native_event
from tuya_rtsp_bridge.media.webrtc.webrtc_signaling import _local_events
from tuya_rtsp_bridge.streaming import rtsp_server

FORMATS = {
    "video": {"encoding": "H265", "payload_type": 96},
    "audio": {"payload_type": 97, "swap_samples": True, "channels": 1},
}
STREAMS = {"video_ssrc": 1, "audio_ssrc": 2}


def packet(index):
    audio = index % 4 == 0
    payload = struct.pack("<h", index) if audio else b"\x02\x01" + bytes(1200)
    return (
        struct.pack("!BBHII", 0x80, 95, index, index * 320, 2 if audio else 1) + payload
    )


class _ReadyLoop:
    def __init__(self):
        self.callbacks = []

    def is_closed(self):
        return False

    def call_soon_threadsafe(self, callback, *args):
        self.callbacks.append((callback, args))

    def run_one(self):
        callback, args = self.callbacks.pop(0)
        callback(*args)


def test_native_callback_queue_overflow_wakes_peer_instead_of_crashing():
    async def scenario():
        loop = asyncio.get_running_loop()
        ready = _ReadyLoop()
        peer = {
            "closed": False,
            "events": asyncio.Queue(maxsize=2),
            "failure": loop.create_future(),
        }
        slots = threading.BoundedSemaphore(1)
        assert slots.acquire(blocking=False)
        overflowed = threading.Event()
        _schedule_native_event(
            peer,
            ready,
            slots,
            overflowed,
            {"type": "data", "data": b"dropped-during-burst"},
        )
        assert overflowed.is_set()
        ready.run_one()
        assert peer["failure_category"] == "callback_queue_overflow"
        assert peer["failure"].done()
        assert peer["failure"].result() == "WebRTC peer reported an error."

    asyncio.run(scenario())


def test_native_callback_slot_is_released_after_delivery():
    async def scenario():
        loop = asyncio.get_running_loop()
        ready = _ReadyLoop()
        peer = {
            "closed": False,
            "events": asyncio.Queue(maxsize=2),
            "failure": loop.create_future(),
        }
        slots = threading.BoundedSemaphore(1)
        overflowed = threading.Event()
        _schedule_native_event(
            peer, ready, slots, overflowed, {"type": "data", "data": b"kept"}
        )
        assert not overflowed.is_set()
        assert not slots.acquire(blocking=False)
        ready.run_one()
        assert peer["events"].get_nowait() == {"type": "data", "data": b"kept"}
        assert slots.acquire(blocking=False)

    asyncio.run(scenario())


def test_full_media_queue_waits_for_consumer_without_killing_connection():
    async def scenario():
        peer = {
            "events": asyncio.Queue(maxsize=64),
            "failure": asyncio.get_running_loop().create_future(),
        }
        output = asyncio.Queue(maxsize=64)
        connected = asyncio.get_running_loop().create_future()
        events = [{"type": "data", "data": bytes([index])} for index in range(65)]
        for event in events[:64]:
            peer["events"].put_nowait(event)
        pump = asyncio.create_task(
            _local_events({}, {}, peer, output, connected, "hd", True)
        )
        try:
            await asyncio.sleep(0)
            assert output.full()
            peer["events"].put_nowait(events[-1])
            await asyncio.sleep(0)
            assert not pump.done(), "A full queue should apply backpressure, not fail"
            received = []
            for _ in events:
                received.append(await asyncio.wait_for(output.get(), 1))
            assert received == events
            assert not peer["failure"].done()
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize("viewers", [False, True])
def test_large_mixed_startup_burst_preserves_packets_and_bounds_native_handoffs(
    monkeypatch, viewers
):
    async def scenario():
        loop = asyncio.get_running_loop()
        before = set(asyncio.all_tasks())
        peer = {"events": asyncio.Queue(maxsize=64), "failure": loop.create_future()}
        output = asyncio.Queue(maxsize=64)
        connection = {"events": output, "failure": peer["failure"], "streams": STREAMS}
        state = {
            "closed": False,
            "failure": loop.create_future(),
            "parameters": {},
            "formats": FORMATS,
            "lock": threading.RLock(),
            "runtime": {},
            "groups": [{"sources": {"audio": "audio", "video": "video"}}]
            if viewers
            else [],
        }
        originals = [packet(index) for index in range(512)]
        delivered, parsed = [], []
        invocations = 0

        async def invoke(runtime, function):
            nonlocal invocations
            invocations += 1
            await asyncio.sleep(0)  # Simulate the GLib thread handoff.
            return function()

        def push(state, source, data, **_options):
            delivered.append(data)
            return True

        monkeypatch.setattr(rtsp_server, "invoke", invoke)
        monkeypatch.setattr(rtsp_server, "_push", push)

        async def produce():
            for data in originals:
                await peer["events"].put({"type": "data", "data": data})

        tasks = [
            asyncio.create_task(produce()),
            asyncio.create_task(
                _local_events({}, {}, peer, output, loop.create_future(), "hd", True)
            ),
        ]
        try:
            while len(parsed) < len(originals):
                batch = await next_packets(connection, FORMATS, timeout=1)
                assert 1 <= len(batch) <= MAX_PACKET_BATCH
                parsed.extend(item["rtp"] for item in batch)
                await rtsp_server.push_packets(state, batch)
            assert parsed == [
                route_packet(data, STREAMS, FORMATS)["rtp"] for data in originals
            ]
            if viewers:
                assert delivered == parsed
                assert 0 < invocations < len(originals) // 4
            else:
                assert delivered == [] and invocations == 0
            assert not peer["failure"].done()
            assert output.maxsize == peer["events"].maxsize == 64
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        assert set(asyncio.all_tasks()) == before

    asyncio.run(asyncio.wait_for(scenario(), 3))


def test_batch_does_not_wait_to_fill_and_counts_bad_trailing_events():
    async def scenario():
        queue = asyncio.Queue(maxsize=64)
        connection = {
            "events": queue,
            "streams": STREAMS,
            "failure": asyncio.get_running_loop().create_future(),
        }
        queue.put_nowait({"type": "data", "data": packet(0)})
        queue.put_nowait({"type": "data", "data": b"bad"})
        queue.put_nowait({"type": "text", "data": "dummy"})
        batch = await asyncio.wait_for(next_packets(connection, FORMATS), 0.1)
        assert len(batch) == 1
        assert connection["packet_counts"]["malformed"] == 1
        assert queue.empty()
        connection["failure"].set_result("dummy-private")
        queue.put_nowait({"type": "data", "data": packet(1)})
        with pytest.raises(RuntimeError, match="WebRTC media connection failed"):
            await next_packets(connection, FORMATS)

    asyncio.run(scenario())


def test_no_viewer_fast_path_retains_parameter_packets_and_invalid_batch_is_atomic():
    async def scenario():
        state = {
            "closed": False,
            "failure": asyncio.get_running_loop().create_future(),
            "parameters": {},
            "groups": [],
            "formats": FORMATS,
            "lock": threading.RLock(),
        }
        vps = struct.pack("!BBHII", 0x80, 96, 1, 1, 1) + b"\x40\x01dummy"
        await rtsp_server.push_packets(state, [{"type": "video", "rtp": vps}])
        assert state["parameters"] == {32: vps}
        with pytest.raises(ValueError, match="Invalid RTSP packet type"):
            await rtsp_server.push_packets(
                state, [{"type": "video", "rtp": vps}, {"type": "bad", "rtp": b""}]
            )
        for count in (0, MAX_PACKET_BATCH + 1):
            with pytest.raises(ValueError, match="batch size"):
                await rtsp_server.push_packets(
                    state, [{"type": "video", "rtp": vps}] * count
                )

    asyncio.run(scenario())


def test_video_pts_follow_camera_rtp_timestamps_in_one_arrival_batch(monkeypatch):
    async def scenario():
        loop = asyncio.get_running_loop()
        state = {
            "closed": False,
            "failure": loop.create_future(),
            "parameters": {},
            "formats": FORMATS,
            "lock": threading.RLock(),
            "runtime": {},
            "groups": [{"sources": {"video": "video", "audio": "audio"}}],
        }
        pushed = []

        async def invoke(runtime, function):
            return function()

        def push(state, source, data, *, discontinuity=False, pts=None):
            pushed.append((data, pts))
            return True

        monkeypatch.setattr(rtsp_server, "invoke", invoke)
        monkeypatch.setattr(rtsp_server, "_push", push)
        packets = [
            {
                "type": "video",
                "rtp": struct.pack("!BBHII", 0x80, 96, index + 1, index * 7500, 1)
                + b"\x02\x01dummy",
            }
            for index in range(4)
        ]
        await rtsp_server.push_packets(state, packets)
        assert [pts for _, pts in pushed] == [
            0,
            83_333_333,
            166_666_666,
            250_000_000,
        ]
        assert [data for data, _ in pushed] == [packet["rtp"] for packet in packets]

    asyncio.run(scenario())


def test_full_output_pump_can_be_cancelled_without_leaking_tasks():
    async def scenario():
        before = set(asyncio.all_tasks())
        peer = {"events": asyncio.Queue(maxsize=64)}
        output = asyncio.Queue(maxsize=1)
        output.put_nowait({"type": "data", "data": b"one"})
        peer["events"].put_nowait({"type": "data", "data": b"two"})
        pump = asyncio.create_task(
            _local_events({}, {}, peer, output, None, "hd", True)
        )
        await asyncio.sleep(0)
        pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)
        assert set(asyncio.all_tasks()) == before

    asyncio.run(scenario())
