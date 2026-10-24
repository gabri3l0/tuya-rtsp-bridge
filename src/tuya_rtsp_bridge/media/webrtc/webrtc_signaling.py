"""Own one MQTT-routed WebRTC negotiation and its two event pumps."""

import asyncio
import logging
import math
import time
from contextlib import asynccontextmanager, suppress

from tuya_rtsp_bridge.logging import LOGGER_NAME, log_event, record_failure
from tuya_rtsp_bridge.media.webrtc import hevc_channel, webrtc_peer
from tuya_rtsp_bridge.media.webrtc.route_diagnostics import monitor_route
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
                record_failure(peer, "peer_state", peer_state=event["state"])
                raise RuntimeError("WebRTC connection failed or closed.")
        elif kind == "error":
            record_failure(peer, event.get("category", "peer_error"))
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
            record_failure(peer, transport.get("failure_category", "mqtt_failure"))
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
            now = time.monotonic()
            log_event(
                logging.DEBUG,
                "tuya_remote_disconnect",
                attempt=peer.get("attempt"),
                elapsed_ms=round((now - peer.get("started", now)) * 1000),
                shutdown_requested=bool(peer.get("shutdown_requested", False)),
            )
            record_failure(peer, "remote_disconnect")
            raise RuntimeError("Camera disconnected during WebRTC signaling.")


async def _guard(peer: dict, function, *args):
    try:
        await function(*args)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        record_failure(peer, "signaling_error", error_type=type(exc).__name__)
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
    diagnostics: dict | None = None,
    attempt: int = 1,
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
        peer["attempt"] = attempt
        if diagnostics is not None:
            diagnostics["peer"] = peer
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
                record_failure(peer, "webrtc_timeout")
                raise RuntimeError("WebRTC connection timed out.") from None
            if hevc:
                await webrtc_peer.watch_dtls(peer)
            if logging.getLogger(LOGGER_NAME).isEnabledFor(logging.DEBUG):
                tasks.append(asyncio.create_task(monitor_route(peer)))
            yield connection
        finally:
            peer["shutdown_requested"] = True
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if offered:
                with suppress(RuntimeError, ValueError, TimeoutError):
                    async with asyncio.timeout(min(timeout, 2)):
                        await mqtt_transport.publish_message(
                            transport,
                            session["session_id"],
                            control_message(session, "disconnect"),
                        )
            if registered:
                mqtt_transport.remove_session(transport, session["session_id"])
