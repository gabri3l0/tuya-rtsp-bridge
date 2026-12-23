"""One-camera GStreamer RTSP service, fed by normalized compressed RTP."""

import asyncio
import ipaddress
import logging
import threading
import time
from contextlib import asynccontextmanager

from tuya_rtsp_bridge.cameras.camera_paths import valid_path
from tuya_rtsp_bridge.logging import log_event, record_failure
from tuya_rtsp_bridge.media import audio, continuity, video
from tuya_rtsp_bridge.media.rtp import MAX_PACKET_BATCH, parse_rtp
from tuya_rtsp_bridge.runtime.gst_runtime import invoke, open_runtime

# Allow roughly 9 seconds of packet bursts while a viewer starts decoding.
# Normal playback drains both appsrc queues continuously; these limits only
# bound the backpressure buffer before a stalled viewer is disconnected.
MAX_BUFFERS = 1024
MAX_BYTES = 16_777_216


def launch_description(formats: dict) -> str:
    launch = "( " + video.rtsp_pipeline(
        formats["video"], max_buffers=MAX_BUFFERS, max_bytes=MAX_BYTES
    )
    if formats["audio"]:
        launch += audio.rtsp_pipeline(
            formats["audio"], max_buffers=MAX_BUFFERS, max_bytes=MAX_BYTES
        )
    return launch + ")"


def _fail(state: dict, message: str):
    def complete():
        if not state["closed"] and not state["failure"].done():
            record_failure(
                state,
                "rtsp_queue_overflow"
                if message == "RTSP input queue overflowed."
                else "rtsp_delivery_failure",
            )
            state["failure"].set_result(message)

    state["runtime"]["loop"].call_soon_threadsafe(complete)


def _configure(state: dict, _factory, media):
    if state["closed"]:
        return
    element = media.get_element()
    sources = {kind: element.get_by_name(kind + "_src") for kind in ("video", "audio")}
    group = {"media": media, "sources": sources}
    with state["lock"]:
        state["groups"].append(group)
        if state.get("video_recovery") is not None:
            _recover_video(state, group)
        for packet in state["parameters"].values():
            if not _push(state, sources["video"], packet):
                _reset_viewers(state)
                return

    def unprepared(*_):
        with state["lock"]:
            if group in state["groups"]:
                state["groups"].remove(group)
            handler = group.pop("handler", None)
            if handler is not None:
                media.disconnect(handler)

    group["handler"] = media.connect("unprepared", unprepared)


def _recover_video(state: dict, group: dict):
    """Enable complete keyframe recovery only after upstream replacement."""
    alignment = group["media"].get_element().get_by_name("video_alignment")
    alignment.set_property(
        "caps", state["runtime"]["Gst"].Caps.from_string("video/x-h265,alignment=au")
    )


def _push(
    state: dict,
    source,
    data: bytes,
    *,
    discontinuity: bool = False,
    pts: int | None = None,
):
    if source is None:
        return True
    if (
        source.get_property("current-level-buffers") >= MAX_BUFFERS
        or source.get_property("current-level-bytes") + len(data) > MAX_BYTES
    ):
        return False
    Gst = state["runtime"]["Gst"]
    buffer = Gst.Buffer.new_allocate(None, len(data), None)
    buffer.fill(0, data)
    if pts is not None:
        buffer.pts = pts
        buffer.dts = pts
    if discontinuity:
        buffer.set_flags(Gst.BufferFlags.DISCONT)
    result = source.emit("push-buffer", buffer)
    if result not in (Gst.FlowReturn.OK, Gst.FlowReturn.FLUSHING):
        _fail(state, "RTSP input rejected a media packet.")
    return True


def _video_pts(state: dict, group: dict, source, data: bytes) -> int | None:
    """Preserve the camera's RTP frame clock across bursty arrivals."""
    clock = group.setdefault("video_clock", {})
    if "start_pts" not in clock:
        running = getattr(source, "get_current_running_time", lambda: 0)()
        none = getattr(state["runtime"].get("Gst"), "CLOCK_TIME_NONE", (1 << 64) - 1)
        if running == none:
            return None
        clock["start_pts"] = running
    return video.map_timestamp(
        clock,
        parse_rtp(data)["timestamp"],
        start_pts=clock["start_pts"],
        clock_rate=state["formats"]["video"].get("clock_rate", 90000),
    )


