# Usage guide

This guide explains what each command does and how the main usage modes work:
foreground bridge, local display, background service and the Linux on-demand TV
watcher.

[Back to the main README](../README.md)

Commands below use `uv run --extra media tuya-rtsp-bridge ...`. The
`--extra media` flag is needed for commands that use GStreamer or a local
player (`rtsp`, `display`, `tv` and `doctor`). Account and camera commands do
not need it. Put the global `--data-dir DIR` option before the command group to
use a separate private storage folder instead of `.tuya-data/`.

Replace placeholders such as `us-west`, `you@example.com`,
`/Security_Camera` and `<printed-HD-URL>` with your own values.

## Account and cameras

Inspect regions and saved accounts, then add an account. The default login
shows a QR code for approval in the mobile app; `--password` uses a hidden
password prompt:

```sh
uv run tuya-rtsp-bridge auth show-regions
uv run tuya-rtsp-bridge auth list
uv run tuya-rtsp-bridge auth add us-west you@example.com
uv run tuya-rtsp-bridge auth add us-west you@example.com --password
```

Existing accounts require `--replace` to repeat `auth add`. Check or refresh an
existing session without removing the account:

```sh
uv run tuya-rtsp-bridge auth test us-west you@example.com
uv run tuya-rtsp-bridge auth refresh us-west you@example.com
uv run tuya-rtsp-bridge auth remove us-west you@example.com
```

Login saves the account only; refresh the camera cache afterward:

```sh
uv run tuya-rtsp-bridge cameras refresh us-west you@example.com
uv run tuya-rtsp-bridge cameras list
uv run tuya-rtsp-bridge cameras info /Security_Camera
```

To copy existing Go `.tuya-data` account/camera files instead of signing in:

```sh
uv run tuya-rtsp-bridge import-go ../tuya-ipc-terminal/.tuya-data --dry-run
uv run tuya-rtsp-bridge import-go ../tuya-ipc-terminal/.tuya-data
```

The target folder must not already contain account files or a camera registry.
Import copies data without changing the originals or refreshing expired
sessions. `auth remove` deletes local account and cached camera data, not the
Tuya account or camera. Never copy session files or credentials into the
repository or share them.

## RTSP: foreground bridge

The bridge connects to one cached camera and serves live RTSP. Start it in a
terminal so logs stay visible:

```sh
uv run --extra media tuya-rtsp-bridge rtsp start
```

Keep the terminal open and copy the exact `/hd` URL printed by the command.
The camera path is specific to the saved camera, for example:

```text
rtsp://127.0.0.1:8554/Security_Camera
rtsp://127.0.0.1:8554/Security_Camera/hd
```

Defaults are HD quality, loopback `127.0.0.1`, port `8554` and a 30-second
negotiation/packet wait. Useful options:

| Option | Effect |
|---|---|
| `[CAMERA]` | Select a cached camera by stored path, exact name or ID. |
| `--resolution hd` | Select the HD stream (default). |
| `--user ACCOUNT_KEY` | Choose the account when cameras exist for more than one account. |
| `--host LAN_IP` | Bind a LAN address for another client. RTSP authentication is not implemented. |
| `--port 8555` | Use another RTSP port. |

Inspect or stop the running bridge from another terminal:

```sh
uv run --extra media tuya-rtsp-bridge rtsp status
uv run --extra media tuya-rtsp-bridge rtsp stop
```

`rtsp status` shows connection state, uptime, attempt, last safe error details
when reconnecting, RTSP URLs and the current session's RTC download totals.
`rtsp stop` requests cleanup and waits
up to 30 seconds; it does not stop an open display. **Ctrl+C stops a foreground
bridge cleanly. Ctrl+Z suspends it**, leaving the port occupied; run `fg` in
that terminal and press Ctrl+C. Use the same `--data-dir` and account for the
running bridge. `rtsp status` and `rtsp stop` use a private local control socket.

The RTC download in status reports the camera-stream downlink consumed by the
bridge since the bridge process started streaming: total bytes received from
the camera (video and audio) and average rate. Local RTSP delivery to viewers
is not counted, and counters reset when the bridge stops or restarts. There
are no persistent cross-session traffic totals.

The bridge keeps the camera connection while it is running; releasing the
camera when viewers leave is not implemented. One selected HEVC camera and
resolution are served per bridge process.

## Display: local window

