# Development plan

Concise development checklist and current status for `tuya-rtsp-bridge`.
`README.md` is the operational guide; use git history for past session evidence.
Update this plan and `README.md` when the working state changes.

## Current state

| Item | Value |
|---|---|
| Project | Python bridge for Tuya cameras with local RTSP output |
| Working camera | HD HEVC/H.265 video, L16 PCM 8 kHz mono audio (PT97), `/hd`; VLC over UDP confirmed |
| Supported platforms | macOS (Apple Silicon tested); Raspberry Pi/Linux 64-bit (Pi 5 `doctor` validated, camera/service pending) |
| Background service | macOS LaunchAgent tested; Linux systemd user service implemented and mocked-tested |
| Main limitation | One selected HEVC camera/resolution per process; H.264/SD paused |

## Pending checklist

### Background service and startup

- [x] Mac service: confirm visible/audible display with the background service,
      terminal-closure independence, login startup, background outage recovery
      and 24-hour stability.
- [ ] Raspberry Pi: validate systemd `service install/start/status/stop/uninstall`,
      `loginctl enable-linger`, boot startup without login, generated logs and
      reboot acceptance.
- [ ] Display autostart at boot/login on Raspberry Pi (fullscreen `display`).

### Raspberry Pi / Linux validation

- [x] Native media dependency check on Raspberry Pi 5 (64-bit Raspberry Pi OS /
      Debian Trixie ARM64; Python 3.12.16, PyGObject 3.58.1, GStreamer 1.26.2;
      all 20 plugins and WebRTC/RTSP objects passed).
- [ ] Real Tuya camera connection and RTSP playback.
- [x] Hardware HEVC decoding on Raspberry Pi 5 verified with Raspberry Pi OS
      FFmpeg `-hwaccel drm` and `hwdownload`/`showinfo`.
- [x] Linux display backend switched to `mpv` low-latency + GPU OpenGL with
      `--hwdecode` hardware HEVC; `showinfo@tuya_display_watch` and recovery
      preserved. Pi 5 tests showed smooth playback, ~5% CPU and 2.5–4.5 s
      latency (unit/mocked tests passing, full Pi integration validation
      pending).
- [ ] Local audio output.
- [ ] Network interruption recovery.
- [ ] Camera power-loss recovery.
- [ ] Host reboot recovery.
- [x] Lightweight `display --layout source` mode added (original frame without
      rearrangement filters; unit/mocked tests passing). Pi CPU/temperature
      validation pending.
- [x] RTSP viewer backpressure allowance raised (1024 packets / 16 MiB) so
      slow starts on Raspberry Pi do not trigger `rtsp_queue_overflow`; unit and
      native overflow tests passing, Pi validation pending.
- [x] Bridge RTP timestamps mapped to PTS so batched/bursty camera delivery
      keeps frame spacing instead of arrival-time bunches; unit tests passing,
      Pi playback validation pending.
- [ ] Visible/audible local display test (`mpv` on Linux, `ffplay` on macOS).
- [ ] 24-hour stability.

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
- The display is a separate manual command and is not started by the background
  service.
- Windows is not supported.
- The Mac must remain awake and logged in for background viewing.
- Persistent Tuya access/configuration errors are not fixed by automatic
  recovery; systemd/launchd may keep retrying until corrected.

## Verification commands

```sh
uv run --locked --extra media pytest -q
TUYA_NATIVE_TESTS=1 uv run --locked --extra media pytest -q -W error::RuntimeWarning
uv run --locked ruff check .
uv run --locked ruff format --check .
```
