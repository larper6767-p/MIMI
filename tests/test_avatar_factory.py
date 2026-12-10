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
    cfg = {"face_renderer": "live2d", "model_scale": 2.0}

    assert factory.create_renderer(cfg, parent="parent") is fake
    assert seen == [(cfg, "parent")]


def test_missing_live2d_runtime_returns_none(monkeypatch):
    monkeypatch.setattr(factory, "_load_live2d", lambda: None)

    assert factory.create_renderer({"face_renderer": "live2d"}, None) is None


def test_vrm_falls_back_to_live2d(monkeypatch, caplog):
    fake = FakeRenderer()
    monkeypatch.setattr(
        factory, "_LIVE2D_BUILDER", lambda cfg, parent: fake
    )

    with caplog.at_level(logging.INFO, logger=factory.logger.name):
        renderer = factory.create_renderer({"face_renderer": "vrm"}, None)

    assert renderer is fake
    assert "not implemented yet" in caplog.text


def test_unknown_renderer_name_returns_none(caplog):
    with caplog.at_level(logging.WARNING, logger=factory.logger.name):
        renderer = factory.create_renderer({"face_renderer": "hologram"}, None)

    assert renderer is None
    assert "Unknown face_renderer" in caplog.text


def test_sprites_renderer_returns_none():
    assert factory.create_renderer({"face_renderer": "sprites"}, None) is None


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