def _reset_viewers(state: dict):
    """Retire blocked shared playback pipelines without ending the camera stream.

    Called on the GLib worker with the state lock held. Shared media can affect
    every viewer, so close those connections and let clients establish fresh
    pipelines instead of dropping arbitrary compressed RTP packets.
    """
    groups = list(state["groups"])
    clients = list(state["clients"])
    state["groups"].clear()
    log_event(
        logging.WARNING,
        "rtsp_viewers_reset",
        category="rtsp_queue_overflow",
        clients=len(clients),
    )
    for client in clients:
        client.close()
    for group in groups:
        if not group["media"].unprepare():
            _fail(state, "RTSP playback cleanup failed.")


@asynccontextmanager
async def open_rtsp(
    formats: dict,
    path: str,
    *,
    resolution: str = "hd",
    host: str = "127.0.0.1",
    port: int = 8554,
):
    if not valid_path(path) or resolution not in ("hd", "sd"):
        raise ValueError("Invalid RTSP path or resolution.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError("RTSP host must be an IP address.") from None
    if type(port) is not int or not 0 <= port <= 65535:
        raise ValueError("Invalid RTSP port.")
    launch = launch_description(formats)
    async with open_runtime() as runtime:
        import gi

        gi.require_version("GstRtspServer", "1.0")
        gi.require_version("GstRtsp", "1.0")
        from gi.repository import GstRtsp, GstRtspServer

        state = {
            "runtime": runtime,
            "formats": formats,
            "groups": [],
            "parameters": {},
            "clients": set(),
            "lock": threading.RLock(),
            "closed": False,
            "started": time.monotonic(),
            "failure": asyncio.get_running_loop().create_future(),
        }

        def start():
            server = GstRtspServer.RTSPServer.new()
            state["server"] = server
            server.set_address(str(address))
            server.set_service(str(port))

            def client_connected(_server, client):
                if len(state["clients"]) >= 16:
                    log_event(logging.WARNING, "rtsp_client_limit_reached")
                    client.close()
                    return
                state["clients"].add(client)
                log_event(
                    logging.DEBUG,
                    "rtsp_client_connected",
                    clients=len(state["clients"]),
                )

                def closed(client):
                    state["clients"].discard(client)
                    log_event(
                        logging.DEBUG,
                        "rtsp_client_disconnected",
                        clients=len(state["clients"]),
                    )

                client.connect("closed", closed)
                for action in ("describe", "setup", "play", "pause", "teardown"):
                    client.connect(
                        action + "-request",
                        lambda _client, _context, action=action: log_event(
                            logging.DEBUG, "rtsp_" + action + "_request"
                        ),
                    )

            state["client_handler"] = server.connect(
                "client-connected", client_connected
            )
            server.get_session_pool().set_max_sessions(16)
            factory = GstRtspServer.RTSPMediaFactory.new()
            factory.set_launch(launch)
            factory.set_shared(True)
            factory.set_latency(100)
            factory.set_protocols(
                GstRtsp.RTSPLowerTrans.UDP | GstRtsp.RTSPLowerTrans.TCP
            )
            state["factory"] = factory
            state["factory_handler"] = factory.connect(
                "media-configure",
                lambda factory, media: _configure(state, factory, media),
            )
            mounts = server.get_mount_points()
            for mount in (path, path + "/" + resolution):
                mounts.add_factory(mount, factory)
            source_id = server.attach(runtime["context"])
            if not source_id:
                raise RuntimeError("RTSP port could not be bound.")
            state["source_id"] = source_id
            state["port"] = server.get_bound_port()

        try:
            await invoke(runtime, start)
            display_host = f"[{address}]" if address.version == 6 else str(address)
            state["urls"] = [
                f"rtsp://{display_host}:{state['port']}{path}",
                f"rtsp://{display_host}:{state['port']}{path}/{resolution}",
            ]
            yield state
        finally:
            state["closed"] = True

            def stop():
                for client in list(state["clients"]):
                    client.close()
                for group in list(state["groups"]):
                    group["media"].unprepare()
                if "source_id" in state:
                    source = runtime["context"].find_source_by_id(state["source_id"])
                    if source is not None:
                        source.destroy()
                if "client_handler" in state:
                    state["server"].disconnect(state["client_handler"])
                if "factory_handler" in state:
                    state["factory"].disconnect(state["factory_handler"])
                state["clients"].clear()
                state["groups"].clear()
                state["parameters"].clear()

            await invoke(runtime, stop)


def validate_formats(state: dict, formats: dict) -> None:
    if any(
        formats.get(kind) != state["formats"].get(kind) for kind in ("video", "audio")
    ):
        raise ValueError("Camera media format changed; restart the RTSP stream.")


def begin_upstream(state: dict, formats: dict, *, attempt: int) -> None:
    """Start a fresh RTP origin without replacing RTSP media or client sessions."""
    with state["lock"]:
        if state["closed"] or state["failure"].done():
            raise RuntimeError("RTSP server is unavailable.")
        validate_formats(state, formats)
        mapping = state.setdefault("continuity", continuity.new_continuity())
        if mapping["attempt"] and formats["video"]["encoding"] != "H265":
            raise ValueError("Upstream replacement requires HEVC video.")
        replacement = continuity.begin_attempt(mapping, attempt)
        state["video_recovery"] = {"seen": set()} if replacement else None
        if replacement:
            state["parameters"].clear()
            for group in state["groups"]:
                group["discontinuity"] = {"video", "audio"}


async def push_packet(state: dict, packet: dict, *, attempt: int | None = None):
    """Retain single-packet input for callers and native probes."""
    await push_packets(state, [packet], attempt=attempt)


async def push_packets(state: dict, packets: list[dict], *, attempt: int | None = None):
    """Forward one bounded batch in order, with a single GLib handoff."""
    if state["closed"] or state["failure"].done():
        raise RuntimeError("RTSP server is unavailable.")
    if not 1 <= len(packets) <= MAX_PACKET_BATCH:
        raise ValueError("Invalid RTSP packet batch size.")
    if any(packet["type"] not in ("video", "audio") for packet in packets):
        raise ValueError("Invalid RTSP packet type.")

    def check_attempt():
        if attempt is not None and (
            "continuity" not in state or state["continuity"]["attempt"] != attempt
        ):
            raise RuntimeError("Obsolete upstream attempt cannot deliver media.")

    def prepare(packet):
        kind, data = packet["type"], packet["rtp"]
        if "continuity" in state:
            gate = state.get("video_recovery")
            if kind == "video" and gate is not None:
                if not video.recovery_parameters(gate, data):
                    return None
            data = continuity.map_packet(
                state["continuity"],
                kind,
                data,
                state["formats"][kind],
                time.monotonic(),
            )
        if packet["type"] == "video":
            video.cache_parameters(
                state["parameters"],
                data,
                state["formats"]["video"]["encoding"],
            )
        return data

    # No native work is needed before a media pipeline has been configured.
    # The same lock makes cached parameters visible to a concurrent viewer setup.
    with state["lock"]:
        check_attempt()
        if "continuity" in state:
            for packet in packets:
                parse_rtp(packet["rtp"])
        if not state["groups"]:
            for packet in packets:
                prepare(packet)
            return

    def push():
        with state["lock"]:
            check_attempt()
            for packet in packets:
                data = prepare(packet)
                if data is None:
                    continue
                for group in list(state["groups"]):
                    pending = group.get("discontinuity", set())
                    kind = packet["type"]
                    source = group["sources"][kind]
                    pts = (
                        _video_pts(state, group, source, data)
                        if kind == "video"
                        else None
                    )
                    if kind in pending:
                        if kind == "video":
                            _recover_video(state, group)
                        accepted = _push(
                            state,
                            source,
                            data,
                            discontinuity=True,
                            pts=pts,
                        )
                        pending.discard(kind)
                    else:
                        accepted = _push(state, source, data, pts=pts)
                    if not accepted:
                        _reset_viewers(state)
                        return

    await invoke(state["runtime"], push)
