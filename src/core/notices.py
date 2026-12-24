"""Shared logging/notice helpers for degraded background features.

A swallowed exception used to disappear at DEBUG (or with no log at all), so
the user could lose memory/search/capture behaviour without any visible sign.
The helpers here keep such failures at WARNING while rate-limiting repeated
identical failures, and let callers surface a one-line notice through their UI.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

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


# ── persistence helpers ─────────────────────────────────────────────────────

def quarantine_corrupt_file(path: str | Path, log: logging.Logger,
                            *, reason: str = "") -> Optional[Path]:
    """Move an unreadable state file aside instead of treating it as empty.

    Returns the backup path, or None when the file does not exist or could not
    be moved.  The rename keeps the original bytes for recovery while the
    caller starts from a clean default.
    """
    target = Path(path)
    try:
        if not target.exists():
            return None
    except OSError:
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    backup = target.with_name(f"{target.name}.corrupt-{stamp}")
    suffix = 1
    while backup.exists():
        backup = target.with_name(f"{target.name}.corrupt-{stamp}-{suffix}")
        suffix += 1
    try:
        os.replace(target, backup)
    except OSError:
        try:
            shutil.copy2(target, backup)
            target.unlink()
        except OSError as exc:
            log.warning("Could not back up corrupt file %s: %s", target, exc)
            return None
    detail = f" ({reason})" if reason else ""
    log.warning("Backed up corrupt file %s to %s%s", target, backup, detail)
    return backup


def read_json_state(
    path: str | Path,
    log: logging.Logger,
    *,
    default: Any = None,
    warner: Optional[RateLimitedWarner] = None,
    notify: Optional[Callable[[str], None]] = None,
    label: str = "state",
) -> tuple[Any, bool]:
    """Read *path* as JSON, backing up corruption instead of hiding it.

    Returns ``(data, ok)``.  A missing file is ``(default, True)``; an
    unreadable/corrupt file is quarantined, warned about once, and returns
    ``(default, False)`` so callers can tell "empty" from "failed".
    """
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default, True
    except OSError as exc:
        _report_persist_failure(
            log, warner, notify,
            f"Could not read {label} from {target}: {exc}", exc_info=True)
        return default, False
    try:
        return json.loads(text), True
    except (json.JSONDecodeError, ValueError) as exc:
        backup = quarantine_corrupt_file(target, log, reason=str(exc))
        where = f"; backed it up to {backup}" if backup else ""
        _report_persist_failure(
            log, warner, notify,
            f"{label.capitalize()} at {target} is corrupt{where}. "
            "Starting from an empty state.")
        return default, False


def write_json_state(
    path: str | Path,
    data: Any,
    log: logging.Logger,
    *,
    warner: Optional[RateLimitedWarner] = None,
    notify: Optional[Callable[[str], None]] = None,
    label: str = "state",
    retries: int = 1,
) -> bool:
    """Atomically write JSON, retrying once, and report a final failure once.

    Returns True only when the data reached disk.  Reuses ``core.atomic`` so a
    crash mid-write can never truncate the previous good file.
    """
    from core.atomic import atomic_write_json

    target = Path(path)
    attempts = max(0, int(retries)) + 1
    last: Optional[BaseException] = None
    for attempt in range(attempts):
        try:
            atomic_write_json(target, data)
            return True
        except Exception as exc:                       # noqa: BLE001
            last = exc
            if attempt + 1 < attempts:
                log.debug("Retrying %s save to %s after %s",
                          label, target, exc)
    _report_persist_failure(
        log, warner, notify,
        f"Could not save {label} to {target} after {attempts} attempt(s): "
        f"{last}", exc_info=True)
    return False


def _report_persist_failure(
    log: logging.Logger,
    warner: Optional[RateLimitedWarner],
    notify: Optional[Callable[[str], None]],
    message: str,
    *,
    exc_info: bool = False,
) -> None:
    warned = True
    if warner is not None:
        warned = warner.warn(message, exc_info=exc_info)
    else:
        log.warning(message, exc_info=exc_info)
    if warned:
        notify_safely(notify, message)
