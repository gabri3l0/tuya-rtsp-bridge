"""Bootstrap one explicitly selected saved camera into foreground RTSP."""

import asyncio
import ipaddress
import logging
import time
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from tuya_rtsp_bridge.auth.sessions import validate_session_identity
from tuya_rtsp_bridge.cameras.camera_config import get_webrtc_config
from tuya_rtsp_bridge.cameras.camera_paths import valid_path
from tuya_rtsp_bridge.cloud.tuya_http import (
    TuyaRequestError,
    create_client,
    get_app_info,
)
from tuya_rtsp_bridge.data import storage
from tuya_rtsp_bridge.logging import log_event
from tuya_rtsp_bridge.media.formats import select_media
from tuya_rtsp_bridge.media.rtp import next_packets
from tuya_rtsp_bridge.media.webrtc.webrtc_signaling import signaled_peer
from tuya_rtsp_bridge.signaling.messages import new_session
from tuya_rtsp_bridge.signaling.mqtt_config import connection_settings, get_mqtt_config
from tuya_rtsp_bridge.signaling.mqtt_transport import open_mqtt
from tuya_rtsp_bridge.streaming import recovery
from tuya_rtsp_bridge.streaming.rtsp_server import (
    begin_upstream,
    open_rtsp,
    push_packets,
    validate_formats,
)
from tuya_rtsp_bridge.streaming.stream_diagnostics import (
    new_traffic,
    packet_received,
    periodic_summary,
    terminal_summary,
)


def select_camera(directory: Path, selector: str | None, user: str | None) -> dict:
    cameras = storage.get_camera_registry(directory)["cameras"]
    if user:
        cameras = [camera for camera in cameras if camera["userKey"] == user]
    if selector:
        matched = [
            camera
            for camera in cameras
            if selector in (camera["deviceId"], camera.get("rtspPath"))
        ]
        cameras = matched or [
            camera for camera in cameras if selector == camera.get("deviceName")
        ]
    if not cameras:
        raise ValueError("No matching cached camera. Run cameras refresh first.")
    if len(cameras) != 1:
        raise ValueError(
            "Choose a camera ID/path and --user when multiple accounts match."
        )
    if not valid_path(cameras[0].get("rtspPath")):
        raise ValueError("Camera path is missing or unsafe. Run cameras refresh first.")
    return cameras[0]


def select_account(directory: Path, camera: dict) -> dict:
    """Validate the cached account without modifying its saved session."""
    account = next(
        (
            account
            for account in storage.list_users(directory)
            if account["userKey"] == camera["userKey"]
        ),
        None,
    )
    if account is None:
        raise ValueError("Camera account is missing. Use auth add and cameras refresh.")
    data = account["sessionData"]
    validate_session_identity(account["email"], data)
    domain = data["loginResult"].get("domain")
    if not isinstance(domain, dict):
        raise ValueError("Saved session has no broker domain. Run auth refresh.")
    return account


async def prepare_upstream(
    account: dict, camera: dict, *, resolution: str, attempt: int
) -> dict:
    """Fetch one attempt's transient credentials/config; never log the result."""
    data = account["sessionData"]
    domain = data["loginResult"]["domain"]
    async with create_client(account["region"], data) as http:
        await get_app_info(http)
        credentials = await get_mqtt_config(http, attempt=attempt)
        config = await get_webrtc_config(http, camera["deviceId"], attempt=attempt)
    formats = select_media(config["skill"], resolution)
    if not formats["hevc"]:
        raise ValueError(
            "Standard H264 WebRTC reception is not ready yet. Select an HEVC stream."
        )
    return {
        "attempt": attempt,
        "formats": formats,
        "settings": connection_settings(domain.get("mobileMqttsUrl"), credentials),
        "session": new_session(credentials["msid"], camera["deviceId"], config),
    }


def stream_progress(attempt: int) -> dict:
    """Create isolated counters and component references for one attempt."""
    return {
        "attempt": attempt,
        "started": time.monotonic(),
        "counts": {"video": 0, "audio": 0},
        "last": {},
        "max_audio_gap": 0.0,
        "stage": "rtsp_setup",
        "traffic": new_traffic(),
    }


