"""Renderer-agnostic avatar intent vocabulary (Phase 1).

The intent vocabulary is the contract between the brain / behaviour director
and the avatar renderer.  VRM is the implementation; the sprite fallback has no
intent write path.

Units and ranges are documented here and in
``READMES/VRM_PHASE1_INVENTORY.md``.  Left/right is always the character's own
(anatomical) left/right, matching VRM's humanoid bone names.

Sign conventions (renderer-independent):
    yaw   +  turn toward the character's left
    pitch +  chin up / rotate back (head, face, body, chest, shoulders)
    roll  +  tilt toward the character's left shoulder
    eyes.x +  gaze toward the character's left
    eyes.y +  look up

Every renderer owns its own sign map.  Nothing in this module knows native
parameter names or signs; that belongs in ``config/avatar_maps/vrm.json``.
"""

from __future__ import annotations

from dataclasses import dataclass

HEAD_YAW = "head.yaw"
HEAD_PITCH = "head.pitch"
HEAD_ROLL = "head.roll"

FACE_YAW = "face.yaw"
FACE_PITCH = "face.pitch"
FACE_ROLL = "face.roll"

BODY_YAW = "body.yaw"
BODY_PITCH = "body.pitch"
BODY_ROLL = "body.roll"

CHEST_YAW = "chest.yaw"
CHEST_PITCH = "chest.pitch"

SHOULDERS_YAW = "shoulders.yaw"
SHOULDERS_PITCH = "shoulders.pitch"

EYES_X = "eyes.x"
EYES_Y = "eyes.y"

EYE_LEFT_OPEN = "eye.left.open"
EYE_RIGHT_OPEN = "eye.right.open"
EYE_LEFT_SMILE = "eye.left.smile"
EYE_RIGHT_SMILE = "eye.right.smile"

MOUTH_OPEN = "mouth.open"
MOUTH_SMILE = "mouth.smile"
MOUTH_TONGUE_OUT = "mouth.tongue_out"

BREATH = "breath"

_DEG = "degrees"
_NORM = "normalized"


@dataclass(frozen=True, slots=True)
class IntentSpec:
    """Unit and inclusive range for one semantic intent."""

    unit: str
    min_value: float
    max_value: float
    description: str


INTENTS: dict[str, IntentSpec] = {
    HEAD_YAW: IntentSpec(_DEG, -30.0, 30.0, "+ = character's left"),
    HEAD_PITCH: IntentSpec(_DEG, -30.0, 30.0, "+ = chin up / rotate back"),
    HEAD_ROLL: IntentSpec(_DEG, -30.0, 30.0, "+ = toward character's left shoulder"),
    FACE_YAW: IntentSpec(_DEG, -30.0, 30.0, "face/head-skin yaw"),
    FACE_PITCH: IntentSpec(_DEG, -30.0, 30.0, "+ = chin up / rotate back"),
    FACE_ROLL: IntentSpec(_DEG, -30.0, 30.0, "face/head-skin roll"),
    BODY_YAW: IntentSpec(_DEG, -10.0, 10.0, "+ = character's left"),
    BODY_PITCH: IntentSpec(_DEG, -10.0, 10.0, "+ = chin up / rotate back; lean-in is negative"),
    BODY_ROLL: IntentSpec(_DEG, -10.0, 10.0, "+ = toward character's left shoulder"),
    CHEST_YAW: IntentSpec(_DEG, -10.0, 10.0, "+ = character's left"),
    CHEST_PITCH: IntentSpec(_DEG, -10.0, 10.0, "+ = chin up / rotate back; lean-in is negative"),
    SHOULDERS_YAW: IntentSpec(_DEG, -10.0, 10.0, "+ = character's left"),
    SHOULDERS_PITCH: IntentSpec(_DEG, -10.0, 10.0, "+ = chin up / rotate back"),
    EYES_X: IntentSpec(_NORM, -1.0, 1.0, "+ = character's left"),
    EYES_Y: IntentSpec(_NORM, -1.0, 1.0, "+ = up"),
    EYE_LEFT_OPEN: IntentSpec(_NORM, 0.0, 1.9, "1.0 = normally open; >1.0 = wide"),
    EYE_RIGHT_OPEN: IntentSpec(_NORM, 0.0, 1.9, "1.0 = normally open; >1.0 = wide"),
    EYE_LEFT_SMILE: IntentSpec(_NORM, 0.0, 1.0, "character's left eye smile"),
    EYE_RIGHT_SMILE: IntentSpec(_NORM, 0.0, 1.0, "character's right eye smile"),
    MOUTH_OPEN: IntentSpec(_NORM, 0.0, 1.0, "0 = closed, 1 = open"),
    MOUTH_SMILE: IntentSpec(_NORM, -1.0, 1.0, "-1 = frown/sad, +1 = smile"),
    MOUTH_TONGUE_OUT: IntentSpec(_NORM, 0.0, 1.0, "0 = hidden, 1 = out"),
    BREATH: IntentSpec(_NORM, 0.0, 1.0, "0 = exhaled, 1 = inhaled"),
}


def all_intents() -> tuple[str, ...]:
    """Return every semantic intent name in a stable order."""
    return tuple(INTENTS)


def intent_spec(name: str) -> IntentSpec | None:
    """Return the spec for *name*, or None if it is unknown."""
    return INTENTS.get(name)


def clamp_intent(name: str, value: float) -> float:
    """Clamp *value* to the intent's documented range.

    Unknown names are returned unchanged; renderer maps drop them.
    """
    v = float(value)
    spec = INTENTS.get(name)
    if spec is None:
        return v
    if v < spec.min_value:
        return spec.min_value
    if v > spec.max_value:
        return spec.max_value
    return v
