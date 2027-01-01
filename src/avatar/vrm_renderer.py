"""VrmRenderer — AvatarRenderer implementation for the VRM web renderer.

This class wraps ``VrmWidget`` and implements every method of the
``AvatarRenderer`` protocol.  Methods that do not apply to the VRM path are
documented no-ops or return a safe default.

The class deliberately has no Qt layout knowledge: ``Pet`` still owns
``setGeometry``/``x``/``y``/``setMouseTracking`` directly on the widget.
"""

from __future__ import annotations

import logging
import math
import random
import re
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QTimer, Qt
from PySide6.QtGui import QCursor, QGuiApplication

from avatar.renderer import AvatarRenderer, Capabilities
from avatar.lighting import VrmLighting
from avatar.view import DEFAULT_FOV, DEFAULT_PITCH, DEFAULT_YAW, DEFAULT_ZOOM, VrmView
from avatar.vrm_map import VrmMap, load_vrm_map
from avatar.vrm_gestures import (
    DEFAULT_GESTURE_MANIFEST,
    VrmGesture,
    VrmGestureError,
    load_gesture_manifest,
)
from avatar.body_spec import (
    BodySpecError,
    load_body_spec,
    pose_to_bone_degrees,
    validate_timeline,
)
from avatar.vrm_moods import (
    DEFAULT_MOODS_PATH,
    expression_conflict_load,
    face_safe_weights,
    MoodSpec,
    VrmMoodMap,
    ease_weights,
    load_vrm_moods,
)
from avatar.vrm_animations import (
    VrmAnimationError,
    VrmClip,
    load_animation_manifest,
)
from avatar.vrm_hands import (
    HandPoseBlender,
    HandPoseError,
    load_hand_poses,
)
from avatar.vrm_lipsync import (
    DEFAULT_ATTACK_S,
    DEFAULT_MOUTH_FLOOR,
    DEFAULT_MOUTH_GAIN,
    DEFAULT_MOUTH_MAX,
    DEFAULT_RELEASE_S,
    VrmMouthShaper,
    smooth_toward,
)
from avatar.vrm_models import (
    TOUCH_ZONE_BONES,
    ensure_model_profile,
    load_profile,
    save_profile,
)
from avatar.vrm_widget import VrmWidget
from behavior_director import BehaviorDirector, MotionBudget
from behavior_state import BehaviorState
from core.framing import Frame
from core.notices import RateLimitedWarner
from lipsync import LipSyncTracker, index_envelope

__all__ = [
    "VrmRenderer",
    "build_rest_pose_args",
    "capabilities_from_loaded",
    "load_vrm_map",
]

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_MODEL = _PROJECT_ROOT / "characters" / "MIMI2.vrm"

