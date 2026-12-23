"""Foundation fix 5: pet_state.json loads/saves report failures.

Uses the offscreen Qt harness from test_headless.  A corrupt state file is
quarantined and a failed save warns + notifies once instead of looking like a
fresh install with no settings.
"""
import logging
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.gui

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import test_headless as TH                    # performs stubbing + app import
APP = TH.APP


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
