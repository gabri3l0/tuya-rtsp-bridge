# Raspberry Pi / Linux guide

This guide covers manual setup and foreground testing on a Raspberry Pi/Linux
machine, followed by the optional systemd user service for running the bridge
in the background and the optional HDMI-CEC TV watcher for on-demand startup
only while the TV shows the Raspberry Pi input. The display player is otherwise
a separate manual command.

[Back to the main README](../README.md)

## 1. Requirements

- Raspberry Pi 4 or 5; use Raspberry Pi OS **64-bit** (Debian-based).
- Network access from the Pi to the internet and to the Tuya camera.
- Python 3.12 or newer, managed with `uv`.
- A working Tuya account and camera, or access to complete account setup.
- For visible playback: a desktop session, `mpv`, audio output and, on
  Raspberry Pi 5, an adequate 5 V/5 A USB-C PD power supply and active cooling.
  A headless Pi can still run the bridge and be tested with another RTSP client.
- A suitably sized microSD card or USB storage with free space for the OS,
  Python environment and logs.

The native media dependency check has been completed successfully on a
Raspberry Pi 5 running Raspberry Pi OS 64-bit (Debian Trixie, ARM64). Camera
HD playback and the local `mpv` display with `--layout source --hwdecode` have
also been validated on the Pi; the systemd service and long-running deployment
still need separate validation.

## 2. Prepare Raspberry Pi OS

Install Raspberry Pi OS 64-bit and complete its first-boot setup. Enable SSH
using Raspberry Pi configuration or the OS imaging settings if you plan to
administer the Pi remotely. Connect and update the system:

```sh
ssh <username>@<raspberry-pi-hostname-or-ip>
sudo apt update
sudo apt full-upgrade -y
sudo reboot
```

Reconnect over SSH after it restarts.

### HDMI output mode, TV hotplug and kanshi

On Raspberry Pi 5 with KMS/Wayland (`labwc`), the compositor chooses the HDMI
mode from the TV's EDID. Legacy `hdmi_mode`/`hdmi_group` settings in
`config.txt` are not the layer that reapplies a mode when the TV is powered off
and back on; the TV reconnect is treated as a new output and `labwc` falls back
to its preferred mode (often `3840x2160@30`).

Use `wlr-randr` to inspect the exact output name and advertised modes, and to
apply a mode for the current session only:

```sh
wlr-randr
wlr-randr --output HDMI-A-1 --mode 1920x1080@60Hz
```

A lower, lighter alternative (also session-only) is:

```sh
wlr-randr --output HDMI-A-1 --mode 1280x720@60Hz
```

Use only a mode listed by `wlr-randr`; available modes depend on the TV/cable.
`1920x1080@60Hz` is the normal balance for the TV/desktop, while
`1280x720@60Hz` reduces GPU output cost and matches the 1280×720 camera
display window. If executing `wlr-randr` over SSH, first set the Wayland
environment:

```sh
export XDG_RUNTIME_DIR=/run/user/$(id -u)
ls -l "$XDG_RUNTIME_DIR"/wayland-*
export WAYLAND_DISPLAY=wayland-0   # use the actual socket name
```

To make the mode persist across TV power cycles, use `kanshi` (Raspberry
Pi/Linux with `labwc`/wlroots only; not macOS):

```sh
sudo apt install -y kanshi
mkdir -p ~/.config/kanshi
cat > ~/.config/kanshi/config <<'EOF'
profile {
    output HDMI-A-1 mode 1920x1080@60Hz
}
EOF
```

For the lower mode, replace the profile line with
`output HDMI-A-1 mode 1280x720@60Hz`. Add `kanshi &` to the labwc autostart
(and remove any one-shot `wlr-randr` line), preserving other entries:

```sh
mkdir -p ~/.config/labwc
if [ -f ~/.config/labwc/autostart ]; then
  cp ~/.config/labwc/autostart ~/.config/labwc/autostart.bak
  sed -i '/wlr-randr --output HDMI-A-1/d' ~/.config/labwc/autostart
fi
grep -qxF 'kanshi &' ~/.config/labwc/autostart 2>/dev/null \
  || printf '\nkanshi &\n' >> ~/.config/labwc/autostart
chmod +x ~/.config/labwc/autostart
```

