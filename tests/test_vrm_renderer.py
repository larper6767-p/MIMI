"""Steps 11-12 tests: VrmRenderer implements AvatarRenderer and maps intents.

All tests run against a fake VrmWidget bridge — no browser, no model file, no
Qt event loop is required.  The ``gui`` mark is applied because VrmWidget
imports PySide6.  The real numeric arm-position and intent-sign checks are the
slow Playwright tests in ``test_vrm_rest_pose_numeric.py`` and
``test_vrm_intent_signs.py``.
"""

from __future__ import annotations

import json
import logging
import math
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, call

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.renderer import AvatarRenderer, Capabilities  # noqa: E402

pytestmark = pytest.mark.gui

pytest.importorskip("PySide6")

from avatar.vrm_renderer import (  # noqa: E402
    VrmRenderer,
    build_rest_pose_args,
    capabilities_from_loaded,
    load_vrm_map,
)
from avatar.view import VrmView  # noqa: E402

# ── helpers ───────────────────────────────────────────────────────────────────

_VRM_MAP_PATH = ROOT / "config" / "avatar_maps" / "vrm.json"
_MIMI2 = ROOT / "characters" / "MIMI2.vrm"


class FakeVrmWidget:
    """Minimal VrmWidget stand-in that records calls and can fire signals."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        # Fake PySide6-style signals as plain lists of connected callables.
        self._ready_cbs: list = []
        self._loaded_cbs: list = []
        self._error_cbs: list = []

        class _Signal:
            def __init__(self, cb_list):
                self._cbs = cb_list

            def connect(self, fn):
                self._cbs.append(fn)

            def emit(self, *args):
                for cb in self._cbs:
                    cb(*args)

        self.ready = _Signal(self._ready_cbs)
        self.loaded = _Signal(self._loaded_cbs)
        self.error = _Signal(self._error_cbs)
        self.hit = _Signal([])
        self.model_bounds = _Signal([])
        self.clip_finished = _Signal([])
        self.pose_started = _Signal([])
        self.pose_stopped = _Signal([])
        self.view_state = _Signal([])

    def _record(self, name, *args, **kwargs):
        self.calls.append((name, args, kwargs))

    def set_fps(self, fps): self._record("set_fps", fps)
    def set_lighting(self, lighting):
        self._record("set_lighting", dict(lighting))
    def load_model(self, path, profile=None):
        self._record("load_model", path, profile=profile)
    def probe_hit(self, x, y): self._record("probe_hit", x, y)
    def width(self): return 400
    def height(self): return 600
    def set_intents(self, additive=None, override=None, pose=None,
                    hand_pose=None):
        self._record(
            "set_intents", additive=additive, override=override, pose=pose,
            hand_pose=hand_pose,
        )
    def set_mood(self, mood): self._record("set_mood", mood)
    def set_expression(self, name, weight=1.0):
        self._record("set_expression", name, weight)
    def play_gesture(self, name, args=None):
        self._record("play_gesture", name, args=args)
    def set_frame(self, width, height, x=None, y=None):
        self._record("set_frame", width, height, x=x, y=y)
    def set_view(self, yaw, pitch, zoom, pan_x=0.0, pan_y=0.0,
                 pan_z=0.0, ease_ms=0.0):
        self._record("set_view", yaw, pitch, zoom, pan_x, pan_y, pan_z, ease_ms)
    def view_preset(self, name):
        self._record("view_preset", name)
    def zoom_at(self, x, y, steps):
        self._record("zoom_at", x, y, steps)
    def play_clip(self, name, url, loops=1):
        self._record("play_clip", name, url, loops)
    def stop_clip(self):
        self._record("stop_clip")
    def play_pose_timeline(self, keys, *, loops=1, speed=1.0,
                           fade_in_ms=250.0, fade_out_ms=250.0,
                           max_speed=540.0, name=""):
        self.calls.append((
            "play_pose_timeline",
            (keys,),
            {
                "loops": loops,
                "speed": speed,
                "fade_in_ms": fade_in_ms,
                "fade_out_ms": fade_out_ms,
                "max_speed": max_speed,
                "name": name,
            },
        ))
    def stop_pose(self, immediate=False):
        self._record("stop_pose", immediate=immediate)
    def dispose(self): self._record("dispose")

    def fire_ready(self):
        for cb in self._ready_cbs:
            cb()

    def fire_loaded(self, caps: dict):
        for cb in self._loaded_cbs:
            cb(caps)

    def fire_error(self, msg: str, detail: str = ""):
        for cb in self._error_cbs:
            cb(msg, detail)


def _make_renderer(**kwargs) -> tuple[VrmRenderer, FakeVrmWidget]:
    widget = FakeVrmWidget()
    renderer = VrmRenderer(
        widget=widget,
        model_path=str(_MIMI2) if _MIMI2.exists() else "/fake/model.vrm",
        map_path=str(_VRM_MAP_PATH) if _VRM_MAP_PATH.exists() else None,
        **kwargs,
    )
    return renderer, widget


_SAMPLE_LOADED_CAPS = {
    "metaVersion": "1",
    "title": "MIMI2",
    "humanoidBones": ["head", "neck", "chest", "upperChest", "spine", "hips",
                      "leftShoulder", "rightShoulder",
                      "leftUpperArm", "rightUpperArm",
                      "leftLowerArm", "rightLowerArm",
                      "leftHand", "rightHand"],
    "expressions": [
        # MIMI2 has 14 expressions: VRM 1.0 presets minus lookUp/Down/Left/Right
        "happy", "angry", "sad", "relaxed", "surprised",
        "aa", "ih", "ou", "ee", "oh",
        "blink", "blinkLeft", "blinkRight",
        "neutral",
    ],
    "hasLookAt": True,
    "springBoneCount": 42,
    "height": 1.65,
    "license": {
        "author": "BORI",
        "authors": ["BORI"],
        "commercialUsage": "personalNonProfit",
        "allowRedistribution": False,
        "modification": "prohibited",
        "creditNotation": "required",
        "violent": False,
        "sexual": True,
        "avatarPermission": "onlySeparatelyLicensedPerson",
        "licenseUrl": "https://vrm.dev/licenses/1.0/",
    },
}


# ── protocol conformance ──────────────────────────────────────────────────────


def test_vrm_renderer_satisfies_protocol():
    """VrmRenderer must structurally satisfy the AvatarRenderer protocol."""
    renderer, _ = _make_renderer()
    assert isinstance(renderer, AvatarRenderer)


# ── capabilities before and after load ───────────────────────────────────────


def test_capabilities_before_load_are_safe():
    renderer, _ = _make_renderer()
    caps = renderer.capabilities()
    assert caps.renderer == "vrm"
    assert caps.model_id == ""
    assert not hasattr(caps, "raw_params")
    # Nothing is live until the model reports its targets.
    assert caps.intents == set()


def test_capabilities_after_loaded_event():
    renderer, widget = _make_renderer()
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)

    caps = renderer.capabilities()
    assert caps.renderer == "vrm"
    assert "MIMI2" in caps.model_id or caps.model_id.endswith(".vrm")
    assert caps.has_lookat is True
    assert caps.meta["spring_bone_count"] == 42
    assert abs(caps.meta["height"] - 1.65) < 1e-6
    assert caps.meta["vrm_version"] == "1"
    license_info = caps.meta["license"]
    assert license_info["author"] == "BORI"
    assert license_info["commercialUsage"] == "personalNonProfit"
    assert license_info["allowRedistribution"] is False
    assert license_info["modification"] == "prohibited"
    assert license_info["creditNotation"] == "required"
    assert license_info["violent"] is False
    assert license_info["sexual"] is True
    assert not hasattr(caps, "raw_params")
    assert not hasattr(caps, "fx")
    # All 14 MIMI2 preset expressions should be in the list.
    assert set(_SAMPLE_LOADED_CAPS["expressions"]) <= set(caps.expressions)
    # Every mapped intent has its real target in this sample model.
    assert caps.intents == {
        "head.yaw", "head.pitch", "head.roll",
        "body.yaw", "body.pitch", "body.roll",
        "chest.yaw", "chest.pitch",
        "shoulders.yaw", "shoulders.pitch",
        "eyes.x", "eyes.y",
        "eye.left.open", "eye.right.open",
        "mouth.open", "mouth.smile",
        "breath",
    }


def test_capabilities_only_lists_intents_the_model_can_apply():
    renderer, widget = _make_renderer()
    widget.fire_ready()
    caps = dict(_SAMPLE_LOADED_CAPS)
    caps["humanoidBones"] = ["spine"]
    caps["expressions"] = ["aa"]
    caps["hasLookAt"] = False
    widget.fire_loaded(caps)

    assert renderer.capabilities().intents == {
        "body.yaw", "body.pitch", "body.roll", "mouth.open",
    }


def test_loaded_logs_licence_meta(caplog):
    renderer, widget = _make_renderer()  # noqa: F841 - keeps the widget alive
    widget.fire_ready()
    with caplog.at_level(logging.INFO, logger="avatar.vrm_renderer"):
        widget.fire_loaded(_SAMPLE_LOADED_CAPS)

    assert "[vrm] licence:" in caplog.text
    assert "author='BORI'" in caplog.text
    assert "commercialUsage='personalNonProfit'" in caplog.text
    assert "allowRedistribution=False" in caplog.text
    assert "modification='prohibited'" in caplog.text
    assert "creditNotation='required'" in caplog.text
    assert "violent=False" in caplog.text
    assert "sexual=True" in caplog.text


def test_capabilities_split_preset_and_custom_expressions():
    payload = dict(_SAMPLE_LOADED_CAPS)
    payload["expressions"] = ["happy", "Fcl_ALL_Blush"]
    payload["presetExpressions"] = ["happy"]
    payload["customExpressions"] = ["Fcl_ALL_Blush"]

    caps = capabilities_from_loaded(
        payload, load_vrm_map(_VRM_MAP_PATH), "model.vrm"
    )

    assert caps.expressions == ["happy", "Fcl_ALL_Blush"]
    assert caps.meta["preset_expressions"] == ["happy"]
    assert caps.meta["custom_expressions"] == ["Fcl_ALL_Blush"]


def test_capabilities_moods_list():
    renderer, widget = _make_renderer()
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
    assert renderer.capabilities().moods == [
        "idle", "joyful", "excited", "embarrassed", "sad", "angry",
        "surprised", "curious", "relaxed", "love", "aroused",
    ]


# ── ready → load_model flow ───────────────────────────────────────────────────


def test_ready_signal_triggers_load_model():
    renderer, widget = _make_renderer()
    assert not any(c[0] == "load_model" for c in widget.calls)
    widget.fire_ready()
    load_calls = [c for c in widget.calls if c[0] == "load_model"]
    assert len(load_calls) == 1


def test_fps_sent_on_construction():
    _, widget = _make_renderer(fps=24)
    fps_calls = [c for c in widget.calls if c[0] == "set_fps"]
    assert fps_calls
    assert fps_calls[0][1][0] == 24


def test_lighting_sent_on_construction_and_when_changed():
    _, widget = _make_renderer(
        lighting={
            "horizontal_angle": 500.0,
            "vertical_angle": -100.0,
            "intensity": 9.0,
            "color": "#AABBCC",
            "ambient_intensity": -1.0,
            "fill_intensity": 0.2,
            "rim_intensity": 0.3,
        }
    )
    calls = [c for c in widget.calls if c[0] == "set_lighting"]
    assert calls and calls[0][1][0] == {
        "horizontal_angle": 180.0,
        "vertical_angle": -90.0,
        "intensity": 2.0,
        "color": "#aabbcc",
        "ambient_intensity": 0.0,
        "fill_intensity": 0.2,
        "rim_intensity": 0.3,
    }

    renderer, widget = _make_renderer()
    assert renderer.lighting.intensity == pytest.approx(1.15)
    renderer.set_lighting({"intensity": 0.7, "color": "#FFEEDD"})
    latest = [c for c in widget.calls if c[0] == "set_lighting"][-1][1][0]
    assert latest["intensity"] == pytest.approx(0.7)
    assert latest["color"] == "#ffeedd"
    # Omitted fields fall back to defaults instead of carrying old values.
    assert latest["horizontal_angle"] == pytest.approx(-32.0)
    assert latest["rim_intensity"] == pytest.approx(0.35)


def test_ready_signal_reapplies_lighting_before_load():
    _, widget = _make_renderer()
    widget.calls.clear()
    widget.fire_ready()
    names = [c[0] for c in widget.calls]
    assert names.index("set_lighting") < names.index("load_model")


# ── rest pose ─────────────────────────────────────────────────────────────────


def test_rest_pose_sent_after_loaded():
    renderer, widget = _make_renderer()
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)

    gesture_calls = [(c[1][0], c[2].get("args"))
                     for c in widget.calls if c[0] == "play_gesture"]
    rest_calls = [(name, args) for name, args in gesture_calls
                  if name == "rest_pose"]
    assert len(rest_calls) == 1, "rest_pose gesture should be sent once"
    bones = rest_calls[0][1]["bones"]
    assert "leftUpperArm" in bones
    assert "rightUpperArm" in bones
    # Arms must rotate downward: leftUpperArm z < 0, rightUpperArm z > 0
    # (values are in radians; ~65 deg ≈ 1.13 rad)
    assert bones["leftUpperArm"]["z"] < 0
    assert bones["rightUpperArm"]["z"] > 0


def test_rest_pose_angles_are_radians():
    """Python converts degrees to radians before sending."""
    renderer, widget = _make_renderer()
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
    gesture_calls = [(c[1][0], c[2].get("args"))
                     for c in widget.calls if c[0] == "play_gesture"]
    rest = next(args for name, args in gesture_calls if name == "rest_pose")
    left_z = rest["bones"]["leftUpperArm"]["z"]
    # 65 degrees in radians is ~1.134; value must not still be 65
    assert abs(left_z) < math.pi  # always < π (180 deg)
    assert abs(left_z) > 0.5      # and meaningfully non-zero


@pytest.mark.skipif(
    not _VRM_MAP_PATH.exists(),
    reason="config/avatar_maps/vrm.json not present",
)
def test_rest_pose_command_matches_shared_builder():
    """VrmRenderer and the preview/test share one degree-to-radian builder."""
    renderer, widget = _make_renderer()
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
    gesture_calls = [(c[1][0], c[2].get("args"))
                     for c in widget.calls if c[0] == "play_gesture"]
    rest = next(args for name, args in gesture_calls if name == "rest_pose")
    assert rest["bones"] == build_rest_pose_args(load_vrm_map(_VRM_MAP_PATH))


def test_renderer_exposes_widget_for_qt_layout():
    """Pet needs the real QWidget for setGeometry/x/y/mouse tracking."""
    renderer, widget = _make_renderer()
    assert renderer.widget is widget


# ── no-op methods ─────────────────────────────────────────────────────────────


def test_play_motion_returns_false():
    renderer, _ = _make_renderer()
    assert renderer.play_motion("scene1") is False


def test_motion_is_playing_returns_false():
    renderer, _ = _make_renderer()
    assert renderer.motion_is_playing() is False


def test_motion_names_lists_manifest_clips():
    renderer, _ = _make_renderer()
    names = set(renderer.motion_names())
    assert {"idle_a", "idle_b", "nod", "shake", "tilt"} == names
    # Step 16f: the broken arm/talking VRMA clips were replaced by pose timelines.
    assert {
        "wave_big", "point_forward", "shrug", "hands_open_explain",
        "think_chin", "cheer", "hug_self", "counting_fingers",
        "heart_hands", "talking_1", "talking_2", "talking_3",
    }.isdisjoint(names)
    assert {
        "wave", "explain", "shrug", "point", "think", "cheer", "hug",
        "count", "heart", "talking_1", "talking_2", "talking_3",
    } <= set(renderer.gesture_names())


def test_play_motion_contract_for_vrma_clip():
    renderer, widget = _make_renderer()
    assert renderer.play_motion("nod", loops=2) is True
    assert renderer.motion_is_playing() is True
    calls = [c for c in widget.calls if c[0] == "play_clip"]
    assert calls[-1][1][0] == "nod"
    assert calls[-1][1][1].endswith("nod.vrma")
    assert calls[-1][1][2] == 2
    widget.clip_finished.emit("nod")
    assert renderer.motion_is_playing() is False
    assert renderer.play_motion("no-such-clip") is False
    assert renderer.play_motion("wave") is False


def test_stop_motion_stops_the_page_clip():
    renderer, widget = _make_renderer()
    assert renderer.play_motion("nod")
    renderer.stop_motion()
    assert renderer.motion_is_playing() is False
    assert [c for c in widget.calls if c[0] == "stop_clip"]


def test_stop_motion_does_not_raise():
    renderer, _ = _make_renderer()
    renderer.stop_motion()


def test_set_behavior_director_does_not_raise():
    renderer, _ = _make_renderer()
    renderer.set_behavior_director(True)
    renderer.set_behavior_director(False)


# ── update_art / moods ────────────────────────────────────────────────────────


def test_update_art_sends_set_mood():
    renderer, widget = _make_renderer()
    renderer.update_art("happy", False)
    mood_calls = [c for c in widget.calls if c[0] == "set_mood"]
    assert any(c[1][0] == "happy" for c in mood_calls)


def test_known_moods_before_load():
    renderer, _ = _make_renderer()
    assert renderer.known_moods() == [
        "idle", "joyful", "excited", "embarrassed", "sad", "angry",
        "surprised", "curious", "relaxed", "love", "aroused",
    ]


def test_reload_emotions_applies_edited_mood_weights(tmp_path):
    config = json.loads(
        (ROOT / "config" / "vrm_moods.json").read_text(encoding="utf-8")
    )
    config["moods"]["joyful"]["expressions"] = {"happy": 0.4}
    path = tmp_path / "vrm_moods.json"
    path.write_text(json.dumps(config), encoding="utf-8")

    renderer, widget = _make_renderer(moods_path=path)
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)

    renderer.update_art("joyful", False, crossfade=False)
    renderer.set_intents({}, {})
    pose = [c for c in widget.calls if c[0] == "set_intents"][-1][2]["pose"]
    assert pose["expressions"]["happy"] == pytest.approx(0.4)

    config["moods"]["joyful"]["expressions"] = {"happy": 0.6}
    path.write_text(json.dumps(config), encoding="utf-8")
    renderer.reload_emotions()

    renderer.update_art("joyful", False, crossfade=False)
    renderer.set_intents({}, {})
    pose = [c for c in widget.calls if c[0] == "set_intents"][-1][2]["pose"]
    assert pose["expressions"]["happy"] == pytest.approx(0.6)


# ── intent mapping ────────────────────────────────────────────────────────────


def test_set_intents_forwarded_to_widget():
    renderer, widget = _make_renderer()
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
    renderer.set_intents({"head.yaw": 5.0}, {"breath": 0.3})
    intent_calls = [c for c in widget.calls if c[0] == "set_intents"]
    assert intent_calls
    kw = intent_calls[-1][2]
    assert kw["additive"] == {"head.yaw": 5.0}
    assert kw["override"] == {"breath": 0.3}
    pose = kw["pose"]
    assert pose["bones"]["head"]["y"] == pytest.approx(math.radians(3.25))
    assert pose["bones"]["neck"]["y"] == pytest.approx(math.radians(1.75))
    assert pose["bones"]["upperChest"]["x"] == pytest.approx(
        math.radians(-(0.3 - 0.5) * 3.0)
    )
    assert pose["auto_blink"] is True


def test_feed_cursor_blends_into_next_intent_frame():
    now = [100.0]

    def clock() -> float:
        return now[0]

    renderer, widget = _make_renderer(
        clock=clock,
        behavior_director_enabled=False,
        idle_enabled=False,
    )
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)

    renderer.feed_cursor(400, 0)
    assert not [c for c in widget.calls if c[0] == "set_intents"]

    for _ in range(30):
        now[0] += 1.0 / 30.0
        renderer._tick()
    kw = [c for c in widget.calls if c[0] == "set_intents"][-1][2]
    # Configured scales: head 12/10 degrees, eyes at half of their normalized range.
    assert kw["additive"]["head.yaw"] == pytest.approx(12.0, abs=1e-2)
    assert kw["additive"]["head.pitch"] == pytest.approx(10.0, abs=1e-2)
    assert kw["additive"]["eyes.x"] == pytest.approx(0.5, abs=1e-3)
    assert kw["additive"]["eyes.y"] == pytest.approx(0.5, abs=1e-3)
    assert kw["pose"]["look_at"] == {
        "yaw": pytest.approx(15.0, abs=1e-2),
        "pitch": pytest.approx(-15.0, abs=1e-2),
    }

    renderer.feed_cursor(200, 300)
    for _ in range(60):
        now[0] += 1.0 / 30.0
        renderer._tick()
    kw = [c for c in widget.calls if c[0] == "set_intents"][-1][2]
    additive = kw["additive"] or {}
    assert additive.get("head.yaw", 0.0) == pytest.approx(0.0, abs=1e-2)
    assert additive.get("head.pitch", 0.0) == pytest.approx(0.0, abs=1e-2)
    assert additive.get("eyes.x", 0.0) == pytest.approx(0.0, abs=1e-3)
    assert additive.get("eyes.y", 0.0) == pytest.approx(0.0, abs=1e-3)
    assert kw["pose"]["look_at"] == {
        "yaw": pytest.approx(0.0, abs=1e-2),
        "pitch": pytest.approx(0.0, abs=1e-2),
    }


def test_intent_stream_sends_golden_set_intents_command():
    """Golden: one semantic stream becomes the exact mapped command."""
    renderer, widget = _make_renderer()
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)

    renderer.set_intents(
        {
            "head.yaw": 10.0,
            "head.pitch": -5.0,
            "head.roll": 4.0,
            "body.yaw": 2.0,
            "body.pitch": 3.0,
            "body.roll": -4.0,
            "chest.yaw": 3.0,
            "chest.pitch": -2.0,
            "shoulders.yaw": 1.0,
            "shoulders.pitch": 2.0,
            "eyes.x": 0.5,
            "eyes.y": -0.25,
            "eye.left.open": 0.2,
            "eye.right.open": 0.9,
            "mouth.open": 0.4,
            "mouth.smile": -0.5,
            "breath": 0.8,
        },
        {"head.yaw": 20.0, "eyes.x": -0.5},
    )

    kw = [c for c in widget.calls if c[0] == "set_intents"][-1][2]
    assert kw["pose"] == {
        "bones": {
            "chest": {
                "x": pytest.approx(math.radians(1.2)),
                "y": pytest.approx(math.radians(1.8)),
                "z": 0.0,
            },
            "head": {
                "x": pytest.approx(math.radians(3.25)),
                "y": pytest.approx(math.radians(13.0)),
                "z": pytest.approx(math.radians(-2.6)),
            },
            "leftShoulder": {
                "x": pytest.approx(math.radians(2.0)),
                "y": pytest.approx(math.radians(1.0)),
                "z": 0.0,
            },
            "neck": {
                "x": pytest.approx(math.radians(1.75)),
                "y": pytest.approx(math.radians(7.0)),
                "z": pytest.approx(math.radians(-1.4)),
            },
            "rightShoulder": {
                "x": pytest.approx(math.radians(2.0)),
                "y": pytest.approx(math.radians(1.0)),
                "z": 0.0,
            },
            "spine": {
                "x": pytest.approx(math.radians(-3.0)),
                "y": pytest.approx(math.radians(2.0)),
                "z": pytest.approx(math.radians(4.0)),
            },
            "upperChest": {
                "x": pytest.approx(math.radians(-0.1)),
                "y": pytest.approx(math.radians(1.2)),
                "z": 0.0,
            },
        },
        "look_at": {"yaw": -15.0, "pitch": 7.5},
        "expressions": {
            "blinkLeft": 0.8,
            "blinkRight": pytest.approx(0.1),
            "aa": 0.4,
            "happy": 0.0,
            "sad": 0.25,
        },
        "auto_blink": False,
    }


# ── apply_frame ───────────────────────────────────────────────────────────────


def test_apply_frame_sends_set_frame():
    from core.framing import Frame
    renderer, widget = _make_renderer()
    renderer.apply_frame(Frame(0, 0, 1, 1), width_px=400, height_px=600)
    frame_calls = [c for c in widget.calls if c[0] == "set_frame"]
    assert frame_calls
    args = frame_calls[-1][1]
    assert args[0] == 400.0
    assert args[1] == 600.0


def test_apply_frame_returns_false_for_zero_size():
    from core.framing import Frame
    renderer, _ = _make_renderer()
    assert renderer.apply_frame(Frame(0, 0, 1, 1), width_px=0) is False


# ── scale / offset ────────────────────────────────────────────────────────────


def test_get_model_scale_round_trips():
    renderer, _ = _make_renderer()
    renderer.set_model_scale(2.5)
    assert renderer.get_model_scale() == 2.5


def test_get_model_offset_round_trips():
    renderer, _ = _make_renderer()
    renderer.set_model_offset(0.1, -0.2)
    assert renderer.get_model_offset() == pytest.approx((0.1, -0.2))


# ── body control ──────────────────────────────────────────────────────────────


def test_is_body_enabled_default_true():
    renderer, _ = _make_renderer()
    assert renderer.is_body_enabled() is True


def test_body_disabled_suppresses_apply_body_actions():
    renderer, widget = _make_renderer(body_enabled=False)
    renderer.apply_body_actions([{"kind": "gesture", "name": "nod"}])
    gesture_calls = [c for c in widget.calls if c[0] == "play_gesture"
                     and c[1][0] == "nod"]
    assert not gesture_calls


def test_gesture_tag_with_a_clip_uses_the_clip():
    renderer, widget = _make_renderer()
    renderer.apply_body_actions([{"kind": "gesture", "name": "nod"}])
    assert [c for c in widget.calls if c[0] == "play_clip"][-1][1][0] == "nod"
    assert renderer._actions == []


def test_body_tag_gesture_uses_pose_timeline():
    renderer, widget = _make_renderer()
    renderer.apply_body_actions([{"kind": "gesture", "name": "wave"}])
    pose_calls = [c for c in widget.calls if c[0] == "play_pose_timeline"]
    assert pose_calls
    assert pose_calls[-1][2]["name"] == "wave"
    assert not [c for c in widget.calls if c[0] == "play_clip"]
    assert renderer._body_gesture_name == "wave"
    # Compatibility aliases from Step 16e resolve to the same pose timeline.
    assert renderer.play_body_gesture("wave_big") is True
    assert [c for c in widget.calls
            if c[0] == "play_pose_timeline"][-1][2]["name"] == "wave"


def test_capabilities_advertise_pose_gesture_names_and_legacy_aliases():
    renderer, widget = _make_renderer()
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
    gestures = renderer.capabilities().gestures
    for name in (
        "wave", "wave_big", "explain", "hands_open_explain", "shrug",
        "point", "point_forward", "think", "think_chin", "cheer", "hug",
        "hug_self", "count", "counting_fingers", "heart", "heart_hands",
        "talking_1", "talking_2", "talking_3",
    ):
        assert name in gestures


def test_touch_gesture_uses_pose_timeline_before_clip():
    renderer, widget = _make_renderer()
    renderer.play_touch_gesture("think")
    pose_calls = [c for c in widget.calls if c[0] == "play_pose_timeline"]
    assert pose_calls and pose_calls[-1][2]["name"] == "think"
    assert not [c for c in widget.calls if c[0] == "play_clip"]
    assert renderer._body_gesture_name == "think"


def test_set_view_clamps_and_forwards_to_widget():
    renderer, widget = _make_renderer()
    renderer.set_view(400.0, -100.0, 99.0, 0.5, -0.25, 0.1, 120.0)
    calls = [c for c in widget.calls if c[0] == "set_view"]
    assert calls
    yaw, pitch, zoom, pan_x, pan_y, pan_z, ease_ms = calls[-1][1]
    assert yaw == pytest.approx(40.0)
    assert pitch == pytest.approx(-80.0)
    assert zoom == pytest.approx(2.2)
    # VrmView clamps the pan vector to PAN_LIMIT (0.4 framing distances).
    scale = 0.4 / math.hypot(0.5, -0.25, 0.1)
    assert (pan_x, pan_y, pan_z) == pytest.approx(
        (0.5 * scale, -0.25 * scale, 0.1 * scale)
    )
    assert ease_ms == pytest.approx(120.0)


def test_view_press_preset_and_zoom_at_forward_to_the_widget():
    renderer, widget = _make_renderer()
    renderer.focus_preset("face")
    assert widget.calls[-1] == ("view_preset", ("face",), {})
    renderer.zoom_at(120.0, 240.0, 2)
    assert widget.calls[-1] == ("zoom_at", (120.0, 240.0, 2), {})


def test_view_state_event_updates_the_shared_view_and_callback():
    changes: list[VrmView] = []
    renderer, widget = _make_renderer(view_changed_callback=changes.append)
    widget.view_state.emit(
        {
            "yaw": 30.0,
            "pitch": 10.0,
            "zoom": 0.2,
            "pan_x": 0.1,
            "pan_y": -0.05,
            "pan_z": 0.02,
        }
    )
    assert renderer.view == VrmView(30.0, 10.0, 0.2, 0.1, -0.05, 0.02)
    assert changes[-1] == renderer.view


def test_view_state_event_ignores_non_mapping_payloads():
    renderer, widget = _make_renderer()
    before = renderer.view
    renderer._on_view_state(None)  # type: ignore[arg-type]
    renderer._on_view_state("nope")  # type: ignore[arg-type]
    assert renderer.view == before


def test_body_enabled_queues_timed_intent_offsets():
    now = [100.0]

    def clock() -> float:
        return now[0]

    renderer, widget = _make_renderer(
        clock=clock,
        body_enabled=True,
        behavior_director_enabled=False,
        idle_enabled=False,
    )
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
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
    assert renderer._actions
    now[0] += 0.2
    renderer._tick()
    kw = [c for c in widget.calls if c[0] == "set_intents"][-1][2]
    assert kw["additive"]["head.pitch"] == pytest.approx(6.0)
    # Timed actions are intent offsets, not out-of-band gesture commands.
    assert not [c for c in widget.calls if c[0] == "play_gesture"
                and c[1][0] == "sway"]


# ── idle clip scheduler (Step 16b) ────────────────────────────────────────────


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _idle_renderer(**kwargs):
    clock = _Clock()
    options = {
        "idle_clips_enabled": True,
        "idle_clip_min_s": 5.0,
        "idle_clip_max_s": 5.0,
        # Idle-scheduler tests stay focused; talking gestures have their own.
        "talking_gestures_enabled": False,
    }
    options.update(kwargs)
    renderer, widget = _make_renderer(
        clock=clock,
        cursor_follow=False,
        behavior_director_enabled=False,
        **options,
    )
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
    return renderer, widget, clock


def _played_clips(widget: FakeVrmWidget) -> list[str]:
    return [c[1][0] for c in widget.calls if c[0] == "play_clip"]


def test_idle_clip_fires_after_the_interval():
    renderer, widget, clock = _idle_renderer()
    renderer._tick()  # schedule the first delay
    clock.advance(4.9)
    renderer._tick()
    assert _played_clips(widget) == []
    clock.advance(0.2)
    renderer._tick()
    assert len(_played_clips(widget)) == 1


def test_idle_clip_does_not_play_while_speaking():
    renderer, widget, clock = _idle_renderer()
    renderer.note_speech_start("hello")
    for _ in range(40):
        clock.advance(1.0)
        renderer._tick()
    assert _played_clips(widget) == []


def test_idle_clip_is_interrupted_by_touch():
    renderer, widget, clock = _idle_renderer()
    renderer._tick()
    clock.advance(5.1)
    renderer._tick()
    assert renderer._idle_clip_active
    renderer.play_touch_gesture("nod")
    assert renderer._idle_clip_active is False
    assert [c for c in widget.calls if c[0] == "stop_clip"]
    assert "nod" in _played_clips(widget)


def test_idle_clip_is_not_repeated_back_to_back():
    renderer, widget, clock = _idle_renderer(
        idle_clip_min_s=1.0, idle_clip_max_s=1.0
    )
    names: list[str] = []
    for _ in range(6):
        renderer._tick()
        clock.advance(1.1)
        renderer._tick()
        name = _played_clips(widget)[-1]
        names.append(name)
        widget.clip_finished.emit(name)
    assert all(a != b for a, b in zip(names, names[1:]))


def test_idle_clips_disabled_by_config():
    renderer, widget, clock = _idle_renderer(idle_clips_enabled=False)
    for _ in range(50):
        clock.advance(1.0)
        renderer._tick()
    assert _played_clips(widget) == []


def test_idle_clips_respect_set_idle_enabled_false():
    renderer, widget, clock = _idle_renderer()
    renderer._tick()
    clock.advance(5.1)
    renderer._tick()
    assert renderer._idle_clip_active
    renderer.set_idle_enabled(False)
    assert renderer._idle_clip_active is False
    clock.advance(20.0)
    renderer._tick()
    assert len(_played_clips(widget)) == 1


# ── talking gesture scheduler (Step 16e) ─────────────────────────────────────


def _talking_renderer(**kwargs):
    clock = _Clock()
    options = {
        "idle_clips_enabled": False,
        "talking_gestures_enabled": True,
        "talking_gesture_min_s": 5.0,
        "talking_gesture_max_s": 5.0,
    }
    options.update(kwargs)
    renderer, widget = _make_renderer(
        clock=clock,
        cursor_follow=False,
        behavior_director_enabled=False,
        **options,
    )
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
    renderer.note_speech_start("hello there")
    return renderer, widget, clock


def _talking_clips(widget: FakeVrmWidget) -> list[str]:
    return [
        call[2].get("name", "")
        for call in widget.calls
        if call[0] == "play_pose_timeline"
        and str(call[2].get("name", "")).startswith("talking")
    ]


def test_talking_gesture_fires_after_the_interval():
    renderer, widget, clock = _talking_renderer()
    renderer._tick()
    clock.advance(4.9)
    renderer._tick()
    assert _talking_clips(widget) == []
    clock.advance(0.2)
    renderer._tick()
    assert len(_talking_clips(widget)) == 1
    assert renderer._talking_clip_active is True
    assert renderer._talking_pose_name == _talking_clips(widget)[-1]


def test_talking_gesture_does_not_play_when_not_speaking():
    renderer, widget, clock = _talking_renderer()
    renderer.update_art("idle", False, crossfade=False)
    for _ in range(40):
        clock.advance(1.0)
        renderer._tick()
    assert _talking_clips(widget) == []


def test_talking_gesture_is_not_repeated_back_to_back():
    renderer, widget, clock = _talking_renderer(
        talking_gesture_min_s=1.0, talking_gesture_max_s=1.0
    )
    renderer._tick()
    for _ in range(9):
        clock.advance(3.5)
        renderer._tick()
    names = _talking_clips(widget)
    assert len(names) >= 3
    assert all(a != b for a, b in zip(names, names[1:]))


def test_talking_pose_finishes_then_waits_for_the_next_interval():
    renderer, widget, clock = _talking_renderer()
    renderer._tick()
    clock.advance(5.2)
    renderer._tick()
    assert renderer._talking_clip_active is True
    duration = renderer._gestures_by_name[renderer._talking_pose_name].duration
    clock.advance(duration + 0.05)
    renderer._tick()
    assert renderer._talking_clip_active is False
    assert renderer._talking_pose_name == ""
    assert renderer._talking_next_at == pytest.approx(clock() + 5.0)
    clock.advance(4.9)
    renderer._tick()
    assert len(_talking_clips(widget)) == 1
    clock.advance(0.2)
    renderer._tick()
    assert len(_talking_clips(widget)) == 2


def test_talking_gestures_disabled_by_config():
    renderer, widget, clock = _talking_renderer(
        talking_gestures_enabled=False
    )
    for _ in range(30):
        clock.advance(1.0)
        renderer._tick()
    assert _talking_clips(widget) == []


def test_talking_gesture_is_skipped_right_after_touch():
    renderer, widget, clock = _talking_renderer()
    renderer.play_touch_gesture("nod")
    widget.clip_finished.emit("nod")
    for _ in range(2):
        clock.advance(0.5)
        renderer._tick()
    assert _talking_clips(widget) == []
    for _ in range(10):
        clock.advance(1.0)
        renderer._tick()
    assert _talking_clips(widget)


def test_talking_gesture_is_skipped_during_a_body_tag_clip():
    renderer, widget, clock = _talking_renderer()
    now = clock()
    renderer._actions.append(
        {
            "kind": "look",
            "name": "left",
            "mode": "add",
            "intents": {"head.yaw": 4.0},
            "start": now,
            "ends_at": now + 30.0,
        }
    )
    for _ in range(12):
        clock.advance(1.0)
        renderer._tick()
    assert _talking_clips(widget) == []


def test_talking_gesture_is_interrupted_by_touch():
    renderer, widget, clock = _talking_renderer()
    renderer._tick()
    clock.advance(5.1)
    renderer._tick()
    assert renderer._talking_clip_active
    renderer.play_touch_gesture("nod")
    assert renderer._talking_clip_active is False
    assert [c for c in widget.calls if c[0] == "stop_pose"]


def test_body_tag_gesture_interrupts_talking_and_blocks_until_it_ends():
    renderer, widget, clock = _talking_renderer()
    renderer._tick()
    clock.advance(5.1)
    renderer._tick()
    assert renderer._talking_clip_active
    renderer.apply_body_actions([{"kind": "gesture", "name": "wave"}])
    assert renderer._talking_clip_active is False
    assert renderer._body_gesture_name == "wave"
    pose_names = [
        c[2]["name"] for c in widget.calls if c[0] == "play_pose_timeline"
    ]
    assert pose_names[-1] == "wave"
    # While the body gesture runs, the talking scheduler stays quiet.
    before = list(_talking_clips(widget))
    clock.advance(1.0)
    renderer._tick()
    assert _talking_clips(widget) == before
    assert [
        c[2]["name"] for c in widget.calls if c[0] == "play_pose_timeline"
    ][-1] == "wave"
    # After it ends, the next talking gesture waits a fresh interval.
    clock.advance(2.0)
    renderer._tick()
    assert renderer._body_gesture_name == ""
    clock.advance(4.5)
    renderer._tick()
    clock.advance(1.0)
    renderer._tick()
    assert len(_talking_clips(widget)) >= 2
    assert _talking_clips(widget)[-1] != "wave"


# ── snapshot publisher / body log ─────────────────────────────────────────────


def test_set_snapshot_publisher_stored():
    renderer, _ = _make_renderer()
    cb = lambda: None  # noqa: E731
    renderer.set_snapshot_publisher(cb)
    assert renderer._snapshot_publisher is cb


def test_set_body_log_enabled():
    renderer, _ = _make_renderer()
    renderer.set_body_log_enabled(True)
    assert renderer._body_log_enabled is True


# ── dispose ───────────────────────────────────────────────────────────────────


def test_dispose_calls_widget_dispose():
    renderer, widget = _make_renderer()
    renderer.dispose()
    assert any(c[0] == "dispose" for c in widget.calls)


# ── vrm.json map ─────────────────────────────────────────────────────────────


@pytest.mark.skipif(
    not _VRM_MAP_PATH.exists(),
    reason="config/avatar_maps/vrm.json not present",
)
def test_vrm_map_has_required_keys():
    data = load_vrm_map(_VRM_MAP_PATH)
    assert data.raw.get("renderer") == "vrm"
    for key in ("head.yaw", "head.pitch", "eyes.x", "eyes.y",
                "mouth.open", "eye.left.open", "eye.right.open"):
        assert key in data.entries, f"vrm.json missing intent: {key}"


@pytest.mark.skipif(
    not _VRM_MAP_PATH.exists(),
    reason="config/avatar_maps/vrm.json not present",
)
def test_vrm_map_rest_pose_has_arm_bones():
    data = load_vrm_map(_VRM_MAP_PATH)
    rest = data.rest_pose
    assert "leftUpperArm" in rest
    assert "rightUpperArm" in rest


@pytest.mark.skipif(
    not _VRM_MAP_PATH.exists(),
    reason="config/avatar_maps/vrm.json not present",
)
def test_vrm_map_load_vrm_map_fallback_on_missing(tmp_path):
    result = load_vrm_map(tmp_path / "nonexistent.json")
    assert result.entries == {}
    assert result.rest_pose == {}


# ── factory integration ───────────────────────────────────────────────────────


def test_factory_vrm_failure_falls_back_to_sprite(monkeypatch):
    """When _build_vrm returns None, factory returns None (sprite fallback)."""
    import avatar.factory as factory_mod

    monkeypatch.setattr(factory_mod, "_build_vrm", lambda cfg, parent: None)

    result = factory_mod.create_renderer({"renderer": "vrm"}, parent=None)

    assert result is None
    assert not hasattr(factory_mod, "_LIVE2D_BUILDER")
    assert not hasattr(factory_mod, "_build_live2d")


def test_factory_sprite_still_returns_none():
    import avatar.factory as factory_mod
    result = factory_mod.create_renderer({"renderer": "sprite"}, parent=None)
    assert result is None


def test_factory_unknown_renderer_returns_none():
    import avatar.factory as factory_mod
    result = factory_mod.create_renderer({"renderer": "banana"}, parent=None)
    assert result is None


# ── MIMI2 expression list (noted in report) ──────────────────────────────────


@pytest.mark.skipif(not _MIMI2.exists(), reason="MIMI2.vrm not present")
def test_mimi2_expressions_are_only_presets():
    """MIMI2 ships only 14 VRM preset expressions; no custom blush/tears.

    This test documents the finding so Step 13's requires-filtering is
    understood: fx that require blush/tears/etc. will be silently dropped
    for this model. The 14 presets are the VRM 1.0 set minus the look*
    expressions (lookUp/lookDown/lookLeft/lookRight).
    """
    # The 14 expressions reported by the JS loaded event (from manual check).
    reported_by_js = set(_SAMPLE_LOADED_CAPS["expressions"])
    custom = reported_by_js - {
        "happy", "angry", "sad", "relaxed", "surprised",
        "aa", "ih", "ou", "ee", "oh",
        "blink", "blinkLeft", "blinkRight",
        "neutral",
    }
    assert custom == set(), (
        f"MIMI2 has unexpected custom expressions: {custom}. "
        "Update the preset list in this test."
    )


# ── Step 16d: VRM mouth shaping ───────────────────────────────────────────────


def _mouth_renderer(clock, **kwargs):
    renderer, widget = _make_renderer(clock=clock, **kwargs)
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
    return renderer, widget


def test_no_flap_when_tts_failed_or_no_audio():
    now = [0.0]
    renderer, _ = _mouth_renderer(lambda: now[0])
    renderer._speaking = True
    renderer._mouth_audio_without_envelope = False
    values = []
    for _ in range(90):
        now[0] += 1 / 30
        values.append(renderer._mouth_value(1 / 30, now[0]))
    # The old path flapped 0.5..0.92 here; now the mouth stays shut.
    assert all(v is None or v == 0.0 for v in values)
    assert renderer._mouth_current == 0.0


def test_flap_only_for_audio_without_an_envelope_and_capped():
    now = [0.0]
    renderer, _ = _mouth_renderer(lambda: now[0], mouth_max=0.55)
    renderer._speaking = True
    renderer._mouth_audio_without_envelope = True
    values = []
    for _ in range(120):
        now[0] += 1 / 30
        values.append(renderer._mouth_value(1 / 30, now[0]))
    assert max(values) > 0.0
    assert max(values) <= 0.55 + 1e-9


def test_envelope_drives_capped_mouth_and_visemes():
    now = [100.0]
    renderer, _ = _mouth_renderer(lambda: now[0], mouth_max=0.55)
    renderer._speaking = True
    renderer.note_speech_start("hello", started_at=100.0)
    renderer.set_mouth_envelope([1.0] * 30, 33.0)
    values = []
    for _ in range(20):
        now[0] += 1 / 30
        values.append(renderer._mouth_value(1 / 30, now[0]))
    assert max(values) <= 0.55 + 1e-9
    assert max(values) > 0.2
    # MIMI2 has oh/ou/ih/ee, so a non-aa viseme is blended in.
    assert renderer._mouth_visemes
    name, weight = next(iter(renderer._mouth_visemes.items()))
    assert name in {"oh", "ou", "ih", "ee"}
    assert weight > 0.0


def test_mouth_closes_after_the_envelope_ends():
    now = [100.0]
    renderer, _ = _mouth_renderer(lambda: now[0])
    renderer._speaking = True
    renderer.note_speech_start("hi", started_at=100.0)
    renderer.set_mouth_envelope([1.0] * 5, 33.0)
    for _ in range(40):
        now[0] += 1 / 30
        renderer._mouth_value(1 / 30, now[0])
    assert renderer._mouth_current == 0.0


def test_viseme_weights_are_added_to_the_pose():
    now = [0.0]
    renderer, widget = _mouth_renderer(lambda: now[0])
    renderer._mouth_visemes = {"oh": 0.12}
    renderer.set_intents({}, {"mouth.open": 0.3})
    call = [c for c in widget.calls if c[0] == "set_intents"][-1]
    pose = call[2]["pose"]
    assert pose["expressions"]["oh"] == pytest.approx(0.12)


def test_viseme_is_skipped_when_the_model_lacks_it():
    now = [0.0]
    renderer, widget = _mouth_renderer(lambda: now[0])
    renderer._expressions = ["aa"]
    renderer._mouth_visemes = {"oh": 0.12}
    renderer.set_intents({}, {"mouth.open": 0.3})
    call = [c for c in widget.calls if c[0] == "set_intents"][-1]
    assert "oh" not in call[2]["pose"].get("expressions", {})


def test_speech_start_can_use_the_audio_thread_clock():
    now = [500.0]
    renderer, _ = _mouth_renderer(lambda: now[0])
    renderer.note_speech_start("x", started_at=123.5)
    assert renderer._speech_started_at == 123.5


# ── Step 16e: hand poses ─────────────────────────────────────────────────────


def test_hand_pose_layer_forwarded_to_the_widget():
    now = [0.0]
    renderer, widget = _make_renderer(clock=lambda: now[0])
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
    # The sample capability payload lists body bones only; add the fingers the
    # real MIMI2 reports.
    renderer._humanoid_bones |= {"leftIndexProximal", "rightIndexProximal"}
    assert renderer.set_hand_pose("fist") is True
    for _ in range(40):
        now[0] += 1 / 30
        renderer._tick()
    call = [c for c in widget.calls if c[0] == "set_intents"][-1]
    hand = call[2]["hand_pose"]
    assert hand
    assert "leftIndexProximal" in hand
    assert hand["leftIndexProximal"]["z"] > 0.0


def test_hand_pose_skips_a_model_without_finger_bones():
    now = [0.0]
    renderer, widget = _make_renderer(clock=lambda: now[0])
    widget.fire_ready()
    widget.fire_loaded(_SAMPLE_LOADED_CAPS)
    renderer._humanoid_bones = {"head", "neck", "chest"}
    renderer.set_hand_pose("fist")
    for _ in range(10):
        now[0] += 1 / 30
        renderer._tick()
    call = [c for c in widget.calls if c[0] == "set_intents"][-1]
    assert not call[2]["hand_pose"]
