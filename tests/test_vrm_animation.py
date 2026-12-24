"""Step 12b tests: the VRM animation loop composes one intent frame per tick.

These use a fake widget and fake clock so the command stream is deterministic.
No browser, model file, or Qt event loop is required; the real QTimer is still
exercised by ``run.bat``/preview, while these tests call ``_tick`` directly.
"""

from __future__ import annotations

import math
import random
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

pytestmark = pytest.mark.gui

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint  # noqa: E402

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
        self.hit = _Signal()
        self.model_bounds = _Signal()

    def _record(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((name, args, kwargs))

    def set_fps(self, fps: int) -> None:
        self._record("set_fps", fps)

    def load_model(self, path: str, profile: dict | None = None) -> None:
        self._record("load_model", path, profile=profile)

    def probe_hit(self, x: float, y: float) -> None:
        self._record("probe_hit", x, y)

    def width(self) -> int:
        return 400

    def height(self) -> int:
        return 600

    def mapFromGlobal(self, pos: QPoint) -> QPoint:
        return pos

    def set_intents(
        self,
        additive: dict[str, float] | None = None,
        override: dict[str, float] | None = None,
        pose: dict[str, Any] | None = None,
        hand_pose: dict[str, Any] | None = None,
    ) -> None:
        self._record(
            "set_intents", additive=additive, override=override, pose=pose,
            hand_pose=hand_pose,
        )

    def set_mood(self, mood: str) -> None:
        self._record("set_mood", mood)

    def set_expression(self, name: str, weight: float = 1.0) -> None:
        self._record("set_expression", name, weight)

    def play_gesture(self, name: str, args: dict | None = None) -> None:
        self._record("play_gesture", name, args=args)

    def play_pose_timeline(self, keys: list[dict], **kwargs: Any) -> None:
        self.calls.append(("play_pose_timeline", (keys,), dict(kwargs)))

    def stop_pose(self, **kwargs: Any) -> None:
        self.calls.append(("stop_pose", (), dict(kwargs)))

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
    # Real QCursor.pos() would make every frame test depend on the mouse.
    kwargs.setdefault("cursor_provider", lambda: None)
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
    renderer.update_art("joyful", True, crossfade=False)
    renderer.note_speech_start("hello there")
    renderer.set_mouth_envelope([0.0, 0.4, 0.8, 1.0, 0.8, 0.4, 0.0], 100.0)

    clock.advance(0.2)
    renderer._tick()
    frame = _latest(widget)
    mouth = float(frame["override"]["mouth.open"])
    expressions = frame["pose"]["expressions"]
    viseme = next(
        (w for n, w in expressions.items() if n in {"oh", "ou", "ih", "ee"}),
        0.0,
    )
    # aa carries the main weight and a second shape is blended on top.
    assert mouth + viseme > 0.3
    assert expressions["aa"] == pytest.approx(mouth)
    # Step 16i: while speaking the mood's expression layer is capped so it
    # cannot pin the mouth; the lip sync above is unaffected.
    assert expressions["happy"] == pytest.approx(
        0.8 * renderer._moods.spec("joyful").speaking_max_weight
    )

    # Past the end of the 700 ms envelope the mouth releases to exactly zero
    # instead of sticking (dt-scaled release, so it takes a few ticks).
    for _ in range(10):
        clock.advance(0.1)
        renderer._tick()
    frame = _latest(widget)
    assert frame["override"]["mouth.open"] == pytest.approx(0.0)
    assert frame["pose"]["expressions"]["aa"] == pytest.approx(0.0)


def _mood_renderer() -> tuple[VrmRenderer, FakeVrmWidget, FakeClock]:
    return _make_renderer(
        behavior_director_enabled=False,
        idle_enabled=False,
        cursor_follow=False,
    )


def test_joyful_mood_survives_zero_mouth_smile():
    renderer, widget, _ = _mood_renderer()
    renderer.update_art("joyful", False, crossfade=False)

    renderer.set_intents({"mouth.smile": 0.0}, {})
    expressions = _latest(widget)["pose"]["expressions"]

    assert expressions["happy"] == pytest.approx(0.8)
    assert expressions["sad"] == pytest.approx(0.0)


def test_negative_mouth_smile_reduces_happy_and_sad_stays_clamped():
    renderer, widget, _ = _mood_renderer()
    renderer.update_art("joyful", False, crossfade=False)

    renderer.set_intents({"mouth.smile": -0.5}, {})
    expressions = _latest(widget)["pose"]["expressions"]

    assert expressions["happy"] == pytest.approx(0.3)
    assert expressions["sad"] == pytest.approx(0.25)
    assert expressions["sad"] <= 1.0

    renderer.update_art("sad", False, crossfade=False)
    renderer.set_intents({"mouth.smile": -1.0}, {})
    expressions = _latest(widget)["pose"]["expressions"]
    assert expressions["sad"] == 1.0


def test_blink_still_works_during_a_mood():
    renderer, widget, _ = _mood_renderer()
    renderer.update_art("joyful", False, crossfade=False)

    renderer.set_intents({}, {"eye.left.open": 0.0, "eye.right.open": 0.0})
    pose = _latest(widget)["pose"]

    assert pose["expressions"]["happy"] == pytest.approx(0.8)
    assert pose["expressions"]["blinkLeft"] == pytest.approx(1.0)
    assert pose["expressions"]["blinkRight"] == pytest.approx(1.0)


_CONFLICTS = {
    "happy": {"eye": 0.6261, "mouth": 1.6536},
    "surprised": {"eye": 0.0, "mouth": 1.551},
}


def test_mood_expression_is_capped_by_measured_conflicts():
    renderer, _, _ = _mood_renderer()
    renderer._expression_conflicts = dict(_CONFLICTS)
    renderer.update_art("joyful", False, crossfade=False)

    happy = renderer._mood_expr_target["happy"]
    assert 0.0 < happy < 0.8
    eye = happy * _CONFLICTS["happy"]["eye"]
    mouth = happy * _CONFLICTS["happy"]["mouth"]
    assert eye <= 1.0 - renderer._moods.eye_open_floor + 1e-9
    assert mouth <= renderer._moods.idle_mouth_budget + 1e-9


def test_speaking_tightens_the_mood_mouth_budget():
    renderer, _, _ = _mood_renderer()
    renderer._expression_conflicts = dict(_CONFLICTS)

    renderer.update_art("joyful", False, crossfade=False)
    idle = renderer._mood_expr_target["happy"]
    renderer.update_art("joyful", True, crossfade=False)
    speaking = renderer._mood_expr_target["happy"]

    assert speaking < idle
    assert speaking * _CONFLICTS["happy"]["mouth"] <= (
        renderer._moods.speaking_mouth_budget + 1e-9
    )
    # Blink still gets its own full expression under the mood.
    renderer.set_intents({}, {"eye.left.open": 0.0, "eye.right.open": 0.0})
    pose = _latest(renderer._widget)["pose"]
    assert pose["expressions"]["blinkLeft"] == pytest.approx(1.0)
    assert pose["expressions"]["blinkRight"] == pytest.approx(1.0)


def test_mood_cap_disappears_without_conflict_data():
    renderer, _, _ = _mood_renderer()
    renderer.update_art("joyful", False, crossfade=False)
    assert renderer._mood_expr_target["happy"] == pytest.approx(0.8)


def test_loaded_conflicts_and_override_policy_are_adopted():
    renderer, _, _ = _mood_renderer()
    renderer.update_art("joyful", False, crossfade=False)
    caps = dict(_LOADED_CAPS)
    caps["expressionConflicts"] = {
        "happy": {"eye": 0.5, "mouth": 1.0},
    }
    caps["expressionOverridePolicy"] = {
        "normalized": 1, "expressions": ["happy"],
    }
    renderer._on_loaded(caps)

    assert renderer._expression_conflicts["happy"] == {
        "eye": 0.5, "mouth": 1.0,
    }
    # The current mood is re-derived with the fresh conflicts.
    assert renderer._mood_expr_target["happy"] < 0.8


def test_mood_change_command_stream_golden():
    """Golden: idle -> joyful for five 30 fps ticks.

    Values are hard-coded from the configured ``1 - exp(-4.9*dt)`` smoothing, not
    re-derived with the production helper in the assertion.
    """
    renderer, widget, clock = _mood_renderer()
    renderer.update_art("joyful", False)

    happy: list[float] = []
    head_pitch: list[float] = []
    for _ in range(5):
        clock.advance(1.0 / 30.0)
        renderer._tick()
        frame = _latest(widget)
        happy.append(float(frame["pose"]["expressions"]["happy"]))
        head_pitch.append(float(frame["additive"]["head.pitch"]))

    assert happy == pytest.approx(
        [0.120554, 0.222941, 0.309899, 0.383753, 0.446478], abs=1e-6
    )
    assert head_pitch == pytest.approx(
        [0.150692, 0.278676, 0.387374, 0.479691, 0.558098], abs=1e-6
    )


def test_procedural_gesture_is_a_timed_head_pitch_offset():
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
                "name": "sway",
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


def test_wink_holds_one_eye_closed_while_the_other_blinks():
    renderer, widget, clock = _make_renderer()
    renderer.apply_body_actions(
        [
            {
                "kind": "wink",
                "side": "right",
                "intents": {"eye.right.open": 0.0},
                "duration": 30.0,
            }
        ]
    )

    right_values: list[float] = []
    max_left = 0.0
    for index in range(600):
        clock.advance(1.0 / 30.0)
        renderer._tick()
        expressions = _latest(widget)["pose"]["expressions"]
        right_values.append(float(expressions["blinkRight"]))
        max_left = max(max_left, float(expressions["blinkLeft"]))
        if index < 4:
            continue
        assert float(expressions["blinkRight"]) == pytest.approx(1.0)

    assert max_left > 0.5
    assert min(right_values[4:]) == pytest.approx(1.0)


def test_no_mouth_flap_when_lip_sync_is_off():
    renderer, widget, clock = _make_renderer(
        behavior_director_enabled=False,
        idle_enabled=False,
        lip_sync_enabled=False,
    )
    renderer.update_art("idle", True)
    mouth_values: list[float] = []
    for _ in range(12):
        clock.advance(1.0 / 30.0)
        renderer._tick()
        override = _latest(widget)["override"] or {}
        mouth_values.append(float(override.get("mouth.open", 0.0)))
    # Step 16d: no envelope and no audio-driven flap when lip sync is off.
    assert max(mouth_values) == 0.0


def test_lip_sync_offset_shifts_mouth_timing():
    no_offset, widget_a, clock_a = _make_renderer(
        behavior_director_enabled=False,
        idle_enabled=False,
        lip_sync_offset_ms=0.0,
    )
    offset, widget_b, clock_b = _make_renderer(
        behavior_director_enabled=False,
        idle_enabled=False,
        lip_sync_offset_ms=100.0,
    )
    envelope = [0.0, 0.1, 0.9, 0.1, 0.0]
    for renderer, clock in ((no_offset, clock_a), (offset, clock_b)):
        renderer.note_speech_start("hello")
        renderer.set_mouth_envelope(envelope, 100.0)
        clock.advance(0.2)
        renderer._tick()

    mouth_a = float(_latest(widget_a)["override"]["mouth.open"])
    mouth_b = float(_latest(widget_b)["override"]["mouth.open"])
    assert mouth_b < mouth_a - 0.2


def test_touch_gesture_reaches_the_next_frame():
    renderer, widget, clock = _make_renderer()
    renderer.play_touch_gesture("content")
    clock.advance(1.0 / 30.0)
    renderer._tick()
    additive = _latest(widget)["additive"] or {}
    assert "eye.left.open" in additive
    assert additive["eye.left.open"] < 1.0


def test_director_off_removes_drift_but_keeps_blinks():
    renderer, widget, clock = _make_renderer()
    yaws: list[float] = []
    for _ in range(120):
        clock.advance(1.0 / 30.0)
        renderer._tick()
        yaws.append(float((_latest(widget)["additive"] or {}).get("head.yaw", 0.0)))
    assert max(abs(value) for value in yaws) > 0.01

    renderer.set_behavior_director(False)
    still_yaws: list[float] = []
    max_blink = 0.0
    for _ in range(900):
        clock.advance(1.0 / 30.0)
        renderer._tick()
        frame = _latest(widget)
        still_yaws.append(
            float((frame["additive"] or {}).get("head.yaw", 0.0))
        )
        max_blink = max(
            max_blink, float(frame["pose"]["expressions"]["blinkLeft"])
        )
    assert max(abs(value) for value in still_yaws) == pytest.approx(0.0)
    assert max_blink > 0.5


def test_cursor_poll_moves_head_toward_cursor():
    cursor = [QPoint(390, 300)]
    renderer, widget, clock = _make_renderer(
        behavior_director_enabled=False,
        idle_enabled=False,
        cursor_provider=lambda: cursor[0],
    )
    for _ in range(30):
        clock.advance(1.0 / 30.0)
        renderer._tick()
    additive = _latest(widget)["additive"]
    assert additive["head.yaw"] > 0.0
    assert additive["eyes.x"] > 0.0

    cursor[0] = QPoint(10, 300)
    for _ in range(30):
        clock.advance(1.0 / 30.0)
        renderer._tick()
    additive = _latest(widget)["additive"]
    assert additive["head.yaw"] < 0.0
    assert additive["eyes.x"] < 0.0


def test_idle_gain_peaks_stay_in_target_ranges():
    renderer, widget, clock = _make_renderer()
    peaks = {name: 0.0 for name in ("head", "spine", "upperChest")}
    for _ in range(900):
        clock.advance(1.0 / 30.0)
        renderer._tick()
        bones = _latest(widget)["pose"]["bones"]
        for name in peaks:
            axes = bones.get(name, {})
            peak = max(abs(float(v)) for v in axes.values()) if axes else 0.0
            peaks[name] = max(peaks[name], math.degrees(peak))
    assert 1.0 <= peaks["head"] <= 3.0
    assert 0.5 <= peaks["spine"] <= 1.5
    assert 0.5 <= peaks["upperChest"] <= 1.0


def test_hit_test_uses_raycast_hit_events():
    renderer, widget, _ = _make_renderer()
    assert renderer.hit_test(10, 10) is True  # permissive before first result

    widget.hit.emit(
        "head",
        {
            "inside": True,
            "zone": "head",
            "screen_x": 150.0,
            "screen_y": 100.0,
            "position": [0.0, 1.7, 0.0],
        },
    )
    assert renderer.hit_test(150.0, 100.0) is True
    assert renderer.touch_zone_at(150.0, 100.0) == "head"
    assert renderer.hit_test(99.0, 100.0) is True  # stale probe: ask again

    widget.hit.emit(
        "",
        {"inside": False, "zone": "", "screen_x": 150.0, "screen_y": 100.0},
    )
    assert renderer.hit_test(150.0, 100.0) is False
    assert renderer.touch_zone_at(150.0, 100.0) is None


def test_hit_test_never_rejects_a_stale_hit():
    renderer, widget, clock = _make_renderer()
    widget.hit.emit(
        "head",
        {
            "inside": True,
            "zone": "head",
            "screen_x": 150.0,
            "screen_y": 100.0,
            "position": [0.0, 1.7, 0.0],
        },
    )
    clock.advance(1.0)
    # The cached result is too old to reject a click...
    assert renderer.hit_test(150.0, 100.0) is True
    # ...and too old to claim a touch zone.
    assert renderer.touch_zone_at(150.0, 100.0) is None


def test_probes_are_suppressed_during_drags():
    renderer, widget, _ = _make_renderer()
    renderer.set_probe_suppressed(True)
    renderer.probe_hit(10.0, 20.0)
    assert not [c for c in widget.calls if c[0] == "probe_hit"]
    renderer.set_probe_suppressed(False)
    renderer.probe_hit(10.0, 20.0)
    assert [c for c in widget.calls if c[0] == "probe_hit"]


def test_unchanged_intent_frame_is_not_resent():
    renderer, widget, _ = _make_renderer()
    renderer.set_intents({"head.yaw": 1.0}, {})
    renderer.set_intents({"head.yaw": 1.0}, {})
    assert len(widget.intents_calls()) == 1
    renderer.set_intents({"head.yaw": 2.0}, {})
    assert len(widget.intents_calls()) == 2


def test_fps_changes_timer_interval():
    renderer, _, _ = _make_renderer()
    timer = renderer._ensure_timer()
    assert timer.interval() == 33
    renderer.set_fps(60)
    assert timer.interval() == 17


def test_play_pose_timeline_expands_semantic_pose_for_the_page():
    renderer, widget, _ = _make_renderer()
    renderer._humanoid_bones.add("leftIndexProximal")
    document = {
        "version": 1,
        "name": "Renderer pose",
        "keys": [
            {
                "t": 0.0,
                "ease": "smooth",
                "pose": {
                    "version": 1,
                    "joints": {"head.yaw": 20, "rightArm.raise": 40},
                    "hands": {"left": "fist"},
                    "expressions": {"happy": 0.5},
                    "gaze": {"yaw": 0.25, "pitch": -0.1},
                },
            },
            {
                "t": 1.0,
                "ease": "linear",
                "pose": {"version": 1, "joints": {"head.yaw": -20}},
            },
        ],
    }
    assert renderer.play_pose_timeline(document, loops=2, speed=1.5) is True
    calls = [c for c in widget.calls if c[0] == "play_pose_timeline"]
    assert len(calls) == 1
    keys = calls[0][1][0]
    assert keys[0]["bones"]["head"]["y"] == pytest.approx(20.0)
    assert keys[0]["bones"]["rightUpperArm"]["z"] == pytest.approx(-40.0)
    assert keys[0]["bones"]["leftIndexProximal"]["z"] > 0.0
    assert keys[0]["expressions"] == {"happy": 0.5}
    assert keys[0]["gaze"] == {"yaw": 0.25, "pitch": -0.1}
    assert keys[1]["bones"]["head"]["y"] == pytest.approx(-20.0)
    assert calls[0][2]["loops"] == 2
    assert calls[0][2]["speed"] == pytest.approx(1.5)
    assert renderer.pose_is_playing() is True

    renderer.stop_pose()
    assert renderer.pose_is_playing() is False
    stops = [c for c in widget.calls if c[0] == "stop_pose"]
    assert stops and stops[-1][2]["immediate"] is False
