"""Single-source settings registry and safe persistence (Step 18a).

``config/settings_schema.json`` lists every user-facing setting once.  The
control panel is generated from it, the bridge resolves values through it, and
this module owns the validation and the atomic writers for every storage kind:

* ``avatar``      - ``config/avatar.json`` (via the existing avatar writer)
* ``personality`` - ``config/personality.json`` (or ``personality.local.json``)
* ``state``       - ``state/pet_state.json`` runtime overrides
* ``json``        - another small config file (e.g. ``config/mood_delivery.json``)
* ``env``         - ``.env`` secrets/text (never echoed back by the panel)
* ``none``        - live previews that are not persisted
* ``action``      - a button with no stored value

The module is pure standard-library plus the project's avatar config reader; it
never imports Qt, so the schema and bridge can be tested headlessly.
"""

from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from core.atomic import atomic_write_json, atomic_write_text

from avatar.config import (
    avatar_config_path,
    load_avatar_config,
    write_avatar_config,
)

__all__ = [
    "DEFAULT_SCHEMA_PATH",
    "SETTING_TYPES",
    "STORAGE_KINDS",
    "SettingsError",
    "SettingsSchemaError",
    "load_schema",
    "validate_schema",
    "iter_settings",
    "find_setting",
    "schema_default",
    "coerce_value",
    "read_setting_value",
    "read_secret_status",
    "write_setting_value",
    "load_env_file",
    "write_env_value",
    "setting_storage_key",
]

DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parents[2] / "config" / "settings_schema.json"

