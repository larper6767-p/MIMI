"""Unit tests for the VRM hand-pose data and blender (Step 16e)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.vrm_hands import (  # noqa: E402
    DEFAULT_HAND_POSES_PATH,
    FINGERS,
    HandPoseBlender,
    HandPoseError,
    load_hand_poses,
    pose_degrees,
)


def test_config_loads_with_the_documented_poses() -> None:
    lib = load_hand_poses()
    assert DEFAULT_HAND_POSES_PATH.exists()
    assert lib.axis == "z"
    assert lib.sign == 1.0
    assert {"relaxed", "open", "fist", "point", "peace", "thumbs_up", "ok"} <= set(
        lib.pose_names()
    )
    assert lib.joint_max_deg["Proximal"] > 0


def test_poses_expand_to_anatomical_left_and_right_bones() -> None:
    lib = load_hand_poses()
    bones = lib.bones_for_pose("fist")
    assert "leftIndexProximal" in bones
    assert "rightIndexProximal" in bones
    assert "leftThumbMetacarpal" in bones
    assert "rightLittleDistal" in bones
    # The measured axis is the only non-zero component.
    for axes in bones.values():
        assert axes["x"] == 0.0 and axes["y"] == 0.0
        assert axes["z"] > 0.0


def test_capability_filter_skips_missing_finger_bones() -> None:
    lib = load_hand_poses()
    only = lib.bones_for_pose("fist", {"leftIndexProximal"})
    assert set(only) == {"leftIndexProximal"}
    assert lib.bones_for_pose("fist", {"head"}) == {}


def test_open_pose_is_zero_and_fist_is_the_largest() -> None:
    lib = load_hand_poses()
    assert lib.bones_for_pose("open") == {}
    fist = lib.bones_for_pose("fist")
    relaxed = lib.bones_for_pose("relaxed")
    assert fist["leftIndexProximal"]["z"] > relaxed["leftIndexProximal"]["z"]
    assert pose_degrees(lib, "fist")["leftIndexProximal"]["z"] == pytest.approx(
        math.degrees(fist["leftIndexProximal"]["z"])
    )


def test_blender_eases_and_30_vs_60_fps_agree() -> None:
    lib = load_hand_poses()
    fast = HandPoseBlender(lib, "open")
    slow = HandPoseBlender(lib, "open")
    fast.set_pose("fist")
    slow.set_pose("fist")
    for _ in range(30):  # 0.5 s at 60 fps
        fast.update(1 / 60, {"leftIndexProximal"})
    for _ in range(15):  # 0.5 s at 30 fps
        slow.update(1 / 30, {"leftIndexProximal"})
    a = fast.update(0.0, {"leftIndexProximal"})["leftIndexProximal"]["z"]
    b = slow.update(0.0, {"leftIndexProximal"})["leftIndexProximal"]["z"]
    assert a == pytest.approx(b, abs=1e-6)
    assert 0.0 < a < math.radians(50.0)


def test_blender_reaches_the_target_and_never_overshoots() -> None:
    lib = load_hand_poses()
    blender = HandPoseBlender(lib, "open")
    blender.set_pose("fist")
    values = []
    for _ in range(120):
        frame = blender.update(1 / 30, {"leftMiddleDistal"})
        values.append(frame["leftMiddleDistal"]["z"])
    target = math.radians(0.95 * lib.joint_max_deg["Distal"])
    assert values[-1] == pytest.approx(target, rel=1e-3)
    assert max(values) <= target + 1e-9


def test_unknown_pose_is_rejected_without_changing_the_target() -> None:
    lib = load_hand_poses()
    blender = HandPoseBlender(lib, "relaxed")
    assert blender.set_pose("no-such-pose") is False
    assert blender.target == "relaxed"


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(HandPoseError):
        load_hand_poses(tmp_path / "nope.json")


def test_all_fingers_are_defined_in_every_pose() -> None:
    lib = load_hand_poses()
    for name in lib.pose_names():
        assert set(lib.poses[name]) == set(FINGERS)
