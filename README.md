# Tuya RTSP Bridge

A Python rebuild of [Tuya IPC Terminal](https://github.com/seydx/tuya-ipc-terminal),
using the working `fix/rtsp-audio` branch in
[the reference fork](https://github.com/gabri3l0/tuya-ipc-terminal).

Current progress: the Python CLI and development tools are set up. Authentication,
camera discovery, and streaming are planned in [MIGRATION_PLAN.md](MIGRATION_PLAN.md).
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
