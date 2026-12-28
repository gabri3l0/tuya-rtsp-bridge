"""Human-readable bridge status lines shared by rtsp and service commands."""

BYTE_UNITS = ("kB", "MB", "GB", "TB")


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
