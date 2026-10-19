"""Bootstrap one explicitly selected saved camera into foreground RTSP."""

import ipaddress
from pathlib import Path

from tuya_rtsp_bridge import storage
from tuya_rtsp_bridge.camera_config import get_webrtc_config
from tuya_rtsp_bridge.camera_paths import valid_path
from tuya_rtsp_bridge.mqtt_config import connection_settings, get_mqtt_config
from tuya_rtsp_bridge.mqtt_transport import open_mqtt
from tuya_rtsp_bridge.rtp_media import next_packet, select_media
from tuya_rtsp_bridge.rtsp_server import open_rtsp, push_packet
from tuya_rtsp_bridge.sessions import validate_session_identity
from tuya_rtsp_bridge.signaling import new_session
from tuya_rtsp_bridge.tuya_http import create_client, get_app_info
from tuya_rtsp_bridge.webrtc_signaling import signaled_peer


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
                packet = await next_packet(connection, formats, timeout=timeout)
                await push_packet(rtsp, packet)
                ready(rtsp["urls"])
                while True:
                    packet = await next_packet(connection, formats, timeout=timeout)
                    await push_packet(rtsp, packet)
