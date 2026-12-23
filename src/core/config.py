"""Configuration management with validation, hot-reload, and per-session logging."""
import json
import logging
import logging.handlers
import math
import os
import random
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.voice_id import (
    DEFAULT_VOICE_ID,
    VOICE_ID_ENV,
    VOICE_SETUP_HINT,
    resolve_voice_id,
)

# Project root is three levels up from this file (src/core/config.py)
PROJECT_ROOT = Path(__file__).parent.parent.parent

try:
    from dotenv import load_dotenv
    load_dotenv(PROJECT_ROOT / ".env")
    load_dotenv()          # fallback: default discovery (CWD, home, etc.)
except ImportError:        # pragma: no cover — headless stub environments
    pass


def _cuda_available() -> bool:
    """Cheap, dependency-free CUDA probe (nvidia-smi present + loads)."""
    try:
        import shutil
        import subprocess
        exe = shutil.which("nvidia-smi")
        if not exe:
            return False
        # Quick, quiet probe; don't let a failed call be loud.
        r = subprocess.run([exe, "-L"], capture_output=True, text=True, timeout=10)
        return r.returncode == 0 and "GPU" in r.stdout
    except Exception:
        return False


def _body_action_moods() -> List[str]:
    """The LLM-offered mood list, derived from config/body_actions.json.

    body_actions.json is the single source of truth for the mood vocabulary
    (it drives the BODY prompt, the Test-body menu and the preview tool).  The
    canonical set is the enabled moods there, EXCLUDING ``idle`` — idle is
    resolvable and falls back to sprite/TTS/body, but is never offered to the
    model as a tag it can emit.  Falls back to a safe list if the file is
    missing or unreadable.
    """
    _fallback = ["joyful", "excited", "embarrassed", "sad", "angry",
                 "surprised", "curious", "relaxed", "love", "aroused"]
    try:
        p = PROJECT_ROOT / "config" / "body_actions.json"
        moods = json.loads(p.read_text(encoding="utf-8")).get("moods", {})
        names = [m for m, cfg in moods.items()
                 if cfg and cfg.get("enabled", True)]
        return [m for m in names if m != "idle"] or _fallback
    except Exception:
        return _fallback


_LOG_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

# Libraries that are chatty at INFO/DEBUG and never useful in normal logs.
# They stay quiet unless the operator explicitly asks for DEBUG logging.
_NOISY_LOGGERS = (
    "httpcore", "httpcore2", "httpx", "urllib3", "huggingface_hub",
    "chromadb", "faster_whisper", "comtypes", "PIL", "matplotlib",
)

# Fish Audio voice configuration.  The first non-empty source wins:
# FISH_VOICE_ID (.env) -> personality.json voice_id -> this preset default.
# DEFAULT_VOICE_ID lives in core.voice_id so the doctor can read it without
# importing this module (tests stub core.config in some suites).

