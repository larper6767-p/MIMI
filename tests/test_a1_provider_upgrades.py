"""Step A1: Gemini provider, TTS s3-pro-free, smoke + STT benchmark tools."""
from __future__ import annotations

import base64
import contextlib
import importlib
import importlib.util
import inspect
import json
import logging
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

# Other suites replace core/vision/cerebras with import-time stubs; drop those
# fakes before importing the real modules for these provider tests.
for _m in (
    "core", "core.model", "core.config", "core.audio", "core.whisper_cache",
    "cerebras", "cerebras.cloud", "cerebras.cloud.sdk", "dotenv",
    "vision", "vision.attach", "vision.screen_capture",
):
    sys.modules.pop(_m, None)


@contextlib.contextmanager
def _real_module(module_name: str):
    """Import the real module even if another test file left a sys.modules stub."""
    prefixes = (
        "core", "faster_whisper", "fishaudio", "cerebras", "ollama", "dotenv",
    )

    def _ours(name: str) -> bool:
        return any(
            name == prefix or name.startswith(prefix + ".")
            for prefix in prefixes
        )

    saved = {}
    for name in list(sys.modules):
        if _ours(name):
            saved[name] = sys.modules.pop(name)
    try:
        yield importlib.import_module(module_name)
    finally:
        for name in list(sys.modules):
            if _ours(name):
                sys.modules.pop(name, None)
        sys.modules.update(saved)

from core import model as model_mod                                  # noqa: E402
from core.model import (                                              # noqa: E402
    ModelInterface, ModelUnavailableError, map_gemini_finish_reason,
    normalize_gemini_thinking_level, to_gemini_messages,
)
from vision.attach import attach_image                               # noqa: E402


def _collect_text(model, messages=None, **kwargs):
    messages = messages or [{"role": "user", "content": "hello"}]
    return "".join(
        chunk["message"]["content"]
        for chunk in model.stream_chat(messages, **kwargs)
    )


def _gemini_chunk(
    text: str = "", finish=None, usage=None, *,
    thought: bool = False, block_reason=None, no_candidate: bool = False,
):
    parts = [SimpleNamespace(text=text, thought=thought)]
    candidate = None
    if not no_candidate:
        candidate = SimpleNamespace(
            content=SimpleNamespace(parts=parts),
            finish_reason=finish,
        )
    chunk = SimpleNamespace(
        candidates=[candidate] if candidate is not None else [],
        usage_metadata=usage,
        prompt_feedback=(
            SimpleNamespace(block_reason=block_reason)
            if block_reason is not None else None
        ),
    )
    return chunk


