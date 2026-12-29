"""Step 18a: the settings schema is the single source of truth.

These tests pin the promises the control panel relies on:

* ids, groups and storage locations are unique;
* every non-button setting resolves to a real key or a valid default in the
  checked-in configs;
* slider ranges and select defaults are valid;
* every description is present and non-empty.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from avatar.config import load_avatar_config  # noqa: E402
from core.settings import (  # noqa: E402
    SettingsError,
    coerce_value,
    iter_settings,
    load_schema,
    read_secret_status,
    read_setting_value,
    schema_default,
    setting_storage_key,
)


def _keys(data, dotted: str) -> bool:
    node = data
    for part in str(dotted).split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def _personality_path() -> Path:
    local = ROOT / "config" / "personality.local.json"
    return local if local.is_file() else ROOT / "config" / "personality.json"


def _read(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def test_schema_ids_groups_and_descriptions_are_unique():
    schema = load_schema()
    group_ids = [group["id"] for group in schema["groups"]]
    setting_ids = [setting["id"] for setting in schema["settings"]]

    assert len(group_ids) == len(set(group_ids))
    assert len(setting_ids) == len(set(setting_ids))
    assert len(group_ids) == 10
    assert all(setting["group"] in group_ids for setting in schema["settings"])
    assert all(setting["label"].strip() for setting in schema["settings"])
    assert all(setting["description"].strip() for setting in schema["settings"])
    assert all(
        setting["apply"] in ("live", "restart") for setting in schema["settings"]
    )


def test_home_quick_references_real_settings():
    schema = load_schema()
    by_id = {setting["id"]: setting for setting in schema["settings"]}
    for setting_id in schema.get("home_quick") or ():
        assert setting_id in by_id, setting_id
        assert by_id[setting_id]["type"] in ("toggle", "slider", "select")


def test_non_button_settings_resolve_to_real_config_keys_or_defaults():
    schema = load_schema()
    avatar = load_avatar_config(ROOT / "config")
    personality = _read(_personality_path())
    state = _read(ROOT / "state" / "pet_state.json")

    for setting in iter_settings(schema):
        if setting["type"] == "button":
            continue
        storage = setting["storage"]
        kind = storage["kind"]
        if kind == "action":
            continue

        assert read_setting_value(ROOT, setting) is not None, setting["id"]

        if kind == "avatar":
            assert _keys(avatar, storage["path"]), (
                f"{setting['id']} points at missing avatar key {storage['path']!r}"
            )
        elif kind == "personality":
            assert _keys(personality, storage["path"]) or setting.get("default") is not None, (
                f"{setting['id']} has neither a real personality key nor a default"
            )
        elif kind == "state":
            assert _keys(state, storage["path"]) or setting.get("default") is not None
        elif kind == "json":
            assert setting.get("default") is not None
        elif kind == "env":
            assert storage["key"].strip()
            assert isinstance(read_setting_value(ROOT, setting), str)
        elif kind == "none":
            assert setting.get("default") is not None
        else:  # pragma: no cover - validate_schema owns this
            pytest.fail(f"unexpected storage kind {kind!r}")


def test_storage_locations_do_not_collide():
    schema = load_schema()
    seen: dict[tuple[str, str, str], str] = {}
    for setting in iter_settings(schema):
        kind = setting["storage"]["kind"]
        if kind in ("none", "action"):
            continue
        key = setting_storage_key(setting)
        assert key not in seen, f"{setting['id']} shares storage with {seen[key]}"
        seen[key] = setting["id"]


def test_slider_ranges_and_select_defaults_are_valid():
    schema = load_schema()
    for setting in iter_settings(schema):
        stype = setting["type"]
        if stype == "slider":
            low = float(setting["min"])
            high = float(setting["max"])
            step = float(setting["step"])
            default = float(schema_default(setting))
            assert low < high and step > 0
            assert low <= default <= high
            if setting.get("integer"):
                assert all(
                    value == int(value)
                    for value in (low, high, step, default)
                )
            assert coerce_value(setting, default) == default
        elif stype == "select":
            default = schema_default(setting)
            if setting.get("options_source"):
                assert default is not None
            else:
                values = [str(option["value"]) for option in setting["options"]]
                assert str(default) in values
            assert coerce_value(setting, default) == default
        elif stype in ("text", "secret"):
            default = schema_default(setting)
            assert isinstance(default, str)
        elif stype == "color":
            default = schema_default(setting)
            assert isinstance(default, str)
            assert default.startswith("#") and len(default) == 7
            assert coerce_value(setting, default.upper()) == default
            with pytest.raises(SettingsError):
                coerce_value(setting, "red")


def test_secret_status_never_returns_the_secret():
    schema = load_schema()
    for setting in iter_settings(schema):
        if setting["type"] != "secret":
            continue
        status = read_secret_status(ROOT, setting)
        assert set(status) == {"is_set", "masked", "length"}
        if status["is_set"]:
            assert "set (" in status["masked"]
            assert len(status["masked"]) < 64


def test_legacy_sfx_has_no_settings_entry():
    schema = load_schema()
    for setting in iter_settings(schema):
        assert "sfx" not in setting["id"].lower()
        assert "sfx" not in setting["group"].lower()
        assert "sfx" not in setting["label"].lower()
    for group in schema["groups"]:
        assert "sfx" not in group["id"].lower()
        assert "sfx" not in group["label"].lower()