`wlr-randr` applies one change immediately; `kanshi` listens for output
hotplug events and reapplies the profile whenever `HDMI-A-1` reappears. Test
it in the graphical session (or over SSH with the Wayland environment above):

```sh
pkill -x kanshi 2>/dev/null || true
kanshi >/tmp/kanshi.log 2>&1 &
sleep 2
pgrep -a kanshi
wlr-randr
cat /tmp/kanshi.log
```

Confirm `wlr-randr` shows the chosen mode as `current`, then power-cycle the
TV and check again. After a reboot, `labwc` runs `kanshi &` from autostart.

## 3. Install system dependencies

Install Git, build tools, GObject introspection, GStreamer runtime/plugins and
the WebRTC/RTSP server introspection bindings:

```sh
sudo apt install -y \
  git curl ca-certificates build-essential pkg-config python3-dev \
  python3-gi libcairo2-dev libgirepository-2.0-dev \
  gir1.2-gstreamer-1.0 \
  gir1.2-gst-plugins-base-1.0 gir1.2-gst-plugins-bad-1.0 \
  gir1.2-gst-rtsp-server-1.0 \
  gstreamer1.0-tools gstreamer1.0-plugins-base \
  gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
  gstreamer1.0-libav gstreamer1.0-nice gstreamer1.0-rtsp
```

On older Debian-based images, the GObject introspection development package may
be named `libgirepository1.0-dev` instead of `libgirepository-2.0-dev`; use the
package available for the installed OS release.

`webrtcbin` and the RTSP server bindings are separate components. Installing
the WebRTC plugin alone does not provide the `GstRtspServer` introspection
namespace; on Debian Trixie install `gir1.2-gst-rtsp-server-1.0` explicitly.

Check the required GStreamer elements:

```sh
gst-inspect-1.0 --version
gst-inspect-1.0 rtspsrc
gst-inspect-1.0 rtph265depay
gst-inspect-1.0 webrtcbin
```

Resolve missing system GStreamer packages/plugins before continuing; installing
the Python package alone does not supply native GStreamer libraries.

## 4. Install uv and clone the repository

Install `uv` with the official installer, then open a new shell if needed:

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Clone the repository using your GitHub SSH key:

```sh
ssh -T git@github.com
git clone git@github.com:gabri3l0/tuya-rtsp-bridge.git
cd tuya-rtsp-bridge
```

If you are testing the branch that adds this guide before it is merged, switch
to it after cloning or fetching:

```sh
git switch docs/raspberry-pi-quick-testing-guide
```

## 5. Set up and check the bridge

Synchronize the locked dependencies, including the media extra:

```sh
uv python install 3.12
uv sync --locked --extra media
uv run --extra media tuya-rtsp-bridge --help
uv run --extra media tuya-rtsp-bridge doctor
```

A successful media check reports the Python, PyGObject and GStreamer versions,
confirms all required plugins and finishes with:

```text
All 20 required media plugins are available.
WebRTC and RTSP objects created successfully.
No camera connections or network listeners were started.
```

`doctor` checks dependencies and creates media objects; it does not connect to
a camera or start an RTSP listener. If it reports `Namespace GstRtspServer not
available`, install the missing system binding and rerun:

```sh
sudo apt install -y gir1.2-gst-rtsp-server-1.0 gstreamer1.0-rtsp
uv sync --locked --extra media
uv run --extra media tuya-rtsp-bridge doctor
```

## 6. Account and camera setup

Use your own region and email in place of the placeholders. Inspect/add an
account, refresh cameras and inspect the cache:

```sh
uv run tuya-rtsp-bridge auth show-regions
uv run tuya-rtsp-bridge auth list
uv run tuya-rtsp-bridge auth add us-west you@example.com
uv run tuya-rtsp-bridge cameras refresh us-west you@example.com
uv run tuya-rtsp-bridge cameras list
uv run tuya-rtsp-bridge cameras info /Security_Camera
```

