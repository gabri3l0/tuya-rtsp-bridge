"""Dummy keys/credentials verify the wire protocol without live login."""

import asyncio
import hashlib
import json

import httpx
import pytest
from click.testing import CliRunner
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from tuya_rtsp_bridge.auth import password_auth
from tuya_rtsp_bridge.auth.password_auth import encrypt_password, resolve_login_code
from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.cloud.tuya_http import create_client
from tuya_rtsp_bridge.data import storage


@pytest.fixture(scope="module")
def key_pair():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = (
        private.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    body = "".join(pem.splitlines()[1:-1])
    return private, pem, body


@pytest.mark.parametrize("format_index", [1, 2])
def test_encryption_matches_go_format_and_is_randomized(key_pair, format_index):
    private = key_pair[0]
    password = "dummy-pässword"
    first = encrypt_password(password, key_pair[format_index])
    second = encrypt_password(password, key_pair[format_index])
    expected = (
        hashlib.md5(password.encode("utf-8"), usedforsecurity=False)
        .hexdigest()
        .encode()
    )
    assert private.decrypt(bytes.fromhex(first), padding.PKCS1v15()) == expected
    assert len(first) == 512
    assert first != second


@pytest.mark.parametrize("key", [None, "", "dummy-invalid-key"])
def test_invalid_public_key_has_safe_error(key):
    with pytest.raises(RuntimeError, match="encryption key") as error:
        encrypt_password("dummy-password", key)
    assert "dummy-password" not in str(error.value)
    assert "dummy-invalid-key" not in str(error.value)


def test_non_rsa_key_is_rejected():
    pem = (
        ec.generate_private_key(ec.SECP256R1())
        .public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    with pytest.raises(RuntimeError, match="RSA"):
        encrypt_password("dummy-password", pem)


@pytest.mark.parametrize(
    "region,code",
    [
        ("eu-central", "EU"),
        ("eu-east", "EU"),
        ("us-west", "AZ"),
        ("us-east", "AZ"),
        ("china", "AY"),
        ("india", "IN"),
    ],
)
def test_reference_login_codes_and_explicit_override(region, code):
    assert resolve_login_code(region) == code
    assert resolve_login_code(region, "52") == "52"


@pytest.mark.parametrize("override", [None, "52"])
def test_password_handshake_and_cookie_persistence(key_pair, override):
    private, _, public = key_pair
    seen = []
    code = "AZ" if override is None else override

    def handler(request):
        seen.append(request)
        body = json.loads(request.content)
        assert request.headers["Referer"].endswith("/login")
        if request.url.path == "/api/login/token":
            assert body == {
                "countryCode": code,
                "username": "dummy@example.com",
                "isUid": False,
            }
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": {
                        "token": "dummy-login-token",
                        "pbKey": public,
                    },
                },
                headers={"Set-Cookie": "challenge=dummy-challenge; Path=/; Secure"},
            )
        assert request.url.path == "/api/private/email/login"
        assert "challenge=dummy-challenge" in request.headers["Cookie"]
        assert body["countryCode"] == code and body["token"] == "dummy-login-token"
        assert body["email"] == "dummy@example.com" and body["ifencrypt"] == 1
        assert body["options"] == '{"group":1}'
        digest = private.decrypt(
            bytes.fromhex(body["passwd"]), padding.PKCS1v15()
        ).decode()
        assert (
            digest == hashlib.md5(b"dummy-password", usedforsecurity=False).hexdigest()
        )
        assert "dummy-password" not in request.content.decode()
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

    result = asyncio.run(
        password_auth.login_password(
            "us-west",
            "dummy@example.com",
            "dummy-password",
            country_code=override,
            transport=httpx.MockTransport(handler),
        )
    )
    assert len(seen) == 2
    assert result["loginResult"]["uid"] == "dummy-user"
    assert any(cookie["value"] == "dummy-cookie" for cookie in result["cookies"])
    assert "dummy-password" not in json.dumps(result)
    assert result["serverHost"] == "protect-us.ismartlife.me"


@pytest.mark.parametrize("result", [None, {}, {"token": ""}])
def test_invalid_login_token_stops_before_password_request(result):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"success": True, "result": result})

    with pytest.raises(RuntimeError, match="login token"):
        asyncio.run(
            password_auth.login_password(
                "us-west",
                "dummy@example.com",
                "dummy-password",
                transport=httpx.MockTransport(handler),
            )
        )
    assert len(requests) == 1


def test_hidden_cli_password_is_not_printed_or_saved(tmp_path, monkeypatch):
    async def successful(region, email, password, **kwargs):
        assert password == "dummy-password"
        return {"loginResult": {"uid": "dummy-user"}, "cookies": []}

    monkeypatch.setattr(password_auth, "login_password", successful)
    directory = tmp_path / "private"
    result = CliRunner().invoke(
        main,
        [
            "--data-dir",
            str(directory),
            "auth",
            "add",
            "us-west",
            "dummy@example.com",
            "--password",
        ],
        input="dummy-password\n",
    )
    assert result.exit_code == 0, result.output
    assert "Password:" in result.stdout
    assert "dummy-password" not in result.output
    assert "dummy-password" not in next(directory.glob("user_*.json")).read_text()


