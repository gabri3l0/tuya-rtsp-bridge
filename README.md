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

## Disconnect diagnostics checkpoint

As of 2026-10-21, targeted disconnect diagnostics are implemented on the existing
`fix/unkown-close-connection` branch. They preserve playback, timeouts, direct
audio RTP forwarding, and foreground exit behavior; automatic recovery was not
implemented at that checkpoint. User Python logs show audio/video stopping around ten minutes,
followed about 26 seconds later by ICE/peer failure and a handled command exit.
The latest run stopped receiving media almost exactly 600 seconds after the
connected event. This is a repeated timing observation, not proof of TURN expiry
or a camera session limit.

Selected-route logging is included at DEBUG: look for `webrtc_route` after connection.
It records only allowlisted candidate types and transport labels from the selected
ICE pair, never candidate addresses, identifiers, ports, URLs, or credentials.
It samples every ten seconds and logs only initial metadata or changes. Missing
statistics produce `unknown`, not a playback failure. The query runs separately
from media delivery and is bounded to one second per sample.

Verification: **465 tests passed, 1 expected skip** with native tests enabled;
Ruff lint/format, whitespace checks, and doctor passed. No live camera connection
was used for this change. Synthetic native peers verified real selected-route
retrieval as direct host-to-host; relay classification is covered with synthetic
stats fixtures, not a live TURN server. The code and documentation remain uncommitted.

The lifetime/connectivity diagnostic increment was subsequently tried on the real
camera. In the supplied 2026-10-23 UTC run, media stopped about 600 seconds after
connection, DTLS was already closed at the next sample, and ICE failed about
27 seconds after media stopped. The selected route was direct UDP, an ICE entry
reported TTL 36,000 seconds, and no incoming MQTT disconnect was recorded.
Other expiry/counter fields were unavailable. This narrows the observed sequence
without identifying who closed DTLS or proving an authorization/session limit.

## Reconnection preparation

The user authorized a four-step Python recovery plan on the existing branch:
quieter logging, separating RTSP/upstream lifetimes, preserving viewer RTP
continuity, then enabling retries. **All four steps are implemented.** The bridge
now reconnects automatically after supported upstream failures while retaining
its RTSP listener. User-provided live logs show 15 successful recoveries across
2 hours, 20 minutes, 51 seconds. On 2026-11-05, the user confirmed VLC works and
video resumes after reconnections. This permits a brief recovery gap; it does
not claim uninterrupted playback. Commits and
pushes remain separately authorized; no further features are authorized.

Default INFO contains media selection, stream startup/recovery and final outcome.
Routine RTSP/MQTT/native events, lifetime metadata, per-component failure details
and ten-second summaries are DEBUG-only. Native stats polling is not started at
INFO. Failure categories remain available in the final ERROR summary, while
normal shutdown is INFO. Diagnostic functions accept an attempt number for the
retry loop. Focused tests
are authorized again for this recovery plan. Playback, queue limits, audio
forwarding are preserved; step 4 adds the recovery behavior described below.

Step 1 verification: **475 tests passed, 1 expected skip**, native tests enabled;
Ruff lint/format and whitespace checks passed. `uv.lock` and audio/video/RTP media
helpers are unchanged. No live camera was accessed for this logging change.

Step 2 separates saved-account selection, fresh upstream preparation, MQTT/peer
ownership and packet forwarding into small functions. The foreground command
owns the RTSP service outside the upstream scope. Ending an upstream attempt
cleans up only that attempt's MQTT, peer and diagnostic tasks; it does not mark
RTSP for shutdown. The command still propagates that failure and then closes
RTSP, preserving current single-attempt behavior until retries are enabled.
Each explicit attempt fetches fresh configuration using the saved login, creates
a fresh signaling session and has isolated counters/queues. No QR scan or saved
session rewrite is added. This is resource-lifetime preparation, not proof that
VLC can resume across replacement; RTP continuity is step 3.

Step 2 verification: **478 tests passed, 1 expected skip**, native tests enabled;
generated RTSP video/audio and local WebRTC checks passed, along with Ruff
lint/format and whitespace checks. `uv.lock` and audio/video/shared RTP helpers
are unchanged. Actual camera playback after this refactor has not been retested.

