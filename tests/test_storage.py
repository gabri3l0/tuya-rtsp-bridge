"""Check private storage and failed-write behavior using temporary dummy data."""

import json
import os
import stat

import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.data import storage
from tuya_rtsp_bridge.runtime import diagnostics


@pytest.fixture
def directory(tmp_path):
    return tmp_path / "private-data"


def test_reads_do_not_create_storage(directory):
    assert storage.get_user(directory, "us-west", "test@example.com") is None
    assert storage.list_users(directory) == []
    assert storage.get_camera_registry(directory) == {
        "cameras": [],
        "lastUpdated": None,
    }
    assert storage.remove_user(directory, "us-west", "test@example.com") is False
    assert not directory.exists()


def test_session_round_trip_and_replacement(directory):
    session = {"loginResult": {"sid": "dummy-session"}, "cookies": []}
    first = storage.save_user(directory, "us-west", "test@example.com", session)
    assert first["lastRefresh"].endswith("Z")
    assert storage.get_user(directory, "us-west", "test@example.com") == first
    assert storage.list_users(directory) == [first]
    second = storage.save_user(
        directory, "us-west", "test@example.com", {"cookies": []}
    )
    assert storage.get_user(directory, "us-west", "test@example.com") == second
    assert len(storage.list_users(directory)) == 1


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_private_permissions_are_enforced(directory):
    directory.mkdir(mode=0o755)
    value = storage.save_user(directory, "us-west", "test@example.com", {})
    storage.save_camera_registry(directory, [])
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    for name in (f"user_{value['userKey']}.json", "cameras.json"):
        assert stat.S_IMODE((directory / name).stat().st_mode) == 0o600


def test_camera_refresh_and_removal_preserve_other_accounts(directory):
    first = storage.save_user(directory, "us-west", "one@example.com", {})
    second = storage.save_user(directory, "us-west", "two@example.com", {})
    a = {"userKey": first["userKey"], "deviceId": "dummy-a", "skill": "{}"}
    b = {"userKey": second["userKey"], "deviceId": "dummy-b"}
    storage.update_cameras_for_user(directory, first["userKey"], [a])
    storage.update_cameras_for_user(directory, second["userKey"], [b])
    assert storage.get_cameras_for_user(directory, first["userKey"]) == [a]
    storage.update_cameras_for_user(directory, first["userKey"], [])
    assert storage.get_camera_registry(directory)["cameras"] == [b]
    assert storage.remove_user(directory, "us-west", "two@example.com") is True
    assert storage.get_camera_registry(directory)["cameras"] == []
    assert storage.list_users(directory) == [first]


