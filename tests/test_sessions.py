"""Account lifecycle tests use isolated files and mocked Tuya responses."""

import asyncio
from copy import deepcopy

import httpx
import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.auth import qr_auth, sessions
from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.data import storage


@pytest.fixture
def session_data():
    return {
        "loginResult": {
            "uid": "dummy-user",
            "email": "dummy@example.com",
            "sid": "dummy-secret",
        },
        "cookies": [
            {
                "name": "sid",
                "value": "dummy-cookie",
                "domain": "protect-us.ismartlife.me",
                "path": "/",
                "secure": True,
                "httpOnly": True,
            }
        ],
        "serverHost": "protect-us.ismartlife.me",
        "region": "us-west",
        "userEmail": "dummy@example.com",
        "lastValidated": "2026-01-01T00:00:00Z",
    }


def invoke(directory, *arguments, **kwargs):
    return CliRunner().invoke(
        main, ["--data-dir", str(directory), "auth", *arguments], **kwargs
    )


def test_probe_restores_cookies_and_does_not_mutate_input(session_data):
    original = deepcopy(session_data)
    calls = []

    def handler(request):
        calls.append(request)
        assert request.method == "POST"
        assert (
            request.url
            == "https://protect-us.ismartlife.me/api/customized/web/app/info"
        )
        assert request.headers["cookie"] == "sid=dummy-cookie"
        assert request.headers["referer"].endswith("/playback")
        assert request.content == b""
        return httpx.Response(
            200,
            json={"success": True, "result": {"dummy": True}},
            headers={"Set-Cookie": "sid=rotated-dummy; Path=/; Secure"},
        )

    asyncio.run(
        sessions.test_session(
            "us-west",
            "dummy@example.com",
            session_data,
            transport=httpx.MockTransport(handler),
        )
    )
    assert len(calls) == 1
    assert session_data == original


@pytest.mark.parametrize(
    "change",
    [
        {"loginResult": {}},
        {"loginResult": {"uid": "dummy", "email": "other@example.com"}},
        {"userEmail": None},
        {"userEmail": "other@example.com"},
        {"region": "china"},
        {"serverHost": "other.invalid"},
    ],
)
def test_invalid_saved_identity_fails_before_network(session_data, change):
    session_data.update(change)

    def unexpected(request):
        pytest.fail("Invalid saved account must not send credentials")

    with pytest.raises(ValueError):
        asyncio.run(
            sessions.test_session(
                "us-west",
                "dummy@example.com",
                session_data,
                transport=httpx.MockTransport(unexpected),
            )
        )


@pytest.mark.parametrize(
    "status,payload",
    [
        (200, {"success": False, "errorMsg": "dummy-secret"}),
        (401, {"secret": "dummy-secret"}),
        (200, {"success": True, "result": []}),
    ],
)
def test_rejected_probe_has_safe_error(session_data, status, payload):
    with pytest.raises(RuntimeError) as error:
        asyncio.run(
            sessions.test_session(
                "us-west",
                "dummy@example.com",
                session_data,
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(status, json=payload)
                ),
            )
        )
    assert "dummy-secret" not in str(error.value)


def test_probe_transport_failure_is_distinct_from_rejection(session_data):
    def offline(request):
        raise httpx.ConnectError("dummy-secret", request=request)

    with pytest.raises(RuntimeError, match="Could not reach Tuya"):
        asyncio.run(
            sessions.test_session(
                "us-west",
                "dummy@example.com",
                session_data,
                transport=httpx.MockTransport(offline),
            )
        )


def test_local_list_does_not_create_storage(tmp_path):
    directory = tmp_path / "missing"
    result = invoke(directory, "list")
    assert result.exit_code == 0
    assert "No saved accounts" in result.output
    assert not directory.exists()


def test_list_shows_identity_but_no_session_secrets(tmp_path, session_data):
    storage.save_user(tmp_path, "us-west", "dummy@example.com", session_data)
    result = invoke(tmp_path, "list")
    assert result.exit_code == 0
    assert "dummy@example.com" in result.stdout and "us-west" in result.stdout
    assert "dummy-secret" not in result.output
    assert "dummy-cookie" not in result.output
    assert "dummy-user" not in result.output


@pytest.mark.parametrize("command", ["test", "refresh", "remove"])
def test_missing_account_fails_without_creating_files(tmp_path, command):
    directory = tmp_path / "missing"
    result = invoke(directory, command, "us-west", "dummy@example.com")
    assert result.exit_code == 1
    assert "Account not found" in result.output
    assert not directory.exists()


