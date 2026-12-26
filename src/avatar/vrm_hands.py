"""Capability-aware VRM hand poses (Phase 2, Step 16e).

Pose data lives in ``config/vrm_hand_poses.json``.  Each pose is a curl factor
(0..1) per finger; the joint angle is ``curl * joint_max_deg`` about the axis
and sign measured numerically on the rig.  Missing finger bones are skipped and
the pose-to-pose blend is dt-scaled, so 30 fps and 60 fps settle identically.

Pure: no Qt, no clock, no model.
"""
from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from core.notices import RateLimitedWarner

__all__ = [
    "DEFAULT_HAND_POSES_PATH",
    "FINGERS",
    "HandPoseError",
    "HandPoseLibrary",
    "HandPoseBlender",
    "load_hand_poses",
]

FINGERS = ("Thumb", "Index", "Middle", "Ring", "Little")
logger = logging.getLogger(__name__)
_CHAINS = {
    "Thumb": (
        ("ThumbMetacarpal", "Metacarpal"),
        ("ThumbProximal", "Proximal"),
        ("ThumbDistal", "Distal"),
    ),
    "Index": (
        ("Proximal", "Proximal"),
        ("Intermediate", "Intermediate"),
        ("Distal", "Distal"),
    ),
    "Middle": (
        ("Proximal", "Proximal"),
        ("Intermediate", "Intermediate"),
        ("Distal", "Distal"),
    ),
    "Ring": (
        ("Proximal", "Proximal"),
        ("Intermediate", "Intermediate"),
        ("Distal", "Distal"),
    ),
    "Little": (
        ("Proximal", "Proximal"),
        ("Intermediate", "Intermediate"),
        ("Distal", "Distal"),
    ),
}
_SIDES = ("left", "right")
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HAND_POSES_PATH = _PROJECT_ROOT / "config" / "vrm_hand_poses.json"

# 40 ms attack / 120 ms release keeps a pose change smooth without lag.
DEFAULT_ATTACK_S = 0.04
DEFAULT_RELEASE_S = 0.12


class HandPoseError(ValueError):
    """The hand-pose file is missing or malformed."""


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def _smooth_toward(current: float, target: float, dt: float,
                   attack_s: float, release_s: float) -> float:
    dt = max(0.0, float(dt))
    if dt <= 0.0:
        return current
    tau = attack_s if target > current else release_s
    alpha = 1.0 - math.exp(-dt / max(tau, 1e-4))
    return current + (target - current) * alpha


@dataclass(frozen=True)
class HandPoseLibrary:
    """Validated hand-pose data plus capability-aware expansion."""

    poses: Mapping[str, Mapping[str, float]]
    joint_max_deg: Mapping[str, float]
    axis: str = "z"
    sign: float = 1.0
    source: Path | None = None

    def pose_names(self) -> list[str]:
        return sorted(self.poses)

    def bones_for_pose(
        self,
        name: str,
        available: set[str] | None = None,
        *,
        notices: list[str] | None = None,
    ) -> dict[str, dict[str, float]]:
        """Expand a pose into ``{bone: {axis: radians}}``.

        ``available`` is the set of normalized humanoid bone names the model
        has; bones outside it are skipped individually with a visible notice
        so a model without fingers can still use every other pose layer.
        """
        curls = self.poses.get(name)
        if curls is None:
            return {}
        out: dict[str, dict[str, float]] = {}
        missing: list[str] = []
        for side in _SIDES:
            for finger in FINGERS:
                curl = float(curls.get(finger, 0.0))
                for joint_key, suffix in _CHAINS[finger]:
                    bone = f"{side}{finger}{suffix}"
                    if available is not None and bone not in available:
                        missing.append(
                            f"hands.{side}.{finger}: humanoid bone {bone!r} "
                            f"missing from this model; skipped ({name})"
                        )
                        continue
                    max_deg = float(self.joint_max_deg.get(joint_key, 0.0))
                    degrees = curl * max_deg
                    if degrees == 0.0:
                        continue
                    radians = math.radians(self.sign * degrees)
                    out[bone] = {
                        "x": radians if self.axis == "x" else 0.0,
                        "y": radians if self.axis == "y" else 0.0,
                        "z": radians if self.axis == "z" else 0.0,
                    }
        if missing:
            if notices is not None:
                notices.extend(missing)
            else:
                logger.warning(
                    "[vrm] hand pose %r skips humanoid bone(s) missing from "
                    "this model: %s",
                    name,
                    "; ".join(missing),
                )
        return out


