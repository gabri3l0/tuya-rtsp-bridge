"""One-camera GStreamer RTSP service, fed by normalized compressed RTP."""

import asyncio
import ipaddress
import logging
import threading
from contextlib import asynccontextmanager

from tuya_rtsp_bridge.cameras.camera_paths import valid_path
from tuya_rtsp_bridge.logging import log_event
from tuya_rtsp_bridge.media import audio, video
from tuya_rtsp_bridge.media.rtp import MAX_PACKET_BATCH
from tuya_rtsp_bridge.runtime.gst_runtime import invoke, open_runtime

MAX_BUFFERS = 64
MAX_BYTES = 4_194_304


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
        for packet in state["parameters"].values():
            _push(state, sources["video"], packet)

    def unprepared(*_):
        with state["lock"]:
            if group in state["groups"]:
                state["groups"].remove(group)
            handler = group.pop("handler", None)
            if handler is not None:
                media.disconnect(handler)

    group["handler"] = media.connect("unprepared", unprepared)


def _push(state: dict, source, data: bytes):
    if source is None:
        return
    if (
        source.get_property("current-level-buffers") >= MAX_BUFFERS
        or source.get_property("current-level-bytes") + len(data) > MAX_BYTES
    ):
        _fail(state, "RTSP input queue overflowed.")
        return
    Gst = state["runtime"]["Gst"]
    buffer = Gst.Buffer.new_allocate(None, len(data), None)
    buffer.fill(0, data)
    result = source.emit("push-buffer", buffer)
    if result not in (Gst.FlowReturn.OK, Gst.FlowReturn.FLUSHING):
        _fail(state, "RTSP input rejected a media packet.")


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
                    logging.INFO, "rtsp_client_connected", clients=len(state["clients"])
                )

                def closed(client):
                    state["clients"].discard(client)
                    log_event(
                        logging.INFO,
                        "rtsp_client_disconnected",
                        clients=len(state["clients"]),
                    )

                client.connect("closed", closed)
                for action in ("describe", "setup", "play", "pause", "teardown"):
                    client.connect(
                        action + "-request",
                        lambda _client, _context, action=action: log_event(
                            logging.INFO, "rtsp_" + action + "_request"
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


async def push_packet(state: dict, packet: dict):
    """Retain single-packet input for callers and native probes."""
    await push_packets(state, [packet])


async def push_packets(state: dict, packets: list[dict]):
    """Forward one bounded batch in order, with a single GLib handoff."""
    if state["closed"] or state["failure"].done():
        raise RuntimeError("RTSP server is unavailable.")
    if not 1 <= len(packets) <= MAX_PACKET_BATCH:
        raise ValueError("Invalid RTSP packet batch size.")
    if any(packet["type"] not in ("video", "audio") for packet in packets):
        raise ValueError("Invalid RTSP packet type.")

    def cache(packet):
        if packet["type"] == "video":
            video.cache_parameters(
                state["parameters"],
                packet["rtp"],
                state["formats"]["video"]["encoding"],
            )

    # No native work is needed before a media pipeline has been configured.
    # The same lock makes cached parameters visible to a concurrent viewer setup.
    with state["lock"]:
        if not state["groups"]:
            for packet in packets:
                cache(packet)
            return

    def push():
        with state["lock"]:
            for packet in packets:
                cache(packet)
                for group in list(state["groups"]):
                    _push(state, group["sources"][packet["type"]], packet["rtp"])

    await invoke(state["runtime"], push)
