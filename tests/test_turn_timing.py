"""Tests for per-turn latency instrumentation."""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

# test_headless stubs core.* at import time; drop those before importing real.
for _m in ("core", "core.memory", "core.turn_timing"):
    sys.modules.pop(_m, None)

from core.turn_timing import TurnTiming  # noqa: E402
from core.memory import MemoryManager  # noqa: E402


class _Clock:
    def __init__(self, start=10.0):
        self.t = float(start)

    def now(self):
        return self.t

    def advance(self, seconds):
        self.t += float(seconds)


def _run_timer(clock):
    timer = TurnTiming(clock=clock.now, turn_id=42)
    timer.mark_stt(0.45)
    clock.advance(0.45)
    timer.mark_memory(0.02, skipped=True)
    clock.advance(0.02)
    timer.start_llm()
    clock.advance(0.5)
    timer.mark_llm_first_token()
    clock.advance(0.1)
    timer.mark_llm_total()
    timer.start_tts()
    clock.advance(0.7)
    timer.mark_tts_first_audio()
    clock.advance(0.15)
    timer.mark_playback_start()
    return timer


def test_turn_timing_snapshot_records_all_stages():
    clock = _Clock()
    timer = _run_timer(clock)
    snap = timer.snapshot()
    assert snap["turn_id"] == 42
    assert snap["stt_s"] == 0.45
    assert snap["memory_s"] == 0.02
    assert snap["memory_skipped"] is True
    assert snap["llm_first_token_s"] == 0.5
    assert snap["llm_total_s"] == 0.6
    assert snap["tts_first_audio_s"] == 0.7
    assert snap["playback_start_s"] == 1.92
    assert snap["complete"] is True


def test_turn_timing_logs_one_info_summary(caplog):
    clock = _Clock()
    log = logging.getLogger("test.turn_timing.summary")
    timer = TurnTiming(clock=clock.now, log=log, turn_id=7)
    timer.mark_stt(0.4)
    timer.start_llm()
    clock.advance(0.55)
    timer.mark_llm_first_token()
    clock.advance(0.05)
    timer.mark_llm_total()
    timer.start_tts()
    clock.advance(0.65)
    timer.mark_tts_first_audio()
    with caplog.at_level(logging.INFO, logger="test.turn_timing.summary"):
        timer.mark_playback_start()
        timer.log_summary()  # second call must not duplicate the log line
    records = [r for r in caplog.records
               if r.name == "test.turn_timing.summary"]
    assert len(records) == 1
    assert records[0].levelno == logging.INFO
    msg = records[0].getMessage()
    for expected in (
        "turn=7", "stt=0.400s", "llm_first_token=0.550s",
        "llm_total=0.600s", "tts_first_audio=0.650s",
        "playback_start=+", "turn_total=",
    ):
        assert expected in msg


def test_memory_manager_records_retrieval_timing(tmp_path):
    class _Store:
        enabled = True

        def __init__(self):
            self.calls = 0

        def search_memories(self, query, top_k=None, include_historical=False):
            self.calls += 1
            return [{"text": "user lives in Lisbon", "metadata": {}}]

    store = _Store()
    manager = MemoryManager(tmp_path, tiers={})
    manager.attach_vector_store(store)
    assert manager.last_retrieval_s is None
    assert manager.relevant_memories("Where does the user live?") == [
        "user lives in Lisbon"]
    assert store.calls == 1
    assert manager.last_retrieval_s is not None
    assert manager.last_retrieval_s >= 0.0
    assert manager.last_retrieval_skipped is False


def test_memory_manager_marks_missing_store_as_skipped(tmp_path):
    manager = MemoryManager(tmp_path, tiers={})
    assert manager.relevant_memories("Where does the user live?") == []
    assert manager.last_retrieval_s is not None
    assert manager.last_retrieval_skipped is True
