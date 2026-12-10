"""Shared deterministic widget scenario for the Step 5b golden test.

The same harness is run against the Step 2 worktree to capture the fixture and
against the current code to replay it.  It deliberately touches only public-ish
widget state and the common ``_flush_params`` / ``_flush_params_direct`` paths.
"""

from __future__ import annotations

import json
import math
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
        self.set_calls: list[tuple[str, float]] = []
        self.add_calls: list[tuple[str, float]] = []

    def GetParamIds(self):
        return list(self.param_ids)

    def GetParamMinById(self, param):
        return -10.0

    def GetParamMaxById(self, param):
        return 10.0

    def GetParamDefaultById(self, param):
        return 0.0

    def SetSaveParamById(self, param, value, weight):
        self.set_calls.append((param, float(value)))

    def AddParamById(self, param, value):
        self.add_calls.append((param, float(value)))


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


def _set_calls(model: RecordingModel) -> list[list]:
    return [[param, value] for param, value in model.set_calls]


def _add_calls(model: RecordingModel) -> list[list]:
    return [[param, value] for param, value in model.add_calls]


def _make_widget(live2d_face, model: RecordingModel, model_json: Path):
    """Build a bare widget with the state shared by all golden scenarios."""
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
    widget._mouth_current = 0.0
    widget._mouth_target = 0.0
    widget._mouth_noise_timer = 0.0
    widget._lip_sync_enabled = True
    widget._lip_sync_offset = 0.0
    widget._lip = live2d_face.LipSyncTracker(offset_ms=0.0)
    widget._get_music_pos = lambda: None
    widget._body_enabled = True
    widget._wink_swap = False
    widget._look_invert_x = False
    widget._max_simultaneous_fx = 3
    widget._active_fx = []
    widget._gestures = []
    widget._fx_overrides = {}
    widget._drag_physics_on = True
    widget._drag_physics = live2d_face.DragPhysics(
        live2d_face.get_drag_physics_config()
    )
    widget._model_json = str(model_json)
    if hasattr(widget, "_load_physics_outputs"):
        widget._physics_owned_params = widget._load_physics_outputs()
    if hasattr(live2d_face, "live2d_map"):
        widget._avatar_map = live2d_face.live2d_map.builtin_map()

    model.set_calls.clear()
    model.add_calls.clear()
    widget._flush_params_direct(live2d_face._BASELINE)
    return widget, _set_calls(model)


def _recorded_frame(index: int, model: RecordingModel) -> dict:
    return {
        "index": index,
        "set_calls": _set_calls(model),
        "add_calls": _add_calls(model),
    }


