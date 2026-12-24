"""Foundation fix 5: self-note and web-search persistence.

A failed note save keeps the facts queued for a retry, and the web cache
quarantines corrupt JSON while retrying a failed write on the next put.
"""
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


def _purge_stubs():
    for name in list(sys.modules):
        if name == "she" or name == "core" or name.startswith("core."):
            sys.modules.pop(name, None)


def _companion():
    _purge_stubs()
    from she import VoiceCompanion

    facts = []
    obj = object.__new__(VoiceCompanion)
    obj.notices = []
    obj._notify_user = obj.notices.append
    obj.memory = SimpleNamespace(
        get_facts=lambda: list(facts),
        add_fact=facts.append,
    )
    obj.config = SimpleNamespace(save_memory=lambda _facts: False)
    return obj, facts


def test_self_note_save_failure_warns_once_and_queues(
        monkeypatch, caplog):
    obj, facts = _companion()
    from core import aliveness
    monkeypatch.setattr(
        aliveness, "load_config",
        lambda *a, **k: {"self_notes": True, "max_notes_per_day": 5})

    with caplog.at_level(logging.WARNING, logger="she"):
        assert obj._harvest_memory_notes(
            "{{remember: The user keeps bees}}") == 1
        assert obj._harvest_memory_notes(
            "{{remember: The user grows lavender}}") == 1

    assert facts == ["The user keeps bees", "The user grows lavender"]
    assert obj._pending_memory_save == facts
    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING
                and "self-written memory notes" in r.getMessage()]
    assert len(warnings) == 1
    assert len(obj.notices) == 1

    obj.config.save_memory = lambda _facts: True
    assert obj._flush_pending_memory_save() is True
    assert obj._pending_memory_save is None


def test_web_cache_corruption_is_backed_up_and_notified_once(
        tmp_path, caplog):
    from core.websearch import SearchCache

    path = tmp_path / "websearch_cache.json"
    path.write_text("{ broken", encoding="utf-8")
    notices = []

    with caplog.at_level(logging.WARNING):
        cache = SearchCache(path, notice_callback=notices.append)
        assert cache.get("q", datetime(2026, 12, 24), 3.0) is None
        assert cache.get("q", datetime(2026, 12, 24), 3.0) is None

    backups = list(tmp_path.glob("websearch_cache.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{ broken"
    assert len(notices) == 1
    assert "corrupt" in notices[0].lower()


def test_web_cache_save_failure_retries_on_the_next_put(
        tmp_path, monkeypatch):
    import core.atomic as atomic
    from core.websearch import SearchCache

    path = tmp_path / "websearch_cache.json"
    cache = SearchCache(path)
    real = atomic.atomic_write_json
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] <= 2:                 # first put's two attempts fail
            raise OSError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(atomic, "atomic_write_json", flaky)
    now = datetime(2026, 12, 24, 12, 0)
    cache.put("first", [{"title": "one"}], now)
    assert path.exists() is False
    assert cache._pending_entries

    cache.put("second", [{"title": "two"}], now)
    rows = json.loads(path.read_text(encoding="utf-8"))["entries"]
    assert set(rows) == {"first", "second"}


def test_web_context_failure_warns_and_notifies_once(
        monkeypatch, caplog):
    obj, _facts = _companion()
    from core import websearch

    def boom():
        raise OSError("config boom")

    monkeypatch.setattr(websearch, "get_config", boom)
    with caplog.at_level(logging.WARNING, logger="she"):
        assert obj._web_context("what is the score?") is None
        assert obj._web_context("what is the score?") is None

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING
                and "Web search context failed" in r.getMessage()]
    assert len(warnings) == 1
    assert len(obj.notices) == 1
