"""Step 8b tests: nested avatar schema with a read-only live2d.json fallback."""

from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.config import (  # noqa: E402
    DEFAULT_AVATAR_CONFIG, avatar_config_path, default_avatar_config,
    legacy_live2d_config_path, load_avatar_config, normalize_avatar_config,
    write_avatar_config,
)


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def test_legacy_flat_is_converted_to_the_nested_shape(tmp_path):
    _write(legacy_live2d_config_path(tmp_path), {
        "face_renderer": "live2d",
        "face": {
            "size": 321, "size_min": 210, "size_max": 800, "fps": 24,
            "scale": 1.5, "offset_x": 0.1, "offset_y": -0.2,
            "frame": {"x": 1.0, "y": 2.0, "w": 3.0, "h": 4.0},
        },
        "scene1_hotkey": "ctrl+s", "scene1_loops": 2,
        "invert_eye_x": True, "invert_head_x": True, "invert_head_y": True,
        "idle_loop": False,
        "body_control": False, "body_log": True, "state_in_prompt": True,
        "wink_swap": True, "look_invert_x": True,
        "behavior_director": False, "liveliness": 0.3,
        "lean_param": "ParamChestAngleY", "lean_sign": -1.0,
        "breath_pause_enabled": False,
        "breath_pause_every": [10.0, 20.0],
        "breath_pause_hold": [2.0, 3.0],
        "lip_sync_enabled": False, "lip_sync_offset_ms": 50.0,
        "motion_budget": {
            "max_head_angle": 5.0, "max_eye_offset": 0.2,
            "max_body_drift": 1.0,
        },
        "idle_physics_enabled": False,
    })

    assert load_avatar_config(tmp_path) == {
        "version": 1,
        "renderer": "live2d",
        "model": None,
        "common": {
            "size": 321, "size_min": 210, "size_max": 800, "fps": 24,
            "body_control": False, "body_log": True, "state_in_prompt": True,
            "behavior_director": False, "liveliness": 0.3,
            "lip_sync_enabled": False, "lip_sync_offset_ms": 50.0,
            "breath_pause_enabled": False,
            "breath_pause_every": [10.0, 20.0],
            "breath_pause_hold": [2.0, 3.0],
            "motion_budget": {
                "max_head_angle": 5.0, "max_eye_offset": 0.2,
                "max_body_drift": 1.0, "mood_multiplier": 1.0,
            },
            "idle_loop": False,
            "cursor_follow": True,
        },
        "live2d": {
            "scale": 1.5, "offset_x": 0.1, "offset_y": -0.2,
            "frame": {"x": 1.0, "y": 2.0, "w": 3.0, "h": 4.0},
            "invert_eye_x": True, "invert_head_x": True, "invert_head_y": True,
            "wink_swap": True, "look_invert_x": True,
            "lean_param": "ParamChestAngleY", "lean_sign": -1.0,
            "scene1_hotkey": "ctrl+s", "scene1_loops": 2,
            "idle_physics_enabled": False,
        },
        "vrm": {
            "click_through": True, "click_through_margin_px": 6,
            "mouth_max": 0.55, "mouth_gain": 1.0, "mouth_floor": 0.0,
            "lip_sync_offset_ms": 0.0, "gaze_strength": 1.0,
            "idle_clips_enabled": True,
            "idle_clip_min_s": 12.0, "idle_clip_max_s": 30.0,
            "talking_gestures_enabled": True,
            "talking_gesture_min_s": 3.0, "talking_gesture_max_s": 8.0,
            "talking_gesture_gain": 1.0,
        },
    }


def test_avatar_json_wins_when_present(tmp_path):
    _write(avatar_config_path(tmp_path), {
        "version": 1, "renderer": "vrm", "model": "a.vrm",
        "common": {"size": 111}, "live2d": {}, "vrm": {},
    })
    _write(legacy_live2d_config_path(tmp_path), {
        "face_renderer": "live2d", "face": {"size": 222},
    })

    cfg = load_avatar_config(tmp_path)

    assert cfg["renderer"] == "vrm"
    assert cfg["model"] == "a.vrm"
    assert cfg["common"]["size"] == 111


def test_missing_both_returns_schema_defaults(tmp_path):
    assert load_avatar_config(tmp_path) == DEFAULT_AVATAR_CONFIG
    assert load_avatar_config(tmp_path) is not DEFAULT_AVATAR_CONFIG


