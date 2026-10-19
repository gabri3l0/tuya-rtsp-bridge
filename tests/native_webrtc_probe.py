"""Opt-in subprocess smoke: synthetic SDP/ICE only, no Tuya or external servers."""

import asyncio
import json
import threading

from tuya_rtsp_bridge.gst_runtime import invoke
from tuya_rtsp_bridge.webrtc_peer import (
    _description,
    _promise,
    add_candidate,
    create_offer,
    open_peer,
    set_answer,
)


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

        async def exchange(source, destination):
            while True:
                event = await source["events"].get()
                if event["type"] == "ice":
                    await add_candidate(destination, event["candidate"])
                elif event["type"] == "state" and event["state"] == "connected":
                    return
                elif event["type"] == "error":
                    raise RuntimeError("Synthetic native peer failed")

        await asyncio.wait_for(
            asyncio.gather(exchange(left, right), exchange(right, left)), 10
        )
        report["local_peers_connected"] = True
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
    assert left["pipeline"].get_state(0)[1] == left["runtime"]["Gst"].State.NULL
    assert not left["handlers"]
    report["glib_workers_stopped"] = not any(
        thread.name == "tuya-glib" for thread in threading.enumerate()
    )
    print(json.dumps(report))


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(run(), 25))
