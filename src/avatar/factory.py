"""Renderer factory for the avatar layer.

The app asks for a renderer by config name.  Supported renderers are VRM and
sprite (``None``).  When VRM is requested but its model file, runtime, or UI
fails to initialise, ``create_renderer`` returns ``None`` so the app uses the
sprite fallback.

This module stays importable without Qt or a browser runtime: renderer-specific
imports happen inside the builder functions.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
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

__all__ = ["create_renderer"]

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_VRM_MODEL = Path("characters") / "MIMI2.vrm"


def _optional_call(target: Any, name: str, *args: Any) -> None:
    """Call an optional renderer method, logging rather than aborting."""
    method = getattr(target, name, None)
    if not callable(method):
        return
    try:
        method(*args)
    except Exception as exc:
        logger.warning("Renderer %s failed: %s", name, exc)


def _resolve_vrm_model_path(cfg: Mapping[str, Any]) -> Path:
    """Resolve the configured VRM model path (or the bundled default)."""
    root = Path(cfg.get("root", _PROJECT_ROOT))
    model = cfg.get("model")
    if model:
        model_path = Path(model)
        if not model_path.is_absolute():
            model_path = root / model_path
        return model_path
    return root / _DEFAULT_VRM_MODEL


def _build_vrm(
    cfg: Mapping[str, Any], parent: Any
) -> AvatarRenderer | None:
    """Construct and return the VRM renderer, or ``None`` on failure."""
    model_path = _resolve_vrm_model_path(cfg)
    if not model_path.is_file():
        logger.warning("VRM model not found at %s; falling back to sprites",
                       model_path)
        return None

    try:
        from avatar.vrm_renderer import VrmRenderer
        from avatar.vrm_widget import VrmWidget
    except Exception as exc:
        logger.warning("VRM renderer unavailable: %s", exc)
        return None

    root = Path(cfg.get("root", _PROJECT_ROOT))
    common = cfg.get("common") or {}
    map_path = cfg.get("vrm_map_path", None)
    fps = int(common.get("fps", 30))
    body_enabled = bool(common.get("body_control", True))
    budget_cfg = common.get("motion_budget") or {}
    vrm_cfg = cfg.get("vrm") or {}
    camera_cfg = vrm_cfg.get("camera") or {}
    from avatar.lighting import VrmLighting

    lighting = VrmLighting.from_config(vrm_cfg.get("lighting"))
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
            lighting=lighting,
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
        logger.exception("VRM renderer init failed; falling back to sprites")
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

    Fallback order: ``vrm`` -> sprite (``None``).  ``cfg`` is the loaded avatar
    config mapping plus runtime values the renderer needs.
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
        logger.info("VRM renderer unavailable; falling back to sprites")
        return None

    logger.warning("Unknown renderer %r; falling back to sprites", requested)
    return None
