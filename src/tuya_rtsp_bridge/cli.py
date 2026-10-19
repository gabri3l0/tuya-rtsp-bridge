"""Command-line entry point."""

import click


@click.group()
@click.version_option(package_name="tuya-rtsp-bridge")
def main() -> None:
    """Bridge Tuya camera streams to RTSP.

    Python migration in progress. Camera commands will be added in later steps.
    """


@main.command()
@click.pass_context
def doctor(ctx: click.Context) -> None:
    """Check local WebRTC, RTSP, and codec dependencies."""
    from tuya_rtsp_bridge.diagnostics import check_media

    report = check_media()
    for message in report["messages"]:
        click.echo(message)
    if not report["ok"]:
        click.echo("Install native libraries, then run uv sync --locked --extra media.")
        click.echo(
            "On macOS, set DYLD_FALLBACK_LIBRARY_PATH to your Homebrew lib directory."
        )
        click.echo("See README.md: Media dependencies on macOS.")
        ctx.exit(1)
