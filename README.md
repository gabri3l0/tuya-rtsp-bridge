# Tuya RTSP Bridge

A Python rebuild of [Tuya IPC Terminal](https://github.com/seydx/tuya-ipc-terminal),
using the working `fix/rtsp-audio` branch in
[the reference fork](https://github.com/gabri3l0/tuya-ipc-terminal).

Current progress: the Python CLI, dependency checks, logging, and development
tools are set up. Authentication, camera discovery, and streaming are planned in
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

For uv-managed Python on macOS, expose Homebrew's native library directory.
The libffi path also provides headers needed to build PyGObject. Run these in
the same terminal as the uv commands; they do not edit your shell profile:

```sh
export PKG_CONFIG_PATH="$(brew --prefix libffi)/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
export DYLD_FALLBACK_LIBRARY_PATH="$(brew --prefix)/lib${DYLD_FALLBACK_LIBRARY_PATH:+:$DYLD_FALLBACK_LIBRARY_PATH}"
uv sync --locked --extra media
```

Check that Python loads GStreamer:

```sh
uv run --locked --extra media python - <<'PY'
import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

Gst.init(None)
print(Gst.version_string())
print("WebRTC available:", Gst.ElementFactory.find("webrtcbin") is not None)
print("ICE available:", Gst.ElementFactory.find("nicesrc") is not None)
PY
```

Use `--extra media` when running media-related commands. CLI help and the
current tests also work without that extra. Camera streaming is still pending.
Check all required media dependencies with:

```sh
uv run --locked --extra media tuya-rtsp-bridge doctor
```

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
