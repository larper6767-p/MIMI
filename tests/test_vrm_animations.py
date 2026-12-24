"""Step 16: VRMA manifest validation and licence policy."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.vrm_animations import (  # noqa: E402
    REDISTRIBUTABLE_LICENSES,
    VrmAnimationError,
    load_animation_manifest,
)


def test_committed_manifest_clips_are_redistributable():
    clips = load_animation_manifest()
    names = {clip.name for clip in clips}
    # Step 16f: only clips that work in VRMA remain (head/nod/shake/tilt/idles).
    assert names == {"idle_a", "idle_b", "nod", "shake", "tilt"}
    assert {
        "wave", "wave_big", "point_forward", "shrug", "hands_open_explain",
        "think_chin", "cheer", "hug_self", "counting_fingers",
        "heart_hands", "talking_1", "talking_2", "talking_3",
    }.isdisjoint(names)
    for clip in clips:
        assert clip.license in REDISTRIBUTABLE_LICENSES
        assert clip.source
        assert clip.author
        assert clip.path.is_file()
        assert clip.path.suffix == ".vrma"


def test_committed_vrma_files_are_glb_with_vrm_animation_extension():
    for clip in load_animation_manifest():
        data = clip.path.read_bytes()
        magic, version, total = struct.unpack_from("<4sII", data, 0)
        assert magic == b"glTF"
        assert version == 2
        assert total == len(data)
        chunk_len, chunk_type = struct.unpack_from("<II", data, 12)
        assert chunk_type == 0x4E4F534A
        document = json.loads(
            data[20:20 + chunk_len].rstrip(b" \t\r\n\x00").decode("utf-8")
        )
        assert "VRMC_vrm_animation" in document["extensionsUsed"]
        humanoid = document["extensions"]["VRMC_vrm_animation"]["humanoid"]
        assert humanoid["humanBones"]
        assert document["animations"]
        assert document["animations"][0]["channels"]


def test_manifest_tags_map_to_clips():
    clips = load_animation_manifest()
    nod = next(clip for clip in clips if clip.name == "nod")
    assert nod.matches("nod")
    assert nod.matches("yes")
    assert not nod.matches("wave")
    assert not nod.matches("talking")


def _write_manifest(tmp_path: Path, clips: list[dict]) -> Path:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"version": 1, "clips": clips}), encoding="utf-8")
    return path


def _entry(**overrides) -> dict:
    entry = {
        "name": "clip",
        "file": "clip.vrma",
        "source": "test",
        "author": "test",
        "license": "CC0-1.0",
    }
    entry.update(overrides)
    return entry


def test_manifest_rejects_non_redistributable_license(tmp_path):
    (tmp_path / "clip.vrma").write_bytes(b"glTF")
    path = _write_manifest(tmp_path, [_entry(license="Proprietary")])
    with pytest.raises(VrmAnimationError, match="licence"):
        load_animation_manifest(path)


def test_manifest_rejects_missing_or_escaping_files(tmp_path):
    path = _write_manifest(tmp_path, [_entry()])
    with pytest.raises(VrmAnimationError, match="not found"):
        load_animation_manifest(path)

    outside = tmp_path.parent / "outside.vrma"
    outside.write_bytes(b"glTF")
    path = _write_manifest(tmp_path, [_entry(file="../outside.vrma")])
    with pytest.raises(VrmAnimationError, match="escapes"):
        load_animation_manifest(path)


def test_manifest_rejects_duplicate_names(tmp_path):
    (tmp_path / "clip.vrma").write_bytes(b"glTF")
    path = _write_manifest(tmp_path, [_entry(), _entry()])
    with pytest.raises(VrmAnimationError, match="duplicate"):
        load_animation_manifest(path)
