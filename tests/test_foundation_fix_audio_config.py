"""Regression tests for configurable microphone and barge-in sensitivity."""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _purge_poisoned() -> None:
    for name in list(sys.modules):
        if (
            name in ("app", "she", "core", "memory", "body_tags", "body_stats",
                     "dotenv", "pydantic_settings", "chromadb",
                     "fishaudio", "faster_whisper", "sounddevice", "ollama",
                     "cerebras", "cerebras.cloud", "cerebras.cloud.sdk",
                     "pycaw", "pycaw.pycaw")
            or name.startswith((
                "core.", "memory.", "dotenv.", "pydantic_settings.",
                "chromadb.", "fishaudio.", "faster_whisper.", "sounddevice.",
                "ollama.", "cerebras.", "pycaw.",
            ))
        ):
            sys.modules.pop(name, None)


def _wait_for(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


class _Stream:
    def __init__(self, levels, default=0.0):
        self.levels = list(levels)
        self.default = float(default)
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, block):
        level = self.levels[self.calls] if self.calls < len(self.levels) else self.default
        self.calls += 1
        return np.full(block, float(level), dtype=np.float32), None


class _FakeSD:
    def __init__(self, levels=None, default=0.0):
        self.levels = list(levels or [])
        self.default = default
        self.streams = []

    def InputStream(self, **kwargs):
        stream = _Stream(self.levels, self.default)
        self.streams.append(stream)
        return stream


# ── Calibration / detector wiring ────────────────────────────────────────────


def test_calibrate_noise_uses_multiplier_floor_and_sample_count(monkeypatch):
    _purge_poisoned()
    from core import recording

    stream = _Stream([0.1] * 20)
    threshold = recording.calibrate_noise(
        stream, 480, samples=4, threshold_multiplier=5.0, noise_floor=0.01
    )
    assert stream.calls == 4
    assert threshold == pytest.approx(0.5)

    stream2 = _Stream([0.0005] * 10)
    threshold2 = recording.calibrate_noise(
        stream2, 480, samples=3, threshold_multiplier=3.0, noise_floor=0.01
    )
    assert threshold2 == pytest.approx(0.01)


def test_record_until_silence_forwards_sensitivity_and_uses_threshold(monkeypatch):
    _purge_poisoned()
    from core import recording

    captured = {}

    def fake_calibrate(stream, block, samples=15, threshold_multiplier=3.0,
                       noise_floor=0.01):
        captured.update(
            samples=samples,
            threshold_multiplier=threshold_multiplier,
            noise_floor=noise_floor,
        )
        return 0.5

    monkeypatch.setattr(recording, "calibrate_noise", fake_calibrate)
    fake_sd = _FakeSD(levels=[0.1, 0.1, 0.6, 0.0, 0.0], default=0.0)
    monkeypatch.setattr(recording, "sd", fake_sd)
    clock = {"t": 0.0}

    def fake_time():
        clock["t"] += 0.03
        return clock["t"]

    monkeypatch.setattr(recording.time, "time", fake_time)
    audio = recording.record_until_silence(
        sample_rate=16000,
        max_seconds=5.0,
        silence_seconds=0.06,
        wait_seconds=2.0,
        threshold_multiplier=4.5,
        noise_floor=0.02,
        calibration_samples=7,
    )
    assert captured == {
        "samples": 7,
        "threshold_multiplier": 4.5,
        "noise_floor": 0.02,
    }
    assert audio is not None and audio.size > 0


def test_record_until_silence_synthetic_noise_speech_levels(monkeypatch):
    _purge_poisoned()
    from core import recording

    clock = {"t": 0.0}

    def fake_time():
        clock["t"] += 0.03
        return clock["t"]

    monkeypatch.setattr(recording.time, "time", fake_time)

    # 15 calibration blocks at 0.01 -> noise floor 0.01.  Speech at 0.05 is
    # above 3.0x (0.03) but below 10.0x (0.10).
    levels = [0.01] * 15 + [0.05, 0.05, 0.05, 0.0, 0.0]
    fake_sd = _FakeSD(levels=levels, default=0.0)
    monkeypatch.setattr(recording, "sd", fake_sd)
    audio = recording.record_until_silence(
        sample_rate=16000,
        max_seconds=2.0,
        silence_seconds=0.06,
        wait_seconds=1.0,
        threshold_multiplier=3.0,
        noise_floor=0.01,
        calibration_samples=15,
    )
    assert audio is not None

    clock["t"] = 0.0
    fake_sd2 = _FakeSD(levels=levels, default=0.0)
    monkeypatch.setattr(recording, "sd", fake_sd2)
    audio_low_sensitivity = recording.record_until_silence(
        sample_rate=16000,
        max_seconds=2.0,
        silence_seconds=0.06,
        wait_seconds=0.5,
        threshold_multiplier=10.0,
        noise_floor=0.01,
        calibration_samples=15,
    )
    assert audio_low_sensitivity is None


