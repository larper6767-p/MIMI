"""Foundation fix 4: Cerebras -> Ollama automatic fallback tests.

All providers are fake: no network, no real API key and no Ollama daemon are
needed.  The tests cover every eligible error class, the no-mid-reply rule,
cooldowns, actionable neither-available messages, secret redaction, shared
summary/fact-extraction fallback, panel status and doctor provider reporting.
"""
from __future__ import annotations

import importlib
import json
import logging
import sys
import types
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

FAKE_KEY = "csk-test-secret-1234567890"


def _model_module():
    mod = sys.modules.get("core.model")
    if mod is not None and not getattr(mod, "__file__", None):
        sys.modules.pop("core.model", None)
        mod = None
    if mod is None:
        mod = importlib.import_module("core.model")
    return mod


@pytest.fixture
def model_env(monkeypatch):
    monkeypatch.setenv("CEREBRAS_API_KEY", FAKE_KEY)
    mod = _model_module()
    return mod


def _chunk(text: str, done: bool = False):
    return {
        "message": {"content": text},
        "done": done,
        "prompt_eval_count": 6,
        "eval_count": 4,
        "done_reason": "stop" if done else "",
    }


def _install_ollama(
    monkeypatch,
    mod,
    *,
    models=("miny:latest",),
    reply=("local reply",),
    list_error=None,
    chat_error=None,
    mid_chat_error=None,
):
    calls = []

    def fake_list():
        if list_error is not None:
            raise list_error
        return {"models": [{"name": name} for name in models]}

    def fake_chat(model, messages, stream=True, options=None):
        calls.append({"model": model, "messages": messages, "options": options})

        def gen():
            if chat_error is not None:
                raise chat_error
            for i, text in enumerate(reply):
                if mid_chat_error is not None and i == len(reply) - 1:
                    yield _chunk(text)
                    raise mid_chat_error
                yield _chunk(text)
            yield _chunk("", True)

        return gen()

    monkeypatch.setattr(mod.ollama, "list", fake_list)
    monkeypatch.setattr(mod.ollama, "chat", fake_chat)
    return calls


def _cerebras_chunk(text: str, finish=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(
            delta=SimpleNamespace(content=text),
            finish_reason=finish,
        )],
        usage=None,
    )


def _cerebras_final():
    return SimpleNamespace(
        choices=[SimpleNamespace(
            delta=SimpleNamespace(content=""),
            finish_reason="stop",
        )],
        usage=SimpleNamespace(prompt_tokens=9, completion_tokens=3),
    )


def _install_cerebras(
    monkeypatch,
    mod,
    *,
    reply=("cloud reply",),
    error=None,
    mid_error=None,
    error_factory=None,
):
    calls = []
    state = {"mode": "error" if error is not None or error_factory is not None else "ok"}

    class _Completions:
        def create(self, **kwargs):
            calls.append(kwargs)

            def gen():
                if state["mode"] == "error":
                    if error_factory is not None:
                        raise error_factory()
                    raise error
                for i, text in enumerate(reply):
                    if mid_error is not None and i == len(reply) - 1:
                        yield _cerebras_chunk(text)
                        raise mid_error
                    yield _cerebras_chunk(text)
                yield _cerebras_final()

            return gen()

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=_Completions()),
    )
    monkeypatch.setattr(mod, "Cerebras", lambda **kwargs: client)
    return calls, state


def _make_model(mod, **kwargs):
    params = dict(
        model_name="cerebras-test-model",
        primary_provider="cerebras",
        cerebras_model="cerebras-test-model",
        ollama_model="miny:latest",
        fallback_enabled=True,
    )
    params.update(kwargs)
    return mod.ModelInterface(**params)


def _collect_text(model, messages=None, **kwargs):
    return "".join(
        chunk["message"]["content"]
        for chunk in model.stream_chat(
            messages or [{"role": "user", "content": "hello"}], **kwargs)
        if chunk["message"]["content"]
    )


class _StatusError(Exception):
    def __init__(self, status_code, text):
        self.status_code = status_code
        super().__init__(text)


