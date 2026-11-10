"""Selected ICE route metadata only; never serialize a native stats report."""

import asyncio
import logging
import math
import time

from tuya_rtsp_bridge.logging import log_event
from tuya_rtsp_bridge.runtime.gst_runtime import invoke


def _field(structure, name):
    if isinstance(structure, dict):
        return structure.get(name)
    if hasattr(structure, "has_field") and structure.has_field(name):
        return structure.get_value(name)
    return None


def _allowed(value, choices):
    return value if isinstance(value, str) and value in choices else "unknown"


def _number(value):
    if type(value) is int:
        return value if 0 <= value <= 2**64 - 1 else None
    if type(value) is float and math.isfinite(value) and 0 <= value <= 2**64 - 1:
        return value
    return None


def health_from_stats(report) -> dict:
    """Missing native counters stay unknown, never inferred as zero or failure."""
    counters = (
        "bytes-sent",
        "bytes-received",
        "packets-sent",
        "packets-received",
        "requests-sent",
        "requests-received",
        "responses-sent",
        "responses-received",
        "consent-requests-sent",
        "current-round-trip-time",
    )
    result = {name.replace("-", "_"): None for name in counters}
    result.update(
        stats_available=report is not None,
        selected_pair_available=False,
        dtls_state="unknown",
        data_channels_opened=None,
        data_channels_closed=None,
    )
    if report is None:
        return result
    names = (
        list(report)
        if isinstance(report, dict)
        else [report.nth_field_name(index) for index in range(report.n_fields())]
    )
    for name in names:
        entry = _field(report, name)
        if not isinstance(entry, dict) and not hasattr(entry, "has_field"):
            continue
        for key in ("data-channels-opened", "data-channels-closed"):
            value = _number(_field(entry, key))
            if value is not None:
                result[key.replace("-", "_")] = value
        identifier = _field(entry, "selected-candidate-pair-id")
        if not isinstance(identifier, str):
            continue
        state = _field(entry, "dtls-state")
        result["dtls_state"] = _allowed(
            getattr(state, "value_nick", state),
            {"new", "closed", "failed", "connecting", "connected"},
        )
        pair = _field(report, identifier)
        if pair is not None:
            result["selected_pair_available"] = True
            for key in counters:
                result[key.replace("-", "_")] = _number(_field(pair, key))
    return result


def route_from_stats(report) -> dict:
    """Resolve only transport-selected pairs; unused relay candidates prove nothing."""
    result = {
        "route": "unknown",
        "local_candidate_type": "unknown",
        "remote_candidate_type": "unknown",
        "local_transport": "unknown",
        "remote_transport": "unknown",
        "local_relay_transport": "unknown",
    }
    if report is None:
        return result
    names = (
        list(report)
        if isinstance(report, dict)
        else [report.nth_field_name(index) for index in range(report.n_fields())]
    )
    for name in names:
        transport = _field(report, name)
        # Top-level stats fields can also contain scalars.
        if not isinstance(transport, dict) and not hasattr(transport, "has_field"):
            continue
        pair_id = _field(transport, "selected-candidate-pair-id")
        if not isinstance(pair_id, str):
            continue
        pair = _field(report, pair_id)
        if pair is None:
            continue
        for side in ("local", "remote"):
            identifier = _field(pair, side + "-candidate-id")
            candidate = (
                _field(report, identifier) if isinstance(identifier, str) else None
            )
            result[side + "_candidate_type"] = _allowed(
                _field(candidate, "candidate-type"), {"host", "srflx", "prflx", "relay"}
            )
            result[side + "_transport"] = _allowed(
                _field(candidate, "protocol"), {"udp", "tcp"}
            )
            if side == "local":
                result["local_relay_transport"] = _allowed(
                    _field(candidate, "relay-protocol"), {"udp", "tcp", "tls"}
                )
        types = (result["local_candidate_type"], result["remote_candidate_type"])
        if "relay" in types:
            result["route"] = "relay"
        elif "unknown" not in types:
            result["route"] = "direct"
        return result  # The bridge uses one bundled ICE transport.
    return result


async def selected_route(peer: dict, *, timeout: float = 1) -> dict:
    """Bound a stats query without making missing statistics a playback failure."""
    unknown = route_from_stats(None)
    peer["connectivity_snapshot"] = health_from_stats(None)
    if "runtime" not in peer or peer.get("closed") or peer.get("shutdown_requested"):
        return unknown
    runtime = peer["runtime"]
    future = runtime["loop"].create_future()
    promises = []

    def complete(result, health):
        if not future.done():
            peer["connectivity_snapshot"] = health
            future.set_result(result)

    def changed(promise, *_):
        try:
            report = (
                promise.get_reply()
                if promise.wait() == runtime["Gst"].PromiseResult.REPLIED
                else None
            )
            result, health = route_from_stats(report), health_from_stats(report)
        except Exception:
            result, health = unknown, health_from_stats(None)
        if not runtime["loop"].is_closed():
            try:
                runtime["loop"].call_soon_threadsafe(complete, result, health)
            except RuntimeError:
                pass  # Shutdown may race a late native promise completion.

    def start():
        promise = runtime["Gst"].Promise.new_with_change_func(changed, None)
        promises.append(promise)
        peer["webrtc"].emit("get-stats", None, promise)

    try:
        async with asyncio.timeout(timeout):
            await invoke(runtime, start)
            return await future
    except Exception:
        return unknown
    finally:
        if not future.done():
            future.cancel()
        if promises and future.cancelled():
            promises[0].interrupt()


async def monitor_route(peer: dict, *, interval: float = 10) -> None:
    """Sample health every interval; emit route metadata only when it changes."""
    previous = None
    while True:
        fields = await selected_route(peer)
        now = time.monotonic()
        health = peer.get("connectivity_snapshot")
        if health is not None:
            log_event(
                logging.DEBUG,
                "webrtc_connectivity_summary",
                attempt=peer.get("attempt"),
                elapsed_ms=round((now - peer.get("started", now)) * 1000),
                **health,
            )
        if fields != previous:
            log_event(
                logging.DEBUG,
                "webrtc_route",
                attempt=peer.get("attempt"),
                elapsed_ms=round((now - peer.get("started", now)) * 1000),
                **fields,
            )
            previous = fields
        await asyncio.sleep(interval)