# Model names accepted by Fish Audio.  fish-audio-sdk 1.3.0 declares the first
# four; s3-pro-free is accepted by the server (and still takes speed=) but is
# not in the SDK's Literal yet.  The SDK doesn't validate at runtime; unknown
# names only produce a warning.
SUPPORTED_TTS_MODELS = ("speech-1.5", "speech-1.6", "s1", "s2-pro", "s3-pro-free")


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    """Read a bounded integer from the environment (bad values use default)."""
    try:
        value = int(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def setup_logging(log_dir: Path) -> None:
    """Configure root logger: console + rotating per-session file.

    The file defaults to INFO.  The old DEBUG default made third-party HTTP
    and library chatter about 76% of a 10 MB log and rotated useful context
    away too quickly.  Set ``EVELYN_LOG_LEVEL=DEBUG`` for a verbose run.
    ``EVELYN_LOG_MAX_MB`` (default 5) and ``EVELYN_LOG_BACKUPS`` (default 3)
    bound the on-disk footprint.
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "evelyn.log"

    raw_level = str(os.environ.get("EVELYN_LOG_LEVEL", "")).strip().upper()
    file_level = _LOG_LEVELS.get(raw_level, logging.INFO)
    max_mb = _env_int("EVELYN_LOG_MAX_MB", 5, minimum=1, maximum=100)
    backups = _env_int("EVELYN_LOG_BACKUPS", 3, minimum=1, maximum=20)

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    # Console — INFO and above, except when the operator asks for a quieter
    # threshold for the file as well.
    console_level = logging.INFO if file_level == logging.DEBUG else file_level
    console = logging.StreamHandler()
    console.setLevel(console_level)
    console.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S"))

    # Rotating file — INFO by default, DEBUG only on request (bounded size).
    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=max_mb * 1024 * 1024, backupCount=backups, encoding="utf-8"
    )
    file_handler.setLevel(file_level)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    )

    if not any(getattr(h, "_evelyn_console", False) for h in root.handlers):
        console._evelyn_console = True  # type: ignore[attr-defined]
        root.addHandler(console)
    else:
        console.close()

    if not any(getattr(h, "_evelyn_file", False) for h in root.handlers):
        file_handler._evelyn_file = True  # type: ignore[attr-defined]
        root.addHandler(file_handler)
    else:
        file_handler.close()

    if file_level != logging.DEBUG:
        for name in _NOISY_LOGGERS:
            logging.getLogger(name).setLevel(logging.WARNING)
    logger.info(
        "Logging to %s (file=%s, rotation=%d MB x %d)",
        log_file,
        logging.getLevelName(file_level),
        max_mb,
        backups,
    )


logger = logging.getLogger(__name__)

# ── Audio input sensitivity (config/audio_input.json) ─────────────────────────
# Defaults reproduce the historical hardcoded constants exactly.  The control
# panel writes the same file through config/settings_schema.json (json storage)
# and applies the updated values live via VoiceCompanion.apply_audio_config().
_AUDIO_INPUT_DEFAULTS: Dict[str, Any] = {
    "vad_threshold_multiplier": 3.0,
    "vad_noise_floor": 0.01,
    "vad_calibration_samples": 15,
    "wake_word_calibration_samples": 5,
    "barge_in_threshold_multiplier": 3.5,
    "barge_in_noise_floor": 0.015,
    "barge_in_calibration_samples": 12,
    "barge_in_grace_ms": 500,
}

# key -> (kind, minimum, maximum)
_AUDIO_INPUT_RANGES: Dict[str, tuple] = {
    "vad_threshold_multiplier": (float, 1.0, 10.0),
    "vad_noise_floor": (float, 0.0, 0.2),
    "vad_calibration_samples": (int, 1, 100),
    "wake_word_calibration_samples": (int, 1, 100),
    "barge_in_threshold_multiplier": (float, 1.0, 10.0),
    "barge_in_noise_floor": (float, 0.0, 0.2),
    "barge_in_calibration_samples": (int, 1, 100),
    "barge_in_grace_ms": (int, 0, 5000),
}
_REQUIRED: Dict[str, type] = {
    "name": str,
    "system_prompt": (str, list),
    "greeting": str,
    "temperature": (int, float),
    "max_reply_length": int,
}

_DEFAULTS: Dict[str, Any] = {
    "mood_tags": False,
    # Single source of truth: derived from config/body_actions.json (minus
    # ``idle``, which is never offered to the model). See _body_action_moods.
    "moods": _body_action_moods(),
    "emotion_template": None,
    "max_tokens": 300,
    "repeat_penalty": 1.1,
    "stop": [],
    "memory_file": None,
    # Wake word
    "wake_word_enabled": False,
    "wake_word": "hello eve",
    # Relationship
    "closeness_enabled": True,
    "closeness_tiers": {
        "0":   "You've just met the user. Be a bit reserved.",
        "10":  "You're warming up to the user. Be a little flirty.",
        "30":  "You're comfortable with the user. Be openly affectionate.",
        "60":  "You're very close. Be bold and intimate.",
        "100": "You're inseparable. Be completely open and devoted."
    },
    # Proactive messages — legacy flat fallback (used only when tagged
    # proactive_pools are not defined in personality.json).
    "proactive_message_defaults": [
        "Heeey, you still there? I'm getting lonely over here...",
        "Hello? Don't just leave me hanging, that's so rude!",
        "I'm literally just sitting here waiting for you, you know.",
    ],
    # Tagged static pools (Phase 3d) — the state-aware path picks a tone
    # (playful / gentle / soft) and draws from that pool instead of an LLM call.
    "proactive_pools": {
        "playful": [
            "Heeey, you still there? I'm getting lonely over here...",
            "I'm literally just sitting here waiting for you, you know.",
            "Okay, I'm going to start making up conversations with the wall if you don't come back soon.",
        ],
        "gentle": [
            "I'll just be right here when you're ready. No rush at all.",
            "Hey... whenever you have a minute, I'd love to hear your voice again.",
        ],
        "soft": [
            "I'm a little quiet right now, but I'm glad you're here.",
            "Just so you know... I'm here if you need a soft place to land.",
        ],
    },
    # Proactive scheduling limits (Phase 3d).  Minimum gap between proactive
    # messages, per-day cap, quiet hours (24h clock; start>=end wraps midnight)
    # and a do-not-disturb master toggle.
    "proactive_min_interval_minutes": 30,
    "proactive_daily_cap": 3,
    "proactive_quiet_start_hour": 23,
    "proactive_quiet_end_hour": 7,
    "proactive_dnd": False,
    # When True, proactive messages are generated by the LLM from recent
    # memory context (time-of-day, closeness, last topics). Falls back to the
    # static pools if the call fails or is disabled.  Default OFF: the state-
    # aware static pools (Phase 3d) are the primary path.
    "proactive_generate": False,
    # Intelligence: auto-extract durable facts about the user from each turn.
    "auto_extract_facts": True,
    # How many stored facts are injected into the system prompt each turn.
    "max_memory_facts": 20,
    # Speak a gentle acknowledgment instead of silently dropping a missed record.
    "gentle_missed": True,
    # Voice / TTS
    "voice_speed": 1.0,
    "audio_ducking_enabled": True,
    "audio_ducking_volume": 0.3,
    # Summarization
    "summarize_after": 20,
}


class Config:
    """Central configuration with validation, hot-reload, and logging setup."""

    def __init__(
        self,
        config_dir: Optional[Path] = None,
        state_dir: Optional[Path] = None,
        data_dir: Optional[Path] = None,
        runtime_dir: Optional[Path] = None,
    ):
        if config_dir is None:
            config_dir = PROJECT_ROOT / "config"
        if state_dir is None:
            state_dir = data_dir if data_dir is not None else runtime_dir
        # Keep the default split explicit: configuration stays in config/,
        # mutable runtime state lives in state/.  A caller that passes only a
        # config directory keeps the legacy co-located behaviour for
        # compatibility, while the real app passes the project state directory.
        if state_dir is None:
            state_dir = (
                (Path(config_dir) / "state")
                if config_dir is not None
                else PROJECT_ROOT / "state"
            )
        self.config_dir = Path(config_dir)
        self.state_dir = Path(state_dir)
        # Compatibility aliases for callers that name the runtime directory
        # differently.
        self.data_dir = self.state_dir
        self.runtime_dir = self.state_dir
        self.personality_file = self.config_dir / "personality.json"
        local_personality = self.config_dir / "personality.local.json"
        if local_personality.exists():
            self.personality_file = local_personality
        self.memory_file = self.state_dir / "memory.json"
        self.episode_dir = self.state_dir / "episodes"
        self.relationship_file = self.state_dir / "relationship.json"
        self.threads_state_file = self.state_dir / "threads_state.json"
        self.websearch_cache_file = self.state_dir / "websearch_cache.json"
        self.pet_state_file = self.state_dir / "pet_state.json"
        self.aliveness_file = self.config_dir / "aliveness.yaml"
        self.prompt_budget_file = self.config_dir / "prompt_budget.yaml"
        self.audio_input_file = self.config_dir / "audio_input.json"
        self.log_dir = PROJECT_ROOT / "logs"

        # Set up logging first so everything below is logged
        setup_logging(self.log_dir)

        # One-time migration from the old co-located runtime files.  Existing
        # state is never overwritten; this only fills a fresh state directory.
        self._migrate_runtime_state()

        # ── LLM / Cloud ────────────────────────────────────────────────────
        # Primary LLM provider can be switched in Settings > Brain (and live via
        # the panel): gemini -> cerebras -> ollama fallback is opt-out.
        self.llm_provider: str = "cerebras"
        self.llm_primary_provider: str = "cerebras"
        self.llm_fallback_enabled: bool = True
        self.use_cerebras: bool = True
        self.gemini_model: str = (
            os.environ.get("GEMINI_MODEL") or "gemini-3.5-flash"
        ).strip() or "gemini-3.5-flash"
        self.gemini_thinking_level: str = "low"
        # A/B: .env `CEREBRAS_MODEL=...` swaps the brain without code
        # changes; unset → the shipped default.
        self.cerebras_model: str = (
            os.environ.get("CEREBRAS_MODEL") or "gpt-oss-120b"
        ).strip() or "gpt-oss-120b"
        self.local_model: str = (
            os.environ.get("OLLAMA_MODEL") or "miny:latest"
        ).strip() or "miny:latest"

        # ── TTS ────────────────────────────────────────────────────────────
        self.preset_voice_id: str = ""
        self.voice_id: str = ""
        self.voice_id_source: str = ""
        self.voice_id_error: str = ""
        self.voice_id_hint: str = ""
        self._voice_error_logged = False
        self._tts_model_warned = False
        # Explicit opt-in: when no voice id is configured, call Fish without
        # reference_id and let it use the account's default voice.  Off by
        # default because the brief is to stay silent rather than speak in a
        # voice the user did not choose.
        self.allow_default_voice: bool = (
            os.environ.get("FISH_DEFAULT_VOICE_FALLBACK", "").strip().lower()
            in ("1", "true", "yes", "on")
        )
        self.tts_model: str = "s3-pro-free"
        self.sample_rate: int = 16000
        self.max_history: int = 30
        self.emotion_template: Optional[str] = None

        # ── Whisper ────────────────────────────────────────────────────────
        # "auto" means: use CUDA when an NVIDIA GPU is available, otherwise fall
        # back to a smaller CPU model with int8.  Resolved by
        # resolve_whisper_settings() at load time.
        self.whisper_model: str = "auto"
        self.whisper_device: str = "auto"
        self.whisper_compute_type: str = "auto"
        self.whisper_beam_size: int = 5
        self.whisper_language: str = "en"
        self.whisper_vad_filter: bool = True
        self.whisper_condition_on_previous: bool = True
        # True => whisper_model names a preset ("auto"/"small"/...); False =>
        # it's an explicit Hugging Face model id.  Kept internal.
        self._whisper_resolved = False

        # ── Audio / Playback ───────────────────────────────────────────────
        self.tts_cache_enabled: bool = True
        self.tts_cache_max_size: int = 100
        self.volume: float = 0.7
        self.voice_speed: float = 1.0
        self.audio_ducking_enabled: bool = True
        self.audio_ducking_volume: float = 0.3
        # Feature 23b: per-sentence TTS clock cap (seconds); see Speaker.
        self.tts_synth_timeout_s: float = 30.0

        # ── Recording / microphone sensitivity ──────────────────────────────
        # Values come from config/audio_input.json; defaults preserve the old
        # hardcoded constants (3.0 / 0.01 / 15, wake 5 samples).
        self.vad_threshold_multiplier: float = 3.0
        self.vad_noise_floor: float = 0.01
        self.vad_calibration_samples: int = 15
        self.wake_word_calibration_samples: int = 5
        # Barge-in detection while she is speaking (InterruptMonitor).
        self.barge_in_threshold_multiplier: float = 3.5
        self.barge_in_noise_floor: float = 0.015
        self.barge_in_calibration_samples: int = 12
        self.barge_in_grace_ms: int = 500
        self.min_audio_length: float = 0.5

        # ── Wake word ──────────────────────────────────────────────────────
        self.wake_word_enabled: bool = False
        self.wake_word: str = "hello eve"

        # ── Memory / Relationship ──────────────────────────────────────────
        self.closeness_enabled: bool = True
        self.closeness_tiers: Dict[str, str] = _DEFAULTS["closeness_tiers"]
        self.summarize_after: int = 20

        # ── Proactive ──────────────────────────────────────────────────────
        self.proactive_enabled: bool = True
        self.proactive_idle_minutes: int = 10
        self.proactive_messages: List[str] = list(_DEFAULTS["proactive_message_defaults"])
        self.proactive_pools: Dict[str, List[str]] = dict(
            _DEFAULTS["proactive_pools"])
        self.proactive_generate: bool = False
        self.proactive_min_interval_minutes: float = 30.0
        self.proactive_daily_cap: int = 3
        self.proactive_quiet_start_hour: int = 23
        self.proactive_quiet_end_hour: int = 7
        self.proactive_dnd: bool = False
        # ── Intelligence ───────────────────────────────────────────────────
        self.auto_extract_facts: bool = True
        self.gentle_missed: bool = True
        self.max_memory_facts: int = 20

        # ── Commands ───────────────────────────────────────────────────────
        self.apps: Dict[str, str] = {"notepad": "notepad.exe", "calculator": "calc.exe"}
        self.sites: Dict[str, str] = {
            "youtube": "https://youtube.com",
            "github": "https://github.com",
        }

        self.persona: Dict[str, Any] = {}
        self._load_audio_input()
        self._load_personality()

    # ── Public helpers ────────────────────────────────────────────────────────

    # ── Runtime-state migration ───────────────────────────────────────────────

    def _migrate_runtime_state(self) -> None:
        """Copy legacy runtime files from config/ into state/ once.

        Configuration stays in ``config_dir``; mutable runtime data moves to
        ``state_dir``.  Existing state files win, so a migration never
        clobbers current data.
        """
        if self.state_dir.resolve() == self.config_dir.resolve():
            return
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return

        runtime_files = (
            "memory.json",
            "relationship.json",
            "pet_state.json",
            "threads_state.json",
            "websearch_cache.json",
        )
        for name in runtime_files:
            source = self.config_dir / name
            target = self.state_dir / name
            if source.is_file() and not target.exists():
                try:
                    shutil.copy2(source, target)
                except OSError:
                    pass

        for dirname in ("episodes", "archive"):
            source = self.config_dir / dirname
            target = self.state_dir / dirname
            if not source.is_dir():
                continue
            if not target.exists():
                try:
                    shutil.copytree(source, target)
                except OSError:
                    pass
                continue
            for item in source.rglob("*"):
                if not item.is_file():
                    continue
                relative = item.relative_to(source)
                destination = target / relative
                if destination.exists():
                    continue
                try:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, destination)
                except OSError:
                    pass

    def reload(self) -> None:
        """Hot-reload personality.json and audio_input.json without restarting."""
        logger.info("Reloading personality.json and audio_input.json...")
        self._load_audio_input()
        self._load_personality()
        logger.info(f"Personality reloaded: {self.persona['name']}")

    def resolve_whisper_settings(self) -> tuple:
        """Resolve "auto" whisper settings to concrete values.

        Returns ``(model, device, compute_type)``.  When the config says "auto"
        for both model and device: if CUDA (an NVIDIA GPU) is available we use a
        good model on the GPU; otherwise we fall back to a smaller CPU model
        (+int8) so a friend without a GPU still works, and we log a clear note
        about the first-run model download.

        Idempotent — safe to call more than once.
        """
        if self._whisper_resolved:
            return (self.whisper_model, self.whisper_device, self.whisper_compute_type)

        use_cuda = _cuda_available()
        if self.whisper_device in ("auto", None, "") and (
                self.whisper_model in ("auto", None, "")):
            if use_cuda:
                self.whisper_device = "cuda"
                # Feature 23: large-v3-turbo — same encoder as large-v3
                # (English accuracy within noise of it) with 4 decoder layers
                # instead of 32: several times faster transcription at about
                # half the VRAM, which matters next to Live2D on a 4 GB card.
                # Pin "whisper_model" in personality.json to override.
                self.whisper_model = "large-v3-turbo"
                self.whisper_compute_type = "float16"
                logger.info("CUDA available — Whisper: %s on cuda (float16)",
                            self.whisper_model)
            else:
                self.whisper_device = "cpu"
                self.whisper_model = "small"
                self.whisper_compute_type = "int8"
                logger.warning(
                    "No CUDA detected — Whisper uses the smaller 'small' model on "
                    "CPU (int8).  The model downloads on first run; it is a one-time "
                    "download and is then cached locally.")
        elif self.whisper_device in ("auto", None, ""):
            self.whisper_device = "cuda" if use_cuda else "cpu"
            if self.whisper_device == "cpu" and self.whisper_compute_type in ("auto", None, ""):
                self.whisper_compute_type = "int8"

        self._whisper_resolved = True
        logger.info("Whisper settings: model=%s device=%s compute=%s",
                    self.whisper_model, self.whisper_device, self.whisper_compute_type)
        return (self.whisper_model, self.whisper_device, self.whisper_compute_type)

    def closeness_hint(self, score: int) -> str:
        """Return the behaviour hint for the given closeness score."""
        tiers = self.closeness_tiers
        best_key = max((int(k) for k in tiers if int(k) <= score), default=0)
        return tiers.get(str(best_key), "")

    def pick_greeting(self) -> str:
        """Return a random greeting from the greetings list.

        Falls back to the single 'greeting' field if no list is defined,
        and to an empty string if neither exists.
        """
        greetings = self.persona.get("greetings")
        if greetings and isinstance(greetings, list):
            return random.choice(greetings)
        return self.persona.get("greeting", "")

    def load_memory(self) -> List[str]:
        """Load flat memory facts from disk."""
        try:
            with open(self.memory_file, "r", encoding="utf-8") as f:
                facts = json.load(f)
            if not isinstance(facts, list):
                logger.warning("memory.json should be a list, resetting")
                return []
            logger.info(f"Loaded {len(facts)} memory facts")
            return facts
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    def save_memory(self, facts: List[str]) -> None:
        """Save memory facts to disk (dedup, cap at 100)."""
        unique = list(dict.fromkeys(facts))
        if len(unique) > 100:
            logger.warning(f"Memory has {len(unique)} facts, keeping most recent 100")
            unique = unique[-100:]
        with open(self.memory_file, "w", encoding="utf-8") as f:
            json.dump(unique, f, indent=2, ensure_ascii=False)
        logger.info(f"Saved {len(unique)} memory facts")

    # ── Private ───────────────────────────────────────────────────────────────

    def _resolve_voice_config(self) -> None:
        """Resolve and validate the Fish Audio voice id once per load.

        Sources, highest priority first: ``FISH_VOICE_ID`` from the
        environment, ``voice_id`` from personality.json, the preset default.
        A missing/invalid value leaves :attr:`voice_id` empty and fills
        :attr:`voice_id_error` / :attr:`voice_id_hint`; Speaker then refuses to
        call the API instead of failing on every sentence.
        """
        sources = [
            (VOICE_ID_ENV, os.environ.get(VOICE_ID_ENV, "")),
            ("config/personality.json voice_id", self.preset_voice_id),
            ("preset default", DEFAULT_VOICE_ID),
        ]
        voice_id, source, problem = resolve_voice_id(sources)
        self.voice_id = voice_id
        self.voice_id_source = source
        if problem:
            if problem == "missing":
                detail = (
                    f"no voice_id in {VOICE_ID_ENV}, config/personality.json, "
                    "or the preset default"
                )
            else:
                detail = f"{source}: {problem}"
            self.voice_id_error = f"Voice not configured: {detail}."
            self.voice_id_hint = VOICE_SETUP_HINT
            if not self._voice_error_logged:
                logger.error("%s %s", self.voice_id_error, VOICE_SETUP_HINT)
                self._voice_error_logged = True
        else:
            self.voice_id_error = ""
            self.voice_id_hint = ""
            self._voice_error_logged = False
            logger.info("Voice id configured from %s", source)
        self._check_tts_model()

    def _check_tts_model(self) -> None:
        """Warn once when the configured Fish model is not in the SDK's list."""
        model = str(self.tts_model or "").strip()
        if not model or model in SUPPORTED_TTS_MODELS:
            return
        if self._tts_model_warned:
            return
        self._tts_model_warned = True
        logger.warning(
            "[tts] model %r is not declared by fish-audio-sdk 1.3.0 "
            "(accepted there: %s). The SDK passes it through, so the server "
            "may still accept it; if TTS fails with a model error, use one of "
            "the accepted names.",
            model,
            ", ".join(SUPPORTED_TTS_MODELS),
        )

    def _load_audio_input(self) -> None:
        """Load and validate config/audio_input.json into runtime attributes.

        Missing keys and invalid/out-of-range values fall back to the
        behavior-preserving defaults with a warning, so a typo cannot break
        microphone capture or barge-in.
        """
        for key, default in _AUDIO_INPUT_DEFAULTS.items():
            setattr(self, key, default)
        path = self.audio_input_file
        if not path.is_file():
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception as exc:
            logger.warning("audio_input.json unreadable (%s); using defaults", exc)
            return
        if not isinstance(raw, dict):
            logger.warning("audio_input.json must contain an object; using defaults")
            return
        for key, (kind, low, high) in _AUDIO_INPUT_RANGES.items():
            if key not in raw:
                continue
            value = raw[key]
            try:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError("not a number")
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError("not finite")
                if kind is int:
                    if abs(number - round(number)) > 1e-9:
                        raise ValueError("not a whole number")
                    parsed: Any = int(round(number))
                else:
                    parsed = number
                if not (low <= parsed <= high):
                    raise ValueError(f"outside {low:g}..{high:g}")
            except (TypeError, ValueError) as exc:
                logger.warning(
                    "audio_input.json %s=%r invalid (%s); using default %r",
                    key, value, exc, _AUDIO_INPUT_DEFAULTS[key],
                )
                continue
            setattr(self, key, parsed)
        logger.debug(
            "Audio input settings: mic x%.2f floor %.4f samples=%d wake=%d; "
            "barge-in x%.2f floor %.4f samples=%d grace=%dms",
            self.vad_threshold_multiplier,
            self.vad_noise_floor,
            self.vad_calibration_samples,
            self.wake_word_calibration_samples,
            self.barge_in_threshold_multiplier,
            self.barge_in_noise_floor,
            self.barge_in_calibration_samples,
            self.barge_in_grace_ms,
        )

    def _load_personality(self) -> None:
        """Load, validate, and apply personality.json."""
        try:
            with open(self.personality_file, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            raise FileNotFoundError(
                f"personality.json not found at {self.personality_file}. "
                "Create it with: name, system_prompt, greeting, temperature, max_reply_length."
            )
        except json.JSONDecodeError as e:
            raise ValueError(f"personality.json is not valid JSON: {e}")

        # Required field presence + type check
        for field, expected in _REQUIRED.items():
            if field not in raw:
                raise ValueError(f"personality.json missing required field: '{field}'")
            if not isinstance(raw[field], expected):
                raise TypeError(
                    f"personality.json field '{field}' should be {expected}, got {type(raw[field])}"
                )

        # Range checks
        if not (0.0 <= raw["temperature"] <= 2.0):
            raise ValueError(f"temperature must be 0.0–2.0, got {raw['temperature']}")
        if raw["max_reply_length"] < 10:
            raise ValueError("max_reply_length must be ≥ 10")

        # Apply defaults for optional fields
        for key, default in _DEFAULTS.items():
            raw.setdefault(key, default)

        self.persona = raw

        # Push personality fields that have config counterparts
        self.preset_voice_id = str(raw.get("voice_id") or "").strip()
        if raw.get("tts_model"):
            self.tts_model = raw["tts_model"]
        self._resolve_voice_config()
        if raw.get("emotion_template") is not None:
            self.emotion_template = raw["emotion_template"]
        if raw.get("wake_word_enabled") is not None:
            self.wake_word_enabled = bool(raw["wake_word_enabled"])
        if raw.get("wake_word"):
            self.wake_word = raw["wake_word"]
        # Feature 23: optional Whisper overrides (restart applies them).
        if raw.get("whisper_model"):
            self.whisper_model = raw["whisper_model"]
        if raw.get("whisper_device"):
            self.whisper_device = raw["whisper_device"]
        if raw.get("whisper_compute_type"):
            self.whisper_compute_type = raw["whisper_compute_type"]
        # Personality reload may have changed a pin — let resolve re-run.
        self._whisper_resolved = False
        if raw.get("closeness_enabled") is not None:
            self.closeness_enabled = bool(raw["closeness_enabled"])
        # Start from the persona's tiers, then merge feature-owned extras
        # (config/aliveness.yaml).  The persona file itself is never touched.
        self.closeness_tiers = dict(
            raw.get("closeness_tiers") or _DEFAULTS["closeness_tiers"])
        try:
            from core import aliveness as _aliveness
            extra = _aliveness.closeness_tiers_extra(
                _aliveness.load_config(self.aliveness_file))
            # Extra tiers only GAP-FILL: a tier the persona defines stays
            # user-owned even if the same score also appears in the YAML.
            for tier, hint in extra.items():
                self.closeness_tiers.setdefault(tier, hint)
        except Exception as e:
            logger.debug("aliveness closeness tiers unavailable: %s", e)
        if raw.get("summarize_after"):
            self.summarize_after = int(raw["summarize_after"])
        if raw.get("proactive_enabled") is not None:
            self.proactive_enabled = bool(raw["proactive_enabled"])
        if raw.get("proactive_idle_minutes"):
            self.proactive_idle_minutes = int(raw["proactive_idle_minutes"])
        # proactive_pools (Phase 3d): tagged static pools keyed by tone.  If the
        # personality file uses a legacy flat list for proactive_messages, keep
        # it as the fallback pool but under "playful".
        if isinstance(raw.get("proactive_pools"), dict):
            self.proactive_pools = dict(raw["proactive_pools"])
        if isinstance(raw.get("proactive_messages"), dict):
            self.proactive_pools = dict(raw["proactive_messages"])
        elif isinstance(raw.get("proactive_messages"), list) and raw["proactive_messages"]:
            self.proactive_messages = list(raw["proactive_messages"])
            self.proactive_pools.setdefault("playful", list(raw["proactive_messages"]))
        if raw.get("proactive_generate") is not None:
            self.proactive_generate = bool(raw["proactive_generate"])
        if raw.get("proactive_min_interval_minutes") is not None:
            self.proactive_min_interval_minutes = float(raw["proactive_min_interval_minutes"])
        if raw.get("proactive_daily_cap") is not None:
            self.proactive_daily_cap = int(raw["proactive_daily_cap"])
        if raw.get("proactive_quiet_start_hour") is not None:
            self.proactive_quiet_start_hour = int(raw["proactive_quiet_start_hour"])
        if raw.get("proactive_quiet_end_hour") is not None:
            self.proactive_quiet_end_hour = int(raw["proactive_quiet_end_hour"])
        if raw.get("proactive_dnd") is not None:
            self.proactive_dnd = bool(raw["proactive_dnd"])
        if raw.get("auto_extract_facts") is not None:
            self.auto_extract_facts = bool(raw["auto_extract_facts"])
        provider = ""
        for key in ("llm_primary_provider", "llm_provider"):
            candidate = str(raw.get(key) or "").strip().lower()
            if candidate in ("gemini", "cerebras", "ollama"):
                provider = candidate
                break
        if not provider:
            legacy = raw.get("use_cerebras")
            if isinstance(legacy, bool):
                provider = "cerebras" if legacy else "ollama"
            else:
                provider = "cerebras"
        if provider == "gemini":
            gemini_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
            if (not gemini_key or gemini_key.startswith("your_")
                    or gemini_key.endswith("_here")):
                logger.error(
                    "llm_provider is 'gemini' but GEMINI_API_KEY is missing. "
                    "Add GEMINI_API_KEY to .env (or choose Cerebras in "
                    "Settings > Brain); falling back to Cerebras for this run."
                )
                provider = "cerebras"
        self.llm_provider = provider
        self.llm_primary_provider = provider
        self.use_cerebras = provider == "cerebras"
        if raw.get("gemini_model") and not os.environ.get("GEMINI_MODEL"):
            self.gemini_model = (
                str(raw["gemini_model"]).strip() or "gemini-3.5-flash"
            )
        if raw.get("gemini_thinking_level") is not None:
            level = str(raw.get("gemini_thinking_level") or "").strip().lower()
            if level in ("minimal", "low", "medium", "high"):
                self.gemini_thinking_level = level
            else:
                logger.warning(
                    "Invalid gemini_thinking_level %r; using 'low'",
                    raw.get("gemini_thinking_level"),
                )
                self.gemini_thinking_level = "low"
        if raw.get("llm_fallback_enabled") is not None:
            self.llm_fallback_enabled = bool(raw["llm_fallback_enabled"])
        if raw.get("local_model"):
            self.local_model = str(raw["local_model"]).strip() or self.local_model
        if raw.get("gentle_missed") is not None:
            self.gentle_missed = bool(raw["gentle_missed"])
        if raw.get("max_memory_facts") is not None:
            self.max_memory_facts = max(1, int(raw["max_memory_facts"]))
        if raw.get("voice_speed") is not None:
            self.voice_speed = float(raw["voice_speed"])
        if raw.get("audio_ducking_enabled") is not None:
            self.audio_ducking_enabled = bool(raw["audio_ducking_enabled"])
        if raw.get("audio_ducking_volume") is not None:
            self.audio_ducking_volume = float(raw["audio_ducking_volume"])
        # Feature 23b: per-sentence TTS clock cap (seconds).  A hung Fish
        # Audio read once muted her for the provider's whole 240 s read
        # timeout; both the HTTP client and the synth watchdog use this.
        if raw.get("tts_synth_timeout_s") is not None:
            self.tts_synth_timeout_s = max(10.0, float(raw["tts_synth_timeout_s"]))

        logger.info(f"Loaded personality: {self.persona['name']}")
