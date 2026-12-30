"""Regressions for player exits and false progress during camera outages."""

import io
import os
import shutil
import subprocess
import sys
import threading

import pytest

from tuya_rtsp_bridge.display import mpv_status, player, recovery

HEARTBEAT = "[showinfo@tuya_display_watch] n: 0 pts: 0\n"


def child(text="", code=0, delay=0):
    return [
        sys.executable,
        "-c",
        f"import sys,time; sys.stderr.write({text!r}); sys.stderr.flush(); "
        f"time.sleep({delay}); sys.exit({code})",
    ]


def test_source_layout_skips_rearrangement_and_format_conversion():
    command = player.player_command(
        "rtsp://127.0.0.1:8554/Test/hd",
        fit="contain",
        layout="source",
        backend="ffplay",
    )
    graph = command[command.index("-vf") + 1]
    assert graph == "showinfo@tuya_display_watch=checksum=0"
    assert "format=rgba" not in player.layout_filter("contain")


def test_unknown_layout_is_rejected():
    with pytest.raises(ValueError, match="layout"):
        player.display_filter(layout="unknown")
    with pytest.raises(ValueError, match="layout"):
        player.mpv_display_filter(layout="unknown")
    with pytest.raises(ValueError, match="fit"):
        player.layout_filter(fit="stretch")


@pytest.mark.parametrize("layout", ["three", "source"])
def test_hwdecode_downloads_drm_frames_before_filters(layout):
    command = player.player_command(
        "rtsp://127.0.0.1:8554/Test/hd",
        fit="contain",
        layout=layout,
        hwdecode=True,
        backend="ffplay",
    )
    accelerator = command.index("-hwaccel")
    assert command[accelerator + 1] == "drm"
    graph = command[command.index("-vf") + 1]
    assert graph.startswith("hwdownload,format=yuv420p,")
    assert graph.endswith("showinfo@tuya_display_watch=checksum=0")


def test_ffplay_command_does_not_force_hardware_decode():
    command = player.player_command("rtsp://127.0.0.1:8554/Test/hd", backend="ffplay")
    assert "-hwaccel" not in command
    assert "hwdownload" not in command[command.index("-vf") + 1]


@pytest.mark.parametrize(
    "platform, expected",
    [("linux", "mpv"), ("darwin", "ffplay")],
)
def test_default_player_uses_mpv_on_linux(monkeypatch, platform, expected):
    monkeypatch.setattr(sys, "platform", platform)
    assert player.default_player() == expected


@pytest.mark.parametrize(
    "layout, hwdecode, downloaded",
    [
        ("source", False, False),
        ("source", True, False),
        ("three", False, False),
        ("three", True, True),
    ],
)
def test_mpv_filter_downloads_drm_frames_only_for_rearrangement(
    layout, hwdecode, downloaded
):
    graph = player.mpv_display_filter("contain", layout, hwdecode=hwdecode)
    assert graph.startswith("hwdownload,format=yuv420p,") is downloaded
    assert graph.endswith("showinfo@tuya_display_watch=checksum=0")


def test_mpv_command_uses_low_latency_hardware_decode_and_heartbeat(monkeypatch):
    monkeypatch.setattr(player.shutil, "which", lambda name: f"/usr/bin/{name}")
    command = player.player_command(
        "rtsp://127.0.0.1:8554/Test/hd",
        layout="source",
        hwdecode=True,
        backend="mpv",
    )
    assert command[0] == "/usr/bin/mpv"
    assert "--no-config" in command
    assert "--profile=low-latency" in command
    assert "--cache=no" in command
    assert "--demuxer-readahead-secs=0" in command
    assert "--demuxer-lavf-o=rtsp_transport=tcp" in command
    assert "--hwdec=auto-safe" in command
    assert "--vo=gpu" in command
    assert "--gpu-api=opengl" in command
    assert "--gpu-dumb-mode=yes" in command
    assert "--force-window=immediate" in command
    assert "--geometry=1280x720" in command
    assert "--keepaspect-window=no" in command
    assert "--osd-font-size=48" in command
    assert "--msg-level=all=warn,ffmpeg=v,cplayer=info" in command
    assert "--vf=lavfi=[showinfo@tuya_display_watch=checksum=0]" in command
    assert command[-2:] == ["--", "rtsp://127.0.0.1:8554/Test/hd"]


