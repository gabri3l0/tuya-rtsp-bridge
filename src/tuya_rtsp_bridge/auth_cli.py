"""Small authentication commands; login requires an explicit user command."""

import asyncio
import logging
import re

import click

from tuya_rtsp_bridge import storage
from tuya_rtsp_bridge.logging import log_event
from tuya_rtsp_bridge.regions import REGIONS


@click.group()
def auth() -> None:
    """Manage Tuya account authentication."""


@auth.command("show-regions")
def show_regions() -> None:
    """List configured regional endpoints without contacting Tuya."""
    for name, region in REGIONS.items():
        click.echo(f"{name:12} {region['host']:30} {region['description']}")


@auth.command("add")
@click.argument("region", type=click.Choice(list(REGIONS)))
@click.argument("email")
@click.option(
    "--timeout",
    type=click.IntRange(1, 600),
    default=120,
    show_default=True,
    help="Seconds to wait for approval after showing the QR code.",
)
@click.option(
    "--replace",
    is_flag=True,
    help="Replace an existing session only after successful login.",
)
@click.pass_context
def add_user(
    ctx: click.Context, region: str, email: str, timeout: int, replace: bool
) -> None:
    """Add an account by scanning a QR code in your Tuya mobile app."""
    from tuya_rtsp_bridge.qr_auth import login_qr

    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise click.BadParameter("Enter a valid email address.", param_hint="email")
    directory = ctx.obj["data_dir"]
    try:
        storage.user_key(region, email)
        existing = storage.get_user(directory, region, email)
        if existing is not None and not replace:
            raise click.ClickException(
                "Account already exists. Use --replace to reauthenticate."
            )
        log_event(logging.INFO, "qr_login_started", region=region)

        def display(code: str) -> None:
            click.echo("Scan this code in your Tuya mobile app and approve the login:")
            click.echo(code)
            click.echo("Waiting for approval. Press Ctrl+C to cancel.")

        session_data = asyncio.run(login_qr(region, email, display, timeout=timeout))
        storage.save_user(directory, region, email, session_data)
    except OSError:
        log_event(logging.ERROR, "qr_login_failed", error_type="OSError")
        raise click.ClickException("Unable to access local session storage.") from None
    except (ValueError, RuntimeError) as exc:
        log_event(logging.ERROR, "qr_login_failed", error_type=type(exc).__name__)
        raise click.ClickException(str(exc)) from None
    log_event(logging.INFO, "qr_login_completed", region=region)
    click.echo("Account session saved.")
