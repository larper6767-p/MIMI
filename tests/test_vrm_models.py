"""Step 15: pure validator, library, profile, and recent-model tests."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.vrm_models import (  # noqa: E402
    VrmValidationError,
    format_license,
    import_vrm,
    load_profile,
    load_recent_models,
    remember_recent_model,
    save_profile,
    sha1_file,
    validate_vrm,
)


def _glb(json_payload: dict) -> bytes:
    raw = json.dumps(json_payload).encode("utf-8")
    raw += b" " * ((4 - len(raw) % 4) % 4)
    total = 12 + 8 + len(raw)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<II", len(raw), 0x4E4F534A)
        + raw
    )


def _vrm1(title: str = "MIMI2") -> bytes:
    return _glb(
        {
            "asset": {"version": "2.0"},
            "extensionsUsed": ["VRMC_vrm"],
            "extensions": {"VRMC_vrm": {"meta": {"title": title}}},
        }
    )


def _bad_magic(tmp_path: Path) -> Path:
    path = tmp_path / "bad.vrm"
    path.write_bytes(b"NOPE" + b"\x00" * 40)
    return path


def _write(tmp_path: Path, name: str, payload: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(payload)
    return path


def test_validator_rejects_bad_gltf_magic(tmp_path: Path) -> None:
    with pytest.raises(VrmValidationError) as excinfo:
        validate_vrm(_bad_magic(tmp_path))
    assert excinfo.value.code == "bad_magic"
    assert "glTF" in str(excinfo.value)


def test_validator_rejects_gltf_without_vrm_extension(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "plain.vrm",
        _glb({"asset": {"version": "2.0"}, "extensionsUsed": ["KHR_materials_unlit"]}),
    )
    with pytest.raises(VrmValidationError) as excinfo:
        validate_vrm(path)
    assert excinfo.value.code == "missing_vrm_extension"


def test_validator_rejects_oversize_before_parsing(tmp_path: Path) -> None:
    path = _write(tmp_path, "big.vrm", _vrm1())
    with pytest.raises(VrmValidationError) as excinfo:
        validate_vrm(path, max_bytes=10)
    assert excinfo.value.code == "too_large"


def test_validator_accepts_vrm1_and_legacy_vrm0(tmp_path: Path) -> None:
    vrm1 = _write(tmp_path, "one.vrm", _vrm1("Model One"))
    info1 = validate_vrm(vrm1)
    assert info1.vrm_version == "1"
    assert info1.title == "Model One"
    assert info1.sha1 == sha1_file(vrm1)

    legacy = _write(
        tmp_path,
        "zero.vrm",
        _glb(
            {
                "asset": {"version": "2.0"},
                "extensions": {"VRM": {"meta": {"title": "Legacy"}}},
            }
        ),
    )
    info0 = validate_vrm(legacy)
    assert info0.vrm_version == "0"
    assert info0.title == "Legacy"


def test_import_copies_under_sha1_and_keeps_existing_profile(tmp_path: Path) -> None:
    source = _write(tmp_path, "source.vrm", _vrm1())
    library = tmp_path / "characters" / "vrm"
    imported = import_vrm(source, library)

    assert imported.first_import is True
    assert imported.model_path == library / f"{imported.file.sha1}.vrm"
    assert imported.model_path.read_bytes() == source.read_bytes()
    assert imported.profile_path.name == f"{imported.file.sha1}.profile.json"
    profile = load_profile(imported.profile_path)
    assert profile["sha1"] == imported.file.sha1
    assert profile["source_name"] == "source.vrm"
    assert profile["title"] == "MIMI2"
    assert profile["vrm_version"] == "1"

    profile["calibration"] = {"head_y": 1.7, "hips_y": 0.95}
    save_profile(imported.profile_path, profile)
    again = import_vrm(source, library)
    assert again.first_import is False
    assert load_profile(again.profile_path)["calibration"] == {
        "head_y": 1.7,
        "hips_y": 0.95,
    }


def test_profile_round_trip_and_missing_profile(tmp_path: Path) -> None:
    path = tmp_path / "model.profile.json"
    profile = {
        "version": 1,
        "sha1": "a" * 40,
        "calibration": {
            "height": 1.84,
            "head_y": 1.65,
            "hips_y": 0.95,
            "framing": {"top": 1.75, "bottom": -0.1},
        },
        "license": {
            "author": "BORI",
            "creditNotation": "required",
            "violent": False,
            "sexual": True,
        },
        "license_shown": True,
    }
    save_profile(path, profile)
    assert load_profile(path) == profile
    assert load_profile(tmp_path / "absent.json") == {}


def test_format_license_includes_all_required_fields() -> None:
    text = format_license(
        {
            "author": "BORI",
            "commercialUsage": "personalNonProfit",
            "avatarPermission": "onlySeparatelyLicensedPerson",
            "allowRedistribution": False,
            "modification": "prohibited",
            "creditNotation": "required",
            "violent": False,
            "sexual": True,
            "licenseUrl": "https://vrm.dev/licenses/1.0/",
        },
        title="MIMI2",
    )
    assert "Author: BORI" in text
    assert "Allowed uses: personalNonProfit" in text
    assert "Redistribution: not allowed" in text
    assert "Credit: required" in text
    assert "Violent content: not allowed" in text
    assert "sexual content: allowed" in text
    assert "https://vrm.dev/licenses/1.0/" in text


def test_recent_models_dedupe_and_cap(tmp_path: Path) -> None:
    state = tmp_path / "state" / "vrm_recent.json"
    one = tmp_path / "one.vrm"
    two = tmp_path / "two.vrm"
    one.write_bytes(b"x")
    two.write_bytes(b"y")

    remember_recent_model(state, one)
    remember_recent_model(state, two)
    remember_recent_model(state, one)
    assert load_recent_models(state) == [str(one.resolve()), str(two.resolve())]

    for index in range(12):
        path = tmp_path / f"model{index}.vrm"
        path.write_bytes(b"z")
        remember_recent_model(state, path, max_items=3)
    assert len(load_recent_models(state)) == 3
