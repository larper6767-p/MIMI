"""Step 8b: release staging never ships the user's avatar.json."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _build_release_module():
    path = ROOT / "tools" / "build_release.py"
    spec = importlib.util.spec_from_file_location("build_release", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["build_release"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_clean_config_excludes_user_avatar_and_keeps_the_example(tmp_path):
    mod = _build_release_module()
    src = tmp_path / "config"
    src.mkdir()
    (src / "avatar.json").write_text(
        json.dumps({"version": 1, "renderer": "live2d", "model": None,
                    "common": {"size": 999}, "live2d": {}, "vrm": {}}),
        encoding="utf-8",
    )
    (src / "avatar.example.json").write_text(
        json.dumps({"version": 1, "renderer": "live2d", "model": None,
                    "common": {}, "live2d": {}, "vrm": {}}),
        encoding="utf-8",
    )
    (src / "live2d.json").write_text("{}", encoding="utf-8")

    stage = tmp_path / "stage"
    stage.mkdir()
    mod.STAGE = stage
    mod.clean_config(src)

    cfg = stage / "config"
    assert not (cfg / "avatar.json").exists()
    assert (cfg / "avatar.example.json").exists()
    assert (cfg / "live2d.json").exists()
    assert json.loads((cfg / "pet_state.json").read_text(encoding="utf-8"))[
        "idle_enabled"
    ] is True
