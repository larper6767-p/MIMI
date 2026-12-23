"""Voice direction (non-verbal sound cues) tests.

Covers the shipped config/prompt block, sentinel conversion/stripping,
per-sentence cap, streaming display filter, Speaker TTS wiring, and the
system-prompt section.  Pure logic + fake TTS queue: no network, no Qt.
"""
import json
import queue
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from emotion import voice_direction as vd                            # noqa: E402


@pytest.fixture(scope="module")
def cfg():
    c = vd.load_config(vd.DEFAULT_CONFIG_PATH)
    assert c.enabled, "shipped config should be enabled"
    assert c.voice_description
    assert c.preferred_tags and c.avoid_tags
    return c


# ── config / prompt block ────────────────────────────────────────────────────

def test_prompt_block_substitutes_personality_and_mood(cfg):
    text = vd.build_prompt_block(cfg, mood="Joyful")
    assert "## Voice direction (non-verbal sound cues)" in text
    assert "Write cues ONLY as sentinels" in text
    assert "Your voice is: " + cfg.voice_description in text
    assert "{{fish:chuckling}}" in text
    assert "{{fish:screaming}}" in text
    assert "15% of replies" in text
    assert "Match cues to your current mood: joyful." in text
    # No unresolved template placeholder (fish sentinels are intentional).
    for placeholder in (
        "{voice_description}", "{preferred_tags}", "{avoid_tags}",
        "{expressiveness_percent}", "{current_mood}",
    ):
        assert placeholder not in text


def test_prompt_block_empty_when_disabled(cfg):
    assert vd.build_prompt_block(replace(cfg, enabled=False)) == ""


def test_malformed_or_missing_config_disables(tmp_path):
    assert vd.load_config(tmp_path / "missing.json").enabled is False
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    assert vd.load_config(bad).enabled is False


def test_config_values_are_sanitised(tmp_path):
    p = tmp_path / "v.json"
    p.write_text(json.dumps({
        "enabled": True,
        "voice_description": "  soft voice  ",
        "preferred_tags": ["Chuckling", "{{fish:sighing}}", 3, ""],
        "avoid_tags": "shouting",
        "expressiveness_percent": 999,
        "max_cues_per_sentence": 99,
    }), encoding="utf-8")
    c = vd.load_config(p)
    assert c.enabled is True
    assert c.voice_description == "soft voice"
    assert c.preferred_tags == ("chuckling", "sighing")
    assert c.avoid_tags == ("shouting",)
    assert c.expressiveness_percent == 100
    assert c.max_cues_per_sentence == 3


# ── sentinel conversion / stripping ───────────────────────────────────────────

def test_known_sentinels_convert_to_fish_tags(cfg):
    text = "{{fish:chuckling}} That's funny. {{fish:soft tone}} I mean it."
    assert vd.convert_sentinels(text, cfg) == (
        "[chuckling] That's funny. [soft tone] I mean it.")
    assert vd.strip_sentinels(text, cfg) == "That's funny. I mean it."


def test_unknown_and_malformed_sentinels_are_never_spoken(cfg):
    text = "Hello {{fish:not-a-real-cue}} there {{fish:laughing}!"
    assert vd.convert_sentinels(text, cfg) == "Hello there [laughing]!"
    assert vd.strip_sentinels(text, cfg) == "Hello there !".replace(" !", "!")


def test_at_most_three_cues_per_sentence(cfg):
    text = (
        "{{fish:happy}} {{fish:calm}} {{fish:curious}} {{fish:excited}} One. "
        "{{fish:sad}} {{fish:sighing}} Two."
    )
    out = vd.convert_sentinels(text, cfg)
    assert out.count("[happy]") == 1
    assert out.count("[excited]") == 0
    assert out.startswith("[happy] [calm] [curious] One.")
    assert "[sad]" in out and "[sighing]" in out


def test_disabled_leaves_text_unchanged(cfg):
    off = replace(cfg, enabled=False)
    text = "{{fish:laughing}} Hello."
    assert vd.convert_sentinels(text, off) == text
    assert vd.strip_sentinels(text, off) == text


# ── streaming display filter ──────────────────────────────────────────────────

def test_stream_filter_removes_split_sentinels(cfg):
    f = vd.SentinelStreamFilter(cfg)
    pieces = ["Hi ", "{{fi", "sh:laugh", "ing}}", " there."]
    out = "".join(f.feed(p) for p in pieces) + f.flush()
    assert out == "Hi  there.".replace("  ", " ")


# ── Speaker + system prompt wiring ────────────────────────────────────────────

def _purge_stubs():
    for name in list(sys.modules):
        if name == "she" or name == "core" or name.startswith("core."):
            sys.modules.pop(name, None)


def test_speaker_converts_sentinels_for_tts_and_hides_them_from_bubble():
    _purge_stubs()
    from core.audio import Speaker

    sp = object.__new__(Speaker)
    sp.voice_usable = True
    sp.enabled = True
    sp.gen = 0
    sp._sfx = None
    sp.sentences = queue.Queue()
    sp.say("{{fish:chuckling}} Hello there.", mood="joyful")
    _gen, reveal, parts, mood, _tags, _t0 = sp.sentences.get_nowait()
    assert reveal == "Hello there."
    assert mood == "joyful"
    assert parts == [("say", "[chuckling] Hello there.")]


def test_system_message_injects_voice_direction_block():
    _purge_stubs()
    from core.config import Config
    from she import VoiceCompanion

    class _Memory:
        def build_context_block(self, max_facts=0, query=None):
            return ""

    obj = object.__new__(VoiceCompanion)
    obj.config = Config()
    obj.history = []
    obj.last_exchange = None
    obj.memory = _Memory()
    obj._prompt_sections = []
    obj._voice_mood = "curious"
    msg = VoiceCompanion.system_message(obj, query=None)
    content = msg["content"]
    assert "## Voice direction (non-verbal sound cues)" in content
    assert "Match cues to your current mood: curious." in content
    assert any(name == "voice_direction"
               for name, _text in obj._prompt_sections)
