"""Opt-in subprocess smoke: synthetic SDP/ICE only, no Tuya or external servers."""

import asyncio
import gc
import json
import struct
import threading

from tuya_rtsp_bridge.media.formats import select_media
from tuya_rtsp_bridge.media.rtp import next_packet
from tuya_rtsp_bridge.media.webrtc.hevc_channel import handshake
from tuya_rtsp_bridge.media.webrtc.route_diagnostics import selected_route
from tuya_rtsp_bridge.media.webrtc.webrtc_peer import (
    _description,
    _promise,
    add_candidate,
    create_offer,
    open_peer,
    set_answer,
    watch_dtls,
)
from tuya_rtsp_bridge.runtime.gst_runtime import invoke


async def run():
    report = {}
    async with open_peer([], timeout=5) as peer:
        text = await create_offer(peer)
        assert "m=audio" in text and "PCMU/8000" in text and "PCMA/8000" in text
        assert (
            "m=video" in text and "H264/90000" in text and "m=application" not in text
        )
        assert "a=sendrecv" in text.split("m=audio", 1)[1].split("m=video", 1)[0]
        report["h264_offer"] = True
    async with (
        open_peer([], hevc=True, timeout=5) as left,
        open_peer([], timeout=5) as right,
    ):
        camera_messages = asyncio.Queue(maxsize=8)

        def install_camera():
            def on_channel(_webrtc, channel):
                def on_data(_channel, value):
                    right["runtime"]["loop"].call_soon_threadsafe(
                        camera_messages.put_nowait, (channel, bytes(value.get_data()))
                    )

                right["handlers"].append(
                    (channel, channel.connect("on-message-data", on_data))
                )

            right["handlers"].append(
                (
                    right["webrtc"],
                    right["webrtc"].connect("on-data-channel", on_channel),
                )
            )

        await invoke(right["runtime"], install_camera)
        offer = await create_offer(left)
        assert "m=application" in offer and "a=sctp-port:" in offer
        assert left["channel"].get_property("ordered") is True
        assert left["channel"].get_property("max-retransmits") == 5
        report["hevc_offer"] = True
        desc = await invoke(
            right["runtime"],
            _description,
            right,
            offer,
            right["runtime"]["GstWebRTC"].WebRTCSDPType.OFFER,
        )
        await _promise(right, "set-remote-description", desc)
        answer = await _promise(right, "create-answer")
        desc = await invoke(
            right["runtime"],
            _description,
            right,
            answer,
            right["runtime"]["GstWebRTC"].WebRTCSDPType.ANSWER,
        )
        await _promise(right, "set-local-description", desc)
        await set_answer(left, answer)

        left_events, right_events = asyncio.Queue(maxsize=64), asyncio.Queue(maxsize=64)
        left_connected, right_connected = asyncio.Event(), asyncio.Event()

        async def exchange(source, destination, output, connected):
            while True:
                event = await source["events"].get()
                if event["type"] == "ice":
                    await add_candidate(destination, event["candidate"])
                elif event["type"] == "state":
                    if event["state"] == "connected":
                        connected.set()
                    elif event["state"] in ("closed", "failed"):
                        raise RuntimeError("Synthetic native peer failed")
                elif event["type"] == "error":
                    raise RuntimeError("Synthetic native peer failed")
                else:
                    output.put_nowait(event)

        async def camera():
            for kind in ("codec", "start", "complete"):
                channel, payload = await camera_messages.get()
                request = json.loads(
                    payload
                )  # on-message-data proves binary JSON requests.
                assert request == {
                    "type": kind,
                    "msg": "frame" if kind == "start" else "",
                }
                if kind == "codec":
                    text = json.dumps({"type": "codec", "msg": "synthetic-codecs"})
                elif kind == "start":
                    text = json.dumps(
                        {
                            "type": "recv",
                            "msg": json.dumps(
                                {"video": {"ssrc": 0}, "audio": {"ssrc": 123}}
                            ),
                        }
                    )
                else:
                    for ssrc, payload in (
                        (0, b"synthetic-compressed-video"),
                        (123, b"\x34\x12\x00\x80"),
                    ):
                        packet = (
                            struct.pack("!BBHII", 0x80, 128 | 95, 42, 12345, ssrc)
                            + payload
                        )
                        assert await invoke(
                            right["runtime"],
                            channel.send_data_full,
                            right["runtime"]["GLib"].Bytes.new(packet),
                        )
                    return
                assert await invoke(right["runtime"], channel.send_string_full, text)

        tasks = [
            asyncio.create_task(exchange(left, right, left_events, left_connected)),
            asyncio.create_task(exchange(right, left, right_events, right_connected)),
            asyncio.create_task(camera()),
        ]
        try:
            await asyncio.wait_for(
                asyncio.gather(left_connected.wait(), right_connected.wait()), 10
            )
            report["local_peers_connected"] = True
            streams = await handshake(
                {"peer": left, "events": left_events, "failure": left["failure"]},
                timeout=5,
            )
            assert streams == {"video_ssrc": 0, "audio_ssrc": 123}
            await asyncio.wait_for(tasks[2], 5)
            report["hevc_handshake"] = True
            await watch_dtls(left)
            await asyncio.sleep(0)
            assert left["dtls_state"] == "connected"
            formats = select_media(
                json.dumps(
                    {
                        "audios": [
                            {
                                "codecType": 101,
                                "channels": 1,
                                "sampleRate": 8000,
                                "dataBit": 16,
                            }
                        ],
                        "videos": [
                            {
                                "streamType": 2,
                                "codecType": 4,
                                "width": 1280,
                                "height": 720,
                            }
                        ],
                    }
                ),
                "hd",
            )
            connection = {
                "peer": left,
                "events": left_events,
                "failure": left["failure"],
                "streams": streams,
            }
            video = await next_packet(connection, formats, timeout=5)
            audio = await next_packet(connection, formats, timeout=5)
            assert video["type"] == "video" and video["rtp"][1] == 128 | 96
            assert video["rtp"][12:] == b"synthetic-compressed-video"
            assert audio["type"] == "audio" and audio["rtp"][1] == 128 | 97
            assert audio["rtp"][12:] == b"\x12\x34\x80\x00"
            report["rtp_audio_conversion"] = True
            report["binary_channel"] = True
            route = await selected_route(left)
            assert route["route"] == "direct", route
            assert route["local_candidate_type"] == "host", route
            assert route["remote_candidate_type"] == "host", route
            report["selected_route"] = True
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    entered = asyncio.Event()

    async def cancelled_owner():
        async with open_peer([], timeout=5):
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(cancelled_owner())
    await entered.wait()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    for closed_peer in (left, right):
        assert not closed_peer["handlers"]
        for name in ("pipeline", "webrtc", "channel", "bus", "event"):
            assert name not in closed_peer
    report["glib_workers_stopped"] = not any(
        thread.name == "tuya-glib" for thread in threading.enumerate()
    )

    for hevc, cycles in ((False, 3), (True, 8)):
        for _ in range(cycles):
            async with open_peer([], hevc=hevc, timeout=5) as repeated:
                await create_offer(repeated)
            assert not repeated["handlers"]
            for name in ("pipeline", "webrtc", "channel", "bus", "event"):
                assert name not in repeated
            gc.collect()
    assert not any(thread.name == "tuya-glib" for thread in threading.enumerate())
    report["repeated_cleanup"] = True

    for hevc in (False, True):
        for _ in range(3):
            async with open_peer(
                [
                    {
                        "urls": "turn:127.0.0.1:9?transport=udp",
                        "username": "dummy-user",
                        "credential": "dummy-credential",
                    }
                ],
                hevc=hevc,
                timeout=5,
            ) as turn_peer:
                await create_offer(turn_peer)
            assert not turn_peer["handlers"]
            for name in ("pipeline", "webrtc", "channel", "bus", "event"):
                assert name not in turn_peer
            gc.collect()
    assert not any(thread.name == "tuya-glib" for thread in threading.enumerate())
    report["turn_cleanup"] = True
    print(json.dumps(report))


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(run(), 25))
