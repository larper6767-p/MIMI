"""Step 16g: Fish Audio voice-id parsing, resolution and Speaker gating."""
from __future__ import annotations

import queue
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from core.voice_id import (  # noqa: E402
    VOICE_SETUP_HINT, normalize_voice_id, parse_voice_id, resolve_voice_id,
)


class TestParsing:
    def test_plain_id(self):
        assert normalize_voice_id("AbC_123-xyz") == "AbC_123-xyz"

    def test_whitespace_is_stripped(self):
        assert normalize_voice_id("  abc123  ") == "abc123"

    def test_fish_url_is_reduced_to_the_id(self):
        assert normalize_voice_id("https://fish.audio/m/abcDEF123/") == "abcDEF123"
        assert normalize_voice_id("fish.audio/m/abcDEF123") == "abcDEF123"

    def test_url_encoded_id_is_decoded(self):
        assert normalize_voice_id("https://fish.audio/m/ab%2Dcd/") == "ab-cd"

    def test_empty_and_invalid(self):
        assert normalize_voice_id("") == ""
        assert normalize_voice_id("   ") == ""
        assert normalize_voice_id("has spaces") == ""
        assert normalize_voice_id("emoji-🎤") == ""
        assert normalize_voice_id("a" * 129) == ""

    def test_parse_reports_problem(self):
        voice_id, problem = parse_voice_id("")
        assert voice_id == "" and problem == "missing"
        voice_id, problem = parse_voice_id("bad id!")
        assert voice_id == "" and "1-128" in problem

    def test_accepts_a_128_char_id(self):
        value = "a" * 128
        assert parse_voice_id(value) == (value, "")


class TestResolution:
    def test_first_source_wins(self):
        voice_id, source, problem = resolve_voice_id([
            ("env", "from-env"),
            ("personality", "from-file"),
        ])
        assert (voice_id, source, problem) == ("from-env", "env", "")

    def test_blank_sources_are_skipped(self):
        voice_id, source, problem = resolve_voice_id([
            ("env", "  "),
            ("personality", "from-file"),
        ])
        assert (voice_id, source, problem) == ("from-file", "personality", "")

    def test_invalid_high_priority_does_not_fall_through(self):
        """A typo must stay visible instead of silently using another voice."""
        voice_id, source, problem = resolve_voice_id([
            ("env", "not valid!"),
            ("personality", "from-file"),
        ])
        assert voice_id == ""
        assert source == "env"
        assert "1-128" in problem

    def test_missing_everywhere(self):
        assert resolve_voice_id([("env", ""), ("personality", "")]) == (
            "", "", "missing")


class TestSpeakerGate:
    def _bare_speaker(self):
        from core.audio import Speaker
        sp = Speaker.__new__(Speaker)          # no pygame.mixer init
        sp.voice_usable = False
        sp.voice_configured = False
        sp._voice_setup_notified = False
        sp.enabled = True
        sp.gen = 0
        sp.sentences = queue.Queue()
        sp.notes = []
        sp.on_tts_failure = sp.notes.append
        return sp

    def test_no_voice_skips_the_queue_and_notifies_once(self):
        sp = self._bare_speaker()
        sp.say("hello")
        assert sp.sentences.empty(), "must not call the API per sentence"
        assert sp.notes == [VOICE_SETUP_HINT]
        sp.say("again")
        assert len(sp.notes) == 1, "the setup hint is shown once"

    def test_configured_voice_queues_normally(self):
        sp = self._bare_speaker()
        sp.voice_usable = True
        sp.voice_configured = True
        sp.say("hello")
        assert not sp.sentences.empty()
        assert sp.notes == []
