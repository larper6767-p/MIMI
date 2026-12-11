"""VrmRenderer — AvatarRenderer implementation for the VRM web renderer.

This class wraps ``VrmWidget`` and implements every method of the
``AvatarRenderer`` protocol.  Where a method does not apply to the VRM path
(e.g. motion3 files, drag-physics overlay) it is a documented no-op or returns
a safe default so the app never has to branch on renderer type.

The class deliberately has no Qt layout knowledge: ``Pet`` still owns
``setGeometry``/``x``/``y``/``setMouseTracking`` directly on the widget.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from avatar.renderer import AvatarRenderer, Capabilities
from avatar.vrm_map import VrmMap, load_vrm_map
from avatar.vrm_widget import VrmWidget
from core.framing import Frame

__all__ = ["VrmRenderer", "build_rest_pose_args", "load_vrm_map"]

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_MODEL = _PROJECT_ROOT / "characters" / "MIMI2.vrm"

def build_rest_pose_args(
    map_data: Mapping[str, Any] | VrmMap,
) -> dict[str, dict[str, float]]:
    """Convert a map's degree-based ``rest_pose`` into radians for JS.

    This is the exact payload that ``VrmRenderer`` sends in the
    ``play_gesture`` / ``rest_pose`` command.  Keeping it in one place lets
    the preview and the Playwright test exercise the same values as the app.
    """
    if isinstance(map_data, VrmMap):
        rest = map_data.rest_pose
    elif isinstance(map_data, Mapping):
        candidate = map_data.get("rest_pose")
        rest = candidate if isinstance(candidate, Mapping) else {}
    else:
        rest = {}
    pose: dict[str, dict[str, float]] = {}
    for bone, axes in rest.items():
        if not isinstance(bone, str) or bone.startswith("_"):
            continue
        if not isinstance(axes, Mapping):
            continue
        converted: dict[str, float] = {}
        for axis, deg in axes.items():
            try:
                converted[str(axis)] = math.radians(float(deg))
            except (TypeError, ValueError):
                continue
        if converted:
            pose[bone] = converted
    return pose


class VrmRenderer:
    """Full ``AvatarRenderer`` implementation wrapping ``VrmWidget``.

    Construction is cheap — the actual VRM file is loaded asynchronously when
    ``load_model`` is called after the widget is shown.  ``capabilities()``
    returns a minimal safe result until the ``loaded`` event arrives.
    """

    def __init__(
        self,
        widget: VrmWidget,
        model_path: str | Path | None = None,
        map_path: str | Path | None = None,
        fps: int = 30,
        body_enabled: bool = True,
    ) -> None:
        self._widget = widget
        self._model_path = Path(model_path) if model_path else _DEFAULT_MODEL
        self._map = load_vrm_map(map_path)
        self._fps = max(1, int(fps))
        self._body_enabled = bool(body_enabled)
        self._body_log_enabled = False
        self._snapshot_publisher: Callable[[], None] | None = None

        # State set by the loaded event.
        self._loaded_caps: Capabilities | None = None
        self._model_id: str = ""
        self._humanoid_bones: set[str] = set()
        self._expressions: list[str] = []
        self._has_lookat: bool = False

        # Lightweight animation state.
        self._scale: float = 1.0
        self._offset: tuple[float, float] = (0.0, 0.0)
        self._current_mood: str = "neutral"
        self._mouth_env: list[float] = []
        self._mouth_frame_ms: float = 0.0
        self._speaking: bool = False

        # Connect widget signals.
        self._widget.loaded.connect(self._on_loaded)
        self._widget.error.connect(self._on_error)
        self._widget.ready.connect(self._on_ready)
        self._widget.set_fps(self._fps)

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def _on_ready(self) -> None:
        logger.info("[vrm] page ready — loading model: %s", self._model_path)
        try:
            self._widget.load_model(self._model_path)
        except Exception as exc:
            logger.error("[vrm] load_model failed: %s", exc)

    def _on_loaded(self, raw_caps: dict[str, Any]) -> None:
        self._model_id = str(self._model_path)
        self._humanoid_bones = {
            str(name) for name in raw_caps.get("humanoidBones", [])
        }
        self._expressions = [str(name) for name in raw_caps.get("expressions", [])]
        self._has_lookat = bool(raw_caps.get("hasLookAt", False))
        self._loaded_caps = self._build_capabilities(raw_caps)
        logger.info(
            "[vrm] loaded: id=%s expressions=%d has_lookat=%s",
            Path(self._model_id).name,
            len(self._expressions),
            self._has_lookat,
        )
        self._apply_rest_pose()

    def _on_error(self, message: str, detail: str) -> None:
        logger.error("[vrm] error: %s%s", message, f" — {detail}" if detail else "")

    def _build_capabilities(self, raw: dict[str, Any]) -> Capabilities:
        """Translate the ``loaded`` event payload into ``Capabilities``.

        ``intents`` contains only map entries whose VRM target (bone,
        expression, or lookAt) actually exists in this model and that
        ``web/vrm/avatar.js`` applies each frame.  The mood list is still the
        raw VRM preset set, not Evelyn's mood vocabulary; Step 14 must map the
        app's moods onto it.
        """
        live_intents = self._map.available_intents(
            humanoid_bones=self._humanoid_bones,
            expressions=set(self._expressions),
            has_lookat=self._has_lookat,
        )
        return Capabilities(
            renderer="vrm",
            model_id=self._model_id,
            # Known issue: raw VRM presets, not Evelyn's moods (Step 14).
            moods=["happy", "angry", "sad", "relaxed", "surprised", "neutral"],
            expressions=self._expressions,
            intents=live_intents,
            raw_params=set(),
            gestures=set(),
            fx=set(),
            has_lookat=self._has_lookat,
            supports_motion_files=False,
            meta={
                "vrm_version": str(raw.get("metaVersion", "")),
                "title": str(raw.get("title", "")),
                "humanoid_bones": list(raw.get("humanoidBones", [])),
                "spring_bone_count": int(raw.get("springBoneCount", 0)),
                "height": float(raw.get("height", 0.0)),
            },
        )

    def _apply_rest_pose(self) -> None:
        """Send rest-pose bone rotations to JS after model load.

        The rest_pose section of vrm.json uses anatomical names
        (leftUpperArm, rightUpperArm, …) and degrees.  Python converts them to
        radians before sending; JS re-applies the pose before every update.
        """
        pose = build_rest_pose_args(self._map)
        if pose:
            self._widget.play_gesture("rest_pose", args={"bones": pose})
            logger.debug("[vrm] rest pose sent: %d bones", len(pose))

    # ── AvatarRenderer protocol ───────────────────────────────────────────────

    def update_art(
        self, mood: str, mouth_open: bool, crossfade: bool = True
    ) -> None:
        self._current_mood = str(mood)
        self._speaking = bool(mouth_open)
        self._widget.set_mood(mood)

    def apply_frame(
        self,
        frame: Frame,
        width_px: float,
        height_px: float | None = None,
    ) -> bool:
        w = float(width_px)
        h = float(height_px) if height_px is not None else w
        if w <= 0 or h <= 0:
            return False
        self._widget.set_frame(w, h)
        return True

    def visible_frame(
        self, width_px: float, height_px: float | None = None
    ) -> Frame | None:
        # The JS renderer manages its own framing; we cannot read it back yet.
        return None

    def set_model_scale(self, scale: float) -> None:
        self._scale = float(scale)
        # Sent as a gesture for JS to pick up; Step 12 will route this properly.
        self._widget.play_gesture("set_scale", args={"scale": self._scale})

    def set_model_offset(self, x: float, y: float) -> None:
        self._offset = (float(x), float(y))
        self._widget.play_gesture(
            "set_offset", args={"x": self._offset[0], "y": self._offset[1]}
        )

    def get_model_scale(self) -> float:
        return self._scale

    def get_model_offset(self) -> tuple[float, float]:
        return self._offset

    def px_per_unit(self) -> float | None:
        return None  # not measurable without a JS round-trip

    def hit_test(self, local_x: float, local_y: float) -> bool:
        # Delegate to the widget's last hit event when available; for now
        # treat the whole widget as hittable so touch reactions work.
        return True

    def feed_cursor(self, local_x: float, local_y: float) -> None:
        """Point the eyes at a widget-local cursor position.

        Intent values are normalized -1..1 (``eyes.x +`` = character's left,
        ``eyes.y +`` = up), not pixels.  The widget owns the real size; if it
        cannot report one, leave the last gaze alone.
        """
        if not self._has_lookat:
            return
        try:
            width = float(self._widget.width())
            height = float(self._widget.height())
        except (AttributeError, TypeError, ValueError):
            return
        if width <= 0.0 or height <= 0.0:
            return
        x = max(-1.0, min(1.0, (float(local_x) - width / 2.0) / (width / 2.0)))
        y = max(-1.0, min(1.0, (height / 2.0 - float(local_y)) / (height / 2.0)))
        self.set_intents({}, {"eyes.x": x, "eyes.y": y})

    def set_idle_enabled(self, enabled: bool) -> None:
        self._widget.play_gesture(
            "set_idle", args={"enabled": bool(enabled)}
        )

    def set_fps(self, fps: int) -> None:
        self._fps = max(1, int(fps))
        self._widget.set_fps(self._fps)

    def set_behavior_director(self, enabled: bool) -> None:
        # VRM procedural behavior arrives in Step 14+.  Record it for later.
        pass

    def set_liveliness(self, value: float) -> None:
        pass  # Step 14+

    def note_speech_start(self, text: str = "") -> None:
        self._speaking = True

    def set_mouth_envelope(
        self, env: Sequence[float], frame_ms: float
    ) -> None:
        self._mouth_env = list(env)
        self._mouth_frame_ms = float(frame_ms)

    def clear_mouth_envelope(self) -> None:
        self._mouth_env = []
        self._mouth_frame_ms = 0.0

    def apply_body_actions(
        self, actions: Sequence[Mapping[str, Any]]
    ) -> None:
        if not self._body_enabled:
            return
        for action in actions:
            kind = str(action.get("kind", ""))
            if kind == "gesture":
                self._widget.play_gesture(str(action.get("name", "")))
            elif kind == "look":
                self._widget.play_gesture(
                    "look", args={"name": str(action.get("name", ""))}
                )
            elif kind == "fx":
                name = str(action.get("name", ""))
                for expr_name in action.get("expression_ops", []):
                    if isinstance(expr_name, str) and expr_name in self._expressions:
                        self._widget.set_expression(expr_name)
            elif kind == "wink":
                side = str(action.get("side", "left"))
                expr = "blinkLeft" if side == "left" else "blinkRight"
                self._widget.set_expression(expr, weight=0.0)
            elif kind == "clear":
                self._widget.set_mood(self._current_mood)

    def set_intents(
        self,
        additive: Mapping[str, float],
        override: Mapping[str, float],
    ) -> None:
        """Translate semantic intents and send one absolute VRM pose.

        The map is measured data; JavaScript only clears stale targets and
        adds the resulting bone offsets to the stored rest pose each frame.
        """
        add = dict(additive) if additive else {}
        over = dict(override) if override else {}
        pose = self._map.intents_to_pose(
            add,
            over,
            humanoid_bones=self._humanoid_bones,
            expressions=set(self._expressions),
            has_lookat=self._has_lookat,
        )
        self._widget.set_intents(
            additive=add or None,
            override=over or None,
            pose=pose.to_dict(),
        )

    def play_touch_gesture(self, name: str) -> None:
        self._widget.play_gesture("touch", args={"name": str(name)})

    def play_motion(self, name: str, loops: int = 1) -> bool:
        # VRM motion3 files are not supported (Step 16 adds VRMA).
        logger.debug("[vrm] play_motion(%r) ignored — motion3 not supported", name)
        return False

    def stop_motion(self) -> None:
        pass  # no-op until Step 16

    def motion_is_playing(self) -> bool:
        return False

    def motion_names(self) -> list[str]:
        return []  # Step 16 will add VRMA clips

    def known_moods(self) -> list[str]:
        if self._loaded_caps is not None:
            return list(self._loaded_caps.moods)
        return ["happy", "angry", "sad", "relaxed", "surprised", "neutral"]

    def capabilities(self) -> Capabilities:
        if self._loaded_caps is not None:
            return self._loaded_caps
        # Minimal safe result before the model loads.
        return Capabilities(
            renderer="vrm",
            model_id="",
            moods=["happy", "angry", "sad", "relaxed", "surprised", "neutral"],
            expressions=[],
            # Nothing is live until a model reports its bones/expressions.
            intents=set(),
            raw_params=set(),
            gestures=set(),
            fx=set(),
            has_lookat=False,
            supports_motion_files=False,
        )

    def reload_emotions(self) -> None:
        # Mood definitions live in vrm_moods.json (Step 14).  No-op until then.
        pass

    def is_body_enabled(self) -> bool:
        return self._body_enabled

    def set_body_log_enabled(self, enabled: bool) -> None:
        self._body_log_enabled = bool(enabled)

    def set_snapshot_publisher(
        self, callback: Callable[[], None] | None
    ) -> None:
        self._snapshot_publisher = callback

    def set_drag_physics_enabled(self, on: bool) -> None:
        # The VRM drag-physics overlay arrives in Step 17.  No-op.
        pass

    def dispose(self) -> None:
        try:
            self._widget.dispose()
        except Exception as exc:
            logger.debug("[vrm] dispose error: %s", exc)

    # ── widget accessor (for Pet layout) ─────────────────────────────────────

    @property
    def widget(self) -> VrmWidget:
        """Return the underlying Qt widget for geometry management."""
        return self._widget
