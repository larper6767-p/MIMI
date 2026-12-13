"""Voice-id parsing shared by Config, Speaker and the doctor.

Fish Audio wants ``reference_id`` to be 1..=128 characters from
``[A-Za-z0-9_-]``.  Users often paste the whole fish.audio URL instead of the
id, so the parser accepts a URL too and extracts its last path segment.

Pure standard library: no Qt, no network.
"""

from __future__ import annotations

import re
from typing import Iterable, Tuple
from urllib.parse import unquote, urlparse

__all__ = [
    "VOICE_ID_ENV",
    "VOICE_ID_PATTERN",
    "VOICE_SETUP_HINT",
    "normalize_voice_id",
    "parse_voice_id",
    "resolve_voice_id",
]

VOICE_ID_ENV = "FISH_VOICE_ID"
VOICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

#: Last-resort voice id shipped with the project.  Intentionally empty: a
#: personal voice id must never ship to friends (see tools/build_release.py).
DEFAULT_VOICE_ID = ""

VOICE_SETUP_HINT = (
    "Voice not set up: add voice_id (the fish.audio voice id) to "
    "config/personality.json or FISH_VOICE_ID to .env, then restart."
)


def _extract_from_url(text: str) -> str:
    """Return the last path segment of a fish.audio URL (or "")."""
    url = text if "://" in text else "https://" + text
    try:
        parsed = urlparse(url)
    except ValueError:
        return ""
    segments = [unquote(seg) for seg in parsed.path.split("/") if seg]
    for segment in reversed(segments):
        if VOICE_ID_PATTERN.fullmatch(segment):
            return segment
    return ""


def normalize_voice_id(raw: object) -> str:
    """Return a valid voice id from *raw*, or "".

    Whitespace is stripped and a pasted fish.audio URL is reduced to its id.
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    if "://" in text or text.lower().startswith(("fish.audio", "www.fish.audio")):
        text = _extract_from_url(text)
    return text if VOICE_ID_PATTERN.fullmatch(text) else ""


def parse_voice_id(raw: object) -> Tuple[str, str]:
    """Return ``(voice_id, problem)``; ``problem`` is "" when valid."""
    text = str(raw or "").strip()
    if not text:
        return "", "missing"
    voice_id = normalize_voice_id(text)
    if voice_id:
        return voice_id, ""
    shown = text if len(text) <= 80 else text[:77] + "..."
    return "", (
        f"invalid voice id {shown!r}: expected 1-128 characters from "
        "A-Z a-z 0-9 _ - (a fish.audio voice URL is also accepted)"
    )


def resolve_voice_id(
    sources: Iterable[Tuple[str, object]],
) -> Tuple[str, str, str]:
    """Resolve the first configured source in priority order.

    ``sources`` is an iterable of ``(label, value)`` pairs, highest priority
    first.  Returns ``(voice_id, source_label, problem)``.  A configured but
    invalid higher-priority value is reported instead of silently falling
    through to a lower one, so typos stay visible.
    """
    for label, value in sources:
        if not str(value or "").strip():
            continue
        voice_id, problem = parse_voice_id(value)
        if problem:
            return "", label, problem
        return voice_id, label, ""
    return "", "", "missing"