@pytest.mark.parametrize(
    "flags",
    [
        ["--password", "--qr"],
        ["--country-code", "52"],
        ["--password", "--country-code", "invalid-code"],
    ],
)
def test_invalid_method_options_do_not_prompt_or_write(tmp_path, flags):
    directory = tmp_path / "private"
    result = CliRunner().invoke(
        main,
        [
            "--data-dir",
            str(directory),
            "auth",
            "add",
            "us-west",
            "dummy@example.com",
            *flags,
        ],
    )
    assert result.exit_code != 0
    assert "Password:" not in result.stdout
    assert not directory.exists()


def test_failed_password_replacement_preserves_existing_session(tmp_path, monkeypatch):
    directory = tmp_path / "private"
    before = storage.save_user(directory, "us-west", "dummy@example.com", {"old": True})

    async def rejected(*args, **kwargs):
        raise RuntimeError("Tuya rejected the request; authentication may be required.")

    monkeypatch.setattr(password_auth, "login_password", rejected)
    result = CliRunner().invoke(
        main,
        [
            "--data-dir",
            str(directory),
            "auth",
            "add",
            "us-west",
            "dummy@example.com",
            "--password",
            "--replace",
        ],
        input="dummy-password\n",
    )
    assert result.exit_code == 1
    assert "dummy-password" not in result.output
    assert storage.get_user(directory, "us-west", "dummy@example.com") == before


def test_password_account_mismatch_is_rejected(key_pair):
    def handler(request):
        result = (
            {"token": "dummy-token", "pbKey": key_pair[2]}
            if request.url.path.endswith("/token")
            else {"uid": "dummy-user", "email": "other@example.com"}
        )
        return httpx.Response(200, json={"success": True, "result": result})

    with pytest.raises(RuntimeError, match="does not match"):
        asyncio.run(
            password_auth.login_password(
                "us-west",
                "dummy@example.com",
                "dummy-password",
                transport=httpx.MockTransport(handler),
            )
        )


def test_full_mocked_cli_password_login(tmp_path, monkeypatch, key_pair):
    def handler(request):
        result = (
            {"token": "dummy-token", "pbKey": key_pair[2]}
            if request.url.path.endswith("/token")
            else {
                "uid": "dummy-user",
                "email": "dummy@example.com",
                "sid": "dummy-session",
            }
        )
        return httpx.Response(
            200,
            json={"success": True, "result": result},
            headers={"Set-Cookie": "sid=dummy-cookie; Path=/; Secure"},
        )

    def mock_client(region, **kwargs):
        return create_client(region, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(password_auth, "create_client", mock_client)
    directory = tmp_path / "private"
    result = CliRunner().invoke(
        main,
        [
            "--data-dir",
            str(directory),
            "auth",
            "add",
            "us-west",
            "dummy@example.com",
            "--password",
        ],
        input="dummy-password\n",
    )
    assert result.exit_code == 0, result.output
    saved = storage.get_user(directory, "us-west", "dummy@example.com")["sessionData"]
    assert saved["loginResult"]["sid"] == "dummy-session"
    for value in ("dummy-password", "dummy-session", "dummy-cookie", "dummy-token"):
        assert value not in result.output
        if value == "dummy-password":
            assert value not in json.dumps(saved)


def test_rejected_login_token_never_sends_password_request():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200, json={"success": False, "errorMsg": "dummy-private-server-detail"}
        )

    with pytest.raises(RuntimeError, match="rejected") as error:
        asyncio.run(
            password_auth.login_password(
                "us-west",
                "dummy@example.com",
                "dummy-password",
                transport=httpx.MockTransport(handler),
            )
        )
    assert len(requests) == 1
    assert "dummy-private-server-detail" not in str(error.value)


def test_password_prompt_cancellation_does_not_write(tmp_path):
    directory = tmp_path / "private"
    result = CliRunner().invoke(
        main,
        [
            "--data-dir",
            str(directory),
            "auth",
            "add",
            "us-west",
            "dummy@example.com",
            "--password",
        ],
        input="",
    )
    assert result.exit_code == 1
    assert not directory.exists()


def test_empty_password_fails_before_any_requests():
    def unexpected(request):
        raise AssertionError("No request should be sent")

    with pytest.raises(ValueError, match="must not be empty"):
        asyncio.run(
            password_auth.login_password(
                "us-west",
                "dummy@example.com",
                "",
                transport=httpx.MockTransport(unexpected),
            )
        )