def test_short_capture_forwards_sensitivity(monkeypatch):
    _purge_poisoned()
    from core import recording

    captured = {}

    def fake_calibrate(stream, block, samples=15, threshold_multiplier=3.0,
                       noise_floor=0.01):
        captured.update(
            samples=samples,
            threshold_multiplier=threshold_multiplier,
            noise_floor=noise_floor,
        )
        return 0.2

    monkeypatch.setattr(recording, "calibrate_noise", fake_calibrate)
    monkeypatch.setattr(recording, "sd", _FakeSD(levels=[0.3], default=0.0))
    clock = {"t": 0.0}

    def fake_time():
        clock["t"] += 0.2
        return clock["t"]

    monkeypatch.setattr(recording.time, "time", fake_time)
    result = recording._record_short(
        16000,
        max_seconds=0.4,
        threshold_multiplier=4.0,
        noise_floor=0.03,
        calibration_samples=6,
    )
    assert captured == {
        "samples": 6,
        "threshold_multiplier": 4.0,
        "noise_floor": 0.03,
    }
    assert result is not None


# ── InterruptMonitor configurable sensitivity ────────────────────────────────


class _MonitorStream:
    def __init__(self, sd):
        self.sd = sd
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, block):
        self.calls += 1
        if self.calls <= self.sd.calibration_count:
            level = self.sd.noise_level
        else:
            time.sleep(0.002)
            level = self.sd.level
        return np.full(block, float(level), dtype=np.float32), None


class _MonitorSD:
    def __init__(self, *, calibration_count=3, noise_level=0.01, level=0.04):
        self.calibration_count = calibration_count
        self.noise_level = noise_level
        self.level = level
        self.streams = []

    def InputStream(self, **kwargs):
        stream = _MonitorStream(self)
        self.streams.append(stream)
        return stream


def test_interrupt_monitor_uses_configured_threshold_floor_and_samples(monkeypatch):
    _purge_poisoned()
    from core import recording

    fake_sd = _MonitorSD(calibration_count=3, noise_level=0.01, level=0.04)
    monkeypatch.setattr(recording, "sd", fake_sd)
    # noise 0.01 * 5.0 = 0.05 > floor 0.01: 0.04 must NOT trigger.
    monitor = recording.InterruptMonitor(
        sample_rate=16000,
        threshold_multiplier=5.0,
        noise_floor=0.01,
        calibration_samples=3,
    )
    try:
        monitor.start(turn_token="turn")
        assert _wait_for(
            lambda: fake_sd.streams and fake_sd.streams[0].calls >= 8
        )
        assert fake_sd.streams[0].calls > 3
        assert monitor.triggered is False
        fake_sd.level = 0.06
        assert _wait_for(lambda: monitor.triggered is True)
    finally:
        monitor.stop(timeout=1.0)

    # The floor itself can make a low multiplier trigger above a quiet room.
    fake_sd2 = _MonitorSD(calibration_count=2, noise_level=0.001, level=0.02)
    monkeypatch.setattr(recording, "sd", fake_sd2)
    monitor2 = recording.InterruptMonitor(
        sample_rate=16000,
        threshold_multiplier=1.0,
        noise_floor=0.03,
        calibration_samples=2,
    )
    try:
        monitor2.start(turn_token="turn")
        assert _wait_for(lambda: fake_sd2.streams and fake_sd2.streams[0].calls >= 6)
        assert monitor2.triggered is False
        fake_sd2.level = 0.04
        assert _wait_for(lambda: monitor2.triggered is True)
    finally:
        monitor2.stop(timeout=1.0)


# ── Config loading/validation ────────────────────────────────────────────────


def _write_personality(config_dir: Path) -> None:
    (config_dir / "personality.json").write_text(
        json.dumps({
            "name": "Test",
            "system_prompt": "Hello.",
            "greeting": "Hi.",
            "temperature": 0.7,
            "max_reply_length": 120,
        }),
        encoding="utf-8",
    )