@asynccontextmanager
async def open_upstream(
    prepared: dict, progress: dict, *, resolution: str, timeout: int
):
    """Own MQTT/peer/tasks only; the caller owns the independent RTSP service."""
    monitor = None
    outcome, error = "completed", None
    stack = AsyncExitStack()
    try:
        progress["stage"] = "mqtt_setup"
        transport = await stack.enter_async_context(
            open_mqtt(prepared["settings"], timeout=timeout, diagnostics=progress)
        )
        progress["transport"] = transport
        progress["stage"] = "webrtc_setup"
        connection = await stack.enter_async_context(
            signaled_peer(
                transport,
                prepared["session"],
                resolution=resolution,
                stream_type=prepared["formats"]["stream_type"],
                hevc=True,
                timeout=timeout,
                diagnostics=progress,
                attempt=prepared["attempt"],
            )
        )
        progress["connection"] = connection
        monitor = asyncio.create_task(periodic_summary(progress))
        yield connection
    except (asyncio.CancelledError, KeyboardInterrupt):
        outcome = "cancelled"
        raise
    except Exception as exc:
        outcome, error = "failed", exc
        raise
    finally:
        try:
            if monitor is not None:
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)
            terminal_summary(
                progress,
                outcome,
                progress["stage"],
                error,
                event="camera_attempt_ended",
                level=logging.DEBUG,
            )
        finally:
            for name in ("peer", "transport"):
                if name in progress:
                    progress[name]["shutdown_requested"] = True
            try:
                await stack.aclose()
            except Exception:
                progress["cleanup_failed"] = True
                raise RuntimeError(
                    "Camera connection cleanup failed; stopping recovery."
                ) from None
            except BaseException:
                progress["cleanup_failed"] = True
                raise
            progress["cleanup_complete"] = True


async def relay_camera(
    rtsp: dict, connection: dict, formats: dict, progress: dict, *, timeout: int, ready
):
    """Relay one attempt without owning or shutting down either connection."""
    begin_upstream(rtsp, formats, attempt=progress["attempt"])
    announced = False
    first_packet_deadline = time.monotonic() + timeout
    while True:
        progress["stage"] = "media_receive"
        last_video = progress["last"].get("video")
        deadline = (
            last_video + recovery.VIDEO_STALL_SECONDS
            if last_video is not None
            else first_packet_deadline
        )
        try:
            async with asyncio.timeout(max(0, deadline - time.monotonic())):
                packets = await next_packets(connection, formats, timeout=timeout)
        except TimeoutError:
            progress["stage"] = (
                "video_stall" if last_video is not None else "video_timeout"
            )
            raise RuntimeError(
                "Camera video stream stopped delivering packets."
            ) from None
        except RuntimeError as exc:
            if str(exc) == "Camera media packet timed out.":
                progress["stage"] = "packet_timeout"
            raise
        for packet in packets:
            kind = packet["type"]
            packet_received(progress, kind, len(packet["rtp"]))
            if kind == "video":
                progress.setdefault("healthy_since", progress["last"]["video"])
            if progress["counts"][kind] == 1:
                log_event(logging.DEBUG, "camera_first_packet", media=kind)
        progress["stage"] = "rtsp_delivery_failure"
        await push_packets(rtsp, packets, attempt=progress["attempt"])
        if not announced and "video" in progress["last"]:
            log_event(
                logging.INFO,
                "camera_stream_recovered"
                if progress.get("announced_before")
                else "camera_stream_started",
                attempt=progress["attempt"],
            )
            ready(rtsp["urls"])
            announced = True


async def run_attempt(rtsp, prepared, progress, *, resolution, timeout, ready):
    async with open_upstream(
        prepared, progress, resolution=resolution, timeout=timeout
    ) as connection:
        await relay_camera(
            rtsp,
            connection,
            prepared["formats"],
            progress,
            timeout=timeout,
            ready=ready,
        )


