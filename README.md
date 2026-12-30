# Tuya RTSP Bridge

A Python bridge that turns a Tuya camera's live video and audio into a local
RTSP stream for VLC, mpv, ffplay, Home Assistant or any RTSP client.

It is an independent rebuild of
[Tuya IPC Terminal](https://github.com/seydx/tuya-ipc-terminal), based on the
working `fix/rtsp-audio` branch of
[the reference fork](https://github.com/gabri3l0/tuya-ipc-terminal).

## Quick start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and the
native dependencies for your platform first:
[macOS](docs/macos.md) · [Raspberry Pi/Linux](docs/raspberry-pi.md).

```sh
uv sync --locked --extra media
uv run --locked --extra media tuya-rtsp-bridge doctor
uv run tuya-rtsp-bridge auth add us-west you@example.com
uv run tuya-rtsp-bridge cameras refresh us-west you@example.com
uv run --extra media tuya-rtsp-bridge rtsp start
```

Replace the placeholder account with your own region and email. Open the
printed `/hd` URL in VLC or another RTSP client. The default listener is
`127.0.0.1:8554`; use `--host` and `--port` for another address or port. Put
`--data-dir DIR` before the command to use a separate private storage folder.

## Usage at a glance

All commands run through `uv run --extra media tuya-rtsp-bridge ...` when media
playback is needed.

| Usage | What it does | Details |
|---|---|---|
| `rtsp start/status/stop` | Run the bridge in the foreground and inspect or stop it. Best for testing. | [Usage guide](docs/usage.md#rtsp-foreground-bridge) |
| `display '<HD URL>' ...` | Open the stream in a local window (`mpv` on Linux with a persistent on-screen loading/error screen, `ffplay` on macOS) with automatic recovery. | [Usage guide](docs/usage.md#display-local-window) |
| `service install/start/status/stop/uninstall` | Keep the bridge running in the background with a macOS LaunchAgent or Linux systemd user service. | [Usage guide](docs/usage.md#service-always-on-background-bridge) |
| `tv watch/install/start/status/stop/uninstall` | Linux-only HDMI-CEC watcher: show on-screen startup status, start bridge + display only while the TV shows the Pi input, stop both otherwise. | [TV guide](docs/tv.md) |
| `auth ...`, `cameras ...`, `import-go` | Sign in, discover cameras, inspect cached cameras or copy existing Go data. | [Usage guide](docs/usage.md#account-and-cameras) |
| `doctor` | Check native media plugins and WebRTC/RTSP object creation. | [Usage guide](docs/usage.md#platform-setup-guides) |

Common display commands:

```sh
# Raspberry Pi / Linux (recommended; install mpv first)
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' \
  --layout source --hwdecode

# macOS
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>'
```

`rtsp status`, `service status` and `tv status` also report the current
bridge session's last safe error category/stage when reconnecting and the RTC
media download from the camera: video and audio bytes received plus average
rate. Counters reset when the bridge process stops or restarts.

## How it works

The bridge receives Tuya cloud configuration and MQTT/WebRTC signaling, opens a
WebRTC peer connection to the camera, and republishes the camera's compressed
HEVC video and audio as local RTSP without re-encoding. Supported upstream
failures reconnect automatically while keeping the RTSP listener and viewers.

- [Bridge internals](docs/how-it-works.md) — media pipeline, recovery, traffic
  counters and project structure.
- [TV on-demand internals](docs/tv.md#how-it-works) — HDMI-CEC detection and
  session lifecycle.

## Supported platforms

| Platform | Status | Setup guide |
|---|---|---|
| macOS | Camera HD playback, local display and LaunchAgent background service tested on Apple Silicon. | [macOS guide](docs/macos.md) |
| Raspberry Pi / Linux | Camera HD playback and local `mpv` display validated on Raspberry Pi 5 (64-bit Raspberry Pi OS); systemd service and TV watcher need real Pi validation. | [Raspberry Pi/Linux guide](docs/raspberry-pi.md) |

Windows is not supported. Native media dependencies are installed through
Homebrew on macOS and the system package manager on Linux; `uv` manages the
Python environment.

## Documentation

| Guide | Contents |
|---|---|
| [Usage guide](docs/usage.md) | Detailed commands and behavior for `auth`, `cameras`, `rtsp`, `display`, `service` and `tv`. |
| [How it works](docs/how-it-works.md) | Architecture, media pipeline, recovery, traffic counters and module map. |
| [TV on-demand with HDMI-CEC](docs/tv.md) | How the TV watcher works, Pi setup, commands, logs and troubleshooting. |
| [macOS guide](docs/macos.md) | Installation, account setup, LaunchAgent service, logs and validation. |
| [Raspberry Pi/Linux guide](docs/raspberry-pi.md) | Installation, Pi display/power guidance, systemd service, logs and validation. |
| [Development plan](DEVELOPMENT_PLAN.md) | Checklist, pending validation and known limitations. |
| [Contributor workflow](AGENTS.md) | Contributor and agent rules. |

## Limitations

- One selected HEVC camera/resolution per bridge process; H.264 and SD streams
  are paused and not supported.
- The local display is a manual command unless the Linux `tv` watcher is
  installed; the background service does not open a display.
- RTSP authentication is not implemented and the default binding is loopback
  only. The bridge still depends on Tuya cloud access for account,
  configuration and signaling.
- Viewer-idle shutdown, two-way audio, PTZ, recording, playback, ONVIF, web UI
  and offline-only operation are not implemented.
- A roughly ten-minute upstream media cutoff has been observed; automatic
  recovery handles supported failures, but the original cause is unresolved.
- The Mac must remain awake and logged in for background viewing.

## License

The project uses the [MIT license](LICENSE) and retains the original Tuya IPC
Terminal notices. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) records the
pinned reference, go2rtc provenance, acknowledgements and license notices.
Dependencies retain their own licenses. This is an independent project and does
not claim endorsement by Tuya, seydx or go2rtc.
