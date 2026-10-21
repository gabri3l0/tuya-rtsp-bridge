"""Owned/shared discovery with dummy records, no real accounts or network."""

import asyncio
import json
from copy import deepcopy

import httpx
import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cameras import discovery
from tuya_rtsp_bridge.cli import cameras as cameras_cli
from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.data import storage

APP = "/api/customized/web/app/info"
HOMES = "/api/new/common/homeList"
ROOMS = "/api/new/common/roomList"
SHARES = "/api/new/playback/shareList"
CONFIG = "/api/jarvis/config"
EMAIL = "dummy@example.com"


@pytest.fixture
def session_data():
    return {
        "loginResult": {"uid": "dummy-user", "email": EMAIL},
        "cookies": [
            {
                "name": "sid",
                "value": "dummy-secret",
                "domain": "protect-us.ismartlife.me",
                "path": "/",
                "secure": True,
            }
        ],
        "serverHost": "protect-us.ismartlife.me",
        "region": "us-west",
        "userEmail": EMAIL,
    }


def device(identity="dummy-camera", category="sp", **extra):
    return {
        "deviceId": identity,
        "category": category,
        "deviceName": "Dummy Camera",
        **extra,
    }


def responses():
    return {
        APP: {},
        CONFIG: {"skill": '{"webrtc":1,"audios":[],"videos":[]}'},
        HOMES: [{"gid": 123}, {"gid": 123}],
        ROOMS: [
            {"deviceList": [device(), device(category="dghsxj"), device("plug", "cz")]}
        ],
        SHARES: {
            "securityWebCShareInfoList": [
                {
                    "deviceInfoList": [
                        device(deviceName="Duplicate shared name"),
                        device("shared-camera", "dghsxj"),
                    ]
                }
            ]
        },
    }


def transport_for(results, calls=None, rejected=None):
    def handler(request):
        if calls is not None:
            calls.append(request)
        assert request.method == "POST"
        assert request.headers["cookie"] == "sid=dummy-secret"
        assert request.headers["referer"].endswith("/playback")
        if request.url.path == ROOMS:
            assert json.loads(request.content) == {"homeId": "123"}
        elif request.url.path == CONFIG:
            body = json.loads(request.content)
            assert body["devId"] in {"dummy-camera", "shared-camera"}
            assert 0 <= int(body["clientTraceId"], 16) < 2**63
        else:
            assert not request.content
        return httpx.Response(
            200,
            json={
                "success": request.url.path != rejected,
                "result": results[request.url.path],
                "errorMsg": "dummy-secret",
            },
        )

    return httpx.MockTransport(handler)


def test_owned_and_shared_deduplication_and_metadata_allowlist(session_data):
    results = responses()
    results[ROOMS][0]["deviceList"][0].update(
        {"localKey": "must-not-save", "productId": "dummy-product"}
    )
    original = deepcopy(session_data)
    calls = []
    cameras = asyncio.run(
        discovery.discover_cameras(
            "us-west", EMAIL, session_data, transport=transport_for(results, calls)
        )
    )
    assert [str(call.url.path) for call in calls] == [
        APP,
        HOMES,
        ROOMS,
        SHARES,
        CONFIG,
        CONFIG,
    ]
    assert [camera["deviceId"] for camera in cameras] == [
        "dummy-camera",
        "shared-camera",
    ]
    assert cameras[0]["deviceName"] == "Dummy Camera"
    assert cameras[0]["productId"] == "dummy-product"
    assert all(
        camera["userKey"] == storage.user_key("us-west", EMAIL) for camera in cameras
    )
    assert "localKey" not in cameras[0] and "must-not-save" not in json.dumps(cameras)
    assert session_data == original


@pytest.mark.parametrize("homes,shared", [([], []), (None, None)])
def test_empty_and_go_null_collections(session_data, homes, shared):
    results = {APP: {}, HOMES: homes, SHARES: {"securityWebCShareInfoList": shared}}
    cameras = asyncio.run(
        discovery.discover_cameras(
            "us-west", EMAIL, session_data, transport=transport_for(results)
        )
    )
    assert cameras == []


