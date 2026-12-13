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
    MoodSpec,
    compose_expression_weights,
    ease_weights,
    expression_conflict_load,
    face_safe_weights,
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


_CONFLICTS = {
    "happy": {"eye": 0.6, "mouth": 1.6},
    "sad": {"eye": 0.2, "mouth": 0.6},
    "surprised": {"eye": 0.0, "mouth": 1.5},
    "relaxed": {"eye": 0.1, "mouth": 0.04},
}


def test_face_safe_defaults_are_loaded():
    mood_map = load_vrm_moods()
    assert mood_map.eye_open_floor == 0.8
    assert mood_map.speaking_mouth_budget == 0.08
    assert mood_map.idle_mouth_budget == 0.35
    assert mood_map.spec("joyful").speaking_max_weight == 0.5
    assert mood_map.spec("excited").speaking_max_weight == 0.5
    assert mood_map.spec("love").speaking_max_weight == 0.5
    assert mood_map.spec("surprised").speaking_max_weight == 0.5
    assert mood_map.spec("idle").speaking_max_weight == 1.0


def test_face_safe_weights_respect_the_eye_floor_and_mouth_budget():
    spec = MoodSpec("joyful", {"happy": 0.8})
    weights = face_safe_weights(
        spec, _CONFLICTS, speaking=True,
        eye_open_floor=0.8, speaking_mouth_budget=0.08,
        idle_mouth_budget=0.35,
    )
    eye, mouth = expression_conflict_load(weights, _CONFLICTS)
    assert eye <= 0.2 + 1e-9
    assert mouth <= 0.08 + 1e-9
    # The mouth budget is the binding constraint for this combined morph.
    assert weights["happy"] == pytest.approx(0.08 / 1.6, rel=1e-6)


def test_face_safe_weights_are_looser_when_idle_but_keep_eyes_safe():
    spec = MoodSpec("joyful", {"happy": 0.8})
    weights = face_safe_weights(
        spec, _CONFLICTS, speaking=False,
        eye_open_floor=0.8, speaking_mouth_budget=0.08,
        idle_mouth_budget=0.35,
    )
    eye, mouth = expression_conflict_load(weights, _CONFLICTS)
    assert eye <= 0.2 + 1e-9
    assert mouth <= 0.35 + 1e-9
    assert weights["happy"] > 0.08 / 1.6


def test_face_safe_weights_apply_the_per_mood_speaking_cap():
    capped = MoodSpec("surprised", {"surprised": 1.0}, speaking_max_weight=0.5)
    weights = face_safe_weights(
        capped, _CONFLICTS, speaking=True,
        eye_open_floor=0.8, speaking_mouth_budget=10.0,
        idle_mouth_budget=10.0,
    )
    assert weights["surprised"] == pytest.approx(0.5)
    # The cap is a speaking-only guard.
    idle = face_safe_weights(
        capped, _CONFLICTS, speaking=False,
        eye_open_floor=0.8, speaking_mouth_budget=10.0,
        idle_mouth_budget=10.0,
    )
    assert idle["surprised"] == pytest.approx(1.0)


def test_face_safe_weights_without_conflicts_keep_the_config():
    spec = MoodSpec("joyful", {"happy": 0.8})
    assert face_safe_weights(spec, {}, speaking=True) == {"happy": 0.8}


def test_crossfade_reuses_live2d_smoothing_constant():
    assert load_vrm_moods().crossfade_k == DEFAULT_CROSSFADE_K == 4.9
    dt = 1.0 / 30.0
    first = ease_weights({}, {"happy": 1.0}, dt)
    assert first["happy"] == pytest.approx(1.0 - math.exp(-4.9 * dt))
    second = ease_weights(first, {"happy": 1.0}, dt)
    assert second["happy"] > first["happy"]
    faded = ease_weights(second, {}, dt)
    assert 0.0 < faded["happy"] < second["happy"]
