"""Evelyn's desktop pet GUI.

This module owns process startup, CLI/config resolution, the PetCompanion
controller, and the Pet window. Reusable Qt-only building blocks live in
``src/gui/``; the shared conversation pipeline lives in ``src/she.py``.

Run:
    python src/app.py
    python src/app.py --hotkey f9 --size 400
    python src/app.py --art characters/marin --config-dir config
"""
import os
import re
import sys
import json
import time
import atexit
import logging
import argparse
import threading
import datetime
import random
from pathlib import Path
from typing import Callable, Dict, List, Optional

from gui.startup import (
    ensure_env_keys, import_keyboard, install_crash_handlers,
    redirect_missing_std_streams,
)

# ── pythonw safety (item 5) ───────────────────────────────────────────────────
# pythonw.exe has no console; stdout/stderr are None, which crashes anything
# that tries to print (progress bars, logger StreamHandler, etc.).
ROOT = Path(__file__).resolve().parent.parent

redirect_missing_std_streams()
install_crash_handlers(ROOT)
# ─────────────────────────────────────────────────────────────────────────────

import pygame

# Global hotkeys need the optional `keyboard` package (Windows-focused).  Keep
# the app importable on CI / non-Windows: hotkeys are skipped with one log line.
keyboard, _KEYBOARD_ERROR = import_keyboard()
_KEYBOARD_AVAILABLE = keyboard is not None

from PySide6.QtCore import (
    Qt, QTimer, QPoint, QRect, QEvent, QObject, QRunnable, QThreadPool, Signal,
)
from PySide6.QtGui import QIcon, QGuiApplication, QCursor, QWheelEvent, QRegion
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QSystemTrayIcon, QMenu,
    QInputDialog, QMessageBox, QLineEdit, QFileDialog,
)

from she import VoiceCompanion
from core.config import Config
from core.model import parse_mood_tag, split_sentences
from core.notices import RateLimitedWarner, read_json_state, write_json_state
from core.recording import InterruptMonitor
from body_tags import (
    StreamingTagParser,
    actions as body_actions,
    build_body_prompt,
    reload_body_actions as reload_body_actions_config,
)

# Qt-facing building blocks (art, signal bus, widgets, background helpers).
from gui import art as _ui_art
from gui.bus import Bus
from gui.click_through import (
    POLL_MS,
    ClickThroughController,
    apply_click_through,
    click_through_supported,
    rect_union_contains,
)
from gui.runtime import ProactiveTimer, WakeWordThread
from gui.lifecycle import (
    ShutdownCoordinator,
    prepare_keyboard,
    shutdown_keyboard,
    shutdown_webengine,
    stop_tqdm_monitor,
)
from gui.widgets import (
    BubbleTail, FaceLabel, StatusIndicator, TouchZoneOverlay, TypingIndicator,
)

# Phase 2b: pure behavior state model + motion budget (no GL/Qt — safe to import
# unconditionally; only used when the Live2D renderer is active).
from behavior_state import BehaviorState, FeelingsBucket
from proactive import ProactiveChooser, ProactiveLimits, ProactiveScheduler
from body_stats import BodyStats

# Feature 13: touch-reaction zones + input classification.  core.touch is pure
# (json + dataclasses only) — safe to import unconditionally, incl. headless
# runs. Modes: quick click = talk (unchanged), Ctrl+click on a zone = poke,
# still-hold on the head zone = pat. Zones: head / face / shoulders ONLY.
from core.touch import (
    TouchClassifier, Outcome as TouchOutcome,
    find_zone as touch_find_zone,
    get_config as get_touch_config,
)
# Feature 15: the model frame — a model-space crop that fills the face square.
# It decouples the window size from the model's framing and gives the touch
# zones an exact mapping (no calibration constants).
from core.framing import Frame, Framing, resize_edge_at
# Feature 16: her circadian rhythm — the wall clock biases her state axes and
# the prompt (guarded: a missing module leaves today's behaviour exactly).
try:
    from core.circadian import (
        get_config as _circadian_cfg,
        prompt_line as _circadian_prompt_line,
        snapshot as _circadian_snapshot,
        describe_time as _circadian_describe,
        bias as _circadian_bias,
    )
except ImportError:            # pragma: no cover — headless stub environments
    _circadian_cfg = _circadian_prompt_line = _circadian_snapshot = None
    _circadian_describe = _circadian_bias = None
# Feature 17: her own life — a simulated daily agenda (pure; like circadian).
try:
    from core.agenda import (
        get_config as _agenda_cfg,
        prompt_line as _agenda_prompt_line,
        AgendaWatch as _AgendaWatch,
    )
except ImportError:            # pragma: no cover
    _agenda_cfg = _agenda_prompt_line = _AgendaWatch = None
# Feature 18: dangling topics — threads she asks about later (pure core).
try:
    from core.threads import (
        get_config as _threads_cfg,
        ThreadStore as _ThreadStore,
        ask_line as _threads_ask_line,
        STATE_PATH as _THREADS_STATE_PATH,
    )
except ImportError:            # pragma: no cover
    _threads_cfg = _ThreadStore = _threads_ask_line = None
    _THREADS_STATE_PATH = None
# Feature 19: interruption manners — recovery line, clash-free typing cut-in.
try:
    from core.interruption import (
        get_config as _interruption_cfg,
        RecoveryGate as _RecoveryGate,
    )
except ImportError:            # pragma: no cover
    _interruption_cfg = _RecoveryGate = None
# Feature 13 Stage B + C: escalation/gating/mapping + spoken reactions (pure).
from touch_reactions import (
    gate as touch_gate,
    startle_only as touch_startle_only,
    TouchEscalation, get_escalation,
    resolve as touch_resolve,
    VoiceGate as TouchVoiceGate,
    get_spoken as get_touch_spoken,
    tier as touch_spoken_tier,
    pick_line as touch_pick_line,
)

logger = logging.getLogger(__name__)  # noqa: E402


def _model_error_text(exc: BaseException) -> str:
    """Actionable user-facing message for an LLM failure (no canned line/keys)."""
    try:
        from core.model import user_error_message
        return user_error_message(exc)
    except Exception:
        msg = getattr(exc, "user_message", None)
        if msg:
            return str(msg)
        return (
            "I couldn't answer because the language model failed. "
            "Fix: check the provider settings and API key in Settings > Brain, "
            "or choose a working primary provider."
        )


def _apply_llm_setting(companion, attr: str, value) -> None:
    """Apply a live Brain provider setting to config and the running model."""
    try:
        setattr(companion.config, attr, value)
    except Exception:
        pass
    if attr == "llm_primary_provider":
        try:
            provider = str(value or "").strip().lower()
            if provider not in ("gemini", "ollama"):
                provider = "gemini"
            companion.config.llm_primary_provider = provider
            companion.config.llm_provider = provider
            try:
                companion.config.persona["llm_primary_provider"] = provider
            except Exception:
                pass
        except Exception:
            pass
    configure = getattr(getattr(companion, "model", None), "configure", None)
    if callable(configure):
        configure(
            primary_provider=getattr(
                companion.config, "llm_primary_provider", "gemini"),
            fallback_enabled=bool(getattr(
                companion.config, "llm_fallback_enabled", True)),
            ollama_model=getattr(companion.config, "local_model", None),
            gemini_model=getattr(companion.config, "gemini_model", None),
            gemini_thinking_level=getattr(
                companion.config, "gemini_thinking_level", None),
        )

# ── Renderer availability check ──────────────────────────────────────────────
# The probe lives in avatar.factory so app.py never imports the Live2D widget
# module itself.  The factory stays lazy: a missing Live2D runtime returns None
# and Pet keeps its sprite fallback.
from avatar.config import (
    avatar_config_path, legacy_live2d_config_path, load_avatar_config,
    write_avatar_config,
)
from avatar.factory import (
    configure_opengl_format, create_renderer, live2d_available,
)
from avatar.renderer import AvatarRenderer
from avatar.vrm_models import (
    DEFAULT_PROFILES_DIR,
    VrmValidationError,
    format_license,
    import_vrm,
    load_profile,
    load_recent_models,
    remember_recent_model,
)
from avatar.view import (
    DEFAULT_FOV, DEFAULT_PITCH, DEFAULT_YAW, DEFAULT_ZOOM, VrmView,
)

# Large VRM imports (validate + SHA-1 + copy) run on a worker thread so the
# bubble and window stay responsive.  Tiny files used by tests stay synchronous.
_VRM_ASYNC_IMPORT_BYTES = 8 * 1024 * 1024


class _VrmImportSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


class _VrmImportTask(QRunnable):
    def __init__(
        self,
        source: Path,
        library: Path,
        signals: _VrmImportSignals,
    ) -> None:
        super().__init__()
        self._source = source
        self._library = library
        self._signals = signals

    def run(self) -> None:  # noqa: D401 - QRunnable API
        try:
            imported = import_vrm(self._source, self._library)
        except VrmValidationError as exc:
            self._signals.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001 - reported to the UI
            logger.exception("[vrm] background import failed for %s", self._source)
            self._signals.failed.emit(str(exc))
        else:
            self._signals.done.emit(imported)


_LIVE2D_AVAILABLE = live2d_available()
if not _LIVE2D_AVAILABLE:
    print("[Evelyn] live2d renderer unavailable - using sprite mode. "
          "If you expected the 3D model, run diagnose.bat and send "
          "diagnose_out.txt to the developer.")

# ── CLI args ──────────────────────────────────────────────────────────────────
ap = argparse.ArgumentParser()
ap.add_argument("--config-dir", default=None)
ap.add_argument("--state-dir", default=None)
ap.add_argument("--hotkey", default="f9")
ap.add_argument("--art", default=None)
ap.add_argument("--size", type=int, default=None,
                help="Override starting face size (pixels, default from avatar config or 400)")
args = ap.parse_args()

# ── Avatar config (size + framing) ────────────────────────────────────────────
CONFIG_DIR = ROOT / "config"
STATE_FILE      = ROOT / "state" / "pet_state.json"
ART_DIR         = ROOT / "characters" / "marin"           # overridden in main()

_live2d_cfg = load_avatar_config(CONFIG_DIR)
_CFG_COMMON = _live2d_cfg["common"]
_CFG_LIVE2D = _live2d_cfg["live2d"]
_CFG_VRM = _live2d_cfg.get("vrm", {}) or {}
_CFG_VRM_CAMERA = _CFG_VRM.get("camera", {}) or {}
_FACE_RENDERER = _live2d_cfg["renderer"]   # "live2d" | "vrm" | "sprite"

# Step 16h: click-through defaults.  Runtime changes come from the tray View
# menu and are written back to avatar.json.
_CLICK_THROUGH_DEFAULT = bool(_CFG_VRM.get("click_through", True))
_CLICK_THROUGH_MARGIN_PX = max(
    0.0, float(_CFG_VRM.get("click_through_margin_px", 6) or 0.0)
)


def _default_vrm_view() -> VrmView:
    return VrmView(
        float(_CFG_VRM_CAMERA.get("yaw", DEFAULT_YAW)),
        float(_CFG_VRM_CAMERA.get("pitch", DEFAULT_PITCH)),
        float(_CFG_VRM_CAMERA.get("zoom", DEFAULT_ZOOM)),
    ).clamped()


def _live2d_active() -> bool:
    """Whether the configured face renderer resolves to Live2D."""
    return _LIVE2D_AVAILABLE and _FACE_RENDERER in ("live2d", "vrm")

# Body-control features (config/avatar.json, legacy live2d.json fallback).
# streaming reply is parsed into sentences with tags; body_log logs every
# received/executed body action to logs/evelyn.log.
_BODY_CONTROL = bool(_CFG_COMMON["body_control"])
_BODY_LOG = bool(_CFG_COMMON["body_log"])

# Phase 4b: running body-control statistics, logged as [body] lines.
_BODY_STATS = BodyStats()

# Phase 3b: state-aware personality.  When on (and the BODY rule holds), a
# short "Right now you feel …" line is appended to the very end of the system
# message, derived only from her own feeling (never the user's behaviour).
# Default OFF — opt-in.
_STATE_IN_PROMPT = bool(_CFG_COMMON["state_in_prompt"])

# Tuning for the body-control L/R mapping (used in Phase 1c to map screen-side
# to model params on the Live2D model).  Left/right = the screen side as the
# viewer sees it; invert the X axis to compensate for models whose forward is
# flipped, and swap the wink eye params if the character's sides are reversed.
_WINK_SWAP = bool(_CFG_LIVE2D["wink_swap"])
_LOOK_INVERT_X = bool(_CFG_LIVE2D["look_invert_x"])

# Phase 2b: behavior-director switch (fall back to the old idle behaviour when
# off) and the motion budget (config numbers, subtle by default).  liveliness is
# a plain 0..1 scalar; presets/menu come in 2e.
_BEHAVIOR_DIRECTOR = bool(_CFG_COMMON["behavior_director"])
_LIVELINESS = float(_CFG_COMMON["liveliness"])
_MOTION_BUDGET_CFG = _CFG_COMMON.get("motion_budget", {}) or {}

# ── Feature 4: on-demand screen vision (config/vision.yaml) ───────────────────
# Opt-in.  The hotkey captures one frame into memory; it is attached to the next
# turn.  Nothing is captured unless the hotkey is pressed and nothing hits disk.
VISION_CFG_FILE = ROOT / "config" / "vision.yaml"


def _load_vision_cfg():
    try:
        from vision.screen_capture import load_config as _lv
        return _lv(VISION_CFG_FILE)
    except Exception as _ve:
        logging.getLogger(__name__).warning(f"vision config unavailable: {_ve}")
        return None


_VISION_CFG = _load_vision_cfg()

# ── Feature 5: text input (type a message instead of speaking) ────────────────
# Adds a right-click / tray "Type a message…" entry.  The typed text runs through
# the exact same turn pipeline as a voice turn, so voice keeps working as before.
# Feature 8B: in inline mode the input lives IN the speech bubble slot instead of
# a separate dialog — core.text_input also owns the pure slot state machine.
from core.text_input import InlineBubbleState  # noqa: E402

# Feature 8B: height of the single-line inline input inside the bubble strip.
_INPUT_BUBBLE_H = 44

TEXT_INPUT_CFG_FILE = ROOT / "config" / "text_input.yaml"


def _load_text_input_cfg():
    try:
        from core.text_input import load_config as _lt
        return _lt(TEXT_INPUT_CFG_FILE)
    except Exception as _te:
        logging.getLogger(__name__).warning(f"text input config unavailable: {_te}")
        return None


_TEXT_INPUT_CFG = _load_text_input_cfg()

# Phase 2c: which body param the lean uses + direction (config value; the preview
# tool lets you try the alternatives visually) and the optional breath pauses.
_LEAN_PARAM = _CFG_LIVE2D.get("lean_param", "ParamBodyAngleY0")
_LEAN_SIGN = float(_CFG_LIVE2D.get("lean_sign", 1.0))
_BREATH_PAUSE_ENABLED = bool(_CFG_COMMON.get("breath_pause_enabled", True))
_BREATH_PAUSE_EVERY = _CFG_COMMON.get("breath_pause_every", [40.0, 90.0])
_BREATH_PAUSE_HOLD = _CFG_COMMON.get("breath_pause_hold", [1.0, 1.5])

# Phase 4a: real lip sync.  lip_sync_enabled gates envelope decoding; the offset
# tunes audio-vs-mouth timing (positive = mouth lags audio) in milliseconds.
_LIP_SYNC_ENABLED = bool(_CFG_COMMON.get("lip_sync_enabled", True))
_LIP_SYNC_OFFSET_MS = float(_CFG_COMMON.get("lip_sync_offset_ms", 0.0))
# One-line-per-sentence timing log for tuning VRM lip sync.
_LIP_LOG = os.environ.get("EVELYN_LIP_LOG", "").strip() == "1"

RELATIONSHIP_FILE = ROOT / "state" / "relationship.json"


def _closeness_baseline() -> float:
    """Small persistent baseline from config/relationship.json for the state model.
    Transient mood is NOT persisted; this only seeds valence/engagement base."""
    try:
        return float(json.loads(RELATIONSHIP_FILE.read_text(encoding="utf-8")).get("closeness", 0.0) or 0.0)
    except Exception:
        return 0.0

# Sentences shorter than this are merged into the next one (so exclamations like
# "Oh!" are not separate TTS calls) in the body-control streaming path.
_MIN_SENTENCE_CHARS = 10


class ReplyResult:
    """Streaming reply result that still unpacks as the old ``(text, mood)``.

    ``text`` is everything generated for the bubble; ``spoken_text`` is only
    the clean voice text actually handed to the speaker before any barge-in.
    ``interrupted`` tells callers the reply was cut off and must not be treated
    as if the entire generated text had been spoken.
    """

    def __init__(self, text: str = "", mood: Optional[str] = None,
                 interrupted: bool = False,
                 spoken_text: Optional[str] = None) -> None:
        self.text = text or ""
        self.mood = mood
        self.interrupted = bool(interrupted)
        self.spoken_text = self.text if spoken_text is None else (spoken_text or "")

    @property
    def full_text(self) -> str:
        return self.text

    def __iter__(self):
        yield self.text
        yield self.mood

    def __len__(self) -> int:
        return 2

    def __getitem__(self, index):
        return (self.text, self.mood)[index]

    def __eq__(self, other):
        if isinstance(other, ReplyResult):
            return (self.text, self.mood, self.interrupted, self.spoken_text) == (
                other.text, other.mood, other.interrupted, other.spoken_text)
        if isinstance(other, tuple) and len(other) == 2:
            return (self.text, self.mood) == other
        return NotImplemented

    def __repr__(self) -> str:
        return (f"ReplyResult(text={self.text!r}, mood={self.mood!r}, "
                f"interrupted={self.interrupted!r}, "
                f"spoken_text={self.spoken_text!r})")


def _reply_fields(reply):
    """Normalize ReplyResult or legacy ``(text, mood)`` tuple for _respond."""
    if isinstance(reply, ReplyResult) or (
            hasattr(reply, "text") and (
                hasattr(reply, "interrupted") or hasattr(reply, "spoken_text")
                or hasattr(reply, "mood"))):
        text = getattr(reply, "text", "") or ""
        mood = getattr(reply, "mood", None)
        interrupted = bool(getattr(reply, "interrupted", False))
        spoken = getattr(reply, "spoken_text", None)
        if spoken is None:
            spoken = text
        return text, mood, interrupted, (spoken or "")
    values = tuple(reply)
    if len(values) >= 4:
        return values[0], values[1], bool(values[2]), values[3] or ""
    if len(values) == 3:
        return values[0], values[1], bool(values[2]), values[0]
    reply_text, mood = values
    return reply_text, mood, False, reply_text


def _resolve_body_actions(tags) -> list:
    """Convert body Tags (from body_tags) into renderer-neutral action dicts.

    Actions carry semantic ``intents`` (``raw.<Param>`` where no intent exists)
    and an optional ``expression`` name.  Mood tags are skipped — the mood is
    already applied separately via on_mood.
    """
    from avatar.live2d_map import builtin_map

    ba = body_actions()
    mapping = builtin_map()
    acts = []
    for t in tags:
        if t.kind == "clear":
            acts.append({"kind": "clear"})
        elif t.kind == "mood":
            continue
        elif t.kind == "fx":
            cfg = ba.fx.get(t.name)
            if cfg:
                acts.append({
                    "kind": "fx", "name": t.name,
                    "intents": mapping.params_to_intents(
                        cfg.get("params", {}) or {}
                    ),
                    "expression": cfg.get("expression"),
                    "expression_ops": cfg.get("expression_ops", []) or [],
                    "duration": cfg.get("duration", 4.0),
                })
        elif t.kind == "look":
            cfg = ba.look.get(t.name)
            if cfg:
                acts.append({
                    "kind": "look", "name": t.name,
                    "intents": mapping.params_to_intents(
                        cfg.get("params", {}) or {}
                    ),
                    "expression": cfg.get("expression"),
                    "expression_ops": cfg.get("expression_ops", []) or [],
                    "duration": cfg.get("duration", 0.8),
                })
        elif t.kind == "gesture":
            cfg = ba.gestures.get(t.name)
            if cfg:
                acts.append({
                    "kind": "gesture", "name": t.name,
                    "intents": mapping.params_to_intents(
                        cfg.get("params", {}) or {}
                    ),
                    "expression": cfg.get("expression"),
                    "expression_ops": cfg.get("expression_ops", []) or [],
                    "duration": cfg.get("duration", 0.9),
                })
        elif t.kind == "wink":
            wc = ba.wink_config()
            if wc:
                acts.append({
                    "kind": "wink", "side": t.name,
                    "intents": {f"eye.{t.name}.open": 0.0},
                    "duration": wc.get("duration", 0.5),
                })
    return acts

# Determine starting size: --size CLI > saved state > config
def _resolve_initial_size() -> int:
    if args.size is not None:
        return max(200, min(900, args.size))
    state, _ok = read_json_state(
        STATE_FILE, logger, default={}, label="pet state")
    try:
        s = int(state.get("face_size", 0))
        if s >= 200:
            return s
    except (AttributeError, TypeError, ValueError):
        pass
    return int(_CFG_COMMON.get("size", 400))

_INITIAL_SIZE = _resolve_initial_size()

# ── Module-level size constants (LEGACY — kept for FaceLabel/placeholder use
#    but NOT used directly in Pet geometry; Pet._apply_layout() owns that) ─────
SIZE     = _INITIAL_SIZE
WIDTH    = int(SIZE * 1.2)
BUBBLE_H = int(SIZE * 0.7)
FACE_TOP = BUBBLE_H + 6

MOOD_COLORS = {
    "idle":        "#b8a6ff",
    "joyful":      "#ffd56b",
    "excited":     "#ff9ecb",
    "embarrassed": "#ff8f8f",
    "sad":         "#8fb8ff",
    "angry":       "#ff6b6b",
    "surprised":   "#9be7ff",
    "curious":     "#b9f29a",
    "relaxed":     "#c9b8ff",
}


# Art defaults; configured after CLI/config resolution.
SIZE = _INITIAL_SIZE
WIDTH = int(SIZE * 1.2)
BUBBLE_H = int(SIZE * 0.7)
FACE_TOP = BUBBLE_H + 6
_ui_art.configure(size=SIZE, art_dir=ART_DIR)
MOOD_COLORS = _ui_art.MOOD_COLORS
load_art = _ui_art.load_art
load_pixmap = _ui_art.load_pixmap
placeholder = _ui_art.placeholder


# ── Extended companion ────────────────────────────────────────────────────────

_REPLY_LOCK_INIT = threading.Lock()


class _PersistenceNoticeMixin:
    """Rate-limited warning + one user notice for failed state persistence."""

    def _persist_warner(self, key: str) -> RateLimitedWarner:
        cache = getattr(self, "_persist_warners", None)
        if cache is None:
            cache = {}
            self._persist_warners = cache
        warner = cache.get(key)
        if warner is None:
            warner = RateLimitedWarner(f"app.persistence.{key}", logger)
            cache[key] = warner
        return warner

    def _persist_notify(self, message: str) -> None:
        """Route to the controller's notice hook or the Pet status pill."""
        notify = getattr(self, "_notify_user", None)
        if callable(notify):
            notify(message)
            return
        status = getattr(self, "on_status", None)
        if callable(status):
            try:
                status(message, False)
                return
            except Exception:
                logger.debug("Could not show persistence notice",
                             exc_info=True)
        logger.warning("%s", message)

    def _report_persistence(self, key: str, message: str, *,
                            exc_info: bool = False) -> None:
        """Warn once per cooldown and surface a persistence failure once."""
        if self._persist_warner(key).warn(message, exc_info=exc_info):
            self._persist_notify(message)

    def _read_pet_state(self) -> dict:
        data, _ok = read_json_state(
            STATE_FILE,
            logger,
            default={},
            warner=self._persist_warner("pet_state_load"),
            notify=self._persist_notify,
            label="pet state",
        )
        return data if isinstance(data, dict) else {}

    def _write_pet_state(self, data: dict, label: str = "pet state") -> bool:
        return write_json_state(
            STATE_FILE,
            data,
            logger,
            warner=self._persist_warner("pet_state_save"),
            notify=self._persist_notify,
            label=label,
        )


