"""Pure lighting-state tests for the VRoid-style VRM light rig."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.config import load_avatar_config  # noqa: E402
from avatar.lighting import (  # noqa: E402
    DEFAULT_LIGHTING,
    VrmLighting,
    normalize_lighting,
)


def test_defaults_match_avatar_config_and_example(tmp_path):
    config = load_avatar_config(tmp_path)
    example = json.loads((ROOT / "config" / "avatar.example.json").read_text(encoding="utf-8"))
    assert example["vrm"]["lighting"] == DEFAULT_LIGHTING
    lighting = config["vrm"]["lighting"]

    assert lighting == DEFAULT_LIGHTING
    defaults = normalize_lighting({}).to_dict()
    for key, value in DEFAULT_LIGHTING.items():
        assert defaults[key] == value
    assert DEFAULT_LIGHTING == {
        "horizontal_angle": -32.0,
        "vertical_angle": 32.0,
        "intensity": 1.15,
        "color": "#ffffff",
        "ambient_intensity": 0.40,
        "fill_intensity": 0.12,
        "rim_intensity": 0.35,
    }


def test_normalize_merges_partial_mapping_and_normalizes_color():
    lighting = normalize_lighting({"intensity": 0.8, "color": "#AABBCC"})

    assert isinstance(lighting, VrmLighting)
    assert lighting.intensity == pytest.approx(0.8)
    assert lighting.color == "#aabbcc"
    assert lighting.horizontal_angle == pytest.approx(-32.0)
    assert lighting.vertical_angle == pytest.approx(32.0)
    assert lighting.ambient_intensity == pytest.approx(0.4)


def test_normalize_clamps_ranges_and_rejects_invalid_numbers_and_colors():
    lighting = normalize_lighting(
        {
            "horizontal_angle": 900,
            "vertical_angle": -900,
            "intensity": math.inf,
            "color": "red",
            "ambient_intensity": -4,
            "fill_intensity": 5,
            "rim_intensity": "not a number",
        }
    )

    assert lighting.horizontal_angle == pytest.approx(180.0)
    assert lighting.vertical_angle == pytest.approx(-90.0)
    assert lighting.intensity == pytest.approx(1.15)
    assert lighting.color == "#ffffff"
    assert lighting.ambient_intensity == pytest.approx(0.0)
    assert lighting.fill_intensity == pytest.approx(2.0)
    assert lighting.rim_intensity == pytest.approx(0.35)


def test_from_config_accepts_dataclass_mapping_and_none():
    base = VrmLighting.from_config({"color": "#112233", "intensity": 0.5})
    assert VrmLighting.from_config(base) == base
    assert VrmLighting.from_config(None) == normalize_lighting({})
    assert base.to_command() == base.to_dict()
    assert base.to_dict()["color"] == "#112233"


def test_lighting_is_immune_to_shared_dict_mutation(tmp_path):
    config = load_avatar_config(tmp_path)
    config["vrm"]["lighting"]["intensity"] = 0.0
    fresh = load_avatar_config(tmp_path)
    assert fresh["vrm"]["lighting"]["intensity"] == pytest.approx(1.15)
    assert DEFAULT_LIGHTING["intensity"] == pytest.approx(1.15)
