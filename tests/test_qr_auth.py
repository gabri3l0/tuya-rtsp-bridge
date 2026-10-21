"""Exercise the QR handshake with mocked responses and dummy credentials."""

import asyncio
import json

import httpx
import pytest
import qrcode
from click.testing import CliRunner

from tuya_rtsp_bridge.auth import qr_auth
from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.cloud.tuya_http import create_client
from tuya_rtsp_bridge.data import storage


@pytest.mark.parametrize(
    "pending",
    [
        {"success": False},
        {"success": False, "errorMsg": "dummy-unconfirmed-status"},
        {"success": True, "result": "waiting"},
    ],
)
def test_pending_login_then_approval_restores_cookies(pending):
    calls = []
    polls = 0

    def handler(request):
        nonlocal polls
        calls.append(request)
        assert request.headers["Referer"].endswith("/login")
        if request.url.path.endswith("QCtoken"):
            assert request.content == b""
            return httpx.Response(
                200, json={"success": True, "result": "dummy-qr-token"}
            )
        assert json.loads(request.content) == {"token": "dummy-qr-token"}
        polls += 1
        if polls == 1:
            return httpx.Response(200, json=pending)
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {
                    "uid": "dummy-user",
                    "email": "dummy@example.com",
                    "sid": "dummy-session",
                },
            },
            headers={"Set-Cookie": "sid=dummy-cookie; Path=/; Secure; HttpOnly"},
        )

    displays = []
    result = asyncio.run(
        qr_auth.login_qr(
            "us-west",
            "dummy@example.com",
            displays.append,
            transport=httpx.MockTransport(handler),
            poll_interval=0,
        )
    )
    assert len(calls) == 3
    assert len(displays) == 1 and displays[0].strip()
    assert "dummy-qr-token" not in displays[0]
    assert result["loginResult"]["uid"] == "dummy-user"
    assert result["cookies"][0]["value"] == "dummy-cookie"
    assert result["serverHost"] == "protect-us.ismartlife.me"
    assert result["lastValidated"].endswith("Z")


def test_qr_payload_matches_reference_deep_link(monkeypatch):
    payloads = []
    original = qrcode.QRCode.add_data

    def capture(self, data, *args, **kwargs):
        payloads.append(data)
        return original(self, data, *args, **kwargs)

    monkeypatch.setattr(qrcode.QRCode, "add_data", capture)
    assert qr_auth.render_qr("dummy-token").strip()
    assert payloads == ["tuyaSmart--qrLogin?token=dummy-token"]


@pytest.mark.parametrize("token", [None, "", {}, 42])
def test_invalid_tokens_fail_safely(token):
    async def scenario():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json={"success": True, "result": token})
        )
        async with create_client("us-west", transport=transport) as client:
            with pytest.raises(RuntimeError, match="invalid QR token"):
                await qr_auth.generate_qr_token(client)

    asyncio.run(scenario())


def test_polling_deadline_and_transport_errors():
    async def scenario():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json={"success": False})
        )
        async with create_client("us-west", transport=transport) as client:
            with pytest.raises(RuntimeError, match="QR login timed out"):
                await qr_auth.poll_for_login(
                    client, "dummy-token", timeout=0.01, poll_interval=0
                )

        def broken(request):
            raise httpx.ConnectError("dummy-private-error", request=request)

        async with create_client(
            "us-west", transport=httpx.MockTransport(broken)
        ) as client:
            with pytest.raises(RuntimeError, match="Could not reach Tuya") as error:
                await qr_auth.poll_for_login(client, "dummy-token", timeout=1)
            assert "dummy-private" not in str(error.value)

    asyncio.run(scenario())


def test_other_account_cannot_be_saved():
    def handler(request):
        result = (
            "dummy-token"
            if request.url.path.endswith("QCtoken")
            else {"uid": "dummy-user", "email": "other@example.com"}
        )
        return httpx.Response(200, json={"success": True, "result": result})

    with pytest.raises(RuntimeError, match="does not match"):
        asyncio.run(
            qr_auth.login_qr(
                "us-west",
                "expected@example.com",
                lambda code: None,
                transport=httpx.MockTransport(handler),
                poll_interval=0,
            )
        )