class PetCompanion(_PersistenceNoticeMixin, VoiceCompanion):
    def __init__(self, config: Config, bus: Bus):
        # Set before super so startup warnings can reach the GUI bus.
        self.bus = bus
        super().__init__(config)
        # Feature 23c: the Speaker reports abandoned synthesis from its worker
        # thread; the bus marshals the notice to the GUI thread.
        self.speaker.on_tts_failure = self._on_tts_failure
        self.turn_lock = threading.Lock()
        self.interrupt_monitor = InterruptMonitor(
            sample_rate=config.sample_rate,
            threshold_multiplier=float(getattr(
                config, "barge_in_threshold_multiplier", 3.5)),
            noise_floor=float(getattr(config, "barge_in_noise_floor", 0.015)),
            calibration_samples=int(getattr(
                config, "barge_in_calibration_samples", 12)),
        )
        # Sync the wake detector + monitor with the loaded/validated config.
        try:
            self.apply_audio_config()
        except Exception as e:
            logger.debug("[audio] initial sensitivity sync failed: %s", e)
        self._reply_token_seq = 0
        self._active_reply_token = None
        self._reply_lifecycle_lock = threading.Lock()
        # Phase 3b: coarse, hysteresis-smoothed buckets of HER OWN feeling, held
        # here (not in BehaviorState).  ``_state_getter`` is wired from main() to
        # return pet._state_snapshot (the immutable per-tick snapshot), never the
        # live mutable BehaviorState.
        self._feelings = FeelingsBucket()
        self._state_getter: Optional[Callable[[], Optional[object]]] = None
        # Capability-aware prompt filtering; wired from main() after Pet exists.
        self._renderer_caps = None
        self._renderer_caps_getter: Optional[Callable[[], object]] = None
        # Phase 3d: state-aware proactive messages.  The chooser picks a tone
        # pool from her feeling snapshot; the scheduler enforces the approved
        # limits (minimum interval, daily cap, quiet hours, do-not-disturb).
        self._proactive_chooser = ProactiveChooser(pools=self.config.proactive_pools)
        self._proactive_scheduler = ProactiveScheduler(ProactiveLimits(
            min_interval_minutes=self.config.proactive_min_interval_minutes,
            daily_cap=self.config.proactive_daily_cap,
            quiet_start_hour=self.config.proactive_quiet_start_hour,
            quiet_end_hour=self.config.proactive_quiet_end_hour,
            dnd=self.config.proactive_dnd,
        ))
        # Feature 4: on-demand screen vision (config/vision.yaml).  None when the
        # capture layer is unavailable — the hotkey path then stays inert.
        self.vision = self._make_screen_capture()

    def _make_screen_capture(self):
        """Build the Feature 4 capture helper, or None if it is unavailable."""
        try:
            from vision.screen_capture import ScreenCapture, load_config

            return ScreenCapture(load_config(VISION_CFG_FILE))
        except Exception as e:
            logger.warning("[vision] screen capture unavailable: %s", e)
            return None

    def _on_tts_failure(self, text: str = "") -> None:
        """Feature 23c: voice failed after retries; keep the reply readable."""
        try:
            logger.warning("[tts] voice unavailable; keeping text visible")
            self.bus.voice_issue.emit(text or "")
        except Exception:
            pass

    # ── Per-reply interruption lifecycle (cross-turn safe) ───────────────────
    def _get_reply_lifecycle_lock(self):
        lock = getattr(self, "_reply_lifecycle_lock", None)
        if lock is None:
            # Bare objects built with __new__ in unit tests may not have run
            # PetCompanion.__init__.
            with _REPLY_LOCK_INIT:
                lock = getattr(self, "_reply_lifecycle_lock", None)
                if lock is None:
                    lock = threading.Lock()
                    self._reply_lifecycle_lock = lock
        return lock

    def _next_reply_token(self) -> int:
        lock = self._get_reply_lifecycle_lock()
        with lock:
            token = int(getattr(self, "_reply_token_seq", 0)) + 1
            self._reply_token_seq = token
            self._active_reply_token = token
            return token

    def _is_reply_token_active(self, token, monitor=None) -> bool:
        if getattr(self, "_active_reply_token", None) != token:
            return False
        if monitor is None:
            monitor = getattr(self, "interrupt_monitor", None)
        return getattr(self, "interrupt_monitor", None) is monitor

    def _start_monitor_for_reply(self, token):
        monitor = getattr(self, "interrupt_monitor", None)
        if monitor is None:
            return None
        start = getattr(monitor, "start", None)
        if callable(start):
            try:
                start(turn_token=token)
            except TypeError:
                # Fakes / older monitors expose start() without arguments.
                start()
        return monitor

    def _reset_monitor_trigger(self, monitor, token=None) -> None:
        reset = getattr(monitor, "reset", None)
        if not callable(reset):
            return
        try:
            try:
                reset(turn_token=token)
            except TypeError:
                reset()
        except Exception:
            logger.debug("[interrupt] monitor reset failed", exc_info=True)

    def _barge_in_grace_seconds(self) -> float:
        """Configured feedback-protection grace after her first audio starts."""
        try:
            ms = float(getattr(self.config, "barge_in_grace_ms", 500))
        except (TypeError, ValueError):
            ms = 500.0
        return max(0.0, ms / 1000.0)

    def _stop_speaker_if_token_active(self, token, monitor) -> bool:
        lock = self._get_reply_lifecycle_lock()
        with lock:
            if not self._is_reply_token_active(token, monitor):
                return False
            stop = getattr(self.speaker, "stop", None)
            if callable(stop):
                try:
                    stop()
                except Exception:
                    logger.debug("[interrupt] speaker stop failed", exc_info=True)
            return True

    def _stop_and_reset_monitor(self, token, monitor) -> None:
        """Stop/reset the monitor only if ``token`` still owns this reply.

        Holding the reply lifecycle lock across the active check and stop means
        a newly started turn waits until the old finalizer is done or wins the
        token race; in either case the old finalizer can never stop or clear
        the new turn's monitor.  The real monitor additionally checks its own
        ``turn_token`` for defense in depth.
        """
        if monitor is None:
            return
        lock = self._get_reply_lifecycle_lock()
        with lock:
            if not self._is_reply_token_active(token, monitor):
                return
            stop = getattr(monitor, "stop", None)
            if callable(stop):
                try:
                    try:
                        stop(timeout=0.75, turn_token=token)
                    except TypeError:
                        try:
                            stop(timeout=0.75)
                        except TypeError:
                            stop()
                except Exception:
                    logger.debug("[interrupt] monitor stop failed", exc_info=True)
            if not self._is_reply_token_active(token, monitor):
                return
            self._reset_monitor_trigger(monitor, token)

    def _notify_user(self, message: str) -> None:
        """Show a degraded-feature warning without wiping the current reply."""
        note = (message or "").strip()
        if not note:
            return
        bus = getattr(self, "bus", None)
        if bus is None:
            return
        try:
            sig = getattr(bus, "notice", None)
            if sig is not None:
                sig.emit(note)
            else:
                status = getattr(bus, "status", None)
                if status is not None:
                    status.emit(note, False)
        except Exception:
            logging.getLogger(__name__).debug(
                "Could not emit user notice", exc_info=True)

    def _state_line(self) -> Optional[str]:
        """The short self-feeling line, or None when the state feature is off.

        Gated by the same rule as the BODY section (Live2D renderer active +
        live2d available + body_control) AND ``state_in_prompt``.  Describes
        only her own feeling (calm / cheerful / a little tired + energy) — never
        the user's behaviour, never ignored/wandered/away.
        """
        if not (_live2d_active() and _BODY_CONTROL and _STATE_IN_PROMPT):
            return None
        if self._state_getter is None:
            return None
        try:
            snap = self._state_getter()
        except Exception:
            return None
        if snap is None:
            return None
        phrase = self._feelings.phrase(snap)
        return (f"Right now you feel {phrase}. Do not mention or complain about "
                "this state, about being ignored, or about how long the user "
                "was away unless they bring it up.")

    def _current_renderer_caps(self):
        """Return the freshest renderer capabilities available.

        The VRM model loads asynchronously, so the capability snapshot taken at
        startup is empty.  ``_renderer_caps_getter`` lets every prompt/parser
        refresh from the live renderer without changing the public
        ``AvatarRenderer`` contract.
        """
        getter = getattr(self, "_renderer_caps_getter", None)
        if callable(getter):
            try:
                caps = getter()
            except Exception:
                caps = None
            if caps is not None:
                self._renderer_caps = caps
                return caps
        return getattr(self, "_renderer_caps", None)

    def system_message(self, query: Optional[str] = None) -> Dict[str, str]:
        msg = super().system_message(query=query)
        # BODY section is only injected when the Live2D renderer is actually
        # enabled (so a sprite/user, or a headless run, never gets it).
        if _live2d_active() and _BODY_CONTROL:
            block = build_body_prompt(
                body_actions(), self._current_renderer_caps()
            )
            if block:
                msg["content"] += block
                self._add_prompt_section("body", block)
        # Feature 16: the clock + what the hour means to her (empty when off).
        if _circadian_prompt_line is not None:
            try:
                line = _circadian_prompt_line(datetime.datetime.now(),
                                              _circadian_cfg())
                if line:
                    block = "\n\n" + line
                    msg["content"] += block
                    self._add_prompt_section("circadian", block)
            except Exception:
                pass
        # Feature 17: her agenda — what she is (or isn't) in the middle of.
        if _agenda_prompt_line is not None:
            try:
                line = _agenda_prompt_line(datetime.datetime.now(),
                                           _agenda_cfg())
                if line:
                    block = "\n\n" + line
                    msg["content"] += block
                    self._add_prompt_section("agenda", block)
            except Exception:
                pass
        # Phase 3b: the state line goes at the VERY END of the system message.
        line = self._state_line()
        if line is not None:
            block = "\n\n" + line
            msg["content"] += block
            self._add_prompt_section("state", block)
            if _BODY_LOG:
                logger.info("[body] state -> prompt: %s", line)
        # Feature 27: the one-turn question guard outranks everything above it.
        # If the previous assistant reply ended with a question, this reply may
        # not end with one (the interview-cadence hard stop).
        try:
            from core import aliveness as _alive
            last_reply = self.last_exchange[1] if self.last_exchange else ""
            guard = _alive.guard_block(last_reply)
            if guard:
                block = "\n\n" + guard
                msg["content"] += block
                self._add_prompt_section("question_guard", block)
        except Exception:
            pass
        return msg

    def reload_body_actions(self, caps=None) -> str:
        """Reload ``config/body_actions.json`` and rebuild the BODY prompt.

        Called by "Reload personality" and, later, by the Phase 2 model
        hot-swap.  The cached ``BodyActions`` is dropped and re-read, which
        re-expands exp3 expression references.  ``caps`` is the new renderer
        capability set (``None`` keeps the current one).  The BODY prompt is
        rebuilt from that set, and the next per-reply ``StreamingTagParser``
        uses the new action table and capabilities; no process restart.
        """
        ba = reload_body_actions_config()
        if caps is None:
            caps = self._current_renderer_caps()
        else:
            self._renderer_caps = caps
        block = build_body_prompt(ba, caps)
        logger.info(
            "[body] reloaded actions: %d fx, %d look, %d gesture",
            len(ba.fx), len(ba.look), len(ba.gestures),
        )
        return block

    def start_turn(self):
        """Called by hotkey / face click — begins a voice turn."""
        self.speaker.stop()
        if not self.turn_lock.locked():
            threading.Thread(target=self._run_turn, daemon=True).start()

    def _run_turn(self):
        if not self.turn_lock.acquire(blocking=False):
            return
        b = self.bus
        timer = None
        stt_started = None
        stt_marked = False
        try:
            b.status.emit("Listening…", True)
            b.listening.emit(True)   # Phase 2b: user is speaking (recording active)
            try:
                # Features 21+22: patient endpointing + backchannels
                # (the plain capture when config/listening.yaml is off).
                audio = self._record_voice()
            finally:
                b.listening.emit(False)  # silence detected / recording finished
            if audio is None or len(audio) / self.config.sample_rate < self.config.min_audio_length:
                b.status.emit("(didn't catch that)", False)
                self._missed_ack()
                return

            timer = self._begin_turn_timing()
            stt_started = time.monotonic()
            text = self.transcribe(audio)
            if timer is not None:
                self._timer_mark(timer, "mark_stt", time.monotonic() - stt_started)
                stt_marked = True
            if not text:
                b.status.emit("(didn't catch that)", False)
                self._missed_ack()
                return

            self._pending_turn_timing = timer
            self._respond(text)

        except Exception as e:
            b.status.emit(f"Error: {e}", False)
        finally:
            if timer is not None:
                if stt_started is not None and not stt_marked:
                    self._timer_mark(timer, "mark_stt",
                                     time.monotonic() - stt_started)
                if getattr(self, "_pending_turn_timing", None) is timer:
                    self._pending_turn_timing = None
                self._finish_turn_timing(timer)
            b.typing.emit(False)
            self.turn_lock.release()

    def _respond(self, text: str):
        """Run one turn with per-turn timing instrumentation around ``_respond_impl``."""
        timer = getattr(self, "_pending_turn_timing", None)
        if timer is not None:
            self._pending_turn_timing = None
            self._current_turn_timing = timer
            self._publish_turn_timing(timer.snapshot())
        else:
            timer = self._begin_turn_timing()
        self._bind_speaker_timing(timer)
        try:
            return self._respond_impl(text)
        finally:
            self._finish_turn_timing(timer)

    def _respond_impl(self, text: str):
        """Command handling + history + reply for one turn (voice OR typed).

        Shared by ``_run_turn`` (voice) and ``_run_text_turn`` (Feature 5) so a
        typed message behaves exactly like a spoken one.
        """
        b = self.bus

        reply = self.try_command(text)
        if reply:
            b.status.emit(reply, False)
            self.speaker.say(reply)
            self.memory.log_turn("user", text)
            self.memory.log_turn("assistant", reply)
            self.last_exchange = (text, reply)
            return

        # Feature 24: /long & /short toggles are consumed before the LLM
        # (a mode flip is not a conversation turn).
        if self._verb_command(text):
            b.status.emit("Long mode toggled", False)
            return

        b.typing.emit(True)
        self.history.append({"role": "user", "content": text})
        self._maybe_summarize()

        # Feature 4: attach a pending screenshot (if any) to this turn.
        image_png = None
        if self.vision is not None:
            cap = self.vision.take()
            if cap is not None:
                image_png = cap.png
                logger.info(
                    "[vision] pending capture consumed by this turn "
                    "(%s monitor=%d %dx%d, %.1fs old)",
                    cap.mode, cap.monitor, cap.width, cap.height, cap.age())

        # Feature 20: when enabled, ask quietly whether the web would answer
        # this better and (rarely) run one DuckDuckGo search.  The results
        # arrive as extra SYSTEM context for this turn only; a disabled
        # feature, an off-topic message or a failed lookup changes nothing.
        try:
            web_block = self._web_context(text)
        except Exception as e:
            self._report_persistence(
                "web_context",
                f"Web search context failed and was skipped: {e}",
                exc_info=True)
            web_block = None

        messages = self.build_messages(
            query=text,
            web_block=web_block,
            has_image=image_png is not None,
        )

        try:
            reply = self.stream_reply(messages, image_png=image_png)
            self._finalize_prompt_report()
        except Exception:
            # stream_reply already emitted and spoke the fallback; just clean up
            self._finalize_prompt_report()
            self.history.pop()
            return

        reply_text, mood, interrupted, spoken_text = _reply_fields(reply)

        if interrupted:
            # A cut-off reply can only be persisted as what was actually spoken
            # (never the unspoken remainder).  If nothing reached the speaker,
            # discard the turn just like an empty reply.
            persisted = (spoken_text or "").strip()
            if not persisted:
                self.history.pop()
                return
            self.history.append({"role": "assistant", "content": persisted})
            self._trim_history()
            self.memory.log_turn("user", text)
            try:
                self.memory.log_turn(
                    "assistant", persisted, mood, interrupted=True)
            except TypeError:
                self.memory.log_turn("assistant", persisted, mood)
            self.memory.after_turn()
            self.last_exchange = (text, persisted)
            # Do not harvest notes, extract facts, or open threads from an
            # interrupted model reply: the unspoken text was never delivered.
            return

        # item 15: if interrupted before any text was generated, discard the turn
        if not reply_text:
            self.history.pop()
            return

        self.history.append({"role": "assistant", "content": reply_text})
        self._trim_history()   # item 15: use safe trim instead of raw slice
        self.memory.log_turn("user", text)
        self.memory.log_turn("assistant", reply_text, mood)
        self.memory.after_turn()
        self.last_exchange = (text, reply_text)
        # Feature 29: her self-written {{remember: ...}} notes become facts
        # before passive extraction runs, so equivalents never duplicate.
        try:
            self._harvest_memory_notes(reply_text)
        except Exception as e:
            self._report_persistence(
                "self_notes_harvest",
                f"Could not process her self-written memory notes: {e}",
                exc_info=True)
        self._extract_facts(text, reply_text)
        # Feature 18: notice dangling topics worth a follow-up later.
        try:
            self._extract_threads(text)
        except Exception as e:
            self._report_persistence(
                "threads_extraction",
                f"Could not check for follow-up topics: {e}",
                exc_info=True)

    def start_text_turn(self, text: str):
        """Feature 5: send a typed message through the same path as a voice turn.

        Voice is untouched — this is simply a second entry point into
        :meth:`_respond`.
        """
        text = (text or "").strip()
        if not text:
            self.bus.status.emit("(nothing typed)", False)
            return
        self.speaker.stop()
        if self.turn_lock.locked():
            # Feature 19: cutting in — a typed message trips her interrupt
            # monitor and waits a moment instead of refusing outright.
            if not self._cut_in():
                self.bus.status.emit(
                    "(couldn't cut in — try again in a sec)", False)
                return
        self.bus.status.emit("💬 " + text, False)
        threading.Thread(target=self._run_text_turn, args=(text,), daemon=True).start()

    def _cut_in(self, timeout_s: float = 4.0) -> bool:
        """Feature 19: let a typed message interrupt the turn in progress.

        Trips the interrupt monitor (the streaming loops poll it and stop
        spawning new sentences) and, if it was her SPEECH still running
        (the turn already ended), just waits for the lock.  True = go."""
        try:
            self.interrupt_monitor.trip()
        except Exception:
            pass
        deadline = time.monotonic() + float(timeout_s)
        while self.turn_lock.locked():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        # her voice is already silenced (start_text_turn stops it up front)
        try:
            self.interrupt_monitor.reset()
        except Exception:
            pass
        return True

    def _run_text_turn(self, text: str):
        if not self.turn_lock.acquire(blocking=False):
            return
        b = self.bus
        try:
            self._respond(text)
        except Exception as e:
            b.status.emit(f"Error: {e}", False)
        finally:
            b.typing.emit(False)
            self.turn_lock.release()

    def _say_apart(self, text: str, mood=None) -> str:
        """Features 28/29 (legacy no-body path): speak only the voice part.

        Silent narration spans are diverted to the bubble (bus.text), memory
        notes vanish.  Used for the sentence/tail splits so narration written
        mid-line still lands in the bubble without being spoken.  Returns the
        clean voice text handed to the speaker (used to track interruptions)."""
        from core import narration as _narr
        from core import memory_notes as _mn
        voice, notes = _narr.split_voice(_mn.strip_notes(text))
        for note in notes:
            self.bus.text.emit(" " + note + " ")
        # Voice direction: visible text and history drop sentinels; the raw
        # voice text still reaches Speaker, which converts them to Fish tags.
        if voice.strip():
            self.speaker.say(voice, mood)
        return self._strip_voice_cues(voice.strip())

    def stream_reply(self, messages, image_png=None):
        """Like VoiceCompanion.stream_reply but also drives the GUI bus.

        When body control is active (Live2D renderer + config body_control) the
        stream is parsed by StreamingTagParser into clean sentences carrying
        inline tags; otherwise the legacy leading-mood path runs unchanged."""
        mood = None
        interrupted = False   # item 14
        b = self.bus
        b.start.emit()

        # Part 3-A: start the interrupt monitor now; keep it alive until TTS
        # drains completely (not just until LLM streaming ends).
        # A 500 ms (configurable via barge_in_grace_ms) grace period at start
        # prevents her own speaker output from immediately triggering the
        # threshold (feedback false-positive).
        reply_token = self._next_reply_token()
        reply_monitor = self._start_monitor_for_reply(reply_token)
        _grace_until = [0.0]   # mutable cell for lambda; set after first audio
        _grace_s = self._barge_in_grace_seconds()

        import time as _time

        body_on = _BODY_CONTROL and _live2d_active()
        timer = getattr(self, "_current_turn_timing", None)
        first_llm_token = False
        self._timer_mark(timer, "start_llm")
        if _BODY_LOG:
            if body_on:
                logger.info("[body] BODY section + tag parsing ON "
                            "(renderer=%s, live2d_available=%s, body_control=%s)",
                            _FACE_RENDERER, _LIVE2D_AVAILABLE, _BODY_CONTROL)
            else:
                why = ("live2d renderer is active" if _FACE_RENDERER == "live2d"
                       else f"renderer={_FACE_RENDERER!r}")
                if not _LIVE2D_AVAILABLE and _FACE_RENDERER == "live2d":
                    why += ", live2d module unavailable"
                if not _BODY_CONTROL:
                    why += ", body_control disabled in config"
                logger.info("[body] BODY section + tag parsing OFF (%s)", why)

        try:
            if body_on:
                return self._stream_body(
                    messages, b, _grace_until, _time, image_png)

            full = buf = head = ""
            mood_done = False
            spoken_parts: List[str] = []
            try:
                from emotion.voice_direction import SentinelStreamFilter
                _vd_stream = SentinelStreamFilter()
            except Exception:
                _vd_stream = None

            def _emit_visible(s: str) -> None:
                if not s:
                    return
                if _vd_stream is None:
                    b.text.emit(s)
                    return
                visible = _vd_stream.feed(s)
                if visible:
                    b.text.emit(visible)

            for chunk in self.model.stream_chat(messages, image_png=image_png):
                if not first_llm_token:
                    first_llm_token = True
                    self._timer_mark(timer, "mark_llm_first_token")
                # Only check interrupt after grace period has elapsed
                if (self.interrupt_monitor.triggered
                        and _time.monotonic() > _grace_until[0]):
                    self.speaker.stop()
                    interrupted = True
                    break

                piece = chunk["message"]["content"]
                if not mood_done:
                    head += piece
                    parsed, remaining = parse_mood_tag(head)
                    if parsed is not None:
                        mood = parsed
                        piece, mood_done = remaining, True
                        b.mood.emit(mood)
                    elif len(head.lstrip()) > 30:
                        piece, mood_done = head, True
                    else:
                        continue

                full += piece
                buf += piece
                _emit_visible(piece)

                parts = split_sentences(buf, min_length=20)
                if len(parts) == 2:
                    complete, buf = parts
                    spoken = self._say_apart(complete, mood)
                    if spoken:
                        spoken_parts.append(spoken)
                    # Start grace period on first queued sentence
                    if _grace_until[0] == 0.0:
                        _grace_until[0] = _time.monotonic() + _grace_s

            # item 14: don't speak leftover buffer if the user interrupted
            if not mood_done and not interrupted:
                full = buf = head
                _emit_visible(head)
            if buf and not interrupted:
                # Split a final multi-sentence chunk too, so each sentence is
                # queued separately instead of one long TTS request.
                while True:
                    parts = split_sentences(buf, min_length=20)
                    if len(parts) != 2:
                        break
                    complete, buf = parts
                    spoken = self._say_apart(complete, mood)
                    if spoken:
                        spoken_parts.append(spoken)
                    if _grace_until[0] == 0.0:
                        _grace_until[0] = _time.monotonic() + _grace_s
                if buf:
                    spoken = self._say_apart(buf, mood)
                    if spoken:
                        spoken_parts.append(spoken)
                    if _grace_until[0] == 0.0:
                        _grace_until[0] = _time.monotonic() + _grace_s

            # Feature 19: she yields the floor after a real mid-reply cut-off
            if interrupted:
                self._interrupt_yield(len(full))
            elif _vd_stream is not None:
                tail = _vd_stream.flush()
                if tail:
                    b.text.emit(tail)

            return ReplyResult(
                self._strip_voice_cues(full.strip()), mood,
                interrupted=interrupted,
                spoken_text=" ".join(spoken_parts).strip(),
            )

        except Exception as e:
            msg = _model_error_text(e)
            logger.error("Model streaming failed: %s", msg)
            if getattr(e, "partial", False):
                # Never switch providers or append a replacement after text
                # has already been emitted in this reply.
                raise
            b.text.emit(msg)
            self.speaker.say(msg)
            raise

        finally:
            self._timer_mark(timer, "mark_llm_total")
            # Part 3-A: poll until all TTS has finished, then stop the monitor.
            # This is done in a daemon thread so the finally block returns fast.
            # The token check makes a finalizer from turn N exit as soon as turn
            # N+1 starts, so it cannot stop/reset the newer turn's monitor or
            # speaker.
            def _wait_and_stop():
                import time as _t
                deadline = _t.monotonic() + 30.0   # hard cap: 30 s max wait
                while _t.monotonic() < deadline:
                    if not self._is_reply_token_active(reply_token, reply_monitor):
                        return
                    if not self.speaker.is_playing():
                        break
                    if getattr(reply_monitor, "triggered", False):
                        self._stop_speaker_if_token_active(reply_token, reply_monitor)
                        break
                    _t.sleep(0.05)
                self._stop_and_reset_monitor(reply_token, reply_monitor)

            threading.Thread(target=_wait_and_stop, daemon=True).start()
            b.end.emit()

    def _stream_body(self, messages, b, _grace_until, _time, image_png=None):
        """Body-control streaming path: parse tags into sentences and speak each
        with its tags.  Returns ``ReplyResult`` (unpacks as old
        ``(clean_full_text, reply_mood)``).

        Bubble text is revealed at audio start (via on_sentence_start → on_body),
        NOT here.  Very short sentences (< _MIN_SENTENCE_CHARS) are merged into the
        next one so "Oh!" / "Hmm." are not separate TTS calls; their tags stay
        attached to the first sentence and fire at the merged audio start."""
        from body_tags import StreamingTagParser
        from emotion.mood_delivery import (DeliveryState, decorate_speech,
                                           get_config as _delivery_cfg)
        try:
            parser = StreamingTagParser(
                caps=self._current_renderer_caps(), eager_terminal=True)
        except TypeError:
            # Older/fake parsers in tests only accept caps.
            parser = StreamingTagParser(
                caps=self._current_renderer_caps()
            )
        full_parts: List[str] = []
        reply_mood = None          # first mood seen = reply default (like legacy)
        mood_shown = None          # last mood emitted to the GUI bus
        pending = None             # a too-short sentence awaiting merge
        interrupted = False
        spoken_parts: List[str] = []
        # Phase 4b: per-reply honoured tags by kind (across all spoken frames).
        reply_kinds: Dict[str, int] = {}
        # Feature 8: per-reply delivery state; the cooldown counter survives on
        # the instance so it spans replies.
        st = getattr(self, "_delivery_state", None)
        if st is None:
            st = DeliveryState()
            self._delivery_state = st
        st.begin_reply()
        dcfg = _delivery_cfg()

        def _speak(text, mood, tags):
            if _grace_until[0] == 0.0:
                _grace_until[0] = _time.monotonic() + self._barge_in_grace_seconds()
            # Features 28/29: the voice gets the spoken text only.  Silent
            # narration (double-asterisk beats) is diverted to the bubble
            # display instead, and {{remember: ...}} self-notes vanish (they
            # are harvested from the full reply after the turn).  Body tags
            # attached to a frame whose spoken text is empty are dropped:
            # tag-free narration is what the prompt teaches.
            from core import narration as _narr
            from core import memory_notes as _mn
            voice, narration_notes = _narr.split_voice(_mn.strip_notes(text))
            for note in narration_notes:
                b.text.emit(" " + note + " ")
            if not voice.strip():
                return
            # Feature 8: mood -> interjection / fallback gesture.  Applied here
            # (after full_parts captured the model's text), so the bubble and
            # the voice hear it while history/memory stay clean.
            # Track the clean voice text actually sent to the speaker so an
            # interrupted turn can persist only what was heard, not pending or
            # future frames.  Sentinels are invisible in history/memory.
            spoken_parts.append(self._strip_voice_cues(voice.strip()))
            try:
                voice, tags = decorate_speech(
                    voice, mood, tags, dcfg, st, reply_kinds,
                    cap_remaining=parser.cap_remaining)
            except Exception as e:
                logger.warning("[delivery] decorate failed: %s", e)
            self.speaker.say(voice, mood, tags=tags)

        def _count_tags(tags) -> None:
            for t in tags:
                reply_kinds[t.kind] = reply_kinds.get(t.kind, 0) + 1

        def _consume(f):
            nonlocal reply_mood, mood_shown, pending
            if f.mood is not None:
                if reply_mood is None:
                    reply_mood = f.mood
                if f.mood != mood_shown:
                    mood_shown = f.mood
                    b.mood.emit(f.mood)
            if pending is not None:
                # Merge the held short sentence into this one.  Tags stay attached
                # to the first sentence; both fire together at the merged audio start.
                text = pending.text + " " + f.text
                tags = pending.tags + f.tags
                _count_tags(tags)
                full_parts[-1] = self._strip_voice_cues(text)
                pending = None
                _speak(text, f.mood, tags)
                return
            if len(f.text) < _MIN_SENTENCE_CHARS and spoken_parts:
                pending = f
                full_parts.append(self._strip_voice_cues(f.text))
                return
            _count_tags(f.tags)
            full_parts.append(self._strip_voice_cues(f.text))
            _speak(f.text, f.mood, f.tags)

        timer = getattr(self, "_current_turn_timing", None)
        first_llm_token = False
        for chunk in self.model.stream_chat(messages, image_png=image_png):
            if not first_llm_token:
                first_llm_token = True
                self._timer_mark(timer, "mark_llm_first_token")
            if (self.interrupt_monitor.triggered
                    and _time.monotonic() > _grace_until[0]):
                self.speaker.stop()
                interrupted = True
                # Feature 19: she yields the floor after a real cut-off
                self._interrupt_yield(sum(len(p) for p in full_parts))
                return ReplyResult(
                    " ".join(full_parts).strip(), reply_mood,
                    interrupted=True,
                    spoken_text=" ".join(spoken_parts).strip(),
                )
            piece = chunk["message"]["content"]
            for f in parser.feed(piece):
                _consume(f)
        for f in parser.finish():
            _consume(f)
        # A trailing short sentence with nothing to merge into still gets spoken.
        if pending is not None:
            _count_tags(pending.tags)
            _speak(pending.text, pending.mood, pending.tags)
        # Phase 4b: log per-reply tag stats (tags by kind + dropped counts).
        if _BODY_LOG:
            pstats = parser.stats()
            logger.info(
                "[body] reply stats: honoured=%s unknown_dropped=%d cap_dropped=%d",
                reply_kinds,
                pstats["unknown_dropped"],
                pstats["cap_dropped"],
            )
        return ReplyResult(
            " ".join(full_parts).strip(), reply_mood,
            interrupted=interrupted,
            spoken_text=" ".join(spoken_parts).strip(),
        )

    def say_proactive(self, message: str):
        """Speak a proactive message and push it to the GUI."""
        mood, text = parse_mood_tag(message)
        from core import narration as _narr
        from core import memory_notes as _mn
        voice, notes = _narr.split_voice(_mn.strip_notes(text))
        display = self._strip_voice_cues(" ".join([*notes, voice]).strip())
        if mood:
            try:
                self.bus.mood.emit(mood)
            except Exception:
                pass
        self.bus.proact.emit(display)
        if voice.strip():
            self.speaker.say(voice)
        self.memory.log_turn("assistant", display, mood=mood if mood else None)

    def _choose_proactive(self) -> Optional[str]:
        """State-aware pick (Phase 3d): choose a tone pool from her feeling and
        draw a message from it.  Returns None if suppressed (ignored long —
        fewer messages, never more insistent; no reproach)."""
        snap = None
        if self._state_getter is not None:
            try:
                snap = self._state_getter()
            except Exception:
                snap = None
        return self._proactive_chooser.choose(snap)

    def _interrupt_yield(self, spoken_chars: int = 0) -> None:
        """Feature 19: after being cut off mid-reply, she yields the floor
        (rate-limited; a too-short line or a rapid-fire interrupt chain gets
        a silent stop instead of an endless 'yes?' loop)."""
        # Clear the barge-in trigger before queueing recovery speech.  The old
        # trigger referred to the user cutting off the previous reply; leaving
        # it set can immediately stop the recovery line itself.
        monitor = getattr(self, "interrupt_monitor", None)
        if monitor is not None:
            token = getattr(self, "_active_reply_token", None)
            try:
                if token is None or self._is_reply_token_active(token, monitor):
                    self._reset_monitor_trigger(monitor, token)
            except Exception:
                pass
        try:
            cfg = _interruption_cfg()
            gate = getattr(self, "_interrupt_gate", None)
            if gate is None:
                gate = _RecoveryGate()
                self._interrupt_gate = gate
            line = gate.allow(datetime.datetime.now(), spoken_chars, cfg)
            if line:
                self.speaker.say(line)
                mood = cfg.get("yield_mood") or None
                if mood:
                    self.bus.mood.emit(mood)
        except Exception:
            pass

    def _thread_followup(self) -> str:
        """Feature 18: ask about the oldest dangling topic, at most once a
        day.  Empty string means 'not now' (the agenda/pools speak instead)."""
        if _ThreadStore is None:
            return ""
        try:
            cfg = _threads_cfg()
            if not cfg.get("enabled", False):
                return ""
            store = getattr(self, "_thread_store", None)
            if store is None:
                store = _ThreadStore(
                    _THREADS_STATE_PATH, notice_callback=self._notify_user)
                self._thread_store = store
            now = datetime.datetime.now()
            day = now.strftime("%Y-%m-%d")
            if getattr(self, "_thread_day", None) != day:
                self._thread_day = day
                self._thread_asked = 0
            if self._thread_asked >= int(cfg.get("max_ask_per_day", 1)):
                return ""
            t = store.take(now, cfg)
            if t is None:
                return ""
            self._thread_asked += 1
            self._thread_last_topic = t.topic
            import random as _rn
            return _threads_ask_line(t.topic, cfg, rng=_rn.Random())
        except Exception as e:
            self._report_persistence(
                "thread_followup",
                f"Could not check an open follow-up topic: {e}",
                exc_info=True)
            return ""

    def _agenda_excuse(self) -> str:
        """Feature 17: a small 'what I'm in the middle of' opener, if one is
        due (rate-limited by AgendaWatch).  Empty string means no."""
        if _AgendaWatch is None:
            return ""
        try:
            watch = getattr(self, "_agenda_watch", None)
            if watch is None:
                watch = _AgendaWatch()
                self._agenda_watch = watch
            return watch.proactive_line(datetime.datetime.now(),
                                         _agenda_cfg()) or ""
        except Exception:
            return ""

    def circadian_tick(self) -> None:
        """Feature 16: push the hour's bias into her BehaviorState.

        Called from the pet's slow tick (~every 5 s — the drift half-lives
        are minutes, so this is plenty frequent).  Off / uncalled hours pass
        (0, 0, 0) = today's behaviour exactly."""
        st = getattr(self, "behavior_state", None)
        if st is None or _circadian_snapshot is None:
            return
        try:
            e = _circadian_snapshot(datetime.datetime.now(), _circadian_cfg())
            dv, da, de = _circadian_bias(e)
            st.set_circadian_bias(dv, da, de)
        except Exception:
            logger.exception("[circadian] bias tick failed")

    def generate_proactive(self) -> str:
        """Produce a proactive message.

        Primary path: a due dangling thread (grounded in something the user
        actually said), otherwise one short line generated by the model using
        her FULL system prompt — the real persona, memory, agenda, circadian
        state and last exchange, not a generic "you are a companion" card.
        Rate-limited agenda excuse and the state-aware static pools remain as
        fallbacks.  Ignored-long suppression returns "" (the timer reschedules
        without speaking).
        """
        if not self.config.proactive_generate:
            return (self._thread_followup() or self._agenda_excuse()
                    or self._choose_proactive() or "")

        grounded = self._thread_followup()
        if grounded:
            return grounded

        try:
            try:
                from core import aliveness as _alive
                instruction = _alive.proactive_instruction()
            except Exception:
                instruction = ""
            if not instruction:
                instruction = ("Say one short spoken line (1–2 sentences) that "
                               "starts a conversation from where you actually "
                               "are. No labels, no quotes, no stage directions.")

            prompt = [
                self.system_message(query=None),
                {"role": "user", "content": (
                    "(The user has been silent for a while. Follow the "
                    "instruction below and reply with the spoken line only — "
                    "no labels, no asterisks, no quotes.)\n\n"
                    + instruction)},
            ]
            full = ""
            for chunk in self.model.stream_chat(prompt, temperature=0.9):
                full += chunk["message"]["content"]
            line = full.strip().strip('"')
            if 10 <= len(line) <= 300:
                return line
        except Exception as e:
            logging.getLogger(__name__).warning(f"Proactive generation failed: {e}")

        return (self._thread_followup() or self._agenda_excuse()
                or self._choose_proactive() or "")

    @staticmethod
    def _safe_error() -> str:
        return (
            "I couldn't answer because no language model provider is available. "
            "Fix: check the primary provider and fallback settings in "
            "Settings > Brain (and add the Gemini key or start Ollama)."
        )


