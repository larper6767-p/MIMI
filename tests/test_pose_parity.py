"""Golden Python/JS parity for the Step 17 body-spec pose engine.

The JS twin is web/studio/pose_engine.js.  This test feeds the same poses and
timelines to both, then compares bone rotations (degrees), composed rest poses,
sampled timelines and the speed limiter.  Node is optional: skip if unavailable.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.body_spec import (
    compose_bone_degrees,
    limit_pose_speed,
    load_body_spec,
    pose_to_bone_degrees,
    sample_timeline,
    validate_pose,
)
from avatar.vrm_hands import load_hand_poses

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests" / "js" / "pose_parity.mjs"
TOL = 1e-6


def _approx(a, b, path=""):
    if isinstance(a, dict) and isinstance(b, dict):
        assert set(a) == set(b), f"{path}: keys differ {set(a) ^ set(b)}"
        for key in a:
            _approx(a[key], b[key], f"{path}.{key}")
        return
    if isinstance(a, list) and isinstance(b, list):
        assert len(a) == len(b), f"{path}: lengths differ"
        for index, (left, right) in enumerate(zip(a, b)):
            _approx(left, right, f"{path}[{index}]")
        return
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        assert float(a) == pytest.approx(float(b), abs=TOL, rel=TOL), (
            f"{path}: {a!r} != {b!r}"
        )
        return
    assert a == b, f"{path}: {a!r} != {b!r}"


def _hand_payload(hands) -> dict:
    return {
        "poses": {name: dict(curls) for name, curls in hands.poses.items()},
        "joint_max_deg": dict(hands.joint_max_deg),
        "axis": hands.axis,
        "sign": hands.sign,
    }


def _payload() -> dict:
    spec = load_body_spec()
    hands = load_hand_poses()
    rest = {
        "hips": {"x": 0.0, "y": 0.0, "z": 0.0},
        "leftUpperArm": {"x": 0.0, "y": 0.0, "z": -65.0},
        "rightUpperArm": {"x": 0.0, "y": 0.0, "z": 65.0},
        "leftLowerArm": {"x": 0.0, "y": 0.0, "z": -8.0},
        "rightLowerArm": {"x": 0.0, "y": 0.0, "z": 8.0},
        "head": {"x": 2.0, "y": 0.0, "z": 0.0},
    }
    cases = [
        {
            "name": "all_extremes",
            "pose": {
                "version": 1,
                "joints": {
                    "head.yaw": 80,
                    "head.pitch": -50,
                    "head.roll": 39,
                    "neck.yaw": 25,
                    "neck.pitch": -20,
                    "neck.roll": 13,
                    "chest.lean": 25,
                    "chest.twist": -35,
                    "chest.bend": 20,
                    "spine.lean": -15,
                    "spine.twist": 25,
                    "spine.bend": -15,
                    "hips.shift": 15,
                    "hips.turn": -20,
                    "hips.lean": 10,
                    "leftShoulder.raise": 25,
                    "rightShoulder.forward": -20,
                    "leftArm.raise": 150,
                    "leftArm.forward": 110,
                    "leftArm.twist": -80,
                    "rightArm.raise": -20,
                    "rightArm.forward": -60,
                    "rightArm.twist": 80,
                    "leftForearm.bend": 150,
                    "rightForearm.bend": 0,
                    "leftWrist.bend": -70,
                    "leftWrist.twist": 80,
                    "rightWrist.bend": 70,
                    "rightWrist.twist": -80,
                    "bogus": 1,
                },
                "hands": {
                    "left": "ok",
                    "right": {"Thumb": 0.2, "Index": 0.7, "Middle": 1.0},
                },
                "expressions": {"happy": 0.75, "sad": 0.1},
                "gaze": {"yaw": 0.8, "pitch": -0.4},
            },
        },
        {
            "name": "clean_library_think",
            "pose": json.loads(
                (ROOT / "assets" / "poses" / "think.json").read_text("utf-8")
            ),
        },
        {
            "name": "shake",
            "pose": {
                "version": 1,
                "joints": {"head.yaw": 999, "head.pitch": -999},
                "hands": {"left": "fist"},
                "expressions": {"happy": -1.0},
                "gaze": {"yaw": 3.0},
            },
        },
        {
            "name": "empty",
            "pose": {},
        },
    ]
    timelines = [
        {
            "name": "wave",
            "timeline": json.loads(
                (ROOT / "assets" / "poses" / "wave.json").read_text("utf-8")
            ),
            "samples": [0.0, 0.2, 0.45, 0.67, 0.9, 1.35, 1.8, 2.2, 2.4],
            "speed": {
                "dt": 0.1,
                "max": 540.0,
                "samples": [0.1, 0.2, 0.3, 0.45, 0.9, 1.35],
            },
        },
        {
            "name": "idle",
            "timeline": json.loads(
                (ROOT / "assets" / "poses" / "idle_sway.json").read_text("utf-8")
            ),
            "samples": [0.0, 1.0, 3.0, 4.5, 6.0],
        },
        {
            "name": "synthetic_ease",
            "timeline": {
                "version": 1,
                "keys": [
                    {
                        "t": 0.0,
                        "ease": "smooth",
                        "pose": {
                            "joints": {"head.yaw": 0, "leftArm.raise": 0},
                            "hands": {"left": "open", "right": "relaxed"},
                        },
                    },
                    {
                        "t": 1.0,
                        "ease": "smooth",
                        "pose": {
                            "joints": {"head.yaw": 30, "leftArm.raise": 90},
                            "hands": {"left": "fist"},
                        },
                    },
                    {
                        "t": 2.0,
                        "ease": "linear",
                        "pose": {
                            "joints": {"head.yaw": -20},
                            "hands": {"left": "point"},
                            "gaze": {"yaw": 0.5, "pitch": -0.2},
                            "expressions": {"happy": 0.5},
                        },
                    },
                ],
            },
            "samples": [0.0, 0.25, 0.5, 0.99, 1.0, 1.4, 1.99, 2.0],
            "speed": {
                "dt": 0.05,
                "max": 90.0,
                "samples": [0.05, 0.1, 0.2, 0.5, 1.0, 1.4],
            },
        },
    ]
    return {
        "spec": spec,
        "handLibrary": _hand_payload(hands),
        "rests": {case["name"]: rest for case in cases},
        "cases": cases,
        "timelines": timelines,
    }


def test_python_js_pose_engine_parity(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    if not HARNESS.is_file():
        pytest.skip("JS parity harness missing")
    payload = _payload()
    proc = subprocess.run(
        [node, str(HARNESS.relative_to(ROOT))],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        cwd=ROOT,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    js = json.loads(proc.stdout)
    spec = payload["spec"]
    hands = load_hand_poses()

    for case in payload["cases"]:
        name = case["name"]
        clean, _ = validate_pose(case["pose"], spec)
        js_case = js["results"][name]
        _approx(clean, js_case["pose"], f"{name}.pose")
        _approx(
            pose_to_bone_degrees(clean, spec),
            js_case["bones"],
            f"{name}.bones",
        )
        _approx(
            compose_bone_degrees(clean, payload["rests"][name], spec),
            js_case["composed"],
            f"{name}.composed",
        )

    for timeline_case in payload["timelines"]:
        name = timeline_case["name"]
        js_timeline = js["timelines"][name]
        for index, t in enumerate(timeline_case["samples"]):
            py_sample = sample_timeline(timeline_case["timeline"], t, spec)
            _approx(py_sample, js_timeline["samples"][index], f"{name}[{t}].sample")
        if "speed" in timeline_case:
            speed = timeline_case["speed"]
            previous = sample_timeline(timeline_case["timeline"], 0.0, spec)
            for index, t in enumerate(speed["samples"]):
                current = sample_timeline(timeline_case["timeline"], t, spec)
                previous = limit_pose_speed(
                    previous, current, speed["dt"], speed["max"]
                )
                _approx(
                    previous,
                    js_timeline["limited"][index],
                    f"{name}[{t}].limited",
                )
