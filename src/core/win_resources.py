"""Windows GUI-resource diagnostics (USER / GDI object counts).

Windows limits every process to a default quota of ~10,000 USER objects
(windows, menus, cursors, icons, hooks, timers-as-window-manager resources).
When that quota runs out Qt starts logging::

    QEventDispatcherWin32::registerTimer: Failed to create a timer
    (The current process has used all of its system allowance of handles for
    Window Manager objects.)

This module is intentionally tiny and dependency-free (ctypes only) so it can
be called from any layer.  On non-Windows platforms every function is a no-op
returning ``None`` / ``False``.

Run with ``EVELYN_HANDLE_DEBUG=1`` to log counts at key app events and on a
periodic timer.  ``EVELYN_HANDLE_DEBUG_INTERVAL_S`` overrides the periodic
interval (default 30 s).
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from typing import Any

__all__ = [
    "available",
    "debug_enabled",
    "debug_interval_s",
    "gui_resource_counts",
    "log_gui_resources",
]

logger = logging.getLogger(__name__)

_USER_OBJECTS = 1
_GDI_OBJECTS = 0
_API_UNAVAILABLE = object()
_API: Any = None


def available() -> bool:
    """True on Windows, where USER/GDI resource counters exist."""
    return sys.platform == "win32"


def debug_enabled() -> bool:
    return os.environ.get("EVELYN_HANDLE_DEBUG", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def debug_interval_s(default: float = 30.0) -> float:
    raw = os.environ.get("EVELYN_HANDLE_DEBUG_INTERVAL_S", "").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _load_api() -> Any:
    global _API
    if _API is not None:
        return _API
    if not available():
        _API = _API_UNAVAILABLE
        return _API
    try:
        from ctypes import wintypes

        windll = getattr(ctypes, "windll", None)
        if windll is None:
            raise OSError("ctypes.windll is unavailable")
        kernel32 = windll.kernel32
        user32 = windll.user32
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        user32.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        user32.GetGuiResources.restype = wintypes.DWORD
        _API = (kernel32, user32)
    except Exception:  # pragma: no cover - only on broken Windows installs
        logger.debug("[winres] GetGuiResources unavailable", exc_info=True)
        _API = _API_UNAVAILABLE
    return _API


def gui_resource_counts() -> tuple[int, int] | None:
    """Return ``(USER objects, GDI objects)`` for this process, or ``None``."""
    api = _load_api()
    if api is _API_UNAVAILABLE:
        return None
    try:
        kernel32, user32 = api
        handle = kernel32.GetCurrentProcess()
        users = int(user32.GetGuiResources(handle, _USER_OBJECTS))
        gdi = int(user32.GetGuiResources(handle, _GDI_OBJECTS))
    except Exception:  # pragma: no cover - defensive
        logger.debug("[winres] GetGuiResources call failed", exc_info=True)
        return None
    # Docs: 0 on failure.  A live process with a QApplication always has at
    # least a handful of USER objects, so (0, 0) means the query failed.
    if users == 0 and gdi == 0:
        return None
    return users, gdi


def log_gui_resources(
    stage: str,
    *,
    log: logging.Logger | None = None,
    always: bool = False,
    level: int = logging.INFO,
) -> tuple[int, int] | None:
    """Log current USER/GDI counts for one diagnostic stage.

    ``always=True`` emits key lifecycle events even without the debug env var.
    Otherwise logging is gated by ``EVELYN_HANDLE_DEBUG=1``.  Returns the
    counts when available, regardless of whether a line was emitted.
    """
    counts = gui_resource_counts()
    if counts is None:
        return None
    if not always and not debug_enabled():
        return counts
    user_objects, gdi_objects = counts
    (log or logger).log(
        level,
        "[winres] %s: USER=%d GDI=%d",
        stage,
        user_objects,
        gdi_objects,
    )
    return counts
