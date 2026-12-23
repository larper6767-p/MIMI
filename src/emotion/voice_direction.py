"""Voice direction (non-verbal sound cues).

The model writes non-verbal cues only as ``{{fish:<cue>}}`` sentinels.  This
module builds the system-prompt block that teaches that syntax and converts
the sentinels to Fish Audio's bracketed TTS tags after the reply is produced:

* visible text / history / memory never contain sentinels (or raw TTS tags);
* the TTS request receives ``[<cue>]`` tags in the same positions;
* only known cues are converted; unknown or malformed sentinels are dropped;
* at most three cues per sentence are kept (extra cues are dropped).

Data-driven from ``config/voice_direction.json`` (mtime hot-reload).  Pure
standard library: no Qt, no LLM, no network.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "voice_direction.json"

DEFAULT_MOOD = "relaxed"
DEFAULT_EXPRESSIVENESS = 15
DEFAULT_MAX_CUES = 3

# All cues offered by the shipped voice-direction prompt.  The sentinel name
# is the Fish Audio tag name (whitespace-normalised, lowercase).
SOUND_EFFECTS: Tuple[str, ...] = (
    "laughing", "chuckling", "sobbing", "crying loudly", "sighing",
    "groaning", "panting", "gasping", "yawning", "snoring", "clear throat",
)
TONE_MARKERS: Tuple[str, ...] = (
    "whispering", "soft tone", "in a hurry tone", "shouting",
    "screaming", "emphasis",
)
BASIC_EMOTIONS: Tuple[str, ...] = (
    "happy", "sad", "angry", "excited", "calm", "nervous", "confident",
    "surprised", "satisfied", "delighted", "scared", "worried", "upset",
    "frustrated", "depressed", "empathetic", "embarrassed", "disgusted",
    "moved", "proud", "relaxed", "grateful", "curious", "sarcastic",
)
ADVANCED_EMOTIONS: Tuple[str, ...] = (
    "disdainful", "unhappy", "anxious", "hysterical", "indifferent",
    "uncertain", "doubtful", "confused", "disappointed", "regretful",
    "guilty", "ashamed", "jealous", "envious", "hopeful", "optimistic",
    "pessimistic", "nostalgic", "lonely", "bored", "contemptuous",
    "sympathetic", "compassionate", "determined", "resigned",
)
SPECIAL_EFFECTS: Tuple[str, ...] = (
    "audience laughing", "background laughter", "crowd laughing",
    "break", "long-break",
)

KNOWN_CUES: Tuple[str, ...] = (
    SOUND_EFFECTS + TONE_MARKERS + BASIC_EMOTIONS
    + ADVANCED_EMOTIONS + SPECIAL_EFFECTS
)
_KNOWN_SET = frozenset(KNOWN_CUES)

# {{fish:name}} (or a missing final brace — still never spoken).
_SENTINEL_RE = re.compile(r"\{\{\s*fish\s*:\s*([^{}]*?)\s*\}\}?", re.IGNORECASE)
# Unterminated sentinel at the very end of a reply/chunk.
_OPEN_SENTINEL_RE = re.compile(r"\{\{\s*fish\s*:[^{}]*$", re.IGNORECASE)
_SENTENCE_END_RE = re.compile(r"[.!?…]")
_WS_RE = re.compile(r"[ \t]{2,}")

PROMPT_TEMPLATE = """## Voice direction (non-verbal sound cues)

You may add non-verbal sound cues to your replies so your voice sounds
natural when spoken aloud. These cues are converted to Fish Audio TTS
tags after you finish. Follow every rule below.

### Sentinel syntax — mandatory

Write cues ONLY as sentinels using double curly braces. Do NOT write raw
[bracket] tags or <angle> tags yourself.

Non-verbal sounds (audio effects) — put these where the sound happens:
  {{fish:laughing}}        full laughter
  {{fish:chuckling}}       light laugh
  {{fish:sobbing}}         crying with breath
  {{fish:crying loudly}}   intense crying
  {{fish:sighing}}         exhale of relief or frustration
  {{fish:groaning}}        low annoyance or reluctance
  {{fish:panting}}         out-of-breath breathing
  {{fish:gasping}}         sudden sharp intake of breath
  {{fish:yawning}}         tired yawn
  {{fish:snoring}}         sleep sound
  {{fish:clear throat}}    throat clear before speaking

