"""Evelyn mood -> VRM expression/intent mapping (Phase 2, Step 14).

``config/vrm_moods.json`` owns the vocabulary: each canonical Evelyn mood name
(the same names as ``config/live2d_moods.json``) maps to VRM preset weights and
a small optional set of non-eye intents.  This module has no Qt, browser, or
three-vrm imports, so the mapping and composition can be unit-tested directly.

The renderer keeps two eased layers per mood:

* expression weights (for example ``happy: 0.8``), and
* semantic intent offsets (for example ``head.pitch: 1.0``).

A mood change does not overwrite the behaviour/lip-sync intent stream.  Each
frame the renderer composes ``clamp(mood_weight + intent_weight, 0, 1)`` for
every expression name.  Crossfading uses the same frame-rate-independent
``1 - exp(-k*dt)`` easing as Live2D, with ``k`` read from this file.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import intents

__all__ = [
    "DEFAULT_CROSSFADE_K",
    "DEFAULT_MOODS_PATH",
    "MoodSpec",
    "VrmMoodMap",
    "compose_expression_weights",
    "ease_weights",
    "load_vrm_moods",
]

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MOODS_PATH = _REPO_ROOT / "config" / "vrm_moods.json"
DEFAULT_CROSSFADE_K = 4.9

# Moods may only use VRM 1.0 preset expressions.  MIMI2 has all of these and no
# custom Fcl_* expressions, so this also keeps the mapping portable.
_PRESET_EXPRESSIONS = frozenset(
    {"happy", "sad", "angry", "relaxed", "surprised", "neutral"}
)

# Optional mood intents are deliberately eye/brow-free.  They are offsets that
# layer additively with the behaviour director and timed body actions.
_ALLOWED_MOOD_INTENTS = frozenset(
    {
        intents.HEAD_YAW,
        intents.HEAD_PITCH,
        intents.HEAD_ROLL,
        intents.BODY_YAW,
        intents.BODY_PITCH,
        intents.BODY_ROLL,
        intents.CHEST_YAW,
        intents.CHEST_PITCH,
        intents.SHOULDERS_YAW,
        intents.SHOULDERS_PITCH,
        intents.MOUTH_SMILE,
    }
)


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else value


@dataclass(frozen=True, slots=True)
class MoodSpec:
    """One validated mood entry."""

    name: str
    expressions: dict[str, float] = field(default_factory=dict)
    intents: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class VrmMoodMap:
    """A validated mood map loaded from ``config/vrm_moods.json``."""

    moods: dict[str, MoodSpec]
    source: Path | None = None
    crossfade_k: float = DEFAULT_CROSSFADE_K

    def mood_names(self) -> list[str]:
        return list(self.moods)

    def spec(self, name: str) -> MoodSpec | None:
        return self.moods.get(str(name).strip().lower())

    def target(self, name: str) -> MoodSpec:
        """Return the requested mood, falling back to idle.

        An unknown name is never allowed to leave the renderer with a stale
        expression layer; idle is the safe zero weight.
        """
        spec = self.spec(name)
        if spec is not None:
            return spec
        idle = self.moods.get("idle")
        if idle is not None:
            return idle
        return MoodSpec("idle")

    def available_moods(self, expressions: set[str] | None = None) -> list[str]:
        """Mood names whose required preset expressions are all present.

        ``expressions=None`` means "assume available" for pre-load
        capabilities and pure tests.  A mood with no preset expressions such as
        ``idle`` is always available.
        """
        out: list[str] = []
        for spec in self.moods.values():
            if expressions is not None and any(
                name not in expressions for name in spec.expressions
            ):
                continue
            out.append(spec.name)
        return out


def _parse_weights(
    value: Any,
    allowed: frozenset[str],
    *,
    source: Path,
    mood_name: str,
    section: str,
    clamp_intent: bool = False,
) -> dict[str, float]:
    if not isinstance(value, Mapping):
        if value is not None:
            logger.warning(
                "%s: %s.%s must be an object; ignoring", source, mood_name, section
            )
        return {}

    out: dict[str, float] = {}
    for raw_name, raw_value in value.items():
        name = str(raw_name)
        if name.startswith("_"):
            continue
        if name not in allowed:
            logger.warning(
                "%s: %s.%s.%s is not an allowed VRM mood target; skipping",
                source,
                mood_name,
                section,
                name,
            )
            continue
        try:
            weight = float(raw_value)
        except (TypeError, ValueError):
            logger.warning(
                "%s: %s.%s.%s must be a number; skipping",
                source,
                mood_name,
                section,
                name,
            )
            continue
        if not math.isfinite(weight):
            logger.warning(
                "%s: %s.%s.%s must be finite; skipping",
                source,
                mood_name,
                section,
                name,
            )
            continue
        if clamp_intent:
            weight = intents.clamp_intent(name, weight)
        else:
            weight = _clamp01(weight)
        if abs(weight) > 1e-9:
            out[name] = weight
    return out


def load_vrm_moods(path: str | Path | None = None) -> VrmMoodMap:
    """Load and validate the mood map.  A bad file degrades to idle only."""
    source = Path(path) if path is not None else DEFAULT_MOODS_PATH
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError:
        logger.error("VRM mood map not found: %s; using idle only", source)
        return VrmMoodMap({"idle": MoodSpec("idle")}, source=source)
    except (OSError, ValueError) as exc:
        logger.error("Could not read VRM mood map %s: %s; using idle only", source, exc)
        return VrmMoodMap({"idle": MoodSpec("idle")}, source=source)

    if not isinstance(raw, Mapping):
        logger.error("VRM mood map %s must contain a JSON object; using idle only", source)
        return VrmMoodMap({"idle": MoodSpec("idle")}, source=source)

    try:
        crossfade_k = float(raw.get("crossfade_k", DEFAULT_CROSSFADE_K))
    except (TypeError, ValueError):
        crossfade_k = DEFAULT_CROSSFADE_K
    if not math.isfinite(crossfade_k) or crossfade_k <= 0.0:
        logger.warning(
            "%s: crossfade_k must be a positive number; using %.1f",
            source,
            DEFAULT_CROSSFADE_K,
        )
        crossfade_k = DEFAULT_CROSSFADE_K

    raw_moods = raw.get("moods")
    if not isinstance(raw_moods, Mapping):
        logger.error("VRM mood map %s has no moods object; using idle only", source)
        return VrmMoodMap(
            {"idle": MoodSpec("idle")}, source=source, crossfade_k=crossfade_k
        )

    moods: dict[str, MoodSpec] = {}
    for raw_name, raw_cfg in raw_moods.items():
        name = str(raw_name).strip().lower()
        if not name or name.startswith("_") or not isinstance(raw_cfg, Mapping):
            continue
        moods[name] = MoodSpec(
            name,
            expressions=_parse_weights(
                raw_cfg.get("expressions"),
                _PRESET_EXPRESSIONS,
                source=source,
                mood_name=name,
                section="expressions",
            ),
            intents=_parse_weights(
                raw_cfg.get("intents"),
                _ALLOWED_MOOD_INTENTS,
                source=source,
                mood_name=name,
                section="intents",
                clamp_intent=True,
            ),
        )

    if "idle" not in moods:
        logger.warning("%s: no idle mood entry; adding an empty idle", source)
        moods["idle"] = MoodSpec("idle")

    logger.info(
        "VRM moods: %s (crossfade k=%.1f/s)", ", ".join(moods), crossfade_k
    )
    return VrmMoodMap(moods, source=source, crossfade_k=crossfade_k)


def compose_expression_weights(
    mood_weights: Mapping[str, float],
    intent_weights: Mapping[str, float],
) -> dict[str, float]:
    """Return ``clamp(mood + intent, 0, 1)`` for every expression name.

    The sum is deliberately per expression, not layer replacement: a mood's
    ``happy`` and the intent stream's ``mouth.smile`` both contribute, and a
    negative smile subtracts from the mood's ``happy`` instead of overwriting
    it.  ``sad`` receives the opposite signed contribution.
    """
    out: dict[str, float] = {}
    for name in sorted(set(mood_weights) | set(intent_weights)):
        value = float(mood_weights.get(name, 0.0)) + float(
            intent_weights.get(name, 0.0)
        )
        out[name] = _clamp01(value)
    return out


def ease_weights(
    current: Mapping[str, float],
    target: Mapping[str, float],
    dt: float,
    k: float = DEFAULT_CROSSFADE_K,
) -> dict[str, float]:
    """Ease every expression/intent weight toward its target.

    Missing target keys fade to zero, so changing moods crossfades out the old
    expression instead of leaving it pinned.  The easing matches Live2D's
    ``1 - exp(-k*dt)`` smoothing.
    """
    alpha = 1.0 - math.exp(-float(k) * max(0.0, float(dt)))
    out: dict[str, float] = {}
    for name in sorted(set(current) | set(target)):
        cur = float(current.get(name, 0.0))
        tgt = float(target.get(name, 0.0))
        value = cur + (tgt - cur) * alpha
        if abs(value) < 1e-6 and abs(tgt) < 1e-6:
            continue
        out[name] = value
    return out
