"""Regression tests: interrupted replies are not treated as fully spoken.

Uses a bare PetCompanion with fake clock, model stream, barge-in monitor,
speaker, bus, and memory so both streaming paths and ``_respond`` persistence
are deterministic and headless.
"""
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


class _Sink:
    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)


class _FakeBus:
    def __init__(self):
        self.status = _Sink()
        self.typing = _Sink()
        self.text = _Sink()
        self.mood = _Sink()
        self.start = _Sink()
        self.end = _Sink()
        self.vision = _Sink()
        self.listening = _Sink()
        self.notice = _Sink()


class _FakeMemory:
    def __init__(self):
        self.turns = []
        self.after = 0

    def log_turn(self, role, text, mood=None):
        # Deliberately strict (no interrupted kwarg) to exercise the fallback.
        self.turns.append((role, text))

    def after_turn(self):
        self.after += 1


class _FakeSpeaker:
    def __init__(self):
        self.said = []
        self.stops = 0
        self.playing = False

    def say(self, *args, **kwargs):
        self.said.append(args)

    def stop(self):
        self.stops += 1

    def is_playing(self):
        return self.playing


class _FakeMonitor:
    def __init__(self):
        self.triggered = False
        self.started = 0
        self.stopped = 0
        self.resets = 0

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1

    def reset(self):
        self.resets += 1
        self.triggered = False


class _Clock:
    def __init__(self, start=100.0):
        self.t = float(start)

    def monotonic(self):
        return self.t

    def advance(self, seconds):
        self.t += float(seconds)


