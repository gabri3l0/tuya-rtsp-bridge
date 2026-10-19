# Tuya RTSP Bridge

A Python rebuild of [Tuya IPC Terminal](https://github.com/seydx/tuya-ipc-terminal),
using the working `fix/rtsp-audio` branch in
[the reference fork](https://github.com/gabri3l0/tuya-ipc-terminal).

Current progress: the Python CLI, dependency checks, logging, local storage,
Go-data import, QR/password login, account/session commands, camera discovery,
media capabilities, cached camera views, and unique paths are implemented.
MQTT transport and WebRTC signaling are implemented, with mocked/threaded checks
and native local-peer negotiation/HEVC handshake/RTP audio-conversion tests. Live broker/camera compatibility and
real-camera playback remain tracked in
[MIGRATION_PLAN.md](MIGRATION_PLAN.md).
The working Go application remains the camera reference.

## Setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run
these commands from this repository. Python 3.12 is selected by `.python-version`;
uv can download it if needed.

```sh
uv sync --locked
uv run tuya-rtsp-bridge --help
uv run tuya-rtsp-bridge --version
```

The module entry point is also available:

```sh
uv run python -m tuya_rtsp_bridge --help
```

## Media dependencies on macOS

The media backend uses native GStreamer libraries installed with Homebrew.
Python bindings are installed separately inside the uv environment. Homebrew
may install or update its own Python dependencies; this project stays on the
Python version selected by `.python-version`.

```sh
brew install gstreamer gobject-introspection libnice-gstreamer libffi pkgconf cairo
```

The libffi path provides headers needed when building PyGObject. This setting
applies only to the install command:

```sh
PKG_CONFIG_PATH="$(brew --prefix libffi)/lib/pkgconfig" uv sync --locked --extra media
```

The app detects Homebrew's native library and typelib directories before loading
GStreamer. It checks `HOMEBREW_PREFIX`, the prefix of `brew` on PATH, then the
standard Apple Silicon and Intel prefixes. No global shell change or
`DYLD_FALLBACK_LIBRARY_PATH` prefix is normally needed. For a custom Homebrew
installation, set `HOMEBREW_PREFIX` to its root directory.

Check all required media dependencies with:

```sh
uv run --locked --extra media tuya-rtsp-bridge doctor
```

`--extra media` ensures the optional Python bindings are installed. Auth/cache
commands do not need that extra. If the bindings are already installed, plain
`uv run tuya-rtsp-bridge doctor` also works. For standalone Python scripts that
import GI directly, use the app's `native_libraries.configure_gi(gi)` helper before
native namespace imports, or supply your own native library search environment.

The command exits with code 0 when dependencies are available, or code 1 with
setup guidance when something is missing. Plugin scanning runs in a separate
process with a 30-second limit. This checks local libraries only; it does not
connect to a camera or verify streaming compatibility.

References: [Homebrew GStreamer](https://formulae.brew.sh/formula/gstreamer)
and [PyGObject setup](https://pygobject.gnome.org/getting_started.html).

## Logging

Application events are JSON lines on stderr; command results stay on stdout.
The default log level is INFO. Place the global option before the command:

```sh
uv run --extra media tuya-rtsp-bridge --log-level DEBUG doctor
```

The logging helper redacts nested credential/session fields, cookies, tokens,
SDP/ICE fields, raw headers/bodies/payloads, and identifying account/device fields.
It also masks entire strings containing recognized credential labels, Bearer
headers, URL credentials, or raw signaling lines. Unknown objects are logged by
type only, so exception messages do not accidentally expose request data.

Log fixed event names and small diagnostic fields such as counts, states, and
codec names. Do not pass raw requests, responses, packet data, or arbitrary
exception text. This protection applies to application events sent through the
logging helper; native GStreamer and third-party output are separate.

## Local storage

Session and camera storage uses plain JSON dictionaries compatible with the Go
reference field names. The default directory is `.tuya-data` under the current
working directory. Select a dedicated directory with the global option:

```sh
uv run tuya-rtsp-bridge --data-dir /path/to/private-data --help
```

Help, diagnostics, and missing-data reads do not create storage. Writes create
an owner-only directory (0700) and files (0600), flush the temporary file to disk,
and atomically replace the destination. Existing directory permissions are
restricted when writing, so use a dedicated folder. Account deletion also
removes its cached cameras while preserving other accounts.

Storage rejects malformed JSON, unsafe account filenames, conflicting account
keys, and symlinked storage files/directories. Sessions are stored as plaintext
protected by filesystem permissions. Writes are atomic per file; multi-file
operations and concurrent writers are not transactional. Run one writer at a
time. No real Go sessions have been imported or modified by development/tests.
Account login commands will be added later.

## Import existing Go accounts and cameras

Import copies the Go application's saved sessions and camera registry so Python
can later reuse them. It does not contact Tuya, refresh a session, or modify the
Go files. Imported sessions may still be expired.

Preview first, from this repository:

```sh
uv run tuya-rtsp-bridge import-go ../tuya-ipc-terminal/.tuya-data --dry-run
```

To copy into the default `.tuya-data` directory, omit `--dry-run`:

```sh
uv run tuya-rtsp-bridge import-go ../tuya-ipc-terminal/.tuya-data
```

Use the global `--data-dir` option before `import-go` for a different dedicated
destination. It must contain no existing account files or camera registry.
Import refuses overlapping directories, corrupt data, and cameras whose saved
account is missing. All input is validated before writes. Existing refresh and
registry timestamps are preserved, and output shows counts rather than secrets.

Copies use private permissions and atomic replacement per file. An I/O failure
can leave a partial destination; the original Go data remains intact. Use a new
empty destination when retrying. This command does not enable Python streaming.

## Tuya regions and session foundation

List the six supported regional endpoints locally:

```sh
uv run tuya-rtsp-bridge auth show-regions
```

The HTTP foundation uses HTTPX's async client, browser-style headers, a
30-second per-operation timeout, and an independent cookie jar for each account.
It restores/exports the Go cookie fields, including expiry, domain, path, Secure,
and HttpOnly. Go zero-expiry timestamps are treated as session cookies;
expired cookies are dropped.

Saved host/region mismatches are rejected. API helpers use relative HTTPS
endpoint paths and do not follow redirects; errors do not echo response bodies,
cookies, or network details. The client uses direct system networking rather
than environment-configured proxies (`trust_env=False`).

This step is verified with mocked HTTP only. Constructing a client does not
contact Tuya. QR and password login are available below; discovery comes in a later step.

## QR account login

Start login explicitly with your region and account email:

```sh
uv run tuya-rtsp-bridge auth add us-west you@example.com
```

Scan the terminal QR code in your Tuya mobile app and approve the login.
The command polls for approval for up to 120 seconds after displaying the code;
use `--timeout SECONDS` to change that. Ctrl+C cancels without saving a session.
The returned account email must match the one supplied.

A successful login saves cookies and account data privately under `.tuya-data`
(or global `--data-dir`). Existing sessions are not overwritten unless you use
`--replace`; they remain unchanged if the new login fails.

```sh
uv run tuya-rtsp-bridge auth add us-west you@example.com --replace
```

The QR image is intentionally shown in the terminal for approval; token/session
values are not printed as text or logged. QR behavior is tested with mocked
responses; live mobile-app compatibility still needs verification. No login is
started automatically during development. Password login is also available below.

## Password account login

Use the same account command with `--password`:

```sh
uv run tuya-rtsp-bridge auth add us-west you@example.com --password
```

The password prompt hides your input. The password is not accepted as a command
argument, logged, or saved. The client obtains a temporary login token and RSA
public key, transforms the password as required by the Go reference protocol,
and saves only the successful session. `--replace` protects existing sessions
in the same way as QR login. QR remains the default; `--qr` selects it explicitly.

The Go browser client sends regional markers such as AZ or EU in the API field
named countryCode. The Python default preserves that request format; it does
not infer a telephone code from your region or location. An explicit override
is available if your account requires another value:

```sh
uv run tuya-rtsp-bridge auth add us-west you@example.com --password --country-code 52
```

The override is sent unchanged in both login requests. Live code semantics and
account compatibility still need verification; current tests use mock responses
and dummy credentials. MD5 followed by RSA PKCS1 v1.5 reproduces the existing
Tuya protocol; it is not a local password-storage scheme.

## Managing saved accounts

Run these from the Python repository, using your own region and email:

```sh
uv run tuya-rtsp-bridge auth list
uv run tuya-rtsp-bridge auth test us-west you@example.com
uv run tuya-rtsp-bridge auth refresh us-west you@example.com
uv run tuya-rtsp-bridge auth refresh us-west you@example.com --password
uv run tuya-rtsp-bridge auth remove us-west you@example.com
```

`list` reads local account identities and last-login timestamps without network
access. It does not print cookie values, tokens, or user IDs.

`test` sends saved cookies to the same application-info endpoint used by the Go
client. It leaves local files unchanged and reports failures with a nonzero exit
code. A successful response is a limited API check; camera permissions and media
access still need discovery and streaming verification. Connection failures do
not establish that a session has expired.

`refresh` means signing in again, with QR approval by default. It requires an
existing account and supports the same `--qr`, `--password`, `--country-code`, and
`--timeout` options as login. The previous session survives cancellation or a
failed login. There is no background refresh or saved password.

`remove` asks for confirmation, then deletes the local session and that account's
cached cameras. Other local accounts are retained; the Tuya account and cameras
are unaffected. Use `--yes` to skip the local confirmation. Session and registry
updates are separate filesystem operations, not a transaction across both files.

Use the same global `--data-dir PATH` before `auth` when working with a custom
data directory. These commands are tested with isolated dummy files and mocked
responses; live account/session compatibility remains pending.

## Discovering cameras

Account lookup accepts different capitalization of the same email address. Existing
saved filenames/account keys are retained, including imported Go identities;
refreshing or removing an account uses that saved key. Do not rename session
files to change email capitalization. Different addresses that normalize to the
same filename are still rejected rather than merged.

After adding or importing an account, explicitly refresh its camera metadata:

```sh
uv run tuya-rtsp-bridge cameras refresh us-west you@example.com
```

This reads the owned-home list, each home's rooms and devices, and the shared
camera list using the saved session. Like the Go reference, it recognizes camera
categories `sp` and `dghsxj`. Repeated device IDs within one account are merged,
with the owned record taking precedence. The same device in another account
remains a separate account association.

This migration step requires a region and email, so it refreshes one account at
a time. It saves camera metadata and fresh capabilities in the private local
registry. Other accounts retain their metadata; safe unique existing RTSP paths
are preserved. Refresh assigns missing paths across the full registry and repairs
duplicate/unsafe paths, including those on other accounts when necessary. A complete successful empty result clears that account's cached
cameras; any request or response-validation failure leaves the registry unchanged.
Unlike the Go loop, discovery does not skip failed homes or shared-list requests.

For each camera, refresh also calls Tuya's `/api/jarvis/config` endpoint with
`devId` and a fresh hexadecimal `clientTraceId`, matching the Go protocol. It
validates and saves a normalized Go-compatible `skill` JSON string with video
codec/resolution/stream fields and audio codec/rate/channel/sample-size fields.
A separate `capabilities` object holds available support flags, protocol version,
and clarity values, including Tuya's `vedioClaritys` spelling. Unknown codec
numbers are retained; capability metadata does not prove actual media playback.

Connection configuration can contain auth values, local keys, and ICE
credentials. The fetch function returns that data in memory for future stream
setup; refresh saves only selected capability fields. It does not log or cache
raw configuration or credentials. Existing imported extra fields are retained;
this step does not scrub older private files. A configuration or skill parsing
failure on any camera preserves the whole previous registry.

Discovery does not open a camera stream or persist raw API responses; use the
HEVC rtsp start command below for playback verification. It does not print
device identifiers. Live account compatibility still needs verification;
tests use dummy accounts and mocked owned/shared responses.

## Inspecting cached cameras and paths

```sh
uv run tuya-rtsp-bridge cameras list
uv run tuya-rtsp-bridge cameras list --user ACCOUNT_KEY
uv run tuya-rtsp-bridge cameras info DEVICE_ID
uv run tuya-rtsp-bridge cameras info "Security Camera" --user ACCOUNT_KEY
uv run tuya-rtsp-bridge cameras info /Security_Camera
```

Use the account key shown by `cameras list` for `--user`. Both commands read local
files without contacting Tuya or changing the cache. List shows names, device IDs,
account keys, and stored paths. Info shows selected cached metadata, validated
media formats, and support flags; raw connection credentials are excluded.
Unlike the Go info command, this command does not fetch fresh configuration; use
`cameras refresh REGION EMAIL` first when an update is needed.

Info matches exact IDs/paths before exact names. Multiple matches produce an
error; use an account filter and a device ID or unique path to select a camera.
Missing cache/path data is reported without creating files.

Refresh assigns one URL-safe path segment per account/device association.
A unique `Security Camera` normally gets `/Security_Camera`, matching the Go
naming convention. Safe unique existing paths survive camera renames. Duplicate
names/paths get a stable hash suffix based on account and device identity, so the
same camera shared with different accounts still has distinct routes. Unique
existing paths win over newly discovered names. Unsafe imported paths are
regenerated. Names use ASCII URL-safe characters; empty/unusable names fall back
to a sanitized device ID. All path changes are saved with the refreshed registry.

These paths are used by the RTSP command below; actual camera playback still
needs verification. Imported paths are repaired only on an
explicit successful refresh; list/info never rewrite them. Concurrent registry
writers remain unsupported.

## MQTT signaling foundation

The internal `mqtt_config` module fetches temporary credentials from
`/api/jarvis/mqtt` and prepares `wss://HOST[:PORT]/mqtt` settings from the login
session's `domain.mobileMqttsUrl`. It uses the Go client's `web_<msid>` client ID
and username, `/av/u/<msid>` subscription topic, QoS 1, a 60-second keepalive, and
a clean session. Broker input currently accepts DNS-style hostnames with optional
ports, matching the Go response shape; full URLs and IPv6 literals are rejected.

The `signaling` module builds the Go-compatible nested JSON envelopes for offers,
ICE candidates, disconnects, resolution changes, and speaker controls. HEVC uses
stream number 0 for HD and 1 for SD, and enables the data channel. Other video
offers retain the selected stream type. Each camera gets an isolated random
32-hex session ID and `/av/moto/<motoId>/u/<deviceId>` publish topic.

Reply parsing matches session IDs, returns answer/candidate/disconnect events,
normalizes the candidate `a=` prefix and line endings, and ignores other sessions
or unknown event types. Incoming/outgoing messages have a 1 MiB size limit.
Credentials, SDP, ICE data, and signaling state remain in memory; there is no
command to print or persist them. Application redaction also covers MQTT IDs and
topics.

The framing helpers are used by the internal transport below. No command starts
a connection automatically. The GStreamer adapter below consumes these frames.

## MQTT-over-WebSocket transport

The internal `mqtt_transport` module uses [Paho MQTT](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html)
2.1.0, installed and locked through uv. It configures MQTT 3.1.1 over WebSockets
at `/mqtt`, verified TLS (certificate and hostname checks), a clean session,
QoS 1, and no automatic reconnection. It waits for successful subscription
acknowledgement before yielding a ready transport. Retry policy is a later task.

The plain-function API is `open_mqtt`, `add_session`, `publish_message`,
`next_event`, and `remove_session`. Paho callbacks run on its network thread;
replies are scheduled onto the owning asyncio loop. Queues, registered sessions,
and pending publishes are bounded (default limit 64), with a shared event budget
across cameras. Overflow ends the transport with an explicit error. Wrong topics
and unregistered sessions are ignored. One event consumer is allowed per camera.

Connect/subscription and publish acknowledgement waits default to 10 seconds;
event waits default to 30 seconds. Publishes use QoS 1 and are not retained.
Connection loss wakes pending waits. Cancellation removes pending publish/event
waiters, and removing a camera wakes its consumer. The context disconnects and
joins the Paho loop on exit, including failed startup.

Paho's thread join runs in a daemon helper with a bounded wait (operation timeout
plus one second). If an OS DNS/socket operation remains stalled, cleanup reports
a timeout; Python cannot forcibly kill that underlying thread. Callers must not
assume successful cleanup after that error. No executor worker is left waiting
on an unbounded join.

Tests use a real Paho client for configuration checks and a stub broker interface
with real callback threads for lifecycle/acknowledgement tests. No actual WSS/TLS
handshake or Tuya broker connection has been tested yet. There is no transport
CLI command. The internal WebRTC adapter uses this API; actual camera media
verification remains pending. Temporary passwords,
messages, and session state are not persisted or logged.

## GStreamer WebRTC negotiation

Internal `gst_runtime`, `webrtc_peer`, and `webrtc_signaling` modules now connect
the native peer to MQTT signaling using plain functions and small state dicts.
Native imports are lazy, so auth/cache commands do not require media bindings.
GStreamer operations run on a dedicated GLib context/thread; promises and bounded
callback events return to asyncio.

The peer uses maximum bundling, audio send/receive with PCMU/PCMA at 8 kHz, and
H.264 receive profiles matching the Go offer. HEVC also creates the ordered
`fmp4Stream` data channel with five retransmits. No audio capture or transmission
is started. HEVC control messages are handled as described below; channel binary data is
routed by the RTP/audio helper described below.

ICE settings accept STUN and credential-bearing TURN/TURNS URLs, with escaped
credentials and optional UDP/TCP transport queries. GStreamer has one configured
STUN property; the first STUN URL is selected, while all TURN entries are added.
Secure STUN is rejected explicitly. Real camera STUN/TURN compatibility is still
pending; the native test uses no external ICE servers.

`signaled_peer` registers a camera session, creates/sets its local offer, publishes
it, applies the remote answer, and exchanges candidates. Early remote candidates
are bounded and held until the answer is applied; local candidates are published
after the offer. The camera frame has no candidate m-line field, so incoming
candidates use bundled m-line 0, matching the reference's default. No SDP text
munging or redundant provisional-answer step is copied from Go; native tests
accept the direct answer. Camera-specific SDP compatibility remains unverified.

HEVC negotiation also waits for its channel metadata handshake before yielding.
Negotiation has a 30-second overall deadline, native operations default to 10
seconds, and cleanup has separate bounded waits. MQTT silence after connection is normal.
Peer/transport errors are observable through the returned failure future. Owners
must consume media events and monitor that future. Exit cancels signaling tasks,
sends a best-effort disconnect, unregisters the camera, disconnects native signal
handlers, closes the data channel, returns the pipeline to NULL, and stops GLib.
A blocked native call can still cause an explicit cleanup timeout.

Run the opt-in native smoke check on this configured Mac:

```sh
TUYA_NATIVE_TESTS=1 uv run --locked --extra media pytest -q -W error::RuntimeWarning
```

The native check runs in a bounded subprocess, creates synthetic offers, exchanges
an answer/local ICE between two GStreamer peers, runs the HEVC control handshake
against a synthetic camera, receives a dummy binary message, and checks cleanup.
It uses local ICE sockets but no camera, broker, or external STUN/TURN servers.
The normal suite skips this native check unless `TUYA_NATIVE_TESTS=1` is set.
Passing it proves local negotiation, not camera media playback. No live camera is contacted automatically during development.

## HEVC data-channel handshake

`hevc_channel` implements the working Go branch's control exchange on
`fmp4Stream`. The wire format matters: requests are JSON **binary** channel
messages, while camera replies are JSON **text** messages.

1. On channel open, send `{"type":"codec","msg":""}`.
2. On a `codec` reply, send `{"type":"start","msg":"frame"}`.
3. Parse the `recv` reply's `msg` string as nested JSON containing video/audio
   `ssrc` values, then send `{"type":"complete","msg":""}`.
4. Return `video_ssrc` and `audio_ssrc` only after that send succeeds.

The helper accepts SSRC zero, requires distinct unsigned 32-bit video/audio
identities, rejects missing/malformed metadata, and limits control replies to
64 KiB. Unknown controls and media arriving before valid metadata do not make the
stream ready. A duplicate open event does not resend the initial request.

The standalone helper defaults to a 10-second deadline; integration stays inside
`signaled_peer`'s overall negotiation deadline. Peer failure, timeout, failed
control sends, and cancellation propagate without reporting readiness. No raw
camera controls or stream identifiers are persisted or logged.

Tests exercise the full binary-request/text-reply exchange between two real local
GStreamer data channels using a synthetic camera peer. This verifies protocol
wiring, not actual camera video or audio. RTP parsing, SSRC-based packet routing, and PCM sample conversion are now
implemented below; the RTSP command is available for live playback verification.

## Incoming RTP and audio

`rtp_media.select_media` selects HD/SD by highest/lowest video pixel area, matching
the Go helper. It recognizes H264/H265 and uses the first advertised audio format.
Missing dimensions and unsupported codecs fail explicitly. No audio entry is
allowed for a video-only configuration.

`next_packet` consumes the completed HEVC connection's binary events, validates
RTP v2 (including CSRCs, header extensions, and padding), and routes by the
handshake's SSRCs. It returns normalized RTP bytes plus packet metadata:

- Video: payload type 96; compressed bytes remain unchanged.
- PCM codec 101: L16 payload type 97; 16-bit little-endian samples become network
  byte order, matching the working Go branch. Incomplete sample frames are dropped.
- PCMU 105 / PCMA 106: payload types 0 / 8, preserving payload bytes (8 kHz mono).

Marker, sequence, timestamp, SSRC, source lists, extensions, and padding are
preserved. Invalid/unmatched packets are counted and skipped; controls are
ignored. The overall packet deadline does not reset on junk packets. Peer failure
and cancellation wake/clean up pending queue waits. No packets are recorded or
logged by these helpers.

The native smoke test now sends synthetic video/audio RTP over the local data
channel and verifies routing plus the exact PCM conversion. Synthetic video bytes
are not a decodable camera stream, and the test does not establish audible audio.
Standard H264 WebRTC receive sinks, RTSP delivery, and actual camera validation
remain pending. The HEVC camera-connect/RTSP command below is now available for live verification.

## Trying your camera in VLC

Run from the Python repository. First log in and discover cameras if you have not
already done so (replace region/email with your account):

```sh
uv run tuya-rtsp-bridge auth add us-west you@example.com
uv run tuya-rtsp-bridge cameras refresh us-west you@example.com
uv run tuya-rtsp-bridge cameras list
```

If an account already exists, use `auth test` or `auth refresh` instead of adding
it again. The explicit Go-data import is another available starting point; no
private Go files are imported automatically.

Stop the Go server if it is using port 8554, then start the Python bridge:

```sh
uv run --locked --extra media tuya-rtsp-bridge rtsp start
```

When only one camera is cached, no camera argument is needed. Otherwise pass its
ID, exact name, or stored path; use the account key from `cameras list` when needed:

```sh
uv run --locked --extra media tuya-rtsp-bridge rtsp start /Security_Camera --user ACCOUNT_KEY --resolution hd --port 8554
```

The command fetches fresh MQTT/WebRTC credentials, connects the HEVC camera,
finishes its data-channel handshake, and waits for its first RTP packet. It then
prints the actual RTSP URLs. Open the printed `/hd` URL in VLC. The server exposes
the camera's base path and the selected resolution alias, binds to `127.0.0.1` by
default, and runs in the foreground; Ctrl+C closes camera/native resources.
The native media extra is needed for this command; Homebrew library discovery
is automatic on macOS. Auth/cache commands do not need native bindings.

Only the HEVC receive path is ready for this live check. The user's SD stream is
H264, whose WebRTC receive sinks remain pending; selecting it reports that
limitation. This is one camera/resolution per process, with a single upstream
connection shared by its RTSP viewers. It stays connected without viewers;
viewer-driven startup/idle shutdown and automatic retries are later tasks.

`--host LAN_IP` binds an explicit local LAN address for remote VLC/Home Assistant
clients; use that address in the printed URL. `--timeout` controls negotiation
and packet waits (default 30 seconds). The initial service has no RTSP password
configuration, so loopback is the default. RTSP session/client limits are 16.
Only the selected resolution alias is mounted, not simultaneous HD/SD upstreams.

Compressed RTP enters appsrc, is depayloaded/repayloaded by GStreamer, and is sent
over RTSP TCP interleaving or UDP; no production video encoder/decoder is used.
Incoming PCM has already had the baseline byte-order correction. Input queues
are bounded; overflow or loss of input exits with an error. Single-packet and
aggregation-packet codec parameters are cached for late viewers; fragmented
parameter sets still need camera-specific verification.

The opt-in local RTSP test generates HEVC video and PCM audio, checks both TCP
and UDP with ffprobe, and decodes both with FFmpeg. Its x265 encoder is a test
source only, not part of the bridge pipeline. These test tools are already
available on this Mac, but are not Python/runtime dependencies. Actual Tuya
broker/camera video and audible sound remain unverified. If the live check fails,
report the command's final error without sending credentials or raw SDP.

## Development

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

Use `uv add <package>` for runtime dependencies and `uv add --dev <package>`
for development tools. Keep `uv.lock` in version control.

Prefer small modules and straightforward functions. Add native media dependencies
when the GStreamer milestone begins; they are not required for CLI help or tests.

## Resuming migration

Read [MIGRATION_PLAN.md](MIGRATION_PLAN.md) for the current checkpoint, evidence,
and next task. Complete one reviewable step, update the plan, and wait for the
user to say **continue** before starting another step.

## License and attribution

This project uses the [MIT license](LICENSE), preserving the original
Tuya IPC Terminal notice alongside the Python project's copyright notice.
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) records the original project,
working reference commit, go2rtc provenance, and retained license texts.
Separately installed dependencies keep their own licenses.

### Diagnosing interrupted audio

The server prints selected video/audio codecs, the first packet for each media
type, RTSP client connect/disconnect and DESCRIBE/SETUP/PLAY/PAUSE/TEARDOWN request
events. Request events show that a request reached the server; they do not prove
that the player decoded it. Every ten seconds while packets arrive,
`camera_packet_summary` reports cumulative input packet counts and malformed or
unmatched packets, plus the largest observed audio arrival gap during that
interval and time since the last audio packet. These are input observations,
not client delivery or audio quality measurements. No raw SDP, credentials,
client addresses, or media content are logged.

Stop with **Ctrl+C**. **Ctrl+Z suspends the whole process**, stopping media delivery
and freezing playback. If suspended, run `fg`, then Ctrl+C to stop cleanly.

If audio cuts out, keep the server running in the foreground and compare `/hd`
playback over VLC's default transport and its RTP-over-RTSP/TCP option. Share
the codec and packet-summary events around a freeze; do not share saved session
files. Codec mapping/PCM byte swapping already match `fix/rtsp-audio`; audio
timing through GStreamer still requires real-camera verification.

Audio now uses [GStreamer's `rtppassthroughpay`](https://gstreamer.freedesktop.org/documentation/rtp/rtppassthroughpay.html)
to relay the normalized RTP packets directly, preserving the camera's timestamps,
sequence numbers and sample bytes. The PCM byte swap and payload-type mapping
still happen before this relay. Audio is no longer depayloaded, repayloaded or
scheduled by a newly constructed sample clock. Video still uses its compressed
RTP depay/pay path.

This supersedes the earlier sample-clock presentation-time change, which did not
resolve the user's live slow/incomplete speech. In a local burst test, that
pipeline held some packets for 364 ms; direct RTP relay reduced the measured
maximum to 3 ms, with no missing samples in either case. These measurements cover
local relay delay, not camera/cloud latency or VLC playback. Native tests verify
unchanged RTP for L16/PCMU/PCMA across bursts and timestamp wrap, plus complete
samples and bounded delay through a real RTSP TCP client. The user confirmed that this change restored working audio on the baseline
HD HEVC/L16 camera. Extended stability and other camera/codec combinations still
require verification.

`doctor` now checks 20 plugins, including `rtppassthroughpay` (GStreamer 1.24+).
The existing tested Homebrew GStreamer 1.28.8 includes it; no new Python dependency
or separate media service is introduced.
