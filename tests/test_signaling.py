"""Tuya signaling fixtures are synthetic and never sent to a broker."""

import asyncio
import json

import httpx
import pytest

from tuya_rtsp_bridge.cloud.tuya_http import create_client
from tuya_rtsp_bridge.logging import REDACTED, redact
from tuya_rtsp_bridge.signaling.messages import (
    MAX_MESSAGE_BYTES,
    candidate_message,
    control_message,
    encode_message,
    new_session,
    offer_message,
    receive_event,
)
from tuya_rtsp_bridge.signaling.mqtt_config import connection_settings, get_mqtt_config


@pytest.fixture
def session():
    return new_session(
        "dummy-msid",
        "dummy-device",
        {
            "motoId": "dummy-moto",
            "auth": "dummy-auth",
            "p2pConfig": {
                "ices": [
                    {
                        "urls": "turn:dummy.invalid:3478",
                        "username": "dummy-user",
                        "credential": "dummy-credential",
                    }
                ]
            },
        },
    )


def test_exact_mqtt_credential_request_and_unknown_fields_discarded():
    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/api/jarvis/mqtt"
        assert request.content == b"{}"
        assert request.headers["referer"].endswith("/playback")
        assert request.headers["cookie"] == "sid=dummy-cookie"
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": {
                    "msid": "dummy-msid",
                    "password": "dummy-password",
                    "unknown": "not-retained",
                },
            },
        )

    async def scenario():
        async with create_client(
            "us-west",
            {
                "cookies": [
                    {
                        "name": "sid",
                        "value": "dummy-cookie",
                        "domain": "protect-us.ismartlife.me",
                        "path": "/",
                        "secure": True,
                    }
                ]
            },
            transport=httpx.MockTransport(handler),
        ) as client:
            result = await get_mqtt_config(client)
            assert result == {"msid": "dummy-msid", "password": "dummy-password"}

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "result",
    [
        None,
        [],
        {},
        {"msid": "bad/+", "password": "dummy-password"},
        {"msid": "dummy", "password": ""},
        {"msid": "dummy", "password": 123},
    ],
)
def test_malformed_credentials_have_safe_errors(result):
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
                await get_mqtt_config(client)
            assert "dummy-password" not in str(error.value)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "broker,port", [("broker.example.com", 443), ("broker.example.com:8443", 8443)]
)
def test_connection_settings_match_go_without_network(broker, port):
    settings = connection_settings(
        broker, {"msid": "dummy-msid", "password": "dummy-password"}
    )
    assert settings == {
        "url": f"wss://{broker}/mqtt",
        "host": "broker.example.com",
        "port": port,
        "path": "/mqtt",
        "client_id": "web_dummy-msid",
        "username": "web_dummy-msid",
        "password": "dummy-password",
        "subscribe_topic": "/av/u/dummy-msid",
        "qos": 1,
        "keepalive": 60,
        "clean_session": True,
    }


@pytest.mark.parametrize(
    "broker",
    [
        "",
        "wss://broker.example.com",
        "user:secret@broker.example.com",
        "broker.example.com/path",
        "broker.example.com?key=secret",
        "broker.example.com:0",
        "broker.example.com:70000",
        "bad\nhost",
        "-bad.example.com",
        ".",
        "bad..example.com",
    ],
)
def test_invalid_broker_is_rejected_without_echoing_input(broker):
    with pytest.raises(ValueError) as error:
        connection_settings(broker, {"msid": "dummy", "password": "dummy-password"})
    assert "secret" not in str(error.value) and "dummy-password" not in str(error.value)


def test_sessions_are_isolated_and_topics_match_go(session):
    other = new_session(
        "dummy-msid",
        "other-device",
        {"motoId": "dummy-moto", "auth": "other-auth", "p2pConfig": {"ices": []}},
    )
    assert len(session["session_id"]) == 32 and int(session["session_id"], 16) >= 0
    assert other["session_id"] != session["session_id"]
    assert session["publish_topic"] == "/av/moto/dummy-moto/u/dummy-device"


@pytest.mark.parametrize(
    "changes",
    [
        {"motoId": "bad/+"},
        {"auth": None},
        {"p2pConfig": {}},
        {"p2pConfig": {"ices": [None]}},
        {"p2pConfig": {"ices": [{"urls": "turn:dummy", "credential": 1}]}},
    ],
)
def test_invalid_camera_signaling_config(changes):
    config = {"motoId": "dummy-moto", "auth": "dummy-auth", "p2pConfig": {"ices": []}}
    config.update(changes)
    with pytest.raises(ValueError):
        new_session("dummy-msid", "dummy-device", config)


