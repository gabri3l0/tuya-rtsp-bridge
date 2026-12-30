# Development plan

Concise development checklist and current status for `tuya-rtsp-bridge`.
`README.md` is the entry point and `docs/` contains the operational guides; use
git history for past session evidence. Update this plan and the relevant docs
when the working state changes.

## Current state

| Item | Value |
|---|---|
| Project | Python bridge for Tuya cameras with local RTSP output |
| Working camera | HD HEVC/H.265 video, L16 PCM 8 kHz mono audio (PT97), `/hd`; VLC over UDP confirmed |
| Supported platforms | macOS (Apple Silicon tested); Raspberry Pi/Linux 64-bit (Pi 5 camera HD playback and local `mpv` display validated, systemd service pending) |
| Background service | macOS LaunchAgent tested; Linux systemd user service implemented and mocked-tested |
| TV on-demand (Linux) | HDMI-CEC watcher starts bridge + display only on the Pi input and stops on another input/standby; mocked-tested, Pi validation pending |
| Main limitation | One selected HEVC camera/resolution per process; H.264/SD paused |
| Status telemetry | `rtsp status`/`service status` show RTC download bytes (video/audio) and average rate since bridge start |

## Pending checklist

### Background service and startup

- [x] Mac service: confirm visible/audible display with the background service,
      terminal-closure independence, login startup, background outage recovery
      and 24-hour stability.
- [ ] Raspberry Pi: validate systemd `service install/start/status/stop/uninstall`,
      `loginctl enable-linger`, boot startup without login, generated logs and
      reboot acceptance.
- [x] Linux HDMI-CEC TV watcher (`tv watch`, `tv install/start/status/stop/
      uninstall`): on `/dev/cec0`, configure CEC playback, start bridge without
      boot enable on `ROUTING_CHANGE` to `1.0.0.0`, wait for streaming, launch
      `display --layout source --hwdecode`, and stop display + bridge on another
      input, TV standby or `PA: f.f.f.f`; `tv install` disables bridge boot
      auto-start. Unit tests pass; real Pi validation pending.
- [x] Visible display status/error feedback: the TV watcher opens an `mpv`
      status window on input selection (`Starting camera...`, `Connecting to
      camera...`, `Reconnecting to camera...`, `Starting video...`) with safe
      bridge error details and keeps an error screen visible on startup
      timeout/display failure; the Linux `mpv` display keeps one idle window
      open across attempts, shows `Loading camera video...` until the first
      frame, preserves clear/error OSD with failure category/message, bridge
      error details, attempt and retry delay during cuts, and keeps
      non-retryable errors visible until the window closes. Unit tests pass;
      real Pi mpv/Wayland validation pending.
- [ ] Raspberry Pi: validate TV watcher with real LG CEC transitions, `setcap
      cap_net_admin+ep cec-ctl`, Wayland display launch, linger/boot startup and
      `tv status`/`tv stop`/`tv uninstall`.

### Raspberry Pi / Linux validation

- [x] Native media dependency check on Raspberry Pi 5 (64-bit Raspberry Pi OS /
      Debian Trixie ARM64; Python 3.12.16, PyGObject 3.58.1, GStreamer 1.26.2;
      all 20 plugins and WebRTC/RTSP objects passed).
- [x] Real Tuya camera connection and RTSP playback on Raspberry Pi 5.
- [x] Hardware HEVC decoding on Raspberry Pi 5 verified with Raspberry Pi OS
      FFmpeg `-hwaccel drm` and `hwdownload`/`showinfo`.
- [x] Linux display backend switched to `mpv` low-latency + GPU OpenGL with
      `--hwdecode` hardware HEVC; `showinfo@tuya_display_watch` and recovery
      preserved. Pi 5 `--layout source --hwdecode` validated smooth at ~4–5%
      CPU and 68–75°C with `throttled=0x0` under adequate power; automatic
      display recovery observed after a stream outage.
- [x] Lightweight Pi command documented: `display --layout source --hwdecode`
      (original frame, minimal filters). The heavier `--layout three` was also
      tested on the Pi (~17% CPU, up to ~82°C) and exposed undervoltage on a
      marginal supply with motion/fullscreen; recommend official 27 W
      (5 V/5 A) supply and active cooling for `three`.
