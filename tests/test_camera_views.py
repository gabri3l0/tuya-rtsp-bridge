"""Local camera views and global path assignment with synthetic records."""

import hashlib
import json
from copy import deepcopy

import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cameras.camera_paths import assign_paths, camera_path, valid_path
from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.data import storage


def camera(device="dummy-id", user="dummy-account", name="Security Camera", **extra):
    return {"deviceId": device, "userKey": user, "deviceName": name, **extra}


def invoke(directory, *arguments):
    return CliRunner().invoke(
        main, ["--data-dir", str(directory), "cameras", *arguments]
    )


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Security Camera", "/Security_Camera"),
        ("Front/Back\\Door", "/Front_Back_Door"),
        ("", "/dummy-id"),
        ("..", "/dummy-id"),
        ("?name#x%20", "/_name_x_20"),
        ("カメラ", "/dummy-id"),
    ],
)
def test_url_safe_go_style_names(name, expected):
    assert camera_path(name, "dummy-id") == expected


def test_duplicate_names_are_stable_under_reordering_and_refresh():
    records = [camera("b"), camera("a"), camera("a", "other-account")]
    original = deepcopy(records)
    assigned = assign_paths(records)
    paths = {(row["userKey"], row["deviceId"]): row["rtspPath"] for row in assigned}
    reversed_paths = {
        (row["userKey"], row["deviceId"]): row["rtspPath"]
        for row in assign_paths(records[::-1])
    }
    assert paths == reversed_paths and len(set(paths.values())) == 3
    assert all(path.startswith("/Security_Camera_") for path in paths.values())
    assert assign_paths(assigned) == assigned
    assert records == original


def test_unique_old_path_survives_rename_and_new_name_collision():
    old = camera("old", name="Renamed", rtspPath="/Security_Camera")
    result = assign_paths([camera("new"), old])
    assert result[1]["rtspPath"] == "/Security_Camera"
    assert result[0]["rtspPath"].startswith("/Security_Camera_")


def test_duplicate_imported_paths_both_gain_suffixes():
    result = assign_paths([camera("a", rtspPath="/Old"), camera("b", rtspPath="/Old")])
    assert all(row["rtspPath"].startswith("/Old_") for row in result)
    assert len({row["rtspPath"] for row in result}) == 2


@pytest.mark.parametrize(
    "path", ["/..", "/.", "/with space", "/nested/path", "/x?y", "/x%2Fy", None, {}]
)
def test_unsafe_imported_paths_are_replaced(path):
    assert not valid_path(path)
    assert assign_paths([camera(rtspPath=path)])[0]["rtspPath"] == "/Security_Camera"


def test_suffix_conflict_with_existing_literal_path():
    record = camera("a")
    digest = hashlib.sha256(
        json.dumps((record["userKey"], record["deviceId"])).encode()
    ).hexdigest()[:12]
    literal = f"/Security_Camera_{digest}"
    result = assign_paths([record, camera("b"), camera("reserved", rtspPath=literal)])
    assert result[2]["rtspPath"] == literal
    assert result[0]["rtspPath"] == literal + "_2"
    assert len({row["rtspPath"] for row in result}) == 3


def test_duplicate_identity_and_invalid_name_fail_safely():
    with pytest.raises(ValueError, match="duplicate"):
        assign_paths([camera(), camera()])
    with pytest.raises(ValueError, match="must be text"):
        assign_paths([camera(name=None)])


def test_empty_local_reads_create_no_directory(tmp_path):
    directory = tmp_path / "missing"
    result = invoke(directory, "list")
    assert result.exit_code == 0 and "No cached cameras" in result.output
    result = invoke(directory, "info", "unknown")
    assert result.exit_code == 1 and "not found" in result.output
    assert not directory.exists()


def test_list_and_info_are_read_only_and_omit_unknown_secret_fields(tmp_path):
    skill = json.dumps(
        {
            "webrtc": 1,
            "videos": [{"width": 1280, "height": 720, "codecType": 4}],
            "password": "dummy-secret",
        }
    )
    records = assign_paths(
        [
            camera(
                skill=skill,
                auth="dummy-secret",
                localKey="dummy-secret",
                capabilities={"supportsWebrtc": True, "auth": "dummy-secret"},
            )
        ]
    )
    storage.save_camera_registry(tmp_path, records)
    path = tmp_path / "cameras.json"
    before = path.read_bytes()
    for arguments in (
        ("list",),
        ("info", "dummy-id"),
        ("info", "Security Camera"),
        ("info", "/Security_Camera"),
    ):
        result = invoke(tmp_path, *arguments)
        assert result.exit_code == 0, result.output
        assert "dummy-id" in result.output and "/Security_Camera" in result.output
        assert "dummy-secret" not in result.output
        assert path.read_bytes() == before
    result = invoke(tmp_path, "info", "dummy-id")
    assert (
        '"width": 1280' in result.output and '"supportsWebrtc": true' in result.output
    )


def test_ambiguous_same_device_across_accounts_requires_user(tmp_path):
    storage.save_camera_registry(
        tmp_path, assign_paths([camera(), camera(user="other-account")])
    )
    result = invoke(tmp_path, "info", "dummy-id")
    assert result.exit_code == 1 and "ambiguous" in result.output
    result = invoke(tmp_path, "info", "dummy-id", "--user", "other-account")
    assert result.exit_code == 0 and "other-account" in result.output
    result = invoke(tmp_path, "list", "--user", "other-account")
    assert result.exit_code == 0 and "dummy-account" not in result.output


def test_duplicate_names_within_account_require_device_id(tmp_path):
    storage.save_camera_registry(
        tmp_path, assign_paths([camera("first"), camera("second")])
    )
    result = invoke(tmp_path, "info", "Security Camera", "--user", "dummy-account")
    assert result.exit_code == 1 and "ambiguous" in result.output
    assert invoke(tmp_path, "info", "second").exit_code == 0


def test_id_match_precedes_name_match(tmp_path):
    storage.save_camera_registry(
        tmp_path, [camera(name="first"), camera("second", name="dummy-id")]
    )
    result = invoke(tmp_path, "info", "dummy-id")
    assert result.exit_code == 0 and '"deviceName": "first"' in result.output


@pytest.mark.parametrize(
    "extra",
    [
        {"skill": "dummy-secret"},
        {"skill": "{}", "capabilities": []},
        {"deviceName": {"auth": "dummy-secret"}},
    ],
)
def test_bad_cached_metadata_never_echoes_secret(tmp_path, extra):
    storage.save_camera_registry(tmp_path, [camera(**extra)])
    result = invoke(tmp_path, "info", "dummy-id")
    assert result.exit_code == 1 and "dummy-secret" not in result.output


def test_unassigned_imported_camera_has_clear_list_guidance(tmp_path):
    storage.save_camera_registry(tmp_path, [camera()])
    result = invoke(tmp_path, "list")
    assert result.exit_code == 0 and "refresh to assign" in result.output
    assert "rtspPath" not in storage.get_camera_registry(tmp_path)["cameras"][0]
