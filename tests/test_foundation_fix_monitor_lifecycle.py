"""Regression tests for cross-turn InterruptMonitor lifecycle isolation."""
from __future__ import annotations

import logging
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
        time.sleep(0.01)
    return bool(predicate())


# ── InterruptMonitor generation/token tests ──────────────────────────────────


class _FakeStream:
    def __init__(self, sd, index: int):
        self.sd = sd
        self.index = index
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, block):
        self.calls += 1
        if self.index == 0 and self.calls > 12:
            self.sd.noise_done.set()
            if self.sd.block_kind == "until_release" or (
                self.sd.block_kind == "first_voice_release" and not self.sd.released
            ):
                self.sd.voice_entered.set()
                self.sd.release_voice.wait(3.0)
                if self.sd.block_kind == "first_voice_release":
                    self.sd.released = True
                return np.ones(block, dtype=np.float32), None
        if self.index == 0 and self.calls <= 12:
            self.sd.noise_calls += 1
        time.sleep(self.sd.read_delay)
        if self.index == 0:
            self.sd.loop_reached.set()
        return np.zeros(block, dtype=np.float32), None


class _FakeSD:
    def __init__(
        self,
        *,
        block_kind: str = "",
        read_delay: float = 0.002,
        loud_first_voice: bool = False,
    ):
        self.block_kind = block_kind
        self.read_delay = read_delay
        self.loud_first_voice = loud_first_voice
        self.released = False
        self.noise_calls = 0
        self.noise_done = threading.Event()
        self.loop_reached = threading.Event()
        self.voice_entered = threading.Event()
        self.release_voice = threading.Event()
        self.streams: list[_FakeStream] = []

    def InputStream(self, **kwargs):
        stream = _FakeStream(self, len(self.streams))
        self.streams.append(stream)
        return stream


def _recording(monkeypatch):
    _purge_poisoned()
    from core import recording

    return recording


def test_interrupt_monitor_stale_tokens_and_single_live_worker(monkeypatch):
    recording = _recording(monkeypatch)
    fake_sd = _FakeSD(read_delay=0.002)
    monkeypatch.setattr(recording, "sd", fake_sd)
    monitor = recording.InterruptMonitor(sample_rate=16000)
    try:
        assert monitor.start(turn_token="turn-1") == "turn-1"
        assert _wait_for(lambda: fake_sd.loop_reached.is_set())
        monitor.trip()
        assert monitor.triggered is True

        # Starting the next turn invalidates/joins the old worker, starts no
        # overlapping worker, and clears the previous turn's trigger.
        assert monitor.start(turn_token="turn-2") == "turn-2"
        assert monitor.triggered is False
        live = [t for t in threading.enumerate() if t.name == "InterruptMonitor" and t.is_alive()]
        assert len(live) == 1
        old_thread = live[0]

        monitor.trip()
        # A late finalizer from turn 1 must not reset or stop turn 2.
        assert monitor.reset(turn_token="turn-1") is False
        assert monitor.triggered is True
        assert monitor.stop(turn_token="turn-1", timeout=0.2) is True
        assert monitor.triggered is True
        assert old_thread.is_alive()

        assert monitor.reset(turn_token="turn-2") is True
        assert monitor.triggered is False
        assert monitor.stop(turn_token="turn-2", timeout=1.0) is True
        assert old_thread.is_alive() is False
        # Idempotent second stop.
        assert monitor.stop(turn_token="turn-2", timeout=1.0) is True
    finally:
        monitor.stop(timeout=1.0)


def test_interrupt_monitor_old_worker_voice_after_new_start_cannot_trigger(monkeypatch):
    recording = _recording(monkeypatch)
    fake_sd = _FakeSD(block_kind="first_voice_release", read_delay=0.002)
    monkeypatch.setattr(recording, "sd", fake_sd)
    monitor = recording.InterruptMonitor(sample_rate=16000)
    try:
        monitor.start(turn_token="turn-1")
        assert fake_sd.voice_entered.wait(1.0)
        # The old worker is blocked in a voice-level read.  Start the new turn
        # first (which asks it to stop), then let the old loud block return.
        timer = threading.Timer(0.02, fake_sd.release_voice.set)
        timer.start()
        monitor.start(turn_token="turn-2")
        timer.join(timeout=1.0)
        assert monitor.triggered is False
        assert fake_sd.streams and len(fake_sd.streams) >= 2
        # Only the turn-2 worker remains.
        live = [t for t in threading.enumerate() if t.name == "InterruptMonitor" and t.is_alive()]
        assert len(live) == 1
    finally:
        monitor.stop(timeout=1.0)