- [ ] Local audio output.
- [ ] Network interruption recovery.
- [ ] Camera power-loss recovery.
- [ ] Host reboot recovery.
- [x] RTSP viewer backpressure allowance raised (1024 packets / 16 MiB) so
      slow starts on Raspberry Pi do not trigger `rtsp_queue_overflow`; unit and
      native overflow tests passing, Pi validation pending.
- [x] Bridge RTP timestamps mapped to PTS so batched/bursty camera delivery
      keeps frame spacing instead of arrival-time bunches; unit tests passing,
      Pi playback validation pending.
- [x] Visible local display test (`mpv --layout source --hwdecode` on Pi,
      `ffplay` on macOS); audible audio remains pending.
- [x] Display distinguishes an `mpv` clean end-of-file (for example after a
      bridge `rtsp_viewers_reset`) from a deliberately closed window and
      reconnects; unit tests passing, Pi validation pending.
- [x] Local WebRTC callback/media queues enlarged (512 events) and
      `callback_queue_overflow`/`peer_queue_overflow` treated as recoverable so
      the bridge reconnects inside its running process instead of exiting;
      unit tests passing, Pi validation pending.
- [x] Native WebRTC teardown closes the data channel, disconnects handlers,
      stops the pipeline and drops all GStreamer/WebRTC wrappers on the GLib
      worker before it stops; unit tests and the opt-in local native repeated
      reconnect/GC probe pass, live Pi validation pending.
- [x] Expected MQTT camera-event timeouts no longer contaminate the transport
      failure category, and `camera_reconnecting` logs safe `stage` and
      `error_type` fields for diagnosis; unit tests passing, Pi redeploy
      pending.
- [x] WebRTC ownership/libnice teardown hardening sinks floating native
      transport objects through raw GObject properties and prunes live libnice
      TURN refreshes before releasing webrtcbin; unit tests and the local
      native repeated cleanups (including TURN-configured peers and no
      libnice/GObject warnings) pass. The first Pi deployment of deterministic
      teardown still crashed on GStreamer 1.26.2, so this needs Pi deployment
      and steady-process validation.
- [ ] 24-hour stability.
- [ ] Raspberry Pi: confirm recovery from local WebRTC callback queue bursts
      during real playback and the 24-hour stability run.

### Camera and feature backlog

- [ ] Manage multiple physical cameras in one bridge process.
- [ ] H.264 and SD stream support — **paused**; SD uses H.264 and the
      experimental work is preserved in stash `39743d8`.
- [ ] Optional: release the camera session when viewers leave while retaining an
      always-connected option.
- [ ] Optional/deferred: two-way audio/speaker control, extended validation
      (multiple viewers, reconnects, Linux, long playback), broader session
      management and slow-viewer isolation.
- [ ] Unverified details: cause of the roughly ten-minute upstream media cutoff
      (automatic recovery handles supported failures); live QR/password login
      across all regions and shared-camera combinations; password country-code
      semantics.

## Known limitations

- One selected HEVC camera/resolution per process; simultaneous HD and SD are not
  provided.
- No PTZ, recording, playback, ONVIF, web UI or offline-only operation.
- RTSP authentication is not implemented; default binding is loopback.
- The bridge depends on Tuya cloud access for account, configuration and
  signaling.
- The display is a separate manual command unless the optional Linux HDMI-CEC
  `tv` watcher is used; the always-on background service does not start it.
- A restarted TV watcher waits for the next Pi-input selection if the TV was
  already showing the Pi input; CEC does not expose a reliable active-route
  query here.
- Windows is not supported.
- The Mac must remain awake and logged in for background viewing.
- On Raspberry Pi 5, use `--layout source --hwdecode` for local display and an
  official 27 W (5 V/5 A) supply/active cooling; `--layout three` is heavier.
- Persistent Tuya access/configuration errors are not fixed by automatic
  recovery; systemd/launchd may keep retrying until corrected.

## Verification commands

```sh
uv run --locked --extra media pytest -q
TUYA_NATIVE_TESTS=1 uv run --locked --extra media pytest -q -W error::RuntimeWarning
uv run --locked ruff check .
uv run --locked ruff format --check .
```
