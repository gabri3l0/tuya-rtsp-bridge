"""Status formatting keeps download totals and averages readable and bounded."""

from tuya_rtsp_bridge.runtime.status_format import (
    bridge_error_lines,
    format_bytes,
    format_rate,
    rtc_download_lines,
)


def test_format_bytes_uses_decimal_units():
    assert format_bytes(-5) == "0 B"
    assert format_bytes(0) == "0 B"
    assert format_bytes(999) == "999 B"
    assert format_bytes(1500) == "1.5 kB"
    assert format_bytes(1_500_000) == "1.5 MB"
    assert format_bytes(2_500_000_000) == "2.5 GB"
    assert format_bytes(1_500_000_000_000) == "1.5 TB"


def test_format_rate_switches_units_for_average_speed():
    assert format_rate(0) == "0 bps"
    assert format_rate(950) == "950 bps"
    assert format_rate(1500) == "1.5 kbps"
    assert format_rate(1_500_000) == "1.50 Mbps"


def test_rtc_download_lines_include_breakdown_and_average_when_active():
    traffic = {
        "total_bytes": 1_500_000,
        "video_bytes": 1_400_000,
        "audio_bytes": 100_000,
        "elapsed_seconds": 10.0,
        "average_bps": 1_200_000.0,
    }
    assert rtc_download_lines(traffic) == [
        "RTC download: 1.5 MB (video 1.4 MB, audio 100.0 kB)",
        "RTC average download: 1.20 Mbps",
    ]


def test_bridge_error_lines_show_fixed_safe_failure_details():
    assert bridge_error_lines(
        {
            "last_error_category": "http_network",
            "last_error_stage": "config_fetch",
            "retry_delay_seconds": 5,
        }
    ) == [
        "Cannot reach Tuya over the network.",
        "category: http_network | stage: config_fetch | retry in 5s",
    ]
    assert bridge_error_lines(
        {"last_error_category": "something_new", "last_error_stage": "media_receive"}
    ) == [
        "Camera connection was interrupted.",
        "category: something_new | stage: media_receive",
    ]
    assert bridge_error_lines(None) == []
    assert bridge_error_lines({}) == []


def test_rtc_download_lines_handle_missing_or_empty_traffic():
    assert rtc_download_lines(None) == []
    assert rtc_download_lines({}) == []
    empty = {
        "total_bytes": 0,
        "video_bytes": 0,
        "audio_bytes": 0,
        "elapsed_seconds": 0.0,
        "average_bps": 0.0,
    }
    assert rtc_download_lines(empty) == ["RTC download: 0 B"]
