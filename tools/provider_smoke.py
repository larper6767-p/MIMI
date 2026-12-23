"""Live provider smoke test: one Gemini streamed reply + one Fish TTS clip.

Uses the real ``.env`` and network, so it is a manual diagnostic rather than
part of the test suite.  Prints time-to-first-token (Gemini) and
time-to-first-audio-byte (Fish ``s3-pro-free``), plus any redacted error.

Run:
    .venv\\Scripts\\python.exe tools\\provider_smoke.py

No API key is ever printed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# Load the user's real .env before importing modules that read credentials.
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    load_dotenv()
except Exception:
    pass

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash"
DEFAULT_TTS_MODEL = "s3-pro-free"


def _redact(value: Any) -> str:
    try:
        from core.model import redact_secrets
        return redact_secrets(value)
    except Exception:
        return str(value)


def _voice_id() -> str:
    try:
        from core.voice_id import resolve_voice_id
    except Exception:
        return (os.environ.get("FISH_VOICE_ID") or "").strip()
    personality = ROOT / "config" / "personality.json"
    local = ROOT / "config" / "personality.local.json"
    path = local if local.is_file() else personality
    personality_voice = ""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        personality_voice = str(raw.get("voice_id") or "")
    except Exception:
        pass
    voice_id, _source, _problem = resolve_voice_id([
        ("FISH_VOICE_ID", os.environ.get("FISH_VOICE_ID")),
        ("personality.json", personality_voice),
    ])
    return voice_id


def run_gemini_smoke(
    model: str = DEFAULT_GEMINI_MODEL,
    *,
    thinking_level: str = "low",
    prompt: str = "Say a short hello in one sentence.",
    interface: Any = None,
) -> Dict[str, Any]:
    """Stream one short Gemini reply and measure time-to-first-token."""
    result: Dict[str, Any] = {
        "ok": False,
        "model": model,
        "time_to_first_token_ms": None,
        "total_ms": None,
        "reply": "",
        "error": "",
    }
    started = time.perf_counter()
    try:
        if interface is None:
            from core.model import ModelInterface
            interface = ModelInterface(
                model_name=model,
                primary_provider="gemini",
                gemini_model=model,
                gemini_thinking_level=thinking_level,
                max_tokens=64,
                stop=[],
                fallback_enabled=False,
            )
        first_at: Optional[float] = None
        pieces = []
        for chunk in interface.stream_chat([
            {"role": "user", "content": prompt},
        ]):
            text = ""
            try:
                text = str(chunk["message"]["content"])
            except Exception:
                text = ""
            if not text:
                continue
            if first_at is None:
                first_at = time.perf_counter()
            pieces.append(text)
        finished = time.perf_counter()
        result["reply"] = "".join(pieces).strip()
        result["total_ms"] = round((finished - started) * 1000.0, 1)
        if first_at is not None:
            result["time_to_first_token_ms"] = round((first_at - started) * 1000.0, 1)
        if not result["reply"]:
            result["error"] = "Gemini returned an empty response"
        else:
            result["ok"] = True
    except Exception as exc:
        result["total_ms"] = round((time.perf_counter() - started) * 1000.0, 1)
        msg = getattr(exc, "user_message", None) or str(exc)
        result["error"] = _redact(msg or type(exc).__name__)
    return result


def run_fish_smoke(
    model: str = DEFAULT_TTS_MODEL,
    *,
    text: str = "Hi, this is a quick voice check.",
    voice_id: Optional[str] = None,
    timeout: float = 60.0,
    client: Any = None,
) -> Dict[str, Any]:
    """Stream one Fish Audio clip and measure time-to-first-audio-byte."""
    result: Dict[str, Any] = {
        "ok": False,
        "model": model,
        "voice_id_used": False,
        "time_to_first_audio_byte_ms": None,
        "total_ms": None,
        "bytes": 0,
        "error": "",
    }
    started = time.perf_counter()
    try:
        if client is None:
            api_key = (os.environ.get("FISH_API_KEY") or "").strip()
            if not api_key or api_key.startswith("your_") or api_key.endswith("_here"):
                raise RuntimeError(
                    "FISH_API_KEY not found in environment. Add it to .env.")
            from fishaudio import FishAudio
            client = FishAudio(api_key=api_key, timeout=timeout)
        chosen_voice = voice_id if voice_id is not None else _voice_id()
        kwargs: Dict[str, Any] = {"text": text, "model": model}
        if chosen_voice:
            kwargs["reference_id"] = chosen_voice
            result["voice_id_used"] = True
        # Deliberately no latency argument: Fish's default/auto latency is used.
        first_at: Optional[float] = None
        total_bytes = 0
        stream = client.tts.stream(**kwargs)
        for chunk in stream:
            if not chunk:
                continue
            data = bytes(chunk)
            if not data:
                continue
            if first_at is None:
                first_at = time.perf_counter()
            total_bytes += len(data)
        finished = time.perf_counter()
        result["bytes"] = total_bytes
        result["total_ms"] = round((finished - started) * 1000.0, 1)
        if first_at is not None:
            result["time_to_first_audio_byte_ms"] = round(
                (first_at - started) * 1000.0, 1)
        if total_bytes <= 0:
            result["error"] = "Fish Audio returned no audio bytes"
        else:
            result["ok"] = True
    except Exception as exc:
        result["total_ms"] = round((time.perf_counter() - started) * 1000.0, 1)
        result["error"] = _redact(getattr(exc, "user_message", None) or exc)
    return result


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Live Gemini + Fish TTS smoke test using .env (prints timing and errors).")
    parser.add_argument(
        "--gemini-model",
        default=os.environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL,
    )
    parser.add_argument("--thinking-level", default="low")
    parser.add_argument("--tts-model", default=DEFAULT_TTS_MODEL)
    parser.add_argument("--prompt", default="Say a short hello in one sentence.")
    parser.add_argument("--tts-text", default="Hi, this is a quick voice check.")
    args = parser.parse_args(argv)

    print("Provider smoke test using .env (API keys are never printed).")
    gemini = run_gemini_smoke(
        args.gemini_model,
        thinking_level=args.thinking_level,
        prompt=args.prompt,
    )
    if gemini["ok"]:
        print(
            f"Gemini: ok model={gemini['model']} "
            f"time-to-first-token={gemini['time_to_first_token_ms']} ms "
            f"total={gemini['total_ms']} ms reply={gemini['reply']!r}"
        )
    else:
        print(f"Gemini: ERROR model={gemini['model']} {gemini['error']}")

    fish = run_fish_smoke(args.tts_model, text=args.tts_text)
    if fish["ok"]:
        print(
            f"Fish: ok model={fish['model']} "
            f"time-to-first-audio-byte={fish['time_to_first_audio_byte_ms']} ms "
            f"total={fish['total_ms']} ms bytes={fish['bytes']} "
            f"voice_id_used={fish['voice_id_used']}"
        )
    else:
        print(f"Fish: ERROR model={fish['model']} {fish['error']}")

    return 0 if gemini["ok"] and fish["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
