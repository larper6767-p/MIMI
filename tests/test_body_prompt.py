"""Step 7 tests: capability-aware BODY prompt and parser backstop.

The no-capabilities path is pinned byte-for-byte to the pre-Step-7 text.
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
    build_body_prompt, reload_body_actions,
)
from fakes import FakeRenderer  # noqa: E402

EXPECTED_BODY_PROMPT = (
    "\n--BODY CONTROL--\n"
    "Sometimes add a short direction marker in square brackets at the START of a "
    "sentence, before the words, to convey tone and subtle body movement. Keep "
    "it sparing: 0 to 2 per reply is typical, never more than 4. Use ONLY "
    "the markers listed below. The marker applies to the sentence it precedes.\n"
    "- tone marker (one of): idle, joyful, excited, embarrassed, sad, angry, "
    "surprised, curious, relaxed, love, aroused\n"
    "- effect marker (one of): blush, tears, face_dark, blood, hand_right, "
    "hand_left, star_eyes, heart_eyes, white_eyes\n"
    "- look marker (one of): left, right, up, down\n"
    "- gesture marker (one of): nod, shake, tilt, wink\n"
    "Examples:\n"
    "[mood:joyful] Oh hi, you're back!\n"
    "[fx:blush] Really? That's so nice to hear.\n"
    "[mood:sad] I missed you a lot.\n"
    "[look:left] I was thinking about that earlier.\n"
    "Never mention or explain these markers to the user; just use them."
)


def _marker_lines(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        if line.startswith("- ") and ": " in line:
            key, value = line[2:].split(": ", 1)
            out[key] = value
    return out


def test_body_prompt_without_caps_is_byte_identical():
    assert build_body_prompt(actions()) == EXPECTED_BODY_PROMPT


def test_explicit_requires_wins_over_derived_intents():
    cfg = {
        "requires": {"intents": ["head.yaw"], "expression_any": ["blush"]},
        "params": {"ParamSwitch2": 1.0},
    }

    assert action_requires(cfg) == (["head.yaw"], ["blush"])


def test_motion_gated_gestures_follow_renderer_capabilities():
    vrm_caps = Capabilities(gestures={"wave_big", "shrug", "talking_1"})
    lines = _marker_lines(build_body_prompt(actions(), vrm_caps))
    gestures = lines["gesture marker (one of)"]
    assert "wave" in gestures
    assert "shrug" in gestures
    # No clip for these in this capability set.
    assert "cheer" not in gestures
    assert "point" not in gestures
    # Talking clips are scheduled automatically, not offered as tags.
    assert "talking_1" not in gestures

    # Live2D caps have no VRM motion names, so the VRM gestures stay hidden.
    live2d = Capabilities(intents={"head.pitch", "head.roll"})
    assert "wave" not in _marker_lines(
        build_body_prompt(actions(), live2d)
    )["gesture marker (one of)"]

    # caps=None keeps the legacy prompt: motion-gated gestures are omitted.
    assert "wave" not in _marker_lines(
        build_body_prompt(actions())
    )["gesture marker (one of)"]


def test_count_tag_resolves_to_the_counting_gesture():
    from body_tags import extract_tags

    _, tags, _ = extract_tags("[count:3]", actions())
    assert [(t.kind, t.name) for t in tags] == [("gesture", "count")]
    _, tags, _ = extract_tags("[gesture:count2]", actions())
    assert tags == []


def test_caps_filter_uses_intent_and_raw_requirements():
    caps = Capabilities(
        moods=["joyful"],
        intents={"head.yaw", "eyes.x"},
        raw_params={"ParamSwitch2"},
    )

    text = build_body_prompt(actions(), caps)
    lines = _marker_lines(text)

    assert lines["tone marker (one of)"] == "joyful"
    assert lines["effect marker (one of)"] == "blush"
    # left/right need head.yaw + eyes.x; up/down also need head.pitch/eyes.y.
    assert lines["look marker (one of)"] == "left, right"
    # nod needs head.pitch, tilt needs head.roll, wink needs eye openness.
    assert lines["gesture marker (one of)"] == "shake"
    assert "[mood:joyful]" in text
    assert "[fx:blush]" in text
    assert "[look:left]" in text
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


def test_expression_based_fx_requires_registered_expression():
    caps = Capabilities(
        expressions=["star_eyes"],
        meta={"expression_files": {"星星眼.exp3.json": "star_eyes"}},
    )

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


def test_fake_renderer_without_blush_caps_drops_prompt_and_parser():
    caps = Capabilities(
        renderer="fake",
        moods=["idle", "joyful"],
        intents={"head.yaw", "head.pitch", "mouth.open"},
        raw_params=set(),
        expressions=[],
    )
    fake = FakeRenderer(caps)
    renderer_caps = fake.capabilities()

    effects = _marker_lines(
        build_body_prompt(actions(), renderer_caps)
    )["effect marker (one of)"]
    assert "blush" not in effects.split(", ")

    parser = StreamingTagParser(caps=renderer_caps)
    frames = parser.feed("[fx:blush] Hello there. ")
    assert frames
    assert all(tag.kind != "fx" for frame in frames for tag in frame.tags)


def test_parser_keeps_available_blush():
    caps = Capabilities(raw_params={"ParamSwitch2"})
    parser = StreamingTagParser(caps=caps)

    frames = parser.feed("[fx:blush] Hello there. ")

    assert any(tag.kind == "fx" for frame in frames for tag in frame.tags)


def test_vrm_expression_alias_enables_fx_without_raw_params():
    """VRM reports expressions, never ParamSwitch raw parameters."""
    caps = Capabilities(
        intents={"head.yaw", "eyes.x"},
        raw_params=set(),
        expressions=["Fcl_ALL_Blush"],
    )

    text = build_body_prompt(actions(), caps)
    lines = _marker_lines(text)
    assert lines["effect marker (one of)"] == "blush"
    assert "[fx:blush]" in text

    parser = StreamingTagParser(caps=caps)
    frames = parser.feed("[fx:blush] Hello there. ")
    assert any(tag.kind == "fx" for frame in frames for tag in frame.tags)


def test_requires_intents_and_expression_are_alternatives():
    cfg = {
        "requires": {
            "intents": ["raw.ParamSwitch2"],
            "expression_any": ["blush", "Fcl_ALL_Blush"],
        },
    }

    assert action_available(cfg, Capabilities(raw_params={"ParamSwitch2"}))
    assert action_available(cfg, Capabilities(expressions=["blush"]))
    assert action_available(cfg, Capabilities(expressions=["Fcl_ALL_Blush"]))
    assert not action_available(cfg, Capabilities())


def _write_body_actions(path: Path, *, blush: bool) -> None:
    data = {
        "moods": {"joyful": {"enabled": True}},
        "fx": {
            "blush": {
                "enabled": blush,
                "duration": 4.0,
                "params": {"ParamSwitch2": 1.0},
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
    caps = Capabilities(raw_params={"ParamSwitch2"})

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


def test_reload_body_actions_reexpands_expression_ops(tmp_path, monkeypatch):
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    (model_dir / "star.exp3.json").write_text(
        json.dumps({
            "Parameters": [
                {"Id": "ParamSwitch5", "Value": 1.0, "Blend": "Add"},
            ],
        }),
        encoding="utf-8",
    )
    path = tmp_path / "body_actions.json"
    path.write_text(json.dumps({
        "moods": {},
        "fx": {
            "star_eyes": {
                "enabled": True,
                "duration": 4.0,
                "expression": "star",
            },
        },
        "look": {},
        "gestures": {},
        "limits": {"max_tags_per_reply": 4, "max_simultaneous_fx": 3},
    }), encoding="utf-8")
    monkeypatch.setattr(body_tags, "_DEFAULT_ACTIONS_PATH", path)
    monkeypatch.setattr(body_tags, "_DEFAULT_MODEL_DIR", model_dir)
    monkeypatch.setattr(body_tags, "_ACTIONS", None)

    first = actions()
    assert [op["id"] for op in first.fx["star_eyes"]["expression_ops"]] == [
        "ParamSwitch5"
    ]

    first.fx["star_eyes"]["expression_ops"] = []
    reloaded = reload_body_actions()

    assert [op["id"] for op in reloaded.fx["star_eyes"]["expression_ops"]] == [
        "ParamSwitch5"
    ]
