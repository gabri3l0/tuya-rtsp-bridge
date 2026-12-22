# Raspberry Pi: quick testing guide

This guide is for a **manual, foreground test** of the Tuya RTSP bridge on a
Raspberry Pi, followed by an optional **systemd user service** for running the
bridge in the background. The foreground test does not install a service or
configure automatic startup. The native media dependency check has been
completed successfully on a Raspberry Pi 5 running Raspberry Pi OS 64-bit
(Debian Trixie, ARM64). Camera streaming, the systemd service and long-running
deployment still need separate validation.

## Requirements

- Raspberry Pi 4 or 5; use Raspberry Pi OS **64-bit** (Debian-based).
- Network access from the Pi to the internet and to the Tuya camera.
- Python 3.12 or newer, managed below with `uv`.
- A working Tuya account and camera already configured, or access to complete
  the account setup in the main [README](../README.md#account-setup-and-camera-discovery).
- For visible playback, a desktop session and audio output connected to the Pi.
  A headless Pi can still run the bridge and be tested with another RTSP client.

A 1 GB microSD card is not a practical target for a full Raspberry Pi OS
installation plus this development checkout. Use a suitably sized card or USB
storage, and leave free space for the OS, Python environment and logs.

## 1. Prepare Raspberry Pi OS

Install Raspberry Pi OS 64-bit and complete its first-boot setup. Enable SSH
using Raspberry Pi configuration or the OS imaging settings if you plan to
administer the Pi remotely.

Connect to the Pi:

```sh
ssh <username>@<raspberry-pi-hostname-or-ip>
```

Update the system:

```sh
sudo apt update
sudo apt full-upgrade -y
sudo reboot
```

Reconnect over SSH after it restarts.

## 2. Install system dependencies

Install Git, build tools, GObject introspection, and the GStreamer runtime,
plugins, WebRTC and RTSP server introspection bindings used by the media extra:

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

On older Debian-based images, the GObject introspection development package
may be named `libgirepository1.0-dev` instead of
`libgirepository-2.0-dev`. Use the package name available for the installed
OS release.

**Important:** `webrtcbin` and the RTSP server bindings are separate
components. Installing the WebRTC plugin alone does not provide the
`GstRtspServer` introspection namespace. On Debian Trixie, install
`gir1.2-gst-rtsp-server-1.0` explicitly.

Check that GStreamer and the required elements are available:

```sh
gst-inspect-1.0 --version
gst-inspect-1.0 rtspsrc
gst-inspect-1.0 rtph265depay
gst-inspect-1.0 webrtcbin
```

If a required element is missing, resolve the system GStreamer package/plugin
installation before continuing. Do not assume that installing the Python
package alone supplies native GStreamer libraries.

## 3. Install uv and clone the repository

Install `uv` using its official installer, then open a new shell if needed:

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Clone the private repository using your GitHub SSH key. If the key has not
been added to your GitHub account, follow GitHub's SSH-key setup instructions
first.

```sh
ssh -T git@github.com
git clone git@github.com:gabri3l0/tuya-rtsp-bridge.git
cd tuya-rtsp-bridge
git switch docs/raspberry-pi-quick-testing-guide
```

If you already cloned the repository, update your remote refs and switch to
the testing branch:

```sh
git fetch origin
git switch docs/raspberry-pi-quick-testing-guide
```

## 4. Set up and check the bridge

The project requires Python 3.12 or newer. Let `uv` install a compatible
interpreter and synchronize the locked dependencies, including the media
extra:

```sh
uv python install 3.12
uv sync --locked --extra media
uv run --extra media tuya-rtsp-bridge --help
uv run --extra media tuya-rtsp-bridge doctor
```

A successful media check should report the Python, PyGObject and GStreamer
versions, confirm that all required media plugins are available, and finish
with:

```text
All 20 required media plugins are available.
WebRTC and RTSP objects created successfully.
No camera connections or network listeners were started.
```

The final line is expected: `doctor` checks dependencies and creates the
media objects, but it does not connect to a camera or start an RTSP listener.

If the doctor reports `Namespace GstRtspServer not available`, install the
missing system binding:

```sh
sudo apt install -y gir1.2-gst-rtsp-server-1.0 gstreamer1.0-rtsp
```

Then rerun:

```sh
uv sync --locked --extra media
uv run --extra media tuya-rtsp-bridge doctor
```

Use the main README's [account setup and camera discovery](../README.md#account-setup-and-camera-discovery)
instructions to add/select your Tuya account and refresh the camera list.
Do not copy session files or credentials into the repository or share them.

## 5. Start an RTSP stream

Start the HD stream in the foreground:

```sh
uv run --extra media tuya-rtsp-bridge rtsp start
```

Follow the CLI prompts and select the intended camera if required. Keep this
terminal open. Copy the exact RTSP URL printed by the command; the camera path
is specific to the selected camera, so do not substitute a guessed URL.

In another terminal on the Pi, check the bridge:

```sh
cd tuya-rtsp-bridge
uv run --extra media tuya-rtsp-bridge rtsp status
```

## 6. Test playback

On a Pi with a graphical desktop and audio output, open the display using the
exact URL printed by `rtsp start`:

```sh
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --fullscreen
```

Replace the placeholder, including its angle brackets, with the printed URL.
The display command uses `ffplay`; install FFmpeg if it is not already present:

```sh
sudo apt install -y ffmpeg
ffplay -version
```

For a headless Pi, test the RTSP URL from another computer using VLC or another
RTSP client on the same reachable network. This separates bridge operation
from local display/audio output.

Confirm all of the following:

- The bridge reports that streaming has started.
- The RTSP client shows moving video, not just a connected/black screen.
- The camera's embedded timestamp advances.
- Camera audio is audible when testing with a player that supports the stream.
- `rtsp status` reports the expected running state and URL.

## 7. Basic recovery checks

Run these only after baseline playback works. Keep the bridge terminal visible
and confirm playback returns after each test:

1. Disconnect and restore the Pi's network connection.
2. Power the camera off for about 30 seconds, then turn it back on.
3. Stop the bridge with Ctrl+C, start it again, and reopen the same printed URL
   if the player does not reconnect automatically.

Record the Pi model, OS release, GStreamer version, Python version, test
duration and observed result. A successful short test is not evidence of
24-hour stability or automatic boot startup through the systemd service.

## 8. Run the bridge in the background

After foreground playback works, stop it with Ctrl+C and install the bridge as
a systemd **user** service. The service runs the HD bridge only; the display
player is still opened separately. From the repository on the Pi:

```sh
uv run --extra media tuya-rtsp-bridge service install
sudo loginctl enable-linger "$USER"
uv run --extra media tuya-rtsp-bridge service start
uv run --extra media tuya-rtsp-bridge service status
```

`service install` saves the unit and creates private log files but does not
start the bridge. `sudo loginctl enable-linger "$USER"` lets the user service
start at boot without a logged-in session; without lingering it starts at the
next login. `service start` enables and starts the bridge, and `service status`
shows whether it is installed, enabled, active, the lingering state, the log
folder and the current bridge URLs.

The service uses the same `--data-dir` as the install command. If the camera
selection or options are ambiguous, pass them to `service install` as with
`rtsp start`, for example:

```sh
uv run --extra media tuya-rtsp-bridge service install --port 8555
```

Logs are written to private `stdout.log` and `stderr.log` files under
`$XDG_STATE_HOME/tuya-rtsp-bridge/<data-directory-key>/` (default
`~/.local/state/tuya-rtsp-bridge/<data-directory-key>/`). `service status`
prints the exact log folder. Log rotation is not configured yet.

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
The bridge still needs the same RTSP URL in the display or another player.

Confirm the service works in the background: close the terminal that ran
`service start`, check moving video, camera timestamp and audio, reboot the Pi
and confirm the bridge returns without opening a terminal (with lingering
enabled), then repeat the network/camera recovery checks from section 7.

## Stop

Stop the display/player first, then stop the foreground bridge with Ctrl+C. If
you installed the background service, use `service stop` or `service uninstall`
instead of Ctrl+C. The bridge's `service` commands support the macOS LaunchAgent
workflow and the Linux systemd user service; systemd is Linux-only and does not
configure the display player.

## Current validation status

- **Validated:** Raspberry Pi 5, Raspberry Pi OS 64-bit / Debian Trixie ARM64;
  media dependency check passed with Python 3.12.16, PyGObject 3.58.1 and
  GStreamer 1.26.2. The doctor reported all 20 required media plugins
  available and successfully created the WebRTC and RTSP objects.
- **Implemented, not yet validated on a Pi:** Linux systemd user service
  installation, start/stop/status/uninstall and private log files. The adapter
  has mocked unit-test coverage, but real Pi installation, lingering, boot
  startup and playback through the service remain unverified.
- **Not yet validated by that check:** actual Tuya camera connection and RTSP
  playback, hardware decoding, local audio output, network/camera outage
  recovery, long-duration stability and host reboot startup.

Treat the successful doctor result as confirmation of the native media
environment only, not as proof that every camera or deployment scenario works.
Update the remaining validation items only with results actually observed on
the target Pi.
