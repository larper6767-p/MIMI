"""Step 3 tests: Live2D capabilities, fallback map, intents and accessors.

These tests exercise only pure dict/timer logic against a recording fake model.
No GL context, QApplication or real live2d model is created.  They are marked
GUI because importing ``live2d_face`` imports PySide6 and the Live2D binding.
"""

from __future__ import annotations

import json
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
from body_tags import actions, build_body_prompt  # noqa: E402
import live2d_face  # noqa: E402
from live2d_face import Live2DWidget, _BASELINE, _SAFE_PARAMS  # noqa: E402

PHYSICS_OUTPUTS = {
    "ParamFaceAngleX", "ParamFaceAngleY", "ParamFaceAngleZ",
    "ParamChestAngleX", "ParamChestAngleY",
    "ParamShoulderAngleX", "ParamShoulderAngleY",
}

STEP2_SAFE_PARAMS = {
    "ParamMouthOpenY", "ParamMouthForm", "ParamMouthX",
    "ParamCheekPuff", "ParamTongueOut",
    "ParamEyeLOpen", "ParamEyeROpen", "ParamEyeLSmile", "ParamEyeRSmile",
    "ParamEyeBallX", "ParamEyeBallY",
    "ParamBrowLY", "ParamBrowRY", "ParamBrowLForm", "ParamBrowRForm",
    "ParamAngleX", "ParamAngleY", "ParamAngleZ",
    "ParamBreath",
    "ParamBodyAngleX0", "ParamBodyAngleY0", "ParamBodyAngleZ0",
    "ParamSwitch1", "ParamSwitch2", "ParamSwitch3", "ParamSwitch4",
    "ParamSwitch5", "ParamSwitch6", "ParamSwitch7", "ParamSwitch8",
    "ParamSwitch9", "ParamSwitch10", "ParamSwitch11", "ParamSwitch21",
}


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
    w._physics_owned_params = set()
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


def _write_model_with_physics(model_dir: Path, outputs) -> None:
    (model_dir / "model.model3.json").write_text(
        json.dumps({"FileReferences": {"Physics": "physics3.json"}}),
        encoding="utf-8",
    )
    physics = {
        "PhysicsSettings": [
            {
                "Output": [
                    {"Destination": {"Id": param}} for param in outputs
                ]
            }
        ]
    }
    (model_dir / "physics3.json").write_text(
        json.dumps(physics), encoding="utf-8"
    )


def _all_mapped_params():
    return {entry.param for entry in live2d_map.builtin_map().entries.values()}


# ── capabilities ─────────────────────────────────────────────────────────────


def test_capabilities_report_loaded_model(tmp_path):
    (tmp_path / "a.exp3.json").write_text("{}", encoding="utf-8")
    _write_model_with_physics(tmp_path, PHYSICS_OUTPUTS)

    params = _all_mapped_params() | {
        "ParamAngleX", "ParamAngleY", "ParamEyeBallX", "ParamEyeBallY",
        "ParamSwitch2",
    }
    params.discard("ParamMouthOpenY")
    widget = make_widget(RecordingModel(params), model_dir=tmp_path)
    widget._physics_owned_params = widget._load_physics_outputs()
    assert widget._physics_owned_params == PHYSICS_OUTPUTS

    caps = widget.capabilities()

    assert caps.renderer == "live2d"
    assert caps.model_id.endswith("model.model3.json")
    assert caps.moods == ["idle", "joyful"]
    assert caps.expressions == ["alpha"]
    assert caps.fx == set()
    assert caps.gestures == set()
    assert caps.has_lookat is True
    assert caps.supports_motion_files is True
    assert "head.yaw" in caps.intents
    # Legacy-written params stay writable even though the rig outputs them.
    assert {"body.yaw", "body.pitch", "body.roll"} <= caps.intents
    assert {"eye.left.smile", "eye.right.smile"} <= caps.intents
    assert "ParamSwitch2" in caps.raw_params
    assert "ParamFaceAngleX" not in caps.raw_params
    # This model does not expose ParamMouthOpenY.
    assert "mouth.open" not in caps.intents
    # Physics-owned outputs are not writable semantic intents.
    for intent_name in (
        "face.yaw", "face.pitch", "face.roll",
        "chest.yaw", "chest.pitch",
        "shoulders.yaw", "shoulders.pitch",
    ):
        assert intent_name not in caps.intents
    assert caps.meta["map_source"] == "builtin"
    assert caps.meta["expression_files"] == {"a.exp3.json": "alpha"}


def _real_model_dir() -> Path:
    return next((ROOT / "characters" / "marin" / "live2d")
                .glob("*.model3.json")).parent


def _real_param_ids(model_dir: Path) -> list[str]:
    path = next(model_dir.glob("*.cdi3.json"))
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return [
        entry["Id"] for entry in data.get("Parameters", [])
        if isinstance(entry, dict) and entry.get("Id")
    ]


