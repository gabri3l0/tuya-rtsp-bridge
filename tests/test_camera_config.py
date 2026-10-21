"""Capability parsing and transient configuration retrieval with dummy secrets."""

import asyncio
import json

import httpx
import pytest
from click.testing import CliRunner

from tuya_rtsp_bridge.cameras import discovery
from tuya_rtsp_bridge.cameras.camera_config import (
    cacheable_capabilities,
    get_webrtc_config,
    parse_skill,
)
from tuya_rtsp_bridge.cli import cameras as cameras_cli
from tuya_rtsp_bridge.cli.main import main
from tuya_rtsp_bridge.cloud.tuya_http import create_client
from tuya_rtsp_bridge.data import storage


def config():
    return {
        "skill": json.dumps(
            {
                "webrtc": 1,
                "audios": [
                    {
                        "channels": 1,
                        "dataBit": 16,
                        "codecType": 101,
                        "sampleRate": 8000,
                        "token": "dummy-hidden",
                    }
                ],
                "videos": [
                    {
                        "streamType": 2,
                        "codecType": 4,
                        "width": 1280,
                        "height": 720,
                        "sampleRate": 90000,
                    },
                    {"streamType": 4, "codecType": 2, "width": 640, "height": 360},
                ],
                "password": "dummy-hidden",
            }
        ),
        "protocolVersion": "2.2",
        "supportsWebrtc": True,
        "supportsPtz": False,
        "supportWebrtcRecord": False,
        "videoClarity": 2,
        "vedioClarity": 2,
        "vedioClaritys": [2, 4],
        "auth": "dummy-auth",
        "localKey": "dummy-key",
        "p2pConfig": {
            "auth": "dummy-p2p",
            "ices": [
                {
                    "urls": "turn:dummy.invalid",
                    "username": "dummy-user",
                    "credential": "dummy-ice",
                }
            ],
        },
        "unknown": "dummy-hidden",
    }


def test_cache_contains_only_validated_media_fields():
    raw = config()
    selected = cacheable_capabilities(raw)
    skill = json.loads(selected["skill"])
    assert skill["audios"] == [
        {"channels": 1, "dataBit": 16, "codecType": 101, "sampleRate": 8000}
    ]
    assert skill["videos"][0]["codecType"] == 4
    assert skill["videos"][1]["streamType"] == 4
    assert selected["capabilities"]["supportsWebrtc"] is True
    assert selected["capabilities"]["vedioClaritys"] == [2, 4]
    serialized = json.dumps(selected)
    for secret in (
        "dummy-auth",
        "dummy-key",
        "dummy-p2p",
        "dummy-user",
        "dummy-ice",
        "dummy-hidden",
    ):
        assert secret not in serialized
    assert (
        "auth" in raw and "p2pConfig" in raw
    )  # selector does not mutate transient config


def test_go_null_lists_unknown_codecs_and_optional_fields():
    assert parse_skill('{"audios":null,"videos":null}') == {
        "webrtc": 0,
        "audios": [],
        "videos": [],
    }
    parsed = parse_skill('{"videos":[{"codecType":999,"profileId":"dummy-profile"}]}')
    assert parsed["videos"][0]["codecType"] == 999
    assert parsed["videos"][0]["profileId"] == "dummy-profile"
    assert parsed["videos"][0]["width"] == 0


@pytest.mark.parametrize(
    "skill",
    [
        None,
        "",
        "dummy-secret",
        "[]",
        "null",
        '{"webrtc":true}',
        '{"audios":{}}',
        '{"videos":[null]}',
        '{"audios":[{"sampleRate":"8000"}]}',
        '{"videos":[{"width":-1}]}',
        '{"videos":[{"height":NaN}]}',
        '{"videos":[{"profileId":false}]}',
    ],
)
def test_invalid_skills_fail_with_safe_errors(skill):
    with pytest.raises(RuntimeError) as error:
        parse_skill(skill)
    assert "dummy-secret" not in str(error.value)


@pytest.mark.parametrize(
    "changes",
    [
        {"protocolVersion": []},
        {"supportsWebrtc": 1},
        {"supportsPtz": "yes"},
        {"supportWebrtcRecord": None},
        {"videoClarity": True},
        {"vedioClarity": -1},
        {"vedioClaritys": [False]},
        {"vedioClaritys": "dummy-secret"},
    ],
)
def test_invalid_config_metadata_is_rejected(changes):
    raw = config()
    raw.update(changes)
    with pytest.raises(RuntimeError):
        cacheable_capabilities(raw)


