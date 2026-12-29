"""Pure-Python JSON protocol for the VRM web renderer (Phase 2, Step 10).

The Qt widget and the WebChannel page exchange JSON strings.  This module is
the single schema/validation boundary: it imports only the standard library so
it can be tested without Qt, a browser, or a VRM model.

Python -> JS commands:
    load_model, hit_test, set_intents, set_mood, set_expression,
    play_gesture, play_clip, stop_clip, play_pose_timeline, stop_pose,
    set_frame, set_fps, set_view, set_lighting, zoom_at, view_preset, set_perf, dispose

JS -> Python events:
    ready, loaded, error, hit, frame_info, model_bounds, load_progress, perf,
    clip_finished, pose_started, pose_stopped, pose_notice, view_state,
    silhouette_mask
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "PROTOCOL_VERSION",
    "Command",
    "Event",
    "ProtocolError",
    "COMMAND_TYPES",
    "EVENT_TYPES",
    "parse_command",
    "parse_event",
]

PROTOCOL_VERSION = 1


class ProtocolError(ValueError):
    """A message is not valid for the VRM JSON protocol."""


def _string(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("must be a non-empty string")
    return value


def _base64_string(value: Any) -> str:
    """Validate and canonicalise a base64 payload (padding included)."""
    if not isinstance(value, str) or not value:
        raise ValueError("must be a non-empty base64 string")
    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("must be valid base64") from exc
    return base64.b64encode(data).decode("ascii")


def _optional_string(value: Any) -> str:
    if value is None:
        return ""
    return _string(value)


def _free_string(value: Any) -> str:
    """Allow an empty string for miss/hit-zone markers."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("must be a string")
    return value


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("must be a finite number")
    return number


