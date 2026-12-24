"""Step 20: release staging ships a clean VRM/sprite config, never user state."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _build_release_module():
    import importlib.util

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
        json.dumps({
            "version": 1, "renderer": "vrm", "model": None,
            "common": {"size": 999}, "vrm": {},
        }),
        encoding="utf-8",
    )
    (src / "avatar.example.json").write_text(
        json.dumps({
            "version": 1, "renderer": "vrm", "model": None,
            "common": {}, "vrm": {},
        }),
        encoding="utf-8",
    )

    stage = tmp_path / "stage"
    stage.mkdir()
    mod.STAGE = stage
    mod.clean_config(src)

    cfg = stage / "config"
    assert not (cfg / "avatar.json").exists()
    assert (cfg / "avatar.example.json").exists()
    assert json.loads((cfg / "pet_state.json").read_text(encoding="utf-8"))[
        "idle_enabled"
    ] is True


def test_build_without_model_writes_sprite_fallback_and_excludes_characters(
    tmp_path, monkeypatch
):
    mod = _build_release_module()
    project = tmp_path / "proj"
    (project / "src").mkdir(parents=True)
    (project / "config").mkdir()
    (project / "tools").mkdir()
    (project / "characters").mkdir()
    (project / "characters" / "MIMI2.vrm").write_bytes(b"vrm")
    (project / "config" / "avatar.example.json").write_text(
        json.dumps(mod.default_avatar_config()), encoding="utf-8"
    )
    monkeypatch.setattr(mod, "ROOT", project)
    mod.STAGE = tmp_path / "stage"
    mod.ZIP_PATH = tmp_path / "stage.zip"

    mod.build(False)

    staged_avatar = mod.STAGE / "config" / "avatar.json"
    cfg = json.loads(staged_avatar.read_text(encoding="utf-8"))
    assert cfg["renderer"] == "sprite"
    assert "live2d" not in cfg
    assert not (mod.STAGE / "characters").exists()
    assert (mod.STAGE / "MODEL_NOT_INCLUDED.txt").exists()
    # No removed Live2D config or source is staged.
    for stale in ("live2d.json", "live2d_moods.json", "emotions.yaml"):
        assert not (mod.STAGE / "config" / stale).exists(), stale