def test_nested_round_trip_fills_defaults_and_keeps_sections(tmp_path):
    nested = {
        "version": 1,
        "renderer": "vrm",
        "model": "models/companion.vrm",
        "common": {
            "size": 512,
            "motion_budget": {"max_head_angle": 12.0},
        },
        "live2d": {"scale": 3.0, "wink_swap": True},
        "vrm": {"spring_bone": True},
    }

    written = write_avatar_config(tmp_path, nested)
    cfg = load_avatar_config(tmp_path)

    assert written == avatar_config_path(tmp_path)
    assert cfg["version"] == 1
    assert cfg["renderer"] == "vrm"
    assert cfg["model"] == "models/companion.vrm"
    assert cfg["common"]["size"] == 512
    assert cfg["common"]["size_min"] == 200       # default filled in
    assert cfg["common"]["motion_budget"] == {
        "max_head_angle": 12.0, "max_eye_offset": 0.5,
        "max_body_drift": 2.0, "mood_multiplier": 1.0,
    }
    assert cfg["live2d"]["scale"] == 3.0
    assert cfg["live2d"]["wink_swap"] is True
    assert cfg["live2d"]["scene1_loops"] == 1
    assert cfg["vrm"] == {
        "spring_bone": True,
        "click_through": True,
        "click_through_margin_px": 6,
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
    }
    # Saving what was loaded is stable.
    assert normalize_avatar_config(cfg) == cfg


def test_malformed_avatar_falls_back_to_legacy(tmp_path):
    avatar_config_path(tmp_path).write_text("{nope", encoding="utf-8")
    _write(legacy_live2d_config_path(tmp_path), {
        "face_renderer": "live2d", "face": {"size": 222},
    })

    cfg = load_avatar_config(tmp_path)

    assert cfg["renderer"] == "live2d"
    assert cfg["common"]["size"] == 222


def test_write_avatar_never_touches_legacy(tmp_path):
    legacy = legacy_live2d_config_path(tmp_path)
    _write(legacy, {"face_renderer": "live2d", "face": {"size": 222}})
    before = legacy.read_bytes()

    written = write_avatar_config(tmp_path, {
        "version": 1, "renderer": "sprite", "model": None,
        "common": {"size": 333}, "live2d": {}, "vrm": {},
    })

    assert written == avatar_config_path(tmp_path)
    assert json.loads(written.read_text(encoding="utf-8"))["common"]["size"] == 333
    assert legacy.read_bytes() == before


def test_today_live2d_json_normalizes_to_the_pinned_values(tmp_path):
    """Pin the effective values the app used before the nested schema."""
    legacy = legacy_live2d_config_path(tmp_path)
    shutil.copy2(ROOT / "config" / "live2d.json", legacy)
    before = legacy.read_bytes()

    cfg = load_avatar_config(tmp_path)

    assert cfg == {
        "version": 1,
        "renderer": "live2d",
        "model": None,
        "common": {
            "size": 300,
            "size_min": 200,
            "size_max": 900,
            "fps": 30,
            "body_control": True,
            "body_log": True,
            "state_in_prompt": True,
            "behavior_director": True,
            "liveliness": 0.7,
            "lip_sync_enabled": True,
            "lip_sync_offset_ms": 0,
            "breath_pause_enabled": True,
            "breath_pause_every": [40, 90],
            "breath_pause_hold": [1.0, 1.5],
            "motion_budget": {
                "max_head_angle": 10.0,
                "max_eye_offset": 0.5,
                "max_body_drift": 2.5,
                "mood_multiplier": 1.0,
            },
            "idle_loop": True,
            "cursor_follow": True,
        },
        "live2d": {
            "scale": 2.014,
            "offset_x": -0.11,
            "offset_y": -0.763,
            "frame": {
                "x": 0.51, "y": 1.714375, "w": 0.2, "h": 0.2,
            },
            "invert_eye_x": False,
            "invert_head_x": False,
            "invert_head_y": False,
            "wink_swap": False,
            "look_invert_x": False,
            "lean_param": "ParamBodyAngleY0",
            "lean_sign": 1.0,
            "scene1_hotkey": "ctrl+shift+s",
            "scene1_loops": 1,
            "idle_physics_enabled": True,
        },
        "vrm": {
            "click_through": True, "click_through_margin_px": 6,
            "mouth_max": 0.55, "mouth_gain": 1.0, "mouth_floor": 0.0,
            "lip_sync_offset_ms": 0.0, "gaze_strength": 1.0,
            "idle_clips_enabled": True,
            "idle_clip_min_s": 12.0, "idle_clip_max_s": 30.0,
            "talking_gestures_enabled": True,
            "talking_gesture_min_s": 3.0, "talking_gesture_max_s": 8.0,
            "talking_gesture_gain": 1.0,
        },
    }
    assert legacy.read_bytes() == before
    assert not avatar_config_path(tmp_path).exists()


def test_defaults_are_deep_copies():
    a = default_avatar_config()
    a["common"]["size"] = 999
    assert DEFAULT_AVATAR_CONFIG["common"]["size"] == 400
    assert copy.deepcopy(DEFAULT_AVATAR_CONFIG)["common"]["size"] == 400
