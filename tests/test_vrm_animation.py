"""Step 12b tests: the VRM animation loop composes one intent frame per tick.

These use a fake widget and fake clock so the command stream is deterministic.
No browser, model file, or Qt event loop is required; the real QTimer is still
exercised by ``run.bat``/preview, while these tests call ``_tick`` directly.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytestmark = pytest.mark.gui

pytest.importorskip("PySide6")

from avatar.vrm_renderer import VrmRenderer  # noqa: E402

_VRM_MAP_PATH = ROOT / "config" / "avatar_maps" / "vrm.json"
_FAKE_MODEL = ROOT / "characters" / "MIMI2.vrm"

_LOADED_CAPS = {
    "metaVersion": "1",
    "title": "MIMI2",
    "humanoidBones": [
        "head",
        "neck",
        "chest",
        "upperChest",
        "spine",
        "hips",
        "leftShoulder",
        "rightShoulder",
        "leftUpperArm",
        "rightUpperArm",
        "leftLowerArm",
        "rightLowerArm",
        "leftHand",
        "rightHand",
    ],
    "expressions": [
        "happy",
        "angry",
        "sad",
        "relaxed",
        "surprised",
        "aa",
        "ih",
        "ou",
        "ee",
        "oh",
        "blink",
        "blinkLeft",
        "blinkRight",
        "neutral",
    ],
    "hasLookAt": True,
    "springBoneCount": 42,
    "height": 1.65,
}


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += float(seconds)


class _Signal:
    def __init__(self) -> None:
        self._callbacks: list[Any] = []

    def connect(self, fn: Any) -> None:
        self._callbacks.append(fn)

    def emit(self, *args: Any) -> None:
        for fn in self._callbacks:
            fn(*args)


class FakeVrmWidget:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.ready = _Signal()
        self.loaded = _Signal()
        self.error = _Signal()
        self.model_bounds = _Signal()

    def _record(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((name, args, kwargs))

    def set_fps(self, fps: int) -> None:
        self._record("set_fps", fps)

    def load_model(self, path: str) -> None:
        self._record("load_model", path)

    def width(self) -> int:
        return 400

    def height(self) -> int:
        return 600

    def set_intents(
        self,
        additive: dict[str, float] | None = None,
        override: dict[str, float] | None = None,
        pose: dict[str, Any] | None = None,
    ) -> None:
        self._record(
            "set_intents", additive=additive, override=override, pose=pose
        )

    def set_mood(self, mood: str) -> None:
        self._record("set_mood", mood)

    def set_expression(self, name: str, weight: float = 1.0) -> None:
        self._record("set_expression", name, weight)

    def play_gesture(self, name: str, args: dict | None = None) -> None:
        self._record("play_gesture", name, args=args)

    def set_frame(
        self, width: int, height: int, x: int | None = None, y: int | None = None
    ) -> None:
        self._record("set_frame", width, height, x=x, y=y)

    def dispose(self) -> None:
        self._record("dispose")

    def intents_calls(self) -> list[tuple[str, tuple[Any, ...], dict[str, Any]]]:
        return [call for call in self.calls if call[0] == "set_intents"]


def _make_renderer(**kwargs: Any) -> tuple[VrmRenderer, FakeVrmWidget, FakeClock]:
    widget = FakeVrmWidget()
    clock = FakeClock()
    renderer = VrmRenderer(
        widget=widget,
        model_path=str(_FAKE_MODEL) if _FAKE_MODEL.exists() else "/fake/model.vrm",
        map_path=str(_VRM_MAP_PATH),
        fps=30,
        clock=clock,
        rng=random.Random(7),
        start_timer=False,
        **kwargs,
    )
    widget.ready.emit()
    widget.loaded.emit(dict(_LOADED_CAPS))
    return renderer, widget, clock


def _latest(widget: FakeVrmWidget) -> dict[str, Any]:
    return widget.intents_calls()[-1][2]


def test_each_tick_emits_exactly_one_command_with_idle_drift():
    renderer, widget, clock = _make_renderer()
    head_yaws: list[float] = []

    for index in range(120):
        clock.advance(1.0 / 30.0)
        renderer._tick()
        assert len(widget.intents_calls()) == index + 1
        frame = _latest(widget)
        assert frame["pose"]["bones"]
        head_yaws.append(float(frame["additive"].get("head.yaw", 0.0)))

    assert len(widget.intents_calls()) == 120
    assert max(abs(value) for value in head_yaws) > 0.01
    assert max(head_yaws) - min(head_yaws) > 0.01


def test_blink_reflex_reaches_the_eye_expressions():
    renderer, widget, clock = _make_renderer()
    max_left = 0.0
    max_right = 0.0

    # 30 seconds at 30 fps: the director's blink interval is well inside this.
    for _ in range(900):
        clock.advance(1.0 / 30.0)
        renderer._tick()
        pose = _latest(widget)["pose"]
        expressions = pose["expressions"]
        max_left = max(max_left, float(expressions["blinkLeft"]))
        max_right = max(max_right, float(expressions["blinkRight"]))
        assert pose["auto_blink"] is False

    assert max_left > 0.5
    assert max_right > 0.5


def test_mouth_follows_the_stored_envelope_and_closes_after_it():
    renderer, widget, clock = _make_renderer(
        behavior_director_enabled=False,
        idle_enabled=False,
    )
    renderer.update_art("happy", True)
    renderer.note_speech_start("hello there")
    renderer.set_mouth_envelope([0.0, 0.4, 0.8, 1.0, 0.8, 0.4, 0.0], 100.0)

    clock.advance(0.2)
    renderer._tick()
    frame = _latest(widget)
    mouth = float(frame["override"]["mouth.open"])
    assert mouth > 0.3
    assert frame["pose"]["expressions"]["aa"] == pytest.approx(mouth)
    assert frame["pose"]["expressions"]["happy"] == pytest.approx(0.35)

    # Past the end of the 700 ms envelope the mouth closes instead of sticking.
    clock.advance(0.6)
    renderer._tick()
    frame = _latest(widget)
    assert frame["override"]["mouth.open"] == pytest.approx(0.0)
    assert frame["pose"]["expressions"]["aa"] == pytest.approx(0.0)


def test_nod_is_a_timed_head_pitch_offset_that_returns_to_rest():
    renderer, widget, clock = _make_renderer(
        behavior_director_enabled=False,
        idle_enabled=False,
    )
    clock.advance(0.1)
    renderer._tick()
    rest_head_x = float(_latest(widget)["pose"]["bones"]["head"]["x"])

    renderer.apply_body_actions(
        [
            {
                "kind": "gesture",
                "name": "nod",
                "intents": {"head.pitch": 6.0},
                "duration": 0.6,
            }
        ]
    )
    clock.advance(0.2)
    renderer._tick()
    frame = _latest(widget)
    assert frame["additive"]["head.pitch"] == pytest.approx(6.0)
    assert float(frame["pose"]["bones"]["head"]["x"]) < rest_head_x - 0.01

    clock.advance(0.5)
    renderer._tick()
    frame = _latest(widget)
    assert "head.pitch" not in (frame["additive"] or {})
    assert float(frame["pose"]["bones"]["head"]["x"]) == pytest.approx(
        rest_head_x, abs=1e-6
    )


def test_hit_test_uses_reported_model_bounds():
    renderer, widget, _ = _make_renderer()
    assert renderer.hit_test(10, 10) is True  # permissive before first report

    widget.model_bounds.emit(
        {"x": 100.0, "y": 50.0, "width": 200.0, "height": 400.0}
    )
    assert renderer.hit_test(150.0, 100.0) is True
    assert renderer.hit_test(99.0, 100.0) is False
    assert renderer.hit_test(150.0, 451.0) is False


def test_fps_changes_timer_interval():
    renderer, _, _ = _make_renderer()
    timer = renderer._ensure_timer()
    assert timer.interval() == 33
    renderer.set_fps(60)
    assert timer.interval() == 17