@pytest.mark.parametrize("failure", [False, True])
def test_cli_probe_preserves_saved_bytes(tmp_path, session_data, monkeypatch, failure):
    storage.save_user(tmp_path, "us-west", "dummy@example.com", session_data)
    path = next(tmp_path.glob("user_*.json"))
    original = path.read_bytes()

    async def probe(region, email, data):
        assert data == session_data
        if failure:
            raise RuntimeError(
                "Tuya rejected the request; authentication may be required."
            )

    monkeypatch.setattr(sessions, "test_session", probe)
    result = invoke(tmp_path, "test", "us-west", "dummy@example.com")
    assert result.exit_code == (1 if failure else 0)
    assert (
        "auth refresh" if failure else "Camera access is not yet verified"
    ) in result.output
    assert path.read_bytes() == original
    assert "dummy-cookie" not in result.output and "dummy-secret" not in result.output


@pytest.mark.parametrize("failure", [False, True])
def test_refresh_reuses_login_and_replaces_only_on_success(
    tmp_path, session_data, monkeypatch, failure
):
    storage.save_user(tmp_path, "us-west", "dummy@example.com", session_data)
    path = next(tmp_path.glob("user_*.json"))
    original = path.read_bytes()
    refreshed = deepcopy(session_data)
    refreshed["loginResult"]["sid"] = "new-dummy-session"

    async def login(region, email, display, **options):
        assert options["timeout"] == 9
        if failure:
            raise RuntimeError("Tuya request timed out.")
        return refreshed

    monkeypatch.setattr(qr_auth, "login_qr", login)
    result = invoke(
        tmp_path, "refresh", "us-west", "dummy@example.com", "--qr", "--timeout", "9"
    )
    assert result.exit_code == (1 if failure else 0)
    if failure:
        assert path.read_bytes() == original
    else:
        assert (
            storage.get_user(tmp_path, "us-west", "dummy@example.com")["sessionData"]
            == refreshed
        )


def test_refresh_password_uses_hidden_prompt(tmp_path, session_data, monkeypatch):
    from tuya_rtsp_bridge.auth import password_auth

    storage.save_user(tmp_path, "us-west", "dummy@example.com", session_data)

    async def login(region, email, password, *, country_code):
        assert password == "dummy-password" and country_code == "52"
        return session_data

    monkeypatch.setattr(password_auth, "login_password", login)
    result = invoke(
        tmp_path,
        "refresh",
        "us-west",
        "dummy@example.com",
        "--password",
        "--country-code",
        "52",
        input="dummy-password\n",
    )
    assert result.exit_code == 0
    assert "dummy-password" not in result.output


@pytest.mark.parametrize("options", [["--qr", "--password"], ["--country-code", "52"]])
def test_invalid_refresh_flags_preserve_session(tmp_path, session_data, options):
    storage.save_user(tmp_path, "us-west", "dummy@example.com", session_data)
    path = next(tmp_path.glob("user_*.json"))
    original = path.read_bytes()
    result = invoke(tmp_path, "refresh", "us-west", "dummy@example.com", *options)
    assert result.exit_code == 2
    assert "Password:" not in result.output and path.read_bytes() == original


@pytest.mark.parametrize("answer", ["n\n", ""])
def test_remove_requires_confirmation(tmp_path, session_data, answer):
    storage.save_user(tmp_path, "us-west", "dummy@example.com", session_data)
    result = invoke(tmp_path, "remove", "us-west", "dummy@example.com", input=answer)
    assert result.exit_code == 1
    assert storage.get_user(tmp_path, "us-west", "dummy@example.com") is not None


@pytest.mark.parametrize("options,answer", [([], "y\n"), (["--yes"], "")])
def test_remove_cleans_only_selected_account_cameras(
    tmp_path, session_data, options, answer
):
    storage.save_user(tmp_path, "us-west", "dummy@example.com", session_data)
    storage.save_user(tmp_path, "us-west", "other@example.com", {"dummy": "other"})
    key = storage.user_key("us-west", "dummy@example.com")
    other = storage.user_key("us-west", "other@example.com")
    cameras = [
        {"userKey": key, "deviceId": "dummy-camera"},
        {"userKey": other, "deviceId": "other-camera"},
    ]
    storage.save_camera_registry(tmp_path, cameras)
    result = invoke(
        tmp_path, "remove", "us-west", "dummy@example.com", *options, input=answer
    )
    assert result.exit_code == 0
    assert storage.get_user(tmp_path, "us-west", "dummy@example.com") is None
    assert storage.get_user(tmp_path, "us-west", "other@example.com") is not None
    assert storage.get_camera_registry(tmp_path)["cameras"] == [cameras[1]]
