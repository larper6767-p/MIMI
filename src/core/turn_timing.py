"""Per-turn latency instrumentation shared by STT, memory, LLM, TTS and playback.

One :class:`TurnTiming` instance is created per user turn.  Its origin is the
start of the turn's processing (at STT start for voice turns, or at the typed
message handler for text turns).  Stage durations are recorded as they happen
from whichever thread owns that stage, and a single summary line is emitted at
INFO when playback starts (or when the turn finishes without playback).

The latest snapshot is also exposed to the control panel's Brain tab through
``VoiceCompanion.last_turn_timing``.
"""
from __future__ import annotations

import itertools
import logging
import threading
import time
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

_turn_ids = itertools.count(1)


def _round(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    try:
        return round(max(0.0, float(value)), 3)
    except (TypeError, ValueError):
        return None


class TurnTiming:
    """Thread-safe recorder for one turn's stage timings (seconds)."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        log: Optional[logging.Logger] = None,
        turn_id: Optional[int] = None,
        on_change: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self.clock = clock or time.monotonic
        self.log = log or logger
        self.turn_id = next(_turn_ids) if turn_id is None else int(turn_id)
        self.on_change = on_change
        self.origin = float(self.clock())
        self._lock = threading.RLock()
        self._stt_s: Optional[float] = None
        self._memory_s: Optional[float] = None
        self._memory_skipped = False
        self._llm_started_at: Optional[float] = None
        self._llm_first_token_s: Optional[float] = None
        self._llm_total_s: Optional[float] = None
        self._tts_started_at: Optional[float] = None
        self._tts_first_audio_s: Optional[float] = None
        self._playback_at_s: Optional[float] = None
        self._stt_at_s: Optional[float] = None
        self._memory_at_s: Optional[float] = None
        self._llm_first_at_s: Optional[float] = None
        self._llm_total_at_s: Optional[float] = None
        self._tts_first_at_s: Optional[float] = None
        self._logged = False

    # ── recording ─────────────────────────────────────────────────────────────

    def _now(self) -> float:
        return float(self.clock())

    def _notify(self) -> None:
        callback = self.on_change
        if callback is None:
            return
        try:
            callback(self.snapshot())
        except Exception:
            self.log.debug("turn timing callback failed", exc_info=True)

    def mark_stt(self, seconds: float) -> None:
        with self._lock:
            self._stt_s = max(0.0, float(seconds))
            self._stt_at_s = self._now() - self.origin
        self._notify()

    record_stt = mark_stt

    def mark_memory(self, seconds: float, *, skipped: bool = False) -> None:
        with self._lock:
            self._memory_s = max(0.0, float(seconds))
            self._memory_skipped = bool(skipped)
            self._memory_at_s = self._now() - self.origin
        self._notify()

    record_memory = mark_memory

    def start_llm(self) -> None:
        with self._lock:
            self._llm_started_at = self._now()
        self._notify()

    def mark_llm_first_token(self, at: Optional[float] = None) -> None:
        with self._lock:
            now = self._now() if at is None else float(at)
            start = self._llm_started_at if self._llm_started_at is not None else now
            self._llm_first_token_s = max(0.0, now - start)
            self._llm_first_at_s = now - self.origin
        self._notify()

    record_llm_first_token = mark_llm_first_token

    def mark_llm_total(self, at: Optional[float] = None) -> None:
        with self._lock:
            now = self._now() if at is None else float(at)
            start = self._llm_started_at if self._llm_started_at is not None else now
            self._llm_total_s = max(0.0, now - start)
            self._llm_total_at_s = now - self.origin
        self._notify()

    record_llm_total = mark_llm_total

    def start_tts(self) -> None:
        with self._lock:
            if self._tts_started_at is None:
                self._tts_started_at = self._now()
        self._notify()

    record_tts_start = start_tts

    def mark_tts_first_audio(self, at: Optional[float] = None) -> None:
        with self._lock:
            now = self._now() if at is None else float(at)
            if self._tts_started_at is None:
                self._tts_started_at = now
            self._tts_first_audio_s = max(0.0, now - self._tts_started_at)
            self._tts_first_at_s = now - self.origin
        self._notify()

    record_tts_first_audio = mark_tts_first_audio

    def mark_playback_start(self, at: Optional[float] = None) -> None:
        with self._lock:
            now = self._now() if at is None else float(at)
            if self._playback_at_s is None:
                self._playback_at_s = max(0.0, now - self.origin)
        self._notify()
        self.log_summary()

    record_playback_start = mark_playback_start

    # ── reporting ─────────────────────────────────────────────────────────────

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            now = self._now()
            turn_total = max(0.0, now - self.origin)
            snap: Dict[str, Any] = {
                "turn_id": self.turn_id,
                "stt_s": _round(self._stt_s),
                "memory_s": _round(self._memory_s),
                "memory_skipped": bool(self._memory_skipped),
                "llm_first_token_s": _round(self._llm_first_token_s),
                "llm_total_s": _round(self._llm_total_s),
                "tts_first_audio_s": _round(self._tts_first_audio_s),
                "playback_start_s": _round(self._playback_at_s),
                "stt_at_s": _round(self._stt_at_s),
                "memory_at_s": _round(self._memory_at_s),
                "llm_first_token_at_s": _round(self._llm_first_at_s),
                "llm_total_at_s": _round(self._llm_total_at_s),
                "tts_first_audio_at_s": _round(self._tts_first_at_s),
                "turn_total_s": _round(turn_total),
                "complete": self._playback_at_s is not None,
                "logged": self._logged,
            }
        return snap

    def summary(self) -> str:
        snap = self.snapshot()
        parts = [f"turn={snap['turn_id']}"]

        def _add(name: str, key: str, prefix: str = "") -> None:
            value = snap.get(key)
            if value is not None:
                parts.append(f"{name}={prefix}{value:.3f}s")

        _add("stt", "stt_s")
        if snap.get("memory_s") is not None:
            suffix = " skipped" if snap.get("memory_skipped") else ""
            parts.append(f"memory={snap['memory_s']:.3f}s{suffix}")
        _add("llm_first_token", "llm_first_token_s")
        _add("llm_total", "llm_total_s")
        _add("tts_first_audio", "tts_first_audio_s")
        _add("playback_start", "playback_start_s", prefix="+")
        _add("turn_total", "turn_total_s")
        if snap.get("playback_start_s") is None:
            parts.append(f"in_progress={snap.get('turn_total_s', 0.0):.3f}s")
        return "turn timing: " + " ".join(parts)

    def log_summary(self, level: int = logging.INFO) -> None:
        with self._lock:
            if self._logged:
                return
            self._logged = True
            message = self.summary()
        try:
            self.log.log(level, "%s", message)
        except Exception:
            pass
        self._notify()

    # Alias used by tests/callers that prefer an explicit name.
    finalize = log_summary
