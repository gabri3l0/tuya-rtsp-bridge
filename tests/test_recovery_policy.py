"""Recovery decisions are explicit, bounded and independent of error text."""

import asyncio

import httpx
import pytest

from tuya_rtsp_bridge.cloud.tuya_http import (
    TuyaRequestError,
    create_client,
    get_app_info,
)
from tuya_rtsp_bridge.media.webrtc.webrtc_peer import _emit_event
from tuya_rtsp_bridge.streaming import recovery


@pytest.mark.parametrize(
    "status,retryable",
    [
        (401, False),
        (403, False),
        (404, False),
        (408, True),
        (429, True),
        (500, True),
        (503, True),
    ],
)
def test_http_retry_policy_does_not_depend_on_response_text(status, retryable):
    async def scenario():
        async with create_client(
            "us-west",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(status, text="dummy-private")
            ),
        ) as client:
            with pytest.raises(TuyaRequestError) as error:
                await get_app_info(client)
            assert error.value.retryable is retryable
            assert "dummy-private" not in str(error.value)

    asyncio.run(scenario())


def test_application_rejection_is_fatal_without_claiming_expired_login():
    async def scenario():
        async with create_client(
            "us-west",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, json={"success": False, "errorMsg": "dummy-private"}
                )
            ),
        ) as client:
            with pytest.raises(TuyaRequestError) as error:
                await get_app_info(client)
            assert not error.value.retryable
            assert error.value.category == "access_rejected"

    asyncio.run(scenario())


def test_backoff_cap_and_cleanup_failure_overrides_recoverable_origin(monkeypatch):
    monkeypatch.setattr(recovery.random, "uniform", lambda a, b: 1)
    assert [recovery.retry_delay(n) for n in range(1, 9)] == [
        1,
        2,
        4,
        8,
        16,
        30,
        30,
        30,
    ]
    progress = {
        "stage": "media_receive",
        "peer": {"failure_category": "dtls_closed", "failure_at": 1},
    }
    assert recovery.classify_failure(progress, RuntimeError())["retryable"]
    progress["peer"]["cleanup_failed"] = True
    assert recovery.classify_failure(progress, RuntimeError()) == {
        "category": "cleanup_failure",
        "retryable": False,
    }


@pytest.mark.parametrize("category", ["callback_queue_overflow", "peer_queue_overflow"])
def test_local_webrtc_queue_overflow_is_recoverable(category):
    progress = {
        "stage": "media_receive",
        "peer": {"failure_category": category, "failure_at": 1},
    }
    assert recovery.classify_failure(
        progress, RuntimeError("WebRTC media connection failed.")
    ) == {"category": category, "retryable": True}


@pytest.mark.parametrize("state", ["closed", "failed"])
def test_dtls_failure_wakes_media_without_waiting_for_ice(state):
    async def scenario():
        peer = {
            "closed": False,
            "events": asyncio.Queue(maxsize=1),
            "failure": asyncio.get_running_loop().create_future(),
        }
        _emit_event(peer, {"type": "dtls-state", "state": state})
        assert peer["failure"].done()
        assert peer["failure_category"] == "dtls_" + state
        assert peer["events"].empty()
        other = {
            "closed": False,
            "shutdown_requested": True,
            "events": asyncio.Queue(),
            "failure": asyncio.get_running_loop().create_future(),
        }
        _emit_event(other, {"type": "dtls-state", "state": state})
        assert not other["failure"].done()

    asyncio.run(scenario())


def test_rtsp_failure_interrupts_backoff_and_cleans_pending_operation():
    async def scenario():
        before = set(asyncio.all_tasks())
        started = asyncio.Event()
        finished = []
        rtsp = {"failure": asyncio.get_running_loop().create_future()}

        async def operation():
            try:
                started.set()
                await asyncio.Future()
            finally:
                finished.append(True)

        task = asyncio.create_task(recovery.while_rtsp_available(operation(), rtsp))
        await started.wait()
        rtsp["failure"].set_result("RTSP failed")
        with pytest.raises(RuntimeError, match="RTSP server"):
            await task
        assert finished == [True]
        assert set(asyncio.all_tasks()) == before

    asyncio.run(scenario())
