"""Shared logging/notice helpers for degraded background features.

A swallowed exception used to disappear at DEBUG (or with no log at all), so
the user could lose memory/search/capture behaviour without any visible sign.
The helpers here keep such failures at WARNING while rate-limiting repeated
identical failures, and let callers surface a one-line notice through their UI.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

DEFAULT_COOLDOWN_S = 60.0


class RateLimitedWarner:
    """Emit one WARNING per key per cooldown window.

    Each component owns its own instance, so a fresh companion/store starts
    with a clean window while a persistent failure cannot flood the log.
    """

    def __init__(
        self,
        name: str,
        log: logging.Logger,
        cooldown_s: float = DEFAULT_COOLDOWN_S,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self.name = name
        self.logger = log
        self.cooldown_s = max(0.0, float(cooldown_s))
        self._clock = clock
        self._last: Optional[float] = None
        self._lock = threading.Lock()

    def reset(self) -> None:
        """Forget the last warning time (used by tests and after recovery)."""
        with self._lock:
            self._last = None

    def warn(self, message: str, *args: object, exc_info: bool = False) -> bool:
        """Log at WARNING if outside the cooldown window; return True if logged."""
        clock = self._clock or time.monotonic
        now = float(clock())
        with self._lock:
            if self._last is not None and (now - self._last) < self.cooldown_s:
                return False
            self._last = now
        try:
            self.logger.warning(message, *args, exc_info=exc_info, stacklevel=3)
        except TypeError:
            # Some tests replace logger.warning with a minimal lambda.
            self.logger.warning(message, *args)
        return True


def notify_safely(callback: Optional[Callable[[str], None]], message: str) -> None:
    """Call a user-notice callback without letting a UI failure spread."""
    if callback is None or not message:
        return
    try:
        callback(message)
    except Exception:
        logging.getLogger(__name__).debug(
            "User notice callback failed", exc_info=True)
