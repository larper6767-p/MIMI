"""Step 3 tests: Live2D capabilities, fallback map, intents and accessors.

These tests exercise only pure dict/timer logic against a recording fake model.
No GL context, QApplication or real live2d model is created.  They are marked
GUI because importing ``live2d_face`` imports PySide6 and the Live2D binding.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.gui

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytest.importorskip("PySide6")

from avatar import live2d_map  # noqa: E402
import live2d_face  # noqa: E402
from live2d_face import Live2DWidget, _BASELINE  # noqa: E402


class RecordingModel:
    """Records writes like the live2d Model, and advertises param IDs."""

    def __init__(self, param_ids):
        self.param_ids = list(param_ids)
        self.params: dict[str, float] = {}
        self.calls: list[tuple[str, float, float]] = []

    def GetParamIds(self):
        return list(self.param_ids)

    def SetSaveParamById(self, param, value, weight):
        self.params[param] = value
        self.calls.append((param, value, weight))


def make_widget(model=None, model_dir=None):
    """Bare Live2DWidget with the state these methods touch."""
    w = Live2DWidget.__new__(Live2DWidget)
    w._model = model
    w._current = dict(_BASELINE)
    w._target = dict(_BASELINE)
    w._proc = {}
    w._fx_overrides = {}
    w._smooth_k = 4.9
    w._avatar_map = live2d_map.builtin_map()
    w._body_enabled = True
    w._body_log_enabled = False
    w._snapshot_publisher = None
    w._motions = {"scene1": object(), "wave": object()}
    w._model_json = str((model_dir or ROOT) / "model.model3.json")
    w._model_dir = model_dir or ROOT
    w._mood_map = {"idle": {}, "joyful": {}}
    w._emotions = SimpleNamespace(
        expressions={
            "a.exp3.json": "alpha",
            "missing.exp3.json": "beta",
        }
    )
    return w


def _fake_body_actions():
    return SimpleNamespace(
        enabled_capped_actions=lambda: {
            "fx:blush": {"kind": "fx", "name": "blush"},
            "fx:tears": {"kind": "fx", "name": "tears"},
            "look:left": {"kind": "look", "name": "left"},
            "gesture:nod": {"kind": "gesture", "name": "nod"},
            "wink:left": {"kind": "wink", "name": "left"},
        }
    )


def _all_mapped_params():
    return {entry.param for entry in live2d_map.builtin_map().entries.values()}


# ── capabilities ─────────────────────────────────────────────────────────────


def test_capabilities_report_loaded_model(monkeypatch, tmp_path):
    monkeypatch.setattr(live2d_face, "body_actions", _fake_body_actions)
    (tmp_path / "a.exp3.json").write_text("{}", encoding="utf-8")

    params = _all_mapped_params() | {
        "ParamAngleX", "ParamAngleY", "ParamEyeBallX", "ParamEyeBallY",
    }
    params.discard("ParamChestAngleX")
    widget = make_widget(RecordingModel(params), model_dir=tmp_path)

    caps = widget.capabilities()

    assert caps.renderer == "live2d"
    assert caps.model_id.endswith("model.model3.json")
    assert caps.moods == ["idle", "joyful"]
    assert caps.expressions == ["alpha"]
    assert caps.fx == {"blush", "tears"}
    assert caps.gestures == {"look:left", "gesture:nod", "wink:left"}
    assert caps.has_lookat is True
    assert caps.supports_motion_files is True
    assert "head.yaw" in caps.intents
    assert "chest.pitch" in caps.intents
    # This model does not expose ParamChestAngleX.
    assert "chest.yaw" not in caps.intents
    assert caps.meta["map_source"] == "builtin"
    assert caps.meta["expression_files"] == {"a.exp3.json": "alpha"}


def test_capabilities_without_a_loaded_model_are_safe(monkeypatch):
    monkeypatch.setattr(live2d_face, "body_actions", _fake_body_actions)
    widget = make_widget(None)

    caps = widget.capabilities()

    assert caps.intents == set()
    assert caps.has_lookat is False
    assert caps.moods == ["idle", "joyful"]
    assert caps.supports_motion_files is True


def test_missing_avatar_map_logs_and_uses_builtin(monkeypatch, tmp_path, caplog):
    missing = tmp_path / "live2d.json"
    monkeypatch.setattr(live2d_face.live2d_map, "DEFAULT_MAP_PATH", missing)
    widget = Live2DWidget.__new__(Live2DWidget)

    with caplog.at_level(logging.ERROR, logger=live2d_face.logger.name):
        mapping = widget._load_avatar_map()

    assert mapping.entries == live2d_map.builtin_map().entries
    assert mapping.source is None
    assert "using built-in default" in caplog.text


def test_invalid_avatar_map_logs_and_uses_builtin(monkeypatch, tmp_path, caplog):
    bad = tmp_path / "live2d.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(live2d_face.live2d_map, "DEFAULT_MAP_PATH", bad)
    widget = Live2DWidget.__new__(Live2DWidget)

    with caplog.at_level(logging.ERROR, logger=live2d_face.logger.name):
        mapping = widget._load_avatar_map()

    assert mapping.entries == live2d_map.builtin_map().entries
    assert mapping.source is None
    assert "using built-in default" in caplog.text


# ── set_intents ──────────────────────────────────────────────────────────────


def test_set_intents_maps_layers_and_flushes_to_model():
    model = RecordingModel([])
    widget = make_widget(model)
    widget._proc["ParamAngleX"] = 1.0
    widget._proc["ParamBreath"] = 0.2

    widget.set_intents(
        additive={
            "head.yaw": 2.0,
            "head.roll": 4.0,
            "face.yaw": 5.0,
            "chest.pitch": 3.0,
            "shoulders.yaw": 2.0,
            "unknown.intent": 9.0,
        },
        override={
            "breath": 0.8,
            "mouth.open": 0.5,
        },
    )

    # Additive values use the map's measured/inferred signs.
    assert widget._proc["ParamAngleX"] == 3.0
    assert widget._proc["ParamAngleZ"] == -4.0
    assert widget._proc["ParamFaceAngleX"] == 5.0
    assert widget._proc["ParamChestAngleY"] == -3.0
    assert widget._proc["ParamShoulderAngleX"] == -2.0
    assert widget._proc["ParamBreath"] == 0.8
    assert widget._proc["ParamMouthOpenY"] == 0.5
    assert "unknown.intent" not in widget._proc

    widget._flush_params()

    assert model.params["ParamAngleX"] == 3.0
    assert model.params["ParamAngleZ"] == -4.0
    assert model.params["ParamFaceAngleX"] == 5.0
    assert model.params["ParamChestAngleY"] == -3.0
    assert model.params["ParamShoulderAngleX"] == -2.0
    assert model.params["ParamBreath"] == 0.8
    assert model.params["ParamMouthOpenY"] == 0.5


def test_set_intents_override_wins_for_the_same_param():
    widget = make_widget(RecordingModel([]))

    widget.set_intents({"head.yaw": 5.0}, {"head.yaw": 7.0})

    assert widget._proc["ParamAngleX"] == 7.0


# ── public accessors replacing private app accesses ──────────────────────────


def test_public_accessors_replace_private_members():
    widget = Live2DWidget.__new__(Live2DWidget)
    widget._body_enabled = True
    widget._body_log_enabled = False
    widget._snapshot_publisher = None
    widget._motions = {"scene1": object(), "wave": object()}

    assert widget.is_body_enabled() is True
    widget._body_enabled = False
    assert widget.is_body_enabled() is False

    widget.set_body_log_enabled(True)
    assert widget._body_log_enabled is True

    callback = lambda: None  # noqa: E731 - exact identity matters
    widget.set_snapshot_publisher(callback)
    assert widget._snapshot_publisher is callback

    assert widget.motion_names() == ["scene1", "wave"]
