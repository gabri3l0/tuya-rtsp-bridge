"""Native WebRTC negotiation with bounded event handoff, no camera protocol yet."""

import asyncio
import logging
import math
import threading
import time
from contextlib import asynccontextmanager
from urllib.parse import quote, urlsplit

from tuya_rtsp_bridge.logging import log_event, record_failure
from tuya_rtsp_bridge.media.webrtc import native_teardown
from tuya_rtsp_bridge.runtime.gst_runtime import invoke, open_runtime
from tuya_rtsp_bridge.signaling.messages import MAX_MESSAGE_BYTES

DEFAULT_QUEUE_SIZE = 512


def ice_settings(servers: list[dict]) -> dict:
    """Convert Tuya ICE URLs to GStreamer's URI properties; never log credentials."""
    if not isinstance(servers, list):
        raise ValueError("ICE servers must be a list.")
    settings = {"stun": None, "turn": []}
    for server in servers:
        if not isinstance(server, dict) or not isinstance(server.get("urls"), str):
            raise ValueError("Invalid ICE server entry.")
        raw = server["urls"]
        scheme, separator, address = raw.partition(":")
        if scheme not in ("stun", "stuns", "turn", "turns") or not separator:
            raise ValueError("Unsupported ICE server scheme.")
        if any(character.isspace() for character in raw):
            raise ValueError("Invalid ICE server URL.")
        address = address.removeprefix("//")
        try:
            parsed = urlsplit(scheme + "://" + address)
            port = parsed.port
        except ValueError:
            raise ValueError("Invalid ICE server URL.") from None
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise ValueError("Invalid ICE server URL.")
        if parsed.query not in ("", "transport=udp", "transport=tcp"):
            raise ValueError("Unsupported ICE transport setting.")
        if scheme in ("stun", "stuns"):
            if scheme == "stuns" or parsed.query:
                raise ValueError(
                    "Secure STUN or STUN transport queries are unsupported."
                )
            if settings["stun"] is None:
                settings["stun"] = "stun://" + parsed.netloc
        else:
            username, credential = server.get("username"), server.get("credential")
            if (
                not isinstance(username, str)
                or not username
                or not isinstance(credential, str)
                or not credential
            ):
                raise ValueError("TURN credentials are required.")
            user = quote(username, safe="")
            password = quote(credential, safe="")
            uri = f"{scheme}://{user}:{password}@{parsed.netloc}"
            if parsed.query:
                uri += "?" + parsed.query
            settings["turn"].append(uri)
    return settings


def _emit_event(peer: dict, event: dict) -> None:
    if peer["closed"] or peer["failure"].done():
        return
    kind = event["type"]
    expected = peer.get("shutdown_requested", False)
    if kind in (
        "state",
        "ice-state",
        "ice-gathering",
        "dtls-state",
        "channel-open",
        "error",
    ):
        now = time.monotonic()
        fields = {
            "elapsed_ms": round((now - peer.get("started", now)) * 1000),
            "shutdown_requested": expected,
        }
        if kind in ("state", "ice-state", "ice-gathering", "dtls-state"):
            fields["state"] = event["state"]
        log_event(
            logging.DEBUG,
            "webrtc_" + kind.replace("-", "_"),
            **fields,
        )
        if kind == "error":
            record_failure(
                peer,
                event.get("category", "peer_error"),
                **{
                    key: event[key]
                    for key in ("error_domain", "error_code")
                    if key in event
                },
            )
            if not expected and not peer["failure"].done():
                peer["failure"].set_result("WebRTC peer reported an error.")
        elif kind == "state" and event["state"] in ("failed", "closed", "disconnected"):
            record_failure(peer, "peer_state", peer_state=event["state"])
        if kind == "dtls-state":
            peer["dtls_state"] = event["state"]
            if event["state"] in ("closed", "failed") and not expected:
                record_failure(peer, "dtls_" + event["state"])
                peer["failure"].set_result("WebRTC DTLS transport closed or failed.")
            return
        if kind in ("ice-state", "ice-gathering"):
            return  # Diagnostics must not occupy the bounded media queue.
    try:
        peer["events"].put_nowait(event)
    except asyncio.QueueFull:
        record_failure(peer, "peer_queue_overflow")
        if not peer["failure"].done():
            peer["failure"].set_result("WebRTC event queue overflowed.")