@pytest.mark.parametrize(
    "make_error,expected_notice",
    [
        (lambda: _StatusError(401, "Unauthorized"), "API key"),
        (lambda: RuntimeError("HTTP Error 402: Payment Required"),
         "payment/quota required"),
        (lambda: _StatusError(403, "Forbidden"), "permission denied"),
        (lambda: _StatusError(429, "Too Many Requests"), "rate limit"),
        (lambda: _StatusError(503, "Service Unavailable"), "server error"),
        (lambda: TimeoutError("request timed out"), "timed out"),
        (lambda: ConnectionError("Failed to connect to host"), "could not be reached"),
    ],
)
def test_eligible_cerebras_errors_fall_back_to_ollama(
    model_env, monkeypatch, make_error, expected_notice,
):
    mod = model_env
    _install_cerebras(monkeypatch, mod, error=make_error())
    ollama_calls = _install_ollama(monkeypatch, mod)
    notices = []
    model = _make_model(mod, notice_callback=notices.append)

    assert _collect_text(model) == "local reply"
    assert ollama_calls and ollama_calls[0]["model"] == "miny:latest"
    assert len(notices) == 1
    assert "using local model miny:latest" in notices[0]
    assert expected_notice in notices[0]
    status = model.provider_status(probe=True)
    assert status["fallback_active"] is True
    assert status["cerebras"]["state"] == "cooling"
    assert status["ollama"]["status"] == "ok"
    assert notices[0] in status["notice"]


def test_ineligible_400_does_not_fall_back(model_env, monkeypatch):
    mod = model_env
    _install_cerebras(monkeypatch, mod, error=_StatusError(400, "Bad Request"))
    ollama_calls = _install_ollama(monkeypatch, mod)
    notices = []
    model = _make_model(mod, notice_callback=notices.append)

    with pytest.raises(mod.ModelUnavailableError) as exc_info:
        _collect_text(model)
    msg = exc_info.value.user_message
    assert "HTTP 400" in msg
    assert "brain glitched" not in msg.lower()
    assert "Fix:" in msg
    assert ollama_calls == []
    assert notices == []


def test_no_fallback_mid_reply_after_chunk_emitted(model_env, monkeypatch):
    mod = model_env
    _install_cerebras(monkeypatch, mod, reply=("partial reply",),
                      mid_error=ConnectionError("connection reset"))
    ollama_calls = _install_ollama(monkeypatch, mod)
    notices = []
    model = _make_model(mod, notice_callback=notices.append)

    emitted = []
    with pytest.raises(mod.ModelUnavailableError) as exc_info:
        for chunk in model.stream_chat([{"role": "user", "content": "hello"}]):
            emitted.append(chunk["message"]["content"])
    assert emitted == ["partial reply"]
    assert exc_info.value.partial is True
    assert "stopped mid-reply" in exc_info.value.user_message
    assert ollama_calls == []
    assert notices == []


def test_auth_cooldown_longer_than_transient_and_notice_once(model_env, monkeypatch):
    mod = model_env
    calls, state = _install_cerebras(
        monkeypatch, mod, error=_StatusError(402, "Payment Required"))
    ollama_calls = _install_ollama(monkeypatch, mod)
    notices = []
    now = [1000.0]
    model = _make_model(
        mod, notice_callback=notices.append, clock=lambda: now[0],
    )

    assert _collect_text(model) == "local reply"
    assert len(calls) == 1
    assert len(ollama_calls) == 1
    assert len(notices) == 1

    # Past the transient 60s window but still inside the auth/billing 900s one.
    now[0] += 120.0
    assert _collect_text(model) == "local reply"
    assert len(calls) == 1
    assert len(ollama_calls) == 2
    assert len(notices) == 1
    status = model.provider_status(probe=False)
    assert 700 < status["cerebras"]["cooldown_remaining_s"] <= 781

    # After the long cooldown expires, Cerebras is retried and can recover.
    now[0] += 800.0
    state["mode"] = "ok"
    assert _collect_text(model) == "cloud reply"
    assert len(calls) == 2
    status = model.provider_status(probe=False)
    assert status["fallback_active"] is False
    assert status["cerebras"]["state"] == "ready"
    assert status["cerebras"]["cooldown_remaining_s"] == 0


def test_transient_cooldown_retries_after_about_a_minute(model_env, monkeypatch):
    mod = model_env
    calls, state = _install_cerebras(
        monkeypatch, mod, error=_StatusError(429, "Too Many Requests"))
    _install_ollama(monkeypatch, mod)
    notices = []
    now = [500.0]
    model = _make_model(
        mod, notice_callback=notices.append, clock=lambda: now[0],
    )
    assert _collect_text(model) == "local reply"
    assert len(calls) == 1

    now[0] += 30.0
    assert _collect_text(model) == "local reply"
    assert len(calls) == 1

    now[0] += 31.0
    state["mode"] = "ok"
    assert _collect_text(model) == "cloud reply"
    assert len(calls) == 2
    assert len(notices) == 1


