"""Open a local three-view player for an existing RTSP stream."""

import logging
import signal
import threading

import click

from tuya_rtsp_bridge.logging import log_event


def _interrupt(_signum, _frame):
    raise KeyboardInterrupt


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
@click.option(
    "--layout",
    type=click.Choice(["three", "source"]),
    default="three",
    show_default=True,
    help=(
        "Three rearranges the views; source shows the original frame with "
        "minimal filtering."
    ),
)
@click.option(
    "--hwdecode",
    is_flag=True,
    help=("Use hardware HEVC decoding on Linux (Raspberry Pi 5)."),
)
@click.pass_context
def display(
    ctx: click.Context,
    rtsp_url: str,
    fullscreen: bool,
    fit: str,
    layout: str,
    hwdecode: bool,
) -> None:
    """Arrange three stacked views from RTSP_URL into two small views and one main view.

    Start the bridge separately and use its printed HD URL. The current top view
    becomes the large bottom view. Audio plays once. Close the window or press
    Ctrl+C to stop; press F in the player to toggle fullscreen.

    Linux uses mpv for GPU OpenGL playback; macOS uses ffplay. Use
    `--layout source` for the camera's original frame without rearrangement
    filters, which uses less CPU on slower machines. On Raspberry Pi OS, add
    `--hwdecode` to decode HEVC in hardware; source layout leaves DRM frames on
    the GPU. Interrupted playback retries automatically. This is a continuous
    live view: pauses longer than 15 seconds also trigger recovery. Use Ctrl+C
    to stop retrying when no player window is open.
    """
    from tuya_rtsp_bridge.display.player import play

    def bridge_status():
        from tuya_rtsp_bridge.runtime.bridge_control import request

        try:
            return request(ctx.obj["data_dir"], "status")
        except (OSError, ValueError):
            return {}

    click.echo("Opening camera display. Close the window or press Ctrl+C to stop.")
    log_event(
        logging.INFO,
        "camera_display_starting",
        fullscreen=fullscreen,
        fit=fit,
        layout=layout,
        hwdecode=hwdecode,
    )
    previous_term = None
    if threading.current_thread() is threading.main_thread():
        previous_term = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, _interrupt)
    try:
        play(
            rtsp_url,
            fullscreen=fullscreen,
            fit=fit,
            layout=layout,
            hwdecode=hwdecode,
            status_provider=bridge_status,
        )
    except KeyboardInterrupt:
        log_event(logging.INFO, "camera_display_stopped", outcome="interrupted")
        click.echo("Display stopped.")
    except (ValueError, RuntimeError) as exc:
        log_event(logging.ERROR, "camera_display_failed", error_type=type(exc).__name__)
        raise click.ClickException(str(exc)) from None
    else:
        log_event(logging.INFO, "camera_display_stopped", outcome="closed")
    finally:
        if previous_term is not None:
            signal.signal(signal.SIGTERM, previous_term)
