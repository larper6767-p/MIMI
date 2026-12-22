"""Bounded, idempotent shutdown for library-owned background resources.

The application owns a few workers whose lifetimes are partly controlled by
third-party libraries (``keyboard`` and ``tqdm``) plus Qt WebEngine child
processes.  Each helper in this module has one stop path, a timeout, and logs a
warning instead of blocking forever when a worker refuses to exit.  The helpers
are deliberately Qt-free at import time so they can be unit tested headlessly.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from queue import Empty
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

DEFAULT_STOP_TIMEOUT_S = 0.75
DEFAULT_SHUTDOWN_TIMEOUT_S = 2.0
DEFAULT_PER_STEP_TIMEOUT_S = 0.75


def _coerce_timeout(timeout: float | None, default: float) -> float:
    try:
        value = float(default if timeout is None else timeout)
    except (TypeError, ValueError):
        value = float(default)
    return max(0.0, value)


class ShutdownCoordinator:
    """Run registered stop callbacks once, in LIFO order, within a budget.

    Callbacks receive a ``timeout`` keyword argument (the remaining per-step
    budget in seconds) and should return ``False`` when a worker could not be
    stopped in time.  A callback raising an exception is logged and treated as
    a failed step; one stuck worker never prevents the other workers from
    getting their chance to stop.  Calling :meth:`shutdown` again is a no-op
    and returns the cached results, so ``aboutToQuit``/post-``exec``/``atexit``
    hooks can all call it safely.
    """

    def __init__(
        self,
        *,
        log: logging.Logger | None = None,
        default_timeout: float = DEFAULT_PER_STEP_TIMEOUT_S,
        total_timeout: float = DEFAULT_SHUTDOWN_TIMEOUT_S,
    ) -> None:
        self._log = log or logger
        self._default_timeout = _coerce_timeout(
            default_timeout, DEFAULT_PER_STEP_TIMEOUT_S
        )
        self._total_timeout = _coerce_timeout(
            total_timeout, DEFAULT_SHUTDOWN_TIMEOUT_S
        )
        self._lock = threading.Lock()
        self._steps: list[tuple[str, Callable[..., Any], float]] = []
        self._done = False
        self._running = False
        self._results: dict[str, bool] = {}

    def add(
        self,
        name: str,
        stop: Callable[..., Any],
        timeout: float | None = None,
    ) -> None:
        """Register a stop callback. Later registrations run first (LIFO)."""
        if not callable(stop):
            raise TypeError("stop callback must be callable")
        step_timeout = _coerce_timeout(timeout, self._default_timeout)
        with self._lock:
            if self._done:
                raise RuntimeError("cannot register work after shutdown")
            self._steps.append((str(name), stop, step_timeout))

    def shutdown(self, total_timeout: float | None = None) -> dict[str, bool]:
        """Run every registered stop once; safe to call repeatedly."""
        with self._lock:
            if self._done or self._running:
                return dict(self._results)
            self._running = True
            steps = list(reversed(self._steps))

        budget_total = _coerce_timeout(total_timeout, self._total_timeout)
        deadline = time.monotonic() + budget_total
        results: dict[str, bool] = {}
        try:
            for name, stop, step_timeout in steps:
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    self._log.warning(
                        "[shutdown] %s skipped: %.2fs shutdown budget exhausted",
                        name,
                        budget_total,
                    )
                    results[name] = False
                    continue
                budget = max(0.001, min(step_timeout, remaining))
                start = time.monotonic()
                ok = True
                try:
                    result = stop(timeout=budget)
                    if result is False:
                        ok = False
                except Exception:  # noqa: BLE001 - shutdown must keep going
                    self._log.exception("[shutdown] %s failed", name)
                    ok = False
                elapsed = time.monotonic() - start
                if not ok:
                    self._log.warning(
                        "[shutdown] %s did not finish cleanly within %.2fs (%.2fs elapsed)",
                        name,
                        budget,
                        elapsed,
                    )
                else:
                    self._log.debug(
                        "[shutdown] %s stopped in %.2fs", name, elapsed
                    )
                results[name] = ok
        finally:
            with self._lock:
                self._running = False
                self._done = True
                self._results = dict(results)
        return results


# ── Keyboard library listener lifecycle ──────────────────────────────────────


def _post_thread_quit(thread_id: int | None, log: logging.Logger) -> bool:
    """Wake a Windows message loop blocked in GetMessage."""
    if not thread_id:
        return False
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        post = user32.PostThreadMessageW
        post.argtypes = [
            wintypes.DWORD,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        post.restype = wintypes.BOOL
        # WM_QUIT = 0x0012
        return bool(post(int(thread_id), 0x0012, 0, 0))
    except Exception as exc:  # pragma: no cover - non-Windows / restricted API
        log.debug("keyboard: PostThreadMessageW failed: %s", exc)
        return False


def _unhook_windows_hook(hook: Any, os_keyboard: Any, log: logging.Logger) -> None:
    if hook is None:
        return
    try:
        unhook = getattr(os_keyboard, "UnhookWindowsHookEx", None)
        if callable(unhook):
            unhook(hook)
    except Exception as exc:  # pragma: no cover - defensive
        log.debug("keyboard: UnhookWindowsHookEx failed: %s", exc)


def _windows_managed_listen(listener: Any, os_keyboard: Any, log: logging.Logger) -> None:
    """Install and pump the Windows low-level keyboard hook with a stop event."""
    hook_lock = getattr(os_keyboard, "_evelyn_hook_lock", None)
    if hook_lock is not None:
        hook_lock.acquire()
    captured: dict[str, Any] = {}
    original_set = getattr(os_keyboard, "SetWindowsHookEx", None)
    if original_set is not None:
        def _capturing_set(*args, **kwargs):
            hook = original_set(*args, **kwargs)
            captured["hook"] = hook
            return hook

        os_keyboard.SetWindowsHookEx = _capturing_set
    try:
        os_keyboard.prepare_intercept(listener.direct_callback)
    finally:
        if original_set is not None:
            os_keyboard.SetWindowsHookEx = original_set
        if hook_lock is not None:
            hook_lock.release()
    listener._evelyn_hook = captured.get("hook")

    msg_type = getattr(os_keyboard, "MSG", None)
    get_message = getattr(os_keyboard, "GetMessage", None)
    translate = getattr(os_keyboard, "TranslateMessage", None)
    dispatch = getattr(os_keyboard, "DispatchMessage", None)
    if msg_type is None or get_message is None:
        raise RuntimeError("keyboard Windows message API unavailable")
    msg = msg_type()
    msg_ptr = ctypes.pointer(msg)
    stop_event = getattr(listener, "_evelyn_stop", None)
    while stop_event is not None and not stop_event.is_set():
        ret = get_message(msg_ptr, 0, 0, 0)
        if ret == 0 or ret == -1:
            break
        if callable(translate):
            translate(msg_ptr)
        if callable(dispatch):
            dispatch(msg_ptr)


def _managed_windows_os_keyboard(keyboard_module: Any) -> Any:
    """Return the keyboard package's OS backend when the real library is loaded."""
    if sys.platform != "win32":
        return None
    # Avoid touching fake keyboard modules injected by headless tests.
    if str(getattr(keyboard_module, "__name__", "")) != "keyboard":
        return None
    return getattr(keyboard_module, "_os_keyboard", None)


