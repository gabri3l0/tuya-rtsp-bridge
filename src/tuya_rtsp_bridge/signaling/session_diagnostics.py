"""Allowlisted lifetime metadata; never copy credentials into diagnostics."""

import logging

from tuya_rtsp_bridge.logging import log_event


def _duration(value):
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else None


def log_config_lifetime(kind: str, config: dict, *, attempt: int = 1) -> None:
    """Report known fields without guessing missing expiry or web API units."""
    fields = {
        "attempt": attempt,
        "source": kind,
        "reported_expire_time": _duration(config.get("expire_time")),
        "expire_time_unit": "unverified_for_web_api",
    }
    if kind == "webrtc":
        p2p = config.get("p2pConfig")
        servers = p2p.get("ices") if isinstance(p2p, dict) else None
        fields["ice_ttl_seconds"] = (
            [
                _duration(server.get("ttl")) if isinstance(server, dict) else None
                for server in servers
            ]
            if isinstance(servers, list)
            else None
        )
    log_event(logging.DEBUG, "tuya_config_lifetime", **fields)
