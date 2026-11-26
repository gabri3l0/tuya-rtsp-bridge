"""Mac bridge service commands; installation and activation are separate actions."""

import ipaddress
import subprocess

import click

from tuya_rtsp_bridge.runtime import mac_service


def format_uptime(seconds: int) -> str:
    """Format elapsed uptime using fixed 30-day months."""
    remaining = max(0, int(seconds))
    units = (
        ("mes", 30 * 24 * 60 * 60),
        ("día", 24 * 60 * 60),
        ("hora", 60 * 60),
        ("minuto", 60),
        ("segundo", 1),
    )
    parts = []
    for label, unit_seconds in units:
        value, remaining = divmod(remaining, unit_seconds)
        parts.append(f"{value} {label}{'' if value == 1 else 's'}")
    return ", ".join(parts)


def perform(action, *arguments):
    try:
        return action(*arguments)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    except (OSError, subprocess.SubprocessError):
        # Keep native command output and full installation paths private.
        raise click.ClickException(
            "Service operation failed. Check the logged-in Mac account, "
            "file permissions and media environment; use service status."
        ) from None


@click.group()
def service():
    """Manage the Mac bridge after login; Raspberry Pi service support is pending.

    Use the same --data-dir for all commands. Installation does not start the
    bridge. The Mac must remain awake. The display is managed separately.
    """


@service.command("install")
@click.argument("camera", required=False)
@click.option("--user", help="Exact account key when camera selection is ambiguous.")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=click.IntRange(1, 65535), default=8554, show_default=True)
@click.option("--timeout", type=click.IntRange(1, 120), default=30, show_default=True)
@click.pass_context
def install(ctx, camera, user, host, port, timeout):
    """Prepare automatic HD bridge startup at login, without starting it now.

    Requires uv sync --locked --extra media and the native media libraries.
    Logs are private stdout.log/stderr.log files under the user's Library/Logs/
    tuya-rtsp-bridge directory. Log rotation is not configured yet.
    """
    try:
        ipaddress.ip_address(host)
    except ValueError:
        raise click.BadParameter("Use an IP address.", param_hint="--host") from None
    arguments = ["--resolution", "hd", "--host", host, "--port", str(port)]
    arguments += ["--timeout", str(timeout)]
    if user:
        arguments += ["--user", user]
    if camera:
        arguments += ["--", camera]
    perform(mac_service.install, ctx.obj["data_dir"], arguments)
    click.echo("Installed for startup after login. Not started yet.")
    click.echo("Run service start when ready. The display stays manual.")


@service.command("start")
@click.pass_context
def start(ctx):
    """Start the installed bridge in the background, or resume a stopped job."""
    perform(mac_service.start, ctx.obj["data_dir"])
    click.echo("Service start requested. Use service status to check camera readiness.")


@service.command("status")
@click.pass_context
def status(ctx):
    """Show installation, launchd supervision and current bridge state."""
    result = perform(mac_service.status, ctx.obj["data_dir"])
    click.echo(f"Service label: {mac_service.locations(ctx.obj['data_dir'])['label']}")
    click.echo(f"Installed: {'yes' if result['installed'] else 'no'}")
    click.echo(f"Loaded: {'yes' if result['loaded'] else 'no'}")
    bridge = result["bridge"]
    click.echo(f"Bridge: {bridge['state']}")
    if bridge["state"] != "stopped":
        click.echo(f"Uptime: {format_uptime(bridge['uptime_seconds'])}")
        click.echo(f"Attempt: {bridge['attempt']}")
        for url in bridge["urls"]:
            click.echo(url)


@service.command("stop")
@click.pass_context
def stop(ctx):
    """Unload and stop the service; login startup remains installed."""
    perform(mac_service.stop, ctx.obj["data_dir"])
    click.echo("Service is unloaded. It can start again at your next login.")


@service.command("uninstall")
@click.pass_context
def uninstall(ctx):
    """Stop and remove login startup and generated logs; preserve saved cameras."""
    perform(mac_service.uninstall, ctx.obj["data_dir"])
    click.echo("Service configuration and generated logs removed.")
    click.echo("Saved accounts, camera cache and other files preserved.")
