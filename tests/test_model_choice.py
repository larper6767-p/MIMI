"""Model A/B harness tests: the .env GEMINI_MODEL override.

Feature 26a (voice upgrade, step 1): `core/config.Config` reads the
LLM name from the environment (`GEMINI_MODEL`) with the shipped
default kept as fallback, so swapping brains is a one-line .env edit
instead of a code change.  Also locks the conversation-temperature fix:
persona 1.5 -> 1.0 (1.5 was cooking the model into wobble).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

for _m in ("core", "core.config"):
    sys.modules.pop(_m, None)

from core import config as cfgmod                    # noqa: E402

_ROOT = Path(__file__).parent.parent


def test_env_overrides_the_brain(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gm-test")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom-model")
    c = cfgmod.Config()
    assert c.gemini_model == "gemini-custom-model"


def test_unset_env_keeps_the_shipped_default(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gm-test")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    c = cfgmod.Config()
    assert c.gemini_model == "gemini-3.5-flash"


def test_blank_env_falls_back_to_the_default(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gm-test")
    monkeypatch.setenv("GEMINI_MODEL", "   ")
    c = cfgmod.Config()
    assert c.gemini_model == "gemini-3.5-flash"


def test_persona_temperature_tuned_for_coherence():
    persona = json.loads(
        (_ROOT / "config" / "personality.json").read_text(encoding="utf-8")
    )
    t = persona["temperature"]
    assert isinstance(t, (int, float))
    assert 0.8 <= t <= 1.2, f"conversation temp drifted: {t}"