`display` opens a local player window for an existing bridge stream. Start the
bridge first, then pass the exact HD URL it printed. Closing the display
window or pressing Ctrl+C stops only the display; the bridge keeps running.

Platform backends:

| Platform | Player | Recommended display command |
|---|---|---|
| Raspberry Pi / Linux | `mpv` with GPU OpenGL output | `uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --layout source --hwdecode` |
| macOS | `ffplay` | `uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --fullscreen` |

Display options:

| Option | How it works |
|---|---|
| `--fullscreen` | Open fullscreen. Without it, the player opens a 1280×720 window. Press F in the player to toggle fullscreen. |
| `--layout three` | Default. Rearranges the camera's three stacked views on a 1280×720 canvas: middle view top-left, bottom view top-right, original top view as the large bottom view. Audio plays once. |
| `--layout source` | Shows the camera's original frame without rearrangement filters. Lowest CPU option, recommended on Raspberry Pi. |
| `--fit fill` | Default for `three`: preserve proportions and crop edges (keeps the top edge with the camera timestamp, trims excess height from the bottom). |
| `--fit contain` | Show complete images with black padding. |
| `--hwdecode` | Use Linux DRM hardware HEVC decoding (Raspberry Pi 5). Keeps `source` frames on the GPU. Not used on macOS; omit it if hardware decoding is unavailable. |