async def serve_camera(
    directory: Path,
    selector: str | None,
    user: str | None,
    *,
    resolution: str,
    host: str,
    port: int,
    timeout: int,
    ready,
    control_state: dict | None = None,
):
    """Serialize fresh upstream attempts under one persistent RTSP listener."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        raise ValueError("RTSP host must be an IP address.") from None
    camera = select_camera(directory, selector, user)
    account = select_account(directory, camera)
    rtsp, announced, attempt, failures = None, False, 0, 0
    traffic = new_traffic()
    if control_state is not None:
        control_state["traffic"] = traffic
    progress = stream_progress(1)
    progress["traffic"] = traffic

    def announce(urls):
        nonlocal announced
        if control_state is not None:
            control_state.update(
                state="streaming",
                urls=list(urls),
                last_error_category=None,
                last_error_stage=None,
                retry_delay_seconds=None,
            )
        if not announced:
            ready(urls)
            announced = True

    async with AsyncExitStack() as stack:
        try:
            while True:
                attempt += 1
                if control_state is not None:
                    control_state.update(
                        state="connecting" if attempt == 1 else "reconnecting",
                        attempt=attempt,
                        retry_delay_seconds=None,
                    )
                progress = stream_progress(attempt)
                progress["traffic"] = traffic
                progress["stage"] = "config_fetch"
                if rtsp is not None:
                    progress["rtsp"] = rtsp
                try:
                    prepared = await recovery.while_rtsp_available(
                        prepare_upstream(
                            account, camera, resolution=resolution, attempt=attempt
                        ),
                        rtsp,
                    )
                    formats = prepared["formats"]
                    if rtsp is None:
                        audio = formats["audio"]
                        log_event(
                            logging.INFO,
                            "camera_media_selected",
                            resolution=resolution,
                            video_encoding=formats["video"]["encoding"],
                            audio_encoding=audio["encoding"] if audio else None,
                            audio_clock_rate=audio["clock_rate"] if audio else None,
                            audio_channels=audio["channels"] if audio else None,
                            audio_payload_type=audio["payload_type"] if audio else None,
                            audio_swap_samples=audio["swap_samples"] if audio else None,
                        )
                        progress["stage"] = "rtsp_setup"
                        rtsp = await stack.enter_async_context(
                            open_rtsp(
                                formats,
                                camera["rtspPath"],
                                resolution=resolution,
                                host=host,
                                port=port,
                            )
                        )
                    else:
                        validate_formats(rtsp, formats)
                    progress["rtsp"] = rtsp
                    progress["announced_before"] = announced
                    await recovery.while_rtsp_available(
                        run_attempt(
                            rtsp,
                            prepared,
                            progress,
                            resolution=resolution,
                            timeout=timeout,
                            ready=announce,
                        ),
                        rtsp,
                    )
                    raise RuntimeError("Camera stream ended unexpectedly.")
                except Exception as error:
                    failure = recovery.classify_failure(progress, error)
                    if not failure["retryable"]:
                        raise
                    healthy_for = progress["last"].get("video", 0) - progress.get(
                        "healthy_since", 0
                    )
                    if healthy_for >= recovery.HEALTHY_SECONDS:
                        failures = 0
                    failures += 1
                    delay = recovery.retry_delay(failures)
                    if control_state is not None:
                        control_state.update(
                            state="reconnecting",
                            last_error_category=failure["category"],
                            last_error_stage=progress["stage"],
                            retry_delay_seconds=delay,
                        )
                    log_event(
                        logging.WARNING,
                        "camera_reconnecting",
                        attempt=attempt,
                        next_attempt=attempt + 1,
                        category=failure["category"],
                        stage=progress["stage"],
                        error_type=type(error).__name__,
                        retry_delay_seconds=delay,
                    )
                    progress["stage"] = "retry_wait"
                    await recovery.while_rtsp_available(asyncio.sleep(delay), rtsp)
        except (asyncio.CancelledError, KeyboardInterrupt):
            terminal_summary(progress, "cancelled", progress["stage"])
            raise
        except Exception as error:
            failure = recovery.classify_failure(progress, error)
            if control_state is not None:
                control_state.update(
                    last_error_category=failure["category"],
                    last_error_stage=progress["stage"],
                    retry_delay_seconds=None,
                )
            terminal_summary(
                progress,
                "failed",
                progress["stage"],
                error,
                category=failure["category"],
            )
            if (
                isinstance(error, TuyaRequestError)
                and error.category == "access_rejected"
            ):
                raise RuntimeError(
                    "Tuya rejected account/camera access. Run auth test REGION EMAIL; "
                    "use auth refresh REGION EMAIL to sign in again if needed."
                ) from None
            raise
        finally:
            if rtsp is not None:
                rtsp["shutdown_requested"] = True
