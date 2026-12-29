# macOS guide

This guide covers macOS installation, account setup, foreground playback, the
local display and the LaunchAgent background service. The bridge runs as your
existing Mac user; no new user is created. The Mac must remain awake and logged
in for background viewing.

[Back to the main README](../README.md) · [Usage guide](usage.md)

## 1. Requirements

- Apple Silicon macOS (verified with Python 3.12.12, PyGObject 3.58.1 and
  GStreamer 1.28.8).
- [uv](https://docs.astral.sh/uv/getting-started/installation/).
- Homebrew packages for GStreamer, GObject introspection, libnice and build
  dependencies.
- FFmpeg/`ffplay` for the optional local display (`brew install ffmpeg`).
- A working Tuya account and camera.

## 2. Install dependencies

Install the native media libraries and synchronize the locked Python
environment, including the optional media extra:

```sh
brew install gstreamer gobject-introspection libnice-gstreamer libffi pkgconf cairo
PKG_CONFIG_PATH="$(brew --prefix libffi)/lib/pkgconfig" uv sync --locked --extra media
uv run --locked --extra media tuya-rtsp-bridge doctor
```

`doctor` checks the required plugins and creates WebRTC/RTSP objects; it does
not contact the camera or open a listener. The expected final lines are:

```text
All 20 required media plugins are available.
WebRTC and RTSP objects created successfully.
No camera connections or network listeners were started.
```

Direct audio relay requires `rtppassthroughpay` (GStreamer 1.24+), and HEVC
keyframe recovery requires GStreamer 1.26+. The app locates Homebrew libraries
and typelibs automatically; custom Homebrew installations can set
`HOMEBREW_PREFIX`.

## 3. Account and camera setup

All account details below are placeholders. Use your own region and email
locally. Inspect saved accounts and add one only if missing:

```sh
uv run tuya-rtsp-bridge auth show-regions
uv run tuya-rtsp-bridge auth list
uv run tuya-rtsp-bridge auth add us-west you@example.com
```

The default login displays a QR code for approval in the mobile app. Password
login is also available with a hidden prompt:

```sh
uv run tuya-rtsp-bridge auth add us-west you@example.com --password
```

Existing accounts require `--replace` to repeat `auth add`. Session testing and
explicit reauthentication are available without removing the account:

```sh
uv run tuya-rtsp-bridge auth test us-west you@example.com
uv run tuya-rtsp-bridge auth refresh us-west you@example.com
```

Discover the camera after login and inspect the local cache:

```sh
uv run tuya-rtsp-bridge cameras refresh us-west you@example.com
uv run tuya-rtsp-bridge cameras list
uv run tuya-rtsp-bridge cameras info /Security_Camera
```

Login saves an account; it does not populate the camera cache. To copy existing
Go data instead of signing in:

```sh
uv run tuya-rtsp-bridge import-go ../tuya-ipc-terminal/.tuya-data --dry-run
uv run tuya-rtsp-bridge import-go ../tuya-ipc-terminal/.tuya-data
```

The target must contain no existing account files or camera registry. Import
copies data without changing the Go originals; it does not refresh expired
sessions or start streaming. Use the global `--data-dir` option before the
command group to select a dedicated storage folder instead of `.tuya-data/`.
`auth remove REGION EMAIL` confirms before deleting the local account and its
cached cameras; it does not delete the Tuya account or camera.

## 4. Foreground playback and display

Run from the repository so the default `.tuya-data/` folder is found:

```sh
uv run --extra media tuya-rtsp-bridge rtsp start
```

Keep the terminal open and open the printed `/hd` URL in VLC. For a camera
assigned the example path `/Security_Camera`:

```text
rtsp://127.0.0.1:8554/Security_Camera
rtsp://127.0.0.1:8554/Security_Camera/hd
```

**Ctrl+C stops it cleanly. Ctrl+Z suspends it**, freezes streaming and leaves
its port occupied; run `fg` in that terminal, then press Ctrl+C. With multiple
cached cameras, select by stored path, exact name or ID, and use `--host` or
`--port` when needed (RTSP authentication is not implemented):

```sh
uv run --extra media tuya-rtsp-bridge rtsp start /Security_Camera --resolution hd
uv run --extra media tuya-rtsp-bridge rtsp start /Security_Camera --user ACCOUNT_KEY
```

Inspect or stop the running foreground bridge from another terminal:

```sh
uv run tuya-rtsp-bridge rtsp status
uv run tuya-rtsp-bridge rtsp stop
```

`rtsp status` reports connection state, uptime, attempt, RTC download totals
with average rate, and RTSP URLs. The RTC download is the camera-stream
downlink consumed by the bridge since it started (video/audio bytes received
from the camera); local RTSP delivery is not counted, and counters reset when
the bridge restarts. `rtsp stop` requests cleanup and waits up to 30 seconds; it
leaves the display open. Use the same `--data-dir` and macOS account as the
running bridge. See the [usage guide](usage.md#rtsp-foreground-bridge) for all
bridge and status behavior.

### Local display

Keep the HD bridge running in its own terminal and open the exact printed HD
URL in a second terminal:

```sh
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --fullscreen
```

Replace `<printed-HD-URL>`, including the angle brackets, with the URL printed
by `rtsp start`; the camera path is specific to the saved camera. The macOS
player uses `ffplay` over RTSP TCP and adds no Python dependencies. The default
`--layout three` rearranges the three stacked views: original middle view
top-left, original bottom view top-right, original top view as the full-width
bottom view on a 1280×720 canvas; audio plays once.

`--fit fill` (default) preserves proportions and crops edges while keeping the
camera timestamp visible; `--fit contain` shows complete images with black
padding. `--layout source` shows the camera's original frame with minimal
filters for lower CPU use. `--hwdecode` is for Raspberry Pi OS/Linux DRM and is
not used on macOS. Omit `--fullscreen` for a window; press F to toggle
fullscreen. Close the window or press Ctrl+C to stop the player without stopping
the bridge. To change row heights, edit `regions` in
`src/tuya_rtsp_bridge/display/player.py`.

The display retries interrupted RTSP playback and unexpected player exits. A
private progress monitor watches actual frames; startup allows 30 seconds for
video, then 15 seconds without video progress restarts the child. Pausing longer
than 15 seconds also triggers recovery, so this command is for continuous live
viewing. Retry delays grow roughly 1/2/4/8/16/30 seconds with jitter and reset
after 60 seconds of healthy video. Invalid paths, access rejection, missing
dependencies and known filter/output setup errors stop instead of retrying.
See the [usage guide](usage.md#display-local-window) for the full display
behavior and option table.

<a id="background-service-launchagent"></a>

## 5. Background service (LaunchAgent)

The `service` commands run the HD bridge as a macOS user LaunchAgent after
login. Installation and activation are separate actions. Stop any foreground
bridge with Ctrl+C before starting the service.

```sh
uv run --extra media tuya-rtsp-bridge service install
uv run tuya-rtsp-bridge service start
uv run tuya-rtsp-bridge service status
```

`service install` accepts the same camera/options as `rtsp start` (for example
`service install --port 8555` or `service install /Security_Camera --user
ACCOUNT_KEY`) and saves the LaunchAgent configuration without starting it.

| Command after `uv run tuya-rtsp-bridge` | Purpose |
|---|---|
| `service install` | Save login-startup configuration; do not start now. |
| `service start` | Start/resume the background bridge. |
| `service status` | Show installed/loaded state plus bridge status and RTC download usage. |
| `rtsp status` | Show only bridge connection state, uptime, attempt, RTC download usage and URLs. |
| `service stop` | Stop/unload now; retain startup at the next login. |
| `rtsp stop` | Stop only the bridge process; keep service configuration installed. |
| `service uninstall` | Stop and remove automatic startup and generated logs. |

`Loaded: yes` means launchd has the job registered, not necessarily that video
is arriving. Wait for `Bridge: streaming`. Both status commands inspect the
same bridge; `rtsp status` also works when you started it in an open terminal.
Use the same `--data-dir` for every command.

The display is still opened manually in another terminal using the printed HD
URL from `service status`. Keep the display terminal open; close only the
terminal used to start the background bridge.

Logs are private `stdout.log` and `stderr.log` files under
`~/Library/Logs/tuya-rtsp-bridge/<data-directory-key>/`. Log rotation is not
configured. If startup fails, check these locally and run `doctor`. After moving
the checkout or data directory, uninstall/reinstall.

`service uninstall` stops and removes the plist, `stdout.log`, `stderr.log` and
empty app-owned log folders. It preserves `.tuya-data`, the project/environment,
other service instances and user-created files. Shared temporary bridge-control
lock files remain for foreground/background coordination; this is not a wipe of
the application. Review macOS folder permission errors locally and do not share
credentials or full private logs.

Optional targeted crash test: replace `<service-label>` with the label from
`service status`:

```sh
launchctl kill SIGKILL "gui/$(id -u)/<service-label>"
```

Target only this job. Check that a new uptime appears and playback recovers.

## 6. Logs and diagnostics

Application logs are JSON events on stderr; INFO is the default and keeps normal
output quiet. `service status` prints the exact log folder. Inspect or copy the
service log with:

```sh
tail -n 200 ~/Library/Logs/tuya-rtsp-bridge/*/stderr.log
scp <user>@<mac-host>:'~/Library/Logs/tuya-rtsp-bridge/*/stderr.log' .
```

A foreground `display` prints events only to the terminal; save them with:

```sh
umask 077
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' \
  --fullscreen 2>&1 | tee ~/display.log
```

For an unexplained freeze, keep the terminal visible and enable safe DEBUG
events:

```sh
uv run --locked --extra media tuya-rtsp-bridge --log-level DEBUG rtsp start \
  2> ~/bridge-debug.log
```

Do not enable raw MQTT, SDP/ICE or native protocol tracing. Application DEBUG
excludes raw signaling, account details and credentials. Do not post session
JSON, cookies, tokens, raw SDP/ICE, media recordings, real account details or
full computer paths. Use placeholders in shared logs. Native/third-party output
is separate and should be reviewed before sharing.

Useful events include `camera_reconnecting`, `camera_stream_recovered`,
`camera_stream_ended`, `connection_failure`, `webrtc_route`,
`camera_packet_summary`, `rtsp_viewers_reset`, `callback_queue_overflow` and
`peer_queue_overflow`. Each `camera_reconnecting` event includes `category`,
`stage`, `error_type` and `retry_delay_seconds` so the failing phase can be
identified without raw signaling logs; an established camera staying silent on
MQTT is normal and is not recorded as a transport failure. Native pipeline
errors include only an allowlisted domain and numeric code, not arbitrary native
error text. See the [usage guide](usage.md#logs-and-recovery) and
[How it works](how-it-works.md) for shared recovery and diagnostic details.

## 7. Recovery from failures

- **Network loss or camera power loss:** the bridge reconnects automatically
  using fresh Tuya configuration, MQTT credentials and a new WebRTC session. It
  retains the RTSP listener and clients; retry delays grow roughly 1, 2, 4, 8,
  16 then at most 30 seconds, resetting after 60 seconds of healthy video.
- **Local WebRTC queue overflow:** a camera burst can fill a bounded local
  callback or media queue; the bridge logs `callback_queue_overflow` or
  `peer_queue_overflow`, replaces that WebRTC attempt and keeps the RTSP
  listener, so the process does not exit.
- **Display interruption:** the display restarts interrupted playback and
  watches actual frames; a brief bridge reconnection is tolerated.
- **Bridge process crash:** launchd restarts unsuccessful exits (`KeepAlive`
  with `ThrottleInterval` 30). A clean stop or Ctrl+C does not trigger another
  attempt.
- **Login/boot:** the LaunchAgent starts after login. Logout/login and 24-hour
  stability are still pending tester confirmation.

Tuya access rejection stops recovery with instructions to check access and run
`auth refresh REGION EMAIL` if needed; a rejection does not prove that the login
expired. No proactive ten-minute restart, undocumented heartbeat or credential
persistence was added.

## 8. Test checklist

Confirm moving video, an advancing camera timestamp and sound after each test:

- Close the service-start terminal: playback continues.
- Run `service stop`, then `service start`: display reconnects.
- Turn Wi-Fi off for 30 seconds, then restore it: playback recovers.
- Unplug the camera for 30 seconds, then reconnect it: playback recovers.
- Log out/in after saving other work: bridge starts; open the display manually.
- Leave playback running for 24 hours: reconnects recover without intervention.

Recorded on 2026-11-10 on the current Mac: `doctor` (20 plugins), valid/private
configuration, install without activation, background streaming, clean
stop/start and targeted crash recovery (about 4.1 seconds; one listener). A
null-output check decoded 92 video frames with audio selected; native messages
mean this is not proof of error-free or synchronized visible/audible playback.
The user also confirmed the three live Mac outage scenarios (Wi-Fi loss, camera
power loss, bridge restart) with moving video, camera timestamp and audio
returning automatically.

Pending user checks: visible/audible display with the background service,
terminal closure while watching, login startup, background outages and 24-hour
stability. The service was left installed and running at user request.

## 9. Limitations and pending

- H.264/SD is paused; the baseline SD stream uses H.264 and is not supported.
- One selected HEVC camera/resolution per bridge process.
- No viewer-idle release, two-way audio, PTZ, recording, playback, web UI or
  ONVIF.
- The display is manual and not started by the LaunchAgent (the Linux
  [TV watcher](tv.md) can start it automatically on TV input selection).
- The roughly ten-minute upstream media cutoff remains unresolved; automatic
  recovery handles supported failures.
- The Mac must remain awake and logged in for background viewing.

## 10. Related guides

- [Main README](../README.md)
- [Usage guide](usage.md)
- [How it works](how-it-works.md)
- [Raspberry Pi/Linux guide](raspberry-pi.md)
- [Third-party notices](../THIRD_PARTY_NOTICES.md)