def test_mpv_fullscreen_software_decode_and_three_layout(monkeypatch):
    monkeypatch.setattr(player.shutil, "which", lambda name: f"/usr/bin/{name}")
    command = player.player_command(
        "rtsp://127.0.0.1:8554/Test/hd",
        fullscreen=True,
        layout="three",
        backend="mpv",
    )
    assert "--hwdec=no" in command
    assert "--fullscreen" in command
    vf = next(argument for argument in command if argument.startswith("--vf="))
    assert "split=3[main][top][bottom]" in vf
    assert vf.endswith("showinfo@tuya_display_watch=checksum=0]")


def test_cli_display_forwards_lightweight_layout(monkeypatch):
    from click.testing import CliRunner

    from tuya_rtsp_bridge.cli.display import display

    calls = []
    monkeypatch.setattr(
        "tuya_rtsp_bridge.display.player.play",
        lambda url, **options: calls.append((url, options)),
    )
    result = CliRunner().invoke(
        display,
        [
            "rtsp://127.0.0.1:8554/Test/hd",
            "--layout",
            "source",
            "--fit",
            "contain",
            "--hwdecode",
        ],
    )
    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    url, options = calls[0]
    assert url == "rtsp://127.0.0.1:8554/Test/hd"
    assert callable(options.pop("status_provider"))
    assert options == {
        "fullscreen": False,
        "fit": "contain",
        "layout": "source",
        "hwdecode": True,
    }


def test_cli_display_stops_cleanly_on_sigterm(monkeypatch):
    import os
    import signal
    import threading
    import time

    from click.testing import CliRunner

    from tuya_rtsp_bridge.cli.display import display

    started = threading.Event()

    def fake_play(*args, **kwargs):
        started.set()
        time.sleep(10)

    monkeypatch.setattr("tuya_rtsp_bridge.display.player.play", fake_play)

    def send_term():
        if started.wait(2):
            os.kill(os.getpid(), signal.SIGTERM)

    thread = threading.Thread(target=send_term, daemon=True)
    thread.start()
    result = CliRunner().invoke(display, ["rtsp://127.0.0.1:8554/Test/hd"])
    thread.join(2)
    assert result.exit_code == 0, result.output
    assert "Display stopped." in result.output


@pytest.mark.parametrize(
    "text,code,category,retryable",
    [
        ("", 0, "startup_exit", True),
        ("", 1, "startup_exit", True),
        (HEARTBEAT, 0, None, None),
        (HEARTBEAT + "Exiting... (End of file)\n", 0, "stream_unavailable", True),
        (HEARTBEAT + "Exiting... (Quit)\n", 0, None, None),
        (HEARTBEAT, 1, "player_exit", True),
        (HEARTBEAT + "[error] Connection timed out\n", 0, "stream_unavailable", True),
        ("[error] Server returned 404 Not Found\n", 0, "endpoint_not_found", False),
        ("[error] 401 Unauthorized\n", 0, "access_rejected", False),
    ],
)
def test_real_child_exit_distinguishes_outage_from_window_close(
    text, code, category, retryable
):
    result = player.play_attempt(child(text, code), 2)
    if category is None:
        assert result["failure"] is None
    else:
        assert result["failure"]["category"] == category
        assert result["failure"]["retryable"] is retryable


def test_real_child_with_no_new_frames_triggers_watchdog(monkeypatch):
    monkeypatch.setattr(recovery, "VIDEO_TIMEOUT", 0.1)
    result = player.play_attempt(child(HEARTBEAT, delay=10), 1)
    assert result["failure"]["category"] == "video_stall"


def test_mpv_showinfo_line_counts_as_frame():
    text = (
        "[ffmpeg] showinfo@tuya_display_watch: n:   0 pts:      0 "
        "pts_time:0 duration:      0 duration_time:0 fmt:drm_prime\n"
    )
    assert player.play_attempt(child(text, 0), 1)["failure"] is None


@pytest.mark.parametrize(
    "text, category, retryable",
    [
        (
            "[ffmpeg] rtsp: method DESCRIBE failed: 404 Not Found\n",
            "endpoint_not_found",
            False,
        ),
        ("[ffmpeg] tcp: Connection refused\n", "stream_unavailable", True),
        (
            "[lavfi] failed to configure the filter graph\n",
            "layout_error",
            False,
        ),
        ("Error opening/initializing the VO window.\n", "player_setup", False),
    ],
)
def test_mpv_failures_without_level_tags_are_classified(text, category, retryable):
    result = player.play_attempt(child(text, 1), 1)
    assert result["failure"]["category"] == category
    assert result["failure"]["retryable"] is retryable