The default `auth add` displays a QR code for approval in the mobile app;
`--password` selects hidden-password login. Existing accounts require
`--replace` to repeat `auth add`. Session checks and explicit refresh:

```sh
uv run tuya-rtsp-bridge auth test us-west you@example.com
uv run tuya-rtsp-bridge auth refresh us-west you@example.com
```

Do not copy session files or credentials into the repository or share them.
The global `--data-dir` option before the command group selects a dedicated
storage folder instead of `.tuya-data/`. Existing Go data can be copied with
`import-go SOURCE [--dry-run]`; it does not refresh expired sessions or start
streaming.

## 7. Foreground playback and display

Start the HD stream in the foreground:

```sh
uv run --extra media tuya-rtsp-bridge rtsp start
```

Follow the CLI prompts and select the intended camera if required. Keep this
terminal open. Copy the exact RTSP URL printed by the command; the camera path
is specific to the selected camera, so do not substitute a guessed URL.

In another terminal on the Pi, inspect or stop the bridge:

```sh
cd tuya-rtsp-bridge
uv run --extra media tuya-rtsp-bridge rtsp status
uv run --extra media tuya-rtsp-bridge rtsp stop
```

Defaults are HD, loopback `127.0.0.1`, port `8554` and a 30-second negotiation
or packet wait. Use `--port`, `--host` (LAN bind address; RTSP authentication is
not implemented), `--user` or a camera path/name when needed. **Ctrl+C stops
the foreground bridge cleanly. Ctrl+Z suspends it and leaves the port occupied.**

### Local display with mpv

On a Pi with a graphical desktop and audio output, open the exact URL printed
by `rtsp start`. On Raspberry Pi/Linux the recommended command is:

```sh
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' \
  --layout source --hwdecode --fullscreen
```

Replace the placeholder, including its angle brackets, with the printed URL.
This differs from macOS: Linux uses `mpv` with low-latency buffering, hardware
HEVC decoding (`--hwdecode`) and GPU OpenGL output, while macOS uses `ffplay`
with the default three-view layout:

```sh
# macOS equivalent; see docs/macos.md
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --fullscreen
```

Install `mpv` on the Pi if it is not present:

```sh
sudo apt install -y mpv
mpv --version
```

#### Recommended Pi layout: `source`

`--layout source` shows the camera's original frame (the three stacked views)
without the `split`, `crop`, `scale`, `pad`, `vstack` or `hstack` filters:

```sh
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' \
  --layout source --hwdecode
```

With `--hwdecode`, `--layout source` keeps decoded DRM frames on the GPU for
display and lets `showinfo` inspect them directly without copying them to
software. This is the lightest mode on Raspberry Pi 5: tests showed roughly
4–5% CPU for `mpv`, stable temperatures around 68–75°C with adequate cooling
and `vcgencmd get_throttled` at `0x0` under normal power. Omit `--fullscreen`
for a 1280×720 window; press F to toggle fullscreen. Close the window or press
Ctrl+C to stop; the bridge keeps running. If the bridge resets RTSP viewers
(for example `rtsp_viewers_reset` after upstream recovery) or the stream ends,
`mpv` reports end-of-file and `display` reconnects automatically instead of
treating the stream end as a closed window.

#### Default `three` layout on a Pi

The default `--layout three` rearranges the views on a 1280×720 canvas (the
original top view becomes the large bottom view). On Linux it must first
download each hardware-decoded frame with `hwdownload`, then rearrange it with
software CPU filters, then send it back to the GPU. It uses roughly 4–5 times
more `mpv` CPU than `source` and raises GPU/power draw, especially with motion
or fullscreen. Use it only if you need the rearranged views and have adequate
power and cooling; otherwise prefer `--layout source --hwdecode`. `--fit fill`
(default) and `--fit contain` apply to the `three` layout; `source` preserves
the camera's original aspect ratio in the window.

