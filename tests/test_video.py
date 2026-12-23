"""Compressed video parameter cache regressions."""

from tuya_rtsp_bridge.media.video import cache_parameters, map_timestamp


def test_parameter_cache_does_not_replace_aggregation_with_unrelated_frames():
    import struct

    parameters = {}

    def packet(payload):
        return struct.pack("!BBHII", 0x80, 96, 1, 1, 0) + payload

    vps = packet(bytes([32 << 1, 1]) + b"dummy")
    cache_parameters(parameters, vps, "H265")
    assert parameters[32] == vps
    aggregation = packet(
        bytes([48 << 1, 1]) + b"\x00\x04" + bytes([33 << 1, 1]) + b"xx"
    )
    cache_parameters(parameters, aggregation, "H265")
    unrelated = packet(bytes([48 << 1, 1]) + b"\x00\x04\x02\x01xx")
    cache_parameters(parameters, unrelated, "H265")
    assert parameters[48] == aggregation


def test_rtp_timestamp_clock_preserves_spacing_across_wrap_and_duplicates():
    clock = {}
    start = 5_000_000_000
    assert map_timestamp(clock, 0xFFFFFF00, start_pts=start) == start
    assert map_timestamp(clock, 0xFFFFFF00, start_pts=start) == start
    assert map_timestamp(clock, 0x1C4C, start_pts=start) == start + 83_333_333
    assert map_timestamp(clock, 0xFFFFFF00, start_pts=start) == start + 83_333_333
    assert map_timestamp(clock, 0x3998, start_pts=start) == start + 166_666_666
