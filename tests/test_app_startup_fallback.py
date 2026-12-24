"""Step 20: app startup cleanly falls back to sprites with no VRM model.

Runs in a fresh subprocess so module import state cannot hide a dependency:
VRM is requested in config with a missing model file, Pet starts, the sprite
``FaceLabel`` is used, and no removed Live2D/Qt-OpenGL modules are loaded or
reachable from the repository.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_SCRIPT = r"""
import importlib.util
import os
import sys
from pathlib import Path

root = Path(os.environ["STEP20_ROOT"])
missing_dir = Path(os.environ["STEP20_TMP"])
sys.path.insert(0, str(root / "src"))

from PySide6.QtWidgets import QApplication
import app

qapp = QApplication.instance() or QApplication([])
missing_model = missing_dir / "does-not-exist.vrm"
assert not missing_model.exists()

# Startup configuration: VRM requested, but its model is absent.
app._avatar_cfg = {
    **app._avatar_cfg,
    "renderer": "vrm",
    "model": str(missing_model),
}
app._FACE_RENDERER = "vrm"

pet = app.Pet(on_click=lambda: None)

assert type(pet.face).__name__ == "FaceLabel", type(pet.face)
assert pet._has_renderer is False
assert pet._is_vrm() is False
# A conversation container with no reported renderer caps also refuses body
# prompt/state injection (no-caps default).
bare_companion = object.__new__(app.PetCompanion)
bare_companion._renderer_caps = None
bare_companion._renderer_caps_getter = None
assert app.PetCompanion._body_renderer_ready(bare_companion) is False

# Removed implementation modules are unreachable from the repository.
for removed in (
    "live2d_face",
    "motion3_player",
    "core.drag_physics",
    "emotion.controller",
    "avatar.live2d_map",
    "tools.live2d_preview",
    "tools.debug.diagnose_live2d",
):
    assert importlib.util.find_spec(removed) is None, removed

# Neither the Live2D runtime nor PyOpenGL was imported on startup.
assert "live2d" not in sys.modules
assert "OpenGL" not in sys.modules
assert "live2d_face" not in sys.modules
assert not any("live2d" in name.lower() for name in sys.modules)
# The missing-model check must short-circuit before importing the VRM widget.
assert "avatar.vrm_widget" not in sys.modules
assert "avatar.vrm_renderer" not in sys.modules

pet.close()
print("STARTUP_FALLBACK_OK")
"""


def test_pet_startup_with_missing_vrm_model_uses_clean_sprite_fallback(tmp_path):
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["SDL_AUDIODRIVER"] = "dummy"
    env["STEP20_ROOT"] = str(ROOT)
    env["STEP20_TMP"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + "\n" + result.stderr
    assert "STARTUP_FALLBACK_OK" in result.stdout


def test_removed_live2d_requirements_and_files_are_absent():
    for rel in (
        "requirements.txt",
        "requirements.lock",
        "requirements-ci.txt",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "live2d" not in text.lower(), rel
        assert "pyopengl" not in text.lower(), rel
    for rel in (
        "src/live2d_face.py",
        "src/motion3_player.py",
        "src/avatar/live2d_map.py",
        "src/core/drag_physics.py",
        "src/emotion/controller.py",
        "config/live2d.json",
        "config/live2d_moods.json",
        "config/emotions.yaml",
        "config/drag_physics.json",
        "tools/live2d_preview.py",
        "characters/marin/live2d",
    ):
        assert not (ROOT / rel).exists(), rel
