"""Semantic VRM body spec, pose validation, and timeline sampling (Step 17).

The spec in ``config/body_spec.json`` is the single source of truth for the
semantic controls an LLM (or the Studio UI) may use.  Every control is a small
range in degrees relative to the rest pose plus a plain-English description and
a mapping to normalized humanoid bones.  Pure Python: no Qt, no clock, no model.

The web twin is ``web/studio/pose_engine.js``; the two implementations are
kept numerically identical by the golden parity tests.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from avatar.vrm_hands import (
    DEFAULT_HAND_POSES_PATH,
    HandPoseError,
    HandPoseLibrary,
    load_hand_poses,
)

__all__ = [
    "DEFAULT_BODY_SPEC_PATH",
    "BODY_SPEC_VERSION",
    "BodySpecError",
    "load_body_spec",
    "iter_controls",
    "body_spec_prompt",
    "validate_pose",
    "pose_to_bone_degrees",
    "compose_bone_degrees",
    "normalize_timeline",
    "validate_timeline",
    "sample_timeline",
    "limit_pose_speed",
    "collision_violations",
    "hand_curls",
    "FINGER_NAMES",
]

BODY_SPEC_VERSION = 1
FINGER_NAMES = ("Thumb", "Index", "Middle", "Ring", "Little")
_EASE_NAMES = ("linear", "smooth", "ease_in", "ease_out", "step")
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BODY_SPEC_PATH = _PROJECT_ROOT / "config" / "body_spec.json"
_HAND_SIDES = ("left", "right")

logger = logging.getLogger(__name__)


def _emit_missing_bone_notices(
    messages: list[str], notices: list[str] | None
) -> None:
    """Publish model-missing-bone skips without aborting the pose."""
    if not messages:
        return
    if notices is not None:
        notices.extend(messages)
        return
    logger.warning(
        "[vrm] pose skips humanoid bone(s) missing from this model: %s",
        "; ".join(messages),
    )


class BodySpecError(ValueError):
    """The body spec file is missing or malformed."""


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def load_body_spec(path: str | Path | None = None) -> dict[str, Any]:
    """Load and minimally validate the body spec JSON."""
    source = Path(path) if path is not None else DEFAULT_BODY_SPEC_PATH
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BodySpecError(f"Could not read body spec {source}: {exc}") from exc
    if not isinstance(data, Mapping):
        raise BodySpecError("Body spec must be a JSON object")
    if int(data.get("version", 0) or 0) != BODY_SPEC_VERSION:
        raise BodySpecError(
            f"Unsupported body spec version {data.get('version')!r}"
        )
    parts = data.get("parts")
    if not isinstance(parts, Mapping) or not parts:
        raise BodySpecError("Body spec needs a non-empty 'parts' object")
    for part_name, part in parts.items():
        if not isinstance(part, Mapping):
            raise BodySpecError(f"Part {part_name!r} must be an object")
        controls = part.get("controls")
        if not isinstance(controls, Mapping) or not controls:
            raise BodySpecError(f"Part {part_name!r} needs controls")
        for control_name, control in controls.items():
            if not isinstance(control, Mapping):
                raise BodySpecError(
                    f"Control {part_name}.{control_name} must be an object"
                )
            for key in ("min", "max"):
                if not _is_number(control.get(key)):
                    raise BodySpecError(
                        f"Control {part_name}.{control_name} needs numeric {key}"
                    )
            if float(control["min"]) > float(control["max"]):
                raise BodySpecError(
                    f"Control {part_name}.{control_name} has min > max"
                )
            bones = control.get("bones", [])
            if not isinstance(bones, (list, tuple)):
                raise BodySpecError(
                    f"Control {part_name}.{control_name} bones must be a list"
                )
    return dict(data)


def iter_controls(
    spec: Mapping[str, Any],
) -> Iterable[tuple[str, str, Mapping[str, Any]]]:
    """Yield ``(part, control, config)`` for every semantic control."""
    for part_name, part in spec.get("parts", {}).items():
        for control_name, control in (part.get("controls") or {}).items():
            yield str(part_name), str(control_name), control


def body_spec_prompt(spec: Mapping[str, Any] | None = None) -> str:
    """Export a compact text description for an LLM prompt.

    One line per part, one clause per control: name, range, and the
    plain-English effect.  Stable ordering (spec order), so prompts diff cleanly.
    """
    spec = spec or load_body_spec()
    lines = [
        "BODY SPEC v1 - degrees relative to the rest pose; "
        "+yaw turns to her left, +pitch lifts the chin, +roll tilts toward "
        "her left shoulder.",
    ]
    for part_name, part in spec.get("parts", {}).items():
        clauses = []
        for control_name, control in (part.get("controls") or {}).items():
            lo = float(control.get("min", 0))
            hi = float(control.get("max", 0))
            description = str(control.get("description", "")).strip().rstrip(".")
            clauses.append(
                f"{control_name} {lo:g}..{hi:g} ({description})"
            )
        lines.append(f"- {part_name}: " + "; ".join(clauses))
    hands = spec.get("hands") or {}
    lines.append(
        "- hands: "
        + "|".join(str(p) for p in hands.get("poses", []))
        + " or per-finger curl 0..1 (Thumb/Index/Middle/Ring/Little)."
    )
    gaze = spec.get("gaze") or {}
    gaze_parts = [
        f"{name} {float(cfg.get('min', -1)):g}..{float(cfg.get('max', 1)):g}"
        for name, cfg in (gaze.get("controls") or {}).items()
    ]
    lines.append("- gaze: " + ", ".join(gaze_parts) + " (normalized look).")
    lines.append(
        "- expressions: model-provided VRM expression weights 0..1."
    )
    return "\n".join(lines)


def _control_table(spec: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {
        f"{part}.{control}": cfg
        for part, control, cfg in iter_controls(spec)
    }


def _default_joint(control: Mapping[str, Any]) -> float:
    value = control.get("default", 0.0)
    return float(value if _is_number(value) else 0.0)


def hand_curls(
    value: Any,
    hand_library: HandPoseLibrary | None = None,
) -> dict[str, float] | None:
    """Normalize one hand value to a per-finger curl map.

    Accepts a named pose (``"open"``), a full curl map, or a partial map.
    Returns ``None`` when the value is unknown.
    """
    library = hand_library or load_hand_poses()
    if isinstance(value, str):
        curls = library.poses.get(value)
        if curls is None:
            return None
        return {finger: float(curls.get(finger, 0.0)) for finger in FINGER_NAMES}
    if isinstance(value, Mapping):
        out: dict[str, float] = {}
        for finger in FINGER_NAMES:
            raw = value.get(finger, 0.0)
            if not _is_number(raw):
                return None
            out[finger] = _clamp(float(raw), 0.0, 1.0)
        return out
    return None


def _clean_hands(
    value: Any,
    hand_library: HandPoseLibrary,
    warnings: list[str],
) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        warnings.append("hands: must be an object; ignored")
        return {}
    out: dict[str, dict[str, float]] = {}
    for side in _HAND_SIDES:
        if side not in value:
            continue
        curls = hand_curls(value[side], hand_library)
        if curls is None:
            warnings.append(f"hands.{side}: unknown pose or curl; ignored")
            continue
        out[side] = curls
    for key in value:
        if str(key) not in _HAND_SIDES:
            warnings.append(f"hands.{key}: unknown side; ignored")
    return out


def validate_pose(
    pose: Any,
    spec: Mapping[str, Any] | None = None,
    *,
    expressions: Iterable[str] | None = None,
    hand_library: HandPoseLibrary | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Validate and clamp a versioned pose document.

    Returns ``(clean_pose, warnings)``.  Unknown joints are dropped with a
    warning rather than failing the whole pose, so a later LLM cannot break the
    renderer with one bad key.  The output always has the same shape:
    ``{version, joints, hands, expressions, gaze}``.
    """
    spec = spec or load_body_spec()
    library = hand_library or load_hand_poses()
    warnings: list[str] = []
    if not isinstance(pose, Mapping):
        warnings.append("pose: must be an object; using empty pose")
        pose = {}
    version = int(pose.get("version", BODY_SPEC_VERSION) or BODY_SPEC_VERSION)
    if version != BODY_SPEC_VERSION:
        warnings.append(
            f"pose.version {version}: expected {BODY_SPEC_VERSION}; coerced"
        )
    table = _control_table(spec)
    joints_in = pose.get("joints") or {}
    if not isinstance(joints_in, Mapping):
        warnings.append("joints: must be an object; ignored")
        joints_in = {}
    joints: dict[str, float] = {}
    for key, raw in joints_in.items():
        control = table.get(str(key))
        if control is None:
            warnings.append(f"joints.{key}: unknown joint; dropped")
            continue
        if not _is_number(raw):
            warnings.append(f"joints.{key}: not a finite number; dropped")
            continue
        lo = float(control["min"])
        hi = float(control["max"])
        value = float(raw)
        clamped = _clamp(value, lo, hi)
        if clamped != value:
            warnings.append(
                f"joints.{key}: {value:g} clamped to {clamped:g}"
            )
        joints[str(key)] = clamped

    # Step 16c: the head/neck total (relative to the chest) is capped.
    head_clamp = spec.get("head_clamp") or {}
    for axis, limit_raw in head_clamp.items():
        limit = float(limit_raw)
        head = joints.get(f"head.{axis}", 0.0)
        neck = joints.get(f"neck.{axis}", 0.0)
        total = head + neck
        if abs(total) > limit and total != 0.0:
            scale = limit / abs(total)
            joints[f"head.{axis}"] = head * scale
            joints[f"neck.{axis}"] = neck * scale
            warnings.append(
                f"head+neck {axis}: {total:g} clamped to {limit:g}"
            )

    hands = _clean_hands(pose.get("hands"), library, warnings)

    allowed = {str(name) for name in expressions} if expressions is not None else None
    expressions_in = pose.get("expressions") or {}
    if not isinstance(expressions_in, Mapping):
        warnings.append("expressions: must be an object; ignored")
        expressions_in = {}
    expressions_clean: dict[str, float] = {}
    for name, raw in expressions_in.items():
        key = str(name)
        if allowed is not None and key not in allowed:
            warnings.append(f"expressions.{key}: not on this model; dropped")
            continue
        if not _is_number(raw):
            warnings.append(f"expressions.{key}: not a finite number; dropped")
            continue
        value = float(raw)
        clamped = _clamp(value, 0.0, 1.0)
        if clamped != value:
            warnings.append(f"expressions.{key}: {value:g} clamped to {clamped:g}")
        expressions_clean[key] = clamped

    gaze_in = pose.get("gaze") or {}
    if not isinstance(gaze_in, Mapping):
        warnings.append("gaze: must be an object; ignored")
        gaze_in = {}
    gaze: dict[str, float] = {}
    for axis in ("yaw", "pitch"):
        if axis not in gaze_in:
            continue
        raw = gaze_in.get(axis)
        if not _is_number(raw):
            warnings.append(f"gaze.{axis}: not a finite number; dropped")
            continue
        value = float(raw)
        clamped = _clamp(value, -1.0, 1.0)
        if clamped != value:
            warnings.append(f"gaze.{axis}: {value:g} clamped to {clamped:g}")
        gaze[axis] = clamped

    name = pose.get("name")
    clean: dict[str, Any] = {
        "version": BODY_SPEC_VERSION,
        "joints": joints,
        "hands": hands,
        "expressions": expressions_clean,
        "gaze": gaze,
    }
    if isinstance(name, str) and name.strip():
        clean["name"] = name.strip()[:80]
    return clean, warnings