@pytest.mark.parametrize(
    "path,value",
    [
        (HOMES, {}),
        (HOMES, ["not-an-object"]),
        (HOMES, [{"gid": True}]),
        (HOMES, [{"gid": "123"}]),
        (HOMES, [{"gid": 0}]),
        (ROOMS, [{"deviceList": {}}]),
        (ROOMS, [{"deviceList": [device(deviceId="")]}]),
        (ROOMS, [{"deviceList": [device(deviceName=None)]}]),
        (SHARES, []),
        (SHARES, {"securityWebCShareInfoList": {}}),
        (SHARES, {"securityWebCShareInfoList": [{"deviceInfoList": {}}]}),
    ],
)
def test_malformed_discovery_fails_without_saving(tmp_path, session_data, path, value):
    storage.save_user(tmp_path, "us-west", EMAIL, session_data)
    storage.save_camera_registry(
        tmp_path, [{"deviceId": "old", "userKey": storage.user_key("us-west", EMAIL)}]
    )
    before = (tmp_path / "cameras.json").read_bytes()
    results = responses()
    results[path] = value
    with pytest.raises(RuntimeError):
        asyncio.run(
            discovery.refresh_cameras(
                tmp_path, "us-west", EMAIL, transport=transport_for(results)
            )
        )
    assert (tmp_path / "cameras.json").read_bytes() == before


@pytest.mark.parametrize("path", [APP, HOMES, ROOMS, SHARES, CONFIG])
def test_each_endpoint_rejection_preserves_cache(tmp_path, session_data, path):
    storage.save_user(tmp_path, "us-west", EMAIL, session_data)
    storage.save_camera_registry(
        tmp_path, [{"deviceId": "old", "userKey": storage.user_key("us-west", EMAIL)}]
    )
    before = (tmp_path / "cameras.json").read_bytes()
    with pytest.raises(RuntimeError) as error:
        asyncio.run(
            discovery.refresh_cameras(
                tmp_path,
                "us-west",
                EMAIL,
                transport=transport_for(responses(), rejected=path),
            )
        )
    assert "dummy-secret" not in str(error.value)
    assert (tmp_path / "cameras.json").read_bytes() == before


def test_transport_failure_does_not_create_registry(tmp_path, session_data):
    storage.save_user(tmp_path, "us-west", EMAIL, session_data)

    def offline(request):
        raise httpx.ConnectError("dummy-secret", request=request)

    with pytest.raises(RuntimeError, match="Could not reach Tuya"):
        asyncio.run(
            discovery.refresh_cameras(
                tmp_path, "us-west", EMAIL, transport=httpx.MockTransport(offline)
            )
        )
    assert not (tmp_path / "cameras.json").exists()


def test_refresh_preserves_other_account_and_existing_capabilities(
    tmp_path, session_data
):
    storage.save_user(tmp_path, "us-west", EMAIL, session_data)
    key = storage.user_key("us-west", EMAIL)
    other = {
        "deviceId": "dummy-camera",
        "userKey": "other-account",
        "skill": "other-skill",
        "rtspPath": "/Dummy_Camera",
    }
    storage.save_camera_registry(
        tmp_path,
        [
            other,
            {
                "deviceId": "dummy-camera",
                "userKey": key,
                "rtspPath": "/Old_Path",
                "skill": "old-skill",
            },
            {"deviceId": "removed-camera", "userKey": key},
        ],
    )
    user_file = next(tmp_path.glob("user_*.json"))
    user_before = user_file.read_bytes()
    count = asyncio.run(
        discovery.refresh_cameras(
            tmp_path, "us-west", EMAIL, transport=transport_for(responses())
        )
    )
    assert count == 2
    registry = storage.get_camera_registry(tmp_path)
    assert registry["cameras"][0] == other
    assert json.loads(registry["cameras"][1]["skill"])["webrtc"] == 1
    assert registry["cameras"][1]["rtspPath"] == "/Old_Path"
    assert registry["cameras"][2]["rtspPath"].startswith("/Dummy_Camera_")
    assert "removed-camera" not in json.dumps(registry)
    assert user_file.read_bytes() == user_before