def load_hand_poses(
    path: str | Path | None = None,
) -> HandPoseLibrary:
    """Load and validate the hand-pose JSON."""
    source = Path(path) if path is not None else DEFAULT_HAND_POSES_PATH
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HandPoseError(f"Could not read hand poses {source}: {exc}") from exc
    if not isinstance(data, Mapping):
        raise HandPoseError("Hand-pose file must be a JSON object")
    poses = data.get("poses")
    if not isinstance(poses, Mapping) or not poses:
        raise HandPoseError("Hand-pose file needs a non-empty 'poses' object")
    cleaned: dict[str, dict[str, float]] = {}
    for name, curls in poses.items():
        if not isinstance(curls, Mapping):
            raise HandPoseError(f"Pose {name!r} must be an object")
        cleaned[str(name)] = {
            finger: _clamp(float(curls.get(finger, 0.0)), 0.0, 1.5)
            for finger in FINGERS
        }
    joint_max = data.get("joint_max_deg")
    if not isinstance(joint_max, Mapping):
        raise HandPoseError("Hand-pose file needs 'joint_max_deg'")
    axis = str(data.get("axis", "z")).lower()
    if axis not in ("x", "y", "z"):
        raise HandPoseError(f"Unsupported curl axis {axis!r}")
    sign = float(data.get("sign", 1.0))
    return HandPoseLibrary(
        poses=cleaned,
        joint_max_deg={str(k): float(v) for k, v in joint_max.items()},
        axis=axis,
        sign=sign,
        source=source,
    )


class HandPoseBlender:
    """Ease the finger curl between named poses, one tick at a time."""

    def __init__(
        self,
        library: HandPoseLibrary,
        pose: str = "relaxed",
        *,
        attack_s: float = DEFAULT_ATTACK_S,
        release_s: float = DEFAULT_RELEASE_S,
    ) -> None:
        self.library = library
        self.attack_s = attack_s
        self.release_s = release_s
        self._default_pose = pose if pose in library.poses else "relaxed"
        self._target = self._default_pose
        self._current: dict[str, float] = {}
        self._reported_missing: set[str] = set()
        self._last_missing: tuple[str, ...] = ()
        self._missing_warner = RateLimitedWarner("vrm.hand_pose", logger)
        # Start settled so the first frame does not sweep from a fist.
        for finger, curl in library.poses.get(self._target, {}).items():
            self._current[finger] = float(curl)

    @property
    def target(self) -> str:
        return self._target

    @property
    def current(self) -> Mapping[str, float]:
        return dict(self._current)

    @property
    def missing_bones(self) -> tuple[str, ...]:
        """Missing-bone notices produced by the last update."""
        return self._last_missing

    def set_pose(self, name: str) -> bool:
        if name not in self.library.poses:
            return False
        self._target = name
        return True

    def reset(self, pose: str | None = None) -> None:
        """Clear blend and notice state for a freshly loaded model."""
        target = pose if pose in self.library.poses else self._default_pose
        self._target = target
        self._current = {
            finger: float(curl)
            for finger, curl in self.library.poses.get(target, {}).items()
        }
        self._reported_missing.clear()
        self._last_missing = ()
        self._missing_warner.reset()

    def update(
        self,
        dt: float,
        available: set[str] | None = None,
        *,
        notices: list[str] | None = None,
    ) -> dict[str, dict[str, float]]:
        """Advance the blend and return the pose in radians per bone."""
        target = self.library.poses.get(self._target, {})
        for finger in FINGERS:
            self._current[finger] = _smooth_toward(
                self._current.get(finger, 0.0),
                float(target.get(finger, 0.0)),
                dt,
                self.attack_s,
                self.release_s,
            )
        settled = {k: _clamp(v, 0.0, 1.0) for k, v in self._current.items()}
        return self._expanded(settled, available, notices)

    def _expanded(
        self,
        curls: Mapping[str, float],
        available: set[str] | None,
        notices: list[str] | None = None,
    ) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        axis = self.library.axis
        sign = self.library.sign
        missing: list[str] = []
        for side in _SIDES:
            for finger in FINGERS:
                curl = float(curls.get(finger, 0.0))
                for joint_key, suffix in _CHAINS[finger]:
                    bone = f"{side}{finger}{suffix}"
                    if available is not None and bone not in available:
                        missing.append(
                            f"hands.{side}.{finger}: humanoid bone {bone!r} "
                            "missing from this model; skipped "
                            f"({self._target})"
                        )
                        continue
                    degrees = curl * float(
                        self.library.joint_max_deg.get(joint_key, 0.0)
                    )
                    if degrees == 0.0:
                        continue
                    radians = math.radians(sign * degrees)
                    out[bone] = {
                        "x": radians if axis == "x" else 0.0,
                        "y": radians if axis == "y" else 0.0,
                        "z": radians if axis == "z" else 0.0,
                    }
        self._last_missing = tuple(missing)
        if notices is not None:
            notices.extend(missing)
        fresh = [msg for msg in missing if msg not in self._reported_missing]
        if fresh:
            self._reported_missing.update(fresh)
            self._missing_warner.warn(
                "[vrm] hand pose %r skips humanoid bone(s) missing from this "
                "model: %s",
                self._target,
                "; ".join(fresh),
            )
        return out


def pose_degrees(
    library: HandPoseLibrary, name: str, available: set[str] | None = None
) -> dict[str, dict[str, float]]:
    """Pose in *degrees* (used by the VRMA authoring script)."""
    radians = library.bones_for_pose(name, available)
    return {
        bone: {axis: math.degrees(value) for axis, value in axes.items()}
        for bone, axes in radians.items()
    }
