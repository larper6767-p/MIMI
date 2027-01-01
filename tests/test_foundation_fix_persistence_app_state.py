"""Foundation fix 5: pet_state.json loads/saves report failures.

Uses the offscreen Qt harness from test_headless.  A corrupt state file is
quarantined and a failed save warns + notifies once instead of looking like a
fresh install with no settings.
"""
import json
import logging
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.gui

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import test_headless as TH                    # performs stubbing + app import
APP = TH.APP
use_offscreen_sprite = TH.use_offscreen_sprite


def test_corrupt_pet_state_is_backed_up_and_notified_once(
        tmp_path, monkeypatch, caplog):
    state = tmp_path / "pet_state.json"
    monkeypatch.setattr(APP, "STATE_FILE", state)

    pet = APP.Pet(on_click=lambda: None)
    notices = []
    pet._notify_user = notices.append
    state.write_text("{ not json", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="app"):
        assert pet._read_pet_state() == {}
        assert pet._read_pet_state() == {}

    backups = list(tmp_path.glob("pet_state.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{ not json"
    assert len(notices) == 1
    assert "corrupt" in notices[0].lower()
    pet.close()


def test_pet_state_save_failure_warns_and_notifies_once(
        tmp_path, monkeypatch, caplog):
    import core.atomic as atomic

    state = tmp_path / "pet_state.json"
    monkeypatch.setattr(APP, "STATE_FILE", state)
    pet = APP.Pet(on_click=lambda: None)
    notices = []
    pet._notify_user = notices.append

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(atomic, "atomic_write_json", boom)
    with caplog.at_level(logging.WARNING, logger="app"):
        assert pet.save_position() is False
        assert pet.save_position() is False

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING
                and "pet state" in r.getMessage()]
    assert len(warnings) == 1
    assert "disk full" in warnings[0].getMessage()
    assert len(notices) == 1
    pet.close()


def test_save_position_preserves_other_persisted_settings(tmp_path, monkeypatch):
    state = tmp_path / "pet_state.json"
    monkeypatch.setattr(APP, "STATE_FILE", state)
    state.write_text(
        json.dumps(
            {
                "volume": 0.42,
                "muted": True,
                "vrm_perf": True,
                "turntable": True,
                "auto_blink": False,
            }
        ),
        encoding="utf-8",
    )

    pet = APP.Pet(on_click=lambda: None)
    assert pet.save_position() is True
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["volume"] == 0.42
    assert saved["muted"] is True
    assert saved["vrm_perf"] is True
    assert saved["turntable"] is True
    assert saved["auto_blink"] is False
    assert "face_size" in saved
    pet.close()


def test_reload_vrm_lighting_reads_config_and_forwards_clamped_rig(
        tmp_path, monkeypatch):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    payload = json.loads(
        (Path(__file__).resolve().parents[1] / "config" / "avatar.example.json")
        .read_text(encoding="utf-8")
    )
    payload["vrm"]["lighting"].update(
        {"intensity": 0.55, "color": "#FFCCAA", "horizontal_angle": 400.0}
    )
    (config_dir / "avatar.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(APP, "CONFIG_DIR", config_dir)

    received = []

    class Face:
        def set_lighting(self, lighting):
            received.append(lighting)

    class StubPet:
        reload_vrm_lighting = APP.Pet.reload_vrm_lighting
        set_vrm_lighting = APP.Pet.set_vrm_lighting

        def __init__(self):
            self.face = Face()

    pet = StubPet()
    pet.reload_vrm_lighting()

    assert len(received) == 1
    lighting = received[0]
    assert lighting.intensity == 0.55
    assert lighting.color == "#ffccaa"
    assert lighting.horizontal_angle == 180.0
    assert lighting.ambient_intensity == 0.4
