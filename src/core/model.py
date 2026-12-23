"""LLM interface: Gemini, Cerebras cloud, or Ollama local, with streaming,
summarization, and retry.

Automatic provider fallback follows Gemini -> Cerebras -> Ollama (only
configured providers).  It is used for auth, payment/quota, permission,
rate-limit, server, timeout and connection errors, and for Gemini's
safety-blocked/empty responses — but only before the first chunk of a reply
has been emitted, so a provider is never switched mid-reply.
"""
import errno
import os
import re
import logging
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple, Generator, Any

import ollama
from cerebras.cloud.sdk import Cerebras
from dotenv import load_dotenv

try:  # optional at import time so the fake-client tests and minimal installs work
    from google import genai
    from google.genai import types as genai_types
except Exception:  # pragma: no cover - exercised only when package is absent
    genai = None
    genai_types = None

from body_tags import resolve_mood

load_dotenv()

logger = logging.getLogger(__name__)

# Cerebras accepts at most four stop sequences.  The character card carries
# five; trim deterministically and report the truncation once at INFO instead
# of emitting a scary warning on every launch.
CEREBRAS_STOP_LIMIT = 4
# Gemini accepts up to five stop sequences; it must NOT inherit Cerebras's cap.
GEMINI_STOP_LIMIT = 5

# Gemini defaults.  Temperature/top_p/top_k are intentionally not sent to
# Gemini 3.x: Google asks callers to leave those defaults untouched.
GEMINI_DEFAULT_MODEL = "gemini-3.5-flash"
GEMINI_THINKING_LEVELS = ("minimal", "low", "medium", "high")
GEMINI_DEFAULT_THINKING_LEVEL = "low"

# Built-in google-genai retry/backoff configuration.  The SDK retries 429/5xx
# before surfacing the error; after those attempts stream_chat falls back for
# that turn to the next configured provider.
GEMINI_RETRY_ATTEMPTS = 3
GEMINI_RETRY_INITIAL_DELAY_S = 1.0
GEMINI_RETRY_MAX_DELAY_S = 8.0

# Cooldowns before retrying Cerebras after an eligible failure.  Auth/billing
# errors are unlikely to clear in a minute, so they wait longer.
CEREBRAS_COOLDOWN_AUTH_S = 900.0
CEREBRAS_COOLDOWN_TRANSIENT_S = 60.0

OLLAMA_DEFAULT_HOST = "http://127.0.0.1:11434"


def cap_stop_sequences(stop: Optional[List[str]],
                       limit: int = CEREBRAS_STOP_LIMIT) -> List[str]:
    """Deduplicate and cap provider stop sequences, preserving order."""
    out: List[str] = []
    seen = set()
    for raw in stop or []:
        if not isinstance(raw, str):
            continue
        item = raw
        if not item or item in seen:
            continue
        seen.add(item)
        out.append(item)
        if len(out) >= max(1, int(limit)):
            break
    return out


SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
# Same boundary, but a terminator at end-of-buffer counts too (streaming TTS
# should not wait for the next token just to discover the sentence ended).
_SENTENCE_END_EAGER = re.compile(r"(?<=[.!?…])(?:\s+|$)")


# ── Graceful error messages in Evelyn's voice ─────────────────────────────────
_FALLBACK_MESSAGES = [
    "Ugh, my brain just glitched out. Try again?",
    "Okay that definitely didn't work. One more time?",
    "Something broke up there, sorry! What were you saying?",
]
_fallback_idx = 0


def next_fallback() -> str:
    """Legacy helper retained for old callers/stubs; new code uses user_error_message."""
    global _fallback_idx
    msg = _FALLBACK_MESSAGES[_fallback_idx % len(_FALLBACK_MESSAGES)]
    _fallback_idx += 1
    return msg


# ── Secret safety ─────────────────────────────────────────────────────────────

def redact_secrets(value: Any) -> str:
    """Return text safe to log/display: never include API keys or bearer tokens."""
    text = str(value)
    keys = []
    for name, val in os.environ.items():
        if (name.endswith("_API_KEY") or name.endswith("_TOKEN")
                or name.endswith("_SECRET")):
            v = (val or "").strip()
            if len(v) >= 4:
                keys.append(v)
    for key in sorted(set(keys), key=len, reverse=True):
        text = text.replace(key, "[redacted]")
    text = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+",
                  r"\1[redacted]", text)
    text = re.sub(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+",
                  "Bearer [redacted]", text)
    text = re.sub(r"\b(?:csk|sk)-[A-Za-z0-9._\-]{8,}", "[redacted]", text)
    return text


# ── Provider error classification ─────────────────────────────────────────────

@dataclass
class ProviderFailure:
    provider: str
    kind: str
    label: str
    status_code: Optional[int]
    eligible: bool
    cooldown_s: float = 0.0
    detail: str = ""

    @property
    def notice_key(self) -> str:
        return f"{self.provider}:{self.kind}:{self.status_code}"


class ProviderResponseError(RuntimeError):
    """Provider returned a blocked/empty response rather than usable text."""

    def __init__(self, label: str, *, kind: str = "empty_response"):
        super().__init__(label)
        self.label = redact_secrets(label)
        self.kind = kind


def _provider_name(provider: str) -> str:
    return {
        "gemini": "Gemini",
        "cerebras": "Cerebras",
        "ollama": "Ollama",
    }.get(str(provider or "").strip().lower(), str(provider or "Provider").capitalize())


def _api_key_configured(env_name: str) -> bool:
    value = (os.environ.get(env_name) or "").strip()
    return bool(value and not value.startswith("your_") and not value.endswith("_here"))


def normalize_gemini_thinking_level(value: Any) -> str:
    level = str(value or "").strip().lower()
    return level if level in GEMINI_THINKING_LEVELS else GEMINI_DEFAULT_THINKING_LEVEL


def _content_text(value: Any) -> str:
    """Plain text from a string or OpenAI-style content-parts list."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        out: List[str] = []
        for item in value:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict) and item.get("type") in (None, "text"):
                text = item.get("text")
                if text is not None:
                    out.append(str(text))
        return "\n".join(out)
    return str(value)


def _gemini_parts(content: Any) -> List[Dict[str, Any]]:
    """Convert OpenAI-style message content to Gemini part dicts."""
    if isinstance(content, str) or content is None:
        return [{"text": str(content or "")}]
    if not isinstance(content, list):
        return [{"text": str(content)}]
    parts: List[Dict[str, Any]] = []
    for item in content:
        if isinstance(item, str):
            parts.append({"text": item})
            continue
        if not isinstance(item, dict):
            parts.append({"text": str(item)})
            continue
        inline = item.get("inline_data") or item.get("inlineData")
        if inline:
            if isinstance(inline, dict):
                data = inline.get("data", "")
                mime = inline.get("mime_type") or inline.get("mimeType") or "image/png"
            else:
                data = getattr(inline, "data", "")
                mime = getattr(inline, "mime_type", None) or "image/png"
            if isinstance(data, (bytes, bytearray)):
                import base64
                data = base64.b64encode(bytes(data)).decode("ascii")
            parts.append({"inline_data": {
                "mime_type": str(mime or "image/png"),
                "data": str(data or ""),
            }})
            continue
        if item.get("type") == "image_url":
            import base64
            image = item.get("image_url") or {}
            url = image.get("url", "") if isinstance(image, dict) else str(image)
            if url.startswith("data:") and "," in url:
                header, data = url.split(",", 1)
                mime = header[5:].split(";", 1)[0] or "image/png"
                parts.append({"inline_data": {"mime_type": mime, "data": data}})
            elif url:
                parts.append({"file_data": {"file_uri": url, "mime_type": "image/png"}})
            continue
        if "text" in item:
            parts.append({"text": str(item.get("text") or "")})
            continue
        if item.get("type") == "text":
            parts.append({"text": str(item.get("text") or "")})
    return parts or [{"text": ""}]


def to_gemini_messages(
    messages: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Convert OpenAI-style messages to Gemini contents + system instruction.

    System turns become ``system_instruction``; assistant turns become role
    ``model``; consecutive same-role turns are merged; and the contents list
    always ends on a user turn.
    """
    system_chunks: List[str] = []
    contents: List[Dict[str, Any]] = []
    for raw in messages or []:
        if not isinstance(raw, dict):
            continue
        role = str(raw.get("role") or "user").strip().lower()
        content = raw.get("content", "")
        if role == "system":
            text = _content_text(content).strip()
            if text:
                system_chunks.append(text)
            continue
        grole = "model" if role == "assistant" else "user"
        parts = _gemini_parts(content)
        if contents and contents[-1]["role"] == grole:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": grole, "parts": parts})
    if not contents or contents[-1]["role"] != "user":
        contents.append({"role": "user", "parts": [{"text": "Continue."}]})
    system = "\n\n".join(system_chunks) if system_chunks else None
    return contents, system