class Pet(_PersistenceNoticeMixin, QWidget):
    def __init__(self, on_click):
        super().__init__()
        self.on_click = on_click
        # Step 18a: main() installs the opener so the context menu can reach
        # the companion-owned settings bridge without making Pet own it.
        self._control_panel_opener = None
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        # Step 15: dropping a .vrm anywhere on the pet hot-swaps the model.
        self.setAcceptDrops(True)

        # ── Dynamic size state (replaces module-level constants) ──────────────
        self.face_size    = _INITIAL_SIZE
        self.face_size_min = int(_CFG_COMMON.get("size_min", 200))
        self.face_size_max = int(_CFG_COMMON.get("size_max", 900))

        # Model framing (Live2D scale/offset, also saved to state)
        self._model_scale    = float(_CFG_LIVE2D.get("scale", 2.2))
        self._model_offset_x = float(_CFG_LIVE2D.get("offset_x", 0.0))
        self._model_offset_y = float(_CFG_LIVE2D.get("offset_y", 0.35))

        # VRM orbit view (persisted in pet_state.json, never in avatar.json).
        self._vrm_view = self._load_vrm_view()
        self._vrm_turntable = False
        self._vrm_loading_title = "model"
        self._vrm_import_in_flight = False
        self._vrm_import_ref = None
        self._vrm_perf_enabled = os.environ.get("EVELYN_VRM_PERF", "").strip() == "1"
        self._orbiting = False
        self._orbit_pending = False
        self._orbit_press_cursor = QPoint()
        self._orbit_start_view = self._vrm_view
        self._vrm_view_fov = float(_CFG_VRM_CAMERA.get("fov", DEFAULT_FOV))
        self._turntable_timer = QTimer(
            self, interval=50, timeout=self._turntable_step
        )
        self._pending_vrm_view: VrmView | None = None
        self._vrm_view_timer = QTimer(
            self, singleShot=True, interval=16, timeout=self._flush_vrm_view
        )

        # Step 16h: VRM click-through.  The page sends a low-res silhouette; a
        # cursor poll decides whether this window should swallow the click or
        # let it reach the desktop.  Only VRM mode starts the timer (below).
        self._click_through_enabled = _CLICK_THROUGH_DEFAULT
        self._click_through_margin_px = _CLICK_THROUGH_MARGIN_PX
        self._silhouette = None
        self._click_through_active = False
        self._click_through_controller = ClickThroughController()
        self._click_through_timer = QTimer(
            self, interval=POLL_MS, timeout=self._tick_click_through
        )

        # Persisted idle-loop override.  Loaded from pet_state.json FIRST so it
        # wins over the config default (config cannot re-clobber a user toggle).
        self._idle_enabled = self._load_idle_override(default=bool(_CFG_COMMON.get("idle_loop", True)))

        # Phase 2e: persisted liveliness (0..1) + behavior-director on/off.  Both
        # are user overrides that survive restarts and the config cannot re-clobber.
        self._liveliness = self._load_liveliness_override(default=_LIVELINESS)
        self._behavior_director_user = self._load_behavior_director_override(default=_BEHAVIOR_DIRECTOR)

        # Live2D mood map for on_mood acceptance check
        self._live2d_moods: set[str] = set()

        # Debounce timer for saving state after resize
        self._save_state_timer = QTimer(self, singleShot=True, timeout=self._save_state_now)

        # Speech bubble — text gets set before first layout
        self.bubble = QLabel(self)
        self.bubble.setWordWrap(True)
        self.bubble.hide()

        # Feature 8B: inline text input sharing the SAME slot as the bubble.
        # Created only when text input is enabled in inline mode: while she is
        # silent this text box IS the bubble, and it disappears the moment her
        # speech is revealed (see _apply_slot).
        self.input_bubble: Optional[QLineEdit] = None
        self._bubble_state = InlineBubbleState(
            inline=bool(_TEXT_INPUT_CFG and _TEXT_INPUT_CFG.enabled
                        and _TEXT_INPUT_CFG.mode == "inline"))
        if self._bubble_state.inline:
            self.input_bubble = QLineEdit(self)
            self.input_bubble.setPlaceholderText(_TEXT_INPUT_CFG.inline_placeholder)
            self.input_bubble.setFrame(False)
            try:
                from core.text_input import MAX_INPUT_CHARS
                self.input_bubble.setMaxLength(MAX_INPUT_CHARS)
            except Exception:
                pass
            self.input_bubble.returnPressed.connect(self._on_input_submit)
            # Esc clears the line; a tap on HER (idle) bubble swaps back to
            # the input (window mode leaves both widgets alone entirely).
            self.input_bubble.installEventFilter(self)
            self.bubble.installEventFilter(self)

        # Typing indicator (shown while LLM generates, before first token)
        self.typing_label = TypingIndicator(self)

        # Status indicator — mic / speaker pill bottom-right of face
        self.status_indicator = StatusIndicator(self)

        # ── Face widget — Live2D or sprite fallback ───────────────────────────
        self.face: Optional[AvatarRenderer] = None
        self._use_live2d = False
        # Phase 2b: shared BehaviorState for the behavior director.  Closeness
        # from config/relationship.json seeds a small persistent baseline; the
        # app feeds mood/interact/hotkey/listening inputs and the widget drives
        # it per-frame (speaking state, director writes).
        self.behavior_state = BehaviorState(closeness=_closeness_baseline())
        # Phase 3b: immutable snapshot of the state, published each tick by the
        # widget's director loop and read once per turn by the companion (never
        # the live mutable BehaviorState).  Initialised now so reads are safe
        # even before the first frame.
        self._state_snapshot = self.behavior_state.snapshot()

        def _publish_state_snapshot():
            if self.behavior_state is not None:
                self._state_snapshot = self.behavior_state.snapshot()
        self._publish_state_snapshot = _publish_state_snapshot
        renderer_cfg = {
            **_live2d_cfg,
            "common": {
                **_CFG_COMMON,
                "body_control": _BODY_CONTROL,
                "body_log": _BODY_LOG,
                "behavior_director": self._behavior_director_user,
                "motion_budget": _MOTION_BUDGET_CFG,
                "liveliness": self._liveliness,
                "breath_pause_enabled": _BREATH_PAUSE_ENABLED,
                "breath_pause_every": _BREATH_PAUSE_EVERY,
                "breath_pause_hold": _BREATH_PAUSE_HOLD,
                "lip_sync_enabled": _LIP_SYNC_ENABLED,
                "lip_sync_offset_ms": _LIP_SYNC_OFFSET_MS,
            },
            "live2d": {
                **_CFG_LIVE2D,
                "wink_swap": _WINK_SWAP,
                "look_invert_x": _LOOK_INVERT_X,
                "lean_param": _LEAN_PARAM,
                "lean_sign": _LEAN_SIGN,
            },
            "root": ROOT,
            "vrm_profiles_dir": DEFAULT_PROFILES_DIR,
            "vrm_model_loaded": self._on_vrm_model_loaded,
            "vrm_load_progress": self._on_vrm_load_progress,
            "vrm_view_changed": self._on_vrm_view_changed,
            "vrm_perf": os.environ.get("EVELYN_VRM_PERF", "").strip() == "1",
            "idle_enabled": self._idle_enabled,
            "max_simultaneous_fx": body_actions().max_simultaneous_fx,
            "behavior_state": self.behavior_state,
            "snapshot_publisher": self._publish_state_snapshot,
            "model_scale": self._model_scale,
            "model_offset": (self._model_offset_x, self._model_offset_y),
            "vrm_view": self._vrm_view.to_dict(),
        }
        self.face = create_renderer(renderer_cfg, self)
        self._use_live2d = self.face is not None
        if self.face is not None:
            self._live2d_moods = set(self.face.known_moods())
            # Let model-file drops reach the Pet window instead of the page.
            try:
                self._face_widget().setAcceptDrops(False)
            except (AttributeError, TypeError):
                pass

        if self.face is None:
            self.face = FaceLabel(self)

        if self._is_vrm():
            silhouette_signal = getattr(
                self._face_widget(), "silhouette_mask", None
            )
            if silhouette_signal is not None:
                silhouette_signal.connect(self._on_silhouette_mask)
            if click_through_supported():
                self._click_through_timer.start()

        self.mood        = "idle"
        self.mouth_open  = False
        self.speaking    = False
        self.bubble_text = ""
        self._pending_body = []        # staged tags awaiting 1c model application
        self._bubble_above = True  # flips when near screen top
        # Hover-reveal: the bubble/input is only shown while the pointer is over
        # the pet OR while she is speaking/generating (otherwise it stays hidden
        # so it never steals space or focus).  See _sync_slot_visibility.
        self._hovering = False

        # Manga side bubble: the speech panel lives in its own column to the
        # LEFT of her head (instead of above/below).  The column's width is
        # reserved in the window PERMANENTLY; it is simply clipped/clicked
        # through while the panel is hidden (see _update_window_mask).  The
        # window therefore never resizes or moves when the panel appears -
        # that resize+move used to make the model visibly jump/flicker for a
        # frame on every hover or new sentence (user report).
        self._use_side_bubble   = True
        self._bubble_shown      = False
        self._face_x_px         = 0     # fixed left offset of the face inside the window
        self._bubble_bw         = 0     # width of the manga panel column (reserved even while hidden)
        self._bubble_side       = -1    # -1: the bubble column sits on her
                                        #     LEFT; its width is permanently
                                        #     reserved in the window geometry.
                                        #  +1 remains supported but never set.
        self._bubble_gap        = 2     # px between the panel and her face
                                        # (user: closer to the model)
        self._bubble_tail       = BubbleTail(self, color="#f5f5f0")
        self._bubble_tail.hide()

        # ── Drag state ────────────────────────────────────────────────────────
        self._press_pos   = QPoint()
        self._origin      = QPoint()
        self._moved       = False
        # Alt/Shift drag for model panning
        self._pan_press_offset_x = 0.0
        self._pan_press_offset_y = 0.0
        self._pan_press_cursor   = QPoint()
        self._panning            = False

        # ── Feature 13 Stage A: touch-reaction state ─────────────────────────
        self._touch = TouchClassifier()
        # Pats need a still-hold: a held press emits no move events, so poll
        # (80 ms) checks whether hold_seconds elapsed with cancel_px undisturbed.
        self._touch_pat_timer = QTimer(self, interval=80, timeout=self._touch_poll)
        self._touch_debug = False
        self._touch_overlay = None
        self._touch_hover_zone: Optional[str] = None
        # Feature 13 Stage B: escalation machine + bookkeeping for pat credit.
        self._touch_sm = TouchEscalation()
        self._touch_pat_fired_s = 0.0     # hold amount already credited at fire
        self._listening = False           # mic recording active (gate for B)
        # Feature 13 Stage C: spoken-reaction rate limiter (10 s min / hourly cap).
        self._touch_voice = TouchVoiceGate()
        # Feature 14: drag-physics runtime switch (right-click menu).
        self._drag_physics_on = True
        # Feature 15: the model frame (model-space crop the square shows).
        self._frame: Optional[Frame] = None
        # Feature 15: free-form resize (the margin next to the model square).
        self._resize_edge: Optional[str] = None
        self._resize_start_size = int(self.face_size)
        # Hover (no buttons) delivery: the pet AND the face child need mouse
        # tracking (the GL widget ignores move events, which bubbles them up).
        self.setMouseTracking(True)
        if self.face is not None:
            self._face_widget().setMouseTracking(True)

        # ── Timers ────────────────────────────────────────────────────────────
        # Feature 8B: when the speech display expires the slot becomes the
        # inline input again (window mode: plain bubble.hide() as before).
        # The input additionally waits `return_delay` seconds AFTER her TTS
        # has actually finished (grace timer below) before taking the slot.
        self.hide_timer  = QTimer(self, singleShot=True, timeout=self._on_hide_timeout)
        self._return_delay_ms = int(
            (_TEXT_INPUT_CFG.return_delay if _TEXT_INPUT_CFG else 2.0) * 1000)
        self._input_grace_armed = False
        self._input_grace_timer = QTimer(
            self, singleShot=True, interval=max(0, self._return_delay_ms),
            timeout=self._on_input_grace)
        self.idle_timer  = QTimer(self, singleShot=True, timeout=self._go_idle)
        self.tick        = QTimer(self, interval=140, timeout=self._on_tick)
        self.tick.start()

        # ── Apply initial layout (sizes and positions all widgets) ────────────
        self._apply_layout(initial=True)

        # Feature 15: adopt the model frame now that the square has its size
        # (the frame is configured in config/avatar.json; on the first run it
        # is derived from the legacy scale/offset and then saved back).
        self._init_frame()
        # the frame's aspect decides the model's HEIGHT -> re-layout with it
        self._apply_layout()

        # Feature 8B: the slot starts as the inline input, but with hover-reveal
        # it stays hidden until the pointer is over the pet (or she speaks).
        if self.input_bubble is not None:
            self._place_bubble()
            self._sync_slot_visibility()

        self.face.update_art("idle", False, crossfade=False)

    # ── Layout engine (THE single source of truth for all geometry) ──────────

    @property
    def _face_height_px(self) -> int:
        """The model's HEIGHT in px (derived - never stored)."""
        return self._face_height()

    def _face_height(self) -> int:
        """The model's HEIGHT in px.

        The width is the size the user picks ("face size"); the height
        follows the model frame's aspect - a taller frame means a taller
        window, which crops her body vertically (never stretches her).
        """
        s = float(getattr(self, "face_size", 0) or 0)
        if s <= 0.0:
            return 0
        frame = getattr(self, "_frame", None)
        if frame is None or frame.w <= 0.0 or frame.h <= 0.0:
            return int(round(s))
        return int(max(80, round(s * (frame.h / frame.w))))

    def _face_widget(self):
        """Return the QWidget that draws the face.

        ``Live2DWidget`` and ``FaceLabel`` are widgets; ``VrmRenderer`` wraps
        one.  Qt geometry and mouse tracking belong on the widget, not on the
        renderer protocol.
        """
        return getattr(self.face, "widget", self.face)

    def _apply_layout(self, initial: bool = False) -> None:
        """Recompute all geometry from self.face_size and reposition every widget.

        Must be called from the GUI thread.  Keeps the face's bottom-center
        fixed on screen (when not initial) so the pet grows upward / outward.
        """
        s  = self.face_size
        fh = self._face_height()          # the model's height (frame aspect)
        wc = int(s * 1.2)                 # compact window width (no panel)
        # Fixed left offset of the face: the same 0.1s margin on BOTH sides of
        # the compact window, i.e. the face is centered in the compact frame.
        fpx = (wc - s) // 2

        if not initial:
            # Capture the CURRENT screen position of the face BEFORE any of the
            # geometry below is recalculated, so the face can stay anchored no
            # matter which side the panel opens on.
            old_face_cx  = self.x() + self._face_x_px + s // 2
            old_face_bot = self.y() + self._face_top + self._face_height_px
        else:
            old_face_cx = None
            old_face_bot = None

        # Manga side column: its width is reserved PERMANENTLY so opening or
        # closing the speech panel never resizes or moves this window.  It used
        # to grow leftward on every reveal; the resize + move + child-
        # reposition sequence made the model visibly jump/flicker for a frame
        # on every hover or new sentence (user report).  The panel now simply
        # appears inside the reserved column, and _update_window_mask() keeps
        # that column click-through while the panel is hidden.
        if self._use_side_bubble:
            # User tuning: a NARROWER column, sitting close against her, so
            # the open panel swallows far less of the screen.  No screen-room
            # clamping: the window is allowed to clip at the left edge (the
            # bubble clips, SHE never leaves the spot she was parked in).
            bw = max(200, int(s * 0.55))
            self._bubble_bw = bw
            need = self._bubble_gap + bw          # gap + panel width
            w  = wc + need
            # Panel on her LEFT: shift the face right inside the window so it
            # stays put on screen; the window itself never moves on reveal.
            self._bubble_side = -1
            self._face_x_px = fpx + need
        else:
            self._bubble_bw = 0
            w  = wc
            self._face_x_px = fpx
        bh = int(s * 0.28)    # compact chat strip (was 0.7 — wasted half the window)
        ft = bh + 6          # FACE_TOP — y of the face inside the window
        # Total window height: bubble strip above + face + padding + bubble strip below
        win_h = ft + fh + 4 + bh

        # Store layout values on self for other methods
        self._face_size = s
        self._win_width  = w
        self._bubble_h   = bh
        self._face_top   = ft
        self._win_height = win_h

        # Also update the module-level globals so FaceLabel helper fns still work
        global SIZE, WIDTH, BUBBLE_H, FACE_TOP
        SIZE     = s
        WIDTH    = w
        BUBBLE_H = bh
        FACE_TOP = ft
        _ui_art.SIZE = s

        # Window geometry
        if initial:
            self.setFixedSize(w, win_h)
        else:
            # Move so the FACE stays fixed on screen: this path only runs for
            # face-size / frame-aspect changes, never for panel reveals.  The
            # face offset inside the resized window shifts accordingly so she
            # never drifts.
            new_x = old_face_cx - self._face_x_px - s // 2
            new_y = old_face_bot - ft - s
            self.setFixedSize(w, win_h)
            self.move(new_x, new_y)
            # No clamping at all here: the move above is anchored to her
            # current face position on BOTH axes.  If the window ends up
            # poking off-screen (a very large face, no room at the edge) the
            # window clips — she stays exactly where she was parked.
            # The startup restore separately places a fresh session safely.

        # Face widget (a RECTANGLE: the height follows the frame's aspect).
        # Use the LOGICAL face offset _face_x_px (fpx + the permanently
        # reserved side column) so the widget really sits where the window
        # math believes she is.
        # Bugfix (user report): the bare compact `fpx` left the widget at the
        # far left of the WIDE window while all placement math assumed she was
        # `need` px further right - the bubble was drawn ON her and she slid
        # sideways every time the speech bubble appeared.
        face_x = self._face_x_px
        self._face_widget().setGeometry(face_x, ft, s, fh)
        # Feature 13: keep the touch-zone debug overlay covering the face
        if self._touch_overlay is not None:
            self._touch_overlay.setGeometry(0, 0, s, fh)
        # Feature 15: the model FRAME survives a resize — the same model
        # region stays visible, it just gets more (or fewer) pixels.
        if self._frame is not None and self._use_live2d and self.face is not None:
            self.face.apply_frame(self._frame, float(s), float(fh))
            self._sync_model_from_frame()

        # Bubble (+ the inline input — separate widgets now: the speech bubble
        # lives in the manga side column, the typing box stays at the compact
        # width pinned to the bottom strip).  The speech bubble always owns the
        # reserved column width, even while hidden, so revealing it never has
        # to re-wrap or re-layout anything.
        if self._use_side_bubble:
            self.bubble.setFixedWidth(self._bubble_bw)
        else:
            self.bubble.setFixedWidth(w - 20)
        self.bubble.setMaximumHeight(bh - 10)
        self.bubble.setStyleSheet(self._bubble_style())
        if self.input_bubble is not None:
            # The typing box is SEPARATE and does not widen the window: always
            # the compact width, so it looks right whether her speech panel is
            # open on the side or not.
            self.input_bubble.setFixedWidth(wc - 20)
            self.input_bubble.setFixedHeight(_INPUT_BUBBLE_H)
            self.input_bubble.setStyleSheet(self._bubble_style())

        # Indicator / typing — pin them
        self._place_indicator()
        if (self.bubble.isVisible()
                or (self.input_bubble is not None and self.input_bubble.isVisible())):
            self._place_bubble()

        # Keep the reserved (currently hidden) side column click-through/hidden.
        self._update_window_mask()

    def _compact_left(self) -> int:
        """X of the resting compact frame's left edge inside the window.

        The window permanently reserves the side-panel column on its left, so
        the visible "pet frame" starts ``reserved`` px into the window.  All
        compact-width widgets (inline input, typing dots, above/below bubble)
        are positioned relative to this, and the hidden-window mask is exactly
        this rectangle.
        """
        s = int(getattr(self, "face_size", 0) or 0)
        wc = int(s * 1.2)
        fpx = (wc - s) // 2
        face_x = int(getattr(self, "_face_x_px", fpx) or 0)
        return max(0, face_x - fpx)

    def _update_window_mask(self) -> None:
        """Clip the window to what is actually visible.

        The side column is always part of the window geometry (so revealing
        the panel never resizes or moves the window and the model cannot
        flicker).  While the panel is hidden that column is empty, so the mask
        shrinks back to the compact frame - the empty column neither paints
        nor swallows desktop clicks/hover.  Revealing the panel only expands
        the mask over it; no window geometry changes.
        """
        if not getattr(self, "_use_side_bubble", False):
            self.clearMask()
            return
        s = int(getattr(self, "face_size", 0) or 0)
        wc = int(s * 1.2)
        fpx = (wc - s) // 2
        left = self._compact_left()
        h = max(1, int(getattr(self, "_win_height", 0) or self.height()))
        if getattr(self, "_bubble_shown", False):
            # Panel visible: expose the panel column plus the compact frame.
            x = min(fpx, left)
            w = max(1, int(getattr(self, "_win_width", 0) or 0) - x)
            self.setMask(QRegion(x, 0, w, h))
        else:
            # Resting: exactly the compact window the pet always had.
            self.setMask(QRegion(left, 0, max(1, wc), h))

    def _clamp_to_screen(self) -> None:
        screens = QGuiApplication.screens()
        if not screens:
            return
        # Use the screen that contains most of the window
        best = None
        best_area = -1
        wr = QRect(self.pos(), self.size())
        for sc in screens:
            inter = wr.intersected(sc.availableGeometry())
            area  = inter.width() * inter.height()
            if area > best_area:
                best_area = area
                best = sc
        if best is None:
            best = screens[0]
        ag = best.availableGeometry()
        x  = max(ag.left(), min(self.x(), ag.right()  - self.width()))
        y  = max(ag.top(),  min(self.y(), ag.bottom() - self.height()))
        if x != self.x() or y != self.y():
            self.move(x, y)

    # ── Position persistence ──────────────────────────────────────────────────

    def _is_vrm(self) -> bool:
        """Whether the active renderer is the VRM camera-view path."""
        return self.face is not None and hasattr(self.face, "set_view")

    # ── Step 15: validated VRM loading / hot-swap / recent models ────────────

    def _vrm_recent_path(self) -> Path:
        return STATE_FILE.parent / "vrm_recent.json"

    def recent_vrm_models(self) -> list[str]:
        """Return recent model paths that still exist, newest first."""
        paths: list[str] = []
        for entry in load_recent_models(self._vrm_recent_path()):
            try:
                if Path(entry).is_file():
                    paths.append(entry)
            except OSError:
                continue
        return paths

    @staticmethod
    def _vrm_display_name(path: str | Path) -> str:
        """Prefer the model/profile title over the SHA-1 library filename."""
        model = Path(path)
        profile = load_profile(model.with_suffix(".profile.json"))
        return str(
            profile.get("title")
            or profile.get("source_name")
            or model.name
        )

    def populate_recent_vrm_menu(self, menu: QMenu) -> None:
        """Rebuild the tray's Recent models submenu from local state."""
        menu.clear()
        paths = self.recent_vrm_models()
        if not paths:
            empty = menu.addAction("No recent models")
            empty.setEnabled(False)
            return
        for path in paths[:8]:
            action = menu.addAction(
                self._vrm_display_name(path),
                lambda _checked=False, model=path: self.load_vrm_model(model),
            )
            action.setToolTip(path)

    def pick_vrm_model(self) -> None:
        """Ask for a .vrm file and load it through the validated path."""
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Load VRM model",
            str(ROOT / "characters"),
            "VRM models (*.vrm);;All files (*)",
        )
        if path:
            self.load_vrm_model(path)

    def load_vrm_model(self, path: str | Path) -> bool:
        """Validate, import, and hot-swap a user VRM without a restart.

        Validation happens before any copy/load: glTF magic, a real VRM /
        VRMC_vrm extension, and the 200 MB size limit.  Rejections become a
        visible bubble and never reach the web renderer.  Large imports run on
        a worker thread; the UI thread returns immediately.
        """
        if not self._is_vrm() or not hasattr(self.face, "swap_model"):
            self.on_status(
                "VRM model loading needs the VRM renderer; this session is "
                "using sprites/Live2D.",
                False,
            )
            return False
        source = Path(path).expanduser()
        try:
            size = source.stat().st_size
        except OSError:
            size = 0
        if (
            size >= _VRM_ASYNC_IMPORT_BYTES
            and QApplication.instance() is not None
            and not self._vrm_import_in_flight
        ):
            return self._start_vrm_import(source)
        return self._load_vrm_model_now(source)

    def _start_vrm_import(self, source: Path) -> bool:
        self._vrm_import_in_flight = True
        self._vrm_loading_title = source.stem
        self.on_status(f"Loading model: {source.stem}", False)
        self.hide_timer.start(8000)
        signals = _VrmImportSignals()
        signals.done.connect(self._on_vrm_import_done)
        signals.failed.connect(self._on_vrm_import_failed)
        task = _VrmImportTask(source, DEFAULT_PROFILES_DIR, signals)
        self._vrm_import_ref = (signals, task)
        QThreadPool.globalInstance().start(task)
        return True

    def _on_vrm_import_done(self, imported) -> None:
        self._vrm_import_in_flight = False
        self._vrm_import_ref = None
        self._activate_imported_vrm(imported)

    def _on_vrm_import_failed(self, message: str) -> None:
        self._vrm_import_in_flight = False
        self._vrm_import_ref = None
        logger.info("[vrm] rejected model: %s", message)
        self.on_status(f"Couldn't load model: {message}", False)
        self.hide_timer.start(8000)

    def _load_vrm_model_now(self, path: str | Path) -> bool:
        try:
            imported = import_vrm(path, DEFAULT_PROFILES_DIR)
        except VrmValidationError as exc:
            logger.info("[vrm] rejected model %s: %s", path, exc)
            self.on_status(f"Couldn't load model: {exc}", False)
            self.hide_timer.start(8000)
            return False
        except Exception as exc:  # noqa: BLE001 - user-facing boundary
            logger.exception("[vrm] could not import model %s", path)
            self.on_status(f"Couldn't load model: {exc}", False)
            self.hide_timer.start(8000)
            return False
        return self._activate_imported_vrm(imported)

    def _activate_imported_vrm(self, imported) -> bool:
        title = imported.file.title or imported.model_path.name
        self._vrm_loading_title = title
        self.mood = "idle"
        self.on_status(f"Loading model: {title}", False)
        self.hide_timer.start(8000)
        try:
            ok = self.face.swap_model(
                imported.model_path,
                profile_path=imported.profile_path,
                profile=imported.profile,
            )
        except Exception as exc:  # noqa: BLE001 - widget/page boundary
            logger.exception("[vrm] swap failed for %s", imported.model_path)
            self.on_status(f"Couldn't load model: {exc}", False)
            self.hide_timer.start(8000)
            return False
        if not ok:
            self.on_status("Couldn't hand the model to the renderer.", False)
            self.hide_timer.start(8000)
        return bool(ok)

    def _remember_last_vrm_model(self, model_path: str | Path) -> None:
        """Persist the last successfully loaded model in avatar.json."""
        try:
            model = Path(model_path).expanduser().resolve()
            try:
                stored = str(model.relative_to(ROOT))
            except ValueError:
                stored = str(model)
            config = load_avatar_config(CONFIG_DIR)
            config["renderer"] = "vrm"
            config["model"] = stored
            write_avatar_config(CONFIG_DIR, config)
        except Exception as exc:  # noqa: BLE001 - non-fatal persistence
            logger.warning("[vrm] could not persist last model: %s", exc)

    def _on_vrm_model_loaded(
        self,
        caps,
        *,
        model_path: str | Path | None = None,
        profile: dict | None = None,
        first_load: bool = False,
    ) -> None:
        """Rebuild moods/BODY prompt after a load or restart-free swap."""
        if caps is None:
            return
        # PetCompanion filters the BODY prompt from these capabilities; do both
        # sides together so a swapped model never leaves stale moods/actions.
        self._live2d_moods = set(getattr(caps, "moods", []) or [])
        companion = _companion_ref
        if companion is not None:
            try:
                companion.reload_body_actions(caps)
            except Exception:
                logger.exception("[vrm] BODY prompt rebuild failed")
        self.mood = "idle"
        try:
            self.face.update_art("idle", False, crossfade=False)
        except Exception:
            pass

        if model_path is not None:
            self._remember_last_vrm_model(model_path)
            try:
                remember_recent_model(self._vrm_recent_path(), model_path)
            except Exception as exc:
                logger.warning("[vrm] could not save recent models: %s", exc)
        title = str(
            getattr(caps, "meta", {}).get("title")
            or (Path(model_path).stem if model_path is not None else "model")
        )
        message = f"Model loaded: {title}"
        if first_load:
            message += "\n\n" + format_license(
                getattr(caps, "meta", {}).get("license"), title=title
            )
        self.on_status(message, False)
        self.hide_timer.start(max(5000, min(20000, 240 * len(message))))

    def _on_vrm_load_progress(self, percent: float) -> None:
        """Show loader progress in the status bubble during a VRM load."""
        try:
            pct = max(0, min(100, int(round(float(percent)))))
        except (TypeError, ValueError):
            return
        self.on_status(
            f"Loading model: {self._vrm_loading_title}... {pct}%", False
        )
        self.hide_timer.start(8000)

    def set_vrm_perf(self, enabled: bool) -> None:
        """Toggle the VRM page's performance counters (tray View menu)."""
        self._vrm_perf_enabled = bool(enabled)
        setter = getattr(self.face, "set_vrm_perf", None)
        if callable(setter):
            setter(self._vrm_perf_enabled)
        logger.info("[vrm] performance logging %s",
                    "enabled" if self._vrm_perf_enabled else "disabled")

    @staticmethod
    def _vrm_drop_paths(mime) -> list[str]:
        if mime is None or not mime.hasUrls():
            return []
        paths: list[str] = []
        for url in mime.urls():
            if url.isLocalFile():
                path = url.toLocalFile()
                if path.lower().endswith(".vrm"):
                    paths.append(path)
        return paths

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._vrm_drop_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._vrm_drop_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt API
        paths = self._vrm_drop_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        event.acceptProposedAction()
        self.load_vrm_model(paths[0])

    def _load_vrm_view(self) -> VrmView:
        state = self._read_pet_state()
        saved = state.get("vrm_view")
        if isinstance(saved, dict):
            try:
                return VrmView.from_dict(saved)
            except (TypeError, ValueError) as exc:
                self._report_persistence(
                    "vrm_view_load",
                    f"Saved VRM view was invalid; using the default: {exc}")
        return _default_vrm_view()

    def set_vrm_view(
        self,
        view: VrmView,
        persist: bool = True,
        coalesce: bool = False,
        ease_ms: float = 0.0,
    ) -> None:
        """Apply and (optionally) persist the VRM orbit/pan view.

        ``coalesce`` is used by the orbit/pan drag: many mouse-move events
        collapse into one page command per animation frame instead of flooding
        the WebChannel/JS with redundant work.  ``ease_ms`` drives the page-side
        tween for reset/preset jumps.
        """
        self._vrm_view = view.clamped()
        if self._is_vrm():
            if coalesce:
                self._pending_vrm_view = self._vrm_view
                if not self._vrm_view_timer.isActive():
                    self._vrm_view_timer.start()
            else:
                self._pending_vrm_view = None
                self._send_vrm_view(self._vrm_view, ease_ms)
        if persist:
            self._save_state_debounced()

    def _send_vrm_view(self, view: VrmView, ease_ms: float = 0.0) -> None:
        if not self._is_vrm():
            return
        self.face.set_view(
            view.yaw,
            view.pitch,
            view.zoom,
            view.pan_x,
            view.pan_y,
            view.pan_z,
            ease_ms,
        )

    def _flush_vrm_view(self) -> None:
        view = self._pending_vrm_view
        self._pending_vrm_view = None
        if view is None or not self._is_vrm():
            return
        self._send_vrm_view(view)

    def _on_vrm_view_changed(self, view: VrmView) -> None:
        """Adopt a view the page computed (zoom-to-cursor or a preset tween)."""
        self._vrm_view = view.clamped()
        self._save_state_debounced()

    def focus_vrm_preset(self, name: str) -> None:
        """Frame a body region in VRM mode (full_body/upper_body/face/hands)."""
        if not self._is_vrm():
            return
        try:
            self.face.focus_preset(name)
        except (AttributeError, TypeError):
            logger.debug("[vrm] focus preset unavailable: %s", name)

    def reset_vrm_view(self) -> None:
        self.set_vrm_view(_default_vrm_view(), ease_ms=260)

    def set_vrm_turntable(self, enabled: bool) -> None:
        self._vrm_turntable = bool(enabled)
        if self._vrm_turntable:
            self._turntable_timer.start()
        else:
            self._turntable_timer.stop()
            self._save_state_debounced()

    # ── Step 16h: VRM click-through ──────────────────────────────────────────

    def _on_silhouette_mask(self, mask) -> None:
        """Adopt a fresh silhouette (or None while the page has no model)."""
        self._silhouette = mask
        if mask is None:
            self._click_through_controller.reset()
            self._set_click_through_state(False)
            return
        # Re-evaluate now rather than waiting up to one poll interval, so a
        # click immediately after the model moves or loads is still hers.
        self._tick_click_through()

    def _click_through_ui_rects(self) -> list[tuple[float, float, float, float]]:
        """Visible chrome and resize handles that must stay interactive."""
        rects: list[tuple[float, float, float, float]] = []
        widgets = (
            self.bubble,
            self.input_bubble,
            self.typing_label,
            self.status_indicator,
            getattr(self, "_bubble_tail", None),
        )
        for widget in widgets:
            if widget is None or not widget.isVisible():
                continue
            pos = widget.mapTo(self, QPoint(0, 0))
            rects.append(
                (float(pos.x()), float(pos.y()),
                 float(widget.width()), float(widget.height()))
            )
        face = self._face_widget()
        if face is not None:
            # Invisible resize strips just outside the face square.  They are
            # empty pixels, but dropping them would remove the only resize
            # affordance the pet has ever had.
            band = float(self._RESIZE_BAND)
            height = float(self._face_height_px)
            rects.append((float(face.x()) - band, float(face.y()),
                          band, height))
            rects.append((float(face.x()) + height, float(face.y()),
                          band, height))
        return rects

    def _tick_click_through(self) -> None:
        """One cursor-poll sample for the click-through policy."""
        if (
            not self._click_through_enabled
            or not self._is_vrm()
            or not click_through_supported()
            or not self.isVisible()
        ):
            self._click_through_controller.reset()
            self._set_click_through_state(False)
            return

        global_pos = QCursor.pos()
        local = self.mapFromGlobal(global_pos)
        inside = self.rect().contains(local)
        mask = self._silhouette
        face = self._face_widget()
        over_body = False
        if mask is not None and face is not None:
            face_local = face.mapFromGlobal(global_pos)
            if face.rect().contains(face_local):
                over_body = mask.contains(
                    face_local.x(),
                    face_local.y(),
                    self._click_through_margin_px,
                )
        over_ui = inside and rect_union_contains(
            self._click_through_ui_rects(), local.x(), local.y()
        )
        transparent = self._click_through_controller.update(
            now=time.monotonic(),
            inside=inside,
            over_ui=bool(over_ui),
            over_body=bool(over_body),
            buttons_down=QApplication.mouseButtons() != Qt.NoButton,
            enabled=True,
            mask_available=mask is not None and not mask.empty,
        )
        self._set_click_through_state(transparent)

    def _set_click_through_state(self, transparent: bool) -> None:
        transparent = bool(transparent)
        if transparent == self._click_through_active:
            return
        if not transparent:
            apply_click_through(self, False)
            self._click_through_active = False
        elif apply_click_through(self, True):
            self._click_through_active = True
        else:
            # The native handle is not ready (or the platform does not support
            # it): stay interactive and retry on the next sample.
            self._click_through_controller.reset()
            return
        self._click_through_timer.setInterval(
            self._click_through_controller.poll_interval_ms()
        )
        logger.debug(
            "[vrm] click-through %s", "on" if transparent else "off"
        )

    def set_vrm_click_through_margin(self, margin_px: float) -> None:
        """Step 18a: change the click-through silhouette margin live."""
        self._click_through_margin_px = max(0.0, min(80.0, float(margin_px)))

    def set_vrm_click_through(
        self, enabled: bool, *, persist: bool = False
    ) -> None:
        """Enable/disable empty-space click-through (tray View menu)."""
        enabled = bool(enabled)
        self._click_through_enabled = enabled
        if not enabled:
            self._click_through_controller.reset()
            self._set_click_through_state(False)
        if persist:
            try:
                raw = load_avatar_config(CONFIG_DIR)
                vrm = raw.get("vrm")
                if not isinstance(vrm, dict):
                    vrm = {}
                vrm["click_through"] = enabled
                raw["vrm"] = vrm
                write_avatar_config(CONFIG_DIR, raw)
            except Exception as exc:  # noqa: BLE001 - preference is non-fatal
                logger.warning(
                    "[vrm] could not persist click-through: %s", exc
                )
        logger.info(
            "[vrm] click-through %s", "enabled" if enabled else "disabled"
        )

    def _turntable_step(self) -> None:
        if not self._is_vrm():
            self._turntable_timer.stop()
            return
        self.set_vrm_view(
            self._vrm_view.with_yaw(self._vrm_view.yaw + 1.0),
            persist=False,
            coalesce=True,
        )

    def _load_idle_override(self, default: bool = True) -> bool:
        """Read the persisted idle-loop override from pet_state.json.

        This is a user override that survives restarts and is NOT overwritten
        by config/avatar.json (with a legacy live2d.json fallback)."""
        s = self._read_pet_state()
        return bool(s.get("idle_enabled", default))

    def set_idle_enabled(self, enabled: bool) -> None:
        """Toggle the Live2D idle loop and persist the override immediately."""
        self._idle_enabled = bool(enabled)
        if self._use_live2d and self.face is not None:
            self.face.set_idle_enabled(self._idle_enabled)
        self.save_position()

    def _load_liveliness_override(self, default: float = 0.7) -> float:
        """Read the persisted liveliness (0..1) from pet_state.json.  A user
        override that survives restarts; when absent falls back to the config."""
        s = self._read_pet_state()
        try:
            v = float(s["liveliness"])
            return max(0.0, min(1.0, v))
        except (KeyError, TypeError, ValueError):
            return default

    def _load_behavior_director_override(self, default: bool = True) -> bool:
        """Read the persisted behavior-director on/off from pet_state.json.  A
        user override that survives restarts; when absent falls back to the config."""
        s = self._read_pet_state()
        return bool(s.get("behavior_director", default))

    def set_liveliness(self, value: float) -> None:
        """Set the liveliness scalar and persist it.  Also applies to the widget."""
        self._liveliness = max(0.0, min(1.0, float(value)))
        if self._use_live2d and self.face is not None:
            self.face.set_liveliness(self._liveliness)
        self.save_position()

    def set_behavior_director_enabled(self, enabled: bool) -> None:
        """Toggle the behavior director (vs legacy idle) and persist it."""
        self._behavior_director_user = bool(enabled)
        if self._use_live2d and self.face is not None:
            self.face.set_behavior_director(self._behavior_director_user)
        self.save_position()

    def restore_position(self, screen):
        # Validate saved position against all screens before using it
        try:
            s = self._read_pet_state()
            x, y = int(s["x"]), int(s["y"])
            # Saved coordinates describe the COMPACT (resting) frame, not the
            # real window - the window permanently reserves the side-panel
            # column on its left.  Validate the compact frame and shift the
            # real window left by that reserved width so the face lands at
            # the exact spot the user parked her.
            wc = int(self.face_size * 1.2)
            pet_rect = QRect(x, y + self._face_top, wc, self._face_height_px)
            screens = QGuiApplication.screens()
            on_screen = any(pet_rect.intersects(sc.availableGeometry()) for sc in screens)
            if on_screen:
                self.move(x - self._compact_left(), y)
                # Restore framing values if present
                if "model_scale" in s:
                    self._model_scale    = float(s["model_scale"])
                    self._model_offset_x = float(s.get("model_offset_x", 0.0))
                    self._model_offset_y = float(s.get("model_offset_y", 0.35))
                    if self._use_live2d:
                        self.face.set_model_scale(self._model_scale)
                        self.face.set_model_offset(self._model_offset_x, self._model_offset_y)
            # Phase 2e: always apply persisted liveliness + director toggle, even
            # when the saved window position is off-screen (same fix as idle).
            if self._use_live2d and self.face is not None:
                self.face.set_liveliness(self._liveliness)
                self.face.set_behavior_director(self._behavior_director_user)
            return
        except Exception:
            pass
        g = screen.availableGeometry()
        self.move(g.right() - self._win_width - 20,
                  g.bottom() - (self._face_top + self._face_height_px) - 20)

    def save_position(self) -> bool:
        # Persist the COMPACT-FRAME position derived from where her face
        # actually is, so the saved x is valid for a resting window even when
        # the speech panel is open (that window sits further left than the
        # spot the user parked her, and could even be clipped off-screen).
        s       = int(self.face_size)
        wc      = int(s * 1.2)
        fpx     = (wc - s) // 2
        face_cx = self.x() + self._face_x_px + s // 2
        data: dict = {
            "x": face_cx - fpx - s // 2, "y": self.y(),
            "face_size": self.face_size,
            "idle_enabled": self._idle_enabled,
        }
        if self._is_vrm():
            data["vrm_view"] = self._vrm_view.to_dict()
        if self._use_live2d:
            data["model_scale"]    = self._model_scale
            data["model_offset_x"] = self._model_offset_x
            data["model_offset_y"] = self._model_offset_y
            data["liveliness"]          = round(self._liveliness, 2)
            data["behavior_director"]   = self._behavior_director_user
        return self._write_pet_state(data)

    def _save_state_debounced(self) -> None:
        """Debounce save — called after every resize/pan; persists after 500 ms idle."""
        self._save_state_timer.start(500)

    def _save_state_now(self) -> None:
        self.save_position()

    def _place_indicator(self):
        """Pin the status pill to the bottom-right corner of the face.

        Uses the fixed face offset (not window-center) so it stays on the face
        even though the window permanently reserves the side-panel column.
        """
        face_right  = self._face_x_px + self._face_size
        face_bottom = self._face_top + self._face_height_px
        iw = self.status_indicator.sizeHint().width() or 36
        ih = self.status_indicator.sizeHint().height() or 26
        self.status_indicator.setGeometry(face_right - iw - 6, face_bottom - ih - 6, iw, ih)

    # ── Bubble placement ──────────────────────────────────────────────────────

    def _place_bubble(self):
        """Place the widgets SEPARATELY.

        * The SPEECH bubble lives in the manga side column (left of her head)
          where supported, otherwise flips above/below the face.
        * The TYPING box is a separate widget pinned to the bottom strip of the
          compact frame — it never shares the speech bubble's slot or touches
          the side column.

        Feature 8B still positions BOTH occupants for the typing indicator.
        """
        ih = _INPUT_BUBBLE_H
        bh = max(40, self.bubble.sizeHint().height())
        self.bubble.setFixedHeight(bh)
        # Compact-frame origin inside the (slightly wider) real window: the
        # side panel's column is reserved permanently on the left.
        x0 = self._compact_left()

        # ── Speech bubble ─────────────────────────────────────────────────────
        if self._use_side_bubble and self._bubble_shown:
            y = max(0, self._face_top + self._face_height_px // 2 - bh // 2)
            bw = self._bubble_bw
            gap = self._bubble_gap
            if self._bubble_side == -1:
                # Panel on her LEFT, close against her: `gap` px from the face
                # edge, tail's sharp point exactly touching her.
                x = self._face_x_px - gap - bw
                self._bubble_tail.set_flip(True)
                self._bubble_tail.move(x + bw + gap - 14, y + 4)
            else:
                # Panel on her RIGHT (legacy symmetric branch: never selected
                # by _apply_layout, which always reserves the column on her
                # left): bubble sits right of the face and the tail joins its
                # LEFT edge pointing left toward her.
                x = self._face_x_px + self._face_size + gap
                self._bubble_tail.set_flip(False)
                self._bubble_tail.move(x - gap, y + 4)
            self.bubble.move(x, y)
            self._bubble_tail.raise_()
            self._bubble_tail.setVisible(True)
        else:
            screen_top = QGuiApplication.primaryScreen().availableGeometry().top()
            near_top = (self.y() - screen_top) < self._bubble_h + 20
            if near_top:
                # Place bubble BELOW the face — inside the extra transparent strip
                self.bubble.move(x0 + 10, self._face_top + self._face_height_px + 4)
            else:
                # Place bubble ABOVE the face (original behaviour)
                self.bubble.move(x0 + 10, self._face_top - bh)
            self._bubble_tail.hide()

        # ── Typing box (separate widget, pinned to the bottom strip) ──────────
        if self.input_bubble is not None:
            self.input_bubble.setFixedHeight(ih)
            self.input_bubble.move(x0 + 10, self._face_top + self._face_height_px + 4)

        # Typing dots sit where the user's eye already is: her bubble when it
        # is showing, otherwise the resting slot (the typing-box position).
        if self.bubble.isVisible():
            self.typing_label.move(x0 + 10, self.bubble.y())
        elif self.input_bubble is not None:
            self.typing_label.move(x0 + 10, self.input_bubble.y())
        else:
            self.typing_label.move(x0 + 10, self.bubble.y())
        # In side mode the dots belong in the panel column too, whichever side
        # the panel is on.
        if self._use_side_bubble and self._bubble_shown:
            self.typing_label.move(self.bubble.x() + 10, self.bubble.y())

    @staticmethod
    def _bubble_style(highlight: bool = False) -> str:
        """The ONE style shared by the speech label and the inline input.

        A flat manga-style paper panel — LIGHTLY TRANSLUCENT (user request)
        so she shows through behind it.  Alpha 200/255 = just a bit of see-
        through while the text stays fully opaque.
        """
        border = "rgba(51,51,51,175)"
        base = ("background: rgba(245,245,240,200); color: #222222;"
                f"border: 2px solid {border}; border-radius: 10px;"
                "padding: 10px; font-size: 15px;")
        if highlight:
            # Slightly darker paper for the brief 'vision/attention' flash.
            return ("background: rgba(224,224,216,212); color: #111111;"
                    f"border: 2px solid {border}; border-radius: 10px;"
                    "padding: 10px; font-size: 15px;")
        return base

    def _slot_revealed(self) -> bool:
        """True when the bubble/input may be visible: the pointer is over the
        pet, or she is speaking/generating.  A running turn ("hidden" mode)
        never shows either widget regardless."""
        if self._bubble_state.mode == "hidden":
            return False
        if self._hovering:
            return True
        if self._bubble_busy() or self.typing_label.isVisible():
            return True
        return False

    def _sync_slot_visibility(self) -> None:
        """Apply the hover/speaking reveal gate to whichever widget owns the
        slot.  ``_apply_slot`` decides which widget is the candidate (via the
        state machine's mode); this decides whether it is actually visible.

        Also drives the manga side column: when the panel changes from hidden
        to shown (or back) the window MASK expands/shrinks over the column
        that is permanently reserved for it.  Window geometry never changes
        here, so the model cannot flicker when the panel appears.
        """
        mode = self._bubble_state.mode
        shown = self._slot_revealed()
        if not shown:
            self.bubble.hide()
            if self.input_bubble is not None:
                # keep the draft text so hovering back restores it
                self.input_bubble.hide()
            self._bubble_tail.hide()
        elif mode == "speech":
            self.bubble.setVisible(True)
            if self.input_bubble is not None:
                self.input_bubble.hide()
            self._bubble_tail.setVisible(self._use_side_bubble and self._bubble_shown)
        else:  # "input"
            self.bubble.hide()
            if self.input_bubble is not None:
                self.input_bubble.setVisible(True)
            self._bubble_tail.hide()

        # The manga side column's space is reserved permanently.  Revealing or
        # hiding the speech panel only toggles the window MASK over it - never
        # run _apply_layout here: resizing/moving the window on reveal is what
        # made the model flicker on every hover/sentence (user report).
        side_shown = shown and mode == "speech"
        if self._use_side_bubble and side_shown != self._bubble_shown:
            self._bubble_shown = side_shown
            if side_shown:
                self._place_bubble()
            self._update_window_mask()

    def _apply_slot(self, action: str) -> None:
        """Map a bubble-slot action (InlineBubbleState) onto the widgets.

        The two widgets never show at once: "speech" is her words, "input" is
        the typing box, "hidden" is a running turn/status owning the slot.
        Which one is the candidate is decided here; actual visibility is gated
        by :meth:`_sync_slot_visibility` (hover or speaking).
        """
        if action == "speech":
            # New words → the grace countdown starts over when she goes quiet.
            self._input_grace_armed = False
            self._input_grace_timer.stop()
            if self.input_bubble is not None:
                self.input_bubble.hide()
            self.bubble.adjustSize()
            self._place_bubble()
        elif action == "input":
            self.hide_timer.stop()
            self._input_grace_timer.stop()
            self.bubble.hide()
            if self.input_bubble is not None:
                self._place_bubble()
        elif action == "hidden":
            # Turn in progress: no grace pending until her next pause.
            self._input_grace_armed = False
            self._input_grace_timer.stop()
            self.bubble.hide()
            if self.input_bubble is not None:
                self.input_bubble.hide()
        self._sync_slot_visibility()

    def _bubble_busy(self) -> bool:
        """True while audio/generation/turn owns the slot, so the input must
        not pop up in the middle of her reply."""
        if self._audio_busy():
            return True
        if self.typing_label.isVisible():
            return True
        try:
            if _companion_ref is not None and _companion_ref.turn_lock.locked():
                return True
        except Exception:
            pass
        return False

    def _on_hide_timeout(self):
        """Feature 8B: display finished → the slot becomes the inline input
        (window mode: plain bubble.hide(), exactly as Feature 5 shipped).

        The input does NOT pop back the moment the timer fires: while her
        TTS/audio/turn is still running we poll (500 ms), and once it really
        is done the input waits one more `return_delay` grace period (default
        2 s) before taking the slot.
        """
        action = self._bubble_state.on_hide_timeout(busy=self._bubble_busy())
        if action == "retry":
            self.hide_timer.start(500)       # poll until her TTS is really done
            return
        if action == "input" and not self._input_grace_armed:
            # First idle moment after her speech: hold the input back while
            # the grace period runs (0 s delay = apply immediately).
            self._input_grace_armed = True
            if self._return_delay_ms > 0:
                self._input_grace_timer.start()
                return
        self._apply_slot(action)

    def _on_input_grace(self):
        """The grace period elapsed: the input takes the slot back — unless
        she started talking again in the meantime (then the new speech owns
        the slot and the countdown restarts at her next pause)."""
        if self._bubble_busy():
            return
        self._apply_slot("input")

    def _on_bubble_tapped(self):
        """Feature 8B: tapping her visible bubble swaps the slot to the input."""
        action = self._bubble_state.on_tap(busy=self._bubble_busy())
        if action == "input":
            self._apply_slot(action)
            if self.input_bubble is not None:
                self.input_bubble.setFocus()

    def eventFilter(self, obj, ev):
        # Feature 8B: taps stay inside the slot — her (idle) bubble swaps back
        # to the input; Esc in the input clears it (Enter is returnPressed).
        if (self.input_bubble is not None and obj is self.input_bubble
                and ev.type() == QEvent.KeyPress
                and ev.key() == Qt.Key_Escape):
            self.input_bubble.clear()
            return True
        if obj is self.bubble and ev.type() == QEvent.MouseButtonPress:
            self._on_bubble_tapped()
            return True
        return super().eventFilter(obj, ev)

    def _on_input_submit(self):
        """Enter in the inline input → the same turn pipeline as voice/dialog."""
        if self.input_bubble is None or not self.input_bubble.isVisible():
            return
        clean = InlineBubbleState.on_submit(self.input_bubble.text())
        if clean is None:
            return                              # empty Enter: stay typing
        self.input_bubble.clear()
        self.input_bubble.hide()
        if _companion_ref is not None:
            _companion_ref.start_text_turn(clean)

    def focus_text_input(self):
        """Feature 8B: bring the slot back to the input and focus it
        (right-click menu, tray menu and the hotkey all land here in inline
        mode).  Never yanks the slot away from a running turn."""
        if self.input_bubble is None:
            return
        if self.input_bubble.isVisible():
            self.input_bubble.setFocus()
            return
        if self._bubble_busy():
            return
        self.hide_timer.stop()
        self.bubble.hide()
        self.input_bubble.setVisible(True)
        self._place_bubble()
        self.input_bubble.setFocus()

    def show_bubble(self, text: str):
        self.bubble.setText(text)
        self._apply_slot(self._bubble_state.on_show(text))

    # ── Slot handlers (called from GUI thread via signals) ────────────────────

    def on_start(self):
        self.hide_timer.stop()
        self.bubble_text = ""
        self.show_bubble("")
        self.status_indicator.set_state("idle")  # done listening

    def on_text(self, s: str):
        self.typing_label.hide_indicator()   # item 12: dots gone on first token
        self.bubble_text += s
        self.show_bubble(self.bubble_text)

    def on_mood(self, m: str):
        known = (
            m in MOOD_COLORS
            or (ART_DIR / f"{m}.png").exists()
            or (ART_DIR / f"{m}.gif").exists()
            or (self._use_live2d and m in self._live2d_moods)
        )
        self.mood = m if known else "idle"
        self.face.update_art(self.mood, self.mouth_open, crossfade=True)

    def on_body(self, payload):
        """Sentence audio started: reveal its bubble text and apply body tags.

        Runs in the GUI thread (queued connection from the Speaker playback
        thread).  payload = (gen, text, tags) or, with Phase 4a lip sync, also
        (envelope, frame_ms).  The bubble text is revealed here (at audio start)
        rather than at generation time, the tags are applied to the Live2D model
        (look/gesture/wink/fx/clear), and the lip-sync envelope is installed so
        the mouth tracks the actual speech."""
        if len(payload) >= 8:
            gen, text, tags, envelope, frame_ms, t0, played_at, has_audio = payload
        elif len(payload) >= 6:
            gen, text, tags, envelope, frame_ms, t0 = payload
            played_at, has_audio = None, bool(envelope)
        else:
            gen, text, tags = payload
            envelope, frame_ms, t0, played_at, has_audio = (
                None, None, None, None, False,
            )
        # 2c: each spoken sentence's audio start triggers a small speaking nod
        # (scaled by arousal + liveliness inside the widget).  Fires in the GUI
        # thread at playback start, including for the plain (no-tag) path.
        if self._use_live2d and hasattr(self.face, "note_speech_start"):
            if self._is_vrm():
                # Step 16d: start the mouth clock at the real playback start
                # (captured in the audio thread), not at GUI reveal time.
                self.face.note_speech_start(text or "", started_at=played_at)
            else:
                self.face.note_speech_start(text or "")
        if self._is_vrm() and played_at is not None:
            # One line per sentence so a real run can be used to tune
            # vrm.lip_sync_offset_ms.  INFO when EVELYN_LIP_LOG=1, else DEBUG.
            gui_lag_ms = (time.monotonic() - played_at) * 1000.0
            logger.log(
                logging.INFO if _LIP_LOG else logging.DEBUG,
                "[lip] audio_start=%.3f gui_lag_ms=%.1f envelope=%s has_audio=%s",
                played_at, gui_lag_ms, bool(envelope), bool(has_audio),
            )
        # Phase 4a: install the decoded loudness envelope so _tick_mouth tracks
        # speech instead of the random flap.  Only when live2d + lip sync is on.
        if (self._use_live2d and envelope
                and hasattr(self.face, "set_mouth_envelope")):
            self.face.set_mouth_envelope(envelope, frame_ms)
        elif (self._use_live2d and hasattr(self.face, "clear_mouth_envelope")):
            # No envelope for this clip (decode failed/idle) — drop any leftover
            # so the previous clip's timing never reapplies.
            if self._is_vrm():
                self.face.clear_mouth_envelope(has_audio=bool(has_audio))
            else:
                self.face.clear_mouth_envelope()
        if _BODY_CONTROL:
            # Bubble text reveals when the sentence's audio starts.
            if text:
                self.typing_label.hide_indicator()
                self.bubble_text += text
                self.show_bubble(self.bubble_text)
        if tags:
            # Phase 4b: record tag-to-audio-start latency + per-kind action counts.
            if t0 is not None:
                _BODY_STATS.record_latency(time.monotonic() - t0)
            kinds: Dict[str, int] = {}
            for t in tags:
                kinds[t.kind] = kinds.get(t.kind, 0) + 1
            _BODY_STATS.record_reply(kinds)
            if _BODY_LOG:
                label = ", ".join(f"{t.kind}:{t.name or ''}" for t in tags)
                logger.info(f"[body] applying: {label}")
                if t0 is not None:
                    logger.info("[body] tag->audio latency: %.0f ms",
                                (time.monotonic() - t0) * 1000.0)
            # Phase 2b: mood tags are impulses into the behavior state (fire at
            # audio start, not at generation time, per the plan).  The mood
            # expression itself is applied separately via on_mood/update_art.
            if self.behavior_state is not None:
                for t in tags:
                    if t.kind == "mood":
                        self.behavior_state.mood_impulse(t.name)
            if self._use_live2d and hasattr(self.face, "apply_body_actions"):
                self.face.apply_body_actions(_resolve_body_actions(tags))
            self._pending_body = list(tags)

    def on_listening(self, on: bool):
        """Phase 2b: user speaking flag from recording state (bus queued to the
        GUI thread).  Drives the behavior state's 'listening' (attentive gaze)."""
        self._listening = bool(on)   # Feature 13: recording gate for touch
        if self.behavior_state is not None:
            self.behavior_state.set_listening(on)

    def on_end(self):
        self.hide_timer.start(max(5000, len(self.bubble_text) * 70))

    def on_voice_issue(self, text: str = ""):
        """TTS gave up on a sentence: leave a readable note, never silence."""
        if text.strip().lower().startswith("voice not set up"):
            # Step 16g: a configuration hint, not a per-sentence failure.
            self.typing_label.hide_indicator()
            self.bubble_text = text.strip()
            self.show_bubble(self.bubble_text)
            self.hide_timer.start(12000)
            return
        note = "(Voice unavailable — the reply is in the bubble.)"
        if "voice unavailable" in self.bubble_text.lower():
            self.hide_timer.start(8000)
            return
        self.typing_label.hide_indicator()
        if not self.bubble_text.strip() and text.strip():
            # The first sentence failed before its audio could reveal it.
            self.bubble_text = text.strip()
        self.bubble_text = (self.bubble_text.rstrip() + "\n\n" + note).strip()
        self.show_bubble(self.bubble_text)
        self.hide_timer.start(8000)

    def on_notice(self, text: str = ""):
        """Append a non-destructive degraded-feature note to the bubble."""
        note = (text or "").strip()
        if not note:
            return
        self.typing_label.hide_indicator()
        current = (getattr(self, "bubble_text", "") or "").rstrip()
        if note in current:
            self.hide_timer.start(8000)
            return
        self.bubble_text = (current + "\n\n" + note).strip() if current else note
        self.show_bubble(self.bubble_text)
        self.hide_timer.start(8000)

    def on_status(self, msg: str, keep: bool):
        self.on_start()
        self.on_text(msg)
        if not keep:
            self.hide_timer.start(3000)
        # Show mic indicator while waiting for input
        if "listen" in msg.lower():
            self.status_indicator.set_state("listening")
            self._place_indicator()
        else:
            self.status_indicator.set_state("idle")

    def on_typing(self, active: bool):
        if active:
            self.typing_label.show_indicator()
            self._place_bubble()
        else:
            self.typing_label.hide_indicator()

    def on_vision_flash(self, msg: str):
        """Feature 4: brief, visible confirmation that a screenshot was armed."""
        self.on_status(msg, False)
        if not (_VISION_CFG and _VISION_CFG.indicator):
            return
        # Highlight the bubble so the confirmation reads at a glance.
        # Feature 8B: style BOTH slot occupants — whichever is visible shows it.
        try:
            style = self._bubble_style(highlight=True)
            self.bubble.setStyleSheet(style)
            if self.input_bubble is not None:
                self.input_bubble.setStyleSheet(style)
            QTimer.singleShot(1200, self._restore_bubble_style)
        except Exception:
            pass

    def _restore_bubble_style(self):
        try:
            style = self._bubble_style()
            self.bubble.setStyleSheet(style)
            if self.input_bubble is not None:
                self.input_bubble.setStyleSheet(style)
        except Exception:
            pass

    def prompt_text_input(self):
        """Feature 5/8B: focus the inline bubble input (inline mode) or open
        the separate dialog (mode: window).  Voice still works either way."""
        if not (_TEXT_INPUT_CFG and _TEXT_INPUT_CFG.enabled):
            return
        if self.input_bubble is not None:
            # Inline mode: no window — the bubble itself is the text box.
            self.focus_text_input()
            return
        try:
            from core.text_input import normalize_input

            text, ok = QInputDialog.getText(
                self, "Type to Evelyn", _TEXT_INPUT_CFG.placeholder)
        except Exception as e:
            logger.warning("[text_input] dialog failed: %s", e)
            return
        if not ok:
            return
        clean = normalize_input(text)
        if clean is None:
            self.on_status("(nothing typed)", False)
            return
        if _companion_ref is not None:
            _companion_ref.start_text_turn(clean)

    def on_proactive(self, msg: str):
        """Show proactive message in bubble (already spoken by speaker)."""
        self.on_start()
        self.on_text(msg)
        self.on_end()

    # ── Animation tick ────────────────────────────────────────────────────────

    @staticmethod
    def _audio_busy() -> bool:
        """Part 3-C: delegate to Speaker.is_playing() which covers the gap between
        sentences (synth queue non-empty but pygame not yet busy).
        Falls back to False if the companion ref isn't set yet or mixer is uninit.
        """
        try:
            if _companion_ref is not None:
                return _companion_ref.speaker.is_playing()
            return bool(pygame.mixer.music.get_busy())
        except Exception:
            return False

    def _avatar_config_mtime(self) -> float:
        """Newest mtime of avatar.json or the legacy live2d.json (0 if none)."""
        latest = 0.0
        for path in (
            avatar_config_path(CONFIG_DIR),
            legacy_live2d_config_path(CONFIG_DIR),
        ):
            try:
                latest = max(latest, path.stat().st_mtime)
            except OSError:
                pass
        return latest

    def _check_frame_config(self) -> None:
        """Adopt a frame that the frame editor wrote to config/avatar.json.

        The editor is a separate process, so the running pet watches the
        config (its own 140 ms tick) and re-frames + re-layouts when the
        frame changed - that is how a new aspect (a taller window) shows up
        immediately, without a restart.  The file is only parsed when its
        mtime changed.  Before the first write only live2d.json exists; the
        watcher reads it through the same normalizer and picks up avatar.json
        as soon as it appears."""
        if not (self._use_live2d and self.face is not None):
            return
        try:
            mtime = self._avatar_config_mtime()
        except Exception:
            return
        if mtime <= 0.0 or mtime == getattr(self, "_frame_cfg_mtime", None):
            return
        self._frame_cfg_mtime = mtime
        try:
            raw = load_avatar_config(CONFIG_DIR)
        except Exception:
            return
        live2d = raw.get("live2d") if isinstance(raw, dict) else None
        if not isinstance(live2d, dict):
            return
        new = Frame.from_dict(live2d.get("frame"))
        cur = self._frame
        if new is None or cur is None:
            return
        if (abs(new.x - cur.x) < 1e-4 and abs(new.y - cur.y) < 1e-4
                and abs(new.w - cur.w) < 1e-4 and abs(new.h - cur.h) < 1e-4):
            return
        self._frame = new
        self.face.apply_frame(new, float(self._face_size),
                               float(self._face_height_px))
        self._apply_layout()      # the height follows the new aspect
        if _BODY_LOG:
            logger.info("[frame] adopted from config: %s", new.as_dict())

    def _on_tick(self):
        # Feature 16: keep her circadian bias in step with the wall clock
        # (~every 5 s; the axes drift in minutes-half-lives, so this counts).
        _comp = _companion_ref
        self._circadian_sequencer = getattr(self, "_circadian_sequencer", 0) + 1
        if self._circadian_sequencer % 36 == 0 and _comp is not None:
            try:
                _comp.circadian_tick()
            except Exception:
                pass
        # Feature 15: pick up frame changes made in the frame editor (live).
        self._check_frame_config()
        if self._audio_busy():
            self.speaking = True
            self.idle_timer.stop()
            if self._use_live2d:
                # Live2D drives its own smooth mouth; just signal speaking state
                if not self.mouth_open:
                    self.mouth_open = True
                    self.face.update_art(self.mood, True, crossfade=False)
            else:
                # Sprite mode: toggle mouth art at 140 ms for lip-flap effect
                self.mouth_open = not self.mouth_open
                self.face.update_art(self.mood, self.mouth_open, crossfade=False)
            if self.status_indicator._state != "talking":
                self.status_indicator.set_state("talking")
                self._place_indicator()
        else:
            if self.mouth_open:
                self.mouth_open = False
                self.face.update_art(self.mood, False, crossfade=False)
            if self.speaking:
                self.speaking = False
                self.idle_timer.start(4000)
                self.status_indicator.set_state("idle")

    def _go_idle(self):
        self.mood = "idle"
        self.face.update_art("idle", False, crossfade=True)

    # ── Mouse events ──────────────────────────────────────────────────────────

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press_pos = e.globalPosition().toPoint()
            self._origin    = self.pos()
            self._moved     = False
            # Phase 2b: any pointer contact with the pet is an interaction.
            if self.behavior_state is not None:
                self.behavior_state.interact()
            # Step 16c VRM controls: Alt- or Ctrl-drag orbits, Shift-drag pans.
            # Live2D keeps its original Alt/Shift model-frame pan unchanged.
            mods = e.modifiers()
            alt = bool(mods & Qt.AltModifier)
            ctrl = bool(mods & Qt.ControlModifier)
            shift = bool(mods & Qt.ShiftModifier)
            self._orbit_pending = False
            if self._is_vrm() and (alt or ctrl or shift):
                self._orbit_start_view = self._vrm_view
                self._orbit_press_cursor = e.globalPosition().toPoint()
                self._pan_press_cursor = self._orbit_press_cursor
                if ctrl and not alt:
                    # Ctrl+click must keep today's poke; only start orbiting
                    # once the pointer has actually moved (Step 16c).
                    self._orbiting = False
                    self._panning = False
                    self._orbit_pending = True
                    self._touch_arm(e, True)
                elif shift and not (alt or ctrl):
                    # Shift-drag pans the model in screen space.
                    self._orbiting = False
                    self._panning = True
                else:
                    # Alt (or Ctrl+Alt) orbits immediately.
                    self._orbiting = True
                    self._panning = False
            elif (alt or shift) and not self._is_vrm():
                self._orbiting = False
                self._panning = True
                self._pan_press_cursor   = e.globalPosition().toPoint()
                self._pan_press_offset_x = self._model_offset_x
                self._pan_press_offset_y = self._model_offset_y
            else:
                self._orbiting = False
                self._panning = False
                # Feature 15: a press on the empty margin next to the model
                # SQUARE resizes the pet (free-form, pixel-exact) instead of
                # moving the window.  The margin is the window's side padding.
                edge = self._resize_edge_at(e)
                if edge is not None:
                    self._resize_edge = edge
                    self._resize_start_size = int(self.face_size)
                    self.setCursor(Qt.SizeHorCursor)
                else:
                    # Feature 13 Stage A: classify the press (Ctrl+click poke /
                    # head-hold pat).  Alt/Shift bypass us and keep native pan.
                    self._touch_arm(e, ctrl)
            # No hover raycasts while a drag/orbit/resize is in progress.
            setter = getattr(self.face, "set_probe_suppressed", None)
            if callable(setter):
                setter(True)
        elif e.button() == Qt.RightButton:
            # Right-click on pet body — show quick menu
            self._show_context_menu(e.globalPosition().toPoint())

    # ── Feature 15: free-form window resizing ───────────────────────────────

    _RESIZE_BAND = 10        # px: how wide the invisible resize edge is

    def _resize_edge_at(self, e) -> Optional[str]:
        """Which resize edge (if any) the press is on.

        The pet's window is wider than the model square (1.2x), so there is
        an empty margin on each side of the model - that margin acts as an
        invisible resize handle, exactly like a normal window border.  The
        bubble strips (above / below) are NOT resize areas.
        """
        if self.face is None:
            return None
        local = e.position()
        face = self._face_widget()
        fx = local.x() - face.x()          # face-local px
        fy = local.y() - face.y()
        return resize_edge_at(fx, fy, float(self._face_height_px),
                              float(self._RESIZE_BAND))

    def _resize_to(self, new_size: int) -> None:
        """Apply a new face-square size (the whole layout follows)."""
        new_size = int(max(self.face_size_min,
                           min(self.face_size_max, new_size)))
        if new_size != int(self.face_size):
            self.face_size = new_size
            self._apply_layout()
            self._save_state_debounced()

    def enterEvent(self, e):
        """Hover-reveal: show the bubble/input while the pointer is over the
        pet.  If she is idle (the slot is the input), focus the box right away
        so the user can just start typing."""
        self._hovering = True
        self._sync_slot_visibility()
        if (self.input_bubble is not None
                and self._bubble_state.mode == "input"
                and self.input_bubble.isVisible()):
            self.input_bubble.setFocus()
        super().enterEvent(e)

    def leaveEvent(self, e):
        """Hide the bubble/input again once the pointer leaves — unless she is
        still speaking or generating (then it stays until that finishes)."""
        self._hovering = False
        self._sync_slot_visibility()
        super().leaveEvent(e)

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton and self._orbit_pending and self._is_vrm():
            delta = e.globalPosition().toPoint() - self._orbit_press_cursor
            if delta.manhattanLength() <= 4:
                # Still a click, not an orbit: keep the poke armed.
                return
            self._orbit_pending = False
            self._orbiting = True
            # The press stopped being a click; never also fire the poke, and
            # do not let this move be classified as a Live2D drag.
            self._touch.cancel()
            self._touch_pat_timer.stop()
        else:
            # Feature 13 Stage A: hover cursor over zones + still-hold tracking.
            # Inert when the feature is disabled or in sprite mode; the ordinary
            # drag/pan/eye-tracking flow below is completely untouched.
            self._touch_move(e)
        if e.buttons() & Qt.LeftButton:
            if self._orbiting and self._is_vrm():
                delta = e.globalPosition().toPoint() - self._orbit_press_cursor
                self.set_vrm_view(
                    self._orbit_start_view.orbited(delta.x(), delta.y()),
                    persist=False,
                    coalesce=True,
                )
                self._moved = True
                return
            if self._panning and self._is_vrm():
                # Shift-drag pans the model with the cursor (Step 16c).  The
                # conversion lives in VrmView so it is unit-tested.
                delta = e.globalPosition().toPoint() - self._pan_press_cursor
                self.set_vrm_view(
                    self._orbit_start_view.panned_screen(
                        delta.x(),
                        delta.y(),
                        float(self._face_height_px),
                        self._vrm_view_fov,
                    ),
                    persist=False,
                    coalesce=True,
                )
                self._moved = True
                return
            if self._resize_edge is not None:
                # Free-form resize: the margin drag sets the size directly.
                delta = e.globalPosition().toPoint() - self._press_pos
                if self._resize_edge == "right":
                    self._resize_to(self._resize_start_size + delta.x())
                else:
                    self._resize_to(self._resize_start_size - delta.x())
                self._moved = True
                return
            if self._panning and self._use_live2d:
                # Alt/Shift drag → move the MODEL FRAME (the model follows the
                # cursor exactly: the conversion uses the runtime's measured
                # pixels-per-model-unit, not a guessed constant).
                delta = e.globalPosition().toPoint() - self._pan_press_cursor
                frame = self._frame
                if frame is None:
                    frame = self.face.visible_frame(float(self._face_size),
                                              float(self._face_height_px))
                if frame is not None:
                    pu = self.face.px_per_unit() or 1.0
                    # dragging right moves the model right → the visible
                    # region moves LEFT in model space (and down → up in
                    # model space, since model y points up)
                    new_frame = frame.moved(-delta.x() / pu, delta.y() / pu)
                    self._apply_frame(new_frame)
                self._moved = True
            else:
                delta = e.globalPosition().toPoint() - self._press_pos
                self._moved = self._moved or delta.manhattanLength() > 5
                self.move(self._origin + delta)
            # Feed cursor to Live2D eye tracking.  During a drag/orbit/resize
            # the cursor is not hovering; skip the (probe-triggering) feed.
            if self._use_live2d and not self._panning:
                local = e.position()
                face = self._face_widget()
                self.face.feed_cursor(local.x() - face.x(),
                                      local.y() - face.y())
        elif e.buttons() == Qt.NoButton:
            # Feature 15: the margin next to the model square is a resize
            # handle - show the resize cursor when the pointer is on it.
            if self._resize_edge is None:
                edge = self._resize_edge_at(e)
                if edge is not None:
                    self.setCursor(Qt.SizeHorCursor)
                elif self._touch_hover_zone is None:
                    self.setCursor(Qt.ArrowCursor)

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        setter = getattr(self.face, "set_probe_suppressed", None)
        if callable(setter):
            setter(False)
        self._orbit_pending = False
        if self._orbiting:
            self._orbiting = False
            self._panning = False
            self.save_position()
            return
        # Feature 15: end a free-form resize.
        if self._resize_edge is not None:
            self._resize_edge = None
            self.setCursor(Qt.ArrowCursor)
            self.save_position()
            return
        # Feature 13 Stage A: dispatch classified outcomes BEFORE the quick
        # click. poke/pat are ours; talk falls through to the original
        # face-square + hit-test logic unchanged.
        if self._touch_release(e):
            return
        self._panning = False
        if self._moved:
            # Persist position immediately so a hard kill doesn't lose it
            self.save_position()
            return
        # Only trigger voice turn when clicking the face sprite, not the bubble area
        local_y = e.position().toPoint().y()
        local_x = e.position().toPoint().x()
        face_top = self._face_top
        face_bot = self._face_top + self._face_height_px
        if face_top <= local_y <= face_bot:
            # Live2D hit test (checks transparent areas)
            if self._use_live2d:
                face = self._face_widget()
                lx = local_x - face.x()
                ly = local_y - face.y()
                if self.face.hit_test(lx, ly):
                    self.on_click()
            else:
                self.on_click()

    def mouseDoubleClickEvent(self, e):
        mods = e.modifiers()
        if (
            e.button() == Qt.LeftButton
            and self._is_vrm()
            and (mods & (Qt.AltModifier | Qt.ShiftModifier))
        ):
            self.reset_vrm_view()
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def wheelEvent(self, e: QWheelEvent) -> None:
        """Ctrl+wheel → resize face.  Alt+wheel → zoom model."""
        delta_y = e.angleDelta().y()
        if delta_y == 0:
            return
        mods = e.modifiers()
        step = 1 if delta_y > 0 else -1

        if self._is_vrm() and not (mods & Qt.ControlModifier):
            # VRM: wheel zooms toward the point under the cursor (Step 16c).
            # The page owns the bone projection and sends the resulting view
            # back, so the app just persists it.
            face = self._face_widget()
            local = e.position()
            fx = local.x() - face.x()
            fy = local.y() - face.y()
            zoom_at = getattr(self.face, "zoom_at", None)
            if callable(zoom_at):
                try:
                    zoom_at(fx, fy, step)
                except (AttributeError, TypeError):
                    self.set_vrm_view(self._vrm_view.zoomed(step))
            else:
                self.set_vrm_view(self._vrm_view.zoomed(step))
            e.accept()
            return

        if mods & Qt.ControlModifier:
            # Resize the face square CONTINUOUSLY (2% per notch - no 5%
            # quantisation, any pixel size inside the limits).  The model's
            # frame is kept, so the same part of the model stays visible and
            # simply gets more pixels.
            new_size = int(round(self.face_size * (1.0 + step * 0.02)))
            new_size = max(self.face_size_min, min(self.face_size_max, new_size))
            if new_size != self.face_size:
                self.face_size = new_size
                self._apply_layout()
                self._save_state_debounced()
            e.accept()

        elif mods & Qt.AltModifier:
            # Zoom the model: the FRAME grows/shrinks about its centre.
            if self._use_live2d:
                frame = self._frame
                if frame is None:
                    frame = self.face.visible_frame(float(self._face_size),
                                              float(self._face_height_px))
                if frame is not None:
                    factor = 1.05 if step > 0 else 1.0 / 1.05
                    self._apply_frame(frame.zoomed(factor))
            e.accept()

        else:
            e.ignore()

    # ── Feature 15: the model frame ─────────────────────────────────────────

    def _init_frame(self) -> None:
        """Adopt the configured model frame (or derive it from the legacy
        scale/offset the first time) and make the square show it."""
        if not self._use_live2d or self.face is None:
            return
        if self._frame is not None:
            # already known - just make sure the square shows it
            self.face.apply_frame(self._frame, float(self._face_size),
                                    float(self._face_height_px))
            return
        frame = Frame.from_dict(_CFG_LIVE2D.get("frame"))
        if frame is None:
            # First run (or a config without a frame): read the frame the
            # runtime is currently showing, then persist it as the new truth.
            frame = self.face.visible_frame(float(self._face_size),
                                              float(self._face_height_px))
            if frame is None:
                # The GL canvas has not rendered yet -> the runtime cannot be
                # measured.  Try again shortly (see _schedule_frame_retry).
                self._schedule_frame_retry()
                return
            self._frame = frame
            self._save_frame_debounced()
            if _BODY_LOG:
                logger.info("[frame] derived from legacy framing: %s",
                            frame.as_dict())
            return
        self._frame = frame
        self.face.apply_frame(frame, float(self._face_size),
                                float(self._face_height_px))
        self._sync_model_from_frame()

    def _schedule_frame_retry(self, attempt: int = 0) -> None:
        """Retry the frame measurement until the runtime can be read (the GL
        canvas needs one rendered frame before its pixel size is known)."""
        if attempt > 20 or self._frame is not None:
            return

        def _retry():
            if self._frame is not None:
                return
            self._init_frame()
            if self._frame is None:
                self._schedule_frame_retry(attempt + 1)

        QTimer.singleShot(400, _retry)

    def _sync_model_from_frame(self) -> None:
        """Keep the legacy scale/offset values in sync with the frame (they
        are still what the widget's SetScale/SetOffset need)."""
        if self.face is None:
            return
        self._model_scale = float(self.face.get_model_scale())
        self._model_offset_x, self._model_offset_y = \
            self.face.get_model_offset()

    def _apply_frame(self, frame: Frame, save: bool = True) -> None:
        """Make the face square show `frame` and remember it."""
        if frame is None or self.face is None or not self._use_live2d:
            return
        if self.face.apply_frame(frame, float(self._face_size),
                                float(self._face_height_px)):
            self._frame = frame
            self._sync_model_from_frame()
            if save:
                self._save_frame_debounced()

    def _save_frame_debounced(self) -> None:
        """Persist the frame into config/avatar.json (debounced)."""
        if self._frame is None:
            return
        timer = getattr(self, "_frame_save_timer", None)
        if timer is None:
            timer = QTimer(self, singleShot=True, interval=800,
                           timeout=self._save_frame_now)
            self._frame_save_timer = timer
        timer.start()

    def _save_frame_now(self) -> None:
        """Write the frame into config/avatar.json, keeping every other key."""
        if self._frame is None:
            return
        try:
            raw = load_avatar_config(CONFIG_DIR)
            live2d = raw.get("live2d")
            if not isinstance(live2d, dict):
                live2d = {}
            live2d["frame"] = self._frame.as_dict()
            # NOTE: the legacy scale/offset are deliberately NOT overwritten -
            # they stay the "default framing" that "Reset model frame" restores.
            raw["live2d"] = live2d
            write_avatar_config(CONFIG_DIR, raw)
            if _BODY_LOG:
                logger.info("[frame] saved: %s", self._frame.as_dict())
        except Exception as e:
            logger.warning("could not save the model frame: %s", e)

    def _open_frame_editor(self) -> None:
        """Right-click menu: open the model-frame editor (the preview tool)."""
        import subprocess
        tool = ROOT / "tools" / "live2d_preview.py"
        try:
            subprocess.Popen([sys.executable, str(tool)])
        except Exception as e:
            logger.warning("could not start the frame editor: %s", e)

    # ── Feature 13 Stage A: touch-reaction plumbing ──────────────────────────

    def _touch_framing(self, cfg):
        """Face square + model frame together (exact, no calibration)."""
        frame = self._frame
        if frame is None and self._use_live2d and self.face is not None:
            frame = self.face.visible_frame(float(self._face_size),
                                              float(self._face_height_px))
        if frame is None:
            return None
        return Framing(frame=frame,
                        width_px=float(self._face_size),
                        height_px=float(self._face_height_px))

    def _touch_face_pos(self, e):
        """Event position in face-widget-local px (or None if no face)."""
        if self.face is None:
            return None, None
        local = e.position()
        face = self._face_widget()
        return (local.x() - face.x(), local.y() - face.y())

    def _touch_usable(self) -> bool:
        cfg = get_touch_config()
        return bool(cfg.enabled and self._use_live2d)

    def _touch_zone_at(self, fx: float, fy: float, cfg) -> Optional[str]:
        """Zone from the renderer: VRM raycast or Live2D frame-relative boxes."""
        if self._is_vrm():
            zone_at = getattr(self.face, "touch_zone_at", None)
            if callable(zone_at):
                return zone_at(fx, fy)
            return None
        f = self._touch_framing(cfg)
        if f is None:
            return None
        return touch_find_zone(fx, fy, cfg, f)

    def _touch_arm(self, e, ctrl: bool) -> None:
        if not self._touch_usable():
            return
        cfg = get_touch_config()
        fx, fy = self._touch_face_pos(e)
        if fx is None:
            return
        if not self._is_vrm() and self._touch_framing(cfg) is None:
            return
        zone = self._touch_zone_at(fx, fy, cfg)
        self._touch.press(cfg, fx, fy, time.monotonic(), zone, ctrl)
        if self._touch.armed and zone == "head" and not ctrl:
            self._touch_pat_timer.start()
        if _BODY_LOG:
            logger.info("[touch] press armed zone=%s ctrl=%s at (%.0f, %.0f)",
                        zone, ctrl, fx, fy)

    def _touch_move(self, e) -> None:
        if not self._touch_usable():
            return
        cfg = get_touch_config()
        fx, fy = self._touch_face_pos(e)
        if fx is None:
            return
        if not self._is_vrm() and self._touch_framing(cfg) is None:
            return
        if e.buttons() == Qt.NoButton:
            # Hover cursor: open hand over the head zone, arrow elsewhere.
            zone = self._touch_zone_at(fx, fy, cfg)
            if zone != self._touch_hover_zone:
                self._touch_hover_zone = zone
                self.setCursor(
                    Qt.OpenHandCursor if zone == "head" else Qt.ArrowCursor)
            return
        if not self._touch.armed:
            return
        oc = self._touch.move(cfg, fx, fy, time.monotonic())
        if oc is None:
            return
        if oc.kind == "drag":
            # Past cancel_px: hand the press back to the ordinary window drag
            # (that flow is already producing the moves) and stop the timer.
            self._moved = True
            self._touch_pat_timer.stop()
            if _BODY_LOG:
                logger.info("[touch] press became a normal window drag "
                            "(moved > %.0f px)", cfg.cancel_px)
        elif oc.kind == "pat_end":
            # A fired pat cut short by movement: credit the hold, not a drag.
            self._touch_pat_timer.stop()
            self._on_touch_outcome(oc)

    def _touch_release(self, e) -> bool:
        cfg = get_touch_config()
        if not (cfg.enabled and self._use_live2d):
            return False
        fx, fy = self._touch_face_pos(e)
        oc = self._touch.release(cfg, fx, fy, time.monotonic())
        self._touch_pat_timer.stop()
        if oc is None:
            return False                      # not armed: original path runs
        if oc.kind in ("talk", "drag"):
            # talk → the original click-to-talk logic runs as ever; drag →
            # _moved is already True so the transform/save path runs as ever.
            return False
        self._on_touch_outcome(oc)
        return True

    def _touch_poll(self) -> None:
        """Timer tick: fire a pat when hold_seconds elapsed without movement."""
        cfg = get_touch_config()
        oc = self._touch.poll(cfg, time.monotonic())
        if oc is not None:
            self._touch_pat_timer.stop()
            self._on_touch_outcome(oc)

    def _on_touch_outcome(self, oc: TouchOutcome) -> None:
        """Feature 13 Stage B: gate → escalate → react to a classified touch.

        Gates (touch_reactions.gate): DND disables the feature entirely; the
        mic recording state ignores every touch; while she is SPEAKING only a
        small startle may fire — never a reaction that touches her audio
        (speaker.stop() is never called from here).
        """
        companion = _companion_ref
        dnd = bool(getattr(companion.config, "proactive_dnd", False)) \
            if companion is not None else False
        speaking = bool(companion.speaker.is_playing()) \
            if companion is not None else False
        cfg = get_touch_config()
        now = time.monotonic()

        if oc.kind == "pat_end":
            # A long hold finished (she already reacted at its boundary):
            # credit only the portion past the fired amount.
            extra = max(0.0, oc.duration - self._touch_pat_fired_s)
            self._touch_sm.process(now, "pat_end", duration=extra,
                                   cfg=get_escalation())
            if _BODY_LOG:
                logger.info("[touch] pat held %.2f s (credited +%.2f)",
                            oc.duration, extra)
            return

        verdict = touch_gate(oc.kind, speaking, self._listening, dnd)
        if _BODY_LOG:
            logger.info("[touch] %s(%s) speaking=%s listening=%s dnd=%s -> %s",
                        oc.kind, oc.zone, speaking, self._listening, dnd, verdict)
        if verdict == "ignore":
            return
        if self.behavior_state is not None:
            self.behavior_state.interact()          # Phase 2b contact impulse

        duration = cfg.hold_seconds if oc.kind == "pat" else 0.0
        reaction = self._touch_sm.process(
            now, oc.kind, duration=duration,
            state=self.behavior_state, cfg=get_escalation())
        if oc.kind == "pat":
            self._touch_pat_fired_s = duration      # release credits the rest
        if reaction is None:
            return
        if verdict == "startle_only":
            reaction = touch_startle_only(reaction)

        reaction = touch_resolve(
            reaction, _touch_available_actions())

        if _BODY_LOG:
            logger.info("[touch] %s on %s -> reaction=%s gesture=%s "
                        "actions=%s val%+.2f aro%+.2f",
                        oc.kind, oc.zone, reaction.name, reaction.gesture,
                        reaction.actions, reaction.valence, reaction.arousal)

        b = self.behavior_state
        if b is not None:
            # Small impulses (same pattern set_preview_axes establishes).
            b.valence = max(-1.0, min(1.0, b.valence + reaction.valence))
            b.arousal = max(0.0, min(1.0, b.arousal + reaction.arousal))
        if reaction.actions:
            self._fire_touch_action_keys(reaction.actions)
        if reaction.gesture and self._use_live2d:
            self.face.play_touch_gesture(reaction.gesture)
        if verdict == "full":
            # Stage C: only a fully-gated (not speaking, not recording,
            # not DND) touch may ever produce a spoken line.
            self._maybe_speak_touch(reaction)

    def _maybe_speak_touch(self, reaction) -> None:
        """Feature 13 Stage C: a voiced touch reaction.

        Routed through ``Speaker.say()`` (whose TTSCache LRU keeps repeat
        lines cheap).  Rates are limited by ``VoiceGate`` (min 10 s between
        spoken reactions, hourly cap).  ``touch_llm_reaction`` is explicitly
        a NO-LLM feature: the pools are the only source, and even if the key
        is flipped on, no LLM call is made in this build.
        """
        companion = _companion_ref
        if companion is None or getattr(companion, "speaker", None) is None:
            return
        spoken = get_touch_spoken()
        if not spoken.enabled:
            return
        now = time.monotonic()
        if not self._touch_voice.allow(now, spoken):
            if _BODY_LOG:
                logger.info("[touch] voice rate-limited (10 s interval / "
                            "hourly cap) — silent %s", reaction.name)
            return
        closeness = _closeness_baseline()
        tier_name = touch_spoken_tier(closeness, spoken.warm_at, spoken.close_at)
        line = touch_pick_line(spoken, reaction.name, tier_name, random)
        if line is None:
            return
        mood = dict(spoken.moods).get(reaction.name, "idle")
        self._touch_voice.record(now)
        if _BODY_LOG:
            logger.info("[touch] speaks %s (tier %s, mood %s): %r",
                        reaction.name, tier_name, mood, line)
        try:
            companion.speaker.say(line, mood=mood)
        except Exception as e:
            logger.warning("[touch] spoken reaction failed: %s", e)

    def _fire_touch_action_keys(self, keys) -> None:
        """Push touch reaction body actions through the same tag pipeline the
        test menu uses (on_body → live2d apply).  Unknown/disabled keys are
        dropped silently — the reaction degrades gracefully."""
        if not (self._use_live2d and _BODY_CONTROL):
            return
        try:
            from body_tags import Tag
            available = set(body_actions().enabled_capped_actions().keys())
        except Exception:
            available = set()
        tags = []
        for key in keys:
            kind, _, name = key.partition(":")
            if available and key not in available:
                continue
            tags.append(Tag(kind=kind, name=name, raw=f"[touch:{key}]"))
        if tags:
            # (gen, "", tags): bubble untouched, tags only reach the model.
            self.on_body((None, "", tags))

    def _set_drag_physics_enabled(self, on: bool) -> None:
        """Feature 14: runtime switch for the drag-physics inertia overlay."""
        self._drag_physics_on = bool(on)
        if self._use_live2d and self.face is not None:
            setter = getattr(self.face, "set_drag_physics_enabled", None)
            if setter is not None:
                setter(self._drag_physics_on)
        if _BODY_LOG:
            logger.info("[physics] drag physics %s",
                        "enabled" if self._drag_physics_on else "disabled")

    def _toggle_touch_debug(self) -> None:
        """Right-click menu: show/hide the touch-zone debug overlay."""
        self._touch_debug = not self._touch_debug
        if self.face is None:
            return
        if self._touch_overlay is None:
            self._touch_overlay = TouchZoneOverlay(self, self._face_widget())
            self._touch_overlay.setGeometry(0, 0, self._face_size, self._face_height_px)
            self._touch_overlay.raise_()
        self._touch_overlay.setVisible(self._touch_debug)

    # ── Context menu (right-click) ────────────────────────────────────────────

    def open_control_panel(self):
        """Open the Step 18a control panel (installed by main())."""
        opener = self._control_panel_opener
        if callable(opener):
            opener()

    def _show_context_menu(self, global_pos: QPoint):
        menu = QMenu(self)
        menu.addAction("Control panel…", self.open_control_panel)
        menu.addSeparator()
        menu.setStyleSheet(
            "QMenu { background: #1e1740; color: #f2eaff; border: 1px solid #4a3f8a; "
            "border-radius: 8px; padding: 4px; font-size: 14px; }"
            "QMenu::item:selected { background: #3a2f7a; }"
        )
        menu.addAction("🎤 Talk", self.on_click)
        if _TEXT_INPUT_CFG and _TEXT_INPUT_CFG.enabled:
            menu.addAction(_TEXT_INPUT_CFG.menu_label, self.prompt_text_input)
        menu.addSeparator()

        # ── Scene1 gag animation ──────────────────────────────────────────────
        if self._use_live2d and "scene1" in self.face.motion_names():
            loops = int(_CFG_LIVE2D.get("scene1_loops", 1))
            if self.face.motion_is_playing():
                menu.addAction("⏹  Stop animation", self.face.stop_motion)
            else:
                menu.addAction("✨ Play Scene1", lambda: self.face.play_motion("scene1", loops))
            menu.addSeparator()

        # ── Test body action (fire any enabled fx/look/gesture/wink directly) ──
        if (self._use_live2d and _BODY_CONTROL
                and hasattr(self.face, "apply_body_actions")):
            test_menu = menu.addMenu("🎭 Test body action")
            ba = body_actions()
            for key, cfg in ba.enabled_capped_actions().items():
                act = test_menu.addAction(self._body_action_label(key, cfg))
                act.triggered.connect(
                    lambda _, k=key, c=cfg: self._fire_body_action(k, c))
            if not test_menu.actions():
                test_menu.addAction("(no enabled actions)")
                test_menu.setEnabled(False)
            menu.addSeparator()

        # ── Face size submenu ─────────────────────────────────────────────────
        size_menu = menu.addMenu("📐 Face size")
        for label, val in [("Small (250)", 250), ("Medium (400)", 400),
                            ("Large (600)", 600), ("Huge (800)", 800)]:
            act = size_menu.addAction(label)
            act.triggered.connect(lambda _, v=val: self._set_face_size(v))
        size_menu.addSeparator()
        size_menu.addAction("✏️  Set size…", self._ask_face_size)
        if self._use_live2d:
            size_menu.addAction("↩  Reset framing", self._reset_framing)
            # Feature 15: the frame editor (window size + model frame).
            size_menu.addAction("🖼  Model frame…", self._open_frame_editor)
            size_menu.addAction("↩  Reset model frame", self._reset_frame)

        vol_menu = menu.addMenu("🔊 Volume")
        for label, val in [("25%", 0.25), ("50%", 0.5), ("75%", 0.75), ("100%", 1.0)]:
            act = vol_menu.addAction(label)
            act.triggered.connect(lambda _, v=val: _companion_ref.speaker.set_volume(v))

        spd_menu = menu.addMenu("⏩ Speed")
        for label, val in [("Slow (0.75×)", 0.75), ("Normal (1.0×)", 1.0), ("Fast (1.5×)", 1.5)]:
            act = spd_menu.addAction(label)
            act.triggered.connect(lambda _, v=val: _companion_ref.speaker.set_speed(v))

        # ── Phase 2e: behavior director on/off + liveliness presets ────────────
        if self._use_live2d:
            bd_act = menu.addAction("Behavior director: on/off")
            bd_act.setCheckable(True)
            bd_act.setChecked(self._behavior_director_user)
            bd_act.toggled.connect(self.set_behavior_director_enabled)

            liv_menu = menu.addMenu(f"⏲  Liveliness  ({self._liveliness:.2f})")
            presets = [("Still (0.00)", 0.0), ("Calm (0.40)", 0.4),
                       ("Normal (0.70)", 0.7), ("Lively (1.00)", 1.0)]
            group = QActionGroup(self)
            group.setExclusive(True)
            for label, val in presets:
                act = liv_menu.addAction(label)
                act.setCheckable(True)
                act.setChecked(abs(self._liveliness - val) < 0.001)
                act.triggered.connect(lambda _, v=val: self.set_liveliness(v))
                group.addAction(act)

            menu.addSeparator()
            zone_dbg = menu.addAction("🐾 Show touch zones (debug)")
            zone_dbg.setCheckable(True)
            zone_dbg.setChecked(self._touch_debug)
            zone_dbg.toggled.connect(self._toggle_touch_debug)

            # Feature 14: drag physics (inertia on the model's physics rig)
            dp_act = menu.addAction("🧣 Drag physics: on/off")
            dp_act.setCheckable(True)
            dp_act.setChecked(self._drag_physics_on)
            dp_act.toggled.connect(self._set_drag_physics_enabled)

        menu.addSeparator()
        menu.addAction("🔄 Reload personality", self._do_reload)
        menu.addAction("📊 Stats", self._do_stats)
        menu.addSeparator()
        menu.addAction("❌ Quit", QApplication.quit)

        menu.exec(global_pos)

    @staticmethod
    def _body_action_label(key: str, cfg: dict) -> str:
        """Human label for a body action menu entry (e.g. "fx:blush" → "Blush")."""
        kind, _, name = key.partition(":")
        icons = {"fx": "💢", "look": "👀", "gesture": "🤲", "wink": "😉"}
        icon = icons.get(kind, "•")
        pretty = name.replace("_", " ").capitalize()
        if kind == "wink" and name not in ("left", "right"):
            side = cfg.get("side", "")
            pretty = f"Wink ({side})" if side else "Wink"
        return f"{icon} {pretty}"

    def _fire_body_action(self, key: str, cfg: dict) -> None:
        """Fire a single body action directly (test menu) — no LLM needed.

        Builds a one-shot action list from ``cfg`` (already shaped by
        enabled_capped_actions) and pushes it through the same path the tags use.
        """
        if not (self._use_live2d and self.face.is_body_enabled()):
            return
        tags = []
        if cfg.get("kind") in ("fx", "look", "gesture"):
            from body_tags import Tag
            tags = [Tag(kind=cfg["kind"], name=cfg["name"], raw=f"[{key}]")]
        elif cfg.get("kind") == "wink":
            from body_tags import Tag
            side = cfg.get("side") or body_actions().wink_default_side()
            tags = [Tag(kind="wink", name=side, raw=f"[wink:{side}]")]
        if tags:
            if _BODY_LOG:
                logger.info("[body] test-menu firing: %s -> %s", key, tags)
            # on_body expects a (gen, text, tags) payload; text is empty so the
            # bubble is untouched and only the tags reach the model.
            self.on_body((None, "", tags))

    def _set_face_size(self, new_size: int) -> None:
        new_size = max(self.face_size_min, min(self.face_size_max, new_size))
        if new_size != self.face_size:
            self.face_size = new_size
            self._apply_layout()
            self._save_state_debounced()

    def _ask_face_size(self) -> None:
        """Type an exact face-square size (px)."""
        num, ok = QInputDialog.getInt(
            self, "Pet size", "Face square size (px):", int(self.face_size),
            int(self.face_size_min), int(self.face_size_max))
        if ok:
            self._resize_to(num)

    def _reset_framing(self) -> None:
        """Reset the framing.  Feature 15: the display is driven by the model
        FRAME, so the legacy scale/offset are reset first and the frame is
        re-derived from them."""
        self._model_scale    = float(_CFG_LIVE2D.get("scale",    2.2))
        self._model_offset_x = float(_CFG_LIVE2D.get("offset_x", 0.0))
        self._model_offset_y = float(_CFG_LIVE2D.get("offset_y", 0.35))
        if self._use_live2d and self.face is not None:
            self.face.set_model_scale(self._model_scale)
            self.face.set_model_offset(self._model_offset_x,
                                       self._model_offset_y)
        self._reset_frame()
        self._save_state_debounced()

    def _reset_frame(self) -> None:
        """Feature 15: reset the model frame to the configured default
        framing (the legacy scale/offset in the avatar config)."""
        if not (self._use_live2d and self.face is not None):
            return
        self.face.set_model_scale(float(_CFG_LIVE2D.get("scale", 2.2)))
        self.face.set_model_offset(float(_CFG_LIVE2D.get("offset_x", 0.0)),
                                   float(_CFG_LIVE2D.get("offset_y", 0.35)))
        frame = self.face.visible_frame(float(self._face_size),
                                              float(self._face_height_px))
        if frame is not None:
            self._frame = frame
            self._sync_model_from_frame()
            self._save_frame_debounced()
            if _BODY_LOG:
                logger.info("[frame] reset to defaults: %s", frame.as_dict())

    def _do_reload(self):
        try:
            _companion_ref.config.reload()
            _companion_ref.apply_config()   # Part 3-B: push new values into model+speaker
            # Feature 3: pick up edits to config/emotions.yaml or
            # config/vrm_moods.json without a restart.
            if getattr(self, "_use_live2d", False) and getattr(self, "face", None) is not None:
                self.face.reload_emotions()
                self._live2d_moods = set(self.face.known_moods())
            # Reload body_actions.json too: drop the cached table, re-expand
            # exp3 refs, rebuild the BODY prompt from the current capabilities,
            # and let the next reply's parser use the new action set.
            caps = None
            face = getattr(self, "face", None)
            caps_getter = getattr(face, "capabilities", None)
            if callable(caps_getter):
                try:
                    caps = caps_getter()
                except Exception as e:
                    logger.warning("[body] capability refresh failed: %s", e)
            _companion_ref.reload_body_actions(caps)
            self.on_status("Personality reloaded!", False)
        except Exception as e:
            self.on_status(f"Reload failed: {e}", False)

    def _do_stats(self):
        c = _companion_ref
        score = c.memory.closeness_score()
        tier = c.memory.tier_name()
        tokens = c.model.get_token_stats()
        lines = [
            f"Closeness: {score} pts  ({tier})",
            f"Facts: {len(c.memory.get_facts())}",
            f"History: {len(c.history)} messages",
            f"Tokens: {tokens['prompt']} prompt / {tokens['completion']} completion",
            f"Backend: {'Gemini' if getattr(c.config, 'llm_provider', 'gemini') == 'gemini' else 'Ollama'} / {c.model.model_name}",
        ]
        report = getattr(c, "last_prompt_report", None)
        if report is not None:
            lines.append("")
            lines.extend(report.summary_lines())
        else:
            lines.append("Prompt: no turn measured yet")
        # Phase 4b: body-control statistics summary.
        if _BODY_CONTROL and _FACE_RENDERER == "live2d":
            s = _BODY_STATS.summary()
            lat = s["tag_to_audio_latency_ms"]
            body_lines = [
                "",
                f"Body tags: {s['replies_with_tags']} replies / {s['total_tags']} tags",
                f"  by kind: {s['tags_by_kind']}",
                f"  unknown dropped: {s['unknown_dropped']}  cap dropped: {s['cap_dropped']}",
                f"  tag->audio latency(ms): last={lat['last']:.0f} avg={lat['avg']:.0f} "
                f"min={lat['min']:.0f} max={lat['max']:.0f} (n={lat['samples']})",
            ]
            lines.extend(body_lines)
        QMessageBox.information(self, "Stats", "\n".join(lines))


# ── Module-level companion ref (needed by right-click menu lambdas) ───────────
_companion_ref: PetCompanion = None  # set in main()


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    global ART_DIR, _companion_ref

    # First-run: prompt for missing API keys / write .env (before anything loads
    # the SDKs, which read these from the environment).
    ensure_env_keys(ROOT)

    # MUST be called before QApplication to get alpha buffer on the GL surface
    configure_opengl_format()

    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)

    # Bounded, idempotent shutdown.  Resources register as they are created;
    # the coordinator runs them in LIFO order and atexit is a fallback for
    # startup exceptions.  The real post-exec cleanup happens after app.exec()
    # returns below, while the QApplication object is still alive.
    shutdown = ShutdownCoordinator(log=logger)
    atexit.register(shutdown.shutdown)
    shutdown.add(
        "tqdm_monitor",
        lambda timeout: stop_tqdm_monitor(timeout=timeout, log=logger),
        0.3,
    )
    if _KEYBOARD_AVAILABLE:
        prepare_keyboard(keyboard, log=logger)

    print("Loading Whisper, voice, and model (this may take a few seconds)…")
    config = Config(
        config_dir=Path(args.config_dir) if args.config_dir else None,
        state_dir=Path(args.state_dir) if args.state_dir else ROOT / "state",
    )
    # Phase 2: runtime state lives in state/, not config/.  Keep the module-level
    # paths aligned with the selected state directory for Pet and thread storage.
    global STATE_FILE, RELATIONSHIP_FILE, _THREADS_STATE_PATH
    STATE_FILE = config.state_dir / "pet_state.json"
    RELATIONSHIP_FILE = config.state_dir / "relationship.json"
    _THREADS_STATE_PATH = config.state_dir / "threads_state.json"
    bus = Bus()
    companion = PetCompanion(config, bus)
    _companion_ref = companion

    def _stop_companion(timeout: float) -> bool:
        ok = True
        monitor = getattr(companion, "interrupt_monitor", None)
        if monitor is not None:
            try:
                stop_fn = monitor.stop
                try:
                    result = stop_fn(timeout=timeout)
                except TypeError:
                    result = stop_fn()
                if result is False:
                    ok = False
            except Exception:
                logger.warning("[shutdown] interrupt monitor stop failed", exc_info=True)
                ok = False
        # Speaker.shutdown joins two threads with this per-thread timeout.
        speaker_timeout = max(0.05, float(timeout) * 0.5)
        try:
            companion.shutdown(timeout=speaker_timeout)
        except Exception:
            logger.warning("[shutdown] companion shutdown failed", exc_info=True)
            ok = False
        return ok

    shutdown.add("companion", _stop_companion, 1.0)

    # ── Restore persisted audio state (volume / mute) ─────────────────────────
    _restore_muted = False
    _saved = pet._read_pet_state()
    try:
        if "volume" in _saved:
            companion.speaker.set_volume(float(_saved["volume"]))
        _restore_muted = bool(_saved.get("muted"))
    except (TypeError, ValueError) as e:
        logging.getLogger(__name__).warning(f"Could not restore audio state: {e}")

    name = re.sub(r"\W+", "_", config.persona["name"].lower())
    # item 6: anchor to ROOT, not CWD
    ART_DIR = Path(args.art) if args.art else ROOT / "characters" / name
    _ui_art.configure(art_dir=ART_DIR)

    pet = Pet(on_click=companion.start_turn)
    # Route degraded-feature notices from the conversation layer to the
    # bubble/panel instead of a console that pythonw users never see.
    companion._notify_user = pet._notify_user
    try:
        companion.memory.set_notice_callback(pet._notify_user)
    except Exception:
        logger.debug("Could not reroute memory notices", exc_info=True)
    try:
        if getattr(companion, "vector_store", None) is not None:
            companion.vector_store.on_error = pet._notify_user
    except Exception:
        logger.debug("Could not reroute vector-store notices", exc_info=True)
    caps_getter = getattr(pet.face, "capabilities", None)
    if callable(caps_getter):
        companion._renderer_caps_getter = caps_getter
        companion._renderer_caps = caps_getter()

    # Phase 3b: give the companion read-only access to Pet's immutable per-tick
    # behavior snapshot (never the live BehaviorState).  Ordered after Pet is
    # built so pet._state_snapshot exists; reads happen on the worker thread.
    companion._state_getter = lambda: getattr(pet, "_state_snapshot", None)

    # Part 3-D: start wake-word thread if enabled
    wake_thread = None
    if companion.wake_detector is not None:
        wake_thread = WakeWordThread(companion)
        wake_thread.start()
        shutdown.add(
            "wake_word",
            lambda timeout: wake_thread.stop(timeout=timeout),
            0.6,
        )

    # Wire all signals → GUI slots
    bus.start.connect(pet.on_start)
    bus.text.connect(pet.on_text)
    bus.mood.connect(pet.on_mood)
    bus.end.connect(pet.on_end)
    bus.status.connect(pet.on_status)
    bus.vision.connect(pet.on_vision_flash)
    bus.voice_issue.connect(pet.on_voice_issue)
    bus.notice.connect(pet.on_notice)
    # Step 16g: if the voice id is missing/invalid, show the setup hint once
    # (the Speaker refuses to call the API per sentence).
    try:
        companion.speaker.announce_voice_setup()
    except Exception as e:
        logging.getLogger(__name__).debug("voice setup notice skipped: %s", e)
    bus.typing.connect(pet.on_typing)
    bus.proact.connect(pet.on_proactive)
    bus.listening.connect(pet.on_listening)
    # Feature 8B: the text-input hotkey fires on the keyboard thread — the bus
    # marshals it into the GUI thread before any widget is touched.
    bus.textinput.connect(pet.prompt_text_input)

    # Body control: each sentence's clean text + inline tags travel with it in
    # the Speaker queues and are emitted when that sentence's audio actually
    # STARTS (playback thread) → bus → GUI slot.  The bubble text is revealed at
    # audio start, and the tags drive the Live2D model.  The gen check in Speaker
    # discards interrupted generations.
    companion.speaker.on_sentence_start = (
        lambda gen, text, mood, tags, envelope=None, frame_ms=None, t0=None,
        played_at=None, has_audio=True:
            bus.body.emit(
                (gen, text, tags, envelope, frame_ms, t0, played_at, has_audio)
            )
    )
    bus.body.connect(pet.on_body)

    pet.restore_position(app.primaryScreen())
    pet.show()

    # ── Proactive idle timer ──────────────────────────────────────────────────
    proactive = ProactiveTimer(companion, config.proactive_idle_minutes)
    shutdown.add(
        "proactive",
        lambda timeout: (proactive.stop(), True)[1],
        0.2,
    )

    # Reset proactive timer after each completed turn
    def _on_turn_end():
        proactive.reset()

    bus.end.connect(_on_turn_end)
    proactive.reset()  # start counting from launch

    # ── Step 18a: control panel ────────────────────────────────────────────
    # The panel is one normal window backed by a local 127.0.0.1 server.  The
    # bridge is pure Python and every live setter is supplied here, so closing
    # the window stops the server and leaves no timers behind.
    panel_state: Dict[str, object] = {"window": None}

    def _face_call(name: str, *args, **kwargs) -> None:
        face = getattr(pet, "face", None)
        fn = getattr(face, name, None) if face is not None else None
        if callable(fn):
            fn(*args, **kwargs)

    def _scheduler_limits(**changes) -> None:
        scheduler = getattr(companion, "_proactive_scheduler", None)
        if scheduler is not None:
            scheduler.set_limits(**changes)

    def _set_proactive_enabled(value) -> None:
        on = bool(value)
        companion.config.proactive_enabled = on
        if on:
            proactive.reset()
        else:
            proactive.stop()

    def _set_voice_id(value: str) -> None:
        companion.speaker.set_voice_id(value)
        if hasattr(companion.config, "voice_id"):
            companion.config.voice_id = companion.speaker.voice_id

    def _set_voice_speed(value: float) -> None:
        companion.speaker.set_speed(value)
        if hasattr(companion.config, "voice_speed"):
            companion.config.voice_speed = value

    def _set_tts_model(value: str) -> None:
        companion.speaker.set_tts_model(value)
        if hasattr(companion.config, "tts_model"):
            companion.config.tts_model = value

    def _set_audio_setting(attr: str, value, cast) -> None:
        if hasattr(companion.config, attr):
            setattr(companion.config, attr, cast(value))
        apply_audio = getattr(companion, "apply_audio_config", None)
        if callable(apply_audio):
            apply_audio()

    def _panel_callbacks() -> Dict[str, Callable]:
        return {
            "avatar.click_through": lambda v: pet.set_vrm_click_through(bool(v)),
            "avatar.click_through_margin_px": lambda v: pet.set_vrm_click_through_margin(float(v)),
            "avatar.size": lambda v: pet._set_face_size(int(v)),
            "avatar.fps": lambda v: (
                _CFG_COMMON.__setitem__("fps", int(v)),
                _face_call("set_fps", int(v)),
            ),
            "avatar.drag_physics": lambda v: pet._set_drag_physics_enabled(bool(v)),
            "avatar.idle_clips_enabled": lambda v: _face_call("set_idle_clips_enabled", bool(v)),
            "avatar.idle_clip_min_s": lambda v: _face_call("set_idle_clip_bounds", min_s=float(v)),
            "avatar.idle_clip_max_s": lambda v: _face_call("set_idle_clip_bounds", max_s=float(v)),
            "avatar.talking_gestures_enabled": lambda v: _face_call(
                "set_talking_gestures_enabled", bool(v)
            ),
            "avatar.talking_gesture_gain": lambda v: _face_call(
                "set_talking_gesture_gain", float(v)
            ),
            "avatar.turntable": lambda v: pet.set_vrm_turntable(bool(v)),
            "avatar.view_preset": lambda v: pet.focus_vrm_preset(str(v)),
            "face.lip_sync_enabled": lambda v: _face_call("set_lip_sync_enabled", bool(v)),
            "face.mouth_max": lambda v: _face_call("set_mouth_params", mouth_max=float(v)),
            "face.mouth_gain": lambda v: _face_call("set_mouth_params", mouth_gain=float(v)),
            "face.mouth_floor": lambda v: _face_call("set_mouth_params", mouth_floor=float(v)),
            "face.lip_sync_offset_ms": lambda v: _face_call(
                "set_lip_sync_offset_ms", float(v)
            ),
            "face.auto_blink": lambda v: _face_call("set_blink_enabled", bool(v)),
            "face.cursor_gaze": lambda v: _face_call("set_cursor_follow", bool(v)),
            "face.gaze_strength": lambda v: _face_call("set_gaze_strength", float(v)),
            "voice.voice_id": lambda v: _set_voice_id(str(v)),
            "voice.speed": lambda v: _set_voice_speed(float(v)),
            "voice.volume": lambda v: companion.speaker.set_volume(float(v)),
            "voice.mute": lambda v: setattr(companion.speaker, "enabled", not bool(v)),
            "voice.mic_sensitivity": lambda v: _set_audio_setting(
                "vad_threshold_multiplier", v, float
            ),
            "voice.mic_noise_floor": lambda v: _set_audio_setting(
                "vad_noise_floor", v, float
            ),
            "voice.mic_calibration_samples": lambda v: _set_audio_setting(
                "vad_calibration_samples", v, int
            ),
            "voice.wake_calibration_samples": lambda v: _set_audio_setting(
                "wake_word_calibration_samples", v, int
            ),
            "voice.barge_in_sensitivity": lambda v: _set_audio_setting(
                "barge_in_threshold_multiplier", v, float
            ),
            "voice.barge_in_noise_floor": lambda v: _set_audio_setting(
                "barge_in_noise_floor", v, float
            ),
            "voice.barge_in_calibration_samples": lambda v: _set_audio_setting(
                "barge_in_calibration_samples", v, int
            ),
            "voice.barge_in_grace_ms": lambda v: _set_audio_setting(
                "barge_in_grace_ms", v, int
            ),
            "voice.tts_model": lambda v: _set_tts_model(str(v)),
            "behaviour.liveliness": lambda v: pet.set_liveliness(float(v)),
            "behaviour.behavior_director": lambda v: pet.set_behavior_director_enabled(bool(v)),
            "behaviour.idle_enabled": lambda v: pet.set_idle_enabled(bool(v)),
            "behaviour.proactive_enabled": _set_proactive_enabled,
            "behaviour.proactive_generate": lambda v: setattr(
                companion.config, "proactive_generate", bool(v)
            ),
            "behaviour.proactive_idle_minutes": lambda v: (
                setattr(companion.config, "proactive_idle_minutes", int(v)),
                proactive.set_interval_minutes(float(v)),
            ),
            "behaviour.proactive_min_interval_minutes": lambda v: (
                setattr(companion.config, "proactive_min_interval_minutes", float(v)),
                _scheduler_limits(min_interval_minutes=float(v)),
            ),
            "behaviour.proactive_daily_cap": lambda v: (
                setattr(companion.config, "proactive_daily_cap", int(v)),
                _scheduler_limits(daily_cap=int(v)),
            ),
            "behaviour.proactive_dnd": lambda v: (
                setattr(companion.config, "proactive_dnd", bool(v)),
                _scheduler_limits(dnd=bool(v)),
            ),
            "behaviour.quiet_start_hour": lambda v: (
                setattr(companion.config, "proactive_quiet_start_hour", int(v)),
                _scheduler_limits(quiet_start_hour=int(v)),
            ),
            "behaviour.quiet_end_hour": lambda v: (
                setattr(companion.config, "proactive_quiet_end_hour", int(v)),
                _scheduler_limits(quiet_end_hour=int(v)),
            ),
            "brain.auto_extract_facts": lambda v: setattr(
                companion.config, "auto_extract_facts", bool(v)
            ),
            "brain.max_memory_facts": lambda v: setattr(
                companion.config, "max_memory_facts", int(v)
            ),
            "brain.summarize_after": lambda v: setattr(
                companion.config, "summarize_after", int(v)
            ),
            "brain.primary_provider": lambda v: _apply_llm_setting(
                companion, "llm_primary_provider", str(v)
            ),
            "brain.fallback_enabled": lambda v: _apply_llm_setting(
                companion, "llm_fallback_enabled", bool(v)
            ),
            "brain.ollama_model": lambda v: _apply_llm_setting(
                companion, "local_model", str(v).strip() or "miny:latest"
            ),
        }

    def _open_folder(path: Path) -> Dict[str, str]:
        path = Path(path)
        try:
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(str(path))  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001 - non-Windows / no shell
            logging.getLogger(__name__).info("Could not open %s: %s", path, exc)
            return {"message": f"Could not open {path}."}
        return {"message": f"Opened {path.name or path}."}

    def _current_model_dir() -> Path:
        try:
            model = load_avatar_config(CONFIG_DIR).get("model")
            if model:
                path = Path(str(model))
                path = path if path.is_absolute() else ROOT / path
                return path.parent
        except Exception:
            pass
        return ROOT / "characters"

    def _test_mouth(_payload: Dict[str, object]) -> Dict[str, str]:
        face = getattr(pet, "face", None)
        setter = getattr(face, "set_mouth_envelope", None)
        if face is None or not callable(setter):
            return {"message": "This renderer has no mouth envelope to test."}
        envelope = [0.05, 0.22, 0.55, 0.9, 0.4, 0.05, 0.7, 0.3, 0.05, 0.5, 0.15, 0.0] * 2
        try:
            face.update_art(pet.mood, True)
            note = getattr(face, "note_speech_start", None)
            if callable(note):
                note("control panel test")
            setter(envelope, 65.0)

            def _stop() -> None:
                try:
                    face.clear_mouth_envelope()
                    face.update_art(pet.mood, False)
                except Exception:
                    pass

            QTimer.singleShot(1900, _stop)
        except Exception as exc:  # noqa: BLE001
            return {"message": f"Could not test the mouth: {exc}"}
        return {"message": "Playing a mouth test."}

    def _preview_mood(payload: Dict[str, object]) -> Dict[str, str]:
        mood = str(payload.get("mood") or "").strip()
        if not mood:
            return {"message": "Choose a mood first."}
        previous = str(getattr(pet, "mood", "idle"))
        pet.on_mood(mood)

        def _restore() -> None:
            if str(getattr(pet, "mood", "")) == mood:
                pet.on_mood(previous)

        QTimer.singleShot(3200, _restore)
        return {"message": f"Previewing {mood}."}

    def _preview_expression(payload: Dict[str, object]) -> Dict[str, str]:
        expression = str(payload.get("expression") or "").strip()
        preview = getattr(pet.face, "preview_expression", None) if pet.face else None
        if not callable(preview):
            return {"message": "Expression preview needs the VRM renderer."}
        if not expression:
            return {"message": "Choose an expression first."}
        if not preview(expression):
            return {"message": f"{expression} is not available on this model."}
        return {"message": f"Previewing {expression}."}

    def _save_tag(payload: Dict[str, object]) -> Dict[str, str]:
        tag = str(payload.get("tag") or "").strip()
        expression = str(payload.get("expression") or "").strip()
        save = getattr(pet.face, "save_expression_tag", None) if pet.face else None
        if not callable(save):
            return {"message": "Tag mappings need the VRM renderer."}
        if not tag:
            return {"message": "Type a mood tag first (for example: happy)."}
        try:
            path = save(tag, expression)
        except Exception as exc:  # noqa: BLE001
            return {"message": str(exc)}
        return {"message": f"Saved {tag} -> {expression}.", "path": path}

    def _load_model_path(path: str) -> Dict[str, str]:
        source = Path(path).expanduser()
        if not source.is_file():
            return {"message": f"Model not found: {source}"}
        started = pet.load_vrm_model(source)
        return {
            "message": (
                f"Loading {source.name}…" if started else "Could not start the model load."
            )
        }

    def _panel_actions() -> Dict[str, Callable]:
        def load_model(_payload: Dict[str, object]) -> Dict[str, str]:
            path, _selected = QFileDialog.getOpenFileName(
                pet,
                "Load a VRM model",
                str(ROOT / "characters"),
                "VRM models (*.vrm);;All files (*)",
            )
            if not path:
                return {"message": "No model chosen."}
            return _load_model_path(path)

        def load_recent(payload: Dict[str, object]) -> Dict[str, str]:
            path = str(payload.get("path") or "").strip()
            if not path:
                return {"message": "Choose a recent model first."}
            return _load_model_path(path)

        def open_browser(_payload: Dict[str, object]) -> Dict[str, str]:
            window = panel_state.get("window")
            opener = getattr(window, "open_in_browser", None)
            if not callable(opener):
                return {"message": "The panel window is not open."}
            url = opener()
            return {"message": f"Opened {url} in your browser."}

        def reset_framing(_payload: Dict[str, object]) -> Dict[str, str]:
            if pet._is_vrm():
                pet.reset_vrm_view()
                return {"message": "Camera framing reset."}
            pet._reset_framing()
            return {"message": "Framing reset."}

        def test_voice(_payload: Dict[str, object]) -> Dict[str, str]:
            speaker = companion.speaker
            if not getattr(speaker, "enabled", True):
                return {"message": "Voice is muted. Unmute it first."}
            if not getattr(speaker, "voice_usable", True):
                return {"message": "Add a voice id first."}
            speaker.say("Hi! This is a voice test from the control panel.")
            return {"message": "Playing a voice test."}

        return {
            "avatar.load_model": load_model,
            "avatar.load_recent": load_recent,
            "face.preview_mood": _preview_mood,
            "face.test_mouth": _test_mouth,
            "voice.test_voice": test_voice,
            "brain.open_memory_folder": lambda _p: _open_folder(ROOT / "state"),
            "calibration.preview_expression": _preview_expression,
            "calibration.save_tag": _save_tag,
            "calibration.reset_framing": reset_framing,
            "system.open_logs": lambda _p: _open_folder(ROOT / "logs"),
            "system.open_config": lambda _p: _open_folder(ROOT / "config"),
            "system.open_data": lambda _p: _open_folder(ROOT / "state"),
            "system.open_licences": lambda _p: _open_folder(_current_model_dir()),
            "system.open_in_browser": open_browser,
        }

    def _open_control_panel() -> None:
        window = panel_state.get("window")
        if window is not None:
            try:
                window.show()
                window.raise_()
                window.activateWindow()
                return
            except RuntimeError:
                panel_state["window"] = None

        from gui.panel_bridge import PanelBridge, _default_status
        from gui.panel_window import PanelWindow

        def _expressions() -> list:
            caps = pet.face.capabilities() if pet.face is not None else None
            return list(getattr(caps, "expressions", []) or [])

        def _panel_status() -> dict:
            data = _default_status(ROOT)
            data["turn_timing"] = dict(
                getattr(companion, "last_turn_timing", {}) or {})
            status_fn = getattr(
                getattr(companion, "model", None), "provider_status", None)
            if callable(status_fn):
                try:
                    runtime = status_fn(probe=True)
                except Exception as exc:  # noqa: BLE001 - status stays usable
                    logging.getLogger(__name__).debug(
                        "[panel] provider status failed: %s", exc)
                    runtime = None
                if isinstance(runtime, dict):
                    brain = data.setdefault("brain", {})
                    brain.update(runtime)
                    primary = runtime.get("primary")
                    if runtime.get("fallback_active"):
                        brain["provider"] = "Ollama local (fallback)"
                        brain["status"] = (
                            "fail" if runtime.get("last_error") else "warn"
                        )
                    elif primary == "ollama":
                        brain["provider"] = "Ollama local"
                        ol = runtime.get("ollama") or {}
                        brain["status"] = (
                            "fail" if ol.get("status") == "fail"
                            else ("ok" if ol.get("status") == "ok" else "warn")
                        )
                    else:
                        brain["provider"] = "Gemini"
                        gm = runtime.get("gemini") or {}
                        if runtime.get("last_error"):
                            brain["status"] = "fail"
                        elif gm.get("status") in ("ok", "warn", "fail", "skip"):
                            brain["status"] = gm["status"]
                        else:
                            brain["status"] = "warn"
                    for card in data.get("cards", []):
                        if card.get("id") == "brain":
                            card["value"] = brain["provider"]
                            card["status"] = brain["status"]
            return data

        bridge = PanelBridge(
            ROOT,
            callbacks=_panel_callbacks(),
            actions=_panel_actions(),
            options_provider={"expressions": _expressions},
            status_provider=_panel_status,
        )
        window = PanelWindow(bridge, ROOT)
        panel_state["window"] = window
        window.destroyed.connect(lambda: panel_state.__setitem__("window", None))
        window.show()
        window.raise_()
        window.activateWindow()

    pet._control_panel_opener = _open_control_panel

    # Restore the two Step 18a runtime flags that are not part of Pet's older
    # startup path.  They are state overrides, never tracked config.
    _saved = pet._read_pet_state()
    try:
        if hasattr(pet.face, "set_blink_enabled"):
            pet.face.set_blink_enabled(bool(_saved.get("auto_blink", True)))
        if pet._is_vrm() and bool(_saved.get("turntable", False)):
            pet.set_vrm_turntable(True)
    except Exception as exc:  # noqa: BLE001 - a bad state file must not block startup
        logging.getLogger(__name__).warning(
            "Step 18a state restore failed: %s", exc)

    # ── System tray ──────────────────────────────────────────────────────────
    tray = QSystemTrayIcon(QIcon(load_pixmap("idle", False, pet.face_size)), app)

    # Show tray balloon for proactive messages
    def _tray_proact(msg: str):
        tray.showMessage(
            config.persona["name"],
            msg,
            QSystemTrayIcon.MessageIcon.Information,
            4000,
        )

    bus.proact.connect(_tray_proact)

    tray_menu = QMenu()
    tray_menu.addAction("Show / Hide", lambda: pet.setVisible(not pet.isVisible()))
    tray_menu.addAction("Control panel…", pet.open_control_panel)
    tray_menu.addSeparator()
    if _TEXT_INPUT_CFG and _TEXT_INPUT_CFG.enabled:
        tray_menu.addAction(_TEXT_INPUT_CFG.menu_label, pet.prompt_text_input)
    if hasattr(pet.face, "set_view"):
        view_menu = tray_menu.addMenu("View")
        for label, yaw in (
            ("Front", 0.0),
            ("Left", 90.0),
            ("Back", 180.0),
            ("Right", -90.0),
        ):
            view_menu.addAction(
                label,
                lambda _=False, y=yaw: pet.set_vrm_view(
                    pet._vrm_view.with_yaw(y)
                ),
            )
        view_menu.addSeparator()
        for label, preset in (
            ("Full body", "full_body"),
            ("Upper body", "upper_body"),
            ("Face", "face"),
            ("Hands", "hands"),
        ):
            view_menu.addAction(
                label,
                lambda _=False, name=preset: pet.focus_vrm_preset(name),
            )
        view_menu.addSeparator()
        view_menu.addAction("Reset view", pet.reset_vrm_view)
        turntable = QAction("Turntable", checkable=True)
        turntable.toggled.connect(pet.set_vrm_turntable)
        view_menu.addAction(turntable)
        pet._vrm_turntable_action = turntable
        perf_action = QAction("Show performance", checkable=True)
        perf_action.setChecked(bool(pet._vrm_perf_enabled))
        perf_action.toggled.connect(pet.set_vrm_perf)
        view_menu.addAction(perf_action)
        pet._vrm_perf_action = perf_action
        click_action = QAction("Click-through", checkable=True)
        click_action.setChecked(bool(pet._click_through_enabled))
        click_action.toggled.connect(
            lambda on: pet.set_vrm_click_through(on, persist=True)
        )
        view_menu.addAction(click_action)
        pet._vrm_click_through_action = click_action
    if pet._is_vrm() and hasattr(pet, "pick_vrm_model"):
        tray_menu.addAction("Load model...", pet.pick_vrm_model)
        recent_menu = tray_menu.addMenu("Recent models")
        pet.populate_recent_vrm_menu(recent_menu)
        recent_menu.aboutToShow.connect(
            lambda menu=recent_menu: pet.populate_recent_vrm_menu(menu)
        )
        pet._recent_vrm_menu = recent_menu

    def _open_studio() -> None:
        try:
            from avatar.studio_server import open_studio

            open_studio()
        except Exception as exc:  # noqa: BLE001 - tray action must not crash
            logger.warning("could not open the Web Studio: %s", exc)

    tray_menu.addAction("Open Studio", _open_studio)
    mute_act = QAction("Mute voice", checkable=True)
    mute_act.toggled.connect(lambda on: setattr(companion.speaker, "enabled", not on))
    mute_act.setChecked(_restore_muted)
    if _restore_muted:
        companion.speaker.enabled = False
    tray_menu.addAction(mute_act)
    tray_menu.addSeparator()
    tray_menu.addAction("Quit", app.quit)
    tray.setContextMenu(tray_menu)
    tray.show()
    app._keep = (tray, tray_menu)

    # ── Hotkey ────────────────────────────────────────────────────────────────
    def _start_turn_hotkey():
        # Phase 2b: F9 is an attention jolt into the behavior state.  Runs on
        # the keyboard thread; behavior_state is pure (no Qt) so this is safe.
        if pet.behavior_state is not None:
            pet.behavior_state.hotkey()
        companion.start_turn()

    if not _KEYBOARD_AVAILABLE:
        logger.warning(
            "[hotkeys] global hotkeys disabled: 'keyboard' package unavailable (%s)",
            _KEYBOARD_ERROR,
        )

    def _add_hotkey(hotkey, callback, label):
        """Register a global hotkey; no-op (one log line) when unavailable."""
        if not _KEYBOARD_AVAILABLE:
            return False
        try:
            keyboard.add_hotkey(hotkey, callback)
            return True
        except Exception as e:
            pet.on_status(f"{label} '{hotkey}' unavailable: {e}", False)
            return False

    _add_hotkey(args.hotkey, _start_turn_hotkey, "Hotkey")

    # Feature 8B: text-input hotkey (config/text_input.yaml, default ctrl+t).
    # Fires on the keyboard thread → bus signal → GUI thread, where it focuses
    # the inline bubble input (or opens the dialog in mode: window).
    _text_hk = (_TEXT_INPUT_CFG.hotkey
                if _TEXT_INPUT_CFG and _TEXT_INPUT_CFG.enabled else "")
    if _text_hk:
        _add_hotkey(_text_hk, bus.textinput.emit, "Text input hotkey")

    # Scene1 animation hotkey (configurable, default ctrl+shift+s)
    _scene1_hk = _CFG_LIVE2D.get("scene1_hotkey", "")
    _scene1_loops = int(_CFG_LIVE2D.get("scene1_loops", 1))
    if _scene1_hk and pet._use_live2d and not pet._is_vrm():
        def _play_scene1():
            if pet.face.motion_is_playing():
                pet.face.stop_motion()
            else:
                pet.face.play_motion("scene1", _scene1_loops)
        _add_hotkey(_scene1_hk, _play_scene1, "Scene1 hotkey")

    # ── Feature 4: on-demand screen-vision hotkey (default ctrl+alt+s) ────────
    _vision_hk = (_VISION_CFG.hotkey if _VISION_CFG else "")
    _vision_on = bool(_VISION_CFG and _VISION_CFG.enabled and companion.vision is not None)
    if _vision_on and _vision_hk:
        def _capture_screen():
            # Runs on the keyboard thread.  Capture + arm only — no LLM call here;
            # the shot rides along with the user's next message.
            cap = companion.vision.capture()
            if cap is None:
                bus.vision.emit("Couldn't capture the screen.")
                return
            bus.vision.emit("👀 Got it — I'll look at your screen on your next message.")
        try:
            _add_hotkey(_vision_hk, _capture_screen, "Vision hotkey")
            if not (_VISION_CFG.vision_model or "").strip():
                logging.getLogger(__name__).warning(
                    "[vision] enabled but no vision_model set in config/vision.yaml — "
                    "the configured model (%s) must accept images or the turn will fail.",
                    companion.model.model_name)
        except Exception as e:
            pet.on_status(f"Vision hotkey '{_vision_hk}' unavailable: {e}", False)

    # ── Feature 19: keyboard SHUSH (default ctrl+alt+x) ───────────────────────
    _shush_hk = str(_interruption_cfg().get("hotkey", "")) \
        if _interruption_cfg is not None else ""
    _shush_on = bool(_shush_hk and _interruption_cfg().get("enabled", True))
    if _shush_on:
        def _shush_her():
            # keyboard thread; the Speaker itself is thread-safe for stop().
            try:
                if companion.speaker.is_playing():
                    companion.speaker.stop()
                    logger.info("[interrupt] keyboard shush")
            except Exception:
                pass
        try:
            _add_hotkey(_shush_hk, _shush_her, "Shush hotkey")
        except Exception as e:
            logging.getLogger(__name__).warning(
                f"Shush hotkey '{_shush_hk}' unavailable: {e}")

    # Startup check: warn about any duplicated hotkeys across the app.
    from vision.screen_capture import find_hotkey_collisions
    _hk_map = {
        "Turn": args.hotkey,
        "Scene1": _scene1_hk if pet._use_live2d else "",
        "Screen vision": _vision_hk if _vision_on else "",
        "Text input": _text_hk,
        "Shush": _shush_hk if _shush_on else "",
    }
    for _a, _b, _hk in find_hotkey_collisions(_hk_map):
        _msg = f"Hotkey conflict: '{_hk}' is used by both {_a} and {_b}."
        logging.getLogger(__name__).warning("[hotkeys] %s", _msg)
        pet.on_status(_msg, False)

    # ── Shutdown ──────────────────────────────────────────────────────────────
    def _save_runtime_state() -> bool:
        geometry_saved = pet.save_position()
        # Persist volume / mute alongside pet geometry
        state = pet._read_pet_state()
        state["volume"] = round(companion.speaker.volume, 2)
        state["muted"] = not companion.speaker.enabled
        audio_saved = pet._write_pet_state(state, "audio settings")
        return bool(geometry_saved) and bool(audio_saved)

    def _shutdown_face(timeout: float) -> bool:
        # Dispose Live2D/VRM before the Qt scene and WebEngine child go away.
        face = getattr(pet, "face", None)
        dispose = getattr(face, "dispose", None)
        if callable(dispose):
            try:
                dispose()
            except Exception:
                logger.warning("[shutdown] face dispose failed", exc_info=True)
                return False
        return True

    def _shutdown_webengine(timeout: float) -> bool:
        extra_views = []
        face = getattr(pet, "face", None)
        widget = getattr(face, "widget", None) if face is not None else None
        if widget is not None and callable(getattr(widget, "page", None)):
            extra_views.append(widget)
        window = panel_state.get("window")
        return shutdown_webengine(
            app,
            views=extra_views,
            windows=[window] if window is not None else (),
            timeout=timeout,
            log=logger,
        )

    shutdown.add("face", _shutdown_face, 0.4)
    shutdown.add(
        "keyboard",
        lambda timeout: shutdown_keyboard(
            keyboard, timeout=timeout, log=logger
        ) if _KEYBOARD_AVAILABLE else True,
        0.6,
    )
    shutdown.add("state", lambda timeout: _save_runtime_state(), 0.3)
    shutdown.add("webengine", _shutdown_webengine, 0.6)

    # ── Greeting ─────────────────────────────────────────────────────────────
    greeting = config.pick_greeting()
    if greeting:
        def _greet():
            pet.on_start()
            pet.on_text(greeting)
            pet.on_end()
            companion.speaker.say(greeting)
            companion.memory.log_turn("assistant", greeting)
            proactive.reset()

        QTimer.singleShot(500, _greet)

    print(
        f"{config.persona['name']} is ready.  "
        f"Hotkey: {args.hotkey}  |  left-click face  |  right-click for menu  |  tray to quit."
    )
    if _FACE_RENDERER == "vrm":
        print(
            "VRM view: Alt/Ctrl-drag orbits  |  Shift-drag pans  |  "
            "wheel zooms toward the cursor  |  tray View: Full body / Upper body / "
            "Face / Hands / Reset view."
        )
    # Explicit cleanup after the Qt event loop has returned (while QApplication
    # still exists so deleteLater/processEvents can reap WebEngine children).
    # aboutToQuit is intentionally not used for worker teardown: all starts
    # have a matching bounded stop here, and atexit is an idempotent fallback.
    try:
        exit_code = app.exec()
    finally:
        shutdown.shutdown(total_timeout=2.0)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