@pytest.mark.parametrize(
    "resolution,stream_type,hevc,expected",
    [("hd", 2, False, 2), ("sd", 4, False, 4), ("hd", 2, True, 0), ("sd", 4, True, 1)],
)
def test_offer_wire_format_and_hevc_stream_mapping(
    session, resolution, stream_type, hevc, expected
):
    packet = offer_message(session, "dummy-sdp", resolution, stream_type, hevc)
    wire = json.loads(encode_message(packet))
    assert wire["protocol"] == 302 and wire["pv"] == "2.2" and type(wire["t"]) is int
    assert wire["data"]["header"] == {
        "type": "offer",
        "from": "dummy-msid",
        "to": "dummy-device",
        "sub_dev_id": "",
        "sessionid": session["session_id"],
        "moto_id": "dummy-moto",
        "tid": "",
        "seq": 0,
        "rtx": 0,
    }
    assert wire["data"]["msg"] == {
        "mode": "webrtc",
        "sdp": "dummy-sdp",
        "stream_type": expected,
        "auth": "dummy-auth",
        "token": session["ices"],
        "replay": {"is_replay": 0},
        "datachannel_enable": hevc,
    }
    packet["data"]["msg"]["token"][0]["credential"] = "changed"
    assert session["ices"][0]["credential"] == "dummy-credential"


@pytest.mark.parametrize("candidate", ["candidate:dummy", "a=candidate:dummy\r\n"])
def test_candidate_sends_exactly_one_a_prefix(session, candidate):
    packet = candidate_message(session, candidate)
    assert packet["data"]["msg"] == {"mode": "webrtc", "candidate": "a=candidate:dummy"}


@pytest.mark.parametrize(
    "kind,value,protocol",
    [("speaker", 1, 312), ("resolution", 0, 312), ("disconnect", None, 302)],
)
def test_control_protocol_and_values(session, kind, value, protocol):
    packet = control_message(session, kind, value)
    assert packet["protocol"] == protocol
    assert packet["data"]["header"]["type"] == kind
    assert packet["data"]["msg"] == (
        {"mode": "webrtc"} if value is None else {"mode": "webrtc", "cmdValue": value}
    )


@pytest.mark.parametrize(
    "kind,value",
    [("speaker", True), ("resolution", 2), ("unknown", None), ("disconnect", 0)],
)
def test_invalid_controls_do_not_generate_messages(session, kind, value):
    with pytest.raises(ValueError):
        control_message(session, kind, value)


def reply(session, kind, body):
    return json.dumps(
        {
            "data": {
                "header": {"sessionid": session["session_id"], "type": kind},
                "msg": body,
            }
        }
    ).encode()


def test_reply_matching_candidate_cleanup_and_disconnect(session):
    payload = reply(session, "answer", {"mode": "webrtc", "sdp": "dummy-answer"})
    assert receive_event(payload, session["session_id"]) == {
        "type": "answer",
        "sdp": "dummy-answer",
    }
    assert receive_event(payload, "other-session") is None
    payload = reply(
        session, "candidate", {"mode": "webrtc", "candidate": "a=candidate:dummy\r\n"}
    )
    assert receive_event(payload, session["session_id"]) == {
        "type": "candidate",
        "candidate": "candidate:dummy",
    }
    assert receive_event(
        reply(session, "disconnect", {"mode": "webrtc"}), session["session_id"]
    ) == {"type": "disconnect"}
    assert (
        receive_event(reply(session, "unsupported", {}), session["session_id"]) is None
    )


@pytest.mark.parametrize(
    "payload",
    [b"dummy-secret", b"null", b"[]", b"{}", b"\xff", b"x" * (MAX_MESSAGE_BYTES + 1)],
)
def test_malformed_or_oversized_replies_have_safe_errors(session, payload):
    with pytest.raises(ValueError) as error:
        receive_event(payload, session["session_id"])
    assert "dummy-secret" not in str(error.value)


@pytest.mark.parametrize(
    "kind,body",
    [
        ("answer", {"mode": "webrtc"}),
        ("candidate", {"mode": "webrtc", "candidate": []}),
        ("disconnect", {"mode": "wrong"}),
        ("answer", "dummy-secret"),
    ],
)
def test_malformed_matching_reply_is_rejected(session, kind, body):
    with pytest.raises(ValueError):
        receive_event(reply(session, kind, body), session["session_id"])


def test_encoding_limits_and_secret_redaction(session):
    with pytest.raises(ValueError, match="too large"):
        encode_message({"sdp": "x" * MAX_MESSAGE_BYTES})
    with pytest.raises(ValueError, match="Unable to encode"):
        encode_message({"value": float("nan")})
    masked = redact(
        {
            "msid": session["msid"],
            "moto_id": session["moto_id"],
            "publish_topic": session["publish_topic"],
            "subscribe_topic": "/av/u/dummy-msid",
        }
    )
    assert all(value == REDACTED for value in masked.values())


@pytest.mark.parametrize("candidate", ["", "a=", "a=  "])
def test_empty_outgoing_candidates_are_rejected(session, candidate):
    with pytest.raises(ValueError, match="must not be empty"):
        candidate_message(session, candidate)