def _hand_bone_degrees(
    curls: Mapping[str, float],
    side: str,
    hand_library: HandPoseLibrary,
    available: set[str] | None,
    missing: list[str] | None = None,
) -> dict[str, dict[str, float]]:
    """Expand one hand's curls to bone Euler degrees.

    Bones absent from ``available`` are skipped individually and recorded in
    ``missing`` so the caller can surface a visible notice.
    """
    out: dict[str, dict[str, float]] = {}
    axis = hand_library.axis
    sign = hand_library.sign
    chains = {
        "Thumb": (("ThumbMetacarpal", "Metacarpal"),
                  ("ThumbProximal", "Proximal"),
                  ("ThumbDistal", "Distal")),
        "Index": (("Proximal", "Proximal"), ("Intermediate", "Intermediate"),
                  ("Distal", "Distal")),
        "Middle": (("Proximal", "Proximal"), ("Intermediate", "Intermediate"),
                   ("Distal", "Distal")),
        "Ring": (("Proximal", "Proximal"), ("Intermediate", "Intermediate"),
                 ("Distal", "Distal")),
        "Little": (("Proximal", "Proximal"), ("Intermediate", "Intermediate"),
                   ("Distal", "Distal")),
    }
    for finger, joints in chains.items():
        curl = float(curls.get(finger, 0.0))
        for joint_key, suffix in joints:
            bone = f"{side}{finger}{suffix}"
            if available is not None and bone not in available:
                if missing is not None:
                    missing.append(
                        f"hands.{side}.{finger}: humanoid bone {bone!r} "
                        "missing from this model; skipped"
                    )
                continue
            degrees = curl * float(
                hand_library.joint_max_deg.get(joint_key, 0.0)
            )
            if degrees == 0.0:
                continue
            radians = math.radians(sign * degrees)
            out[bone] = {
                "x": radians if axis == "x" else 0.0,
                "y": radians if axis == "y" else 0.0,
                "z": radians if axis == "z" else 0.0,
            }
    return out


