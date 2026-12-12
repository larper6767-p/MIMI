"""VRM-specific mouth shaping for lip sync (Phase 2, Step 16d).

The shared :mod:`lipsync` tracker was tuned for Live2D: it raises every frame
to ``min_open`` and smooths with a per-tick alpha.  VRM needs different rules:

* a hard cap on the mouth expression weight (``mouth_max``),
* a noise gate (``mouth_floor``) so silence is exactly closed,
* frame-rate independent attack/release,
* a small, deterministic viseme blend on top of ``aa``.

Everything here is pure (no Qt, no clock, no pygame) so the series can be
tested numerically with a fake clock.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = [
    "DEFAULT_MOUTH_MAX",
    "DEFAULT_MOUTH_GAIN",
    "DEFAULT_MOUTH_FLOOR",
    "DEFAULT_ATTACK_S",
    "DEFAULT_RELEASE_S",
    "VISEME_CYCLE",
    "VISEME_RATIO",
    "VISEME_MIN_GATE",
    "MAX_FRAME_JUMP",
    "MouthFrame",
    "VrmMouthShaper",
    "smooth_toward",
]

DEFAULT_MOUTH_MAX = 0.55
DEFAULT_MOUTH_GAIN = 1.0
DEFAULT_MOUTH_FLOOR = 0.0
# 60 ms attack / 120 ms release: fast enough for syllables, slow enough that a
# 30 fps tick never moves the mouth more than MAX_FRAME_JUMP.
DEFAULT_ATTACK_S = 0.06
DEFAULT_RELEASE_S = 0.12
# Secondary mouth shapes tried in this fixed order when the model has them.
VISEME_CYCLE = ("oh", "ou", "ih", "ee")
VISEME_RATIO = 0.35
VISEME_MIN_GATE = 0.35
# Documented worst-case single-tick change at the default settings / 30 fps.
MAX_FRAME_JUMP = 0.25
# Below this the mouth is snapped shut so silence is exactly 0, not asymptotic.
_ZERO_EPS = 0.004


def smooth_toward(
    current: float,
    target: float,
    dt: float,
    attack_s: float,
    release_s: float,
) -> float:
    """Exponential approach with dt-scaled time constants.

    ``alpha = 1 - exp(-dt / tau)`` composes exactly across ticks, so a 30 fps
    and a 60 fps run reach the same value for a constant target.
    """
    dt = max(0.0, float(dt))
    if dt <= 0.0:
        return float(current)
    tau = attack_s if target > current else release_s
    if tau <= 0.0:
        return float(target)
    alpha = 1.0 - math.exp(-dt / tau)
    return float(current) + (float(target) - float(current)) * alpha


def _gate(raw: float, floor: float) -> float:
    value = max(0.0, min(1.0, float(raw)))
    if floor > 0.0:
        if value <= floor:
            return 0.0
        value = (value - floor) / (1.0 - floor)
    return value


@dataclass(frozen=True)
class MouthFrame:
    """One tick of mouth output.

    ``open`` is the ``aa`` weight (what ``mouth.open`` maps to); ``viseme`` /
    ``viseme_weight`` are an optional second shape.  ``open + viseme_weight``
    never exceeds the configured ``mouth_max``.
    """

    open: float = 0.0
    viseme: str = ""
    viseme_weight: float = 0.0

    @property
    def total(self) -> float:
        return self.open + self.viseme_weight


class VrmMouthShaper:
    """Envelope frame -> capped, gated, smoothed VRM mouth weights."""

    def __init__(
        self,
        *,
        mouth_max: float = DEFAULT_MOUTH_MAX,
        mouth_gain: float = DEFAULT_MOUTH_GAIN,
        mouth_floor: float = DEFAULT_MOUTH_FLOOR,
        attack_s: float = DEFAULT_ATTACK_S,
        release_s: float = DEFAULT_RELEASE_S,
    ) -> None:
        self.mouth_max = max(0.0, min(1.0, float(mouth_max)))
        self.mouth_gain = max(0.0, float(mouth_gain))
        self.mouth_floor = max(0.0, min(0.999, float(mouth_floor)))
        self.attack_s = max(1e-4, float(attack_s))
        self.release_s = max(1e-4, float(release_s))
        self._current = 0.0

    def reset(self) -> None:
        self._current = 0.0

    @property
    def current(self) -> float:
        return self._current

    def target_for(self, raw: float | None) -> float:
        if raw is None:
            return 0.0
        gate = _gate(raw, self.mouth_floor)
        if gate <= 0.0:
            return 0.0
        return min(self.mouth_max, self.mouth_max * self.mouth_gain * gate**1.5)

    def update(
        self,
        raw: float | None,
        dt: float,
        available: set[str] | None = None,
    ) -> MouthFrame:
        """Advance one tick and return the mouth weights.

        ``raw`` is the envelope value at the current playback position (or
        ``None`` when there is nothing to track).  ``available`` is the set of
        expression names the loaded model actually has; missing visemes are
        skipped instead of emitting dead weights.
        """
        target = self.target_for(raw)
        self._current = smooth_toward(
            self._current, target, dt, self.attack_s, self.release_s
        )
        self._current = max(0.0, min(self.mouth_max, self._current))
        if target <= 0.0 and self._current < _ZERO_EPS:
            self._current = 0.0
        if self._current <= 0.0:
            return MouthFrame()

        gate = 0.0 if raw is None else _gate(raw, self.mouth_floor)
        if gate < VISEME_MIN_GATE:
            return MouthFrame(open=self._current)
        cycle = [
            name for name in VISEME_CYCLE
            if available is None or name in available
        ]
        if not cycle:
            return MouthFrame(open=self._current)
        band = min(len(cycle) - 1, int(gate * len(cycle)))
        viseme = cycle[band]
        if available is not None and "aa" not in available:
            # No aa on this model: put the whole budget on the viseme.
            return MouthFrame(open=0.0, viseme=viseme,
                              viseme_weight=self._current)
        weight = self._current * VISEME_RATIO
        return MouthFrame(
            open=self._current - weight,
            viseme=viseme,
            viseme_weight=weight,
        )