#### Power and thermal checks

Raspberry Pi 5 needs a supply that can deliver 5 V / 5 A continuously, such as
the official 27 W USB-C PD power supply, with a short good-quality USB-C cable
connected directly (avoid hubs and marginal chargers). Insufficient power shows
up as undervoltage: a lightning-bolt icon on the desktop, a red LED, kernel
messages such as `Undervoltage detected!`, or `throttled` bits such as `0x1`,
`0x10000` or `0x50000`. Fullscreen and the `three` layout increase current
draw and can trigger undervoltage or a crash/reboot when motion increases.

Keep HDMI at 1080p and monitor playback in another terminal:

```sh
vcgencmd measure_temp
vcgencmd get_throttled
vcgencmd pmic_read_adc | grep EXT5V_V
```

After a fresh boot with adequate power, `get_throttled` should stay `0x0` and
`EXT5V_V` should remain near 5 V (not repeatedly dipping below ~5 V).
Historical bits persist until reboot: `0x50000` means undervoltage and
throttling occurred since boot; active low bits `0x1` (undervoltage) or `0x8`
(soft thermal limit) indicate a current problem. Keep the Pi below about 80°C
with an active cooler/ventilation. If hardware decode is unavailable, omit
`--hwdecode` to use software decoding.

The `showinfo@tuya_display_watch` progress monitor and automatic display
recovery remain active in both layouts. A foreground `display` prints its JSON
events to the terminal and does not save them automatically; to keep a log:

```sh
umask 077
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' \
  --layout source --hwdecode 2>&1 | tee ~/display.log
```

For a headless Pi, test the RTSP URL from another computer using VLC or another
RTSP client on the same reachable network. This separates bridge operation from
local display/audio output.

Confirm the baseline:

- The bridge reports streaming has started.
- The RTSP client shows moving video, not just a connected/black screen.
- The camera's embedded timestamp advances.
- Camera audio is audible when testing with a player that supports the stream.
- `rtsp status` reports the expected running state and URL, plus RTC download
  totals (video/audio bytes received from the camera) and average download rate
  since the bridge started.

## 8. Background service with systemd

After foreground playback works, stop it with Ctrl+C and install the bridge as
a systemd **user** service. The service runs the HD bridge only; the display
player is still opened separately. From the repository on the Pi:

```sh
uv run --extra media tuya-rtsp-bridge service install
sudo loginctl enable-linger "$USER"
uv run --extra media tuya-rtsp-bridge service start
uv run --extra media tuya-rtsp-bridge service status
```

`service install` saves the unit under `~/.config/systemd/user/`, creates
private log files and runs `daemon-reload`, but does not start the bridge.
`sudo loginctl enable-linger "$USER"` lets the user service start at boot
without a logged-in session; without lingering it starts at the next login.
`service start` enables and starts the unit. `service status` shows whether it
is installed, enabled, active, the lingering state, the exact log folder, the
current bridge URLs and the RTC download totals/average rate since the bridge
process started.

The service uses the same `--data-dir` and bridge options as the install
command. For ambiguous camera selection or custom options:

```sh
uv run --extra media tuya-rtsp-bridge service install --port 8555
uv run --extra media tuya-rtsp-bridge service install /Security_Camera --user ACCOUNT_KEY
```

Useful service checks:

```sh
uv run --extra media tuya-rtsp-bridge rtsp status
uv run --extra media tuya-rtsp-bridge service stop
uv run --extra media tuya-rtsp-bridge service start
uv run --extra media tuya-rtsp-bridge service uninstall
```

`service stop` stops the bridge but keeps automatic startup installed.
`service uninstall` stops and disables the service, removes the unit file and
generated logs, and preserves saved accounts, camera cache and project files.
`rtsp status` and `rtsp stop` still work through the same private local control
socket.

### Logs and systemd behavior