On Linux the heavier `three` layout must copy decoded frames to software
filters and back, using roughly 4–5 times more `mpv` CPU than `source` and
raising power draw. Prefer `--layout source --hwdecode` on a Pi unless you need
the rearranged views; see the
[Raspberry Pi guide](raspberry-pi.md#recommended-pi-layout-source) for power
and thermal guidance.

On Linux, `display` also gives visual feedback while connecting: a single
`mpv` window opens immediately and stays open. It shows `Loading camera video...`
until the first video frame arrives, then clears the message. If playback is
interrupted, the same window stays visible with `Reconnecting to camera...`,
the safe error message and category, the attempt number and retry delay. If the
bridge is also reconnecting, its safe last-error category/stage is shown too
(for example `http_network` / `config_fetch`). Native player output and
credentials are never shown. Known non-retryable setup or access errors keep
their error screen visible until the window is closed instead of making the
screen disappear. These messages are not shown on macOS with `ffplay`.

The display is a continuous live view with automatic recovery:

- It retries interrupted RTSP playback and unexpected player exits while
  watching actual video frames. Startup allows 30 seconds for video; after
  that, 15 seconds without video progress restarts the player.
- Because a pause longer than 15 seconds also triggers recovery, this command
  is meant for continuous live viewing.
- Retry delays grow roughly 1, 2, 4, 8, 16 then at most 30 seconds with jitter
  and reset after 60 seconds of healthy video.
- Invalid paths, access rejection, missing dependencies and known
  filter/output setup errors show a persistent error screen on Linux instead of
  retrying; close the window or press Ctrl+C to stop.
- A bridge viewer reset (for example after upstream recovery) can make the
  player report end-of-file; the display treats that as retryable while a
  deliberately closed window still stops it.

To keep foreground display output in a private file, use `umask 077` and
`tee`; see the platform guide for the exact command. See
[TV on-demand with HDMI-CEC](tv.md) for automatic display startup when the TV
selects the Pi input.

## Service: always-on background bridge

The `service` commands run the HD bridge in the background as a macOS
LaunchAgent or Linux systemd user service. Installation and activation are
separate actions. Stop any foreground bridge with Ctrl+C before starting the
service.

```sh
uv run --extra media tuya-rtsp-bridge service install
uv run --extra media tuya-rtsp-bridge service start
uv run --extra media tuya-rtsp-bridge service status
```

`service install` accepts the same camera and bridge options as `rtsp start`
(for example `--port 8555` or `/Security_Camera --user ACCOUNT_KEY`) and saves
the configuration without starting the bridge. The Linux guide also covers
`loginctl enable-linger` for boot startup without login.

| Command | Behavior |
|---|---|
| `service install` | Save background startup configuration; do not start now. |
| `service start` | Start/resume the background bridge (on Linux also enables the unit). |
| `service status` | Show installed/enabled/active state, logs folder, bridge status, URLs and RTC download counters. |
| `rtsp status` | Show only bridge connection state, uptime, attempt, RTC download counters and URLs. |
| `service stop` | Stop/unload the bridge now; keep automatic startup installed. |
| `rtsp stop` | Stop only the bridge process; keep service configuration. |
| `service uninstall` | Stop and remove automatic startup and generated logs; preserved accounts/cameras/project files stay. |

`Loaded: yes` (macOS) or `Active: yes` (Linux) does not prove video is
arriving; wait for `Bridge: streaming`. Both status commands inspect the same
bridge, and `rtsp status` also works for a bridge started in a terminal.

The service runs the bridge only. Open the display separately with the printed
HD URL unless the Linux [`tv` watcher](tv.md) is installed and manages both.
Platform service details, logs and commands are in the
[macOS guide](macos.md#background-service-launchagent) and
[Raspberry Pi/Linux guide](raspberry-pi.md#background-service-with-systemd).

## TV: on-demand startup (Linux)

On Raspberry Pi/Linux with HDMI-CEC, `tv` replaces an always-on bridge with an
on-demand session. A systemd user watcher reads the TV's CEC input-selection
events and starts the bridge plus local display only while the TV shows the
Raspberry Pi input. It stops both when the TV selects another input, enters
standby or loses the CEC physical address. While the TV shows something else,
the camera upload is stopped.

| Command | Behavior |
|---|---|
| `tv watch` | Run the watcher in the foreground for testing; Ctrl+C stops it. |
| `tv install` | Install the watcher user service and disable the bridge unit's boot auto-start. Options are saved in the unit. |
| `tv start` | Enable and start the watcher service. |
| `tv status` | Show watcher installed/enabled/active state, lingering, log folder and current bridge state with last safe error details and RTC download counters. |
| `tv stop` | Stop the watcher service and its active display/bridge session. Boot auto-start stays installed. |
| `tv uninstall` | Stop/disable the watcher and remove its unit/logs; keep the bridge service, accounts and camera cache. |

Default watcher display options are `--layout source --fit fill --hwdecode`;
add `--fullscreen` to `tv watch` or `tv install` for fullscreen. Other options:
`--device /dev/cec0`, `--physical-address 1.0.0.0`, `--osd-name "Raspberry Pi"`,
`--layout three|source`, `--fit fill|contain`, `--hwdecode/--no-hwdecode` and
`--startup-timeout 60` seconds (after that the watcher logs a warning and keeps
the status screen visible while retrying).

See the [TV on-demand with HDMI-CEC guide](tv.md) for how a session starts and
stops, Pi requirements (`simplink`/HDMI-CEC, `cec-ctl` `CAP_NET_ADMIN`,
Wayland desktop), setup commands, logs and troubleshooting.

## Platform setup guides

- [macOS setup, account setup, LaunchAgent service and validation](macos.md)
- [Raspberry Pi/Linux setup, display/power guidance, systemd service and validation](raspberry-pi.md)

## Logs and recovery

Application logs are JSON events on stderr; normal INFO output is intentionally
quiet. Background services write private `stdout.log` and `stderr.log` files,
and the TV watcher writes `tv-stdout.log` and `tv-stderr.log` in the same log
folder. `service status` and `tv status` print the exact folder.

For a foreground `display`, terminal output is not saved automatically; use
`umask 077` and `tee` as shown in the platform guide. For an unexplained
freeze, enable safe DEBUG events:

```sh
uv run --locked --extra media tuya-rtsp-bridge --log-level DEBUG rtsp start \
  2> ~/bridge-debug.log
```

Do not enable raw MQTT, SDP/ICE or native protocol tracing. Application DEBUG
excludes raw signaling, credentials and account details; native/third-party
output is separate and should be reviewed before sharing. Do not post session
JSON, cookies, tokens, raw SDP/ICE, media recordings, real account details or
full computer paths; use placeholders in shared logs. Log rotation is not
configured yet.

Supported upstream failures reconnect automatically with backoff of roughly
1, 2, 4, 8, 16 then at most 30 seconds; 60 seconds of healthy video resets the
backoff. Local WebRTC callback/media queue overflows
(`callback_queue_overflow`/`peer_queue_overflow`) are also recoverable: the
bridge keeps its RTSP listener and reconnects inside the same process. Access
or MQTT rejection, invalid configuration, incompatible formats, other native
pipeline failures, RTSP failure and failed cleanup stop recovery. Background
services restart unsuccessful process exits after about 30 seconds; persistent
authentication or configuration errors keep failing until corrected. See
[How it works](how-it-works.md) for the pipeline and recovery details, and the
platform guides for logs, service behavior and validation.
