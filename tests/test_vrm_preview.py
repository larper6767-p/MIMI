"""Step 11c: the preview must go through VrmRenderer, not the bare widget.

No browser or model file is loaded here.  A fake VrmWidget records the
commands, and the real VrmRenderer applies the configured rest pose when the
loaded signal fires.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytestmark = pytest.mark.gui

pytest.importorskip("PySide6")

from PySide6.QtCore import Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "vrm_preview.py"


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("vrm_preview", TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["vrm_preview"] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeVrmWidget(QWidget):
    """Minimal VrmWidget stand-in with the signals VrmRenderer connects to."""

    ready = Signal()
    loaded = Signal(dict)
    error = Signal(str, str)
    protocol_error = Signal(str)

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.calls = []

    def _record(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))

    def load_model(self, path):
        self._record("load_model", Path(path))

    def set_fps(self, fps):
        self._record("set_fps", fps)

    def set_intents(self, additive=None, override=None, pose=None):
        self._record("set_intents", additive, override, pose=pose)

    def set_mood(self, mood):
        self._record("set_mood", mood)

    def set_expression(self, name, weight=1.0):
        self._record("set_expression", name, weight)

    def play_gesture(self, name, args=None):
        self._record("play_gesture", name, args=args)

    def set_frame(self, width, height, x=None, y=None):
        self._record("set_frame", width, height, x, y)

    def dispose(self):
        self._record("dispose")


def test_preview_uses_vrm_renderer_and_applies_rest_pose(tool, monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication(sys.argv[:1])
    monkeypatch.setattr(tool, "VrmWidget", FakeVrmWidget)
    model = tmp_path / "MIMI2.vrm"
    model.write_bytes(b"not a real model; no browser is started")

    window = tool.VrmPreviewWindow(model)
    try:
        fake = window.view
        assert isinstance(fake, FakeVrmWidget)
        assert type(window.renderer).__name__ == "VrmRenderer"

        fake.ready.emit()
        assert any(
            call[0] == "load_model" and call[1][0] == model
            for call in fake.calls
        )

        fake.loaded.emit(
            {
                "metaVersion": "1",
                "expressions": [],
                "hasLookAt": False,
                "humanoidBones": [],
                "springBoneCount": 0,
                "height": 1.0,
            }
        )
        rest = [
            call for call in fake.calls
            if call[0] == "play_gesture" and call[1][0] == "rest_pose"
        ]
        assert rest, "preview must send the same rest pose as the app"
        bones = rest[0][2]["args"]["bones"]
        assert "leftUpperArm" in bones and "rightUpperArm" in bones
    finally:
        window.renderer.dispose()
        window.close()
        app.processEvents()
