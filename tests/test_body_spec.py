"""Step 17 body spec, pose validation, timeline and collision tests."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(ROOT / "src"))

from avatar.body_spec import (
    BODY_SPEC_VERSION,
    BodySpecError,
    body_spec_prompt,
    collision_violations,
    compose_bone_degrees,
    iter_controls,
    limit_pose_speed,
    load_body_spec,
    normalize_timeline,
    pose_to_bone_degrees,
    sample_timeline,
    validate_pose,
    validate_timeline,
)
from avatar.vrm_hands import load_hand_poses

ROOT = Path(__file__).resolve().parents[1]
POSES = ROOT / "assets" / "poses"


@pytest.fixture(scope="module")
def spec():
    return load_body_spec()


@pytest.fixture(scope="module")
def hands():
    return load_hand_poses()


def test_spec_has_every_required_part(spec):
    parts = set(spec["parts"])
    for required in (
        "head", "neck", "chest", "spine", "hips",
        "leftShoulder", "rightShoulder",
        "leftArm", "rightArm", "leftForearm", "rightForearm",
        "leftWrist", "rightWrist",
    ):
        assert required in parts
    assert set(spec["hands"]["poses"]) >= {
        "relaxed", "open", "fist", "point", "peace", "thumbs_up", "ok",
    }
    assert {"yaw", "pitch"} <= set(spec["gaze"]["controls"])
    assert spec["head_clamp"] == {"yaw": 50.0, "pitch": 35.0}
    assert set(spec["arm_limits"]) == {"UpperArm", "LowerArm", "Hand"}


def test_every_control_is_documented_and_in_range(spec):
    assert len(list(iter_controls(spec))) >= 25
    for part, control, cfg in iter_controls(spec):
        assert cfg["min"] < cfg["max"], f"{part}.{control}"
        assert cfg.get("description"), f"{part}.{control} needs a description"
        assert cfg.get("bones"), f"{part}.{control} needs bones"
        for mapping in cfg["bones"]:
            assert mapping["axis"] in {"x", "y", "z"}
            assert mapping["sign"] in (-1.0, 1.0)
            assert 0.0 < float(mapping["weight"]) <= 1.0


def test_spec_rejects_bad_version(tmp_path):
    data = json.loads((ROOT / "config" / "body_spec.json").read_text("utf-8"))
    data["version"] = 99
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(BodySpecError):
        load_body_spec(path)


def test_prompt_is_compact_and_mentions_every_part(spec):
    prompt = body_spec_prompt(spec)
    assert prompt.startswith("BODY SPEC v1")
    assert len(prompt.splitlines()) <= 25
    for part in spec["parts"]:
        assert part in prompt
    for pose in spec["hands"]["poses"]:
        assert pose in prompt
    assert "gaze" in prompt and "expressions" in prompt


def test_validate_pose_clamps_and_drops_unknown(spec, hands):
    clean, warnings = validate_pose(
        {
            "version": 1,
            "joints": {
                "head.yaw": 999,
                "leftArm.raise": -999,
                "bogus.joint": 4,
                "rightForearm.bend": "nope",
            },
            "hands": {"left": "open", "middle": "fist"},
            "expressions": {"happy": 2.0, "ghost": 0.5},
            "gaze": {"yaw": 4, "pitch": "x"},
        },
        spec,
        hand_library=hands,
        expressions={"happy"},
    )
    assert clean["version"] == BODY_SPEC_VERSION
    assert clean["joints"]["head.yaw"] == 50.0
    assert clean["joints"]["leftArm.raise"] == -20.0
    assert "bogus.joint" not in clean["joints"]
    assert "rightForearm.bend" not in clean["joints"]
    assert clean["hands"]["left"]["Index"] == 0.0
    assert clean["hands"]["left"]["Middle"] == 0.0
    assert "middle" not in clean["hands"]
    assert clean["expressions"] == {"happy": 1.0}
    assert clean["gaze"] == {"yaw": 1.0}
    assert any("bogus.joint" in w for w in warnings)
    assert any("ghost" in w for w in warnings)


def test_head_and_neck_total_is_clamped_to_step16c(spec, hands):
    clean, warnings = validate_pose(
        {
            "version": 1,
            "joints": {
                "head.yaw": 50,
                "neck.yaw": 25,
                "head.pitch": -35,
                "neck.pitch": -20,
            },
        },
        spec,
        hand_library=hands,
    )
    assert clean["joints"]["head.yaw"] + clean["joints"]["neck.yaw"] == pytest.approx(50.0)
    assert clean["joints"]["head.pitch"] + clean["joints"]["neck.pitch"] == pytest.approx(-35.0)
    assert any("head+neck yaw" in w for w in warnings)


def test_pose_to_bones_uses_measured_signs(spec, hands):
    bones = pose_to_bone_degrees(
        {
            "joints": {
                "head.yaw": 10,
                "head.pitch": 10,
                "head.roll": 10,
                "rightArm.raise": 30,
                "leftArm.forward": 20,
                "rightForearm.bend": 40,
                "leftWrist.bend": 5,
            },
            "hands": {},
        },
        spec,
        hand_library=hands,
    )
    assert bones["head"]["y"] == pytest.approx(10.0)
    assert bones["head"]["x"] == pytest.approx(-10.0)
    assert bones["head"]["z"] == pytest.approx(-10.0)
    assert bones["rightUpperArm"]["z"] == pytest.approx(-30.0)
    assert bones["leftUpperArm"]["x"] == pytest.approx(-20.0)
    assert bones["rightLowerArm"]["y"] == pytest.approx(40.0)
    assert bones["leftHand"]["x"] == pytest.approx(5.0)


def test_hand_pose_only_affects_its_side(spec, hands):
    clean, _ = validate_pose(
        {"joints": {}, "hands": {"left": "fist"}}, spec, hand_library=hands
    )
    bones = pose_to_bone_degrees(clean, spec, hand_library=hands)
    assert "leftIndexProximal" in bones
    assert "rightIndexProximal" not in bones
    assert all(bone.startswith("left") for bone in bones)


def test_missing_bones_are_skipped_without_errors(spec, hands):
    bones = pose_to_bone_degrees(
        {
            "joints": {"leftArm.raise": 20, "rightArm.raise": 20},
            "hands": {"left": "fist", "right": "fist"},
        },
        spec,
        hand_library=hands,
        available={"leftUpperArm", "rightUpperArm"},
    )
    assert set(bones) == {"leftUpperArm", "rightUpperArm"}
    alone = pose_to_bone_degrees(
        {"joints": {}, "hands": {"left": "fist"}},
        spec,
        hand_library=hands,
        available=set(),
    )
    assert alone == {}


def test_compose_applies_rest_and_step16e_arm_clamp(spec, hands):
    composed = compose_bone_degrees(
        {"joints": {"leftArm.raise": 300, "rightForearm.bend": 300}},
        {"leftUpperArm": {"z": -65}, "rightLowerArm": {"y": 0}},
        spec,
        hand_library=hands,
    )
    assert composed["leftUpperArm"]["z"] == pytest.approx(170.0)
    assert composed["rightLowerArm"]["y"] == pytest.approx(160.0)


def test_timeline_sampling_linear_and_smooth(spec, hands):
    timeline = {
        "version": 1,
        "keys": [
            {"t": 0.0, "ease": "linear", "pose": {"joints": {"head.yaw": 0}}},
            {"t": 1.0, "ease": "linear", "pose": {"joints": {"head.yaw": 20}}},
            {"t": 2.0, "ease": "linear", "pose": {"joints": {"head.yaw": -20}}},
        ],
    }
    assert sample_timeline(timeline, 0.5, spec, hand_library=hands)["joints"]["head.yaw"] == pytest.approx(10.0)
    assert sample_timeline(timeline, 1.5, spec, hand_library=hands)["joints"]["head.yaw"] == pytest.approx(0.0)
    # The end key's ease is used, matching the JS twin.
    timeline["keys"][1]["ease"] = "smooth"
    assert sample_timeline(timeline, 0.5, spec, hand_library=hands)["joints"]["head.yaw"] == pytest.approx(10.0)


def test_timeline_hands_blend_as_curls(spec, hands):
    timeline = {
        "version": 1,
        "keys": [
            {"t": 0.0, "ease": "linear", "pose": {"hands": {"left": "open"}}},
            {"t": 1.0, "ease": "linear", "pose": {"hands": {"left": "fist"}}},
        ],
    }
    mid = sample_timeline(timeline, 0.5, spec, hand_library=hands)
    assert mid["hands"]["left"]["Index"] == pytest.approx(0.45)
    assert mid["hands"]["right"]["Index"] == pytest.approx(0.0)


def test_timeline_validation_sorts_and_drops_bad_keys(spec, hands):
    clean, warnings = validate_timeline(
        [
            {"t": 2.0, "ease": "bogus", "pose": {"joints": {"head.yaw": 5}}},
            {"t": -1.0, "ease": "smooth", "pose": {}},
            {"t": 0.0, "ease": "linear", "pose": {"joints": {"head.yaw": -5}}},
        ],
        spec,
        hand_library=hands,
    )
    assert [k["t"] for k in clean["keys"]] == [0.0, 2.0]
    assert clean["keys"][1]["ease"] == "smooth"
    assert clean["duration"] == 2.0
    assert any("keys[1].t" in w for w in warnings)
    assert normalize_timeline([{"t": 0, "pose": {}}])["version"] == 1


def test_speed_limiter_scales_every_joint(spec):
    previous = {"joints": {"head.yaw": 0.0, "leftArm.raise": 0.0}}
    current = {"joints": {"head.yaw": 200.0, "leftArm.raise": 100.0}}
    limited = limit_pose_speed(previous, current, 0.1, 300.0)
    assert limited["joints"]["head.yaw"] == pytest.approx(30.0)
    assert limited["joints"]["leftArm.raise"] == pytest.approx(15.0)


def test_collision_guard_flags_hand_near_head_and_clear_pose(spec):
    positions = {
        "head": [0.0, 1.6, 0.0],
        "neck": [0.0, 1.55, 0.0],
        "chest": [0.0, 1.3, 0.0],
        "upperChest": [0.0, 1.4, 0.0],
        "hips": [0.0, 1.0, 0.0],
        "rightHand": [0.0, 1.56, 0.01],
        "leftHand": [0.4, 1.2, 0.2],
    }
    violations = collision_violations(positions, spec)
    pairs = {(item["a"], item["b"]) for item in violations}
    assert ("rightHand", "head") in pairs
    assert ("rightHand", "neck") in pairs
    assert all(item["distance"] < item["threshold"] for item in violations)
    assert not any(item["a"] == "leftHand" for item in violations)
    assert collision_violations(positions, spec) == violations
    assert collision_violations({}, spec) == []


def test_pose_library_files_validate(spec, hands):
    files = sorted(POSES.glob("*.json"))
    assert len(files) >= 12
    for path in files:
        document = json.loads(path.read_text(encoding="utf-8"))
        if "keys" in document:
            clean, warnings = validate_timeline(document, spec, hand_library=hands)
            assert clean["keys"], path.name
            assert clean["duration"] > 0
        else:
            clean, warnings = validate_pose(document, spec, hand_library=hands)
            assert clean["joints"] or clean["hands"], path.name
        assert not [w for w in warnings if "unknown" in w or "dropped" in w], (
            path.name,
            warnings,
        )


def test_all_library_poses_are_within_ranges(spec, hands):
    for path in sorted(POSES.glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        poses = (
            [key["pose"] for key in document["keys"]]
            if "keys" in document
            else [document]
        )
        for pose in poses:
            for key, value in (pose.get("joints") or {}).items():
                cfg = spec["parts"][key.split(".", 1)[0]]["controls"][key.split(".", 1)[1]]
                assert cfg["min"] <= value <= cfg["max"], (path.name, key, value)
