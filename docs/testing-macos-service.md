# Mac background bridge: quick testing guide

The bridge runs through macOS `launchd` using your existing account. No new user
is created. It starts after login and restarts unsuccessful exits. Keep the Mac
awake and logged in; open the video display separately.

## Setup

On another Mac, follow [native dependency setup](../README.md#setup-on-macos)
and [account setup](../README.md#account-setup-and-camera-discovery) first.
Install FFmpeg for the display (`brew install ffmpeg`). From the repository:

```sh
uv sync --locked --extra media
uv run --extra media tuya-rtsp-bridge doctor
uv run --extra media tuya-rtsp-bridge service install
uv run tuya-rtsp-bridge service start
uv run tuya-rtsp-bridge service status
```

Verify foreground HD playback first, then stop it with Ctrl+C before starting
the service. Do not use Ctrl+Z. Use the same `--data-dir` for every command;
default storage is `.tuya-data` relative to the working directory.

## Commands

Prefix each command below with `uv run tuya-rtsp-bridge`:

| Command | What it does |
|---|---|
| `service install` | Save login-startup configuration; do not start now |
| `service start` | Start/resume the background bridge |
| `service status` | Show installed/loaded state plus bridge status |
| `rtsp status` | Show only bridge connection state, uptime, attempt and URLs |
| `service stop` | Stop and unload; it can start again at next login |
| `rtsp stop` | Stop only the bridge process; keep service configuration |
| `service uninstall` | Stop and remove automatic startup and generated logs |

`Loaded: yes` means launchd has the job registered, not necessarily that video
is arriving. Wait for `Bridge: streaming`. Both status commands inspect the same
bridge; `rtsp status` also works when you started it in an open terminal.

Open the display in another terminal:

```sh
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --fullscreen
```

Replace `<printed-HD-URL>` with the URL from status. Keep the display terminal
open; close only the terminal used to start the background bridge.

## Test checklist

Confirm moving video, an advancing camera timestamp and sound after each test:

- Close the service-start terminal: playback continues.
- Run `service stop`, then `service start`: display reconnects.
- Turn Wi-Fi off for 30 seconds, then restore it: playback recovers.
- Unplug the camera for 30 seconds, then reconnect it: playback recovers.
- Log out/in after saving other work: bridge starts; open the display manually.
- Leave playback running for 24 hours: reconnects recover without intervention.

Optional crash test: replace `<service-label>` with the label from status.

```sh
launchctl kill SIGKILL "gui/$(id -u)/<service-label>"
```

Target only this job. Check that a new uptime appears and playback recovers.

## Stop and clean uninstall

```sh
uv run tuya-rtsp-bridge service stop       # Stop until next login or manual start
uv run tuya-rtsp-bridge service uninstall  # Remove login startup and generated logs
```

Uninstall removes this service's plist, `stdout.log`, `stderr.log`, and empty
app-owned log folders. Save logs first if needed. It preserves `.tuya-data`,
the project/environment, other service instances and user-created files. Shared
temporary bridge-control lock files remain for safe foreground/background
coordination; this is a service uninstall, not a wipe of the application.

After uninstall, status should show `Installed: no` and `Loaded: no`; bridge
should be stopped unless you separately started a foreground instance.

Logs are under `~/Library/Logs/tuya-rtsp-bridge/<data-directory-key>/`; rotation
is not configured. If startup fails, check these locally and run doctor. After
moving the checkout or data directory, uninstall/reinstall. Review macOS folder
permission errors locally; do not share credentials or full private logs.

## Results recorded on 2026-11-10

Passed on the current Mac: doctor (20 plugins), valid/private configuration,
install without activation, background streaming, clean stop/start, and targeted
crash recovery (about 4.1 seconds; one listener). A null-output check decoded 92
video frames with audio selected; native messages mean this is not proof of
error-free or synchronized visible/audible playback. Existing regressions:
521 passed, 1 expected skip. New uninstall cleanup is checked with temporary
fixtures; the running real service has not been uninstalled.

Pending user checks: display video/audio, terminal closure while watching,
login startup, background outages and 24-hour stability. Earlier foreground
outage acceptance is separate evidence. The service is left running.