def run_scenario(
    live2d_face,
    model: RecordingModel,
    model_json: Path,
    *,
    seed: int = 4242,
    frame_count: int = 75,
) -> dict:
    """Drive the widget for ``frame_count`` frames and return recorded calls."""
    widget, init_set_calls = _make_widget(live2d_face, model, model_json)

    from core.drag_physics import DragPhysicsConfig, ParamSpec

    rng = random.Random(seed)
    dt = 1 / 30
    mouth_env = [0.0, 0.2, 0.5, 0.9, 1.0, 0.7, 0.4, 0.8, 0.6, 0.3]
    mouth_frame_ms = 1000.0 / 30.0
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
                "intents": {
                    "head.yaw": 3.0,
                    "body.yaw": 1.2,
                    "body.roll": -0.8,
                },
                "duration": 1.0,
            }])
            for gesture in widget._gestures:
                gesture["start"] = now
                gesture["ends_at"] = now + 1.0
        if i == 30:
            widget._speaking = True
            widget.set_mouth_envelope(mouth_env, mouth_frame_ms)
        if i == 35:
            # A lean and a target eye-smile change, outside the mood map.
            widget._target["ParamBodyAngleY0"] = 1.4
            widget._target["ParamEyeLSmile"] = 0.35
            widget._target["ParamEyeRSmile"] = -0.2
        if i == 50:
            widget._speaking = False
            widget.clear_mouth_envelope()
            widget.update_art("calm", False)
        if i == 55:
            # Deliberately include ParamFaceAngleX / ParamChestAngleX: Step 2
            # applied these offsets additively after Update(), with no filter.
            widget._drag_physics = live2d_face.DragPhysics(DragPhysicsConfig(
                enabled=True,
                window_drag_gain=1.0,
                model_drag_gain=1.0,
                accel_smoothing=0.6,
                max_accel=800.0,
                deadzone_px=0.0,
                stiffness=14.0,
                damping=5.0,
                max_offset=20.0,
                sign=-1.0,
                params=(
                    ParamSpec("ParamBodyAngleX0", "x", 0.25),
                    ParamSpec("ParamFaceAngleX", "x", 0.02),
                    ParamSpec("ParamChestAngleX", "x", 0.02),
                    ParamSpec("HairFront_BS", "x", 0.008),
                ),
            ))

        widget._tick_smooth(dt)
        widget._proc.clear()
        if 30 <= i < 50:
            pos = (i - 30) * mouth_frame_ms
            widget._get_music_pos = lambda pos=pos: pos
            widget._tick_mouth(dt)
        widget._tick_body(dt, now)
        widget._proc["ParamAngleX"] = (
            widget._proc.get("ParamAngleX", 0.0) + rng.uniform(-2.0, 2.0)
        )
        widget._proc["ParamBodyAngleX0"] = (
            widget._proc.get("ParamBodyAngleX0", 0.0) + rng.uniform(-0.5, 0.5)
        )

        model.set_calls.clear()
        model.add_calls.clear()
        widget._flush_params()
        if 55 <= i < frame_count:
            phase = i - 55
            # A hard drag: ParamBodyAngleX0 climbs past the +/-10 intent clamp.
            ax = 800.0
            ay = 300.0 + 120.0 * math.sin(phase * 0.5)
            widget._apply_drag_physics(dt, ax, ay)
        frames.append({
            "index": i,
            "set_calls": _set_calls(model),
            "add_calls": _add_calls(model),
        })

    return {
        "seed": seed,
        "dt": dt,
        "frame_count": frame_count,
        "init_set_calls": init_set_calls,
        "frames": frames,
    }


_ACTION_EVENTS = {
    0: ("look", "up"),
    25: ("look", "down"),
    50: ("wink", "left"),
}


def _body_action(live2d_face, kind: str, name: str) -> dict:
    from body_tags import actions as body_actions

    ba = body_actions()
    if kind == "wink":
        cfg = ba.wink_config() or {}
        intents = {f"eye.{name}.open": 0.0}
    else:
        pool = {"look": ba.look, "gesture": ba.gestures}[kind]
        cfg = pool[name]
        intents = live2d_face.live2d_map.builtin_map().params_to_intents(
            cfg.get("params", {}) or {}
        )
    return {
        "kind": kind,
        "name": name,
        "intents": intents,
        "duration": float(cfg.get("duration", 0.8)),
    }


def run_action_scenario(
    live2d_face,
    model: RecordingModel,
    model_json: Path,
    *,
    frame_count: int = 75,
) -> dict:
    """Capture the intentional Step 7 look/wink changes from current code."""
    widget, init_set_calls = _make_widget(live2d_face, model, model_json)
    dt = 1 / 30
    frames = []
    for i in range(frame_count):
        now = i * dt
        event = _ACTION_EVENTS.get(i)
        if event is not None:
            action = _body_action(live2d_face, *event)
            first_new = len(widget._gestures)
            widget.apply_body_actions([action])
            for gesture in widget._gestures[first_new:]:
                gesture["start"] = now
                gesture["ends_at"] = now + action["duration"]

        widget._tick_smooth(dt)
        widget._proc.clear()
        widget._tick_body(dt, now)
        model.set_calls.clear()
        model.add_calls.clear()
        widget._flush_params()
        frames.append(_recorded_frame(i, model))

    return {
        "dt": dt,
        "frame_count": frame_count,
        "init_set_calls": init_set_calls,
        "frames": frames,
    }
