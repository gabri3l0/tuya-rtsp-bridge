"""Password login matching the pinned Go browser protocol."""

import hashlib
import re
from datetime import datetime, timezone

import httpx
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from tuya_rtsp_bridge.cloud.cookies import export_cookies
from tuya_rtsp_bridge.cloud.regions import get_region
from tuya_rtsp_bridge.cloud.tuya_http import create_client, post_api


def resolve_login_code(region: str, override: str | None = None) -> str:
    """Use the reference browser marker, never infer a telephone country code."""
    code = get_region(region)["continent"] if override is None else override
    if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9]{1,8}", code):
        raise ValueError("Login code must contain 1 to 8 letters or digits.")
    return code


def encrypt_password(password: str, public_key: str) -> str:
    """Encrypt the UTF-8 password's MD5 hex text using RSA PKCS1 v1.5."""
    if not isinstance(password, str) or not password:
        raise ValueError("Password must not be empty.")
    if not isinstance(public_key, str) or not public_key.strip():
        raise RuntimeError("Tuya returned an invalid password encryption key.")
    pem = public_key.strip()
    if "-----BEGIN" not in pem:
        pem = "-----BEGIN PUBLIC KEY-----\n" + pem + "\n-----END PUBLIC KEY-----"
    try:
        key = serialization.load_pem_public_key(pem.encode("ascii"))
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise RuntimeError(
            "Tuya returned an invalid password encryption key."
        ) from None
    if not isinstance(key, rsa.RSAPublicKey):
        raise RuntimeError("Tuya did not return an RSA password encryption key.")
    try:
        # Protocol compatibility only; this hash is never saved as a local password.
        digest = hashlib.md5(
            password.encode("utf-8"), usedforsecurity=False
        ).hexdigest()
        return key.encrypt(digest.encode("ascii"), padding.PKCS1v15()).hex()
    except (ValueError, UnicodeError):
        raise RuntimeError("Unable to encrypt the password for Tuya.") from None


async def login_password(
    region: str,
    email: str,
    password: str,
    *,
    country_code: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    code = resolve_login_code(region, country_code)
    if not isinstance(password, str) or not password:
        raise ValueError("Password must not be empty.")
    async with create_client(region, transport=transport) as client:
        payload = await post_api(
            client,
            "/api/login/token",
            {
                "countryCode": code,
                "username": email,
                "isUid": False,
            },
            page="login",
        )
        token_info = payload["result"]
        if (
            not isinstance(token_info, dict)
            or not isinstance(token_info.get("token"), str)
            or not token_info["token"]
        ):
            raise RuntimeError("Tuya returned an invalid password login token.")
        encrypted = encrypt_password(password, token_info.get("pbKey"))
        payload = await post_api(
            client,
            "/api/private/email/login",
            {
                "countryCode": code,
                "email": email,
                "passwd": encrypted,
                "token": token_info["token"],
                "ifencrypt": 1,
                "options": '{"group":1}',
            },
            page="login",
        )
        result = payload["result"]
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("uid"), str)
            or not result["uid"]
        ):
            raise RuntimeError("Tuya returned an invalid login account identity.")
        actual_email = result.get("email")
        if (
            not isinstance(actual_email, str)
            or actual_email.casefold() != email.casefold()
        ):
            raise RuntimeError(
                "Password login account does not match the requested email; "
                "nothing saved."
            )
        return {
            "loginResult": result,
            "cookies": export_cookies(client.cookies.jar),
            "lastValidated": datetime.now(timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "serverHost": get_region(region)["host"],
            "region": region,
            "userEmail": actual_email,
        }
