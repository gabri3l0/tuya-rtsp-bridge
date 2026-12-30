# TV on-demand startup with HDMI-CEC (Linux)

This guide covers the optional HDMI-CEC TV watcher on Raspberry Pi/Linux. It
starts the bridge and local display only while the TV shows the Raspberry Pi
HDMI input, and stops both when the TV is off or showing another input.

[Back to the main README](../README.md) · [Usage guide](usage.md) ·
[Raspberry Pi guide](raspberry-pi.md)

## What it does

Instead of keeping the bridge always on with `service start`, install the
watcher as a systemd user service. The watcher listens to HDMI-CEC on
`/dev/cec0`:

- **TV selects the Pi input:** immediately open an `mpv` loading window with
  on-screen status (`Starting camera...`, `Connecting to camera...`,
  `Reconnecting to camera...`, then `Starting video...`), start the bridge
  (without enabling its own boot auto-start), wait for `Bridge: streaming`,
  print the selected URL and launch the local display. The loading window
  closes when the display starts; the display keeps the same kind of window
  open showing `Loading camera video...` until the first video frame arrives.
  On playback interruptions or bridge reconnects it stays visible with safe
  error details (message, category/stage, attempt and retry delay). If startup
  times out or the display cannot start, the watcher keeps an error screen
  visible instead of leaving the TV black.
- **TV selects another input, enters standby, or loses the CEC physical
  address:** stop the display/player and cleanly stop the bridge.
- **Display window closed:** end that session and stop the bridge until the TV
  selects the Pi input again. A non-retryable playback error stays on screen
  until the window is closed.

This keeps camera upload stopped while the TV shows something else. The TV
input must use physical address `1.0.0.0`; the other HDMI-CEC adapter on a Pi
(`/dev/cec1`) is usually unconnected (`f.f.f.f`).

## How it works

1. The watcher registers the Pi as a CEC playback device with
   `cec-ctl -d DEVICE --playback --osd-name "Raspberry Pi"` and starts
   `cec-ctl -d DEVICE --monitor`.
2. On startup it stops any bridge service left running from boot, so the camera
   cannot stream before the first TV event, then waits for a CEC event.
3. A TV input selection arrives as `ROUTING_CHANGE` with
   `new-phys-addr: 1.0.0.0` (or `SET_STREAM_PATH` with
   `phys-addr: 1.0.0.0`). The watcher immediately opens an `mpv` status window
   with `Starting camera...`, starts the bridge without enabling boot
   auto-start, updates the status from bridge states (`Connecting to camera...`
   or `Reconnecting to camera...` plus safe last-error category/stage), and
   waits for `Bridge: streaming`. If `--startup-timeout` seconds (default 60)
   elapse, it logs `tv_bridge_start_timeout` but keeps the error/status screen
   visible while retrying. Once streaming, it shows `Starting video...`,
   closes the startup status window and launches
   `display '<HD URL>' --layout source --fit fill --hwdecode` (plus
   `--fullscreen` when configured). The display opens one persistent `mpv`
   window showing `Loading camera video...` until the first camera frame
   arrives; on cuts/retries it keeps that window and displays the safe error,
   category, attempt and retry delay instead of closing it.
4. Any other routing address stops the session. TV standby
   (`REPORT_POWER_STATUS` with `pwr-state: standby`) and loss of the CEC
   physical address (`State Change: PA: f.f.f.f`) also stop it. The watcher
   terminates the status window/display/player and cleanly stops the bridge.
5. If `WAYLAND_DISPLAY` is not set, the watcher looks for the Wayland socket
   under `/run/user/<uid>` (for example `wayland-0`) and uses it to launch the
   display. A graphical desktop session must be available.
6. Watcher output is written to private `tv-stdout.log` and `tv-stderr.log`
   files next to the bridge logs, under
   `$XDG_STATE_HOME/tuya-rtsp-bridge/<data-directory-key>/` (default
   `~/.local/state/tuya-rtsp-bridge/<data-directory-key>/`). `tv status` prints
   the exact folder.

If the watcher restarts while the TV is already showing the Pi input, select
the Pi input again to trigger a new session; CEC does not provide a reliable
active-route query here.

## Requirements on the Pi

- Raspberry Pi/Linux with HDMI-CEC on `/dev/cec0` and `cec-ctl` from
  `v4l-utils`.
- The Pi connected to a TV input with CEC physical address `1.0.0.0`.
- Simplink/HDMI-CEC enabled on the TV (LG TVs call it Simplink).
- `cec-ctl` granted `CAP_NET_ADMIN` for monitor mode without running as root.
- A graphical Wayland desktop session (`labwc` on Raspberry Pi OS) and `mpv`
  for the local display.
