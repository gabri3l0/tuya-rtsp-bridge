"""Exercise explicit import with private dummy data, never actual Go sessions."""

import json
import stat

import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.data import importer, storage


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "go-data"
    user = storage.save_user(
        path,
        "us-west",
        "dummy@example.com",
        {"cookies": [{"name": "sid", "value": "dummy-secret-cookie"}]},
        last_refresh="2025-01-01T00:00:00Z",
    )
    storage.save_camera_registry(
        path,
        [
            {
                "userKey": user["userKey"],
                "deviceId": "dummy-device",
                "rtspPath": "/Dummy/hd",
                "skill": "{}",
            }
        ],
        last_updated="2025-01-02T00:00:00Z",
    )
    return path


def snapshot(directory):
    return {
        p.name: (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
        for p in directory.iterdir()
    }


def test_import_preserves_session_timestamps_and_source(source, tmp_path):
    before = snapshot(source)
    destination = tmp_path / "python-data"
    assert importer.import_go_data(source, destination) == {"users": 1, "cameras": 1}
    assert storage.list_users(destination) == storage.list_users(source)
    assert storage.get_camera_registry(destination) == storage.get_camera_registry(
        source
    )
    assert snapshot(source) == before
    assert stat.S_IMODE(destination.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in destination.iterdir())


def test_dry_run_is_read_only(source, tmp_path):
    before = snapshot(source)
    destination = tmp_path / "python-data"
    assert importer.import_go_data(source, destination, dry_run=True) == {
        "users": 1,
        "cameras": 1,
    }
    assert not destination.exists()
    assert snapshot(source) == before


def test_repeat_import_does_not_overwrite(source, tmp_path):
    destination = tmp_path / "python-data"
    importer.import_go_data(source, destination)
    before = snapshot(destination)
    with pytest.raises(ValueError, match="already contains"):
        importer.import_go_data(source, destination)
    assert snapshot(destination) == before


@pytest.mark.parametrize("location", ["same", "child", "parent"])
def test_overlapping_directories_are_rejected(source, location):
    destination = {"same": source, "child": source / "nested", "parent": source.parent}[
        location
    ]
    before = snapshot(source)
    with pytest.raises(ValueError, match="overlap"):
        importer.import_go_data(source, destination)
    assert snapshot(source) == before


@pytest.mark.parametrize(
    "problem", ["corrupt-session", "orphan-camera", "invalid-timestamp"]
)
def test_invalid_source_is_rejected_before_any_writes(source, tmp_path, problem):
    if problem == "corrupt-session":
        (source / "user_invalid.json").write_text("broken dummy-secret-value")
    else:
        path = source / "cameras.json"
        registry = json.loads(path.read_text())
        if problem == "orphan-camera":
            registry["cameras"][0]["userKey"] = "missing-account"
        else:
            registry["lastUpdated"] = None
        path.write_text(json.dumps(registry))
    before = snapshot(source)
    destination = tmp_path / "python-data"
    with pytest.raises(ValueError) as error:
        importer.import_go_data(source, destination)
    assert "dummy-secret" not in str(error.value)
    assert not destination.exists()
    assert snapshot(source) == before


def test_sessions_without_camera_registry_can_be_imported(source, tmp_path):
    (source / "cameras.json").unlink()
    destination = tmp_path / "python-data"
    assert importer.import_go_data(source, destination) == {"users": 1, "cameras": 0}
    assert not (destination / "cameras.json").exists()


def test_symlink_source_is_rejected(source, tmp_path):
    alias = tmp_path / "source-alias"
    alias.symlink_to(source, target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic links"):
        importer.import_go_data(alias, tmp_path / "python-data")


@pytest.mark.parametrize("dry_run", [True, False])
def test_cli_counts_and_logs_do_not_expose_credentials(source, tmp_path, dry_run):
    destination = tmp_path / "python-data"
    command = ["--data-dir", str(destination), "import-go", str(source)]
    if dry_run:
        command.append("--dry-run")
    result = CliRunner().invoke(main, command)
    assert result.exit_code == 0, result.output
    assert "1 account(s) and 1 camera(s)" in result.stdout
    assert "dummy-secret" not in result.output
    assert "dummy@example.com" not in result.output
    assert destination.exists() is not dry_run


def test_cli_import_io_error_is_generic(source, tmp_path, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError("dummy-secret-path")

    monkeypatch.setattr(importer, "import_go_data", denied)
    result = CliRunner().invoke(
        main, ["--data-dir", str(tmp_path / "python-data"), "import-go", str(source)]
    )
    assert result.exit_code == 1
    assert "dummy-secret-path" not in result.output
    assert "Unable to access local storage" in result.output


def test_nonfinite_source_json_is_rejected_before_writes(source, tmp_path):
    path = next(source.glob("user_*.json"))
    record = json.loads(path.read_text())
    record["sessionData"]["invalid"] = float("nan")
    path.write_text(json.dumps(record))
    before = snapshot(source)
    destination = tmp_path / "python-data"
    with pytest.raises(ValueError, match="unsupported JSON"):
        importer.import_go_data(source, destination)
    assert not destination.exists()
    assert snapshot(source) == before


def test_interrupted_copy_leaves_source_intact_and_reports_failure(
    source, tmp_path, monkeypatch
):
    before = snapshot(source)
    destination = tmp_path / "python-data"

    def failed_write(*args, **kwargs):
        raise OSError("dummy-private-filesystem-detail")

    monkeypatch.setattr(importer.storage, "save_camera_registry", failed_write)
    result = CliRunner().invoke(
        main, ["--data-dir", str(destination), "import-go", str(source)]
    )
    assert result.exit_code == 1
    assert "Imported" not in result.stdout
    assert "dummy-private-filesystem-detail" not in result.output
    assert "partial copy" in result.output
    assert storage.list_users(destination) == storage.list_users(source)
    assert not (destination / "cameras.json").exists()
    assert snapshot(source) == before
