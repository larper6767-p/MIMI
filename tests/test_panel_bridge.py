"""Step 18a: unit tests for the pure-Python panel bridge."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.settings import SettingsError  # noqa: E402
from gui.panel_bridge import PanelBridge  # noqa: E402


def _minimal_status() -> dict:
    return {
        "cards": [
            {"id": "voice", "label": "Voice", "value": "configured", "status": "ok"},
        ],
        "doctor": [],
        "memory": {"facts": 2, "summaries": 1, "episodes": 1, "closeness": 12},
        "brain": {"status": "ok", "provider": "Test"},
        "app": {
            "renderer": "vrm",
            "fps": 30,
            "model": {"title": "Test", "licence": {}, "calibration": {}, "expression_tags": {}},
            "version": "test",
            "python": "3",
        },
        "licence": {},
        "calibration": {},
        "expression_tags": {},
    }


def _make_root(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "state").mkdir()
    shutil.copy2(
        ROOT / "config" / "avatar.example.json",
        tmp_path / "config" / "avatar.json",
    )
    personality = {
        "name": "Test",
        "voice_id": "seedvoice",
        "tts_model": "s2.1-pro-free",
        "voice_speed": 1.0,
        "summarize_after": 20,
        "proactive_enabled": True,
        "proactive_idle_minutes": 10,
        "proactive_generate": True,
        "proactive_min_interval_minutes": 20,
        "proactive_daily_cap": 20,
        "proactive_quiet_start_hour": 23,
        "proactive_quiet_end_hour": 8,
        "proactive_dnd": False,
        "auto_extract_facts": True,
        "max_memory_facts": 50,
    }
    (tmp_path / "config" / "personality.json").write_text(
        json.dumps(personality), encoding="utf-8"
    )
    state = {
        "face_size": 400,
        "volume": 0.7,
        "muted": False,
        "liveliness": 0.7,
        "behavior_director": True,
        "idle_enabled": True,
    }
    (tmp_path / "state" / "pet_state.json").write_text(
        json.dumps(state), encoding="utf-8"
    )
    return tmp_path


def _bridge(tmp_path: Path):
    root = _make_root(tmp_path)
    seen: dict[str, object] = {}
    calls: list[str] = []
    callbacks = {
        "behaviour.liveliness": lambda v: seen.__setitem__("liveliness", v),
        "avatar.fps": lambda v: seen.__setitem__("fps", v),
        "voice.voice_id": lambda v: seen.__setitem__("voice_id", v),
        "avatar.view_preset": lambda v: seen.__setitem__("view_preset", v),
        "avatar.show_performance": lambda v: seen.__setitem__("show_performance", v),
        "avatar.lighting.intensity": lambda v: seen.__setitem__("lighting_intensity", v),
        "avatar.lighting.color": lambda v: seen.__setitem__("lighting_color", v),
        "avatar.renderer": lambda v: calls.append("renderer"),
    }
    actions = {
        "demo.action": lambda payload: {
            "message": "action done",
            "echo": dict(payload),
        }
    }
    bridge = PanelBridge(
        root,
        callbacks=callbacks,
        actions=actions,
        status_provider=_minimal_status,
    )
    return bridge, seen, calls, root


def _public(bridge: PanelBridge, setting_id: str) -> dict:
    return next(
        item for item in bridge.state()["settings"] if item["id"] == setting_id
    )


def test_state_lists_every_setting_and_keeps_secrets_blank(tmp_path, monkeypatch):
    monkeypatch.delenv("FISH_VOICE_ID", raising=False)
    bridge, _seen, _calls, _root = _bridge(tmp_path)

    state = bridge.state()

    assert len(state["settings"]) == 85
    assert [group["id"] for group in state["groups"]][:4] == [
        "home", "avatar", "lighting", "face"
    ]
    assert state["home_quick"]
    secret = _public(bridge, "voice.voice_id")
    assert secret["type"] == "secret"
    assert secret["value"] == ""
    assert secret["is_set"] is False
    assert secret["masked"] == "not set"


def test_apply_persists_and_calls_the_live_setter(tmp_path):
    bridge, seen, _calls, root = _bridge(tmp_path)

    result = bridge.apply("behaviour.liveliness", 0.3)

    assert result["ok"] is True
    assert result["applied"] is True
    assert result["needs_restart"] is False
    assert seen["liveliness"] == 0.3
    state = json.loads((root / "state" / "pet_state.json").read_text(encoding="utf-8"))
    assert state["liveliness"] == 0.3
    assert bridge.state()["can_undo"] is True


def test_select_values_with_value_type_int_stay_numeric(tmp_path):
    bridge, seen, _calls, root = _bridge(tmp_path)

    bridge.apply("avatar.fps", "60")

    assert seen["fps"] == 60
    config = json.loads((root / "config" / "avatar.json").read_text(encoding="utf-8"))
    assert config["common"]["fps"] == 60


def test_restart_settings_are_saved_without_calling_live_setters(tmp_path):
    bridge, _seen, calls, root = _bridge(tmp_path)

    result = bridge.apply("avatar.renderer", "sprite")

    assert result["needs_restart"] is True
    assert result["applied"] is False
    assert calls == []
    assert _public(bridge, "avatar.renderer")["needs_restart"] is True
    config = json.loads((root / "config" / "avatar.json").read_text(encoding="utf-8"))
    assert config["renderer"] == "sprite"

    assert bridge.apply("avatar.renderer", "sprite")["needs_restart"]
    assert not bridge.undo()["needs_restart"]
    assert _public(bridge, "avatar.renderer")["needs_restart"] is False
    bridge.apply("avatar.renderer", "sprite")
    assert not bridge.apply("avatar.renderer", "vrm")["needs_restart"]
    assert _public(bridge, "avatar.renderer")["needs_restart"] is False
    bridge.undo()
    assert _public(bridge, "avatar.renderer")["needs_restart"] is True
    assert calls == []


def test_secret_is_written_to_env_and_never_echoed(tmp_path):
    bridge, seen, _calls, root = _bridge(tmp_path)

    result = bridge.apply("voice.voice_id", "abc123")

    assert result["value"] == ""
    assert seen["voice_id"] == "abc123"
    assert "FISH_VOICE_ID=abc123" in (root / ".env").read_text(encoding="utf-8")
    public = _public(bridge, "voice.voice_id")
    assert public["value"] == ""
    assert public["is_set"] is True
    assert "set (" in public["masked"]
    assert "abc123" not in json.dumps(bridge.state())


def test_reset_and_undo_restore_values_and_secrets(tmp_path):
    bridge, seen, _calls, root = _bridge(tmp_path)

    bridge.apply("behaviour.liveliness", 0.2)
    bridge.apply("behaviour.liveliness", 0.4)
    bridge.undo()
    assert seen["liveliness"] == 0.2

    bridge.reset("behaviour.liveliness")
    assert seen["liveliness"] == 0.7

    bridge.apply("voice.voice_id", "secret-one")
    bridge.reset("voice.voice_id")
    assert seen["voice_id"] == ""
    assert _public(bridge, "voice.voice_id")["is_set"] is False
    assert "FISH_VOICE_ID=\n" in (root / ".env").read_text(encoding="utf-8")

    bridge.undo()
    assert seen["voice_id"] == "secret-one"
    assert _public(bridge, "voice.voice_id")["is_set"] is True


def test_failed_undo_can_be_retried(tmp_path, monkeypatch):
    bridge, seen, _, _root = _bridge(tmp_path)
    bridge.apply("behaviour.liveliness", 0.2)
    with monkeypatch.context() as patch:
        def fail_write(*args):
            raise OSError("File is locked")

        patch.setattr("gui.panel_bridge.write_setting_value", fail_write)
        with pytest.raises(OSError, match="locked"):
            bridge.undo()

    assert bridge.state()["can_undo"]
    bridge.undo()
    assert seen["liveliness"] == 0.7
    assert not bridge.state()["can_undo"]


def test_per_tab_reset_is_a_single_undo_step(tmp_path):
    bridge, seen, _calls, root = _bridge(tmp_path)
    bridge.apply("behaviour.liveliness", 0.2)

    result = bridge.reset_group("behaviour")

    assert "behaviour.liveliness" in result["changed"]
    assert seen["liveliness"] == 0.7
    state = json.loads((root / "state" / "pet_state.json").read_text(encoding="utf-8"))
    assert state["liveliness"] == 0.7

    bridge.undo()
    assert seen["liveliness"] == 0.2
    state = json.loads((root / "state" / "pet_state.json").read_text(encoding="utf-8"))
    assert state["liveliness"] == 0.2


def test_none_storage_applies_without_persisting(tmp_path):
    bridge, seen, _calls, _root = _bridge(tmp_path)

    bridge.apply("avatar.view_preset", "face")

    assert seen["view_preset"] == "face"
    assert _public(bridge, "avatar.view_preset")["value"] == "full_body"


def test_view_and_studio_controls_are_registered(tmp_path):
    bridge, seen, _calls, root = _bridge(tmp_path)
    settings = {item["id"]: item for item in bridge.state()["settings"]}

    view_actions = [
        "avatar.view_front",
        "avatar.view_left",
        "avatar.view_back",
        "avatar.view_right",
        "avatar.reset_view",
    ]
    for setting_id in view_actions:
        assert settings[setting_id]["type"] == "button"
        assert settings[setting_id]["group"] == "avatar"
        assert settings[setting_id]["storage"] == "action"

    for setting_id in ("studio.open_studio", "studio.open_photo_booth"):
        assert settings[setting_id]["type"] == "button"
        assert settings[setting_id]["group"] == "studio"
        assert settings[setting_id]["storage"] == "action"

    result = bridge.apply("avatar.show_performance", True)
    assert result["applied"] is True
    assert seen["show_performance"] is True
    state = json.loads((root / "state" / "pet_state.json").read_text(encoding="utf-8"))
    assert state["vrm_perf"] is True
    assert _public(bridge, "avatar.show_performance")["value"] is True


def test_lighting_settings_apply_live_and_persist_as_a_rig(tmp_path):
    bridge, seen, _calls, root = _bridge(tmp_path)
    settings = {item["id"]: item for item in bridge.state()["settings"]}

    for setting_id in (
        "avatar.lighting.horizontal_angle",
        "avatar.lighting.vertical_angle",
        "avatar.lighting.intensity",
        "avatar.lighting.color",
        "avatar.lighting.ambient_intensity",
        "avatar.lighting.fill_intensity",
        "avatar.lighting.rim_intensity",
    ):
        assert settings[setting_id]["group"] == "lighting"
        assert settings[setting_id]["storage"] == "avatar"

    assert settings["avatar.lighting.color"]["type"] == "color"
    assert bridge.apply("avatar.lighting.intensity", 0.65)["applied"] is True
    assert seen["lighting_intensity"] == 0.65
    assert bridge.apply("avatar.lighting.color", "#FFCCAA")["applied"] is True
    assert seen["lighting_color"] == "#ffccaa"

    config = json.loads((root / "config" / "avatar.json").read_text(encoding="utf-8"))
    lighting = config["vrm"]["lighting"]
    assert lighting["intensity"] == 0.65
    assert lighting["color"] == "#ffccaa"
    assert lighting["horizontal_angle"] == -32.0
    assert _public(bridge, "avatar.lighting.color")["value"] == "#ffccaa"

    with pytest.raises(SettingsError):
        bridge.apply("avatar.lighting.color", "red")

    result = bridge.reset_group("lighting")
    assert "avatar.lighting.intensity" in result["changed"]
    config = json.loads((root / "config" / "avatar.json").read_text(encoding="utf-8"))
    assert config["vrm"]["lighting"]["intensity"] == 1.15
    assert config["vrm"]["lighting"]["color"] == "#ffffff"


def test_invalid_values_are_rejected_before_any_write(tmp_path):
    bridge, seen, _calls, root = _bridge(tmp_path)
    before = (root / "state" / "pet_state.json").read_text(encoding="utf-8")

    with pytest.raises(SettingsError):
        bridge.apply("avatar.size", 10)

    assert seen == {}
    assert (root / "state" / "pet_state.json").read_text(encoding="utf-8") == before


def test_actions_receive_payloads_and_unknown_actions_fail(tmp_path):
    bridge, _seen, _calls, _root = _bridge(tmp_path)

    result = bridge.run_action("demo.action", {"value": 7})

    assert result["ok"] is True
    assert result["message"] == "action done"
    assert result["echo"] == {"value": 7}
    with pytest.raises(SettingsError):
        bridge.run_action("demo.missing")


def test_default_status_masks_the_real_voice_id():
    personality_path = ROOT / "config" / "personality.json"
    try:
        voice_id = str(json.loads(personality_path.read_text(encoding="utf-8")).get("voice_id") or "")
    except Exception:
        voice_id = ""
    if not voice_id:
        pytest.skip("no local voice id to mask")

    status = PanelBridge(ROOT).status()
    encoded = json.dumps(status)
    assert voice_id not in encoded
