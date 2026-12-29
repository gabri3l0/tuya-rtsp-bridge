"""Transport lifecycle uses Paho-shaped stubs and real callback threads, no sockets."""

import asyncio
import json
import ssl
import threading
from types import SimpleNamespace

import paho.mqtt.client as mqtt
import pytest

from tuya_rtsp_bridge.logging import configure_logging
from tuya_rtsp_bridge.signaling import mqtt_transport as transport
from tuya_rtsp_bridge.signaling.messages import (
    MAX_MESSAGE_BYTES,
    control_message,
    new_session,
)
from tuya_rtsp_bridge.signaling.mqtt_config import connection_settings


def settings():
    return connection_settings(
        "broker.example.com", {"msid": "dummy-msid", "password": "dummy-secret"}
    )


def session(device="dummy-device"):
    return new_session(
        "dummy-msid",
        device,
        {"motoId": "dummy-moto", "auth": "dummy-auth", "p2pConfig": {"ices": []}},
    )


def threaded(function, *args):
    errors = []

    def run():
        try:
            function(*args)
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=run)
    worker.start()
    worker.join(timeout=1)
    assert not worker.is_alive()
    assert not errors


def test_mqtt_disconnect_reason_and_expected_cleanup_are_safe(fake, capsys):
    configure_logging("DEBUG")

    async def scenario():
        async with transport.open_mqtt(settings(), timeout=0.2) as state:
            threaded(
                fake.on_disconnect,
                fake,
                None,
                {},
                SimpleNamespace(value=128, private="dummy-private-reason"),
                None,
            )
            assert (
                await asyncio.wait_for(state["failure"], 0.2)
                == "MQTT connection closed."
            )
            assert state["failure_category"] == "mqtt_failure"

    asyncio.run(scenario())
    output = capsys.readouterr().err
    assert "dummy-private" not in output
    records = [json.loads(line) for line in output.splitlines()]
    disconnected = [
        item["fields"] for item in records if item["event"] == "mqtt_disconnected"
    ]
    assert disconnected[0]["reason_code"] == 128
    assert disconnected[0]["shutdown_requested"] is False
    assert disconnected[-1]["shutdown_requested"] is True
    assert sum(item["event"] == "connection_failure" for item in records) == 1


@pytest.fixture
def fake(monkeypatch):
    client = SimpleNamespace(
        starts=0,
        stops=0,
        disconnects=0,
        publishes=[],
        mid=1,
        mode="success",
        conn_failed=False,
        sub_failed=False,
        pub_failed=False,
        sub_code=0,
        pub_code=0,
        start_code=0,
    )

    def connect_async(host, port, **options):
        client.connection = (host, port, options)
        if client.mode == "start_error":
            raise OSError("dummy-secret")

    def loop_start():
        client.starts += 1
        if client.mode == "connect_timeout":
            return client.start_code
        if client.mode == "connect_fail":
            threaded(client.on_connect_fail, client, None)
        else:
            threaded(
                client.on_connect,
                client,
                None,
                {},
                SimpleNamespace(is_failure=client.conn_failed),
                None,
            )
        return client.start_code

    def subscribe(topic, qos):
        client.subscription = (topic, qos)
        if client.mode != "subscribe_timeout":
            threaded(
                client.on_subscribe,
                client,
                None,
                7,
                [SimpleNamespace(is_failure=client.sub_failed)],
                None,
            )
        return client.sub_code, 7

    def publish(topic, payload, qos, retain):
        client.mid += 1
        client.publishes.append((topic, json.loads(payload), qos, retain))
        if client.mode == "publish_error":
            raise OSError("dummy-secret")
        if client.mode != "publish_timeout":
            # ACK before publish returns exercises the Paho callback registration race.
            threaded(
                client.on_publish,
                client,
                None,
                client.mid,
                SimpleNamespace(is_failure=client.pub_failed),
                None,
            )
        return SimpleNamespace(rc=client.pub_code, mid=client.mid)

    def disconnect():
        client.disconnects += 1
        if client.on_disconnect is not None:
            threaded(client.on_disconnect, client, None, {}, None, None)

    def loop_stop():
        client.stops += 1
        assert threading.current_thread() is not threading.main_thread()
        if client.mode == "cleanup_error":
            raise OSError("dummy-secret")
        return 0

    client.connect_async = connect_async
    client.loop_start = loop_start
    client.subscribe = subscribe
    client.publish = publish
    client.disconnect = disconnect
    client.loop_stop = loop_stop

    def create(config, timeout, queue_size):
        assert config == settings() and timeout > 0 and queue_size > 0
        return client

    monkeypatch.setattr(transport, "create_client", create)
    return client


