"""Linux HDMI-CEC TV-input commands for on-demand streaming."""

import shutil
import subprocess

import click


def backend():
    from tuya_rtsp_bridge.runtime import tv_service

    return tv_service


def watch_options(function):
    options = [
        click.option(
            "--device",
            default="/dev/cec0",
            show_default=True,
            help="HDMI-CEC adapter connected to the TV.",
        ),
        click.option(
            "--physical-address",
            default="1.0.0.0",
            show_default=True,
            help="Physical address announced when the TV selects the Pi input.",
        ),
        click.option(
            "--osd-name",
            default="Raspberry Pi",
            show_default=True,
            help="Name registered as a CEC playback device.",
        ),
        click.option(
            "--layout",
            type=click.Choice(["three", "source"]),
            default="source",
            show_default=True,
            help="Display layout used for the camera stream.",
        ),
        click.option(
            "--fit",
            type=click.Choice(["fill", "contain"]),
            default="fill",
            show_default=True,
            help="Display fit for the three-view layout.",
        ),
        click.option(
            "--hwdecode/--no-hwdecode",
            default=True,
            show_default=True,
            help="Use Linux hardware HEVC decoding for the display.",
        ),
        click.option(
            "--fullscreen",
            is_flag=True,
            help="Open the display in fullscreen.",
        ),
        click.option(
            "--startup-timeout",
            type=click.IntRange(5, 300),
            default=60,
            show_default=True,
            help=(
                "Seconds before showing a startup timeout warning; the "
                "status screen stays visible while retrying."
            ),
        ),
    ]
    for option in reversed(options):
        function = option(function)
    return function


def perform(action, *arguments, **options):
    try:
        return action(*arguments, **options)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from None
    except (OSError, RuntimeError, subprocess.SubprocessError):
        raise click.ClickException(
            "TV watcher operation failed. Check the CEC adapter, service "
            "installation and logs with tv status."
        ) from None


def _watch_arguments(
    device,
    physical_address,
    osd_name,
    layout,
    fit,
    hwdecode,
    fullscreen,
    startup_timeout,
):
    arguments = [
        "--device",
        device,
        "--physical-address",
        physical_address,
        "--osd-name",
        osd_name,
        "--layout",
        layout,
        "--fit",
        fit,
        "--startup-timeout",
        str(startup_timeout),
    ]
    arguments.append("--hwdecode" if hwdecode else "--no-hwdecode")
    if fullscreen:
        arguments.append("--fullscreen")
    return arguments


@click.group()
def tv():
    """Start and stop the bridge from the TV's HDMI-CEC input selection (Linux)."""


@tv.command("watch")
@watch_options
@click.pass_context
def watch(
    ctx,
    device,
    physical_address,
    osd_name,
    layout,
    fit,
    hwdecode,
    fullscreen,
    startup_timeout,
):
    """Watch HDMI-CEC and run the bridge/display only while the Pi input is active."""
    from tuya_rtsp_bridge.runtime.tv_session import watch as watch_cec

    click.echo("Watching HDMI-CEC for the Raspberry Pi input. Press Ctrl+C to stop.")
    perform(
        watch_cec,
        ctx.obj["data_dir"],
        device=device,
        physical_address=physical_address,
        osd_name=osd_name,
        layout=layout,
        fit=fit,
        hwdecode=hwdecode,
        fullscreen=fullscreen,
        startup_timeout=float(startup_timeout),
    )
    click.echo("TV watcher stopped.")


@tv.command("install")
@watch_options
@click.pass_context
def install(
    ctx,
    device,
    physical_address,
    osd_name,
    layout,
    fit,
    hwdecode,
    fullscreen,
    startup_timeout,
):
    """Install the user service and disable the bridge's boot auto-start."""
    service_backend = perform(backend)
    arguments = _watch_arguments(
        device,
        physical_address,
        osd_name,
        layout,
        fit,
        hwdecode,
        fullscreen,
        startup_timeout,
    )
    perform(service_backend.install, ctx.obj["data_dir"], arguments)
    click.echo("TV watcher installed. Bridge boot auto-start disabled.")
    result = perform(service_backend.status, ctx.obj["data_dir"])
    cec = shutil.which("cec-ctl") or "cec-ctl"
    click.echo(
        "CEC monitor mode requires CAP_NET_ADMIN. If it fails, run: "
        f"sudo setcap cap_net_admin+ep {cec}"
    )
    if result["linger"] != "yes":
        click.echo(
            "To start at boot without logging in, run: "
            f"sudo loginctl enable-linger {result['user']}"
        )
    click.echo(
        "Run tv start when ready; the bridge starts only when the TV selects the Pi."
    )


@tv.command("start")
@click.pass_context
def start(ctx):
    """Enable and start the TV watcher service."""
    service_backend = perform(backend)
    perform(service_backend.start, ctx.obj["data_dir"])
    click.echo("TV watcher start requested. Use tv status to check it.")


@tv.command("status")
@click.pass_context
def status(ctx):
    """Show watcher supervision, logs and current bridge state."""
    from tuya_rtsp_bridge.cli.service import format_uptime
    from tuya_rtsp_bridge.runtime.status_format import (
        bridge_error_lines,
        rtc_download_lines,
    )

    service_backend = perform(backend)
    result = perform(service_backend.status, ctx.obj["data_dir"])
    label = service_backend.locations(ctx.obj["data_dir"])["label"]
    click.echo(f"TV watcher label: {label}")
    click.echo(f"Installed: {'yes' if result['installed'] else 'no'}")
    click.echo(f"Enabled: {'yes' if result['enabled'] else 'no'}")
    click.echo(f"Active: {'yes' if result['active'] else 'no'}")
    click.echo(f"Linger: {result['linger']}")
    click.echo(f"Logs: {result['logs']}")
    if result["linger"] == "no":
        click.echo(
            "Enable boot startup without login: "
            f"sudo loginctl enable-linger {result['user']}"
        )
    bridge = result["bridge"]
    click.echo(f"Bridge: {bridge['state']}")
    if bridge["state"] != "stopped":
        click.echo(f"Uptime: {format_uptime(bridge['uptime_seconds'])}")
        click.echo(f"Attempt: {bridge['attempt']}")
        for line in bridge_error_lines(bridge):
            click.echo(line)
        for line in rtc_download_lines(bridge.get("traffic")):
            click.echo(line)
        for url in bridge["urls"]:
            click.echo(url)


@tv.command("stop")
@click.pass_context
def stop(ctx):
    """Stop the TV watcher, display and bridge; boot startup remains installed."""
    service_backend = perform(backend)
    perform(service_backend.stop, ctx.obj["data_dir"])
    click.echo("TV watcher stopped. The bridge can start again on the next TV event.")


@tv.command("uninstall")
@click.pass_context
def uninstall(ctx):
    """Stop and remove the TV watcher; keep the bridge service and saved data."""
    service_backend = perform(backend)
    perform(service_backend.uninstall, ctx.obj["data_dir"])
    click.echo("TV watcher configuration and generated logs removed.")
    click.echo("Bridge service, saved accounts and camera cache preserved.")