class _FakeModel:
    """Yield scripted chunks, running a hook right before each chunk."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls = 0

    def stream_chat(self, messages, image_png=None):
        self.calls += 1
        for before, text in self.steps:
            if before is not None:
                before()
            yield {"message": {"content": text}}


class _NoThread:
    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass


def _purge_poisoned():
    """Drop test_headless/test_bubble_side stubs before importing real modules."""
    for name in list(sys.modules):
        if (name in ("app", "she", "core", "memory", "body_tags", "body_stats",
                     "dotenv", "pydantic_settings", "chromadb",
                     "fishaudio", "faster_whisper", "sounddevice", "ollama",
                     "cerebras", "cerebras.cloud", "cerebras.cloud.sdk",
                     "pycaw", "pycaw.pycaw")
                or name.startswith(("core.", "memory.", "dotenv.",
                                    "pydantic_settings.", "chromadb.",
                                    "fishaudio.", "faster_whisper.",
                                    "sounddevice.", "ollama.", "cerebras.",
                                    "pycaw."))):
            sys.modules.pop(name, None)


def _app():
    pytest.importorskip("PySide6")
    _purge_poisoned()
    import app
    return app


@pytest.fixture
def no_cleanup_thread(monkeypatch):
    app = _app()
    monkeypatch.setattr(app.threading, "Thread", _NoThread)
    return app


def _bare_responder(app, monkeypatch):
    obj = object.__new__(app.PetCompanion)
    obj.bus = _FakeBus()
    obj.memory = _FakeMemory()
    obj.speaker = _FakeSpeaker()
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
    obj.fact_calls = []
    obj.note_calls = []
    obj.thread_calls = []
    obj.yield_calls = []
    obj._interrupt_yield = lambda spoken_chars=0: obj.yield_calls.append(
        spoken_chars)
    obj._extract_facts = lambda user, reply: obj.fact_calls.append((user, reply))
    obj._harvest_memory_notes = lambda reply: obj.note_calls.append(reply)
    obj._extract_threads = lambda user: obj.thread_calls.append(user)
    return obj


def _wire_legacy_stream(app, obj, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(time, "monotonic", clock.monotonic)
    monitor = _FakeMonitor()
    obj.interrupt_monitor = monitor
    first = "Spoken first sentence is long enough."
    unspoken = "This trailing sentence was never spoken."
    obj.model = _FakeModel([
        (lambda: clock.advance(1.0), f"[joyful] {first} {unspoken}"),
        (lambda: (clock.advance(1.0), setattr(monitor, "triggered", True)),
         "Even more unspoken."),
    ])
    return clock, monitor, first, unspoken


def test_legacy_stream_tracks_spoken_text_on_fake_clock_barge_in(
        monkeypatch, no_cleanup_thread):
    app = no_cleanup_thread
    monkeypatch.setattr(app, "_BODY_CONTROL", False)
    obj = _bare_responder(app, monkeypatch)
    clock, monitor, first, unspoken = _wire_legacy_stream(app, obj, monkeypatch)

    result = obj.stream_reply([{"role": "user", "content": "hi"}])

    assert result.interrupted is True
    assert result.mood == "joyful"
    assert result.spoken_text == first
    assert first in result.text and unspoken in result.text
    assert obj.speaker.said == [(first, "joyful")]
    assert obj.speaker.stops == 1
    assert monitor.started == 1

    # Legacy two-value unpacking still works.
    text, mood = result
    assert (text, mood) == (result.text, result.mood)


def test_stream_body_tracks_only_spoken_frames_before_barge_in(
        monkeypatch, no_cleanup_thread):
    app = no_cleanup_thread
    import body_tags

    clock = _Clock()
    monkeypatch.setattr(time, "monotonic", clock.monotonic)
    monitor = _FakeMonitor()
    obj = _bare_responder(app, monkeypatch)
    obj.interrupt_monitor = monitor
    obj._current_renderer_caps = lambda: None

    spoken_text = "Spoken frame is long enough."
    pending_short = "Wait!"
    never_fed = "Never fed text."

    class _Frame:
        def __init__(self, text, mood=None, tags=None):
            self.text = text
            self.mood = mood
            self.tags = list(tags or [])

    frames = {
        "chunk-one": [_Frame(spoken_text), _Frame(pending_short)],
        "chunk-two": [_Frame(never_fed)],
    }

    class _FakeParser:
        def __init__(self, caps=None):
            self.cap_remaining = 0

        def feed(self, piece):
            return list(frames.get(piece, []))

        def finish(self):
            return []

        def stats(self):
            return {"unknown_dropped": 0, "cap_dropped": 0}

    monkeypatch.setattr(
        body_tags, "StreamingTagParser", lambda caps=None: _FakeParser(caps))
    obj.model = _FakeModel([
        (lambda: clock.advance(1.0), "chunk-one"),
        (lambda: (clock.advance(1.0), setattr(monitor, "triggered", True)),
         "chunk-two"),
    ])

    result = obj._stream_body(
        [{"role": "user", "content": "hi"}], obj.bus, [0.0], time, None)

    assert result.interrupted is True
    assert result.spoken_text == spoken_text
    assert pending_short in result.text          # generated/held, not spoken
    assert never_fed not in result.text          # stream stopped before it
    assert obj.speaker.said == [(spoken_text, None)]
    assert obj.speaker.stops == 1
    assert monitor.triggered is True


def test_respond_persists_only_spoken_text_and_skips_extraction(
        monkeypatch, no_cleanup_thread):
    app = no_cleanup_thread
    obj = _bare_responder(app, monkeypatch)
    obj.stream_reply = lambda messages, image_png=None: app.ReplyResult(
        text="Spoken part. Unspoken secret: I live in Paris.",
        mood="joyful",
        interrupted=True,
        spoken_text="Spoken part.",
    )

    obj._respond("hello there")

    assert obj.history == [
        {"role": "user", "content": "hello there"},
        {"role": "assistant", "content": "Spoken part."},
    ]
    assert obj.memory.turns == [("user", "hello there"),
                                ("assistant", "Spoken part.")]
    assert obj.memory.after == 1
    assert obj.last_exchange == ("hello there", "Spoken part.")
    assert obj.fact_calls == []
    assert obj.note_calls == []
    assert obj.thread_calls == []


def test_respond_with_no_spoken_text_discards_turn(monkeypatch, no_cleanup_thread):
    app = no_cleanup_thread
    obj = _bare_responder(app, monkeypatch)
    obj.stream_reply = lambda messages, image_png=None: app.ReplyResult(
        text="Entirely unspoken secret.",
        mood="joyful",
        interrupted=True,
        spoken_text="",
    )

    obj._respond("hello there")

    assert obj.history == []
    assert obj.memory.turns == []
    assert obj.memory.after == 0
    assert obj.last_exchange is None
    assert obj.fact_calls == []
    assert obj.note_calls == []
    assert obj.thread_calls == []


def test_respond_end_to_end_barge_in_persists_only_spoken_legacy(
        monkeypatch, no_cleanup_thread):
    app = no_cleanup_thread
    monkeypatch.setattr(app, "_BODY_CONTROL", False)
    obj = _bare_responder(app, monkeypatch)
    clock, monitor, first, unspoken = _wire_legacy_stream(app, obj, monkeypatch)

    obj._respond("tell me something")

    assert obj.history == [
        {"role": "user", "content": "tell me something"},
        {"role": "assistant", "content": first},
    ]
    assert obj.memory.turns == [("user", "tell me something"),
                                ("assistant", first)]
    assert obj.memory.after == 1
    assert obj.last_exchange == ("tell me something", first)
    assert all(unspoken not in str(v) for v in obj.history)
    assert obj.fact_calls == []
    assert obj.note_calls == []
    assert obj.thread_calls == []


def test_real_memory_marks_interrupted_episode(tmp_path):
    _purge_poisoned()
    from core.memory import MemoryManager

    manager = MemoryManager(tmp_path, tiers={})
    manager.log_turn("user", "hello")
    manager.log_turn("assistant", "Spoken part.", "joyful", interrupted=True)
    entries = manager.episode_store._read_file(
        manager.episode_store._today_file())
    assistant = entries[-1]
    assert assistant["text"] == "Spoken part."
    assert assistant.get("interrupted") is True
