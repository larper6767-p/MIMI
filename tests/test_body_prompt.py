"""Step 7 tests: capability-aware BODY prompt.

The no-capabilities path is pinned byte-for-byte to the pre-Step-7 text.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.renderer import Capabilities  # noqa: E402
from body_tags import actions, build_body_prompt  # noqa: E402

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


def test_body_prompt_with_caps_drops_unavailable_actions():
    caps = Capabilities(
        moods=["joyful"],
        fx={"blush"},
        gestures={"look:left", "gesture:nod"},
    )

    lines = _marker_lines(build_body_prompt(actions(), caps))

    assert lines["tone marker (one of)"] == "joyful"
    assert lines["effect marker (one of)"] == "blush"
    assert lines["look marker (one of)"] == "left"
    assert lines["gesture marker (one of)"] == "nod"


def test_body_prompt_with_caps_handles_wink_and_empty_sets():
    wink = _marker_lines(build_body_prompt(
        actions(), Capabilities(gestures={"wink"})
    ))
    assert wink["gesture marker (one of)"] == "wink"

    empty = _marker_lines(build_body_prompt(actions(), Capabilities()))
    assert empty["tone marker (one of)"] == "(none enabled)"
    assert empty["effect marker (one of)"] == "(none enabled)"
    assert empty["look marker (one of)"] == "(none enabled)"
    assert empty["gesture marker (one of)"] == "(none enabled)"
