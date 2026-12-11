"""Pure VRM camera-view state (Phase 2, Step 12c).

Kept free of Qt so the app, the renderer, and unit tests share the same
clamping rules.  ``yaw`` is degrees around the model (0 = front), ``pitch`` is
degrees above the horizon, and ``zoom`` is a distance multiplier (smaller is
closer).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

__all__ = [
    "DEFAULT_FOV",
    "DEFAULT_PITCH",
    "DEFAULT_YAW",
    "DEFAULT_ZOOM",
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

PITCH_MIN = -35.0
PITCH_MAX = 50.0
ZOOM_MIN = 0.45
ZOOM_MAX = 2.2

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


@dataclass(frozen=True, slots=True)
class VrmView:
    """One orbit camera view."""

    yaw: float = DEFAULT_YAW
    pitch: float = DEFAULT_PITCH
    zoom: float = DEFAULT_ZOOM

    def clamped(self) -> "VrmView":
        return VrmView(
            yaw=_wrap_yaw(_finite(self.yaw, DEFAULT_YAW)),
            pitch=_clamp(_finite(self.pitch, DEFAULT_PITCH), PITCH_MIN, PITCH_MAX),
            zoom=_clamp(_finite(self.zoom, DEFAULT_ZOOM), ZOOM_MIN, ZOOM_MAX),
        )

    def orbited(self, dx: float, dy: float) -> "VrmView":
        """Orbit by a drag delta in pixels."""
        return VrmView(
            self.yaw + float(dx) * _ORBIT_SENSITIVITY,
            self.pitch + float(dy) * _ORBIT_SENSITIVITY,
            self.zoom,
        ).clamped()

    def zoomed(self, steps: int) -> "VrmView":
        """Zoom by wheel notches (positive = closer)."""
        return VrmView(
            self.yaw,
            self.pitch,
            self.zoom * (_ZOOM_STEP ** int(steps)),
        ).clamped()

    def with_yaw(self, yaw: float) -> "VrmView":
        return VrmView(yaw, self.pitch, self.zoom).clamped()

    def to_dict(self) -> dict[str, float]:
        view = self.clamped()
        return {"yaw": view.yaw, "pitch": view.pitch, "zoom": view.zoom}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "VrmView":
        data = data or {}
        return cls(
            _finite(data.get("yaw"), DEFAULT_YAW),
            _finite(data.get("pitch"), DEFAULT_PITCH),
            _finite(data.get("zoom"), DEFAULT_ZOOM),
        ).clamped()