class _FakeGeminiModels:
    def __init__(self, chunks=None, error=None):
        self.chunks = list(chunks or [])
        self.error = error
        self.calls = []

    def generate_content_stream(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return iter(list(self.chunks))


class _FakeGeminiClient:
    def __init__(self, chunks=None, error=None):
        self.models = _FakeGeminiModels(chunks, error)


class _HttpError(Exception):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


class _Stop(Exception):
    pass


def _install_ollama(monkeypatch, *, reply="local reply", models=("miny:latest",)):
    calls = []

    def fake_list():
        return {"models": [{"name": name} for name in models]}

    def fake_chat(**kwargs):
        calls.append(kwargs)
        return iter([{
            "message": {"content": reply},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 2,
            "eval_count": 3,
        }])

    monkeypatch.setattr(model_mod.ollama, "list", fake_list)
    monkeypatch.setattr(model_mod.ollama, "chat", fake_chat)
    return calls


def _install_cerebras(monkeypatch, *, reply="cloud fallback", finish="stop"):
    created = []

    class _FakeCerebras:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.calls = []
            self.chat = SimpleNamespace(completions=SimpleNamespace(
                create=self._create))
            created.append(self)

        def _create(self, **kwargs):
            self.calls.append(kwargs)
            chunk = SimpleNamespace(
                usage=SimpleNamespace(prompt_tokens=4, completion_tokens=2),
                choices=[SimpleNamespace(
                    finish_reason=finish,
                    delta=SimpleNamespace(content=reply, reasoning=None),
                )],
            )
            return iter([chunk])

    monkeypatch.setattr(model_mod, "Cerebras", _FakeCerebras)
    return created


# ── conversion / finish / thinking helpers ──────────────────────────────────

def test_gemini_message_conversion_system_roles_merge_and_trailing_user():
    contents, system = to_gemini_messages([
        {"role": "system", "content": "system one"},
        {"role": "system", "content": "system two"},
        {"role": "user", "content": "hi"},
        {"role": "user", "content": "again"},
        {"role": "assistant", "content": "yes"},
        {"role": "assistant", "content": "indeed"},
    ])
    assert system == "system one\n\nsystem two"
    assert contents == [
        {"role": "user", "parts": [{"text": "hi"}, {"text": "again"}]},
        {"role": "model", "parts": [{"text": "yes"}, {"text": "indeed"}]},
        {"role": "user", "parts": [{"text": "Continue."}]},
    ]
    # Consecutive same-role merge and trailing user turn are both guaranteed.
    assert all(c["role"] in ("user", "model") for c in contents)
    assert contents[-1]["role"] == "user"


def test_gemini_finish_reason_vocabulary_and_thinking_level():
    assert map_gemini_finish_reason("STOP") == "stop"
    assert map_gemini_finish_reason("MAX_TOKENS") == "length"
    assert map_gemini_finish_reason("SAFETY") == "content_filter"
    assert map_gemini_finish_reason(SimpleNamespace(name="RECITATION")) == "content_filter"
    assert normalize_gemini_thinking_level("high") == "high"
    assert normalize_gemini_thinking_level("minimal") == "minimal"
    assert normalize_gemini_thinking_level("bogus") == "low"
    assert normalize_gemini_thinking_level("") == "low"


# ── fake Gemini streaming/client tests (no network) ─────────────────────────

def test_gemini_stream_config_usage_finish_and_temperature_logged_once(caplog):
    caplog.set_level(logging.INFO, logger="core.model")
    usage = SimpleNamespace(
        prompt_token_count=10,
        candidates_token_count=4,
        thoughts_token_count=3,
    )
    client = _FakeGeminiClient([
        _gemini_chunk("Hel", usage=usage),
        _gemini_chunk(
            "lo",
            finish="MAX_TOKENS",
            usage=SimpleNamespace(
                prompt_token_count=10,
                candidates_token_count=4,
                thoughts_token_count=3,
            ),
        ),
    ])
    stops = ["User:", "Assistant:", "assistant:", "Evelyn:", "Eve:", "Extra:"]
    model = ModelInterface(
        model_name="gemini-3.5-flash",
        primary_provider="gemini",
        gemini_model="gemini-3.5-flash",
        gemini_client=client,
        max_tokens=123,
        stop=stops,
        fallback_enabled=False,
    )
    messages = [
        {"role": "system", "content": "be nice"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "how are you?"},
    ]
    assert _collect_text(model, messages, temperature=0.9) == "Hello"
    assert model.last_usage == {"prompt": 10, "completion": 7}
    assert model.get_token_stats() == {"prompt": 10, "completion": 7}
    assert model.get_last_finish_reason() == "length"

    call = client.models.calls[0]
    assert call["model"] == "gemini-3.5-flash"
    assert call["contents"] == [
        {"role": "user", "parts": [{"text": "hi"}]},
        {"role": "model", "parts": [{"text": "hello"}]},
        {"role": "user", "parts": [{"text": "how are you?"}]},
    ]
    config = call["config"]
    assert config["system_instruction"] == "be nice"
    assert config["thinking_config"] == {"thinking_level": "low"}
    assert config["max_output_tokens"] == 123
    # Gemini gets up to 5 stops; the Cerebras 4-cap must not apply.
    assert config["stop_sequences"] == stops[:5]
    for forbidden in ("temperature", "top_p", "top_k", "thinking_budget"):
        assert forbidden not in config
        assert forbidden not in config["thinking_config"]

    # Summarisation (low temperature) also works and never sends temperature.
    assert model.summarize([{"role": "user", "content": "a"}]) == "Hello"
    assert len(client.models.calls) == 2
    assert all("temperature" not in c["config"] for c in client.models.calls)
    temp_logs = [
        rec for rec in caplog.records
        if "temperature" in rec.getMessage() and "ignored" in rec.getMessage()
    ]
    assert len(temp_logs) == 1


def test_gemini_thinking_level_is_configurable():
    client = _FakeGeminiClient([_gemini_chunk("ok", finish="STOP")])
    model = ModelInterface(
        model_name="gemini-3.5-flash",
        primary_provider="gemini",
        gemini_thinking_level="medium",
        gemini_client=client,
        fallback_enabled=False,
    )
    assert _collect_text(model) == "ok"
    cfg = client.models.calls[0]["config"]
    assert cfg["thinking_config"] == {"thinking_level": "medium"}
    assert "thinking_budget" not in cfg
    assert "thinking_budget" not in cfg["thinking_config"]


def test_gemini_vision_uses_inline_png_part_in_request():
    png = b"\x89PNG"
    attached = attach_image(
        [{"role": "user", "content": "look"}], png, provider="gemini")
    parts = attached[0]["content"]
    assert parts[-1]["inline_data"]["mime_type"] == "image/png"
    assert parts[-1]["inline_data"]["data"] == base64.b64encode(png).decode("ascii")

    client = _FakeGeminiClient([_gemini_chunk("I see it", finish="STOP")])
    model = ModelInterface(
        model_name="gemini-3.5-flash",
        primary_provider="gemini",
        gemini_client=client,
        fallback_enabled=False,
    )
    assert _collect_text(
        model, [{"role": "user", "content": "what is this?"}],
        image_png=png,
    ) == "I see it"
    sent_parts = client.models.calls[0]["contents"][0]["parts"]
    assert sent_parts[-1]["inline_data"]["mime_type"] == "image/png"
    assert sent_parts[-1]["inline_data"]["data"] == base64.b64encode(png).decode("ascii")


def test_gemini_429_falls_back_to_configured_cerebras(monkeypatch):
    monkeypatch.setenv("CEREBRAS_API_KEY", "csk-test-fake-123456789")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    created = _install_cerebras(monkeypatch, reply="cloud fallback")
    client = _FakeGeminiClient(error=_HttpError("Too Many Requests", 429))
    notices = []
    model = ModelInterface(
        model_name="gemini-3.5-flash",
        primary_provider="gemini",
        gemini_model="gemini-3.5-flash",
        gemini_client=client,
        cerebras_model="cerebras-test",
        ollama_model="miny:latest",
        notice_callback=notices.append,
    )
    assert _collect_text(model) == "cloud fallback"
    assert created and created[0].calls
    assert len(notices) == 1
    assert "Gemini" in notices[0] and "rate limit" in notices[0]
    assert "using Cerebras model cerebras-test" in notices[0]
    status = model.provider_status(probe=False)
    assert status["active"] == "cerebras"
    assert status["fallback_active"] is True
    assert status["gemini"]["status_code"] == 429


def test_gemini_429_falls_back_to_ollama_when_cerebras_unconfigured(monkeypatch):
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    ollama_calls = _install_ollama(monkeypatch, reply="local reply")
    client = _FakeGeminiClient(error=_HttpError("Too Many Requests", 429))
    notices = []
    model = ModelInterface(
        model_name="gemini-3.5-flash",
        primary_provider="gemini",
        gemini_client=client,
        ollama_model="miny:latest",
        notice_callback=notices.append,
    )
    assert _collect_text(model) == "local reply"
    assert ollama_calls and ollama_calls[0]["model"] == "miny:latest"
    assert len(notices) == 1
    assert "Gemini" in notices[0] and "rate limit" in notices[0]
    assert "using local model miny:latest" in notices[0]


@pytest.mark.parametrize(
    "chunks, expected_notice",
    [
        ([], "empty response"),
        ([_gemini_chunk("", finish="SAFETY")], "blocked"),
        ([_gemini_chunk("", block_reason="SAFETY", no_candidate=True)], "blocked"),
    ],
)
def test_gemini_empty_or_blocked_response_never_crashes_and_falls_back(
    monkeypatch, chunks, expected_notice,
):
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    _install_ollama(monkeypatch, reply="fallback reply")
    notices = []
    model = ModelInterface(
        model_name="gemini-3.5-flash",
        primary_provider="gemini",
        gemini_client=_FakeGeminiClient(chunks),
        ollama_model="miny:latest",
        notice_callback=notices.append,
    )
    assert _collect_text(model) == "fallback reply"
    assert len(notices) == 1
    assert expected_notice in notices[0].lower()


def test_gemini_empty_response_with_fallback_off_raises_actionable_error(monkeypatch):
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    model = ModelInterface(
        model_name="gemini-3.5-flash",
        primary_provider="gemini",
        gemini_client=_FakeGeminiClient([]),
        fallback_enabled=False,
    )
    with pytest.raises(ModelUnavailableError) as exc_info:
        _collect_text(model)
    msg = exc_info.value.user_message
    assert "empty response" in msg.lower()
    assert "Fix:" in msg


# ── Config provider/model/key rules ─────────────────────────────────────────

def _write_personality(tmp_path: Path, extra: dict | None = None) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    data = {
        "name": "Test",
        "system_prompt": "be nice",
        "greeting": "hi",
        "temperature": 0.7,
        "max_reply_length": 200,
        "voice_id": "vid123",
    }
    data.update(extra or {})
    (config_dir / "personality.json").write_text(
        json.dumps(data), encoding="utf-8")
    return config_dir


def test_config_gemini_provider_env_override_and_tts_default(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "gm-test-fake-123456789")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom-from-env")
    monkeypatch.delenv("CEREBRAS_MODEL", raising=False)
    config_dir = _write_personality(tmp_path, {
        "llm_provider": "gemini",
        "gemini_thinking_level": "high",
    })
    with _real_module("core.config") as config_mod:
        cfg = config_mod.Config(config_dir=config_dir, state_dir=tmp_path / "state")
        assert cfg.llm_provider == "gemini"
        assert cfg.llm_primary_provider == "gemini"
        assert cfg.use_cerebras is False
        assert cfg.gemini_model == "gemini-custom-from-env"
        assert cfg.gemini_thinking_level == "high"
        assert cfg.tts_model == "s3-pro-free"


def test_config_gemini_model_default_is_3_5_flash(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "gm-test-fake-123456789")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    with _real_module("core.config") as config_mod:
        cfg = config_mod.Config(
            config_dir=_write_personality(tmp_path, {"llm_provider": "gemini"}),
            state_dir=tmp_path / "state",
        )
        assert cfg.gemini_model == "gemini-3.5-flash"
        assert cfg.gemini_thinking_level == "low"


def test_config_gemini_missing_key_logs_and_falls_back_to_cerebras(
    monkeypatch, tmp_path, caplog,
):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    caplog.set_level(logging.ERROR, logger="core.config")
    with _real_module("core.config") as config_mod:
        cfg = config_mod.Config(
            config_dir=_write_personality(tmp_path, {"llm_provider": "gemini"}),
            state_dir=tmp_path / "state",
        )
        assert cfg.llm_provider == "cerebras"
        assert cfg.llm_primary_provider == "cerebras"
        assert cfg.use_cerebras is True
        assert any(
            "GEMINI_API_KEY" in rec.getMessage()
            and "falling back" in rec.getMessage()
            for rec in caplog.records
        )


@pytest.mark.parametrize(
    "extra, expected_provider, expected_use_cerebras",
    [
        ({"use_cerebras": False}, "ollama", False),
        ({"use_cerebras": True}, "cerebras", True),
        ({}, "cerebras", True),
    ],
)
def test_config_legacy_use_cerebras_when_llm_provider_absent(
    tmp_path, extra, expected_provider, expected_use_cerebras,
):
    with _real_module("core.config") as config_mod:
        cfg = config_mod.Config(
            config_dir=_write_personality(tmp_path, extra),
            state_dir=tmp_path / "state",
        )
        assert cfg.llm_provider == expected_provider
        assert cfg.use_cerebras is expected_use_cerebras


# ── TTS cache/model/speed/latency ───────────────────────────────────────────

def test_tts_cache_key_separates_models_and_speed_kwarg_supported():
    with _real_module("core.audio") as audio_mod:
        cache = audio_mod.TTSCache()
        old_key = cache._key("hello", None, "vid", "s2.1-pro-free", 1.0)
        new_key = cache._key("hello", None, "vid", "s3-pro-free", 1.0)
        assert old_key != new_key
        cache.put("hello", None, "vid", "s2.1-pro-free", 1.0, b"old clip")
        assert cache.get("hello", None, "vid", "s3-pro-free", 1.0) is None

    with _real_module("fishaudio.resources.tts") as tts_mod:
        sig = inspect.signature(tts_mod.TTSClient.stream)
        assert "speed" in sig.parameters


def test_speaker_sends_model_without_latency(monkeypatch):
    with _real_module("core.audio") as audio_mod:
        Speaker = audio_mod.Speaker

        class _TTS:
            def __init__(self):
                self.kwargs = None

            def convert(self, **kwargs):
                self.kwargs = kwargs
                raise _Stop()

        class _Client:
            def __init__(self):
                self.tts = _TTS()

        sp = object.__new__(Speaker)
        sp.speed = 1.0
        sp.voice_id = "vid"
        sp.voice_configured = True
        sp.model = "s3-pro-free"
        sp.emotion_template = None
        sp.cache = None
        sp._mood_speeds = None
        sp.gen = None
        sp.client = _Client()
        with pytest.raises(_Stop):
            sp._synth("hello", None)
        assert sp.client.tts.kwargs["model"] == "s3-pro-free"
        assert "latency" not in sp.client.tts.kwargs


# ── tools/provider_smoke.py + tools/stt_bench.py ─────────────────────────────

def _load_tool(name: str):
    path = ROOT / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"tool_{name}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_provider_smoke_tools_measure_first_token_and_first_audio_byte(monkeypatch):
    smoke = _load_tool("provider_smoke")

    class _FakeInterface:
        def stream_chat(self, messages):
            yield {"message": {"content": "Hel"}, "done": False}
            yield {"message": {"content": "lo"}, "done": True}

    gem = smoke.run_gemini_smoke(
        "gemini-3.5-flash", interface=_FakeInterface())
    assert gem["ok"] is True and gem["reply"] == "Hello"
    assert gem["time_to_first_token_ms"] is not None

    class _TTS:
        def __init__(self):
            self.kwargs = None

        def stream(self, **kwargs):
            self.kwargs = kwargs
            return iter([b"aa", b"bbb"])

    class _Client:
        def __init__(self):
            self.tts = _TTS()

    client = _Client()
    monkeypatch.setenv("FISH_VOICE_ID", "vid123")
    fish = smoke.run_fish_smoke("s3-pro-free", client=client)
    assert fish["ok"] is True
    assert fish["bytes"] == 5
    assert fish["time_to_first_audio_byte_ms"] is not None
    assert client.tts.kwargs["model"] == "s3-pro-free"
    assert client.tts.kwargs["reference_id"] == "vid123"
    assert "latency" not in client.tts.kwargs


def _write_wav(path: Path, seconds: float = 0.05):
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * int(16000 * seconds))


