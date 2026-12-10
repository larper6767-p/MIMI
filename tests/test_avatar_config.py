"""Step 8 tests: avatar.json with a read-only live2d.json fallback."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.config import (  # noqa: E402
    avatar_config_path, legacy_live2d_config_path, load_avatar_config,
    write_avatar_config,
)


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def test_avatar_json_wins_when_present(tmp_path):
    _write(avatar_config_path(tmp_path), {"face": {"size": 111}})
    _write(legacy_live2d_config_path(tmp_path), {"face": {"size": 222}})

    assert load_avatar_config(tmp_path) == {"face": {"size": 111}}


def test_missing_avatar_builds_legacy_mapping_in_memory(tmp_path):
    legacy = legacy_live2d_config_path(tmp_path)
    _write(legacy, {"face_renderer": "live2d", "face": {"size": 222}})
    before = legacy.read_bytes()

    assert load_avatar_config(tmp_path) == {
        "face_renderer": "live2d", "face": {"size": 222},
    }
    assert not avatar_config_path(tmp_path).exists()
    assert legacy.read_bytes() == before


def test_malformed_avatar_falls_back_to_legacy(tmp_path):
    avatar_config_path(tmp_path).write_text("{nope", encoding="utf-8")
    _write(legacy_live2d_config_path(tmp_path), {"face": {"size": 222}})

    assert load_avatar_config(tmp_path) == {"face": {"size": 222}}


def test_write_avatar_never_touches_legacy(tmp_path):
    legacy = legacy_live2d_config_path(tmp_path)
    _write(legacy, {"face": {"size": 222}})
    before = legacy.read_bytes()

    written = write_avatar_config(tmp_path, {"face": {"size": 333}})

    assert written == avatar_config_path(tmp_path)
    assert json.loads(written.read_text(encoding="utf-8")) == {
        "face": {"size": 333},
    }
    assert legacy.read_bytes() == before
