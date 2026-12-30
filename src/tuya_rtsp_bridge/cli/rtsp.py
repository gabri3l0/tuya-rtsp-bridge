"""Foreground RTSP command; live account access happens only when invoked."""

import asyncio
import time

import click


@click.group()
def rtsp():
    """Stream a saved camera to a local RTSP endpoint."""


@rtsp.command("start")
@click.argument("camera", required=False)
@click.option("--user", help="Exact account key when camera selection is ambiguous.")
@click.option(
    "--resolution", type=click.Choice(["hd", "sd"]), default="hd", show_default=True
)
@click.option(
    "--host",
    default="127.0.0.1",
    show_default=True,
    help="RTSP bind IP; use a LAN address for remote clients.",
)
@click.option("--port", type=click.IntRange(1, 65535), default=8554, show_default=True)
@click.option(
    "--timeout",
    type=click.IntRange(1, 120),
    default=30,
    show_default=True,
    help="Seconds for negotiation or an incoming packet.",
)
@click.pass_context
def start(ctx, camera, user, resolution, host, port, timeout):
    """Connect one cached HEVC camera; omit CAMERA when only one is cached."""
    from tuya_rtsp_bridge.runtime.bridge_control import run_controlled
    from tuya_rtsp_bridge.streaming.camera_stream import serve_camera

    state = {"state": "connecting", "attempt": 0, "urls": []}

    def ready(urls):
        click.echo("Camera packets received. Open an endpoint in VLC:")
        for url in urls:
            click.echo(url)
        click.echo("Running in the foreground. Press Ctrl+C to stop.")

    click.echo("Connecting saved camera...")
    try:

        async def stream():
            await serve_camera(
                ctx.obj["data_dir"],
                camera,
                user,
                resolution=resolution,
                host=host,
                port=port,
                timeout=timeout,
                ready=ready,
                control_state=state,
            )

        asyncio.run(run_controlled(ctx.obj["data_dir"], stream, state))
        click.echo("Stopped.")
    except KeyboardInterrupt:
        click.echo("Stopped.")
    except OSError:
        raise click.ClickException(
            "Unable to access storage or native networking. "
            "Run doctor and check the bind address/port."
        ) from None
    except (ValueError, RuntimeError) as exc:
        raise click.ClickException(str(exc)) from None


@rtsp.command("status")
@click.pass_context
def status(ctx):
    """Show the bridge using this data directory; no camera/cloud access."""
    from tuya_rtsp_bridge.runtime.bridge_control import request
    from tuya_rtsp_bridge.runtime.status_format import (
        bridge_error_lines,
        rtc_download_lines,
    )

    try:
        result = request(ctx.obj["data_dir"], "status")
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    click.echo(f"Bridge: {result['state']}")
    if result["state"] != "stopped":
        seconds = result["uptime_seconds"]
        click.echo(f"Uptime: {seconds // 3600}h {seconds // 60 % 60}m {seconds % 60}s")
        click.echo(f"Attempt: {result['attempt']}")
        for line in bridge_error_lines(result):
            click.echo(line)
        for line in rtc_download_lines(result.get("traffic")):
            click.echo(line)
        for url in result["urls"]:
            click.echo(url)


@rtsp.command("stop")
@click.pass_context
def stop(ctx):
    """Cleanly stop the bridge using this data directory; leave the display open."""
    from tuya_rtsp_bridge.runtime.bridge_control import request

    try:
        result = request(ctx.obj["data_dir"], "stop")
        if result["state"] == "stopped":
            click.echo("Bridge is not running.")
            return
        click.echo("Stopping bridge...")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            time.sleep(0.2)
            if request(ctx.obj["data_dir"], "status")["state"] == "stopped":
                click.echo("Stopped.")
                return
        raise ValueError("Shutdown is still in progress. Check rtsp status.")
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