def test_complete_empty_discovery_clears_only_selected_account(tmp_path, session_data):
    storage.save_user(tmp_path, "us-west", EMAIL, session_data)
    other = {"deviceId": "other", "userKey": "other-account", "rtspPath": "/other"}
    storage.save_camera_registry(
        tmp_path,
        [other, {"deviceId": "old", "userKey": storage.user_key("us-west", EMAIL)}],
    )
    results = {APP: {}, HOMES: [], SHARES: {"securityWebCShareInfoList": []}}
    assert (
        asyncio.run(
            discovery.refresh_cameras(
                tmp_path, "us-west", EMAIL, transport=transport_for(results)
            )
        )
        == 0
    )
    assert storage.get_camera_registry(tmp_path)["cameras"] == [other]


@pytest.mark.parametrize(
    "change",
    [{"userEmail": None}, {"region": "china"}, {"serverHost": "other.invalid"}],
)
def test_identity_binding_before_network(session_data, change):
    session_data.update(change)

    def unexpected(request):
        pytest.fail("Invalid identity must not send credentials")

    with pytest.raises(ValueError):
        asyncio.run(
            discovery.discover_cameras(
                "us-west",
                EMAIL,
                session_data,
                transport=httpx.MockTransport(unexpected),
            )
        )


def test_missing_cli_account_does_not_create_directory(tmp_path):
    directory = tmp_path / "missing"
    result = CliRunner().invoke(
        main, ["--data-dir", str(directory), "cameras", "refresh", "us-west", EMAIL]
    )
    assert result.exit_code == 1 and "Account not found" in result.output
    assert not directory.exists()


def test_full_mocked_cli_discovery(tmp_path, session_data, monkeypatch):
    storage.save_user(tmp_path, "us-west", EMAIL, session_data)
    original_refresh = discovery.refresh_cameras

    async def refresh(directory, region, email):
        return await original_refresh(
            directory, region, email, transport=transport_for(responses())
        )

    monkeypatch.setattr(cameras_cli, "refresh_cameras", refresh)
    result = CliRunner().invoke(
        main, ["--data-dir", str(tmp_path), "cameras", "refresh", "us-west", EMAIL]
    )
    assert result.exit_code == 0, result.output
    assert "Saved 2 camera(s) with capabilities" in result.stdout
    assert "dummy-secret" not in result.output and EMAIL not in result.stderr
    assert len(storage.get_camera_registry(tmp_path)["cameras"]) == 2


def test_refresh_lowercase_input_preserves_saved_mixed_case_account_key(
    tmp_path, session_data
):
    saved = storage.save_user(tmp_path, "us-west", "Dummy@Example.com", session_data)
    original = {
        "userKey": saved["userKey"],
        "deviceId": "dummy-camera",
        "rtspPath": "/Existing",
    }
    storage.save_camera_registry(tmp_path, [original])
    count = asyncio.run(
        discovery.refresh_cameras(
            tmp_path,
            "us-west",
            "dummy@example.com",
            transport=transport_for(responses()),
        )
    )
    assert count == 2
    records = storage.get_camera_registry(tmp_path)["cameras"]
    assert all(record["userKey"] == saved["userKey"] for record in records)
    assert records[0]["rtspPath"] == "/Existing"
    assert len(storage.list_users(tmp_path)) == 1


@pytest.mark.parametrize(
    "omitted", ["deviceList", "securityWebCShareInfoList", "deviceInfoList"]
)
def test_omitted_optional_collections_preserve_discovered_cameras(
    tmp_path, session_data, omitted
):
    storage.save_user(tmp_path, "us-west", EMAIL, session_data)
    results = responses()
    expected = ["dummy-camera", "shared-camera"]
    if omitted == "deviceList":
        # Empty rooms must not prevent discovery from other rooms.
        results[ROOMS].insert(0, {"roomName": "Empty room", "deviceCount": 0})
    elif omitted == "securityWebCShareInfoList":
        results[SHARES] = {}
        expected = ["dummy-camera"]
    else:
        # Empty shared groups must not hide devices in subsequent groups.
        results[SHARES]["securityWebCShareInfoList"].insert(0, {})
    count = asyncio.run(
        discovery.refresh_cameras(
            tmp_path, "us-west", EMAIL, transport=transport_for(results)
        )
    )
    assert count == len(expected)
    assert [
        camera["deviceId"]
        for camera in storage.get_camera_registry(tmp_path)["cameras"]
    ] == expected
