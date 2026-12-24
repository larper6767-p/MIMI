"""Step 19: model-agnostic pose handling and missing-bone notices.

Pure Python/Node tests for body_spec, vrm_hands, the JS pose-engine twin and
the protocol event.  The real-browser checks live in
``test_vrm_model_agnostic_browser.py`` and the extended Step 16f numeric suite.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.body_spec import (  # noqa: E402
    compose_bone_degrees,
    load_body_spec,
    pose_to_bone_degrees,
    validate_pose,
)
from avatar.vrm_hands import (  # noqa: E402
    HandPoseBlender,
    load_hand_poses,
)
from avatar.vrm_protocol import Event, ProtocolError, parse_event  # noqa: E402

_FIXTURES = ROOT / "tests" / "fixtures"
_SPARSE = _FIXTURES / "synthetic_vrm0_sparse.vrm"
_REDUCED = _FIXTURES / "synthetic_vrm1_reduced.vrm"
_HARNESS = ROOT / "tests" / "js" / "pose_missing_notices.mjs"


@pytest.fixture(scope="module")
def spec():
    return load_body_spec()


@pytest.fixture(scope="module")
def hands():
    return load_hand_poses()


def _sparse_bones() -> set[str]:
    bones = {
        "hips", "spine", "chest", "neck", "head",
        "leftUpperArm", "leftLowerArm", "leftHand",
        "rightUpperArm", "rightLowerArm", "rightHand",
        "leftUpperLeg", "leftLowerLeg", "leftFoot",
        "rightUpperLeg", "rightLowerLeg", "rightFoot",
    }
    assert len(bones) == 17
    return bones


def test_committed_synthetic_fixtures_exist_and_are_not_lfs_pointers() -> None:
    for path in (_SPARSE, _REDUCED):
        assert path.is_file(), path
        data = path.read_bytes()
        assert data[:4] == b"glTF", f"{path.name} is not binary glTF"
        assert not data.startswith(b"version https://git-lfs.github.com/spec/v1")
        assert path.stat().st_size < 16_000


def test_pose_to_bones_missing_skips_only_missing_and_records_notices(
    spec, hands,
) -> None:
    clean, _ = validate_pose(
        {
            "joints": {
                "head.yaw": 18,
                "chest.lean": 20,
                "leftArm.raise": 35,
                "rightForearm.bend": 42,
                "leftShoulder.raise": 15,
                "head.roll": 10,
            },
            "hands": {"left": "fist", "right": "relaxed"},
        },
        spec,
        hand_library=hands,
    )
    notices: list[str] = []
    bones = pose_to_bone_degrees(
        clean,
        spec,
        hand_library=hands,
        available=_sparse_bones(),
        notices=notices,
    )
    # Present bones still apply even though upperChest, shoulder and all
    # finger bones are absent from this model.
    assert {"head", "chest", "leftUpperArm", "rightLowerArm"}.issubset(bones)
    assert bones["head"]["y"] == pytest.approx(18.0)
    # The missing mappings contribute nothing but do not abort the rest.
    for absent in (
        "upperChest", "leftShoulder", "leftIndexProximal", "rightThumbDistal",
    ):
        assert absent not in bones
    text = "\n".join(notices)
    assert "upperChest" in text
    assert "leftShoulder" in text
    assert "leftIndexProximal" in text
    assert all("missing from this model; skipped" in n for n in notices)
    # One notice per missing mapping; the present head bone is never reported.
    assert not any("humanoid bone 'head'" in n for n in notices)


def test_pose_missing_logs_visible_warning_without_aborting(
    spec, hands, caplog,
) -> None:
    with caplog.at_level(logging.WARNING, logger="avatar.body_spec"):
        bones = pose_to_bone_degrees(
            {"joints": {"leftArm.raise": 25}},
            spec,
            hand_library=hands,
            available={"head"},  # even leftUpperArm is missing
        )
    assert bones == {}
    assert any(
        record.levelno == logging.WARNING
        and "leftUpperArm" in record.getMessage()
        and "missing from this model" in record.getMessage()
        for record in caplog.records
    )


def test_compose_missing_rest_and_pose_notices(spec, hands) -> None:
    clean, _ = validate_pose(
        {"joints": {"leftArm.raise": 25, "rightArm.raise": 10, "chest.lean": 20}},
        spec,
        hand_library=hands,
    )
    notices: list[str] = []
    composed = compose_bone_degrees(
        clean,
        {
            "leftUpperArm": {"z": -65.0},
            "rightUpperArm": {"z": 65.0},
            "upperChest": {"x": 4.0},
        },
        spec,
        hand_library=hands,
        available={"leftUpperArm", "rightUpperArm", "head"},
        notices=notices,
    )
    assert set(composed) == {"leftUpperArm", "rightUpperArm"}
    assert composed["leftUpperArm"]["z"] == pytest.approx(-40.0)
    assert composed["rightUpperArm"]["z"] == pytest.approx(55.0)
    text = "\n".join(notices)
    assert "joints.chest.lean: humanoid bone 'upperChest' missing" in text
    assert "rest_pose: humanoid bone 'upperChest' missing" in text


def test_js_pose_engine_skips_missing_with_matching_notices(spec, hands) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    if not _HARNESS.is_file():
        pytest.skip("pose missing-notices harness missing")

    pose = {
        "version": 1,
        "joints": {
            "head.yaw": 12,
            "chest.lean": 20,
            "leftArm.raise": 30,
            "leftShoulder.raise": 12,
        },
        "hands": {
            "left": {
                "Thumb": 0.7, "Index": 0.9, "Middle": 0.9,
                "Ring": 0.9, "Little": 0.9,
            }
        },
        "expressions": {},
        "gaze": {},
    }
    available = sorted(_sparse_bones())
    rest = {
        "leftUpperArm": {"z": -65.0},
        "rightUpperArm": {"z": 65.0},
        "upperChest": {"x": 4.0},
    }
    payload = {
        "spec": spec,
        "handLibrary": {
            "axis": hands.axis,
            "sign": hands.sign,
            "joint_max_deg": hands.joint_max_deg,
        },
        "pose": pose,
        "available": available,
        "rest": rest,
    }
    proc = subprocess.run(
        [node, str(_HARNESS)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=ROOT,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    js = json.loads(proc.stdout)

    py_pose_notices: list[str] = []
    py_bones = pose_to_bone_degrees(
        pose,
        spec,
        hand_library=hands,
        available=set(available),
        notices=py_pose_notices,
    )
    py_all_notices: list[str] = []
    py_composed = compose_bone_degrees(
        pose,
        rest,
        spec,
        hand_library=hands,
        available=set(available),
        notices=py_all_notices,
    )
    def _close(actual, expected):
        if isinstance(expected, dict):
            assert set(actual) == set(expected)
            for key in expected:
                _close(actual[key], expected[key])
        else:
            assert actual == pytest.approx(expected, abs=1e-6)

    _close(js["bones"], py_bones)
    _close(js["composed"], py_composed)
    assert js["poseNotices"] == py_pose_notices
    assert js["notices"] == py_all_notices
    assert any("upperChest" in notice for notice in js["poseNotices"])
    assert any(
        "hands.left.Thumb: humanoid bone 'leftThumbMetacarpal'" in notice
        for notice in js["poseNotices"]
    )


def test_hand_pose_blender_skips_missing_fingers_visibly_once(
    hands, caplog,
) -> None:
    blender = HandPoseBlender(hands, "fist")
    notices: list[str] = []
    with caplog.at_level(logging.WARNING, logger="avatar.vrm_hands"):
        bones = blender.update(
            0.016, available={"leftHand", "rightHand"}, notices=notices,
        )
    assert bones == {}  # no finger bones on this model
    assert all("leftHand" not in bone and "rightHand" not in bone for bone in bones)
    assert any("leftIndexProximal" in msg for msg in notices)
    assert any("rightThumbDistal" in msg for msg in notices)
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
    ]
    assert len(warnings) == 1
    assert "leftIndexProximal" in warnings[0]
    # Full rigs produce no missing-finger notices.
    full = {"leftHand", "rightHand"}
    for side in ("left", "right"):
        for finger, suffixes in {
            "Thumb": ("Metacarpal", "Proximal", "Distal"),
            "Index": ("Proximal", "Intermediate", "Distal"),
            "Middle": ("Proximal", "Intermediate", "Distal"),
            "Ring": ("Proximal", "Intermediate", "Distal"),
            "Little": ("Proximal", "Intermediate", "Distal"),
        }.items():
            for suffix in suffixes:
                full.add(f"{side}{finger}{suffix}")
    blender.reset()
    full_notices: list[str] = []
    bones = blender.update(
        0.016, available=full, notices=full_notices,
    )
    assert bones
    assert full_notices == []


def test_protocol_pose_notice_round_trip_and_validation() -> None:
    event = Event.create(
        "pose_notice",
        message="pose timeline: skipping missing humanoid bone(s): upperChest",
        name="wave",
        missing_bones=["upperChest"],
    )
    encoded = event.to_json()
    assert parse_event(encoded) == event
    # Name and missing_bones are optional (e.g. runtime lookup notice).
    minimal = Event.create("pose_notice", message="pose: skipped one bone")
    assert parse_event(minimal.to_json()) == minimal
    with pytest.raises(ProtocolError):
        Event.create("pose_notice", message="")
    with pytest.raises(ProtocolError):
        Event.create(
            "pose_notice", message="bad bones", missing_bones=["", "head"],
        )


def test_renderer_pose_timeline_skips_missing_bones_with_notice(caplog) -> None:
    pytest.importorskip("PySide6")
    from avatar.vrm_renderer import VrmRenderer

    class _Signal:
        def __init__(self):
            self._callbacks = []

        def connect(self, callback):
            self._callbacks.append(callback)

        def emit(self, *args):
            for callback in self._callbacks:
                callback(*args)

    class _Widget:
        def __init__(self):
            self.loaded = _Signal()
            self.error = _Signal()
            self.ready = _Signal()
            self.timelines = []

        def width(self):
            return 320

        def height(self):
            return 480

        def set_fps(self, fps):
            pass

        def play_pose_timeline(self, keys, **kwargs):
            self.timelines.append((keys, kwargs))

    widget = _Widget()
    renderer = VrmRenderer(
        widget=widget,
        model_path=ROOT / "characters" / "MIMI2.vrm",
        map_path=ROOT / "config" / "avatar_maps" / "vrm.json",
        fps=30,
        cursor_provider=lambda: None,
        start_timer=False,
    )
    renderer._humanoid_bones = _sparse_bones()
    timeline = {
        "version": 1,
        "name": "sparse_timeline",
        "keys": [
            {
                "t": 0.0,
                "pose": {
                    "version": 1,
                    "joints": {"head.yaw": 12.0, "chest.twist": 20.0},
                    "hands": {"left": "relaxed"},
                },
            },
            {
                "t": 1.0,
                "pose": {
                    "version": 1,
                    "joints": {"head.yaw": 6.0, "chest.twist": 10.0},
                    "hands": {"left": "relaxed"},
                },
            },
        ],
    }
    with caplog.at_level(logging.WARNING, logger="avatar.vrm_renderer"):
        assert renderer.play_pose_timeline(timeline) is True
    assert renderer.pose_is_playing()
    assert len(widget.timelines) == 1
    keys, kwargs = widget.timelines[0]
    assert kwargs["name"] == "sparse_timeline"
    head_yaws = []
    for key in keys:
        assert set(key["bones"]) == {"head", "chest"}
        head_yaws.append(key["bones"]["head"]["y"])
    assert head_yaws[0] > head_yaws[1] > 0.0
    notices = renderer.pose_notices()
    assert len(notices) == 1
    assert notices[0]["name"] == "sparse_timeline"
    assert "upperChest" in notices[0]["missing_bones"]
    assert "leftIndexProximal" in notices[0]["missing_bones"]
    warnings = [
        r for r in caplog.records
        if r.levelno == logging.WARNING
        and "pose notice" in r.getMessage()
    ]
    assert len(warnings) == 1
    assert "upperChest" in warnings[0].getMessage()


def test_renderer_receives_page_pose_notice_and_rate_limits_log(caplog) -> None:
    pytest.importorskip("PySide6")
    from avatar.vrm_renderer import VrmRenderer

    class _Signal:
        def __init__(self):
            self._callbacks = []

        def connect(self, callback):
            self._callbacks.append(callback)

        def emit(self, *args):
            for callback in self._callbacks:
                callback(*args)

    class _Widget:
        def __init__(self):
            self.loaded = _Signal()
            self.error = _Signal()
            self.ready = _Signal()
            self.set_fps_calls = []

        def width(self):
            return 320

        def height(self):
            return 480

        def set_fps(self, fps):
            self.set_fps_calls.append(fps)

    renderer = VrmRenderer(
        widget=_Widget(),
        model_path=ROOT / "characters" / "MIMI2.vrm",
        map_path=ROOT / "config" / "avatar_maps" / "vrm.json",
        fps=30,
        cursor_provider=lambda: None,
        start_timer=False,
    )
    with caplog.at_level(logging.WARNING, logger="avatar.vrm_renderer"):
        renderer._on_pose_notice(
            {
                "message": "pose timeline: skipping missing bone upperChest",
                "name": "wave",
                "missing_bones": ["upperChest"],
            }
        )
        renderer._on_pose_notice(
            {
                "message": "pose timeline: skipping missing bone leftIndexProximal",
                "name": "point",
                "missing_bones": ["leftIndexProximal"],
            }
        )
    notices = renderer.pose_notices()
    assert [n["missing_bones"] for n in notices] == [
        ["upperChest"], ["leftIndexProximal"],
    ]
    # RateLimitedWarner: one WARNING per component per cooldown window, while
    # every notice stays inspectable through pose_notices().
    warnings = [
        r for r in caplog.records
        if r.levelno == logging.WARNING
        and "pose notice" in r.getMessage()
    ]
    assert len(warnings) == 1
    assert "upperChest" in warnings[0].getMessage()
