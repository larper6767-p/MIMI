"""One-screen health report: ``python -m src.doctor`` / ``run.bat --doctor``.

Every check prints a coloured OK / WARN / FAIL / SKIP line with a short,
actionable detail.  Network calls are opt-in (``--tts``, ``--llm``) so the
default run is fast and offline.  The process exits non-zero when a **required**
check is red.

Nothing here imports Qt or starts audio playback unless asked.
"""
from __future__ import annotations

import argparse
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

# Keep the pygame support banner out of the table.
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

OK, WARN, FAIL, SKIP = "ok", "warn", "fail", "skip"
_REQUIRED_FAIL = FAIL

_GREEN = "\x1b[32m"
_RED = "\x1b[31m"
_YELLOW = "\x1b[33m"
_DIM = "\x1b[2m"
_RESET = "\x1b[0m"

_STYLE = {
    OK: _GREEN,
    WARN: _YELLOW,
    FAIL: _RED,
    SKIP: _DIM,
}
_LABEL = {OK: "OK", WARN: "WARN", FAIL: "FAIL", SKIP: "SKIP"}


@dataclass
class Check:
    """One row of the report."""

    name: str
    status: str
    detail: str = ""
    required: bool = True

    @property
    def blocks_exit(self) -> bool:
        return bool(self.required and self.status == _REQUIRED_FAIL)


# ── environment / config ─────────────────────────────────────────────────────

def load_env(root: Path = ROOT) -> Dict[str, str]:
    """Return the process environment after loading ``.env`` (if available)."""
    try:
        from dotenv import load_dotenv
        load_dotenv(root / ".env")
        load_dotenv()
    except Exception:
        pass
    return dict(os.environ)


def _masked(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return "unset"
    if value.startswith("your_") or value.endswith("_here"):
        return "placeholder (not a real key)"
    return f"set ({len(value)} chars)"


def check_env_keys(env: Optional[Dict[str, str]] = None) -> List[Check]:
    env = load_env() if env is None else env
    out = []
    fish = (env.get("FISH_API_KEY") or "").strip()
    if not fish or fish.startswith("your_") or fish.endswith("_here"):
        out.append(Check("FISH_API_KEY", FAIL,
                         "missing or placeholder in .env - add your fish.audio key",
                         required=True))
    else:
        out.append(Check("FISH_API_KEY", OK, _masked(fish), required=True))

    gemini = (env.get("GEMINI_API_KEY") or "").strip()
    if not gemini or gemini.startswith("your_") or gemini.endswith("_here"):
        out.append(Check("GEMINI_API_KEY", WARN,
                         "not set - Gemini is unavailable and the Ollama fallback must work",
                         required=False))
    else:
        out.append(Check("GEMINI_API_KEY", OK, _masked(gemini), required=False))
    return out


def check_voice_id(
    env: Optional[Dict[str, str]] = None,
    personality_path: Optional[Path] = None,
) -> Check:
    """Voice id validity, using the same resolver the app uses."""
    env = load_env() if env is None else env
    from core.voice_id import (
        DEFAULT_VOICE_ID, VOICE_ID_ENV, resolve_voice_id,
    )

    personality_voice = ""
    path = Path(personality_path or (ROOT / "config" / "personality.json"))
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        personality_voice = str(raw.get("voice_id") or "")
    except Exception:
        personality_voice = ""

    voice_id, source, problem = resolve_voice_id([
        (VOICE_ID_ENV, env.get(VOICE_ID_ENV, "")),
        ("config/personality.json voice_id", personality_voice),
        ("preset default", DEFAULT_VOICE_ID),
    ])
    if voice_id:
        return Check("voice id", OK, f"{voice_id} (from {source})", required=True)
    if problem == "missing":
        allow_default = (env.get("FISH_DEFAULT_VOICE_FALLBACK", "")
                         .strip().lower() in ("1", "true", "yes", "on"))
        if allow_default:
            return Check(
                "voice id", WARN,
                "not set - Fish Audio's default voice will be used",
                required=False)
        return Check(
            "voice id", FAIL,
            "not set - add \"voice_id\" to config/personality.json "
            "or FISH_VOICE_ID to .env", required=True)
    return Check("voice id", FAIL, problem, required=True)


def check_tts_model(model: str) -> Check:
    try:
        from core.config import SUPPORTED_TTS_MODELS as known
    except Exception:  # core.config stubbed/unavailable: keep the check useful
        known = ("speech-1.5", "speech-1.6", "s1", "s2-pro", "s3-pro-free")
    model = (model or "").strip()
    if not model:
        return Check("tts model", WARN, "no model configured", required=False)
    if model in known:
        return Check("tts model", OK, model, required=False)
    return Check(
        "tts model", WARN,
        f"{model!r} is not declared by fish-audio-sdk 1.3.0 "
        f"(known: {', '.join(known)}); the server may still "
        "accept it", required=False)


# ── network probes (opt-in) ──────────────────────────────────────────────────

def _http_get(url: str, timeout: float) -> Tuple[int, bytes]:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "evelyn-doctor"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status), resp.read()


