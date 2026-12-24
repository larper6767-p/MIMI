"""Step 20 tests: normalized VRM/sprite avatar configuration.

Only ``avatar.json`` is read; stale flat renderer files (including the removed
``live2d.json``) have no effect.  Unknown renderer names resolve to the sprite
fallback rather than selecting another backend.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.config import (  # noqa: E402
    AVATAR_VERSION,
    DEFAULT_AVATAR_CONFIG,
    avatar_config_path,
    default_avatar_config,
    load_avatar_config,
    normalize_avatar_config,
    write_avatar_config,
)


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def test_defaults_are_vrm_first_and_sprite_is_the_only_fallback():
    cfg = default_avatar_config()
    assert cfg["version"] == AVATAR_VERSION
    assert cfg["renderer"] == "vrm"
    assert cfg["model"] is None
    assert set(cfg) == {"version", "renderer", "model", "common", "vrm"}
    assert "live2d" not in cfg
    assert cfg["common"]["size"] == 400


def test_default_is_a_deep_copy():
    a = default_avatar_config()
    a["common"]["size"] = 1
    a["vrm"]["mouth_max"] = 99
    assert DEFAULT_AVATAR_CONFIG["common"]["size"] == 400
    assert DEFAULT_AVATAR_CONFIG["vrm"]["mouth_max"] == 0.55


def test_missing_avatar_json_returns_defaults(tmp_path):
    cfg = load_avatar_config(tmp_path)
    assert cfg == default_avatar_config()


def test_malformed_avatar_json_returns_defaults(tmp_path):
    avatar_config_path(tmp_path).write_text("{not json", encoding="utf-8")
    cfg = load_avatar_config(tmp_path)
    assert cfg == default_avatar_config()


def test_non_object_avatar_json_returns_defaults(tmp_path):
    avatar_config_path(tmp_path).write_text("[]", encoding="utf-8")
    assert load_avatar_config(tmp_path) == default_avatar_config()


def test_nested_schema_merges_and_preserves_unknown_extras(tmp_path):
    path = avatar_config_path(tmp_path)
    _write(path, {
        "version": 1,
        "renderer": "vrm",
        "model": "characters/custom.vrm",
        "common": {"size": 333, "body_control": False},
        "vrm": {"mouth_max": 0.4, "idle_clips_enabled": False},
        "future_field": {"kept": True},
    })
    cfg = load_avatar_config(tmp_path)
    assert cfg["renderer"] == "vrm"
    assert cfg["model"] == "characters/custom.vrm"
    assert cfg["common"]["size"] == 333
    assert cfg["common"]["body_control"] is False
    assert cfg["common"]["fps"] == 30
    assert cfg["vrm"]["mouth_max"] == 0.4
    assert cfg["vrm"]["idle_clips_enabled"] is False
    assert cfg["vrm"]["gaze_strength"] == 1.0
    assert cfg["future_field"] == {"kept": True}


def test_legacy_renderer_names_and_removed_section_are_ignored(tmp_path):
    _write(avatar_config_path(tmp_path), {
        "renderer": "live2d",
        "live2d": {"scale": 2.0, "invert_eye_x": True},
        "common": {"size": 350},
        "vrm": {"mouth_max": 0.3},
    })
    cfg = load_avatar_config(tmp_path)
    assert cfg["renderer"] == "sprite"
    assert "live2d" not in cfg
    assert cfg["common"]["size"] == 350
    assert cfg["vrm"]["mouth_max"] == 0.3


def test_sprites_alias_and_unknown_renderer_map_to_sprite():
    assert normalize_avatar_config({"renderer": "sprites"})["renderer"] == "sprite"
    assert normalize_avatar_config({"renderer": "wat"})["renderer"] == "sprite"


def test_flat_legacy_file_is_never_read(tmp_path):
    # A pre-Step-8 flat config used to live in live2d.json; it must be ignored.
    (tmp_path / "live2d.json").write_text(
        json.dumps({"face": {"size": 123}, "face_renderer": "live2d"}),
        encoding="utf-8",
    )
    cfg = load_avatar_config(tmp_path)
    assert cfg == default_avatar_config()


def test_write_normalizes_and_roundtrips(tmp_path):
    written = write_avatar_config(tmp_path, {
        "renderer": "sprites",
        "common": {"size": 450},
        "vrm": {"mouth_gain": 1.3},
        "live2d": {"scale": 2.0},
    })
    assert written == avatar_config_path(tmp_path)
    raw = json.loads(written.read_text(encoding="utf-8"))
    assert raw["renderer"] == "sprite"
    assert raw["common"]["size"] == 450
    assert raw["vrm"]["mouth_gain"] == 1.3
    assert "live2d" not in raw
    assert load_avatar_config(tmp_path) == raw


def test_repo_example_is_valid_vrm_config():
    example = json.loads(
        (ROOT / "config" / "avatar.example.json").read_text(encoding="utf-8")
    )
    cfg = normalize_avatar_config(example)
    assert cfg["renderer"] == "vrm"
    assert "live2d" not in cfg


def test_normalize_does_not_mutate_input():
    raw = {"renderer": "vrm", "common": {"size": 450}}
    before = copy.deepcopy(raw)
    normalize_avatar_config(raw)
    assert raw == before