SETTING_TYPES = (
    "toggle",
    "slider",
    "select",
    "text",
    "secret",
    "color",
    "button",
)
STORAGE_KINDS = (
    "avatar",
    "personality",
    "state",
    "json",
    "env",
    "none",
    "action",
)
_APPLY_MODES = ("live", "restart")
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _normalize_hex_color(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("must be a hex color string")
    text = value.strip()
    if not _HEX_COLOR_RE.fullmatch(text):
        raise ValueError("must be a #rgb or #rrggbb color")
    if len(text) == 4:
        text = "#" + "".join(ch * 2 for ch in text[1:])
    return text.lower()


class SettingsError(Exception):
    """A setting value or storage request cannot be honoured."""


class SettingsSchemaError(SettingsError):
    """``settings_schema.json`` does not match the documented shape."""


# ── schema loading and validation ────────────────────────────────────────────


def _read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_schema(path: str | Path | None = None) -> dict[str, Any]:
    """Load and validate the settings schema (raises on any error)."""
    schema_path = Path(path) if path is not None else DEFAULT_SCHEMA_PATH
    try:
        raw = _read_json(schema_path)
    except FileNotFoundError as exc:
        raise SettingsSchemaError(f"settings schema missing: {schema_path}") from exc
    except (OSError, ValueError) as exc:
        raise SettingsSchemaError(f"settings schema is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise SettingsSchemaError("settings schema must be a JSON object")
    validate_schema(raw)
    return raw


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_schema(schema: Mapping[str, Any]) -> None:
    """Validate the registry shape and cross-references.

    Raises :class:`SettingsSchemaError` with a human-readable message.  The
    checks are intentionally strict: the panel and the tests both rely on ids,
    groups, defaults, and storage paths being unambiguous.
    """
    groups = schema.get("groups")
    if not isinstance(groups, list) or not groups:
        raise SettingsSchemaError("schema.groups must be a non-empty list")
    group_ids: set[str] = set()
    for group in groups:
        if not isinstance(group, Mapping):
            raise SettingsSchemaError("every group must be an object")
        gid = str(group.get("id") or "").strip()
        label = str(group.get("label") or "").strip()
        if not gid:
            raise SettingsSchemaError("every group needs an id")
        if gid in group_ids:
            raise SettingsSchemaError(f"duplicate group id {gid!r}")
        if not label:
            raise SettingsSchemaError(f"group {gid!r} needs a label")
        group_ids.add(gid)

    settings = schema.get("settings")
    if not isinstance(settings, list) or not settings:
        raise SettingsSchemaError("schema.settings must be a non-empty list")

    ids: set[str] = set()
    paths: set[tuple[str, str, str]] = set()
    for setting in settings:
        if not isinstance(setting, Mapping):
            raise SettingsSchemaError("every setting must be an object")
        sid = str(setting.get("id") or "").strip()
        if not sid:
            raise SettingsSchemaError("every setting needs an id")
        if sid in ids:
            raise SettingsSchemaError(f"duplicate setting id {sid!r}")
        ids.add(sid)
        if not str(setting.get("label") or "").strip():
            raise SettingsSchemaError(f"setting {sid!r} needs a label")
        if not str(setting.get("description") or "").strip():
            raise SettingsSchemaError(f"setting {sid!r} needs a description")
        if str(setting.get("group") or "") not in group_ids:
            raise SettingsSchemaError(
                f"setting {sid!r} points at unknown group {setting.get('group')!r}"
            )
        stype = str(setting.get("type") or "")
        if stype not in SETTING_TYPES:
            raise SettingsSchemaError(f"setting {sid!r} has unknown type {stype!r}")
        apply_mode = str(setting.get("apply") or "live")
        if apply_mode not in _APPLY_MODES:
            raise SettingsSchemaError(
                f"setting {sid!r} has unknown apply mode {apply_mode!r}"
            )
        if not isinstance(setting.get("advanced", False), bool):
            raise SettingsSchemaError(f"setting {sid!r} advanced must be a boolean")

        storage = setting.get("storage")
        if not isinstance(storage, Mapping):
            raise SettingsSchemaError(f"setting {sid!r} has no storage block")
        kind = str(storage.get("kind") or "")
        if kind not in STORAGE_KINDS:
            raise SettingsSchemaError(
                f"setting {sid!r} has unknown storage kind {kind!r}"
            )
        if kind in ("avatar", "personality", "state", "json"):
            dotted = str(storage.get("path") or "").strip()
            if not dotted:
                raise SettingsSchemaError(
                    f"setting {sid!r} ({kind}) needs a dotted storage path"
                )
            if kind == "json" and not str(storage.get("file") or "").strip():
                raise SettingsSchemaError(
                    f"setting {sid!r} (json) needs a storage file"
                )
        if kind == "env" and not str(storage.get("key") or "").strip():
            raise SettingsSchemaError(f"setting {sid!r} (env) needs a key")
        if kind not in ("none", "action"):
            key = setting_storage_key(setting)
            if key in paths:
                raise SettingsSchemaError(
                    f"setting {sid!r} duplicates storage {key!r}"
                )
            paths.add(key)

        default = setting.get("default")
        if stype == "toggle":
            if not isinstance(default, bool):
                raise SettingsSchemaError(f"setting {sid!r} toggle default must be bool")
        elif stype == "slider":
            if not _is_number(default):
                raise SettingsSchemaError(f"setting {sid!r} slider default must be numeric")
            low = setting.get("min")
            high = setting.get("max")
            step = setting.get("step")
            if not _is_number(low) or not _is_number(high):
                raise SettingsSchemaError(f"setting {sid!r} slider needs min/max")
            if float(low) >= float(high):
                raise SettingsSchemaError(f"setting {sid!r} slider min must be < max")
            if not _is_number(step) or float(step) <= 0:
                raise SettingsSchemaError(f"setting {sid!r} slider needs a positive step")
            if not (float(low) <= float(default) <= float(high)):
                raise SettingsSchemaError(f"setting {sid!r} default is outside its range")
            if bool(setting.get("integer", False)):
                for value in (default, low, high, step):
                    if int(value) != float(value):
                        raise SettingsSchemaError(
                            f"setting {sid!r} is integer but has fractional bounds"
                        )
        elif stype == "select":
            if setting.get("options_source"):
                pass  # resolved at runtime by the bridge
            else:
                options = setting.get("options")
                if not isinstance(options, list) or not options:
                    raise SettingsSchemaError(
                        f"setting {sid!r} select needs options or options_source"
                    )
                values = [str(option.get("value")) for option in options if isinstance(option, Mapping)]
                if len(values) != len(options):
                    raise SettingsSchemaError(f"setting {sid!r} has a malformed option")
                if str(default) not in values:
                    raise SettingsSchemaError(
                        f"setting {sid!r} default {default!r} is not one of its options"
                    )
        elif stype in ("text", "secret", "button"):
            if default is not None and not isinstance(default, (str, int, float)):
                raise SettingsSchemaError(
                    f"setting {sid!r} default must be text-like"
                )
            if stype in ("text", "secret") and setting.get("pattern"):
                try:
                    re.compile(str(setting["pattern"]))
                except re.error as exc:
                    raise SettingsSchemaError(
                        f"setting {sid!r} has an invalid regex: {exc}"
                    ) from exc
        elif stype == "color":
            try:
                _normalize_hex_color(default)
            except ValueError as exc:
                raise SettingsSchemaError(
                    f"setting {sid!r} color default must be #rgb or #rrggbb"
                ) from exc

    home_quick = schema.get("home_quick")
    if home_quick is not None:
        if not isinstance(home_quick, list):
            raise SettingsSchemaError("home_quick must be a list of setting ids")
        for sid in home_quick:
            if sid not in ids:
                raise SettingsSchemaError(f"home_quick references unknown setting {sid!r}")


def iter_settings(schema: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    return schema.get("settings") or ()


def find_setting(schema: Mapping[str, Any], setting_id: str) -> Mapping[str, Any]:
    for setting in iter_settings(schema):
        if setting.get("id") == setting_id:
            return setting
    raise SettingsError(f"unknown setting {setting_id!r}")


def setting_storage_key(setting: Mapping[str, Any]) -> tuple[str, str, str]:
    """A comparable ``(kind, file, path-or-key)`` tuple for duplicate checks."""
    storage = setting.get("storage") or {}
    kind = str(storage.get("kind") or "")
    if kind == "env":
        return kind, str(storage.get("key") or ""), ""
    if kind == "json":
        return kind, str(storage.get("file") or ""), str(storage.get("path") or "")
    return kind, "", str(storage.get("path") or "")


def schema_default(setting: Mapping[str, Any]) -> Any:
    """Return the schema default coerced to the setting's type."""
    if setting.get("type") == "button":
        return None
    return coerce_value(setting, setting.get("default"))


# ── value validation ─────────────────────────────────────────────────────────


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    raise SettingsError(f"{value!r} is not a boolean")


def coerce_value(setting: Mapping[str, Any], value: Any) -> Any:
    """Validate/coerce *value* for *setting*, raising :class:`SettingsError`."""
    stype = str(setting.get("type") or "")
    sid = setting.get("id")
    if stype == "button":
        raise SettingsError(f"{sid!r} is a button, not a value")
    if stype == "toggle":
        return _coerce_bool(value)
    if stype == "slider":
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise SettingsError(f"{sid!r} needs a number") from exc
        low = float(setting["min"])
        high = float(setting["max"])
        if not (low <= number <= high):
            raise SettingsError(f"{sid!r} must be between {low:g} and {high:g}")
        if bool(setting.get("integer", False)):
            rounded = int(round(number))
            if abs(rounded - number) > 1e-6:
                raise SettingsError(f"{sid!r} needs a whole number")
            return rounded
        return number
    if stype == "select":
        text = str(value)
        options = setting.get("options")
        if isinstance(options, list) and options and not setting.get("options_source"):
            values = {str(option.get("value")) for option in options if isinstance(option, Mapping)}
            if text not in values:
                raise SettingsError(f"{sid!r} is not one of its options")
        if str(setting.get("value_type") or "") == "int":
            try:
                return int(text)
            except (TypeError, ValueError) as exc:
                raise SettingsError(f"{sid!r} needs a whole number") from exc
        return text
    if stype in ("text", "secret"):
        text = "" if value is None else str(value)
        if setting.get("required") and not text.strip():
            raise SettingsError(f"{sid!r} cannot be empty")
        pattern = setting.get("pattern")
        if pattern and text and not re.fullmatch(str(pattern), text):
            hint = str(setting.get("pattern_hint") or "the expected format")
            raise SettingsError(f"{sid!r} must match {hint}")
        return text
    if stype == "color":
        try:
            return _normalize_hex_color(value)
        except ValueError as exc:
            raise SettingsError(f"{sid!r} must be a #rrggbb color") from exc
    raise SettingsError(f"unsupported setting type {stype!r}")


# ── storage helpers ──────────────────────────────────────────────────────────


def _get_path(data: Mapping[str, Any], dotted: str) -> Any:
    node: Any = data
    for part in str(dotted).split("."):
        if not isinstance(node, Mapping) or part not in node:
            return None
        node = node[part]
    return node


def _set_path(data: dict[str, Any], dotted: str, value: Any) -> None:
    parts = str(dotted).split(".")
    node = data
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def _config_dir(root: Path) -> Path:
    return Path(root) / "config"


def _state_dir(root: Path) -> Path:
    return Path(root) / "state"


def _personality_path(root: Path) -> Path:
    config = _config_dir(root)
    local = config / "personality.local.json"
    return local if local.is_file() else config / "personality.json"


def _json_path(root: Path, storage: Mapping[str, Any]) -> Path:
    relative = str(storage.get("file") or "")
    path = Path(relative)
    return path if path.is_absolute() else Path(root) / path


def _read_json_or_object(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_env_file(path: str | Path) -> dict[str, str]:
    """Parse a simple ``KEY=value`` .env file (comments and blanks ignored)."""
    values: dict[str, str] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values


def write_env_value(path: str | Path, key: str, value: str) -> Path:
    """Set/clear one key in a .env file, preserving comments and other keys."""
    env_path = Path(path)
    key = str(key).strip()
    if not key:
        raise SettingsError("env key cannot be empty")
    new_line = f"{key}={value}\n"
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        lines = []
    out: list[str] = []
    replaced = False
    matcher = re.compile(rf"^\s*(?:export\s+)?{re.escape(key)}\s*=")
    for line in lines:
        if matcher.match(line):
            if not replaced:
                out.append(new_line)
                replaced = True
            continue
        out.append(line)
    if not replaced:
        if out and not out[-1].endswith(("\n", "\r")):
            out[-1] += "\n"
        out.append(new_line)
    atomic_write_text(env_path, "".join(out))
    return env_path


def _resolve_raw(
    root: Path, setting: Mapping[str, Any]
) -> tuple[str, Any]:
    """Read the current raw value and a storage descriptor for the setting."""
    storage = setting.get("storage") or {}
    kind = str(storage.get("kind") or "")
    if kind == "avatar":
        config = load_avatar_config(_config_dir(root))
        return kind, _get_path(config, str(storage.get("path") or ""))
    if kind == "personality":
        raw = _read_json_or_object(_personality_path(root))
        return kind, _get_path(raw, str(storage.get("path") or ""))
    if kind == "state":
        raw = _read_json_or_object(_state_dir(root) / "pet_state.json")
        return kind, _get_path(raw, str(storage.get("path") or ""))
    if kind == "json":
        raw = _read_json_or_object(_json_path(root, storage))
        return kind, _get_path(raw, str(storage.get("path") or ""))
    if kind == "env":
        key = str(storage.get("key") or "")
        env = load_env_file(Path(root) / ".env")
        return kind, env.get(key, os.environ.get(key, ""))
    return kind, setting.get("default")


def read_setting_value(root: str | Path, setting: Mapping[str, Any]) -> Any:
    """Return the current value, falling back to the schema default."""
    kind, raw = _resolve_raw(Path(root), setting)
    if raw is None:
        return schema_default(setting)
    try:
        return coerce_value(setting, raw)
    except SettingsError:
        return schema_default(setting)


def read_secret_status(root: str | Path, setting: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``{is_set, masked, length}`` for a secret without revealing it."""
    storage = setting.get("storage") or {}
    value = ""
    if str(storage.get("kind") or "") == "env":
        key = str(storage.get("key") or "")
        value = load_env_file(Path(root) / ".env").get(key, "") or os.environ.get(key, "")
    value = str(value or "")
    if not value:
        return {"is_set": False, "masked": "not set", "length": 0}
    return {
        "is_set": True,
        "masked": f"set ({len(value)} chars)",
        "length": len(value),
    }


def _write_avatar(root: Path, dotted: str, value: Any) -> Path:
    config_dir = _config_dir(root)
    path = avatar_config_path(config_dir)
    if path.is_file():
        raw = _read_json_or_object(path)
    else:
        raw = copy.deepcopy(load_avatar_config(config_dir))
    _set_path(raw, dotted, value)
    return write_avatar_config(config_dir, raw)


def write_setting_value(
    root: str | Path, setting: Mapping[str, Any], value: Any
) -> dict[str, Any]:
    """Validate and persist *value*; returns the stored value and target path."""
    root = Path(root)
    storage = setting.get("storage") or {}
    kind = str(storage.get("kind") or "")
    if kind == "action":
        raise SettingsError(f"{setting.get('id')!r} is an action, not a stored value")
    stored = coerce_value(setting, value)

    if kind == "avatar":
        path = _write_avatar(root, str(storage.get("path") or ""), stored)
    elif kind == "personality":
        path = _personality_path(root)
        raw = _read_json_or_object(path)
        _set_path(raw, str(storage.get("path") or ""), stored)
        atomic_write_json(path, raw)
    elif kind == "state":
        path = _state_dir(root) / "pet_state.json"
        raw = _read_json_or_object(path)
        _set_path(raw, str(storage.get("path") or ""), stored)
        atomic_write_json(path, raw)
    elif kind == "json":
        path = _json_path(root, storage)
        raw = _read_json_or_object(path)
        _set_path(raw, str(storage.get("path") or ""), stored)
        atomic_write_json(path, raw)
    elif kind == "env":
        path = write_env_value(
            root / ".env", str(storage.get("key") or ""), str(stored)
        )
        os.environ[str(storage.get("key") or "")] = str(stored)
    elif kind == "none":
        path = None
    else:
        raise SettingsError(f"{setting.get('id')!r} has unsupported storage {kind!r}")

    return {
        "id": setting.get("id"),
        "value": stored,
        "storage": kind,
        "path": str(path) if path is not None else None,
    }
