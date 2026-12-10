"""Avatar configuration with a read-only Live2D legacy fallback.

``config/avatar.json`` is the forward path.  Older installs only have
``config/live2d.json``; when the new file is missing we build the same mapping
in memory from the legacy file.  The legacy file is never rewritten or deleted.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

AVATAR_CONFIG_NAME = "avatar.json"
LEGACY_LIVE2D_CONFIG_NAME = "live2d.json"

__all__ = [
    "AVATAR_CONFIG_NAME",
    "LEGACY_LIVE2D_CONFIG_NAME",
    "avatar_config_path",
    "legacy_live2d_config_path",
    "load_avatar_config",
    "write_avatar_config",
]


def avatar_config_path(config_dir: str | Path) -> Path:
    return Path(config_dir) / AVATAR_CONFIG_NAME


def legacy_live2d_config_path(config_dir: str | Path) -> Path:
    return Path(config_dir) / LEGACY_LIVE2D_CONFIG_NAME


def _read_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def load_avatar_config(config_dir: str | Path) -> dict[str, Any]:
    """Return avatar config, preferring ``avatar.json`` over the legacy file.

    A missing or malformed ``avatar.json`` falls back to ``live2d.json`` in
    memory.  This function never writes either file.
    """
    config_dir = Path(config_dir)
    avatar_path = avatar_config_path(config_dir)
    if avatar_path.exists():
        try:
            return _read_json(avatar_path)
        except Exception as exc:
            logger.warning(
                "Could not read %s (%s); falling back to %s",
                avatar_path, exc, LEGACY_LIVE2D_CONFIG_NAME,
            )

    legacy_path = legacy_live2d_config_path(config_dir)
    if legacy_path.exists():
        try:
            return _read_json(legacy_path)
        except Exception as exc:
            logger.warning("Could not read %s: %s", legacy_path, exc)
    return {}


def write_avatar_config(
    config_dir: str | Path, data: dict[str, Any]
) -> Path:
    """Write ``avatar.json`` only; the legacy file is never touched."""
    path = avatar_config_path(config_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path
