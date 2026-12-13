"""Avatar configuration with a read-only Live2D legacy fallback.

``config/avatar.json`` is the forward path and uses the nested schema::

    {
      "version": 1,
      "renderer": "live2d",   # live2d | vrm | sprite
      "model": null,          # path; null = renderer default
      "common": {...},
      "live2d": {...},
      "vrm": {}
    }

Older installs only have the flat ``config/live2d.json``.  When ``avatar.json``
is missing we convert that file to the nested shape in memory.  The legacy file
is never rewritten or deleted.  Every caller reads the normalized shape; only
this module knows the flat legacy keys.
"""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

from core.atomic import atomic_write_text

logger = logging.getLogger(__name__)

AVATAR_CONFIG_NAME = "avatar.json"
AVATAR_EXAMPLE_NAME = "avatar.example.json"
LEGACY_LIVE2D_CONFIG_NAME = "live2d.json"
AVATAR_VERSION = 1

DEFAULT_AVATAR_CONFIG: dict[str, Any] = {
    "version": AVATAR_VERSION,
    "renderer": "sprite",
    "model": None,
    "common": {
        "size": 400,
        "size_min": 200,
        "size_max": 900,
        "fps": 30,
        "body_control": True,
        "body_log": False,
        "state_in_prompt": False,
        "behavior_director": True,
        "liveliness": 0.7,
        "lip_sync_enabled": True,
        "lip_sync_offset_ms": 0.0,
        "breath_pause_enabled": True,
        "breath_pause_every": [40.0, 90.0],
        "breath_pause_hold": [1.0, 1.5],
        "motion_budget": {
            "max_head_angle": 8.0,
            "max_eye_offset": 0.5,
            "max_body_drift": 2.0,
            "mood_multiplier": 1.0,
        },
        "idle_loop": True,
        "cursor_follow": True,
    },
    "live2d": {
        "scale": 2.2,
        "offset_x": 0.0,
        "offset_y": 0.35,
        "frame": None,
        "invert_eye_x": False,
        "invert_head_x": False,
        "invert_head_y": False,
        "wink_swap": False,
        "look_invert_x": False,
        "lean_param": "ParamBodyAngleY0",
        "lean_sign": 1.0,
        "scene1_hotkey": "",
        "scene1_loops": 1,
        "idle_physics_enabled": True,
    },
    "vrm": {
        # Step 16h: empty space around the VRM passes clicks to the desktop.
        "click_through": True,
        "click_through_margin_px": 6,
        # Step 18a: the control-panel defaults for the VRM face, gaze, idle
        # clips, and talking gestures.  They live here so a fresh install and
        # "reset to default" resolve real keys, and the panel schema can point
        # at them without guessing.
        "mouth_max": 0.55,
        "mouth_gain": 1.0,
        "mouth_floor": 0.0,
        "lip_sync_offset_ms": 0.0,
        "gaze_strength": 1.0,
        "idle_clips_enabled": True,
        "idle_clip_min_s": 12.0,
        "idle_clip_max_s": 30.0,
        "talking_gestures_enabled": True,
        "talking_gesture_min_s": 3.0,
        "talking_gesture_max_s": 8.0,
        "talking_gesture_gain": 1.0,
    },
}

__all__ = [
    "AVATAR_CONFIG_NAME",
    "AVATAR_EXAMPLE_NAME",
    "AVATAR_VERSION",
    "DEFAULT_AVATAR_CONFIG",
    "LEGACY_LIVE2D_CONFIG_NAME",
    "avatar_config_path",
    "default_avatar_config",
    "legacy_live2d_config_path",
    "load_avatar_config",
    "normalize_avatar_config",
    "write_avatar_config",
]


def avatar_config_path(config_dir: str | Path) -> Path:
    return Path(config_dir) / AVATAR_CONFIG_NAME


def legacy_live2d_config_path(config_dir: str | Path) -> Path:
    return Path(config_dir) / LEGACY_LIVE2D_CONFIG_NAME


def default_avatar_config() -> dict[str, Any]:
    """Return a deep copy of the schema defaults."""
    return copy.deepcopy(DEFAULT_AVATAR_CONFIG)


def _read_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _merge(base: dict[str, Any], incoming: Any) -> dict[str, Any]:
    """Recursively merge ``incoming`` over ``base`` (dicts merge, rest replace)."""
    if not isinstance(incoming, dict):
        return base
    for key, value in incoming.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