# Fade envelope for timed body look/gesture intent offsets.
_ACTION_FADE_S = 0.12
# VRM lip sync fallback when audio exists but no envelope could be decoded:
# a new random mouth target every 75 ms, capped at the configured mouth_max.
_MOUTH_FLAP_INTERVAL_S = 0.075
# Cursor gaze scales.  Head intents are in
# degrees; eye intents are normalized (-1..1) so half scale is 15 degrees of
# lookAt at the map's 30-degree full scale.
_CURSOR_HEAD_YAW_DEG = 12.0
_CURSOR_HEAD_PITCH_DEG = 10.0
_CURSOR_EYE_SCALE = 0.5


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def _rounded_payload_key(value: Any, digits: int = 3) -> Any:
    """Recursively round floats for the intent-payload dedupe key.

    Mood crossfades and director noise change floats by sub-thousandths every
    tick; comparing exact floats re-sends a static pose ~24x/s. Rounding the
    *key* (the sent payload is unchanged) makes a static pose dedupe while
    accumulated change past the rounding step still goes through.
    """
    if isinstance(value, float):
        return round(value, digits)
    if isinstance(value, Mapping):
        return {k: _rounded_payload_key(v, digits) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return tuple(_rounded_payload_key(v, digits) for v in value)
    return value


def _coerce_motion_budget(value: Any) -> MotionBudget:
    """Accept a MotionBudget, the config dict, or nothing."""
    if isinstance(value, MotionBudget):
        return value
    if isinstance(value, Mapping):
        kwargs = {
            name: float(value[name])
            for name in ("max_head_angle", "max_eye_offset", "max_body_drift")
            if name in value
        }
        try:
            return MotionBudget(**kwargs)
        except (TypeError, ValueError):
            logger.warning("[vrm] invalid motion budget %r; using defaults", value)
    return MotionBudget()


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


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    return [str(item) for item in value]


def _license_from_loaded(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise the JS ``license`` block (and tolerate older payloads)."""
    candidate = raw.get("license")
    data: Mapping[str, Any] = candidate if isinstance(candidate, Mapping) else {}
    authors = _string_list(data.get("authors"))
    author = str(data.get("author", "") or "")
    if not authors and author:
        authors = [name.strip() for name in author.split(",") if name.strip()]
    if not author and authors:
        author = ", ".join(authors)
    violent = bool(
        data.get(
            "violent",
            data.get("allowExcessivelyViolentUsage", False),
        )
    )
    sexual = bool(
        data.get(
            "sexual",
            data.get("allowExcessivelySexualUsage", False),
        )
    )
    return {
        "author": author,
        "authors": authors,
        "commercialUsage": str(data.get("commercialUsage", "") or ""),
        "allowRedistribution": bool(data.get("allowRedistribution", False)),
        "modification": str(data.get("modification", "") or ""),
        "creditNotation": str(data.get("creditNotation", "") or ""),
        "violent": violent,
        "sexual": sexual,
        "allowExcessivelyViolentUsage": violent,
        "allowExcessivelySexualUsage": sexual,
        "avatarPermission": str(data.get("avatarPermission", "") or ""),
        "licenseUrl": str(data.get("licenseUrl", "") or ""),
    }


def capabilities_from_loaded(
    raw: Mapping[str, Any],
    vrm_map: VrmMap,
    model_id: str,
    mood_map: VrmMoodMap | None = None,
) -> Capabilities:
    """Build ``Capabilities`` from the page's real ``loaded`` payload.

    ``intents`` is narrowed to map entries whose bone, expression, or lookAt
    target was actually reported by the loaded VRM.  ``moods`` is Evelyn's
    vocabulary from ``config/vrm_moods.json``, filtered to entries whose preset
    expressions this model really has.  ``gestures`` lists available motion
    clips/gestures; it is derived by the caller when clips are loaded.
    """
    mood_map = mood_map if mood_map is not None else load_vrm_moods()
    humanoid_bones = set(_string_list(raw.get("humanoidBones")))
    expressions = _string_list(raw.get("expressions"))
    has_lookat = bool(raw.get("hasLookAt", False))
    live_intents = vrm_map.available_intents(
        humanoid_bones=humanoid_bones,
        expressions=set(expressions),
        has_lookat=has_lookat,
    )
    return Capabilities(
        renderer="vrm",
        model_id=str(model_id),
        moods=mood_map.available_moods(set(expressions)),
        expressions=expressions,
        intents=live_intents,
        gestures=set(),
        has_lookat=has_lookat,
        meta={
            "vrm_version": str(
                raw.get("vrmVersion") or raw.get("metaVersion") or ""
            ),
            "title": str(raw.get("title", "") or ""),
            "humanoid_bones": sorted(humanoid_bones),
            "expressions": expressions,
            "preset_expressions": _string_list(raw.get("presetExpressions")),
            "custom_expressions": _string_list(raw.get("customExpressions")),
            "spring_bone_count": int(raw.get("springBoneCount", 0) or 0),
            "height": float(raw.get("height", 0.0) or 0.0),
            "license": _license_from_loaded(raw),
            "materials": raw.get("materials", {}),
            "mood_map": str(mood_map.source or ""),
            "mood_crossfade_k": mood_map.crossfade_k,
        },
    )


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
        *,
        moods_path: str | Path | None = DEFAULT_MOODS_PATH,
        behavior_state: BehaviorState | None = None,
        liveliness: float = 0.7,
        behavior_director_enabled: bool = True,
        idle_enabled: bool = True,
        motion_budget: MotionBudget | Mapping[str, Any] | None = None,
        lip_sync_enabled: bool = True,
        lip_sync_offset_ms: float = 0.0,
        breath_pause_enabled: bool = True,
        breath_pause_every: Sequence[float] = (40.0, 90.0),
        breath_pause_hold: Sequence[float] = (1.0, 1.5),
        snapshot_publisher: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
        start_timer: bool = True,
        cursor_follow: bool = True,
        gaze_strength: float = 1.0,
        cursor_provider: Callable[[], Any] | None = None,
        view_yaw: float = DEFAULT_YAW,
        view_pitch: float = DEFAULT_PITCH,
        view_zoom: float = DEFAULT_ZOOM,
        view_pan_x: float = 0.0,
        view_pan_y: float = 0.0,
        view_pan_z: float = 0.0,
        view_fov: float = DEFAULT_FOV,
        profiles_dir: str | Path | None = None,
        profile_path: str | Path | None = None,
        model_loaded_callback: (
            Callable[..., None] | None
        ) = None,
        load_progress_callback: Callable[[float], None] | None = None,
        view_changed_callback: Callable[[VrmView], None] | None = None,
        lighting: VrmLighting | Mapping[str, Any] | None = None,
        perf_enabled: bool = False,
        animations_manifest: str | Path | None = None,
        idle_clips_enabled: bool = False,
        idle_clip_min_s: float = 12.0,
        idle_clip_max_s: float = 30.0,
        talking_gestures_enabled: bool = True,
        talking_gesture_min_s: float = 3.0,
        talking_gesture_max_s: float = 8.0,
        talking_gesture_gain: float = 1.0,
        hit_probe_interval: float = 0.1,
        mouth_max: float = DEFAULT_MOUTH_MAX,
        mouth_gain: float = DEFAULT_MOUTH_GAIN,
        mouth_floor: float = DEFAULT_MOUTH_FLOOR,
        mouth_attack_s: float = DEFAULT_ATTACK_S,
        mouth_release_s: float = DEFAULT_RELEASE_S,
        hand_poses_path: str | Path | None = None,
        hand_pose: str = "relaxed",
        body_spec_path: str | Path | None = None,
        gestures_manifest: str | Path | None = DEFAULT_GESTURE_MANIFEST,
    ) -> None:
        self._widget = widget
        self._model_path = Path(model_path) if model_path else _DEFAULT_MODEL
        self._map = load_vrm_map(map_path)
        self._moods_path = (
            Path(moods_path) if moods_path is not None else DEFAULT_MOODS_PATH
        )
        self._moods = load_vrm_moods(self._moods_path)
        self._fps = max(1, min(240, int(fps)))
        self._body_enabled = bool(body_enabled)
        self._body_log_enabled = False
        self._snapshot_publisher = snapshot_publisher
        self._clock = clock
        self._rng = rng if rng is not None else random.Random()

        # State set by the loaded event.
        self._loaded_caps: Capabilities | None = None
        self._model_id: str = ""
        self._humanoid_bones: set[str] = set()
        self._expressions: list[str] = []
        self._has_lookat: bool = False
        # Step 19: model-sparse pose skips are surfaced, rate-limited.
        self._pose_notice_warner = RateLimitedWarner(
            "vrm.pose_notice", logger
        )
        self._pose_notices: list[dict[str, Any]] = []

        # Step 15: validated model profile / calibration + raycast hit cache.
        self._profiles_dir = (
            Path(profiles_dir) if profiles_dir is not None else None
        )
        self._profile_path: Path | None = (
            Path(profile_path) if profile_path is not None else None
        )
        self._profile: dict[str, Any] = (
            load_profile(self._profile_path)
            if self._profile_path is not None
            else {}
        )
        self._profile_first_load = (
            self._profile_path is not None
            and not bool(self._profile.get("license_shown"))
        )
        self._model_loaded_callback = model_loaded_callback
        self._load_progress_callback = load_progress_callback
        self._perf_enabled = bool(perf_enabled)
        self._last_progress = -1.0
        self._clips: list[VrmClip] = []
        self._clips_by_name: dict[str, VrmClip] = {}
        try:
            self._clips = load_animation_manifest(animations_manifest)
        except VrmAnimationError as exc:
            logger.warning("[vrm] animation clips unavailable: %s", exc)
        self._clips_by_name = {clip.name: clip for clip in self._clips}
        self._active_motion = ""
        self._motion_playing = False
        self._idle_clips_enabled = bool(idle_clips_enabled)
        self._idle_clip_min_s = max(0.1, float(idle_clip_min_s))
        self._idle_clip_max_s = max(
            self._idle_clip_min_s, float(idle_clip_max_s)
        )
        self._idle_clip_names = [
            clip.name for clip in self._clips if clip.matches("idle")
        ]
        self._idle_next_at: float | None = None
        self._idle_last_clip = ""
        self._idle_clip_active = False
        # Step 16e talking gestures: small hand clips while she speaks.
        self._talking_gestures_enabled = bool(talking_gestures_enabled)
        self._talking_min_s = max(0.1, float(talking_gesture_min_s))
        self._talking_max_s = max(
            self._talking_min_s, float(talking_gesture_max_s)
        )
        self._talking_gain = max(0.1, float(talking_gesture_gain))
        self._talking_clip_names: list[str] = []
        self._talking_next_at: float | None = None
        self._talking_last_clip = ""
        self._talking_clip_active = False
        self._talking_pose_name = ""
        self._talking_pose_ends_at: float | None = None
        # Step 16f: body-tag/touch pose gestures (distinct from talking layer).
        self._body_gesture_name = ""
        self._body_gesture_ends_at: float | None = None
        self._last_touch_at = -1e9
        self._hit_probe_interval = max(0.0, float(hit_probe_interval))
        self._last_hit: dict[str, Any] | None = None
        self._last_hit_at = -1e9
        self._probe_suppressed = False
        self._last_probe_at = -1e9
        self._last_probe_pos: tuple[float, float] | None = None
        self._last_intent_payload: tuple[
            dict[str, float], dict[str, float], dict[str, Any]
        ] | None = None
        self._sha1: str = ""

        # Lightweight animation state.
        self._scale: float = 1.0
        self._offset: tuple[float, float] = (0.0, 0.0)
        self._current_mood: str = "idle"
        self._mood_spec: MoodSpec | None = None
        self._expression_conflicts: dict[str, dict[str, float]] = {}
        self._face_safe_log: tuple[str, bool, tuple] = ("", False, ())
        self._mood_expr_current: dict[str, float] = {}
        self._mood_expr_target: dict[str, float] = {}
        self._mood_intent_current: dict[str, float] = {}
        self._mood_intent_target: dict[str, float] = {}
        self._mouth_env: list[float] = []
        self._mouth_frame_ms: float = 0.0
        self._mouth_duration_ms: float = 0.0
        self._speaking: bool = False
        self._speech_started_at: float | None = None
        self._mouth_current: float = 0.0
        self._mouth_target: float = 0.0
        self._mouth_noise_timer: float = 0.0
        # True only when a sentence really had audio but no decodable
        # envelope; a failed TTS must not flap the mouth.
        self._mouth_audio_without_envelope: bool = False
        self._mouth_visemes: dict[str, float] = {}

        # Behavior director / state.  The app supplies its shared BehaviorState;
        # a private state keeps the renderer usable in tests and previews.
        self._behavior_state = (
            behavior_state
            if behavior_state is not None
            else BehaviorState(rng=random.Random(self._rng.random()))
        )
        self._fallback_state = BehaviorState(
            rng=random.Random(self._rng.random())
        )
        self._director_enabled = bool(behavior_director_enabled)
        self._idle_enabled = bool(idle_enabled)
        self._liveliness = _clamp(float(liveliness), 0.0, 1.0)
        self._director = BehaviorDirector(
            rng=self._rng,
            budget=_coerce_motion_budget(motion_budget),
            liveliness=self._liveliness,
            breath_pause_enabled=bool(breath_pause_enabled),
            breath_pause_every=tuple(breath_pause_every),
            breath_pause_hold=tuple(breath_pause_hold),
        )

        # Lip sync (wall-clock based; the VRM page cannot read pygame's clock).
        self._lip_sync_enabled = bool(lip_sync_enabled)
        self._lip_sync_offset_ms = float(lip_sync_offset_ms)
        self._lip = LipSyncTracker(offset_ms=self._lip_sync_offset_ms)
        # Step 16d: VRM-specific shaping (cap/gate/dt-scaled smoothing).  The
        # shared cursor tracker above is untouched.
        self._mouth_shaper = VrmMouthShaper(
            mouth_max=mouth_max,
            mouth_gain=mouth_gain,
            mouth_floor=mouth_floor,
            attack_s=mouth_attack_s,
            release_s=mouth_release_s,
        )

        # Step 16e: named finger poses, expanded from measured data.
        try:
            self._hand_library = load_hand_poses(hand_poses_path)
        except HandPoseError as exc:
            logger.warning("[vrm] hand poses unavailable: %s", exc)
            self._hand_library = None
        self._hand_blender = (
            HandPoseBlender(self._hand_library, hand_pose)
            if self._hand_library is not None
            else None
        )
        self._hand_pose_frame: dict[str, dict[str, float]] = {}

        # Step 17: semantic body spec + pose timeline validation.
        try:
            self._body_spec = load_body_spec(body_spec_path)
        except BodySpecError as exc:
            logger.warning("[vrm] body spec unavailable: %s", exc)
            self._body_spec = None
        self._active_pose_name: str = ""
        # Step 16f: rest-relative pose gesture timelines replace the broken
        # T-pose-based arm/hand VRMA clips.
        try:
            self._gestures = load_gesture_manifest(
                gestures_manifest,
                spec=self._body_spec,
                hand_library=self._hand_library,
            )
        except VrmGestureError as exc:
            logger.warning("[vrm] gesture timelines unavailable: %s", exc)
            self._gestures = []
        self._gestures_by_name = {
            gesture.name: gesture for gesture in self._gestures
        }
        self._talking_clip_names = [
            gesture.name
            for gesture in self._gestures
            if gesture.kind == "talking"
        ]

        # Cursor gaze target/current, normalised -1..1, eased.
        self._cursor_x: float = 0.0
        self._cursor_y: float = 0.0
        self._cursor_cur_x: float = 0.0
        self._cursor_cur_y: float = 0.0
        self._cursor_follow = bool(cursor_follow)
        self._gaze_strength = _clamp(float(gaze_strength), 0.0, 2.0)
        self._blink_enabled = True
        self._cursor_provider = cursor_provider or QCursor.pos

        # Orbit camera view, shared with the app/tray through VrmView.
        self._view = VrmView(
            view_yaw,
            view_pitch,
            view_zoom,
            view_pan_x,
            view_pan_y,
            view_pan_z,
        ).clamped()
        self._view_fov = float(view_fov)
        self._view_changed_callback = view_changed_callback
        self._lighting = VrmLighting.from_config(lighting)

        # Timed body actions (look / gesture / wink) in semantic intents, plus
        # active fx expression deadlines (name -> monotonic expiry).
        self._actions: list[dict[str, Any]] = []
        self._active_fx: dict[str, float] = {}
        self._model_bounds: tuple[float, float, float, float] | None = None

        # QTimer drives composition at the configured fps after a model loads.
        self._timer: QTimer | None = None
        self._start_timer_enabled = bool(start_timer)
        self._last_tick_at = self._clock()

        # Connect widget signals.
        self._widget.loaded.connect(self._on_loaded)
        self._widget.error.connect(self._on_error)
        self._widget.ready.connect(self._on_ready)
        hit_signal = getattr(self._widget, "hit", None)
        if hit_signal is not None:
            try:
                hit_signal.connect(self._on_hit)
            except (AttributeError, TypeError):
                pass
        bounds_signal = getattr(self._widget, "model_bounds", None)
        if bounds_signal is not None:
            try:
                bounds_signal.connect(self._on_model_bounds)
            except (AttributeError, TypeError):
                pass
        progress_signal = getattr(self._widget, "load_progress", None)
        if progress_signal is not None:
            try:
                progress_signal.connect(self._on_load_progress)
            except (AttributeError, TypeError):
                pass
        perf_signal = getattr(self._widget, "perf", None)
        if perf_signal is not None:
            try:
                perf_signal.connect(self._on_perf)
            except (AttributeError, TypeError):
                pass
        clip_signal = getattr(self._widget, "clip_finished", None)
        if clip_signal is not None:
            try:
                clip_signal.connect(self._on_clip_finished)
            except (AttributeError, TypeError):
                pass
        pose_signal = getattr(self._widget, "pose_stopped", None)
        if pose_signal is not None:
            try:
                pose_signal.connect(self._on_pose_stopped)
            except (AttributeError, TypeError):
                pass
        notice_signal = getattr(self._widget, "pose_notice", None)
        if notice_signal is not None:
            try:
                notice_signal.connect(self._on_pose_notice)
            except (AttributeError, TypeError):
                pass
        view_signal = getattr(self._widget, "view_state", None)
        if view_signal is not None:
            try:
                view_signal.connect(self._on_view_state)
            except (AttributeError, TypeError):
                pass
        self._set_mood_target("idle", snap=True)
        self._widget.set_fps(self._fps)
        self._send_lighting()

    # ── lighting ──────────────────────────────────────────────────────────────

    def _send_lighting(self) -> None:
        setter = getattr(self._widget, "set_lighting", None)
        if callable(setter):
            try:
                setter(self._lighting.to_command())
            except (AttributeError, TypeError):
                logger.debug("[vrm] widget does not support set_lighting yet")

    def set_lighting(
        self, lighting: VrmLighting | Mapping[str, Any] | None = None
    ) -> None:
        """Apply and store the live VRoid-style lighting rig."""
        self._lighting = VrmLighting.from_config(lighting)
        self._send_lighting()

    @property
    def lighting(self) -> VrmLighting:
        return self._lighting

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def _ensure_profile(self) -> None:
        """Resolve the profile path for the current model, if persistence is on."""
        if self._profile_path is not None:
            return
        if self._profiles_dir is None:
            return
        try:
            path, profile, _existed = ensure_model_profile(
                self._model_path, self._profiles_dir
            )
        except (OSError, ValueError) as exc:
            logger.debug("[vrm] profile unavailable for %s: %s", self._model_path, exc)
            return
        self._profile_path = path
        self._profile = profile
        self._profile_first_load = not bool(profile.get("license_shown"))

    def _send_load_model(self) -> None:
        rest_pose = build_rest_pose_args(self._map)
        try:
            if self._profile:
                self._widget.load_model(
                    self._model_path,
                    profile=self._profile,
                    rest_pose=rest_pose or None,
                )
            else:
                self._widget.load_model(
                    self._model_path, rest_pose=rest_pose or None
                )
        except TypeError:
            # Older/fake widgets do not accept the optional keywords.
            try:
                if self._profile:
                    self._widget.load_model(
                        self._model_path, profile=self._profile
                    )
                else:
                    self._widget.load_model(self._model_path)
            except TypeError:
                self._widget.load_model(self._model_path)

    def _on_ready(self) -> None:
        self._ensure_profile()
        if self._perf_enabled:
            try:
                self._widget.set_perf(True)
            except (AttributeError, TypeError):
                pass
        self._send_lighting()
        logger.info("[vrm] page ready — loading model: %s", self._model_path)
        try:
            self._send_load_model()
        except Exception as exc:
            logger.error("[vrm] load_model failed: %s", exc)

    def set_vrm_perf(self, enabled: bool) -> None:
        """Enable/disable VRM performance logging at runtime."""
        self._perf_enabled = bool(enabled)
        try:
            self._widget.set_perf(self._perf_enabled)
        except (AttributeError, TypeError):
            pass

    @property
    def vrm_perf_enabled(self) -> bool:
        return self._perf_enabled

    def _on_load_progress(self, payload: Mapping[str, Any]) -> None:
        callback = self._load_progress_callback
        if callback is None:
            return
        try:
            if payload.get("percent") is not None:
                percent = float(payload["percent"]) * 100.0
            else:
                loaded = float(payload.get("loaded", 0.0))
                total = float(payload.get("total", 0.0) or 0.0)
                if total <= 0.0:
                    return
                percent = 100.0 * loaded / total
        except (TypeError, ValueError):
            return
        percent = _clamp(percent, 0.0, 100.0)
        if abs(percent - self._last_progress) < 4.0 and percent < 100.0:
            return
        self._last_progress = percent
        try:
            callback(percent)
        except Exception:
            logger.exception("[vrm] load-progress callback failed")

    def _on_clip_finished(self, name: str) -> None:
        clip_name = str(name)
        if self._idle_clip_active and clip_name == self._active_motion:
            self._idle_clip_active = False
            self._motion_playing = False
            self._active_motion = ""
            self._idle_next_at = float(self._clock()) + self._idle_delay()
            return
        if self._talking_clip_active and clip_name == self._active_motion:
            self._talking_clip_active = False
            self._motion_playing = False
            self._active_motion = ""
            self._talking_next_at = (
                float(self._clock()) + self._talking_delay()
                if self._speaking
                else None
            )
            return
        if clip_name == self._active_motion:
            self._motion_playing = False
            self._active_motion = ""

    def _on_pose_stopped(self) -> None:
        """The page finished fading out the active pose layer."""
        self._active_pose_name = ""

    def _record_pose_notice(
        self,
        name: str,
        message: str,
        missing_bones: Sequence[str] | None = None,
    ) -> dict[str, Any] | None:
        """Store and surface a pose/gesture missing-bone skip notice."""
        text = str(message or "").strip()
        if not text:
            return None
        label = str(name or "").strip()
        bones = [
            str(bone)
            for bone in (missing_bones or [])
            if str(bone)
        ]
        if not bones:
            bones = sorted(
                set(re.findall(r"humanoid bone '([^']+)'", text))
            )
        else:
            bones = list(dict.fromkeys(bones))
        record: dict[str, Any] = {
            "name": label,
            "message": text,
            "missing_bones": bones,
        }
        self._pose_notices.append(record)
        if len(self._pose_notices) > 100:
            del self._pose_notices[:-100]
        self._pose_notice_warner.warn(
            "[vrm] pose notice%s: %s",
            f" ({label})" if label else "",
            text,
        )
        return record

    def _on_pose_notice(self, payload: Mapping[str, Any] | None) -> None:
        """Adopt a missing-bone notice from the page (visible WARNING)."""
        if not isinstance(payload, Mapping):
            return
        raw_bones = payload.get("missing_bones")
        bones = (
            [str(bone) for bone in raw_bones]
            if isinstance(raw_bones, Sequence)
            and not isinstance(raw_bones, (str, bytes))
            else None
        )
        self._record_pose_notice(
            str(payload.get("name", "") or ""),
            str(payload.get("message", "") or ""),
            bones,
        )

    def pose_notices(self) -> list[dict[str, Any]]:
        """Recent missing-bone notices, oldest first (copies)."""
        return [
            {
                **notice,
                "missing_bones": list(notice.get("missing_bones", [])),
            }
            for notice in self._pose_notices
        ]

    # ── idle clip scheduler (Step 16b) ───────────────────────────────────────

    def _idle_delay(self) -> float:
        return float(
            self._rng.uniform(self._idle_clip_min_s, self._idle_clip_max_s)
        )

    def _idle_base_allowed(self) -> bool:
        return bool(
            self._idle_clips_enabled
            and self._idle_enabled
            and self._loaded_caps is not None
            and self._liveliness > 0.0
            and not self._speaking
            and not self._actions
            and not self._body_gesture_name
            and not self._talking_clip_active
            and bool(self._idle_clip_names)
        )

    def _stop_idle_clip(self, now: float, *, schedule: bool) -> None:
        if not self._idle_clip_active:
            return
        self._idle_clip_active = False
        self._motion_playing = False
        self._active_motion = ""
        stop = getattr(self._widget, "stop_clip", None)
        if callable(stop):
            try:
                stop()
            except (AttributeError, TypeError):
                pass
        self._idle_next_at = now + self._idle_delay() if schedule else None

    def _interrupt_idle_clip(self) -> None:
        self._stop_idle_clip(float(self._clock()), schedule=True)

    def _service_idle_clips(self, now: float) -> None:
        if not self._idle_base_allowed():
            if self._idle_clip_active:
                self._stop_idle_clip(now, schedule=False)
            self._idle_next_at = None
            return
        if self._idle_next_at is None:
            self._idle_next_at = now + self._idle_delay()
            return
        if self._idle_clip_active or self._motion_playing:
            return
        if now < self._idle_next_at:
            return
        choices = [
            name for name in self._idle_clip_names if name != self._idle_last_clip
        ]
        if not choices:
            self._idle_next_at = now + self._idle_delay()
            return
        name = self._rng.choice(choices)
        if not self.play_motion(name, 1):
            self._idle_next_at = now + self._idle_delay()
            return
        self._idle_clip_active = True
        self._idle_last_clip = name
        self._idle_next_at = None

    # ── talking gesture scheduler (Step 16e) ─────────────────────────────────

    def _talking_delay(self) -> float:
        return float(
            self._rng.uniform(self._talking_min_s, self._talking_max_s)
            / self._talking_gain
        )

    def _talking_base_allowed(self, now: float) -> bool:
        return bool(
            self._talking_gestures_enabled
            and self._loaded_caps is not None
            and self._speaking
            and not self._actions
            and not self._body_gesture_name
            and bool(self._talking_clip_names)
            and (now - self._last_touch_at) >= 1.5
        )

    def _stop_talking_clip(self, now: float, *, schedule: bool) -> None:
        if not self._talking_clip_active:
            return
        self._talking_clip_active = False
        pose_name = self._talking_pose_name
        self._talking_pose_name = ""
        self._talking_pose_ends_at = None
        if pose_name:
            stop_pose = getattr(self._widget, "stop_pose", None)
            if callable(stop_pose):
                try:
                    stop_pose(immediate=False)
                except (AttributeError, TypeError):
                    pass
            if self._active_pose_name == pose_name:
                self._active_pose_name = ""
        else:
            stop = getattr(self._widget, "stop_clip", None)
            if callable(stop):
                try:
                    stop()
                except (AttributeError, TypeError):
                    pass
        self._motion_playing = False
        self._active_motion = ""
        self._talking_next_at = (
            now + self._talking_delay() if schedule and self._speaking else None
        )

    def _interrupt_talking_clip(self) -> None:
        self._stop_talking_clip(float(self._clock()), schedule=True)

    def _play_talking_gesture(self, name: str, now: float) -> bool:
        gesture = self._gestures_by_name.get(str(name))
        if gesture is None or gesture.kind != "talking":
            return False
        if not self.play_pose_timeline(
            gesture.timeline, loops=1, name=gesture.name
        ):
            return False
        self._talking_clip_active = True
        self._talking_pose_name = gesture.name
        self._talking_pose_ends_at = now + gesture.duration
        self._talking_last_clip = gesture.name
        self._talking_next_at = None
        return True

    def _expire_body_gesture(self, now: float) -> None:
        if not self._body_gesture_name:
            return
        ends = self._body_gesture_ends_at
        if ends is not None and now < ends:
            return
        name = self._body_gesture_name
        self._body_gesture_name = ""
        self._body_gesture_ends_at = None
        if self._active_pose_name == name:
            self._active_pose_name = ""
        if self._speaking and self._talking_gestures_enabled:
            self._talking_next_at = now + self._talking_delay()

    def _service_talking_gestures(self, now: float) -> None:
        self._expire_body_gesture(now)
        if not self._talking_base_allowed(now):
            if self._talking_clip_active:
                self._stop_talking_clip(now, schedule=False)
            self._talking_next_at = None
            return
        if self._talking_clip_active:
            ends = self._talking_pose_ends_at
            if ends is not None and now < ends:
                return
            name = self._talking_pose_name
            self._talking_clip_active = False
            self._talking_pose_name = ""
            self._talking_pose_ends_at = None
            if self._active_pose_name == name:
                self._active_pose_name = ""
            self._talking_next_at = now + self._talking_delay()
            return
        if self._talking_next_at is None:
            self._talking_next_at = now + self._talking_delay()
            return
        if self._motion_playing:
            return
        if self._idle_clip_active:
            return
        if now < self._talking_next_at:
            return
        choices = [
            name
            for name in self._talking_clip_names
            if name != self._talking_last_clip
        ]
        if not choices:
            self._talking_next_at = now + self._talking_delay()
            return
        name = self._rng.choice(choices)
        if not self._play_talking_gesture(name, now):
            self._talking_next_at = now + self._talking_delay()
            return
        self._talking_next_at = None

    def _on_perf(self, payload: Mapping[str, Any]) -> None:
        if not self._perf_enabled and not logger.isEnabledFor(logging.DEBUG):
            return
        name = str(payload.get("name", "") or "")
        data = payload.get("data")
        logger.info("[vrm-perf] %s %s", name, dict(data) if isinstance(data, Mapping) else {})

    def _on_loaded(self, raw_caps: dict[str, Any]) -> None:
        self._last_intent_payload = None
        self._active_motion = ""
        self._motion_playing = False
        self._idle_clip_active = False
        self._idle_next_at = None
        self._talking_clip_active = False
        self._talking_pose_name = ""
        self._talking_pose_ends_at = None
        self._talking_next_at = None
        self._body_gesture_name = ""
        self._body_gesture_ends_at = None
        self._active_pose_name = ""
        self._model_id = str(self._model_path)
        self._humanoid_bones = {
            str(name) for name in raw_caps.get("humanoidBones", [])
        }
        self._expressions = [str(name) for name in raw_caps.get("expressions", [])]
        self._has_lookat = bool(raw_caps.get("hasLookAt", False))
        # Step 16i: measured eye/mouth conflict per expression (page-side morph
        # projection) and the override policy it enforced at load.
        conflicts = raw_caps.get("expressionConflicts")
        self._expression_conflicts = {}
        if isinstance(conflicts, Mapping):
            for name, values in conflicts.items():
                if not isinstance(values, Mapping):
                    continue
                self._expression_conflicts[str(name)] = {
                    "eye": float(values.get("eye", 0.0) or 0.0),
                    "mouth": float(values.get("mouth", 0.0) or 0.0),
                }
        policy = raw_caps.get("expressionOverridePolicy")
        if isinstance(policy, Mapping) and int(policy.get("normalized", 0) or 0):
            logger.info(
                "[vrm] blink/mouth overrides cleared on %s expression(s): %s",
                int(policy.get("normalized", 0) or 0),
                ", ".join(str(n) for n in policy.get("expressions", [])),
            )
        self._loaded_caps = self._build_capabilities(raw_caps)
        # Conflicts arrive with the model; re-derive the current mood's safe
        # weights now instead of waiting for the next mood change.
        self._set_mood_target(self._current_mood, snap=True)
        materials = raw_caps.get("materials")
        license_info = _license_from_loaded(raw_caps)
        logger.info(
            "[vrm] loaded: id=%s vrm=%s expressions=%d has_lookat=%s "
            "materials=%r",
            Path(self._model_id).name,
            self._loaded_caps.meta.get("vrm_version", ""),
            len(self._expressions),
            self._has_lookat,
            materials if isinstance(materials, Mapping) else {},
        )
        logger.info(
            "[vrm] licence: author=%r commercialUsage=%r "
            "allowRedistribution=%s modification=%r creditNotation=%r "
            "violent=%s sexual=%s avatarPermission=%r licenseUrl=%r",
            license_info["author"],
            license_info["commercialUsage"],
            license_info["allowRedistribution"],
            license_info["modification"],
            license_info["creditNotation"],
            license_info["violent"],
            license_info["sexual"],
            license_info["avatarPermission"],
            license_info["licenseUrl"],
        )
        # Step 15: capture the page's auto-calibration (head/hips framing and
        # touch-zone bone map) in the model profile, and show licence metadata
        # only on the first successful load.
        first_load = bool(self._profile_first_load)
        calibration = raw_caps.get("calibration")
        if isinstance(calibration, Mapping):
            self._profile["calibration"] = dict(calibration)
            self._loaded_caps.meta["calibration"] = dict(calibration)
        if not self._profile.get("license"):
            self._profile["license"] = dict(license_info)
        self._profile.setdefault("version", 1)
        if not self._sha1:
            self._sha1 = str(self._profile.get("sha1", "") or "")
        if first_load:
            self._profile["license_shown"] = True
        if self._profile_path is not None:
            try:
                save_profile(self._profile_path, self._profile)
            except (OSError, TypeError, ValueError) as exc:
                logger.warning(
                    "[vrm] could not save profile %s: %s",
                    self._profile_path,
                    exc,
                )
        if self._model_loaded_callback is not None:
            try:
                self._model_loaded_callback(
                    self._loaded_caps,
                    model_path=Path(self._model_path),
                    profile=dict(self._profile),
                    first_load=first_load,
                )
            except Exception:
                logger.exception("[vrm] model-loaded callback failed")
        self._profile_first_load = False

        self._apply_rest_pose()
        self._send_view()
        self._last_tick_at = self._clock()
        self._start_timer()

    def _on_error(self, message: str, detail: str) -> None:
        logger.error("[vrm] error: %s%s", message, f" — {detail}" if detail else "")

    def _on_model_bounds(self, payload: Mapping[str, Any]) -> None:
        """Cache the page's model screen-space bounding box for hit_test."""
        try:
            x = float(payload["x"])
            y = float(payload["y"])
            width = float(payload["width"])
            height = float(payload["height"])
        except (KeyError, TypeError, ValueError):
            return
        if not all(math.isfinite(v) for v in (x, y, width, height)):
            return
        if width <= 0.0 or height <= 0.0:
            self._model_bounds = None
            return
        self._model_bounds = (x, y, width, height)

    def _on_hit(self, bone: str, payload: Mapping[str, Any] | None = None) -> None:
        """Cache the page's latest raycast result for hit_test/touch zones."""
        data = payload if isinstance(payload, Mapping) else {}
        try:
            screen_x = float(data.get("screen_x", 0.0))
            screen_y = float(data.get("screen_y", 0.0))
        except (TypeError, ValueError):
            return
        if not (math.isfinite(screen_x) and math.isfinite(screen_y)):
            return
        try:
            distance = float(data.get("distance", 0.0) or 0.0)
        except (TypeError, ValueError):
            distance = 0.0
        inside = bool(data.get("inside", True))
        bone_name = str(bone or data.get("bone", ""))
        zone = str(data.get("zone", "") or "") or TOUCH_ZONE_BONES.get(
            bone_name, ""
        )
        self._last_hit_at = float(self._clock())
        self._last_hit = {
            "bone": bone_name,
            "zone": zone,
            "inside": inside,
            "screen_x": screen_x,
            "screen_y": screen_y,
            "position": list(data.get("position", []) or []),
            "distance": distance,
        }

    def _nearby_hit(
        self,
        local_x: float,
        local_y: float,
        tolerance: float = 32.0,
        *,
        max_age: float | None = None,
    ) -> dict[str, Any] | None:
        hit = self._last_hit
        if hit is None:
            return None
        if max_age is not None:
            if float(self._clock()) - self._last_hit_at > max_age:
                return None
        if (
            abs(float(hit["screen_x"]) - float(local_x)) <= tolerance
            and abs(float(hit["screen_y"]) - float(local_y)) <= tolerance
        ):
            return hit
        return None

    def set_probe_suppressed(self, suppressed: bool) -> None:
        """Stop hover probes during orbit/resize/window drags."""
        self._probe_suppressed = bool(suppressed)

    def probe_hit(
        self, local_x: float, local_y: float, *, precise: bool = False
    ) -> None:
        """Ask the page to test a widget-local point (asynchronous)."""
        if self._probe_suppressed:
            return
        probe = getattr(self._widget, "probe_hit", None)
        if not callable(probe) or self._loaded_caps is None:
            return
        try:
            probe(float(local_x), float(local_y), precise=precise)
        except TypeError:
            try:
                probe(float(local_x), float(local_y))
            except (AttributeError, TypeError, ValueError):
                pass
        except (AttributeError, ValueError):
            pass

    def _maybe_probe_hit(
        self, local_x: float, local_y: float, *, precise: bool = False
    ) -> None:
        if self._probe_suppressed:
            return
        now = float(self._clock())
        last_pos = self._last_probe_pos
        if (
            not precise
            and last_pos is not None
            and now - self._last_probe_at < self._hit_probe_interval
            and abs(last_pos[0] - local_x) < 2.0
            and abs(last_pos[1] - local_y) < 2.0
        ):
            return
        self._last_probe_at = now
        self._last_probe_pos = (float(local_x), float(local_y))
        self.probe_hit(local_x, local_y, precise=precise)

    def touch_zone_at(self, local_x: float, local_y: float) -> str | None:
        """Return the raycast touch zone at a widget-local point.

        The raycast itself is asynchronous; hover movement keeps the cache warm,
        so a click can use the last result and never blocks the GUI thread.
        """
        if self._loaded_caps is None:
            return None
        hit = self._nearby_hit(local_x, local_y, max_age=0.25)
        if hit is None:
            self._maybe_probe_hit(local_x, local_y)
            return None
        if not hit.get("inside"):
            return None
        zone = str(hit.get("zone", "") or "")
        return zone or None

    def swap_model(
        self,
        model_path: str | Path,
        *,
        profile_path: str | Path | None = None,
        profile: Mapping[str, Any] | None = None,
    ) -> bool:
        """Dispose the current page model and load another without a restart."""
        model = Path(model_path).expanduser()
        if not model.is_file() or model.suffix.lower() != ".vrm":
            raise ValueError(f"Not a loadable .vrm file: {model}")

        self._model_path = model.resolve()
        if profile_path is not None:
            self._profile_path = Path(profile_path)
        elif self._profiles_dir is not None:
            self._profile_path = None
        else:
            self._profile_path = None
        if profile is not None:
            self._profile = dict(profile)
            self._profile_first_load = not bool(
                self._profile.get("license_shown")
            )
        elif self._profile_path is not None:
            self._profile = load_profile(self._profile_path)
            self._profile_first_load = not bool(
                self._profile.get("license_shown")
            )
        else:
            self._profile = {}
            self._profile_first_load = False
        if self._profile_path is None and self._profiles_dir is not None:
            self._ensure_profile()

        # Invalidate everything derived from the previous model.
        self._loaded_caps = None
        self._model_id = ""
        self._humanoid_bones = set()
        self._expressions = []
        self._has_lookat = False
        self._expression_conflicts = {}
        self._actions.clear()
        self._clear_all_fx()
        self._last_hit = None
        self._model_bounds = None
        self._last_intent_payload = None
        self._active_motion = ""
        self._motion_playing = False
        self._idle_clip_active = False
        self._idle_next_at = None
        self._idle_last_clip = ""
        self._talking_clip_active = False
        self._talking_pose_name = ""
        self._talking_pose_ends_at = None
        self._talking_next_at = None
        self._body_gesture_name = ""
        self._body_gesture_ends_at = None
        self._active_pose_name = ""
        self._hand_pose_frame = {}
        if self._hand_blender is not None:
            self._hand_blender.reset()
        self._pose_notices.clear()
        self._pose_notice_warner.reset()
        self._sha1 = str(self._profile.get("sha1", "") or "")
        self._set_mood_target("idle", snap=True)
        try:
            self._send_load_model()
        except Exception as exc:
            logger.error("[vrm] swap load_model failed: %s", exc)
            return False
        return True

    def set_model_loaded_callback(
        self, callback: Callable[..., None] | None
    ) -> None:
        self._model_loaded_callback = callback

    def _send_view(self) -> None:
        view = self._view.clamped()
        self._view = view
        try:
            self._widget.set_view(
                view.yaw,
                view.pitch,
                view.zoom,
                view.pan_x,
                view.pan_y,
                view.pan_z,
            )
            self._widget.play_gesture("camera", args={"fov": self._view_fov})
        except (AttributeError, TypeError):
            logger.debug("[vrm] widget does not support set_view yet")

    def set_view(
        self,
        yaw: float,
        pitch: float,
        zoom: float,
        pan_x: float = 0.0,
        pan_y: float = 0.0,
        pan_z: float = 0.0,
        ease_ms: float = 0.0,
    ) -> None:
        """Set the orbit view (and pan) and forward it to the page."""
        self._view = VrmView(
            yaw, pitch, zoom, pan_x, pan_y, pan_z
        ).clamped()
        view = self._view
        try:
            self._widget.set_view(
                view.yaw,
                view.pitch,
                view.zoom,
                view.pan_x,
                view.pan_y,
                view.pan_z,
                ease_ms,
            )
        except (AttributeError, TypeError):
            # A widget/test double that predates Step 16c only takes three
            # arguments; keep the old contract working.
            try:
                self._widget.set_view(view.yaw, view.pitch, view.zoom)
            except (AttributeError, TypeError):
                logger.debug("[vrm] widget does not support set_view yet")

    def focus_preset(self, name: str) -> None:
        """Ask the page to frame a body region (full_body/upper_body/face/hands)."""
        try:
            self._widget.view_preset(str(name))
        except (AttributeError, TypeError):
            logger.debug("[vrm] widget does not support view presets yet")

    def zoom_at(self, x: float, y: float, steps: int) -> None:
        """Wheel-zoom toward the point under the cursor (page-side focus)."""
        try:
            self._widget.zoom_at(float(x), float(y), int(steps))
        except (AttributeError, TypeError):
            logger.debug("[vrm] widget does not support zoom_at yet")

    def _on_view_state(self, payload: Mapping[str, Any] | None) -> None:
        """Adopt a view computed in the page (zoom-to-cursor / preset tween)."""
        if not isinstance(payload, Mapping):
            return
        self._view = VrmView.from_dict(payload)
        callback = self._view_changed_callback
        if callback is not None:
            try:
                callback(self._view)
            except Exception:
                logger.exception("[vrm] view_changed callback failed")

    @property
    def view(self) -> VrmView:
        return self._view

    def _poll_cursor(self) -> None:
        """Follow the global cursor even when the web view gets no mouse events."""
        try:
            global_pos = self._cursor_provider()
        except Exception:
            return
        if global_pos is None:
            return
        try:
            local = self._widget.mapFromGlobal(global_pos)
        except (AttributeError, TypeError):
            # The widget cannot report its screen position (e.g. a headless
            # fake); leave the last explicit feed_cursor target alone.
            return
        try:
            width = float(self._widget.width())
            height = float(self._widget.height())
        except (AttributeError, TypeError, ValueError):
            return
        if width <= 0.0 or height <= 0.0:
            return

        half_w = width / 2.0
        half_h = height / 2.0
        try:
            screen = QGuiApplication.screenAt(global_pos)
            if screen is None:
                screen = self._widget.screen()
            geometry = screen.availableGeometry()
            half_w = max(float(geometry.width()) / 2.0, 1.0)
            half_h = max(float(geometry.height()) / 2.0, 1.0)
        except (AttributeError, TypeError, ValueError):
            pass

        x = _clamp((float(local.x()) - width / 2.0) / half_w, -1.0, 1.0)
        y = _clamp((height / 2.0 - float(local.y())) / half_h, -1.0, 1.0)
        self._cursor_x = x
        self._cursor_y = y
        self._maybe_probe_hit(float(local.x()), float(local.y()))

    # ── animation timer ───────────────────────────────────────────────────────

    def _ensure_timer(self) -> QTimer:
        if self._timer is None:
            timer = QTimer()
            timer.setTimerType(Qt.TimerType.PreciseTimer)
            timer.timeout.connect(self._tick_animation)
            self._timer = timer
        self._timer.setInterval(max(1, round(1000.0 / self._fps)))
        return self._timer

    def _start_timer(self) -> None:
        # Unit tests construct the renderer without a QApplication; they drive
        # _tick_animation directly with a fake clock.
        if not self._start_timer_enabled or QCoreApplication.instance() is None:
            return
        try:
            timer = self._ensure_timer()
            timer.start()
        except Exception as exc:  # pragma: no cover - platform/Qt failure
            logger.warning("[vrm] could not start animation timer: %s", exc)

    def _tick_animation(self) -> None:
        try:
            self._tick()
        except Exception:
            logger.exception("[vrm] animation tick failed")

    def _tick(self) -> None:
        """Compose and send exactly one absolute intent frame."""
        if self._loaded_caps is None:
            self._last_tick_at = self._clock()
            return
        now = float(self._clock())
        last = self._last_tick_at
        self._last_tick_at = now
        dt = _clamp(now - last, 0.0, 0.1)
        if dt <= 0.0:
            dt = 1.0 / self._fps
        if self._cursor_follow:
            self._poll_cursor()
        self._advance_mood(dt)
        self._service_idle_clips(now)
        self._service_talking_gestures(now)
        self._expire_fx(now)
        additive, override = self._compose_intents(dt, now)
        self.set_intents(additive, override)

    def _build_capabilities(self, raw: dict[str, Any]) -> Capabilities:
        """Translate the ``loaded`` event payload into ``Capabilities``.

        The heavy lifting lives in ``capabilities_from_loaded`` so the real-file
        test can exercise the exact same mapping without a Qt widget.  Evelyn's
        mood vocabulary comes from ``config/vrm_moods.json`` and is filtered to
        the preset expressions this model actually reports.
        """
        caps = capabilities_from_loaded(
            raw, self._map, self._model_id, self._moods
        )
        # Step 16e/16f: advertise which gesture clips and body-spec pose
        # timelines this renderer can play, so motion-gated body tags are
        # offered only where they exist.  Legacy clip names stay as aliases of
        # their replacement pose timelines.
        motions = set(caps.gestures)
        for clip in self._clips:
            motions.add(clip.name)
            motions.update(clip.tags)
        for gesture in self._gestures:
            motions.update(gesture.capability_names())
        if motions:
            caps.gestures = motions
        return caps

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

    # ── one-frame intent composition ──────────────────────────────────────────

    def _face_safe_expression_target(self) -> dict[str, float]:
        """The mood's expression layer after the blink/mouth safety caps."""
        if self._mood_spec is None:
            return {}
        speaking = bool(self._speaking)
        weights = face_safe_weights(
            self._mood_spec,
            self._expression_conflicts,
            speaking=speaking,
            eye_open_floor=self._moods.eye_open_floor,
            speaking_mouth_budget=self._moods.speaking_mouth_budget,
            idle_mouth_budget=self._moods.idle_mouth_budget,
        )
        eye, mouth = expression_conflict_load(
            weights, self._expression_conflicts
        )
        signature = (
            self._mood_spec.name,
            speaking,
            tuple(sorted(weights.items())),
        )
        if signature != self._face_safe_log:
            self._face_safe_log = signature
            configured = self._mood_spec.expressions
            if weights != configured:
                logger.info(
                    "[vrm] face-safe mood %r%s: %s (eye %.2f, mouth %.2f; "
                    "floor %.2f, mouth budget %.2f)",
                    self._mood_spec.name,
                    " while speaking" if speaking else "",
                    ", ".join(
                        f"{name} {configured.get(name, 0.0):.2f}->{weight:.2f}"
                        for name, weight in sorted(weights.items())
                    ) or "(none)",
                    eye,
                    mouth,
                    self._moods.eye_open_floor,
                    (
                        self._moods.speaking_mouth_budget
                        if speaking
                        else self._moods.idle_mouth_budget
                    ),
                )
        return weights

    def _set_mood_target(self, mood: str, *, snap: bool = False) -> None:
        """Resolve *mood* to a configured spec and set both fade targets."""
        requested = str(mood).strip().lower()
        spec: MoodSpec = self._moods.target(requested)
        if spec.name != requested and requested:
            logger.debug("[vrm] unknown mood %r; using idle", requested)
        self._current_mood = spec.name
        self._mood_spec = spec
        self._mood_expr_target = self._face_safe_expression_target()
        self._mood_intent_target = dict(spec.intents)
        if snap:
            self._mood_expr_current = dict(self._mood_expr_target)
            self._mood_intent_current = dict(self._mood_intent_target)

    def _advance_mood(self, dt: float) -> None:
        """Crossfade expression and intent mood layers toward the target."""
        # Speaking starts/stops between mood changes, and it changes the mouth
        # budget, so re-derive the expression target every tick.
        self._mood_expr_target = self._face_safe_expression_target()
        k = self._moods.crossfade_k
        self._mood_expr_current = ease_weights(
            self._mood_expr_current, self._mood_expr_target, dt, k
        )
        self._mood_intent_current = ease_weights(
            self._mood_intent_current, self._mood_intent_target, dt, k
        )

    def _compose_intents(
        self, dt: float, now: float
    ) -> tuple[dict[str, float], dict[str, float]]:
        """Build the layered intent frame for this tick.

        Order is director/blink → timed body actions → lip sync → cursor.  The
        map clamps every value and ``set_intents`` emits the single command.
        """
        additive: dict[str, float] = {}
        override: dict[str, float] = {}

        state = self._fallback_state
        if self._director_enabled:
            state = self._behavior_state or self._fallback_state
            state.update(dt)
            state.set_speaking(self._speaking)
            if self._snapshot_publisher is not None:
                try:
                    self._snapshot_publisher()
                except Exception:
                    logger.exception("[vrm] snapshot publisher failed")

        self._director.set_wink_side(self._active_wink_side(now))
        # Keep the director advancing even when idle is off so blinks and touch
        # gestures still work.  Zero liveliness removes the idle drift while the
        # event layers (nod / touch / lean) stay independent of `motion`.
        apply_motion = self._director_enabled
        self._director.set_liveliness(
            self._liveliness if (apply_motion and self._idle_enabled) else 0.0
        )
        frame = self._director.update(
            dt,
            state,
            idle_gain=self._map.idle_gain if self._idle_enabled else None,
        )
        if apply_motion:
            additive.update(frame.additive)
            override.update(frame.override)

        # Blink is a short reflex and stays active even when idle motion is off.
        # Step 18a: the panel can keep the eyes open without disabling the
        # director's other work.
        if self._blink_enabled:
            left, right = frame.blink
            if left is not None:
                override["eye.left.open"] = left
            if right is not None:
                override["eye.right.open"] = right

        # Mood body offsets are a second additive layer: they fade with the
        # mood and never replace the director, actions, lip sync, or cursor.
        for name, value in self._mood_intent_current.items():
            if abs(value) > 1e-6:
                additive[name] = additive.get(name, 0.0) + value

        self._fold_action_intents(additive, override, now)

        mouth = self._mouth_value(dt, now)
        if mouth is not None:
            override["mouth.open"] = mouth

        # Step 16e: finger poses are a separate additive layer (JSON keeps them
        # out of the semantic intent map).  JS skips any finger a clip animates.
        if self._hand_blender is not None:
            self._hand_pose_frame = self._hand_blender.update(
                dt, set(self._humanoid_bones)
            )
        else:
            self._hand_pose_frame = {}

        # Cursor gaze is eased toward its target: head yaw/
        # pitch at 12/10 degrees, eyes at half scale of their normalized range.
        # The 18a panel can disable it entirely or scale it without touching
        # the authored per-mood intents.
        ease = 1.0 - math.exp(-10.0 * dt)
        self._cursor_cur_x += (self._cursor_x - self._cursor_cur_x) * ease
        self._cursor_cur_y += (self._cursor_y - self._cursor_cur_y) * ease
        if self._cursor_follow and self._gaze_strength > 1e-6:
            gain = self._gaze_strength
            if abs(self._cursor_cur_x) > 1e-6:
                additive["head.yaw"] = (
                    additive.get("head.yaw", 0.0)
                    + self._cursor_cur_x * _CURSOR_HEAD_YAW_DEG * gain
                )
                additive["eyes.x"] = (
                    additive.get("eyes.x", 0.0)
                    + self._cursor_cur_x * _CURSOR_EYE_SCALE * gain
                )
            if abs(self._cursor_cur_y) > 1e-6:
                additive["head.pitch"] = (
                    additive.get("head.pitch", 0.0)
                    + self._cursor_cur_y * _CURSOR_HEAD_PITCH_DEG * gain
                )
                additive["eyes.y"] = (
                    additive.get("eyes.y", 0.0)
                    + self._cursor_cur_y * _CURSOR_EYE_SCALE * gain
                )

        return additive, override

    def _active_wink_side(self, now: float) -> str | None:
        for action in self._actions:
            if action.get("kind") == "wink" and action["ends_at"] > now:
                side = action.get("side")
                return side if side in ("left", "right") else None
        return None

    def _fold_action_intents(
        self,
        additive: dict[str, float],
        override: dict[str, float],
        now: float,
    ) -> None:
        alive: list[dict[str, Any]] = []
        for action in self._actions:
            if action["ends_at"] <= now:
                continue
            alive.append(action)
            start = float(action["start"])
            ends_at = float(action["ends_at"])
            total = ends_at - start
            if total <= 0.0:
                env = 1.0
            else:
                env = min(
                    1.0,
                    (now - start) / _ACTION_FADE_S,
                    (ends_at - now) / _ACTION_FADE_S,
                )
            env = _clamp(env, 0.0, 1.0)
            intents = action.get("intents") or {}
            if action.get("mode") == "override":
                for name, value in intents.items():
                    override[str(name)] = float(value) * env
            else:
                for name, value in intents.items():
                    key = str(name)
                    additive[key] = additive.get(key, 0.0) + float(value) * env
        self._actions = alive

    def _mouth_value(self, dt: float, now: float) -> float | None:
        """Envelope-driven mouth, a capped flap, or a closed mouth.

        Step 16d rules:
        * an installed envelope drives the VRM mouth shaper (cap + gate +
          dt-scaled smoothing + viseme blend);
        * audio without an envelope keeps a *capped* random flap;
        * no audio at all (TTS failed, cue part, silence) keeps the mouth shut.

        Returns the ``aa`` weight (or the flap value); the viseme weights are
        stashed in ``self._mouth_visemes`` for ``set_intents``.
        """
        self._mouth_visemes = {}
        if (
            self._speaking
            and self._lip_sync_enabled
            and self._speech_started_at is not None
            and self._lip.has_envelope
        ):
            pos_ms = max(0.0, (now - self._speech_started_at) * 1000.0)
            raw: float | None = None
            if not (
                self._mouth_duration_ms > 0.0
                and pos_ms > self._mouth_duration_ms
            ):
                raw = index_envelope(
                    self._mouth_env,
                    self._mouth_frame_ms,
                    pos_ms,
                    self._lip_sync_offset_ms,
                )
            frame = self._mouth_shaper.update(
                raw, dt, set(self._expressions)
            )
            if frame.viseme and frame.viseme_weight > 0.0:
                self._mouth_visemes[frame.viseme] = frame.viseme_weight
            self._mouth_current = frame.total
            return frame.open

        # Audio exists but its envelope could not be decoded: keep a gentle
        # flap, hard-capped at mouth_max so it can never look wide again.
        if (
            self._speaking
            and self._lip_sync_enabled
            and self._mouth_audio_without_envelope
        ):
            cap = self._mouth_shaper.mouth_max
            self._mouth_noise_timer += dt
            if self._mouth_noise_timer > _MOUTH_FLAP_INTERVAL_S:
                self._mouth_noise_timer = 0.0
                self._mouth_target = self._rng.uniform(0.0, cap)
            self._mouth_current = smooth_toward(
                self._mouth_current,
                self._mouth_target,
                dt,
                DEFAULT_ATTACK_S,
                DEFAULT_RELEASE_S,
            )
            return min(cap, self._mouth_current)

        # Not speaking, or no audio: release to exactly zero and stop.
        self._mouth_target = 0.0
        self._mouth_shaper.update(None, dt, set(self._expressions))
        self._mouth_current = smooth_toward(
            self._mouth_current,
            0.0,
            dt,
            DEFAULT_ATTACK_S,
            DEFAULT_RELEASE_S,
        )
        if self._mouth_current < 1e-3:
            self._mouth_current = 0.0
            return None
        return self._mouth_current

    # ── AvatarRenderer protocol ───────────────────────────────────────────────

    def update_art(
        self, mood: str, mouth_open: bool, crossfade: bool = True
    ) -> None:
        if mouth_open:
            self._interrupt_idle_clip()
        self._speaking = bool(mouth_open)
        self._set_mood_target(mood, snap=not crossfade)
        if not self._speaking:
            self._stop_talking_clip(
                float(self._clock()), schedule=False
            )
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
        """Raycast hit-test at a widget-local point.

        Step 15 replaces the old projected-bounding-box test with the page's
        mesh raycast.  The browser result is asynchronous, so this uses the most
        recent result near the click and asks the page for a fresh one; before
        any result exists it stays permissive so a click during loading works.
        """
        if self._loaded_caps is None:
            return True
        hit = self._nearby_hit(local_x, local_y, max_age=0.25)
        if hit is None:
            # A stale/far result must never reject a click.  Ask for a fresh
            # precise hit while staying permissive for this one.
            self._maybe_probe_hit(local_x, local_y, precise=True)
            return True
        return bool(hit.get("inside"))

    def feed_cursor(self, local_x: float, local_y: float) -> None:
        """Point the eyes at a widget-local cursor position.

        Stores a blended target only; the next animation tick adds it to the
        frame, so cursor movement never emits an out-of-band command.  Intent
        values are normalized -1..1 (``eyes.x +`` = character's left).

        The same cursor movement also refreshes the asynchronous raycast cache
        used by ``hit_test`` and the touch zones.
        """
        try:
            width = float(self._widget.width())
            height = float(self._widget.height())
        except (AttributeError, TypeError, ValueError):
            return
        if width <= 0.0 or height <= 0.0:
            return
        self._cursor_x = _clamp(
            (float(local_x) - width / 2.0) / (width / 2.0), -1.0, 1.0
        )
        self._cursor_y = _clamp(
            (height / 2.0 - float(local_y)) / (height / 2.0), -1.0, 1.0
        )
        self._maybe_probe_hit(float(local_x), float(local_y))

    def set_idle_enabled(self, enabled: bool) -> None:
        self._idle_enabled = bool(enabled)
        if not self._idle_enabled:
            self._stop_idle_clip(float(self._clock()), schedule=False)

    def set_fps(self, fps: int) -> None:
        self._fps = max(1, min(240, int(fps)))
        self._widget.set_fps(self._fps)
        if self._timer is not None:
            self._timer.setInterval(max(1, round(1000.0 / self._fps)))

    # ── Step 18a live controls ────────────────────────────────────────────────

    def set_mouth_params(
        self,
        *,
        mouth_max: float | None = None,
        mouth_gain: float | None = None,
        mouth_floor: float | None = None,
    ) -> None:
        """Update the VRM mouth shaper without rebuilding the renderer."""
        shaper = self._mouth_shaper
        if mouth_max is not None:
            shaper.mouth_max = _clamp(float(mouth_max), 0.0, 1.0)
        if mouth_gain is not None:
            shaper.mouth_gain = max(0.0, float(mouth_gain))
        if mouth_floor is not None:
            shaper.mouth_floor = _clamp(float(mouth_floor), 0.0, 0.999)

    def set_lip_sync_enabled(self, enabled: bool) -> None:
        self._lip_sync_enabled = bool(enabled)
        if not self._lip_sync_enabled:
            self._lip.clear()

    def set_lip_sync_offset_ms(self, value: float) -> None:
        self._lip_sync_offset_ms = float(value)
        self._lip.offset_ms = self._lip_sync_offset_ms

    def set_blink_enabled(self, enabled: bool) -> None:
        self._blink_enabled = bool(enabled)

    def set_cursor_follow(self, enabled: bool) -> None:
        self._cursor_follow = bool(enabled)
        if not self._cursor_follow:
            self._cursor_x = 0.0
            self._cursor_y = 0.0

    def set_gaze_strength(self, value: float) -> None:
        self._gaze_strength = _clamp(float(value), 0.0, 2.0)

    def set_idle_clips_enabled(self, enabled: bool) -> None:
        self._idle_clips_enabled = bool(enabled)
        if not self._idle_clips_enabled:
            self._stop_idle_clip(float(self._clock()), schedule=False)

    def set_idle_clip_bounds(
        self, min_s: float | None = None, max_s: float | None = None
    ) -> None:
        if min_s is not None:
            self._idle_clip_min_s = max(0.1, float(min_s))
        if max_s is not None:
            self._idle_clip_max_s = max(self._idle_clip_min_s, float(max_s))
        self._idle_clip_max_s = max(
            self._idle_clip_min_s, self._idle_clip_max_s
        )

    def set_talking_gestures_enabled(self, enabled: bool) -> None:
        self._talking_gestures_enabled = bool(enabled)
        if not self._talking_gestures_enabled:
            self._stop_talking_clip(float(self._clock()), schedule=False)

    def set_talking_gesture_gain(self, value: float) -> None:
        self._talking_gain = max(0.1, float(value))

    def preview_expression(
        self, name: str, weight: float = 1.0, reset_after_ms: int = 2500
    ) -> bool:
        """Briefly show an expression, then release it (18a calibration)."""
        expression = str(name or "").strip()
        if not expression or expression not in self._expressions:
            return False
        self._widget.set_expression(expression, weight=weight)
        QTimer.singleShot(
            max(100, int(reset_after_ms)),
            lambda: self._widget.set_expression(expression, 0.0),
        )
        return True

    def save_expression_tag(self, tag: str, expression: str) -> str:
        """Persist ``tag -> expression`` into the current model profile."""
        clean_tag = str(tag or "").strip()
        clean_expression = str(expression or "").strip()
        if not clean_tag:
            raise ValueError("A mood tag is required")
        if clean_expression not in self._expressions:
            raise ValueError(f"Unknown expression {clean_expression!r} for this model")
        if self._profile_path is None:
            raise ValueError("No model profile is available to save into")
        tags = self._profile.get("expression_tags")
        if not isinstance(tags, dict):
            tags = {}
            self._profile["expression_tags"] = tags
        tags[clean_tag] = clean_expression
        save_profile(self._profile_path, self._profile)
        return str(self._profile_path)

    def set_behavior_director(self, enabled: bool) -> None:
        self._director_enabled = bool(enabled)

    def set_behavior_state(self, behavior_state: BehaviorState | None) -> None:
        """Supply the shared BehaviorState the director reads each tick."""
        self._behavior_state = behavior_state

    def set_liveliness(self, value: float) -> None:
        self._liveliness = _clamp(float(value), 0.0, 1.0)
        self._director.set_liveliness(self._liveliness)

    def note_speech_start(
        self, text: str = "", started_at: float | None = None
    ) -> None:
        self._interrupt_idle_clip()
        if not self._speaking:
            self._talking_next_at = None
        self._speaking = True
        # Step 16d: prefer the real audio-start timestamp captured by the
        # playback thread; fall back to "now" for previews and older callers.
        self._speech_started_at = (
            self._clock() if started_at is None else float(started_at)
        )
        if not self._director_enabled or self._behavior_state is None:
            return
        state = self._behavior_state
        arousal = getattr(state, "arousal", 0.5)
        amplitude = (
            3.0
            * (0.5 + 0.6 * max(0.0, min(1.0, float(arousal))))
            * self._liveliness
        )
        if any(char in text for char in "!?"):
            amplitude *= 1.4
        self._director.nod(amplitude)

    def set_mouth_envelope(
        self, env: Sequence[float], frame_ms: float
    ) -> None:
        self._mouth_env = list(env)
        self._mouth_frame_ms = float(frame_ms)
        self._mouth_duration_ms = 0.0
        self._mouth_audio_without_envelope = False
        self._mouth_shaper.reset()
        if not self._lip_sync_enabled:
            return
        if not self._mouth_env or self._mouth_frame_ms <= 0.0:
            self._lip.clear()
            return
        self._lip.offset_ms = self._lip_sync_offset_ms
        self._lip.set_envelope(self._mouth_env, self._mouth_frame_ms)
        self._mouth_duration_ms = (
            len(self._mouth_env) * self._mouth_frame_ms
        )

    def clear_mouth_envelope(self, has_audio: bool = False) -> None:
        self._mouth_env = []
        self._mouth_frame_ms = 0.0
        self._mouth_duration_ms = 0.0
        # has_audio=True means the sentence played sound but no envelope could
        # be decoded; that is the only case that may keep the capped flap.
        self._mouth_audio_without_envelope = bool(has_audio)
        self._lip.clear()
        if not has_audio:
            self._mouth_target = 0.0
            self._mouth_current = 0.0
            self._mouth_visemes = {}
            self._mouth_shaper.reset()

    def apply_body_actions(
        self, actions: Sequence[Mapping[str, Any]]
    ) -> None:
        """Queue timed body actions as semantic intent offsets.

        look/gesture are additive with a 0.12 s fade envelope; wink is an
        eye-open override for its configured duration.  Nothing is sent here;
        the next animation tick folds the offsets into its single frame.
        """
        if not self._body_enabled:
            return
        if actions:
            self._interrupt_idle_clip()
            self._interrupt_talking_clip()
        now = float(self._clock())
        for action in actions:
            kind = str(action.get("kind", ""))
            if kind == "clear":
                self._actions.clear()
                self._clear_all_fx()
                self._director.touch_gesture("")
                if self._body_gesture_name:
                    self.stop_pose()
                    self._body_gesture_name = ""
                    self._body_gesture_ends_at = None
                continue
            if kind == "hand":
                self.set_hand_pose(str(action.get("name", "")))
                continue
            if kind == "fx":
                self._apply_fx_action(action)
                continue
            if kind == "gesture":
                gesture_name = str(action.get("name", ""))
                gesture = self.gesture_for_tag(gesture_name)
                if gesture is not None and self.play_body_gesture(
                    gesture.name, now
                ):
                    continue
                clip = self.clip_for_tag(gesture_name)
                if clip is not None and self.play_motion(clip.name, 1):
                    continue
            if kind not in ("look", "gesture", "wink"):
                continue
            duration = max(float(action.get("duration", 0.9) or 0.9), 0.2)
            if kind == "wink":
                side = str(action.get("side", "right"))
                if side not in ("left", "right"):
                    side = "right"
                intents = dict(action.get("intents") or {})
                if not intents:
                    intents = {f"eye.{side}.open": 0.0}
                self._actions.append(
                    {
                        "kind": kind,
                        "name": str(action.get("name", "")),
                        "mode": "override",
                        "intents": intents,
                        "side": side,
                        "start": now,
                        "ends_at": now + duration,
                    }
                )
                continue
            intents = dict(action.get("intents") or {})
            if not intents:
                logger.debug(
                    "[vrm] body action %s:%r has no intents; skipped",
                    kind,
                    action.get("name"),
                )
                continue
            self._actions.append(
                {
                    "kind": kind,
                    "name": str(action.get("name", "")),
                    "mode": "add",
                    "intents": intents,
                    "start": now,
                    "ends_at": now + duration,
                }
            )

    def _clear_fx(self, name: str) -> None:
        self._active_fx.pop(name, None)
        setter = getattr(self._widget, "set_expression", None)
        if callable(setter):
            try:
                setter(name, 0.0)
            except (AttributeError, TypeError):
                pass

    def _clear_all_fx(self) -> None:
        for name in list(self._active_fx):
            self._clear_fx(name)

    def _expire_fx(self, now: float) -> None:
        expired = [name for name, ends_at in self._active_fx.items() if now >= ends_at]
        for name in expired:
            self._clear_fx(name)

    def _apply_fx_action(self, action: Mapping[str, Any]) -> None:
        """Apply the first registered model expression named by the action.

        Honors ``duration`` (default 3.0 s) and clears any previously active fx
        expression when replaced so an fx action can never latch permanently.
        """
        candidates: list[str] = []
        expression = action.get("expression")
        if isinstance(expression, str) and expression:
            candidates.append(expression)
        expression_any = action.get("expression_any")
        if isinstance(expression_any, str):
            candidates.append(expression_any)
        elif isinstance(expression_any, (list, tuple, set)):
            candidates.extend(str(name) for name in expression_any if name)
        try:
            raw_dur = float(action.get("duration", 3.0) or 3.0)
        except (TypeError, ValueError):
            raw_dur = 3.0
        duration = max(0.2, raw_dur) if math.isfinite(raw_dur) else 3.0
        now = float(self._clock())
        for name in candidates:
            if name in self._expressions:
                # Cancel any different active fx expression so effects don't pile up.
                for prev in list(self._active_fx):
                    if prev != name:
                        self._clear_fx(prev)
                self._active_fx[name] = now + duration
                self._widget.set_expression(name, weight=1.0)
                return

    def set_intents(
        self,
        additive: Mapping[str, float],
        override: Mapping[str, float],
    ) -> None:
        """Translate semantic intents and send one absolute VRM pose.

        The map is measured data; JavaScript only clears stale targets and
        adds the resulting bone offsets to the stored rest pose each frame.
        Expression weights are composed as ``clamp(mood + intent, 0, 1)`` so
        mood expressions, lip sync, blink, and gestures coexist.
        """
        add = dict(additive) if additive else {}
        over = dict(override) if override else {}
        pose = self._map.intents_to_pose(
            add,
            over,
            humanoid_bones=self._humanoid_bones,
            expressions=set(self._expressions),
            has_lookat=self._has_lookat,
            expression_layer=self._mood_expr_current,
        )
        pose_dict = pose.to_dict()
        # Step 16d: add the deterministic viseme blend on top of the mapped aa
        # weight and enforce a hard sum ceiling across all mouth viseme channels.
        if self._mouth_visemes:
            expressions = pose_dict.setdefault("expressions", {})
            for name, weight in self._mouth_visemes.items():
                if name in self._expressions and weight > 0.0:
                    expressions[name] = _clamp(
                        float(expressions.get(name, 0.0)) + float(weight),
                        0.0,
                        1.0,
                    )
            mouth_keys = ("aa", "ih", "ou", "ee", "oh")
            mouth_sum = sum(float(expressions.get(k, 0.0)) for k in mouth_keys)
            if mouth_sum > 1.0:
                scale = 1.0 / mouth_sum
                for k in mouth_keys:
                    if k in expressions:
                        expressions[k] = float(expressions[k]) * scale
        payload = _rounded_payload_key((add, over, pose_dict))
        if self._last_intent_payload == payload:
            return
        self._last_intent_payload = payload
        self._widget.set_intents(
            additive=add or None,
            override=over or None,
            pose=pose_dict,
            hand_pose=self._hand_pose_frame or None,
        )

    def set_hand_pose(self, name: str) -> bool:
        """Request a named hand pose (relaxed/open/fist/point/...)."""
        if self._hand_blender is None:
            return False
        return self._hand_blender.set_pose(str(name))

    def play_touch_gesture(self, name: str) -> None:
        # A body-spec pose timeline wins over a VRMA clip for gesture tags;
        # otherwise a manifest clip wins when the tag exists, and the existing
        # procedural content/startle envelopes remain the fallback.
        self._last_touch_at = float(self._clock())
        self._interrupt_idle_clip()
        self._interrupt_talking_clip()
        gesture = self.gesture_for_tag(str(name))
        if gesture is not None and self.play_body_gesture(
            gesture.name, float(self._clock())
        ):
            self._talking_next_at = None
            return
        self.stop_pose()
        clip = self.clip_for_tag(str(name))
        if clip is not None and self.play_motion(clip.name, 1):
            return
        self._director.touch_gesture(str(name))

    def play_motion(self, name: str, loops: int = 1) -> bool:
        """Play a manifest VRMA clip on the normalized humanoid.

        The clip is the base layer; director intents stay additive on top.
        ``loops=0`` means repeat forever.
        """
        if self._idle_clip_active:
            # A caller-requested clip takes over; the page crossfades from the
            # idle clip, so no explicit stop is needed.
            self._idle_clip_active = False
            self._idle_next_at = None
            self._motion_playing = False
        clip = self._clips_by_name.get(str(name))
        if clip is None:
            logger.debug("[vrm] play_motion(%r): no such clip", name)
            return False
        play = getattr(self._widget, "play_clip", None)
        if not callable(play):
            logger.debug("[vrm] widget does not support VRMA playback")
            return False
        try:
            play(clip.name, clip.path.as_uri(), max(0, int(loops)))
        except (AttributeError, TypeError, ValueError, OSError) as exc:
            logger.warning("[vrm] play_clip(%r) failed: %s", name, exc)
            return False
        self._active_motion = clip.name
        self._motion_playing = True
        self._idle_next_at = None
        return True

    def stop_motion(self) -> None:
        stop = getattr(self._widget, "stop_clip", None)
        if callable(stop):
            try:
                stop()
            except (AttributeError, TypeError):
                pass
        self._active_motion = ""
        self._motion_playing = False
        self._idle_clip_active = False
        self._idle_next_at = None

    def motion_is_playing(self) -> bool:
        return self._motion_playing

    def motion_names(self) -> list[str]:
        return [clip.name for clip in self._clips]

    def gesture_for_tag(self, tag: str) -> VrmGesture | None:
        """Return the body-spec pose timeline matching a gesture tag."""
        wanted = str(tag).strip().lower()
        if not wanted:
            return None
        exact = self._gestures_by_name.get(str(tag).strip())
        if exact is not None:
            return exact
        for gesture in self._gestures:
            if gesture.matches(wanted):
                return gesture
        return None

    def gesture_names(self) -> list[str]:
        return [gesture.name for gesture in self._gestures]

    def play_body_gesture(self, name: str, now: float | None = None) -> bool:
        """Play a body-tag/touch gesture as a body-spec pose timeline."""
        gesture = self.gesture_for_tag(str(name))
        if gesture is None or gesture.kind != "gesture":
            return False
        if self._talking_clip_active:
            self._interrupt_talking_clip()
        if self._motion_playing or self._idle_clip_active:
            self.stop_motion()
        if not self.play_pose_timeline(
            gesture.timeline, loops=1, name=gesture.name
        ):
            return False
        started = float(self._clock()) if now is None else float(now)
        self._body_gesture_name = gesture.name
        self._body_gesture_ends_at = started + gesture.duration
        self._talking_next_at = None
        return True

    def play_pose_timeline(
        self,
        timeline: Any,
        *,
        loops: int = 1,
        speed: float = 1.0,
        fade_in_ms: float = 250.0,
        fade_out_ms: float = 250.0,
        name: str = "",
    ) -> bool:
        """Validate a semantic timeline and send browser-ready bone keys.

        Poses are relative to the rest pose.  Python expands the semantic
        controls and hand poses once, so the page only interpolates degrees and
        the Studio and pet share exactly the same numbers.
        """
        if self._body_spec is None:
            logger.debug("[vrm] play_pose_timeline: body spec unavailable")
            return False
        play = getattr(self._widget, "play_pose_timeline", None)
        if not callable(play):
            logger.debug("[vrm] widget does not support pose timelines")
            return False
        expressions = set(self._expressions) if self._loaded_caps is not None else None
        clean, warnings = validate_timeline(
            timeline,
            self._body_spec,
            expressions=expressions,
            hand_library=self._hand_library,
        )
        for warning in warnings:
            logger.debug("[vrm] pose timeline: %s", warning)
        resolved_name = str(name or clean.get("name") or "")
        keys = []
        notices: list[str] = []
        for key in clean.get("keys", []):
            pose = key.get("pose") or {}
            bones = pose_to_bone_degrees(
                pose,
                self._body_spec,
                hand_library=self._hand_library,
                available=self._humanoid_bones or None,
                notices=notices,
            )
            keys.append(
                {
                    "t": float(key.get("t", 0.0)),
                    "ease": str(key.get("ease", "smooth")),
                    "bones": bones,
                    "expressions": dict(pose.get("expressions") or {}),
                    "gaze": dict(pose.get("gaze") or {}),
                }
            )
        if notices:
            unique = list(dict.fromkeys(notices))
            self._record_pose_notice(resolved_name, "; ".join(unique))
        if not keys:
            return False
        try:
            play(
                keys,
                loops=max(0, int(loops)),
                speed=max(0.05, float(speed)),
                fade_in_ms=max(0.0, float(fade_in_ms)),
                fade_out_ms=max(0.0, float(fade_out_ms)),
                max_speed=float(self._body_spec.get("max_speed_deg_s", 540.0)),
                name=resolved_name,
            )
        except (AttributeError, TypeError, ValueError) as exc:
            logger.warning("[vrm] play_pose_timeline failed: %s", exc)
            return False
        self._active_pose_name = resolved_name
        return True

    def stop_pose(self, *, immediate: bool = False) -> None:
        stop = getattr(self._widget, "stop_pose", None)
        if callable(stop):
            try:
                stop(immediate=bool(immediate))
            except (AttributeError, TypeError):
                pass
        self._active_pose_name = ""

    def pose_is_playing(self) -> bool:
        return bool(self._active_pose_name)

    def clip_for_tag(self, tag: str) -> VrmClip | None:
        """Return the first manifest clip matching a gesture/touch tag."""
        for clip in self._clips:
            if clip.matches(tag):
                return clip
        return None

    def known_moods(self) -> list[str]:
        if self._loaded_caps is not None:
            return list(self._loaded_caps.moods)
        return self._moods.mood_names()

    def capabilities(self) -> Capabilities:
        if self._loaded_caps is not None:
            return self._loaded_caps
        # Minimal safe result before the model loads.  Mood names are known
        # from config even though no expression can be applied yet.
        return Capabilities(
            renderer="vrm",
            model_id="",
            moods=self._moods.mood_names(),
            expressions=[],
            # Nothing is live until a model reports its bones/expressions.
            intents=set(),
                gestures=set(),
                has_lookat=False,
            )

    def reload_emotions(self) -> None:
        """Re-read ``vrm_moods.json`` without restarting the app.

        The current mood keeps fading from its present weights to the new
        target, so an edited preset is picked up on the next tick.  Capabilities
        are refreshed in place when a model is already loaded.
        """
        self._moods = load_vrm_moods(self._moods_path)
        requested = self._current_mood
        if self._moods.spec(requested) is None:
            requested = "idle"
        self._set_mood_target(requested)
        if self._loaded_caps is not None:
            self._loaded_caps.moods = self._moods.available_moods(
                set(self._expressions)
            )
            self._loaded_caps.meta["mood_map"] = str(
                self._moods.source or ""
            )
            self._loaded_caps.meta["mood_crossfade_k"] = self._moods.crossfade_k
        logger.info(
            "[vrm] moods reloaded from %s: %s",
            self._moods_path,
            ", ".join(self._moods.mood_names()),
        )

    def is_body_enabled(self) -> bool:
        return self._body_enabled

    def set_body_log_enabled(self, enabled: bool) -> None:
        self._body_log_enabled = bool(enabled)

    def set_snapshot_publisher(
        self, callback: Callable[[], None] | None
    ) -> None:
        self._snapshot_publisher = callback

    def dispose(self) -> None:
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
        try:
            self._widget.dispose()
        except Exception as exc:
            logger.debug("[vrm] dispose error: %s", exc)

    # ── widget accessor (for Pet layout) ─────────────────────────────────────

    @property
    def widget(self) -> VrmWidget:
        """Return the underlying Qt widget for geometry management."""
        return self._widget
