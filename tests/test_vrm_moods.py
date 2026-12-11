"""Step 14 tests: Evelyn's mood map, composition, and crossfade math.

These are pure Python: no Qt, browser, or model file is required.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.vrm_moods import (  # noqa: E402
    DEFAULT_CROSSFADE_K,
    compose_expression_weights,
    ease_weights,
    load_vrm_moods,
)

_LIVE2D_MOODS = ROOT / "config" / "live2d_moods.json"


def _live2d_mood_names() -> list[str]:
    raw = json.loads(_LIVE2D_MOODS.read_text(encoding="utf-8"))
    return [name for name in raw if not name.startswith("_")]


def test_mood_names_are_evelyns_real_vocabulary():
    mood_map = load_vrm_moods()
    assert mood_map.mood_names() == _live2d_mood_names()
    assert mood_map.mood_names() == [
        "idle", "joyful", "excited", "embarrassed", "sad", "angry",
        "surprised", "curious", "relaxed", "love", "aroused",
    ]


def test_moods_use_only_presets_and_eye_brow_free_intents():
    mood_map = load_vrm_moods()
    presets = {"happy", "sad", "angry", "relaxed", "surprised", "neutral"}
    for spec in mood_map.moods.values():
        assert set(spec.expressions) <= presets
        assert not any(name.startswith(("eyes.", "eye.", "brow.")) for name in spec.intents)
        assert "mouth.open" not in spec.intents


def test_available_moods_filters_by_loaded_presets():
    mood_map = load_vrm_moods()
    assert mood_map.available_moods({"happy"}) == ["idle", "joyful"]
    assert mood_map.available_moods(set()) == ["idle"]


def test_composition_is_clamped_per_expression():
    # A zero intent never erases the mood layer.
    assert compose_expression_weights({"happy": 0.8}, {"happy": 0.0})["happy"] == 0.8
    # A negative smile subtracts from happy and adds to sad.
    mixed = compose_expression_weights({"happy": 0.8}, {"happy": -0.5, "sad": 0.25})
    assert mixed["happy"] == pytest.approx(0.3)
    assert mixed["sad"] == pytest.approx(0.25)
    # The final sum is clamped, so sad can never exceed 1.
    assert compose_expression_weights({"sad": 0.8}, {"sad": 0.5})["sad"] == 1.0


def test_crossfade_reuses_live2d_smoothing_constant():
    assert load_vrm_moods().crossfade_k == DEFAULT_CROSSFADE_K == 4.9
    dt = 1.0 / 30.0
    first = ease_weights({}, {"happy": 1.0}, dt)
    assert first["happy"] == pytest.approx(1.0 - math.exp(-4.9 * dt))
    second = ease_weights(first, {"happy": 1.0}, dt)
    assert second["happy"] > first["happy"]
    faded = ease_weights(second, {}, dt)
    assert 0.0 < faded["happy"] < second["happy"]
