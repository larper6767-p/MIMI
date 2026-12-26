"""Step 20 tests: the VRM-first renderer factory and sprite fallback.

Pure-Python: the VRM widget/renderer classes are injected as fake modules so
no Qt, OpenGL, or browser runtime is imported.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from avatar import factory  # noqa: E402
from fakes import FakeRenderer  # noqa: E402


def _inject_vrm(monkeypatch, seen, *, renderer=None, widget_error=None,
                renderer_error=None):
    fake_renderer = renderer or FakeRenderer()

    class FakeWidget:
        def __init__(self, **kw):
            if widget_error:
                raise widget_error
            seen["widget_kw"] = kw

    class FakeVrmRenderer:
        def __init__(self, **kw):
            if renderer_error:
                raise renderer_error
            seen["renderer_kw"] = kw
            seen["instance"] = self

        def __getattr__(self, name):
            # Optional hooks such as set_body_log_enabled/snapshot publisher.
            if name in ("__class__",):
                raise AttributeError(name)
            return getattr(fake_renderer, name)

    widget_mod = types.ModuleType("avatar.vrm_widget")
    widget_mod.VrmWidget = FakeWidget
    renderer_mod = types.ModuleType("avatar.vrm_renderer")
    renderer_mod.VrmRenderer = FakeVrmRenderer
    monkeypatch.setitem(sys.modules, "avatar.vrm_widget", widget_mod)
    monkeypatch.setitem(sys.modules, "avatar.vrm_renderer", renderer_mod)
    return fake_renderer


def test_factory_builds_vrm_renderer(monkeypatch, tmp_path):
    model = tmp_path / "model.vrm"
    model.write_bytes(b"vrm")
    seen = {}
    fake = _inject_vrm(monkeypatch, seen)
    cfg = {
        "version": 1,
        "renderer": "vrm",
        "model": str(model),
        "root": tmp_path,
        "common": {"fps": 24, "body_control": False, "body_log": True},
        "vrm": {"mouth_max": 0.4},
    }

    renderer = factory.create_renderer(cfg, parent="parent")
    assert renderer is seen["instance"]
    assert seen["widget_kw"]["parent"] == "parent"
    kw = seen["renderer_kw"]
    assert kw["model_path"] == model
    assert kw["fps"] == 24
    assert kw["body_enabled"] is False
    assert kw["mouth_max"] == 0.4
    assert fake._body_log_enabled is True


def test_relative_model_path_is_resolved_against_root(tmp_path):
    assert factory._resolve_vrm_model_path(
        {"root": tmp_path, "model": "characters/x.vrm"}
    ) == tmp_path / "characters" / "x.vrm"


def test_default_model_path_is_the_bundled_vrm(tmp_path):
    assert factory._resolve_vrm_model_path({"root": tmp_path}) == (
        tmp_path / "characters" / "MIMI2.vrm"
    )


def test_missing_vrm_model_falls_back_to_sprite_without_importing_qt(
    monkeypatch, tmp_path, caplog
):
    cfg = {"renderer": "vrm", "root": tmp_path, "model": "missing.vrm"}
    with caplog.at_level(logging.WARNING, logger=factory.logger.name):
        renderer = factory.create_renderer(cfg, None)
    assert renderer is None
    assert "falling back to sprites" in caplog.text.lower()


def test_vrm_init_failure_falls_back_to_sprite(monkeypatch, tmp_path, caplog):
    model = tmp_path / "model.vrm"
    model.write_bytes(b"vrm")
    seen = {}
    _inject_vrm(monkeypatch, seen, renderer_error=RuntimeError("boom"))
    cfg = {"renderer": "vrm", "root": tmp_path, "model": str(model)}
    with caplog.at_level(logging.INFO, logger=factory.logger.name):
        renderer = factory.create_renderer(cfg, None)
    assert renderer is None
    assert "falling back to sprites" in caplog.text.lower()


def test_vrm_widget_failure_falls_back_to_sprite(monkeypatch, tmp_path):
    model = tmp_path / "model.vrm"
    model.write_bytes(b"vrm")
    seen = {}
    _inject_vrm(monkeypatch, seen, widget_error=RuntimeError("no widget"))
    cfg = {"renderer": "vrm", "root": tmp_path, "model": str(model)}
    assert factory.create_renderer(cfg, None) is None


def test_unknown_renderer_name_returns_none(caplog):
    with caplog.at_level(logging.WARNING, logger=factory.logger.name):
        renderer = factory.create_renderer({"renderer": "hologram"}, None)
    assert renderer is None
    assert "Unknown renderer" in caplog.text


def test_sprite_renderer_returns_none():
    assert factory.create_renderer({"renderer": "sprite"}, None) is None


def test_sprites_alias_returns_none():
    assert factory.create_renderer({"renderer": "sprites"}, None) is None


def test_no_live2d_fallback_exists(monkeypatch, tmp_path):
    # A removed renderer name must never resurrect the old backend.
    seen = {}
    _inject_vrm(monkeypatch, seen)
    assert factory.create_renderer(
        {"renderer": "live2d", "root": tmp_path}, None
    ) is None


def test_factory_module_does_not_import_qt_or_browser_runtime():
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(ROOT / 'src')!r}); "
        "import avatar.factory; "
        "bad = [m for m in ('PySide6', 'OpenGL', 'playwright') if m in sys.modules]; "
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
