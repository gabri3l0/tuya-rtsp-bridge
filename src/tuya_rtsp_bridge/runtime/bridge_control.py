"""Private local control for one foreground bridge per data directory (Unix)."""

import asyncio
import fcntl
import hashlib
import json
import os
import signal
import socket
import stat
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from tuya_rtsp_bridge.streaming.stream_diagnostics import traffic_snapshot


def control_directory(directory: Path) -> Path:
    # Keep Unix socket names short, including on macOS with long checkout paths.
    key = hashlib.sha256(os.fsencode(directory.resolve())).hexdigest()[:24]
    return Path(tempfile.gettempdir()) / f"tuya-rtsp-{os.getuid()}-{key}"


def check_directory(path: Path) -> None:
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise ValueError("Bridge control directory must be private and owned by you.")


def request(directory: Path, command: str) -> dict:
    """Read status or request shutdown; never create files or signal a PID."""
    path = control_directory(directory)
    try:
        check_directory(path)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(3)
            connection.connect(str(path / "control.sock"))
            connection.sendall(command.encode("ascii") + b"\n")
            response = b""
            while b"\n" not in response:
                chunk = connection.recv(4096)
                if not chunk or len(response) + len(chunk) > 16384:
                    raise ValueError("Invalid bridge control response.")
                response += chunk
        result = json.loads(response)
        if not isinstance(result, dict):
            raise ValueError("Invalid bridge control response.")
        return result
    except (FileNotFoundError, ConnectionRefusedError):
        return {"state": "stopped"}
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError(
            "Unable to contact the bridge's local control socket."
        ) from None


async def run_controlled(directory: Path, operation, state: dict):
    """Own the control socket and cancel/await the stream on a stop request."""
    path = control_directory(directory)
    path.mkdir(mode=0o700, exist_ok=True)
    check_directory(path)
    lock_fd = os.open(path / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(
                "A bridge is already running for this data directory. Use rtsp status."
            ) from None
        await _run_locked(path, operation, state)
    finally:
        os.close(lock_fd)


async def _run_locked(path: Path, operation, state: dict):
    address = path / "control.sock"
    # The lock proves no other cooperating bridge owns this stale socket.
    address.unlink(missing_ok=True)
    stop = asyncio.Event()
    previous_signal = signal.getsignal(signal.SIGTERM)
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, stop.set)
    started = time.monotonic()
    handlers = set()

    async def handle(reader, writer):
        handlers.add(asyncio.current_task())
        try:
            async with asyncio.timeout(3):
                command = await reader.readline()
                if command == b"stop\n":
                    state["state"] = "stopping"
                    stop.set()
                if command in (b"stop\n", b"status\n"):
                    result = {
                        **state,
                        "uptime_seconds": int(time.monotonic() - started),
                    }
                    if "traffic" in state:
                        result["traffic"] = traffic_snapshot(state["traffic"])
                else:
                    result = {"error": "Unknown control command."}
                writer.write(json.dumps(result).encode("utf-8") + b"\n")
                await writer.drain()
        except (OSError, ValueError, TimeoutError):
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
            handlers.discard(asyncio.current_task())

    server = None
    stream = waiter = None
    try:
        server = await asyncio.start_unix_server(handle, path=address, limit=1024)
        address.chmod(0o600)
        stream = asyncio.create_task(operation())
        waiter = asyncio.create_task(stop.wait())
        await asyncio.wait((stream, waiter), return_when=asyncio.FIRST_COMPLETED)
        if stream.done():
            await stream
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        signal.signal(signal.SIGTERM, previous_signal)
        state["state"] = "stopping"
        for task in (stream, waiter):
            if task is not None and not task.done():
                task.cancel()
        if stream is not None:
            # Await existing camera/RTSP cleanup before releasing the control lock.
            try:
                await stream
            except asyncio.CancelledError:
                pass
            finally:
                if waiter is not None:
                    await asyncio.gather(waiter, return_exceptions=True)
                if server is not None:
                    server.close()
                    await server.wait_closed()
                for task in tuple(handlers):
                    task.cancel()
                await asyncio.gather(*tuple(handlers), return_exceptions=True)
                address.unlink(missing_ok=True)
        elif server is not None:
            server.close()
            await server.wait_closed()
            address.unlink(missing_ok=True)
