"""Raw native teardown helpers fail closed on missing or invalid wrappers."""

import ctypes
import math

from tuya_rtsp_bridge.media.webrtc import native_teardown


def test_raw_pointer_rejects_missing_and_invalid_wrappers():
    class InvalidCapsule:
        __gpointer__ = object()

    class RaisingCapsule:
        @property
        def __gpointer__(self):
            raise RuntimeError("unavailable")

    assert native_teardown._raw_pointer(None) == 0
    assert native_teardown._raw_pointer(object()) == 0
    assert native_teardown._raw_pointer(7) == 0
    assert native_teardown._raw_pointer(InvalidCapsule()) == 0
    assert native_teardown._raw_pointer(RaisingCapsule()) == 0


def test_property_helpers_ignore_null_objects():
    assert native_teardown._object_property(0, b"ice-agent") == 0
    assert native_teardown._object_property(7, b"") == 0
    assert native_teardown._sink_property(0, b"ice-agent") == 0
    assert native_teardown.stabilize(None) is False
    assert native_teardown.close_ice_agent(None, None) is False


def test_stabilize_sinks_shared_transport_chain(monkeypatch):
    calls = []
    values = {
        (100, b"ice-agent"): 1,
        (100, b"sctp-transport"): 2,
        (2, b"transport"): 3,
        (3, b"transport"): 4,
        (4, b"stream"): 5,
    }

    def sink(ptr, name):
        calls.append((ptr, name))
        return values.get((ptr, name), 0)

    monkeypatch.setattr(native_teardown, "_load", lambda: None)
    monkeypatch.setattr(native_teardown, "_GObject", object())
    monkeypatch.setattr(native_teardown, "_raw_pointer", lambda obj: 100)
    monkeypatch.setattr(native_teardown, "_sink_property", sink)

    assert native_teardown.stabilize("webrtc") is True
    assert calls == [
        (100, b"ice-agent"),
        (100, b"sctp-transport"),
        (2, b"transport"),
        (3, b"transport"),
        (4, b"stream"),
    ]


def test_stabilize_handles_absent_sctp_and_errors(monkeypatch):
    calls = []

    def sink(ptr, name):
        calls.append((ptr, name))
        return 1 if name == b"ice-agent" else 0

    monkeypatch.setattr(native_teardown, "_load", lambda: None)
    monkeypatch.setattr(native_teardown, "_GObject", object())
    monkeypatch.setattr(native_teardown, "_raw_pointer", lambda obj: 100)
    monkeypatch.setattr(native_teardown, "_sink_property", sink)

    assert native_teardown.stabilize("webrtc") is True
    assert calls == [(100, b"ice-agent"), (100, b"sctp-transport")]

    def fail(ptr, name):
        raise ValueError("bad property")

    monkeypatch.setattr(native_teardown, "_sink_property", fail)
    assert native_teardown.stabilize("webrtc") is False


def test_wait_agent_closed_success_and_timeout(monkeypatch):
    class Context:
        def __init__(self):
            self.pushes = 0
            self.pops = 0
            self.iterations = 0
            self.return_iteration = False

        def push_thread_default(self):
            self.pushes += 1

        def pop_thread_default(self):
            self.pops += 1

        def iteration(self, blocking):
            assert blocking is False
            self.iterations += 1
            return self.return_iteration

    class FakeGLib:
        context = None

        class MainContext:
            @staticmethod
            def new():
                FakeGLib.context = Context()
                return FakeGLib.context

    class FakeNice:
        def __init__(self, close):
            self.close = close
            self.calls = []

        def nice_agent_close_async(self, agent, callback, user_data):
            self.calls.append((agent.value, callback, user_data.value))
            if self.close:
                token = user_data.value
                with native_teardown._close_waiters_lock:
                    waiter = native_teardown._close_waiters[token]
                waiter.set()

    monkeypatch.setattr(native_teardown, "_Nice", FakeNice(close=True))
    assert native_teardown._wait_agent_closed(123, FakeGLib, 1.0) is True
    assert FakeGLib.context.pushes == FakeGLib.context.pops == 1
    assert native_teardown._close_waiters == {}

    monkeypatch.setattr(native_teardown, "_Nice", FakeNice(close=False))
    assert native_teardown._wait_agent_closed(123, FakeGLib, 0.01) is False
    assert FakeGLib.context.iterations >= 1
    assert FakeGLib.context.pushes == FakeGLib.context.pops == 1
    assert native_teardown._close_waiters == {}