def test_real_marin_capabilities_keep_the_whole_body_prompt():
    """The real marin files must not filter one BODY tag out of the prompt.

    This mirrors ``Live2DWidget.capabilities()`` exactly (cdi3 parameter IDs,
    physics3 outputs minus the legacy safe params, registered expressions,
    live2d_moods) without constructing or updating a live2d-py model.
    """
    model_dir = _real_model_dir()
    model_json = next(model_dir.glob("*.model3.json"))

    widget = Live2DWidget.__new__(Live2DWidget)
    widget._model = RecordingModel(_real_param_ids(model_dir))
    widget._avatar_map = live2d_map.default_map()
    widget._model_json = str(model_json)
    widget._model_dir = model_dir
    widget._moods_path = ROOT / "config" / "live2d_moods.json"
    widget._emotions_path = ROOT / "config" / "emotions.yaml"
    widget._physics_owned_params = widget._load_physics_outputs()
    widget._emotions = live2d_face.load_emotions_config(widget._emotions_path)
    widget._load_mood_map()

    caps = widget.capabilities()

    assert caps.moods
    assert caps.intents
    assert build_body_prompt(actions(), caps) == build_body_prompt(actions())


def test_capabilities_without_a_loaded_model_are_safe():
    widget = make_widget(None)

    caps = widget.capabilities()

    assert caps.intents == set()
    assert caps.raw_params == set()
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


def test_set_intents_maps_layers_and_flushes_to_model(caplog):
    model = RecordingModel([])
    widget = make_widget(model)
    widget._physics_owned_params = set(PHYSICS_OUTPUTS)
    widget._proc["ParamAngleX"] = 1.0
    widget._proc["ParamBreath"] = 0.2

    with caplog.at_level(logging.DEBUG, logger=live2d_face.logger.name):
        widget.set_intents(
            additive={
                "head.yaw": 2.0,
                "head.roll": 4.0,
                "face.yaw": 5.0,
                "chest.pitch": 3.0,
                "shoulders.yaw": 2.0,
                "raw.ParamChestAngleX": 6.0,
                "unknown.intent": 9.0,
            },
            override={
                "breath": 0.8,
                "mouth.open": 0.5,
                "raw.ParamShoulderAngleY": 7.0,
            },
        )

    # Additive values use the map's measured/inferred signs.
    assert widget._proc["ParamAngleX"] == 3.0
    assert widget._proc["ParamAngleZ"] == -4.0
    assert widget._proc["ParamBreath"] == 0.8
    assert widget._proc["ParamMouthOpenY"] == 0.5
    assert "unknown.intent" not in widget._proc
    # Physics-owned params, including raw.*, are dropped with a debug log.
    for param in PHYSICS_OUTPUTS:
        assert param not in widget._proc
    assert "physics-owned parameter" in caplog.text

    widget._flush_params()

    assert model.params["ParamAngleX"] == 3.0
    assert model.params["ParamAngleZ"] == -4.0
    assert model.params["ParamBreath"] == 0.8
    assert model.params["ParamMouthOpenY"] == 0.5
    for param in PHYSICS_OUTPUTS:
        assert param not in model.params


def test_physics_outputs_are_never_flushed_even_if_staged():
    model = RecordingModel([])
    widget = make_widget(model)
    widget._physics_owned_params = set(PHYSICS_OUTPUTS)
    # Simulate stray values from any legacy path, both staged layers and
    # the direct init writer.
    for param in PHYSICS_OUTPUTS:
        widget._proc[param] = 5.0
        widget._current[param] = 5.0

    widget._flush_params()
    widget._flush_params_direct({param: 6.0 for param in PHYSICS_OUTPUTS})

    for param in PHYSICS_OUTPUTS:
        assert param not in model.params


def test_apply_director_frame_routes_through_set_intents(monkeypatch):
    widget = make_widget(RecordingModel([]))
    seen = []
    monkeypatch.setattr(
        widget,
        "set_intents",
        lambda additive, override: seen.append(
            (dict(additive), dict(override))
        ),
    )
    frame = SimpleNamespace(
        additive={"head.yaw": 1.0},
        override={"breath": 0.5},
        blink=(0.25, 0.75),
    )

    widget._apply_director_frame(frame)

    assert seen == [({"head.yaw": 1.0}, {"breath": 0.5})]
    assert widget._proc["ParamEyeLOpen"] == 0.25
    assert widget._proc["ParamEyeROpen"] == 0.75


def test_safe_and_baseline_match_step_2_sets():
    assert _SAFE_PARAMS == STEP2_SAFE_PARAMS
    expected_baseline = {param: 0.0 for param in STEP2_SAFE_PARAMS}
    expected_baseline["ParamEyeLOpen"] = 1.0
    expected_baseline["ParamEyeROpen"] = 1.0
    assert _BASELINE == expected_baseline
    # Step 3's physics-output additions are gone.
    for param in PHYSICS_OUTPUTS:
        assert param not in _SAFE_PARAMS
        assert param not in _BASELINE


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
