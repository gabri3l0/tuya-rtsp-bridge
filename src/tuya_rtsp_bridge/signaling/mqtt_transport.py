"""Paho WSS transport with asyncio handoff and explicit bounded lifetimes."""

import asyncio
import json
import logging
import math
import ssl
import threading
import time
from contextlib import asynccontextmanager

import paho.mqtt.client as mqtt

from tuya_rtsp_bridge.logging import log_event, record_failure
from tuya_rtsp_bridge.signaling.messages import (
    MAX_MESSAGE_BYTES,
    encode_message,
    receive_event,
)


def create_client(settings: dict, timeout: float, queue_size: int):
    """Configure Paho without opening a socket or enabling protocol logs."""
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=settings["client_id"],
        clean_session=True,
        protocol=mqtt.MQTTv311,
        transport="websockets",
        reconnect_on_failure=False,
    )
    client.username_pw_set(settings["username"], settings["password"])
    client.ws_set_options(path="/mqtt")
    client.tls_set_context(ssl.create_default_context())
    client.connect_timeout = timeout
    client.max_queued_messages_set(queue_size)
    client.max_inflight_messages_set(min(queue_size, 20))
    return client


def _fail(state: dict, message: str) -> None:
    if not state["failure"].done():
        category = (
            "mqtt_queue_overflow" if "queue overflowed" in message else "mqtt_failure"
        )
        record_failure(state, category)
        state["failure"].set_result(message)


