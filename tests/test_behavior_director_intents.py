"""Step 5 golden test: director intent output maps back to the old params.

The fixture was captured from the parameter-name implementation before the
change.  This test replays the exact recorded state sequence and RNG seed, then
translates the new intent output through ``avatar.live2d_map``.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar import live2d_map  # noqa: E402
from behavior_director import (  # noqa: E402
    BehaviorDirector, DIRECTOR_INTENTS, MotionBudget,
)

FIXTURE = Path(__file__).parent / "fixtures" / "director_intents_golden.json"


class ReplayState:
    """The recorded BehaviorState surface, replayed frame by frame."""

    def __init__(self, data: dict) -> None:
        self._data = data
        self.listening = bool(data["listening"])
        self.speaking = bool(data["speaking"])
        self.arousal = float(data["arousal"])
        self.engagement = float(data["engagement"])
        self.valence = float(data["valence"])

    def blink_rate(self) -> float:
        return float(self._data["blink_rate"])

    def sway_amplitude(self) -> float:
        return float(self._data["sway_amplitude"])

    def sway_speed(self) -> float:
        return float(self._data["sway_speed"])

    def breathing_depth(self) -> float:
        return float(self._data["breathing_depth"])

    def fidget_rate(self) -> float:
        return float(self._data["fidget_rate"])

    def state_factor(self) -> float:
        return float(self._data["state_factor"])

    def gaze(self):
        return SimpleNamespace(
            toward_viewer=bool(self._data["gaze_toward_viewer"]),
            intensity=float(self._data["gaze_intensity"]),
            mode=str(self._data["gaze_mode"]),
        )


def _apply_events(director: BehaviorDirector, events: list[list]) -> None:
    for name, value in events:
        if name == "nod":
            director.nod(float(value))
        elif name == "touch":
            director.touch_gesture(str(value))
        elif name == "wink":
            director.set_wink_side(str(value))


def test_director_intents_translate_back_to_pre_step_5_params():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    mapping = live2d_map.builtin_map()
    director = BehaviorDirector(
        rng=random.Random(fixture["seed"]),
        budget=MotionBudget(),
        liveliness=0.83,
        lean_param="ParamBodyAngleY0",
        lean_sign=1.0,
        breath_pause_enabled=True,
        breath_pause_every=(2.0, 2.0),
        breath_pause_hold=(0.4, 0.4),
    )

    for i, recorded in enumerate(fixture["frames"]):
        state = ReplayState(recorded["input"])
        _apply_events(director, recorded["events"])
        frame = director.update(fixture["dt"], state)

        assert set(frame.additive) <= DIRECTOR_INTENTS, i
        assert set(frame.override) <= DIRECTOR_INTENTS, i
        assert mapping.intents_to_params(frame.additive) == pytest.approx(
            recorded["additive"], abs=1e-6
        ), i
        assert mapping.intents_to_params(frame.override) == pytest.approx(
            recorded["override"], abs=1e-6
        ), i
        assert list(frame.blink) == recorded["blink"], i
        assert frame.gaze == recorded["gaze"], i
