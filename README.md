# Tuya RTSP Bridge

A Python rebuild of [Tuya IPC Terminal](https://github.com/seydx/tuya-ipc-terminal),
based on the working `fix/rtsp-audio` branch of
[the reference fork](https://github.com/gabri3l0/tuya-ipc-terminal).
It connects a Tuya camera to a local RTSP endpoint for VLC or another RTSP client.

## Current checkpoint — migration stopped by user choice

**As of 2026-10-19, the user confirms HD video and camera audio work.**
The local development code checkpoint is **`937beb7` — Fix camera audio with direct RTP forwarding**.
The migration from `feature/migrate-go-to-python` was merged into `main` in
PR #1 (local merge commit `cc9c202`), preserving the original development history.
The tested camera sends HD H265/HEVC video and PCM16 mono audio at 8 kHz,
exposed over RTSP as H265 and L16/payload 97.

The user chose to stop feature development here because watching and listening
are the current goal. **Do not automatically implement the remaining migration
features.** This is a working playback checkpoint, not a claim that extended
stability, every camera, Linux, or full Go feature parity has been verified.

This README is the source of truth for the current working process, known issues,
and resume instructions. [MIGRATION_PLAN.md](MIGRATION_PLAN.md) retains the detailed
milestones, evidence and session history. [AGENTS.md](AGENTS.md) defines contributor
workflow. Historical entries describe earlier states; this checkpoint supersedes
old statements that baseline playback is still unverified.

## Code organization work

As of 2026-10-20, the user authorized a behavior-preserving restructuring on
`feature/organize-python-packages`, created from local `main` at `cc9c202`.
All three restructuring steps are complete. Existing modules now live in
responsibility packages, with separate audio, video, format-selection, and RTP
helpers. No further restructuring or feature work is pending under this plan.
The cross-network documentation updates are included with this restructuring.

The agreed sequence is:

1. Prepare the branch and record this checkpoint (complete).
2. Group existing modules into `cli`, `auth`, `cloud`, `cameras`, `data`,
   `signaling`, `media`, `streaming`, and `runtime` packages; update imports,
   tests, native probes, and the CLI entry point together (complete).
3. Separate audio/video helpers from shared RTP and RTSP code, preserving
   direct audio RTP forwarding and existing behavior (complete).

Keep functions and dictionaries, minimal package initializers, and lazy native
imports. Each step requires verification and review before the next `continue`.
The module table below describes the current package layout.
Feature migration remains stopped; commits and pushes require explicit requests.

Final restructuring verification: **438 tests passed, 1 expected skip** with native
tests enabled; Ruff lint/format, whitespace checks, and doctor (20 plugins) passed.
The wheel includes all 43 Python files and the updated CLI entry point. Packaged
CLI help works with native imports blocked. A pre/post extraction comparison
passed 1,384 selection, packet, and video-parameter-cache cases, with identical
RTSP pipeline strings for the selected formats. These checks do not replace a
fresh real-camera playback confirmation. The previous package-grouping step
also verified unchanged implementation syntax trees apart from imports and the
diagnostic worker module path.

## Startup burst fix

The startup fix on `fix/unkown-close-connection` addresses media-queue overflow
before a viewer connects. The bounded media handoff now waits for queue space;
reception drains up to 32 already-queued events at a time, and forwarding uses
one GLib handoff per batch. It does not wait for a batch to fill. Before any media
pipeline is configured, video parameters are cached under the existing lock
without native scheduling for every packet. Existing queue limits remain in
place; audio is preserved and direct RTP forwarding is unchanged.

Verification against the earlier code: **444 passed, 1 expected skip** with
native tests enabled, including full-queue handling, mixed 512-packet bursts,
packet preservation, cancellation, and batched audio delivery over RTSP TCP.
Ruff lint/format, doctor and whitespace checks passed; `uv.lock` is unchanged.
The user confirmed live startup works with the diagnostic changes also applied
(combined verification: 471 passed, 1 expected skip). Provided logs show packets
continuing before VLC connects and after its teardown, without queue overflow.
The roughly 53-second observation does not verify extended stability.

This user-requested commit contains only the startup fix, its tests and these
notes. Disconnect/route diagnostics are saved separately in stashes for restoration.
The separate ten-minute upstream disconnect remains unresolved, and automatic
reconnection is not implemented. No push was requested.

## Normal use with the saved camera

Run from the Python repository so the default `.tuya-data/` folder is found:

```sh
uv run --extra media tuya-rtsp-bridge rtsp start
```

When the server prints its endpoints, open the printed `/hd` URL in VLC. For a
camera assigned the example path `/Security_Camera`, the URLs are:

```text
rtsp://127.0.0.1:8554/Security_Camera
rtsp://127.0.0.1:8554/Security_Camera/hd
```

Use the path printed by your server. Keep the command running in the foreground.
**Ctrl+C stops it cleanly. Ctrl+Z suspends it**, freezes streaming and leaves its
port occupied. If suspended, run `fg` in that terminal, then press Ctrl+C.

You do not need to log in or discover the camera again for every launch. If the
connection fails, restarting the bridge may be necessary; automatic recovery is
not implemented yet. After changing media code, restart both the bridge and the
VLC stream so old connections and buffered audio are discarded.

With multiple cached cameras, select a camera by stored path, exact name or ID;
use `--user ACCOUNT_KEY` if account selection is ambiguous:

```sh
uv run --extra media tuya-rtsp-bridge rtsp start /Security_Camera --resolution hd
uv run --extra media tuya-rtsp-bridge rtsp start /Security_Camera --user ACCOUNT_KEY
```

Defaults are HD, loopback `127.0.0.1`, port `8554`, and a 30-second negotiation or
packet wait. `--port 8555` selects another port. `--host LAN_IP` can bind a local
LAN address for another client; RTSP authentication is not implemented.

## Viewing a camera from another network

The bridge computer does **not need to be on the camera's local network**. The
user reports successful viewing with the camera and computer on different
networks. For example, the camera can stay connected to the internet at home
while the computer runs this bridge and VLC from another location.

The camera and bridge computer need internet connectivity, a valid Tuya account
with camera access, and network conditions that allow the WebRTC connection.
Use the same login/discovery/start workflow; no change to the camera's local IP
address is needed by this bridge.

Tuya's APIs and MQTT service provide account access, camera configuration and
connection signaling. The actual live video/audio travels through WebRTC.
WebRTC can establish a direct peer connection across networks or use a TURN
relay, depending on the selected ICE route. This observation does not establish
that video always passes through or is stored on a Tuya server; the selected
media route was not recorded. See the [WebRTC peer connection guide](https://webrtc.org/getting-started/peer-connections)
for the distinction between signaling and ICE/STUN/TURN connectivity.

The RTSP endpoint is still created on the **computer running the bridge**. If
VLC runs on that same computer, use the printed `rtsp://127.0.0.1:8554/...` URL,
even while the camera is elsewhere. A separate player on another computer needs
network access to the bridge's RTSP listener; Tuya remote camera access does not
make the loopback RTSP URL reachable from other computers.

## Setup on macOS

For an already working installation, no additional package installation is
needed to keep using this checkpoint.

For a fresh installation, install [uv](https://docs.astral.sh/uv/getting-started/installation/)
and use the repository's Python 3.12 selection and lockfile:

```sh
brew install gstreamer gobject-introspection libnice-gstreamer libffi pkgconf cairo
PKG_CONFIG_PATH="$(brew --prefix libffi)/lib/pkgconfig" uv sync --locked --extra media
uv run --locked --extra media tuya-rtsp-bridge doctor
```

`--extra media` installs the optional PyGObject bindings inside the uv environment.
Native media libraries come from Homebrew. The app locates Homebrew libraries and
typelibs automatically; a global `DYLD_FALLBACK_LIBRARY_PATH` setting is normally
unnecessary. Custom Homebrew installations can set `HOMEBREW_PREFIX`.

Verified environment: Python 3.12.12, PyGObject 3.58.1 and GStreamer 1.28.8 on
Apple Silicon macOS. `doctor` checks 20 plugins and creates WebRTC/RTSP objects;
it does not connect to the camera or open a network listener. Direct audio relay
requires the `rtppassthroughpay` plugin, available in GStreamer 1.24+ and present
in the tested Homebrew installation.

CLI help is available through either entry point:

```sh
uv run tuya-rtsp-bridge --help
uv run python -m tuya_rtsp_bridge --help
```

## Account setup and camera discovery

All account details below are placeholders. Use your own region and email locally.
First inspect saved accounts; add one only if it is missing:

```sh
uv run tuya-rtsp-bridge auth show-regions
uv run tuya-rtsp-bridge auth list
uv run tuya-rtsp-bridge auth add us-west you@example.com
```

The default login displays a QR code for approval in the mobile app. Password
login is also implemented with a hidden prompt:

```sh
uv run tuya-rtsp-bridge auth add us-west you@example.com --password
```

Existing accounts require `--replace` to repeat `auth add`. Session testing and
explicit reauthentication are available without removing the account:

```sh
uv run tuya-rtsp-bridge auth test us-west you@example.com
uv run tuya-rtsp-bridge auth refresh us-west you@example.com
```

After login, discover the camera before starting RTSP:

```sh
uv run tuya-rtsp-bridge cameras refresh us-west you@example.com
uv run tuya-rtsp-bridge cameras list
uv run tuya-rtsp-bridge cameras info /Security_Camera
uv run --extra media tuya-rtsp-bridge rtsp start
```

Login saves an account; it does not populate the camera cache. `refresh` discovers
owned/shared cameras and caches selected capabilities and RTSP paths. `list` and
`info` inspect that cache without network access. The user's account-to-playback
workflow works; both login methods, all regions and shared-camera combinations
have not each been independently verified live. Password country-code semantics
remain a compatibility item in the detailed plan.

`auth remove REGION EMAIL` confirms before deleting the local account and its
cached cameras. It does not delete the Tuya account or camera.

To copy existing Go data instead of signing in, use the explicit import command:

```sh
uv run tuya-rtsp-bridge import-go ../tuya-ipc-terminal/.tuya-data --dry-run
uv run tuya-rtsp-bridge import-go ../tuya-ipc-terminal/.tuya-data
```

The target must contain no existing account files or camera registry. Import
copies data without changing the Go originals; it does not refresh expired
sessions or start streaming. A failed multi-file copy may leave a partial target.
The global `--data-dir PRIVATE_DATA_DIRECTORY` option, placed before the command
group, selects a dedicated storage folder instead of `.tuya-data/`.

## How the working stream connects

1. Load the selected cached camera and its saved account session.
2. Request fresh camera configuration and temporary MQTT credentials from Tuya.
3. Connect to Tuya MQTT over TLS/WebSockets and exchange WebRTC signaling.
4. Establish WebRTC and complete the HEVC `fmp4Stream` data-channel handshake.
5. Receive RTP packets on that channel and separate video/audio by SSRC.
6. Normalize payload types and correct PCM sample byte order.
7. Feed compressed H265 video through GStreamer RTP depay/pay and send normalized
   audio RTP directly through `rtppassthroughpay` to the RTSP service.
8. VLC connects over RTSP with RTP over TCP or UDP and plays the media.

There is no production video transcoding. Audio is not decoded or re-encoded.
The bridge still depends on Tuya cloud access for account/configuration/signaling;
it is not an offline-only camera solution.

The application uses Python functions and dictionaries with `asyncio`, Click,
HTTPX, Paho MQTT, cryptography and qrcode. PyGObject exposes native GStreamer
WebRTC and RTSP libraries; uv manages the Python environment and dependencies.

| Responsibility | Python modules under `src/tuya_rtsp_bridge/` |
|---|---|
| CLI commands and options | `cli/main.py`, `cli/auth.py`, `cli/cameras.py`, `cli/rtsp.py` |
| Login and session validation | `auth/sessions.py`, `auth/qr_auth.py`, `auth/password_auth.py` |
| Tuya HTTP, cookies and regions | `cloud/tuya_http.py`, `cloud/cookies.py`, `cloud/regions.py` |
| Camera discovery, capabilities and paths | `cameras/discovery.py`, `cameras/camera_config.py`, `cameras/camera_paths.py` |
| Private storage and Go-data import | `data/storage.py`, `data/importer.py` |
| MQTT and signaling messages | `signaling/mqtt_config.py`, `signaling/mqtt_transport.py`, `signaling/messages.py` |
| WebRTC connection and HEVC handshake | `media/webrtc/webrtc_peer.py`, `media/webrtc/webrtc_signaling.py`, `media/webrtc/hevc_channel.py` |
| Audio codecs, PCM byte order and direct RTP relay pipeline | `media/audio.py` |
| Video selection, compressed RTSP pipeline and parameter packets | `media/video.py` |
| Combined audio/video format selection | `media/formats.py` |
| Shared RTP parsing, SSRC routing and packet delivery | `media/rtp.py` |
| Camera orchestration and RTSP lifecycle/queues | `streaming/camera_stream.py`, `streaming/rtsp_server.py` |
| GStreamer runtime and dependency checks | `runtime/gst_runtime.py`, `runtime/native_libraries.py`, `runtime/diagnostics.py` |
| Structured logging and redaction | `logging.py` |

For audio codec mappings, PCM byte order, or direct RTP forwarding, start in
`media/audio.py`. For video selection, RTP depay/pay, or cached parameter packets,
start in `media/video.py`. Change shared packet parsing/routing in `media/rtp.py`
and combined format selection in `media/formats.py`. RTSP client handling and
queue limits remain in `streaming/rtsp_server.py`. Package initializers stay
minimal; import the owning module directly. Command-line usage and private
storage formats are unchanged.

## Issues found and their resolutions

| Issue | Cause and current resolution |
|---|---|
| `doctor` could not load Homebrew GLib libraries | uv Python could not resolve the native library names. `runtime/native_libraries.py` configures GI library/typelib search paths before imports. Fixed in `49a39ad`; manual global loader settings are normally unnecessary. |
| Account filename collision with the same email | Email capitalization differed from the saved identity/filename. Lookup now accepts case differences while preserving the original filename, account key and camera associations. True collisions remain errors. Fixed in `fd4af04`. Do not rename session files. |
| Discovery reported a missing collection | Empty rooms/shared groups can omit list fields. Python now treats omitted lists as empty, matching Go, while rejecting malformed collections and failed requests. Fixed in `fd4af04`. |
| `No matching cached camera` after login | Account and camera caches are separate. Run `cameras refresh REGION EMAIL`, then `cameras list`. |
| Slow, incomplete or delayed audio despite Go working | Python added audio depay/pay and playback scheduling. The working solution is direct RTP audio relay, preserving the camera clock and packetization. Fixed in `937beb7`; details below. |
| Generic `GStreamer operation failed` on restart | A suspended Python server was still listening on port 8554. Resume/stop the old process or choose another port. The generic error message itself has not yet been improved. |

### Audio fix to preserve

The Go reference audio fix is **`a1bcf664a8277dbe3d375d823c1fe6255ea01049`**.
Its required mappings were already present in Python:

- Tuya PCM codec `101` becomes L16, payload `97`, with 16-bit sample byte swapping
  to network byte order. The baseline camera uses 8 kHz mono.
- PCMU codec `105` uses payload `0`; PCMA codec `106` uses payload `8`.

Those conversions alone were insufficient because Python then unpacked and rebuilt
the audio RTP and scheduled delivery. Camera packets arrive in bursts. An initial
attempt to construct presentation times from the RTP sample clock passed local
sample-preservation tests but **did not fix the user's live speech problem**.
It was superseded and removed; do not restore it as an unfinished fix.

The working implementation uses [GStreamer's RTP passthrough element](https://gstreamer.freedesktop.org/documentation/rtp/rtppassthroughpay.html)
after payload normalization/PCM conversion. It preserves the resulting audio RTP
packet, including timestamps, sequence numbers and sample data, and forwards it
without constructing a new audio sample schedule. This matches the Go reference
more closely. Appsrc arrival times schedule forwarding, not replacement RTP clocks.

A local RTSP TCP comparison of ten-packet audio bursts measured up to **364 ms**
of added relay delay with the earlier sample-clock pipeline versus **3 ms** with
direct relay. Both delivered all synthetic samples. These measurements describe
local relay delay, not end-to-end camera/VLC latency, and do not establish every
cause of the original missing speech. Separately, the user confirmed direct relay
restored working audio on the real camera.

### Safe troubleshooting

Keep the bridge running and check codec/first-packet events, RTSP client
connect/disconnect and request events, and ten-second `camera_packet_summary`
logs. Summaries report input counts, malformed/unmatched packets and audio arrival
gaps; they do not measure decoded speech quality or prove packet loss. Request
logs show requests reaching the server, not that playback decoded successfully.

For an occupied default port, inspect the listener locally:

```sh
lsof -nP -iTCP:8554 -sTCP:LISTEN
```

Stop the correct Go/Python server with Ctrl+C; for a suspended job use `fg` first.
Avoid running both implementations against the camera during an audio comparison.
A different port can be selected with `rtsp start --port 8555`.

Do not post session JSON, cookies, tokens, raw SDP/ICE, media recordings, real
account details or full computer paths. Use placeholders in examples and shared
logs. Application JSON logs redact known sensitive fields; native/third-party
output is separate and should be reviewed before sharing.

## What remains, and why it is deferred

The current checkpoint runs one selected HEVC camera/resolution per process. It
already shares that upstream connection with its RTSP viewers, but viewer-idle
shutdown, broader session management and slow-viewer isolation are incomplete.
The base path and selected resolution alias are mounted; simultaneous HD and SD
are not provided. The baseline SD stream uses H264 and is not supported yet.

| Deferred area | Example use | Needed for the current HD watching/listening workflow? |
|---|---|---|
| H264 and full HD/SD endpoints | Add an H264 camera or select SD to reduce bandwidth. | No; it does not automatically improve the working HD stream. |
| Connection management | Release the camera when viewers leave; manage sessions per camera/resolution. | No, if an always-connected foreground process is acceptable. |
| Recovery | Reconnect after Wi-Fi/network failure; handle expired sessions clearly. | Useful for unattended use; currently manual restart/reauthentication may be needed. |
| Status/stop and service setup | Control the server from another terminal or start it automatically at boot. | No; manual foreground startup works. |
| Two-way audio | Speak through the camera's speaker. | No; listening already works without the backchannel. |
| Extended validation | Verify multiple viewers, reconnects, Linux and long playback. | Needed before claiming broader or long-duration reliability. |

No additional installation is needed to keep using the current working setup.
Future features are expected to use existing libraries, but that must be checked
when their implementation is requested. Linux would need its own native setup.

An optional next validation, without adding features, is 30 minutes of VLC picture
and sound followed by one clean bridge restart/reopen. A two-hour soak, Linux and
the complete acceptance matrix remain unverified. Do not mark them passed without
recorded evidence.

## Verification and future-agent handoff

Last implementation verification at `937beb7`: **438 tests passed, 1 skipped**
with native tests enabled, Ruff lint/format and Git whitespace checks passed,
and `doctor` passed all 20 plugins. The skipped test requires case-distinct files
on a case-sensitive filesystem. Native tests verify generated media and local
connections; they do not replace the user's real-camera confirmation.

```sh
uv run --locked --extra media pytest -q
TUYA_NATIVE_TESTS=1 uv run --locked --extra media pytest -q -W error::RuntimeWarning
uv run --locked ruff check .
uv run --locked ruff format --check .
```

Native RTSP tests also use local FFmpeg/ffprobe and an x265 test encoder. These
are test tools, not runtime camera transcoding dependencies. Native audio tests
verify unchanged RTP for L16/PCMU/PCMA across bursts and timestamp wrap, plus full
sample delivery and bounded delay through an actual local RTSP TCP client.

When the user explicitly resumes work:

1. Read this README, `AGENTS.md`, and the current checkpoint in `MIGRATION_PLAN.md`.
2. Inspect branch/status/log. The restructuring branch is
   `feature/organize-python-packages`; do not switch branches or discard local work.
3. Preserve the working direct audio relay and its regressions. The Go reference
   is the sibling `../tuya-ipc-terminal`, branch `fix/rtsp-audio`, pinned at the
   audio-fix commit above. Do not change its code or private sessions.
4. Confirm whether the user wants validation, a reported fix, or feature migration.
   Do not interpret reopening the repository as permission to resume features.
5. If feature migration is requested, H264 reception and complete HD/SD support
   are the next planned implementation, not a prerequisite for current viewing.
6. Use uv and simple functions/modules. Complete one reviewable step, explain it,
   update both documents, then wait for the next instruction. Commit only when
   explicitly asked, include Codex co-authorship, and never push unless requested.

Session JSON is plaintext with owner-only storage permissions; writes are atomic
per file, not transactions across files. Run one storage writer at a time.
`.tuya-data/`, `.env` files and `.idea/` are ignored. Keep private data and full
local paths out of documentation, commits, fixtures and shared diagnostics.

## License and attribution

The project uses the [MIT license](LICENSE) and retains the original Tuya IPC
Terminal notices. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) records the pinned
reference, go2rtc provenance and license notices. Dependencies retain their own
licenses.
