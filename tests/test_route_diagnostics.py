"""Selected ICE pair classification, safe output, and bounded diagnostic lifetime."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from tuya_rtsp_bridge.logging import configure_logging
from tuya_rtsp_bridge.media.webrtc import route_diagnostics as routes


def stats(local="host", remote="srflx"):
    return {
        "transport-private-id": {"selected-candidate-pair-id": "pair-private-id"},
        "pair-private-id": {
            "local-candidate-id": "local-private-id",
            "remote-candidate-id": "remote-private-id",
        },
        "local-private-id": {
            "candidate-type": local,
            "protocol": "udp",
            "relay-protocol": "tls" if local == "relay" else None,
            "address": "dummy-private-address",
            "port": 1234,
            "url": "turn://dummy:dummy-password@relay.example.com",
            "username-fragment": "dummy-private-fragment",
        },
        "remote-private-id": {"candidate-type": remote, "protocol": "udp"},
        "unused-relay": {"candidate-type": "relay", "protocol": "tcp"},
        "timestamp": 123,
    }


@pytest.mark.parametrize(
    "local,remote,route",
    [
        ("host", "host", "direct"),
        ("srflx", "prflx", "direct"),
        ("relay", "host", "relay"),
        ("host", "relay", "relay"),
        ("relay", "relay", "relay"),
        ("relay", "dummy-private-type", "relay"),
        ("dummy-private-type", "host", "unknown"),
    ],
)
def test_only_selected_pair_types_determine_route(local, remote, route):
    result = routes.route_from_stats(stats(local, remote))
    assert result["route"] == route
    assert result["local_relay_transport"] == ("tls" if local == "relay" else "unknown")
    assert "private" not in json.dumps(result)


def test_unused_candidate_and_incomplete_reports_never_prove_a_route():
    report = stats()
    del report["transport-private-id"]
    assert routes.route_from_stats(report)["route"] == "unknown"
    report = stats()
    del report["remote-private-id"]
    assert routes.route_from_stats(report)["route"] == "unknown"
    report["local-private-id"]["protocol"] = "dummy-private-protocol"
    assert routes.route_from_stats(report)["local_transport"] == "unknown"
    assert routes.route_from_stats(None)["route"] == "unknown"


def test_monitor_logs_first_route_and_changes_only_without_private_stats(
    monkeypatch, capsys
):
    configure_logging("DEBUG")

    async def scenario():
        replies = [stats(), stats(), stats("relay", "host")]
        calls = 0
        changed = asyncio.Event()

        async def query(peer):
            nonlocal calls
            report = replies[min(calls, len(replies) - 1)]
            calls += 1
            if calls == 3:
                changed.set()
            return routes.route_from_stats(report)

        monkeypatch.setattr(routes, "selected_route", query)
        before = set(asyncio.all_tasks())
        monitor = asyncio.create_task(routes.monitor_route({}, interval=0.001))
        try:
            await asyncio.wait_for(changed.wait(), 1)
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        assert set(asyncio.all_tasks()) == before

    asyncio.run(scenario())
    output = capsys.readouterr().err
    assert "private" not in output and "dummy" not in output
    records = [json.loads(line) for line in output.splitlines()]
    assert [record["fields"]["route"] for record in records] == ["direct", "relay"]
    assert all(record["event"] == "webrtc_route" for record in records)
    assert all(record["level"] == "DEBUG" for record in records)


@pytest.mark.parametrize("mode", ["timeout", "cancel", "error"])
def test_stats_query_timeout_error_and_cancellation_do_not_break_playback(
    monkeypatch, mode
):
    async def scenario():
        started = asyncio.Event()
        interrupted = []
        failure = asyncio.get_running_loop().create_future()

        def promise(callback, data):
            return SimpleNamespace(interrupt=lambda: interrupted.append(True))

        def emit(*args):
            started.set()
            if mode == "error":
                raise RuntimeError("dummy-private-native-error")

        async def invoke(runtime, function):
            function()

        monkeypatch.setattr(routes, "invoke", invoke)
        peer = {
            "runtime": {
                "loop": asyncio.get_running_loop(),
                "Gst": SimpleNamespace(
                    Promise=SimpleNamespace(new_with_change_func=promise)
                ),
            },
            "webrtc": SimpleNamespace(emit=emit),
            "failure": failure,
        }
        task = asyncio.create_task(routes.selected_route(peer, timeout=0.005))
        await asyncio.wait_for(started.wait(), 1)
        if mode == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            assert (await asyncio.wait_for(task, 1))["route"] == "unknown"
        assert not failure.done()
        assert interrupted == [True]

    asyncio.run(scenario())
