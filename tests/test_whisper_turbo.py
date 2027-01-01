"""Feature 23: her ears — Whisper large-v3-turbo (auto GPU pick) + pin keys.

resolve_whisper_settings() now picks large-v3-turbo on CUDA: the same
encoder as large-v3 (English accuracy within noise of it) with 4 decoder
layers instead of 32 — several times faster transcription at about half
the VRAM, which matters on a 4 GB card. The no-GPU
fallback (small / cpu / int8) is unchanged, and personality.json may pin
whisper_model / whisper_device / whisper_compute_type explicitly.
"""
import importlib
import json
import sys
from pathlib import Path

for _m in ("core", "core.config"):
    sys.modules.pop(_m, None)
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
core_config = importlib.import_module("core.config")
Config = core_config.Config


def _fresh_cfg(monkeypatch, tmp_path, cuda: bool) -> "Config":
    """A Config whose CUDA probe answers deterministically."""
    monkeypatch.setattr(core_config, "_cuda_available", lambda: cuda)
    _tmp_personality(tmp_path)
    return Config(config_dir=tmp_path)


# ── the auto picks ────────────────────────────────────────────────────────────

def test_auto_gpu_resolves_to_turbo(monkeypatch, tmp_path):
    obj = _fresh_cfg(monkeypatch, tmp_path, cuda=True)
    model, device, compute = obj.resolve_whisper_settings()
    assert (model, device, compute) == ("large-v3-turbo", "cuda", "float16")


def test_auto_no_gpu_fallback_unchanged(monkeypatch, tmp_path):
    obj = _fresh_cfg(monkeypatch, tmp_path, cuda=False)
    model, device, compute = obj.resolve_whisper_settings()
    assert (model, device, compute) == ("small", "cpu", "int8")


def test_default_beam_size_is_five(monkeypatch, tmp_path):
    """Beam 5 matched beam 10 transcripts on the local eval set, ~23% faster."""
    obj = _fresh_cfg(monkeypatch, tmp_path, True)
    assert obj.whisper_beam_size == 5
    assert obj.whisper_vad_filter is True       # VAD overhead is negligible


def test_whisper_warmup_is_locked_and_backgrounded():
    src = (Path(__file__).parent.parent / "src" / "she.py").read_text(
        encoding="utf-8")
    joined = "".join(src.split())
    assert "self._whisper_lock=threading.RLock()" in joined
    assert 'with(getattr(self,"_whisper_lock",None)ornullcontext()):' in joined
    assert '"whisper-warmup"' in joined
    assert "vad_filter=False" in joined


def test_resolve_is_idempotent(monkeypatch, tmp_path):
    obj = _fresh_cfg(monkeypatch, tmp_path, cuda=True)
    first = obj.resolve_whisper_settings()
    assert obj.resolve_whisper_settings() == first


# ── pinning via personality.json (Feature 23 keys) ───────────────────────────

def _tmp_personality(tmp_path, **extra):
    real = json.loads(
        (Path(__file__).parent.parent / "config" / "personality.json")
        .read_text(encoding="utf-8"))
    for key in ("whisper_model", "whisper_device", "whisper_compute_type"):
        real.pop(key, None)
    real.update(extra)
    tmp = tmp_path / "personality.json"
    tmp.write_text(json.dumps(real, ensure_ascii=False), encoding="utf-8")
    return tmp


def test_personality_pin_overrides_whisper(monkeypatch, tmp_path):
    obj = _fresh_cfg(monkeypatch, tmp_path, cuda=True)
    obj.personality_file = _tmp_personality(
        tmp_path, whisper_model="large-v3", whisper_device="cuda",
        whisper_compute_type="float16")
    obj._load_personality()
    assert obj.resolve_whisper_settings() == ("large-v3", "cuda", "float16")


def test_pinned_model_kept_when_device_auto(monkeypatch, tmp_path):
    obj = _fresh_cfg(monkeypatch, tmp_path, cuda=True)
    obj.personality_file = _tmp_personality(
        tmp_path, whisper_model="large-v3")
    obj._load_personality()
    model, device, _compute = obj.resolve_whisper_settings()
    assert model == "large-v3"          # the pin is respected
    assert device == "cuda"             # the device still auto-resolves


def test_pin_reappearing_on_reload_re_resolves(monkeypatch, tmp_path):
    obj = _fresh_cfg(monkeypatch, tmp_path, cuda=True)
    obj.resolve_whisper_settings()
    assert obj.whisper_model == "large-v3-turbo"
    obj.personality_file = _tmp_personality(
        tmp_path, whisper_model="large-v3")
    obj._load_personality()             # a reload resets the resolved flag
    assert obj.resolve_whisper_settings()[0] == "large-v3"


def test_removing_pins_on_reload_restores_auto_selection(monkeypatch, tmp_path):
    obj = _fresh_cfg(monkeypatch, tmp_path, cuda=True)
    _tmp_personality(tmp_path, whisper_model="small", whisper_device="cpu",
                     whisper_compute_type="int8")
    obj._load_personality()
    assert obj.resolve_whisper_settings() == ("small", "cpu", "int8")
    _tmp_personality(tmp_path)
    obj._load_personality()
    assert obj.resolve_whisper_settings() == ("large-v3-turbo", "cuda", "float16")
