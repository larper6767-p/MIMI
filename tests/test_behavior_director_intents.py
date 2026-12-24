"""Step 20: the behavior director emits only renderer-neutral intents.

Replaces the old Live2D-parameter golden fixture with a deterministic semantic
contract test: every emitted key belongs to ``DIRECTOR_INTENTS`` and repeated
runs with the same seed/state produce the same intents.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from behavior_director import (  # noqa: E402
    BehaviorDirector, DIRECTOR_INTENTS, MotionBudget,
)


class ReplayState:
    def __init__(self) -> None:
        self.listening = False
        self.speaking = False
        self.arousal = 0.55
        self.engagement = 0.65
        self.valence = 0.2

    def blink_rate(self) -> float:
        return 0.22

    def sway_amplitude(self) -> float:
        return 1.0

    def sway_speed(self) -> float:
        return 1.0

    def breathing_depth(self) -> float:
        return 0.8

    def fidget_rate(self) -> float:
        return 0.4

    def state_factor(self) -> float:
        return 0.9

    def gaze(self):
        return SimpleNamespace(
            toward_viewer=True, intensity=0.8, mode="gentle",
        )


def _run() -> list[tuple[dict[str, float], dict[str, float]]]:
    director = BehaviorDirector(
        rng=random.Random(7),
        budget=MotionBudget(),
        liveliness=0.83,
        breath_pause_enabled=True,
        breath_pause_every=(2.0, 2.0),
        breath_pause_hold=(0.4, 0.4),
    )
    state = ReplayState()
    out = []
    for i in range(20):
        if i == 4:
            director.nod(0.5)
        if i == 9:
            director.touch_gesture("head")
        if i == 12:
            director.set_wink_side("left")
        frame = director.update(0.1, state)
        assert set(frame.additive) <= DIRECTOR_INTENTS, i
        assert set(frame.override) <= DIRECTOR_INTENTS, i
        out.append((dict(frame.additive), dict(frame.override)))
    return out


def test_director_intents_are_semantic_and_deterministic():
    first = _run()
    second = _run()
    assert first == second
    assert any(a or o for a, o in first)
