"""Use mocked requests and dummy cookies; no Tuya account/network needed."""

import asyncio

import httpx
import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.cloud.cookies import export_cookies
from tuya_rtsp_bridge.cloud.regions import REGIONS, get_region
from tuya_rtsp_bridge.cloud.tuya_http import create_client, get_app_info, post_api

HOST = "protect-us.ismartlife.me"


def session(cookies):
    return {"region": "us-west", "serverHost": HOST, "cookies": cookies}


def test_regional_endpoints_and_local_cli():
    assert len(REGIONS) == 6
    result = CliRunner().invoke(main, ["auth", "show-regions"])
    assert result.exit_code == 0
    for name, region in REGIONS.items():
        assert name in result.stdout
        assert region["host"] in result.stdout
    copy = get_region("us-west")
    copy["host"] = "changed"
    assert get_region("us-west")["host"] == HOST


@pytest.mark.parametrize(
    "saved", [{"serverHost": "unrelated.invalid"}, {"region": "china"}]
)
def test_mismatched_session_is_rejected(saved):
    with pytest.raises(ValueError, match="does not match"):
        create_client("us-west", saved)


def test_restored_cookies_headers_and_account_isolation():
    received = []

    def handler(request):
        received.append(request)
        return httpx.Response(
            200, json={"success": True, "result": {"clientId": "dummy"}}
        )

    async def scenario():
        saved = session(
            [
                {
                    "name": "sid",
                    "value": "dummy-private-cookie",
                    "expires": "0001-01-01T00:00:00Z",
                    "secure": True,
                    "httpOnly": True,
                }
            ]
        )
        async with create_client(
            "us-west", saved, transport=httpx.MockTransport(handler)
        ) as client:
            assert client.timeout.read == 30
            assert await get_app_info(client) == {"clientId": "dummy"}
        async with create_client(
            "us-west", transport=httpx.MockTransport(handler)
        ) as client:
            await get_app_info(client)

    asyncio.run(scenario())
    assert received[0].headers["Cookie"] == "sid=dummy-private-cookie"
    assert received[0].headers["Origin"] == f"https://{HOST}"
    assert received[0].headers["Referer"] == f"https://{HOST}/playback"
    assert received[0].headers["X-Requested-With"] == "XMLHttpRequest"
    assert received[0].content == b""
    assert "Cookie" not in received[1].headers


def test_cookie_expiry_flags_and_export_round_trip():
    async def scenario():
        saved = session(
            [
                {
                    "name": "expired",
                    "value": "dummy-expired",
                    "expires": "2000-01-01T00:00:00Z",
                },
                {
                    "name": "sid",
                    "value": "dummy-cookie",
                    "domain": ".ismartlife.me",
                    "path": "/api",
                    "expires": "2099-01-01T00:00:00Z",
                    "secure": True,
                    "httpOnly": True,
                },
            ]
        )
        async with create_client("us-west", saved) as client:
            exported = export_cookies(client.cookies.jar)
        assert len(exported) == 1
        assert exported[0] == saved["cookies"][1]
        async with create_client("us-west", session(exported)) as client:
            assert export_cookies(client.cookies.jar) == exported

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "cookie",
    [
        {"name": "sid", "value": "dummy", "domain": ".invalid"},
        {"name": "sid", "value": "dummy", "expires": "invalid-date"},
        {"name": "sid", "value": "dummy\r\nInjected: value"},
    ],
)
def test_invalid_cookie_does_not_expose_values(cookie):
    with pytest.raises(ValueError) as error:
        create_client("us-west", session([cookie]))
    assert "dummy" not in str(error.value)


@pytest.mark.parametrize(
    "response, message",
    [
        (httpx.Response(401, text="dummy-secret-response"), "HTTP 401"),
        (httpx.Response(200, text="not-json dummy-secret-response"), "invalid JSON"),
        (httpx.Response(200, json=[]), "invalid response shape"),
        (
            httpx.Response(
                200, json={"success": False, "errorMsg": "dummy-secret-response"}
            ),
            "rejected",
        ),
        (httpx.Response(200, json={"success": True}), "missing its result"),
        (
            httpx.Response(302, headers={"Location": "https://unrelated.invalid"}),
            "HTTP 302",
        ),
    ],
)
def test_response_errors_are_safe_and_redirects_not_followed(response, message):
    calls = []

    def handler(request):
        calls.append(request)
        return response

    async def scenario():
        async with create_client(
            "us-west", transport=httpx.MockTransport(handler)
        ) as client:
            with pytest.raises(RuntimeError, match=message) as error:
                await get_app_info(client)
            assert "dummy-secret-response" not in str(error.value)

    asyncio.run(scenario())
    assert len(calls) == 1


@pytest.mark.parametrize(
    "error_type,message",
    [(httpx.ReadTimeout, "timed out"), (httpx.ConnectError, "Could not reach")],
)
def test_transport_failures_are_safe(error_type, message):
    def handler(request):
        raise error_type("dummy-private-network-detail", request=request)

    async def scenario():
        async with create_client(
            "us-west", transport=httpx.MockTransport(handler)
        ) as client:
            with pytest.raises(RuntimeError, match=message) as error:
                await get_app_info(client)
            assert "dummy-private" not in str(error.value)

    asyncio.run(scenario())


def test_json_body_and_login_referer():
    def handler(request):
        assert request.content == b'{"token":"dummy-token"}'
        assert request.headers["Referer"] == f"https://{HOST}/login"
        return httpx.Response(200, json={"success": True, "result": "dummy-result"})

    async def scenario():
        async with create_client(
            "us-west", transport=httpx.MockTransport(handler)
        ) as client:
            response = await post_api(
                client, "/api/login/poll", {"token": "dummy-token"}, page="login"
            )
            assert response["result"] == "dummy-result"
            with pytest.raises(ValueError, match="relative API"):
                await post_api(client, "https://unrelated.invalid")

    asyncio.run(scenario())


def test_cookie_response_can_be_exported_and_restored():
    def handler(request):
        return httpx.Response(
            200,
            json={"success": True, "result": {}},
            headers={
                "Set-Cookie": "sid=dummy-login-cookie; Path=/api; Secure; HttpOnly"
            },
        )

    async def scenario():
        async with create_client(
            "us-west", transport=httpx.MockTransport(handler)
        ) as client:
            await get_app_info(client)
            records = export_cookies(client.cookies.jar)
        assert records[0]["value"] == "dummy-login-cookie"
        assert records[0]["secure"] is True
        assert records[0]["httpOnly"] is True
        assert records[0]["expires"] == "0001-01-01T00:00:00Z"
        async with create_client("us-west", session(records)) as client:
            matching = client.build_request("POST", "/api/example")
            other_path = client.build_request("POST", "/outside-api")
            insecure = client.build_request("POST", f"http://{HOST}/api/example")
            assert matching.headers["Cookie"] == "sid=dummy-login-cookie"
            assert "Cookie" not in other_path.headers
            assert "Cookie" not in insecure.headers

    asyncio.run(scenario())


def test_unknown_region_is_a_clear_error():
    with pytest.raises(ValueError, match="show-regions"):
        create_client("unknown-region")