Tone markers — control delivery:
  {{fish:whispering}}      quiet, secretive
  {{fish:soft tone}}       gentle, intimate
  {{fish:in a hurry tone}} rushed, urgent
  {{fish:shouting}}        raised voice
  {{fish:screaming}}       extreme intensity
  {{fish:emphasis}}        stress the next word or phrase

Emotions — set the colour of a sentence. Put these at the START of the
sentence they affect:
  Basic: happy, sad, angry, excited, calm, nervous, confident,
  surprised, satisfied, delighted, scared, worried, upset, frustrated,
  depressed, empathetic, embarrassed, disgusted, moved, proud, relaxed,
  grateful, curious, sarcastic.
  Advanced: disdainful, unhappy, anxious, hysterical, indifferent,
  uncertain, doubtful, confused, disappointed, regretful, guilty,
  ashamed, jealous, envious, hopeful, optimistic, pessimistic, nostalgic,
  lonely, bored, contemptuous, sympathetic, compassionate, determined,
  resigned.

Special effects — background or environment only:
  {{fish:audience laughing}}    {{fish:background laughter}}
  {{fish:crowd laughing}}       {{fish:break}}    {{fish:long-break}}

Intensity modifiers — fine-tune an emotion:
  [slightly sad]  [very excited]  [extremely angry]

### Scoped tags — NOT sentinels

You do not write scoped tags. The post-processor handles them. Do not
emit <whisper>, <soft>, <slow>, or similar forms yourself.

### Personality adaptation — your voice

Your voice is: {voice_description}.

Preferred cues for you: {preferred_tags}.
Cues you should avoid: {avoid_tags}.
Target cue frequency: roughly {expressiveness_percent}% of replies.

Match your cues to this personality. A calm, gentle character should
sigh softly and chuckle quietly; she should not gasp or scream often.
A playful character may chuckle and laugh more freely. Never use a cue
that contradicts your described voice.

### Placement

- Put emotion sentinels at the START of the sentence they affect.
- Put sound-effect sentinels where the sound should happen.
- Put tone sentinels anywhere in the text; put {{fish:emphasis}}
  immediately before the stressed words.
- Do not wrap the sentinel in quotes or punctuation.
- The sentinel is not spoken text. Do not put words inside it.
- Example: "{{fish:sad}} {{fish:sighing}} I guess that's fine."

### Frequency and stacking limits

- At most THREE cues per sentence. Never more.
- Never stack conflicting emotions in one sentence
  (e.g. [happy][sad] is forbidden).
- Most replies must contain ZERO cues. Aim for fewer than one cue
  in three replies.
- Never use a cue in a reply under ~8 words.
- Never use a cue in a purely factual answer, a greeting, or a direct
  answer to a simple question.
- If you are unsure whether a cue fits, emit none. Silence is safer
  than a mismatched sound.

### Emotion matching

- Match cues to your current mood: {current_mood}.
- When the user is upset, angry, or in distress, stay calm and clear.
  Do not sigh, chuckle, or groan in a way that could read as dismissive.
- When the user is excited or happy, a chuckle or a happy emotion fits;
  a sigh does not.
- When the user is tired or sad, a sigh or a sad emotion fits; a chuckle
  does not.
- Never use a cue to signal your own mood tags or body tags. Cues are
  for audible sounds only.

### Conflict resolution

If a reply already contains a body tag or mood expression written in
brackets by MIMI's own system, do not add a sentinel to that reply.
The sentinel form {{fish:...}} is still allowed even if the format
rules say "no brackets in replies," because it is not a bracket tag.