def emit(client, sid, *, kind="answer", body=None, topic=None):
    payload = json.dumps(
        {
            "data": {
                "header": {"type": kind, "sessionid": sid},
                "msg": body or {"mode": "webrtc", "sdp": "dummy-answer"},
            }
        }
    ).encode()
    message = SimpleNamespace(
        topic=topic or settings()["subscribe_topic"], payload=payload
    )
    threaded(client.on_message, client, None, message)


def test_real_paho_configuration_enforces_tls_without_network():
    client = transport.create_client(settings(), 2, 8)
    assert client.transport == "websockets"
    assert client.callback_api_version == mqtt.CallbackAPIVersion.VERSION2
    assert not client.is_connected()
    # These Paho internals are inspected only to verify actual TLS configuration.
    assert client._ssl_context.verify_mode == ssl.CERT_REQUIRED
    assert client._ssl_context.check_hostname
    assert client._websocket_path == "/mqtt"
    assert client.connect_timeout == 2
    assert client._reconnect_on_failure is False


def test_subscribed_lifecycle_publish_and_routing(fake):
    async def scenario():
        first, second = session(), session("second")
        async with transport.open_mqtt(settings(), timeout=0.2) as state:
            assert fake.subscription == ("/av/u/dummy-msid", 1)
            transport.add_session(state, first)
            transport.add_session(state, second)
            await transport.publish_message(
                state, first["session_id"], control_message(first, "disconnect")
            )
            assert fake.publishes[0][0] == first["publish_topic"]
            assert fake.publishes[0][2:] == (1, False)
            emit(fake, "unknown-session")
            emit(fake, first["session_id"], topic="/wrong/topic")
            emit(fake, second["session_id"])
            emit(
                fake,
                first["session_id"],
                kind="candidate",
                body={"mode": "webrtc", "candidate": "a=candidate:dummy\r"},
            )
            assert await transport.next_event(
                state, first["session_id"], timeout=0.2
            ) == {"type": "candidate", "candidate": "candidate:dummy"}
            assert await transport.next_event(
                state, second["session_id"], timeout=0.2
            ) == {"type": "answer", "sdp": "dummy-answer"}
            assert not state["publishes"]
        assert state["closed"] and not state["sessions"]
        assert fake.disconnects == 1 and fake.stops == 1
        assert fake.on_message is None

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "mode", ["connect_timeout", "subscribe_timeout", "connect_fail", "start_error"]
)
def test_open_failure_cleans_up_and_hides_exception_details(fake, mode):
    fake.mode = mode

    async def scenario():
        with pytest.raises(RuntimeError) as error:
            async with transport.open_mqtt(settings(), timeout=0.01):
                pytest.fail("Transport cannot be ready before successful SUBACK")
        assert "dummy-secret" not in str(error.value)
        assert fake.disconnects == 1 and fake.stops == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("field", ["conn_failed", "sub_failed"])
def test_connection_and_subscription_rejection(fake, field):
    setattr(fake, field, True)

    async def scenario():
        with pytest.raises(RuntimeError, match="rejected"):
            async with transport.open_mqtt(settings(), timeout=0.1):
                pytest.fail("Rejected connection cannot become ready")
        assert fake.stops == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("field", ["sub_code", "start_code"])
def test_immediate_network_loop_or_subscribe_error(fake, field):
    setattr(fake, field, 1)

    async def scenario():
        with pytest.raises(RuntimeError):
            async with transport.open_mqtt(settings(), timeout=0.1):
                pytest.fail("Immediate failure must close transport")
        assert fake.stops == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "mode,code,failed",
    [
        ("publish_timeout", 0, False),
        ("publish_error", 0, False),
        ("success", 4, False),
        ("success", 0, True),
    ],
)
def test_publish_failure_has_bounded_wait_and_removes_pending_future(
    fake, mode, code, failed
):
    async def scenario():
        camera = session()
        async with transport.open_mqtt(settings(), timeout=0.01) as state:
            transport.add_session(state, camera)
            fake.mode, fake.pub_code, fake.pub_failed = mode, code, failed
            with pytest.raises(RuntimeError) as error:
                await transport.publish_message(
                    state, camera["session_id"], control_message(camera, "disconnect")
                )
            assert "dummy-secret" not in str(error.value)
            assert not state["publishes"]
            if mode == "publish_timeout":
                assert state["failure_category"] == "mqtt_timeout"

    asyncio.run(scenario())


