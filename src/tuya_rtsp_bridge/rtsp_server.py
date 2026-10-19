"""One-camera GStreamer RTSP service, fed by normalized compressed RTP."""

import asyncio
import ipaddress
import logging
import struct
import threading
from contextlib import asynccontextmanager

from tuya_rtsp_bridge.camera_paths import valid_path
from tuya_rtsp_bridge.gst_runtime import invoke, open_runtime
from tuya_rtsp_bridge.logging import log_event
from tuya_rtsp_bridge.rtp_media import parse_rtp

MAX_BUFFERS = 64
MAX_BYTES = 4_194_304


def launch_description(formats: dict) -> str:
    video = formats["video"]
    if video["encoding"] not in ("H264", "H265"):
        raise ValueError("Unsupported RTSP video encoding.")
    codec = video["encoding"].lower()
    launch = (
        "( appsrc name=video_src is-live=true format=time "
        "do-timestamp=true block=false "
        f"max-buffers={MAX_BUFFERS} max-bytes={MAX_BYTES} "
        f'caps="application/x-rtp,media=video,encoding-name={video["encoding"]},'
        'clock-rate=90000,payload=96" '
        f"! rtp{codec}depay ! rtp{codec}pay name=pay0 pt=96 config-interval=-1 "
    )
    audio = formats["audio"]
    if audio:
        enc = audio["encoding"]
        if enc not in ("L16", "PCMU", "PCMA"):
            raise ValueError("Unsupported RTSP audio encoding.")
        rate, channels, pt = (
            audio["clock_rate"],
            audio["channels"],
            audio["payload_type"],
        )
        # Preserve the camera's audio RTP clock and packetization, as Go does.
        # appsrc arrival timestamps schedule forwarding only; the passthrough
        # payloader must not regenerate RTP timestamps from them.
        launch += (
            "appsrc name=audio_src is-live=true format=time "
            "do-timestamp=true block=false "
            f"max-buffers={MAX_BUFFERS} max-bytes={MAX_BYTES} "
            f'caps="application/x-rtp,media=audio,encoding-name={enc},'
            f"clock-rate={rate},payload={pt},channels={channels},"
            f'encoding-params=(string){channels}" '
            f"! rtppassthroughpay name=pay1 pt={pt} "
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


def _cache_parameters(state: dict, data: bytes):
    header = parse_rtp(data)
    payload = data[header["payload_start"] : header["payload_end"]]
    encoding = state["formats"]["video"]["encoding"]
    if encoding == "H265" and len(payload) >= 2:
        kind = (payload[0] >> 1) & 63
        if kind in (32, 33, 34):
            state["parameters"][kind] = data
        elif kind == 48:
            offset = 2
            while offset + 2 <= len(payload):
                length = struct.unpack_from("!H", payload, offset)[0]
                offset += 2
                if length < 2 or offset + length > len(payload):
                    break
                if (payload[offset] >> 1) & 63 in (32, 33, 34):
                    state["parameters"][48] = data
                    break
                offset += length
    elif encoding == "H264" and payload:
        kind = payload[0] & 31
        if kind in (7, 8, 24):
            state["parameters"][kind] = data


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
    if state["closed"] or state["failure"].done():
        raise RuntimeError("RTSP server is unavailable.")
    if packet["type"] not in ("video", "audio"):
        raise ValueError("Invalid RTSP packet type.")

    def push():
        with state["lock"]:
            if packet["type"] == "video":
                _cache_parameters(state, packet["rtp"])
            for group in list(state["groups"]):
                _push(state, group["sources"][packet["type"]], packet["rtp"])

    await invoke(state["runtime"], push)
