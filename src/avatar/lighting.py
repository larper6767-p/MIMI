"""Pure-Python lighting state for the VRM renderer.

The four key-light controls mirror VRoid Photo Booth's directional light:
horizontal angle (turn left/right around the model), vertical angle (above
or below the horizon), intensity, and color.  Three support-light intensities
(ambient hemisphere, front fill, and back rim) let the panel compensate for
over-bright MToon materials without flattening the shading.

Angles are degrees.  ``0`` horizontal is the camera/front of the model, and
positive vertical raises the light above the horizon.  Keeping this module
Qt-free lets the app, the control-panel bridge, and tests share one set of
clamping and fallback rules.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Mapping

__all__ = [
    "DEFAULT_LIGHTING",
    "HORIZONTAL_MIN",
    "HORIZONTAL_MAX",
    "VERTICAL_MIN",
    "VERTICAL_MAX",
    "INTENSITY_MIN",
    "INTENSITY_MAX",
    "AMBIENT_MIN",
    "AMBIENT_MAX",
    "FILL_MIN",
    "FILL_MAX",
    "RIM_MIN",
    "RIM_MAX",
    "DEFAULT_HORIZONTAL_ANGLE",
    "DEFAULT_VERTICAL_ANGLE",
    "DEFAULT_INTENSITY",
    "DEFAULT_COLOR",
    "DEFAULT_AMBIENT_INTENSITY",
    "DEFAULT_FILL_INTENSITY",
    "DEFAULT_RIM_INTENSITY",
    "DEFAULT_AMBIENT_GROUND",
    "VrmLighting",
    "normalize_lighting",
]

HORIZONTAL_MIN, HORIZONTAL_MAX = -180.0, 180.0
VERTICAL_MIN, VERTICAL_MAX = -90.0, 90.0
INTENSITY_MIN, INTENSITY_MAX = 0.0, 2.0
AMBIENT_MIN, AMBIENT_MAX = 0.0, 2.0
FILL_MIN, FILL_MAX = 0.0, 2.0
RIM_MIN, RIM_MAX = 0.0, 2.0

# Balanced against MIMI2's pale MToon materials: the old static rig summed to
# far more light than the shader's toon ramp could show, clipping whites to
# flat white.  These values keep highlights below clipping while preserving
# the VRoid-style upper-left key and cool shadow side.
DEFAULT_HORIZONTAL_ANGLE = -32.0
DEFAULT_VERTICAL_ANGLE = 32.0
DEFAULT_INTENSITY = 1.15
DEFAULT_COLOR = "#ffffff"
DEFAULT_AMBIENT_INTENSITY = 0.40
DEFAULT_FILL_INTENSITY = 0.12
DEFAULT_RIM_INTENSITY = 0.35
DEFAULT_AMBIENT_GROUND = "#3b3f4d"

DEFAULT_LIGHTING: dict[str, Any] = {
    "horizontal_angle": DEFAULT_HORIZONTAL_ANGLE,
    "vertical_angle": DEFAULT_VERTICAL_ANGLE,
    "intensity": DEFAULT_INTENSITY,
    "color": DEFAULT_COLOR,
    "ambient_intensity": DEFAULT_AMBIENT_INTENSITY,
    "fill_intensity": DEFAULT_FILL_INTENSITY,
    "rim_intensity": DEFAULT_RIM_INTENSITY,
}

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def _finite(value: Any, default: float) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _number(value: Any, default: float, low: float, high: float) -> float:
    return _clamp(_finite(value, default), low, high)


def _color(value: Any, default: str) -> str:
    if isinstance(value, str) and _HEX_COLOR_RE.fullmatch(value.strip()):
        return value.strip().lower()
    return default


@dataclass(frozen=True, slots=True)
class VrmLighting:
    """One complete VRM lighting rig, clamped to the supported ranges."""

    horizontal_angle: float = DEFAULT_HORIZONTAL_ANGLE
    vertical_angle: float = DEFAULT_VERTICAL_ANGLE
    intensity: float = DEFAULT_INTENSITY
    color: str = DEFAULT_COLOR
    ambient_intensity: float = DEFAULT_AMBIENT_INTENSITY
    fill_intensity: float = DEFAULT_FILL_INTENSITY
    rim_intensity: float = DEFAULT_RIM_INTENSITY

    def clamped(self) -> "VrmLighting":
        return VrmLighting(
            horizontal_angle=_number(
                self.horizontal_angle,
                DEFAULT_HORIZONTAL_ANGLE,
                HORIZONTAL_MIN,
                HORIZONTAL_MAX,
            ),
            vertical_angle=_number(
                self.vertical_angle,
                DEFAULT_VERTICAL_ANGLE,
                VERTICAL_MIN,
                VERTICAL_MAX,
            ),
            intensity=_number(
                self.intensity, DEFAULT_INTENSITY, INTENSITY_MIN, INTENSITY_MAX
            ),
            color=_color(self.color, DEFAULT_COLOR),
            ambient_intensity=_number(
                self.ambient_intensity,
                DEFAULT_AMBIENT_INTENSITY,
                AMBIENT_MIN,
                AMBIENT_MAX,
            ),
            fill_intensity=_number(
                self.fill_intensity,
                DEFAULT_FILL_INTENSITY,
                FILL_MIN,
                FILL_MAX,
            ),
            rim_intensity=_number(
                self.rim_intensity,
                DEFAULT_RIM_INTENSITY,
                RIM_MIN,
                RIM_MAX,
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        view = self.clamped()
        return {
            "horizontal_angle": view.horizontal_angle,
            "vertical_angle": view.vertical_angle,
            "intensity": view.intensity,
            "color": view.color,
            "ambient_intensity": view.ambient_intensity,
            "fill_intensity": view.fill_intensity,
            "rim_intensity": view.rim_intensity,
        }

    def to_command(self) -> dict[str, Any]:
        """Payload for the ``set_lighting`` VRM protocol command."""
        return self.to_dict()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "VrmLighting":
        return normalize_lighting(data)

    @classmethod
    def from_config(cls, data: Any = None) -> "VrmLighting":
        return normalize_lighting(data)


def normalize_lighting(data: Any = None) -> VrmLighting:
    """Merge a config mapping over defaults and clamp every field."""
    if isinstance(data, VrmLighting):
        return data.clamped()
    raw: Mapping[str, Any] = data if isinstance(data, Mapping) else {}
    return VrmLighting(
        horizontal_angle=_number(
            raw.get("horizontal_angle"),
            DEFAULT_HORIZONTAL_ANGLE,
            HORIZONTAL_MIN,
            HORIZONTAL_MAX,
        ),
        vertical_angle=_number(
            raw.get("vertical_angle"),
            DEFAULT_VERTICAL_ANGLE,
            VERTICAL_MIN,
            VERTICAL_MAX,
        ),
        intensity=_number(
            raw.get("intensity"), DEFAULT_INTENSITY, INTENSITY_MIN, INTENSITY_MAX
        ),
        color=_color(raw.get("color"), DEFAULT_COLOR),
        ambient_intensity=_number(
            raw.get("ambient_intensity"),
            DEFAULT_AMBIENT_INTENSITY,
            AMBIENT_MIN,
            AMBIENT_MAX,
        ),
        fill_intensity=_number(
            raw.get("fill_intensity"),
            DEFAULT_FILL_INTENSITY,
            FILL_MIN,
            FILL_MAX,
        ),
        rim_intensity=_number(
            raw.get("rim_intensity"),
            DEFAULT_RIM_INTENSITY,
            RIM_MIN,
            RIM_MAX,
        ),
    )
