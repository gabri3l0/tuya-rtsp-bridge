"""Async Tuya browser API requests with saved cookies and safe error messages."""

import httpx

from tuya_rtsp_bridge.cloud.cookies import restore_cookies
from tuya_rtsp_bridge.cloud.regions import get_region


class TuyaRequestError(RuntimeError):
    """Safe API failure metadata for callers that explicitly support retrying."""

    def __init__(self, message: str, *, category: str, retryable: bool):
        super().__init__(message)
        self.category = category
        self.retryable = retryable


def create_client(
    region: str,
    session_data: dict | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    """Construct a client without network activity; use it as async with."""
    host = get_region(region)["host"]
    session_data = {} if session_data is None else session_data
    if not isinstance(session_data, dict):
        raise ValueError("Saved session must be a JSON object.")
    if session_data.get("serverHost") not in (None, "", host) or session_data.get(
        "region"
    ) not in (None, "", region):
        raise ValueError("Saved session does not match the selected Tuya region.")
    origin = f"https://{host}"
    return httpx.AsyncClient(
        base_url=origin,
        cookies=restore_cookies(session_data.get("cookies"), host),
        timeout=30.0,
        follow_redirects=False,
        trust_env=False,
        transport=transport,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "*/*",
            "Origin": origin,
            "Referer": f"{origin}/playback",
            "X-Requested-With": "XMLHttpRequest",
        },
    )


async def post_api(
    client: httpx.AsyncClient,
    path: str,
    data: dict | None = None,
    *,
    page: str = "playback",
    require_success: bool = True,
) -> dict:
    """Return a successful API envelope; never expose raw response/error content."""
    if not path.startswith("/api/") or "?" in path or "#" in path:
        raise ValueError("Tuya request requires a relative API path without a query.")
    if page not in {"login", "playback"}:
        raise ValueError("Unknown Tuya browser page.")
    options = {"json": data} if data is not None else {}
    try:
        response = await client.post(
            path,
            headers={"Referer": str(client.base_url).rstrip("/") + f"/{page}"},
            **options,
        )
    except httpx.TimeoutException:
        raise TuyaRequestError(
            "Tuya request timed out.", category="http_timeout", retryable=True
        ) from None
    except httpx.RequestError:
        raise TuyaRequestError(
            "Could not reach Tuya.", category="http_network", retryable=True
        ) from None
    if response.status_code != 200:
        rejected = response.status_code in (401, 403)
        raise TuyaRequestError(
            f"Tuya returned HTTP {response.status_code}.",
            category="access_rejected" if rejected else "http_status",
            retryable=response.status_code in (408, 429)
            or 500 <= response.status_code <= 599,
        )
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError("Tuya returned invalid JSON.") from None
    if not isinstance(payload, dict):
        raise RuntimeError("Tuya returned an invalid response shape.")
    if not isinstance(payload.get("success"), bool):
        raise RuntimeError("Tuya returned an invalid success status.")
    if require_success and payload["success"] is not True:
        raise TuyaRequestError(
            "Tuya rejected the request; authentication may be required.",
            category="access_rejected",
            retryable=False,
        )
    if payload["success"] and "result" not in payload:
        raise RuntimeError("Tuya response is missing its result.")
    return payload


async def get_app_info(client: httpx.AsyncClient) -> dict:
    result = (await post_api(client, "/api/customized/web/app/info"))["result"]
    if not isinstance(result, dict):
        raise RuntimeError("Tuya application information has an invalid shape.")
    return result
