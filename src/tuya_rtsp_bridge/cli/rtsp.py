"""Foreground RTSP command; live account access happens only when invoked."""

import asyncio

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
    from tuya_rtsp_bridge.streaming.camera_stream import serve_camera

    def ready(urls):
        click.echo("Camera packets received. Open an endpoint in VLC:")
        for url in urls:
            click.echo(url)
        click.echo("Running in the foreground. Press Ctrl+C to stop.")

    click.echo("Connecting saved camera...")
    try:
        asyncio.run(
            serve_camera(
                ctx.obj["data_dir"],
                camera,
                user,
                resolution=resolution,
                host=host,
                port=port,
                timeout=timeout,
                ready=ready,
            )
        )
    except KeyboardInterrupt:
        click.echo("Stopped.")
    except OSError:
        raise click.ClickException(
            "Unable to access storage or native networking. "
            "Run doctor and check the bind address/port."
        ) from None
    except (ValueError, RuntimeError) as exc:
        raise click.ClickException(str(exc)) from None
