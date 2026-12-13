"""Renderer factory for the avatar layer (Phase 1/2).

The app asks for a renderer by config name.  Fallback order:
  vrm → live2d → sprite (None).

A failed build logs a reason and continues to the next option.  Any caller
that gets ``None`` back must use the sprite path.

This module stays importable without Qt, OpenGL, or the Live2D runtime:
renderer-specific imports happen inside the functions.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from avatar.renderer import AvatarRenderer
from avatar.view import (
    DEFAULT_FOV,
    DEFAULT_PITCH,
    DEFAULT_YAW,
    DEFAULT_ZOOM,
    VrmView,
)
from behavior_director import MotionBudget

logger = logging.getLogger(__name__)

__all__ = [
    "configure_opengl_format",
    "create_renderer",
    "live2d_available",
]

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_MODEL = Path("characters") / "marin" / "live2d" / "简.model3.json"
_DEFAULT_VRM_MODEL = Path("characters") / "MIMI2.vrm"


def _load_live2d() -> type[Any] | None:
    """Import and return the Live2D widget class, or ``None`` if unavailable."""
    try:
        import live2d  # noqa: F401  # probe the native runtime
        from live2d_face import Live2DWidget
    except Exception as exc:
        logger.warning("live2d-py unavailable - sprite fallback active: %s", exc)
        return None
    return Live2DWidget


def live2d_available() -> bool:
    """Return whether the Live2D runtime and widget can be imported."""
    return _load_live2d() is not None


def configure_opengl_format() -> None:
    """Configure the Qt OpenGL surface format before ``QApplication``.

    The real implementation lives in ``live2d_face``; this wrapper keeps the
    app from importing that module directly.
    """
    try:
        from live2d_face import configure_opengl_format as _configure
    except Exception as exc:
        logger.debug("OpenGL format not configured: %s", exc)
        return
    _configure()


def _optional_call(target: Any, name: str, *args: Any) -> None:
    """Call an optional renderer method, logging rather than aborting."""
    method = getattr(target, name, None)
    if not callable(method):
        return
    try:
        method(*args)
    except Exception as exc:
        logger.warning("Renderer %s failed: %s", name, exc)


def _build_live2d(
    cfg: Mapping[str, Any], parent: Any
) -> AvatarRenderer | None:
    """Construct and configure the Live2D renderer, or return ``None``."""
    widget_cls = _load_live2d()
    if widget_cls is None:
        return None

    root = Path(cfg.get("root", _PROJECT_ROOT))
    common = cfg.get("common") or {}
    live2d = cfg.get("live2d") or {}
    model = cfg.get("model")
    if model:
        model_json = Path(model)
        if not model_json.is_absolute():
            model_json = root / model_json
    else:
        model_json = root / _DEFAULT_MODEL
    moods_json = Path(
        cfg.get("moods_json", root / "config" / "live2d_moods.json")
    )
    emotions_json = Path(
        cfg.get("emotions_json", root / "config" / "emotions.yaml")
    )
    budget_cfg = common.get("motion_budget") or {}
    offset = cfg.get("model_offset") or (0.0, 0.0)

    try:
        renderer = widget_cls(
            model_json,
            moods_json,
            parent=parent,
            invert_eye_x=bool(live2d.get("invert_eye_x", False)),
            invert_head_x=bool(live2d.get("invert_head_x", False)),
            invert_head_y=bool(live2d.get("invert_head_y", False)),
            idle_enabled=bool(cfg.get("idle_enabled", True)),
            body_enabled=bool(common.get("body_control", True)),
            wink_swap=bool(live2d.get("wink_swap", False)),
            look_invert_x=bool(live2d.get("look_invert_x", False)),
            max_simultaneous_fx=int(cfg.get("max_simultaneous_fx", 3)),
            behavior_director_enabled=bool(
                cfg.get("behavior_director_enabled", True)
            ),
            behavior_state=cfg.get("behavior_state"),
            motion_budget=MotionBudget(
                max_head_angle=float(budget_cfg.get("max_head_angle", 8.0)),
                max_eye_offset=float(budget_cfg.get("max_eye_offset", 0.5)),
                max_body_drift=float(budget_cfg.get("max_body_drift", 2.0)),
            ),
            liveliness=float(common.get("liveliness", 0.7)),
            lean_param=str(live2d.get("lean_param", "ParamBodyAngleY0")),
            lean_sign=float(live2d.get("lean_sign", 1.0)),
            breath_pause_enabled=bool(common.get("breath_pause_enabled", True)),
            breath_pause_every=tuple(
                common.get("breath_pause_every", (40.0, 90.0))
            ),
            breath_pause_hold=tuple(
                common.get("breath_pause_hold", (1.0, 1.5))
            ),
            lip_sync_enabled=bool(common.get("lip_sync_enabled", True)),
            lip_sync_offset_ms=float(common.get("lip_sync_offset_ms", 0.0)),
            emotions_json=emotions_json,
        )
    except Exception:
        logger.exception("Live2D widget init failed; falling back to sprites")
        return None

    _optional_call(
        renderer, "set_body_log_enabled", bool(common.get("body_log", False))
    )
    publisher = cfg.get("snapshot_publisher")
    if publisher is not None:
        _optional_call(renderer, "set_snapshot_publisher", publisher)
    _optional_call(
        renderer, "set_model_scale", float(cfg.get("model_scale", 1.0))
    )
    _optional_call(
        renderer,
        "set_model_offset",
        float(offset[0]),
        float(offset[1]),
    )
    _optional_call(renderer, "set_fps", int(common.get("fps", 30)))
    return renderer


_LIVE2D_BUILDER: Callable[
    [Mapping[str, Any], Any], AvatarRenderer | None
] = _build_live2d


def _build_vrm(
    cfg: Mapping[str, Any], parent: Any
) -> AvatarRenderer | None:
    """Construct and return the VRM renderer, or ``None`` on failure."""
    try:
        from avatar.vrm_renderer import VrmRenderer
        from avatar.vrm_widget import VrmWidget
    except Exception as exc:
        logger.warning("VRM renderer unavailable: %s", exc)
        return None

    root = Path(cfg.get("root", _PROJECT_ROOT))
    common = cfg.get("common") or {}
    model = cfg.get("model")
    if model:
        model_path = Path(model)
        if not model_path.is_absolute():
            model_path = root / model_path
    else:
        model_path = root / _DEFAULT_VRM_MODEL

    map_path = cfg.get("vrm_map_path", None)
    fps = int(common.get("fps", 30))
    body_enabled = bool(common.get("body_control", True))
    budget_cfg = common.get("motion_budget") or {}
    vrm_cfg = cfg.get("vrm") or {}
    camera_cfg = vrm_cfg.get("camera") or {}
    configured_view = VrmView(
        float(camera_cfg.get("yaw", DEFAULT_YAW)),
        float(camera_cfg.get("pitch", DEFAULT_PITCH)),
        float(camera_cfg.get("zoom", DEFAULT_ZOOM)),
    ).clamped()
    saved_view = cfg.get("vrm_view")
    view = (
        VrmView.from_dict(saved_view)
        if isinstance(saved_view, Mapping)
        else configured_view
    )

    pixel_ratio = vrm_cfg.get("pixel_ratio")
    antialias = vrm_cfg.get("antialias")
    try:
        widget = VrmWidget(
            parent=parent,
            pixel_ratio=(
                float(pixel_ratio) if pixel_ratio is not None else None
            ),
            antialias=bool(antialias) if antialias is not None else None,
        )
        renderer = VrmRenderer(
            widget=widget,
            model_path=model_path,
            map_path=map_path,
            fps=fps,
            body_enabled=body_enabled,
            behavior_state=cfg.get("behavior_state"),
            liveliness=float(common.get("liveliness", 0.7)),
            behavior_director_enabled=bool(
                cfg.get(
                    "behavior_director_enabled",
                    common.get("behavior_director", True),
                )
            ),
            idle_enabled=bool(cfg.get("idle_enabled", True)),
            motion_budget=MotionBudget(
                max_head_angle=float(budget_cfg.get("max_head_angle", 8.0)),
                max_eye_offset=float(budget_cfg.get("max_eye_offset", 0.5)),
                max_body_drift=float(budget_cfg.get("max_body_drift", 2.0)),
            ),
            lip_sync_enabled=bool(common.get("lip_sync_enabled", True)),
            lip_sync_offset_ms=float(
                vrm_cfg.get(
                    "lip_sync_offset_ms",
                    common.get("lip_sync_offset_ms", 0.0),
                )
            ),
            mouth_max=float(vrm_cfg.get("mouth_max", 0.55)),
            mouth_gain=float(vrm_cfg.get("mouth_gain", 1.0)),
            mouth_floor=float(vrm_cfg.get("mouth_floor", 0.0)),
            breath_pause_enabled=bool(common.get("breath_pause_enabled", True)),
            breath_pause_every=tuple(
                common.get("breath_pause_every", (40.0, 90.0))
            ),
            breath_pause_hold=tuple(
                common.get("breath_pause_hold", (1.0, 1.5))
            ),
            cursor_follow=bool(common.get("cursor_follow", True)),
            gaze_strength=float(vrm_cfg.get("gaze_strength", 1.0)),
            view_yaw=view.yaw,
            view_pitch=view.pitch,
            view_zoom=view.zoom,
            view_pan_x=view.pan_x,
            view_pan_y=view.pan_y,
            view_pan_z=view.pan_z,
            view_fov=float(camera_cfg.get("fov", DEFAULT_FOV)),
            profiles_dir=cfg.get("vrm_profiles_dir"),
            model_loaded_callback=cfg.get("vrm_model_loaded"),
            load_progress_callback=cfg.get("vrm_load_progress"),
            view_changed_callback=cfg.get("vrm_view_changed"),
            perf_enabled=bool(cfg.get("vrm_perf", False)),
            animations_manifest=cfg.get("vrm_animations_manifest"),
            idle_clips_enabled=bool(
                vrm_cfg.get("idle_clips_enabled", True)
            ),
            idle_clip_min_s=float(vrm_cfg.get("idle_clip_min_s", 12.0)),
            idle_clip_max_s=float(vrm_cfg.get("idle_clip_max_s", 30.0)),
            talking_gestures_enabled=bool(
                vrm_cfg.get("talking_gestures_enabled", True)
            ),
            talking_gesture_min_s=float(
                vrm_cfg.get("talking_gesture_min_s", 3.0)
            ),
            talking_gesture_max_s=float(
                vrm_cfg.get("talking_gesture_max_s", 8.0)
            ),
            talking_gesture_gain=float(
                vrm_cfg.get("talking_gesture_gain", 1.0)
            ),
            hand_poses_path=vrm_cfg.get("hand_poses_path"),
        )
    except Exception:
        logger.exception("VRM renderer init failed; falling back to Live2D")
        return None

    publisher = cfg.get("snapshot_publisher")
    if publisher is not None:
        _optional_call(renderer, "set_snapshot_publisher", publisher)
    _optional_call(renderer, "set_body_log_enabled",
                   bool(common.get("body_log", False)))
    return renderer


def create_renderer(
    cfg: Mapping[str, Any] | None, parent: Any
) -> AvatarRenderer | None:
    """Create the configured avatar renderer, or ``None`` for sprites.

    Fallback order: vrm → live2d → sprite (None).

    ``cfg`` is the loaded avatar config mapping (``config/avatar.json``, or the
    in-memory legacy ``live2d.json`` fallback) plus the runtime values the
    renderer needs (behaviour state, scale, callbacks, and so on).
    """
    cfg = cfg or {}
    requested = str(cfg.get("renderer", "sprite")).strip().lower()
    if requested == "sprites":
        requested = "sprite"

    if requested == "sprite":
        return None

    if requested == "vrm":
        result = _build_vrm(cfg, parent)
        if result is not None:
            return result
        logger.info("VRM renderer failed; falling back to Live2D")
        requested = "live2d"

    if requested == "live2d":
        result = _LIVE2D_BUILDER(cfg, parent)
        if result is not None:
            return result
        logger.info("Live2D renderer failed; falling back to sprites")
        return None

    logger.warning("Unknown renderer %r; falling back to sprites", requested)
    return None