def _finish_reason_key(reason: Any) -> str:
    if reason is None:
        return ""
    raw = getattr(reason, "name", None) or getattr(reason, "value", None) or str(reason)
    return str(raw).split(".")[-1].strip().upper()


_GEMINI_BLOCK_FINISH_REASONS = {
    "SAFETY", "RECITATION", "LANGUAGE", "BLOCKLIST",
    "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY",
    "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION", "MODEL_ARMOR",
}


def _is_gemini_blocked_finish(reason: Any) -> bool:
    return _finish_reason_key(reason) in _GEMINI_BLOCK_FINISH_REASONS


def map_gemini_finish_reason(reason: Any) -> str:
    """Map Gemini FinishReason values into the OpenAI/Ollama vocabulary."""
    if reason is None:
        return ""
    key = _finish_reason_key(reason)
    if not key or key == "FINISH_REASON_UNSPECIFIED":
        return ""
    mapping = {
        "STOP": "stop",
        "MAX_TOKENS": "length",
        "SAFETY": "content_filter",
        "RECITATION": "content_filter",
        "LANGUAGE": "content_filter",
        "BLOCKLIST": "content_filter",
        "PROHIBITED_CONTENT": "content_filter",
        "SPII": "content_filter",
        "IMAGE_SAFETY": "content_filter",
        "IMAGE_PROHIBITED_CONTENT": "content_filter",
        "IMAGE_RECITATION": "content_filter",
        "MODEL_ARMOR": "content_filter",
        "MALFORMED_FUNCTION_CALL": "tool_calls",
        "UNEXPECTED_TOOL_CALL": "tool_calls",
        "TOO_MANY_TOOL_CALLS": "tool_calls",
        "MALFORMED_RESPONSE": "tool_calls",
        "NO_IMAGE": "stop",
    }
    return mapping.get(key, key.lower())


def _gemini_get(obj: Any, *names: str, default: Any = None) -> Any:
    if obj is None:
        return default
    for name in names:
        if isinstance(obj, dict):
            if name in obj and obj[name] is not None:
                return obj[name]
        else:
            value = getattr(obj, name, None)
            if value is not None:
                return value
    return default


def _gemini_candidate_and_parts(
    chunk: Any,
) -> Tuple[Any, List[Any]]:
    candidates = _gemini_get(chunk, "candidates")
    if not candidates:
        return None, []
    try:
        candidate = candidates[0]
    except Exception:
        return None, []
    content = _gemini_get(candidate, "content")
    parts = _gemini_get(content, "parts") if content is not None else None
    if not parts:
        return candidate, []
    return candidate, list(parts)


def _gemini_chunk_text(chunk: Any) -> str:
    """Visible answer text from a Gemini stream chunk (thoughts excluded)."""
    _, parts = _gemini_candidate_and_parts(chunk)
    texts: List[str] = []
    for part in parts:
        if _gemini_get(part, "thought", default=False):
            continue
        text = _gemini_get(part, "text")
        if isinstance(text, str) and text:
            texts.append(text)
    if texts:
        return "".join(texts)
    if not parts:
        # Small fakes may expose just {"text": "..."} directly.
        direct = _gemini_get(chunk, "text")
        if isinstance(direct, str):
            return direct
    return ""


class ModelUnavailableError(RuntimeError):
    """Actionable, user-facing LLM failure (never contains API keys)."""

    def __init__(
        self,
        user_message: str,
        *,
        provider: str = "",
        reason: str = "unavailable",
        status_code: Optional[int] = None,
        partial: bool = False,
    ):
        self.user_message = redact_secrets(user_message)
        super().__init__(self.user_message)
        self.provider = provider
        self.reason = reason
        self.status_code = status_code
        self.partial = bool(partial)


def user_error_message(exc: BaseException) -> str:
    """Plain, actionable text for the bubble/voice without canned lines or keys."""
    msg = getattr(exc, "user_message", None)
    if msg:
        return redact_secrets(msg)
    text = redact_secrets(exc).strip()
    if not text:
        text = type(exc).__name__
    return (
        f"I couldn't answer because the language model failed ({text}). "
        "Fix: check the provider settings and API key in Settings > Brain, "
        "or choose a working primary provider."
    )


def _extract_status_code(exc: BaseException) -> Optional[int]:
    candidates = [
        getattr(exc, "status_code", None),
        getattr(exc, "status", None),
        getattr(getattr(exc, "response", None), "status_code", None),
        getattr(getattr(exc, "response", None), "status", None),
        getattr(exc, "code", None),
    ]
    for candidate in candidates:
        try:
            value = int(candidate)
        except (TypeError, ValueError):
            continue
        if 100 <= value <= 599:
            return value
    text = redact_secrets(exc)
    match = re.search(
        r"(?:HTTP(?:\s*Error)?|status(?:\s*code)?)\s*[:=]?\s*(\d{3})\b",
        text, re.I)
    if match:
        return int(match.group(1))
    match = re.search(r"\b(401|402|403|429)\b", text)
    if match:
        return int(match.group(1))
    match = re.search(
        r"\b(500|501|502|503|504)\b|\b(Internal Server Error|Bad Gateway|"
        r"Service Unavailable|Gateway Timeout)\b", text, re.I)
    if match:
        if match.group(1):
            return int(match.group(1))
        named = {
            "internal server error": 500,
            "bad gateway": 502,
            "service unavailable": 503,
            "gateway timeout": 504,
        }
        return named.get((match.group(2) or "").lower(), 500)
    return None


def classify_provider_error(exc: BaseException, provider: str = "cerebras") -> ProviderFailure:
    """Classify an exception into an eligible fallback failure or a request error."""
    name = type(exc).__name__
    raw_full = redact_secrets(getattr(exc, "message", None) or str(exc) or name)
    raw = raw_full[:240]
    lower = f"{name} {raw}".lower()
    status = _extract_status_code(exc)
    pname = _provider_name(provider)
    provider = str(provider or "").strip().lower() or "cerebras"

    def make(kind: str, label: str, eligible: bool,
             cooldown: float = 0.0) -> ProviderFailure:
        return ProviderFailure(
            provider=provider, kind=kind, label=label,
            status_code=status, eligible=eligible, cooldown_s=cooldown,
            detail=raw,
        )

    if isinstance(exc, ProviderResponseError):
        return make(exc.kind, exc.label, True, 0.0)

    if provider == "gemini" and "gemini_api_key" in lower and (
            "not found" in lower or "missing" in lower or "not set" in lower):
        return make(
            "auth",
            "Gemini API key is missing (GEMINI_API_KEY is not set)",
            True, CEREBRAS_COOLDOWN_AUTH_S,
        )

    if provider == "cerebras" and "cerebras_api_key" in lower and (
            "not found" in lower or "missing" in lower or "not set" in lower):
        return make(
            "auth",
            "Cerebras API key is missing (CEREBRAS_API_KEY is not set)",
            True, CEREBRAS_COOLDOWN_AUTH_S,
        )

    if status == 401 or (
            ("api key" in lower and ("missing" in lower or "not found" in lower))
            or "invalid api key" in lower or "unauthorized" in lower):
        code = 401 if status in (None, 401) else status
        label = f"{pname} rejected the API key (HTTP {code})"
        return make("auth", label, True, CEREBRAS_COOLDOWN_AUTH_S)

    if status == 402 or "payment required" in lower or "insufficient credit" in lower \
            or "quota" in lower or "billing" in lower:
        code = 402 if status in (None, 402) else status
        label = f"{pname} says payment/quota required (HTTP {code})"
        return make("payment", label, True, CEREBRAS_COOLDOWN_AUTH_S)

    if status == 403 or "permission denied" in lower or "forbidden" in lower:
        code = 403 if status in (None, 403) else status
        label = f"{pname} says permission denied (HTTP {code})"
        return make("permission", label, True, CEREBRAS_COOLDOWN_AUTH_S)

    if status == 429 or "rate limit" in lower or "too many requests" in lower:
        code = 429 if status in (None, 429) else status
        label = f"{pname} says rate limit reached (HTTP {code})"
        return make("rate_limit", label, True, CEREBRAS_COOLDOWN_TRANSIENT_S)

    if status is not None and 500 <= status <= 599:
        label = f"{pname} server error (HTTP {status})"
        return make("server_error", label, True, CEREBRAS_COOLDOWN_TRANSIENT_S)

    is_timeout = (
        isinstance(exc, TimeoutError)
        or "timeout" in name.lower()
        or "timed out" in lower
        or "timeout" in lower
    )
    if is_timeout:
        label = f"{pname} timed out"
        return make("timeout", label, True, CEREBRAS_COOLDOWN_TRANSIENT_S)

    conn_tokens = (
        "connection", "connecterror", "networkerror", "connectionerror",
        "failed to connect", "connection refused", "connection reset",
        "name resolution", "getaddrinfo", "all connection attempts failed",
        "network is unreachable", "host is unreachable",
    )
    err_no = getattr(exc, "errno", None)
    is_conn = (
        isinstance(exc, ConnectionError)
        or any(tok in name.lower() for tok in ("connection", "connecterror", "networkerror"))
        or any(tok in lower for tok in conn_tokens)
        or (isinstance(exc, OSError) and err_no in (
            errno.ECONNREFUSED, errno.ECONNRESET, errno.ETIMEDOUT,
            errno.EHOSTUNREACH, errno.ENETUNREACH))
    )
    if is_conn:
        label = f"{pname} could not be reached (connection error)"
        return make("connection", label, True, CEREBRAS_COOLDOWN_TRANSIENT_S)

    if status is not None:
        label = f"{pname} rejected the request (HTTP {status})"
        return make("request_error", label, False)

    label = f"{pname} request failed ({name})"
    return make("request_error", label, False)


