# Python migration plan

## 1. Purpose and current checkpoint

Build a maintainable Python replacement for Tuya IPC Terminal in a **separate repository**, preserving the working camera video and audio from `fix/rtsp-audio`.

This document is the migration's source of truth. Future sessions must resume from it without relying on conversation history. Update it as work proceeds.

**Document status:** This is the detailed milestone/evidence record in the Python repository. README.md is the current operational source of truth and future-agent handoff; update its checkpoint alongside this plan. Historical session entries are not the current instruction to proceed.

**User stopping point (2026-10-19):** Feature migration is intentionally stopped at working HD video/audio commit `937beb7`. Do not resume feature work unless the user explicitly requests it. Timed stability tests remain unverified; optional validation does not require new features or installations.

| Item | Current state |
|---|---|
| Plan location | `tuya-rtsp-bridge/MIGRATION_PLAN.md` |
| Reference checkout | `../tuya-ipc-terminal` |
| Reference repository | `https://github.com/gabri3l0/tuya-ipc-terminal` |
| Original upstream | `https://github.com/seydx/tuya-ipc-terminal` |
| Reference branch | `fix/rtsp-audio` |
| Reference commit | `a1bcf664a8277dbe3d375d823c1fe6255ea01049` |
| Original upstream comparison | `d65b3e9` |
| Working behavior | User confirms camera video/audio work in VLC and reports cross-network viewing. Latest diagnostic run selected direct UDP; the earlier cross-network run's route was not recorded. Repeated media cutoff about 600 seconds after connection remains unresolved |
| Camera model and codecs | Model pending. Live log: HD HEVC, RTSP H265/90000, L16/8000/1. Cached HD dimensions: 1280×720; not independently decoded |
| Working resolution and transport | `/hd`; VLC uses RTP/AVP over UDP, confirmed by user-provided SETUP log |
| Existing verification | Fresh `go test -count=1 ./...` passed on the reference commit; RTSP tests took 0.504 s |
| Python implementation | M1 foundation implemented: CLI/doctor, logging/redaction, storage, explicit Go import, native media dependencies, licensing, uv.lock/tests/docs. M2 regions/HTTP/cookies and QR/password login implemented with mocked verification; account/session commands, owned/shared discovery, media capabilities, cached list/info, and unique paths verified locally; M3 MQTT credential/settings/framing foundation mock verified; Paho WSS transport implemented with stub/thread verification; GStreamer peer/MQTT signaling, HEVC handshake, and RTP/PCM routing implemented with synthetic native proof; HEVC foreground RTSP/bootstrap implemented with native TCP/UDP decode proof; user confirms camera playback works after direct audio RTP relay; HD HEVC/L16 first-playback proof achieved, timed stability and full parity remain open |
| Python checkout | `.` (this repository) |
| Python branch | `docs/raspberry-pi-quick-testing-guide`, tracking `origin/docs/raspberry-pi-quick-testing-guide`; contains the Raspberry Pi testing guide plus the Linux systemd user-service implementation for the bridge |
| Python remote | `https://github.com/gabri3l0/tuya-rtsp-bridge.git`; `main` tracks `origin/main` |
| Python initial commit | `4eded3c` — Initialize Python package with uv; pushed successfully |
| Next task | Linux systemd user-service support for the bridge is implemented on the Raspberry Pi docs branch: `service install/start/status/stop/uninstall`, private `stdout.log`/`stderr.log` files, lingering hint and 28 mocked service/CLI tests. Await PR merge and real Raspberry Pi validation of service installation, lingering, boot startup, camera playback and outage recovery. Mac launchd service remains installed/running with visible/audible display, terminal independence, login startup and 24-hour stability awaiting tester confirmation. Raspberry Pi camera playback, hardware decoding, audio output, host reboot and display autostart remain pending |

Do not treat unrecorded camera details as evidence of incompatibility. Establish them during baseline testing.

## 2. Decisions and implementation boundaries