If you are uncertain about any of the above, emit no cue.
"""


@dataclass(frozen=True)
class VoiceDirectionConfig:
    enabled: bool = False
    voice_description: str = "a warm, clear, conversational voice"
    preferred_tags: Tuple[str, ...] = ()
    avoid_tags: Tuple[str, ...] = ()
    expressiveness_percent: int = DEFAULT_EXPRESSIVENESS
    default_mood: str = DEFAULT_MOOD
    max_cues_per_sentence: int = DEFAULT_MAX_CUES


def _as_tags(raw) -> Tuple[str, ...]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)):
        return ()
    out: List[str] = []
    seen = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        name = re.sub(r"\s+", " ", item.strip().strip("{}")).strip().lower()
        if name.startswith("fish:"):
            name = name[5:].strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return tuple(out)


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def load_config(path: Optional[Path] = None) -> VoiceDirectionConfig:
    """Load ``config/voice_direction.json``; bad/missing disables the feature."""
    p = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("top level must be an object")
    except FileNotFoundError:
        logger.info("voice_direction.json not found; voice direction disabled")
        return VoiceDirectionConfig()
    except Exception as e:
        logger.warning(
            "voice_direction.json unreadable; voice direction disabled: %s", e)
        return VoiceDirectionConfig()

    enabled = bool(raw.get("enabled", False))
    desc = str(raw.get("voice_description") or "").strip()
    if enabled and not desc:
        desc = "a warm, clear, conversational voice"
    mood = str(raw.get("default_mood") or DEFAULT_MOOD).strip().lower()
    return VoiceDirectionConfig(
        enabled=enabled,
        voice_description=desc,
        preferred_tags=_as_tags(raw.get("preferred_tags")),
        avoid_tags=_as_tags(raw.get("avoid_tags")),
        expressiveness_percent=_clamp_int(
            raw.get("expressiveness_percent", DEFAULT_EXPRESSIVENESS),
            DEFAULT_EXPRESSIVENESS, 0, 100),
        default_mood=mood or DEFAULT_MOOD,
        max_cues_per_sentence=_clamp_int(
            raw.get("max_cues_per_sentence", DEFAULT_MAX_CUES),
            DEFAULT_MAX_CUES, 1, 3),
    )


# ── config cache (hot-reloads when the file changes) ─────────────────────────

_cached: Optional[VoiceDirectionConfig] = None
_cached_path: Optional[Path] = None
_cached_mtime: float = -1.0


def get_config(path: Optional[Path] = None) -> VoiceDirectionConfig:
    global _cached, _cached_path, _cached_mtime
    p = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    try:
        mtime = p.stat().st_mtime
    except OSError:
        mtime = -1.0
    if _cached is not None and p == _cached_path and mtime == _cached_mtime:
        return _cached
    _cached = load_config(p)
    _cached_path = p
    _cached_mtime = mtime
    return _cached


def reload_config() -> None:
    global _cached, _cached_path, _cached_mtime
    _cached = None
    _cached_path = None
    _cached_mtime = -1.0


# ── prompt block ─────────────────────────────────────────────────────────────

def _format_cue_list(tags: Tuple[str, ...]) -> str:
    if not tags:
        return "(none)"
    return ", ".join(f"{{{{fish:{tag}}}}}" for tag in tags)


def build_prompt_block(cfg: Optional[VoiceDirectionConfig] = None,
                       *, mood: Optional[str] = None) -> str:
    """Return the voice-direction prompt section, or ``""`` when disabled."""
    cfg = cfg if cfg is not None else get_config()
    if not cfg.enabled:
        return ""
    current = str(mood or cfg.default_mood or DEFAULT_MOOD).strip().lower()
    current = re.sub(r"^\[(?:mood:)?|\]$", "", current).strip() or cfg.default_mood
    text = PROMPT_TEMPLATE
    replacements: Dict[str, str] = {
        "{voice_description}": cfg.voice_description,
        "{preferred_tags}": _format_cue_list(cfg.preferred_tags),
        "{avoid_tags}": _format_cue_list(cfg.avoid_tags),
        "{expressiveness_percent}": str(cfg.expressiveness_percent),
        "{current_mood}": current,
    }
    for needle, value in replacements.items():
        text = text.replace(needle, value)
    return text.strip()


# ── sentinel post-processing ─────────────────────────────────────────────────

def _normalize_cue(raw: str) -> str:
    return re.sub(r"\s+", " ", (raw or "").strip()).lower()


def _tidy(text: str) -> str:
    text = _WS_RE.sub(" ", text)
    # A removed mid-sentence sentinel can leave " ." / " ," behind.
    text = re.sub(r"[ \t]+([.,!?;:…])", r"\1", text)
    return text.strip()


def strip_sentinels(text: str, cfg: Optional[VoiceDirectionConfig] = None) -> str:
    """Remove all ``{{fish:...}}`` sentinels for display/history/memory."""
    cfg = cfg if cfg is not None else get_config()
    if not cfg.enabled:
        return text
    if not isinstance(text, str) or not text:
        return text or ""
    return _tidy(_OPEN_SENTINEL_RE.sub("", _SENTINEL_RE.sub("", text)))


def convert_sentinels(text: str,
                      cfg: Optional[VoiceDirectionConfig] = None) -> str:
    """Convert known sentinels to Fish Audio ``[tag]`` markup for TTS.

    Unknown cues and malformed sentinels are removed rather than spoken.  At
    most ``cfg.max_cues_per_sentence`` cues are kept per sentence; the counter
    resets after a sentence terminator.
    """
    cfg = cfg if cfg is not None else get_config()
    if not cfg.enabled:
        return text
    if not isinstance(text, str) or not text:
        return text or ""

    out: List[str] = []
    cursor = 0
    cue_count = 0
    for match in _SENTINEL_RE.finditer(text):
        gap = text[cursor:match.start()]
        out.append(gap)
        # Reset the per-sentence counter when the gap ends a sentence.
        if _SENTENCE_END_RE.search(gap):
            cue_count = 0
        cue = _normalize_cue(match.group(1))
        if cue in _KNOWN_SET and cue_count < cfg.max_cues_per_sentence:
            out.append(f"[{cue}]")
            cue_count += 1
        cursor = match.end()
    out.append(_OPEN_SENTINEL_RE.sub("", text[cursor:]))
    return _tidy("".join(out))


def has_sentinels(text: str) -> bool:
    return bool(isinstance(text, str) and _SENTINEL_RE.search(text))


class SentinelStreamFilter:
    """Strip sentinels from streamed display chunks without splitting one.

    Holds a trailing partial ``{{fish:...`` prefix until the closing braces (or
    enough text to prove it is not a sentinel) arrive.
    """

    _PARTIAL = re.compile(r"\{\{\s*(?:f(?:i(?:s(?:h\s*:?)?)?)?)?\s*$", re.I)

    def __init__(self, cfg: Optional[VoiceDirectionConfig] = None) -> None:
        self.cfg = cfg if cfg is not None else get_config()
        self._buf = ""
        self._last_space = False

    def _emit(self, raw: str) -> str:
        # Remove sentinels without trimming chunk edges (the stream needs its
        # spaces), then collapse a double space formed across a removed cue.
        clean = _OPEN_SENTINEL_RE.sub("", _SENTINEL_RE.sub("", raw))
        if self._last_space and clean.startswith((" ", "\t")):
            clean = clean[1:]
        if not clean:
            return ""
        self._last_space = clean[-1] in " \t\n"
        return clean

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        if not self.cfg.enabled:
            return chunk
        self._buf += chunk
        idx = self._buf.rfind("{{")
        if idx >= 0:
            tail = self._buf[idx:]
            if "}}" not in tail and len(tail) < 80:
                head, self._buf = self._buf[:idx], tail
                return self._emit(head)
        out, self._buf = self._buf, ""
        return self._emit(out)

    def flush(self) -> str:
        out, self._buf = self._buf, ""
        return self._emit(out) if self.cfg.enabled else out


# Common descriptive aliases (kept for callers/tests that prefer a TTS name).
to_fish_tags = convert_sentinels
render_for_tts = convert_sentinels
strip_cues = strip_sentinels


__all__ = [
    "DEFAULT_CONFIG_PATH",
    "SOUND_EFFECTS", "TONE_MARKERS", "BASIC_EMOTIONS",
    "ADVANCED_EMOTIONS", "SPECIAL_EFFECTS", "KNOWN_CUES",
    "VoiceDirectionConfig", "SentinelStreamFilter",
    "load_config", "get_config", "reload_config",
    "build_prompt_block", "strip_sentinels", "convert_sentinels",
    "strip_cues", "to_fish_tags", "render_for_tts", "has_sentinels",
]