def _normalize_renderer(value: Any) -> str:
    name = str(value or "sprite").strip().lower()
    return "sprite" if name == "sprites" else name


def _legacy_to_nested(raw: dict[str, Any]) -> dict[str, Any]:
    """Convert the flat ``live2d.json`` shape to the nested schema."""
    out = default_avatar_config()
    face = raw.get("face") if isinstance(raw.get("face"), dict) else {}
    common = out["common"]
    live2d = out["live2d"]

    out["renderer"] = _normalize_renderer(raw.get("face_renderer", "sprites"))
    model = raw.get("model", raw.get("model_json"))
    if model is not None:
        out["model"] = model

    # legacy face -> common / live2d
    for key in ("size", "size_min", "size_max", "fps"):
        if key in face:
            common[key] = face[key]
    for key in ("scale", "offset_x", "offset_y", "frame"):
        if key in face:
            live2d[key] = face[key]

    # legacy top-level -> common
    for key in (
        "body_control", "body_log", "state_in_prompt", "behavior_director",
        "liveliness", "lip_sync_enabled", "lip_sync_offset_ms",
        "breath_pause_enabled", "breath_pause_every", "breath_pause_hold",
        "idle_loop",
    ):
        if key in raw:
            common[key] = raw[key]
    if isinstance(raw.get("motion_budget"), dict):
        _merge(common["motion_budget"], raw["motion_budget"])

    # legacy top-level -> live2d
    for key in (
        "invert_eye_x", "invert_head_x", "invert_head_y", "wink_swap",
        "look_invert_x", "lean_param", "lean_sign", "scene1_hotkey",
        "scene1_loops", "idle_physics_enabled",
    ):
        if key in raw:
            live2d[key] = raw[key]

    return out


def normalize_avatar_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Return ``raw`` in the nested schema, filling missing defaults.

    Accepts either an already-nested mapping or the flat legacy
    ``live2d.json`` shape.  Unknown top-level keys are preserved.
    """
    if not isinstance(raw, dict):
        return default_avatar_config()

    nested = any(
        key in raw for key in ("common", "live2d", "vrm", "renderer", "version")
    )
    if not nested:
        return _legacy_to_nested(raw)

    out = default_avatar_config()
    out["version"] = int(raw.get("version", AVATAR_VERSION) or AVATAR_VERSION)
    out["renderer"] = _normalize_renderer(
        raw.get("renderer", raw.get("face_renderer", "sprite"))
    )
    if "model" in raw:
        out["model"] = raw["model"]
    elif "model_json" in raw:
        out["model"] = raw["model_json"]

    _merge(out["common"], raw.get("common"))
    _merge(out["live2d"], raw.get("live2d"))
    _merge(out["vrm"], raw.get("vrm"))

    # Keep renderer-specific/non-schema extras (e.g. a future field) intact.
    known = {"version", "renderer", "model", "common", "live2d", "vrm"}
    for key, value in raw.items():
        if key not in known and key not in out:
            out[key] = copy.deepcopy(value)
    return out


def load_avatar_config(config_dir: str | Path) -> dict[str, Any]:
    """Return the normalized avatar config, preferring ``avatar.json``.

    A missing or malformed ``avatar.json`` falls back to the legacy
    ``live2d.json`` in memory.  This function never writes either file.
    """
    config_dir = Path(config_dir)
    avatar_path = avatar_config_path(config_dir)
    if avatar_path.exists():
        try:
            return normalize_avatar_config(_read_json(avatar_path))
        except Exception as exc:
            logger.warning(
                "Could not read %s (%s); falling back to %s",
                avatar_path, exc, LEGACY_LIVE2D_CONFIG_NAME,
            )

    legacy_path = legacy_live2d_config_path(config_dir)
    if legacy_path.exists():
        try:
            return normalize_avatar_config(_read_json(legacy_path))
        except Exception as exc:
            logger.warning("Could not read %s: %s", legacy_path, exc)
    return default_avatar_config()


def write_avatar_config(
    config_dir: str | Path, data: dict[str, Any]
) -> Path:
    """Write ``avatar.json`` in the nested schema; never touch the legacy file."""
    path = avatar_config_path(config_dir)
    normalized = normalize_avatar_config(data)
    atomic_write_text(
        path, json.dumps(normalized, indent=2, ensure_ascii=False) + "\n"
    )
    return path
