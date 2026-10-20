"""Private local JSON storage using simple functions and Go-compatible fields."""

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def get_data_dir(path: str | Path | None = None) -> Path:
    """Select a dedicated data directory without creating it on reads/help."""
    return Path(path).expanduser() if path is not None else Path.cwd() / ".tuya-data"


def user_key(region: str, email: str) -> str:
    """Keep reference account keys while rejecting unsafe filename components."""
    if not re.fullmatch(r"[a-z0-9-]+", region) or "@" not in email:
        raise ValueError("Account requires a region and email address.")
    safe_email = email.replace("@", "_at_").replace(".", "_")
    if not re.fullmatch(r"[A-Za-z0-9_+%-]+", safe_email):
        raise ValueError("Account contains unsupported filename characters.")
    return f"{region}_{safe_email}"


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _read_json(path: Path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Storage paths must not be symbolic links.")
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeError:
        raise ValueError(
            "Stored data is not valid UTF-8; original file preserved."
        ) from None
    try:
        value = json.loads(content)
    except (json.JSONDecodeError, UnicodeError):
        raise ValueError(
            "Stored data is not valid JSON; original file preserved."
        ) from None
    if not isinstance(value, dict):
        raise ValueError("Stored data must be a JSON object; original file preserved.")
    return value


def _write_json(path: Path, value: dict) -> None:
    # Serialize before touching disk, so invalid input cannot damage existing data.
    content = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Storage paths must not be symbolic links.")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".tmp-", delete=False
        ) as handle:
            temporary = Path(handle.name)
            os.fchmod(handle.fileno(), 0o600)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _validate_user(value: dict) -> dict:
    try:
        key = user_key(value["region"], value["email"])
    except (KeyError, TypeError):
        raise ValueError("Stored account identity is invalid.") from None
    if value.get("userKey") != key or not isinstance(value.get("sessionData"), dict):
        raise ValueError("Stored account identity or session data is invalid.")
    if not isinstance(value.get("lastRefresh"), str):
        raise ValueError("Stored account refresh timestamp is invalid.")
    return value


def _user_path(directory: Path, region: str, email: str) -> Path:
    """Find the existing filename regardless of case, without renaming it."""
    if directory.is_symlink():
        raise ValueError("Storage paths must not be symbolic links.")
    expected = f"user_{user_key(region, email)}.json"
    matches = [
        path
        for path in directory.glob("user_*.json")
        if path.name.casefold() == expected.casefold()
    ]
    if len(matches) > 1:
        raise ValueError(
            "Multiple account files differ only by case; originals preserved."
        )
    return matches[0] if matches else directory / expected


def get_user(directory: Path, region: str, email: str) -> dict | None:
    value = _read_json(_user_path(directory, region, email))
    if value is None:
        return None
    _validate_user(value)
    if value["region"] != region or value["email"].casefold() != email.casefold():
        raise ValueError("Account filename collides with another identity.")
    return value


def save_user(
    directory: Path,
    region: str,
    email: str,
    session_data: dict,
    *,
    last_refresh: str | None = None,
) -> dict:
    if not isinstance(session_data, dict):
        raise ValueError("Session data must be a JSON object.")
    if last_refresh is not None and not isinstance(last_refresh, str):
        raise ValueError("Session refresh timestamp must be a string.")
    existing = get_user(directory, region, email)  # Refuse real collisions/corruption.
    if existing is not None:
        # Preserve Go-compatible keys and camera associations.
        email = existing["email"]
    key = user_key(region, email)
    path = _user_path(directory, region, email)
    value = {
        "region": region,
        "email": email,
        "sessionData": session_data,
        "lastRefresh": last_refresh if last_refresh is not None else _timestamp(),
        "userKey": key,
    }
    _write_json(path, value)
    return value


def list_users(directory: Path) -> list[dict]:
    users = []
    seen = set()
    for path in sorted(directory.glob("user_*.json")):
        value = _read_json(path)
        if value is None:
            continue
        _validate_user(value)
        if path.name.casefold() != f"user_{value['userKey']}.json".casefold():
            raise ValueError("Stored account filename does not match its identity.")
        identity = value["userKey"].casefold()
        if identity in seen:
            raise ValueError(
                "Multiple account files differ only by case; originals preserved."
            )
        seen.add(identity)
        users.append(value)
    return users


def _validate_cameras(cameras) -> list[dict]:
    # Go may serialize an empty slice as null.
    if cameras is None:
        return []
    if not isinstance(cameras, list) or any(
        not isinstance(camera, dict)
        or not isinstance(camera.get("userKey"), str)
        or not camera["userKey"]
        or not isinstance(camera.get("deviceId"), str)
        or not camera["deviceId"]
        for camera in cameras
    ):
        raise ValueError("Camera registry must contain account and device identities.")
    return cameras


def get_camera_registry(directory: Path) -> dict:
    value = _read_json(directory / "cameras.json")
    if value is None:
        return {"cameras": [], "lastUpdated": None}
    if "cameras" not in value:
        raise ValueError("Camera registry is missing its cameras field.")
    value["cameras"] = _validate_cameras(value["cameras"])
    return value


def save_camera_registry(
    directory: Path, cameras: list[dict], *, last_updated: str | None = None
) -> dict:
    get_camera_registry(directory)  # Refuse to overwrite corrupt existing data.
    if last_updated is not None and not isinstance(last_updated, str):
        raise ValueError("Registry timestamp must be a string.")
    value = {
        "cameras": _validate_cameras(cameras),
        "lastUpdated": last_updated if last_updated is not None else _timestamp(),
    }
    _write_json(directory / "cameras.json", value)
    return value


def get_cameras_for_user(directory: Path, key: str) -> list[dict]:
    return [
        camera
        for camera in get_camera_registry(directory)["cameras"]
        if camera["userKey"] == key
    ]


def update_cameras_for_user(directory: Path, key: str, cameras: list[dict]) -> dict:
    cameras = _validate_cameras(cameras)
    if any(camera["userKey"] != key for camera in cameras):
        raise ValueError("Camera updates must belong to the selected account.")
    others = [
        camera
        for camera in get_camera_registry(directory)["cameras"]
        if camera["userKey"] != key
    ]
    return save_camera_registry(directory, others + cameras)


def remove_user(directory: Path, region: str, email: str) -> bool:
    value = get_user(directory, region, email)
    key = value["userKey"] if value is not None else user_key(region, email)
    cameras = get_camera_registry(directory)["cameras"]
    remaining = [camera for camera in cameras if camera["userKey"] != key]
    if remaining != cameras:
        save_camera_registry(directory, remaining)
    if value is None:
        return False
    _user_path(directory, region, value["email"]).unlink()
    return True