Step 3 adds RTP continuity at explicit upstream boundaries. The first attempt's
RTP headers pass unchanged; replacements keep each track's downstream SSRC and
use fixed sequence/timestamp offsets, including wraparound and the outage gap.
Offsets do not pace packets or alter samples; L16/PCMU/PCMA still use direct RTP
audio forwarding. Old-attempt delivery is rejected, including work waiting for
the GLib handoff, and incompatible media formats require restarting the stream.

Replacement clears obsolete video parameter caches and waits for fresh complete
VPS/SPS/PPS before admitting pictures. Existing pipelines get discontinuity flags;
HEVC switches from its original NAL startup alignment to complete access units
only after replacement, using GStreamer's
[keyframe recovery](https://gstreamer.freedesktop.org/documentation/rtp/rtph265depay.html).
No speculative camera keyframe/signaling command is sent. RTSP listeners,
clients and media pipelines are retained. The normal command still makes one
upstream attempt at that checkpoint; step 4 now enables replacement/retries.

Step 3 verification: **490 tests passed, 1 expected skip**, native tests enabled;
Ruff lint/format, whitespace and doctor checks passed. Local TCP and UDP clients
retained the same RTSP session/media pipeline through a 250 ms simulated outage,
resumed decoded black-to-white video, and preserved L16 samples with continuous
sequence numbers and an outage-aware timestamp gap. Existing bursty-audio delay
and L16/PCMU/PCMA checks pass. `uv.lock`, PCM conversion and shared RTP routing
are unchanged. These synthetic results do not establish actual VLC recovery,
long-outage tolerance or end-to-end camera latency; live acceptance remains pending.

Step 4 serializes automatic upstream recovery. DTLS closure/failure and other
supported connection failures trigger cleanup immediately. After video begins,
five seconds without video triggers recovery even if audio continues; the existing
negotiation/first-video and incoming-packet timeout still applies. Reconnects use
fresh Tuya configuration, MQTT credentials and a new WebRTC session with the saved
login. QR scanning is not part of recovery. Tuya access rejection stops with
instructions to check access and use `auth refresh REGION EMAIL` if needed; a
rejection does not prove that the login expired.

After cleanup, retry delays grow roughly 1, 2, 4, 8, 16, then at most 30 seconds,
with small jitter. Sixty seconds of healthy video resets backoff, so ten minutes
of working playback starts the next recovery around the one-second delay again.
Cleanup, configuration requests, negotiation and the next video keyframe add to
the visible pause. The RTSP URL is printed once; recovery emits
`camera_reconnecting` (WARNING) and `camera_stream_recovered` (INFO) instead.
Recovered means video packets are flowing again; VLC decoding remains a separate
acceptance check. A viewer may close during a long outage; reopen the same URL.

Transient network errors and HTTP 408/429/5xx retry. Access/MQTT rejection,
invalid configuration, incompatible formats, native pipeline/queue failures,
RTSP failure and failed cleanup stop recovery. Retries continue until Ctrl+C,
including while no VLC viewer is connected. RTSP failures also interrupt setup
or backoff. Normal shutdown does not trigger another attempt. No proactive
ten-minute restart, undocumented heartbeat or credential persistence was added.

Step 4 verification: **507 tests passed, 1 expected skip**, native tests enabled;
Ruff lint/format, whitespace and doctor checks passed. The suite covers automatic
supervisor recovery with synthetic failures, real local DTLS observation and
native TCP/UDP RTP replacement/playback. No live Tuya camera was connected during
development. The subsequent user trial shows 15 successful automatic recoveries
across 2 hours, 20 minutes, 51 seconds, with about 4.4–6.4 seconds from each retry
warning to recovered video reception. The roughly ten-minute cutoff remains.
All retry categories were `mqtt_timeout`; this alone does not establish the
underlying cause. The user subsequently confirmed VLC video resumes after
reconnections. Audio resumption after a cutoff and a clean restart have not been
separately recorded. The fix is committed as `d1ff0f6`; no push is authorized.

## Three-view local display

The optional `display` command rearranges three equal-height views from one
existing camera stream. The original middle view goes top-left, the original
bottom view goes top-right, and the original top view becomes the full-width
bottom view. The two rows each occupy 50% of a 1280×720 canvas. Audio plays once.
The user confirmed live display playback and supplied screenshots; the final
50/50 height split was requested afterward.

Keep the HD bridge running in its own terminal. In a second terminal, run:

```sh
uv run --extra media tuya-rtsp-bridge display '<printed-HD-URL>' --fullscreen
```

Replace `<printed-HD-URL>`, including the angle brackets, with the exact HD URL
printed by `rtsp start`. The camera path is specific to the saved camera; do not
use an example path unless it matches. The player uses RTSP over TCP and needs
the native `ffplay` executable from FFmpeg; it adds no Python dependencies.
The checked Mac installation has FFmpeg/ffplay 9.0.2.

Default `--fit fill` removes internal gaps by preserving image proportions and
cropping edges. Vertical cropping keeps the top edge, where the camera embeds
its timestamp, and trims excess height from the bottom. No computer clock is
added; the camera timestamp freezes if the source video freezes.
Use `--fit contain` to show complete images with black padding.
Omit `--fullscreen` for a window; press F to toggle fullscreen. Close the window
or press Ctrl+C to stop the player without stopping the bridge.

To change the row heights, edit `regions` in `display/player.py`. Each tuple ends
with width and height in pixels. Keep the two side heights equal, and keep main
height plus one side height equal to 720. Adjacent comments include examples.

This is a separate local player: the RTSP stream remains unchanged and no video
is re-encoded. Known native playback errors produce fixed, safe hints; a player
exit alone does not prove successful playback.

The display retries interrupted RTSP playback and unexpected player exits.
A private progress monitor watches actual frames on the display filter path,
without generating duplicate frames or printing native logs. Startup allows
30 seconds for video; after that, 15 seconds
without video progress restarts the child. This leaves time for the bridge's
usual brief camera reconnection. It also means pausing longer than 15 seconds
triggers recovery: this command is intended for continuous live viewing.

Retry delays grow roughly 1/2/4/8/16/30 seconds with jitter and reset after
60 seconds of healthy video. `camera_display_reconnecting` reports a retry;
`camera_display_playing` and `camera_display_recovered` indicate decoded video
progress. Invalid paths, access rejection, missing dependencies and known
filter/output setup errors stop instead of retrying indefinitely. A clean window
close after playback or Ctrl+C stops recovery; Ctrl+C also interrupts retry waits.
Children and status readers are cleaned up before a new attempt begins.

An exit before the first video frame retries even if the native player reports
success. A recorded network error also retries after playback; a clean exit
after playback without a recorded error remains a user stop.

If a shared RTSP playback queue fills after recovery, the bridge closes viewer
connections and retires their media pipelines while retaining the RTSP listener
and upstream camera connection. `rtsp_viewers_reset` records this action. The
display reconnects with a fresh playback pipeline. Queue limits remain bounded;
genuine RTSP delivery or cleanup failures still stop the bridge.

On 2026-11-10, the user confirmed all three live Mac outage checks passed:

| Test | Action | Confirmed result |
|---|---|---|
| Network loss | Turn off bridge-computer Wi-Fi for 30 seconds, then restore it | Moving video, camera timestamp and audio return automatically |
| Camera power loss | Unplug camera for 30 seconds, then reconnect it | Playback returns after camera boot |
| Bridge restart | Stop bridge with Ctrl+C, wait 20 seconds, then restart it | Display reconnects without being manually reopened |

The user also confirmed continued playback through a subsequent ten-minute
camera reconnect. These are user-run acceptance results, separate from automated
synthetic regression checks. They do not establish 24-hour stability or Linux
compatibility. Computer reboot and automatic startup remain pending.

## Check or stop the foreground bridge

From another terminal in the same repository, run:

```sh
uv run tuya-rtsp-bridge rtsp status
uv run tuya-rtsp-bridge rtsp stop
```

Status reports connection state, uptime, attempt and RTSP URLs. Stop requests
cleanup and waits up to 30 seconds; it leaves the display open. Use the same
`--data-dir` and operating-system account as the running bridge. These commands
use a private local socket; they do not make the bridge a background service.

## Raspberry Pi quick testing

For a manual Raspberry Pi/Linux setup, foreground playback test and optional
systemd background service, see the
[Raspberry Pi quick testing guide](docs/testing-raspberry-pi.md). The guide
records native media dependency validation on a Raspberry Pi 5 and the systemd
service commands. Camera streaming, hardware decoding, audio output, boot
startup and long-running deployment on the Pi remain unverified test items.

## Mac background bridge testing

The restored `service install/start/status/stop/uninstall` commands run the HD
bridge as a user LaunchAgent after login. They use the existing Mac account;
the Mac must remain awake and logged in. The display is still opened separately.

See [the Mac service testing guide](docs/testing-macos-service.md) for setup on
another Mac, installation, acceptance checks, logs and removal instructions.
`service stop` unloads the running job but retains next-login startup;
`service uninstall` removes automatic startup, generated logs and empty service
log folders. Saved accounts, camera cache and project files are preserved.

| Command after `uv run tuya-rtsp-bridge` | Purpose |
|---|---|
| `service install` | Prepare startup after Mac login; does not start immediately |
| `service start` | Start the installed bridge in the background |
| `service status` | Check installation, macOS supervision and bridge connection state |
| `rtsp status` | Check only the bridge state, uptime, attempt and URLs, regardless of how it was started |
| `service stop` | Stop/unload now; retain startup at the next login |
| `rtsp stop` | Stop the bridge process; leave service configuration installed |
| `service uninstall` | Stop and remove service configuration and generated logs |

Both status commands use the same data directory and show the same bridge state.
Only `service status` knows whether macOS is supervising it. Uninstall does not
remove shared temporary bridge-control lock files, which also support foreground
runs, or user-created files inside log folders. Save logs first if needed.

On 2026-11-10, real Mac installation, background streaming, clean stop/start and
targeted crash recovery passed. The crash check returned to streaming in about
4.1 seconds with one RTSP listener process. A null-output RTSP check decoded video
with audio selected, without recording media. Visible/audible display playback,
terminal closure while watching, login startup and 24-hour stability still need
tester confirmation. The service was left installed and running at user request.
The original stash backup remains preserved. Raspberry Pi/Linux systemd support
is described below; real Pi acceptance is still pending.

## Raspberry Pi/Linux background bridge

On Linux with systemd, the same `service` commands manage a systemd **user**
service for the HD bridge. They use the existing Linux account and require the
uv project checkout with the media extra prepared. The display is still opened
separately.

```sh
uv run --extra media tuya-rtsp-bridge service install
sudo loginctl enable-linger "$USER"
uv run --extra media tuya-rtsp-bridge service start
uv run --extra media tuya-rtsp-bridge service status
```

`service install` saves a user unit under `~/.config/systemd/user/`, creates
private log files and does not start the bridge. The unit uses the same
`--data-dir` and bridge options as the install command. `loginctl
enable-linger` lets the user service start at boot without a logged-in session;
without lingering it starts at the next login. `service start` enables and
starts the service. `service stop` stops it but keeps automatic startup
installed. `service uninstall` stops and disables it, removes the unit and
generated logs, and preserves saved accounts, camera cache and project files.

Logs are private `stdout.log` and `stderr.log` files under
`$XDG_STATE_HOME/tuya-rtsp-bridge/<data-directory-key>/` (default
`~/.local/state/tuya-rtsp-bridge/<data-directory-key>/`). `service status`
prints the exact log folder, whether the unit is enabled/active, the lingering
state and the bridge URLs. Log rotation is not configured yet. The service
restarts unsuccessful exits after 30 seconds; the bridge's own upstream
reconnection loop remains active inside the running process. `rtsp status` and
`rtsp stop` still work through the same private local control socket.

The adapter is covered by mocked unit tests, but real Raspberry Pi installation,
lingering, boot startup and playback through the service have not been verified.
Use the [Raspberry Pi quick testing guide](docs/testing-raspberry-pi.md) for the
foreground and background acceptance steps.

## Startup burst fix checkpoint

The user reported a separate startup failure: `media_queue_overflow` immediately
after the first video/audio packets, before any RTSP viewer connected. A regression
reproduced the 65th event failing a full 64-event media queue with the earlier
code, without the new diagnostics installed.

The media handoff now waits for bounded queue space instead of failing at that
handoff. Reception drains up to 32 already-queued events per batch, without waiting
for a batch to fill; RTSP forwarding uses one GLib handoff per batch. With no
configured media pipeline, only video parameter caching is needed, avoiding
native scheduling for every packet before a viewer connects. The existing
64-event peer/media queue limits and native callback overload protections remain;
this change does not make buffering unlimited or discard audio to catch up.

The startup fix is committed separately as **`2bbc8ad` — Fix startup media queue
overflow with bounded batch forwarding**, including its tests and checkpoint
notes. Diagnostic logging was then restored as uncommitted work on
`fix/unkown-close-connection`. Three stash backups are retained: the original
diagnostics, the independently tested startup fix, and the combined verified tree.
No push was performed.

Verification without diagnostics: **444 passed, 1 expected skip**. Combined with
restored diagnostics: **471 passed, 1 expected skip**, native tests enabled.
Regression coverage includes a 512-packet mixed audio/video burst with exact
packet preservation, full-queue waiting/cancellation, no-viewer parameter caching,
and actual batched L16 delivery through RTSP TCP with sample/timestamp/sequence
preservation and bounded relay delay. Ruff lint/format, doctor, and whitespace
checks passed; `uv.lock` is unchanged. The user confirmed the startup fix works
on the real camera (2026-10-23 UTC logs): video/audio packets continue before
VLC connects and after its teardown, with no overflow or parser rejection in the
provided roughly 53-second excerpt. This is not extended stability evidence.
This fix does not address the separate ten-minute
upstream disconnect; the separately implemented recovery loop now handles supported
failures without establishing the original cause.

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

You do not need to log in or discover the camera again for every launch. Supported
upstream failures now reconnect automatically using the saved login. If Tuya
rejects access, follow the printed account-check/refresh instructions. After
changing media code, restart both the bridge and the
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
HEVC keyframe recovery also requires GStreamer 1.26+; `doctor` checks the
depayloader's `wait-for-keyframe` property as well as the existing 20 plugins.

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
| Safe selected ICE route inspection | `media/webrtc/route_diagnostics.py` |
| Safe Tuya configuration lifetime metadata | `signaling/session_diagnostics.py` |
| Audio codecs, PCM byte order and direct RTP relay pipeline | `media/audio.py` |
| Video selection, compressed RTSP pipeline and parameter packets | `media/video.py` |
| Combined audio/video format selection | `media/formats.py` |
| Shared RTP parsing, SSRC routing and packet delivery | `media/rtp.py` |
| RTP header continuity across upstream replacement | `media/continuity.py` |
| Saved-camera selection, upstream preparation/ownership and relay orchestration | `streaming/camera_stream.py` |
| RTSP listener, media pipelines and delivery queues | `streaming/rtsp_server.py` |
| Periodic and terminal stream health summaries | `streaming/stream_diagnostics.py` |
| Retry classification, backoff and RTSP failure monitoring | `streaming/recovery.py` |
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
gaps, elapsed time, audio/video idle times, Python queue occupancy, and RTSP client
count. They run every ten seconds even when no new packets arrive (while the
event loop is responsive). A null idle time means that media has not arrived
yet. These counters do not measure decoded speech quality or prove packet loss. Request
logs show requests reaching the server, not that playback decoded successfully.

Normal INFO output is intentionally quiet. For an unexplained freeze, enable
the application's safe DEBUG events and keep its terminal visible:

```sh
uv run --locked --extra media tuya-rtsp-bridge --log-level DEBUG rtsp start
```

Do not enable raw MQTT, SDP/ICE, or native protocol tracing. Application DEBUG
still excludes raw signaling, account details and credentials. The following
diagnostic events require DEBUG, except `camera_stream_ended` (ERROR on failure,
INFO on shutdown); `camera_media_selected` and `camera_stream_started` also
remain INFO. `camera_stream_recovered` is INFO; one `camera_reconnecting` WARNING
reports the failed attempt, reason and retry delay. `camera_attempt_ended` is a
DEBUG snapshot before upstream cleanup. Native statistics polling runs only when
DEBUG is selected at startup.
The application emits these JSON events:

| Event | Evidence |
|---|---|
| `webrtc_state`, `webrtc_ice_state`, `webrtc_ice_gathering` | Native state transitions and elapsed peer lifetime; ICE state does not identify the selected direct/relay route |
| `webrtc_route` | Selected local/remote candidate types and transports; `route` is `direct`, `relay`, or `unknown`. A relay on either selected side means relay use; unused relay candidates do not count |
| `tuya_config_lifetime` | Numeric `expire_time` when supplied; its web API units remain unverified. WebRTC configuration also reports per-entry ICE TTL seconds without server identities or credentials |
| `tuya_remote_disconnect` | A matching incoming Tuya disconnect, recorded before failure handling and cleanup, with elapsed peer lifetime |
| `webrtc_connectivity_summary` | Ten-second selected-pair counters when exposed, DTLS state and data-channel open/close counts. Missing counters are `null`, not zero; round-trip time is in seconds when provided |
| `webrtc_channel_open`, `webrtc_error` | Data-channel readiness or a native error notification; see the accompanying failure category |
| `connection_failure` | First observed category for that component, before generic error handling; examples include `data_channel_closed`, `data_channel_error`, `peer_state`, `pipeline_error`, `remote_disconnect`, and queue overflow |
| `mqtt_connected`, `mqtt_disconnected` | Numeric reason code when available and whether shutdown was requested; normal signaling silence is not failure |
| `camera_packet_summary` | Cumulative packet counts, idle ages, and queue occupancy, including during stalls |
| `camera_stream_ended` | One terminal outcome, first observed component failure (or fallback stage), exception class, and final packet snapshot before normal resource cleanup |
| `webrtc_shutdown` | Requested peer cleanup; it does not establish what originally interrupted playback |

Native pipeline errors include only an allowlisted domain and numeric code;
arbitrary native error/debug text and exception messages are excluded. Requested
shutdown and Ctrl+C are informational rather than new failures. Packet timeouts
are identified as `packet_timeout`; RTSP delivery failures have their own category.

For the repeated ten-minute cutoff, run the bridge and VLC for at least 15 minutes,
or until the command exits. Keep the startup `tuya_config_lifetime` records and the
last minute of connectivity/packet summaries, state transitions and any
`tuya_remote_disconnect`. Run the web preview separately to avoid competing camera
sessions. These diagnostics do not refresh credentials or send extra signaling.
GStreamer versions may omit selected-pair traffic/consent counters; `null` cannot
establish whether a heartbeat was sent or answered. TTL describes credential
validity, not a proven media-session limit.

In `webrtc_route`, `local_candidate_type` and `remote_candidate_type` are `host`, `srflx`
(server-reflexive), `prflx` (peer-reflexive), `relay`, or `unknown`.
`local_transport`/`remote_transport` describe candidate UDP/TCP transport;
`local_relay_transport` describes the bridge-to-relay UDP/TCP/TLS transport when
provided. Neither shows the relay address or credentials. The lookup follows
GStreamer's [selected-pair statistics](https://gstreamer.freedesktop.org/documentation/webrtc/).
`unknown` means the selected-pair metadata is incomplete or unavailable; it must
not be interpreted as direct. Route changes with identical type/transport labels
are not distinguished. Knowing a relay is selected does not establish why it fails.

If playback stops, collect the last two packet summaries, state/MQTT transitions
around the stop, `webrtc_route`, `connection_failure`, `camera_stream_ended`, and the final CLI
error. Include approximate viewing duration, whether camera and bridge used
different networks, and whether the command returned to the shell. These events
identify the observed failure path, not necessarily its underlying cause. An
abrupt native process crash, forced termination, or blocked event loop may prevent
a terminal summary; mention its absence rather than interpreting it as success.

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

The user's target is an always-on room display: a Raspberry Pi or mini PC
plays live camera video and audio on a screen. After network or power loss,
both the bridge and the display player must recover without manual intervention.
Bridge reconnection alone does not restart the player or start either program at boot.

H264/SD work is paused as of 2026-11-08. The user reports a black screen for SD
in Tuya's web viewer as well as failure in the bridge, while mobile-app SD works.
This does not establish the underlying cause or validate the experimental code.
The experiment, including its signaling changes and new module, is saved in
stash `39743d8` (message: `Paused H264 SD experiment - web SD black screen - 2026-11-08`).
The HD bridge/recovery implementation is based on `d1ff0f6`, with subsequent
local display, status/stop and validated outage-recovery fixes described above.

Next focus: confirm visible/audible playback and terminal independence with the
restored Mac launchd service, validate login startup, then run a 24-hour stability
check. Service installation, background media reception, clean stop/start and
crash recovery passed locally; the code is restored and the backup stash retained.
The final target is a Raspberry Pi; Linux systemd user-service support for the
bridge is now implemented and unit-tested, while real Pi boot startup, camera
playback and fullscreen display startup there remain separate future work.
Viewer-idle disconnection remains optional for the always-on display: retain an
always-connected option so a temporarily disconnected player does not force
extra camera setup delay.

Requested backlog:

- [x] Foreground bridge `status`/`stop` commands and display retry after outages.
- [ ] Background service, restart after crashes and bridge/display startup at
  boot/login. Mac bridge-only service has passed lifecycle checks; Linux systemd
  user-service support is implemented but real Pi deployment and boot acceptance
  are pending. Display startup at boot/login remains pending.
- [ ] Linux validation on the selected Raspberry Pi or mini PC, including native
  dependencies, hardware video decoding availability, audio output, network
  interruption, camera power loss and host reboot acceptance.
- [ ] Multiple-camera management within one bridge process.

New feature changes stay code-only until the user confirms they are ready;
tests and operational documentation follow that confirmation. Display playback
was user-confirmed and its commit requested. H264/SD remains paused.

The current checkpoint runs one selected HEVC camera/resolution per process. It
already shares that upstream connection with its RTSP viewers, but viewer-idle
shutdown, broader session management and slow-viewer isolation are incomplete.
The base path and selected resolution alias are mounted; simultaneous HD and SD
are not provided. The baseline SD stream uses H264 and is not supported yet.

| Deferred area | Example use | Needed for the current HD watching/listening workflow? |
|---|---|---|
| H264 and full HD/SD endpoints | Add an H264 camera or select SD to reduce bandwidth. | No; it does not automatically improve the working HD stream. |
| Connection management | Release the camera when viewers leave; manage sessions per camera/resolution. | No, if an always-connected foreground process is acceptable. |
| Further recovery acceptance | Check additional clients and deployment environments. | Mac Wi-Fi, camera power and bridge restart checks passed for video, camera timestamp and audio; other environments remain unverified. |
| Background service setup | Start automatically at login/boot and recover after process crashes. | Pending for unattended deployment; foreground status/stop commands already work. |
| Two-way audio | Speak through the camera's speaker. | No; listening already works without the backchannel. |
| Extended validation | Verify multiple viewers, reconnects, Linux and long playback. | Needed before claiming broader or long-duration reliability. |

No additional installation is needed to keep using the current working setup.
Future features are expected to use existing libraries, but that must be checked
when their implementation is requested. Linux would need its own native setup.

VLC video recovery and the separate display's video/audio recovery after the
three outage scenarios are user-confirmed. Linux and
the complete acceptance matrix remain unverified. Do not mark them passed without
recorded evidence.

## Verification and future-agent handoff

Linux systemd service verification on 2026-12-22: **539 passed, 11 skipped**
without native tests (2.74 s), including 28 new mocked service/CLI tests.
Ruff lint, Ruff format on the changed files and Git whitespace checks passed.
`ruff format --check .` still reports pre-existing formatting drift in
`src/tuya_rtsp_bridge/cameras/discovery.py` and
`src/tuya_rtsp_bridge/display/player.py`; those unrelated files were not
reformatted. No live Raspberry Pi service installation was performed; the
systemd unit, lingering, boot startup and camera playback through the service
still need real Pi acceptance.

Outage-recovery verification on 2026-11-10: **521 tests passed, 1 expected skip**
with native tests enabled (36.25 s). Ruff lint/format and Git whitespace checks
passed. Coverage includes native TCP/UDP viewer replacement after a full queue,
unchanged audio sample payloads, and display recovery without synthetic progress.
The user separately confirmed the three live Mac outage scenarios above.

Historical implementation verification at `937beb7`: **438 tests passed, 1 skipped**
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
2. Inspect branch/status/log. The latest observed branch is
   `docs/raspberry-pi-quick-testing-guide`; do not switch branches or discard
   local work.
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