def test_play_dispatches_mpv_to_persistent_window(monkeypatch):
    url = "rtsp://127.0.0.1:8554/Test/hd"
    command = ["/usr/bin/mpv", "--", url]
    calls = []
    provider = object()
    monkeypatch.setattr(player, "player_command", lambda *a, **k: command)
    monkeypatch.setattr(
        player,
        "play_mpv",
        lambda *a, **k: calls.append((a, k)),
    )
    player.play(url, status_provider=provider)
    assert calls == [((url, command), {"status_provider": provider})]


def test_play_keeps_ffplay_retry_loop(monkeypatch):
    url = "rtsp://127.0.0.1:8554/Test/hd"
    calls = []
    monkeypatch.setattr(
        player, "player_command", lambda *a, **k: ["/usr/bin/ffplay", url]
    )

    def fake_attempt(command, attempt):
        calls.append(attempt)
        return {"failure": None, "healthy_seconds": 0}

    monkeypatch.setattr(player, "play_attempt", fake_attempt)
    player.play(url)
    assert calls == [1]


def test_mpv_idle_command_keeps_window_and_drops_media_url():
    command = [
        "/usr/bin/mpv",
        "--force-window=immediate",
        "--",
        "rtsp://127.0.0.1:8554/Test/hd",
    ]
    assert player.mpv_idle_command(command, "/tmp/mpv.sock") == [
        "/usr/bin/mpv",
        "--force-window=immediate",
        "--idle=yes",
        "--input-ipc-server=/tmp/mpv.sock",
    ]


class FakeProcess:
    def __init__(self):
        self.returncode = None
        self.stdout = io.BytesIO(b"")
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


def test_mpv_display_keeps_window_and_shows_error_until_recovery(monkeypatch):
    url = "rtsp://127.0.0.1:8554/Test/hd"
    process = FakeProcess()
    shown, loads, stopped, cleared = [], [], [], []
    monkeypatch.setattr(player.subprocess, "Popen", lambda *a, **k: process)
    monkeypatch.setattr(
        player.mpv_status,
        "show_loading_text",
        lambda path, text: shown.append(text) or True,
    )
    monkeypatch.setattr(
        player.mpv_status,
        "load_media",
        lambda path, url: loads.append(url) or True,
    )
    monkeypatch.setattr(
        player.mpv_status,
        "stop_media",
        lambda path: stopped.append(path) or True,
    )
    monkeypatch.setattr(
        player.mpv_status,
        "clear_loading_text",
        lambda path: cleared.append(path) or True,
    )
    results = iter(
        [
            {
                "category": "stream_unavailable",
                "message": "RTSP playback was interrupted.",
                "retryable": True,
            },
            None,
        ]
    )

    def fake_watch(process, socket_path, state, attempt):
        result = next(results)
        if result is None:
            process.returncode = 0
        return result

    monkeypatch.setattr(player, "_watch_mpv_attempt", fake_watch)
    monkeypatch.setattr(player, "_wait_retry", lambda process, delay: True)
    monkeypatch.setattr(player.recovery, "retry_delay", lambda failures: 3)

    def provider():
        return {
            "state": "reconnecting",
            "last_error_category": "http_network",
            "last_error_stage": "config_fetch",
            "retry_delay_seconds": 4,
        }

    player.play_mpv(url, ["/usr/bin/mpv", "--", url], status_provider=provider)
    assert loads == [url, url]
    assert len(stopped) == 1
    assert shown[0] == mpv_status.DEFAULT_LOADING_TEXT
    assert any(
        "RTSP playback was interrupted." in text
        and "category: stream_unavailable" in text
        and "retry in 3s" in text
        and "Cannot reach Tuya over the network." in text
        for text in shown
    )
    assert any(
        "Cannot reach Tuya over the network." in text
        and "category: http_network" in text
        and "attempt: 2" in text
        for text in shown
    )
    assert cleared == []


