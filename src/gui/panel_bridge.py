"""Pure-Python bridge behind the Step 18a control panel.

The bridge owns the settings registry, resolves values, applies live changes
through callbacks supplied by ``src/app.py``, records undo history, and builds
the status cards from the same doctor checks the CLI uses.

It is deliberately Qt-free: the HTTP server and the Qt window are thin shells
around this object, and the tests exercise it directly.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from core.settings import (
    SettingsError,
    coerce_value,
    find_setting,
    iter_settings,
    load_schema,
    read_secret_status,
    read_setting_value,
    schema_default,
    setting_storage_key,
    write_setting_value,
)

logger = logging.getLogger(__name__)

__all__ = ["PanelBridge"]

_STATUS_RANK = {"ok": 0, "skip": 1, "warn": 2, "fail": 3}


def _worst(*statuses: str) -> str:
    return max(statuses or ("ok",), key=lambda s: _STATUS_RANK.get(s, 0))


def _check_row(check: Any) -> dict[str, Any]:
    return {
        "name": str(getattr(check, "name", "")),
        "status": str(getattr(check, "status", "skip")),
        "detail": str(getattr(check, "detail", "")),
        "required": bool(getattr(check, "required", False)),
    }


class PanelBridge:
    """Settings + status facade used by the local panel server."""

    def __init__(
        self,
        root: str | Path,
        *,
        schema_path: str | Path | None = None,
        callbacks: Mapping[str, Callable[[Any], Any]] | None = None,
        actions: Mapping[str, Callable[[Mapping[str, Any]], Any]] | None = None,
        status_provider: Callable[[], Mapping[str, Any]] | None = None,
        options_provider: Mapping[str, Callable[[], Sequence[Any]]] | None = None,
    ) -> None:
        self.root = Path(root)
        self.schema = load_schema(schema_path)
        self._settings = {
            str(setting["id"]): setting for setting in iter_settings(self.schema)
        }
        self._callbacks = dict(callbacks or {})
        self._actions = dict(actions or {})
        self._status_provider = status_provider
        self._options_provider = dict(options_provider or {})
        self._undo: list[dict[str, Any]] = []
        self._changed_since_launch: set[str] = set()

    # ── registry / values ────────────────────────────────────────────────────

    def setting(self, setting_id: str) -> Mapping[str, Any]:
        try:
            return self._settings[setting_id]
        except KeyError as exc:
            raise SettingsError(f"unknown setting {setting_id!r}") from exc

    def _dynamic_options(self, source: str) -> list[dict[str, str]]:
        provider = self._options_provider.get(source)
        if provider is not None:
            try:
                raw = provider()
            except Exception as exc:  # noqa: BLE001 - a status list must not kill the panel
                logger.warning("[panel] options %s failed: %s", source, exc)
                raw = []
        else:
            raw = _default_options(self.root, source)
        options: list[dict[str, str]] = []
        for item in raw or ():
            if isinstance(item, Mapping):
                value = str(item.get("value", ""))
                label = str(item.get("label", value))
            else:
                value = str(item)
                label = value
            options.append({"value": value, "label": label})
        return options

    def _options_for(self, setting: Mapping[str, Any]) -> list[dict[str, str]]:
        source = str(setting.get("options_source") or "")
        if source:
            return self._dynamic_options(source)
        return [
            {"value": str(option.get("value")), "label": str(option.get("label"))}
            for option in (setting.get("options") or ())
            if isinstance(option, Mapping)
        ]

    def _public_setting(self, setting: Mapping[str, Any]) -> dict[str, Any]:
        sid = str(setting["id"])
        stype = str(setting.get("type"))
        options = self._options_for(setting)
        default = schema_default(setting)
        storage = dict(setting.get("storage") or {})
        public: dict[str, Any] = {
            "id": sid,
            "label": str(setting.get("label")),
            "group": str(setting.get("group")),
            "type": stype,
            "description": str(setting.get("description")),
            "apply": str(setting.get("apply") or "live"),
            "advanced": bool(setting.get("advanced", False)),
            "default": default,
            "storage": storage.get("kind"),
            "options": options,
            "unit": str(setting.get("unit") or ""),
            "min": setting.get("min"),
            "max": setting.get("max"),
            "step": setting.get("step"),
            "integer": bool(setting.get("integer", False)),
            "placeholder": str(setting.get("placeholder") or ""),
            "pattern_hint": str(setting.get("pattern_hint") or ""),
            "needs_restart": False,
        }
        if stype == "button":
            public["value"] = None
            public["is_default"] = True
            return public
        if stype == "secret":
            status = read_secret_status(self.root, setting)
            public.update(
                {
                    "value": "",
                    "is_set": status["is_set"],
                    "masked": status["masked"],
                    "is_default": not status["is_set"],
                }
            )
            return public

        value = read_setting_value(self.root, setting)
        public["value"] = value
        public["is_default"] = value == default
        if str(setting.get("apply") or "live") == "restart" and sid in self._changed_since_launch:
            public["needs_restart"] = True
        return public

    def state(self) -> dict[str, Any]:
        """Everything the page needs to render the panel in one response."""
        settings = [self._public_setting(s) for s in iter_settings(self.schema)]
        groups = [
            {
                "id": str(group.get("id")),
                "label": str(group.get("label")),
                "icon": str(group.get("icon") or group.get("id")),
                "blurb": str(group.get("blurb") or ""),
            }
            for group in self.schema.get("groups") or ()
        ]
        return {
            "title": str(self.schema.get("title") or "Evelyn"),
            "version": str(self.schema.get("version") or "1"),
            "groups": groups,
            "settings": settings,
            "home_quick": list(self.schema.get("home_quick") or ()),
            "can_undo": bool(self._undo),
            "undo_label": (
                str(self._undo[-1].get("label") or "") if self._undo else ""
            ),
            "themes": ["light", "dark"],
        }

    # ── apply / reset / undo ─────────────────────────────────────────────────

    def _previous_raw(self, setting: Mapping[str, Any]) -> Any:
        storage = setting.get("storage") or {}
        if str(storage.get("kind")) == "secret":
            from core.settings import load_env_file

            return load_env_file(self.root / ".env").get(
                str(storage.get("key") or ""), ""
            )
        return read_setting_value(self.root, setting)

    def _call_callback(self, setting: Mapping[str, Any], value: Any) -> Any:
        callback = self._callbacks.get(str(setting["id"]))
        if callback is None:
            return None
        return callback(value)

    def _push_undo(self, setting: Mapping[str, Any], previous: Any) -> None:
        self._undo.append(
            {
                "kind": "setting",
                "id": str(setting["id"]),
                "label": str(setting.get("label") or setting["id"]),
                "previous": previous,
                "type": str(setting.get("type")),
            }
        )
        if len(self._undo) > 40:
            del self._undo[:-40]

    def _push_group_undo(
        self, group_id: str, items: list[dict[str, Any]]
    ) -> None:
        label = next(
            (
                str(group.get("label"))
                for group in self.schema.get("groups") or ()
                if str(group.get("id")) == group_id
            ),
            group_id,
        )
        self._undo.append(
            {
                "kind": "group",
                "group": group_id,
                "label": label,
                "items": items,
            }
        )
        if len(self._undo) > 40:
            del self._undo[:-40]

    def apply(
        self, setting_id: str, value: Any, *, record_undo: bool = True
    ) -> dict[str, Any]:
        """Validate, persist, and (for live settings) invoke the app callback."""
        setting = self.setting(setting_id)
        stype = str(setting.get("type"))
        if stype == "button":
            raise SettingsError(f"{setting_id!r} is an action; use run_action()")
        if stype == "secret":
            from core.voice_id import parse_voice_id

            text = "" if value is None else str(value).strip()
            if text and text not in ("••••••••", "__unchanged__"):
                parsed, problem = parse_voice_id(text)
                if problem:
                    raise SettingsError(problem)
                text = parsed
            elif text in ("••••••••", "__unchanged__"):
                text = str(self._previous_raw(setting) or "")
            value = text

        stored = coerce_value(setting, value)
        previous = self._previous_raw(setting)
        if stored == previous:
            return {
                "ok": True,
                "id": setting_id,
                "value": "" if stype == "secret" else stored,
                "applied": True,
                "needs_restart": False,
                "message": "Already up to date.",
                "can_undo": bool(self._undo),
            }

        result = write_setting_value(self.root, setting, stored)
        needs_restart = str(setting.get("apply") or "live") == "restart"
        applied = False
        if not needs_restart:
            try:
                self._call_callback(setting, stored)
                applied = True
            except Exception as exc:  # noqa: BLE001 - surface to the page
                logger.warning("[panel] apply %s failed: %s", setting_id, exc)
                try:
                    write_setting_value(self.root, setting, previous)
                except Exception:
                    logger.exception("[panel] rollback %s failed", setting_id)
                raise SettingsError(f"Could not apply: {exc}") from exc
        else:
            self._changed_since_launch.add(setting_id)

        if record_undo:
            self._push_undo(setting, previous)

        return {
            "ok": True,
            "id": setting_id,
            "value": "" if stype == "secret" else result["value"],
            "applied": applied,
            "needs_restart": needs_restart,
            "message": (
                "Saved. Restart Evelyn to apply."
                if needs_restart
                else "Applied."
            ),
            "can_undo": bool(self._undo),
        }

    def reset(self, setting_id: str) -> dict[str, Any]:
        setting = self.setting(setting_id)
        if str(setting.get("type")) == "button":
            raise SettingsError("Buttons do not have a default")
        return self.apply(setting_id, schema_default(setting))

    def reset_group(self, group_id: str) -> dict[str, Any]:
        """Reset every persisted setting in one tab as a single undo entry."""
        group = str(group_id)
        changed: list[dict[str, Any]] = []
        for setting in iter_settings(self.schema):
            if str(setting.get("group")) != group:
                continue
            if str(setting.get("type")) == "button":
                continue
            if str((setting.get("storage") or {}).get("kind")) in ("none", "action"):
                continue
            default = schema_default(setting)
            previous = self._previous_raw(setting)
            if previous == default:
                continue
            result = self.apply(str(setting["id"]), default, record_undo=False)
            changed.append(
                {
                    "id": str(setting["id"]),
                    "label": str(setting.get("label") or setting["id"]),
                    "previous": previous,
                    "needs_restart": bool(result.get("needs_restart")),
                }
            )
        if not changed:
            return {
                "ok": True,
                "group": group,
                "changed": [],
                "message": "This tab is already at its defaults.",
                "can_undo": bool(self._undo),
            }
        self._push_group_undo(group, changed)
        return {
            "ok": True,
            "group": group,
            "changed": [item["id"] for item in changed],
            "message": f"Reset {len(changed)} setting{'s' if len(changed) != 1 else ''}.",
            "can_undo": bool(self._undo),
        }

    def undo(self) -> dict[str, Any]:
        if not self._undo:
            raise SettingsError("Nothing to undo")
        entry = self._undo.pop()
        if entry.get("kind") == "group":
            for item in entry.get("items") or ():
                setting = self.setting(str(item["id"]))
                stored = write_setting_value(self.root, setting, item["previous"])
                if str(setting.get("apply") or "live") != "restart":
                    self._call_callback(setting, stored["value"])
            return {
                "ok": True,
                "id": "",
                "group": str(entry.get("group") or ""),
                "value": "",
                "applied": True,
                "needs_restart": False,
                "message": f"Undid reset of {entry.get('label', 'this tab')}.",
                "can_undo": bool(self._undo),
            }
        setting = self.setting(str(entry["id"]))
        stored = write_setting_value(self.root, setting, entry["previous"])
        needs_restart = str(setting.get("apply") or "live") == "restart"
        if not needs_restart:
            self._call_callback(setting, stored["value"])
        return {
            "ok": True,
            "id": setting["id"],
            "value": "" if setting.get("type") == "secret" else stored["value"],
            "applied": not needs_restart,
            "needs_restart": needs_restart,
            "message": f"Undid {entry['label']}.",
            "can_undo": bool(self._undo),
        }

    # ── actions ──────────────────────────────────────────────────────────────

    def run_action(
        self, action_id: str, payload: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        callback = self._actions.get(str(action_id))
        if callback is None:
            raise SettingsError(f"unknown action {action_id!r}")
        result = callback(dict(payload or {}))
        if result is None:
            result = {}
        if not isinstance(result, Mapping):
            result = {"message": str(result)}
        return {"ok": True, "id": action_id, **dict(result)}

    # ── status ───────────────────────────────────────────────────────────────

    def status(self) -> dict[str, Any]:
        if self._status_provider is not None:
            return dict(self._status_provider())
        return self._default_status()

    def _default_status(self) -> dict[str, Any]:
        return _default_status(self.root)


# ── default dynamic options ──────────────────────────────────────────────────


def _default_options(root: Path, source: str) -> list[Any]:
    if source == "moods":
        try:
            from avatar.vrm_moods import load_vrm_moods

            path = Path(root) / "config" / "vrm_moods.json"
            return list(load_vrm_moods(path).moods)
        except Exception:
            return [
                "idle", "joyful", "excited", "embarrassed", "sad", "angry",
                "surprised", "curious", "relaxed", "love", "shy",
            ]
    if source == "expressions":
        return ["happy", "sad", "angry", "relaxed", "surprised", "neutral"]
    if source == "audio_inputs":
        options: list[dict[str, str]] = [
            {"value": "", "label": "System default input"}
        ]
        try:
            import sounddevice as sd

            for index, device in enumerate(sd.query_devices()):
                if int(device.get("max_input_channels", 0)) <= 0:
                    continue
                name = str(device.get("name") or f"Input {index}")
                options.append({"value": str(index), "label": f"{index}: {name}"})
        except Exception:
            pass
        return options
    if source == "recent_models":
        return _recent_model_options(root)
    return []


def _recent_model_options(root: Path) -> list[dict[str, str]]:
    state = Path(root) / "state" / "vrm_recent.json"
    try:
        raw = json.loads(state.read_text(encoding="utf-8"))
        models = raw.get("models") if isinstance(raw, dict) else raw
    except Exception:
        models = []
    options: list[dict[str, str]] = []
    for path in models or ():
        try:
            model = Path(path)
            if not model.is_file():
                continue
        except OSError:
            continue
        title = model.stem[:10]
        try:
            profile = json.loads(
                model.with_suffix(".profile.json").read_text(encoding="utf-8")
            )
            title = str(profile.get("title") or profile.get("source_name") or title)
        except Exception:
            pass
        options.append({"value": str(model), "label": title})
    return options


# ── default fast status (no network) ─────────────────────────────────────────


def _configured_renderer(root: Path) -> str:
    try:
        from avatar.config import load_avatar_config

        return str(load_avatar_config(Path(root) / "config").get("renderer") or "")
    except Exception:
        return ""


def _configured_fps(root: Path) -> int:
    try:
        from avatar.config import load_avatar_config

        common = load_avatar_config(Path(root) / "config").get("common") or {}
        return int(common.get("fps", 30))
    except Exception:
        return 30


def _model_summary(root: Path) -> dict[str, Any]:
    try:
        from avatar.config import load_avatar_config

        cfg = load_avatar_config(Path(root) / "config")
        model = cfg.get("model")
        if not model:
            return {"model": "", "title": "Renderer default", "licence": {}}
        path = Path(str(model))
        if not path.is_absolute():
            path = Path(root) / path
        profile: dict[str, Any] = {}
        try:
            profile = json.loads(
                path.with_suffix(".profile.json").read_text(encoding="utf-8")
            )
        except Exception:
            pass
        licence = profile.get("license") if isinstance(profile.get("license"), Mapping) else {}
        calibration = (
            profile.get("calibration")
            if isinstance(profile.get("calibration"), Mapping)
            else {}
        )
        tags = (
            profile.get("expression_tags")
            if isinstance(profile.get("expression_tags"), Mapping)
            else {}
        )
        return {
            "model": str(path),
            "title": str(profile.get("title") or profile.get("source_name") or path.stem),
            "licence": dict(licence),
            "calibration": dict(calibration),
            "expression_tags": dict(tags),
        }
    except Exception:
        return {
            "model": "",
            "title": "unknown",
            "licence": {},
            "calibration": {},
            "expression_tags": {},
        }


def _memory_summary(root: Path) -> dict[str, Any]:
    state = Path(root) / "state"
    facts: list[Any] = []
    try:
        raw = json.loads((state / "memory.json").read_text(encoding="utf-8"))
        facts = raw if isinstance(raw, list) else []
    except Exception:
        pass
    summaries: list[Any] = []
    try:
        raw = json.loads(
            (state / "episodes" / "summaries.json").read_text(encoding="utf-8")
        )
        summaries = raw if isinstance(raw, list) else []
    except Exception:
        pass
    closeness = 0
    try:
        rel = json.loads((state / "relationship.json").read_text(encoding="utf-8"))
        closeness = int(rel.get("closeness", 0))
    except Exception:
        pass
    episodes = 0
    try:
        episodes = len(list((state / "episodes").glob("*.json")))
    except Exception:
        pass
    return {
        "facts": len(facts),
        "summaries": len(summaries),
        "episodes": episodes,
        "closeness": closeness,
        "tier": _tier_name(closeness),
    }


def _mask_voice_detail(detail: str) -> str:
    """Never echo the actual voice id; keep only its source for the doctor."""
    text = str(detail or "").strip()
    if not text:
        return "configured"
    marker = " (from "
    if marker in text:
        source = text.split(marker, 1)[1].rstrip(")").strip()
        return f"configured from {source}"
    return "configured"


def _tier_name(score: int) -> str:
    if score >= 100:
        return "best friends"
    if score >= 60:
        return "close friends"
    if score >= 30:
        return "comfortable"
    if score >= 10:
        return "getting to know"
    return "just met"


def _default_status(root: Path) -> dict[str, Any]:
    root = Path(root)
    personality_path = (
        root / "config" / "personality.local.json"
        if (root / "config" / "personality.local.json").is_file()
        else root / "config" / "personality.json"
    )
    personality: dict[str, Any] = {}
    try:
        raw = json.loads(personality_path.read_text(encoding="utf-8"))
        personality = raw if isinstance(raw, dict) else {}
    except Exception:
        pass

    checks: list[Any] = []
    try:
        from doctor import (
            check_audio_devices,
            check_data_dir,
            check_env_keys,
            check_protocol,
            check_renderers,
            check_tts_model,
            check_voice_id,
            check_vrm_asset,
        )

        env = _load_env(root)
        checks.extend(check_env_keys(env))
        checks.append(check_voice_id(env, personality_path))
        checks.append(check_tts_model(str(personality.get("tts_model") or "")))
        checks.append(check_data_dir(root / "state"))
        checks.append(check_vrm_asset(root))
        checks.append(check_renderers(root))
        checks.extend(check_audio_devices())
        checks.append(check_protocol(root))
    except Exception as exc:  # noqa: BLE001 - status is diagnostic, never fatal
        logger.warning("[panel] doctor checks unavailable: %s", exc)

    rows = [_check_row(check) for check in checks]
    for row in rows:
        if row["name"] == "voice id" and row["status"] == "ok":
            row["detail"] = _mask_voice_detail(row["detail"])
    by_name = {row["name"]: row for row in rows}
    env_rows = {row["name"]: row for row in rows if row["name"].endswith("_API_KEY")}
    voice = _worst(
        by_name.get("voice id", {}).get("status", "skip"),
        env_rows.get("FISH_API_KEY", {}).get("status", "skip"),
    )
    brain_key = env_rows.get("CEREBRAS_API_KEY", {}).get("status", "skip")
    primary_provider = str(
        personality.get("llm_primary_provider")
        or personality.get("llm_provider")
        or ""
    ).strip().lower()
    if primary_provider not in ("gemini", "cerebras", "ollama"):
        legacy = personality.get("use_cerebras")
        primary_provider = (
            "cerebras" if legacy is not False else "ollama"
        ) if isinstance(legacy, bool) else "cerebras"
    fallback_enabled = bool(personality.get("llm_fallback_enabled", True))
    ollama_model = str(
        personality.get("local_model")
        or os.environ.get("OLLAMA_MODEL")
        or "miny:latest"
    ).strip() or "miny:latest"
    primary_label = {
        "gemini": "Gemini",
        "cerebras": "Cerebras",
        "ollama": "Ollama local",
    }[primary_provider]
    gemini_key_raw = (os.environ.get("GEMINI_API_KEY") or "").strip()
    gemini_key_ok = bool(
        gemini_key_raw
        and not gemini_key_raw.startswith("your_")
        and not gemini_key_raw.endswith("_here")
    )
    gemini_status = (
        "ok" if gemini_key_ok
        else ("fail" if primary_provider == "gemini" else "skip")
    )
    if primary_provider == "gemini":
        brain_status = gemini_status
    elif primary_provider == "cerebras":
        brain_status = brain_key
    else:
        brain_status = "skip"
    brain = {
        "status": brain_status,
        "provider": primary_label,
        "primary": primary_provider,
        "fallback_enabled": fallback_enabled,
        "gemini": {
            "provider": "gemini",
            "model": str(
                personality.get("gemini_model")
                or os.environ.get("GEMINI_MODEL")
                or "gemini-3.5-flash"
            ),
            "status": gemini_status,
            "state": "configured" if gemini_key_ok else "unconfigured",
            "detail": (
                "API key present" if gemini_key_ok
                else "GEMINI_API_KEY is not set"
            ),
        },
        "cerebras": {
            "provider": "cerebras",
            "model": str(
                personality.get("cerebras_model")
                or os.environ.get("CEREBRAS_MODEL")
                or "gpt-oss-120b"
            ),
            "status": brain_key,
            "state": "configured" if brain_key == "ok" else "unconfigured",
            "detail": (
                "API key present" if brain_key == "ok"
                else "CEREBRAS_API_KEY is not set"
            ),
        },
        "ollama": {
            "provider": "ollama",
            "model": ollama_model,
            "status": "skip",
            "state": "not_checked",
            "detail": "not checked yet",
        },
        "notice": "",
        "last_error": "",
    }
    mic = by_name.get("audio input", {"status": "skip"})
    renderer = _configured_renderer(root)
    fps = _configured_fps(root)
    model = _model_summary(root)
    memory = _memory_summary(root)

    cards = [
        {
            "id": "voice",
            "label": "Voice",
            "value": (
                "configured"
                if voice == "ok"
                else by_name.get("voice id", {}).get("detail", "not checked")
            ),
            "status": voice,
        },
        {
            "id": "brain",
            "label": "LLM",
            "value": brain["provider"],
            "status": brain["status"],
        },
        {
            "id": "mic",
            "label": "Microphone",
            "value": mic.get("detail", "not checked"),
            "status": mic.get("status", "skip"),
        },
        {
            "id": "renderer",
            "label": "Renderer",
            "value": f"{renderer or 'sprite'} · {fps} fps",
            "status": by_name.get("renderer", {}).get("status", "skip"),
        },
        {
            "id": "model",
            "label": "Model",
            "value": model["title"],
            "status": by_name.get("VRM asset", {}).get("status", "skip"),
        },
        {
            "id": "fps",
            "label": "Frame rate target",
            "value": f"{fps} fps",
            "status": "ok",
        },
    ]

    return {
        "cards": cards,
        "doctor": rows,
        "memory": memory,
        "brain": brain,
        "app": {
            "renderer": renderer,
            "fps": fps,
            "model": model,
            "version": _version(root),
            "python": os.sys.version.split()[0],
        },
        "licence": model.get("licence") or {},
        "calibration": model.get("calibration") or {},
        "expression_tags": model.get("expression_tags") or {},
    }


def _load_env(root: Path) -> dict[str, str]:
    try:
        from doctor import load_env

        return load_env(Path(root))
    except Exception:
        from core.settings import load_env_file

        return load_env_file(Path(root) / ".env")


def _version(root: Path) -> str:
    try:
        text = (Path(root) / "READMES" / "CHANGELOG.md").read_text(
            encoding="utf-8", errors="replace"
        )
        for line in text.splitlines():
            if line.startswith("## ") and "Step" in line:
                return line.lstrip("# ").strip()
    except Exception:
        pass
    return "18a"
