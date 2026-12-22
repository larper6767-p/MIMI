"""Regression tests for bounded, idempotent shutdown (Foundation fix 2)."""
from __future__ import annotations

import logging
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gui.lifecycle import (  # noqa: E402
    ShutdownCoordinator,
    shutdown_keyboard,
    shutdown_webengine,
    stop_tqdm_monitor,
)


def _wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def test_coordinator_runs_once_in_lifo_order_with_timeout_argument(caplog):
    calls = []

    def make(name, result=True):
        def stop(timeout):
            calls.append((name, timeout))
            return result

        return stop

    coordinator = ShutdownCoordinator()
    coordinator.add("first", make("first"))
    coordinator.add("second", make("second"), timeout=0.25)
    results = coordinator.shutdown(total_timeout=1.0)
    assert calls[0][0] == "second"
    assert calls[0][1] <= 0.25
    assert calls[1][0] == "first"
    assert results == {"first": True, "second": True}

    # Idempotent: repeated calls (e.g. aboutToQuit + post-exec + atexit) do
    # not invoke stop callbacks a second time.
    assert coordinator.shutdown() == results
    assert [c[0] for c in calls] == ["second", "first"]


def test_coordinator_logs_timeout_and_continues_to_other_steps(caplog):
    called = []

    def stuck(timeout):
        called.append(("stuck", timeout))
        return False

    def boom(timeout):
        called.append(("boom", timeout))
        raise RuntimeError("worker exploded")

    def healthy(timeout):
        called.append(("healthy", timeout))
        return True

    coordinator = ShutdownCoordinator()
    coordinator.add("healthy", healthy, 0.1)
    coordinator.add("boom", boom, 0.1)
    coordinator.add("stuck", stuck, 0.1)
    with caplog.at_level(logging.WARNING, logger="gui.lifecycle"):
        results = coordinator.shutdown(total_timeout=1.0)
    assert results == {"healthy": True, "boom": False, "stuck": False}
    assert [name for name, _ in called] == ["stuck", "boom", "healthy"]
    text = caplog.text
    assert "stuck" in text and "did not finish cleanly" in text
    assert "boom" in text and "failed" in text


def test_coordinator_skips_steps_when_total_budget_is_exhausted(caplog):
    coordinator = ShutdownCoordinator(total_timeout=0.0)
    coordinator.add("late", lambda timeout: True)
    with caplog.at_level(logging.WARNING, logger="gui.lifecycle"):
        results = coordinator.shutdown(total_timeout=0.0)
    assert results == {"late": False}
    assert "budget exhausted" in caplog.text


class _FakeCompanionForWake:
    def __init__(self, detector):
        self.wake_detector = detector
        self.turn_lock = threading.Lock()
        self.speaker = types.SimpleNamespace(is_playing=lambda: False)
        self.turns = 0

    def start_turn(self):
        self.turns += 1


class _StoppableDetector:
    def __init__(self):
        self.entered = threading.Event()
        self.calls = 0

    def wait_for_wake(self, stop_event=None):
        self.calls += 1
        self.entered.set()
        if stop_event is not None:
            stop_event.wait(5.0)
        else:
            time.sleep(0.05)


def test_wake_word_stop_is_idempotent_and_joins():
    pytest.importorskip("PySide6")
    from gui.runtime import WakeWordThread

    detector = _StoppableDetector()
    worker = WakeWordThread(_FakeCompanionForWake(detector))
    assert worker.start() is True
    assert detector.entered.wait(1.0)

    assert worker.stop(timeout=1.0) is True
    assert worker.is_alive is False
    # Safe to call twice.
    assert worker.stop(timeout=1.0) is True
    assert worker.is_alive is False


