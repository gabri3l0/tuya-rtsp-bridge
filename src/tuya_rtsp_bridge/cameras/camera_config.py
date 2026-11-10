"""Fetch transient connection data and select cacheable media capabilities."""

import json
import secrets

import httpx

from tuya_rtsp_bridge.cloud.tuya_http import post_api
from tuya_rtsp_bridge.signaling.session_diagnostics import log_config_lifetime


def parse_skill(value: str) -> dict:
    """Validate Go skill JSON and retain only known media fields."""
    if not isinstance(value, str) or not value:
        raise RuntimeError("Tuya camera capabilities are missing.")
    try:
        raw = json.loads(value)
    except ValueError:
        raise RuntimeError("Tuya returned invalid camera capability JSON.") from None
    if not isinstance(raw, dict):
        raise RuntimeError("Tuya camera capabilities must be an object.")
    webrtc = raw.get("webrtc", 0)
    if type(webrtc) is not int or webrtc < 0:
        raise RuntimeError("Tuya returned an invalid WebRTC capability.")
    result = {"webrtc": webrtc}
    fields = {
        "audios": ("channels", "dataBit", "codecType", "sampleRate"),
        "videos": ("streamType", "codecType", "width", "height", "sampleRate"),
    }
    for kind, names in fields.items():
        entries = raw.get(kind)
        if entries is None:
            entries = []
        if not isinstance(entries, list):
            raise RuntimeError("Tuya returned an invalid media capability list.")
        result[kind] = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise RuntimeError("Tuya returned an invalid media capability.")
            media = {}
            for name in names:
                value = entry.get(name, 0)
                if type(value) is not int or value < 0:
                    raise RuntimeError(
                        "Tuya returned an invalid media capability value."
                    )
                media[name] = value
            if kind == "videos" and "profileId" in entry:
                if not isinstance(entry["profileId"], str):
                    raise RuntimeError("Tuya returned an invalid video profile.")
                media["profileId"] = entry["profileId"]
            result[kind].append(media)
    return result


def cacheable_capabilities(config: dict) -> dict:
    """Select media metadata, never auth/localKey/P2P/ICE credentials."""
    skill = parse_skill(config.get("skill"))
    summary = {}
    if "protocolVersion" in config:
        if not isinstance(config["protocolVersion"], str):
            raise RuntimeError("Tuya returned an invalid camera protocol version.")
        summary["protocolVersion"] = config["protocolVersion"]
    for field in ("supportsWebrtc", "supportWebrtcRecord", "supportsPtz"):
        if field in config:
            if not isinstance(config[field], bool):
                raise RuntimeError("Tuya returned an invalid camera support flag.")
            summary[field] = config[field]
    # The misspelling is part of Tuya's response and the Go reference schema.
    for field in ("videoClarity", "vedioClarity"):
        if field in config:
            if type(config[field]) is not int or config[field] < 0:
                raise RuntimeError("Tuya returned an invalid camera clarity value.")
            summary[field] = config[field]
    if "vedioClaritys" in config:
        values = config["vedioClaritys"]
        if values is None:
            values = []
        if not isinstance(values, list) or any(
            type(v) is not int or v < 0 for v in values
        ):
            raise RuntimeError("Tuya returned an invalid camera clarity list.")
        summary["vedioClaritys"] = list(values)
    return {"skill": json.dumps(skill, separators=(",", ":")), "capabilities": summary}


async def get_webrtc_config(
    client: httpx.AsyncClient, device_id: str, *, attempt: int = 1
) -> dict:
    """Return transient raw config for future connection setup; never log/save it."""
    if not isinstance(device_id, str) or not device_id.strip():
        raise ValueError("A camera device identity is required.")
    result = (
        await post_api(
            client,
            "/api/jarvis/config",
            {
                "devId": device_id,
                "clientTraceId": format(secrets.randbits(63), "x"),
            },
        )
    )["result"]
    if not isinstance(result, dict):
        raise RuntimeError("Tuya returned an invalid camera configuration.")
    # Validate cacheable fields now. ICE/signaling-specific checks belong to M3.
    cacheable_capabilities(result)
    log_config_lifetime("webrtc", result, attempt=attempt)
    return result