def _http_post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str],
                    timeout: float) -> Tuple[int, bytes]:
    import urllib.request
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json",
                                 "User-Agent": "evelyn-doctor", **headers},
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return int(resp.status), resp.read()


def _safe_detail(text: Any, key: str = "") -> str:
    """Redact API keys and bearer tokens from any doctor detail."""
    out = str(text or "")
    secret = (key or "").strip()
    if secret:
        out = out.replace(secret, "[redacted]")
    out = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+",
                 r"\1[redacted]", out)
    out = re.sub(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+",
                 "Bearer [redacted]", out)
    out = re.sub(r"\b(?:csk|sk)-[A-Za-z0-9._\-]{8,}", "[redacted]", out)
    return out


def _ollama_name_norm(name: str) -> str:
    value = str(name or "").strip().lower()
    if value and ":" not in value.split("/")[-1]:
        value += ":latest"
    return value


def check_ollama(timeout: float = 1.5,
                 get: Optional[Callable[[str, float], Tuple[int, bytes]]] = None,
                 model: Optional[str] = None) -> Check:
    """Is a local Ollama fallback listening, and is its configured model installed?"""
    get = get or _http_get
    base = (os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
    try:
        status, body = get(f"{base}/api/tags", timeout)
        data = json.loads(body or b"{}")
        all_names = [
            str(m.get("name") or m.get("model") or "?")
            for m in data.get("models", []) if isinstance(m, dict)
        ]
        models = all_names[:4]
        detail = f"{len(data.get('models', []))} model(s)"
        if models:
            detail += ": " + ", ".join(models)
        check_status = OK if status == 200 else WARN
        if model and status == 200:
            wanted = _ollama_name_norm(model)
            if not any(_ollama_name_norm(name) == wanted for name in all_names):
                check_status = WARN
                detail += (
                    f"; configured model {model!r} is not installed - "
                    f"run: ollama pull {model}"
                )
            else:
                detail += f"; configured model {model!r} is installed"
        return Check("ollama reachable", check_status, detail, required=False)
    except Exception as e:
        return Check("ollama reachable", WARN,
                     f"not reachable at {base} ({type(e).__name__})",
                     required=False)


def check_gemini(key: str, model: str, timeout: float = 10.0,
                 post: Optional[Callable[..., Tuple[int, bytes]]] = None) -> Check:
    """One tiny Gemini request (opt-in ``--llm``). Never prints the API key."""
    post = post or _http_post_json
    if not (key or "").strip():
        return Check("gemini reachable", SKIP, "no GEMINI_API_KEY",
                     required=False)
    model = (model or "gemini-3.5-flash").strip() or "gemini-3.5-flash"
    try:
        status, body = post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            {
                "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
                "generationConfig": {"maxOutputTokens": 1},
            },
            {"x-goog-api-key": key}, timeout)
        if status == 200:
            return Check("gemini reachable", OK, f"model {model} answered",
                         required=True)
        snippet = _safe_detail(
            (body or b"").decode("utf-8", errors="replace"), key)[:160]
        return Check("gemini reachable", FAIL,
                     f"HTTP {status}: {snippet}", required=True)
    except Exception as e:
        http_code = getattr(e, "code", None)
        reason = getattr(e, "reason", None)
        if isinstance(http_code, int):
            detail = f"HTTP {http_code}"
            if reason:
                detail += f": {_safe_detail(reason, key)}"
            return Check("gemini reachable", FAIL, detail, required=True)
        return Check("gemini reachable", FAIL,
                     _safe_detail(f"{type(e).__name__}: {e}", key),
                     required=True)


