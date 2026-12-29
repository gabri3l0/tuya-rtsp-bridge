"""Native ownership and libnice teardown fixes for GStreamer 1.26 webrtcbin.

GStreamer 1.26 leaves several WebRTC transport objects floating and never asks
libnice to prune TURN refreshes before disposing its agent. PyGObject sinks a
floating object when wrapping it, stealing webrtcbin's only reference, and the
libnice agent warns or crashes while freeing live refreshes. These helpers use
raw GObject property access so no PyGObject wrapper is created for floating
objects, sink the owner references early, and synchronously wait for libnice
to close its agent before webrtcbin is released.
"""

import ctypes
import ctypes.util
import math
import threading
import time

MAX_CLOSE_SECONDS = 2.0
_G_TYPE_OBJECT = 0
_GObject = None
_Nice = None
_loaded = False
_load_lock = threading.Lock()
_capsule_pointer = None
_capsule_loaded = False
_capsule_pointer_lock = threading.Lock()


class _GValue(ctypes.Structure):
    _fields_ = [("g_type", ctypes.c_size_t), ("data", ctypes.c_void_p * 2)]


_GASYNC_CALLBACK = ctypes.CFUNCTYPE(
    None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
)
_close_waiters = {}
_close_waiters_lock = threading.Lock()
_close_token = 0


def _on_agent_closed(_source, _result, user_data):
    token = int(user_data or 0)
    with _close_waiters_lock:
        waiter = _close_waiters.get(token)
    if waiter is not None:
        waiter.set()


_close_callback = _GASYNC_CALLBACK(_on_agent_closed)


def _library(names):
    for name in names:
        candidates = []
        if not name.startswith("lib"):
            try:
                found = ctypes.util.find_library(name)
            except Exception:
                found = None
            if found:
                candidates.append(found)
        candidates.append(name)
        for candidate in candidates:
            try:
                return ctypes.CDLL(candidate)
            except OSError:
                continue
    return None


def _configure_gobject(library):
    try:
        library.g_type_from_name.argtypes = [ctypes.c_char_p]
        library.g_type_from_name.restype = ctypes.c_size_t
        library.g_value_init.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        library.g_value_init.restype = ctypes.c_void_p
        library.g_value_unset.argtypes = [ctypes.c_void_p]
        library.g_value_unset.restype = None
        library.g_object_get_property.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
        ]
        library.g_object_get_property.restype = None
        library.g_object_is_floating.argtypes = [ctypes.c_void_p]
        library.g_object_is_floating.restype = ctypes.c_int
        library.g_object_ref_sink.argtypes = [ctypes.c_void_p]
        library.g_object_ref_sink.restype = ctypes.c_void_p
        return library.g_type_from_name(b"GObject")
    except AttributeError:
        return 0


def _configure_nice(library):
    if library is None:
        return None
    try:
        library.nice_agent_close_async.argtypes = [
            ctypes.c_void_p,
            _GASYNC_CALLBACK,
            ctypes.c_void_p,
        ]
        library.nice_agent_close_async.restype = None
        return library
    except AttributeError:
        return None


def _load():
    global _G_TYPE_OBJECT, _GObject, _Nice, _loaded
    if _loaded:
        return
    with _load_lock:
        if _loaded:
            return
        gobject = _library(
            ("gobject-2.0", "libgobject-2.0.so.0", "libgobject-2.0.0.dylib")
        )
        if gobject is not None:
            type_object = _configure_gobject(gobject)
            if type_object:
                _G_TYPE_OBJECT = type_object
                _GObject = gobject
        _Nice = _configure_nice(_library(("nice", "libnice.so.10", "libnice.10.dylib")))
        _loaded = True


def available() -> bool:
    """Return whether the raw GObject helpers loaded successfully."""
    _load()
    return _GObject is not None


def _capsule_getter():
    global _capsule_pointer, _capsule_loaded
    if not _capsule_loaded:
        with _capsule_pointer_lock:
            if not _capsule_loaded:
                try:
                    getter = ctypes.pythonapi.PyCapsule_GetPointer
                    getter.argtypes = [ctypes.py_object, ctypes.c_char_p]
                    getter.restype = ctypes.c_void_p
                except AttributeError:
                    getter = None
                _capsule_pointer = getter
                _capsule_loaded = True
    return _capsule_pointer