Logs are private `stdout.log` and `stderr.log` files under
`$XDG_STATE_HOME/tuya-rtsp-bridge/<data-directory-key>/` (default
`~/.local/state/tuya-rtsp-bridge/<data-directory-key>/`). `service status`
prints the exact log folder. Application JSON events such as
`camera_reconnecting` or `rtsp_viewers_reset` are written to `stderr.log`.
Foreground `display` events are not saved by the service; see the `tee`
example in the display section. Log rotation is not configured yet.

Inspect, filter or copy the service log:

```sh
tail -n 200 ~/.local/state/tuya-rtsp-bridge/*/stderr.log
grep -E 'camera_reconnecting|camera_stream_recovered|camera_stream_ended|callback_queue_overflow|peer_queue_overflow|rtsp_viewers_reset' \
  ~/.local/state/tuya-rtsp-bridge/*/stderr.log | tail -n 200
scp <username>@<host>:'~/.local/state/tuya-rtsp-bridge/*/stderr.log' .
```

The generated unit runs the bridge with an explicit `PATH`/`TMPDIR` and
`Restart=on-failure`, `RestartSec=30`, `TimeoutStopSec=30` and `UMask=0077`.
The service restarts unsuccessful process exits after 30 seconds; the bridge's
own upstream reconnection loop remains active inside the running process. A
clean `service stop`/`rtsp stop` does not trigger another attempt. If the unit
is enabled, it starts again at the next boot or login.

Confirm the service works in the background: close the terminal that ran
`service start`, check moving video, camera timestamp and audio, reboot the Pi
and confirm the bridge returns without opening a terminal (with lingering
enabled), then repeat the recovery checks in section 9.

### On-demand TV startup with HDMI-CEC

Instead of keeping the bridge always on, the Pi can start the bridge and local
display only when the LG TV selects the Raspberry Pi HDMI input, and stop both
when another input (for example YouTube or the LG home screen) or TV standby is
selected. This uses HDMI-CEC on `/dev/cec0`; it keeps camera upload stopped
while the TV shows something else. On the TV, enable Simplink/HDMI-CEC and keep
the Pi connected to the TV HDMI input whose physical address is `1.0.0.0`.

Verify the CEC device and topology first:

```sh
cec-ctl -d /dev/cec0 -S
```

The Pi adapter should show `Physical Address: 1.0.0.0` and the TV at
`0.0.0.0`. The other adapter (`/dev/cec1`) is unconnected (`f.f.f.f`). Monitor
mode requires `CAP_NET_ADMIN`; grant it to `cec-ctl` once, then verify:

```sh
sudo setcap cap_net_admin+ep "$(command -v cec-ctl)"
getcap "$(command -v cec-ctl)"
```

Keep the bridge service unit installed (do not run `service start`, which would
enable bridge boot startup):

```sh
uv run --extra media tuya-rtsp-bridge service install
```

Test the watcher in the foreground. It registers the Pi as the CEC playback
device (`--playback --osd-name "Raspberry Pi"`), monitors `/dev/cec0`, stops any
bridge left from boot, and waits for the TV to select the Pi input:

```sh
uv run --extra media tuya-rtsp-bridge tv watch
```

The default display command matches the lightweight Pi mode:
`display '<HD URL>' --layout source --hwdecode` (add `--fullscreen` to `tv watch`
if you want fullscreen). While it runs:

- Selecting the Raspberry Pi input (`ROUTING_CHANGE` with
  `new-phys-addr: 1.0.0.0`) starts the bridge without enabling boot startup,
  waits for `Bridge: streaming`, prints the selected URL and launches the local
  display.
- Switching to YouTube/another input (`ROUTING_CHANGE` to a different address),
  TV standby (`REPORT_POWER_STATUS` `pwr-state: standby`) or losing the CEC
  physical address (`PA: f.f.f.f`) terminates the display/player and cleanly
  stops the bridge.
- Closing the display window also ends that session and stops the bridge until
  the TV selects the Pi input again.
- Starting the watcher stops any bridge service left running from boot so it
  cannot stream before the first TV event. If the watcher restarts while the TV
  is already showing the Pi, select the Pi input again to trigger a new session.