def check_tts_live(
    api_key: str,
    voice_id: str,
    model: str,
    *,
    play: bool = False,
    client: Any = None,
    tmp_dir: Optional[Path] = None,
    play_file: Optional[Callable[[Path], str]] = None,
) -> Check:
    """A real one-sentence Fish Audio call (opt-in ``--tts``)."""
    if not (api_key or "").strip():
        return Check("tts live", FAIL, "no FISH_API_KEY", required=True)
    text = "Hi, this is a voice check."
    try:
        if client is None:
            from fishaudio import FishAudio
            client = FishAudio(api_key=api_key, timeout=60.0)
        kwargs: Dict[str, Any] = {"text": text, "model": model, "format": "wav"}
        if voice_id:
            kwargs["reference_id"] = voice_id
        data = client.tts.convert(**kwargs)
        if not isinstance(data, (bytes, bytearray)) or not data:
            return Check("tts live", FAIL, "empty audio response", required=True)
        target = Path(tmp_dir or tempfile.gettempdir())
        target.mkdir(parents=True, exist_ok=True)
        path = target / f"evelyn_tts_check_{int(time.time())}.wav"
        path.write_bytes(bytes(data))
        seconds = _wav_seconds(bytes(data))
        detail = f"{len(data)} bytes"
        if seconds is not None:
            detail += f", {seconds:.2f}s"
        detail += f", saved {path}"
        if play:
            player = play_file or _play_wav
            note = player(path)
            if note:
                detail += f" ({note})"
        return Check("tts live", OK, detail, required=True)
    except Exception as e:
        return Check("tts live", FAIL, f"{type(e).__name__}: {e}", required=True)


