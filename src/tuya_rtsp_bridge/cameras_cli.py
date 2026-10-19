"""Explicit camera discovery commands."""

import asyncio
import logging

import click

from tuya_rtsp_bridge.discovery import refresh_cameras
from tuya_rtsp_bridge.logging import log_event
from tuya_rtsp_bridge.regions import REGIONS


@click.group()
def cameras() -> None:
    """Discover and manage Tuya cameras."""


@cameras.command("refresh")
@click.argument("region", type=click.Choice(list(REGIONS)))
@click.argument("email")
@click.pass_context
def refresh(ctx: click.Context, region: str, email: str) -> None:
    """Discover owned/shared cameras for one saved account."""
    log_event(logging.INFO, "camera_discovery_started", region=region)
    try:
        count = asyncio.run(refresh_cameras(ctx.obj["data_dir"], region, email))
    except (OSError, ValueError, RuntimeError) as exc:
        log_event(
            logging.ERROR, "camera_discovery_failed", error_type=type(exc).__name__
        )
        message = (
            "Unable to access local camera/session storage."
            if isinstance(exc, OSError)
            else str(exc)
        )
        raise click.ClickException(message) from None
    log_event(logging.INFO, "camera_discovery_completed", region=region, count=count)
    click.echo(f"Saved {count} camera(s) for this account.")
    click.echo("Camera capabilities and RTSP streaming are not implemented yet.")