def test_wake_word_duplicate_start_refused_and_stuck_stop_times_out(caplog):
    pytest.importorskip("PySide6")
    from gui.runtime import WakeWordThread

    class _StuckDetector:
        def __init__(self):
            self.entered = threading.Event()
            self.release = threading.Event()

        def wait_for_wake(self, stop_event=None):
            self.entered.set()
            self.release.wait(5.0)

    detector = _StuckDetector()
    worker = WakeWordThread(_FakeCompanionForWake(detector))
    with caplog.at_level(logging.WARNING, logger="gui.runtime"):
        assert worker.start() is True
        assert detector.entered.wait(1.0)
        # Restart/duplicate start while the worker is alive must not spawn a
        # second WakeWord thread.
        assert worker.start() is False
        assert sum(
            1 for t in threading.enumerate() if t.name == "WakeWord" and t.is_alive()
        ) == 1

        assert worker.stop(timeout=0.05) is False
        assert worker.is_alive is True
        assert "WakeWord worker did not stop" in caplog.text
        assert "already running" in caplog.text

    detector.release.set()
    assert worker.stop(timeout=1.0) is True
    assert worker.is_alive is False


# ── keyboard ─────────────────────────────────────────────────────────────────


class _FakeKeyboardModule(types.ModuleType):
    def __init__(self, listener):
        super().__init__("fake_keyboard")
        self._listener = listener
        self.unhook_calls = 0

    def unhook_all(self):
        self.unhook_calls += 1


def _make_keyboard_fake(stuck=False):
    stop_event = threading.Event()
    release = threading.Event()

    def listen_loop():
        if stuck:
            release.wait(5.0)
        else:
            stop_event.wait(5.0)

    def process_loop():
        if stuck:
            release.wait(5.0)
        else:
            stop_event.wait(5.0)

    listener = types.SimpleNamespace(
        listening=True,
        _evelyn_stop=stop_event,
    )
    listener.listening_thread = threading.Thread(target=listen_loop, name="fake-listen")
    listener.processing_thread = threading.Thread(target=process_loop, name="fake-process")
    listener.listening_thread.daemon = True
    listener.processing_thread.daemon = True
    listener.listening_thread.start()
    listener.processing_thread.start()
    module = _FakeKeyboardModule(listener)
    return module, listener, release


def test_keyboard_shutdown_unhooks_once_and_joins_both_threads():
    module, listener, release = _make_keyboard_fake()
    try:
        assert listener.listening_thread.is_alive()
        assert listener.processing_thread.is_alive()
        assert shutdown_keyboard(module, timeout=1.0) is True
        assert not listener.listening_thread.is_alive()
        assert not listener.processing_thread.is_alive()
        assert module.unhook_calls == 1
        assert listener.listening is False
        # Second call: no restart/re-unhook and still safe.
        assert shutdown_keyboard(module, timeout=1.0) is True
        assert module.unhook_calls == 1
    finally:
        release.set()


def test_keyboard_shutdown_stuck_threads_timeout_and_log(caplog):
    module, listener, release = _make_keyboard_fake(stuck=True)
    try:
        with caplog.at_level(logging.WARNING, logger="gui.lifecycle"):
            t0 = time.monotonic()
            ok = shutdown_keyboard(module, timeout=0.08)
            elapsed = time.monotonic() - t0
        assert ok is False
        assert elapsed < 1.0
        assert listener.listening_thread.is_alive()
        assert listener.processing_thread.is_alive()
        assert module.unhook_calls == 1
        assert "did not stop within" in caplog.text
        assert "fake-listen" in caplog.text
    finally:
        release.set()
        listener.listening_thread.join(timeout=1.0)
        listener.processing_thread.join(timeout=1.0)
    assert shutdown_keyboard(module, timeout=1.0) is True
    assert module.unhook_calls == 1


def test_prepare_keyboard_leaves_unknown_fake_module_untouched():
    from gui.lifecycle import prepare_keyboard

    fake = types.ModuleType("not_the_real_keyboard")
    assert prepare_keyboard(fake) is fake
    assert not getattr(fake, "_evelyn_lifecycle_managed", False)


# ── tqdm ─────────────────────────────────────────────────────────────────────


