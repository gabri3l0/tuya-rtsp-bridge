"""Explicit camera discovery commands."""

import asyncio
import json
import logging

import click

from tuya_rtsp_bridge.cameras.camera_config import cacheable_capabilities
from tuya_rtsp_bridge.cameras.discovery import refresh_cameras
from tuya_rtsp_bridge.cloud.regions import REGIONS
from tuya_rtsp_bridge.data import storage
from tuya_rtsp_bridge.logging import log_event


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
    click.echo(f"Saved {count} camera(s) with capabilities for this account.")
    click.echo("Use rtsp start to test a supported HEVC stream.")


def cached_cameras(directory, user: str | None) -> list[dict]:
    """Read cached records; a user filter is an exact local account key."""
    try:
        records = storage.get_camera_registry(directory)["cameras"]
    except OSError:
        raise click.ClickException("Unable to access local camera storage.") from None
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    for camera in records:
        for field in ("deviceName", "category", "productId", "uuid", "rtspPath"):
            if field in camera and not isinstance(camera[field], str):
                raise click.ClickException(
                    "Cached camera metadata is invalid. Run cameras refresh."
                )
    return [camera for camera in records if user is None or camera["userKey"] == user]


@cameras.command("list")
@click.option(
    "--user", "-u", help="Filter by the exact account key shown in this list."
)
@click.pass_context
def list_cameras(ctx: click.Context, user: str | None) -> None:
    """List cached camera identities and assigned paths without contacting Tuya."""
    records = cached_cameras(ctx.obj["data_dir"], user)
    if not records:
        click.echo("No cached cameras. Use cameras refresh REGION EMAIL first.")
        return
    for camera in records:
        click.echo(f"{camera.get('deviceName', '')} ({camera['deviceId']})")
        click.echo(f"  Account: {camera['userKey']}")
        click.echo(f"  RTSP path: {camera.get('rtspPath') or '(refresh to assign)'}")
    click.echo("Use rtsp start to test a supported HEVC stream.")


@cameras.command("info")
@click.argument("camera")
@click.option(
    "--user", "-u", help="Select an account when camera identity/name is ambiguous."
)
@click.pass_context
def camera_info(ctx: click.Context, camera: str, user: str | None) -> None:
    """Show selected cached metadata/capabilities by ID, path, or exact name."""
    records = cached_cameras(ctx.obj["data_dir"], user)
    # IDs and paths take precedence over human-readable names.
    matches = [
        record
        for record in records
        if camera in (record["deviceId"], record.get("rtspPath"))
    ]
    if not matches:
        matches = [record for record in records if record.get("deviceName") == camera]
    if not matches:
        raise click.ClickException("Camera not found in the local cache.")
    if len(matches) != 1:
        raise click.ClickException(
            "Camera selection is ambiguous. Use --user and a device ID or unique path."
        )
    record = matches[0]
    output = {
        field: record[field]
        for field in (
            "userKey",
            "deviceId",
            "deviceName",
            "category",
            "productId",
            "uuid",
            "rtspPath",
        )
        if field in record
    }
    if record.get("skill"):
        summary = record.get("capabilities", {})
        if not isinstance(summary, dict):
            raise click.ClickException(
                "Cached capabilities are invalid. Run cameras refresh."
            )
        try:
            selected = cacheable_capabilities({**summary, "skill": record["skill"]})
        except RuntimeError as exc:
            raise click.ClickException(str(exc)) from None
        output["media"] = json.loads(selected["skill"])
        output["capabilities"] = selected["capabilities"]
    click.echo(json.dumps(output, indent=2, ensure_ascii=False))
    click.echo("Cached information; run cameras refresh REGION EMAIL to update it.")