- Use the separate repository `tuya-rtsp-bridge` beside the reference checkout. Initial scaffold is pushed to GitHub; the migration plan and CLI/dev-tool changes are included in the user-requested local commit titled `Set up Python CLI and migration workflow`. No push was requested for that commit. Writes here require filesystem approval while the active workspace is the Go checkout.
- Use `uv` for environment management, dependencies, lockfiles, and running commands.
- Prefer small modules, straightforward functions, and simple data structures. Avoid complex classes, inheritance, factories, or unnecessary abstraction; use classes only where required by a library or where they clearly simplify state.
- Work one reviewable step at a time. After completing a step and updating this document, stop and wait for the user to say “continue” before the next step. Explain what changed, its purpose, and how it was verified.
- Commit only on an explicit user request; “continue” does not authorize committing. Include `Co-authored-by: Codex <codex@openai.com>` on requested commits. Do not push unless requested.
- Keep all application code in Python. Native media libraries are allowed; a separately running media service is not the selected architecture.
- Start with Python 3.12+, `asyncio`, HTTPX, Paho MQTT, `cryptography`, Click, and pytest.
- Use GStreamer through PyGObject for WebRTC and RTSP. Its `webrtcbin` exposes RTP streams and data channels, which suit the existing compressed-media workflow. See [official documentation](https://gstreamer.freedesktop.org/documentation/webrtc/).
- Run GStreamer's GLib loop in a dedicated thread; exchange events with `asyncio` through thread-safe scheduling and bounded queues.
- Prove the actual camera's media path before expanding the implementation. If GStreamer cannot reproduce it, record the failure and revise this plan before changing the architecture.
- Preserve compressed video without decoding/re-encoding by default. RTP depayloading and repayloading are allowed.
- Validate macOS first, matching the current environment; validate Linux before migration completion.
- Preserve the Go checkout as a runnable reference. Do not change its working implementation or move its private session files.
- Preserve MIT notices and credit seydx. Review go2rtc-derived material and retain applicable notices for reused or translated portions.
- No PTZ, recording, playback, ONVIF, web UI, or offline-only operation in this migration: the Go application does not implement those workflows.
- Two-way audio is a parity task with an explicit compatibility result; it is not assumed to work because the code contains a backchannel.

### Authorized code restructuring (2026-10-20)

The user requested a clearer package layout before any further feature work,
approved grouping modules first and separating audio/video helpers afterward,
and requested implementation of that plan. Preserve functions and dictionaries;
do not add class frameworks, features, dependency upgrades, or compatibility
wrappers for internal import paths. Preserve private data and the Go checkout.

1. **Branch preparation (complete):** create `feature/organize-python-packages`
   from local `main` at `cc9c202` and preserve the pending README/plan changes.
   Update both documents, verify Git state and whitespace, then wait for continue.
2. **Group modules (complete):** add minimal package initializers and move existing code
   into the following packages, updating imports, tests, monkeypatch targets,
   and native probe scripts together:

   | Package | Existing modules / destination names |
   |---|---|
   | `cli` | `cli.py` → `main.py`; `auth_cli.py` → `auth.py`; `cameras_cli.py` → `cameras.py`; `rtsp_cli.py` → `rtsp.py` |
   | `auth` | `sessions.py`, `qr_auth.py`, `password_auth.py` |
   | `cloud` | `tuya_http.py`, `cookies.py`, `regions.py` |
   | `cameras` | `discovery.py`, `camera_config.py`, `camera_paths.py` |
   | `data` | `storage.py`, `importer.py` |
   | `signaling` | `mqtt_config.py`, `mqtt_transport.py`, `signaling.py` → `messages.py` |
   | `media` | `rtp_media.py` initially intact; `webrtc_peer.py`, `webrtc_signaling.py`, `hevc_channel.py` inside `media/webrtc` |
   | `streaming` | `camera_stream.py`, `rtsp_server.py` |
   | `runtime` | `gst_runtime.py`, `native_libraries.py`, `diagnostics.py` |

   Keep root `__init__.py`, `__main__.py`, and `logging.py`. Change the console
   entry point to `tuya_rtsp_bridge.cli.main:main` and update `__main__.py`;
   preserve commands, options, defaults, storage formats, and lazy native imports.
3. **Separate media helpers (complete):** replace `media/rtp_media.py` with `audio.py`
   (codec mappings, PCM byte swapping, audio RTSP pipeline fragment), `video.py`
   (video selection, video pipeline fragment, parameter-packet caching),
   `formats.py` (combined media selection), and `rtp.py` (parsing, SSRC routing,
   payload-type normalization, packet delivery). Keep RTSP lifecycle/queues in
   `streaming/rtsp_server.py`; preserve dictionary shapes, validation, and RTP
   behavior. Update existing tests and document where future changes belong.

After each code step, use uv to run existing tests, Ruff lint/format checks,
and whitespace checks. Verify wheel packaging includes nested packages. After
the media split, run native tests and doctor, preserving audio timestamp,
sequence, sample, burst/wrap, TCP/UDP, and video decoding coverage. Real-camera
playback is a separate user confirmation, not implied by synthetic tests.
Keep `uv.lock` tracked and unchanged unless a tooling change requires justification.
Update README and this plan at every checkpoint, then wait for continue.
Do not commit or push without an explicit request.

### Target structure and interfaces

Use a Python package with separate CLI, storage, Tuya HTTP, MQTT signaling, media, and stream-management modules.

Expose these application interfaces:

- Tuya HTTP functions: authenticate, validate session, discover devices, retrieve connection configuration.
- Signaling functions: exchange offer, answer, candidates, controls, and disconnect messages.
- Media functions: start/stop a camera connection and expose media plus connection events.
- Stream-management functions: share sessions by account/device/resolution and release unused sessions.
- RTSP functions: mount camera paths and coordinate viewer lifecycles.

These are module responsibilities, not requirements to implement classes.

Retain the existing `auth`, `cameras`, and `rtsp` command groups. Add explicit `--data-dir` and `--host` configuration; retain port `8554`.

Default to loopback binding. Document how to bind a LAN interface for remote VLC or Home Assistant access.

## 3. Ordered milestones

Every milestone requires recorded evidence before its checkbox is completed.

### M0 — Preserve and reproduce the working baseline

- [x] Save the migration plan in the reference checkout.
- [x] Record the reference commit and relevant changes in this document.
- [x] Create the local Python repository and transfer the authoritative plan there.
- [x] Run fresh Go tests with `go test -count=1 ./...`.
- [ ] Record camera model, video/audio codec metadata, OS, VLC version, resolution, and transport without credentials or device identifiers.
- [x] Record exact reproducible server/player commands with placeholders for private values.
- [ ] Confirm video and audible audio together for 10 minutes.
- [ ] Record first-picture delay, noticeable audio delay, and reconnect behavior as comparison observations.
- [ ] Capture only sanitized configuration/SDP/signaling fixtures needed for tests. Do not commit raw logs, credentials, ICE secrets, or recordings.

**Exit:** Another session can reproduce the Go success using written instructions.

### M1 — Bootstrap the Python application

- [x] Add `pyproject.toml`, package layout, CLI entry point, pytest, Ruff, and installation instructions.
- [x] Install and verify PyGObject, GStreamer WebRTC/RTSP bindings, and required plugins on macOS.
- [x] Add a diagnostic command that reports missing media dependencies clearly.
- [x] Add structured logging with secret redaction.
- [x] Implement session/registry storage with restrictive permissions and atomic writes.
- [x] Add an explicit import command for existing Go JSON data; copy rather than modify the originals.
- [x] Ignore default `.tuya-data/`, `.env` files, virtual environments, and development caches; review additional private paths when storage/import is implemented.
- [x] Add LICENSE and third-party attribution documentation.

**Exit:** A fresh environment can install the package, run help/diagnostics, and read/write isolated test data.

### M2 — Authentication and discovery

- [x] Implement the six regional endpoints.
- [x] Implement QR token generation, terminal rendering, polling, and session persistence (mock verified; live mobile-app login still pending).
- [x] Implement password login using the existing MD5-then-RSA protocol (mock verified; live login pending).
- [ ] Validate required country/region parameters against actual responses; do not copy the Go parameter assumptions blindly.
- [x] Implement session testing and explicit reauthentication (mock verified; limited Go-compatible app-info check, live verification pending).
- [x] Discover owned/shared cameras and deduplicate within accounts (mock verified; live account verification pending).
- [x] Retrieve camera skills and WebRTC configuration (mock verified; raw connection data transient, capability allowlist cached; live verification pending).
- [x] Implement camera list/info and collision-safe RTSP paths (cached local views and explicit refresh assignment verified).
- [x] Preserve safe existing paths where unique; add stable account/device suffixes where names/paths collide (local tests).
- [x] Verify discovery with the user's account (user reached cached-camera startup and working playback after discovery fixes; shared-camera coverage still mock-only).

**Exit:** Python independently authenticates and discovers the working camera.

### M3 — Prove camera media compatibility

- [x] Fetch temporary MQTT credentials and prepare validated WSS/topic settings (mock verified; no broker connection).
- [x] Build Go-compatible offer/candidate/control envelopes and parse session-matched reply events (pure-function tests; no media engine integration).

- [x] Implement MQTT over WSS, temporary credentials, subscriptions, and per-session message routing (Paho/stub/thread tests; live broker handshake pending).
- [x] Reproduce Tuya offer/candidate framing and answer processing (MQTT/native adapter implemented; mocked flow and synthetic native peers verified, actual camera pending).
- [x] Implement ICE server configuration and bounded connection timeouts (URI conversion and local native negotiation verified; real STUN/TURN/camera compatibility pending).
- [x] Reproduce the baseline camera's actual media path first (user confirms HD HEVC/L16 playback works after direct audio RTP passthrough).
- [ ] Support standard H.264 RTP tracks.
- [x] Complete the HEVC fmp4Stream codec/start/recv/complete control handshake and validate video/audio SSRC metadata (native synthetic-camera proof plus user-confirmed baseline camera playback).
- [x] Implement HEVC fmp4Stream SSRC-based RTP separation (synthetic native packets and user-confirmed baseline camera playback).
- [ ] Apply SDP adjustments only when the new engine requires them; record why each adjustment exists.
- [x] Confirm both video and audio packets arrive, with codec metadata matching the baseline (user logs H265 plus L16/8000/mono/PT97 and confirms playback after direct relay).
- [ ] Clean up partially initialized resources on every failed connection.

**Exit:** Python receives the working camera's media without Go running. If unsuccessful, record the exact blocker here before further feature work.

### M4 — Deliver working RTSP video and audio

- [ ] Expose `/camera`, `/camera/hd`, and `/camera/sd`.
- [ ] Select advertised codecs for the requested resolution.
- [x] Feed compressed media into the GStreamer RTSP service without video transcoding (local generated HEVC verified; user confirms baseline camera playback).
- [x] Implement RTSP TCP interleaving and UDP (native ffprobe verifies both; FFmpeg decodes video/audio over TCP; real VLC check pending).
- [x] Delegate UDP transport/peer delivery to GstRtspServer (local UDP stream check passed).
- [x] Match advertised RTP payload types to outgoing packets (native H265 PT96 and L16 PT97 verified).
- [x] Preserve PCM handling from the branch: codec `101` maps to L16, payload `97`, 8 kHz mono, with the baseline byte-order conversion.
- [x] Preserve PCMU `105 → 0` and PCMA `106 → 8` (packet/launch tests; live formats pending).
- [x] Record unsupported formats explicitly instead of silently labeling them PCMU.
- [ ] Verify synchronized picture and audible audio in VLC for 30 minutes.

**Exit:** The Python application replaces the user's current Go viewing workflow.

### M5 — Lifecycle and remaining parity

- [ ] Share one upstream session per account/device/resolution across viewers.
- [ ] Close unused sessions after a five-second grace period; cancel shutdown if a viewer returns.
- [ ] Ensure slow viewers cannot block other viewers.
- [ ] Implement bounded retries and resource cleanup after MQTT/WebRTC failures.
- [ ] Handle expired sessions with actionable reauthentication instructions.
- [ ] Complete account management, camera filtering, capability reporting, and endpoint listing.
- [ ] Define online filtering as a live connectivity check when requested; do not infer it from cached discovery.
- [ ] Implement working cross-process `rtsp status` and `stop` using a local authenticated control mechanism.
- [ ] Run the service in the foreground under a service manager; do not reproduce the broken daemon flag.
- [ ] Implement the audio backchannel and speaker control; document compatible clients and hardware.
- [ ] Record two-way audio as verified, unsupported by the test hardware/client, or incomplete—never implicitly passed.

**Exit:** All implemented Go capabilities have a corresponding verified Python behavior or an explicit compatibility limitation.

### M6 — Validate, document, and finish migration

- [ ] Run the acceptance matrix below and resolve failures.
- [ ] Complete a two-hour VLC video/audio soak test.
- [ ] Test Linux installation and camera playback.
- [ ] Document setup, native dependencies, data import, commands, service management, and troubleshooting.
- [ ] Document cloud dependency, credential handling, license attribution, and known limitations.
- [ ] Produce a repeatable installation and startup procedure.
- [ ] Record user confirmation that Python replaces the working Go setup.
- [ ] Mark migration complete only after required tasks are complete and limitations are accepted.

## 4. Regression requirements and acceptance tests

The Python implementation must preserve the branch's fixes, rather than porting upstream `main` alone.

| Behavior | Required evidence |
|---|---|
| Resolution-specific codecs | HD/SD advertise the selected stream's codec |
| Camera path lookup | Exact matches win; case-insensitive fallback works |
| Video RTP payload | Output agrees with SDP; branch used payload `96` |
| Audio RTP payload | PCM, PCMU, and PCMA agree with SDP |
| PCM byte order | Known sample bytes produce expected network-order L16 without modifying the input buffer |
| UDP target | A separate local receiver gets packets at its own address |
| Startup concurrency | A waiting camera connection does not block unrelated clients |
| Cleanup concurrency | Disconnect/cleanup does not deadlock stream management |
| HEVC data channel | Handshake, malformed packets, and SSRC routing have fixture coverage |
| Multiple viewers | Two VLC viewers work; closing one preserves the other |
| Idle shutdown | Last viewer closes session after grace period; reconnect cancels shutdown |
| Failure recovery | Offline camera, dropped connection, expired session, and interrupted startup clean up predictably |

Use unit tests for protocol transformations and lifecycle behavior; local integration tests for RTSP transports; real-camera tests for interoperability.

Do not claim real-camera coverage from mocks. Record codecs without available hardware as fixture-tested only.

### Reference changes to preserve

- `a1bcf66`: correct audio payload mapping, PCM L16 advertisement, and 16-bit PCM byte swapping.
- `e5340a9`: synchronize RTSP stream and RTP forwarder state.
- `94a4182`: map HEVC RTP payload type to the SDP payload type.
- `f7641f0`: add HEVC forwarding diagnostics.
- `a6d93ff`: send UDP RTP to the RTSP client's address.
- `500fbf7`: avoid blocking RTSP clients during WebRTC startup.
- `e2463f3`: advertise the codec for the requested resolution.
- `23c1fc1`: case-insensitive camera path fallback.
- `fe48e18`: reduce server-lock contention during client cleanup.

Primary source references: `pkg/rtsp/bridge.go`, `pkg/rtsp/forwarder.go`, `pkg/rtsp/protocol.go`, `pkg/rtsp/server.go`, and `pkg/rtsp/server_test.go`, at the recorded baseline commit.

## 5. Resume instructions and progress records

### At the beginning of every session

1. Read README.md for the current stopping point, then this detailed plan.
2. Inspect Git branch/status and the most recent commits in the implementation repository.
3. Confirm the current checkpoint against actual files and test results.
4. Respect the stopping point in README.md. Resume an incomplete task only when the user explicitly requests work; distinguish validation/fixes from feature migration.
5. Read the reference Go code at the recorded commit when behavior is unclear.
6. Request only missing camera observations or decisions that block the next step.

### Before stopping a session

Update this document with:

- Completed checkboxes backed by evidence.
- Active milestone and exact next task.
- Relevant commit hashes and working commands.
- Test results, separating automated and real-camera verification.
- Failures, blockers, and attempted solutions.
- Dependency versions that worked.
- Decisions and their reasons.

Keep secrets and sensitive camera information outside this document. Write commands with placeholders. Do not mark planned work complete merely because it is documented.

### Current handoff

- **Active milestone:** STOPPED BY USER CHOICE at working playback checkpoint `937beb7`; M3/M4: baseline HD HEVC/L16 camera playback now works per user confirmation after direct audio RTP relay. H264/SD compatibility and timed stability acceptance remain open. M1 implemented; M2 code implemented with mocked/local evidence, but live acceptance and country/region validation remain open. M0 hardware/timed observations stay open.
- **Completed:** Source review; baseline commit identified; user confirms VLC video/audio; separate Python repository created with uv and pushed on main; authoritative migration plan transferred here.
- **Latest step:** Added Linux systemd user-service support for the HD bridge on `docs/raspberry-pi-quick-testing-guide`, with private stdout/stderr logs, linger detection/hint, platform dispatch in the existing `service` CLI and mocked unit tests. Simplified the main README into purpose, supported platforms/features, architecture diagram, module responsibilities, foreground-vs-background usage and links; moved platform steps to `docs/macos.md` and `docs/raspberry-pi.md` while keeping `THIRD_PARTY_NOTICES.md` as the legal/acknowledgements reference. Earlier work: user confirmed Mac video/audio recovery after Wi-Fi loss, camera power loss and bridge restart, including continued playback through another ten-minute reconnect; accepted actual-frame display monitoring, startup-exit retries and RTSP overflow viewer reset. Status/stop is already committed as c1352c3. Original recovery, H264/SD and Mac service stash backups are preserved.
- **Next action:** Open/merge the Raspberry Pi docs and Linux systemd service PR, then validate on the real Raspberry Pi: `service install`, `sudo loginctl enable-linger <user>`, `service start`, `service status`, playback, reboot without login, network/camera recovery, logs and `service uninstall`. Real Pi service acceptance has not been performed by the agent. Mac launchd service remains installed/running; await user confirmation of display video/audio, terminal independence and login startup using docs/macos.md.
- **Then:** Raspberry Pi HD/audio/display validation, display autostart, 24-hour stability and host reboot acceptance; optional broader viewer isolation, multiple physical cameras, H264/SD compatibility and two-way audio only on request. Saved-account expiration still requires user reauthentication when rejected; live login method/region-country coverage remains incomplete.
- **First playback status:** User confirms the baseline HD camera works with direct audio forwarding. This establishes first playback, not long-duration/full-migration acceptance.
- **Pacing preference:** User asked why progress took so long. Keep updates short and combine related work into concrete usable steps while preserving one-step review/explicit-commit workflow.
- **Known uncertainties:** 24-hour stability, startup delay, hardware decoding/performance and boot/display behavior on Raspberry Pi. Mac outage recovery is user-confirmed; synthetic native TCP/UDP checks remain separate evidence. HD dimensions are sourced from cached capabilities.
- **Blockers:** No implementation blocker recorded. Real-camera and room-display acceptance is performed by the user; preserve the Go reference checkout and private sessions.
- **IDE settings:** `.idea/` is ignored at the user's request; its files remain untouched.

### Python scaffold verification

Run from the Python repository:

```sh
uv sync --locked
uv run --locked tuya-rtsp-bridge --help
uv run --locked tuya-rtsp-bridge --version
uv run --locked python -m tuya_rtsp_bridge --help
uv run --locked pytest -q
uv run --locked ruff check .
uv run --locked ruff format --check .
```

All passed for the CLI scaffold. Tests verify installed console/module entry points, not camera functionality. Native media dependencies have subsequently passed the checks below. Future work should add only dependencies used by the active milestone.

### Native media dependency verification

- Native packages: official Homebrew core `gstreamer` 1.28.8_1, `gobject-introspection` 1.86.0_4, `libnice` 0.1.24, `libnice-gstreamer` 0.1.24, and `libffi` 3.8.0. Homebrew installed/upgraded transitive system dependencies, including its Python tools/global python3 link. Project `.python-version` remains 3.12.
- Project media extra: PyGObject 3.58.1 and Pycairo 1.29.2 locked through uv; Python 3.12.12 remains isolated in `.venv`.
- Reproduce setup with the README's macOS commands: Homebrew libraries, `PKG_CONFIG_PATH` for Homebrew libffi, `DYLD_FALLBACK_LIBRARY_PATH` for Homebrew lib, and `uv sync --locked --extra media`.
- Initial PyGObject build failed because macOS libffi metadata referenced missing `ffi.h`. Using Homebrew libffi fixed the build; no compiler or shell-profile edits were made.
- Initial Python imports could not locate GLib dylibs. A command-local Homebrew library fallback path fixed imports.
- Initial plugin check found `nicesrc` and `nicesink` missing: GStreamer's libgstnice symlink pointed to the separately packaged `libnice-gstreamer`. Installing that official formula fixed the check.
- Passed imports: Gst, GstApp, GstRtp, GstSdp, GstWebRTC, GstRtsp, GstRtspServer (all namespace version 1.0); GStreamer runtime 1.28.8.
- Passed factories: webrtcbin, nicesrc/nicesink, dtlssrtpdec/dtlssrtpenc, sctpenc/sctpdec, appsrc/appsink, and RTP pay/depay for H.264, H.265, L16, PCMU, and PCMA (19 total).
- Created `webrtcbin` and `GstRtspServer.RTSPServer` objects successfully; did not attach listeners or contact the camera. Factory checks do not prove Tuya interoperability.
- First broad plugin scans produced macOS/GTK warnings and gst-inspect timeout; the final Python verification after installing ICE completed successfully without those errors. Record any recurring plugin-scan issue in the diagnostic step rather than hiding it.
- `uv sync --locked --extra media`, CLI help, `uv run --locked --extra media pytest -q` (2 passed, 0.18 s), Ruff check, Ruff format check, and Git whitespace check passed.

### Dependency diagnostic command

After the README's macOS environment setup:

```sh
uv run --locked --extra media tuya-rtsp-bridge doctor
```

- Exit 0 means all seven GI namespaces, 19 required plugin factories, and WebRTC/RTSP object creation succeeded. It does not prove camera interoperability.
- Exit 1 gives setup guidance for missing PyGObject, native imports/loader paths, plugins, worker crash, unreadable output, or a 30-second timeout. The command does not contact cameras or open listeners.
- Native checks run in a separate Python process; optional GI imports do not affect root CLI help/version.
- Verified healthy environment, actual missing media extra, actual missing macOS library path, and CLI help without the media extra. Restored the media environment afterward.
- Seven automated tests passed (0.20 s), including worker crash/invalid output, timeout, and CLI success/failure status; Ruff lint/format and Git whitespace checks passed.

### Structured logging verification

- `--log-level DEBUG|INFO|WARNING|ERROR` is a global option before the command; INFO is default. JSON events go to stderr and command results stay on stdout.
- Uses standard-library logging with three small functions: configure the application logger, redact JSON-like data, and emit an event. No custom logger classes or new dependencies.
- Sensitive keys include passwords/tokens/cookies/authorization/session data, SDP/ICE material, raw headers/body/payload, and identifying account/device fields. Nested dictionaries/lists are copied without mutating callers' data.
- Entire strings matching recognized credential labels, Bearer headers, URL credentials, or signaling lines are masked. Unknown objects such as exceptions emit only type names. This does not claim to detect arbitrary unlabeled secrets in text.
- Use fixed event names and small metadata fields. Native/third-party output and plain command messages are outside the application event redaction boundary; never forward raw requests or camera logs into those outputs.
- Tests cover dummy secret fields/text, nested data without mutation, output JSON without dummy secrets, exception safety, log filtering, repeated logger configuration without duplicate output, and CLI stdout/stderr separation.
- Passed `uv run --locked --extra media pytest -q` (34 passed, 0.22 s), Ruff lint/format, whitespace checks, and the real doctor command with DEBUG logs and the documented macOS library path.

### Local storage verification

- `storage.py` uses functions and plain dictionaries; no storage classes or new dependencies. Account/session and registry keys match the Go reference JSON field names.
- Default location is `.tuya-data` in the current directory. Global `--data-dir` selects a dedicated folder; selecting it or reading missing data does not create it.
- Writes serialize first, create/tighten the dedicated directory to 0700, write a same-directory temporary file at 0600, flush/fsync it, and atomically replace the destination. Failed writes clean up temporary files; original files survive serialization/replacement errors.
- Account key format matches Go for later import. Unsafe filename components and collisions between distinct identities with the same sanitized key are rejected rather than overwriting another account.
- Session operations: save/get/list/remove. Registry operations: get/save/filter/update per account. Removing an account also removes its cached cameras, preserving others.
- Missing files have explicit empty results; malformed JSON, invalid UTF-8, incorrect basic shapes, mismatched account identities, and symlinked files/directories fail without including raw content in errors. Empty Go camera arrays serialized as null are accepted.
- Atomicity is per file. Cross-file account deletion and concurrent writers are not transactional; one writer at a time is the current supported model. Directory/file permissions protect plaintext sessions; storage is not encrypted.
- All storage tests use temporary dummy data. Actual Go session files and cached registry were not imported, modified, or logged.
- Final `uv run --locked --extra media pytest -q`: 55 passed (0.44 s). Ruff lint/format and Git whitespace checks passed.

### Go-data import verification

- New function-based `importer.py` and top-level `import-go SOURCE [--dry-run]` command. The global `--data-dir` selects the target; default is the Python checkout's `.tuya-data` when run there.
- Purpose: reuse saved Go account sessions and camera metadata in Python without retyping credentials or changing the working Go setup. Import does not contact Tuya, refresh sessions, or enable streaming; sessions may still be expired.
- Source must be a Go data folder with at least one valid account session. Registry is optional; if present, camera account references and timestamp shape must be valid. All source data is checked for supported JSON values before writes.
- Source/target overlap and symlink directories are rejected. Target must contain no user session files or registry; repeats refuse to overwrite. There is no merge/force mode.
- `--dry-run` reports counts and writes nothing. Actual copy uses existing private atomic-write helpers. New optional keyword timestamps on storage save functions preserve original `lastRefresh`/`lastUpdated` instead of making copied sessions look fresh.
- CLI/log output contains counts, not account identifiers/cookies. Filesystem errors use generic output without raw paths. Multi-file imports are not transactional: I/O failure may leave a partial target, while source data remains intact. Retry into a new empty folder.
- Verified source content/permissions remain unchanged, destination 0700/files 0600, exact session/registry round trips, timestamp preservation, dry-run, repeat rejection, overlaps, corrupt input, missing account references, symlink source, source without cameras, nonfinite JSON, and interrupted copy failure reporting.
- Used only temporary dummy accounts, cookies, and camera IDs. No actual Go session files were read or imported by this implementation step.
- Final `uv run --locked --extra media pytest -q`: 71 passed (0.31 s). Ruff lint/format, installed `import-go --help`, and Git whitespace checks passed.

### License and distribution verification

- LICENSE declares MIT for Python work (Copyright 2026 Gabriel Soto) and retains the original Copyright 2025 seydx and permission text.
- THIRD_PARTY_NOTICES.md preserves the exact original MIT notice, links the pinned reference commit, and records go2rtc provenance with its MIT copyright notice (2022 Alexey Khit). It distinguishes reference provenance from code currently ported or bundled.
- The Go reference contains go2rtc-marked helpers; these are not directly translated/bundled as Python runtime files at this checkpoint. Future adaptations must preserve/verify applicable notices. Separately installed dependencies retain their own licenses.
- `pyproject.toml` declares `license = "MIT"` and explicitly includes LICENSE and THIRD_PARTY_NOTICES.md via license-files.
- Passed `uv sync --locked --extra media`, `uv build`, and direct archive checks: wheel and source include both notice files byte-for-byte; wheel metadata reports License-Expression MIT and both License-File entries; no private runtime directories were bundled.
- Runtime code was unchanged by the licensing step, so the 71-test importer verification remains the latest runtime test result; no redundant tests added for documentation.
- Initial edit script used an incorrect relative reference path and made no license edits; corrected to the absolute checkout path before the successful build/verification. Build outputs are local ignored artifacts; nothing published.

### Regional and HTTP/session foundation verification

- Purpose: provide reusable Tuya browser-style requests and account cookie handling for upcoming login/discovery without custom client classes.
- `regions.py` defines all six hosts and copies metadata from the pinned Go baseline; `auth show-regions` lists them locally. Regional metadata codes are preserved as reference values, not assumed to be telephone country codes.
- `cookies.py` restores/exports Go-compatible cookie records, including domain/path, Secure, HttpOnly, expiry, and Go zero-time session cookies. Expired cookies are removed. Invalid names/values/expiry/domains fail without printing credentials.
- `tuya_http.py` constructs an HTTPX 0.28.1 AsyncClient without contacting the network; each account has an independent jar, a 30-second per-operation timeout, HTTPS base URL, browser headers, no redirects, and trust_env=False. Saved host/region mismatches fail early.
- API helper accepts relative API paths only and returns successful response envelopes. HTTP/transport errors, malformed JSON, and rejected/missing results have safe messages without raw request/response text. get_app_info is the first endpoint wrapper; this does not prove a live account session is valid.
- Verified with HTTPX MockTransport only: no real Tuya/camera connections or private session reads. A mocked Set-Cookie response exports/restores correctly; secure/path-restricted cookies are not sent to HTTP or unrelated paths.
- Final `uv run --locked --extra media pytest -q`: 90 passed (0.38 s). Ruff lint/format, installed auth show-regions command, and Git whitespace checks passed. HTTPX and transitive dependencies are recorded in uv.lock.

### QR login verification

- Purpose: authorize the Python client through the mobile app and save a reusable session without entering the account password.
- `qr_auth.py` contains plain async functions for token generation, terminal rendering, bounded polling, and session construction. `auth_cli.py` holds the authentication group, local region command, and auth add command; no custom application classes.
- Uses the pinned Go endpoints `/api/login/security/QCtoken` and `/api/login/poll`, login referer, and exact QR deep link `tuyaSmart--qrLogin?token=...`. qrcode 8.2 renders the code as terminal blocks; no image/GUI dependency.
- Polling accepts boolean false/non-user responses as pending, matching the Go reference, while malformed envelopes, HTTP failures, and network errors stop safely. Undocumented application-level error-code meanings are not guessed; false rejection/expiry responses may resolve through the overall timeout. Live behavior remains unverified.
- Approval polling has a 120-second default deadline and 1-second interval. --timeout accepts 1–600 seconds after display. Ctrl+C cancels. A nonempty uid and matching account email are required; no mismatched account is persisted.
- Session data preserves loginResult, cookies, serverHost, region, userEmail, and login-time lastValidated metadata. Private storage is written only after success. Existing sessions require --replace and survive timeout/cancellation/failed login.
- QR image is intentionally displayed for the user; plaintext QR tokens, session identifiers, cookie values, and email are not included in application logs. No raw real credentials were used in tests.
- Passed pending states, exact QR payload, invalid token/identity, deadline, transport errors, account mismatch, cancellation, CLI success/failure, replacement refusal/failure/success, full mocked token-to-storage flow, and invalid email before requests.
- Final `uv run --locked --extra media pytest -q`: 107 passed (0.50 s). Ruff lint/format, installed auth add help, and Git whitespace checks passed. No live authentication started by the agent.

### Password login verification

- Purpose: offer password authentication when the user prefers it to mobile-app QR approval, then save the same reusable session format.
- Command: `uv run tuya-rtsp-bridge auth add REGION EMAIL --password`. Uses a hidden prompt; no password command-line argument or stored plaintext password. `--qr` explicitly selects the existing default. Conflicting method flags fail before any prompt or request.
- Reads `/api/login/token`, hashes the UTF-8 password to lowercase MD5 hex text, encrypts that text using the returned RSA public key with PKCS1 v1.5, and submits hexadecimal ciphertext to `/api/private/email/login`. Uses cryptography 50.0.2, not custom RSA code. This is protocol compatibility, not a password-storage design.
- Preserves the Go reference's regional markers (`AZ`, `EU`, `AY`, `IN`) in the API field named `countryCode`; does not interpret them as telephone country codes. Optional `--country-code` supplies an explicit override. Actual server acceptance still needs live verification; the corresponding milestone remains open.
- Validates returned identity and matching email before saving; preserves the previous session on failed replacement. Exports cookies from both login requests. No automatic login, real credentials, or private Go-session reads during development.
- Tests decrypt dummy RSA requests to verify exact Go-compatible payloads, bare/full public keys, malformed/non-RSA keys, invalid token responses, server rejection, email mismatch, hidden prompt, cancellation, invalid flags, cookie persistence, and failed replacement preservation.
- Final `uv run --locked --extra media pytest -q`: 134 passed (0.64 s). Ruff lint/format, installed auth add help, and `git diff --check` passed. Live password and QR login remain unverified. New password work remains uncommitted for review.

### Account/session management verification

- Purpose: inspect saved accounts, check the existing session without logging in, explicitly sign in again, and remove local account state.
- Added `auth list`, `auth test REGION EMAIL`, `auth refresh REGION EMAIL`, and `auth remove REGION EMAIL [--yes]`. List/remove are local only; test/refresh contact Tuya only when explicitly invoked. Lists show region/email/last login, never raw credentials or user IDs.
- `sessions.test_session` checks stored identity and region/host before restoring cookies and posting to `/api/customized/web/app/info`, matching Go `runTestUser`. This limited check does not prove authenticated camera access; discovery remains required. Local session bytes and timestamps are unchanged on success or failure; response cookies are not persisted by this read-only probe.
- Refresh requires an existing account and reuses auth add with replacement enabled, including QR default, hidden password prompt, timeout, and country-code override. It performs a fresh login, not a refresh-token exchange. Failure/cancellation leaves the old session intact.
- Removal requires confirmation unless --yes is supplied. Uses existing storage cleanup, preserving other accounts and their cameras. No remote deletion/logout. Existing storage operations are not a transaction across account and registry files; no concurrent-writer support added.
- Mocked tests cover restored cookies and exact probe request, identity/region rejection before network, API rejection, malformed responses, transport errors, list without directory creation, credential omission, missing accounts, read-only probe success/failure, QR/password refresh, invalid options, failed replacement, removal cancellation, and selective camera cleanup.
- `uv run --locked --extra media pytest -q`: 161 passed (0.63 s). Ruff lint/format, installed auth/refresh help, and Git whitespace checks passed. No live Tuya requests or real private data accessed. New work remains uncommitted for review.

### Owned/shared camera discovery verification

- Purpose: independently locate cameras visible to a saved account and save account-scoped metadata for subsequent connection setup.
- Added small discovery/cameras_cli modules and `cameras refresh REGION EMAIL`. Requires one saved account explicitly; does not automatically refresh every account. Reuses extracted session identity validation, regional host binding, restored cookies, app-info probe, and safe HTTP error handling.
- Pinned Go endpoints: POST `/api/new/common/homeList`, POST `/api/new/common/roomList` with `homeId` as the decimal string of integer `gid`, and POST `/api/new/playback/shareList`. All use playback referer. Owned rooms use `deviceList`; shared entries use `securityWebCShareInfoList` then `deviceInfoList`.
- Recognizes `sp` and `dghsxj`, deduplicates by deviceId within the selected account, keeps first/owned metadata, and retains the same physical device's association under another account. Duplicate home IDs are requested once. Only userKey/deviceId/deviceName/category/productId/uuid are selected from network records; no raw home/device API objects are stored.
- Explicit null collection values are accepted as empty Go slices; malformed collections, missing required collection fields, invalid numeric home IDs, and malformed camera identities/metadata fail before saving. Strict nested shape checks and both category values still need live verification.
- A failure at any endpoint leaves registry bytes unchanged; partial success is not saved. A complete empty discovery clears only this account's records. Successful discovery retains imported skill/rtspPath and other existing extras for matched IDs, removes no-longer-returned IDs for this account, and preserves all other account records. Session files are unchanged. Existing storage has no concurrent-writer guarantee.
- Scope: camera skills/WebRTC config, RTSP path generation, list/info, and streaming remain later tasks. Newly discovered metadata records are intentionally incomplete for streaming. Go reference code/data remain untouched.
- Verification: 188 tests passed (0.82 s); Ruff lint passed. Tests include exact request/cookie framing, both categories, repeated devices across owned/shared and account associations, null/empty lists, all endpoint failures, malformed responses, transport failure, credential omission, cache preservation, and full mocked CLI-to-storage success. No live Tuya requests or private files were used.

### Camera capability and WebRTC configuration verification

- Purpose: obtain media format/camera support information required to build the eventual connection without persisting transient connection credentials.
- Added simple camera_config functions: `get_webrtc_config`, `parse_skill`, and `cacheable_capabilities`. Fetch uses POST `/api/jarvis/config` with `devId` and a fresh lowercase hex 63-bit `clientTraceId`, matching Go request fields. Uses the same regional client/cookies and playback referer as discovery.
- The fetch function returns raw configuration in memory for future M3 connection setup after validating capability fields. It never logs or saves raw config. ICE/signaling-specific validation and media negotiation remain M3 tasks; no connection is opened by this step.
- `skill` remains a Go-compatible JSON string, normalized to known webrtc/audio/video fields. Validates object/list shapes and nonnegative integer values; Go-null audio/video slices become empty lists and omitted numeric fields default to zero. Retains unknown codec numbers without assuming playback support. Unknown skill fields are dropped.
- Only the normalized skill plus selected protocolVersion/supportsWebrtc/supportWebrtcRecord/supportsPtz/videoClarity/vedioClarity/vedioClaritys metadata enter the camera record. Auth/localKey/P2P/ICE credentials and other raw config fields are excluded. Imported existing extras are retained as before; older private files are not scrubbed by this change.
- Refresh now fetches config once per deduplicated camera. Every config/skill must validate before the atomic registry write. Any failed camera leaves the previous registry bytes unchanged, including failure after earlier camera requests succeeded. Other accounts and existing RTSP paths remain intact; capabilities on rediscovered cameras are replaced with fresh validated values.
- Tests include H265/H264 dimensions, PCM16 mono 8 kHz metadata, unknown codecs/optional fields, exact Jarvis request and fresh trace, in-memory credential availability, malformed JSON/skill/flags/clarity rejection, no-request invalid identity, credential exclusion from output/storage, and full mocked CLI success/late-failure preservation.
- `uv run --locked --extra media pytest -q`: 220 passed (0.87 s). Ruff lint passed. No actual camera configuration or private session was read; live compatibility and media proof remain pending. New capability work remains uncommitted for review.

### Camera views and unique path verification

- Purpose: inspect discovered cameras/capabilities and reserve unambiguous future RTSP routes across all account/device associations.
- Added local `cameras list [--user ACCOUNT_KEY]` and `cameras info ID_OR_PATH_OR_EXACT_NAME [--user ACCOUNT_KEY]`. Both read cache only; no network or writes. IDs/paths take precedence over names; multiple matches fail with explicit account/device selection guidance. List prints identity/account/path metadata intentionally. Info selects fields and revalidates cached capability/skill data, omitting raw secrets and unknown imported fields.
- Added simple camera_paths functions: valid_path, camera_path, assign_paths. Go-compatible spaces/slashes become underscores; other URL metacharacters and Unicode become underscores, with sanitized device ID/Camera fallback. New stems are capped at 96 characters. Existing single-segment ASCII URL-safe paths are retained when unique; dot segments, percent escapes, query/fragment delimiters, and nested paths are regenerated.
- Successful refresh normalizes paths across the complete registry in the same atomic write as discovery. Other-account metadata remains intact, but missing/unsafe/duplicate paths on any account can change. Duplicate names or imported paths receive stable 12-hex SHA256 suffixes from account/device identity. All safe unique existing paths are reserved first; rare suffix/literal collisions get deterministic numeric disambiguation. Input records are copied; ordering-independent allocation is idempotent on persisted records. A unique existing route survives rename/new-name collisions.
- Duplicate account/device records are rejected before saving. Read-only list/info leave imported invalid/missing paths untouched; refresh repairs them explicitly. No concurrent-writer guarantees, live online filter, or running RTSP endpoints added.
- Verification: 248 tests passed. Covers name sanitization, duplicate names/account associations, preservation after rename, duplicate imported paths, unsafe paths, suffix/literal collisions, order independence/idempotence, cached media output/secret omission, ambiguous selection/filtering, missing-cache reads, and full mocked discovery path persistence. Ruff lint passed. Live camera/media verification remains pending.

### MQTT configuration and signaling foundation verification

- Purpose: prepare the temporary broker identity and exact camera-connection messages without mixing protocol work with transport or media engine setup.
- Added `mqtt_config.get_mqtt_config`: POST `/api/jarvis/mqtt` with literal empty JSON object, playback referer, and existing client cookies. Validates msid/password and returns only those two fields. No writes or logs of credentials. `connection_settings` reproduces Go WSS `/mqtt`, web_<msid> client ID/username, /av/u/<msid> subscription, QoS 1, keepalive 60, clean session. Validates DNS-style host/optional port and topic identity segments; full URL/IPv6 literals currently rejected, live broker shape pending.
- Added plain signaling functions and dict state. Each new camera session gets a random 32-hex ID, isolated auth/ICE references, and /av/moto/<motoId>/u/<deviceId> publish topic. ICE records are selected to Go fields; transport/ICE-engine URL configuration remains later work.
- Exact outer fields: protocol, pv=2.2, t Unix milliseconds, data.header and nested data.msg object (not stringified JSON). Header includes type/from/to/sub_dev_id/sessionid/moto_id/tid/seq/rtx. Offer uses protocol 302, mode webrtc, SDP, stream_type, auth, token ICE records, replay.is_replay=0, datachannel_enable. HEVC remaps HD/SD to 0/1; non-HEVC retains selected stream type. Outgoing candidates get one a= prefix. Resolution/speaker controls use protocol 312 and cmdValue 0/1; disconnect uses 302.
- Reply parsing returns answer/candidate/disconnect events for the selected session only, ignores other sessions/unknown types, validates matching body shapes/mode, and strips candidate a= and line endings. It does not apply SDP/candidates to GStreamer. Missing fields rejected by the stricter Python parser still need live compatibility verification.
- Messages limited to 1 MiB on serialization/parsing; malformed/oversized messages raise safe errors without raw payloads. Redaction extended to msid, moto_id, publish_topic, subscribe_topic. No broker transport, callbacks, queues, acknowledgement handling, retries, or CLI entry point added yet; parent M3 MQTT/answer integration checkboxes remain open.
- Final `uv run --locked --extra media pytest -q`: 302 passed (0.99 s). Ruff lint/format passed. Tests verify exact mock credential request, broker validation, random isolated sessions, nested offer wire format/HEVC mapping, candidates/controls, session routing, bad replies, size limits, and redaction. No real Tuya/broker/camera access, no new dependencies, no private files used. New work remains uncommitted for review.

### MQTT-over-WSS transport verification

- Purpose: carry existing signaling frames over a real Paho transport API while keeping networking callbacks off asyncio and making failure/cancellation observable.
- Added Paho MQTT 2.1.0 with uv, locked dependency and third-party notice. Inspected installed source plus [official client documentation](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html) for version-2 callbacks, connect_async/loop_start, subscribe/publish acknowledgements, TLS, and blocking loop_stop behavior.
- Added plain-function mqtt_transport API: create_client/open_mqtt/add_session/publish_message/next_event/remove_session. Paho uses WebSockets, MQTT 3.1.1, `/mqtt`, ssl.create_default_context certificate+hostname verification, clean session, keepalive 60, QoS 1. Automatic reconnect disabled; later retry policy owns restart/temporary credentials.
- Context becomes ready only after successful SUBACK; connection/subscription and PUBACK waits default to 10 seconds. Non-retained publishes require matching registered session ID. Callback-scheduled ACK completion avoids early-callback registration races. Events default to a 30-second wait and one consumer per session.
- Callback-to-loop deliveries use thread-safe scheduling plus a bounded semaphore; camera queues share a bounded aggregate event budget. Sessions and pending publishes are also bounded, default 64. Wrong topics/unknown sessions are ignored, invalid/oversized payloads and overflow fail explicitly, and connection loss wakes waiters. No protocol logs, raw message dumps, or credential persistence added.
- Session removal wakes its event consumer. Publish/event cancellation clears pending waits, context cancellation disconnects/joins, and failed startup also cleans up. Paho's blocking join runs in a daemon helper with timeout+1 seconds. A stalled OS DNS/socket call cannot be forcibly killed; cleanup timeout is surfaced and must not be reported as successful resource cleanup. The broader M3 WebRTC/partial-resource cleanup checkbox remains open.
- Final `uv run --locked --extra media pytest -q`: 334 passed (1.96 s). Ruff lint/format passed. Tests cover real Paho constructor/TLS settings without sockets; stub acknowledgements invoked from real threads (including ACK-before-publish-return); routing; connect/SUBACK/PUBACK failures/timeouts; queue budgets; disconnect wakeup; cancellation during startup/publish/receive/context; session removal; and cleanup failure/timeout. Test data synthetic, no actual TLS/WebSocket handshake, Tuya broker, camera, credentials, or private sessions accessed.
- Live transport and media compatibility remain pending. New transport changes remain uncommitted; no push.

### Native GStreamer peer and MQTT signaling verification

- Purpose: join the implemented signaling transport to native WebRTC negotiation while isolating native calls from asyncio and keeping media-protocol work reviewable.
- Added gst_runtime: lazy GI loading, dedicated GLib context/thread, bounded invoke/result handoff, explicit loop shutdown/join. Added webrtc_peer: pipeline/webrtcbin, max-bundle, audio SENDRECV PCMU/PCMA, video RECVONLY H264 profiles 42001f/42e01f/640032, promises for local offer/remote answer, candidate addition, bounded state/ICE/channel events. HEVC creates fmp4Stream ordered=true/max-retransmits=5. No microphone capture, media receive sinks, RTP forwarding, or RTSP service yet.
- ICE conversion validates Tuya string URL records, selects the first STUN property, adds all credential-bearing TURN/TURNS URIs with escaped credentials, and permits UDP/TCP query values. STUNS is explicitly unsupported. Actual remote STUN/TURN behavior remains pending; local native proof uses an empty server list.
- Added signaled_peer: session registration, local offer publication, remote answer, bounded early-candidate buffering, local candidate publication after offer, non-HEVC HD resolution control after connection, observable post-connect failure, media-event handoff, and best-effort disconnect/unregister on exit. A normal MQTT event wait timeout does not end an otherwise healthy signaling session.
- Protocol/engine choices: remote candidates use bundled m-line 0 because Go MQTT frames omit mid/index. Direct Gst ANSWER works in native proof; the Go provisional-answer-then-answer sequence is not copied. No SDP munging is applied without camera evidence. Actual camera SDP compatibility remains open.
- Negotiation timeout defaults to 30 seconds; native calls and GLib joins have separate 10-second limits. Cancels tasks, unregisters sessions, disconnects signal handlers, closes channels, sets pipeline NULL, and joins GLib. A blocked native call can report cleanup timeout; broader partial-resource/media cleanup remains an open M3 acceptance task.
- Native subprocess verifies synthetic H264 and HEVC offers (including audio sendrecv and channel parameters), two local peers applying SDP and ICE until connected, cancellation cleanup, NULL pipeline state, and no remaining tuya-glib worker. No real camera/broker or external STUN/TURN contacted. Native offers/ICE are not printed or saved.
- Stub tests cover URI escaping/rejection, offer-before-candidate publication, remote candidates queued before answer, subsequent candidate forwarding, HEVC selection, media-event forwarding, deadlines/errors, MQTT silence, disconnect after negotiation, cancellation, and pre-allocation validation. Fixed an early-cancel coroutine leak by deferring child coroutine creation until the guard task runs.
- Final `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib TUYA_NATIVE_TESTS=1 uv run --locked --extra media pytest -q -W error::RuntimeWarning`: 359 passed (2.65 s), no warnings. Ruff lint/format and native local negotiation passed. Standard suite skips one native subprocess test unless opt-in is set. No extra Python/native dependencies added; official docs fetch timed out, so installed GI API introspection and native execution provided API verification.
- New native negotiation changes remain uncommitted; no push. Actual HEVC handshake/RTP/audio, live camera proof, and RTSP remain incomplete.

### HEVC fmp4Stream control handshake verification

- Purpose: request the camera's data-channel stream metadata and know the video/audio SSRCs before interpreting binary media.
- Added simple hevc_channel control_message/reply_to/handshake functions and webrtc_peer.send_binary using the installed GstWebRTCDataChannel.send_data_full(GLib.Bytes) API. The Go reference sends JSON bytes with DataChannel.Send; Python now preserves binary outgoing requests rather than assuming JSON means a text channel message. Camera control replies are text events.
- On channel open send codec with empty msg; on codec reply send start with msg=frame; on recv parse msg as a nested JSON string containing video/audio ssrc; send complete with empty msg. Return stream metadata only after complete send succeeds. Go-style unknown controls are ignored; pre-metadata binary media is ignored until identities are known. Duplicate open does not restart the request sequence.
- Requires both audio/video SSRC fields, integer range 0..4294967295, distinct identities; zero is valid. Missing audio/video, invalid outer/nested JSON, wrong msg type, boolean/noninteger/out-of-range/colliding SSRCs fail safely. These stricter missing-metadata checks still need actual camera verification.
- Standalone deadline defaults to 10 seconds; signaled_peer invokes it inside its overall 30-second negotiation deadline, so HEVC no longer yields merely because ICE/DTLS connected. Channel/peer errors, failed sends including complete, deadline and cancellation do not signal readiness. Control input capped at 64 KiB; raw controls/SSRCs stay out of saved data/logs.
- Native subprocess now installs a synthetic remote camera channel handler, receives exact binary codec/start/complete requests, sends codec/recv text replies, and sends a dummy binary response after completion. Validated returned SSRCs and raw binary handoff, then pipeline NULL/signal disconnection/GLib cleanup. Synthetic bytes are not actual RTP or encoded media; no claim of camera video/audio success.
- Added tests for exact wire bytes/nested strings, zero/max SSRC, malformed/missing/ambiguous identities, unknown controls, early media/duplicate opens, failures at every send, peer failure wakeup, timeout/cancellation waiter cleanup, and integrated readiness failure when codec never arrives or complete fails.
- Final `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib TUYA_NATIVE_TESTS=1 uv run --locked --extra media pytest -q -W error::RuntimeWarning`: 392 passed (2.38 s), no warnings; Ruff lint/format passed. Native verification uses only local synthetic peers, no real account/camera/broker or external ICE servers. New handshake changes remain uncommitted; no push.

### RTP routing and PCM audio verification

- Purpose: turn HEVC channel bytes into identified video/audio RTP ready for RTSP delivery while preserving compressed video and the working Go audio fix.
- Added rtp_media: select_media chooses HD/SD by max/min pixel area; supports video codec 2 H264 / 4 H265, first audio metadata, and explicit video-only configuration. PCM 101 requires 16 bits with positive rate/channels; PCMU 105 / PCMA 106 require 8 kHz mono. Unknown codecs/missing dimensions fail instead of silently guessing PCMU. Highest/lowest dimension selection mirrors the reference, without its missing-format fallback.
- parse_rtp validates RTP v2 length/version, CSRC count, extension word length, and padding bounds. route_packet dispatches via validated video/audio SSRCs (including zero), rewrites video PT to 96 and audio to 97/0/8, preserving marker/sequence/timestamp/SSRC/source lists/extensions/padding. PCM swaps payload byte pairs only and rejects incomplete sample frames. Original packet bytes are not mutated; compressed video and G711 payloads remain unchanged.
- next_packet consumes binary HEVC events, skips controls and counts malformed/unmatched packets, returns per-media RTP and metadata, applies an overall 30-second packet deadline, and handles peer failure/cancellation without stranded queue waiters. It requires completed handshake metadata. Standard native H264 track receive sinks remain unimplemented; this reader is for the actual baseline HEVC data-channel path.
- Native subprocess sends two synthetic RTP packets through the established local channel, routes zero-SSRC video and audio, and verifies PT and PCM sample conversion. Video payload is synthetic bytes, not decodable media; there was no camera playback/audio listening claim. No external ICE/broker/account access or packet recording.
- Final native-enabled full suite: 416 tests passed (2.52 s), RuntimeWarning treated as error; Ruff lint passed. Packet fixtures also cover CSRC/header-extension/padding preservation, G711 pass-through, malformed headers, invalid audio, video-only selection, timeouts, counters, cancellation, and safe failure errors. New work remains uncommitted; no push.

### RTSP exposure and camera bootstrap verification

- Purpose: provide a runnable first-playback path for the user's known HD HEVC/PCM camera using all prior components.
- Added camera_stream.select_camera/serve_camera and `rtsp start [CAMERA]`. Omitting camera works only with one cached record; ID/path/name and account filter handle ambiguity. Requires a safe assigned path, saved matching identity, and broker domain. Explicit invocation fetches fresh app/MQTT/Jarvis data, rejects non-HEVC before opening MQTT, then owns RTSP/MQTT/WebRTC contexts and their cleanup. Announces endpoints only after handshake and first RTP packet. No automatic real account use, background daemon, or credential writes.
- Added rtsp_server with GstRtspServer/RTSPMediaFactory (no custom class hierarchy), compressed RTP appsrc -> depay -> pay0/pay1, selected base and resolution alias, max-buffers 64/max-bytes 4 MiB per input, shared media, verified TCP/UDP protocols, and explicit IP bind default 127.0.0.1/8554. One upstream camera/resolution per process, stays connected without viewers. Cached single/aggregation parameter sets aid late viewers; fragmented parameter-set replay remains an actual-camera compatibility limit.
- Session/client limits 16. Tracks/unprepares media, closes RTSP clients, destroys its custom-context listener source, then stops GLib; failed startup/cancellation unwind existing contexts. Bounded input overflow fails explicitly. No RTSP password configuration, viewer idle grace, automatic reconnect, status/stop daemon, or simultaneous HD+SD added. LAN binding requires explicit --host IP.
- Native subprocess uses local videotestsrc/x265enc and audiotestsrc solely as test sources. ffprobe discovers HEVC 160x120 + pcm_s16be 8 kHz mono through TCP selected-resolution alias and UDP base alias; FFmpeg decodes one second of both over TCP. Production pipeline has no video encoder/decoder. Local test uses no Tuya data, external ICE/broker, microphone, screen, or camera.
- Tests additionally cover camera selection/ambiguity, codec parameter caching, payloaders/queue configuration, complete mocked bootstrap, first-packet readiness, reverse cleanup on cancellation/failure, unsupported H264, CLI defaults/help/dispatch/Ctrl+C, and preserving stored data. Native RTSP test is opt-in and needs existing ffprobe/ffmpeg plus x265enc; no new package/runtime dependency was added.
- Final native-enabled full suite 427 passed (10.62 s), RuntimeWarning treated as error; Ruff lint/format, installed rtsp start help, and Git whitespace checks passed. User requested committing the verified RTSP changes and this checkpoint; no push requested. Actual camera viewing/audio, remote LAN/VLC, real credential/SDP compatibility, standard H264 receive sinks, and long-run stability remain unverified.

### Baseline observations to fill in

| Observation | Value |
|---|---|
| Camera manufacturer/model | Pending |
| Camera firmware, if available | Pending |
| OS/version | macOS 27.0.1, build 26A434; arm64; Go 1.25.5 |
| VLC version | 3.0.24 Vetinari; binary reports 3.0.24-rc1-0-g6de05adcba |
| RTSP resolution | `/hd`, explicitly confirmed by user |
| RTSP transport | UDP, established by VLC RTP/AVP client_port SETUP requests |
| Video codec/resolution | Live log selects HD streamType 2, HEVC; RTSP H265/90000, payload 96. Cached dimensions 1280×720; not independently decoded. SD H.264 remains unverified |
| Audio codec/rate/channels | Live RTSP advertises L16/8000/1, payload 97; user confirms audible audio. Cached skill codecType 101, 16-bit PCM |
| Sanitized Go startup command | User executed `go build -o tuya-ipc-terminal .`, then `./tuya-ipc-terminal rtsp start --port 8554` |
| Sanitized VLC URL/options | Open `rtsp://localhost:8554/<camera-path>/hd` in VLC; observed negotiation uses UDP |
| Observed picture/audio quality | User confirms HD video and audio working fine. Ten-minute duration, freezing, and A/V synchronization assessment not yet recorded |

### Session log

| Date | Work and evidence | Next task |
|---|---|---|
| 2026-10-18 | Inspected `fix/rtsp-audio` at `a1bcf66`; identified audio/video/network/concurrency fixes. User confirmed VLC video/audio. Chose separate Python repo and native media libraries. | Save plan and establish reproducible baseline |
| 2026-10-18 | Saved `MIGRATION_PLAN.md` in the reference checkout at the user's request. Python repository and implementation have not been created. | Create Python repo, transfer authoritative plan, and record baseline |
| 2026-10-18 | Created sibling `tuya-rtsp-bridge` with uv's package scaffold and local Git repository. Recorded uv, simple-function design, and user instruction to stop after each step for review. | Wait for “continue”; then transfer plan |
| 2026-10-18 | Renamed the new repository's initial branch from `master` to `main` at the user's request; global Git configuration unchanged. | Wait for “continue”; then transfer plan |
| 2026-10-18 | Fixed `src refspec main does not match any`: repository had no commits. Committed the reviewed scaffold as `4eded3c`, pushed `main`, and configured tracking of `origin/main`. | Wait for “continue”; then transfer plan |
| 2026-10-18 | Transferred the authoritative plan into the Python repository, preserving uv, simple functions, and step-by-step review requirements; left a pointer in the Go checkout. No implementation changes. | Wait for “continue”; then fresh Go tests and reproducible VLC baseline |
| 2026-10-18 | Fresh `go test -count=1 ./...` passed, including RTSP tests (0.504 s). Recorded macOS/Go/VLC versions and sanitized cached camera capabilities: HD H.265 720p, SD H.264 360p, PCM16 mono 8 kHz. No live playback tested. Asked user for VLC suffix, transport, and model. | Wait for review/“continue”; finish live baseline |
| 2026-10-18 | User provided successful Go build/start commands and live VLC `/hd` log, confirming working picture and sound. Recorded UDP, HEVC, and L16 mono 8 kHz. Log shows about 2.29 s from first RTSP request to first forwarded video packet and 2.60 s to audio packet; these are server timings, not observed playback delay. Separate HD/TCP ffprobe attempt timed out; TCP unverified. Raw logs not persisted. | Wait for “continue”; bootstrap Python CLI/dev tools, keeping unfinished M0 checks open |
| 2026-10-18 | Completed M1 CLI/dev bootstrap using uv 0.13.0 and Python 3.12.12. Locked Click 8.5.0, pytest 9.1.1, Ruff 0.17.1; aligned uv_build to >=0.13.0,<0.14.0. `uv sync --locked`, CLI/module help, CLI version, `uv run --locked pytest -q` (2 passed, 0.18 s), `uv run --locked ruff check .`, and `uv run --locked ruff format --check .` passed. No streaming implementation; changes uncommitted. | Wait for “continue”; native media dependency inspection/verification |
| 2026-10-18 | User requested committing current CLI/dev-tool changes with Codex co-authorship and explicitly requires future commits only on request. Recorded the rule in AGENTS.md. This plan is included in local commit `Set up Python CLI and migration workflow`; no push requested. Prior verification remains 2 passing tests and passing Ruff checks. | Wait for “continue”; inspect native media dependencies |

| 2026-10-18 | Installed and verified official Homebrew media libraries and uv PyGObject media extra on Python 3.12. Fixed missing libffi headers, GLib loader path, and separately packaged ICE plugin. All 19 factories and WebRTC/RTSP object creation passed; existing 2 tests and Ruff checks pass. README documents setup; no camera connection, commit, or push. | Wait for “continue”; dependency diagnostic command |
| 2026-10-18 | User requested committing the verified macOS dependency setup, then continuing with diagnostics. This checkpoint is included in `Set up macOS media dependencies`, with Codex co-authorship; no push. New diagnostic work must remain uncommitted until explicitly requested. | Implement dependency diagnostic command |
| 2026-10-18 | Committed native setup as `5ab803f` with Codex co-authorship; no push. Implemented doctor command in a separate uncommitted step. Seven tests pass plus real healthy, missing-media-extra, missing-loader-path, and CLI-help checks. Updated README; restored media extra. | Wait for “continue”; structured logging/redaction |

| 2026-10-18 | User requested committing doctor and continuing to logging/redaction. This checkpoint is included in `Add media dependency doctor command` with Codex co-authorship; no push. Logging work is a separate uncommitted step. | Implement structured logging/redaction |
| 2026-10-18 | Committed doctor as `8d15c75` with Codex co-authorship; no push. Added stdlib JSON logging, conservative redaction, and CLI log-level selection in a separate uncommitted step. Corrected a regex escaping error caught during tests; final 34 tests, Ruff, and real doctor smoke test pass. README records behavior and limits. | Wait for “continue”; local session/registry storage |

| 2026-10-18 | User requested committing logging and continuing to storage. This checkpoint is included in `Add structured logging with secret redaction`, with Codex co-authorship; no push. Storage is a separate uncommitted step. | Implement local session/registry storage |
| 2026-10-18 | Committed logging as `93ed115` with Codex co-authorship; no push. Added simple JSON session/camera storage and lazy --data-dir in a separate uncommitted step. Verified atomic-write failure safety, POSIX permissions, corruption/UTF-8 handling, collision rejection, and account isolation using dummy data only. Final 55 tests and Ruff pass. | Wait for “continue”; explicit Go JSON import command |

| 2026-10-18 | User requested committing storage and continuing with Go-data import. Recorded the preference to explain each step and its purpose. This checkpoint is included in `Add private session and camera storage` with Codex co-authorship; no push. Import is a separate uncommitted step. | Implement explicit Go JSON import |
| 2026-10-18 | Committed storage as `acbc31d` with Codex co-authorship; no push. Added explicit Go-data preview/import in a separate uncommitted step, preserving source/timestamps and refusing conflicts. Final 71 tests and Ruff pass, including corruption/nonfinite JSON and interrupted copies. Real sessions untouched. Recorded user preference to explain what each step does and why. | Wait for “continue”; license/third-party notices |
| 2026-10-18 | Added MIT license, retained seydx notice, go2rtc provenance/notices, README attribution, and package license metadata. Built wheel/source archive and verified exact notices and absence of private runtime directories. M1 implementation checklist complete; M0 timed/hardware observations remain open. Importer and licensing work remain uncommitted; no push. | Wait for “continue”; M2 regions and HTTP/session foundation |

| 2026-10-18 | User requested committing pending import/licensing and continuing to M2. This checkpoint is included in `Add Go data import and project license notices`, with Codex co-authorship; no push. Regional/HTTP foundation work is a separate uncommitted step. | Implement regional endpoint and HTTP/session foundation |
| 2026-10-18 | Committed import/license work as `bd69547` with Codex co-authorship; no push. Added regional configuration, auth show-regions, async HTTPX foundation, and Go cookie restore/export in a separate uncommitted step. Final 90 tests and Ruff pass; all requests mocked, no real sessions read. | Wait for “continue”; QR login and saved session workflow |

| 2026-10-18 | User requested committing regional/HTTP work and continuing to QR login. This checkpoint is included in `Add Tuya regional HTTP and cookie foundation` with Codex co-authorship; no push. QR login is a separate uncommitted step. | Implement QR login/token polling and persistence |

| 2026-10-18 | Committed HTTP foundation as `bddb299` with Codex co-authorship; no push. Added QR generation/rendering/polling and auth add with --timeout/--replace in a separate uncommitted step. Final 107 tests and Ruff pass, including end-to-end mocked CLI/session persistence; no live Tuya login or private-session reads. | Wait for “continue”; password authentication; live QR verification remains pending |

| 2026-10-18 | User requested committing QR login and continuing to password authentication. This checkpoint is included in `Add QR account login and session persistence` with Codex co-authorship; no push. Password login is a separate uncommitted step. | Implement password encryption/protocol/CLI |

| 2026-10-18 | Committed QR login as `a6d6a62` with Codex co-authorship; no push. Added password login, hidden prompt, Go-compatible MD5/RSA requests, explicit login-code override, and cryptography 50.0.2 in a separate uncommitted step. Final 134 tests, Ruff lint/format, CLI help, and whitespace checks pass. Requests use dummy credentials and mocked responses; live login/country-code validation stays pending. | Wait for “continue”; explicit account/session management |
| 2026-10-18 | Committed password login as `667c258` with Codex co-authorship; no push. Added auth list/test/refresh/remove with read-only Go-compatible session probe, explicit reauthentication, and confirmed local cleanup in a separate uncommitted step. Final 161 tests and Ruff lint pass with dummy data/mocked responses. Live account and camera access remain pending. | Wait for “continue”; owned/shared camera discovery and deduplication |

| 2026-10-18 | Committed account/session management as `b37c391` with Codex co-authorship; no push. Added account-scoped owned/shared camera discovery and cameras refresh in a separate uncommitted step. Final 188 tests and Ruff lint pass; mocked data only. Failed/incomplete discovery preserves cache; capabilities, paths, and live camera verification remain pending. | Wait for “continue”; camera skills/WebRTC configuration |

| 2026-10-18 | Committed discovery as `392b573` with Codex co-authorship; no push. Added transient Jarvis WebRTC config retrieval, validated/normalized media skill parsing, and capability-only caching during refresh in a separate uncommitted step. Final 220 tests and Ruff lint pass; dummy data/mocked responses only. Raw connection credentials stay out of new cached fields/output; live configuration verification remains pending. | Wait for “continue”; camera list/info and collision-safe paths |

| 2026-10-18 | Committed capabilities as `62a26e5` with Codex co-authorship; no push. Added cached camera list/info, explicit ambiguity handling, and global stable path assignment during refresh in a separate uncommitted step. Final 248 tests and Ruff lint pass with isolated dummy data. Existing unique paths preserved; collisions repaired across accounts. Live M2 acceptance remains pending. | Wait for “continue”; M3 MQTT configuration/signaling foundation |

| 2026-10-18 | Committed cached camera views/paths as `2644584` with Codex co-authorship; no push. Added transient MQTT credential/settings helpers and pure signaling envelopes/events in a separate uncommitted step. Final 302 tests and Ruff lint/format pass with dummy data/mocked HTTP. No broker transport or media connection yet; live M2 acceptance remains pending. Repeated user commit-and-continue messages treated as one step request. | Wait for “continue”; MQTT-over-WSS transport and bounded lifecycle |

| 2026-10-18 | Committed signaling foundation as `b6fecce` with Codex co-authorship; no push. Added Paho 2.1.0 WSS transport with verified TLS settings, bounded ACK/event queues and waits, per-session routing, and cancellation/cleanup in a separate uncommitted step. Final 334 tests and Ruff lint/format pass. Stub broker callbacks use real threads; live broker/media handshake unverified. | Wait for “continue”; GStreamer WebRTC peer/ICE and signaling integration |

| 2026-10-18 | Committed MQTT transport as `b7e255a` with Codex co-authorship; no push. Added GLib worker, native WebRTC peer/ICE/promises, and MQTT signaling integration in a separate uncommitted step. Final 359 tests (native opt-in enabled), Ruff lint/format, and warning-as-error checks pass. Two synthetic local peers connected; cancellation stopped GLib workers and returned pipelines to NULL. No actual camera/broker/media verification. User informed first playback is roughly four more reviewable steps, subject to compatibility fixes. | Wait for “continue”; HEVC channel handshake, then RTP/audio handling |

| 2026-10-18 | Committed native negotiation as `a3f2a45` with Codex co-authorship; no push. Added Go-compatible HEVC binary control requests/text replies, SSRC validation, and readiness after completion in a separate uncommitted step. Native synthetic camera completed handshake and binary handoff; final 392 tests and Ruff lint/format pass. Actual RTP/audio and live camera remain unverified. | Wait for “continue”; RTP SSRC routing and PCM audio handling |

| 2026-10-18 | Committed HEVC handshake as `82831a7` with Codex co-authorship; no push. Added RTP parsing/SSRC routing, media selection, PT rewrite, and baseline PCM conversion in a separate uncommitted step. Final 416 tests (native enabled) and Ruff lint pass; synthetic RTP traversed a real local channel. User requested faster pacing; related packet/audio work completed together. | Wait for “continue”; RTSP exposure and camera-connect bootstrap |

| 2026-10-18 | Committed RTP/audio as `6624fd1` with Codex co-authorship; no push. Added foreground rtsp start, one-camera bootstrap, and GstRtspServer RTP input/payloaders in a separate uncommitted step. Native TCP/UDP stream checks and generated HEVC+PCM decoding pass; Final 427 tests, lint/format, CLI help, and whitespace checks pass. Actual camera proof remains the next user-run verification. | Live camera rtsp start verification and fixes |

| 2026-10-18 | User requested committing the verified RTSP/bootstrap step and asked what remains. This checkpoint is included in the RTSP commit with Codex co-authorship; no push. No application changes or new live tests in this session. Previous final validation remains 427 passing tests. Next user action is login/discovery/rtsp start and VLC HD picture/audio verification; H264, lifecycle, backchannel, Linux and soak acceptance remain open. | Wait for live camera results or next continue |

| 2026-10-18 | User reported doctor failing with uv Python because GI could not locate Homebrew dylibs. Added automatic GI library/typelib discovery for doctor and streaming, without global environment changes; updated setup/start commands to omit DYLD prefix. Plain doctor passes all 19 plugins. With DYLD unset, 431 native-enabled tests passed (10.66 s); Ruff lint/format passed. No actual camera/broker accessed. Fix remains uncommitted. | Retry plain doctor, then live HEVC rtsp start |

| 2026-10-18 | User confirmed plain doctor succeeds with all 19 plugins and requested committing the Homebrew discovery fix. This checkpoint is included in that commit with Codex co-authorship; no push. Previous validation remains 431 passing tests. Explained checking Python saved accounts before auth add, then camera discovery and HD RTSP/VLC verification. Real camera playback remains unverified. | User-run auth/discovery/rtsp start verification |

| 2026-10-19 | User reported cameras refresh failing locally due to email capitalization mismatch. Added case-insensitive lookup with preserved original session filename/key, canonical discovery associations, safe replacement/removal, and real-collision protections. 432 tests pass, 3 expected skips; Ruff lint passes. No private session read/modified or live cloud request by agent. Fix uncommitted; unrelated .idea/ left untouched. | Retry cameras refresh, then rtsp start |

| 2026-10-19 | User retry reached Tuya but rejected an omitted discovery collection. Matched Go missing-slice semantics for empty room/shared groups; retained malformed-shape/API failure protections. Regression tests verify other discovered cameras remain saved. 434 passed, 3 expected skips; Ruff lint/format and whitespace checks passed. Added .idea/ ignore and verified it; no IDE/private files changed or real cloud requests by agent. Changes uncommitted. | Retry cameras refresh, cameras list, then HD rtsp start |

| 2026-10-19 | User requested committing the pending account-case/discovery compatibility fixes, regression tests, README/plan updates, and .idea/ ignore. Included in this commit with Codex co-authorship; no push. Previous validation remains 434 passed, 3 expected skips, Ruff lint/format and whitespace checks passed. Live discovery retry remains pending. | Wait for live discovery/RTSP results or continue |

| 2026-10-19 | User reports real saved-camera startup/partial playback but audio cuts/freezes; Go works. Compared audio mappings/byte swapping and confirmed Python includes them. Identified depay/pay plus timestamp handling as a difference to investigate, not a proven cause. Added codec/first-packet events, RTSP connect/request/disconnect logs, and ten-second input packet summaries/audio gaps; documented Ctrl+Z suspension and UDP/TCP comparison. Full native-enabled suite: 436 passed, 1 expected skip; native RTSP clients exercise new events. Ruff lint/format and whitespace pass. No live camera access by agent; no audio timing changes or fix claimed. Diagnostics uncommitted. | Obtain live summaries and reproduce/fix audio timing before more features |

| 2026-10-19 | Live logs show L16/8kHz mono, about 25 audio packets/s, arrival gaps up to 432 ms and no parser rejection; user misses spoken numbers and reports slow speech. Rechecked exact Go audio-fix commit a1bcf66: codec/PT/PCM changes already present. Reproduced distinct arrival-based GStreamer PTS collapse using bursty synthetic audio; changed audio PTS/DTS/duration to RTP clock/sample-based timing per media pipeline, handling wrap and real gaps. Native L16/PCMU/PCMA regression verifies every sample and 40-ms output spacing. Full native-enabled suite 438 passed, 1 expected skip; Ruff lint/format/whitespace passed. No live camera access; user must confirm speech clarity after restart. Timing fix and prior diagnostics uncommitted. | User repeats spoken 1–10 test on restarted Python /hd |

| 2026-10-19 | User retry failed before playback with generic GStreamer operation error. Read-only local checks found a Python process listening on 8554 and ps status T (suspended), establishing a port conflict. User reports forcibly stopping the listener and rerunning rtsp start. No process killed by agent, no private sessions accessed. Proposed clearer bind-error patch/test command was interrupted before execution; inspection confirms it did not change files. Prior 438-pass native verification remains current. | Wait for restarted-camera spoken 1–10 audio result; improve bind error separately if needed |

| 2026-10-19 | User confirms prior audio timing fix did not resolve lag or slow/missing speech. Full local RTSP TCP burst comparison measured previous relay maximum 364 ms (mean 172 ms) versus direct RTP relay maximum 3 ms (mean rounded 0 ms), both 101 samples packets/no gaps. Switched audio to rtppassthroughpay preserving normalized RTP; removed manual audio clock reconstruction, retained codec/PT/PCM swap. Native tests verify exact packets across three encodings/wrap and real TCP sample preservation/latency; existing TCP/UDP decode passes. Full native suite 438 passed, 1 expected skip (19.40 s); Ruff lint/format, doctor 20 plugins, whitespace pass. No real camera access or live speech success claimed. All changes uncommitted. | Restart server and VLC; user confirms spoken 1–10 clarity and delay |

| 2026-10-19 | User confirms direct audio RTP relay works on the actual camera and explicitly requests committing solution. This commit includes audio passthrough, safe diagnostics, doctor check, native packet/latency regressions and docs, with Codex co-authorship; no push. Updated baseline first-playback/discovery evidence while leaving timed tests, H264/SD and lifecycle parity open. Previous final verification 438 passed, 1 expected skip; Ruff lint/format, doctor and whitespace pass. No new code changes or redundant test run for this commit step. | Wait for continue; H264 receive and complete HD/SD support next |

| 2026-10-19 | User chooses to stop feature migration at working HD video/audio checkpoint 937beb7 and requests durable README handoff without sensitive data/full computer paths. Replaced stale README with current process, issue/resolution history, exact working relay, tests, deferred scope and explicit resume rules; synchronized plan and agent instructions. Removed full local paths from migration docs. Documentation-only update, no new dependencies/runtime changes, commit or push. Previous implementation validation remains 438 passed/1 expected skip plus doctor/lint/format; long playback still unverified. | No feature continuation unless explicitly requested; current playback usable |

| 2026-10-19 | User explicitly requested committing the documentation handoff and creating a PR. Current tracked files contain no full user-directory paths or private runtime files, but earlier local development commits contain old full computer paths. Preserve original development history locally and publish the current sanitized tree on feature/working-hd-playback with origin/main as parent; do not push old draft history. PR covers the complete working Python migration because main contains only the scaffold. Include Codex co-authorship. Feature development remains stopped; no new runtime tests needed for docs-only changes; last implementation checks remain 438 passed/1 skip, doctor/lint/format. | Publish clean snapshot and provide PR link; no merge or further features |

| 2026-10-19 | Documentation committed as 5a19c66. A separate publication snapshot branch was prepared/pushed, but user explicitly requested the existing feature/migrate-go-to-python branch and accepted historical internal paths. Corrected current README/handoff to use the existing branch. PR must target main from that branch; do not merge or resume features. | Push existing branch and create PR |

| 2026-10-19 | Opened PR #1 (https://github.com/gabri3l0/tuya-rtsp-bridge/pull/1) from the requested existing feature/migrate-go-to-python branch into main, preserving its development history. Documentation corrections committed with Codex co-authorship and pushed. Feature work remains stopped; PR not merged. | Await user review; no feature continuation |

| 2026-10-19 | User reports cross-network camera viewing and requests README update. Documented same-LAN independence, internet/account/connectivity requirements, Tuya signaling versus direct/relayed WebRTC media, and RTSP locality to the bridge computer. Selected media route is unverified; no cloud storage/always-relayed claim. Used relative paths/placeholders only; no runtime change, commit or push. Current checkout observed as main and left unchanged. | Documentation update only; feature migration remains stopped |

| 2026-10-20 | User requested implementation of the approved package restructuring plan. Created feature/organize-python-packages from local main at cc9c202 (PR #1 merge), preserving pending cross-network README/plan changes. Recorded package destinations, media extraction boundaries, verification, and review gates. Step 1 changes only branch metadata and documentation; no runtime changes, camera access, commit or push. Git state and whitespace checks verify preparation; implementation tests not rerun for documentation-only work. | Wait for continue; step 2 groups existing modules and updates imports/tests/entry points |

| 2026-10-20 | Completed restructuring step 2 on feature/organize-python-packages: moved 27 modules into nine responsibility packages plus media/webrtc, with minimal initializers; updated application/test imports, monkeypatch module references, four native probe scripts, both CLI entry points, and diagnostic subprocess module path. Kept root logging and shared rtp_media implementation intact. All 53 existing source/test ASTs match HEAD after excluding imports and the diagnostic worker module path. Native-enabled suite: 438 passed, 1 expected skip (19.90 s); Ruff lint/format, doctor (20 plugins), and whitespace checks pass. Wheel contains all 40 Python files and updated entry point without private runtime directories; packaged CLI/group help succeeds with native imports blocked. uv.lock unchanged; no real camera access, commit or push. Updated README package guide and preserved cross-network documentation. | Wait for continue; step 3 separates audio/video helpers from RTP and RTSP code |

| 2026-10-20 | Completed restructuring step 3: extracted media/audio.py (codec mappings, PCM conversion, direct RTP pipeline), media/video.py (selection, compressed pipeline, parameter cache), media/formats.py (combined selection), and media/rtp.py (shared packet handling). Removed the intermediate rtp_media module, updated application/native-probe imports, renamed the shared packet tests to test_rtp.py, and moved the existing cache regression to test_video.py. RTSP lifecycle/queues remain in streaming/rtsp_server.py. Native-enabled suite: 438 passed, 1 expected skip (19.72 s); Ruff lint/format, doctor (20 plugins), whitespace, wheel contents (43 Python files), and packaged CLI/group help with native imports blocked pass. Pre/post extraction comparison passed 1,384 selection, packet, and parameter-cache cases; RTSP pipeline strings match exactly for selected formats. Updated README ownership guide; uv.lock unchanged. No real camera access, commit, or push. All authorized restructuring steps complete; feature migration remains stopped. | Await user review or a new task; no automatic continuation |

| 2026-10-20 | User explicitly requested committing the completed package restructuring, media helper extraction, tests, and documentation, including the preserved cross-network explanation. Included in the commit titled Organize Python bridge into responsibility packages with Codex co-authorship; no push requested. Previous final verification remains 438 passing tests, 1 expected skip, Ruff/doctor/packaging checks, and 1,384 pre/post extraction comparisons; commit preparation requires no runtime changes or repeated camera testing. | Await user review or a new task; feature migration remains stopped |

| 2026-10-21 | User requested implementing the disconnect diagnostics plan after Go logs showed a closed WebRTC/data-channel connection while RTSP remained responsive. Used the existing fix/unkown-close-connection branch without switching. Added first-failure categories, WebRTC/ICE/data-channel lifecycle logs, allowlisted native error domain/code, numeric MQTT reason codes and expected-shutdown flags. Independent ten-second summaries continue during packet silence; one terminal summary records earliest component failure or fallback stage and packet/idle/queue snapshot before cleanup. Marked the requested cleanup window to avoid reporting normal closure as failure; preserved existing error messages, timeouts, direct RTP audio and reverse cleanup order. Added regressions for post-negotiation failures, remote disconnect, native-error privacy, MQTT reason/cleanup, queue overflow, packet silence/timeout, RTSP push failure, cancellation and monitor cleanup. Final native-enabled verification: 453 passed, 1 expected skip; Ruff lint/format, doctor and whitespace pass; uv.lock unchanged. No live camera access, reconnect changes, commit or push. README explains default-INFO capture and interpretation, including limits for process crashes. | Await user reproduction: final summaries/state transitions/failure events, playback duration, network arrangement and whether the process exits |

| 2026-10-21 | User provided two Python failure runs: upstream audio/video stop around ten minutes, followed about 26 seconds later by ICE/peer failure and a handled command exit. In the complete second log, connected at 05:24:44.305 UTC and last media about 05:34:44.310 UTC on 2026-10-22. No queue backlog or parser rejection, and MQTT disconnect occurs during expected cleanup. Exact route remains unverified; do not assert TURN expiry. User authorized route logs first. Added a bounded background get-stats query following only transport-selected candidate pairs, with allowlisted local/remote candidate types, UDP/TCP labels and local relay UDP/TCP/TLS transport. INFO webrtc_route logs initial metadata/type changes only; missing/failed/timed-out stats produce unknown, without affecting media or failure state. Queries cancel with the existing peer tasks; raw stats, addresses, candidate IDs, ports, URLs and credentials never enter logs. Native synthetic host-to-host route verified; fixture tests cover relay on either side, unused relays, incomplete/unknown fields, privacy, bounded timeout and cancellation. Final native suite: 465 passed, 1 expected skip (19.63 s), Ruff lint/format, doctor and whitespace pass; uv.lock unchanged. README updated; no live camera/TURN access, reconnect changes, commit or push. | Await user webrtc_route and failure excerpt; preserve existing playback |

| 2026-10-22 | User authorized stashing diagnostic work, fixing startup overflow against the earlier code, then restoring diagnostics. Saved original logging/route work including untracked files in a named stash. Reproduced the old media-queue failure on the 65th event while the consumer queue was full. Replaced that fail-fast handoff with bounded waiting; added immediate draining of at most 32 queued events, one RTSP GLib handoff per batch, and locked video-parameter caching without native scheduling when no media pipeline is configured. Kept existing queue limits/native overload detection and direct RTP audio conversion/clock behavior; no packet drops added. Tests cover a 512-packet mixed burst, exact normalized RTP, no-viewer caching, invalid batches, no batch-fill wait, and cancellation; native RTSP TCP audio regression now sends real batches. Without diagnostics: 444 passed/1 expected skip (20.30 s). Saved verified fix in a second stash, restored original diagnostics, manually integrated overlaps, and verified combined native suite: 471 passed/1 expected skip (19.91 s). Ruff lint/format, doctor, whitespace and unchanged uv.lock verified. Both stash backups retained; working files contain fix plus diagnostics. No camera/private sessions accessed, branch commit or push. | Wait for user startup retry; ten-minute session failure/reconnection is a separate task |

| 2026-10-22 | User confirmed the startup burst fix works and supplied 2026-10-23 UTC logs covering roughly 53 seconds: audio/video packet counts increase before the RTSP viewer connects and after its teardown, with empty sampled queues and no malformed/unmatched packets or overflow. This verifies the reported startup retry, not long playback or the ten-minute cutoff. Recorded confirmation in README and this handoff; documentation-only update, prior 471-pass/1-skip implementation checks remain current. Both stash backups retained; no commit or push. | Await user review or a new task; no automatic feature continuation |

| 2026-10-22 | User requested committing the startup fix separately, then restoring diagnostics. Saved combined verified tree in a third stash, restored the standalone startup fix, added its checkpoint notes and committed as 2bbc8ad — Fix startup media queue overflow with bounded batch forwarding, with Codex co-authorship. Restored diagnostics from the combined backup; resolved overlapping documentation/stream-loop changes using the already-tested combined source. The startup test was formerly untracked in that backup but is now committed; verified its bytes match, with no replacement needed. Restored source/test files match the combined backup byte-for-byte; prior 471-pass/1-skip native verification remains applicable. Diagnostics and updated handoff remain uncommitted. Original diagnostic stash, standalone startup stash, and combined backup retained. No push or camera access. | Await user review or a new task; no automatic feature continuation |

| 2026-10-22 | User authorized the Python diagnostic increment after read-only Tuya/Go feasibility investigation, then explicitly requested no tests until it works. Added allowlisted lifetime metadata at MQTT/WebRTC config fetch without changing returned configs, persistence or signaling. Missing/malformed numeric expiry stays null; web API expire_time units remain unverified, ICE TTL is reported separately. Matching remote disconnect logs precede existing failure/cleanup. Extended the existing bounded background stats query with optional selected-pair counters, allowlisted DTLS state and data-channel lifecycle counts; INFO summaries every ten seconds, unavailable counters null, no raw reports/addresses/IDs/credentials. Local attempt number is 1 for the existing single-attempt command. Source Ruff lint/format and whitespace pass; no tests added, changed or run, no live camera/private-session access, commit or push. Startup fix and existing uncommitted diagnostic tests preserved. README documents a separate 15-minute bridge/VLC run and interpretation limits. | Await live logs around minute ten; no speculative heartbeat or automatic reconnection |

| 2026-10-22 | User supplied a 2026-10-23 UTC diagnostic run: media stops about 600 seconds after connection, sampled DTLS state is already closed at about 602 seconds, ICE/peer fail about 27 seconds after media stops. Selected route direct UDP, one ICE TTL 36,000 seconds, no incoming MQTT disconnect observed; other expiry/traffic counters unavailable. This identifies ordering, not the initiator or cause. User selected preserving existing VLC sessions where possible and focused automated tests during the four-step reconnection plan. Implemented step 1 only: moved routine native/MQTT/RTSP, expiry, packet and connectivity events plus per-component failure records to DEBUG; stats polling is started only at DEBUG. INFO retains media selection, first successful delivery and final outcome; terminal failure retains earliest category at ERROR. Added optional attempt arguments to config/signaling diagnostics for the future loop. Focused tests verify INFO failure deduplication, DEBUG metadata privacy/attempts, stats polling gate and cancellation; existing native RTSP probe explicitly uses DEBUG to verify request events. Playback and single-attempt failure/cleanup behavior remain unchanged. No real camera access, commit or push; Go/private sessions and stash backups preserved. | Complete verification, then await review/continue for step 2; reconnection remains unimplemented |

| 2026-10-22 | Step 1 final verification: native-enabled suite 475 passed, 1 expected skip (19.60 s); Ruff lint/format (73 files) and whitespace checks passed. The initial run's only failure was the native RTSP probe expecting request logs at INFO; generated video/audio decoding already passed, and explicitly enabling DEBUG in that probe corrected the logging assertion. uv.lock and audio/video/shared RTP helpers are unchanged. All step 1 work remains uncommitted. | Await review/continue for step 2; automatic reconnection remains unimplemented |

| 2026-10-23 | User said continue for recovery step 2. Split camera orchestration into saved-account selection, transient upstream preparation, isolated progress creation, MQTT/peer ownership and packet relay functions. RTSP ownership stays outside the upstream context; only the command's outer scope marks/stops RTSP. Every explicit attempt fetches fresh MQTT/WebRTC config with its attempt number and creates a fresh signaling session, peer queues and diagnostics. Existing single-attempt command still propagates failure and exits; no automatic retries, RTP rewriting or viewer-continuity claim. Extended fixture-based tests to cover a failed attempt and fresh replacement under one unchanged RTSP owner, fresh HTTP/credentials/session/queues, obsolete-attempt future/queue isolation, no task leaks or saved-session writes, partial peer startup failure and cancellation during negotiation. Existing readiness/terminal-summary/cleanup-order checks remain applicable. No live camera or private sessions accessed, Go changes, commit or push. | Finish verification, then await review/continue for step 3 |

| 2026-10-23 | Recovery step 2 final verification: 478 passed, 1 expected skip with native tests enabled (19.73 s), including generated RTSP audio/video and local WebRTC checks. Ruff lint/format (73 files) and whitespace pass. uv.lock and media/audio.py, media/video.py, media/rtp.py unchanged. README records the ownership boundaries and explicitly preserves current command failure/exit behavior. No live camera retest, commit or push. | Await user review/continue for step 3: RTP continuity across upstream replacement |

| 2026-10-23 | User said continue for recovery step 3. Added pure RTP continuity helpers preserving initial packets and applying fixed per-track offsets on later attempts, stable downstream SSRCs, modulo wrap and wall-clock outage gaps with a minimum complete audio packet duration. Payloads/extensions/padding preserved; no sample pacing/resampling. RTSP explicit begin_upstream validates format compatibility/increasing attempts, clears old parameters, marks existing groups discontinuous and rejects stale batches before/after native scheduling. Replacement video requires fresh complete VPS/SPS/PPS; GStreamer assembles complete access units and waits for a keyframe. Initial NAL alignment is explicitly retained; switching to AU only at replacement avoids the measured audio startup delay introduced by always using AU. Doctor checks HEVC keyframe support (GStreamer 1.26+). Added pure tests and a real local RTSP TCP/UDP replacement probe: one client/pipeline, changed RTP origins after a 250 ms pause, exact L16 sample preservation, coherent sequence/timestamps and decoded image changing from black to white. Retries remain disabled and no camera/private-session access, Go changes, commit or push occurred. | Finish verification, then await review/continue for step 4; actual VLC recovery remains pending |

| 2026-10-23 | Recovery step 3 final verification: native-enabled suite 490 passed/1 expected skip (25.80 s); Ruff lint/format (76 files), doctor (20 plugins plus HEVC keyframe property), and whitespace pass. Both TCP/UDP synthetic clients retain the same server client/media objects through replacement; fresh decoded white frames and exact L16 payload labels verify post-replacement delivery. Earlier always-AU startup caused the existing audio-delay check to fail at about 227–233 ms; restoring explicit NAL startup and enabling AU only at replacement resolved it without weakening the test. Existing audio-delay/PCM/G.711 and startup-burst regressions pass. uv.lock, media/audio.py and media/rtp.py unchanged. No live camera/VLC or long-outage test, commit or push. | Await review/continue for step 4; normal launch still has no retries |

| 2026-10-23 | User said continue for recovery step 4. Added serial recovery with fresh per-attempt HTTP/MQTT/WebRTC state under a persistent RTSP listener, saved-account reuse, one-time URL announcement and INFO recovered/WARNING retry events. Explicit DTLS state observation avoids waiting for later ICE failure; a five-second post-start video watchdog catches stalls while audio continues. Transient HTTP/network and supported upstream failures retry with roughly 1/2/4/8/16/30-second jittered delays, reset after sixty seconds of healthy video. HTTP errors carry safe typed retry metadata; application rejection is fatal without claiming expiration. Access/MQTT rejection, configuration/format problems, local pipeline/queue errors, RTSP failure and cleanup failure are fatal. Cancellation tears down active operations and pending sleeps; RTSP failure interrupts setup/backoff. Attempt summaries remain DEBUG and final process outcome is emitted once. Best-effort MQTT disconnect signaling is bounded to two seconds. Tests cover real supervisor replacement with one RTSP owner and fresh sessions, audio-only video stalls, cleanup failure, backoff reset, access rejection, canceling backoff, HTTP policy, DTLS failure and RTSP interruption; native peer probe now observes an established DTLS transport. No live camera/private sessions, Go changes, commit or push. | Finish native verification and await live camera/VLC acceptance |

| 2026-10-23 | Recovery step 4 final verification: native-enabled suite 507 passed/1 expected skip (25.75 s); Ruff lint/format (78 files), whitespace and doctor (20 plugins/keyframe support) pass. Native local WebRTC peers verify established DTLS observation; existing native TCP/UDP replacement, decoding, audio preservation/delay and startup regressions pass. Normal CLI now retries supported upstream failures with saved credentials and one persistent RTSP listener; no repeated URL printing or QR login. User clarified delay semantics: each ten-minute healthy session resets backoff, so its next recovery starts around one second after cleanup; repeated unsuccessful attempts increase to thirty seconds. Real-camera/VLC recovery, long outages and two-hour stability remain unverified. No camera access, private-session writes, Go modifications, commits or pushes. | Await user live-camera trial; no further feature work authorized |

| 2026-10-23 | User provided live logs spanning 21:50:32 UTC to 00:11:24 UTC the following day: 15 retry/recovered pairs, attempts 7 through 22, about 4.4–6.4 seconds warning-to-recovery, no terminal exit shown. Ten-minute upstream cutoff persists; all reported categories are mqtt_timeout, which does not prove its root cause. Live upstream recovery is demonstrated across more than two hours; explicit VLC audio/video continuity and clean restart remain unconfirmed. User requested committing the fix with required co-author attribution. No push authorized. | Commit reviewed recovery changes; await VLC/restart confirmation |

| 2026-11-05 | User confirmed VLC works and video resumes after automatic reconnects. Removed remaining usage-experiment tests and documentation after the runtime counters had already been removed; existing recovery tests restored. Focused RTSP/diagnostic verification: 29 passed, 3 native checks skipped; Ruff lint/format and whitespace pass. User preference: future feature changes are code-only until readiness confirmation, then tests/docs. Optional feature discussion does not authorize implementation. Audio resumption and clean restart have not been separately recorded. | Await optional feature selection; no commit/push requested |

Append an entry each session with concrete outcomes and verification. Replace the current handoff with the latest state.

Display commit preparation (2026-11-08): user confirmed live local display
playback with screenshots and requested the final 50/50 height split and inline
adjustment comments, then explicitly requested committing the changes. The
separate ffplay command decodes one RTSP feed, rearranges its three vertical
thirds, plays audio once and supports fullscreen/fill/contain. Synthetic checks
verified view placement, padding/fill, safe native-error reporting including
zero-exit RTSP 404 failures, and Ctrl+C child cleanup. Existing native-enabled
suite: 507 passed, 1 expected skip (25.73 s); Ruff lint/format and whitespace
pass. No test files, lockfile or existing camera/media/recovery source changed.
Camera playback after reconnect in the new player and unattended boot/outage
recovery remain unverified. Original stashes and H264/SD stash retained; no push
authorized. Next step requires selecting target hardware and OS.

Player recovery checkpoint (2026-11-08): user requested committing recovery,
followed by a separate timestamp feature. Added serial retries with roughly
1/2/4/8/16/30-second jittered backoff and reset after 60 healthy seconds; startup
allows 30 seconds and video-progress stalls trigger restart after 15 seconds.
The native heartbeat branch is sampled once per second without exposing raw
logs. Clean user closure/Ctrl+C stops; permanent URL/access/dependency/filter
errors stop rather than retry. Synthetic checks covered the native filter,
startup/stall watchdogs, zero-exit network/404 errors, crash, deliberate close,
backoff reset and Ctrl+C during playback/backoff. Lint/format/whitespace pass.
No live power/network-outage acceptance is claimed. Camera bridge, SD stash,
test files and lockfile remain unchanged; no push authorized.

Camera timestamp crop checkpoint (2026-11-08): user clarified that the display
must retain the timestamp embedded in the camera video, which stops when video
stops. Removed the uncommitted computer-clock experiment. Fill mode now anchors
each crop to the top edge and removes excess height from the bottom; horizontal
cropping remains centered. Contain mode still shows the complete image with
padding. Synthetic FFmpeg frames verified top-edge markers survive in all three
views and a static input produces identical frames. Source lint/format and
whitespace checks passed. User requested this commit; no test files, bridge
code, private sessions or stashes changed. No push authorized.

Outage recovery acceptance checkpoint (2026-11-10): user confirmed all three
manual Mac checks passed: bridge-computer Wi-Fi disabled/restored, camera power
disconnected/restored, and foreground bridge stopped/restarted while the display
stayed open. Moving video, advancing camera timestamps and sound returned
without manual player restart, and playback continued through another ten-minute
camera reconnect. These are user-run observations, not agent camera access.

The accepted fixes retry native player exits before first video even on status
zero, retain recorded network failures as retryable, and replace the fps=1
heartbeat branch with actual-frame monitoring. A two-frame synthetic timestamp
gap produced 122 monitor events with the old filter versus two with the new
filter. RTSP queue overflow now retires shared playback media and closes viewer
connections, allowing a new client pipeline while preserving the listener and
upstream. The existing packet/byte bounds and fatal cleanup handling remain.
Native TCP/UDP regression checks fill an appsrc queue to the actual 64-packet
limit, trigger viewer retirement and verify replacement video decoding and audio
payloads. Process regressions cover startup exit, network failure after video,
normal closure, fatal access/path errors, crash, stall and interrupting retries.

User requested tests, documentation and this commit after live acceptance.
Final verification: 521 passed, 1 expected skip with native tests enabled
(36.25 s); Ruff lint/format and whitespace checks passed. The new UDP viewer
probe includes the display's one-second retry gap instead of overlapping native
socket teardown with an immediate replacement. Existing CLI tests now use
temporary data directories, avoiding the user's running bridge; delivery stubs
return the new packet-acceptance result. No runtime fix was needed during this
verification step.
No accounts, session JSON or raw signaling were captured. Status/stop code is
already committed as c1352c3. Mac launchd service work is preserved separately
in the stash named `Paused Mac launchd service commands - activation not tested
- 2026-11-09`; no service was installed or activated. Recovery and H264/SD stash
backups remain intact. Next action requires a user request to restore the Mac
service work; 24-hour stability and Raspberry Pi deployment remain pending.

Mac service restoration/testing checkpoint (2026-11-10): user requested restoring
the service stash and testing background operation, with a reusable guide for
another Mac. Applied stash b1c6145 without dropping it or changing branches.
Restored the five service commands and SIGTERM cleanup and added the service
label to status for targeted diagnostics. No permanent test files were added.

Doctor passed all 20 plugins. Verified private plist/log permissions, valid
launchd configuration and install-without-activation before starting the real
saved camera in the background. Startup and clean unload/start returned to
streaming. A targeted launchd SIGKILL test produced a different job process,
returned to streaming in about 4.1 seconds and left exactly one listener process
on port 8554. A ten-second FFmpeg null-output check decoded 92 video frames with
audio selected; no recording saved. The short initial decode did not output video
and was not counted as successful playback; native decode/mux messages mean no
error-free or synchronized visible/audible playback claim is made.

Created the Mac service testing guide (now `docs/macos.md`) with other-Mac preparation, install/start,
status, tests, logs, stop and uninstall. Stop retains next-login startup;
uninstall removes it while preserving saved sessions and camera cache. A later
user-requested cleanup change also removes generated stdout/stderr logs and
empty app-owned log folders; unrelated files and shared bridge-control locks
remain. Cleanup was verified using a temporary home directory, not by removing
the real running service. The Mac guide was shortened and both status commands
are explained in a command table.
Service is left installed and running by user request. Display video/audio,
terminal-closure playback, logout/login startup, background outage acceptance
and 24-hour stability await tester confirmation. No user logout/reboot or GUI
display was initiated by the agent. The foreground outage acceptance remains
separate evidence. All stashes and private sessions preserved; no commit/push.
After restoration, the existing native-enabled suite passed: 521 passed,
1 expected skip (36.40 s). Ruff lint/format, whitespace checks and local guide
links passed. No new permanent test files were added.

### Linux systemd user-service verification (2026-12-22)

- Added `runtime/linux_service.py` with small functions for user unit locations
  under `$XDG_CONFIG_HOME/systemd/user/` (default `~/.config/systemd/user/`),
  private logs under `$XDG_STATE_HOME/tuya-rtsp-bridge/<key>/` (default
  `~/.local/state/tuya-rtsp-bridge/<key>/`), unit generation, install/start/
  stop/status/uninstall and lingering detection through `loginctl`.
- The generated unit uses the absolute uv path and project checkout, explicit
  `PATH`/`TMPDIR`, `Restart=on-failure`, `RestartSec=30`, `TimeoutStopSec=30`,
  `UMask=0077`, and appends stdout/stderr to private `stdout.log`/`stderr.log`.
  Installation writes the unit and runs `daemon-reload` without starting it;
  start enables and starts the user unit; stop leaves automatic startup
  installed; uninstall removes the unit and generated logs while preserving
  saved data and user files.
- `cli/service.py` dispatches to `mac_service` on macOS and `linux_service` on
  Linux, prints Linux enabled/active/linger/log-folder fields, and shows the
  `sudo loginctl enable-linger <user>` hint when lingering is not enabled.
- Verification: **539 passed, 11 skipped** without native tests (2.74 s),
  including 28 new mocked service/CLI tests. Ruff lint, Ruff format on changed
  files and Git whitespace checks passed. Global `ruff format --check .` still
  reports pre-existing drift in `cameras/discovery.py` and `display/player.py`;
  unrelated files were left untouched. No live Pi service installation, boot
  startup or camera playback through systemd was performed by the agent.

### Decision log

| Decision | Reason |
|---|---|
| Separate Python repository | User preference; independent releases and documentation |
| Python with native media libraries | User preference; no maintained Go application code |
| GStreamer WebRTC and RTSP | RTP-level access and data channels; compatibility must pass M3 |
| Working Go branch remains reference | Preserve the only confirmed camera success |
| Camera test before broad migration | Resolve the main technical uncertainty early |
| Save plan in reference checkout initially | Persist progress immediately; transfer authority when the Python repository exists |
| Name: `tuya-rtsp-bridge`; use uv | User selections |
| Functions and small modules; minimal classes | User maintenance preference |
| Wait for “continue” after each step | User wants to analyze progress incrementally |
| Stop at working playback commit 937beb7 | User currently needs watching/listening only; resume feature migration only on explicit request |
| README is current operational handoff | Future agents must understand the working process and resolved issues without conversation context; plan retains detailed milestones/history |
| Relative paths and placeholder accounts only | User explicitly requests no sensitive data or full computer paths in documentation |