def _pipeline_error(message) -> dict:
    """Extract only allowlisted metadata, never native error/debug text."""
    error, _debug = message.parse_error()
    domains = {
        "gst-core-error-quark",
        "gst-library-error-quark",
        "gst-resource-error-quark",
        "gst-stream-error-quark",
        "g-io-error-quark",
    }
    return {
        "type": "error",
        "category": "pipeline_error",
        "message": "GStreamer pipeline failed.",
        "error_domain": error.domain if error.domain in domains else "other",
        "error_code": error.code if type(error.code) is int else None,
    }


def _schedule_native_event(peer: dict, loop, slots, overflowed, value) -> None:
    """Hand one native callback to asyncio without unbounded callback growth."""
    if peer["closed"] or loop.is_closed():
        return
    if not slots.acquire(blocking=False):
        if not overflowed.is_set():
            overflowed.set()
            loop.call_soon_threadsafe(
                _emit_event,
                peer,
                {
                    "type": "error",
                    "category": "callback_queue_overflow",
                    "message": "WebRTC callback queue overflowed.",
                },
            )
        return

    def deliver():
        try:
            _emit_event(peer, value)
        finally:
            slots.release()

    try:
        loop.call_soon_threadsafe(deliver)
    except RuntimeError:
        slots.release()


def _setup(runtime: dict, settings: dict, hevc: bool, peer: dict):
    Gst, WebRTC = runtime["Gst"], runtime["GstWebRTC"]
    peer["handlers"] = []

    def connect(element, name, callback):
        peer["handlers"].append((element, element.connect(name, callback)))

    pipeline = Gst.Pipeline.new(None)
    webrtc = Gst.ElementFactory.make("webrtcbin", None)
    if pipeline is None or webrtc is None:
        raise RuntimeError("WebRTC element unavailable.")
    peer.update(pipeline=pipeline, webrtc=webrtc)
    native_teardown.stabilize(webrtc)
    pipeline.add(webrtc)
    webrtc.set_property("bundle-policy", WebRTC.WebRTCBundlePolicy.MAX_BUNDLE)
    if settings["stun"]:
        webrtc.set_property("stun-server", settings["stun"])
    for turn in settings["turn"]:
        if not webrtc.emit("add-turn-server", turn):
            raise RuntimeError("GStreamer rejected a TURN server.")
    slots = threading.BoundedSemaphore(peer["queue_size"])
    overflowed = threading.Event()

    def event(value):
        _schedule_native_event(peer, runtime["loop"], slots, overflowed, value)

    peer["event"] = event
    connect(
        webrtc,
        "on-ice-candidate",
        lambda _w, index, candidate: event(
            {"type": "ice", "index": index, "candidate": candidate}
        ),
    )
    connect(
        webrtc,
        "notify::connection-state",
        lambda element, _p: event(
            {
                "type": "state",
                "state": element.get_property("connection-state").value_nick,
            }
        ),
    )
    for property_name, kind in (
        ("ice-connection-state", "ice-state"),
        ("ice-gathering-state", "ice-gathering"),
    ):
        connect(
            webrtc,
            "notify::" + property_name,
            lambda element, _p, name=property_name, kind=kind: event(
                {"type": kind, "state": element.get_property(name).value_nick}
            ),
        )
    audio = Gst.Caps.from_string(
        "application/x-rtp,media=audio,encoding-name=PCMU,clock-rate=8000,payload=0;application/x-rtp,media=audio,encoding-name=PCMA,clock-rate=8000,payload=8"
    )
    video = Gst.Caps.from_string(
        ";".join(
            "application/x-rtp,media=video,encoding-name=H264,clock-rate=90000,"
            f"payload={payload},packetization-mode=(string)1,profile-level-id=(string){profile}"
            for payload, profile in ((96, "42001f"), (97, "42e01f"), (98, "640032"))
        )
    )
    webrtc.emit("add-transceiver", WebRTC.WebRTCRTPTransceiverDirection.SENDRECV, audio)
    webrtc.emit("add-transceiver", WebRTC.WebRTCRTPTransceiverDirection.RECVONLY, video)
    bus = pipeline.get_bus()
    bus.add_signal_watch()
    connect(
        bus,
        "message::error",
        lambda _bus, message: event(_pipeline_error(message)),
    )
    peer["bus"] = bus
    if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
        raise RuntimeError("GStreamer pipeline could not start.")
    if hevc:
        options = Gst.Structure.new_empty("application/data-channel")
        options.set_value("ordered", True)
        options.set_value("max-retransmits", 5)
        channel = webrtc.emit("create-data-channel", "fmp4Stream", options)
        if channel is None:
            raise RuntimeError("GStreamer data channel could not be created.")
        peer["channel"] = channel
        connect(channel, "on-open", lambda *_: event({"type": "channel-open"}))
        connect(
            channel,
            "on-close",
            lambda *_: event(
                {
                    "type": "error",
                    "category": "data_channel_closed",
                    "message": "WebRTC data channel closed.",
                }
            ),
        )
        connect(
            channel,
            "on-error",
            lambda *_: event(
                {
                    "type": "error",
                    "category": "data_channel_error",
                    "message": "WebRTC data channel failed.",
                }
            ),
        )

        def incoming(value, binary):
            if value is None:
                return
            data = bytes(value.get_data()) if binary else value
            if len(data) > MAX_MESSAGE_BYTES:
                event(
                    {
                        "type": "error",
                        "message": "WebRTC data-channel message is too large.",
                    }
                )
            else:
                event({"type": "data" if binary else "text", "data": data})

        connect(channel, "on-message-data", lambda _c, data: incoming(data, True))
        connect(channel, "on-message-string", lambda _c, text: incoming(text, False))