def test_disconnect_wakes_event_waiter(fake):
    async def scenario():
        camera = session()
        async with transport.open_mqtt(settings(), timeout=0.1) as state:
            transport.add_session(state, camera)
            waiting = asyncio.create_task(
                transport.next_event(state, camera["session_id"])
            )
            await asyncio.sleep(0)
            threaded(fake.on_disconnect, fake, None, {}, None, None)
            with pytest.raises(RuntimeError, match="connection closed"):
                await asyncio.wait_for(waiting, 0.2)

    asyncio.run(scenario())


@pytest.mark.parametrize("callback_overflow", [False, True])
def test_queue_overflow_fails_transport_instead_of_dropping_signaling(
    fake, callback_overflow
):
    async def scenario():
        camera = session()
        async with transport.open_mqtt(settings(), timeout=0.1, queue_size=1) as state:
            transport.add_session(state, camera)
            emit(fake, camera["session_id"])
            if not callback_overflow:
                await asyncio.sleep(0)  # Deliver first reply to fill the camera queue.
            emit(fake, camera["session_id"])
            await asyncio.sleep(0)
            with pytest.raises(RuntimeError, match="queue overflowed"):
                await transport.next_event(state, camera["session_id"], timeout=0.1)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "payload", [b"not-json-dummy-secret", b"x" * (MAX_MESSAGE_BYTES + 1)]
)
def test_invalid_callback_payload_fails_safely(fake, payload):
    async def scenario():
        camera = session()
        async with transport.open_mqtt(settings(), timeout=0.1) as state:
            transport.add_session(state, camera)
            threaded(
                fake.on_message,
                fake,
                None,
                SimpleNamespace(topic=settings()["subscribe_topic"], payload=payload),
            )
            with pytest.raises(RuntimeError) as error:
                await transport.next_event(state, camera["session_id"], timeout=0.1)
            assert "dummy-secret" not in str(error.value)

    asyncio.run(scenario())


def test_remove_session_wakes_waiter_and_event_wait_can_be_cancelled(fake):
    async def scenario():
        camera = session()
        async with transport.open_mqtt(settings(), timeout=0.1) as state:
            transport.add_session(state, camera)
            waiting = asyncio.create_task(
                transport.next_event(state, camera["session_id"])
            )
            await asyncio.sleep(0)
            transport.remove_session(state, camera["session_id"])
            with pytest.raises(RuntimeError, match="removed"):
                await asyncio.wait_for(waiting, 0.2)
            transport.add_session(state, camera)
            waiting = asyncio.create_task(
                transport.next_event(state, camera["session_id"])
            )
            await asyncio.sleep(0)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            assert not state["sessions"][camera["session_id"]]["receiving"]

    asyncio.run(scenario())


def test_context_cancellation_disconnects_and_joins(fake):
    async def scenario():
        entered = asyncio.Event()

        async def owner():
            async with transport.open_mqtt(settings(), timeout=0.1):
                entered.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(owner())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert fake.disconnects == 1 and fake.stops == 1

    asyncio.run(scenario())


def test_registration_validation_event_timeout_and_single_consumer(fake):
    async def scenario():
        camera = session()
        async with transport.open_mqtt(settings(), timeout=0.1, queue_size=1) as state:
            wrong = {**camera, "msid": "different-account"}
            with pytest.raises(ValueError, match="another broker"):
                transport.add_session(state, wrong)
            transport.add_session(state, camera)
            with pytest.raises(ValueError, match="already registered"):
                transport.add_session(state, camera)
            with pytest.raises(RuntimeError, match="limit"):
                transport.add_session(state, session("second"))
            with pytest.raises(ValueError, match="does not match"):
                await transport.publish_message(
                    state,
                    camera["session_id"],
                    control_message(session("other"), "disconnect"),
                )
            with pytest.raises(RuntimeError, match="timed out"):
                await transport.next_event(state, camera["session_id"], timeout=0.001)
            task = asyncio.create_task(
                transport.next_event(state, camera["session_id"])
            )
            await asyncio.sleep(0)
            with pytest.raises(RuntimeError, match="already has an event consumer"):
                await transport.next_event(state, camera["session_id"])
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(scenario())


def test_camera_event_timeout_is_not_a_transport_failure(fake):
    async def scenario():
        camera = session()
        async with transport.open_mqtt(settings(), timeout=0.1) as state:
            transport.add_session(state, camera)
            with pytest.raises(RuntimeError, match="timed out"):
                await transport.next_event(state, camera["session_id"], timeout=0.001)
            assert "failure_category" not in state
            assert not state["failure"].done()
            emit(fake, camera["session_id"])
            assert await transport.next_event(
                state, camera["session_id"], timeout=0.1
            ) == {"type": "answer", "sdp": "dummy-answer"}

    asyncio.run(scenario())


