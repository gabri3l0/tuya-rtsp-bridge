"""Command-line entry point."""

import click


@click.group()
@click.version_option(package_name="tuya-rtsp-bridge")
def main() -> None:
    """Bridge Tuya camera streams to RTSP.

    Python migration in progress. Camera commands will be added in later steps.
    """