def test_stt_bench_wer_and_model_beam_loop(tmp_path):
    bench = _load_tool("stt_bench")
    assert bench.word_error_rate("Hello, WORLD!", "hello world") == 0.0
    assert bench.word_error_rate("a b", "a c") == 0.5
    assert bench.word_error_rate("a b", "a b c") == 0.5
    assert bench.DEFAULT_MODELS == (
        "large-v3-turbo", "distil-large-v3.5", "small.en")
    assert bench.DEFAULT_BEAMS == (1, 2, 5, 10)

    clips_dir = tmp_path / "clips"
    clips_dir.mkdir()
    _write_wav(clips_dir / "one.wav")
    (clips_dir / "one.txt").write_text("hello world", encoding="utf-8")

    loads = []
    transcribe_calls = []
    lines = []

    class _Seg:
        text = "hello word"

    class _FakeWhisper:
        def transcribe(self, audio, **kwargs):
            transcribe_calls.append(kwargs)
            return iter([_Seg()]), SimpleNamespace()

    fake_model = _FakeWhisper()

    def fake_load(factory, model_name, *, device="auto", compute_type="default"):
        loads.append((model_name, factory, device, compute_type))
        return fake_model, True

    result = bench.run_benchmark(
        clips_dir,
        models=("distil-large-v3.5",),
        beams=(1, 5),
        device="cpu",
        compute_type="int8",
        decode_fn=lambda path: [0.0],
        load_fn=fake_load,
        model_factory=object,
        printer=lines.append,
    )
    assert loads == [("distil-large-v3.5", object, "cpu", "int8")]
    assert [c["beam_size"] for c in transcribe_calls] == [1, 5]
    model_result = result["models"][0]
    assert model_result["load_seconds"] >= 0.0
    assert model_result["used_cache"] is True
    assert len(model_result["beams"]) == 2
    assert model_result["beams"][0]["avg_wer"] == pytest.approx(0.5)
    assert model_result["beams"][0]["clips"][0]["text"] == "hello word"
    joined = "\n".join(lines)
    assert "loaded in" in joined
    assert "latency=" in joined
    assert "wer=0.500" in joined


def test_distil_large_v35_recognized_and_loaded_through_whisper_cache():
    # Some import-time stubs replace faster_whisper/core under tests/test_headless.py
    # etc.; temporarily load the installed package and restore the stubs.
    with _real_module("faster_whisper") as faster_whisper:
        from core.whisper_cache import load_cached

        assert "distil-large-v3.5" in faster_whisper.available_models()

        calls = []

        class _Factory:
            def __init__(self, name, **kwargs):
                calls.append((name, kwargs))

        model, used_cache = load_cached(
            _Factory, "distil-large-v3.5", device="cpu", compute_type="int8")
        assert model is not None and used_cache is True
        assert calls == [(
            "distil-large-v3.5",
            {"device": "cpu", "compute_type": "int8", "local_files_only": True},
        )]
