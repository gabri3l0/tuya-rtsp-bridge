"""Transient Tuya MQTT credentials and WSS connection settings."""

import re
from urllib.parse import urlsplit

import httpx

from tuya_rtsp_bridge.cloud.tuya_http import post_api
from tuya_rtsp_bridge.signaling.session_diagnostics import log_config_lifetime


def topic_identity(value: str) -> str:
    """Reject topic separators, wildcards, and control characters in identities."""
    if (
        not isinstance(value, str)
        or not value
        or any(character in value for character in "/+#")
        or any(ord(character) < 33 or ord(character) == 127 for character in value)
    ):
        raise ValueError("Invalid MQTT topic identity.")
    return value


async def get_mqtt_config(client: httpx.AsyncClient, *, attempt: int = 1) -> dict:
    """Fetch fresh credentials; caller must not print or persist the result."""
    result = (await post_api(client, "/api/jarvis/mqtt", {}))["result"]
    if not isinstance(result, dict):
        raise RuntimeError("Tuya returned invalid MQTT credentials.")
    try:
        topic_identity(result.get("msid"))
    except ValueError:
        raise RuntimeError("Tuya returned an invalid MQTT identity.") from None
    if not isinstance(result.get("password"), str) or not result["password"]:
        raise RuntimeError("Tuya returned an invalid MQTT password.")
    log_config_lifetime("mqtt", result, attempt=attempt)
    return {"msid": result["msid"], "password": result["password"]}


def connection_settings(mobile_mqtts_url: str, credentials: dict) -> dict:
    """Reproduce Go web_<msid> identity and WSS /mqtt without making a connection."""
    if not isinstance(mobile_mqtts_url, str) or not re.fullmatch(
        r"[A-Za-z0-9.-]+(?::[0-9]+)?", mobile_mqtts_url
    ):
        raise ValueError("MQTT broker must be a hostname with an optional port.")
    try:
        url = urlsplit("wss://" + mobile_mqtts_url + "/mqtt")
        port = 443 if url.port is None else url.port
    except ValueError:
        raise ValueError("MQTT broker has an invalid port.") from None
    hostname = url.hostname or ""
    if (
        len(hostname) > 253
        or not all(
            re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
            for label in hostname.rstrip(".").split(".")
        )
        or not 1 <= port <= 65535
    ):
        raise ValueError("MQTT broker has an invalid host or port.")
    if not isinstance(credentials, dict):
        raise ValueError("MQTT credentials must be an object.")
    msid = topic_identity(credentials.get("msid"))
    password = credentials.get("password")
    if not isinstance(password, str) or not password:
        raise ValueError("MQTT password must not be empty.")
    return {
        "url": url.geturl(),
        "host": url.hostname,
        "port": port,
        "path": "/mqtt",
        "client_id": "web_" + msid,
        "username": "web_" + msid,
        "password": password,
        "subscribe_topic": "/av/u/" + msid,
        "qos": 1,
        "keepalive": 60,
        "clean_session": True,
    }
