"""Shared deterministic widget scenario for the Step 5b golden test.

The same harness is run against the Step 2 worktree to capture the fixture and
against the current code to replay it.  It deliberately touches only public-ish
widget state and the common ``_flush_params`` / ``_flush_params_direct`` paths.
"""

from __future__ import annotations

import json
import random
from pathlib import Path


MOODS = {
    "idle": {
        "ParamAngleX": 0.0,
        "ParamBodyAngleX0": 0.0,
        "ParamBodyAngleY0": 0.0,
        "ParamBodyAngleZ0": 0.0,
        "ParamEyeLSmile": 0.0,
        "ParamEyeRSmile": 0.0,
        "ParamBreath": 0.5,
        "ParamMouthForm": 0.0,
    },
    "joyful": {
        "ParamAngleX": 4.0,
        "ParamBodyAngleX0": 1.1,
        "ParamBodyAngleY0": 0.8,
        "ParamBodyAngleZ0": -0.6,
        "ParamEyeLSmile": 0.7,
        "ParamEyeRSmile": 0.5,
        "ParamBreath": 0.8,
        "ParamMouthForm": 0.6,
    },
    "calm": {
        "ParamAngleX": -2.0,
        "ParamBodyAngleX0": -0.7,
        "ParamBodyAngleY0": -0.4,
        "ParamBodyAngleZ0": 0.5,
        "ParamEyeLSmile": 0.2,
        "ParamEyeRSmile": 0.1,
        "ParamBreath": 0.35,
        "ParamMouthForm": -0.3,
    },
}

LEGACY_PARAMS = {
    "ParamBodyAngleX0",
    "ParamBodyAngleY0",
    "ParamBodyAngleZ0",
    "ParamEyeLSmile",
    "ParamEyeRSmile",
}


class RecordingModel:
    """Records writes and exposes the real marin parameter IDs."""

    def __init__(self, param_ids) -> None:
        self.param_ids = list(param_ids)
        self.calls: list[tuple[str, float]] = []

    def GetParamIds(self):
        return list(self.param_ids)

    def GetParamMinById(self, param):
        return -10.0

    def GetParamMaxById(self, param):
        return 10.0

    def GetParamDefaultById(self, param):
        return 0.0

    def SetSaveParamById(self, param, value, weight):
        self.calls.append((param, float(value)))


def load_param_ids(asset_root: Path) -> list[str]:
    model_dir = asset_root / "characters" / "marin" / "live2d"
    path = next(model_dir.glob("*.cdi3.json"))
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return [
        entry["Id"] for entry in data.get("Parameters", [])
        if isinstance(entry, dict) and entry.get("Id")
    ]


def load_model_json(asset_root: Path) -> Path:
    return next(
        (asset_root / "characters" / "marin" / "live2d").glob("*.model3.json")
    )


def _calls(model: RecordingModel) -> list[list]:
    return [[param, value] for param, value in model.calls]


def run_scenario(
    live2d_face,
    model: RecordingModel,
    model_json: Path,
    *,
    seed: int = 4242,
    frame_count: int = 75,
) -> dict:
    """Drive the widget for ``frame_count`` frames and return recorded calls."""
    widget = live2d_face.Live2DWidget.__new__(live2d_face.Live2DWidget)

    widget._model = model
    widget._canvas = None
    widget._initialized = False
    widget._disposed = False
    widget._current = dict(live2d_face._BASELINE)
    widget._target = dict(live2d_face._BASELINE)
    widget._proc = {}
    widget._smooth_k = 4.9
    widget._mood_map = MOODS
    widget._current_mood = "idle"
    widget._active_expression = None
    widget._mouth_form_base = live2d_face._BASELINE.get("ParamMouthForm", 0.0)
    widget._mouth_tint_form = 0.0
    widget._speaking = False
    widget._body_enabled = True
    widget._wink_swap = False
    widget._look_invert_x = False
    widget._max_simultaneous_fx = 3
    widget._active_fx = []
    widget._gestures = []
    widget._fx_overrides = {}
    widget._model_json = str(model_json)
    if hasattr(widget, "_load_physics_outputs"):
        widget._physics_owned_params = widget._load_physics_outputs()

    model.calls.clear()
    widget._flush_params_direct(live2d_face._BASELINE)
    init_calls = _calls(model)

    rng = random.Random(seed)
    dt = 1 / 30
    frames = []
    for i in range(frame_count):
        now = i * dt
        if i == 10:
            widget.update_art("joyful", True)
        if i == 20:
            widget.apply_body_actions([{
                "kind": "gesture",
                "name": "nod",
                "params": {
                    "ParamAngleX": 3.0,
                    "ParamBodyAngleX0": 1.2,
                    "ParamBodyAngleZ0": -0.8,
                },
                "duration": 1.0,
            }])
            for gesture in widget._gestures:
                gesture["start"] = now
                gesture["ends_at"] = now + 1.0
        if i == 35:
            # A lean and a target eye-smile change, outside the mood map.
            widget._target["ParamBodyAngleY0"] = 1.4
            widget._target["ParamEyeLSmile"] = 0.35
            widget._target["ParamEyeRSmile"] = -0.2
        if i == 50:
            widget.update_art("calm", False)

        widget._tick_smooth(dt)
        widget._proc.clear()
        widget._tick_body(dt, now)
        widget._proc["ParamAngleX"] = (
            widget._proc.get("ParamAngleX", 0.0) + rng.uniform(-2.0, 2.0)
        )
        widget._proc["ParamBodyAngleX0"] = (
            widget._proc.get("ParamBodyAngleX0", 0.0) + rng.uniform(-0.5, 0.5)
        )

        model.calls.clear()
        widget._flush_params()
        frames.append({"index": i, "calls": _calls(model)})

    return {
        "seed": seed,
        "dt": dt,
        "frame_count": frame_count,
        "init_calls": init_calls,
        "frames": frames,
    }
