"""Synthetic bursty L16 over real RTSP TCP; verify samples and relay delay."""

import asyncio
import json
import struct
import time

from tuya_rtsp_bridge.media.rtp import parse_rtp
from tuya_rtsp_bridge.runtime.gst_runtime import invoke
from tuya_rtsp_bridge.streaming.rtsp_server import open_rtsp, push_packet, push_packets


async def run():
    formats = {
        "video": {"encoding": "H265"},
        "audio": {
            "encoding": "L16",
            "clock_rate": 8000,
            "channels": 1,
            "payload_type": 97,
        },
    }
    async with open_rtsp(formats, "/Test", port=0) as server:
        runtime = server["runtime"]
        Gst = runtime["Gst"]
        queue = asyncio.Queue(maxsize=128)

        def start():
            pipeline = Gst.parse_launch(
                "videotestsrc is-live=true pattern=black "
                "! video/x-raw,width=160,height=120,framerate=5/1 "
                "! x265enc tune=zerolatency key-int-max=5 "
                'option-string="pools=1:frame-threads=1:log-level=none" '
                "! rtph265pay pt=96 config-interval=-1 "
                "! appsink name=v emit-signals=true sync=false"
            )

            def sample(sink):
                b = sink.emit("pull-sample").get_buffer()
                data = b.extract_dup(0, b.get_size())
                runtime["loop"].call_soon_threadsafe(queue.put_nowait, data)
                return Gst.FlowReturn.OK

            pipeline.get_by_name("v").connect("new-sample", sample)
            pipeline.set_state(Gst.State.PLAYING)
            return pipeline

        pipeline = await invoke(runtime, start)

        async def video():
            while True:
                await push_packet(server, {"type": "video", "rtp": await queue.get()})

        sent = {}
        n = 0

        async def audio():
            nonlocal n
            while True:
                batch = []
                for _ in range(10):
                    pkt = (
                        struct.pack("!BBHII", 128, 97, n & 65535, n * 320, 1)
                        + struct.pack("!h", n) * 320
                    )
                    sent[n] = time.monotonic()
                    batch.append({"type": "audio", "rtp": pkt})
                    n += 1
                await push_packets(server, batch)
                await asyncio.sleep(0.4)

        tasks = [asyncio.create_task(video()), asyncio.create_task(audio())]
        writer = None
        try:
            await asyncio.sleep(0.5)
            reader, writer = await asyncio.open_connection("127.0.0.1", server["port"])
            url = server["urls"][1]
            session = ""
            cseq = 0

            async def request(method, url, extra=""):
                nonlocal cseq, session
                cseq += 1
                writer.write(
                    f"{method} {url} RTSP/1.0\r\nCSeq: {cseq}\r\n{extra}\r\n".encode()
                )
                await writer.drain()
                header = (await reader.readuntil(b"\r\n\r\n")).decode()
                fields = dict(
                    line.split(": ", 1)
                    for line in header.split("\r\n")[1:]
                    if ": " in line
                )
                body = await reader.readexactly(int(fields.get("Content-Length", 0)))
                assert "200 OK" in header, header
                if "Session" in fields:
                    session = fields["Session"].split(";")[0]
                return body

            await request("DESCRIBE", url, "Accept: application/sdp\r\n")
            await request(
                "SETUP",
                url + "/stream=1",
                "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n",
            )
            await request("PLAY", url, f"Session: {session}\r\n")
            end = time.monotonic() + 4
            received = []
            ages = []
            while time.monotonic() < end:
                hdr = await asyncio.wait_for(reader.readexactly(4), 2)
                assert hdr[0] == 36, hdr
                data = await reader.readexactly(int.from_bytes(hdr[2:4], "big"))
                if hdr[1] == 0:
                    header = parse_rtp(data)
                    payload = data[header["payload_start"] : header["payload_end"]]
                    label = struct.unpack_from("!h", payload)[0]
                    received.append(label)
                    ages.append(time.monotonic() - sent[label])
                    assert header["sequence"] == label
                    assert header["timestamp"] == label * 320
                    assert payload == struct.pack("!h", label) * 320, (
                        label,
                        len(payload),
                    )
            gaps = [b - a for a, b in zip(received, received[1:])]
            assert len(received) >= 90
            assert all(d == 1 for d in gaps), gaps
            assert max(ages) < 0.2, max(ages)
            print(
                json.dumps(
                    {
                        "received": len(received),
                        "first": received[:4],
                        "last": received[-4:],
                        "missing": sum(max(0, d - 1) for d in gaps),
                        "max_delivery_ms": round(max(ages) * 1000),
                        "avg_delivery_ms": round(sum(ages) / len(ages) * 1000),
                    }
                )
            )
        finally:
            if writer:
                writer.close()
                await writer.wait_closed()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await invoke(runtime, pipeline.set_state, Gst.State.NULL)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(run(), 15))