def test_mpv_display_keeps_fatal_error_visible_until_window_closes(monkeypatch):
    url = "rtsp://127.0.0.1:8554/Test/hd"
    process = FakeProcess()
    shown = []
    monkeypatch.setattr(player.subprocess, "Popen", lambda *a, **k: process)
    monkeypatch.setattr(
        player.mpv_status,
        "show_loading_text",
        lambda path, text: shown.append(text) or True,
    )
    monkeypatch.setattr(player.mpv_status, "load_media", lambda path, url: True)
    monkeypatch.setattr(player.mpv_status, "stop_media", lambda path: True)
    monkeypatch.setattr(
        player,
        "_watch_mpv_attempt",
        lambda *args: {
            "category": "endpoint_not_found",
            "message": (
                "RTSP endpoint not found. Copy the exact HD URL printed by the bridge."
            ),
            "retryable": False,
        },
    )

    def close_window(process):
        process.returncode = 0

    monkeypatch.setattr(player, "_wait_until_closed", close_window)
    player.play_mpv(url, ["/usr/bin/mpv", "--", url])
    assert any(
        "Camera display error" in text
        and "RTSP endpoint not found." in text
        and "category: endpoint_not_found" in text
        and "Close this window to stop." in text
        for text in shown
    )


def test_collect_status_ignores_lines_between_attempts():
    state = {"lock": threading.Lock(), "active": False}
    recovery.collect_status(
        io.BytesIO((HEARTBEAT + "[ffmpeg] tcp: Connection refused\n").encode()),
        state,
    )
    assert "first_frame" not in state
    assert "failure" not in state


def test_startup_exit_retries_until_playback_then_deliberate_close(monkeypatch):
    commands = []
    actual_attempt = player.play_attempt

    def attempt(command, number):
        commands.append(number)
        return actual_attempt(child("" if number == 1 else HEARTBEAT), number)

    monkeypatch.setattr(player, "player_command", lambda *args, **kwargs: [])
    monkeypatch.setattr(player, "play_attempt", attempt)
    monkeypatch.setattr(player.time, "sleep", lambda _: None)
    player.play("rtsp://127.0.0.1:8554/Test/hd")
    assert commands == [1, 2]


def test_bridge_stream_end_retries_until_window_close(monkeypatch):
    commands = []
    actual_attempt = player.play_attempt
    outputs = {
        1: HEARTBEAT + "Exiting... (End of file)\n",
        2: HEARTBEAT + "Exiting... (Quit)\n",
    }

    def attempt(command, number):
        commands.append(number)
        return actual_attempt(child(outputs[number]), number)

    monkeypatch.setattr(player, "player_command", lambda *args, **kwargs: [])
    monkeypatch.setattr(player, "play_attempt", attempt)
    monkeypatch.setattr(player.time, "sleep", lambda _: None)
    player.play("rtsp://127.0.0.1:8554/Test/hd")
    assert commands == [1, 2]


def test_ctrl_c_interrupts_retry_wait(monkeypatch):
    monkeypatch.setattr(player, "player_command", lambda *args, **kwargs: [])
    actual_attempt = player.play_attempt
    monkeypatch.setattr(
        player, "play_attempt", lambda command, number: actual_attempt(child(), number)
    )

    def interrupt(_):
        raise KeyboardInterrupt

    monkeypatch.setattr(player.time, "sleep", interrupt)
    with pytest.raises(KeyboardInterrupt):
        player.play("rtsp://127.0.0.1:8554/Test/hd")


@pytest.mark.skipif(
    os.environ.get("TUYA_NATIVE_TESTS") != "1"
    or not shutil.which("ffmpeg")
    or not shutil.which("ffplay"),
    reason="Opt-in native display filter check",
)
@pytest.mark.parametrize(
    "fit,layout",
    [("fill", "three"), ("contain", "three"), ("fill", "source")],
)
def test_native_timestamp_gap_does_not_generate_false_progress(fit, layout):
    graph = player.display_filter(fit=fit, layout=layout)
    result = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "info",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=96x162:rate=1:duration=2,setpts=PTS+60*gte(N\\,1)/TB",
            "-vf",
            graph,
            "-fps_mode",
            "passthrough",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr[-1800:]
    progress = [
        line
        for line in result.stderr.splitlines()
        if recovery.HEARTBEAT_TAG in line and recovery.FRAME_NUMBER.search(line)
    ]
    # The old fps=1 monitor reported 122 events for these two real input frames.
    assert len(progress) == 2