def test_failed_atomic_replacement_preserves_original(directory, monkeypatch):
    first = storage.save_user(directory, "us-west", "test@example.com", {})

    def fail_replace(*args):
        raise OSError("simulated replacement failure")

    monkeypatch.setattr(storage.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replacement failure"):
        storage.save_user(directory, "us-west", "test@example.com", {"cookies": []})
    assert storage.get_user(directory, "us-west", "test@example.com") == first
    assert not list(directory.glob(".tmp-*"))


def test_invalid_serialization_preserves_original(directory):
    first = storage.save_user(directory, "us-west", "test@example.com", {})
    with pytest.raises(TypeError):
        storage.save_user(directory, "us-west", "test@example.com", {"bad": object()})
    assert storage.get_user(directory, "us-west", "test@example.com") == first
    assert not list(directory.glob(".tmp-*"))


def test_corrupt_json_is_not_overwritten_or_exposed(directory):
    directory.mkdir()
    path = directory / "user_us-west_test_at_example_com.json"
    path.write_text('{"sid": "dummy-private-value", broken')
    before = path.read_bytes()
    with pytest.raises(ValueError) as error:
        storage.save_user(directory, "us-west", "test@example.com", {})
    assert "dummy-private-value" not in str(error.value)
    assert path.read_bytes() == before


@pytest.mark.parametrize("content", ["[]", "{}", '{"cameras": 42}'])
def test_invalid_registry_fails_clearly(directory, content):
    directory.mkdir()
    (directory / "cameras.json").write_text(content)
    with pytest.raises(ValueError):
        storage.get_camera_registry(directory)


def test_go_null_camera_list_is_supported(directory):
    directory.mkdir()
    (directory / "cameras.json").write_text('{"cameras": null, "lastUpdated": "old"}')
    assert storage.get_camera_registry(directory)["cameras"] == []


@pytest.mark.parametrize(
    ("region", "email"),
    [
        ("../region", "test@example.com"),
        ("us-west", "../test@example.com"),
        ("us-west", "test\\name@example.com"),
        ("us-west", "not-an-email"),
    ],
)
def test_unsafe_account_names_are_rejected(directory, region, email):
    with pytest.raises(ValueError):
        storage.save_user(directory, region, email, {})
    assert not directory.exists()


def test_colliding_reference_account_keys_do_not_overwrite(directory):
    first = storage.save_user(directory, "us-west", "a.b@example.com", {})
    with pytest.raises(ValueError, match="collides"):
        storage.save_user(directory, "us-west", "a_b@example.com", {})
    assert storage.get_user(directory, "us-west", "a.b@example.com") == first


def test_cross_account_camera_update_is_rejected(directory):
    with pytest.raises(ValueError, match="selected account"):
        storage.update_cameras_for_user(
            directory, "account-a", [{"userKey": "account-b", "deviceId": "dummy"}]
        )
    assert not directory.exists()


def test_symlinked_storage_file_is_not_followed(directory, tmp_path):
    directory.mkdir()
    target = tmp_path / "original.json"
    target.write_text(json.dumps({"cameras": []}))
    (directory / "cameras.json").symlink_to(target)
    before = target.read_bytes()
    with pytest.raises(ValueError, match="symbolic links"):
        storage.save_camera_registry(directory, [])
    assert target.read_bytes() == before


def test_custom_cli_directory_is_lazy(directory, monkeypatch):
    monkeypatch.setattr(
        diagnostics, "check_media", lambda: {"ok": True, "messages": ["ready"]}
    )
    result = CliRunner().invoke(main, ["--data-dir", str(directory), "doctor"])
    assert result.exit_code == 0
    assert not directory.exists()


@pytest.mark.parametrize(
    "content", [b'{"cameras": "dummy-private-value"}', b"\xffdummy-private-value"]
)
def test_registry_corruption_is_preserved_on_save(directory, content):
    directory.mkdir()
    path = directory / "cameras.json"
    path.write_bytes(content)
    with pytest.raises(ValueError) as error:
        storage.save_camera_registry(directory, [])
    assert "dummy-private-value" not in str(error.value)
    assert path.read_bytes() == content


def test_email_case_lookup_preserves_file_key_and_camera_associations(directory):
    saved = storage.save_user(
        directory, "us-west", "Dummy@Example.com", {"cookies": []}
    )
    path = next(directory.glob("user_*.json"))
    before = path.read_bytes()
    camera = {"userKey": saved["userKey"], "deviceId": "dummy-camera"}
    storage.save_camera_registry(directory, [camera])
    assert storage.get_user(directory, "us-west", "dummy@example.com") == saved
    assert path.read_bytes() == before
    refreshed = storage.save_user(
        directory, "us-west", "DUMMY@EXAMPLE.COM", {"cookies": ["dummy"]}
    )
    assert refreshed["email"] == "Dummy@Example.com"
    assert refreshed["userKey"] == saved["userKey"]
    assert list(directory.glob("user_*.json")) == [path]
    assert storage.list_users(directory) == [refreshed]
    assert storage.get_camera_registry(directory)["cameras"] == [camera]
    assert storage.remove_user(directory, "us-west", "dummy@example.com") is True
    assert not path.exists()
    assert storage.get_camera_registry(directory)["cameras"] == []


def test_case_tolerance_does_not_allow_different_email_alias_collision(directory):
    saved = storage.save_user(directory, "us-west", "A.B@Example.com", {})
    with pytest.raises(ValueError, match="collides"):
        storage.get_user(directory, "us-west", "a_b@example.com")
    with pytest.raises(ValueError, match="collides"):
        storage.save_user(directory, "us-west", "a_b@example.com", {})
    assert storage.get_user(directory, "us-west", "a.b@example.com") == saved


def test_duplicate_case_files_are_not_merged_on_case_sensitive_filesystem(directory):
    original = storage.save_user(directory, "us-west", "Dummy@example.com", {})
    alternate = directory / "user_us-west_dummy_at_example_com.json"
    if alternate.exists():
        pytest.skip("Case-insensitive filesystem cannot hold both variants")
    alternate.write_text(
        json.dumps(
            {
                **original,
                "email": "dummy@example.com",
                "userKey": storage.user_key("us-west", "dummy@example.com"),
            }
        )
    )
    with pytest.raises(ValueError, match="Multiple account files"):
        storage.get_user(directory, "us-west", "dummy@example.com")
    with pytest.raises(ValueError, match="Multiple account files"):
        storage.list_users(directory)
