"""Human-readable bridge status lines shared by rtsp and service commands."""

BYTE_UNITS = ("kB", "MB", "GB", "TB")
FAILURE_MESSAGES = {
    "http_network": "Cannot reach Tuya over the network.",
    "http_timeout": "Tuya request timed out.",
    "mqtt_failure": "Camera signaling connection failed.",
    "mqtt_timeout": "Camera signaling timed out.",
    "peer_state": "Camera media connection was interrupted.",
    "dtls_closed": "Camera media connection closed.",
    "dtls_failed": "Camera media negotiation failed.",
    "data_channel_closed": "Camera control channel closed.",
    "data_channel_error": "Camera control channel failed.",
    "remote_disconnect": "Camera disconnected the session.",
    "webrtc_timeout": "Camera WebRTC setup timed out.",
    "callback_queue_overflow": "Camera event queue overflowed.",
    "peer_queue_overflow": "Camera media queue overflowed.",
    "packet_timeout": "Camera media packet timed out.",
    "video_timeout": "Camera did not deliver video.",
    "video_stall": "Camera video stream stopped advancing.",
    "access_rejected": "Tuya rejected account or camera access.",
}


def format_bytes(value: int) -> str:
    value = max(0, int(value))
    if value < 1000:
        return f"{value} B"
    amount = float(value)
    for unit in BYTE_UNITS:
        amount /= 1000
        if amount < 1000 or unit == BYTE_UNITS[-1]:
            return f"{amount:.1f} {unit}"
    return f"{amount:.1f} TB"


def format_rate(bits_per_second: float) -> str:
    rate = max(0.0, float(bits_per_second))
    if rate < 1000:
        return f"{rate:.0f} bps"
    if rate < 1_000_000:
        return f"{rate / 1000:.1f} kbps"
    return f"{rate / 1_000_000:.2f} Mbps"


def bridge_error_lines(status: dict | None) -> list[str]:
    """Format only fixed safe failure fields exposed by bridge control."""
    if not isinstance(status, dict):
        return []
    category = status.get("last_error_category")
    if not isinstance(category, str) or not category:
        return []
    lines = [FAILURE_MESSAGES.get(category, "Camera connection was interrupted.")]
    details = [f"category: {category}"]
    stage = status.get("last_error_stage")
    if isinstance(stage, str) and stage:
        details.append(f"stage: {stage}")
    delay = status.get("retry_delay_seconds")
    if isinstance(delay, (int, float)) and not isinstance(delay, bool) and delay >= 0:
        details.append(f"retry in {delay:g}s")
    lines.append(" | ".join(details))
    return lines


def rtc_download_lines(traffic: dict | None) -> list[str]:
    if not isinstance(traffic, dict):
        return []
    total = traffic.get("total_bytes")
    if type(total) is not int or total < 0:
        return []
    if total == 0:
        return ["RTC download: 0 B"]
    video = traffic.get("video_bytes", 0)
    audio = traffic.get("audio_bytes", 0)
    lines = [
        "RTC download: "
        f"{format_bytes(total)} "
        f"(video {format_bytes(video)}, audio {format_bytes(audio)})"
    ]
    elapsed = traffic.get("elapsed_seconds")
    average = traffic.get("average_bps")
    if (
        isinstance(elapsed, (int, float))
        and elapsed > 0
        and isinstance(average, (int, float))
    ):
        lines.append(f"RTC average download: {format_rate(average)}")
    return lines
