"""Step 7 tests: capability-aware BODY prompt and parser backstop.

The no-capabilities path is pinned byte-for-byte to the pre-Step-7 text.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from avatar.renderer import Capabilities  # noqa: E402
from body_tags import (  # noqa: E402
    StreamingTagParser, action_requires, actions, build_body_prompt,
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
