# How it works

This guide describes the bridge internals: the media pipeline, automatic
recovery, traffic counters and the project layout.

[Back to the main README](../README.md) · [Usage guide](usage.md)

## Overview

Tuya cameras expose live media through Tuya cloud configuration, MQTT/WebRTC
signaling and a WebRTC peer connection. This project receives that media and
serves it locally as RTSP, keeping the working HEVC video compressed and
forwarding camera audio without re-encoding. Around that core it adds automatic
upstream reconnection, a local three-view display, status/stop control and
background service support.

## Media pipeline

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
8. Serve the media through the local RTSP listener to VLC or another RTSP
   client.

Supported media details:

- **HD HEVC/H.265 video** over RTSP, kept compressed without production video
  transcoding.
- **Camera audio**:
  - Tuya PCM codec `101` → L16, payload `97`, 8 kHz mono, with 16-bit PCM byte
    swapping to network byte order.
  - PCMU codec `105` → payload `0`; PCMA codec `106` → payload `8`.
- Audio uses GStreamer `rtppassthroughpay` to preserve the camera RTP
  timestamps, sequence numbers and sample data.
- RTSP over **TCP and UDP**, with one shared upstream camera connection serving
  its RTSP viewers.
- One selected HEVC camera/resolution per bridge process; the base path and
  selected resolution alias are mounted.

## Automatic recovery

When an upstream failure is supported, the bridge cleans up that attempt,
fetches fresh configuration and starts a new WebRTC session with the saved
login. RTSP viewers keep their listener and media pipeline; RTP continuity is
maintained across the replacement.

- Retry delays grow roughly 1, 2, 4, 8, 16 then at most 30 seconds with jitter;
  60 seconds of healthy video resets the backoff.
- Local WebRTC callback and media queues are bounded and enlarged (512 events)
  to absorb bursts. If one still overflows, the bridge logs
  `callback_queue_overflow` or `peer_queue_overflow` and reconnects inside the
  running process instead of exiting.
- The display retries interrupted playback, including when the bridge resets
  RTSP viewers, while a deliberately closed player window still stops it.
- Tuya access/MQTT rejection, invalid configuration, incompatible formats,
  other native pipeline failures, RTSP failure and failed cleanup stop
  recovery. Access rejection stops with instructions to check access and
  refresh the account if needed.
- Background services also restart unsuccessful process exits after about 30
  seconds; persistent authentication or configuration errors keep failing until
  corrected. A clean stop does not trigger another attempt.

Native WebRTC teardown closes the data channel, disconnects handlers, stops the
pipeline and releases WebRTC/GStreamer wrappers on the GLib worker before it
stops. It also sinks floating WebRTC transport objects without creating
PyGObject wrappers and asks libnice to prune live TURN refreshes before
releasing the pipeline.

## Traffic counters

`rtsp status`, `service status` and `tv status` report the current bridge
session's RTC media download: total bytes received from the camera since the
bridge process started streaming, split into video and audio, plus average
download rate. This is the camera-stream downlink consumed by the bridge (the
camera uploads those bytes); local RTSP delivery to viewers is not counted.
Counters reset when the bridge process stops or restarts; no persistent
cross-session totals are kept.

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
│   ├── usage.md
│   ├── how-it-works.md
│   ├── tv.md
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
| `display/` | Local `mpv` (Linux) / `ffplay` (macOS) player, persistent `mpv` IPC loading/error OSD across retries, actual-frame progress monitoring and display retry policy. |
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

See the [TV on-demand guide](tv.md#how-it-works) for the HDMI-CEC watcher flow
and the [development plan](../DEVELOPMENT_PLAN.md) for current validation
status and pending work.