def pose_to_bone_degrees(
    pose: Mapping[str, Any],
    spec: Mapping[str, Any] | None = None,
    *,
    hand_library: HandPoseLibrary | None = None,
    available: set[str] | None = None,
    notices: list[str] | None = None,
) -> dict[str, dict[str, float]]:
    """Expand a validated pose to ``{bone: {x, y, z}}`` Euler degrees.

    This is the exact numeric contract shared with ``pose_engine.js``: the
    returned values are offsets relative to the rest pose.  When ``available``
    omits a referenced humanoid bone, only that bone is skipped and a visible
    notice is recorded (``notices``) or logged.
    """
    spec = spec or load_body_spec()
    library = hand_library or load_hand_poses()
    table = _control_table(spec)
    bones: dict[str, dict[str, float]] = {}
    missing: list[str] = []
    joints = pose.get("joints") or {}
    if isinstance(joints, Mapping):
        for key, raw in joints.items():
            control = table.get(str(key))
            if control is None or not _is_number(raw):
                continue
            value = float(raw)
            for mapping in control.get("bones") or []:
                if not isinstance(mapping, Mapping):
                    continue
                bone = str(mapping.get("bone", ""))
                axis = str(mapping.get("axis", "x"))
                if not bone or axis not in ("x", "y", "z"):
                    continue
                if available is not None and bone not in available:
                    missing.append(
                        f"joints.{key}: humanoid bone {bone!r} "
                        "missing from this model; skipped"
                    )
                    continue
                amount = value * float(mapping.get("sign", 1.0)) * float(
                    mapping.get("weight", 1.0)
                )
                axes = bones.setdefault(bone, {"x": 0.0, "y": 0.0, "z": 0.0})
                axes[axis] += amount

    hands = pose.get("hands") or {}
    if isinstance(hands, Mapping):
        for side in _HAND_SIDES:
            curls = hands.get(side)
            if not isinstance(curls, Mapping):
                continue
            for bone, axes in _hand_bone_degrees(
                curls, side, library, available, missing
            ).items():
                out = bones.setdefault(bone, {"x": 0.0, "y": 0.0, "z": 0.0})
                for axis in ("x", "y", "z"):
                    out[axis] += math.degrees(axes[axis])
    _emit_missing_bone_notices(missing, notices)
    return bones