def _release_peer(runtime: dict, peer: dict) -> None:
    """Release every native wrapper on the GLib worker before it stops."""
    handlers = peer.get("handlers", [])
    for element, handler in handlers:
        element.disconnect(handler)
    handlers.clear()
    element = handler = None
    peer.pop("event", None)
    channel = peer.pop("channel", None)
    bus = peer.pop("bus", None)
    webrtc = peer.pop("webrtc", None)
    pipeline = peer.pop("pipeline", None)
    if webrtc is not None:
        native_teardown.stabilize(webrtc)
    if channel is not None:
        channel.close()
    if bus is not None:
        bus.remove_signal_watch()
    if pipeline is not None:
        pipeline.set_state(runtime["Gst"].State.NULL)
    if webrtc is not None:
        native_teardown.close_ice_agent(webrtc, runtime.get("GLib"))
    # Drop wrapper references in dependency order while the GLib worker owns
    # them, so Python GC never finalizes webrtcbin/libnice on another thread.
    del channel, webrtc, bus, pipeline


@asynccontextmanager
async def open_peer(
    servers: list[dict],
    *,
    hevc: bool = False,
    timeout: float = 10,
    queue_size: int = DEFAULT_QUEUE_SIZE,
):
    if (
        not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
        or type(queue_size) is not int
        or queue_size <= 0
    ):
        raise ValueError("WebRTC timeout and queue size must be positive and finite.")
    settings = ice_settings(servers)
    async with open_runtime(timeout=timeout) as runtime:
        peer = {
            "runtime": runtime,
            "events": asyncio.Queue(maxsize=queue_size),
            "queue_size": queue_size,
            "failure": asyncio.get_running_loop().create_future(),
            "closed": False,
            "started": time.monotonic(),
        }
        try:
            await invoke(runtime, _setup, runtime, settings, hevc, peer)
            yield peer
        finally:
            peer["shutdown_requested"] = True
            log_event(
                logging.DEBUG,
                "webrtc_shutdown",
                shutdown_requested=True,
                elapsed_ms=round((time.monotonic() - peer["started"]) * 1000),
            )
            peer["closed"] = True
            try:
                await invoke(runtime, _release_peer, runtime, peer)
            except BaseException:
                peer["cleanup_failed"] = True
                raise