def prepare_keyboard(
    keyboard_module: Any,
    *,
    log: logging.Logger | None = None,
) -> Any:
    """Replace the keyboard library's listener with a stop-aware subclass.

    The upstream ``keyboard`` listener blocks forever in Windows
    ``GetMessage`` and its processing thread blocks on ``queue.get()``;
    ``keyboard.unhook_all()`` does not stop either thread.  The replacement
    keeps the same hotkey API and event handling but pumps messages itself and
    polls a stop event.  Unknown/fake modules are returned untouched.
    """
    log = log or logger
    if keyboard_module is None:
        return keyboard_module
    if getattr(keyboard_module, "_evelyn_lifecycle_managed", False):
        return keyboard_module
    listener_cls = getattr(keyboard_module, "_KeyboardListener", None)
    os_keyboard = _managed_windows_os_keyboard(keyboard_module)
    if listener_cls is None or os_keyboard is None or not hasattr(os_keyboard, "GetMessage"):
        return keyboard_module
    existing = getattr(keyboard_module, "_listener", None)
    if existing is not None and getattr(existing, "_evelyn_managed", False):
        keyboard_module._evelyn_lifecycle_managed = True
        return keyboard_module

    # Serialize prepare_intercept's temporary SetWindowsHookEx wrapper if
    # multiple keyboard modules/listeners ever get prepared.
    if not hasattr(os_keyboard, "_evelyn_hook_lock"):
        os_keyboard._evelyn_hook_lock = threading.Lock()

    class _ManagedKeyboardListener(listener_cls):  # type: ignore[misc, valid-type]
        _evelyn_managed = True

        def __init__(self) -> None:
            super().__init__()
            self._evelyn_stop = threading.Event()
            self._evelyn_hook = None

        def init(self) -> None:
            super().init()
            self._evelyn_stop = threading.Event()
            self._evelyn_hook = None

        def listen(self) -> None:
            try:
                _windows_managed_listen(self, os_keyboard, log)
            except Exception:
                log.exception("[shutdown] managed keyboard listener failed")
            finally:
                # Returning from the listener thread is equivalent to stop for
                # the keyboard package (it has no restart hook of its own).
                self._evelyn_stop.set()

        def process(self) -> None:
            while not self._evelyn_stop.is_set():
                try:
                    event = self.queue.get(timeout=0.05)
                except Empty:
                    continue
                try:
                    if self._evelyn_stop.is_set():
                        break
                    if self.pre_process_event(event):
                        self.invoke_handlers(event)
                except Exception:
                    log.exception("[shutdown] keyboard event handler failed")
                finally:
                    try:
                        self.queue.task_done()
                    except ValueError:
                        pass

    managed = _ManagedKeyboardListener()
    keyboard_module._listener = managed
    keyboard_module._evelyn_lifecycle_managed = True
    return keyboard_module