def test_neither_available_explains_both_providers_and_fixes(model_env, monkeypatch):
    mod = model_env
    _install_cerebras(monkeypatch, mod, error=_StatusError(402, "Payment Required"))
    _install_ollama(
        monkeypatch, mod,
        list_error=ConnectionError("Failed to connect to Ollama"),
    )
    notices = []
    model = _make_model(mod, notice_callback=notices.append)

    with pytest.raises(mod.ModelUnavailableError) as exc_info:
        _collect_text(model)
    msg = exc_info.value.user_message
    assert "402" in msg
    assert "payment/quota required" in msg
    assert "Ollama" in msg
    assert "not reachable" in msg
    assert "ollama serve" in msg
    assert "Fix:" in msg
    assert "brain glitched" not in msg.lower()
    assert notices == []
    assert FAKE_KEY not in msg
    assert FAKE_KEY not in json.dumps(model.provider_status(probe=False))


def test_missing_ollama_model_blocks_fallback_and_explains_pull(model_env, monkeypatch):
    mod = model_env
    _install_cerebras(monkeypatch, mod, error=_StatusError(500, "Server Error"))
    ollama_calls = _install_ollama(monkeypatch, mod, models=("other:latest",))
    model = _make_model(mod, ollama_model="miny:latest")

    with pytest.raises(mod.ModelUnavailableError) as exc_info:
        _collect_text(model)
    msg = exc_info.value.user_message
    assert "miny:latest" in msg
    assert "not installed" in msg
    assert "ollama pull miny:latest" in msg
    assert ollama_calls == []


def test_fallback_disabled_never_calls_ollama(model_env, monkeypatch):
    mod = model_env
    _install_cerebras(monkeypatch, mod, error=_StatusError(401, "Unauthorized"))
    ollama_calls = _install_ollama(monkeypatch, mod)
    model = _make_model(mod, fallback_enabled=False)

    with pytest.raises(mod.ModelUnavailableError) as exc_info:
        _collect_text(model)
    msg = exc_info.value.user_message
    assert "fallback is turned off" in msg
    assert "Settings > Brain" in msg
    assert ollama_calls == []


def test_primary_ollama_failure_is_actionable_and_never_canned(model_env, monkeypatch):
    mod = model_env
    _install_ollama(monkeypatch, mod, chat_error=ConnectionError("connection refused"))
    model = _make_model(mod, primary_provider="ollama")

    with pytest.raises(mod.ModelUnavailableError) as exc_info:
        _collect_text(model)
    msg = exc_info.value.user_message
    assert "Ollama" in msg
    assert "Fix:" in msg
    assert "ollama serve" in msg
    assert "brain glitched" not in msg.lower()


def test_missing_cerebras_key_falls_back_with_clear_notice(model_env, monkeypatch):
    mod = model_env
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    _install_cerebras(monkeypatch, mod, error=AssertionError("should not be called"))
    ollama_calls = _install_ollama(monkeypatch, mod)
    notices = []
    model = _make_model(mod, notice_callback=notices.append)

    assert _collect_text(model, [{"role": "user", "content": "hi"}]) == "local reply"
    assert ollama_calls
    assert len(notices) == 1
    assert "API key is missing" in notices[0]
    assert "using local model miny:latest" in notices[0]


def test_api_key_never_logged_or_displayed(model_env, monkeypatch, caplog):
    mod = model_env
    secret = "csk-very-secret-value-987654321"
    monkeypatch.setenv("CEREBRAS_API_KEY", secret)
    _install_cerebras(
        monkeypatch, mod,
        error=RuntimeError(
            f"HTTP 402 Payment Required Authorization: Bearer {secret} key={secret}"),
    )
    _install_ollama(monkeypatch, mod)
    notices = []
    caplog.set_level(logging.DEBUG)
    model = _make_model(mod, notice_callback=notices.append)

    assert _collect_text(model) == "local reply"
    assert notices
    blob = "\n".join([
        *notices,
        caplog.text,
        json.dumps(model.provider_status(probe=True)),
        str(model._last_error_message),
    ])
    assert secret not in blob


def test_summarize_uses_same_fallback_path(model_env, monkeypatch):
    mod = model_env
    _install_cerebras(monkeypatch, mod, error=_StatusError(402, "Payment Required"))
    ollama_calls = _install_ollama(
        monkeypatch, mod, reply=("- User likes green tea",))
    notices = []
    model = _make_model(mod, notice_callback=notices.append)

    summary = model.summarize(
        [{"role": "user", "content": "I like green tea"}], "Evelyn")
    assert summary == "- User likes green tea"
    assert ollama_calls and ollama_calls[0]["model"] == "miny:latest"
    assert len(notices) == 1 and "using local model" in notices[0]