- The bridge already set up with saved accounts/cameras (see the
  [Raspberry Pi guide](raspberry-pi.md#account-and-camera-setup)).

## Set up the Pi

Check the CEC topology first. On the Pi adapter you should see
`Physical Address: 1.0.0.0` and the TV at `0.0.0.0`; the unused adapter may
show `f.f.f.f`:

```sh
cec-ctl -d /dev/cec0 -S
```

Grant monitor mode capability once, then verify it:

```sh
sudo setcap cap_net_admin+ep "$(command -v cec-ctl)"
getcap "$(command -v cec-ctl)"
```

Keep the bridge service unit installed with its saved settings, but do not
start it with `service start` (that would enable bridge boot startup):

```sh
uv run --extra media tuya-rtsp-bridge service install
```

Test the watcher in the foreground first. It registers the CEC playback device,
monitors `/dev/cec0`, stops any leftover bridge from boot and waits for the TV
to select the Pi input:

```sh
uv run --extra media tuya-rtsp-bridge tv watch
```

Use `tv watch --fullscreen` if you want fullscreen. Other foreground options:
`--device /dev/cec0`, `--physical-address 1.0.0.0`,
`--osd-name "Raspberry Pi"`, `--layout three|source`, `--fit fill|contain`,
`--hwdecode/--no-hwdecode` and `--startup-timeout SECONDS` (5–300, default 60;
after this it logs a timeout warning and keeps the status screen visible while
retrying). Press Ctrl+C to stop the foreground watcher.

While the watcher runs:

- Selecting the Raspberry Pi input starts the bridge and display; watch for
  `Bridge: streaming` before expecting the window.
- Switching to another input (for example YouTube or the LG home screen) or TV
  standby closes the display and stops the bridge.
- Closing the display window ends that session and stops the bridge until the
  TV selects the Pi input again.

## Install as a systemd user service

After the foreground test works, install and start the watcher. `tv install`
disables the bridge unit's boot auto-start so only the watcher starts at
boot/login, and saves the selected watcher options in the unit:

```sh
uv run --extra media tuya-rtsp-bridge tv install
uv run --extra media tuya-rtsp-bridge tv start
uv run --extra media tuya-rtsp-bridge tv status
```

To use fullscreen or another layout, pass the same options to `tv install`, for
example:

```sh
uv run --extra media tuya-rtsp-bridge tv install --fullscreen
```

`tv install` prints the exact `setcap` and `loginctl enable-linger` commands
when needed. With lingering enabled (`sudo loginctl enable-linger "$USER"`),
the watcher starts at boot without a login; without it, it starts at the next
user login. The graphical session must be available for the display.

Useful checks and controls:

```sh
tail -n 100 ~/.local/state/tuya-rtsp-bridge/*/tv-stderr.log
uv run --extra media tuya-rtsp-bridge tv status
uv run --extra media tuya-rtsp-bridge tv stop
uv run --extra media tuya-rtsp-bridge tv uninstall
```

`tv status` shows whether the watcher is installed, enabled and active, the
lingering state, the exact log folder, the current bridge state with last safe
error details and RTC download counters. `tv stop` stops the watcher and its active display/bridge session;
boot auto-start remains installed. `tv uninstall` stops and disables the
watcher, removes its unit and generated logs, and preserves the bridge service
unit, saved accounts and camera cache. For an always-on setup without CEC, use
`service start` instead of `tv`.

## Logs and troubleshooting

Watcher logs are private files `tv-stdout.log` and `tv-stderr.log` in the log
folder printed by `tv status`. Look for `tv_input_active` when the TV selects
the Pi input, and bridge events such as `camera_reconnecting` or
`camera_stream_recovered` in the bridge `stderr.log`.

Common checks:

- `tv status` reports `Active: no`: start it with `tv start` and read
  `tv-stderr.log`. Confirm `cec-ctl` exists and the CEC device is connected.
- CEC monitor fails with permission errors: rerun the `setcap` command; a
  package upgrade of `v4l-utils` may replace the binary and remove the
  capability.
- No display appears: confirm a graphical Wayland session and `mpv` are
  installed, and that the watcher can find the Wayland socket under
  `/run/user/<uid>`. If the loading window itself cannot start, look for
  `tv_loading_screen_failed` in `tv-stderr.log`; the watcher still starts the
  bridge and tries the display.
- Bridge starts but stays reconnecting: the TV status screen and
  `rtsp status`/`tv status` show the last safe error category/stage, and the
  display screen includes it during retries. Check the bridge log. A
  `camera_reconnecting` event with `category: http_network`, `stage:
  config_fetch` usually means the Pi cannot reach Tuya over DNS, network or
  TLS; test Pi connectivity and DNS. A timeout or `access_rejected` category
  points elsewhere; see the platform guide for logs and auth refresh.
- Playback cuts or errors: keep watching the display window; it stays open with
  the last safe error message/category, attempt and retry countdown. While the
  bridge is reconnecting, its safe error category/stage is shown too.
  Non-retryable errors remain visible until the window is closed. Raw native
  player logs and credentials are intentionally not shown on screen.
- No new session after starting the watcher while the TV already shows the Pi:
  select the Pi input again.

## Limitations

- HDMI-CEC is Linux-only; macOS uses the always-on LaunchAgent and manual
  `display`.
- The watcher starts the bridge and display only on input/standby events; a
  restarted watcher waits for the next Pi-input selection if the TV was already
  showing the Pi.
- The graphical session and `mpv` must be available for the display to open.
- Closing the display window ends the current session and stops the bridge.
  Known non-retryable errors keep the window open until it is closed.
- The bridge still depends on Tuya cloud access; the watcher cannot recover
  from Tuya network or credential errors by itself.
- Unit tests cover CEC parsing, lifecycle, service generation and CLI wiring;
  full end-to-end TV/display validation on the target Pi remains to be
  confirmed.
