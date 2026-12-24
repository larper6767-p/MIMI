"""Step 20 tests: capability-aware BODY prompt and parser backstop.

``caps=None`` means no renderer capabilities are known (pre-load / sprite
fallback): the BODY block is empty and non-mood tags are dropped.  Supplied
capabilities filter every mood/action through semantic intents and expression
aliases.  Motion-gated gestures follow ``caps.gestures``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from avatar.renderer import Capabilities  # noqa: E402
import body_tags  # noqa: E402
from body_tags import (  # noqa: E402
    StreamingTagParser, action_available, action_requires, actions,
    build_body_prompt, extract_tags, reload_body_actions,
)
from fakes import FakeRenderer  # noqa: E402

ALL_MOTIONS = {
    "wave_big", "wave", "hands_open_explain", "shrug", "point_forward",
    "think_chin", "cheer", "hug_self", "counting_fingers", "heart_hands",
}


def _marker_lines(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        if line.startswith("- ") and ": " in line:
            key, value = line[2:].split(": ", 1)
            out[key] = value
    return out


def _full_caps() -> Capabilities:
    return Capabilities(
        renderer="vrm",
        moods=[
            "idle", "joyful", "excited", "embarrassed", "sad", "angry",
            "surprised", "curious", "relaxed", "love", "aroused",
        ],
        intents={
            "head.yaw", "head.pitch", "head.roll", "eyes.x", "eyes.y",
            "eye.left.open", "eye.right.open", "mouth.open",
        },
        expressions=[
            "blush", "tears", "face_dark", "blood", "hand_right",
            "hand_left", "star_eyes", "heart_eyes", "white_eyes",
        ],
        gestures=set(ALL_MOTIONS),
    )


def test_body_prompt_without_caps_is_empty():
    assert build_body_prompt(actions()) == ""
    assert build_body_prompt(actions(), None) == ""


def test_body_prompt_with_full_caps_lists_every_marker():
    text = build_body_prompt(actions(), _full_caps())
    lines = _marker_lines(text)
    assert lines["tone marker (one of)"] == (
        "idle, joyful, excited, embarrassed, sad, angry, surprised, curious, "
        "relaxed, love, aroused"
    )
    assert lines["effect marker (one of)"] == (
        "blush, tears, face_dark, blood, hand_right, hand_left, star_eyes, "
        "heart_eyes, white_eyes"
    )
    assert lines["look marker (one of)"] == "left, right, up, down"
    assert lines["gesture marker (one of)"] == (
        "nod, shake, tilt, wink, wave, explain, shrug, point, think, cheer, "
        "hug, count, heart"
    )
    assert "[mood:joyful]" in text
    assert "[fx:blush]" in text
    assert "[look:left]" in text
    assert "Never mention or explain these markers" in text


def test_explicit_requires_wins_over_derived_intents():
    cfg = {
        "requires": {"intents": ["head.yaw"], "expression_any": ["blush", "Fcl_ALL_Blush"]},
        "intents": {"head.roll": 1.0},
        "expression": "tears",
    }

    assert action_requires(cfg) == (["head.yaw"], ["blush", "Fcl_ALL_Blush"])


def test_derived_requirements_use_semantic_intents_and_expression():
    assert action_requires({
        "intents": {"head.yaw": 8.0, "eyes.x": 0.4},
        "duration": 0.8,
    }) == (["head.yaw", "eyes.x"], [])
    assert action_requires({"expression": "blush", "duration": 4.0}) == ([], ["blush"])


def test_motion_gated_gestures_follow_renderer_capabilities():
    caps = Capabilities(
        intents={"head.yaw", "head.pitch", "head.roll"},
        gestures={"wave_big", "shrug", "talking_1"},
    )
    lines = _marker_lines(build_body_prompt(actions(), caps))
    gestures = lines["gesture marker (one of)"]
    assert "wave" in gestures
    assert "shrug" in gestures
    assert "cheer" not in gestures
    assert "point" not in gestures
    assert "talking_1" not in gestures

    no_motion = Capabilities(intents={"head.yaw", "head.pitch", "head.roll"})
    gestures = _marker_lines(build_body_prompt(actions(), no_motion))[
        "gesture marker (one of)"
    ]
    assert "nod, shake, tilt" in gestures
    assert "wave" not in gestures

    cfg = actions().gestures["wave"]
    assert action_available(cfg, no_motion) is False
    assert action_available(cfg, caps) is True


def test_count_tag_resolves_to_the_counting_gesture():
    caps = Capabilities(gestures={"counting_fingers"})
    _, tags, _ = extract_tags("[count:3]", actions(), caps=caps)
    assert [(t.kind, t.name) for t in tags] == [("gesture", "count")]
    _, tags, _ = extract_tags("[gesture:count2]", actions(), caps=caps)
    assert tags == []
    # With no capabilities the action is unavailable and dropped.
    _, tags, _ = extract_tags("[count:3]", actions())
    assert tags == []


def test_caps_filter_uses_intents_and_expression_aliases():
    caps = Capabilities(
        moods=["joyful"],
        intents={"head.yaw", "eyes.x", "head.pitch", "head.roll"},
        expressions=["Fcl_ALL_Blush"],
    )

    text = build_body_prompt(actions(), caps)
    lines = _marker_lines(text)

    assert lines["tone marker (one of)"] == "joyful"
    assert lines["effect marker (one of)"] == "blush"
    # left/right need head.yaw + eyes.x.  up/down also need eyes.y (absent).
    assert lines["look marker (one of)"] == "left, right"
    # nod needs head.pitch, shake head.yaw, tilt head.roll; wink needs eyes.
    assert lines["gesture marker (one of)"] == "nod, shake, tilt"
    assert "[mood:joyful]" in text
    assert "[fx:blush]" in text
    assert "[look:left]" in text
    # Disabled/unavailable marker examples fall back to available ones only.
    assert "[mood:sad]" not in text


def test_vrm_capabilities_prompt_lists_evelyn_moods():
    caps = Capabilities(
        renderer="vrm",
        moods=[
            "idle", "joyful", "excited", "embarrassed", "sad", "angry",
            "surprised", "curious", "relaxed", "love", "aroused",
        ],
        intents={
            "head.yaw", "head.pitch", "head.roll",
            "eyes.x", "eyes.y", "eye.left.open", "eye.right.open",
        },
        expressions=["happy", "sad", "angry", "relaxed", "surprised", "neutral"],
    )

    lines = _marker_lines(build_body_prompt(actions(), caps))

    assert lines["tone marker (one of)"] == (
        "idle, joyful, excited, embarrassed, sad, angry, surprised, curious, "
        "relaxed, love, aroused"
    )
    assert lines["effect marker (one of)"] == "(none enabled)"


def test_expression_based_fx_requires_registered_expression():
    caps = Capabilities(expressions=["star_eyes"])

    assert "star_eyes" in _marker_lines(
        build_body_prompt(actions(), caps)
    )["effect marker (one of)"]
    assert "star_eyes" not in _marker_lines(
        build_body_prompt(actions(), Capabilities())
    )["effect marker (one of)"]


def test_caps_wink_and_empty_sets():
    wink = _marker_lines(build_body_prompt(
        actions(), Capabilities(intents={"eye.left.open", "eye.right.open"})
    ))
    assert wink["gesture marker (one of)"] == "wink"

    empty = _marker_lines(build_body_prompt(actions(), Capabilities()))
    assert empty["tone marker (one of)"] == "(none enabled)"
    assert empty["effect marker (one of)"] == "(none enabled)"
    assert empty["look marker (one of)"] == "(none enabled)"
    assert empty["gesture marker (one of)"] == "(none enabled)"
    assert "Examples:" not in build_body_prompt(actions(), Capabilities())


def test_no_caps_drops_non_mood_tags_but_keeps_mood():
    clean, tags, _ = extract_tags(
        "[joyful] Hello [fx:blush] there [look:left] friend. [wink]"
    )
    assert " ".join(clean.split()) == "Hello there friend."
    assert [(t.kind, t.name) for t in tags] == [("mood", "joyful")]


def test_parser_without_caps_keeps_mood_and_drops_actions():
    parser = StreamingTagParser(caps=None)
    frames = parser.feed("[mood:joyful] Hello [fx:blush] there. ")
    assert frames
    assert frames[0].mood == "joyful"
    assert [t.kind for t in frames[0].tags] == ["mood"]


def test_parser_keeps_available_blush():
    caps = Capabilities(moods=["joyful"], expressions=["blush"])
    parser = StreamingTagParser(caps=caps)
    frames = parser.feed("[fx:blush] Hello there. ")
    assert any(tag.kind == "fx" for frame in frames for tag in frame.tags)


def test_fake_renderer_without_blush_caps_drops_prompt_and_parser():
    caps = Capabilities(
        renderer="fake",
        moods=["idle", "joyful"],
        intents={"head.yaw", "head.pitch", "mouth.open"},
        expressions=[],
    )
    renderer_caps = FakeRenderer(caps).capabilities()

    effects = _marker_lines(
        build_body_prompt(actions(), renderer_caps)
    )["effect marker (one of)"]
    assert "blush" not in effects.split(", ")

    parser = StreamingTagParser(caps=renderer_caps)
    frames = parser.feed("[fx:blush] Hello there. ")
    assert frames
    assert all(tag.kind != "fx" for frame in frames for tag in frame.tags)


def test_requires_intents_and_expression_are_alternatives():
    cfg = {
        "requires": {
            "intents": ["head.yaw"],
            "expression_any": ["blush", "Fcl_ALL_Blush"],
        },
    }

    assert action_available(cfg, Capabilities(intents={"head.yaw"}))
    assert action_available(cfg, Capabilities(expressions=["blush"]))
    assert action_available(cfg, Capabilities(expressions=["Fcl_ALL_Blush"]))
    assert not action_available(cfg, Capabilities())
    assert not action_available(cfg, None)


def test_requirements_free_action_still_needs_known_caps():
    cfg = {"enabled": True, "duration": 1.0}
    assert action_available(cfg, Capabilities()) is True
    assert action_available(cfg, None) is False
    assert action_available(None, Capabilities()) is False


def _write_body_actions(path: Path, *, blush: bool, expression: str = "Fcl_ALL_Blush") -> None:
    data = {
        "moods": {"joyful": {"enabled": True}},
        "fx": {
            "blush": {
                "enabled": blush,
                "duration": 4.0,
                "requires": {"expression_any": [expression]},
            },
        },
        "look": {},
        "gestures": {},
        "limits": {"max_tags_per_reply": 4, "max_simultaneous_fx": 3},
    }
    path.write_text(json.dumps(data), encoding="utf-8")


def test_reload_body_actions_drops_disabled_blush_without_restart(
    tmp_path, monkeypatch
):
    path = tmp_path / "body_actions.json"
    monkeypatch.setattr(body_tags, "_DEFAULT_ACTIONS_PATH", path)
    monkeypatch.setattr(body_tags, "_ACTIONS", None)
    caps = Capabilities(expressions=["Fcl_ALL_Blush"])

    _write_body_actions(path, blush=True)
    assert "blush" in _marker_lines(
        build_body_prompt(actions(), caps)
    )["effect marker (one of)"]
    before = StreamingTagParser(caps=caps)
    assert any(
        tag.kind == "fx" and tag.name == "blush"
        for frame in before.feed("[fx:blush] Hello there. ")
        for tag in frame.tags
    )

    _write_body_actions(path, blush=False)
    reloaded = reload_body_actions()

    assert "blush" not in _marker_lines(
        build_body_prompt(reloaded, caps)
    )["effect marker (one of)"]
    parser = StreamingTagParser(caps=caps)
    frames = parser.feed("[fx:blush] Hello there. ")
    assert frames
    assert all(tag.kind != "fx" for frame in frames for tag in frame.tags)