def _listener_stop_event(listener: Any) -> threading.Event | None:
    for attr in ("_evelyn_stop", "stop_event", "_stop_event", "_stop"):
        event = getattr(listener, attr, None)
        if isinstance(event, threading.Event):
            return event
    return None


def _keyboard_threads(listener: Any) -> list[Any]:
    threads: list[Any] = []
    for attr in (
        "listening_thread",
        "processing_thread",
        "listener_thread",
        "process_thread",
    ):
        thread = getattr(listener, attr, None)
        if thread is not None and thread not in threads:
            threads.append(thread)
    return threads


def _thread_alive(thread: Any) -> bool:
    is_alive = getattr(thread, "is_alive", None)
    if callable(is_alive):
        try:
            return bool(is_alive())
        except Exception:
            return False
    return False


def shutdown_keyboard(
    keyboard_module: Any,
    *,
    timeout: float = DEFAULT_STOP_TIMEOUT_S,
    log: logging.Logger | None = None,
) -> bool:
    """Unhook hotkeys and join the keyboard listener/process threads."""
    log = log or logger
    if keyboard_module is None:
        return True
    budget = _coerce_timeout(timeout, DEFAULT_STOP_TIMEOUT_S)
    deadline = time.monotonic() + budget
    listener = getattr(keyboard_module, "_listener", None)

    # keyboard.unhook_all() calls start_if_necessary(), so never call it when
    # the listener is already stopped or it would spawn fresh threads.  Guard
    # with a module marker so a second shutdown does not re-enter it.
    if not getattr(keyboard_module, "_evelyn_keyboard_unhooked", False):
        listening = getattr(listener, "listening", None) if listener is not None else None
        should_unhook = listener is None or listening is True or not hasattr(
            listener, "listening"
        )
        if should_unhook:
            try:
                keyboard_module.unhook_all()
            except Exception:
                log.warning("[shutdown] keyboard.unhook_all failed", exc_info=True)
        try:
            keyboard_module._evelyn_keyboard_unhooked = True
        except Exception:
            pass

    if listener is None:
        return True

    stop_event = _listener_stop_event(listener)
    if stop_event is not None:
        stop_event.set()

    # Hook a fake listener may expose instead of an Event.
    stop_fn = getattr(listener, "stop", None)
    if callable(stop_fn) and stop_event is None:
        try:
            stop_fn(timeout=budget)
        except TypeError:
            try:
                stop_fn()
            except Exception:
                log.warning("[shutdown] keyboard listener stop failed", exc_info=True)
        except Exception:
            log.warning("[shutdown] keyboard listener stop failed", exc_info=True)

    threads = _keyboard_threads(listener)
    listening_thread = getattr(listener, "listening_thread", None)
    if listening_thread is not None and _thread_alive(listening_thread):
        native_id = getattr(listening_thread, "native_id", None)
        if native_id:
            _post_thread_quit(native_id, log)

    for thread in threads:
        if thread is threading.current_thread() or not _thread_alive(thread):
            continue
        remaining = max(0.0, deadline - time.monotonic())
        join = getattr(thread, "join", None)
        if callable(join):
            try:
                join(timeout=remaining)
            except Exception:
                log.warning("[shutdown] keyboard thread join failed", exc_info=True)

    stuck = [
        getattr(t, "name", repr(t))
        for t in threads
        if t is not threading.current_thread() and _thread_alive(t)
    ]

    # The low-level hook must be released even if a fake/worker outlived the
    # join; UnhookWindowsHookEx is safe from the main thread.
    hook = getattr(listener, "_evelyn_hook", None)
    if hook is not None:
        os_keyboard = _managed_windows_os_keyboard(keyboard_module)
        if os_keyboard is not None:
            _unhook_windows_hook(hook, os_keyboard, log)
        try:
            listener._evelyn_hook = None
        except Exception:
            pass

    if stuck:
        log.warning(
            "[shutdown] keyboard listener/process thread(s) did not stop within %.2fs: %s",
            budget,
            ", ".join(stuck),
        )
        return False
    try:
        listener.listening = False
    except Exception:
        pass
    return True


