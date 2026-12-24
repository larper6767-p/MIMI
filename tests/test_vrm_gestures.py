"""Step 16f: body-spec pose gesture manifest and safety metadata."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.body_spec import (  # noqa: E402
    load_body_spec,
    pose_to_bone_degrees,
)
from avatar.vrm_gestures import (  # noqa: E402
    DEFAULT_GESTURE_MANIFEST,
    VrmGestureError,
    load_gesture_manifest,
)
from avatar.vrm_hands import load_hand_poses  # noqa: E402

_BODY_GESTURES = {
    "wave", "explain", "shrug", "point", "think", "cheer", "hug",
    "count", "heart",
}
_TALKING = {"talking_1", "talking_2", "talking_3"}
_ALL = _BODY_GESTURES | _TALKING


@pytest.fixture(scope="module")
def spec():
    return load_body_spec()


@pytest.fixture(scope="module")
def hand_library():
    return load_hand_poses()


@pytest.fixture(scope="module")
def gestures(spec, hand_library):
    return {
        gesture.name: gesture
        for gesture in load_gesture_manifest(spec=spec, hand_library=hand_library)
    }


def test_manifest_has_every_body_and_talking_gesture(gestures):
    assert set(gestures) == _ALL
    assert {name for name, g in gestures.items() if g.kind == "gesture"} == (
        _BODY_GESTURES
    )
    assert {name for name, g in gestures.items() if g.kind == "talking"} == (
        _TALKING
    )
    for gesture in gestures.values():
        assert gesture.duration > 0.0
        assert gesture.path.is_file()
        assert gesture.path.suffix == ".json"
        assert gesture.timeline["keys"]


def test_legacy_step16e_names_remain_gesture_aliases(gestures):
    expected = {
        "wave": "wave_big",
        "explain": "hands_open_explain",
        "point": "point_forward",
        "think": "think_chin",
        "cheer": "excited",
        "hug": "hug_self",
        "count": "counting_fingers",
        "heart": "heart_hands",
    }
    for name, alias in expected.items():
        assert alias in gestures[name].aliases
        assert alias in gestures[name].capability_names()
    assert "wave" in gestures["wave"].capability_names()
    for talking in _TALKING:
        assert "talking" in gestures[talking].capability_names()


def test_every_timeline_starts_and_ends_at_rest(gestures, spec, hand_library):
    for name, gesture in gestures.items():
        keys = gesture.timeline["keys"]
        first, last = keys[0], keys[-1]
        assert first["t"] == pytest.approx(0.0), name
        assert last["t"] == pytest.approx(gesture.duration), name
        for endpoint in (first, last):
            bones = pose_to_bone_degrees(
                endpoint["pose"], spec, hand_library=hand_library
            )
            for side in ("left", "right"):
                for bone in ("UpperArm", "LowerArm", "Hand"):
                    offset = bones.get(side + bone, {})
                    assert offset.get("x", 0.0) == pytest.approx(0.0), (
                        name, side + bone
                    )
                    assert offset.get("y", 0.0) == pytest.approx(0.0), (
                        name, side + bone
                    )
                    assert offset.get("z", 0.0) == pytest.approx(0.0), (
                        name, side + bone
                    )


def test_non_raised_upper_arms_never_move_toward_t_pose(
    gestures, spec, hand_library
):
    for name, gesture in gestures.items():
        for key in gesture.timeline["keys"]:
            bones = pose_to_bone_degrees(
                key["pose"], spec, hand_library=hand_library
            )
            if "left" not in gesture.raised_arms:
                # Left rest z = -65; +z offset moves toward 0 (T-pose).
                assert bones.get("leftUpperArm", {}).get("z", 0.0) <= 1e-6, (
                    name, key["t"], bones.get("leftUpperArm")
                )
            if "right" not in gesture.raised_arms:
                # Right rest z = +65; -z offset moves toward 0 (T-pose).
                assert bones.get("rightUpperArm", {}).get("z", 0.0) >= -1e-6, (
                    name, key["t"], bones.get("rightUpperArm")
                )


def test_documented_raised_arms_are_actually_raised(gestures, spec, hand_library):
    for name, gesture in gestures.items():
        for side in gesture.raised_arms:
            peak = 0.0
            for key in gesture.timeline["keys"]:
                bones = pose_to_bone_degrees(
                    key["pose"], spec, hand_library=hand_library
                )
                offset = bones.get(f"{side}UpperArm", {}).get("z", 0.0)
                raise_amount = offset if side == "left" else -offset
                peak = max(peak, raise_amount)
            assert peak > 0.0, f"{name}: documented raised arm {side} never rises"
        for side in ("left", "right"):
            if side not in gesture.raised_arms:
                assert side not in gesture.raised_arms


def test_manifest_is_strict_about_duplicates_and_missing_files(tmp_path):
    source = ROOT / "assets" / "poses" / "gestures" / "wave.json"
    (tmp_path / "wave.json").write_text(
        source.read_text(encoding="utf-8"), encoding="utf-8"
    )
    path = tmp_path / "manifest.json"
    entry = {
        "name": "wave",
        "file": "wave.json",
        "kind": "gesture",
        "aliases": [],
        "tags": ["wave"],
        "raised_arms": ["right"],
    }
    path.write_text(
        json.dumps({"version": 1, "gestures": [entry, entry]}),
        encoding="utf-8",
    )
    with pytest.raises(VrmGestureError, match="duplicate"):
        load_gesture_manifest(path)

    missing = dict(entry, file="nope.json")
    path.write_text(
        json.dumps({"version": 1, "gestures": [missing]}),
        encoding="utf-8",
    )
    with pytest.raises(VrmGestureError, match="not found"):
        load_gesture_manifest(path)

    unsafe = dict(entry, file="../outside.json")
    path.write_text(
        json.dumps({"version": 1, "gestures": [unsafe]}),
        encoding="utf-8",
    )
    with pytest.raises(VrmGestureError, match="escapes"):
        load_gesture_manifest(path)


def test_default_manifest_has_no_overlapping_canonical_names():
    data = json.loads(DEFAULT_GESTURE_MANIFEST.read_text(encoding="utf-8"))
    names = [entry["name"] for entry in data["gestures"]]
    assert len(names) == len(set(names))
    assert set(names) == _ALL


def test_committed_six_frame_screenshot_strips_exist():
    directory = ROOT / "READMES" / "step16f"
    for name in ("talking_1", "wave", "shrug", "think", "cheer", "hug"):
        path = directory / f"{name}_strip.png"
        assert path.is_file(), path
        data = path.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        width, height = struct.unpack(">II", data[16:24])
        assert width >= 1500 and height >= 350, (name, width, height)
        assert len(data) > 20_000, (name, len(data))
