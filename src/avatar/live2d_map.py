"""Live2D implementation of the renderer-agnostic avatar intent map.

The JSON file (default: ``config/avatar_maps/live2d.json``) owns the Live2D
parameter names and, crucially, the per-parameter signs.  This module has no
Qt/OpenGL/live2d imports so it can be unit-tested and used from pure code.

Translation rules
-----------------
* ``raw.<Param>`` passes the exact parameter name and value through.
* Known intents are clamped to their documented range, then written as
  ``param = offset + sign * intent * scale``.
* Piecewise entries may use ``pos_scale`` for intent >= 0 and ``neg_scale``
  for intent < 0::

      param = offset + sign * intent * (pos_scale or neg_scale)

  The shipped map does not use this (``mouth.smile`` is identity), but the
  loader keeps the option for future renderers.
* Reverse translation is exact for every forward value and does not clamp.
* Unknown intents are dropped with a debug log.  Unmapped parameters become
  ``raw.<Param>``.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Mapping

from . import intents

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MAP_PATH = _REPO_ROOT / "config" / "avatar_maps" / "live2d.json"


@dataclass(frozen=True, slots=True)
class ParamMapEntry:
    """One intent -> Live2D parameter mapping."""

    param: str
    scale: float = 1.0
    offset: float = 0.0
    sign: float = 1.0
    pos_scale: float | None = None
    neg_scale: float | None = None

    @property
    def piecewise(self) -> bool:
        return self.pos_scale is not None and self.neg_scale is not None

    def to_param(self, intent_value: float) -> float:
        effective = self.sign * float(intent_value)
        if self.piecewise:
            assert self.pos_scale is not None and self.neg_scale is not None
            scale = self.pos_scale if effective >= 0.0 else self.neg_scale
        else:
            scale = self.scale
        return effective * scale + self.offset

    def to_intent(self, param_value: float) -> float:
        delta = float(param_value) - self.offset
        if self.piecewise:
            assert self.pos_scale is not None and self.neg_scale is not None
            # Both scales are positive, so delta and the effective intent
            # share a sign; choose the branch from delta.
            scale = self.pos_scale if delta >= 0.0 else self.neg_scale
        else:
            scale = self.scale
        denominator = scale * self.sign
        if denominator == 0.0:
            raise ValueError(f"cannot invert zero-scale map entry for {self.param!r}")
        return delta / denominator


class Live2DMap:
    """A validated intent <-> Live2D parameter map."""

    def __init__(
        self,
        entries: Mapping[str, ParamMapEntry],
        source: Path | None = None,
    ) -> None:
        self.entries: dict[str, ParamMapEntry] = dict(entries)
        self.source = source
        self._reverse: dict[str, str] = {}
        for intent_name, entry in self.entries.items():
            if entry.param in self._reverse:
                logger.warning(
                    "avatar map %s: duplicate param %r (%s and %s); "
                    "reverse lookup keeps %s",
                    source,
                    entry.param,
                    self._reverse[entry.param],
                    intent_name,
                    self._reverse[entry.param],
                )
                continue
            self._reverse[entry.param] = intent_name

    def intents_to_params(self, values: Mapping[str, float]) -> dict[str, float]:
        """Translate semantic intents to Live2D parameters."""
        out: dict[str, float] = {}
        for intent_name, value in values.items():
            if intents.is_raw(intent_name):
                out[intents.raw_param(intent_name)] = float(value)
                continue
            entry = self.entries.get(intent_name)
            if entry is None:
                logger.debug("dropping unknown avatar intent %r", intent_name)
                continue
            clamped = intents.clamp_intent(intent_name, value)
            out[entry.param] = entry.to_param(clamped)
        return out

    def params_to_intents(self, values: Mapping[str, float]) -> dict[str, float]:
        """Translate Live2D parameters to semantic intents.

        Unmapped parameters are returned as ``raw.<Param>``.  Values are not
        clamped so that a map round-trip is lossless even for out-of-range
        source data.
        """
        out: dict[str, float] = {}
        for param, value in values.items():
            intent_name = self._reverse.get(param)
            if intent_name is None:
                out[intents.raw_name(param)] = float(value)
                continue
            out[intent_name] = self.entries[intent_name].to_intent(float(value))
        return out

    def resolve_lean(self, lean_param: str, lean_sign: float = 1.0) -> tuple[str, float]:
        """Resolve ``config/live2d.json``'s lean target to an intent.

        Returns ``(intent, sign)``; the director should emit
        ``intent = lean_value * sign``.  Only body/chest pitch are valid lean
        targets; anything else falls back to ``body.pitch``.

        ``pitch +`` is chin-up/rotate-back, while the existing raw lean is
        positive when leaning *in* (forward).  The returned sign therefore
        includes the map entry's sign, so a positive director lean becomes a
        negative pitch intent and the map reproduces the existing raw value.
        """
        intent_name = self._reverse.get(str(lean_param))
        if intent_name not in (intents.BODY_PITCH, intents.CHEST_PITCH):
            logger.debug(
                "avatar map: lean_param %r is not body/chest pitch; using body.pitch",
                lean_param,
            )
            intent_name = intents.BODY_PITCH
        entry = self.entries.get(intent_name)
        if entry is None or entry.sign == 0.0:
            return intent_name, float(lean_sign)
        return intent_name, float(lean_sign) / entry.sign


def _as_float(value: object, field: str, path: Path, intent_name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{path}: {intent_name}.{field} must be a number") from exc


def load_map(path: Path | str = DEFAULT_MAP_PATH) -> Live2DMap:
    """Load and validate a Live2D intent map from JSON.

    Malformed individual entries are skipped with a warning so a config typo
    cannot take the avatar down.  A missing/invalid top-level structure is an
    error: that means the file or its schema is wrong.
    """
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{p}: expected a JSON object at the top level")
    raw_entries = data.get("intents")
    if not isinstance(raw_entries, dict):
        raise ValueError(f"{p}: expected an 'intents' object")

    entries: dict[str, ParamMapEntry] = {}
    for intent_name, spec in raw_entries.items():
        if intent_name not in intents.INTENTS:
            logger.warning("avatar map %s: unknown intent %r, ignored", p, intent_name)
            continue
        if not isinstance(spec, dict):
            logger.warning(
                "avatar map %s: intent %r must be an object, ignored",
                p,
                intent_name,
            )
            continue
        param = spec.get("param")
        if not isinstance(param, str) or not param.strip():
            logger.warning(
                "avatar map %s: intent %r has no param, ignored", p, intent_name
            )
            continue
        try:
            scale = _as_float(spec.get("scale", 1.0), "scale", p, intent_name)
            offset = _as_float(spec.get("offset", 0.0), "offset", p, intent_name)
            sign = _as_float(spec.get("sign", 1.0), "sign", p, intent_name)
            pos_raw = spec.get("pos_scale")
            neg_raw = spec.get("neg_scale")
            pos = (
                None
                if pos_raw is None
                else _as_float(pos_raw, "pos_scale", p, intent_name)
            )
            neg = (
                None
                if neg_raw is None
                else _as_float(neg_raw, "neg_scale", p, intent_name)
            )
        except ValueError as exc:
            logger.warning("avatar map %s: %s, ignored", p, exc)
            continue
        if sign == 0.0:
            logger.warning(
                "avatar map %s: intent %r has sign 0, ignored", p, intent_name
            )
            continue
        if (pos is None) != (neg is None):
            logger.warning(
                "avatar map %s: intent %r needs both pos_scale and neg_scale, ignored",
                p,
                intent_name,
            )
            continue
        if pos is None and scale == 0.0:
            logger.warning(
                "avatar map %s: intent %r has scale 0, ignored", p, intent_name
            )
            continue
        if pos is not None and (pos == 0.0 or neg == 0.0):
            logger.warning(
                "avatar map %s: intent %r has a zero piecewise scale, ignored",
                p,
                intent_name,
            )
            continue
        entries[intent_name] = ParamMapEntry(
            param=param.strip(),
            scale=scale,
            offset=offset,
            sign=sign,
            pos_scale=pos,
            neg_scale=neg,
        )
    return Live2DMap(entries, source=p)


@lru_cache(maxsize=8)
def _load_cached(path_str: str, mtime_ns: int, size: int) -> Live2DMap:
    return load_map(Path(path_str))


# The in-code fallback must stay byte-for-byte equivalent to the committed
# config/avatar_maps/live2d.json entries.  A test pins the two together so a
# missing or corrupt file cannot silently change Live2D behaviour.
_BUILTIN_PARAMS: dict[str, tuple[str, float]] = {
    intents.HEAD_YAW: ("ParamAngleX", 1.0),
    intents.HEAD_PITCH: ("ParamAngleY", 1.0),
    intents.HEAD_ROLL: ("ParamAngleZ", -1.0),
    intents.FACE_YAW: ("ParamFaceAngleX", 1.0),
    intents.FACE_PITCH: ("ParamFaceAngleY", 1.0),
    intents.FACE_ROLL: ("ParamFaceAngleZ", 1.0),
    intents.BODY_YAW: ("ParamBodyAngleX0", 1.0),
    intents.BODY_PITCH: ("ParamBodyAngleY0", -1.0),
    intents.BODY_ROLL: ("ParamBodyAngleZ0", 1.0),
    intents.CHEST_YAW: ("ParamChestAngleX", 1.0),
    intents.CHEST_PITCH: ("ParamChestAngleY", -1.0),
    intents.SHOULDERS_YAW: ("ParamShoulderAngleX", -1.0),
    intents.SHOULDERS_PITCH: ("ParamShoulderAngleY", 1.0),
    intents.EYES_X: ("ParamEyeBallX", 1.0),
    intents.EYES_Y: ("ParamEyeBallY", 1.0),
    intents.EYE_LEFT_OPEN: ("ParamEyeLOpen", 1.0),
    intents.EYE_RIGHT_OPEN: ("ParamEyeROpen", 1.0),
    intents.EYE_LEFT_SMILE: ("ParamEyeLSmile", 1.0),
    intents.EYE_RIGHT_SMILE: ("ParamEyeRSmile", 1.0),
    intents.MOUTH_OPEN: ("ParamMouthOpenY", 1.0),
    intents.MOUTH_SMILE: ("ParamMouthForm", 1.0),
    intents.MOUTH_TONGUE_OUT: ("ParamTongueOut", 1.0),
    intents.BREATH: ("ParamBreath", 1.0),
}


def builtin_map() -> Live2DMap:
    """Return the built-in Live2D fallback map.

    Used when ``config/avatar_maps/live2d.json`` is missing or invalid.  Every
    entry uses scale 1.0 and offset 0.0; only the measured/inferred signs differ
    from the identity map.
    """
    return Live2DMap(
        {
            intent_name: ParamMapEntry(param=param, sign=sign)
            for intent_name, (param, sign) in _BUILTIN_PARAMS.items()
        },
        source=None,
    )


def default_map() -> Live2DMap:
    """Return the live2d.json map, reloading when the file changes."""
    p = DEFAULT_MAP_PATH
    st = p.stat()
    return _load_cached(str(p), st.st_mtime_ns, st.st_size)


def intents_to_params(
    values: Mapping[str, float],
    mapping: Live2DMap | None = None,
) -> dict[str, float]:
    """Translate intents using *mapping* (default: live2d.json)."""
    return (mapping if mapping is not None else default_map()).intents_to_params(values)


def params_to_intents(
    values: Mapping[str, float],
    mapping: Live2DMap | None = None,
) -> dict[str, float]:
    """Translate parameters using *mapping* (default: live2d.json)."""
    return (mapping if mapping is not None else default_map()).params_to_intents(values)


def resolve_lean(
    lean_param: str,
    lean_sign: float = 1.0,
    mapping: Live2DMap | None = None,
) -> tuple[str, float]:
    """Resolve a configured lean target using *mapping* (default: live2d.json)."""
    return (mapping if mapping is not None else default_map()).resolve_lean(
        lean_param, lean_sign
    )
