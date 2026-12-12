"""VRMA clip manifest for the VRM renderer (Phase 2, Step 16).

Only clips whose licence permits redistribution belong in
``assets/animations``.  This module is the standard-library-only trust
boundary: it validates the manifest, resolves each file inside the animation
directory, and rejects encumbered or missing clips before the page ever loads
them.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "DEFAULT_ANIMATION_MANIFEST",
    "REDISTRIBUTABLE_LICENSES",
    "VrmAnimationError",
    "VrmClip",
    "load_animation_manifest",
]

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ANIMATION_MANIFEST = (
    _PROJECT_ROOT / "assets" / "animations" / "manifest.json"
)

# SPDX identifiers we accept for committed clips.  Anything else is treated as
# not proven redistributable and is rejected rather than silently shipped.
REDISTRIBUTABLE_LICENSES = frozenset(
    {
        "CC0-1.0",
        "MIT",
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "CC-BY-4.0",
        "CC-BY-SA-4.0",
    }
)


class VrmAnimationError(ValueError):
    """A clip manifest entry is missing, unsafe, or not redistributable."""


@dataclass(frozen=True)
class VrmClip:
    """One validated VRMA clip."""

    name: str
    path: Path
    source: str
    author: str
    license: str
    tags: tuple[str, ...] = ()

    def matches(self, tag: str) -> bool:
        wanted = str(tag).strip().lower()
        if not wanted:
            return False
        return wanted == self.name.lower() or wanted in {
            item.lower() for item in self.tags
        }


def _text(entry: Mapping[str, Any], key: str, where: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise VrmAnimationError(f"{where}: missing non-empty {key!r}")
    return value.strip()


def load_animation_manifest(
    path: str | Path | None = None,
) -> list[VrmClip]:
    """Load and validate the VRMA manifest, newest-order preserved."""
    manifest_path = (
        Path(path).expanduser()
        if path is not None
        else DEFAULT_ANIMATION_MANIFEST
    )
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise VrmAnimationError(
            f"Could not read animation manifest {manifest_path}: {exc}"
        ) from exc
    except (TypeError, ValueError) as exc:
        raise VrmAnimationError(
            f"Animation manifest is not valid JSON: {exc}"
        ) from exc
    if not isinstance(data, Mapping):
        raise VrmAnimationError("Animation manifest must be a JSON object")
    entries = data.get("clips")
    if not isinstance(entries, list):
        raise VrmAnimationError("Animation manifest needs a 'clips' array")

    directory = manifest_path.parent.resolve()
    clips: list[VrmClip] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"clips[{index}]"
        if not isinstance(entry, Mapping):
            raise VrmAnimationError(f"{where}: must be an object")
        name = _text(entry, "name", where)
        if name in seen:
            raise VrmAnimationError(f"{where}: duplicate clip name {name!r}")
        seen.add(name)
        filename = _text(entry, "file", where)
        license_name = _text(entry, "license", where)
        if license_name not in REDISTRIBUTABLE_LICENSES:
            raise VrmAnimationError(
                f"{where}: licence {license_name!r} is not in the "
                "redistributable allow-list"
            )
        source = _text(entry, "source", where)
        author = _text(entry, "author", where)
        candidate = (directory / filename).resolve()
        try:
            candidate.relative_to(directory)
        except ValueError as exc:
            raise VrmAnimationError(
                f"{where}: clip file escapes the animation directory"
            ) from exc
        if not candidate.is_file():
            raise VrmAnimationError(
                f"{where}: clip file not found: {candidate}"
            )
        tags_raw = entry.get("tags", [])
        if not isinstance(tags_raw, list) or not all(
            isinstance(tag, str) for tag in tags_raw
        ):
            raise VrmAnimationError(f"{where}: 'tags' must be an array of strings")
        clips.append(
            VrmClip(
                name=name,
                path=candidate,
                source=source,
                author=author,
                license=license_name,
                tags=tuple(tags_raw),
            )
        )
    return clips
