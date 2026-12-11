"""Step 5b widget golden test.

The fixture was captured on commit 2ddfc8c (Step 2) by the shared scenario
harness.  It records every ``SetSaveParamById`` call while exercising the
baseline init, mood changes, a lean, and a body action.  Replaying it here
proves the narrowed physics-owned rule keeps legacy-written parameters intact.

No live2d-py runtime is needed: the fake model only records writes.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

pytestmark = pytest.mark.gui

pytest.importorskip("PySide6")

import live2d_face  # noqa: E402
from widget_golden_scenario import (  # noqa: E402
    LEGACY_PARAMS, RecordingModel, load_model_json, load_param_ids,
    run_action_scenario, run_scenario,
)

FIXTURE = Path(__file__).parent / "fixtures" / "widget_step2_golden.json"
ACTION_FIXTURE = (
    Path(__file__).parent / "fixtures" / "widget_step7c_golden.json"
)


def _call_map(calls) -> dict[str, float]:
    return {str(param): float(value) for param, value in calls}


def test_widget_calls_match_step_2_fixture():
    recorded = json.loads(FIXTURE.read_text(encoding="utf-8"))
    model = RecordingModel(load_param_ids(ROOT))
    actual = run_scenario(
        live2d_face,
        model,
        load_model_json(ROOT),
        seed=recorded["seed"],
        frame_count=recorded["frame_count"],
    )

    init = _call_map(recorded["init_set_calls"])
    assert LEGACY_PARAMS <= set(init)
    assert _call_map(actual["init_set_calls"]) == pytest.approx(init, abs=1e-6)

    mouth_values = set()
    drag_params = set()
    body_offsets = []
    for frame in recorded["frames"]:
        mouth_values.update(
            value for param, value in frame["set_calls"]
            if param == "ParamMouthOpenY"
        )
        drag_params.update(param for param, _value in frame["add_calls"])
        body_offsets.extend(
            value for param, value in frame["add_calls"]
            if param == "ParamBodyAngleX0"
        )
    assert len(mouth_values) > 1
    assert {"ParamFaceAngleX", "ParamChestAngleX"} <= drag_params
    assert max(abs(value) for value in body_offsets) > 10.0

    assert len(actual["frames"]) == len(recorded["frames"])
    for expected, got in zip(recorded["frames"], actual["frames"]):
        assert got["index"] == expected["index"]
        assert _call_map(got["set_calls"]) == pytest.approx(
            _call_map(expected["set_calls"]), abs=1e-6
        ), expected["index"]
        assert _call_map(got["add_calls"]) == pytest.approx(
            _call_map(expected["add_calls"]), abs=1e-6
        ), expected["index"]


def test_action_calls_match_step_7c_fixture():
    recorded = json.loads(ACTION_FIXTURE.read_text(encoding="utf-8"))
    model = RecordingModel(load_param_ids(ROOT))
    actual = run_action_scenario(
        live2d_face,
        model,
        load_model_json(ROOT),
        frame_count=recorded["frame_count"],
    )

    eye_y = []
    left_eye_closed = False
    for frame in recorded["frames"]:
        for param, value in frame["set_calls"]:
            if param == "ParamEyeBallY":
                eye_y.append(value)
            if param == "ParamEyeLOpen" and abs(value) < 0.01:
                left_eye_closed = True
    assert any(value > 0.01 for value in eye_y)      # look:up
    assert any(value < -0.01 for value in eye_y)     # look:down
    assert left_eye_closed                          # wink:left

    assert _call_map(actual["init_set_calls"]) == pytest.approx(
        _call_map(recorded["init_set_calls"]), abs=1e-6
    )
    assert len(actual["frames"]) == len(recorded["frames"])
    for expected, got in zip(recorded["frames"], actual["frames"]):
        assert got["index"] == expected["index"]
        assert _call_map(got["set_calls"]) == pytest.approx(
            _call_map(expected["set_calls"]), abs=1e-6
        ), expected["index"]
        assert _call_map(got["add_calls"]) == pytest.approx(
            _call_map(expected["add_calls"]), abs=1e-6
        ), expected["index"]


def test_real_physics_file_keeps_legacy_params_out_of_owned_set():
    widget = live2d_face.Live2DWidget.__new__(live2d_face.Live2DWidget)
    widget._model_json = str(load_model_json(ROOT))

    owned = widget._load_physics_outputs()

    assert LEGACY_PARAMS.isdisjoint(owned)
    assert {
        "ParamFaceAngleX", "ParamFaceAngleY", "ParamFaceAngleZ",
        "ParamChestAngleX", "ParamChestAngleY",
        "ParamShoulderAngleX", "ParamShoulderAngleY",
    } <= owned
