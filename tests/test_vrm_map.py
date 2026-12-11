"""Step 12 tests: the pure-Python VRM intent map.

No Qt, browser, or model file is needed.  The exact command golden test lives
in ``test_vrm_renderer.py``; this file exercises the map's math and filtering.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.vrm_map import VrmMap, load_vrm_map  # noqa: E402

VRM_MAP = ROOT / "config" / "avatar_maps" / "vrm.json"


def _map() -> VrmMap:
    return load_vrm_map(VRM_MAP)


def test_shipped_map_parses_all_step_12_intents() -> None:
    vmap = _map()
    assert {
        "head.yaw", "head.pitch", "head.roll",
        "body.yaw", "body.pitch", "body.roll",
        "chest.yaw", "chest.pitch",
        "shoulders.yaw", "shoulders.pitch",
        "eyes.x", "eyes.y",
        "eye.left.open", "eye.right.open",
        "mouth.open", "mouth.smile",
        "breath",
    } <= set(vmap.entries)
    assert vmap.target_bones == {
        "head", "neck", "chest", "upperChest", "spine",
        "leftShoulder", "rightShoulder",
    }
    assert vmap.target_expressions == {
        "blinkLeft", "blinkRight", "aa", "happy", "sad",
    }


def test_measured_signs_are_stored_in_the_map() -> None:
    vmap = _map()
    head_pitch = vmap.entries["head.pitch"].bones
    assert [(t.bone, t.axis, t.sign) for t in head_pitch] == [
        ("head", "x", -1.0),
        ("neck", "x", -1.0),
    ]
    head_roll = vmap.entries["head.roll"].bones
    assert [(t.bone, t.axis, t.sign) for t in head_roll] == [
        ("head", "z", -1.0),
        ("neck", "z", -1.0),
    ]
    assert vmap.entries["body.yaw"].bones[0].sign == 1.0
    assert vmap.entries["body.pitch"].bones[0].sign == -1.0
    assert vmap.entries["eyes.x"].look_at[0].sign == 1.0
    assert vmap.entries["eyes.y"].look_at[0].sign == -1.0


def test_head_and_chest_are_split_across_two_bones() -> None:
    pose = _map().intents_to_pose({"head.yaw": 10.0, "chest.pitch": -4.0})
    assert pose.bones["head"]["y"] == pytest.approx(math.radians(6.5))
    assert pose.bones["neck"]["y"] == pytest.approx(math.radians(3.5))
    assert pose.bones["chest"]["x"] == pytest.approx(math.radians(2.4))
    assert pose.bones["upperChest"]["x"] == pytest.approx(math.radians(1.6))


def test_override_wins_for_same_intent_but_does_not_erase_additive() -> None:
    pose = _map().intents_to_pose(
        {"head.yaw": 10.0, "body.yaw": 2.0},
        {"head.yaw": -20.0},
    )
    assert pose.bones["head"]["y"] == pytest.approx(math.radians(-13.0))
    assert pose.bones["neck"]["y"] == pytest.approx(math.radians(-7.0))
    assert pose.bones["spine"]["y"] == pytest.approx(math.radians(2.0))


def test_intent_values_are_clamped_to_documented_ranges() -> None:
    pose = _map().intents_to_pose({"head.yaw": 100.0, "body.pitch": -100.0})
    assert pose.bones["head"]["y"] == pytest.approx(math.radians(19.5))
    assert pose.bones["neck"]["y"] == pytest.approx(math.radians(10.5))
    assert pose.bones["spine"]["x"] == pytest.approx(math.radians(10.0))


def test_eye_open_inverts_blink_and_controls_auto_blink() -> None:
    open_pose = _map().intents_to_pose(
        {"eye.left.open": 0.2, "eye.right.open": 1.9}
    )
    assert open_pose.expressions["blinkLeft"] == pytest.approx(0.8)
    assert open_pose.expressions["blinkRight"] == 0.0
    assert open_pose.auto_blink is False

    closed_pose = _map().intents_to_pose({})
    assert closed_pose.expressions == {}
    assert closed_pose.auto_blink is True


def test_mouth_smile_is_bipolar() -> None:
    smile = _map().intents_to_pose({"mouth.smile": 0.8})
    frown = _map().intents_to_pose({"mouth.smile": -0.4})
    assert smile.expressions == {"happy": pytest.approx(0.8), "sad": 0.0}
    assert frown.expressions == {"happy": 0.0, "sad": pytest.approx(0.2)}


def test_breath_is_centred_on_half() -> None:
    exhaled = _map().intents_to_pose({"breath": 0.0})
    neutral = _map().intents_to_pose({"breath": 0.5})
    inhaled = _map().intents_to_pose({"breath": 1.0})
    assert exhaled.bones["upperChest"]["x"] == pytest.approx(
        math.radians(1.5)
    )
    assert neutral.bones["upperChest"]["x"] == pytest.approx(0.0)
    assert inhaled.bones["upperChest"]["x"] == pytest.approx(
        math.radians(-1.5)
    )


def test_available_intents_are_filtered_by_loaded_targets() -> None:
    vmap = _map()
    assert vmap.available_intents(
        humanoid_bones={"spine"},
        expressions={"aa"},
        has_lookat=False,
    ) == {"body.yaw", "body.pitch", "body.roll", "mouth.open"}

    assert vmap.available_intents(
        humanoid_bones={"head", "neck"},
        expressions=set(),
        has_lookat=False,
    ) == {"head.yaw", "head.pitch", "head.roll"}

    # A bipolar intent needs both expression targets to be fully applicable.
    assert "mouth.smile" not in vmap.available_intents(
        humanoid_bones=set(),
        expressions={"happy"},
        has_lookat=False,
    )


def test_unavailable_targets_are_omitted_from_the_pose() -> None:
    pose = _map().intents_to_pose(
        {
            "head.yaw": 10.0,
            "eyes.x": 0.5,
            "eye.left.open": 0.2,
            "mouth.smile": 1.0,
            "breath": 1.0,
        },
        humanoid_bones={"spine"},
        expressions={"aa"},
        has_lookat=False,
    )
    assert set(pose.bones) == {"spine"}
    assert pose.look_at == {}
    assert pose.expressions == {}
    assert pose.auto_blink is True


def test_raw_and_unknown_intents_are_dropped() -> None:
    pose = _map().intents_to_pose(
        {"raw.ParamAngleX": 20.0, "not.an.intent": 1.0, "body.yaw": 2.0}
    )
    assert pose.bones["spine"]["y"] == pytest.approx(math.radians(2.0))


def test_malformed_entries_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "vrm.json"
    path.write_text(
        json.dumps(
            {
                "intents": {
                    "head.yaw": {"bone": "head", "axis": "banana"},
                    "head.pitch": "not an object",
                    "body.yaw": {"bone": "spine", "axis": "y", "sign": 1.0},
                },
                "rest_pose": {"leftUpperArm": {"z": -65}},
            }
        ),
        encoding="utf-8",
    )
    vmap = load_vrm_map(path)
    assert set(vmap.entries) == {"body.yaw"}
    assert vmap.rest_pose == {"leftUpperArm": {"z": -65}}


def test_missing_map_is_empty(tmp_path: Path) -> None:
    vmap = load_vrm_map(tmp_path / "missing.json")
    assert vmap.entries == {}
    assert vmap.target_bones == set()
    assert vmap.available_intents() == set()
