# Tuya RTSP Bridge

A Python bridge that connects a Tuya camera to a local RTSP endpoint so VLC,
mpv, ffplay, Home Assistant or another RTSP client can play its live video and
audio.
It is an independent rebuild of
[Tuya IPC Terminal](https://github.com/seydx/tuya-ipc-terminal), based on the
working `fix/rtsp-audio` branch of
[the reference fork](https://github.com/gabri3l0/tuya-ipc-terminal).

## Purpose

Tuya cameras expose live media through Tuya cloud configuration, MQTT/WebRTC
signaling and a WebRTC peer connection. This project receives that media and
serves it locally as RTSP, keeping the working HEVC video compressed and
forwarding the camera audio without re-encoding. It also adds automatic
upstream reconnection, a local three-view display, status/stop control and
background service support.

## Supported platforms

| Platform | Status | Setup guide |
|---|---|---|
| macOS | Working camera playback, display and LaunchAgent background service tested on Apple Silicon. | [macOS guide](docs/macos.md) |
| Raspberry Pi / Linux | Camera HD playback and local `mpv` display validated on Raspberry Pi 5 (64-bit Raspberry Pi OS); systemd service needs real Pi validation. | [Raspberry Pi/Linux guide](docs/raspberry-pi.md) |

Windows is not supported. Native media dependencies are installed through
Homebrew on macOS and the system package manager on Linux; `uv` manages the
Python environment.

## What is supported

### Video and audio

- **HD HEVC/H.265 video** over RTSP, kept compressed without production video
  transcoding.
- **Camera audio**:
  - Tuya PCM codec `101` → L16, payload `97`, 8 kHz mono, with 16-bit PCM byte
    swapping to network byte order.
  - PCMU codec `105` → payload `0`; PCMA codec `106` → payload `8`.
- Audio uses GStreamer `rtppassthroughpay` to preserve the camera RTP timestamps,
  sequence numbers and sample data.
- RTSP over **TCP and UDP**, with one shared upstream camera connection serving
  its RTSP viewers.

### Camera and account support

- QR and password login, session test/refresh/remove, and local account storage.
- Owned and shared camera discovery, capability caching, camera list/info and
  unique RTSP paths.
- Explicit import of existing Go `.tuya-data` account/camera data.
- One selected HEVC camera/resolution per bridge process; the base path and
  selected resolution alias are mounted.

### Usage modes

- **Foreground terminal**: `rtsp start` for debugging with logs visible in the
  terminal, plus `rtsp status`/`rtsp stop` from another terminal.
- **Background service**: macOS LaunchAgent or Linux systemd user service for
  an always-on bridge, with private log files and automatic process restart.
- **On-demand TV startup (Linux)**: a systemd user watcher reads HDMI-CEC
  input-selection events and starts the bridge plus local display only while
  the TV shows the Raspberry Pi input, then stops both when another input or
  standby is selected.
- **Local display**: `display` opens one camera in a 1280×720 player window
  with audio; Linux uses `mpv` with GPU OpenGL rendering and macOS uses
  `ffplay`. On Raspberry Pi, prefer `--layout source --hwdecode`: it shows the
  camera's original frame with minimal filters and hardware HEVC decoding
  (Raspberry Pi 5). The default `--layout three` rearranges views with software
  filters and needs more CPU/power; see the [Raspberry Pi guide](docs/raspberry-pi.md).
- **Automatic recovery**: supported upstream failures reconnect with fresh Tuya
  configuration, MQTT credentials and WebRTC session while retaining the RTSP
  listener. Local WebRTC callback and media queues are bounded and enlarged
  (512 events) to absorb bursts; if one still overflows, the bridge reconnects
  inside the running process instead of exiting. The display also retries
  interrupted playback, including when the bridge resets RTSP viewers, while a
  deliberately closed player window still stops it.

### Limitations and not supported

- H.264 and SD camera streams are **paused** (the experimental work is saved in
  stash `39743d8`); the baseline SD stream uses H.264 and is not supported.
- Multiple physical cameras are not managed by one bridge process; run one
  process per selected camera.
- Viewer-idle session shutdown is optional and not implemented; the bridge keeps
  the camera connection while running.
- Two-way audio/speaker control is not implemented.
- No PTZ, recording, playback, ONVIF, web UI or offline-only operation.
- RTSP authentication is not implemented; default binding is loopback only.
- The bridge still depends on Tuya cloud access for account, configuration and
  signaling.
- A roughly ten-minute upstream media cutoff has been observed; automatic
  recovery handles supported failures, but the original cause remains
  unresolved.
- The display is a separate manual command unless the optional Linux HDMI-CEC
  TV watcher is installed; the always-on background service does not start it.

## How it works

```mermaid
flowchart TD
    Camera[Tuya camera]
    Cloud[Tuya cloud: HTTP config and MQTT signaling]
    Bridge[tuya-rtsp-bridge]
    Peer[WebRTC peer and HEVC fmp4Stream data channel]
    Split[RTP packets split by SSRC]
    Video[Video: GStreamer HEVC depay/pay]
    Audio[Audio: PCM swap / payload normalize / direct RTP passthrough]
    RTSP[Local RTSP server]
    Player[VLC / mpv or ffplay display / Home Assistant]

    Cloud <-->|HTTPS config, MQTT signaling| Bridge
    Camera <-->|WebRTC media| Peer
    Bridge <-->|offer, answer, candidates, controls| Peer
    Peer --> Split
    Split --> Video
    Split --> Audio
    Video --> RTSP
    Audio --> RTSP
    RTSP -->|RTP over TCP or UDP| Player
    Bridge -.->|automatic recovery on upstream failure| Peer
```

1. Load the selected cached camera and saved account session.
2. Request fresh camera configuration and temporary MQTT credentials from Tuya.
3. Connect to Tuya MQTT over TLS/WebSockets and exchange WebRTC signaling.
4. Establish WebRTC and complete the HEVC `fmp4Stream` data-channel handshake.
5. Receive RTP packets and separate video/audio by SSRC.
6. Normalize audio payload types and PCM byte order, then forward audio RTP
   directly through `rtppassthroughpay`.
7. Feed compressed H.265 video through GStreamer RTP depay/pay.
8. Serve the media through the local RTSP listener to VLC or another RTSP client.

When an upstream failure is supported, the bridge cleans up that attempt,
fetches fresh configuration and starts a new WebRTC session with the saved
login. RTSP viewers keep their listener and media pipeline; RTP continuity is
maintained across the replacement. Tuya access rejection stops recovery with
instructions to check access and refresh the account if needed.

## Project structure

```text
tuya-rtsp-bridge/
├── README.md
├── THIRD_PARTY_NOTICES.md
├── LICENSE
├── DEVELOPMENT_PLAN.md
├── AGENTS.md
├── pyproject.toml
├── uv.lock
├── .python-version
├── docs/
│   ├── macos.md
│   └── raspberry-pi.md
├── src/
│   └── tuya_rtsp_bridge/
│       ├── __init__.py
│       ├── __main__.py
│       ├── logging.py
│       ├── cli/
│       │   ├── main.py
│       │   ├── auth.py
│       │   ├── cameras.py
│       │   ├── rtsp.py
│       │   ├── display.py
│       │   ├── service.py
│       │   └── tv.py
│       ├── auth/
│       │   ├── qr_auth.py
│       │   ├── password_auth.py
│       │   └── sessions.py
│       ├── cloud/
│       │   ├── tuya_http.py
│       │   ├── cookies.py
│       │   └── regions.py
│       ├── cameras/
│       │   ├── discovery.py
│       │   ├── camera_config.py
│       │   └── camera_paths.py
│       ├── data/
│       │   ├── storage.py
│       │   └── importer.py
│       ├── signaling/
│       │   ├── mqtt_config.py
│       │   ├── mqtt_transport.py
│       │   ├── messages.py
│       │   └── session_diagnostics.py
│       ├── media/
│       │   ├── audio.py
│       │   ├── video.py
│       │   ├── formats.py
│       │   ├── rtp.py
│       │   ├── continuity.py
│       │   └── webrtc/
│       │       ├── webrtc_peer.py
│       │       ├── native_teardown.py
│       │       ├── webrtc_signaling.py
│       │       ├── hevc_channel.py
│       │       └── route_diagnostics.py
│       ├── streaming/
│       │   ├── camera_stream.py
│       │   ├── rtsp_server.py
│       │   ├── recovery.py
│       │   └── stream_diagnostics.py
│       ├── display/
│       │   ├── player.py
│       │   └── recovery.py
│       └── runtime/
│           ├── bridge_control.py
│           ├── diagnostics.py
│           ├── gst_runtime.py
│           ├── native_libraries.py
│           ├── mac_service.py
│           ├── linux_service.py
│           ├── tv_service.py
│           └── tv_session.py
└── tests/
    ├── test_*.py
    └── native_*_probe.py
```

### Module responsibilities

| Package / module | Responsibility |
|---|---|
| `cli/` | Click command-line entry points: `main`, `auth`, `cameras`, `rtsp`, `display`, `service` and `tv`. |
| `auth/` | QR and password login, session validation, explicit refresh and account removal. |
| `cloud/` | Tuya regional endpoints, HTTPX requests, cookie handling and region metadata. |
| `cameras/` | Owned/shared camera discovery, capability and WebRTC configuration parsing, and collision-safe RTSP paths. |
| `data/` | Private account/camera storage with atomic writes and explicit Go-data import. |
| `signaling/` | Temporary MQTT configuration, Paho WSS transport, offer/answer/candidate/control messages and safe session diagnostics. |
| `media/audio.py` | Audio codec mappings, PCM byte-order conversion and direct audio RTP pipeline fragment. |
| `media/video.py` | HEVC video selection, compressed RTSP pipeline fragment and parameter-packet caching. |
| `media/formats.py` | Combined audio/video format selection for the selected resolution. |
| `media/rtp.py` | RTP parsing, SSRC routing, payload-type normalization and packet delivery. |
| `media/continuity.py` | RTP sequence/timestamp continuity across upstream replacement. |
| `media/webrtc/` | WebRTC peer and signaling adapter, raw GObject ownership/libnice teardown helpers, HEVC `fmp4Stream` handshake and selected-route diagnostics. |
| `streaming/camera_stream.py` | Saved-camera selection, fresh upstream preparation/ownership and relay orchestration. |
| `streaming/rtsp_server.py` | RTSP listener, shared media pipelines, viewer queues and queue-overflow reset behavior. |
| `streaming/recovery.py` | Retry classification, backoff, RTSP failure monitoring and recovery decisions. |
| `streaming/stream_diagnostics.py` | Periodic and terminal stream health summaries. |
| `display/` | Local `mpv` (Linux) / `ffplay` (macOS) player, actual-frame progress monitoring and display retry policy. |
| `runtime/bridge_control.py` | Private local status/stop socket and one-bridge-per-data-directory lock. |
| `runtime/diagnostics.py`, `gst_runtime.py`, `native_libraries.py` | Media dependency checks, GStreamer runtime access and native library discovery. |
| `runtime/mac_service.py`, `linux_service.py` | Background service adapters for macOS LaunchAgent and Linux systemd user units. |
| `runtime/tv_session.py`, `tv_service.py` | Linux HDMI-CEC input watcher, on-demand bridge/display lifecycle and its systemd user service. |
| `logging.py` | Structured JSON logging and secret redaction. |
| `tests/` | Unit, CLI, mocked protocol and opt-in native media/RTSP probe tests. |

For media work, start in `media/audio.py` for audio codecs/relay,
`media/video.py` for video depay/pay, `media/formats.py` for combined format
selection and `media/rtp.py` for shared packet routing. RTSP client handling and
queue limits live in `streaming/rtsp_server.py`; package initializers stay
minimal, so import the owning module directly.

## Quick start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and the
native dependencies for your platform first; see the platform guide below.

```sh
uv sync --locked --extra media
uv run --locked --extra media tuya-rtsp-bridge doctor
uv run tuya-rtsp-bridge auth add us-west you@example.com
uv run tuya-rtsp-bridge cameras refresh us-west you@example.com
uv run --extra media tuya-rtsp-bridge rtsp start
```

Replace the placeholder account with your own region and email. Open the
printed `/hd` URL in VLC or another RTSP client. The default listener is
`127.0.0.1:8554`; use `--host` for a LAN address, `--port` for another port and
`--user`/camera name when multiple cached cameras exist. Use the global
`--data-dir` option before the command group to select another private storage
folder.

### Main commands

| Command after `uv run tuya-rtsp-bridge` | Purpose |
|---|---|
| `doctor` | Check native media plugins and WebRTC/RTSP object creation. |
| `auth show-regions`, `auth list`, `auth add`, `auth test`, `auth refresh`, `auth remove` | Inspect and manage saved accounts and sessions. |
| `cameras refresh`, `cameras list`, `cameras info` | Discover and inspect cached cameras. |
| `rtsp start`, `rtsp status`, `rtsp stop` | Run the foreground bridge, inspect it or stop it through its private control socket. |
| `display '<printed-HD-URL>' [--fullscreen] [--layout three\|source] [--hwdecode]` | Open the local display (`mpv` on Linux, `ffplay` on macOS); `source` uses the original frame and minimal filters, `hwdecode` uses Linux hardware decoding. |
| `service install/start/status/stop/uninstall` | Manage the platform background bridge service. |
| `tv watch`, `tv install/start/status/stop/uninstall` | Linux HDMI-CEC watcher: start bridge/display on the TV's Pi input and stop when hidden. |
| `import-go SOURCE [--dry-run]` | Copy existing Go account/camera data into a private data folder. |

Local display commands differ by platform:

```sh
# Raspberry Pi / Linux (recommended; install mpv first)
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' \
  --layout source --hwdecode --fullscreen

# macOS (uses ffplay; default three-view layout)
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --fullscreen
```

Both `rtsp status` and `service status` also report the RTC media download:
total bytes received from the camera since the bridge process started
streaming, split into video and audio, plus the average download rate. This is the camera-stream
downlink consumed by the bridge (the camera uploads those bytes); local RTSP
delivery to viewers is not counted, and the counters reset when the bridge
restarts.

`--log-level DEBUG` before the command enables safe application DEBUG events.
See the platform guides for complete setup, service and troubleshooting steps.

### Platform guides

- [macOS setup, display and LaunchAgent service](docs/macos.md)
- [Raspberry Pi/Linux setup, display and systemd user service](docs/raspberry-pi.md)

## Foreground terminal vs background service

Use `rtsp start` in a terminal when debugging: it keeps logs visible, accepts
Ctrl+C for a clean stop and can be inspected or stopped from another terminal
with `rtsp status`/`rtsp stop`. Do not use Ctrl+Z; it suspends the process and
keeps the port occupied.

Use the background service when the bridge should stay running after closing
the terminal or after login/boot. Installation and activation are separate:

```sh
uv run --extra media tuya-rtsp-bridge service install
uv run --extra media tuya-rtsp-bridge service start
uv run --extra media tuya-rtsp-bridge service status
```

macOS uses a LaunchAgent; Raspberry Pi/Linux uses a systemd user service with
private `stdout.log`/`stderr.log` files. Platform-specific commands, logs,
lingering and acceptance checks are in the [macOS guide](docs/macos.md) and
[Raspberry Pi/Linux guide](docs/raspberry-pi.md). The display is still opened
separately on both platforms unless the Linux HDMI-CEC TV watcher is installed:
`tv install` disables the bridge's boot auto-start, `tv start` enables the
watcher itself, and the bridge starts only when the TV selects the Pi input.
See the [Raspberry Pi guide](docs/raspberry-pi.md#on-demand-tv-startup-with-hdmi-cec).

## Logs and troubleshooting

Application logs are JSON events on stderr; normal INFO output is intentionally
quiet.

### Saving and copying logs

A background service writes private `stdout.log` and `stderr.log` files; run
`service status` to print the exact log folder:

```sh
uv run --extra media tuya-rtsp-bridge service status
```

Default service log locations:

```sh
# Raspberry Pi / Linux
tail -n 200 ~/.local/state/tuya-rtsp-bridge/*/stderr.log

# macOS
tail -n 200 ~/Library/Logs/tuya-rtsp-bridge/*/stderr.log
```

Useful events can be filtered and copied to another machine:

```sh
grep -E 'camera_reconnecting|camera_stream_recovered|camera_stream_ended|callback_queue_overflow|peer_queue_overflow|rtsp_viewers_reset' \
  <service-log-dir>/stderr.log | tail -n 200

scp <user>@<host>:'<service-log-dir>/stderr.log' .
```

A foreground `display` does not save its events automatically. To keep its
terminal output in a private file:

```sh
# Raspberry Pi / Linux
umask 077
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' \
  --layout source --hwdecode 2>&1 | tee ~/display.log

# macOS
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
excludes raw signaling, credentials and account details; native/third-party
output is separate and should be reviewed before sharing. Do not post session
JSON, cookies, tokens, raw SDP/ICE, media recordings, real account details or
full computer paths. Use placeholders in shared logs. Log rotation is not
configured yet.

Background service logs are private files under the platform log directory;
the platform guides list their exact paths and how `service status` reports
them. Useful events include `camera_reconnecting`, `camera_stream_recovered`,
`camera_stream_ended`, `connection_failure`, `webrtc_route`,
`camera_packet_summary`, `rtsp_viewers_reset`, `callback_queue_overflow` and
`peer_queue_overflow`. Each `camera_reconnecting` event includes `category`,
`stage`, `error_type` and `retry_delay_seconds` so the failing phase can be
identified without raw signaling logs; an established camera staying silent on
MQTT is normal and is not recorded as a transport failure. Native pipeline
errors include only an allowlisted domain and numeric code, not arbitrary
native error text.

Supported upstream failures reconnect automatically with backoff of roughly
1, 2, 4, 8, 16 then at most 30 seconds; 60 seconds of healthy video resets the
backoff. Local WebRTC callback/media queue overflows
(`callback_queue_overflow`/`peer_queue_overflow`) are also recoverable: the
bridge keeps its RTSP listener and reconnects within the same process.
Access/MQTT rejection, invalid configuration, incompatible formats, other
native pipeline failures, RTSP failure and failed cleanup stop recovery.
Background services also restart unsuccessful process exits; persistent
authentication or configuration errors will keep failing until corrected.
See each platform guide for logs, service behavior and recovery checks.

## Validation status and pending work

- **macOS:** user-confirmed camera HD video/audio playback and cross-network
  viewing; display playback; recovery after Wi-Fi loss, camera power loss and
  bridge restart; LaunchAgent install, background streaming, clean stop/start
  and targeted crash recovery. Pending user confirmation: visible/audible
  display with the background service, terminal closure while watching, login
  startup and 24-hour stability.
- **Raspberry Pi 5:** `doctor` passed all 20 media plugins and created WebRTC/
  RTSP objects on Raspberry Pi OS 64-bit (Debian Trixie, ARM64) with Python
  3.12.16, PyGObject 3.58.1 and GStreamer 1.26.2. Camera HD playback and the
  Linux `mpv` display with `--layout source --hwdecode` were validated on the
  Pi (~4–5% CPU, ~68–75°C and `throttled=0x0` with adequate power); automatic
  display recovery was observed after a stream outage. The heavier default
  `--layout three` raised CPU and power use and exposed undervoltage on a
  marginal supply; use an official 27 W (5 V/5 A) Raspberry Pi 5 power supply
  and active cooling for it. The local WebRTC queue-overflow recovery fix and
  deterministic native peer teardown (closing the data channel and releasing
  WebRTC wrappers on the GLib worker before it stops) are unit-tested; the
  opt-in native repeated reconnect/GC probe also passes, but live Pi validation
  remains pending. The first Pi deployment of the deterministic teardown still
  exited with segmentation faults on GStreamer 1.26.2. The current local
  workaround sinks floating WebRTC transport objects without creating
  PyGObject wrappers, asks libnice to prune live TURN refreshes before
  releasing the pipeline, and passes local native cleanup probes (including
  TURN-configured repeats); it still needs deployment and observation on the
  Pi. The Linux HDMI-CEC TV watcher (`tv watch`/`tv install/start/status/stop/
  uninstall`) is implemented with mocked unit coverage; real Pi CEC/CAP_NET_ADMIN,
  display-on-input and boot/linger validation remain pending. Local audio
  confirmation, systemd service/linger, boot startup and 24-hour stability
  remain unverified on the Pi.
- **Known pending items:** H.264/SD compatibility, multiple cameras in one
  process, optional viewer-idle release, two-way audio, 24-hour soak tests and
  full Linux/Raspberry Pi acceptance.

## Documentation and links

### Guides

- [macOS guide](docs/macos.md)
- [Raspberry Pi/Linux guide](docs/raspberry-pi.md)

### Legal notices

- [Third-party notices and acknowledgements](THIRD_PARTY_NOTICES.md)
- [MIT license](LICENSE)

### Development notes

- [Development plan](DEVELOPMENT_PLAN.md)
- [Contributor and agent workflow](AGENTS.md)

## License

The project uses the [MIT license](LICENSE) and retains the original Tuya IPC
Terminal notices. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) records the
pinned reference, go2rtc provenance, acknowledgements and license notices.
Dependencies retain their own licenses. This is an independent project and
does not claim endorsement by Tuya, seydx or go2rtc.