def _ollama_model_names_from(result: Any) -> List[str]:
    try:
        raw_models = result.get("models", []) if hasattr(result, "get") else getattr(result, "models", [])
    except Exception:
        raw_models = getattr(result, "models", []) or []
    names: List[str] = []
    for item in raw_models or []:
        name = None
        if isinstance(item, dict):
            name = item.get("model") or item.get("name")
        if name is None:
            name = getattr(item, "model", None) or getattr(item, "name", None)
        if name:
            names.append(str(name))
    return names


def _normalize_ollama_name(name: str) -> str:
    value = str(name or "").strip().lower()
    if value and ":" not in value.split("/")[-1]:
        value = value + ":latest"
    return value


def _chunk_has_reply_text(chunk: Any) -> bool:
    try:
        message = chunk.get("message") if hasattr(chunk, "get") else chunk["message"]
        text = message.get("content", "") if hasattr(message, "get") else message["content"]
        return bool(text)
    except Exception:
        return True


def ollama_model_matches(configured: str, available: List[str]) -> bool:
    wanted = _normalize_ollama_name(configured)
    return any(_normalize_ollama_name(item) == wanted for item in available)


class ModelInterface:
    """Wrapper for Cerebras or Ollama with streaming, token tracking, and summarization."""

    def __init__(
        self,
        model_name: str,
        temperature: float = 0.7,
        use_cerebras: bool = True,
        max_tokens: int = 300,
        repeat_penalty: float = 1.1,
        stop: Optional[List[str]] = None,
        vision_model: str = "",
        primary_provider: Optional[str] = None,
        cerebras_model: Optional[str] = None,
        ollama_model: Optional[str] = None,
        gemini_model: Optional[str] = None,
        gemini_thinking_level: str = GEMINI_DEFAULT_THINKING_LEVEL,
        gemini_client: Any = None,
        gemini_retry_attempts: int = GEMINI_RETRY_ATTEMPTS,
        gemini_retry_initial_delay_s: float = GEMINI_RETRY_INITIAL_DELAY_S,
        gemini_retry_max_delay_s: float = GEMINI_RETRY_MAX_DELAY_S,
        fallback_enabled: bool = True,
        notice_callback: Optional[Callable[[str], None]] = None,
        cooldown_auth_s: float = CEREBRAS_COOLDOWN_AUTH_S,
        cooldown_transient_s: float = CEREBRAS_COOLDOWN_TRANSIENT_S,
        clock: Optional[Callable[[], float]] = None,
    ):
        self.model_name = model_name
        self.temperature = temperature
        provider = (primary_provider or
                    ("cerebras" if use_cerebras else "ollama")).strip().lower()
        if provider not in ("gemini", "cerebras", "ollama"):
            provider = "cerebras" if use_cerebras else "ollama"
        self.primary_provider = provider
        self.use_cerebras = provider == "cerebras"
        self.use_gemini = provider == "gemini"
        self.fallback_enabled = bool(fallback_enabled)
        self.cerebras_model = (cerebras_model or (
            model_name if provider == "cerebras" else "gpt-oss-120b")).strip()
        self.ollama_model = (ollama_model or (
            model_name if provider == "ollama" else "miny:latest")).strip()
        self.gemini_model = (
            gemini_model or os.environ.get("GEMINI_MODEL") or GEMINI_DEFAULT_MODEL
        ).strip() or GEMINI_DEFAULT_MODEL
        self.gemini_thinking_level = normalize_gemini_thinking_level(gemini_thinking_level)
        if str(gemini_thinking_level or "").strip().lower() not in GEMINI_THINKING_LEVELS:
            if str(gemini_thinking_level or "").strip():
                logger.warning(
                    "Invalid gemini_thinking_level %r; using %s",
                    gemini_thinking_level, GEMINI_DEFAULT_THINKING_LEVEL)
        self.max_tokens = max_tokens
        self.repeat_penalty = repeat_penalty
        original_stop = list(stop or [])
        self._original_stop = list(original_stop)
        self.stop = original_stop
        # Feature 4: optional model used for image turns ("" = reuse model_name).
        self.vision_model = (vision_model or "").strip()
        if self.vision_model:
            logger.info(f"Vision model configured: {self.vision_model}")
        self.total_tokens: Dict[str, int] = {"prompt": 0, "completion": 0}
        # Phase 1: per-request usage, separate from the legacy cumulative/display
        # counters above.  The prompt-report finalizer reads this after the
        # streaming call so estimates can be checked against provider numbers.
        self.last_usage: Dict[str, int] = {"prompt": 0, "completion": 0}
        self.last_finish_reason: str = ""

        self.notice_callback = notice_callback
        self._clock = clock or time.monotonic
        self.cooldown_auth_s = float(cooldown_auth_s)
        self.cooldown_transient_s = float(cooldown_transient_s)
        self._cerebras_cooldown_until = 0.0
        self._last_cerebras_failure: Optional[ProviderFailure] = None
        self._last_cerebras_success_at: Optional[float] = None
        self._last_gemini_failure: Optional[ProviderFailure] = None
        self._last_gemini_success_at: Optional[float] = None
        self._gemini_temperature_logged = False
        self._last_ollama_status: Optional[Dict[str, Any]] = None
        self._last_notice = ""
        self._notified_failure_key: Optional[str] = None
        self._last_error_message = ""
        self._active_provider = self.primary_provider
        self._cerebras_init_error: Optional[BaseException] = None
        self._gemini_init_error: Optional[BaseException] = None

        self.cerebras_client: Any = None
        self.gemini_client: Any = gemini_client
        self.gemini_retry_attempts = max(1, int(gemini_retry_attempts))
        self.gemini_retry_initial_delay_s = max(0.0, float(gemini_retry_initial_delay_s))
        self.gemini_retry_max_delay_s = max(0.0, float(gemini_retry_max_delay_s))

        if provider == "gemini":
            try:
                self._ensure_gemini_client()
                logger.info("Gemini API ready — model: %s", self.gemini_model)
            except Exception as exc:
                # Do not crash startup; the first stream will classify this as
                # an actionable failure and fall back if another provider works.
                self._gemini_init_error = exc
                logger.error("Gemini client not ready: %s", redact_secrets(exc))
        elif self.use_cerebras:
            try:
                self._ensure_cerebras_client()
                logger.info(f"Cerebras API ready — model: {self.cerebras_model}")
            except Exception as exc:
                # Do not crash startup; the first stream will classify this as
                # an actionable failure and fall back if the local model works.
                self._cerebras_init_error = exc
                logger.warning("Cerebras client not ready: %s",
                               redact_secrets(exc))
            # Cerebras allows at most 4 stop sequences.  The card carries five;
            # this is an expected, harmless trim, not a warning.
            self.stop = cap_stop_sequences(original_stop)
            if len(self.stop) < len(original_stop):
                logger.info(
                    "Cerebras stop sequences limited to %d (from %d)",
                    len(self.stop), len(original_stop))
        else:
            self._validate_ollama_model()

    # ── Client helpers ───────────────────────────────────────────────────────

    def _now(self) -> float:
        clock = getattr(self, "_clock", None) or time.monotonic
        return float(clock())

    def _ensure_cerebras_client(self) -> Any:
        client = getattr(self, "cerebras_client", None)
        if client is not None:
            return client
        init_error = getattr(self, "_cerebras_init_error", None)
        if init_error is not None:
            raise init_error
        api_key = (os.environ.get("CEREBRAS_API_KEY") or "").strip()
        if not api_key or api_key.startswith("your_") or api_key.endswith("_here"):
            raise ValueError(
                "CEREBRAS_API_KEY not found in environment. Add it to your .env file."
            )
        client = Cerebras(api_key=api_key)
        self.cerebras_client = client
        return client

    def _ensure_gemini_client(self) -> Any:
        client = getattr(self, "gemini_client", None)
        if client is not None:
            return client
        init_error = getattr(self, "_gemini_init_error", None)
        if init_error is not None:
            raise init_error
        if genai is None:
            raise RuntimeError(
                "The google-genai package is not installed. "
                "Run: pip install -r requirements.txt (or pip install google-genai)."
            )
        api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
        if not api_key or api_key.startswith("your_") or api_key.endswith("_here"):
            raise ValueError(
                "GEMINI_API_KEY not found in environment. Add it to your .env file."
            )
        kwargs: Dict[str, Any] = {"api_key": api_key}
        if genai_types is not None:
            try:
                retry = genai_types.HttpRetryOptions(
                    attempts=int(getattr(
                        self, "gemini_retry_attempts", GEMINI_RETRY_ATTEMPTS)),
                    initial_delay=float(getattr(
                        self, "gemini_retry_initial_delay_s",
                        GEMINI_RETRY_INITIAL_DELAY_S)),
                    max_delay=float(getattr(
                        self, "gemini_retry_max_delay_s",
                        GEMINI_RETRY_MAX_DELAY_S)),
                    exp_base=2.0,
                    jitter=1.0,
                )
                kwargs["http_options"] = genai_types.HttpOptions(retry_options=retry)
            except Exception as exc:  # pragma: no cover - older SDK shape
                logger.debug("Gemini retry options unavailable: %s", redact_secrets(exc))
        try:
            client = genai.Client(**kwargs)
        except TypeError as exc:
            # Tiny test doubles sometimes implement Client(api_key=...).
            if "http_options" in kwargs and "http_options" in str(exc):
                kwargs.pop("http_options", None)
                client = genai.Client(**kwargs)
            else:
                raise
        self.gemini_client = client
        return client

    def _primary(self) -> str:
        provider = getattr(self, "primary_provider", None)
        if provider in ("gemini", "cerebras", "ollama"):
            return provider
        if getattr(self, "use_gemini", False):
            return "gemini"
        return "cerebras" if getattr(self, "use_cerebras", True) else "ollama"

    def _gemini_model_name(self) -> str:
        return (getattr(self, "gemini_model", None)
                or os.environ.get("GEMINI_MODEL")
                or GEMINI_DEFAULT_MODEL).strip() or GEMINI_DEFAULT_MODEL

    def _gemini_thinking_level(self) -> str:
        return normalize_gemini_thinking_level(
            getattr(self, "gemini_thinking_level", GEMINI_DEFAULT_THINKING_LEVEL))

    def _cerebras_model_name(self) -> str:
        return (getattr(self, "cerebras_model", None)
                or getattr(self, "model_name", "") or "gpt-oss-120b").strip()

    def _ollama_model_name(self) -> str:
        return (getattr(self, "ollama_model", None)
                or getattr(self, "model_name", "") or "miny:latest").strip()

    def _ollama_host(self) -> str:
        return (os.environ.get("OLLAMA_HOST") or OLLAMA_DEFAULT_HOST).rstrip("/")

    # ── Public API ────────────────────────────────────────────────────────────

    def stream_chat(
        self,
        messages: List[Dict[str, str]],
        temperature: Optional[float] = None,
        image_png: Optional[bytes] = None,
    ) -> Generator[Dict[str, Any], None, None]:
        """Stream chat completion. Yields Ollama-compatible chunk dicts.

        Each chunk: {"message": {"content": str}, "done": bool}
        Raises ModelUnavailableError with an actionable message when no
        provider can answer.  Automatic fallback is only attempted before the
        first chunk is emitted; never after reply text has been yielded/spoken.

        Feature 4: when ``image_png`` is given it is attached to the last user
        message (provider-aware) and ``vision_model`` is used if configured.
        """
        temp = temperature if temperature is not None else self.temperature
        # Phase 1: reset per-request usage before every call (including the
        # small classification/summary calls).
        self.last_usage = {"prompt": 0, "completion": 0}
        self.last_finish_reason = ""

        original_messages = messages
        primary = self._primary()
        if primary == "ollama":
            self._active_provider = "ollama"
            model = self.vision_model or None if image_png else None
            sent_messages = self._attach_messages(messages, image_png, "ollama")
            emitted = False
            try:
                for chunk in self._stream_ollama(sent_messages, temp, model=model):
                    if _chunk_has_reply_text(chunk):
                        emitted = True
                    yield chunk
                self._record_ollama_ok()
            except Exception as exc:
                failure = classify_provider_error(exc, "ollama")
                self._record_ollama_failure(failure)
                msg = self._ollama_only_message(failure)
                self._last_error_message = msg
                raise ModelUnavailableError(
                    msg, provider="ollama", reason=failure.kind,
                    status_code=failure.status_code, partial=emitted,
                ) from None
            return

        if primary == "gemini":
            self._active_provider = "gemini"
            emitted = False
            model = self.vision_model or None if image_png else None
            sent_messages = self._attach_messages(messages, image_png, "gemini")
            try:
                for chunk in self._stream_gemini(sent_messages, temp, model=model):
                    if _chunk_has_reply_text(chunk):
                        emitted = True
                    yield chunk
                self._record_gemini_success()
                return
            except Exception as exc:
                failure = classify_provider_error(exc, "gemini")
                self._record_gemini_failure(failure)
                if emitted:
                    msg = self._midreply_message("Gemini", failure)
                    self._last_error_message = msg
                    raise ModelUnavailableError(
                        msg, provider="gemini", reason=failure.kind,
                        status_code=failure.status_code, partial=True,
                    ) from None
                if not failure.eligible:
                    msg = self._request_error_message(failure)
                    self._last_error_message = msg
                    raise ModelUnavailableError(
                        msg, provider="gemini", reason=failure.kind,
                        status_code=failure.status_code,
                    ) from None
                if not getattr(self, "fallback_enabled", True):
                    msg = self._neither_message(
                        failure, "local fallback is turned off in Settings > Brain",
                    )
                    self._last_error_message = msg
                    raise ModelUnavailableError(
                        msg, provider="gemini", reason=failure.kind,
                        status_code=failure.status_code,
                    ) from None
                yield from self._fallback_from_gemini(
                    original_messages, temp, image_png, failure,
                )
                return

        # Primary is Cerebras; automatic fallback to Ollama is available for
        # eligible failures, unless we are still inside a cooldown window.
        now = self._now()
        cooldown_until = float(getattr(self, "_cerebras_cooldown_until", 0.0) or 0.0)
        if now < cooldown_until:
            failure = getattr(self, "_last_cerebras_failure", None)
            if failure is None:
                failure = ProviderFailure(
                    provider="cerebras", kind="cooldown",
                    label="Cerebras is cooling down after a recent failure",
                    status_code=None, eligible=True,
                    cooldown_s=max(0.0, cooldown_until - now),
                )
            if not getattr(self, "fallback_enabled", True):
                msg = self._neither_message(
                    failure, "local fallback is turned off in Settings > Brain",
                    cooldown_remaining=max(0.0, cooldown_until - now),
                )
                self._last_error_message = msg
                raise ModelUnavailableError(
                    msg, provider="cerebras", reason=failure.kind,
                    status_code=failure.status_code,
                )
            yield from self._fallback_to_ollama(
                original_messages, temp, image_png, failure,
                during_cooldown=True,
            )
            return

        # Try Cerebras first.
        emitted = False
        model = self.vision_model or None if image_png else None
        sent_messages = self._attach_messages(messages, image_png, "cerebras")
        try:
            for chunk in self._stream_cerebras(sent_messages, temp, model=model):
                if _chunk_has_reply_text(chunk):
                    emitted = True
                yield chunk
            self._record_cerebras_success()
            return
        except Exception as exc:
            failure = classify_provider_error(exc, "cerebras")
            self._record_cerebras_failure(failure, applied_cooldown=failure.eligible)
            if emitted:
                # NEVER switch providers after any reply chunk has been
                # emitted/spoken.  Leave the partial reply untouched.
                msg = (
                    f"Cerebras stopped mid-reply ({failure.label}). "
                    "I did not switch providers or replace the partial reply. "
                    "Fix: check the Cerebras status in Settings > Brain, or "
                    "retry this turn."
                )
                self._last_error_message = msg
                raise ModelUnavailableError(
                    msg, provider="cerebras", reason=failure.kind,
                    status_code=failure.status_code, partial=True,
                ) from None
            if not failure.eligible:
                msg = self._request_error_message(failure)
                self._last_error_message = msg
                raise ModelUnavailableError(
                    msg, provider="cerebras", reason=failure.kind,
                    status_code=failure.status_code,
                ) from None
            if not getattr(self, "fallback_enabled", True):
                msg = self._neither_message(
                    failure, "local fallback is turned off in Settings > Brain",
                )
                self._last_error_message = msg
                raise ModelUnavailableError(
                    msg, provider="cerebras", reason=failure.kind,
                    status_code=failure.status_code,
                ) from None
            yield from self._fallback_to_ollama(
                original_messages, temp, image_png, failure,
                during_cooldown=False,
            )
            return

    def configure(
        self,
        *,
        primary_provider: Optional[str] = None,
        fallback_enabled: Optional[bool] = None,
        ollama_model: Optional[str] = None,
        cerebras_model: Optional[str] = None,
        gemini_model: Optional[str] = None,
        gemini_thinking_level: Optional[str] = None,
        gemini_client: Any = None,
        notice_callback: Optional[Callable[[str], None]] = None,
    ) -> None:
        """Apply live provider settings without a restart."""
        changed = False
        if primary_provider is not None:
            provider = str(primary_provider).strip().lower()
            if provider not in ("gemini", "cerebras", "ollama"):
                provider = "cerebras"
            if provider != self.primary_provider:
                self.primary_provider = provider
                self.use_cerebras = provider == "cerebras"
                self.use_gemini = provider == "gemini"
                changed = True
            full_stop = list(getattr(self, "_original_stop", self.stop or []))
            self.stop = (cap_stop_sequences(full_stop)
                         if self.use_cerebras else full_stop)
        if fallback_enabled is not None:
            val = bool(fallback_enabled)
            if val != self.fallback_enabled:
                self.fallback_enabled = val
                changed = True
        if ollama_model is not None:
            name = str(ollama_model).strip() or "miny:latest"
            if name != self.ollama_model:
                self.ollama_model = name
                changed = True
        if cerebras_model is not None:
            name = str(cerebras_model).strip() or "gpt-oss-120b"
            if name != self.cerebras_model:
                self.cerebras_model = name
                changed = True
        if gemini_model is not None:
            name = str(gemini_model).strip() or GEMINI_DEFAULT_MODEL
            if name != self.gemini_model:
                self.gemini_model = name
                changed = True
        if gemini_thinking_level is not None:
            level = normalize_gemini_thinking_level(gemini_thinking_level)
            if level != self.gemini_thinking_level:
                self.gemini_thinking_level = level
                changed = True
        if gemini_client is not None:
            if gemini_client is not self.gemini_client:
                self.gemini_client = gemini_client
                self._gemini_init_error = None
                changed = True
        if notice_callback is not None:
            self.notice_callback = notice_callback
        if changed:
            self._cerebras_cooldown_until = 0.0
            self._last_cerebras_failure = None
            self._last_gemini_failure = None
            self._last_error_message = ""
            self._active_provider = self.primary_provider
            self._last_ollama_status = None
            self._notified_failure_key = None
        if self.use_cerebras and self.cerebras_client is None:
            try:
                self._ensure_cerebras_client()
                self._cerebras_init_error = None
            except Exception as exc:
                self._cerebras_init_error = exc
        if self.use_gemini and self.gemini_client is None:
            try:
                self._ensure_gemini_client()
                self._gemini_init_error = None
            except Exception as exc:
                self._gemini_init_error = exc

    def probe_ollama(self) -> Tuple[bool, str, str]:
        """Check reachability and configured local model availability."""
        return self._probe_ollama()

    def provider_status(self, *, probe: bool = True) -> Dict[str, Any]:
        """Return live-ish status for both providers and the last notice/error."""
        now = self._now()
        primary = self._primary()
        cooldown_remaining = max(
            0.0,
            float(getattr(self, "_cerebras_cooldown_until", 0.0) or 0.0) - now,
        )
        cerebras_model = self._cerebras_model_name()
        ollama_model = self._ollama_model_name()
        cfail = getattr(self, "_last_cerebras_failure", None)
        key = (os.environ.get("CEREBRAS_API_KEY") or "").strip()
        key_set = bool(key and not key.startswith("your_") and not key.endswith("_here"))

        if primary in ("ollama", "gemini"):
            if key_set:
                c_status = {"status": "ok", "state": "standby",
                            "detail": "key configured; not the primary provider"}
            else:
                c_status = {"status": "skip", "state": "unconfigured",
                            "detail": "CEREBRAS_API_KEY is not set"}
        elif cfail is not None and cooldown_remaining > 0:
            c_status = {
                "status": "warn" if getattr(self, "fallback_enabled", True) else "fail",
                "state": "cooling",
                "detail": f"{cfail.label}; retry in {int(cooldown_remaining + 0.999)} s",
            }
        elif cfail is not None:
            c_status = {"status": "fail", "state": "error", "detail": cfail.label}
        elif not key_set:
            c_status = {
                "status": "fail", "state": "unconfigured",
                "detail": "CEREBRAS_API_KEY is missing; add it to .env",
            }
        else:
            c_status = {
                "status": "ok", "state": "ready",
                "detail": ("last request ok" if getattr(self, "_last_cerebras_success_at", None)
                           else "configured; not checked yet"),
            }
        c_status.update({
            "provider": "cerebras",
            "model": cerebras_model,
            "status_code": getattr(cfail, "status_code", None),
            "cooldown_remaining_s": round(cooldown_remaining, 3),
        })

        if probe:
            ok, detail, state = self._probe_ollama()
            if ok:
                o_status = {"status": "ok", "state": "ready", "detail": detail}
            else:
                severity = "fail" if primary == "ollama" else "warn"
                o_status = {"status": severity, "state": state, "detail": detail}
        else:
            last = getattr(self, "_last_ollama_status", None) or {}
            o_status = {
                "status": last.get("status", "skip"),
                "state": last.get("state", "not_checked"),
                "detail": last.get("detail", "not checked yet"),
            }
        o_status.update({"provider": "ollama", "model": ollama_model})

        gemini_model = self._gemini_model_name()
        gfail = getattr(self, "_last_gemini_failure", None)
        ginit_error = getattr(self, "_gemini_init_error", None)
        gkey_set = _api_key_configured("GEMINI_API_KEY")
        if primary != "gemini":
            if gkey_set:
                g_status = {"status": "ok", "state": "standby",
                            "detail": "key configured; not the primary provider"}
            else:
                g_status = {"status": "skip", "state": "unconfigured",
                            "detail": "GEMINI_API_KEY is not set"}
        elif gfail is not None:
            g_status = {
                "status": ("warn" if getattr(self, "fallback_enabled", True) else "fail"),
                "state": "error",
                "detail": gfail.label,
            }
        elif ginit_error is not None:
            g_status = {
                "status": ("warn" if getattr(self, "fallback_enabled", True) else "fail"),
                "state": "error",
                "detail": redact_secrets(ginit_error),
            }
        elif not gkey_set:
            g_status = {
                "status": "fail", "state": "unconfigured",
                "detail": "GEMINI_API_KEY is missing; add it to .env",
            }
        else:
            g_status = {
                "status": "ok", "state": "ready",
                "detail": ("last request ok"
                           if getattr(self, "_last_gemini_success_at", None)
                           else "configured; not checked yet"),
            }
        g_status.update({
            "provider": "gemini",
            "model": gemini_model,
            "status_code": getattr(gfail, "status_code", None),
        })

        active = getattr(self, "_active_provider", primary) or primary
        fallback_active = primary != "ollama" and active != primary
        return {
            "primary": primary,
            "fallback_enabled": bool(getattr(self, "fallback_enabled", True)),
            "active": active,
            "fallback_active": fallback_active,
            "gemini": g_status,
            "cerebras": c_status,
            "ollama": o_status,
            "notice": str(getattr(self, "_last_notice", "") or ""),
            "notice_active": fallback_active and bool(getattr(self, "_last_notice", "")),
            "last_notice": str(getattr(self, "_last_notice", "") or ""),
            "last_error": str(getattr(self, "_last_error_message", "") or ""),
            "updated_at": now,
        }

    def summarize(
        self,
        messages: List[Dict[str, str]],
        character_name: str = "the assistant",
    ) -> str:
        """Summarize a block of conversation history into a compact paragraph.

        Used to compress old turns before they would be dropped.
        Returns the summary string, or an empty string on failure.
        """
        if not messages:
            return ""

        transcript = "\n".join(
            f"{m['role'].capitalize()}: {m['content']}" for m in messages
        )
        prompt = (
            f"Summarize the following conversation between a user and {character_name} "
            "in 3–5 concise bullet points, preserving key facts, events, and emotional moments. "
            "Write only the bullet points, nothing else.\n\n"
            f"{transcript}"
        )
        summary_messages = [{"role": "user", "content": prompt}]

        # Use a low temperature for factual summarization
        try:
            full = ""
            for chunk in self.stream_chat(summary_messages, temperature=0.2):
                full += chunk["message"]["content"]
            summary = full.strip()
            logger.info(f"Summarized {len(messages)} messages into {len(summary)} chars")
            return summary
        except Exception as e:
            logger.error("Summarization failed: %s", redact_secrets(e))
            return ""

    def get_token_stats(self) -> Dict[str, int]:
        return self.total_tokens.copy()

    def reset_token_stats(self) -> None:
        self.total_tokens = {"prompt": 0, "completion": 0}

    def get_last_usage(self) -> Dict[str, int]:
        """Return the provider usage for the most recent stream_chat call."""
        return dict(getattr(self, "last_usage", {}) or {})

    def get_last_finish_reason(self) -> str:
        """Return the most recent finish reason, or "" when unavailable."""
        return str(getattr(self, "last_finish_reason", "") or "")

    # ── Private ───────────────────────────────────────────────────────────────

    def _attach_messages(
        self, messages: List[Dict[str, str]], image_png: Optional[bytes],
        provider: str,
    ) -> List[Dict[str, Any]]:
        if not image_png:
            return messages
        try:
            from vision.attach import attach_image
            return attach_image(
                messages, image_png,
                use_cerebras=(provider == "cerebras"),
                provider=provider,
            )
        except Exception as exc:
            logger.warning("[vision] could not attach screenshot: %s",
                           redact_secrets(exc))
            return messages

    def _record_cerebras_success(self) -> None:
        self._cerebras_cooldown_until = 0.0
        self._last_cerebras_failure = None
        if getattr(self, "primary_provider", "cerebras") == "cerebras":
            self._notified_failure_key = None
        self._last_cerebras_success_at = self._now()
        self._active_provider = "cerebras"
        self._last_error_message = ""
        self._cerebras_init_error = None

    def _record_cerebras_failure(self, failure: ProviderFailure,
                                 *, applied_cooldown: bool) -> None:
        self._last_cerebras_failure = failure
        if applied_cooldown and failure.cooldown_s > 0:
            self._cerebras_cooldown_until = self._now() + failure.cooldown_s
        logger.warning("Cerebras failed: %s", failure.label)
        logger.debug("Cerebras failure detail: %s", redact_secrets(failure.detail))

    def _record_gemini_success(self) -> None:
        self._last_gemini_failure = None
        self._last_gemini_success_at = self._now()
        self._active_provider = "gemini"
        self._last_error_message = ""
        self._notified_failure_key = None
        self._gemini_init_error = None

    def _record_gemini_failure(self, failure: ProviderFailure) -> None:
        self._last_gemini_failure = failure
        logger.warning("Gemini failed: %s", failure.label)
        logger.debug("Gemini failure detail: %s", redact_secrets(failure.detail))

    def _midreply_message(self, label: str, failure: ProviderFailure) -> str:
        return (
            f"{label} stopped mid-reply ({failure.label}). "
            "I did not switch providers or replace the partial reply. "
            f"Fix: check the {label} status in Settings > Brain, or retry this turn."
        )

    def _record_ollama_ok(self) -> None:
        self._last_error_message = ""
        self._last_ollama_status = {
            "status": "ok", "state": "ready",
            "detail": f"answered with model {self._ollama_model_name()}",
        }

    def _record_ollama_failure(self, failure: ProviderFailure) -> None:
        self._last_ollama_status = {
            "status": "fail", "state": "error",
            "detail": failure.label,
        }
        logger.warning("Ollama failed: %s", failure.label)
        logger.debug("Ollama failure detail: %s", redact_secrets(failure.detail))

    def _probe_ollama(self) -> Tuple[bool, str, str]:
        configured = self._ollama_model_name()
        host = self._ollama_host()
        try:
            result = ollama.list()
        except Exception as exc:
            failure = classify_provider_error(exc, "ollama")
            detail = (
                f"Ollama is not reachable at {host} ({failure.label})"
            )
            self._last_ollama_status = {
                "status": "warn", "state": "unreachable", "detail": detail,
            }
            logger.debug("Ollama probe failed: %s", redact_secrets(exc))
            return False, detail, "unreachable"
        names = _ollama_model_names_from(result)
        if ollama_model_matches(configured, names):
            detail = f"model {configured} is installed"
            self._last_ollama_status = {
                "status": "ok", "state": "ready", "detail": detail,
            }
            return True, detail, "ready"
        available = ", ".join(names[:5]) if names else "none"
        detail = (
            f"configured local model '{configured}' is not installed "
            f"(available: {available}); run: ollama pull {configured}"
        )
        self._last_ollama_status = {
            "status": "warn", "state": "missing_model", "detail": detail,
        }
        return False, detail, "missing_model"

    def _fallback_notice(self, failure: ProviderFailure) -> str:
        return f"{failure.label}, using local model {self._ollama_model_name()}."

    def _maybe_notify_fallback(self, failure: ProviderFailure) -> str:
        notice = self._fallback_notice(failure)
        self._last_notice = notice
        key = failure.notice_key
        if getattr(self, "_notified_failure_key", None) == key:
            return notice
        self._notified_failure_key = key
        cb = getattr(self, "notice_callback", None)
        if callable(cb):
            try:
                cb(notice)
            except Exception as exc:
                logger.warning("Could not deliver fallback notice: %s",
                               redact_secrets(exc))
        return notice

    def _maybe_notify_chain(
        self, failures: List[ProviderFailure], target: str,
    ) -> str:
        summary = "; ".join(f.label for f in failures if f.label)
        if target == "cerebras":
            notice = (
                f"{summary}, using Cerebras model "
                f"{self._cerebras_model_name()} for this turn."
            )
        else:
            notice = f"{summary}, using local model {self._ollama_model_name()}."
        self._last_notice = notice
        key = "|".join(f.notice_key for f in failures) + f":{target}"
        if getattr(self, "_notified_failure_key", None) == key:
            return notice
        self._notified_failure_key = key
        cb = getattr(self, "notice_callback", None)
        if callable(cb):
            try:
                cb(notice)
            except Exception as exc:
                logger.warning("Could not deliver fallback notice: %s",
                               redact_secrets(exc))
        return notice

    def _fallback_from_gemini(
        self,
        messages: List[Dict[str, Any]],
        temp: float,
        image_png: Optional[bytes],
        failure: ProviderFailure,
    ) -> Generator[Dict[str, Any], None, None]:
        """Fallback order after Gemini: configured Cerebras, then local Ollama."""
        failures: List[ProviderFailure] = [failure]
        model = self.vision_model or None if image_png else None

        if _api_key_configured("CEREBRAS_API_KEY"):
            self._active_provider = "cerebras"
            sent_messages = self._attach_messages(messages, image_png, "cerebras")
            emitted = False
            notified = False
            try:
                for chunk in self._stream_cerebras(sent_messages, temp, model=model):
                    if _chunk_has_reply_text(chunk):
                        emitted = True
                        if not notified:
                            self._maybe_notify_chain(failures, "cerebras")
                            notified = True
                    yield chunk
                if not notified:
                    self._maybe_notify_chain(failures, "cerebras")
                self._record_cerebras_success()
                return
            except Exception as exc:
                cfailure = classify_provider_error(exc, "cerebras")
                self._record_cerebras_failure(
                    cfailure, applied_cooldown=cfailure.eligible)
                if emitted:
                    msg = self._midreply_message("Cerebras", cfailure)
                    self._last_error_message = msg
                    raise ModelUnavailableError(
                        msg, provider="cerebras", reason=cfailure.kind,
                        status_code=cfailure.status_code, partial=True,
                    ) from None
                failures.append(cfailure)

        ok, detail, state = self._probe_ollama()
        if not ok:
            msg = self._neither_message_chain(failures, detail)
            self._last_error_message = msg
            raise ModelUnavailableError(
                msg, provider=failure.provider, reason=failure.kind,
                status_code=failure.status_code,
            )
        self._maybe_notify_chain(failures, "ollama")
        self._active_provider = "ollama"
        sent_messages = self._attach_messages(messages, image_png, "ollama")
        emitted = False
        try:
            for chunk in self._stream_ollama(sent_messages, temp, model=None):
                if _chunk_has_reply_text(chunk):
                    emitted = True
                yield chunk
            self._record_ollama_ok()
        except Exception as exc:
            ofailure = classify_provider_error(exc, "ollama")
            self._record_ollama_failure(ofailure)
            msg = self._neither_message_chain(
                failures, f"Ollama also failed: {ofailure.label}")
            self._last_error_message = msg
            raise ModelUnavailableError(
                msg, provider="ollama", reason=ofailure.kind,
                status_code=ofailure.status_code, partial=emitted,
            ) from None

    def _fallback_to_ollama(
        self,
        messages: List[Dict[str, Any]],
        temp: float,
        image_png: Optional[bytes],
        failure: ProviderFailure,
        *,
        during_cooldown: bool,
    ) -> Generator[Dict[str, Any], None, None]:
        ok, detail, state = self._probe_ollama()
        if not ok:
            msg = self._neither_message(failure, detail)
            self._last_error_message = msg
            raise ModelUnavailableError(
                msg, provider="cerebras", reason=failure.kind,
                status_code=failure.status_code,
            )
        self._maybe_notify_fallback(failure)
        self._active_provider = "ollama"
        sent_messages = self._attach_messages(messages, image_png, "ollama")
        model = None
        emitted = False
        try:
            for chunk in self._stream_ollama(sent_messages, temp, model=model):
                if _chunk_has_reply_text(chunk):
                    emitted = True
                yield chunk
            self._record_ollama_ok()
        except Exception as exc:
            ofailure = classify_provider_error(exc, "ollama")
            self._record_ollama_failure(ofailure)
            msg = self._neither_message(failure, f"Ollama also failed: {ofailure.label}")
            self._last_error_message = msg
            raise ModelUnavailableError(
                msg, provider="ollama", reason=ofailure.kind,
                status_code=ofailure.status_code, partial=emitted,
            ) from None

    def _neither_message_chain(
        self, failures: List[ProviderFailure], local_problem: str,
        cooldown_remaining: float = 0.0,
    ) -> str:
        model = self._ollama_model_name()
        labels: List[str] = []
        for idx, failure in enumerate(failures):
            label = failure.label
            if idx == 0 and cooldown_remaining > 0:
                label += f" (cooling down for {int(cooldown_remaining + 0.999)} s)"
            labels.append(label)
        summary = "; ".join(labels) if labels else "the provider failed"
        providers = {f.provider for f in failures}
        fix_parts = [
            f"start Ollama with `ollama serve` and make sure model {model} is installed (`ollama pull {model}`)",
        ]
        if "cerebras" in providers:
            fix_parts.append("fix the Cerebras API key/billing in .env or Settings > Brain")
        if "gemini" in providers:
            fix_parts.append("fix the Gemini API key/quota in .env or Settings > Brain")
        fix_parts.append("enable fallback or choose a working provider in Settings > Brain")
        return (
            f"I couldn't answer: {summary}, and {local_problem}. "
            "Fix: " + "; or ".join(fix_parts) + "."
        )

    def _neither_message(
        self, failure: ProviderFailure, local_problem: str,
        cooldown_remaining: float = 0.0,
    ) -> str:
        provider = failure.provider or "cerebras"
        model = self._ollama_model_name()
        if provider in ("cerebras", "gemini"):
            return self._neither_message_chain(
                [failure], local_problem, cooldown_remaining)
        return (
            f"I couldn't answer: Ollama failed ({failure.label}). "
            f"Fix: check `ollama serve` and run `ollama pull {model}`, "
            "or choose a working primary provider in Settings > Brain."
        )

    def _ollama_only_message(self, failure: ProviderFailure) -> str:
        model = self._ollama_model_name()
        host = self._ollama_host()
        if failure.kind in ("connection", "timeout"):
            return (
                f"I couldn't answer: Ollama is not reachable at {host} "
                f"({failure.label}). Fix: start Ollama with `ollama serve`, "
                f"then make sure model {model} is installed (`ollama pull {model}`), "
                "or switch the primary provider to Cerebras in Settings > Brain."
            )
        return (
            f"I couldn't answer: {failure.label}. Fix: check `ollama serve` "
            f"and run `ollama pull {model}`, or switch the primary provider "
            "to Cerebras in Settings > Brain."
        )

    def _request_error_message(self, failure: ProviderFailure) -> str:
        detail = f" ({failure.detail})" if failure.detail else ""
        return (
            f"I couldn't answer: {failure.label}{detail}. "
            "This error is not one of the automatic fallback cases. "
            "Fix: check the model name and persona settings in Settings > Brain, "
            "or choose a working primary provider."
        )

    def _capture_gemini_usage(self, usage: Any) -> None:
        if not usage:
            return
        prompt = _gemini_get(usage, "prompt_token_count", "promptTokenCount")
        candidates = _gemini_get(
            usage, "candidates_token_count", "candidatesTokenCount")
        thoughts = _gemini_get(
            usage, "thoughts_token_count", "thoughtsTokenCount")
        if prompt is not None:
            prompt_tokens = int(prompt or 0)
            self.total_tokens["prompt"] = prompt_tokens
            self.last_usage["prompt"] = prompt_tokens
        if candidates is not None or thoughts is not None:
            completion_tokens = int(candidates or 0) + int(thoughts or 0)
            self.total_tokens["completion"] = completion_tokens
            self.last_usage["completion"] = completion_tokens

    def _stream_gemini(
        self, messages: List[Dict[str, str]], temp: float, model: Optional[str] = None
    ) -> Generator[Dict[str, Any], None, None]:
        try:
            client = self._ensure_gemini_client()
            model_name = (model or self._gemini_model_name()).strip() or GEMINI_DEFAULT_MODEL
            contents, system_instruction = to_gemini_messages(messages)
            config: Dict[str, Any] = {
                "thinking_config": {
                    "thinking_level": self._gemini_thinking_level(),
                },
            }
            if system_instruction:
                config["system_instruction"] = system_instruction
            stops = cap_stop_sequences(list(getattr(self, "stop", None) or []),
                                       GEMINI_STOP_LIMIT)
            if stops:
                config["stop_sequences"] = stops
            if getattr(self, "max_tokens", None):
                config["max_output_tokens"] = int(self.max_tokens)
            # Gemini 3.x must use provider defaults for temperature/top_p/top_k.
            # Do not include those keys at all, and mention the ignored argument
            # once per ModelInterface lifetime.
            if not getattr(self, "_gemini_temperature_logged", False):
                self._gemini_temperature_logged = True
                logger.info(
                    "Gemini: temperature arg is ignored for Gemini 3.x; "
                    "using provider defaults (requested %.2f)", float(temp))

            stream = client.models.generate_content_stream(
                model=model_name,
                contents=contents,
                config=config,
            )

            saw_text = False
            saw_block = False
            block_label = ""
            last_finish = ""
            for chunk in stream:
                self._capture_gemini_usage(
                    _gemini_get(chunk, "usage_metadata", "usageMetadata"))

                candidate, _parts = _gemini_candidate_and_parts(chunk)
                finish_raw = _gemini_get(candidate, "finish_reason", "finishReason")
                if finish_raw is None and candidate is None:
                    finish_raw = _gemini_get(chunk, "finish_reason", "finishReason")
                if _is_gemini_blocked_finish(finish_raw):
                    saw_block = True
                    block_label = _finish_reason_key(finish_raw) or "SAFETY"

                prompt_feedback = _gemini_get(
                    chunk, "prompt_feedback", "promptFeedback")
                block_reason = _gemini_get(
                    prompt_feedback, "block_reason", "blockReason")
                if block_reason:
                    saw_block = True
                    block_label = _finish_reason_key(block_reason) or "BLOCKED"

                if finish_raw is not None:
                    last_finish = map_gemini_finish_reason(finish_raw)
                    if last_finish:
                        self.last_finish_reason = last_finish

                content = _gemini_chunk_text(chunk)
                if content:
                    saw_text = True
                    yield {
                        "message": {"content": content},
                        "done": finish_raw is not None,
                    }
                elif finish_raw is not None and saw_text:
                    yield {"message": {"content": ""}, "done": True}

            if saw_block:
                raise ProviderResponseError(
                    f"Gemini blocked the response ({block_label or 'SAFETY'})",
                    kind="safety_block",
                )
            if not saw_text:
                raise ProviderResponseError(
                    "Gemini returned an empty response"
                    + (f" (finish={last_finish})" if last_finish else ""),
                    kind="empty_response",
                )
        except ProviderResponseError:
            raise
        except Exception as e:
            logger.error("Gemini streaming failed: %s", redact_secrets(e))
            raise

    def _stream_cerebras(
        self, messages: List[Dict[str, str]], temp: float, model: Optional[str] = None
    ) -> Generator[Dict[str, Any], None, None]:
        try:
            client = self._ensure_cerebras_client()
            kwargs: Dict[str, Any] = dict(
                model=model or self._cerebras_model_name(),
                messages=messages,
                stream=True,
                temperature=temp,
                max_completion_tokens=self.max_tokens,
                # Keep reasoning OFF — we don't need chain-of-thought for a
                # voice companion, and it would only delay delta.content while
                # the think block runs.
                extra_body={"reasoning_effort": "low"},
            )
            if self.stop:
                kwargs["stop"] = self.stop

            stream = client.chat.completions.create(**kwargs)

            for chunk in stream:
                # Capture usage even on a final chunk that carries no choices;
                # do it BEFORE yielding so an interrupted consumer cannot skip
                # the counters.
                usage = getattr(chunk, "usage", None)
                if usage:
                    if getattr(usage, "prompt_tokens", None) is not None:
                        prompt_tokens = int(usage.prompt_tokens or 0)
                        self.total_tokens["prompt"] = prompt_tokens
                        self.last_usage["prompt"] = prompt_tokens
                    if getattr(usage, "completion_tokens", None) is not None:
                        completion_tokens = int(usage.completion_tokens or 0)
                        self.total_tokens["completion"] = completion_tokens
                        self.last_usage["completion"] = completion_tokens

                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                finish_reason = getattr(choice, "finish_reason", None)
                if finish_reason:
                    self.last_finish_reason = str(finish_reason)
                delta = choice.delta
                # reasoning chunks arrive in delta.reasoning — skip them silently.
                # actual response text arrives in delta.content once thinking is done.
                content = (delta.content or "") if hasattr(delta, "content") else ""
                done = finish_reason is not None
                if not content and not done:
                    continue  # pure reasoning token, nothing to yield yet
                yield {"message": {"content": content}, "done": done}

        except Exception as e:
            logger.error("Cerebras streaming failed: %s", redact_secrets(e))
            raise

    def _stream_ollama(
        self, messages: List[Dict[str, str]], temp: float, model: Optional[str] = None
    ) -> Generator[Dict[str, Any], None, None]:
        try:
            opts: Dict[str, Any] = {
                "temperature": temp,
                "num_ctx": 2048,
                "num_gpu": 1,
                "repeat_penalty": self.repeat_penalty,
            }
            if self.stop:
                opts["stop"] = self.stop

            for chunk in ollama.chat(
                model=model or self._ollama_model_name(),
                messages=messages,
                stream=True,
                options=opts,
            ):
                # Capture counters before yielding so interrupted consumers
                # still leave the per-request usage readable.
                if "prompt_eval_count" in chunk:
                    prompt_tokens = int(chunk["prompt_eval_count"] or 0)
                    self.total_tokens["prompt"] += prompt_tokens
                    self.last_usage["prompt"] = prompt_tokens
                if "eval_count" in chunk:
                    completion_tokens = int(chunk["eval_count"] or 0)
                    self.total_tokens["completion"] += completion_tokens
                    self.last_usage["completion"] = completion_tokens
                done_reason = chunk.get("done_reason")
                if done_reason:
                    self.last_finish_reason = str(done_reason)
                yield chunk

        except Exception as e:
            logger.error("Ollama streaming failed: %s", redact_secrets(e))
            raise

    def _validate_ollama_model(self) -> None:
        try:
            result = ollama.list()
            available = _ollama_model_names_from(result)
            wanted = self._ollama_model_name()
            if not ollama_model_matches(wanted, available):
                logger.warning(
                    f"Model '{wanted}' not in Ollama. "
                    f"Available: {', '.join(available)}"
                )
            else:
                logger.info(f"Ollama model '{wanted}' validated")
        except Exception as e:
            logger.warning("Could not validate Ollama model (is Ollama running?): %s",
                           redact_secrets(e))


