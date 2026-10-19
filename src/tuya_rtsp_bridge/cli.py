"""Command-line entry point."""

import logging

import click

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
def main(log_level: str) -> None:
    """Bridge Tuya camera streams to RTSP.

    Python migration in progress. Camera commands will be added in later steps.
    """
    configure_logging(log_level)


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
