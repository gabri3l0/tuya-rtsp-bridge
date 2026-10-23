"""Bootstrap one explicitly selected saved camera into foreground RTSP."""

import ipaddress
import logging
import time
from pathlib import Path

from tuya_rtsp_bridge.auth.sessions import validate_session_identity
from tuya_rtsp_bridge.cameras.camera_config import get_webrtc_config
from tuya_rtsp_bridge.cameras.camera_paths import valid_path
from tuya_rtsp_bridge.cloud.tuya_http import create_client, get_app_info
from tuya_rtsp_bridge.data import storage
from tuya_rtsp_bridge.logging import log_event
from tuya_rtsp_bridge.media.formats import select_media
from tuya_rtsp_bridge.media.rtp import next_packets
from tuya_rtsp_bridge.media.webrtc.webrtc_signaling import signaled_peer
from tuya_rtsp_bridge.signaling.messages import new_session
from tuya_rtsp_bridge.signaling.mqtt_config import connection_settings, get_mqtt_config
from tuya_rtsp_bridge.signaling.mqtt_transport import open_mqtt
from tuya_rtsp_bridge.streaming.rtsp_server import open_rtsp, push_packets


def select_camera(directory: Path, selector: str | None, user: str | None) -> dict:
    cameras = storage.get_camera_registry(directory)["cameras"]
    if user:
        cameras = [camera for camera in cameras if camera["userKey"] == user]
    if selector:
        matched = [
            camera
            for camera in cameras
            if selector in (camera["deviceId"], camera.get("rtspPath"))
        ]
        cameras = matched or [
            camera for camera in cameras if selector == camera.get("deviceName")
        ]
    if not cameras:
        raise ValueError("No matching cached camera. Run cameras refresh first.")
    if len(cameras) != 1:
        raise ValueError(
            "Choose a camera ID/path and --user when multiple accounts match."
        )
    if not valid_path(cameras[0].get("rtspPath")):
        raise ValueError("Camera path is missing or unsafe. Run cameras refresh first.")
    return cameras[0]


async def serve_camera(
    directory: Path,
    selector: str | None,
    user: str | None,
    *,
    resolution: str,
    host: str,
    port: int,
    timeout: int,
    ready,
):
    try:
        ipaddress.ip_address(host)
    except ValueError:
        raise ValueError("RTSP host must be an IP address.") from None
    camera = select_camera(directory, selector, user)
    account = next(
        (
            account
            for account in storage.list_users(directory)
            if account["userKey"] == camera["userKey"]
        ),
        None,
    )
    if account is None:
        raise ValueError("Camera account is missing. Use auth add and cameras refresh.")
    data = account["sessionData"]
    validate_session_identity(account["email"], data)
    domain = data["loginResult"].get("domain")
    if not isinstance(domain, dict):
        raise ValueError("Saved session has no broker domain. Run auth refresh.")
    async with create_client(account["region"], data) as http:
        await get_app_info(http)
        credentials = await get_mqtt_config(http)
        config = await get_webrtc_config(http, camera["deviceId"])
    formats = select_media(config["skill"], resolution)
    if not formats["hevc"]:
        raise ValueError(
            "Standard H264 WebRTC reception is not ready yet. Select an HEVC stream."
        )
    audio = formats["audio"]
    log_event(
        logging.INFO,
        "camera_media_selected",
        resolution=resolution,
        video_encoding=formats["video"]["encoding"],
        audio_encoding=audio["encoding"] if audio else None,
        audio_clock_rate=audio["clock_rate"] if audio else None,
        audio_channels=audio["channels"] if audio else None,
        audio_payload_type=audio["payload_type"] if audio else None,
        audio_swap_samples=audio["swap_samples"] if audio else None,
    )
    settings = connection_settings(domain.get("mobileMqttsUrl"), credentials)
    session = new_session(credentials["msid"], camera["deviceId"], config)
    async with open_rtsp(
        formats, camera["rtspPath"], resolution=resolution, host=host, port=port
    ) as rtsp:
        async with open_mqtt(settings, timeout=timeout) as transport:
            async with signaled_peer(
                transport,
                session,
                resolution=resolution,
                stream_type=formats["stream_type"],
                hevc=True,
                timeout=timeout,
            ) as connection:
                counts = {"video": 0, "audio": 0}
                last_audio = None
                max_audio_gap = 0.0
                reported = time.monotonic()
                announced = False
                while True:
                    packets = await next_packets(connection, formats, timeout=timeout)
                    now = time.monotonic()
                    for packet in packets:
                        kind = packet["type"]
                        counts[kind] += 1
                        if counts[kind] == 1:
                            log_event(logging.INFO, "camera_first_packet", media=kind)
                        if kind == "audio":
                            if last_audio is not None:
                                max_audio_gap = max(max_audio_gap, now - last_audio)
                            last_audio = now
                    await push_packets(rtsp, packets)
                    if not announced:
                        ready(rtsp["urls"])
                        announced = True
                    if now - reported >= 10:
                        log_event(
                            logging.INFO,
                            "camera_packet_summary",
                            video_packets=counts["video"],
                            audio_packets=counts["audio"],
                            max_audio_receive_gap_ms=round(max_audio_gap * 1000),
                            audio_idle_ms=round((now - last_audio) * 1000)
                            if last_audio is not None
                            else None,
                            malformed=connection.get("packet_counts", {}).get(
                                "malformed", 0
                            ),
                            unmatched=connection.get("packet_counts", {}).get(
                                "unmatched", 0
                            ),
                        )
                        reported = now
                        max_audio_gap = 0.0