def test_fact_extraction_uses_same_fallback_path(model_env, monkeypatch):
    mod = model_env
    _install_cerebras(monkeypatch, mod, error=_StatusError(402, "Payment Required"))
    ollama_calls = _install_ollama(
        monkeypatch, mod,
        reply=('{"facts": ["User likes drinking green tea every morning."]}',),
    )
    notices = []
    model = _make_model(mod, notice_callback=notices.append)

    from she import VoiceCompanion

    obj = object.__new__(VoiceCompanion)
    obj.model = model

    class _Config:
        auto_extract_facts = True

        def __init__(self):
            self.saved = []

        def save_memory(self, facts):
            self.saved.append(list(facts))

    class _Memory:
        def __init__(self):
            self.facts = []

        def get_facts(self):
            return list(self.facts)

        def add_fact(self, fact):
            self.facts.append(fact)

    obj.config = _Config()
    obj.memory = _Memory()
    obj.vector_store = None
    obj._fact_extract_warn = None
    warnings = []
    obj._notify_user = lambda text: warnings.append(text)

    obj._extract_facts("I drink green tea every morning.", "That sounds nice.")

    assert ollama_calls and ollama_calls[0]["model"] == "miny:latest"
    assert len(notices) == 1 and "using local model" in notices[0]
    assert warnings == []
    assert obj.memory.facts
    assert obj.config.saved


def test_provider_settings_schema_and_panel_status_fields(model_env, tmp_path):
    from core.settings import load_schema
    from gui.panel_bridge import _default_status

    schema = load_schema()
    by_id = {s["id"]: s for s in schema["settings"]}
    assert by_id["brain.primary_provider"]["default"] == "cerebras"
    assert by_id["brain.primary_provider"]["storage"]["path"] == "llm_primary_provider"
    assert by_id["brain.fallback_enabled"]["type"] == "toggle"
    assert by_id["brain.fallback_enabled"]["default"] is True
    assert by_id["brain.ollama_model"]["storage"]["path"] == "local_model"
    assert by_id["brain.ollama_model"]["default"] == "miny:latest"
    assert all(by_id[key]["apply"] == "live" for key in (
        "brain.primary_provider", "brain.fallback_enabled", "brain.ollama_model"))

    (tmp_path / "config").mkdir()
    (tmp_path / "state").mkdir()
    (tmp_path / "config" / "personality.json").write_text(
        json.dumps({
            "name": "Test",
            "llm_primary_provider": "cerebras",
            "llm_fallback_enabled": True,
            "local_model": "miny:latest",
        }),
        encoding="utf-8",
    )
    status = _default_status(tmp_path)
    brain = status["brain"]
    assert brain["primary"] == "cerebras"
    assert "cerebras" in brain and "ollama" in brain
    assert brain["ollama"]["model"] == "miny:latest"
    assert FAKE_KEY not in json.dumps(status)


def test_doctor_reports_ollama_model_presence():
    import doctor

    def get(url, timeout):
        return 200, json.dumps({"models": [{"name": "miny:latest"}]}).encode()

    ok = doctor.check_ollama(get=get, model="miny:latest")
    assert ok.status == doctor.OK
    assert "installed" in ok.detail

    missing = doctor.check_ollama(get=get, model="absent:latest")
    assert missing.status == doctor.WARN
    assert "not installed" in missing.detail
    assert "ollama pull absent:latest" in missing.detail


def test_doctor_cerebras_reports_402_without_key():
    import doctor

    key = "csk-doctor-secret-123456789"

    def post(url, payload, headers, timeout):
        raise urllib.error.HTTPError(
            url, 402, "Payment Required", hdrs=None, fp=None)

    check = doctor.check_cerebras(key, "gpt-oss-120b", post=post)
    assert check.status == doctor.FAIL
    assert "402" in check.detail
    assert "Payment Required" in check.detail
    assert key not in check.detail

    def post_body(url, payload, headers, timeout):
        return 402, f'{{"error": "bad key {key}"}}'.encode()

    check2 = doctor.check_cerebras(key, "gpt-oss-120b", post=post_body)
    assert "402" in check2.detail
    assert key not in check2.detail
    assert "[redacted]" in check2.detail
