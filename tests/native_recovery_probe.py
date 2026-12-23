"""One real RTSP client keeps decoding after synthetic camera RTP replacement."""

import asyncio
import json
import struct
import sys

from tuya_rtsp_bridge.media.rtp import parse_rtp
from tuya_rtsp_bridge.runtime.gst_runtime import invoke
from tuya_rtsp_bridge.streaming.rtsp_server import (
    begin_upstream,
    open_rtsp,
    push_packet,
)


async def run(transport, *, overflow=False):
    formats = {
        "video": {"encoding": "H265", "clock_rate": 90000, "payload_type": 96},
        "audio": {
            "encoding": "L16",
            "clock_rate": 8000,
            "channels": 1,
            "payload_type": 97,
        },
    }
    async with open_rtsp(formats, "/Test", port=0) as server:
        runtime, generation = server["runtime"], 1
        Gst = runtime["Gst"]
        queue = asyncio.Queue(maxsize=128)
        audio_received, video_received = [], []
        active = asyncio.Event()
        active.set()
        begin_upstream(server, formats, attempt=1)

        def start_video():
            pipeline = Gst.parse_launch(
                "videotestsrc name=pattern is-live=true pattern=black "
                "! video/x-raw,width=160,height=120,framerate=5/1 "
                "! x265enc tune=zerolatency key-int-max=5 "
                'option-string="pools=1:frame-threads=1:log-level=none" '
                "! rtph265pay pt=96 config-interval=-1 "
                "! appsink name=v emit-signals=true sync=false"
            )

            def sample(sink):
                buffer = sink.emit("pull-sample").get_buffer()
                data = buffer.extract_dup(0, buffer.get_size())
                runtime["loop"].call_soon_threadsafe(queue.put_nowait, data)
                return Gst.FlowReturn.OK

            pipeline.get_by_name("v").connect("new-sample", sample)
            pipeline.set_state(Gst.State.PLAYING)
            return pipeline

        generator = await invoke(runtime, start_video)

        async def video():
            while True:
                data = bytearray(await queue.get())
                if not active.is_set():
                    continue
                if generation == 2:
                    header = parse_rtp(bytes(data))
                    struct.pack_into(
                        "!HII",
                        data,
                        2,
                        (header["sequence"] - 10000) & 65535,
                        (header["timestamp"] + 0x80000000) & 0xFFFFFFFF,
                        77,
                    )
                await push_packet(
                    server, {"type": "video", "rtp": bytes(data)}, attempt=generation
                )

        async def audio():
            label = 0
            while True:
                await active.wait()
                seq, timestamp, ssrc = label & 65535, label * 160, 11
                if generation == 2:
                    seq, timestamp, ssrc = (
                        (seq - 10000) & 65535,
                        timestamp + 0x80000000,
                        88,
                    )
                data = struct.pack("!BBHII", 128, 97, seq, timestamp & 0xFFFFFFFF, ssrc)
                data += struct.pack("!h", label) * 160
                await push_packet(
                    server, {"type": "audio", "rtp": data}, attempt=generation
                )
                label += 1
                await asyncio.sleep(0.02)

        tasks = [asyncio.create_task(video()), asyncio.create_task(audio())]
        client = None

        def start_client():
            pipeline = Gst.parse_launch(
                f'rtspsrc name=src location="{server["urls"][1]}" '
                f"protocols={transport} latency=0 "
                "src. ! application/x-rtp,media=audio "
                "! appsink name=a emit-signals=true sync=false "
                "src. ! application/x-rtp,media=video ! rtph265depay "
                "! avdec_h265 ! videoconvert ! video/x-raw,format=GRAY8 "
                "! appsink name=v emit-signals=true sync=false"
            )

            def received(sink, kind):
                buffer = sink.emit("pull-sample").get_buffer()
                if kind == "audio":
                    data = buffer.extract_dup(0, buffer.get_size())
                    runtime["loop"].call_soon_threadsafe(audio_received.append, data)
                else:
                    pixel = buffer.extract_dup(0, 1)[0]
                    runtime["loop"].call_soon_threadsafe(video_received.append, pixel)
                return Gst.FlowReturn.OK

            for name, kind in (("a", "audio"), ("v", "video")):
                pipeline.get_by_name(name).connect("new-sample", received, kind)
            pipeline.set_state(Gst.State.PLAYING)
            return pipeline

        async def wait_for(predicate):
            try:
                async with asyncio.timeout(8):
                    while not predicate():
                        await asyncio.sleep(0.02)
            except TimeoutError:
                errors = [
                    str(task.exception())
                    for task in tasks
                    if task.done() and not task.cancelled()
                ]
                raise AssertionError(
                    f"attempt={generation}, audio={len(audio_received)}, "
                    f"video={len(video_received)}, groups={len(server['groups'])}, "
                    f"producer_errors={errors}"
                ) from None

        try:
            await asyncio.sleep(0.4)
            client = await invoke(runtime, start_client)
            await wait_for(
                lambda: len(audio_received) >= 20 and len(video_received) >= 5
            )
            clients = set(server["clients"])
            groups = list(server["groups"])
            assert len(clients) == 1 and len(groups) == 1
            active.clear()
            await asyncio.sleep(0.25)
            before_audio, before_video = len(audio_received), len(video_received)
            generation = 2
            begin_upstream(server, formats, attempt=2)
            await invoke(
                runtime,
                lambda: generator.get_by_name("pattern").set_property("pattern", 3),
            )
            active.set()
            await wait_for(
                lambda: (
                    len(audio_received) >= before_audio + 50
                    and sum(pixel > 200 for pixel in video_received[before_video:]) >= 5
                )
            )
            assert server["clients"] == clients
            assert server["groups"] == groups
            assert not server["failure"].done()
            headers, labels = [], []
            for data in audio_received:
                header = parse_rtp(data)
                payload = data[header["payload_start"] : header["payload_end"]]
                label = struct.unpack_from("!h", payload)[0]
                assert payload == struct.pack("!h", label) * 160
                headers.append(header)
                labels.append(label)
            assert all(b == a + 1 for a, b in zip(labels, labels[1:])), labels
            assert {header["ssrc"] for header in headers} == {11}
            assert all(
                (b["sequence"] - a["sequence"]) & 65535 == 1
                for a, b in zip(headers, headers[1:])
            )
            steps = [
                (b["timestamp"] - a["timestamp"]) & 0xFFFFFFFF
                for a, b in zip(headers, headers[1:])
            ]
            assert all(160 <= step < 16000 for step in steps), steps
            assert sum(step != 160 for step in steps) == 1, steps
            if overflow:
                from tuya_rtsp_bridge.streaming import rtsp_server

                def fill_queue():
                    # A real appsrc without a consumer models blocked playback.
                    blocked = Gst.ElementFactory.make("appsrc")
                    blocked.set_property("max-buffers", rtsp_server.MAX_BUFFERS)
                    blocked.set_property("max-bytes", rtsp_server.MAX_BYTES)
                    blocked.set_property("block", False)
                    for _ in range(rtsp_server.MAX_BUFFERS):
                        assert rtsp_server._push(server, blocked, bytes(12))
                    assert (
                        blocked.get_property("current-level-buffers")
                        == rtsp_server.MAX_BUFFERS
                    )
                    server["groups"][0]["sources"]["audio"] = blocked
                    return blocked

                blocked = await invoke(runtime, fill_queue)
                await wait_for(lambda: not server["groups"])
                await invoke(runtime, blocked.set_state, Gst.State.NULL)
                assert not server["failure"].done()
                assert server["continuity"]["attempt"] == 2
                await invoke(runtime, client.set_state, Gst.State.NULL)
                # Match the display's retry gap rather than overlapping UDP
                # socket teardown with immediate replacement in this probe.
                await asyncio.sleep(1)
                before_audio, before_video = len(audio_received), len(video_received)
                client = await invoke(runtime, start_client)
                await wait_for(
                    lambda: (
                        len(audio_received) >= before_audio + 20
                        and len(video_received) >= before_video + 5
                    )
                )
                assert len(server["groups"]) == 1
                assert server["groups"][0] is not groups[0]
                assert not server["failure"].done()
                for data in audio_received[before_audio:]:
                    header = parse_rtp(data)
                    payload = data[header["payload_start"] : header["payload_end"]]
                    label = struct.unpack_from("!h", payload)[0]
                    assert payload == struct.pack("!h", label) * 160
            print(
                json.dumps(
                    {
                        "same_client": not overflow,
                        "same_pipeline": not overflow,
                        "audio_samples_preserved": True,
                        "video_resumed": True,
                        **({"viewer_reconnected": True} if overflow else {}),
                    }
                )
            )
        finally:
            if client is not None:
                await invoke(runtime, client.set_state, Gst.State.NULL)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await invoke(runtime, generator.set_state, Gst.State.NULL)


if __name__ == "__main__":
    asyncio.run(
        asyncio.wait_for(run(sys.argv[1], overflow="--overflow" in sys.argv), 25)
    )
