"""Pure-Python intent -> VRM target translation (Phase 2, Step 12).

The JSON map (``config/avatar_maps/vrm.json``) owns the native target names and
the measured signs.  This module has no Qt, browser, or three-vrm imports, so
the mapping can be unit-tested and is the single Python-side implementation of
the map.  JavaScript only applies the resulting pose; it never interprets
semantic intent names.

Targets
-------
* bone: add a degree value to one axis of a normalized humanoid bone.  The
  value is converted to radians before it leaves Python.  Multiple entries may
  target the same bone (``head.*`` splits between ``head`` and ``neck``).
* look_at: set the three-vrm ``lookAt`` yaw/pitch in degrees.
* expression: contribute a VRM expression weight.
* expression_bipolar: contribute opposite signed weights to two expressions.
  The shipped map uses ``happy`` for a smile and ``sad`` at partial weight for a
  frown, so a negative smile subtracts from a mood's ``happy`` instead of
  replacing it.

Layering
--------
``additive`` and ``override`` are semantic intent dictionaries.  The override
wins when the same intent appears in both.  Values are clamped to the intent
ranges before translation.  Output contains every mapped target bone (zeros for
bones with no active intent) so the page can replace the previous pose
wholesale.  Expression targets are only emitted when their intent is active;
the page clears expression names that disappear from the next pose.

``expression_layer`` is the mood/crossfade layer supplied by the renderer.  The
final weight per expression is ``clamp(mood + intent, 0, 1)``; the two layers
never replace each other.  With no mood layer the result is identical to the
pre-Step-14 absolute expression pose.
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
    "BoneTarget",
    "BipolarTarget",
    "ExpressionTarget",
    "LookAtTarget",
    "VrmIntentEntry",
    "VrmMap",
    "VrmPose",
    "load_vrm_map",
]

logger = logging.getLogger(__name__)

_AXES = frozenset({"x", "y", "z"})
_LOOK_AT_FIELDS = frozenset({"yaw", "pitch"})
_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MAP_PATH = _REPO_ROOT / "config" / "avatar_maps" / "vrm.json"


def _clamp01(value: float) -> float:
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else value


def _as_float(
    value: Any, field_name: str, source: Path | None, intent_name: str
) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{source or '<map>'}: {intent_name}.{field_name} must be a number"
        ) from exc


@dataclass(frozen=True, slots=True)
class BoneTarget:
    """One intent -> normalized humanoid bone axis contribution."""

    bone: str
    axis: str
    sign: float = 1.0
    scale: float = 1.0
    offset: float = 0.0
    weight: float = 1.0
    center: float | None = None

    def degrees(self, value: float) -> float:
        v = float(value)
        if self.center is not None:
            v -= self.center
        return (self.sign * v * self.scale + self.offset) * self.weight


@dataclass(frozen=True, slots=True)
class LookAtTarget:
    """One intent -> ``vrm.lookAt`` yaw/pitch contribution (degrees)."""

    field: str
    sign: float = 1.0
    scale: float = 1.0
    offset: float = 0.0
    center: float | None = None

    def degrees(self, value: float) -> float:
        v = float(value)
        if self.center is not None:
            v -= self.center
        return self.sign * v * self.scale + self.offset


@dataclass(frozen=True, slots=True)
class ExpressionTarget:
    """One intent -> one VRM expression weight."""

    name: str
    sign: float = 1.0
    scale: float = 1.0
    offset: float = 0.0
    invert: bool = False

    def weight(self, value: float) -> float:
        w = self.sign * float(value) * self.scale + self.offset
        if self.invert:
            # eye.*.open is 1 = fully open; blink* is 1 = fully closed.
            w = 1.0 - w
        return _clamp01(w)


@dataclass(frozen=True, slots=True)
class BipolarTarget:
    """One signed intent -> a positive or negative expression."""

    pos: str
    neg: str
    pos_scale: float = 1.0
    neg_scale: float = 0.5

    def contributions(self, value: float) -> dict[str, float]:
        """Signed contributions to both sides of the pair.

        A positive smile adds ``happy`` and subtracts ``sad``; a negative smile
        subtracts ``happy`` and adds ``sad``.  The final per-expression sum is
        clamped by the caller, which is what lets a mood's ``happy: 0.8``
        survive ``mouth.smile = 0`` and shrink under a negative smile.
        """
        v = float(value)
        return {
            self.pos: v * self.pos_scale,
            self.neg: -v * self.neg_scale,
        }

    def weights(self, value: float) -> dict[str, float]:
        """Absolute pair weights (kept for the Step 12 map tests/API)."""
        return {
            name: _clamp01(weight)
            for name, weight in self.contributions(value).items()
        }


@dataclass(frozen=True, slots=True)
class VrmIntentEntry:
    """A validated ``vrm.json`` intent entry."""

    bones: tuple[BoneTarget, ...] = ()
    look_at: tuple[LookAtTarget, ...] = ()
    expressions: tuple[ExpressionTarget, ...] = ()
    bipolar: BipolarTarget | None = None

    @property
    def target_bones(self) -> set[str]:
        return {target.bone for target in self.bones}

    def apply(
        self,
        intent_name: str,
        value: float,
        pose: VrmPose,
        allowed_bones: set[str] | None,
        allowed_expressions: set[str] | None,
        has_lookat: bool,
        expression_contributions: dict[str, float] | None = None,
    ) -> bool:
        """Fold this entry into *pose*; return whether it drove a blink expr.

        Expressions are accumulated as signed contributions.  The caller
        combines them with the mood layer once, so two intents targeting the
        same expression add instead of overwriting one another.
        """
        applied = False
        blink = False

        for target in self.bones:
            if allowed_bones is not None and target.bone not in allowed_bones:
                continue
            axes = pose.bones.setdefault(target.bone, {"x": 0.0, "y": 0.0, "z": 0.0})
            axes[target.axis] = axes.get(target.axis, 0.0) + math.radians(
                target.degrees(value)
            )
            applied = True

        if has_lookat:
            for target in self.look_at:
                pose.look_at[target.field] = pose.look_at.get(
                    target.field, 0.0
                ) + target.degrees(value)
                applied = True

        for target in self.expressions:
            if allowed_expressions is not None and target.name not in allowed_expressions:
                continue
            if expression_contributions is not None:
                expression_contributions[target.name] = (
                    expression_contributions.get(target.name, 0.0)
                    + target.weight(value)
                )
            applied = True
            blink = blink or target.name.startswith("blink")

        if self.bipolar is not None:
            for name, weight in self.bipolar.contributions(value).items():
                if allowed_expressions is not None and name not in allowed_expressions:
                    continue
                if expression_contributions is not None:
                    expression_contributions[name] = (
                        expression_contributions.get(name, 0.0) + weight
                    )
                applied = True

        if applied and intent_name in (intents.EYE_LEFT_OPEN, intents.EYE_RIGHT_OPEN):
            # The blink controller owns blink* while it feeds those intents.
            pose.auto_blink = not blink
        return blink


@dataclass(slots=True)
class VrmPose:
    """A fully resolved pose payload for ``web/vrm/avatar.js``."""

    bones: dict[str, dict[str, float]] = field(default_factory=dict)
    look_at: dict[str, float] = field(default_factory=dict)
    expressions: dict[str, float] = field(default_factory=dict)
    auto_blink: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "bones": {
                bone: {axis: float(value) for axis, value in axes.items()}
                for bone, axes in self.bones.items()
            },
            "look_at": {name: float(value) for name, value in self.look_at.items()},
            "expressions": {
                name: float(value) for name, value in self.expressions.items()
            },
            "auto_blink": bool(self.auto_blink),
        }


class VrmMap:
    """A validated semantic-intent -> VRM-target map."""

    def __init__(
        self,
        entries: Mapping[str, VrmIntentEntry],
        source: Path | None = None,
        raw: Mapping[str, Any] | None = None,
    ) -> None:
        self.entries: dict[str, VrmIntentEntry] = dict(entries)
        self.source = source
        self.raw: dict[str, Any] = dict(raw or {})
        self._target_bones: set[str] = set()
        self._target_expressions: set[str] = set()
        self._uses_lookat = False
        for entry in self.entries.values():
            self._target_bones.update(entry.target_bones)
            self._target_expressions.update(t.name for t in entry.expressions)
            if entry.bipolar is not None:
                self._target_expressions.update(
                    {entry.bipolar.pos, entry.bipolar.neg}
                )
            if entry.look_at:
                self._uses_lookat = True

    @property
    def rest_pose(self) -> dict[str, Any]:
        """The raw ``rest_pose`` section of the map (degrees)."""
        rest = self.raw.get("rest_pose")
        return dict(rest) if isinstance(rest, Mapping) else {}

    @property
    def idle_gain(self) -> dict[str, float]:
        """Per-intent-group multipliers for director idle motion.

        Groups are ``head``, ``body``, ``chest``, and ``breath``.  Missing or
        invalid entries default to 1.0 so an older map keeps working.
        """
        raw = self.raw.get("idle_gain")
        if not isinstance(raw, Mapping):
            return {}
        out: dict[str, float] = {}
        for group in ("head", "body", "chest", "breath"):
            try:
                value = float(raw.get(group, 1.0))
            except (TypeError, ValueError):
                continue
            if value > 0.0:
                out[group] = value
        return out

    @property
    def target_bones(self) -> set[str]:
        return set(self._target_bones)

    @property
    def target_expressions(self) -> set[str]:
        return set(self._target_expressions)

    @property
    def uses_lookat(self) -> bool:
        return self._uses_lookat

    def available_intents(
        self,
        humanoid_bones: set[str] | None = None,
        expressions: set[str] | None = None,
        has_lookat: bool = True,
    ) -> set[str]:
        """Return intents whose targets exist in the loaded model.

        ``None`` means "assume available" for bots and pure map tests.  The
        renderer passes the real loaded sets so capabilities exactly match what
        JavaScript can apply.
        """
        available: set[str] = set()
        for name, entry in self.entries.items():
            if entry.bones and (
                humanoid_bones is None
                or any(t.bone in humanoid_bones for t in entry.bones)
            ):
                available.add(name)
            if entry.look_at and has_lookat:
                available.add(name)
            if entry.expressions and (
                expressions is None
                or any(t.name in expressions for t in entry.expressions)
            ):
                available.add(name)
            if entry.bipolar is not None and (
                expressions is None
                or (
                    entry.bipolar.pos in expressions
                    and entry.bipolar.neg in expressions
                )
            ):
                available.add(name)
        return available

    def intents_to_pose(
        self,
        additive: Mapping[str, float] | None = None,
        override: Mapping[str, float] | None = None,
        *,
        humanoid_bones: set[str] | None = None,
        expressions: set[str] | None = None,
        has_lookat: bool = True,
        expression_layer: Mapping[str, float] | None = None,
    ) -> VrmPose:
        """Translate an intent stream into one absolute pose payload.

        ``expression_layer`` is the crossfaded mood layer.  For every expression
        name the final weight is ``clamp(mood + signed intent, 0, 1)``; a mood
        contribution therefore survives a zero intent and is reduced by an
        opposite-signed intent instead of being overwritten.
        """
        merged: dict[str, float] = dict(additive or {})
        merged.update(override or {})

        allowed_bones = None if humanoid_bones is None else set(humanoid_bones)
        allowed_expressions = None if expressions is None else set(expressions)

        pose = VrmPose()
        for bone in sorted(self._target_bones):
            if allowed_bones is None or bone in allowed_bones:
                pose.bones[bone] = {"x": 0.0, "y": 0.0, "z": 0.0}
        if has_lookat and self._uses_lookat:
            pose.look_at = {"yaw": 0.0, "pitch": 0.0}

        expression_contributions: dict[str, float] = {}
        for name, raw_value in merged.items():
            if intents.is_raw(name):
                logger.debug("dropping raw VRM intent %r", name)
                continue
            entry = self.entries.get(name)
            if entry is None:
                logger.debug("dropping unknown VRM intent %r", name)
                continue
            try:
                value = intents.clamp_intent(name, float(raw_value))
            except (TypeError, ValueError):
                logger.debug("dropping non-numeric VRM intent %r", name)
                continue
            entry.apply(
                name,
                value,
                pose,
                allowed_bones,
                allowed_expressions,
                has_lookat,
                expression_contributions,
            )

        mood_layer = expression_layer or {}
        for name in sorted(set(mood_layer) | set(expression_contributions)):
            if allowed_expressions is not None and name not in allowed_expressions:
                continue
            pose.expressions[name] = _clamp01(
                float(mood_layer.get(name, 0.0))
                + expression_contributions.get(name, 0.0)
            )

        return pose


def _parse_bone_target(
    spec: Mapping[str, Any],
    source: Path | None,
    intent_name: str,
    *,
    default_bone: str | None = None,
    default_axis: str | None = None,
) -> BoneTarget:
    bone = spec.get("bone", default_bone)
    axis = spec.get("axis", default_axis)
    if not isinstance(bone, str) or not bone.strip():
        raise ValueError(f"{source or '<map>'}: {intent_name} has no bone")
    if not isinstance(axis, str) or axis not in _AXES:
        raise ValueError(f"{source or '<map>'}: {intent_name}.axis must be x, y, or z")
    center_raw = spec.get("center")
    center = (
        None
        if center_raw is None
        else _as_float(center_raw, "center", source, intent_name)
    )
    return BoneTarget(
        bone=bone.strip(),
        axis=axis,
        sign=_as_float(spec.get("sign", 1.0), "sign", source, intent_name),
        scale=_as_float(spec.get("scale", 1.0), "scale", source, intent_name),
        offset=_as_float(spec.get("offset", 0.0), "offset", source, intent_name),
        weight=_as_float(spec.get("weight", 1.0), "weight", source, intent_name),
        center=center,
    )


def _parse_entry(
    intent_name: str, spec: Mapping[str, Any], source: Path | None
) -> VrmIntentEntry | None:
    bones: list[BoneTarget] = []
    look_at: list[LookAtTarget] = []
    expressions: list[ExpressionTarget] = []
    bipolar: BipolarTarget | None = None

    raw_bones = spec.get("bones")
    if raw_bones is not None:
        if not isinstance(raw_bones, list):
            logger.warning(
                "avatar map %s: %s.bones must be an array, ignored",
                source,
                intent_name,
            )
            return None
        for item in raw_bones:
            if not isinstance(item, Mapping):
                logger.warning(
                    "avatar map %s: %s bones entry must be an object, ignored",
                    source,
                    intent_name,
                )
                continue
            try:
                bones.append(
                    _parse_bone_target(item, source, intent_name)
                )
            except ValueError as exc:
                logger.warning("avatar map %s, ignored: %s", source, exc)
    elif "bone" in spec:
        try:
            target = _parse_bone_target(spec, source, intent_name)
        except ValueError as exc:
            logger.warning("avatar map %s, ignored: %s", source, exc)
        else:
            if bool(spec.get("bilateral", False)):
                base = target.bone
                if not base.startswith(("left", "right")):
                    base = base[0].upper() + base[1:]
                    bones.extend(
                        (
                            BoneTarget(
                                bone=f"left{base}",
                                axis=target.axis,
                                sign=target.sign,
                                scale=target.scale,
                                offset=target.offset,
                                weight=target.weight,
                                center=target.center,
                            ),
                            BoneTarget(
                                bone=f"right{base}",
                                axis=target.axis,
                                sign=target.sign,
                                scale=target.scale,
                                offset=target.offset,
                                weight=target.weight,
                                center=target.center,
                            ),
                        )
                    )
                else:
                    bones.append(target)
            else:
                bones.append(target)

    look_field = spec.get("lookat")
    if look_field is not None:
        if not isinstance(look_field, str) or look_field not in _LOOK_AT_FIELDS:
            logger.warning(
                "avatar map %s: %s.lookat must be yaw or pitch, ignored",
                source,
                intent_name,
            )
        else:
            center_raw = spec.get("center")
            try:
                center = (
                    None
                    if center_raw is None
                    else _as_float(center_raw, "center", source, intent_name)
                )
                look_at.append(
                    LookAtTarget(
                        field=look_field,
                        sign=_as_float(
                            spec.get("sign", 1.0), "sign", source, intent_name
                        ),
                        scale=_as_float(
                            spec.get("scale", 1.0), "scale", source, intent_name
                        ),
                        offset=_as_float(
                            spec.get("offset", 0.0), "offset", source, intent_name
                        ),
                        center=center,
                    )
                )
            except ValueError as exc:
                logger.warning("avatar map %s, ignored: %s", source, exc)

    expr_name = spec.get("expression")
    if expr_name is not None:
        if not isinstance(expr_name, str) or not expr_name.strip():
            logger.warning(
                "avatar map %s: %s.expression must be a name, ignored",
                source,
                intent_name,
            )
        else:
            try:
                expressions.append(
                    ExpressionTarget(
                        name=expr_name.strip(),
                        sign=_as_float(
                            spec.get("sign", 1.0), "sign", source, intent_name
                        ),
                        scale=_as_float(
                            spec.get("scale", 1.0), "scale", source, intent_name
                        ),
                        offset=_as_float(
                            spec.get("offset", 0.0), "offset", source, intent_name
                        ),
                        invert=bool(spec.get("invert", False)),
                    )
                )
            except ValueError as exc:
                logger.warning("avatar map %s, ignored: %s", source, exc)

    bipolar_spec = spec.get("expression_bipolar")
    if bipolar_spec is not None:
        if not isinstance(bipolar_spec, Mapping):
            logger.warning(
                "avatar map %s: %s.expression_bipolar must be an object, ignored",
                source,
                intent_name,
            )
        else:
            pos = bipolar_spec.get("pos")
            neg = bipolar_spec.get("neg")
            if not isinstance(pos, str) or not isinstance(neg, str):
                logger.warning(
                    "avatar map %s: %s.expression_bipolar needs pos and neg names",
                    source,
                    intent_name,
                )
            else:
                try:
                    bipolar = BipolarTarget(
                        pos=pos.strip(),
                        neg=neg.strip(),
                        pos_scale=_as_float(
                            bipolar_spec.get("pos_scale", 1.0),
                            "expression_bipolar.pos_scale",
                            source,
                            intent_name,
                        ),
                        neg_scale=_as_float(
                            bipolar_spec.get("neg_scale", 0.5),
                            "expression_bipolar.neg_scale",
                            source,
                            intent_name,
                        ),
                    )
                except ValueError as exc:
                    logger.warning("avatar map %s, ignored: %s", source, exc)

    if not bones and not look_at and not expressions and bipolar is None:
        logger.warning("avatar map %s: %s has no target, ignored", source, intent_name)
        return None
    return VrmIntentEntry(
        bones=tuple(bones),
        look_at=tuple(look_at),
        expressions=tuple(expressions),
        bipolar=bipolar,
    )


def load_vrm_map(path: str | Path | None = None) -> VrmMap:
    """Load and validate a VRM intent map; malformed entries are skipped."""
    p = Path(path) if path is not None else DEFAULT_MAP_PATH
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        logger.warning("[vrm] could not load map %s: %s", p, exc)
        return VrmMap({}, source=p)
    if not isinstance(data, dict):
        logger.warning("[vrm] map %s is not a JSON object", p)
        return VrmMap({}, source=p)
    raw_entries = data.get("intents")
    if not isinstance(raw_entries, Mapping):
        logger.warning("[vrm] map %s has no intents object", p)
        return VrmMap({}, source=p, raw=data)

    entries: dict[str, VrmIntentEntry] = {}
    for intent_name, spec in raw_entries.items():
        if not isinstance(intent_name, str) or intent_name not in intents.INTENTS:
            logger.warning("avatar map %s: unknown intent %r, ignored", p, intent_name)
            continue
        if not isinstance(spec, Mapping):
            logger.warning(
                "avatar map %s: intent %r must be an object, ignored",
                p,
                intent_name,
            )
            continue
        entry = _parse_entry(intent_name, spec, p)
        if entry is not None:
            entries[intent_name] = entry
    return VrmMap(entries, source=p, raw=data)
