"""Bridge background service commands; installation and activation are separate."""

import ipaddress
import subprocess
import sys

import click


def backend():
    if sys.platform == "darwin":
        from tuya_rtsp_bridge.runtime import mac_service

        return mac_service
    if sys.platform.startswith("linux"):
        from tuya_rtsp_bridge.runtime import linux_service

        return linux_service
    raise ValueError("Service management supports macOS and Linux with systemd.")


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
            "Service operation failed. Check the user account, "
            "file permissions and media environment; use service status."
        ) from None


@click.group()
def service():
    """Manage the bridge background service (macOS launchd or Linux systemd).

    Use the same --data-dir for all commands. Installation does not start the
    bridge. On macOS the Mac must remain awake; on Linux enable lingering to
    start at boot without logging in. The display is managed separately.
    """


@service.command("install")
@click.argument("camera", required=False)
@click.option("--user", help="Exact account key when camera selection is ambiguous.")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=click.IntRange(1, 65535), default=8554, show_default=True)
@click.option("--timeout", type=click.IntRange(1, 120), default=30, show_default=True)
@click.pass_context
def install(ctx, camera, user, host, port, timeout):
    """Prepare automatic HD bridge startup; does not start it now.

    On macOS this is a user LaunchAgent after login. On Linux this is a systemd
    user service; enable lingering to start at boot without logging in.
    Requires uv sync --locked --extra media and the native media libraries.
    Logs are private stdout.log/stderr.log files in the platform log directory.
    Log rotation is not configured yet.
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
    service_backend = perform(backend)
    perform(service_backend.install, ctx.obj["data_dir"], arguments)
    click.echo("Installed for automatic startup. Not started yet.")
    if sys.platform.startswith("linux"):
        result = perform(service_backend.status, ctx.obj["data_dir"])
        if result["linger"] != "yes":
            click.echo(
                "To start at boot without logging in, run: "
                f"sudo loginctl enable-linger {result['user']}"
            )
    click.echo("Run service start when ready. The display stays manual.")


@service.command("start")
@click.pass_context
def start(ctx):
    """Start the installed bridge in the background, or resume a stopped job."""
    service_backend = perform(backend)
    perform(service_backend.start, ctx.obj["data_dir"])
    click.echo("Service start requested. Use service status to check camera readiness.")


@service.command("status")
@click.pass_context
def status(ctx):
    """Show installation, supervision and current bridge state."""
    service_backend = perform(backend)
    result = perform(service_backend.status, ctx.obj["data_dir"])
    label = service_backend.locations(ctx.obj["data_dir"])["label"]
    click.echo(f"Service label: {label}")
    click.echo(f"Installed: {'yes' if result['installed'] else 'no'}")
    if "active" in result:
        click.echo(f"Enabled: {'yes' if result['enabled'] else 'no'}")
        click.echo(f"Active: {'yes' if result['active'] else 'no'}")
        click.echo(f"Linger: {result['linger']}")
        click.echo(f"Logs: {result['logs']}")
        if result["linger"] == "no":
            click.echo(
                "Enable boot startup without login: "
                f"sudo loginctl enable-linger {result['user']}"
            )
    else:
        click.echo(f"Loaded: {'yes' if result['loaded'] else 'no'}")
    bridge = result["bridge"]
    click.echo(f"Bridge: {bridge['state']}")
    if bridge["state"] != "stopped":
        from tuya_rtsp_bridge.runtime.status_format import (
            bridge_error_lines,
            rtc_download_lines,
        )

        click.echo(f"Uptime: {format_uptime(bridge['uptime_seconds'])}")
        click.echo(f"Attempt: {bridge['attempt']}")
        for line in bridge_error_lines(bridge):
            click.echo(line)
        for line in rtc_download_lines(bridge.get("traffic")):
            click.echo(line)
        for url in bridge["urls"]:
            click.echo(url)


@service.command("stop")
@click.pass_context
def stop(ctx):
    """Stop the service; automatic startup remains installed."""
    service_backend = perform(backend)
    perform(service_backend.stop, ctx.obj["data_dir"])
    if sys.platform == "darwin":
        click.echo("Service is unloaded. It can start again at your next login.")
    else:
        click.echo("Service is stopped. It can start again at your next boot or login.")


@service.command("uninstall")
@click.pass_context
def uninstall(ctx):
    """Stop and remove automatic startup and generated logs; preserve saved cameras."""
    service_backend = perform(backend)
    perform(service_backend.uninstall, ctx.obj["data_dir"])
    click.echo("Service configuration and generated logs removed.")
    click.echo("Saved accounts, camera cache and other files preserved.")
