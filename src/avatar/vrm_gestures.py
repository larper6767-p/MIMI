"""Body-spec pose gesture manifest for the VRM renderer (Step 16f).

The broken Step 16e arm/hand VRMA clips were authored against a T-pose base;
rest-relative body-spec timelines replace them.  This module is the trust
boundary: it resolves each timeline inside the gesture directory, validates it
with the Step 17 body spec, and records which gestures document a raised arm.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from avatar.body_spec import (
    BodySpecError,
    load_body_spec,
    validate_timeline,
)
from avatar.vrm_hands import HandPoseLibrary, load_hand_poses

__all__ = [
    "DEFAULT_GESTURE_MANIFEST",
    "VrmGestureError",
    "VrmGesture",
    "load_gesture_manifest",
]

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GESTURE_MANIFEST = (
    _PROJECT_ROOT / "assets" / "poses" / "gestures" / "manifest.json"
)
_KINDS = frozenset({"gesture", "talking"})
_SIDES = frozenset({"left", "right"})


class VrmGestureError(ValueError):
    """A gesture manifest entry is missing, unsafe, or invalid."""


@dataclass(frozen=True)
class VrmGesture:
    """One validated body-spec gesture timeline."""

    name: str
    path: Path
    kind: str
    aliases: tuple[str, ...]
    tags: tuple[str, ...]
    raised_arms: tuple[str, ...]
    timeline: dict[str, Any]
    duration: float

    def matches(self, tag: str) -> bool:
        wanted = str(tag).strip().lower()
        if not wanted:
            return False
        if wanted == self.name.lower():
            return True
        return wanted in {
            item.lower() for item in (*self.tags, *self.aliases)
        }

    def capability_names(self) -> set[str]:
        """Names, tags and legacy aliases advertised in ``caps.gestures``."""
        return {self.name, *self.tags, *self.aliases}


def _text(entry: Mapping[str, Any], key: str, where: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise VrmGestureError(f"{where}: missing non-empty {key!r}")
    return value.strip()


def _string_list(
    entry: Mapping[str, Any], key: str, where: str, *, allow_empty: bool = True
) -> tuple[str, ...]:
    raw = entry.get(key, [])
    if not isinstance(raw, list) or not all(
        isinstance(item, str) and item.strip() for item in raw
    ):
        raise VrmGestureError(f"{where}: {key!r} must be an array of strings")
    items = tuple(item.strip() for item in raw)
    if not allow_empty and not items:
        raise VrmGestureError(f"{where}: {key!r} must not be empty")
    return items


def load_gesture_manifest(
    path: str | Path | None = None,
    *,
    spec: Mapping[str, Any] | None = None,
    hand_library: HandPoseLibrary | None = None,
) -> list[VrmGesture]:
    """Load and validate body-spec gesture timelines from the manifest."""
    manifest_path = (
        Path(path).expanduser()
        if path is not None
        else DEFAULT_GESTURE_MANIFEST
    )
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise VrmGestureError(
            f"Could not read gesture manifest {manifest_path}: {exc}"
        ) from exc
    except (TypeError, ValueError) as exc:
        raise VrmGestureError(
            f"Gesture manifest is not valid JSON: {exc}"
        ) from exc
    if not isinstance(data, Mapping):
        raise VrmGestureError("Gesture manifest must be a JSON object")
    entries = data.get("gestures")
    if not isinstance(entries, list):
        raise VrmGestureError("Gesture manifest needs a 'gestures' array")

    if spec is None:
        try:
            spec = load_body_spec()
        except BodySpecError as exc:
            raise VrmGestureError(f"body spec unavailable: {exc}") from exc
    if hand_library is None:
        hand_library = load_hand_poses()

    directory = manifest_path.parent.resolve()
    gestures: list[VrmGesture] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"gestures[{index}]"
        if not isinstance(entry, Mapping):
            raise VrmGestureError(f"{where}: must be an object")
        name = _text(entry, "name", where)
        key = name.lower()
        if key in seen:
            raise VrmGestureError(f"{where}: duplicate gesture name {name!r}")
        seen.add(key)
        kind = str(entry.get("kind", "gesture") or "gesture").strip().lower()
        if kind not in _KINDS:
            raise VrmGestureError(
                f"{where}: kind {kind!r} must be one of {sorted(_KINDS)}"
            )
        filename = _text(entry, "file", where)
        candidate = (directory / filename).resolve()
        try:
            candidate.relative_to(directory)
        except ValueError as exc:
            raise VrmGestureError(
                f"{where}: timeline file escapes the gesture directory"
            ) from exc
        if not candidate.is_file():
            raise VrmGestureError(
                f"{where}: timeline file not found: {candidate}"
            )
        try:
            raw = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError) as exc:
            raise VrmGestureError(
                f"{where}: could not read timeline {candidate}: {exc}"
            ) from exc
        try:
            clean, warnings = validate_timeline(
                raw,
                spec,
                hand_library=hand_library,
            )
        except BodySpecError as exc:
            raise VrmGestureError(
                f"{where}: invalid timeline {candidate.name}: {exc}"
            ) from exc
        if warnings:
            logger.debug("[vrm] gesture %s timeline: %s", name, warnings)
        duration = float(clean.get("duration", 0.0) or 0.0)
        if duration <= 0.0:
            raise VrmGestureError(
                f"{where}: timeline {candidate.name} must have positive duration"
            )
        raised_arms = _string_list(entry, "raised_arms", where)
        if any(side not in _SIDES for side in raised_arms):
            raise VrmGestureError(
                f"{where}: raised_arms values must be 'left'/'right'"
            )
        gestures.append(
            VrmGesture(
                name=name,
                path=candidate,
                kind=kind,
                aliases=_string_list(entry, "aliases", where),
                tags=_string_list(entry, "tags", where),
                raised_arms=raised_arms,
                timeline=clean,
                duration=duration,
            )
        )
    return gestures