def _raw_pointer(obj) -> int:
    try:
        capsule = getattr(obj, "__gpointer__", None)
    except Exception:
        return 0
    if capsule is None:
        return 0
    getter = _capsule_getter()
    if getter is None:
        return 0
    try:
        return int(getter(capsule, None) or 0)
    except (ctypes.ArgumentError, TypeError, ValueError, OSError):
        return 0


def _object_property(obj_ptr: int, name: bytes) -> int:
    if not obj_ptr or not name or _GObject is None:
        return 0
    value = _GValue()
    _GObject.g_value_init(ctypes.byref(value), _G_TYPE_OBJECT)
    try:
        _GObject.g_object_get_property(obj_ptr, name, ctypes.byref(value))
        return int(value.data[0] or 0)
    finally:
        _GObject.g_value_unset(ctypes.byref(value))


def _sink_property(obj_ptr: int, name: bytes) -> int:
    ptr = _object_property(obj_ptr, name)
    if ptr and _GObject.g_object_is_floating(ptr):
        _GObject.g_object_ref_sink(ptr)
    return ptr


def stabilize(webrtc) -> bool:
    """Sink floating webrtcbin/transport/ICE peers before Python wraps them."""
    _load()
    if _GObject is None:
        return False
    try:
        webrtc_ptr = _raw_pointer(webrtc)
        if not webrtc_ptr:
            return False
        ice = _sink_property(webrtc_ptr, b"ice-agent")
        sctp = _sink_property(webrtc_ptr, b"sctp-transport")
        dtls = _sink_property(sctp, b"transport") if sctp else 0
        ice_transport = _sink_property(dtls, b"transport") if dtls else 0
        if ice_transport:
            _sink_property(ice_transport, b"stream")
        return bool(ice)
    except Exception:
        return False


def _wait_agent_closed(agent: int, GLib, timeout: float) -> bool:
    global _close_token
    if not agent or _Nice is None or GLib is None:
        return False
    try:
        context = GLib.MainContext.new()
    except Exception:
        return False
    if context is None:
        return False
    waiter = threading.Event()
    with _close_waiters_lock:
        _close_token += 1
        token = _close_token
        _close_waiters[token] = waiter
    pushed = False
    try:
        try:
            context.push_thread_default()
            pushed = True
            try:
                _Nice.nice_agent_close_async(
                    ctypes.c_void_p(agent), _close_callback, ctypes.c_void_p(token)
                )
            except (ctypes.ArgumentError, TypeError, ValueError):
                return False
            deadline = time.monotonic() + timeout
            while not waiter.is_set() and time.monotonic() < deadline:
                if not context.iteration(False):
                    time.sleep(0.002)
            return waiter.is_set()
        except Exception:
            return False
    finally:
        if pushed:
            try:
                context.pop_thread_default()
            except Exception:
                pass
        with _close_waiters_lock:
            _close_waiters.pop(token, None)


def close_ice_agent(webrtc, GLib, timeout: float = MAX_CLOSE_SECONDS) -> bool:
    """Ask libnice to prune live TURN refreshes while the ICE thread runs."""
    _load()
    if _GObject is None or _Nice is None or GLib is None:
        return False
    if (
        not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        return False
    try:
        webrtc_ptr = _raw_pointer(webrtc)
        if not webrtc_ptr:
            return False
        ice = _sink_property(webrtc_ptr, b"ice-agent")
        if not ice:
            return False
        value = _GValue()
        _GObject.g_value_init(ctypes.byref(value), _G_TYPE_OBJECT)
        try:
            _GObject.g_object_get_property(ice, b"agent", ctypes.byref(value))
            agent = int(value.data[0] or 0)
            if not agent:
                return False
            return _wait_agent_closed(agent, GLib, float(timeout))
        finally:
            _GObject.g_value_unset(ctypes.byref(value))
    except Exception:
        return False
