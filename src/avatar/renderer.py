"""Renderer abstraction for the avatar layer (Phase 1).

The app talks to a renderer through this protocol.  ``Live2DWidget`` is the
first structural implementation; the Phase 2 VRM renderer will implement the
same surface.  The protocol is deliberately pure Python: it imports only
``core.framing`` and typing, never Qt, OpenGL, or the Live2D runtime.

Qt geometry (``setGeometry``, ``x``, ``y``, ``setMouseTracking``) is **not**
part of this protocol.  The app still owns the widget for layout; the protocol
covers rendering, interaction, speech, body actions, and motion control.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from core.framing import Frame

__all__ = ["AvatarRenderer", "Capabilities"]


@dataclass
class Capabilities:
    """What a renderer can currently do, for capability-aware callers.

    The lists default to empty and the flags to ``False`` so a partially
    initialised renderer can still answer safely.  ``model_id`` is a stable
    identifier for the loaded model (a path, a hash, or another renderer-owned
    id); ``meta`` carries renderer-specific extras without widening this
    contract.
    """

    renderer: str = ""
    model_id: str = ""
    moods: list[str] = field(default_factory=list)
    expressions: list[str] = field(default_factory=list)
    intents: set[str] = field(default_factory=set)
    raw_params: set[str] = field(default_factory=set)
    gestures: set[str] = field(default_factory=set)
    fx: set[str] = field(default_factory=set)
    has_lookat: bool = False
    supports_motion_files: bool = False
    meta: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class AvatarRenderer(Protocol):
    """The renderer surface used by ``Pet``.

    The methods mirror the contract in
    ``READMES/VRM_PHASE1_INVENTORY.md`` section 4.1.  They are intentionally
    structural: a class does not need to inherit from this protocol, it only
    needs to provide the methods.  That keeps the Live2D and VRM renderers
    independent of this module at runtime.
    """

    def update_art(
        self, mood: str, mouth_open: bool, crossfade: bool = True
    ) -> None:
        """Apply a mood and speaking state."""

    def apply_frame(
        self,
        frame: Frame,
        width_px: float,
        height_px: float | None = None,
    ) -> bool:
        """Realise a model-space frame in the renderer's current viewport."""

    def visible_frame(
        self, width_px: float, height_px: float | None = None
    ) -> Frame | None:
        """Return the model-space frame currently visible, if measurable."""

    def set_model_scale(self, scale: float) -> None:
        """Set the model zoom."""

    def set_model_offset(self, x: float, y: float) -> None:
        """Pan the model by ``x``/``y`` in renderer units."""

    def get_model_scale(self) -> float:
        """Return the current model zoom."""

    def get_model_offset(self) -> tuple[float, float]:
        """Return the current model pan."""

    def px_per_unit(self) -> float | None:
        """Return the current pixels-per-model-unit ratio, if measurable."""

    def hit_test(self, local_x: float, local_y: float) -> bool:
        """Return whether a widget-local point hits the model."""

    def feed_cursor(self, local_x: float, local_y: float) -> None:
        """Feed a widget-local cursor position for gaze/head tracking."""

    def set_idle_enabled(self, enabled: bool) -> None:
        """Enable or disable idle animation."""

    def set_fps(self, fps: int) -> None:
        """Set the render timer's target frames per second."""

    def set_behavior_director(self, enabled: bool) -> None:
        """Switch between the behaviour director and legacy idle animation."""

    def set_liveliness(self, value: float) -> None:
        """Set the 0..1 liveliness scalar."""

    def note_speech_start(self, text: str = "") -> None:
        """Notify the renderer that a spoken sentence is starting."""

    def set_mouth_envelope(
        self, env: Sequence[float], frame_ms: float
    ) -> None:
        """Install a decoded loudness envelope for lip sync."""

    def clear_mouth_envelope(self) -> None:
        """Drop any installed loudness envelope."""

    def apply_body_actions(
        self, actions: Sequence[Mapping[str, Any]]
    ) -> None:
        """Apply resolved body-control actions (look/fx/gesture/wink)."""

    def set_intents(
        self,
        additive: Mapping[str, float],
        override: Mapping[str, float],
    ) -> None:
        """Feed renderer-agnostic intent values into the current write path.

        ``additive`` values are layered on top of the current frame's
        procedural state; ``override`` values replace it.  The renderer owns the
        intent-to-native translation and the final per-parameter layering.
        """

    def play_touch_gesture(self, name: str) -> None:
        """Play a procedural touch gesture."""

    def play_motion(self, name: str, loops: int = 1) -> bool:
        """Start a named motion; return whether it was found."""

    def stop_motion(self) -> None:
        """Stop the active motion."""

    def motion_is_playing(self) -> bool:
        """Return whether a motion is currently playing."""

    def motion_names(self) -> list[str]:
        """Return the names of the registered motions."""

    def known_moods(self) -> list[str]:
        """Return the mood names the renderer understands."""

    def capabilities(self) -> Capabilities:
        """Report what this renderer and its loaded model can do."""

    def reload_emotions(self) -> None:
        """Reload mood/expression definitions from disk."""

    def is_body_enabled(self) -> bool:
        """Return whether body-control actions are enabled."""

    def set_body_log_enabled(self, enabled: bool) -> None:
        """Enable or disable periodic body-state logging."""

    def set_snapshot_publisher(
        self, callback: Callable[[], None] | None
    ) -> None:
        """Install the callback fired after each behaviour-state tick."""

    def set_drag_physics_enabled(self, on: bool) -> None:
        """Enable or disable the renderer's drag-physics overlay."""

    def dispose(self) -> None:
        """Release renderer resources before shutdown."""