def test_exact_jarvis_request_and_transient_secret_access():
    calls = []
    raw = config()

    def handler(request):
        assert str(request.url) == "https://protect-us.ismartlife.me/api/jarvis/config"
        assert request.headers["referer"].endswith("/playback")
        body = json.loads(request.content)
        assert set(body) == {"devId", "clientTraceId"}
        assert body["devId"] == "dummy-camera"
        assert 0 <= int(body["clientTraceId"], 16) < 2**63
        calls.append(body)
        return httpx.Response(200, json={"success": True, "result": raw})

    async def scenario():
        async with create_client(
            "us-west", transport=httpx.MockTransport(handler)
        ) as client:
            first = await get_webrtc_config(client, "dummy-camera")
            assert first["p2pConfig"]["ices"][0]["credential"] == "dummy-ice"
            await get_webrtc_config(client, "dummy-camera")

    asyncio.run(scenario())
    assert calls[0]["clientTraceId"] != calls[1]["clientTraceId"]


@pytest.mark.parametrize("result", [None, [], "dummy-secret", {}, {"skill": "invalid"}])
def test_invalid_configuration_shapes(result):
    async def scenario():
        async with create_client(
            "us-west",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, json={"success": True, "result": result}
                )
            ),
        ) as client:
            with pytest.raises(RuntimeError) as error:
                await get_webrtc_config(client, "dummy-camera")
            assert "dummy-secret" not in str(error.value)

    asyncio.run(scenario())


def test_bad_device_identity_does_not_send_request():
    def unexpected(request):
        pytest.fail("Missing device must not cause network access")

    async def scenario():
        async with create_client(
            "us-west", transport=httpx.MockTransport(unexpected)
        ) as client:
            with pytest.raises(ValueError):
                await get_webrtc_config(client, "")

    asyncio.run(scenario())


@pytest.mark.parametrize("fail_second", [False, True])
def test_full_cli_saves_only_capabilities_and_rolls_back_on_late_failure(
    tmp_path, monkeypatch, fail_second
):
    email = "dummy@example.com"
    data = {
        "loginResult": {"uid": "dummy", "email": email},
        "cookies": [],
        "region": "us-west",
    }
    storage.save_user(tmp_path, "us-west", email, data)
    key = storage.user_key("us-west", email)
    storage.save_camera_registry(tmp_path, [{"userKey": key, "deviceId": "old-camera"}])
    before = (tmp_path / "cameras.json").read_bytes()
    requests = []

    def handler(request):
        path = request.url.path
        if path.endswith("app/info"):
            result = {}
        elif path.endswith("homeList"):
            result = [{"gid": 123}]
        elif path.endswith("roomList"):
            result = [
                {
                    "deviceList": [
                        {"deviceId": name, "category": "sp"}
                        for name in ("first", "second")
                    ]
                }
            ]
        elif path.endswith("shareList"):
            result = {"securityWebCShareInfoList": []}
        else:
            assert path == "/api/jarvis/config"
            identity = json.loads(request.content)["devId"]
            requests.append(identity)
            if fail_second and identity == "second":
                return httpx.Response(
                    200, json={"success": False, "errorMsg": "dummy-auth"}
                )
            result = config()
        return httpx.Response(200, json={"success": True, "result": result})

    original = discovery.refresh_cameras

    async def refresh(directory, region, account):
        return await original(
            directory, region, account, transport=httpx.MockTransport(handler)
        )

    monkeypatch.setattr(cameras_cli, "refresh_cameras", refresh)
    result = CliRunner().invoke(
        main, ["--data-dir", str(tmp_path), "cameras", "refresh", "us-west", email]
    )
    assert result.exit_code == (1 if fail_second else 0), result.output
    assert requests == ["first", "second"]
    saved = (tmp_path / "cameras.json").read_text()
    if fail_second:
        assert saved.encode() == before
    else:
        cameras = storage.get_camera_registry(tmp_path)["cameras"]
        assert (
            len(cameras) == 2
            and json.loads(cameras[0]["skill"])["videos"][0]["width"] == 1280
        )
        assert cameras[0]["capabilities"]["protocolVersion"] == "2.2"
    for secret in ("dummy-auth", "dummy-key", "dummy-p2p", "dummy-ice", "dummy-hidden"):
        assert secret not in saved and secret not in result.output
