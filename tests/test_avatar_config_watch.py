"""Step 20: the Live2D frame-editor watcher is gone.

The VRM renderer owns its camera view; avatar.json is read at startup and
written by the settings panel, with no frame-editor file watcher in the pet
tick.  A stale live2d.json must never be consulted.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("PySide6")


def test_frame_editor_watcher_is_removed():
    import app

    assert not hasattr(app.PetCompanion, "_check_frame_config")
    assert not hasattr(app.PetCompanion, "_avatar_config_mtime")


def test_failed_click_through_restore_retries_on_next_tick(monkeypatch):
    from types import SimpleNamespace
    import app

    attempts = []

    def restore(widget, transparent):
        attempts.append(transparent)
        return len(attempts) == 2

    monkeypatch.setattr(app, "apply_click_through", restore)
    pet = SimpleNamespace(
        _click_through_enabled=False,
        _is_vrm=lambda: False,
        _click_through_active=True,
        _click_through_controller=app.ClickThroughController(),
        _click_through_timer=SimpleNamespace(setInterval=lambda ms: None),
    )
    pet._set_click_through_state = app.Pet._set_click_through_state.__get__(pet)
    app.Pet._tick_click_through(pet)
    assert pet._click_through_active
    app.Pet._tick_click_through(pet)
    assert not pet._click_through_active
    assert attempts == [False, False]


def test_config_loader_ignores_stale_live2d_file(tmp_path):
    from avatar.config import default_avatar_config, load_avatar_config

    (tmp_path / "live2d.json").write_text(
        '{"face_renderer": "live2d", "face": {"frame": {"w": 3}}}',
        encoding="utf-8",
    )
    assert load_avatar_config(tmp_path) == default_avatar_config()
