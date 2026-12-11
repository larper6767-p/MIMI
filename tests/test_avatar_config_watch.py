"""Step 8b: the running pet adopts frames before/after avatar.json exists."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("PySide6")

from core.framing import Frame  # noqa: E402


class _Face:
    def __init__(self) -> None:
        self.applied: list[Frame] = []

    def apply_frame(self, frame, width, height=None):
        self.applied.append(frame)
        return True


class _Pet:
    pass


def _pet(app):
    pet = _Pet()
    pet._use_live2d = True
    pet.face = _Face()
    pet._frame = Frame(0.0, 0.0, 1.0, 1.0)
    pet._face_size = 400.0
    pet._face_height_px = 400.0
    pet._apply_layout = lambda: None
    pet._avatar_config_mtime = app.Pet._avatar_config_mtime.__get__(pet)
    pet._check_frame_config = app.Pet._check_frame_config.__get__(pet)
    return pet


def _write(path: Path, data: dict, mtime: float) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")
    os.utime(path, (mtime, mtime))


def test_watcher_tolerates_missing_config_and_adopts_first_write(
    tmp_path, monkeypatch
):
    import app

    monkeypatch.setattr(app, "CONFIG_DIR", tmp_path)
    pet = _pet(app)

    # Neither avatar.json nor live2d.json exists yet: no crash, no change.
    pet._check_frame_config()
    assert pet._frame == Frame(0.0, 0.0, 1.0, 1.0)

    # The legacy file is the fallback until the first write.
    now = time.time()
    _write(tmp_path / "live2d.json", {
        "face_renderer": "live2d",
        "face": {"frame": {"x": 0.0, "y": 0.0, "w": 2.0, "h": 2.0}},
    }, now + 1)
    pet._check_frame_config()
    assert pet._frame == Frame(0.0, 0.0, 2.0, 2.0)

    # avatar.json appears (first frame-editor write) and wins from then on.
    _write(tmp_path / "avatar.json", {
        "version": 1,
        "renderer": "live2d",
        "model": None,
        "common": {},
        "live2d": {"frame": {"x": 0.0, "y": 0.0, "w": 3.0, "h": 3.0}},
        "vrm": {},
    }, now + 2)
    pet._check_frame_config()
    assert pet._frame == Frame(0.0, 0.0, 3.0, 3.0)
