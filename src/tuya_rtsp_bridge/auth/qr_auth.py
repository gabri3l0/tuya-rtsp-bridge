"""QR browser login, kept separate from CLI output and local storage."""

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
from io import StringIO

import httpx
import qrcode

from tuya_rtsp_bridge.cloud.cookies import export_cookies
from tuya_rtsp_bridge.cloud.regions import get_region
from tuya_rtsp_bridge.cloud.tuya_http import create_client, post_api


async def generate_qr_token(client: httpx.AsyncClient) -> str:
    payload = await post_api(client, "/api/login/security/QCtoken", page="login")
    token = payload["result"]
    if not isinstance(token, str) or not token.strip():
        raise RuntimeError("Tuya returned an invalid QR token. Start login again.")
    return token


def render_qr(token: str) -> str:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_L, border=4)
    qr.add_data("tuyaSmart--qrLogin?token=" + token)
    output = StringIO()
    qr.print_ascii(out=output, invert=True)
    return output.getvalue()


async def poll_for_login(
    client: httpx.AsyncClient,
    token: str,
    *,
    timeout: float = 120,
    poll_interval: float = 1,
) -> dict:
    if timeout <= 0 or poll_interval < 0:
        raise ValueError(
            "QR timeout must be positive and polling interval nonnegative."
        )
    try:
        async with asyncio.timeout(timeout):
            while True:
                payload = await post_api(
                    client,
                    "/api/login/poll",
                    {"token": token},
                    page="login",
                    require_success=False,
                )
                result = payload.get("result")
                if payload["success"] and isinstance(result, dict) and "uid" in result:
                    if not isinstance(result["uid"], str) or not result["uid"]:
                        raise RuntimeError(
                            "Tuya returned an invalid login account identity."
                        )
                    return result
                # The pinned Go client treats application-level false/non-user
                # results as pending. Do not guess undocumented private error codes.
                await asyncio.sleep(poll_interval)
    except TimeoutError:
        raise RuntimeError(
            "QR login timed out. Start again and scan a fresh code."
        ) from None


async def login_qr(
    region: str,
    email: str,
    display: Callable[[str], None],
    *,
    timeout: float = 120,
    transport: httpx.AsyncBaseTransport | None = None,
    poll_interval: float = 1,
) -> dict:
    """Return session data only after an approved, matching-account login."""
    async with create_client(region, transport=transport) as client:
        token = await generate_qr_token(client)
        display(render_qr(token))
        result = await poll_for_login(
            client, token, timeout=timeout, poll_interval=poll_interval
        )
        actual_email = result.get("email")
        if (
            not isinstance(actual_email, str)
            or actual_email.casefold() != email.casefold()
        ):
            raise RuntimeError(
                "QR login account does not match the requested email; nothing saved."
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
