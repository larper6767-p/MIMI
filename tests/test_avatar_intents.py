"""Step 1 tests: pure avatar intent vocabulary and Live2D intent map.

No Qt, OpenGL, or live2d imports are allowed here; the subprocess test at the
bottom enforces that for the two new modules.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar import intents  # noqa: E402
from avatar import live2d_map as l2d  # noqa: E402

EXPECTED_PARAMS = {
    intents.HEAD_YAW: "ParamAngleX",
    intents.HEAD_PITCH: "ParamAngleY",
    intents.HEAD_ROLL: "ParamAngleZ",
    intents.FACE_YAW: "ParamFaceAngleX",
    intents.FACE_PITCH: "ParamFaceAngleY",
    intents.FACE_ROLL: "ParamFaceAngleZ",
    intents.BODY_YAW: "ParamBodyAngleX0",
    intents.BODY_PITCH: "ParamBodyAngleY0",
    intents.BODY_ROLL: "ParamBodyAngleZ0",
    intents.CHEST_YAW: "ParamChestAngleX",
    intents.CHEST_PITCH: "ParamChestAngleY",
    intents.SHOULDERS_YAW: "ParamShoulderAngleX",
    intents.SHOULDERS_PITCH: "ParamShoulderAngleY",
    intents.EYES_X: "ParamEyeBallX",
    intents.EYES_Y: "ParamEyeBallY",
    intents.EYE_LEFT_OPEN: "ParamEyeLOpen",
    intents.EYE_RIGHT_OPEN: "ParamEyeROpen",
    intents.EYE_LEFT_SMILE: "ParamEyeLSmile",
    intents.EYE_RIGHT_SMILE: "ParamEyeRSmile",
    intents.MOUTH_OPEN: "ParamMouthOpenY",
    intents.MOUTH_SMILE: "ParamMouthForm",
    intents.MOUTH_TONGUE_OUT: "ParamTongueOut",
    intents.BREATH: "ParamBreath",
}

# Signs that were measured on the model (see inventory section 8).  Unverified
# entries stay at +1 as documented placeholders and are not pinned here.
VERIFIED_SIGNS = {
    intents.HEAD_YAW: 1.0,
    intents.HEAD_PITCH: 1.0,
    intents.HEAD_ROLL: -1.0,
    intents.BODY_YAW: 1.0,
    intents.BODY_ROLL: 1.0,
    intents.EYES_X: 1.0,
    intents.EYES_Y: 1.0,
}

# The Live2D rig does not move the head from the body/chest pitch params, so
# these cannot be verified by head position.  They are inferred from the
# existing raw lean contract: positive raw lean = leaning in = negative pitch.
LEAN_SIGNS = {
    intents.BODY_PITCH: -1.0,
    intents.CHEST_PITCH: -1.0,
}


def test_intent_vocabulary_is_complete() -> None:
    names = intents.all_intents()
    assert len(names) == 23
    assert len(set(names)) == 23
    assert names == tuple(intents.INTENTS)
    for name in names:
        spec = intents.intent_spec(name)
        assert spec is not None
        assert spec.min_value <= spec.max_value
        assert spec.unit
    assert intents.intent_spec("nope") is None
    assert intents.intent_spec(intents.RAW_PREFIX + "ParamSwitch2") is None


def test_intent_ranges_document_the_decision() -> None:
    assert intents.INTENTS[intents.HEAD_YAW].min_value == -30.0
    assert intents.INTENTS[intents.HEAD_YAW].max_value == 30.0
    assert intents.INTENTS[intents.BODY_YAW].min_value == -10.0
    assert intents.INTENTS[intents.BODY_YAW].max_value == 10.0
    assert intents.INTENTS[intents.EYES_X].min_value == -1.0
    assert intents.INTENTS[intents.EYES_X].max_value == 1.0
    assert intents.INTENTS[intents.EYE_LEFT_OPEN].min_value == 0.0
    assert intents.INTENTS[intents.EYE_LEFT_OPEN].max_value == 1.9
    assert intents.INTENTS[intents.MOUTH_SMILE].min_value == -1.0
    assert intents.INTENTS[intents.MOUTH_SMILE].max_value == 1.0


def test_clamping() -> None:
    assert intents.clamp_intent(intents.HEAD_YAW, 99.0) == 30.0
    assert intents.clamp_intent(intents.HEAD_YAW, -99.0) == -30.0
    assert intents.clamp_intent(intents.EYES_X, 2.0) == 1.0
    assert intents.clamp_intent(intents.EYES_X, -2.0) == -1.0
    assert intents.clamp_intent(intents.EYE_LEFT_OPEN, -1.0) == 0.0
    assert intents.clamp_intent(intents.EYE_LEFT_OPEN, 9.0) == 1.9
    assert intents.clamp_intent(intents.MOUTH_SMILE, -9.0) == -1.0
    # Raw and unknown names are owned elsewhere.
    assert intents.clamp_intent("raw.ParamSwitch2", 99.0) == 99.0
    assert intents.clamp_intent("nope", 99.0) == 99.0


def test_raw_helpers() -> None:
    assert intents.raw_name("ParamSwitch2") == "raw.ParamSwitch2"
    assert intents.is_raw("raw.ParamSwitch2")
    assert not intents.is_raw("head.yaw")
    assert not intents.is_raw("raw.")
    assert intents.raw_param("raw.ParamSwitch2") == "ParamSwitch2"
    with pytest.raises(ValueError):
        intents.raw_param("head.yaw")


def test_default_map_path_and_entries() -> None:
    path = l2d.DEFAULT_MAP_PATH.resolve()
    assert path == (ROOT / "config" / "avatar_maps" / "live2d.json").resolve()
    assert path.is_file()

    mapping = l2d.default_map()
    assert mapping.source is not None
    assert mapping.source.resolve() == path
    assert set(mapping.entries) == set(EXPECTED_PARAMS)
    for name, param in EXPECTED_PARAMS.items():
        assert mapping.entries[name].param == param
    params = [entry.param for entry in mapping.entries.values()]
    assert len(params) == len(set(params)) == len(EXPECTED_PARAMS)


def test_builtin_fallback_map_matches_committed_config() -> None:
    builtin = l2d.builtin_map()
    loaded = l2d.default_map()
    assert builtin.source is None
    assert builtin.entries == loaded.entries


def test_verified_signs() -> None:
    mapping = l2d.default_map()
    for name, sign in VERIFIED_SIGNS.items():
        assert mapping.entries[name].sign == sign


def test_lean_signs_preserve_existing_forward_lean() -> None:
    mapping = l2d.default_map()
    for name, sign in LEAN_SIGNS.items():
        assert mapping.entries[name].sign == sign


@pytest.mark.parametrize(
    ("name", "value"),
    [
        (intents.HEAD_YAW, 12.5),
        (intents.HEAD_PITCH, -7.25),
        (intents.HEAD_ROLL, 6.0),
        (intents.FACE_YAW, 11.0),
        (intents.FACE_PITCH, -9.0),
        (intents.FACE_ROLL, 4.5),
        (intents.BODY_YAW, 3.5),
        (intents.BODY_PITCH, -2.0),
        (intents.BODY_ROLL, 1.25),
        (intents.CHEST_YAW, 2.0),
        (intents.CHEST_PITCH, -1.5),
        (intents.SHOULDERS_YAW, 1.0),
        (intents.SHOULDERS_PITCH, -0.5),
        (intents.EYES_X, -0.35),
        (intents.EYES_Y, 0.6),
        (intents.EYE_LEFT_OPEN, 1.7),
        (intents.EYE_RIGHT_OPEN, 0.4),
        (intents.EYE_LEFT_SMILE, 0.75),
        (intents.EYE_RIGHT_SMILE, 0.25),
        (intents.MOUTH_OPEN, 0.65),
        (intents.MOUTH_SMILE, -0.4),
        (intents.MOUTH_TONGUE_OUT, 0.9),
        (intents.BREATH, 0.45),
    ],
)
def test_round_trip_is_exact(name: str, value: float) -> None:
    params = l2d.intents_to_params({name: value})
    assert len(params) == 1
    back = l2d.params_to_intents(params)
    assert back == {name: value}


def test_forward_clamping() -> None:
    assert l2d.intents_to_params({intents.HEAD_YAW: 99.0}) == {"ParamAngleX": 30.0}
    # head.roll is sign -1: +30 becomes -30 in Live2D space.
    assert l2d.intents_to_params({intents.HEAD_ROLL: 99.0}) == {"ParamAngleZ": -30.0}
    assert l2d.intents_to_params({intents.EYE_LEFT_OPEN: 9.0}) == {
        "ParamEyeLOpen": 1.9
    }
    assert l2d.intents_to_params({intents.MOUTH_SMILE: -9.0}) == {
        "ParamMouthForm": -1.0
    }
    # Raw values are never clamped.
    assert l2d.intents_to_params({"raw.ParamSwitch2": 99.0}) == {
        "ParamSwitch2": 99.0
    }


def test_unknown_intents_are_dropped() -> None:
    assert l2d.intents_to_params({"head.wiggle": 1.0}) == {}
    assert l2d.intents_to_params({"raw.": 1.0}) == {}


def test_raw_passthrough() -> None:
    assert l2d.intents_to_params({"raw.ParamSwitch2": 1.0}) == {
        "ParamSwitch2": 1.0
    }
    assert l2d.params_to_intents({"ParamSwitch2": 1.0}) == {
        "raw.ParamSwitch2": 1.0
    }
    assert l2d.params_to_intents({"PhysicsOut": -3.5}) == {
        "raw.PhysicsOut": -3.5
    }


def test_reverse_signs_and_raw_mix() -> None:
    out = l2d.params_to_intents(
        {
            "ParamAngleZ": 8.0,
            "ParamEyeBallX": -0.25,
            "ParamEyeBallY": 0.5,
            "ParamSwitch2": 1.0,
        }
    )
    assert out[intents.HEAD_ROLL] == -8.0
    assert out[intents.EYES_X] == -0.25
    assert out[intents.EYES_Y] == 0.5
    assert out["raw.ParamSwitch2"] == 1.0


def test_reverse_does_not_clamp() -> None:
    # Lossless translation for existing config data: the map reports the
    # value in intent units even if it is outside the semantic range.
    assert l2d.params_to_intents({"ParamAngleX": 100.0}) == {
        intents.HEAD_YAW: 100.0
    }


def test_mouth_form_is_identity() -> None:
    entry = l2d.default_map().entries[intents.MOUTH_SMILE]
    assert entry.piecewise is False
    assert entry.scale == 1.0
    assert entry.sign == 1.0
    assert entry.to_param(1.0) == 1.0
    assert entry.to_param(0.5) == 0.5
    assert entry.to_param(0.0) == 0.0
    assert entry.to_param(-0.5) == -0.5
    assert entry.to_param(-1.0) == -1.0
    assert entry.to_intent(1.0) == 1.0
    assert entry.to_intent(-0.5) == -0.5
    assert entry.to_intent(-1.0) == -1.0
    for value in (-1.0, -0.8, -0.3, -0.1, 0.0, 0.1, 0.4, 1.0):
        assert entry.to_intent(entry.to_param(value)) == value


def test_lean_resolution() -> None:
    # Pitch + is chin-up/rotate-back; the existing lean is forward.  The
    # returned sign includes the map sign so the raw lean value is unchanged.
    assert l2d.resolve_lean("ParamBodyAngleY0", 1.0) == (
        intents.BODY_PITCH,
        -1.0,
    )
    assert l2d.resolve_lean("ParamChestAngleY", -1.0) == (
        intents.CHEST_PITCH,
        1.0,
    )
    assert l2d.resolve_lean("ParamBreath", 1.0) == (intents.BODY_PITCH, -1.0)
    assert l2d.resolve_lean("ParamBodyAngleY0", 0.0) == (
        intents.BODY_PITCH,
        0.0,
    )


def test_resolved_lean_round_trips_to_the_same_raw_param() -> None:
    intent_name, sign = l2d.resolve_lean("ParamBodyAngleY0", 1.0)
    assert l2d.intents_to_params({intent_name: 1.5 * sign}) == {
        "ParamBodyAngleY0": 1.5
    }
    intent_name, sign = l2d.resolve_lean("ParamChestAngleY", -1.0)
    assert l2d.intents_to_params({intent_name: 1.5 * sign}) == {
        "ParamChestAngleY": -1.5
    }


def test_loader_skips_bad_entries(tmp_path: Path) -> None:
    path = tmp_path / "map.json"
    path.write_text(
        json.dumps(
            {
                "intents": {
                    "head.yaw": {"param": "ParamAngleX"},
                    "not.an.intent": {"param": "ParamNope"},
                    "head.pitch": {"param": ""},
                    "head.roll": {"param": "ParamAngleZ", "scale": 0},
                    "body.yaw": {
                        "param": "ParamBodyAngleX0",
                        "pos_scale": 1.0,
                    },
                    "eyes.x": {"param": "ParamEyeBallX", "sign": 0},
                }
            }
        ),
        encoding="utf-8",
    )
    mapping = l2d.load_map(path)
    assert set(mapping.entries) == {intents.HEAD_YAW}
    assert mapping.entries[intents.HEAD_YAW].param == "ParamAngleX"


def test_loader_rejects_missing_intents_object(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        l2d.load_map(path)


def test_pure_modules_do_not_import_qt_or_live2d() -> None:
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(ROOT / 'src')!r}); "
        "import avatar.intents, avatar.live2d_map; "
        "bad = [m for m in ('PySide6', 'live2d', 'OpenGL') if m in sys.modules]; "
        "assert not bad, bad"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
