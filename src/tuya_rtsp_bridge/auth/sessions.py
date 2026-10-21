"""Explicit, read-only checks of saved Tuya sessions."""

import httpx

from tuya_rtsp_bridge.cloud.tuya_http import create_client, get_app_info


def validate_session_identity(email: str, session_data: dict) -> None:
    """Check saved account identity before sending its credentials."""
    if not isinstance(session_data, dict):
        raise ValueError("Saved session must be a JSON object.")
    identity = session_data.get("loginResult")
    if (
        not isinstance(identity, dict)
        or not isinstance(identity.get("uid"), str)
        or not identity["uid"]
        or not isinstance(identity.get("email"), str)
        or identity["email"].casefold() != email.casefold()
        or not isinstance(session_data.get("userEmail", email), str)
        or session_data.get("userEmail", email).casefold() != email.casefold()
    ):
        raise ValueError("Saved session identity does not match the selected account.")


async def test_session(
    region: str,
    email: str,
    session_data: dict,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    """Repeat the Go app-info probe; it does not establish camera access."""
    validate_session_identity(email, session_data)
    async with create_client(region, session_data, transport=transport) as client:
        await get_app_info(client)