def test_tqdm_monitor_stop_is_idempotent():
    class _FakeMonitor(threading.Thread):
        def __init__(self):
            super().__init__(name="tqdm_monitor", daemon=True)
            self.was_killed = threading.Event()

        def run(self):
            self.was_killed.wait(5.0)

    monitor = _FakeMonitor()
    monitor.start()
    fake_module = types.SimpleNamespace(monitor=monitor)
    assert stop_tqdm_monitor(timeout=1.0, tqdm_module=fake_module) is True
    assert monitor.was_killed.is_set()
    assert not monitor.is_alive()
    # Second call must be safe.
    assert stop_tqdm_monitor(timeout=1.0, tqdm_module=fake_module) is True


def test_tqdm_monitor_stuck_times_out_and_logs_without_second_worker(caplog):
    class _StuckMonitor:
        name = "tqdm_monitor"

        def __init__(self):
            self.was_killed = threading.Event()
            self.join_calls = []

        def is_alive(self):
            return True

        def join(self, timeout=None):
            self.join_calls.append(timeout)
            # Pretend the library thread ignored its kill event.

    monitor = _StuckMonitor()
    with caplog.at_level(logging.WARNING, logger="gui.lifecycle"):
        ok = stop_tqdm_monitor(
            timeout=0.05,
            tqdm_module=types.SimpleNamespace(monitor=monitor),
        )
    assert ok is False
    assert monitor.was_killed.is_set()
    assert monitor.join_calls and monitor.join_calls[0] <= 0.06
    assert "tqdm monitor thread did not stop" in caplog.text


# ── Qt WebEngine ─────────────────────────────────────────────────────────────


class _FakePage:
    def __init__(self, events):
        self.events = events
        self.deleted = False

    def deleteLater(self):
        self.deleted = True
        self.events.append("page.deleteLater")


class _FakeView:
    def __init__(self, events, *, fail_after_delete=False):
        self.events = events
        self.fail_after_delete = fail_after_delete
        self.page_obj = _FakePage(events)
        self.deleted = False
        self.is_deleted = False

    def _check(self):
        if self.is_deleted:
            raise RuntimeError("Internal C++ object already deleted")

    def hide(self):
        self._check()
        self.events.append("view.hide")

    def page(self):
        self._check()
        return self.page_obj

    def close(self):
        self._check()
        self.events.append("view.close")

    def deleteLater(self):
        self._check()
        self.deleted = True
        self.events.append("view.deleteLater")
        if self.fail_after_delete:
            self.is_deleted = True


class _FakeWindow:
    def __init__(self, events, view):
        self.events = events
        self.view = view
        self.window_closed = False
        self.deleted = False

    def close(self):
        self.window_closed = True
        self.events.append("window.close")
        self.view.close()

    def deleteLater(self):
        self.deleted = True
        self.events.append("window.deleteLater")


class _FakeApp:
    def __init__(self, widgets=()):
        self.widgets = list(widgets)
        self.process_events_calls = 0

    def allWidgets(self):
        return list(self.widgets)

    def processEvents(self):
        self.process_events_calls += 1


def test_webengine_shutdown_closes_windows_disposes_pages_and_views():
    events = []
    view = _FakeView(events)
    window = _FakeWindow(events, view)
    app = _FakeApp(widgets=[view])

    assert shutdown_webengine(app, windows=[window], timeout=0.2) is True

    assert window.window_closed and window.deleted
    assert view.deleted
    assert view.page_obj.deleted
    # Panel server is stopped by closeEvent before the page/view go away.
    assert events.index("window.close") < events.index("page.deleteLater")
    assert events.index("page.deleteLater") < events.index("view.deleteLater")
    assert events.index("view.deleteLater") < events.index("window.deleteLater")
    assert app.process_events_calls >= 1


def test_webengine_shutdown_is_idempotent_with_fake_deleted_objects():
    events = []
    view = _FakeView(events, fail_after_delete=True)
    window = _FakeWindow(events, view)
    app = _FakeApp(widgets=[view])
    assert shutdown_webengine(app, windows=[window], timeout=0.2) is True
    # Second pass sees RuntimeError from already-deleted Qt objects and still
    # completes without raising.
    assert shutdown_webengine(app, windows=[window], timeout=0.2) is True
    assert app.process_events_calls >= 2
