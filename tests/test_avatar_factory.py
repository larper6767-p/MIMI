"""Step 4 tests: the renderer factory.

These are pure-Python tests.  The Live2D builder is injected, so no Qt, OpenGL,
or live2d runtime is imported.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from avatar import factory  # noqa: E402
from fakes import FakeRenderer  # noqa: E402


def test_factory_builds_the_live2d_renderer(monkeypatch):
    fake = FakeRenderer()
    seen = []

    def _builder(cfg, parent):
        seen.append((cfg, parent))
        return fake

    monkeypatch.setattr(factory, "_LIVE2D_BUILDER", _builder)
    cfg = {
        "version": 1, "renderer": "live2d", "model": None,
        "common": {}, "live2d": {}, "vrm": {},
        "model_scale": 2.0,
    }

    assert factory.create_renderer(cfg, parent="parent") is fake
    assert seen == [(cfg, "parent")]


def test_missing_live2d_runtime_returns_none(monkeypatch):
    monkeypatch.setattr(factory, "_load_live2d", lambda: None)

    assert factory.create_renderer({"renderer": "live2d"}, None) is None


def test_vrm_falls_back_to_live2d_when_build_fails(monkeypatch, caplog):
    """When _build_vrm returns None, factory falls through to Live2D.

    Step 11 implements the VRM renderer.  This test now patches _build_vrm to
    return None to simulate any VRM init failure (missing QApplication, missing
    model, etc.) and verifies the Live2D fallback still works.  The old
    "not implemented yet" log no longer exists.
    """
    fake = FakeRenderer()
    monkeypatch.setattr(factory, "_build_vrm", lambda cfg, parent: None)
    monkeypatch.setattr(
        factory, "_LIVE2D_BUILDER", lambda cfg, parent: fake
    )

    with caplog.at_level(logging.INFO, logger=factory.logger.name):
        renderer = factory.create_renderer({"renderer": "vrm"}, None)

    assert renderer is fake
    assert "falling back" in caplog.text.lower()


def test_unknown_renderer_name_returns_none(caplog):
    with caplog.at_level(logging.WARNING, logger=factory.logger.name):
        renderer = factory.create_renderer({"renderer": "hologram"}, None)

    assert renderer is None
    assert "Unknown renderer" in caplog.text


def test_sprite_renderer_returns_none():
    assert factory.create_renderer({"renderer": "sprite"}, None) is None


def test_legacy_sprites_alias_returns_none():
    assert factory.create_renderer({"renderer": "sprites"}, None) is None


def test_live2d_builder_reads_the_nested_sections(monkeypatch, tmp_path):
    seen = {}

    class FakeWidget:
        def __init__(self, model_json, moods_json, **kw):
            seen["model_json"] = model_json
            seen["kw"] = kw

        def set_body_log_enabled(self, value):
            seen["body_log"] = value

        def set_model_scale(self, value):
            seen["scale"] = value

        def set_model_offset(self, x, y):
            seen["offset"] = (x, y)

        def set_fps(self, value):
            seen["fps"] = value

    monkeypatch.setattr(factory, "_load_live2d", lambda: FakeWidget)
    cfg = {
        "version": 1,
        "renderer": "live2d",
        "model": "models/a.model3.json",
        "root": tmp_path,
        "common": {
            "fps": 24,
            "body_control": False,
            "body_log": True,
            "liveliness": 0.4,
            "breath_pause_enabled": False,
            "breath_pause_every": [1.0, 2.0],
            "breath_pause_hold": [3.0, 4.0],
            "lip_sync_enabled": False,
            "lip_sync_offset_ms": 5.0,
            "motion_budget": {"max_head_angle": 7.0},
        },
        "live2d": {
            "invert_eye_x": True,
            "invert_head_x": True,
            "invert_head_y": True,
            "wink_swap": True,
            "look_invert_x": True,
            "lean_param": "ParamAngleX",
            "lean_sign": -1.0,
        },
        "vrm": {},
        "idle_enabled": False,
        "behavior_director_enabled": False,
        "max_simultaneous_fx": 5,
        "model_scale": 1.5,
        "model_offset": (0.1, 0.2),
    }

    assert factory._build_live2d(cfg, None) is not None

    kw = seen["kw"]
    assert seen["model_json"] == tmp_path / "models" / "a.model3.json"
    assert kw["body_enabled"] is False
    assert kw["idle_enabled"] is False
    assert kw["invert_eye_x"] is True
    assert kw["invert_head_x"] is True
    assert kw["invert_head_y"] is True
    assert kw["wink_swap"] is True
    assert kw["look_invert_x"] is True
    assert kw["max_simultaneous_fx"] == 5
    assert kw["behavior_director_enabled"] is False
    assert kw["liveliness"] == 0.4
    assert kw["lean_param"] == "ParamAngleX"
    assert kw["lean_sign"] == -1.0
    assert kw["breath_pause_enabled"] is False
    assert kw["breath_pause_every"] == (1.0, 2.0)
    assert kw["breath_pause_hold"] == (3.0, 4.0)
    assert kw["lip_sync_enabled"] is False
    assert kw["lip_sync_offset_ms"] == 5.0
    assert kw["motion_budget"].max_head_angle == 7.0
    assert seen["body_log"] is True
    assert seen["scale"] == 1.5
    assert seen["offset"] == (0.1, 0.2)
    assert seen["fps"] == 24


def test_factory_module_does_not_import_qt_or_live2d():
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(ROOT / 'src')!r}); "
        "import avatar.factory; "
        "bad = [m for m in ('PySide6', 'live2d', 'OpenGL') if m in sys.modules]; "
        "assert not bad, bad"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
