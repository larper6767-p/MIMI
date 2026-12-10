"""Step 2 tests: the pure renderer abstraction.

No Qt, OpenGL, or live2d imports at module import time.  The Live2D
conformance test imports the widget lazily and is skipped only when PySide6 is
not installed; the protocol itself must stay importable in a bare environment.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from avatar.renderer import AvatarRenderer, Capabilities  # noqa: E402
from fakes import FakeRenderer  # noqa: E402

EXPECTED_METHODS = {
    "update_art",
    "apply_frame",
    "visible_frame",
    "set_model_scale",
    "set_model_offset",
    "get_model_scale",
    "get_model_offset",
    "px_per_unit",
    "hit_test",
    "feed_cursor",
    "set_idle_enabled",
    "set_fps",
    "set_behavior_director",
    "set_liveliness",
    "note_speech_start",
    "set_mouth_envelope",
    "clear_mouth_envelope",
    "apply_body_actions",
    "set_intents",
    "play_touch_gesture",
    "play_motion",
    "stop_motion",
    "motion_is_playing",
    "motion_names",
    "known_moods",
    "capabilities",
    "reload_emotions",
    "is_body_enabled",
    "set_body_log_enabled",
    "set_snapshot_publisher",
    "set_drag_physics_enabled",
    "dispose",
}

QT_GEOMETRY = {"setGeometry", "x", "y", "setMouseTracking"}


def _bare_renderer() -> SimpleNamespace:
    """A structural stand-in with every protocol method, used to drop one."""
    return SimpleNamespace(
        **{name: (lambda *args, **kwargs: None) for name in EXPECTED_METHODS}
    )


def test_protocol_requires_the_documented_surface() -> None:
    attrs = set(AvatarRenderer.__protocol_attrs__)
    assert attrs == EXPECTED_METHODS


def test_qt_geometry_is_outside_the_protocol() -> None:
    assert not (QT_GEOMETRY & set(AvatarRenderer.__protocol_attrs__))


def test_complete_fake_satisfies_the_protocol() -> None:
    assert isinstance(FakeRenderer(), AvatarRenderer)


def test_complete_fake_returns_capabilities() -> None:
    caps = FakeRenderer().capabilities()
    assert isinstance(caps, Capabilities)
    assert caps.renderer == "fake"
    assert caps.supports_motion_files is True
    assert "head.yaw" in caps.intents
    assert "blush" in caps.fx
    assert "look:left" in caps.gestures


def test_capabilities_defaults_are_safe() -> None:
    caps = Capabilities()
    assert caps.renderer == ""
    assert caps.model_id == ""
    assert caps.moods == []
    assert caps.expressions == []
    assert caps.intents == set()
    assert caps.raw_params == set()
    assert caps.gestures == set()
    assert caps.fx == set()
    assert caps.has_lookat is False
    assert caps.supports_motion_files is False
    assert caps.meta == {}


def test_missing_method_does_not_satisfy_the_protocol() -> None:
    fake = _bare_renderer()
    del fake.dispose
    assert not isinstance(fake, AvatarRenderer)


def test_live2d_widget_conforms_to_the_protocol() -> None:
    pytest.importorskip("PySide6")
    from live2d_face import Live2DWidget  # noqa: PLC0415 - keep module import pure

    assert issubclass(Live2DWidget, AvatarRenderer)


def test_protocol_module_does_not_import_qt_or_live2d() -> None:
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(ROOT / 'src')!r}); "
        "import avatar.renderer; "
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
