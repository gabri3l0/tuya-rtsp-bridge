# Raspberry Pi / Linux guide

This guide covers manual setup and foreground testing on a Raspberry Pi/Linux
machine, followed by the optional systemd user service for running the bridge
in the background. The display player remains a separate manual command.

[Back to the main README](../README.md)

## 1. Requirements

- Raspberry Pi 4 or 5; use Raspberry Pi OS **64-bit** (Debian-based).
- Network access from the Pi to the internet and to the Tuya camera.
- Python 3.12 or newer, managed with `uv`.
- A working Tuya account and camera, or access to complete account setup.
- For visible playback: a desktop session and audio output connected to the Pi.
  A headless Pi can still run the bridge and be tested with another RTSP client.
- A suitably sized microSD card or USB storage with free space for the OS,
  Python environment and logs.

The native media dependency check has been completed successfully on a
Raspberry Pi 5 running Raspberry Pi OS 64-bit (Debian Trixie, ARM64). Camera
streaming, the systemd service and long-running deployment still need separate
validation.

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
by `rtsp start`:

```sh
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --fullscreen
```

Replace the placeholder, including its angle brackets, with the printed URL.
On Linux the display command uses `mpv` with low-latency buffering and GPU
OpenGL output; install it if it is not present:

```sh
sudo apt install -y mpv
mpv --version
```

The display shows three views of the same stream on a 1280×720 canvas, plays
audio once and retries interrupted playback. Default `--fit fill` preserves
proportions and crops edges while keeping the top edge (camera timestamp);
`--fit contain` shows complete images with black padding. Omit `--fullscreen`
for a window; press F to toggle fullscreen. Close the window or press Ctrl+C to
stop the display without stopping the bridge.

On a Raspberry Pi, add `--layout source` to show the camera's original frame
(the three stacked views) without the split/scale/rearrangement filters. It
uses noticeably less CPU and is the lighter option for local viewing:

```sh
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --layout source
```

On Raspberry Pi 5, add `--hwdecode` to decode HEVC in hardware through Linux
DRM (`rpi-hevc-dec`, `/dev/video19`) instead of software decoding:

```sh
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --hwdecode
```

With `--layout source`, the `showinfo` progress monitor inspects DRM frames
directly without copying them to software, so hardware decoding and GPU
rendering stay efficient. The three-view layout downloads frames with
`hwdownload` before rearranging them. The existing `showinfo` progress monitor
and automatic recovery remain active in both layouts. `--hwdecode` can be
combined with `--layout source` or `--fit contain`:

```sh
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' \
  --layout source --hwdecode
```

Keep HDMI at 1080p and check that CPU use stays low and `vcgencmd get_throttled`
shows `0x0` after a fresh boot (historical bits may persist until reboot). If
hardware decode is unavailable, omit `--hwdecode` to use software decoding.

For a headless Pi, test the RTSP URL from another computer using VLC or another
RTSP client on the same reachable network. This separates bridge operation from
local display/audio output.

Confirm the baseline:

- The bridge reports streaming has started.
- The RTSP client shows moving video, not just a connected/black screen.
- The camera's embedded timestamp advances.
- Camera audio is audible when testing with a player that supports the stream.
- `rtsp status` reports the expected running state and URL.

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
is installed, enabled, active, the lingering state, the exact log folder and
the current bridge URLs.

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
prints the exact log folder. Log rotation is not configured yet.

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
- **Display interruption:** the display player retries interrupted playback;
  it is a separate manual command and is not started at boot.
- **Persistent errors:** Tuya access rejection, invalid configuration or
  incompatible formats stop internal recovery. Under systemd the process may be
  retried every 30 seconds until the underlying problem is corrected; check the
  logs and run `auth refresh REGION EMAIL` if access was rejected.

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
- **Implemented, not yet validated on a Pi:** Linux systemd user-service
  installation, start/stop/status/uninstall and private log files. The adapter
  has mocked unit-test coverage, but real Pi installation, lingering, boot
  startup and playback through the service remain unverified.
- **Not yet validated on the Pi:** actual Tuya camera connection and RTSP
  playback, hardware decoding, local audio output, network/camera outage
  recovery, long-duration stability and host reboot startup.

Treat the successful `doctor` result as confirmation of the native media
environment only, not as proof that every camera or deployment scenario works.
Update the remaining validation items only with results actually observed on
the target Pi.

## 12. Stop

Stop the display/player first, then stop the foreground bridge with Ctrl+C. If
you installed the background service, use `service stop` or `service uninstall`
instead of Ctrl+C. The bridge's `service` commands support the macOS LaunchAgent
workflow and the Linux systemd user service; systemd is Linux-only and does not
configure the display player.

## 13. Back to the main README

- [Main README](../README.md)
- [macOS guide](macos.md)
- [Third-party notices](../THIRD_PARTY_NOTICES.md)
