"""Local generated HEVC + L16 to RTSP, verified by ffprobe; no camera access."""

import asyncio
import json

from tuya_rtsp_bridge.logging import configure_logging
from tuya_rtsp_bridge.media.formats import select_media
from tuya_rtsp_bridge.runtime.gst_runtime import invoke
from tuya_rtsp_bridge.streaming.rtsp_server import open_rtsp, push_packet


async def run():
    configure_logging("DEBUG")
    formats = select_media(
        json.dumps(
            {
                "audios": [
                    {"codecType": 101, "sampleRate": 8000, "channels": 1, "dataBit": 16}
                ],
                "videos": [
                    {"codecType": 4, "streamType": 2, "width": 160, "height": 120}
                ],
            }
        ),
        "hd",
    )
    async with open_rtsp(formats, "/Test_Camera", port=0) as server:
        runtime = server["runtime"]
        queue = asyncio.Queue(maxsize=128)

        def start():
            Gst = runtime["Gst"]
            pipeline = Gst.parse_launch(
                "videotestsrc is-live=true pattern=black "
                "! video/x-raw,width=160,height=120,framerate=5/1 "
                "! x265enc tune=zerolatency key-int-max=5 "
                'option-string="pools=1:frame-threads=1:log-level=none" '
                "! rtph265pay pt=96 config-interval=-1 "
                "! appsink name=v emit-signals=true sync=false "
                "audiotestsrc is-live=true samplesperbuffer=160 wave=sine "
                "! audioconvert "
                "! audio/x-raw,format=S16BE,rate=8000,channels=1 ! rtpL16pay pt=97 "
                "! appsink name=a emit-signals=true sync=false"
            )

            def sample(sink, kind):
                value = sink.emit("pull-sample")
                buffer = value.get_buffer()
                data = buffer.extract_dup(0, buffer.get_size())
                runtime["loop"].call_soon_threadsafe(
                    queue.put_nowait, {"type": kind, "rtp": data}
                )
                return Gst.FlowReturn.OK

            pipeline.get_by_name("v").connect("new-sample", sample, "video")
            pipeline.get_by_name("a").connect("new-sample", sample, "audio")
            assert (
                pipeline.set_state(Gst.State.PLAYING) != Gst.StateChangeReturn.FAILURE
            )
            return pipeline

        pipeline = await invoke(runtime, start)

        async def feed():
            while True:
                await push_packet(server, await queue.get())

        feeder = asyncio.create_task(feed())
        try:
            reports = []
            for mode, url in (("tcp", server["urls"][1]), ("udp", server["urls"][0])):
                process = await asyncio.create_subprocess_exec(
                    "ffprobe",
                    "-v",
                    "error",
                    "-rtsp_transport",
                    mode,
                    "-analyzeduration",
                    "1500000",
                    "-probesize",
                    "1000000",
                    "-show_entries",
                    "stream=codec_type,codec_name,width,height,sample_rate,channels",
                    "-of",
                    "json",
                    url,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                try:
                    stdout, stderr = await asyncio.wait_for(process.communicate(), 15)
                except BaseException:
                    process.kill()
                    await process.communicate()
                    raise
                assert process.returncode == 0, stderr.decode()[-800:]
                streams = json.loads(stdout)["streams"]
                assert any(
                    s.get("codec_name") == "hevc"
                    and s.get("width") == 160
                    and s.get("height") == 120
                    for s in streams
                ), streams
                assert any(
                    s.get("codec_name") == "pcm_s16be"
                    and s.get("sample_rate") == "8000"
                    and s.get("channels") == 1
                    for s in streams
                ), streams
                reports.append(mode)
            process = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-v",
                "error",
                "-xerror",
                "-rtsp_transport",
                "tcp",
                "-i",
                server["urls"][1],
                "-t",
                "1",
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-f",
                "null",
                "-",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                _, stderr = await asyncio.wait_for(process.communicate(), 15)
            except BaseException:
                process.kill()
                await process.communicate()
                raise
            assert process.returncode == 0, stderr.decode()[-800:]
            assert not server["failure"].done()
            print(
                json.dumps(
                    {
                        "rtsp_transports": reports,
                        "video": "hevc",
                        "audio": "pcm_s16be/8000/1",
                        "decoded_both": True,
                    }
                )
            )
        finally:
            await invoke(runtime, pipeline.set_state, runtime["Gst"].State.NULL)
            feeder.cancel()
            await asyncio.gather(feeder, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(run(), 40))