# ── tqdm monitor lifecycle ───────────────────────────────────────────────────


def stop_tqdm_monitor(
    *,
    timeout: float = DEFAULT_STOP_TIMEOUT_S,
    tqdm_module: Any = None,
    log: logging.Logger | None = None,
) -> bool:
    """Stop tqdm's monitor thread and join it with a timeout.

    ``tqdm_module`` is injectable for tests; by default the real
    ``tqdm.std.tqdm.monitor`` and any ``tqdm_monitor`` thread are stopped.
    """
    log = log or logger
    budget = _coerce_timeout(timeout, DEFAULT_STOP_TIMEOUT_S)
    deadline = time.monotonic() + budget
    monitors: list[Any] = []
    owner_classes: list[Any] = []

    def _add(mon: Any) -> None:
        if mon is not None and all(mon is not existing for existing in monitors):
            monitors.append(mon)

    if tqdm_module is not None:
        mon = getattr(tqdm_module, "monitor", None)
        if mon is None and hasattr(tqdm_module, "was_killed"):
            mon = tqdm_module
        _add(mon)
    else:
        try:
            import tqdm.auto as _auto  # type: ignore[import-not-found]
        except Exception:
            _auto = None
        try:
            import tqdm.std as _std  # type: ignore[import-not-found]
        except Exception:
            _std = None
        for module in (_std, _auto):
            if module is None:
                continue
            cls = getattr(module, "tqdm", None)
            if cls is not None:
                owner_classes.append(cls)
                _add(getattr(cls, "monitor", None))
        for thread in threading.enumerate():
            if getattr(thread, "name", "") == "tqdm_monitor" and hasattr(
                thread, "was_killed"
            ):
                _add(thread)

    if not monitors:
        return True

    for mon in monitors:
        killed = getattr(mon, "was_killed", None)
        if killed is not None and hasattr(killed, "set"):
            try:
                killed.set()
            except Exception:
                log.debug("[shutdown] tqdm was_killed.set failed", exc_info=True)

    for mon in monitors:
        if mon is threading.current_thread():
            continue
        is_alive = getattr(mon, "is_alive", None)
        if not callable(is_alive):
            continue
        try:
            if not is_alive():
                continue
        except Exception:
            continue
        remaining = max(0.0, deadline - time.monotonic())
        join = getattr(mon, "join", None)
        if callable(join):
            try:
                join(timeout=remaining)
            except Exception:
                log.warning("[shutdown] tqdm monitor join failed", exc_info=True)

    stuck = []
    for mon in monitors:
        is_alive = getattr(mon, "is_alive", None)
        try:
            alive = bool(is_alive()) if callable(is_alive) else False
        except Exception:
            alive = False
        if alive and mon is not threading.current_thread():
            stuck.append(getattr(mon, "name", repr(mon)))

    if stuck:
        log.warning(
            "[shutdown] tqdm monitor thread did not stop within %.2fs: %s",
            budget,
            ", ".join(stuck),
        )
        # Prevent a later tqdm call from spawning a second live monitor while
        # the real stuck one is still present.
        if tqdm_module is None:
            try:
                import tqdm.std as _std  # type: ignore[import-not-found]

                cls = getattr(_std, "tqdm", None)
                if cls is not None:
                    cls.monitor_interval = 0
            except Exception:
                pass
        return False

    # Drop the dead monitor reference from the real tqdm class(es).  (Injected
    # fake modules are left untouched so callers can assert on them.)
    for cls in owner_classes:
        try:
            current = getattr(cls, "monitor", None)
            if current is not None and any(current is m for m in monitors):
                cls.monitor = None
        except Exception:
            pass
    return True


