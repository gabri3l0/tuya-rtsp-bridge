"""Stable, single-segment RTSP paths across all cached account associations."""

import hashlib
import json
import re
from collections import Counter


def valid_path(value) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"/[A-Za-z0-9_.~-]+", value) is not None
        and value not in {"/.", "/.."}
    )


def camera_path(name: str, device_id: str) -> str:
    """Keep the Go name convention while removing URL separators/metacharacters."""
    if not isinstance(name, str) or not isinstance(device_id, str):
        raise ValueError("Camera name/device identity must be text.")
    stem = re.sub(r"[^A-Za-z0-9_.~-]", "_", name)
    if not stem.strip("_.~-"):
        stem = re.sub(r"[^A-Za-z0-9_.~-]", "_", device_id)
    if not stem.strip("_.~-"):
        stem = "Camera"
    return "/" + stem[:96]


def assign_paths(cameras: list[dict]) -> list[dict]:
    """Copy records, preserve unique safe paths, and suffix every unresolved clash."""
    result = [dict(camera) for camera in cameras]
    identities = [(camera["userKey"], camera["deviceId"]) for camera in result]
    if len(set(identities)) != len(identities):
        raise ValueError("Camera registry contains duplicate account/device records.")
    existing = Counter(
        camera.get("rtspPath")
        for camera in result
        if valid_path(camera.get("rtspPath"))
    )
    used = set()
    pending = []
    for index, camera in enumerate(result):
        old = camera.get("rtspPath")
        if valid_path(old) and existing[old] == 1:
            used.add(old)
        else:
            base = (
                old
                if valid_path(old)
                else camera_path(camera.get("deviceName", ""), camera["deviceId"])
            )
            pending.append((index, base))
    counts = Counter(base for _, base in pending)
    collisions = []
    for index, base in pending:
        if counts[base] == 1 and base not in used:
            result[index]["rtspPath"] = base
            used.add(base)
        else:
            collisions.append((index, base))
    # Reserve all unique paths before allocating suffixes. Stable order also handles
    # the unlikely case where a generated suffix equals another existing path.
    for index, base in sorted(collisions, key=lambda item: identities[item[0]]):
        digest = hashlib.sha256(json.dumps(identities[index]).encode()).hexdigest()[:12]
        path = f"{base}_{digest}"
        number = 2
        while path in used:
            path = f"{base}_{digest}_{number}"
            number += 1
        result[index]["rtspPath"] = path
        used.add(path)
    return result
