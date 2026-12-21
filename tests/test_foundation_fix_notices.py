"""Regression tests for the five DANGEROUS swallowed exception handlers.

Each test forces the failure once, checks the WARNING is emitted once per
cooldown window, and checks the user-visible notice where the failure affects
what the user sees/hears or loses data.
"""
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from core.notices import RateLimitedWarner


def test_memory_search_failure_warns_once_and_notifies(tmp_path, caplog):
    from core.memory import MemoryManager

    notices = []

    class _BrokenStore:
        enabled = True

        def search_memories(self, query, top_k=None):
            raise RuntimeError("search boom")

    manager = MemoryManager(
        config_dir=tmp_path,
        state_dir=tmp_path,
        tiers={},
        notice_callback=notices.append,
    )
    manager.attach_vector_store(_BrokenStore())

    with caplog.at_level(logging.WARNING, logger="core.memory"):
        assert manager.relevant_memories("where do I live?") == []
        assert manager.relevant_memories("where do I live?") == []

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING and "Vector search failed" in r.message]
    assert len(warnings) == 1
    assert "search boom" in warnings[0].getMessage()
    assert len(notices) == 1
    assert "semantic" in notices[0].lower()


def test_memory_clear_failure_warns_once_notifies_and_blocks_recall(tmp_path, caplog):
    from core.memory import MemoryManager

    notices = []
    search_calls = []

    class _BrokenStore:
        enabled = True

        def clear_facts(self):
            raise RuntimeError("clear boom")

        def search_memories(self, query, top_k=None):
            search_calls.append(query)
            return [{"text": "The user lives in Delhi"}]

    manager = MemoryManager(
        config_dir=tmp_path,
        state_dir=tmp_path,
        tiers={},
        notice_callback=notices.append,
    )
    manager.attach_vector_store(_BrokenStore())
    manager.load_facts(["The user lives in Delhi"])

    with caplog.at_level(logging.WARNING, logger="core.memory"):
        assert manager.clear_facts() is False
        assert manager.clear_facts() is False

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING and "Vector fact clear failed" in r.message]
    assert len(warnings) == 1
    assert "clear boom" in warnings[0].getMessage()
    assert len(notices) == 1
    assert manager.get_facts() == []
    # Fail closed: stale vectors must not be recalled after a failed /forget.
    assert manager.relevant_memories("where does the user live?") == []
    assert search_calls == []


def test_vector_store_search_failure_warns_once_and_notifies(caplog):
    from memory.vector_store import VectorStore

    notices = []
    store = object.__new__(VectorStore)
    store.top_k = 4
    store.max_distance = None
    store.space = "l2"
    store.on_error = notices.append
    store._search_warn = RateLimitedWarner(
        "test.vector_store.search", logging.getLogger("memory.vector_store"))
    store._collection = SimpleNamespace(count=lambda: 1)
    store._embed = lambda texts: [(_ for _ in ()).throw(
        RuntimeError("embed boom"))]

    with caplog.at_level(logging.WARNING, logger="memory.vector_store"):
        assert store.search_memories("hello") == []
        assert store.search_memories("hello") == []

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING and "Vector search failed" in r.message]
    assert len(warnings) == 1
    assert "embed boom" in warnings[0].getMessage()
    assert len(notices) == 1
    assert "semantic" in notices[0].lower()


def test_record_short_failure_warns_once_and_notifies(monkeypatch, caplog):
    from core import recording

    notices = []
    recording._short_capture_warn.reset()

    class _BrokenSd:
        @staticmethod
        def InputStream(**kwargs):
            raise RuntimeError("mic boom")

    monkeypatch.setattr(recording, "sd", _BrokenSd)
    try:
        with caplog.at_level(logging.WARNING, logger="core.recording"):
            assert recording._record_short(
                16000, on_error=notices.append) is None
            assert recording._record_short(
                16000, on_error=notices.append) is None
    finally:
        recording._short_capture_warn.reset()

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING and "Short audio capture failed" in r.message]
    assert len(warnings) == 1
    assert "mic boom" in warnings[0].getMessage()
    assert len(notices) == 1
    assert "wake word" in notices[0].lower()


def test_extract_facts_failure_warns_once_and_notifies(caplog):
    from she import VoiceCompanion

    notices = []
    obj = object.__new__(VoiceCompanion)
    obj.config = SimpleNamespace(auto_extract_facts=True)
    obj._turns_since_fact_scan = 0
    obj._FACT_SCAN_EVERY = 1
    obj.memory = SimpleNamespace(get_facts=lambda: [])

    class _BrokenModel:
        def stream_chat(self, *args, **kwargs):
            raise RuntimeError("extract boom")
            yield  # pragma: no cover

    obj.model = _BrokenModel()
    obj._notify_user = notices.append

    with caplog.at_level(logging.WARNING, logger="she"):
        obj._extract_facts("I live in Delhi", "Delhi is lovely.")
        obj._extract_facts("I live in Delhi", "Delhi is lovely.")

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING and "Fact extraction failed" in r.message]
    assert len(warnings) == 1
    assert "extract boom" in warnings[0].getMessage()
    assert len(notices) == 1
    assert "fact extraction" in notices[0].lower()