async def watch_dtls(peer: dict):
    """Observe the established HEVC SCTP transport, without periodic stats calls."""
    if "runtime" not in peer:
        return

    def attach():
        native_teardown.stabilize(peer["webrtc"])
        transport = peer["webrtc"].get_property("sctp-transport")
        if transport is None:
            return
        dtls = transport.get_property("transport")
        if dtls is None:
            return

        def changed(element, *_):
            state = element.get_property("state").value_nick
            emit = peer.get("event")
            if (
                emit is not None
                and not peer["closed"]
                and state in {"new", "connecting", "connected", "closed", "failed"}
            ):
                emit({"type": "dtls-state", "state": state})

        peer["handlers"].append((dtls, dtls.connect("notify::state", changed)))
        changed(dtls)

    await invoke(peer["runtime"], attach)


async def _promise(peer: dict, action: str, description=None):
    runtime = peer["runtime"]
    Gst = runtime["Gst"]
    future = runtime["loop"].create_future()
    promises = []

    def complete(value, failed):
        if not future.done():
            if failed:
                future.set_exception(
                    RuntimeError("WebRTC description operation failed.")
                )
            else:
                future.set_result(value)

    def changed(promise, *_):
        try:
            if promise.wait() != Gst.PromiseResult.REPLIED:
                raise RuntimeError
            reply = promise.get_reply()
            if reply is not None and reply.has_field("error"):
                raise RuntimeError
            value = (
                reply.get_value(action.removeprefix("create-")).sdp.as_text()
                if action in ("create-offer", "create-answer")
                else None
            )
        except Exception:
            runtime["loop"].call_soon_threadsafe(complete, None, True)
        else:
            runtime["loop"].call_soon_threadsafe(complete, value, False)

    def start():
        promise = Gst.Promise.new_with_change_func(changed, None)
        promises.append(promise)
        peer["webrtc"].emit(action, description, promise)

    try:
        await invoke(runtime, start)
        return await asyncio.wait_for(future, runtime["timeout"])
    except TimeoutError:
        raise RuntimeError("WebRTC description operation timed out.") from None
    finally:
        if promises and future.cancelled():
            promises[0].interrupt()


def _description(peer: dict, text: str, kind):
    runtime = peer["runtime"]
    result, sdp = runtime["GstSdp"].sdp_message_new_from_text(text)
    if result != runtime["GstSdp"].SDPResult.OK:
        raise RuntimeError("WebRTC SDP could not be parsed.")
    return runtime["GstWebRTC"].WebRTCSessionDescription.new(kind, sdp)


async def create_offer(peer: dict) -> str:
    text = await _promise(peer, "create-offer")
    description = await invoke(
        peer["runtime"],
        _description,
        peer,
        text,
        peer["runtime"]["GstWebRTC"].WebRTCSDPType.OFFER,
    )
    await _promise(peer, "set-local-description", description)
    return text


async def set_answer(peer: dict, text: str) -> None:
    if (
        not isinstance(text, str)
        or len(text) > MAX_MESSAGE_BYTES
        or not text.startswith("v=0")
        or "m=" not in text
    ):
        raise ValueError("Invalid WebRTC answer SDP.")
    description = await invoke(
        peer["runtime"],
        _description,
        peer,
        text,
        peer["runtime"]["GstWebRTC"].WebRTCSDPType.ANSWER,
    )
    await _promise(peer, "set-remote-description", description)


async def add_candidate(peer: dict, candidate: str) -> None:
    if not isinstance(candidate, str) or not candidate.strip():
        return
    await invoke(
        peer["runtime"], peer["webrtc"].emit, "add-ice-candidate", 0, candidate
    )


async def send_binary(peer: dict, payload: bytes) -> None:
    """Send a bounded binary channel message, matching Go DataChannel.Send."""
    if (
        not isinstance(payload, bytes)
        or not payload
        or len(payload) > MAX_MESSAGE_BYTES
    ):
        raise ValueError("Invalid WebRTC data-channel message size or type.")
    if peer.get("closed") or "channel" not in peer:
        raise RuntimeError("WebRTC data channel is unavailable.")
    runtime = peer["runtime"]

    def send():
        channel = peer["channel"]
        if (
            channel.get_property("ready-state")
            != runtime["GstWebRTC"].WebRTCDataChannelState.OPEN
        ):
            raise RuntimeError("WebRTC data channel is not open.")
        if not channel.send_data_full(runtime["GLib"].Bytes.new(payload)):
            raise RuntimeError("WebRTC data-channel send failed.")

    await invoke(runtime, send)
