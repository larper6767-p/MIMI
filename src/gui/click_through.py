"""Click-through policy for the VRM pet window (Step 16h).

The window is a translucent overlay: everywhere the model is not painted a
click should reach the desktop.  Two Windows mechanisms can do that:

* ``WS_EX_TRANSPARENT`` toggled from a cursor poll (chosen), and
* ``QWidget.setMask(QRegion)`` (measured, not shipped).

The poll never changes the window shape, so it cannot clip or flicker the
painted model, and toggling the extended style does not activate the window.
A short debounce before going transparent and an immediate switch back keep
the first click on her safe.  While a button is held the state is latched.

The policy below is intentionally Qt-free: callers pass the cursor's window
position, whether it is over the face/UI, and the button state.  The Windows
helper is isolated behind ``apply_click_through``.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from collections.abc import Iterable, Sequence

__all__ = [
    "FAST_POLL_MS",
    "POLL_MS",
    "TRANSPARENT_DELAY_S",
    "ClickThroughController",
    "any_mouse_button_down",
    "apply_click_through",
    "click_through_supported",
    "next_ex_style",
    "rect_union_contains",
]

logger = logging.getLogger(__name__)

POLL_MS = 33             # ~30 Hz while interactive
FAST_POLL_MS = 16        # ~60 Hz while passing clicks through
TRANSPARENT_DELAY_S = 0.12

WS_EX_TRANSPARENT = 0x00000020
_GWL_EXSTYLE = -20
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_MOUSE_BUTTON_VKS = (0x01, 0x02, 0x04, 0x05, 0x06)  # L, R, M, X1, X2

_user32: object | None = None
_signatures_ready = False


def click_through_supported() -> bool:
    """Click-through is implemented for the Windows window manager only."""
    return sys.platform == "win32"


def next_ex_style(style: int, enabled: bool) -> int:
    """Return ``style`` with the transparent bit set/cleared (pure)."""
    style = int(style)
    if enabled:
        return style | WS_EX_TRANSPARENT
    return style & ~WS_EX_TRANSPARENT


def rect_union_contains(
    rects: Iterable[Sequence[float]], x: float, y: float
) -> bool:
    """Whether a point is inside the union of ``(x, y, w, h)`` rectangles."""
    for rect in rects:
        try:
            rx, ry, rw, rh = rect
        except (TypeError, ValueError):
            continue
        if float(rw) <= 0.0 or float(rh) <= 0.0:
            continue
        if float(rx) <= x < float(rx) + float(rw) and float(ry) <= y < float(ry) + float(rh):
            return True
    return False


def _configure_user32():
    global _user32, _signatures_ready
    if _user32 is None:
        _user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
    user32 = _user32
    if _signatures_ready:
        return user32

    from ctypes import wintypes

    long_ptr = ctypes.c_ssize_t if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
    get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get_long.argtypes = [wintypes.HWND, ctypes.c_int]
    get_long.restype = long_ptr
    set_long.argtypes = [wintypes.HWND, ctypes.c_int, long_ptr]
    set_long.restype = long_ptr
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    _signatures_ready = True
    return user32


def any_mouse_button_down() -> bool:
    """Whether a mouse button is physically held (Windows only).

    ``QApplication.mouseButtons()`` can stay stuck on the last pressed button
    when a transient Qt window is destroyed mid-click (e.g. closing the
    control panel via its title-bar X).  The click-through policy latches on
    that flag, so a stale ``True`` would leave the VRM permanently transparent.
    Querying the OS state avoids depending on a release event being delivered
    to the pet process.
    """
    if not click_through_supported():
        return False
    try:
        user32 = _configure_user32()
        for vk in _MOUSE_BUTTON_VKS:
            if int(user32.GetAsyncKeyState(vk)) & 0x8000:
                return True
    except Exception as exc:  # noqa: BLE001 - never break the pet on win32 APIs
        logger.debug("[vrm] mouse button query failed: %s", exc)
    return False


def apply_click_through(widget: object, enabled: bool) -> bool:
    """Set/clear ``WS_EX_TRANSPARENT`` on ``widget``'s native window.

    Returns ``True`` when the requested state is in effect.  On non-Windows
    platforms, or when the window has no handle yet, this is a no-op that
    reports ``False`` so callers keep the window interactive.
    """
    if not click_through_supported():
        return False
    try:
        hwnd = int(widget.winId())  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return False
    if not hwnd:
        return False
    try:
        user32 = _configure_user32()
        get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        style = int(get_long(hwnd, _GWL_EXSTYLE))
        wanted = next_ex_style(style, enabled)
        if wanted != style:
            set_long(hwnd, _GWL_EXSTYLE, wanted)
            user32.SetWindowPos(
                hwnd,
                None,
                0,
                0,
                0,
                0,
                _SWP_NOMOVE
                | _SWP_NOSIZE
                | _SWP_NOZORDER
                | _SWP_NOACTIVATE
                | _SWP_FRAMECHANGED,
            )
        return True
    except Exception as exc:  # noqa: BLE001 - never break the pet on win32 APIs
        logger.warning("[vrm] click-through style update failed: %s", exc)
        return False


class ClickThroughController:
    """Decide whether the window should pass clicks through to the desktop.

    Feed it one sample per timer tick.  The returned value is the desired
    ``WS_EX_TRANSPARENT`` state, already debounced and latched:
    """

    def __init__(self, transparent_delay_s: float = TRANSPARENT_DELAY_S) -> None:
        self.transparent_delay_s = max(0.0, float(transparent_delay_s))
        self.transparent = False
        self._mouse_locked = False
        self._empty_since: float | None = None

    @property
    def mouse_locked(self) -> bool:
        """Whether a press that began on the pet keeps her interactive."""
        return self._mouse_locked

    def reset(self) -> None:
        self.transparent = False
        self._mouse_locked = False
        self._empty_since = None

    def poll_interval_ms(self) -> int:
        return FAST_POLL_MS if self.transparent else POLL_MS

    def update(
        self,
        *,
        now: float,
        inside: bool,
        over_ui: bool,
        over_body: bool,
        buttons_down: bool,
        enabled: bool,
        mask_available: bool,
    ) -> bool:
        """Advance the policy and return the desired transparency state."""
        if not enabled or not mask_available:
            self.reset()
            return False

        # A press that began while the window was interactive latches it until
        # every button is released.  A press that began while transparent must
        # not pull the window back under the cursor in the middle of a drag.
        if buttons_down:
            if not self.transparent:
                self._mouse_locked = True
        else:
            self._mouse_locked = False

        if self.transparent:
            if buttons_down or not inside:
                return True
            if over_ui or over_body:
                self.transparent = False
                self._empty_since = None
            return self.transparent

        if self._mouse_locked:
            self._empty_since = None
            return False

        if inside and not over_ui and not over_body:
            if self._empty_since is None:
                self._empty_since = float(now)
            if float(now) - self._empty_since >= self.transparent_delay_s:
                self.transparent = True
                self._empty_since = None
                return True
        else:
            self._empty_since = None
        return False
