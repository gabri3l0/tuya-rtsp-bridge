"""Command-line entry point."""

import logging
from pathlib import Path

import click

from tuya_rtsp_bridge.cli.auth import auth
from tuya_rtsp_bridge.cli.cameras import cameras
from tuya_rtsp_bridge.cli.display import display
from tuya_rtsp_bridge.cli.rtsp import rtsp
from tuya_rtsp_bridge.cli.service import service
from tuya_rtsp_bridge.data.storage import get_data_dir
from tuya_rtsp_bridge.logging import configure_logging, log_event


@click.group()
@click.version_option(package_name="tuya-rtsp-bridge")
@click.option(
    "--log-level",
    type=click.Choice(["DEBUG", "INFO", "WARNING", "ERROR"], case_sensitive=False),
    default="INFO",
    show_default=True,
    help="Set the application log level (JSON events on stderr).",
)
@click.option(
    "--data-dir",
    type=click.Path(path_type=Path, file_okay=False),
    help="Dedicated session directory (default: .tuya-data in the current directory).",
)
@click.pass_context
def main(ctx: click.Context, log_level: str, data_dir: Path | None) -> None:
    """Bridge Tuya camera streams to RTSP.

    Python migration in progress. HEVC RTSP playback requires live verification.
    """
    configure_logging(log_level)
    ctx.ensure_object(dict)
    ctx.obj["data_dir"] = get_data_dir(data_dir)


@main.command()
@click.pass_context
def doctor(ctx: click.Context) -> None:
    """Check local WebRTC, RTSP, and codec dependencies."""
    from tuya_rtsp_bridge.runtime.diagnostics import check_media

    log_event(logging.DEBUG, "media_check_started")
    report = check_media()
    log_event(
        logging.INFO if report["ok"] else logging.ERROR,
        "media_check_completed",
        available=report["ok"],
    )
    for message in report["messages"]:
        click.echo(message)
    if not report["ok"]:
        click.echo("Install native libraries, then run uv sync --locked --extra media.")
        click.echo(
            "On macOS, Homebrew library paths are detected automatically. "
            "Check your Homebrew installation if native libraries are missing."
        )
        click.echo("See README.md: Media dependencies on macOS.")
        ctx.exit(1)


@main.command("import-go")
@click.argument("source", type=click.Path(path_type=Path, file_okay=False, exists=True))
@click.option(
    "--dry-run", is_flag=True, help="Validate and preview counts without writing."
)
@click.pass_context
def import_go(ctx: click.Context, source: Path, dry_run: bool) -> None:
    """Copy saved accounts/cameras from a Go .tuya-data directory."""
    from tuya_rtsp_bridge.data.importer import import_go_data

    try:
        counts = import_go_data(source, ctx.obj["data_dir"], dry_run=dry_run)
    except (OSError, ValueError) as exc:
        log_event(logging.ERROR, "go_import_failed", error_type=type(exc).__name__)
        if isinstance(exc, OSError):
            raise click.ClickException(
                "Unable to access local storage. An I/O failure may leave a partial "
                "copy; use a new empty destination before retrying."
            ) from None
        raise click.ClickException(str(exc)) from None
    log_event(
        logging.INFO,
        "go_import_validated" if dry_run else "go_import_completed",
        **counts,
    )
    click.echo(
        f"{'Validated' if dry_run else 'Imported'} {counts['users']} account(s) "
        f"and {counts['cameras']} camera(s)."
    )
    if dry_run:
        click.echo("No files written.")


main.add_command(auth)
main.add_command(cameras)
main.add_command(display)
main.add_command(rtsp)
main.add_command(service)