def test_connection_timeout_still_records_transport_timeout(fake):
    fake.mode = "connect_timeout"
    diagnostics = {}

    async def scenario():
        with pytest.raises(RuntimeError, match="timed out"):
            async with transport.open_mqtt(
                settings(), timeout=0.01, diagnostics=diagnostics
            ):
                pytest.fail("No CONNACK should be received")

    asyncio.run(scenario())
    assert diagnostics["transport"]["failure_category"] == "mqtt_timeout"


def test_cleanup_error_is_safe(fake):
    async def scenario():
        with pytest.raises(RuntimeError, match="cleanup failed") as error:
            async with transport.open_mqtt(settings(), timeout=0.1):
                fake.mode = "cleanup_error"
        assert "dummy-secret" not in str(error.value)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "timeout,queue_size", [(0, 1), (float("nan"), 1), (float("inf"), 1), (1, 0)]
)
def test_invalid_limits_are_rejected_before_client_creation(fake, timeout, queue_size):
    async def scenario():
        with pytest.raises(ValueError):
            async with transport.open_mqtt(
                settings(), timeout=timeout, queue_size=queue_size
            ):
                pytest.fail("Invalid limits")
        assert fake.starts == 0

    asyncio.run(scenario())


def test_publish_cancellation_removes_waiter_and_ignores_late_ack(fake):
    async def scenario():
        camera = session()
        async with transport.open_mqtt(settings(), timeout=0.1) as state:
            transport.add_session(state, camera)
            fake.mode = "publish_timeout"
            task = asyncio.create_task(
                transport.publish_message(
                    state, camera["session_id"], control_message(camera, "disconnect")
                )
            )
            await asyncio.sleep(0)
            assert state["publishes"]
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not state["publishes"]
            threaded(
                fake.on_publish,
                fake,
                None,
                fake.mid,
                SimpleNamespace(is_failure=False),
                None,
            )
            await asyncio.sleep(0)

    asyncio.run(scenario())


def test_pending_publish_limit(fake):
    async def scenario():
        camera = session()
        async with transport.open_mqtt(settings(), timeout=0.1, queue_size=1) as state:
            transport.add_session(state, camera)
            fake.mode = "publish_timeout"
            task = asyncio.create_task(
                transport.publish_message(
                    state, camera["session_id"], control_message(camera, "disconnect")
                )
            )
            await asyncio.sleep(0)
            with pytest.raises(RuntimeError, match="pending publish limit"):
                await transport.publish_message(
                    state, camera["session_id"], control_message(camera, "disconnect")
                )
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(scenario())


def test_cancellation_during_connect_wait_cleans_up(fake):
    fake.mode = "connect_timeout"

    async def scenario():
        async def owner():
            async with transport.open_mqtt(settings(), timeout=0.1):
                pytest.fail("No CONNACK should be received")

        task = asyncio.create_task(owner())
        await asyncio.sleep(0)
        assert fake.starts == 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert fake.disconnects == 1 and fake.stops == 1

    asyncio.run(scenario())


def test_cleanup_timeout_is_reported_without_blocking_asyncio(fake):
    release = threading.Event()
    stopped = threading.Event()

    def blocked_stop():
        release.wait(3)
        stopped.set()

    fake.loop_stop = blocked_stop

    async def scenario():
        try:
            with pytest.raises(RuntimeError, match="cleanup timed out"):
                async with transport.open_mqtt(settings(), timeout=0.01):
                    pass
        finally:
            release.set()
        # Give the daemon helper a chance to return without an orphaned test thread.
        await asyncio.to_thread(stopped.wait, 1)
        assert stopped.is_set()

    asyncio.run(scenario())


def test_event_budget_is_shared_across_camera_sessions(fake):
    async def scenario():
        first, second = session(), session("second")
        async with transport.open_mqtt(settings(), timeout=0.1, queue_size=2) as state:
            transport.add_session(state, first)
            transport.add_session(state, second)
            emit(fake, first["session_id"])
            await asyncio.sleep(0)
            emit(fake, second["session_id"])
            await asyncio.sleep(0)
            emit(fake, second["session_id"])
            await asyncio.sleep(0)
            assert (
                sum(item["queue"].qsize() for item in state["sessions"].values()) == 2
            )
            with pytest.raises(RuntimeError, match="queue overflowed"):
                await transport.next_event(state, first["session_id"], timeout=0.1)

    asyncio.run(scenario())