def test_interrupt_monitor_stuck_old_worker_blocks_second_start_and_logs(monkeypatch, caplog):
    recording = _recording(monkeypatch)
    fake_sd = _FakeSD(block_kind="until_release", read_delay=0.002)
    monkeypatch.setattr(recording, "sd", fake_sd)
    monitor = recording.InterruptMonitor(sample_rate=16000)
    monitor._start_join_timeout = 0.05
    try:
        monitor.start(turn_token="turn-1")
        assert fake_sd.voice_entered.wait(1.0)
        with caplog.at_level(logging.WARNING, logger="core.recording"):
            monitor.start(turn_token="turn-2")
        assert "not starting a second worker" in caplog.text
        live = [t for t in threading.enumerate() if t.name == "InterruptMonitor" and t.is_alive()]
        assert len(live) == 1
        assert len(fake_sd.streams) == 1

        fake_sd.release_voice.set()
        assert monitor.stop(turn_token="turn-2", timeout=1.0) is True
        assert _wait_for(
            lambda: not any(
                t.name == "InterruptMonitor" and t.is_alive()
                for t in threading.enumerate()
            )
        )
        # Once the old worker exited, a fresh turn may create exactly one new
        # worker.
        monitor.start(turn_token="turn-3")
        live = [t for t in threading.enumerate() if t.name == "InterruptMonitor" and t.is_alive()]
        assert len(live) == 1
    finally:
        fake_sd.release_voice.set()
        monitor.stop(timeout=1.0)


def test_interrupt_monitor_stop_timeout_logs_and_is_idempotent(monkeypatch, caplog):
    recording = _recording(monkeypatch)
    fake_sd = _FakeSD(block_kind="until_release", read_delay=0.002)
    monkeypatch.setattr(recording, "sd", fake_sd)
    monitor = recording.InterruptMonitor(sample_rate=16000)
    try:
        monitor.start(turn_token="turn-1")
        assert fake_sd.voice_entered.wait(1.0)
        with caplog.at_level(logging.WARNING, logger="core.recording"):
            assert monitor.stop(timeout=0.05) is False
        assert "InterruptMonitor worker did not stop" in caplog.text
        fake_sd.release_voice.set()
        assert monitor.stop(timeout=1.0) is True
        assert monitor.stop(timeout=1.0) is True
    finally:
        fake_sd.release_voice.set()
        monitor.stop(timeout=1.0)


# ── PetCompanion finalizer / recovery trigger tests ─────────────────────────


class _Sink:
    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)


class _FakeBus:
    def __init__(self):
        for name in (
            "status", "typing", "text", "mood", "start", "end", "vision",
            "listening", "notice", "proact", "voice_issue",
        ):
            setattr(self, name, _Sink())


class _FakeMemory:
    def __init__(self):
        self.turns = []
        self.after = 0

    def log_turn(self, role, text, mood=None):
        self.turns.append((role, text))

    def after_turn(self):
        self.after += 1


class _TokenMonitor:
    def __init__(self):
        self.triggered = False
        self.starts = []
        self.stops = []
        self.resets = []
        self.current_token = None

    def start(self, turn_token=None):
        self.starts.append(turn_token)
        self.current_token = turn_token
        self.triggered = False

    def stop(self, timeout=0.0, *, turn_token=None):
        self.stops.append((turn_token, timeout))
        if turn_token is not None and turn_token != self.current_token:
            return True
        return True

    def reset(self, *, turn_token=None):
        self.resets.append(turn_token)
        if turn_token is not None and turn_token != self.current_token:
            return False
        self.triggered = False
        return True


class _HoldSpeaker:
    def __init__(self):
        self.said = []
        self.stops = 0
        self.playing = False
        self.hold_playing = False
        self.entered_playing = threading.Event()
        self.release_playing = threading.Event()

    def say(self, *args, **kwargs):
        self.said.append(args)

    def stop(self):
        self.stops += 1
        self.playing = False

    def is_playing(self):
        if self.hold_playing and not self.entered_playing.is_set():
            self.entered_playing.set()
            self.release_playing.wait(3.0)
        return self.playing