def _integer(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("must be an integer")
    return value


def _int_in_range(low: int, high: int) -> Callable[[Any], int]:
    def check(value: Any) -> int:
        number = _integer(value)
        if not low <= number <= high:
            raise ValueError(f"must be between {low} and {high}")
        return number

    return check


def _positive_number(value: Any) -> float:
    number = _number(value)
    if number <= 0:
        raise ValueError("must be greater than zero")
    return number


def _nonnegative_number(value: Any) -> float:
    number = _number(value)
    if number < 0:
        raise ValueError("must be zero or greater")
    return number


def _ratio(value: Any) -> float:
    number = _number(value)
    if not 0.0 <= number <= 1.0:
        raise ValueError("must be between 0 and 1")
    return number


def _number_in_range(low: float, high: float) -> Callable[[Any], float]:
    def check(value: Any) -> float:
        number = _number(value)
        if not low <= number <= high:
            raise ValueError(f"must be between {low:g} and {high:g}")
        return number

    return check


def _hex_color(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("must be a #rrggbb hex color")
    return value.lower()


def _mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("must be a JSON object")
    out: dict[str, Any] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise ValueError("object keys must be strings")
        out[key] = item
    return out


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        raise ValueError("must be a list of strings")
    return [_string(item) for item in value]


def _number_map(value: Any) -> dict[str, float]:
    data = _mapping(value)
    return {key: _number(item) for key, item in data.items()}


def _bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError("must be a boolean")
    return value


def _bone_offsets(value: Any) -> dict[str, dict[str, float]]:
    data = _mapping(value)
    out: dict[str, dict[str, float]] = {}
    for bone, axes in data.items():
        if not isinstance(bone, str) or not bone.strip():
            raise ValueError("bone names must be non-empty strings")
        axis_data = _mapping(axes)
        unknown = set(axis_data) - {"x", "y", "z"}
        if unknown:
            raise ValueError(
                f"bone {bone!r} has unknown axis/axes: {', '.join(sorted(unknown))}"
            )
        out[bone] = {axis: _number(axis_data[axis]) for axis in ("x", "y", "z") if axis in axis_data}
    return out


def _look_at(value: Any) -> dict[str, float]:
    data = _mapping(value)
    unknown = set(data) - {"yaw", "pitch"}
    if unknown:
        raise ValueError(f"unknown look_at field(s): {', '.join(sorted(unknown))}")
    return {name: _number(data[name]) for name in ("yaw", "pitch") if name in data}


def _pose(value: Any) -> dict[str, Any]:
    data = _mapping(value)
    unknown = set(data) - {"bones", "look_at", "expressions", "auto_blink"}
    if unknown:
        raise ValueError(f"unknown pose field(s): {', '.join(sorted(unknown))}")
    out: dict[str, Any] = {}
    if "bones" in data:
        out["bones"] = _bone_offsets(data["bones"])
    if "look_at" in data:
        out["look_at"] = _look_at(data["look_at"])
    if "expressions" in data:
        out["expressions"] = {
            name: _ratio(weight)
            for name, weight in _mapping(data["expressions"]).items()
        }
    if "auto_blink" in data:
        out["auto_blink"] = _bool(data["auto_blink"])
    return out


def _pose_key(value: Any) -> dict[str, Any]:
    data = _mapping(value)
    unknown = set(data) - {"t", "ease", "bones", "expressions", "gaze"}
    if unknown:
        raise ValueError(
            f"unknown timeline key field(s): {', '.join(sorted(unknown))}"
        )
    out: dict[str, Any] = {"t": _nonnegative_number(data.get("t", 0.0))}
    if "ease" in data:
        ease = _string(data["ease"])
        if ease not in ("linear", "smooth", "ease_in", "ease_out", "step"):
            raise ValueError(f"unknown ease {ease!r}")
        out["ease"] = ease
    if "bones" in data:
        out["bones"] = _bone_offsets(data["bones"])
    if "expressions" in data:
        out["expressions"] = {
            name: _ratio(weight)
            for name, weight in _mapping(data["expressions"]).items()
        }
    if "gaze" in data:
        out["gaze"] = _look_at(data["gaze"])
    return out


def _pose_keys(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError("must be an array of timeline keys")
    return [_pose_key(item) for item in value]


def _number_list(value: Any) -> list[float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError("must be an array of numbers")
    return [_number(item) for item in value]


def _position3(value: Any) -> list[float]:
    numbers = _number_list(value)
    if len(numbers) != 3:
        raise ValueError("must contain exactly three numbers")
    return numbers


@dataclass(frozen=True)
class _Message:
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.kind, **self.payload}

    def to_json(self) -> str:
        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )


# Each schema maps a message type to (required fields, optional fields).
# Field values are normalizer/validator callables.
_COMMAND_SCHEMA: dict[
    str, tuple[dict[str, Callable[[Any], Any]], dict[str, Callable[[Any], Any]]]
] = {
    "load_model": (
        {"path": _string},
        {
            "url": _string,
            "profile": _mapping,
            "rest_pose": _bone_offsets,
            "total_bytes": _nonnegative_number,
        },
    ),
    "hit_test": (
        {"x": _number, "y": _number},
        {"precise": _bool},
    ),
    "set_intents": (
        {},
        {
            "additive": _number_map,
            "override": _number_map,
            "pose": _pose,
            "hand_pose": _bone_offsets,
        },
    ),
    "set_mood": (
        {"mood": _string},
        {},
    ),
    "set_expression": (
        {"name": _string},
        {"weight": _ratio},
    ),
    "play_gesture": (
        {"name": _string},
        {"args": _mapping},
    ),
    "play_clip": (
        {"name": _string, "url": _string},
        {"loops": _int_in_range(0, 1000)},
    ),
    "stop_clip": (
        {},
        {},
    ),
    "play_pose_timeline": (
        {"keys": _pose_keys},
        {
            "name": _string,
            "loops": _int_in_range(0, 100000),
            "speed": _positive_number,
            "fade_in_ms": _nonnegative_number,
            "fade_out_ms": _nonnegative_number,
            "max_speed": _positive_number,
        },
    ),
    "stop_pose": (
        {},
        {"immediate": _bool},
    ),
    "set_frame": (
        {"width": _positive_number, "height": _positive_number},
        {"x": _number, "y": _number},
    ),
    "set_fps": (
        {"fps": _int_in_range(1, 240)},
        {},
    ),
    "set_view": (
        {"yaw": _number, "pitch": _number, "zoom": _number},
        {
            "pan_x": _number,
            "pan_y": _number,
            "pan_z": _number,
            "ease_ms": _nonnegative_number,
        },
    ),
    "zoom_at": (
        {"x": _number, "y": _number, "steps": _int_in_range(-100, 100)},
        {},
    ),
    "view_preset": (
        {"name": _string},
        {},
    ),
    "set_perf": (
        {"enabled": _bool},
        {},
    ),
    "set_lighting": (
        {
            "horizontal_angle": _number_in_range(-180.0, 180.0),
            "vertical_angle": _number_in_range(-90.0, 90.0),
            "intensity": _number_in_range(0.0, 2.0),
            "color": _hex_color,
            "ambient_intensity": _number_in_range(0.0, 2.0),
            "fill_intensity": _number_in_range(0.0, 2.0),
            "rim_intensity": _number_in_range(0.0, 2.0),
        },
        {},
    ),
    "dispose": (
        {},
        {},
    ),
}

_EVENT_SCHEMA: dict[
    str, tuple[dict[str, Callable[[Any], Any]], dict[str, Callable[[Any], Any]]]
] = {
    "ready": (
        {"protocol": _int_in_range(1, 1000)},
        {"renderer": _string},
    ),
    "loaded": (
        {"capabilities": _mapping},
        {},
    ),
    "error": (
        {"message": _string},
        {"detail": _optional_string},
    ),
    "hit": (
        {"bone": _free_string},
        {
            "position": _position3,
            "distance": _nonnegative_number,
            "inside": _bool,
            "zone": _free_string,
            "screen_x": _number,
            "screen_y": _number,
        },
    ),
    "frame_info": (
        {"fps": _nonnegative_number},
        {
            "draw_calls": _int_in_range(0, 10_000_000),
            "triangles": _int_in_range(0, 1_000_000_000),
            "width": _positive_number,
            "height": _positive_number,
        },
    ),
    "model_bounds": (
        {
            "x": _nonnegative_number,
            "y": _nonnegative_number,
            "width": _nonnegative_number,
            "height": _nonnegative_number,
        },
        {},
    ),
    "load_progress": (
        {"loaded": _nonnegative_number},
        {"total": _nonnegative_number, "percent": _ratio},
    ),
    "perf": (
        {"name": _string},
        {"data": _mapping},
    ),
    "clip_finished": (
        {"name": _string},
        {},
    ),
    "pose_started": (
        {},
        {"name": _string, "duration": _nonnegative_number},
    ),
    "pose_stopped": (
        {},
        {},
    ),
    # Step 19: a pose/gesture referenced humanoid bones absent from this model;
    # only those bones were skipped, the rest of the pose still applies.
    "pose_notice": (
        {"message": _string},
        {
            "name": _free_string,
            "missing_bones": _string_list,
        },
    ),
    "view_state": (
        {"yaw": _number, "pitch": _number, "zoom": _number},
        {"pan_x": _number, "pan_y": _number, "pan_z": _number},
    ),
    # Step 16h: packed 1-bit alpha coverage for Windows click-through.  Bits are
    # row-major, top-down, MSB first, with zero padding in the final byte.
    "silhouette_mask": (
        {
            "width": _int_in_range(1, 512),
            "height": _int_in_range(1, 512),
            "bits": _base64_string,
            "viewport_width": _positive_number,
            "viewport_height": _positive_number,
        },
        {
            "coverage": _ratio,
            "hash": _free_string,
        },
    ),
}

COMMAND_TYPES = frozenset(_COMMAND_SCHEMA)
EVENT_TYPES = frozenset(_EVENT_SCHEMA)


def _validate_payload(
    label: str,
    kind: str,
    payload: Mapping[str, Any],
    schema: tuple[
        dict[str, Callable[[Any], Any]],
        dict[str, Callable[[Any], Any]],
    ],
) -> dict[str, Any]:
    required, optional = schema
    unknown = set(payload) - set(required) - set(optional)
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ProtocolError(f"{label} {kind!r}: unknown field(s): {names}")

    for name in required:
        if name not in payload:
            raise ProtocolError(f"{label} {kind!r}: missing field {name!r}")

    out: dict[str, Any] = {}
    for name, value in payload.items():
        validator = required.get(name) or optional[name]
        try:
            out[name] = validator(value)
        except (TypeError, ValueError) as exc:
            raise ProtocolError(
                f"{label} {kind!r}: field {name!r}: {exc}"
            ) from exc
    return out


def _decode(raw: str | bytes | Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    if isinstance(raw, (str, bytes)):
        try:
            data = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise ProtocolError(f"invalid JSON: {exc}") from exc
    elif isinstance(raw, Mapping):
        data = dict(raw)
    else:
        raise ProtocolError("message must be a JSON object or JSON text")

    if not isinstance(data, dict):
        raise ProtocolError("message must be a JSON object")
    if any(not isinstance(key, str) for key in data):
        raise ProtocolError("message field names must be strings")
    kind = data.pop("type", None)
    if not isinstance(kind, str) or not kind:
        raise ProtocolError("message field 'type' must be a non-empty string")
    return kind, data


def _parse(
    raw: str | bytes | Mapping[str, Any],
    schema: dict[
        str,
        tuple[dict[str, Callable[[Any], Any]], dict[str, Callable[[Any], Any]]],
    ],
    label: str,
) -> tuple[str, dict[str, Any]]:
    kind, payload = _decode(raw)
    if kind not in schema:
        raise ProtocolError(f"unknown {label} type: {kind!r}")
    return kind, _validate_payload(label, kind, payload, schema[kind])


@dataclass(frozen=True)
class Command(_Message):
    """One Python -> JS command."""

    def __post_init__(self) -> None:
        if self.kind not in COMMAND_TYPES:
            raise ProtocolError(f"unknown command type: {self.kind!r}")
        normalized = _validate_payload(
            "command", self.kind, self.payload, _COMMAND_SCHEMA[self.kind]
        )
        object.__setattr__(self, "payload", normalized)

    @classmethod
    def create(cls, kind: str, **payload: Any) -> Command:
        return cls(kind, payload)

    @classmethod
    def parse(cls, raw: str | bytes | Mapping[str, Any]) -> Command:
        kind, payload = _parse(raw, _COMMAND_SCHEMA, "command")
        return cls(kind, payload)


@dataclass(frozen=True)
class Event(_Message):
    """One JS -> Python event."""

    def __post_init__(self) -> None:
        if self.kind not in EVENT_TYPES:
            raise ProtocolError(f"unknown event type: {self.kind!r}")
        normalized = _validate_payload(
            "event", self.kind, self.payload, _EVENT_SCHEMA[self.kind]
        )
        if self.kind == "silhouette_mask":
            width = int(normalized["width"])
            height = int(normalized["height"])
            expected = (width * height + 7) // 8
            length = len(base64.b64decode(normalized["bits"], validate=True))
            if length != expected:
                raise ProtocolError(
                    "event 'silhouette_mask': field 'bits': "
                    f"{length} bytes do not cover {width}x{height}"
                )
        object.__setattr__(self, "payload", normalized)

    @classmethod
    def create(cls, kind: str, **payload: Any) -> Event:
        return cls(kind, payload)

    @classmethod
    def parse(cls, raw: str | bytes | Mapping[str, Any]) -> Event:
        kind, payload = _parse(raw, _EVENT_SCHEMA, "event")
        return cls(kind, payload)


def parse_command(raw: str | bytes | Mapping[str, Any]) -> Command:
    """Parse and validate one Python -> JS command."""
    return Command.parse(raw)


def parse_event(raw: str | bytes | Mapping[str, Any]) -> Event:
    """Parse and validate one JS -> Python event."""
    return Event.parse(raw)
