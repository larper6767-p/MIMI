"""Avatar configuration for the VRM renderer and sprite fallback.

``config/avatar.json`` is the forward path and uses the nested schema::

    {
      "version": 1,
      "renderer": "vrm",    # vrm | sprite
      "model": null,        # path; null = renderer default
      "common": {...},
      "vrm": {...}
    }

VRM is the primary renderer.  Sprite mode is the only fallback and needs no
model files.  Unknown renderer names are rejected by the factory and fall back
to sprites as well.
"""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

from core.atomic import atomic_write_text
from avatar.lighting import DEFAULT_LIGHTING

logger = logging.getLogger(__name__)

AVATAR_CONFIG_NAME = "avatar.json"
AVATAR_EXAMPLE_NAME = "avatar.example.json"
AVATAR_VERSION = 1

DEFAULT_AVATAR_CONFIG: dict[str, Any] = {
    "version": AVATAR_VERSION,
    "renderer": "vrm",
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
        # VRoid Photo Booth-style directional key light plus support fills.
        "lighting": copy.deepcopy(DEFAULT_LIGHTING),
    },
}

__all__ = [
    "AVATAR_CONFIG_NAME",
    "AVATAR_EXAMPLE_NAME",
    "AVATAR_VERSION",
    "DEFAULT_AVATAR_CONFIG",
    "avatar_config_path",
    "default_avatar_config",
    "load_avatar_config",
    "normalize_avatar_config",
    "write_avatar_config",
]


def avatar_config_path(config_dir: str | Path) -> Path:
    return Path(config_dir) / AVATAR_CONFIG_NAME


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
    name = str(value or "vrm").strip().lower()
    if name == "sprites":
        name = "sprite"
    # Only VRM and sprite fallback remain.  A stale/unknown config value is
    # treated as the safe sprite fallback rather than resurrecting another
    # backend.
    return name if name in ("vrm", "sprite") else "sprite"


def normalize_avatar_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Return ``raw`` in the nested schema, filling missing defaults.

    Unknown top-level keys are preserved.  Legacy renderer names and stale
    sections are ignored.
    """
    if not isinstance(raw, dict):
        return default_avatar_config()

    out = default_avatar_config()
    out["version"] = int(raw.get("version", AVATAR_VERSION) or AVATAR_VERSION)
    out["renderer"] = _normalize_renderer(
        raw.get("renderer", raw.get("face_renderer", "vrm"))
    )
    if "model" in raw:
        out["model"] = raw["model"]
    elif "model_json" in raw:
        out["model"] = raw["model_json"]

    _merge(out["common"], raw.get("common"))
    _merge(out["vrm"], raw.get("vrm"))

    # Keep non-schema extras (e.g. a future field) intact, but drop the old
    # renderer-specific section if it is present in an older config file.
    known = {"version", "renderer", "face_renderer", "model", "model_json",
             "common", "vrm"}
    for key, value in raw.items():
        if key not in known and key not in out and key != "live2d":
            out[key] = copy.deepcopy(value)
    return out


def load_avatar_config(config_dir: str | Path) -> dict[str, Any]:
    """Return the normalized avatar config from ``avatar.json``.

    A missing or malformed ``avatar.json`` returns the schema defaults.  This
    function never writes the file.
    """
    config_dir = Path(config_dir)
    avatar_path = avatar_config_path(config_dir)
    if avatar_path.exists():
        try:
            return normalize_avatar_config(_read_json(avatar_path))
        except Exception as exc:
            logger.warning(
                "Could not read %s (%s); using avatar defaults",
                avatar_path, exc,
            )
    return default_avatar_config()


def write_avatar_config(
    config_dir: str | Path, data: dict[str, Any]
) -> Path:
    """Write ``avatar.json`` in the normalized nested schema."""
    path = avatar_config_path(config_dir)
    normalized = normalize_avatar_config(data)
    atomic_write_text(
        path, json.dumps(normalized, indent=2, ensure_ascii=False) + "\n"
    )
    return path