def _rest_axes(
    rest_pose: Mapping[str, Any] | None,
) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    if not isinstance(rest_pose, Mapping):
        return out
    for bone, axes in rest_pose.items():
        if not isinstance(bone, str) or not isinstance(axes, Mapping):
            continue
        out[bone] = {
            axis: float(value)
            for axis, value in axes.items()
            if axis in ("x", "y", "z") and _is_number(value)
        }
    return out


def compose_bone_degrees(
    pose: Mapping[str, Any],
    rest_pose: Mapping[str, Any] | None = None,
    spec: Mapping[str, Any] | None = None,
    *,
    hand_library: HandPoseLibrary | None = None,
    available: set[str] | None = None,
    notices: list[str] | None = None,
) -> dict[str, dict[str, float]]:
    """Add the rest pose and apply the Step 16e per-arm-joint clamp.

    ``rest_pose`` is degree-based here (the renderer converts to radians at the
    wire boundary).  The returned values are absolute local Euler degrees.
    Bones absent from ``available`` are skipped with a visible notice.
    """
    spec = spec or load_body_spec()
    offsets = pose_to_bone_degrees(
        pose,
        spec,
        hand_library=hand_library,
        available=available,
        notices=notices,
    )
    rest = _rest_axes(rest_pose)
    limits = spec.get("arm_limits") or {}
    out: dict[str, dict[str, float]] = {}
    missing_rest: list[str] = []
    for bone in set(offsets) | set(rest):
        if available is not None and bone not in available:
            if bone in rest:
                missing_rest.append(
                    f"rest_pose: humanoid bone {bone!r} "
                    "missing from this model; skipped"
                )
            continue
        axes = {"x": 0.0, "y": 0.0, "z": 0.0}
        for axis in ("x", "y", "z"):
            axes[axis] = float(rest.get(bone, {}).get(axis, 0.0)) + float(
                offsets.get(bone, {}).get(axis, 0.0)
            )
        joint = ""
        for suffix in ("UpperArm", "LowerArm", "Hand"):
            if bone.endswith(suffix):
                joint = suffix
                break
        if joint and joint in limits:
            limit = limits[joint]
            for axis in ("x", "y", "z"):
                hi = float(limit.get(axis, 180.0))
                axes[axis] = _clamp(axes[axis], -hi, hi)
        out[bone] = axes
    _emit_missing_bone_notices(sorted(missing_rest), notices)
    return out