Install and start the watcher as a systemd user service. `tv install` disables
the bridge unit's boot auto-start so only the watcher starts at boot/login;
`tv start` enables and starts the watcher:

```sh
uv run --extra media tuya-rtsp-bridge tv install
uv run --extra media tuya-rtsp-bridge tv start
uv run --extra media tuya-rtsp-bridge tv status
```

Use `tv install --fullscreen` or pass `--layout`, `--device`,
`--physical-address`, `--osd-name` and `--startup-timeout` if needed; installed
options are saved in the watcher unit. `tv install` prints the exact `setcap`
and `loginctl enable-linger` commands when needed. With lingering enabled the
watcher starts at boot without login; without it, it starts at the next user
login. It finds the `labwc` Wayland socket under `/run/user/<uid>` when
launching the display, so the graphical session must be available.

Watcher output uses private files next to the bridge logs:
`$XDG_STATE_HOME/tuya-rtsp-bridge/<key>/tv-stdout.log` and `tv-stderr.log`
(default `~/.local/state/tuya-rtsp-bridge/<key>/`). `tv status` prints the exact
folder plus the current bridge state and RTC download counters. Useful checks:

```sh
tail -n 100 ~/.local/state/tuya-rtsp-bridge/*/tv-stderr.log
uv run --extra media tuya-rtsp-bridge tv status
uv run --extra media tuya-rtsp-bridge tv stop      # stops watcher, display and bridge
uv run --extra media tuya-rtsp-bridge tv uninstall # removes watcher; keeps bridge unit/data
```

`tv stop` stops the watcher service and its active display/bridge session while
leaving boot auto-start installed. `tv uninstall` stops and disables the
watcher, removes its unit and generated logs, and preserves the bridge service
unit, saved accounts and camera cache. For an always-on setup without CEC, keep
using `service start` as described above instead of `tv`.

## 9. Recovery from failures

- **Network loss or camera power loss:** the bridge reconnects automatically
  using fresh Tuya configuration, MQTT credentials and a new WebRTC session. It
  retains the RTSP listener and clients; retry delays grow roughly 1, 2, 4, 8,
  16 then at most 30 seconds, resetting after 60 seconds of healthy video.
- **Bridge process crash:** systemd restarts unsuccessful exits after 30 seconds
  (`Restart=on-failure`, `RestartSec=30`). A clean stop does not restart.
- **Raspberry Pi reboot/power loss:** with the service enabled by `service
  start` and lingering enabled by `loginctl enable-linger`, the user service
  starts at boot without login. If the network or camera is not ready yet, the
  bridge retries.
- **Display interruption:** the display player retries interrupted playback,
  including a clean RTSP end-of-file caused by a bridge viewer reset; closing
  the player window stops it. It is a separate manual command and is not
  started at boot.
- **Local WebRTC queue overflow:** if a camera burst fills a bounded local
  callback or media queue, `camera_reconnecting` reports
  `callback_queue_overflow` or `peer_queue_overflow`; the bridge replaces that
  WebRTC attempt inside the same process and keeps the RTSP listener. Repeated
  occurrences under load should be investigated with `vcgencmd get_throttled`
  and system load/CPU temperature.
- **Persistent errors:** Tuya access rejection, invalid configuration,
  incompatible formats and other native pipeline failures stop internal
  recovery. Under systemd the process may be retried every 30 seconds until the
  underlying problem is corrected; check the logs and run
  `auth refresh REGION EMAIL` if access was rejected.

No proactive ten-minute restart, undocumented heartbeat or credential
persistence was added. The roughly ten-minute upstream cutoff remains
unresolved; automatic recovery handles supported failures.

## 10. Test checklist

Run these only after baseline playback works. Keep the bridge terminal visible
or the service running, and confirm moving video, advancing camera timestamp
and audio return after each test:

1. Disconnect and restore the Pi's network connection.
2. Power the camera off for about 30 seconds, then turn it back on.
3. Stop the bridge with Ctrl+C (or `service stop`), start it again, and reopen
   the same printed URL if the player does not reconnect automatically.
