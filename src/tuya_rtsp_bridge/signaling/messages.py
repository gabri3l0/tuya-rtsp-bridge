"""Pure Tuya signaling frames and session routing, without network or media."""

import json
import secrets
import time
from copy import deepcopy

from tuya_rtsp_bridge.signaling.mqtt_config import topic_identity

MAX_MESSAGE_BYTES = 1_048_576


def new_session(msid: str, device_id: str, config: dict) -> dict:
    """Create isolated camera signaling state; all values stay in memory."""
    msid, device_id = topic_identity(msid), topic_identity(device_id)
    if not isinstance(config, dict):
        raise ValueError("Camera signaling configuration must be an object.")
    moto = topic_identity(config.get("motoId"))
    if not isinstance(config.get("auth"), str) or not config["auth"]:
        raise ValueError("Camera signaling auth is missing.")
    p2p = config.get("p2pConfig")
    if not isinstance(p2p, dict) or not isinstance(p2p.get("ices"), list):
        raise ValueError("Camera ICE server list is missing.")
    servers = []
    for server in p2p["ices"]:
        if (
            not isinstance(server, dict)
            or not isinstance(server.get("urls"), str)
            or not server["urls"]
        ):
            raise ValueError("Camera ICE server entry is invalid.")
        selected = {"urls": server["urls"]}
        for field in ("username", "credential"):
            if field in server:
                if not isinstance(server[field], str):
                    raise ValueError("Camera ICE credential is invalid.")
                if server[field]:
                    selected[field] = server[field]
        servers.append(selected)
    return {
        "msid": msid,
        "device_id": device_id,
        "moto_id": moto,
        "session_id": secrets.token_hex(16),
        "auth": config["auth"],
        "ices": servers,
        "publish_topic": f"/av/moto/{moto}/u/{device_id}",
    }


def _message(session: dict, kind: str, protocol: int, body: dict) -> dict:
    return {
        "protocol": protocol,
        "pv": "2.2",
        "t": time.time_ns() // 1_000_000,
        "data": {
            "header": {
                "type": kind,
                "from": session["msid"],
                "to": session["device_id"],
                "sub_dev_id": "",
                "sessionid": session["session_id"],
                "moto_id": session["moto_id"],
                "tid": "",
                "seq": 0,
                "rtx": 0,
            },
            "msg": body,
        },
    }


def offer_message(
    session: dict, sdp: str, resolution: str, stream_type: int, is_hevc: bool
) -> dict:
    if not isinstance(sdp, str) or not sdp:
        raise ValueError("Offer SDP must not be empty.")
    if (
        resolution not in ("hd", "sd")
        or type(stream_type) is not int
        or stream_type < 0
        or type(is_hevc) is not bool
    ):
        raise ValueError("Invalid offer stream settings.")
    if is_hevc:
        stream_type = 0 if resolution == "hd" else 1
    return _message(
        session,
        "offer",
        302,
        {
            "mode": "webrtc",
            "sdp": sdp,
            "stream_type": stream_type,
            "auth": session["auth"],
            "token": deepcopy(session["ices"]),
            "replay": {"is_replay": 0},
            "datachannel_enable": is_hevc,
        },
    )


def candidate_message(session: dict, candidate: str) -> dict:
    if not isinstance(candidate, str) or not candidate.strip():
        raise ValueError("ICE candidate must not be empty.")
    candidate = candidate.strip().removeprefix("a=").strip()
    if not candidate:
        raise ValueError("ICE candidate must not be empty.")
    return _message(
        session, "candidate", 302, {"mode": "webrtc", "candidate": "a=" + candidate}
    )


def control_message(session: dict, kind: str, value: int | None = None) -> dict:
    if kind == "disconnect" and value is None:
        return _message(session, kind, 302, {"mode": "webrtc"})
    if (
        kind not in ("resolution", "speaker")
        or type(value) is not int
        or value not in (0, 1)
    ):
        raise ValueError("Invalid camera signaling control.")
    return _message(session, kind, 312, {"mode": "webrtc", "cmdValue": value})


def encode_message(message: dict) -> bytes:
    """Serialize a nested JSON msg object, matching Go json.RawMessage framing."""
    try:
        payload = json.dumps(message, separators=(",", ":"), allow_nan=False).encode()
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ValueError("Unable to encode signaling message.") from None
    if len(payload) > MAX_MESSAGE_BYTES:
        raise ValueError("Signaling message is too large.")
    return payload


def receive_event(payload: bytes, session_id: str) -> dict | None:
    """Match a reply to one active session; ignore other sessions/unknown events."""
    topic_identity(session_id)
    if not isinstance(payload, bytes) or len(payload) > MAX_MESSAGE_BYTES:
        raise ValueError("Invalid signaling message size or type.")
    try:
        packet = json.loads(payload)
        header = packet["data"]["header"]
        if not isinstance(header, dict) or not isinstance(header.get("sessionid"), str):
            raise ValueError
        if header["sessionid"] != session_id:
            return None
        kind = header.get("type")
        if kind not in ("answer", "candidate", "disconnect"):
            return None
        body = packet["data"]["msg"]
        if not isinstance(body, dict) or body.get("mode") != "webrtc":
            raise ValueError
        if kind == "answer":
            sdp = body.get("sdp")
            if not isinstance(sdp, str) or not sdp:
                raise ValueError
            return {"type": kind, "sdp": sdp}
        if kind == "candidate":
            candidate = body.get("candidate")
            if not isinstance(candidate, str):
                raise ValueError
            candidate = candidate.strip().removeprefix("a=").strip()
            return {"type": kind, "candidate": candidate}
        return {"type": kind}
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        raise ValueError("Invalid camera signaling reply.") from None