async def _wait(
    state: dict, awaitable, timeout: float, operation: str, *, record_timeout=True
):
    task = asyncio.ensure_future(awaitable)
    try:
        done, _ = await asyncio.wait(
            (task, state["failure"]),
            timeout=timeout,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if state["failure"].done():
            raise RuntimeError(state["failure"].result())
        if task not in done:
            if record_timeout:
                record_failure(state, "mqtt_timeout")
            raise RuntimeError(f"MQTT {operation} timed out.")
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def _deliver(state: dict, payload: bytes) -> None:
    if state["closed"] or state["failure"].done():
        return
    try:
        packet = json.loads(payload)
        session_id = packet["data"]["header"]["sessionid"]
        if not isinstance(session_id, str) or session_id not in state["sessions"]:
            return
        event = receive_event(payload, session_id)
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        _fail(state, "MQTT received an invalid signaling reply.")
        return
    if event is not None:
        queued = sum(session["queue"].qsize() for session in state["sessions"].values())
        if queued >= state["queue_size"]:
            _fail(state, "MQTT camera event queue overflowed.")
            return
        queue = state["sessions"][session_id]["queue"]
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            _fail(state, "MQTT camera event queue overflowed.")


def _callbacks(state: dict) -> None:
    loop, client = state["loop"], state["client"]
    slots = threading.BoundedSemaphore(state["queue_size"])
    overflowed = threading.Event()

    def schedule(function, *args):
        if not loop.is_closed():
            try:
                loop.call_soon_threadsafe(function, *args)
            except RuntimeError:
                pass  # The owning event loop has already closed.

    def connection_event(name, reason=None):
        now = time.monotonic()
        code = getattr(reason, "value", None)
        log_event(
            logging.DEBUG,
            name,
            reason_code=code if type(code) is int else None,
            shutdown_requested=state["closed"]
            or state.get("shutdown_requested", False),
            elapsed_ms=round((now - state.get("started", now)) * 1000),
        )

    def disconnected(reason):
        connection_event("mqtt_disconnected", reason)
        _fail(state, "MQTT connection closed.")

    def connected(failed, reason=None):
        connection_event("mqtt_connected", reason)
        if state["closed"] or state["failure"].done():
            return
        if failed:
            record_failure(state, "mqtt_rejected")
            _fail(state, "MQTT broker rejected the connection.")
            return
        try:
            code, mid = client.subscribe(state["settings"]["subscribe_topic"], qos=1)
            if code != mqtt.MQTT_ERR_SUCCESS:
                _fail(state, "MQTT subscription could not be sent.")
            else:
                state["subscribe_mid"] = mid
        except Exception:
            _fail(state, "MQTT subscription could not be sent.")

    def subscribed(mid, failed):
        if state["closed"] or mid != state.get("subscribe_mid"):
            return
        if failed:
            record_failure(state, "mqtt_rejected")
            _fail(state, "MQTT broker rejected the subscription.")
        elif not state["ready"].done():
            state["ready"].set_result(None)

    def published(mid, failed):
        pending = state["publishes"].get(mid)
        if pending is not None and not pending.done():
            if failed:
                _fail(state, "MQTT broker rejected a publish.")
            else:
                pending.set_result(None)

    def delivered(payload):
        try:
            _deliver(state, payload)
        finally:
            slots.release()

    def message_callback(_client, _userdata, message):
        if message.topic != state["settings"]["subscribe_topic"]:
            return
        if len(message.payload) > MAX_MESSAGE_BYTES:
            if not overflowed.is_set():
                overflowed.set()
                schedule(_fail, state, "MQTT signaling reply is too large.")
            return
        if not slots.acquire(blocking=False):
            if not overflowed.is_set():
                overflowed.set()
                schedule(_fail, state, "MQTT callback queue overflowed.")
            return
        if loop.is_closed():
            slots.release()
        else:
            schedule(delivered, bytes(message.payload))

    client.on_connect = lambda _c, _u, _f, reason, _p: schedule(
        connected, reason.is_failure, reason
    )
    client.on_connect_fail = lambda _c, _u: schedule(
        _fail, state, "MQTT connection failed."
    )
    client.on_subscribe = lambda _c, _u, mid, reasons, _p: schedule(
        subscribed, mid, not reasons or any(reason.is_failure for reason in reasons)
    )
    client.on_publish = lambda _c, _u, mid, reason, _p: schedule(
        published, mid, reason.is_failure
    )
    client.on_disconnect = lambda _c, _u, _f, _r, _p: schedule(disconnected, _r)
    client.on_message = message_callback


async def _stop_client(client, timeout: float) -> None:
    """Bound Paho's blocking join without trapping asyncio's executor at exit."""
    loop = asyncio.get_running_loop()
    stopped = loop.create_future()

    def finished(failed):
        if not stopped.done():
            stopped.set_result(failed)

    def stop():
        failed = False
        try:
            client.loop_stop()
        except Exception:
            failed = True
        try:
            loop.call_soon_threadsafe(finished, failed)
        except RuntimeError:
            pass

    threading.Thread(target=stop, name="tuya-mqtt-cleanup", daemon=True).start()
    try:
        failed = await asyncio.wait_for(stopped, timeout + 1)
    except TimeoutError:
        raise RuntimeError("MQTT network thread cleanup timed out.") from None
    if failed:
        raise RuntimeError("MQTT network thread cleanup failed.")


@asynccontextmanager
async def open_mqtt(
    settings: dict,
    *,
    timeout: float = 10,
    queue_size: int = 64,
    diagnostics: dict | None = None,
):
    """Yield a subscribed transport; always disconnect and join the Paho loop."""
    if (
        not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
        or type(queue_size) is not int
        or queue_size <= 0
    ):
        raise ValueError("MQTT timeout and queue size must be positive.")
    loop = asyncio.get_running_loop()
    client = create_client(settings, timeout, queue_size)
    state = {
        "client": client,
        "loop": loop,
        "settings": dict(settings),
        "timeout": timeout,
        "queue_size": queue_size,
        "sessions": {},
        "publishes": {},
        "ready": loop.create_future(),
        "failure": loop.create_future(),
        "closed": False,
        "started": time.monotonic(),
    }
    if diagnostics is not None:
        diagnostics["transport"] = state
    _callbacks(state)
    try:
        try:
            client.connect_async(settings["host"], settings["port"], keepalive=60)
            if client.loop_start() != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError("MQTT network loop could not start.")
        except Exception:
            record_failure(state, "mqtt_failure")
            raise RuntimeError("MQTT connection could not start.") from None
        await _wait(state, state["ready"], timeout, "connection/subscription")
        yield state
    finally:
        state["closed"] = True
        _fail(state, "MQTT transport is closed.")
        try:
            client.disconnect()
        except Exception:
            pass
        try:
            await _stop_client(client, timeout)
        except BaseException:
            state["cleanup_failed"] = True
            raise
        finally:
            for name in (
                "on_connect",
                "on_connect_fail",
                "on_subscribe",
                "on_publish",
                "on_disconnect",
                "on_message",
            ):
                setattr(client, name, None)
            state["sessions"].clear()


def add_session(state: dict, session: dict) -> None:
    """Register before sending an offer so early replies have a bounded queue."""
    if state["closed"] or state["failure"].done():
        raise RuntimeError("MQTT transport is unavailable.")
    if session.get("msid") != state["settings"]["username"].removeprefix("web_"):
        raise ValueError("MQTT camera session belongs to another broker identity.")
    sid = session["session_id"]
    if sid in state["sessions"]:
        raise ValueError("MQTT camera session is already registered.")
    if len(state["sessions"]) >= state["queue_size"]:
        raise RuntimeError("MQTT camera session limit reached.")
    state["sessions"][sid] = {
        "topic": session["publish_topic"],
        "queue": asyncio.Queue(maxsize=state["queue_size"]),
        "receiving": False,
    }


def remove_session(state: dict, session_id: str) -> None:
    session = state["sessions"].pop(session_id, None)
    if session is not None:
        queue = session["queue"]
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(None)  # Wake the single event consumer if one is waiting.


async def publish_message(state: dict, session_id: str, message: dict) -> None:
    """Send QoS 1, non-retained; wait for PUBACK without blocking asyncio."""
    if state["closed"] or state["failure"].done():
        raise RuntimeError("MQTT transport is unavailable.")
    session = state["sessions"].get(session_id)
    if session is None:
        raise ValueError("MQTT camera session is not registered.")
    try:
        selected_id = message["data"]["header"]["sessionid"]
    except (KeyError, TypeError):
        raise ValueError("MQTT message header is invalid.") from None
    if selected_id != session_id:
        raise ValueError("MQTT message does not match the selected session.")
    if len(state["publishes"]) >= state["queue_size"]:
        raise RuntimeError("MQTT pending publish limit reached.")
    payload = encode_message(message)
    try:
        info = state["client"].publish(session["topic"], payload, qos=1, retain=False)
    except Exception:
        raise RuntimeError("MQTT publish could not be sent.") from None
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        raise RuntimeError("MQTT publish could not be sent.")
    future = state["loop"].create_future()
    state["publishes"][info.mid] = future
    try:
        await _wait(state, future, state["timeout"], "publish acknowledgement")
    finally:
        state["publishes"].pop(info.mid, None)


async def next_event(state: dict, session_id: str, *, timeout: float = 30) -> dict:
    session = state["sessions"].get(session_id)
    if session is None:
        raise ValueError("MQTT camera session is not registered.")
    if (
        not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError("MQTT event timeout must be positive and finite.")
    if session["receiving"]:
        raise RuntimeError("MQTT camera session already has an event consumer.")
    session["receiving"] = True
    try:
        # A silent camera is normal between signaling messages, so its timeout
        # must not become a transport failure for later classification.
        event = await _wait(
            state,
            session["queue"].get(),
            timeout,
            "camera event",
            record_timeout=False,
        )
        if event is None:
            raise RuntimeError("MQTT camera session was removed.")
        return event
    finally:
        session["receiving"] = False