4. With the systemd service: close the starting terminal, reboot the Pi without
   logging in and confirm the bridge starts and serves the camera.
5. Run `service uninstall` and confirm the unit and generated logs are removed
   while saved accounts, camera cache and project files remain.

Record the Pi model, OS release, GStreamer version, Python version, test
duration and observed result. A successful short test is not evidence of
24-hour stability or automatic boot startup.

## 11. Limitations and validation status

- **Validated:** Raspberry Pi 5, Raspberry Pi OS 64-bit / Debian Trixie ARM64;
  media dependency check passed with Python 3.12.16, PyGObject 3.58.1 and
  GStreamer 1.26.2. `doctor` reported all 20 required media plugins available
  and successfully created the WebRTC and RTSP objects.
- **Validated display on the Pi:** Linux `mpv` backend with
  `--layout source --hwdecode` played the camera HD feed smoothly at roughly
  4–5% `mpv` CPU, around 68–75°C and `throttled=0x0` with adequate power.
  Automatic display retry was also observed recovering after a `video_stall`
  followed by `stream_unavailable`; a later run remained stable until closed.
  The display now also classifies `mpv`'s clean end-of-file after a bridge
  `rtsp_viewers_reset` as retryable while keeping a deliberate window close as
  exit; unit tests pass and Pi validation is pending.
- **Heavier `--layout three` on the test Pi:** `mpv` used about 17% CPU and
  temperatures reached ~80°C under load; with movement/fullscreen the test Pi's
  supply triggered kernel `Undervoltage detected!` messages and a crash/reboot.
  Use an official 27 W (5 V/5 A) supply and active cooling before relying on
  `three`; `source --hwdecode` is the recommended Pi mode.
- **Implemented, not yet validated on a Pi:** Linux systemd user-service
  installation, start/stop/status/uninstall and private log files. The adapter
  has mocked unit-test coverage, but real Pi installation, lingering, boot
  startup and playback through the service remain unverified.
- **Implemented, not yet validated on a Pi:** HDMI-CEC TV watcher
  (`tv watch`, `tv install/start/status/stop/uninstall`) that starts the bridge
  and `display --layout source --hwdecode` on `ROUTING_CHANGE` to `1.0.0.0`
  and stops on another input, standby or `PA: f.f.f.f`. Unit tests cover CEC
  parsing, lifecycle, unit generation and CLI wiring; real Pi `CAP_NET_ADMIN`
  setcap, TV input/standby transitions, Wayland display launch and boot
  behavior remain unverified.
- **Implemented, not yet validated on a Pi:** WebRTC native teardown hardening
  for GStreamer 1.26.2 reconnect crashes. It sinks floating WebRTC transport
  objects before Python wraps them and asks libnice to prune TURN refreshes
  before releasing the pipeline. Local unit tests and native repeated-cleanup
  probes (including TURN-configured peers) pass; the earlier Pi deterministic
  teardown deployment still crashed, so steady runtime on the Pi remains to be
  confirmed.
- **Not yet validated on the Pi:** local audio output, systemd service
  start/stop and logs, boot startup, host reboot recovery, downstream bridge
  outage recovery through the service, HDMI-CEC on-demand sessions and 24-hour
  stability.

Treat the successful `doctor` result as confirmation of the native media
environment only, not as proof that every camera or deployment scenario works.
Update the remaining validation items only with results actually observed on
the target Pi.

## 12. Stop

Stop the display/player first, then stop the foreground bridge with Ctrl+C. If
you installed the background service, use `service stop` or `service uninstall`
instead of Ctrl+C. If you installed the HDMI-CEC watcher, use `tv stop` or
`tv uninstall`; stopping the watcher also stops its active display and bridge
session. The bridge's `service` commands support the macOS LaunchAgent workflow
and the Linux systemd user service; systemd is Linux-only and does not
configure the display player outside the optional `tv` watcher.

## 13. Back to the main README

- [Main README](../README.md)
- [macOS guide](macos.md)
- [Third-party notices](../THIRD_PARTY_NOTICES.md)
