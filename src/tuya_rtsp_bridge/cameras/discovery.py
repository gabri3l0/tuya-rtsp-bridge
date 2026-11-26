"""Account-scoped camera discovery from the pinned Go browser endpoints."""

from pathlib import Path

import httpx

from tuya_rtsp_bridge.auth.sessions import validate_session_identity
from tuya_rtsp_bridge.cameras.camera_config import (
    cacheable_capabilities,
    get_webrtc_config,
)
from tuya_rtsp_bridge.cameras.camera_paths import assign_paths
from tuya_rtsp_bridge.cloud.tuya_http import create_client, get_app_info, post_api
from tuya_rtsp_bridge.data import storage


def object_list(value) -> list[dict]:
    """Allow Go's null slices; reject other unexpected collection shapes."""
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise RuntimeError("Tuya returned an invalid discovery collection.")
    return value


def nested_list(value: dict, key: str) -> list[dict]:
    """Missing Go slice fields mean empty rooms or no shared devices."""
    return object_list(value.get(key))


def camera_metadata(device: dict, key: str) -> dict | None:
    """Keep only reference camera categories and a small allowlist of metadata."""
    if device.get("category") not in ("sp", "dghsxj", "dmsxj"):
        return None
    if not isinstance(device.get("deviceId"), str) or not device["deviceId"].strip():
        raise RuntimeError("Tuya returned a camera without a valid device identity.")
    camera = {
        "userKey": key,
        "deviceId": device["deviceId"],
        "category": device["category"],
    }
    for field in ("deviceName", "productId", "uuid"):
        value = device.get(field, "")
        if not isinstance(value, str):
            raise RuntimeError("Tuya returned invalid camera metadata.")
        camera[field] = value
    return camera


async def discover_cameras(
    region: str,
    email: str,
    session_data: dict,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict]:
    """Return camera metadata and capabilities; partial discovery raises an error."""
    key = storage.user_key(region, email)
    validate_session_identity(email, session_data)
    devices = []
    async with create_client(region, session_data, transport=transport) as client:
        await get_app_info(client)
        homes = object_list(
            (await post_api(client, "/api/new/common/homeList"))["result"]
        )
        print(f"[DEBUG] Homes found: {len(homes)}")
        seen_homes = set()
        for home in homes:
            gid = home.get("gid")
            if type(gid) is not int or gid <= 0:
                raise RuntimeError("Tuya returned an invalid home identity.")
            if gid in seen_homes:
                continue
            seen_homes.add(gid)
            rooms = object_list(
                (
                    await post_api(
                        client, "/api/new/common/roomList", {"homeId": str(gid)}
                    )
                )["result"]
            )
            print(f"[DEBUG] Home {gid}: {len(rooms)} rooms")
            for room in rooms:
                room_devices = nested_list(room, "deviceList")
                print(f"[DEBUG] Room devices: {len(room_devices)}")
                print(
                    "[DEBUG] Categories:",
                    [device.get("category") for device in room_devices]
                )
                devices.extend(room_devices)
        shared = (await post_api(client, "/api/new/playback/shareList"))["result"]
        if not isinstance(shared, dict):
            raise RuntimeError("Tuya returned invalid shared-home information.")
        for home in nested_list(shared, "securityWebCShareInfoList"):
            devices.extend(nested_list(home, "deviceInfoList"))
        cameras = {}
        for device in devices:
            camera = camera_metadata(device, key)
            print({
                "deviceId": device.get("deviceId"),
                "deviceName": device.get("deviceName"),
                "category": device.get("category"),
                "productId": device.get("productId"),
                "uuid": device.get("uuid"),
            })
            if camera is None:
                print(
                    f"[DEBUG] Device ignored: category={device.get('category')}"
                )
                continue
            if camera is not None:
                # The owned record takes precedence over repeated/shared occurrences.
                cameras.setdefault(camera["deviceId"], camera)
        for camera in cameras.values():
            config = await get_webrtc_config(client, camera["deviceId"])
            camera.update(cacheable_capabilities(config))
    return list(cameras.values())


async def refresh_cameras(
    directory: Path,
    region: str,
    email: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """Save one complete discovery, preserving other accounts and cached extras."""
    user = storage.get_user(directory, region, email)
    if user is None:
        raise ValueError("Account not found. Use auth add first.")
    existing = {
        camera["deviceId"]: camera
        for camera in storage.get_cameras_for_user(directory, user["userKey"])
    }
    cameras = await discover_cameras(
        region, user["email"], user["sessionData"], transport=transport
    )
    # Retain existing paths/extras; fresh capability fields take precedence.
    cameras = [{**existing.get(camera["deviceId"], {}), **camera} for camera in cameras]
    others = [
        camera
        for camera in storage.get_camera_registry(directory)["cameras"]
        if camera["userKey"] != user["userKey"]
    ]
    storage.save_camera_registry(directory, assign_paths(others + cameras))
    return len(cameras)
