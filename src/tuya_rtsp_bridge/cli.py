"""Command-line entry point."""

import logging
from pathlib import Path

import click

from tuya_rtsp_bridge.logging import configure_logging, log_event
from tuya_rtsp_bridge.storage import get_data_dir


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

    Python migration in progress. Camera commands will be added in later steps.
    """
    configure_logging(log_level)
    ctx.ensure_object(dict)
    ctx.obj["data_dir"] = get_data_dir(data_dir)


@main.command()
@click.pass_context
def doctor(ctx: click.Context) -> None:
    """Check local WebRTC, RTSP, and codec dependencies."""
    from tuya_rtsp_bridge.diagnostics import check_media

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
            "On macOS, set DYLD_FALLBACK_LIBRARY_PATH to your Homebrew lib directory."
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
    from tuya_rtsp_bridge.importer import import_go_data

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


@main.group()
def auth() -> None:
    """Manage Tuya account authentication."""


@auth.command("show-regions")
def show_regions() -> None:
    """List configured regional endpoints without contacting Tuya."""
    from tuya_rtsp_bridge.regions import REGIONS

    for name, region in REGIONS.items():
        click.echo(f"{name:12} {region['host']:30} {region['description']}")
