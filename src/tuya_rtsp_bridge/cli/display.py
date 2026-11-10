"""Open a local three-view player for an existing RTSP stream."""

import logging

import click

from tuya_rtsp_bridge.logging import log_event


@click.command()
@click.argument("rtsp_url")
@click.option("--fullscreen", is_flag=True, help="Open the display in fullscreen.")
@click.option(
    "--fit",
    type=click.Choice(["fill", "contain"]),
    default="fill",
    show_default=True,
    help="Fill crops edges to remove gaps; contain keeps full images with padding.",
)
def display(rtsp_url: str, fullscreen: bool, fit: str) -> None:
    """Arrange three stacked views from RTSP_URL into two small views and one main view.

    Start the bridge separately and use its printed HD URL. The current top view
    becomes the large bottom view. Audio plays once. Close the window or press
    Ctrl+C to stop; press F in the player to toggle fullscreen.

    Interrupted playback retries automatically. This is a continuous live view:
    pauses longer than 15 seconds also trigger recovery. Use Ctrl+C to stop
    retrying when no player window is open.
    """
    from tuya_rtsp_bridge.display.player import play

    click.echo("Opening camera display. Close the window or press Ctrl+C to stop.")
    log_event(logging.INFO, "camera_display_starting", fullscreen=fullscreen, fit=fit)
    try:
        play(rtsp_url, fullscreen=fullscreen, fit=fit)
    except KeyboardInterrupt:
        log_event(logging.INFO, "camera_display_stopped", outcome="interrupted")
        click.echo("Display stopped.")
    except (ValueError, RuntimeError) as exc:
        log_event(logging.ERROR, "camera_display_failed", error_type=type(exc).__name__)
        raise click.ClickException(str(exc)) from None
    else:
        log_event(logging.INFO, "camera_display_stopped", outcome="closed")