# ── Qt WebEngine cleanup ─────────────────────────────────────────────────────


def _safe_call(obj: Any, name: str) -> Any:
    fn = getattr(obj, name, None)
    if not callable(fn):
        return None
    try:
        return fn()
    except RuntimeError:
        # Underlying C++ object was already deleted (Qt raises RuntimeError).
        return None
    except Exception:
        return None


def _flush_deferred_deletes(app: Any) -> None:
    try:
        from PySide6.QtCore import QCoreApplication, QEvent
    except Exception:
        QCoreApplication = None  # type: ignore[assignment]
        QEvent = None  # type: ignore[assignment]
    # Only use the static Qt event dispatcher for a real QCoreApplication;
    # fake apps in headless tests only provide processEvents().
    use_qt_dispatcher = bool(
        QCoreApplication is not None
        and (app is None or isinstance(app, QCoreApplication))
    )
    for index in range(3):
        if index:
            time.sleep(0.01)
        if use_qt_dispatcher:
            try:
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            except Exception:
                pass
        process = getattr(app, "processEvents", None) if app is not None else None
        if callable(process):
            try:
                process()
            except Exception:
                pass
        elif QCoreApplication is not None:
            try:
                QCoreApplication.processEvents()
            except Exception:
                pass


def shutdown_webengine(
    app: Any,
    *,
    views: Iterable[Any] = (),
    windows: Iterable[Any] = (),
    timeout: float = DEFAULT_STOP_TIMEOUT_S,
    log: logging.Logger | None = None,
) -> bool:
    """Close all Qt WebEngine views and explicitly delete pages/views.

    On Windows the ``QtWebEngineProcess.exe`` child only exits promptly when
    pages and views are explicitly closed and deleted and the deferred-delete
    events are flushed.  The helper discovers every live ``QWebEngineView``
    from ``app.allWidgets()`` (VRM, control panel, and any future Studio view)
    and also accepts explicit views/windows for deterministic tests.  Safe to
    call twice; already-deleted Qt objects are tolerated.
    """
    log = log or logger
    _coerce_timeout(timeout, DEFAULT_STOP_TIMEOUT_S)
    window_list = [w for w in windows if w is not None]
    found: list[Any] = []

    def _add_view(view: Any) -> None:
        if view is not None and all(view is not existing for existing in found):
            found.append(view)

    for view in views:
        _add_view(view)
    for window in window_list:
        _add_view(getattr(window, "view", None))
    if app is not None:
        all_widgets = getattr(app, "allWidgets", None)
        if callable(all_widgets):
            try:
                widgets = list(all_widgets())
            except Exception:
                widgets = []
            try:
                from PySide6.QtWebEngineWidgets import QWebEngineView
            except Exception:
                QWebEngineView = None  # type: ignore[assignment]
            if QWebEngineView is not None:
                for widget in widgets:
                    try:
                        if isinstance(widget, QWebEngineView):
                            _add_view(widget)
                    except Exception:
                        pass

    # Close windows first: PanelWindow.closeEvent stops the local HTTP server.
    for window in window_list:
        close = getattr(window, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                log.debug("[shutdown] panel window close failed", exc_info=True)

    for view in found:
        _safe_call(view, "hide")
        page = _safe_call(view, "page")
        close = getattr(view, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                log.debug("[shutdown] WebEngine view close failed", exc_info=True)
        delete_page = getattr(page, "deleteLater", None)
        if callable(delete_page):
            try:
                delete_page()
            except Exception:
                log.debug("[shutdown] WebEngine page deleteLater failed", exc_info=True)
        delete_view = getattr(view, "deleteLater", None)
        if callable(delete_view):
            try:
                delete_view()
            except Exception:
                log.debug("[shutdown] WebEngine view deleteLater failed", exc_info=True)

    for window in window_list:
        delete_window = getattr(window, "deleteLater", None)
        if callable(delete_window):
            try:
                delete_window()
            except Exception:
                log.debug("[shutdown] panel window deleteLater failed", exc_info=True)

    _flush_deferred_deletes(app)
    return True


__all__ = [
    "DEFAULT_STOP_TIMEOUT_S",
    "DEFAULT_SHUTDOWN_TIMEOUT_S",
    "DEFAULT_PER_STEP_TIMEOUT_S",
    "ShutdownCoordinator",
    "prepare_keyboard",
    "shutdown_keyboard",
    "stop_tqdm_monitor",
    "shutdown_webengine",
]