def _wav_seconds(data: bytes) -> Optional[float]:
    """Duration of WAV bytes, tolerating streamed (placeholder) chunk sizes."""
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            frames = wav.getnframes()
            rate = wav.getframerate() or 1
            block = (wav.getsampwidth() or 2) * (wav.getnchannels() or 1)
            # A streamed WAV can claim ~2^31 frames; reject impossible sizes.
            if 0 < frames * block <= len(data):
                seconds = frames / float(rate)
                if seconds <= 600:
                    return seconds
    except Exception:
        pass
    try:
        if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            channels = int.from_bytes(data[22:24], "little") or 1
            rate = int.from_bytes(data[24:28], "little") or 1
            bits = int.from_bytes(data[34:36], "little") or 16
            idx = data.find(b"data")
            if idx != -1:
                payload = len(data) - (idx + 8)
                seconds = payload / float(rate * channels * max(1, bits // 8))
                return seconds if seconds <= 600 else None
    except Exception:
        pass
    return None


def _play_wav(path: Path) -> str:
    try:
        if os.name == "nt":
            import winsound
            winsound.PlaySound(str(path), winsound.SND_FILENAME)
            return "played"
        import pygame
        pygame.mixer.init()
        pygame.mixer.music.load(str(path))
        pygame.mixer.music.play()
        return "played"
    except Exception as e:
        return f"could not play: {e}"


# ── local assets / runtime ───────────────────────────────────────────────────

def check_whisper(
    model_name: str = "auto",
    cache_dir: Optional[Path] = None,
    resolve: Optional[Callable[[], Tuple[str, str, str]]] = None,
) -> Check:
    """Is the faster-whisper model already downloaded?"""
    try:
        if resolve is None:
            from core.config import Config
            resolve = Config().resolve_whisper_settings
        name, _device, _compute = resolve()
        name = model_name if model_name and model_name != "auto" else name
    except Exception as e:
        return Check("whisper cached", WARN,
                     f"could not resolve model name: {e}", required=False)

    if cache_dir is None:
        hub = os.environ.get("HF_HOME") or os.environ.get("HUGGINGFACE_HUB_CACHE")
        if hub:
            cache_dir = Path(hub) / "hub" if Path(hub).name != "hub" else Path(hub)
        else:
            cache_dir = Path.home() / ".cache" / "huggingface" / "hub"
    cache_dir = Path(cache_dir)
    token = str(name).lower().replace("faster-whisper-", "")
    try:
        repos = [p.name for p in cache_dir.iterdir()
                 if p.is_dir() and "faster-whisper" in p.name.lower()]
    except Exception:
        repos = []
    if not repos:
        return Check("whisper cached", FAIL,
                     f"no faster-whisper model in {cache_dir} - run the app once "
                     "online to download it", required=True)
    match = [r for r in repos if token and token in r.lower()]
    if match or "auto" in str(name).lower():
        return Check("whisper cached", OK, match[0] if match else repos[0],
                     required=True)
    return Check("whisper cached", WARN,
                 f"{name!r} not found; cached: {', '.join(sorted(repos)[:3])}",
                 required=False)


def _is_lfs_pointer(path: Path) -> bool:
    try:
        if path.stat().st_size > 1024:
            return False
        head = path.read_bytes()[:200]
        return head.startswith(b"version https://git-lfs")
    except OSError:
        return False


def check_vrm_asset(root: Path = ROOT) -> Check:
    characters = Path(root) / "characters"
    files = sorted(characters.rglob("*.vrm")) if characters.is_dir() else []
    if not files:
        return Check("VRM asset", FAIL,
                     "no characters/**/*.vrm - add the model or run git lfs pull",
                     required=True)
    pointers = [p for p in files if _is_lfs_pointer(p)]
    real = [p for p in files if p not in pointers]
    rel = lambda p: str(p.relative_to(root))  # noqa: E731
    if not real:
        return Check("VRM asset", FAIL,
                     f"{rel(pointers[0])} is a Git LFS pointer - run: git lfs pull",
                     required=True)
    biggest = max(real, key=lambda p: p.stat().st_size)
    detail = f"{rel(biggest)} ({biggest.stat().st_size // (1024 * 1024)} MB)"
    if pointers:
        detail += f"; {len(pointers)} LFS pointer(s) need git lfs pull"
    return Check("VRM asset", OK, detail, required=True)


def check_renderers(root: Path = ROOT) -> Check:
    """Which renderers can actually run on this machine?"""
    root = Path(root)
    available = []
    if (root / "web" / "vrm" / "index.html").is_file():
        available.append("vrm")
    if importlib.util.find_spec("live2d") is not None:
        available.append("live2d")
    if (root / "characters" / "marin").is_dir():
        available.append("sprite")
    if not available:
        return Check("renderer", FAIL,
                     "none of vrm/live2d/sprite are available", required=True)
    detail = ", ".join(available)
    if "vrm" not in available:
        return Check("renderer", WARN, detail + " (VRM is primary)", required=False)
    return Check("renderer", OK, detail, required=True)


def _device_rows(devices: Optional[Sequence[Dict[str, Any]]] = None
                 ) -> List[Dict[str, Any]]:
    if devices is not None:
        return list(devices)
    try:
        import sounddevice as sd
        return list(sd.query_devices())
    except Exception:
        return []


def check_audio_devices(
    devices: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Check]:
    rows = _device_rows(devices)
    if not rows:
        return [
            Check("audio output", FAIL,
                  "no output device (sounddevice/PortAudio unavailable)",
                  required=True),
            Check("audio input", FAIL,
                  "no microphone (sounddevice/PortAudio unavailable)",
                  required=True),
        ]
    outs = [d for d in rows if int(d.get("max_output_channels", 0)) > 0]
    ins = [d for d in rows if int(d.get("max_input_channels", 0)) > 0]
    out_check = (Check("audio output", OK, str(outs[0].get("name", "?")),
                       required=True) if outs else
                 Check("audio output", FAIL, "no output device", required=True))
    in_check = (Check("audio input", OK, str(ins[0].get("name", "?")),
                      required=True) if ins else
                Check("audio input", FAIL, "no microphone", required=True))
    return [out_check, in_check]


def check_data_dir(path: Optional[Path] = None) -> Check:
    try:
        if path is None:
            from core.config import Config
            path = Config().state_dir
        target = Path(path)
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".doctor_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return Check("data dir writable", OK, str(target), required=True)
    except Exception as e:
        return Check("data dir writable", FAIL, f"{path}: {e}", required=True)


def check_config(factory: Optional[Callable[[], Any]] = None) -> Check:
    try:
        factory = factory or (lambda: __import__("core.config", fromlist=["Config"]).Config())
        cfg = factory()
        name = (getattr(cfg, "persona", {}) or {}).get("name", "?")
        primary = getattr(
            cfg, "llm_provider", getattr(cfg, "llm_primary_provider", None))
        if primary == "gemini":
            model = getattr(cfg, "gemini_model", "?")
        else:
            model = getattr(cfg, "local_model", "?")
        fallback = getattr(cfg, "llm_fallback_enabled", None)
        extra = ""
        if primary is not None:
            extra += f", primary {primary}"
        if fallback is not None:
            extra += f", fallback {'on' if fallback else 'off'}"
        return Check("config", OK, f"persona {name!r}, brain {model}{extra}",
                     required=True)
    except Exception as e:
        return Check("config", FAIL, f"{type(e).__name__}: {e}", required=True)


def check_protocol(root: Path = ROOT,
                   read_js: Optional[Callable[[Path], str]] = None) -> Check:
    try:
        from avatar.vrm_protocol import PROTOCOL_VERSION
    except Exception as e:
        return Check("protocol", FAIL, f"cannot import protocol: {e}", required=True)
    js_path = Path(root) / "web" / "vrm" / "avatar.js"
    try:
        text = read_js(js_path) if read_js else js_path.read_text(
            encoding="utf-8", errors="replace")
    except Exception as e:
        return Check("protocol", WARN, f"Python protocol {PROTOCOL_VERSION}; "
                     f"avatar.js unreadable ({e})", required=False)
    match = re.search(r"protocol\s*:\s*(\d+)", text)
    if not match:
        return Check("protocol", WARN,
                     f"Python protocol {PROTOCOL_VERSION}; no version in avatar.js",
                     required=False)
    js_version = int(match.group(1))
    if js_version != int(PROTOCOL_VERSION):
        return Check("protocol", FAIL,
                     f"Python {PROTOCOL_VERSION} != web {js_version}", required=True)
    return Check("protocol", OK, f"v{PROTOCOL_VERSION} (Python and web agree)",
                 required=True)


# ── report ───────────────────────────────────────────────────────────────────

def use_colour(stream: Any = None, mode: str = "auto") -> bool:
    if mode == "always":
        return True
    if mode == "never":
        return False
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def _enable_windows_ansi() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        pass


def format_report(checks: Sequence[Check], *, colour: bool = False,
                  title: str = "Evelyn doctor") -> str:
    width = max([len(c.name) for c in checks] + [5])
    lines = [f"{title} - {time.strftime('%Y-%m-%d %H:%M')}",
             f"{'STATUS':<5}  {'CHECK':<{width}}  DETAIL"]
    for check in checks:
        label = _LABEL.get(check.status, check.status.upper())
        line = f"{label:<5}  {check.name:<{width}}  {check.detail}"
        if not check.required and check.status == WARN:
            line += "  [optional]"
        if colour:
            line = _STYLE.get(check.status, "") + line + _RESET
        lines.append(line)
    ok = sum(1 for c in checks if c.status == OK)
    warn = sum(1 for c in checks if c.status == WARN)
    fail = sum(1 for c in checks if c.status == FAIL)
    skip = sum(1 for c in checks if c.status == SKIP)
    lines.append("")
    summary = f"{ok} ok, {warn} warn, {fail} failed, {skip} skipped"
    blocking = [c for c in checks if c.blocks_exit]
    if blocking:
        summary += f" - {len(blocking)} required failure(s): " + \
                   ", ".join(c.name for c in blocking)
    lines.append(summary)
    return "\n".join(lines)


def run_checks(
    *,
    root: Path = ROOT,
    env: Optional[Dict[str, str]] = None,
    with_tts: bool = False,
    play: bool = False,
    with_llm: bool = False,
    timeout: float = 10.0,
    personality_path: Optional[Path] = None,
    config: Any = None,
    devices: Optional[Sequence[Dict[str, Any]]] = None,
    tts_client: Any = None,
    play_file: Optional[Callable[[Path], str]] = None,
) -> List[Check]:
    """Run every check and return the rows (no printing)."""
    env = load_env(root) if env is None else env
    if config is None:
        try:
            from core.config import Config
            config = Config(config_dir=Path(root) / "config",
                            state_dir=Path(root) / "state")
        except Exception:
            config = None

    checks: List[Check] = []
    checks.extend(check_env_keys(env))
    checks.append(check_voice_id(env, personality_path))
    checks.append(check_tts_model(getattr(config, "tts_model", "") or ""))

    # Local runtime first: it explains most network failures.
    if config is None:
        checks.append(Check("config", FAIL, "Config() failed to load", required=True))
    else:
        checks.append(check_config(factory=lambda: config))
    checks.append(check_data_dir(
        getattr(config, "state_dir", None) or (Path(root) / "state")))
    resolve = (getattr(config, "resolve_whisper_settings", None)
               if config is not None else None)
    checks.append(check_whisper(getattr(config, "whisper_model", "auto"),
                                resolve=resolve))
    checks.append(check_vrm_asset(root))
    checks.append(check_renderers(root))
    checks.extend(check_audio_devices(devices))
    checks.append(check_protocol(root))

    if with_llm:
        checks.append(check_gemini(env.get("GEMINI_API_KEY", ""),
                                   getattr(config, "gemini_model", "gemini-3.5-flash"),
                                   timeout=timeout))
    checks.append(check_ollama(
        timeout=min(timeout, 2.0),
        model=(getattr(config, "local_model", None)
               if config is not None else None),
    ))

    if with_tts:
        checks.append(check_tts_live(
            env.get("FISH_API_KEY", ""),
            getattr(config, "voice_id", "") or "",
            getattr(config, "tts_model", "") or "",
            play=play, client=tts_client, play_file=play_file))
    return checks


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.doctor",
        description="Check Evelyn's setup and print a green/red table.")
    parser.add_argument("--tts", action="store_true",
                        help="make one real Fish Audio call (saves a wav)")
    parser.add_argument("--play", action="store_true",
                        help="play the --tts sample aloud")
    parser.add_argument("--llm", action="store_true",
                        help="make one tiny Gemini request")
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--color", choices=("auto", "always", "never"),
                        default="auto")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable output")
    args = parser.parse_args(argv)

    import logging
    if not args.json:
        # The table is the report: keep Config()'s startup log lines out of it.
        logging.disable(logging.CRITICAL)
    try:
        checks = run_checks(with_tts=args.tts, play=args.play,
                            with_llm=args.llm, timeout=args.timeout)
    finally:
        logging.disable(logging.NOTSET)
    if args.json:
        print(json.dumps([c.__dict__ for c in checks], indent=2))
    else:
        colour = use_colour(mode=args.color)
        if colour:
            _enable_windows_ansi()
        print(format_report(checks, colour=colour))
    return 1 if any(c.blocks_exit for c in checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
