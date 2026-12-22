"""Background timers and threads owned by the desktop pet window."""
from __future__ import annotations

import datetime
import logging
import threading
import time
from typing import Any

from PySide6.QtCore import QTimer

logger = logging.getLogger(__name__)


class ProactiveTimer:
    """Fires a proactive message after a configured period of user silence."""

    def __init__(self, companion: Any, interval_minutes: int):
        self.companion = companion
        self._interval_ms = interval_minutes * 60 * 1000
        self._timer = QTimer(singleShot=True)
        self._timer.timeout.connect(self._fire)

    def set_interval_minutes(self, minutes: float) -> None:
        """Change the quiet-period length live and restart the countdown."""
        self._interval_ms = max(1, int(round(float(minutes)))) * 60 * 1000
        self.reset()

    def reset(self) -> None:
        """Restart the idle countdown, if proactive messages are enabled."""
        self._timer.stop()
        if self.companion.config.proactive_enabled:
            self._timer.start(self._interval_ms)

    def stop(self) -> None:
        self._timer.stop()

    def _is_ignored_long(self) -> bool:
        if self.companion._state_getter is None:
            return False
        try:
            snapshot = self.companion._state_getter()
        except Exception:
            return False
        if snapshot is None:
            return False
        seconds = getattr(snapshot, "seconds_since_interaction", None)
        return seconds is not None and seconds >= 300.0

    def _fire(self) -> None:
        companion = self.companion
        if not companion.config.proactive_pools and not companion.config.proactive_generate:
            self.reset()
            return
        if companion.turn_lock.locked():
            self.reset()
            return

        now = datetime.datetime.now()
        if not companion._proactive_scheduler.allowed(
                now, ignored_long=self._is_ignored_long()):
            self.reset()
            return

        message = companion.generate_proactive()
        if not message:
            self.reset()
            return

        threading.Thread(
            target=companion.say_proactive,
            args=(message,),
            daemon=True,
        ).start()
        companion._proactive_scheduler.record(now)
        self.reset()


class WakeWordThread:
    """Wait for the wake word without blocking the GUI or re-triggering TTS.

    Lifecycle rules:
    * ``start()`` refuses to create a second worker while the first is alive.
    * ``stop(timeout)`` sets the stop event, joins with a timeout, logs a
      warning if the worker is still alive, and is safe to call twice.
    * The detector's ``wait_for_wake(stop_event=...)`` is used when it accepts
      that keyword; synchronous detectors can optionally expose a single
      positional argument instead.  Both forms are polled/woken by the event.
    """

    def __init__(self, companion: Any):
        self.companion = companion
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_alive(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive())

    def start(self) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                logger.warning(
                    "WakeWord worker is already running; refusing to start a second worker"
                )
                return False
            stop_event = threading.Event()
            self._stop = stop_event
            thread = threading.Thread(
                target=self._run,
                args=(stop_event,),
                daemon=True,
                name="WakeWord",
            )
            self._thread = thread
        thread.start()
        return True

    def stop(self, timeout: float = 1.0) -> bool:
        """Stop and join the worker; idempotent and bounded by ``timeout``."""
        try:
            budget = max(0.0, float(timeout))
        except (TypeError, ValueError):
            budget = 1.0
        with self._lock:
            thread = self._thread
            stop_event = self._stop
        stop_event.set()
        if thread is None:
            return True
        if thread is threading.current_thread():
            return True
        if thread.is_alive():
            thread.join(timeout=budget)
        if thread.is_alive():
            logger.warning(
                "WakeWord worker did not stop within %.2fs; still waiting on detector",
                budget,
            )
            return False
        return True

    def _wake_wait(self, detector: Any, stop_event: threading.Event) -> None:
        """Call ``wait_for_wake`` in a way the stop event can cancel."""
        wait_for_wake = getattr(detector, "wait_for_wake", None)
        if not callable(wait_for_wake):
            # Nothing to wait on; avoid a busy spin while still allowing stop.
            stop_event.wait(0.2)
            return
        try:
            import inspect

            params = list(inspect.signature(wait_for_wake).parameters.values())
        except (TypeError, ValueError):
            wait_for_wake()
            return
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
        names = {p.name for p in params}
        if "stop_event" in names or has_var_kw:
            wait_for_wake(stop_event=stop_event)
        elif params and params[0].kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            wait_for_wake(stop_event)
        else:
            wait_for_wake()

    def _run(self, stop_event: threading.Event | None = None) -> None:
        if stop_event is None:
            stop_event = self._stop
        detector = self.companion.wake_detector
        if detector is None:
            return
        logger.info("Wake-word thread started")
        try:
            while not stop_event.is_set():
                if (self.companion.turn_lock.locked()
                        or self.companion.speaker.is_playing()):
                    if stop_event.wait(0.2):
                        break
                    continue
                self._wake_wait(detector, stop_event)
                if stop_event.is_set():
                    break
                logger.info("Wake word triggered - starting voice turn")
                self.companion.start_turn()
                if stop_event.wait(1.0):
                    break
        except Exception:
            logger.exception("Wake-word worker failed")
        finally:
            logger.debug("Wake-word thread exited")


__all__ = ["ProactiveTimer", "WakeWordThread"]