# ── Text helpers ──────────────────────────────────────────────────────────────

def parse_mood_tag(text: str) -> Tuple[Optional[str], str]:
    """Extract a leading mood tag.  Returns (mood_or_None, remaining_text).

    Handles both the legacy bare form (``[joyful]``) and the explicit form
    (``[mood:joyful]`` / alias ``[mood:happy]``) through ONE shared resolver
    (body_tags.resolve_mood), so they all resolve identically.  Unknown or
    disabled moods return None and the bracket is NOT stripped.
    """
    text = text.lstrip()
    if text.startswith("[") and "]" in text:
        end = text.index("]")
        raw = text[1:end].strip()
        if raw and raw.lower() != "clear":
            mood = resolve_mood(raw)
            if mood is not None:
                return mood, text[end + 1:].lstrip()
        return None, text
    return None, text


def split_sentences(text: str, min_length: int = 20) -> List[str]:
    """Split off the FIRST complete sentence for incremental TTS.

    Returns ``[sentence, remainder]`` as soon as one sentence is complete, or
    ``[text]`` while more text is needed.  ``min_length`` is accepted for
    backwards compatibility with existing callers/stubs but no longer delays a
    completed first sentence: first-audio latency matters more than batching
    short exclamations, and the body-control path still merges later shorts.
    A terminator at the very end of the buffer also counts, so we do not wait
    for the next streamed token just to see a trailing space.
    """
    match = _SENTENCE_END_EAGER.search(text)
    if not match:
        return [text]
    sentence = text[:match.start()].rstrip()
    tail = text[match.end():]
    if not sentence:
        return [text]
    return [sentence, tail]