class _FakeModel:
    def __init__(self, text):
        self.text = text

    def stream_chat(self, messages, image_png=None):
        yield {"message": {"content": self.text}}


def _bare_responder(app):
    obj = object.__new__(app.PetCompanion)
    obj.bus = _FakeBus()
    obj.memory = _FakeMemory()
    obj.speaker = _HoldSpeaker()
    obj.vision = None
    obj.history = []
    obj.last_exchange = None
    obj.config = SimpleNamespace(
        max_history=30, sample_rate=16000, min_audio_length=0.5,
        vad_threshold_multiplier=3.0, summarize_after=50,
    )
    obj.try_command = lambda text: None
    obj._verb_command = lambda text: False
    obj._maybe_summarize = lambda: None
    obj._trim_history = lambda: None
    obj._finalize_prompt_report = lambda: None
    obj._web_context = lambda text: None
    obj.system_message = lambda query=None: {"role": "system", "content": "s"}
    obj.build_messages = lambda query=None, web_block=None, has_image=False: (
        [{"role": "system", "content": "s"}] + list(obj.history))
    obj._extract_facts = lambda user, reply: None
    obj._harvest_memory_notes = lambda reply: None
    obj._extract_threads = lambda user: None
    return obj


def _app():
    pytest.importorskip("PySide6")
    _purge_poisoned()
    import app

    return app


def test_old_reply_finalizer_cannot_stop_or_reset_new_turn_monitor(monkeypatch):
    app = _app()
    monkeypatch.setattr(app, "_BODY_CONTROL", False)
    obj = _bare_responder(app)
    obj._interrupt_yield = lambda spoken_chars=0: None
    monitor = _TokenMonitor()
    obj.interrupt_monitor = monitor
    obj.model = _FakeModel("First reply has enough words to be spoken aloud.")

    speaker = obj.speaker
    speaker.playing = True
    speaker.hold_playing = True
    obj.stream_reply([{"role": "user", "content": "one"}])
    # Turn 1's finalizer thread is now inside speaker.is_playing() and will
    # only continue after we release the event.
    assert speaker.entered_playing.wait(1.0)

    # Turn 2 starts while turn 1's waiter is still alive.
    speaker.hold_playing = False
    speaker.playing = False
    obj.model = _FakeModel("Second reply has enough words to be spoken aloud.")
    obj.stream_reply([{"role": "user", "content": "two"}])
    assert monitor.starts == [1, 2]

    speaker.release_playing.set()
    # Wait for turn 2's own finalizer to finish stopping/resetting turn 2.
    assert _wait_for(lambda: any(tok == 2 for tok, _ in monitor.stops))
    assert _wait_for(lambda: 2 in monitor.resets)

    # Turn 1's waiter woke up after turn 2 started and must have done
    # nothing to turn 2's monitor or speaker.
    assert all(tok != 1 for tok, _ in monitor.stops)
    assert 1 not in monitor.resets
    assert speaker.stops == 0


def test_interrupt_yield_clears_trigger_before_queueing_recovery_speech(monkeypatch):
    app = _app()
    obj = _bare_responder(app)
    events = []

    class _Monitor:
        def __init__(self):
            self.triggered = True

        def reset(self):
            self.triggered = False
            events.append("reset")

    monitor = _Monitor()
    obj.interrupt_monitor = monitor
    obj._active_reply_token = None

    def say(line, *args, **kwargs):
        events.append("say")
        obj.bus.speaker_saw_triggered = monitor.triggered
        obj.speaker.said.append((line,))

    obj.speaker.say = say

    class _Gate:
        def allow(self, now, spoken_chars, cfg):
            return "Go ahead."

    monkeypatch.setattr(app, "_RecoveryGate", _Gate)
    monkeypatch.setattr(app, "_interruption_cfg", lambda: {"yield_mood": None})
    obj._interrupt_yield(50)

    assert events == ["reset", "say"]
    assert obj.bus.speaker_saw_triggered is False
    assert obj.speaker.said == [("Go ahead.",)]
