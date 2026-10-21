"""Bursty synthetic RTP through production audio appsrc/passthrough, no camera."""

import asyncio
import json
import struct

from tuya_rtsp_bridge.media.rtp import parse_rtp
from tuya_rtsp_bridge.runtime.gst_runtime import invoke, open_runtime
from tuya_rtsp_bridge.streaming.rtsp_server import _push, launch_description


async def check(runtime, encoding, pt):
    Gst = runtime["Gst"]
    audio = {
        "encoding": encoding,
        "clock_rate": 8000,
        "channels": 1,
        "payload_type": pt,
    }
    formats = {"video": {"encoding": "H265"}, "audio": audio}
    # Use the production audio branch and an unsynchronized observation sink.
    branch = (
        launch_description(formats)
        .split("appsrc name=audio_src", 1)[1]
        .rsplit(")", 1)[0]
    )
    pipeline = Gst.parse_launch(
        "appsrc name=audio_src"
        + branch
        + "! appsink name=output sync=false async=false"
    )
    source, sink = pipeline.get_by_name("audio_src"), pipeline.get_by_name("output")
    state = {
        "runtime": runtime,
        "formats": formats,
        "closed": False,
        "failure": runtime["loop"].create_future(),
    }
    expected_packets = []
    expected = bytearray()
    try:
        pipeline.set_state(Gst.State.PLAYING)
        # Three batches of ten 40-ms packets; timestamps cross the 32-bit wrap.
        for batch in range(3):
            for n in range(batch * 10, (batch + 1) * 10):
                payload = (
                    struct.pack("!h", n * 100) if encoding == "L16" else bytes([n + 1])
                ) * 320
                expected.extend(payload)
                packet = (
                    struct.pack(
                        "!BBHII", 0x80, pt, n, (0xFFFFFF00 + n * 320) & 0xFFFFFFFF, 1
                    )
                    + payload
                )
                expected_packets.append(packet)
                await invoke(runtime, _push, state, source, packet)
            await asyncio.sleep(0.4)
        packets, timestamps, actual = [], [], bytearray()
        while (sample := sink.emit("try-pull-sample", 0)) is not None:
            buffer = sample.get_buffer()
            packet = buffer.extract_dup(0, buffer.get_size())
            header = parse_rtp(packet)
            packets.append(packet)
            timestamps.append(header["timestamp"])
            actual.extend(packet[header["payload_start"] : header["payload_end"]])
        assert packets == expected_packets, encoding
        assert actual == expected, encoding
        assert all(
            (b - a) & 0xFFFFFFFF == 320 for a, b in zip(timestamps, timestamps[1:])
        ), (encoding, timestamps)
        assert not state["failure"].done()
    finally:
        pipeline.set_state(Gst.State.NULL)


async def run():
    async with open_runtime() as runtime:
        for encoding, pt in (("L16", 97), ("PCMU", 0), ("PCMA", 8)):
            await check(runtime, encoding, pt)
    print(
        json.dumps(
            {
                "encodings": ["L16", "PCMU", "PCMA"],
                "packets_per_codec": 30,
                "rtp_spacing_ms": 40,
                "rtp_packets_unchanged": True,
                "samples_preserved": True,
            }
        )
    )


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(run(), 15))
