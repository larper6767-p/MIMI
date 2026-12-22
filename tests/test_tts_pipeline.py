"""TTS pipelining and barge-in cancellation tests (no real audio/device)."""
import queue
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

# test_headless stubs core.* at import time; drop those before importing real.
for _m in ("core", "core.audio", "core.model"):
    sys.modules.pop(_m, None)

import core.audio as audio                             # noqa: E402
from core.audio import Speaker                        # noqa: E402
from core.model import split_sentences                # noqa: E402


class _Music:
    def __init__(self):
        self.release = threading.Event()
        self.play_started = threading.Event()
        self.second_play = threading.Event()
        self.plays = 0

    def load(self, data, fmt):
        pass

    def play(self):
        self.plays += 1
        self.play_started.set()
        if self.plays >= 2:
            self.second_play.set()

    def get_busy(self):
        return not self.release.is_set()

    def stop(self):
        self.release.set()


def _bare_speaker():
    sp = object.__new__(Speaker)
    sp.gen = 0
    sp.sentences = queue.Queue()
    sp.audio = queue.Queue()
    sp.shutdown_event = threading.Event()
    sp._cue_busy = threading.Event()
    sp.ducking_enabled = False
    sp._lip_sync_enabled = False
    sp.on_sentence_start = None
    sp._sfx = SimpleNamespace(stop_all=lambda: None, play=lambda hits: None)
    return sp


def _queue_sentence(sp, text, gen=0):
    sp.sentences.put((gen, text, [("say", text)], None, [], None))


def _join(thread, timeout=3.0):
    thread.join(timeout)
    assert not thread.is_alive(), "worker thread did not stop"


# ── sentence splitting ────────────────────────────────────────────────────────

def test_first_sentence_is_split_immediately_even_when_short():
    assert split_sentences("Hi!") == ["Hi!", ""]
    assert split_sentences("First. Second. tail") == [
        "First.", "Second. tail"]


def test_no_complete_sentence_yet_returns_buffer():
    assert split_sentences("still typ") == ["still typ"]


# ── synth/play pipeline ──────────────────────────────────────────────────────

def test_next_sentence_synthesises_while_previous_plays(monkeypatch):
    music = _Music()
    monkeypatch.setattr(
        audio, "pygame", SimpleNamespace(
            mixer=SimpleNamespace(music=music), error=Exception))
    sp = _bare_speaker()
    events = []
    second_synth_done = threading.Event()

    def fake_synth(text, mood):
        events.append(("synth_start", text))
        if text == "one":
            time.sleep(0.05)
        events.append(("synth_end", text))
        if text == "two":
            second_synth_done.set()
        return text.encode()

    sp._synth_guarded = fake_synth
    _queue_sentence(sp, "one")
    _queue_sentence(sp, "two")
    tts = threading.Thread(target=sp._tts_loop, daemon=True)
    play = threading.Thread(target=sp._play_loop, daemon=True)
    tts.start()
    play.start()
    try:
        assert music.play_started.wait(2.0), "playback never started"
        assert second_synth_done.wait(2.0), "second sentence was not synthesized"
        # Playback of sentence one is still blocked, yet sentence two is done.
        assert not music.release.is_set()
        assert ("synth_end", "two") in events
        music.release.set()
        assert music.second_play.wait(2.0), "second sentence never played"
    finally:
        music.release.set()
        sp.shutdown_event.set()
        _join(tts)
        _join(play)
    assert music.plays == 2
    assert [e[1] for e in events if e[0] == "synth_start"] == ["one", "two"]


# ── barge-in cancellation ────────────────────────────────────────────────────

def test_stop_drops_queued_and_inflight_synth(monkeypatch):
    music = _Music()
    monkeypatch.setattr(
        audio, "pygame", SimpleNamespace(
            mixer=SimpleNamespace(music=music), error=Exception))
    sp = _bare_speaker()
    started = threading.Event()
    release = threading.Event()
    calls = []

    def fake_synth(text, mood):
        calls.append(text)
        started.set()
        release.wait(2.0)
        return b"late audio"

    sp._synth_guarded = fake_synth
    _queue_sentence(sp, "one")
    _queue_sentence(sp, "two")
    tts = threading.Thread(target=sp._tts_loop, daemon=True)
    tts.start()
    try:
        assert started.wait(2.0)
        sp.stop()                 # barge-in: gen++, drain both queues
        release.set()
    finally:
        sp.shutdown_event.set()
        _join(tts)
    assert calls == ["one"]
    assert sp.audio.empty()


def test_synth_abandons_stream_at_next_chunk_after_barge_in():
    sp = _bare_speaker()
    sp.voice_usable = True
    sp.voice_id = ""
    sp.voice_configured = False
    sp.model = "m"
    sp.speed = 1.0
    sp._mood_speeds = None
    sp.emotion_template = None
    sp.cache = None
    started = threading.Event()
    release = threading.Event()
    closed = threading.Event()

    def stream():
        try:
            yield b"first"
            started.set()
            release.wait(2.0)
            yield b"second"
        finally:
            closed.set()

    sp.client = SimpleNamespace(
        tts=SimpleNamespace(stream=lambda **kwargs: stream()))
    result = {}

    def run():
        result["data"] = sp._synth("hello", None)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    assert started.wait(2.0)
    sp.gen += 1                    # barge-in
    release.set()
    _join(worker)
    assert result["data"] == b""
    assert closed.wait(1.0), "abandoned stream was not closed"


def test_guarded_synth_does_not_retry_after_barge_in():
    sp = _bare_speaker()
    sp.synth_timeout_s = 2.0
    sp.synth_retries = 1
    sp.on_tts_failure = None
    sp._last_tts_failure_notice = 0.0
    started = threading.Event()
    release = threading.Event()
    calls = []

    def fake_synth(text, mood):
        calls.append(text)
        started.set()
        release.wait(2.0)
        return b"late"

    sp._synth = fake_synth
    result = {}
    worker = threading.Thread(
        target=lambda: result.setdefault("data", sp._synth_guarded("hi", None)),
        daemon=True)
    worker.start()
    assert started.wait(2.0)
    sp.gen += 1
    release.set()
    _join(worker)
    assert result["data"] is None
    assert calls == ["hi"]
