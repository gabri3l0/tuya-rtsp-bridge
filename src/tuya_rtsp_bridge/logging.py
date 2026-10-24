"""Structured application events with conservative secret redaction."""

import json
import logging
import re
import time
from datetime import datetime, timezone

REDACTED = "[REDACTED]"
LOGGER_NAME = "tuya_rtsp_bridge"
SECRET_KEYS = {
    "auth",
    "authorization",
    "proxyauthorization",
    "sid",
    "sessionid",
    "sessiondata",
    "loginresult",
    "localkey",
    "icepwd",
    "iceufrag",
    "sdp",
    "candidate",
    "candidates",
    "ices",
    "iceservers",
    "p2pconfig",
    "headers",
    "body",
    "payload",
    "email",
    "username",
    "uid",
    "msid",
    "motoid",
    "publishtopic",
    "subscribetopic",
    "deviceid",
    "uuid",
    "userkey",
}
SECRET_TEXT = re.compile(
    r"""\b(?:authorization|set-cookie|cookie)\s*:
    |\bbearer\s+\S+
    |\b(?:password|passwd|pwd|token|access[_-]?token|refresh[_-]?token
    |secret|sid|auth|credential|cookie)["']?\s*[:=]
    |(?:^|\n)(?:v=0(?:\r?\n|$)|m=(?:audio|video|application)\s
    |a=(?:ice-pwd|ice-ufrag|candidate|fingerprint):)
    |[a-z][a-z0-9+.-]*://[^/\s]*@
    """,
    re.IGNORECASE | re.VERBOSE,
)


def redact(value, key: str = ""):
    """Copy JSON-like fields, masking secrets and raw protocol payloads."""
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    if normalized in SECRET_KEYS or any(
        part in normalized
        for part in ("password", "passwd", "token", "credential", "secret", "cookie")
    ):
        return REDACTED
    if isinstance(value, dict):
        return {str(name): redact(item, str(name)) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return REDACTED if SECRET_TEXT.search(value) else value
    if value is None or isinstance(value, (bool, int, float)):
        return value
    # Never call str() on unknown objects: exceptions may embed request secrets.
    return f"[{type(value).__name__}]"


def configure_logging(level: str = "INFO") -> None:
    """Configure only our logger; leave third-party and root loggers untouched."""
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level.upper())
    for handler in logger.handlers:
        handler.close()
    logger.handlers.clear()
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.propagate = False


def log_event(level: int, event: str, **fields) -> None:
    """Write one redacted JSON event to stderr when its level is enabled."""
    logger = logging.getLogger(LOGGER_NAME)
    if not logger.isEnabledFor(level):
        return
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": logging.getLevelName(level),
        "event": redact(event),
        "fields": redact(fields),
    }
    logger.log(level, json.dumps(record, ensure_ascii=False))


def record_failure(state: dict, category: str, **fields) -> None:
    """Retain the first observed failure; callers supply fixed safe categories."""
    if (
        state.get("closed")
        or state.get("shutdown_requested")
        or "failure_category" in state
    ):
        return
    now = time.monotonic()
    state.update(failure_category=category, failure_at=now)
    log_event(
        logging.DEBUG,
        "connection_failure",
        category=category,
        elapsed_ms=round((now - state.get("started", now)) * 1000),
        shutdown_requested=False,
        **fields,
    )
