"""Pure VRM camera-view state (Phase 2, Step 12c / 16c).

Kept free of Qt so the app, the renderer, and unit tests share the same
clamping rules.  ``yaw`` is degrees around the model (0 = front), ``pitch`` is
degrees above the horizon, and ``zoom`` is a distance multiplier (smaller is
closer).  ``pan_x``/``pan_y``/``pan_z`` shift the orbit target away from the
framing centre in world units of ``base_distance`` (the calibrated framing
distance) along the camera's screen-right, screen-up and view direction.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping

__all__ = [
    "DEFAULT_FOV",
    "DEFAULT_PITCH",
    "DEFAULT_YAW",
    "DEFAULT_ZOOM",
    "PAN_LIMIT",
    "PITCH_MAX",
    "PITCH_MIN",
    "ZOOM_MAX",
    "ZOOM_MIN",
    "VrmView",
]

DEFAULT_YAW = 11.0
DEFAULT_PITCH = 3.0
DEFAULT_ZOOM = 1.0
DEFAULT_FOV = 38.0

# Step 16c: allow a full over-the-top orbit and face-filling zoom.
PITCH_MIN = -80.0
PITCH_MAX = 80.0
ZOOM_MIN = 0.08
ZOOM_MAX = 2.2
# Pan is expressed in framing distances so it survives a model swap.  0.4
# keeps the framing centre at most just outside the viewport at full-body
# zoom, so she can be moved but not lost.
PAN_LIMIT = 0.4

_ORBIT_SENSITIVITY = 0.5
_ZOOM_STEP = 0.9


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def _finite(value: Any, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number == number and abs(number) != float("inf") else default


def _wrap_yaw(value: float) -> float:
    """Wrap yaw into [-180, 180) so a full 360-degree orbit stays bounded."""
    return ((value + 180.0) % 360.0) - 180.0


def _clamp_pan(pan_x: float, pan_y: float, pan_z: float) -> tuple[float, float, float]:
    length = math.hypot(pan_x, pan_y, pan_z)
    if length > PAN_LIMIT and length > 0.0:
        scale = PAN_LIMIT / length
        return pan_x * scale, pan_y * scale, pan_z * scale
    return pan_x, pan_y, pan_z


@dataclass(frozen=True, slots=True)
class VrmView:
    """One orbit camera view."""

    yaw: float = DEFAULT_YAW
    pitch: float = DEFAULT_PITCH
    zoom: float = DEFAULT_ZOOM
    pan_x: float = 0.0
    pan_y: float = 0.0
    pan_z: float = 0.0

    def clamped(self) -> "VrmView":
        pan_x, pan_y, pan_z = _clamp_pan(
            _finite(self.pan_x, 0.0),
            _finite(self.pan_y, 0.0),
            _finite(self.pan_z, 0.0),
        )
        return VrmView(
            yaw=_wrap_yaw(_finite(self.yaw, DEFAULT_YAW)),
            pitch=_clamp(_finite(self.pitch, DEFAULT_PITCH), PITCH_MIN, PITCH_MAX),
            zoom=_clamp(_finite(self.zoom, DEFAULT_ZOOM), ZOOM_MIN, ZOOM_MAX),
            pan_x=pan_x,
            pan_y=pan_y,
            pan_z=pan_z,
        )

    def orbited(self, dx: float, dy: float) -> "VrmView":
        """Orbit by a drag delta in pixels."""
        return VrmView(
            self.yaw + float(dx) * _ORBIT_SENSITIVITY,
            self.pitch + float(dy) * _ORBIT_SENSITIVITY,
            self.zoom,
            self.pan_x,
            self.pan_y,
            self.pan_z,
        ).clamped()

    def zoomed(self, steps: int) -> "VrmView":
        """Zoom by wheel notches (positive = closer, centre-locked)."""
        return VrmView(
            self.yaw,
            self.pitch,
            self.zoom * (_ZOOM_STEP ** int(steps)),
            self.pan_x,
            self.pan_y,
            self.pan_z,
        ).clamped()

    def panned_screen(
        self,
        dx: float,
        dy: float,
        viewport_height: float,
        fov: float = DEFAULT_FOV,
    ) -> "VrmView":
        """Pan the model with a screen-space drag (Step 16c).

        ``dx``/``dy`` are pixels in the render surface.  The target is moved
        the opposite way, so the model follows the cursor.  The conversion is
        independent of the framing distance: one viewport height equals
        ``2 * zoom * tan(fov/2)`` framing units.
        """
        height = max(_finite(viewport_height, 1.0), 1.0)
        yaw = math.radians(self.yaw)
        pitch = math.radians(self.pitch)
        units = 2.0 * self.zoom * math.tan(math.radians(fov) / 2.0) / height
        # Screen-right and screen-up in world space for this orbit.
        right = (math.cos(yaw), 0.0, -math.sin(yaw))
        up = (
            -math.sin(pitch) * math.sin(yaw),
            math.cos(pitch),
            -math.sin(pitch) * math.cos(yaw),
        )
        x = _finite(dx, 0.0) * units
        y = _finite(dy, 0.0) * units
        return VrmView(
            self.yaw,
            self.pitch,
            self.zoom,
            self.pan_x - x * right[0] + y * up[0],
            self.pan_y - x * right[1] + y * up[1],
            self.pan_z - x * right[2] + y * up[2],
        ).clamped()

    def with_yaw(self, yaw: float) -> "VrmView":
        return VrmView(
            yaw, self.pitch, self.zoom, self.pan_x, self.pan_y, self.pan_z
        ).clamped()

    def with_pan(
        self, pan_x: float, pan_y: float, pan_z: float = 0.0
    ) -> "VrmView":
        return VrmView(
            self.yaw, self.pitch, self.zoom, pan_x, pan_y, pan_z
        ).clamped()

    def to_dict(self) -> dict[str, float]:
        view = self.clamped()
        return {
            "yaw": view.yaw,
            "pitch": view.pitch,
            "zoom": view.zoom,
            "pan_x": view.pan_x,
            "pan_y": view.pan_y,
            "pan_z": view.pan_z,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "VrmView":
        data = data or {}
        return cls(
            _finite(data.get("yaw"), DEFAULT_YAW),
            _finite(data.get("pitch"), DEFAULT_PITCH),
            _finite(data.get("zoom"), DEFAULT_ZOOM),
            _finite(data.get("pan_x"), 0.0),
            _finite(data.get("pan_y"), 0.0),
            _finite(data.get("pan_z"), 0.0),
        ).clamped()
