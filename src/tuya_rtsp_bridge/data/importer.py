"""Explicit copy of saved Go accounts/cameras into an empty Python data folder."""

import json
from pathlib import Path

from tuya_rtsp_bridge.data import storage


def import_go_data(source: Path, destination: Path, *, dry_run: bool = False) -> dict:
    """Validate everything before writing; never change the Go source files."""
    if source.is_symlink() or destination.is_symlink():
        raise ValueError("Import directories must not be symbolic links.")
    if not source.is_dir():
        raise ValueError("Source must be an existing Go data directory.")
    source_path, destination_path = source.resolve(), destination.resolve()
    if (
        source_path == destination_path
        or source_path.is_relative_to(destination_path)
        or destination_path.is_relative_to(source_path)
    ):
        raise ValueError("Source and destination directories must not overlap.")
    if destination.exists() and not destination.is_dir():
        raise ValueError("Destination must be a dedicated data directory.")
    registry_path = destination / "cameras.json"
    if (
        any(destination.glob("user_*.json"))
        or registry_path.exists()
        or registry_path.is_symlink()
    ):
        raise ValueError(
            "Destination already contains data; choose an empty data directory."
        )

    users = storage.list_users(source)
    if not users:
        raise ValueError("Source contains no saved account sessions.")
    registry = storage.get_camera_registry(source)
    has_registry = (source / "cameras.json").exists()
    if has_registry and not isinstance(registry.get("lastUpdated"), str):
        raise ValueError("Source camera registry has no valid timestamp.")
    keys = {user["userKey"] for user in users}
    if any(camera["userKey"] not in keys for camera in registry["cameras"]):
        raise ValueError(
            "Source camera registry references an account that is missing."
        )
    try:
        json.dumps([users, registry], allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("Source contains unsupported JSON values.") from None

    counts = {"users": len(users), "cameras": len(registry["cameras"])}
    if dry_run:
        return counts
    for user in users:
        storage.save_user(
            destination,
            user["region"],
            user["email"],
            user["sessionData"],
            last_refresh=user["lastRefresh"],
        )
    if has_registry:
        storage.save_camera_registry(
            destination, registry["cameras"], last_updated=registry["lastUpdated"]
        )
    return counts
