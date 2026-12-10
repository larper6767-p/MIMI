"""Reusable test doubles for the avatar renderer protocol.

Deliberately pure Python: importing this module must not pull in Qt, OpenGL or
the Live2D runtime.  Later Phase 1 steps can use ``FakeRenderer`` to test the
factory, body actions and capability-aware prompt without loading a model.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from avatar.renderer import Capabilities


class FakeRenderer:
    """A complete, structural ``AvatarRenderer`` implementation."""

    def __init__(self, capabilities: Capabilities | None = None) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self._capabilities = capabilities or Capabilities(
            renderer="fake",
            model_id="fake-model",
            moods=["idle", "joyful"],
            expressions=["blush"],
            intents={"head.yaw", "head.pitch", "mouth.open"},
            raw_params={"ParamSwitch2"},
            gestures={"look:left", "gesture:nod", "wink:right"},
            fx={"blush", "tears"},
            has_lookat=True,
            supports_motion_files=True,
            meta={"source": "tests.fakes"},
        )
        self._scale = 1.0
        self._offset = (0.0, 0.0)
        self._motion_playing = False
        self._disposed = False
        self._body_enabled = True
        self._body_log_enabled = False
        self._snapshot_publisher: Callable[[], None] | None = None
        self.last_intents: tuple[dict[str, float], dict[str, float]] | None = None

    def _record(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((name, args, kwargs))

    # ── rendering / framing ──────────────────────────────────────────────────

    def update_art(
        self, mood: str, mouth_open: bool, crossfade: bool = True
    ) -> None:
        self._record("update_art", mood, mouth_open, crossfade)

    def apply_frame(
        self,
        frame: Any,
        width_px: float,
        height_px: float | None = None,
    ) -> bool:
        self._record("apply_frame", frame, width_px, height_px)
        return True

    def visible_frame(
        self, width_px: float, height_px: float | None = None
    ) -> Any:
        self._record("visible_frame", width_px, height_px)
        return None

    def set_model_scale(self, scale: float) -> None:
        self._scale = float(scale)
        self._record("set_model_scale", scale)

    def set_model_offset(self, x: float, y: float) -> None:
        self._offset = (float(x), float(y))
        self._record("set_model_offset", x, y)

    def get_model_scale(self) -> float:
        return self._scale

    def get_model_offset(self) -> tuple[float, float]:
        return self._offset

    def px_per_unit(self) -> float | None:
        return 1.0

    def hit_test(self, local_x: float, local_y: float) -> bool:
        self._record("hit_test", local_x, local_y)
        return True

    def feed_cursor(self, local_x: float, local_y: float) -> None:
        self._record("feed_cursor", local_x, local_y)

    # ── animation / speech ───────────────────────────────────────────────────

    def set_idle_enabled(self, enabled: bool) -> None:
        self._record("set_idle_enabled", enabled)

    def set_fps(self, fps: int) -> None:
        self._record("set_fps", fps)

    def set_behavior_director(self, enabled: bool) -> None:
        self._record("set_behavior_director", enabled)

    def set_liveliness(self, value: float) -> None:
        self._record("set_liveliness", value)

    def note_speech_start(self, text: str = "") -> None:
        self._record("note_speech_start", text)

    def set_mouth_envelope(
        self, env: Sequence[float], frame_ms: float
    ) -> None:
        self._record("set_mouth_envelope", env, frame_ms)

    def clear_mouth_envelope(self) -> None:
        self._record("clear_mouth_envelope")

    def apply_body_actions(
        self, actions: Sequence[Mapping[str, Any]]
    ) -> None:
        self._record("apply_body_actions", actions)

    def set_intents(
        self,
        additive: Mapping[str, float],
        override: Mapping[str, float],
    ) -> None:
        self.last_intents = (dict(additive), dict(override))
        self._record("set_intents", additive, override)

    def play_touch_gesture(self, name: str) -> None:
        self._record("play_touch_gesture", name)

    def play_motion(self, name: str, loops: int = 1) -> bool:
        self._motion_playing = True
        self._record("play_motion", name, loops)
        return True

    def stop_motion(self) -> None:
        self._motion_playing = False
        self._record("stop_motion")

    def motion_is_playing(self) -> bool:
        return self._motion_playing

    def motion_names(self) -> list[str]:
        return ["scene1"]

    # ── capabilities / lifecycle ─────────────────────────────────────────────

    def known_moods(self) -> list[str]:
        return list(self._capabilities.moods)

    def capabilities(self) -> Capabilities:
        return self._capabilities

    def reload_emotions(self) -> None:
        self._record("reload_emotions")

    def is_body_enabled(self) -> bool:
        return self._body_enabled

    def set_body_log_enabled(self, enabled: bool) -> None:
        self._body_log_enabled = bool(enabled)

    def set_snapshot_publisher(
        self, callback: Callable[[], None] | None
    ) -> None:
        self._snapshot_publisher = callback

    def set_drag_physics_enabled(self, on: bool) -> None:
        self._record("set_drag_physics_enabled", on)

    def dispose(self) -> None:
        self._disposed = True
        self._record("dispose")
