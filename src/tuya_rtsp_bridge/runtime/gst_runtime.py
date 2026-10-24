"""A small GLib worker shared by async WebRTC operations."""

import asyncio
import threading
from contextlib import asynccontextmanager

from tuya_rtsp_bridge.runtime.native_libraries import configure_gi


def load_gst():
    try:
        import gi

        configure_gi(gi)
        for namespace in ("Gst", "GstSdp", "GstWebRTC"):
            gi.require_version(namespace, "1.0")
        from gi.repository import GLib, Gst, GstSdp, GstWebRTC
    except (ImportError, ValueError):
        raise RuntimeError(
            "GStreamer bindings unavailable; run doctor and see README media setup."
        ) from None
    Gst.init(None)
    return GLib, Gst, GstSdp, GstWebRTC


@asynccontextmanager
async def open_runtime(*, timeout: float = 10):
    GLib, Gst, GstSdp, GstWebRTC = load_gst()
    context = GLib.MainContext.new()
    main_loop = GLib.MainLoop.new(context, False)
    state = {
        "GLib": GLib,
        "Gst": Gst,
        "GstSdp": GstSdp,
        "GstWebRTC": GstWebRTC,
        "context": context,
        "main_loop": main_loop,
        "loop": asyncio.get_running_loop(),
        "timeout": timeout,
        "closed": False,
    }
    ready = threading.Event()

    def run():
        context.push_thread_default()
        try:
            ready.set()
            main_loop.run()
        finally:
            context.pop_thread_default()

    thread = threading.Thread(target=run, name="tuya-glib", daemon=True)
    thread.start()
    try:
        if not await asyncio.to_thread(ready.wait, timeout):
            raise RuntimeError("GLib worker startup timed out.")
        yield state
    finally:
        state["closed"] = True
        source = GLib.idle_source_new()

        def quit_loop(*_):
            main_loop.quit()
            return False

        source.set_callback(quit_loop)
        source.attach(context)
        main_loop.quit()
        await asyncio.to_thread(thread.join, timeout)
        source.destroy()
        if thread.is_alive():
            state["cleanup_failed"] = True
            raise RuntimeError("GLib worker cleanup timed out.")


async def invoke(runtime: dict, function, *args):
    """Run one short native operation on GLib, delivering its result to asyncio."""
    if runtime["closed"]:
        raise RuntimeError("GLib worker is closed.")
    future = runtime["loop"].create_future()

    def complete(value, failed):
        if not future.done():
            if failed:
                future.set_exception(RuntimeError("GStreamer operation failed."))
            else:
                future.set_result(value)

    def run(*_):
        if not future.cancelled():
            try:
                value = function(*args)
            except Exception:
                runtime["loop"].call_soon_threadsafe(complete, None, True)
            else:
                runtime["loop"].call_soon_threadsafe(complete, value, False)
        return False

    source = runtime["GLib"].idle_source_new()
    source.set_callback(run)
    source.attach(runtime["context"])
    try:
        return await asyncio.wait_for(future, runtime["timeout"])
    except TimeoutError:
        raise RuntimeError("GStreamer operation timed out.") from None
    finally:
        source.destroy()