def test_config_loads_validates_and_reloads_audio_input(tmp_path, caplog):
    _purge_poisoned()
    import logging
    from core.config import Config

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    _write_personality(cfg_dir)

    cfg = Config(config_dir=cfg_dir, state_dir=tmp_path / "state")
    assert cfg.vad_threshold_multiplier == 3.0
    assert cfg.vad_noise_floor == 0.01
    assert cfg.vad_calibration_samples == 15
    assert cfg.wake_word_calibration_samples == 5
    assert cfg.barge_in_threshold_multiplier == 3.5
    assert cfg.barge_in_noise_floor == 0.015
    assert cfg.barge_in_calibration_samples == 12
    assert cfg.barge_in_grace_ms == 500

    (cfg_dir / "audio_input.json").write_text(
        json.dumps({
            "vad_threshold_multiplier": 4.5,
            "vad_noise_floor": 0.02,
            "vad_calibration_samples": 8,
            "wake_word_calibration_samples": 4,
            "barge_in_threshold_multiplier": 6.0,
            "barge_in_noise_floor": 0.03,
            "barge_in_calibration_samples": 10,
            "barge_in_grace_ms": 750,
        }),
        encoding="utf-8",
    )
    cfg.reload()
    assert cfg.vad_threshold_multiplier == 4.5
    assert cfg.vad_noise_floor == 0.02
    assert cfg.vad_calibration_samples == 8
    assert cfg.wake_word_calibration_samples == 4
    assert cfg.barge_in_threshold_multiplier == 6.0
    assert cfg.barge_in_noise_floor == 0.03
    assert cfg.barge_in_calibration_samples == 10
    assert cfg.barge_in_grace_ms == 750

    # Invalid entries fall back per-key; valid entries in the same file load.
    (cfg_dir / "audio_input.json").write_text(
        json.dumps({
            "vad_threshold_multiplier": -1,
            "vad_noise_floor": 0.025,
            "barge_in_calibration_samples": 2.5,
            "barge_in_grace_ms": "fast",
            "barge_in_threshold_multiplier": 99,
        }),
        encoding="utf-8",
    )
    with caplog.at_level(logging.WARNING, logger="core.config"):
        cfg.reload()
    assert cfg.vad_threshold_multiplier == 3.0
    assert cfg.vad_noise_floor == 0.025
    assert cfg.barge_in_calibration_samples == 12
    assert cfg.barge_in_grace_ms == 500
    assert cfg.barge_in_threshold_multiplier == 3.5
    assert "audio_input.json" in caplog.text

    # Malformed JSON does not crash startup/reload; defaults win.
    (cfg_dir / "audio_input.json").write_text("{broken", encoding="utf-8")
    cfg.reload()
    assert cfg.vad_threshold_multiplier == 3.0
    assert cfg.vad_noise_floor == 0.01


# ── Schema and live-apply helper ─────────────────────────────────────────────


def test_schema_exposes_voice_mic_and_barge_in_sensitivity():
    schema = json.loads((ROOT / "config" / "settings_schema.json").read_text(encoding="utf-8"))
    voice = {s["label"]: s for s in schema["settings"] if s["group"] == "voice"}
    mic = voice["Mic sensitivity"]
    barge = voice["Barge-in sensitivity"]
    assert mic["storage"]["kind"] == "json"
    assert mic["storage"]["file"] == "config/audio_input.json"
    assert mic["storage"]["path"] == "vad_threshold_multiplier"
    assert mic["default"] == 3.0
    assert mic["apply"] == "live"
    assert barge["storage"]["path"] == "barge_in_threshold_multiplier"
    assert barge["default"] == 3.5
    assert barge["apply"] == "live"

    audio = json.loads((ROOT / "config" / "audio_input.json").read_text(encoding="utf-8"))
    for label in (
        "Mic sensitivity", "Barge-in sensitivity", "Mic noise floor",
        "Mic calibration samples", "Wake-word calibration samples",
        "Barge-in noise floor", "Barge-in calibration samples",
        "Barge-in grace period",
    ):
        setting = voice[label]
        assert setting["description"].strip()
        assert setting["storage"]["path"] in audio


def test_apply_audio_config_updates_wake_detector_and_monitor():
    _purge_poisoned()
    from she import VoiceCompanion

    cfg = SimpleNamespace(
        vad_threshold_multiplier=4.2,
        vad_noise_floor=0.02,
        wake_word_calibration_samples=7,
        barge_in_threshold_multiplier=5.5,
        barge_in_noise_floor=0.03,
        barge_in_calibration_samples=9,
    )
    obj = SimpleNamespace(
        config=cfg,
        wake_detector=SimpleNamespace(),
        interrupt_monitor=SimpleNamespace(),
    )
    VoiceCompanion.apply_audio_config(obj)
    assert obj.wake_detector.threshold_multiplier == 4.2
    assert obj.wake_detector.noise_floor == 0.02
    assert obj.wake_detector.calibration_samples == 7
    assert obj.interrupt_monitor.threshold_multiplier == 5.5
    assert obj.interrupt_monitor.noise_floor == 0.03
    assert obj.interrupt_monitor.calibration_samples == 9


def test_record_plain_passes_mic_sensitivity_to_detector(monkeypatch):
    _purge_poisoned()
    import she

    captured = {}
    monkeypatch.setattr(
        she,
        "record_until_silence",
        lambda **kwargs: captured.update(kwargs),
    )
    cfg = SimpleNamespace(
        sample_rate=16000,
        vad_threshold_multiplier=4.2,
        vad_noise_floor=0.02,
        vad_calibration_samples=7,
    )
    obj = SimpleNamespace(config=cfg, max_record_seconds=20.0)
    she.VoiceCompanion._record_plain(obj)
    assert captured["threshold_multiplier"] == 4.2
    assert captured["noise_floor"] == 0.02
    assert captured["calibration_samples"] == 7