def test_cli_saves_successful_session_without_logging_secrets(tmp_path, monkeypatch):
    async def successful(region, email, display, **kwargs):
        display("<dummy QR image>")
        return {
            "loginResult": {"uid": "dummy-user", "sid": "dummy-session"},
            "cookies": [{"name": "sid", "value": "dummy-cookie"}],
        }

    monkeypatch.setattr(qr_auth, "login_qr", successful)
    directory = tmp_path / "private"
    result = CliRunner().invoke(
        main,
        ["--data-dir", str(directory), "auth", "add", "us-west", "dummy@example.com"],
    )
    assert result.exit_code == 0, result.output
    assert "Account session saved" in result.stdout
    assert "dummy@example.com" not in result.stderr
    assert "dummy-session" not in result.output
    assert "dummy-cookie" not in result.output
    assert (
        storage.get_user(directory, "us-west", "dummy@example.com")["sessionData"][
            "cookies"
        ][0]["value"]
        == "dummy-cookie"
    )


def test_existing_session_is_preserved_on_failure(tmp_path, monkeypatch):
    directory = tmp_path / "private"
    before = storage.save_user(directory, "us-west", "dummy@example.com", {"old": True})

    async def failed(*args, **kwargs):
        raise RuntimeError("QR login timed out. Start again.")

    monkeypatch.setattr(qr_auth, "login_qr", failed)
    command = [
        "--data-dir",
        str(directory),
        "auth",
        "add",
        "us-west",
        "dummy@example.com",
    ]
    result = CliRunner().invoke(main, command)
    assert result.exit_code == 1 and "--replace" in result.output
    result = CliRunner().invoke(main, [*command, "--replace"])
    assert result.exit_code == 1 and "timed out" in result.output
    assert storage.get_user(directory, "us-west", "dummy@example.com") == before


def test_cancelled_login_writes_nothing(tmp_path, monkeypatch):
    async def cancelled(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(qr_auth, "login_qr", cancelled)
    directory = tmp_path / "private"
    result = CliRunner().invoke(
        main,
        ["--data-dir", str(directory), "auth", "add", "us-west", "dummy@example.com"],
    )
    assert result.exit_code == 1
    assert not directory.exists()


@pytest.mark.parametrize("replace", [False, True])
def test_full_mocked_cli_login_and_replacement(tmp_path, monkeypatch, replace):
    directory = tmp_path / "private"
    if replace:
        storage.save_user(directory, "us-west", "dummy@example.com", {"old": True})
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("QCtoken"):
            return httpx.Response(
                200, json={"success": True, "result": "dummy-qr-token"}
            )
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {
                    "uid": "dummy-user",
                    "email": "dummy@example.com",
                    "sid": "dummy-session",
                },
            },
            headers={"Set-Cookie": "sid=dummy-cookie; Path=/; Secure; HttpOnly"},
        )

    def mock_client(region, **kwargs):
        return create_client(region, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(qr_auth, "create_client", mock_client)
    command = [
        "--data-dir",
        str(directory),
        "auth",
        "add",
        "us-west",
        "dummy@example.com",
    ]
    if replace:
        command.append("--replace")
    result = CliRunner().invoke(main, command)
    assert result.exit_code == 0, result.output
    assert len(requests) == 2
    saved = storage.get_user(directory, "us-west", "dummy@example.com")["sessionData"]
    assert saved["loginResult"]["uid"] == "dummy-user"
    assert saved["cookies"][0]["value"] == "dummy-cookie"
    assert saved["region"] == "us-west"
    for secret in ("dummy-qr-token", "dummy-cookie", "dummy-session"):
        assert secret not in result.output


def test_invalid_identity_from_poll_fails_immediately():
    async def scenario():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                200, json={"success": True, "result": {"uid": ""}}
            )
        )
        async with create_client("us-west", transport=transport) as client:
            with pytest.raises(RuntimeError, match="invalid login account identity"):
                await qr_auth.poll_for_login(client, "dummy-token", timeout=1)

    asyncio.run(scenario())


def test_invalid_email_does_not_start_login(tmp_path, monkeypatch):
    async def unexpected(*args, **kwargs):
        raise AssertionError("Login should not start")

    monkeypatch.setattr(qr_auth, "login_qr", unexpected)
    directory = tmp_path / "private"
    result = CliRunner().invoke(
        main,
        ["--data-dir", str(directory), "auth", "add", "us-west", "invalid-address"],
    )
    assert result.exit_code == 2
    assert not directory.exists()
