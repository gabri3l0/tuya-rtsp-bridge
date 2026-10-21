"""Small authentication commands; login requires an explicit user command."""

import asyncio
import logging
import re

import click

from tuya_rtsp_bridge.cloud.regions import REGIONS
from tuya_rtsp_bridge.data import storage
from tuya_rtsp_bridge.logging import log_event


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
@click.option(
    "--password",
    "use_password",
    is_flag=True,
    help="Prompt for a password instead of QR login.",
)
@click.option("--qr", "use_qr", is_flag=True, help="Use QR login (the default).")
@click.option(
    "--country-code", help="Override the reference browser login code (password only)."
)
@click.pass_context
def add_user(
    ctx: click.Context,
    region: str,
    email: str,
    timeout: int,
    replace: bool,
    use_password: bool,
    use_qr: bool,
    country_code: str | None,
) -> None:
    """Add an account with QR approval or a hidden password prompt."""
    from tuya_rtsp_bridge.auth.qr_auth import login_qr

    if use_password and use_qr:
        raise click.UsageError("Choose either --password or --qr.")
    if country_code is not None and not use_password:
        raise click.UsageError("--country-code requires --password.")
    method = "password" if use_password else "qr"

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
        if use_password:
            from tuya_rtsp_bridge.auth.password_auth import resolve_login_code

            resolve_login_code(region, country_code)
        log_event(logging.INFO, f"{method}_login_started", region=region)

        def display(code: str) -> None:
            click.echo("Scan this code in your Tuya mobile app and approve the login:")
            click.echo(code)
            click.echo("Waiting for approval. Press Ctrl+C to cancel.")

        if use_password:
            from tuya_rtsp_bridge.auth.password_auth import login_password

            entered_password = click.prompt("Password", hide_input=True)
            session_data = asyncio.run(
                login_password(
                    region, email, entered_password, country_code=country_code
                )
            )
        else:
            session_data = asyncio.run(
                login_qr(region, email, display, timeout=timeout)
            )
        storage.save_user(directory, region, email, session_data)
    except OSError:
        log_event(logging.ERROR, f"{method}_login_failed", error_type="OSError")
        raise click.ClickException("Unable to access local session storage.") from None
    except (ValueError, RuntimeError) as exc:
        log_event(
            logging.ERROR, f"{method}_login_failed", error_type=type(exc).__name__
        )
        raise click.ClickException(str(exc)) from None
    log_event(logging.INFO, f"{method}_login_completed", region=region)
    click.echo("Account session saved.")


@auth.command("list")
@click.pass_context
def list_users(ctx: click.Context) -> None:
    """List local accounts without contacting Tuya or printing session secrets."""
    try:
        users = storage.list_users(ctx.obj["data_dir"])
    except OSError:
        raise click.ClickException("Unable to access local session storage.") from None
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    if not users:
        click.echo("No saved accounts.")
        return
    click.echo("REGION        EMAIL  LAST LOGIN (UTC)")
    for user in users:
        click.echo(f"{user['region']:12}  {user['email']}  {user['lastRefresh']}")


@auth.command("test")
@click.argument("region", type=click.Choice(list(REGIONS)))
@click.argument("email")
@click.pass_context
def test_user(ctx: click.Context, region: str, email: str) -> None:
    """Probe Tuya with saved cookies; leave local session files unchanged."""
    from tuya_rtsp_bridge.auth.sessions import test_session

    try:
        user = storage.get_user(ctx.obj["data_dir"], region, email)
        if user is None:
            raise click.ClickException("Account not found. Use auth add first.")
        log_event(logging.INFO, "session_test_started", region=region)
        asyncio.run(test_session(region, email, user["sessionData"]))
    except OSError:
        raise click.ClickException("Unable to access local session storage.") from None
    except (ValueError, RuntimeError) as exc:
        log_event(logging.WARNING, "session_test_failed", error_type=type(exc).__name__)
        raise click.ClickException(
            f"{exc} Use auth refresh to sign in again if needed."
        ) from None
    log_event(logging.INFO, "session_test_completed", region=region)
    click.echo("Tuya application-info check passed. Camera access is not yet verified.")


@auth.command("refresh")
@click.argument("region", type=click.Choice(list(REGIONS)))
@click.argument("email")
@click.option(
    "--password", "use_password", is_flag=True, help="Use a hidden password prompt."
)
@click.option("--qr", "use_qr", is_flag=True, help="Use QR login (the default).")
@click.option("--country-code", help="Override the login code (password only).")
@click.option(
    "--timeout",
    type=click.IntRange(1, 600),
    default=120,
    show_default=True,
    help="Seconds to wait for QR approval.",
)
@click.pass_context
def refresh_user(
    ctx: click.Context,
    region: str,
    email: str,
    use_password: bool,
    use_qr: bool,
    country_code: str | None,
    timeout: int,
) -> None:
    """Sign in again for an existing account; preserve it if login fails."""
    try:
        user = storage.get_user(ctx.obj["data_dir"], region, email)
    except OSError:
        raise click.ClickException("Unable to access local session storage.") from None
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    if user is None:
        raise click.ClickException("Account not found. Use auth add first.")
    ctx.invoke(
        add_user,
        region=region,
        email=email,
        timeout=timeout,
        replace=True,
        use_password=use_password,
        use_qr=use_qr,
        country_code=country_code,
    )


@auth.command("remove")
@click.argument("region", type=click.Choice(list(REGIONS)))
@click.argument("email")
@click.option("--yes", is_flag=True, help="Skip confirmation for local removal.")
@click.pass_context
def remove_user(ctx: click.Context, region: str, email: str, yes: bool) -> None:
    """Remove a local account and its cached cameras; do not change Tuya."""
    directory = ctx.obj["data_dir"]
    try:
        if storage.get_user(directory, region, email) is None:
            raise click.ClickException("Account not found.")
        if not yes:
            click.confirm(
                "Remove this local session and its cached cameras?", abort=True
            )
        storage.remove_user(directory, region, email)
    except OSError:
        raise click.ClickException("Unable to update local session storage.") from None
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    log_event(logging.INFO, "local_account_removed", region=region)
    click.echo("Local account session and cached cameras removed.")