def test_wait_agent_closed_errors_always_clean_up(monkeypatch):
    class BrokenContext:
        def __init__(self):
            self.pops = 0

        def push_thread_default(self):
            pass

        def pop_thread_default(self):
            self.pops += 1

        def iteration(self, blocking):
            raise RuntimeError("context iteration failed")

    class FakeGLib:
        context = BrokenContext()

        class MainContext:
            @staticmethod
            def new():
                return FakeGLib.context

    class RaisingNice:
        def nice_agent_close_async(self, *args):
            raise TypeError("bad callback")

    monkeypatch.setattr(native_teardown, "_Nice", RaisingNice())
    assert native_teardown._wait_agent_closed(123, FakeGLib, 1.0) is False
    assert FakeGLib.context.pops == 1
    assert native_teardown._close_waiters == {}

    class IterationNice:
        def nice_agent_close_async(self, *args):
            pass

    monkeypatch.setattr(native_teardown, "_Nice", IterationNice())
    assert native_teardown._wait_agent_closed(123, FakeGLib, 1.0) is False
    assert FakeGLib.context.pops == 2
    assert native_teardown._close_waiters == {}

    class BrokenGLib:
        class MainContext:
            @staticmethod
            def new():
                raise RuntimeError("no context")

    assert native_teardown._wait_agent_closed(123, BrokenGLib, 1.0) is False
    assert native_teardown._wait_agent_closed(0, FakeGLib, 1.0) is False


def test_close_ice_agent_waits_for_agent_and_unsets_gvalue(monkeypatch):
    class FakeGObject:
        def __init__(self, fail_get=False):
            self.fail_get = fail_get
            self.unsets = 0
            self.gets = []

        def g_value_init(self, value_ref, gtype):
            assert gtype == native_teardown._G_TYPE_OBJECT
            value = ctypes.cast(
                value_ref, ctypes.POINTER(native_teardown._GValue)
            ).contents
            value.data[0] = 456

        def g_object_get_property(self, obj_ptr, name, value_ref):
            self.gets.append((obj_ptr, name))
            if self.fail_get:
                raise ValueError("property read failed")

        def g_value_unset(self, value_ref):
            self.unsets += 1

    wait_calls = []

    def wait(agent, glib, timeout):
        wait_calls.append((agent, glib, timeout))
        return True

    glib = object()
    monkeypatch.setattr(native_teardown, "_load", lambda: None)
    monkeypatch.setattr(native_teardown, "_GObject", FakeGObject())
    monkeypatch.setattr(native_teardown, "_Nice", object())
    monkeypatch.setattr(native_teardown, "_raw_pointer", lambda obj: 100)
    monkeypatch.setattr(native_teardown, "_sink_property", lambda ptr, name: 5)
    monkeypatch.setattr(native_teardown, "_wait_agent_closed", wait)

    assert native_teardown.close_ice_agent("webrtc", glib, timeout=0.25) is True
    assert wait_calls == [(456, glib, 0.25)]
    assert native_teardown._GObject.gets == [(5, b"agent")]
    assert native_teardown._GObject.unsets == 1

    failing = FakeGObject(fail_get=True)
    monkeypatch.setattr(native_teardown, "_GObject", failing)
    assert native_teardown.close_ice_agent("webrtc", glib, timeout=0.25) is False
    assert failing.unsets == 1


def test_close_ice_agent_rejects_invalid_args_and_missing_ice(monkeypatch):
    fake = object()
    monkeypatch.setattr(native_teardown, "_load", lambda: None)
    monkeypatch.setattr(native_teardown, "_GObject", fake)
    monkeypatch.setattr(native_teardown, "_Nice", fake)
    monkeypatch.setattr(native_teardown, "_raw_pointer", lambda obj: 100)
    monkeypatch.setattr(native_teardown, "_sink_property", lambda ptr, name: 0)

    assert native_teardown.close_ice_agent("webrtc", fake) is False
    for timeout in (0, -1, float("nan"), float("inf"), "2"):
        assert native_teardown.close_ice_agent("webrtc", fake, timeout=timeout) is False
    assert math.isfinite(native_teardown.MAX_CLOSE_SECONDS)
    assert native_teardown.MAX_CLOSE_SECONDS == 2.0
