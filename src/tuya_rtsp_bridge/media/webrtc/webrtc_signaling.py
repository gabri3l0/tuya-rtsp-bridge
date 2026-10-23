"""Own one MQTT-routed WebRTC negotiation and its two event pumps."""

import asyncio
import math
from contextlib import asynccontextmanager, suppress

from tuya_rtsp_bridge.media.webrtc import hevc_channel, webrtc_peer
from tuya_rtsp_bridge.signaling import mqtt_transport
from tuya_rtsp_bridge.signaling.messages import (
    candidate_message,
    control_message,
    offer_message,
)


async def _local_events(
    transport: dict, session: dict, peer: dict, output, connected, resolution, hevc
):
    while True:
        event = await peer["events"].get()
        kind = event["type"]
        if kind == "ice":
            if event["candidate"]:
                await mqtt_transport.publish_message(
                    transport,
                    session["session_id"],
                    candidate_message(session, event["candidate"]),
                )
        elif kind == "state":
            if event["state"] == "connected" and not connected.done():
                if not hevc and resolution == "hd":
                    await mqtt_transport.publish_message(
                        transport,
                        session["session_id"],
                        control_message(session, "resolution", 0),
                    )
                connected.set_result(None)
            elif event["state"] in ("failed", "closed", "disconnected"):
                raise RuntimeError("WebRTC connection failed or closed.")
        elif kind == "error":
            raise RuntimeError("WebRTC peer reported an error.")
        else:
            # Wait for the bounded consumer queue instead of failing on a burst.
            # Native callback/peer queues remain bounded and detect sustained overload.
            await output.put(event)


async def _remote_events(transport: dict, session: dict, peer: dict):
    answered = False
    candidates = []
    while True:
        try:
            event = await mqtt_transport.next_event(transport, session["session_id"])
        except RuntimeError as exc:
            if str(exc) == "MQTT camera event timed out.":
                continue  # An established camera can be silent on MQTT.
            raise
        if event["type"] == "answer" and not answered:
            await webrtc_peer.set_answer(peer, event["sdp"])
            answered = True
            for candidate in candidates:
                await webrtc_peer.add_candidate(peer, candidate)
            candidates.clear()
        elif event["type"] == "candidate" and event["candidate"]:
            if answered:
                await webrtc_peer.add_candidate(peer, event["candidate"])
            else:
                if len(candidates) >= peer["queue_size"]:
                    raise RuntimeError("WebRTC pending candidate limit reached.")
                candidates.append(event["candidate"])
        elif event["type"] == "disconnect":
            raise RuntimeError("Camera disconnected during WebRTC signaling.")


async def _guard(peer: dict, function, *args):
    try:
        await function(*args)
    except asyncio.CancelledError:
        raise
    except Exception:
        if not peer["failure"].done():
            peer["failure"].set_result("WebRTC signaling failed.")


@asynccontextmanager
async def signaled_peer(
    transport: dict,
    session: dict,
    *,
    resolution: str,
    stream_type: int,
    hevc: bool,
    timeout: float = 30,
):
    """Yield a connected peer, with completed HEVC metadata handshake when enabled."""
    if (
        not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError("WebRTC connection timeout must be positive and finite.")
    # Validate selection before allocating any native resources or registering MQTT.
    offer_message(session, "validation", resolution, stream_type, hevc)
    async with webrtc_peer.open_peer(session["ices"], hevc=hevc) as peer:
        output = asyncio.Queue(maxsize=peer["queue_size"])
        connected = asyncio.get_running_loop().create_future()
        connection = {"peer": peer, "events": output, "failure": peer["failure"]}
        tasks = []
        registered = False
        offered = False
        try:
            mqtt_transport.add_session(transport, session)
            registered = True
            try:
                async with asyncio.timeout(timeout):
                    text = await webrtc_peer.create_offer(peer)
                    tasks.append(
                        asyncio.create_task(
                            _guard(peer, _remote_events, transport, session, peer)
                        )
                    )
                    await mqtt_transport.publish_message(
                        transport,
                        session["session_id"],
                        offer_message(session, text, resolution, stream_type, hevc),
                    )
                    offered = True
                    tasks.append(
                        asyncio.create_task(
                            _guard(
                                peer,
                                _local_events,
                                transport,
                                session,
                                peer,
                                output,
                                connected,
                                resolution,
                                hevc,
                            )
                        )
                    )
                    await asyncio.wait(
                        (connected, peer["failure"]),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if peer["failure"].done():
                        raise RuntimeError(peer["failure"].result())
                    if hevc:
                        connection["streams"] = await hevc_channel.handshake(
                            connection, timeout=timeout
                        )
            except TimeoutError:
                raise RuntimeError("WebRTC connection timed out.") from None
            yield connection
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if offered:
                with suppress(RuntimeError, ValueError):
                    await mqtt_transport.publish_message(
                        transport,
                        session["session_id"],
                        control_message(session, "disconnect"),
                    )
            if registered:
                mqtt_transport.remove_session(transport, session["session_id"])