def _ease(name: str, u: float) -> float:
    u = _clamp(u, 0.0, 1.0)
    if name == "step":
        return 0.0 if u < 1.0 else 1.0
    if name == "ease_in":
        return u * u
    if name == "ease_out":
        return 1.0 - (1.0 - u) * (1.0 - u)
    if name == "smooth":
        return u * u * (3.0 - 2.0 * u)
    return u


def normalize_timeline(data: Any) -> dict[str, Any]:
    """Accept a key list or a versioned timeline object; return the object."""
    if isinstance(data, list):
        return {"version": BODY_SPEC_VERSION, "keys": list(data)}
    if not isinstance(data, Mapping):
        raise BodySpecError("Timeline must be a list or an object")
    keys = data.get("keys")
    if not isinstance(keys, (list, tuple)):
        raise BodySpecError("Timeline needs a 'keys' list")
    out: dict[str, Any] = {
        "version": int(data.get("version", BODY_SPEC_VERSION) or BODY_SPEC_VERSION),
        "keys": list(keys),
    }
    for key in ("name", "description", "tags", "when_to_use"):
        if key in data:
            out[key] = data[key]
    return out


def validate_timeline(
    data: Any,
    spec: Mapping[str, Any] | None = None,
    *,
    expressions: Iterable[str] | None = None,
    hand_library: HandPoseLibrary | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Validate every keyframe pose and sort the timeline by time."""
    spec = spec or load_body_spec()
    timeline = normalize_timeline(data)
    warnings: list[str] = []
    if timeline.get("version") != BODY_SPEC_VERSION:
        warnings.append(
            f"timeline.version {timeline.get('version')!r}: expected "
            f"{BODY_SPEC_VERSION}; coerced"
        )
        timeline["version"] = BODY_SPEC_VERSION
    clean_keys: list[dict[str, Any]] = []
    for index, key in enumerate(timeline.get("keys", [])):
        if not isinstance(key, Mapping):
            warnings.append(f"keys[{index}]: not an object; dropped")
            continue
        t = key.get("t")
        if not _is_number(t) or float(t) < 0.0:
            warnings.append(f"keys[{index}].t: invalid; dropped")
            continue
        ease = str(key.get("ease", "smooth") or "smooth")
        if ease not in _EASE_NAMES:
            warnings.append(f"keys[{index}].ease {ease!r}: using smooth")
            ease = "smooth"
        pose, pose_warnings = validate_pose(
            key.get("pose") or {},
            spec,
            expressions=expressions,
            hand_library=hand_library,
        )
        warnings.extend(f"keys[{index}].{w}" for w in pose_warnings)
        clean_keys.append({"t": float(t), "ease": ease, "pose": pose})
    clean_keys.sort(key=lambda item: item["t"])
    if not clean_keys:
        warnings.append("timeline has no valid keys")
        clean_keys = [
            {
                "t": 0.0,
                "ease": "smooth",
                "pose": validate_pose({}, spec, hand_library=hand_library)[0],
            }
        ]
    timeline["keys"] = clean_keys
    timeline["duration"] = float(clean_keys[-1]["t"])
    return timeline, warnings


def _pose_vector(
    pose: Mapping[str, Any],
    spec: Mapping[str, Any],
) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
    """Flatten a pose to joint, expression and gaze scalars."""
    joints = {
        f"{part}.{control}": _default_joint(cfg)
        for part, control, cfg in iter_controls(spec)
    }
    for key, value in (pose.get("joints") or {}).items():
        if key in joints and _is_number(value):
            joints[key] = float(value)
    expressions: dict[str, float] = {}
    for name, value in (pose.get("expressions") or {}).items():
        if _is_number(value):
            expressions[str(name)] = float(value)
    gaze = {"yaw": 0.0, "pitch": 0.0}
    for axis in gaze:
        value = (pose.get("gaze") or {}).get(axis)
        if _is_number(value):
            gaze[axis] = float(value)
    return joints, expressions, gaze


def _hands_as_curls(
    pose: Mapping[str, Any],
    hand_library: HandPoseLibrary,
) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for side in _HAND_SIDES:
        curls = hand_curls((pose.get("hands") or {}).get(side), hand_library)
        if curls is not None:
            out[side] = curls
    return out


def sample_timeline(
    timeline: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    t: float,
    spec: Mapping[str, Any] | None = None,
    *,
    hand_library: HandPoseLibrary | None = None,
) -> dict[str, Any]:
    """Sample a validated (or raw) timeline at time ``t`` seconds.

    Joints, expressions and gaze interpolate linearly with the key's ease;
    hands interpolate per-finger curls so named poses blend instead of popping.
    """
    spec = spec or load_body_spec()
    library = hand_library or load_hand_poses()
    timeline = normalize_timeline(timeline)
    keys = timeline.get("keys") or []
    if not keys:
        return validate_pose({}, spec, hand_library=library)[0]
    t = float(t)
    if t <= float(keys[0]["t"]):
        return validate_pose(
            keys[0].get("pose") or {}, spec, hand_library=library
        )[0]
    if t >= float(keys[-1]["t"]):
        return validate_pose(
            keys[-1].get("pose") or {}, spec, hand_library=library
        )[0]
    index = 0
    for i in range(len(keys) - 1):
        if float(keys[i]["t"]) <= t <= float(keys[i + 1]["t"]):
            index = i
            break
    a = keys[index]
    b = keys[index + 1]
    span = float(b["t"]) - float(a["t"]) or 1.0
    u = _ease(str(b.get("ease", "smooth")), (t - float(a["t"])) / span)
    pa = validate_pose(a.get("pose") or {}, spec, hand_library=library)[0]
    pb = validate_pose(b.get("pose") or {}, spec, hand_library=library)[0]
    ja, ea, ga = _pose_vector(pa, spec)
    jb, eb, gb = _pose_vector(pb, spec)
    joints = {
        key: ja.get(key, 0.0) + (jb.get(key, 0.0) - ja.get(key, 0.0)) * u
        for key in ja
    }
    expressions = {
        key: ea.get(key, 0.0) + (eb.get(key, 0.0) - ea.get(key, 0.0)) * u
        for key in set(ea) | set(eb)
    }
    gaze = {
        axis: ga[axis] + (gb[axis] - ga[axis]) * u for axis in ("yaw", "pitch")
    }
    ha = _hands_as_curls(pa, library)
    hb = _hands_as_curls(pb, library)
    hands: dict[str, dict[str, float]] = {}
    for side in _HAND_SIDES:
        ca = ha.get(side) or {finger: 0.0 for finger in FINGER_NAMES}
        cb = hb.get(side) or ca
        hands[side] = {
            finger: float(ca.get(finger, 0.0))
            + (float(cb.get(finger, 0.0)) - float(ca.get(finger, 0.0))) * u
            for finger in FINGER_NAMES
        }
    pose = {
        "version": BODY_SPEC_VERSION,
        "joints": joints,
        "hands": hands,
        "expressions": expressions,
        "gaze": gaze,
    }
    return validate_pose(pose, spec, hand_library=library)[0]


def limit_pose_speed(
    previous: Mapping[str, Any],
    current: Mapping[str, Any],
    dt: float,
    max_speed_deg_s: float = 540.0,
) -> dict[str, Any]:
    """Scale one sampled step so no joint moves faster than ``max_speed``.

    Only joints are rate-limited; gaze and expressions are normalized and
    already smooth.  Returns a new pose with the same shape as ``current``.
    """
    dt = max(0.0, float(dt))
    if dt <= 0.0 or max_speed_deg_s <= 0.0:
        return dict(current)
    limit = float(max_speed_deg_s) * dt
    prev = previous.get("joints") or {}
    joints = dict(current.get("joints") or {})
    largest = 0.0
    for key, value in joints.items():
        if not _is_number(value):
            continue
        largest = max(largest, abs(float(value) - float(prev.get(key, 0.0))))
    if largest <= limit or largest == 0.0:
        return dict(current)
    scale = limit / largest
    joints = {
        key: float(prev.get(key, 0.0))
        + (float(value) - float(prev.get(key, 0.0))) * scale
        if _is_number(value)
        else value
        for key, value in joints.items()
    }
    out = dict(current)
    out["joints"] = joints
    return out


def _vec3_distance(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(
        (float(a[0]) - float(b[0])) ** 2
        + (float(a[1]) - float(b[1])) ** 2
        + (float(a[2]) - float(b[2])) ** 2
    )


def collision_violations(
    positions: Mapping[str, Sequence[float]],
    spec: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Check hand/arm bones against the head and torso in world space.

    ``positions`` maps normalized humanoid bone names to ``[x, y, z]`` in
    metres.  The thresholds are the Step 16e test values (50 mm head, 40 mm
    torso).  Returns a list of ``{a, b, distance, threshold}`` violations.
    """
    spec = spec or load_body_spec()
    cfg = spec.get("collision") or {}
    head_limit = float(cfg.get("head_clearance_m", 0.05))
    torso_limit = float(cfg.get("torso_clearance_m", 0.04))
    head_bones = ("head", "neck")
    torso_bones = ("chest", "upperChest", "hips")
    arm_suffixes = (
        "UpperArm", "LowerArm", "Hand",
        "IndexDistal", "MiddleDistal", "RingDistal", "LittleDistal",
        "ThumbDistal",
    )
    arm_bones = [
        f"{side}{suffix}"
        for side in _HAND_SIDES
        for suffix in arm_suffixes
    ]
    out: list[dict[str, Any]] = []
    for arm in arm_bones:
        if arm not in positions:
            continue
        for target, limit in (
            *((bone, head_limit) for bone in head_bones),
            *((bone, torso_limit) for bone in torso_bones),
        ):
            if target not in positions:
                continue
            distance = _vec3_distance(positions[arm], positions[target])
            if distance < limit:
                out.append(
                    {
                        "a": arm,
                        "b": target,
                        "distance": round(distance, 5),
                        "threshold": limit,
                    }
                )
    return out
