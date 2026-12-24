"""Foundation fix 5: the thread store must not fail silently.

Corrupt state is quarantined (never treated as empty without a trace) and a
failed save warns once, tells the user once, and keeps the in-memory threads.
"""
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from core import threads                                      # noqa: E402

NOW = datetime(2026, 12, 24, 12, 0)

_CFG = dict(threads.DEFAULTS, enabled=True)


def test_corrupt_thread_store_is_backed_up_and_notified_once(
        tmp_path, caplog):
    path = tmp_path / "threads_state.json"
    path.write_text("{ not json ]", encoding="utf-8")
    notices = []

    with caplog.at_level(logging.WARNING):
        store = threads.ThreadStore(path, notice_callback=notices.append)

    assert len(store) == 0
    backups = list(tmp_path.glob("threads_state.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{ not json ]"
    assert not path.exists()
    assert len(notices) == 1
    assert "corrupt" in notices[0].lower()
    assert any("Backed up corrupt" in r.getMessage()
               for r in caplog.records if r.levelno == logging.WARNING)


def test_thread_store_save_failure_warns_once_and_keeps_memory(
        tmp_path, monkeypatch, caplog):
    import core.atomic as atomic

    path = tmp_path / "threads_state.json"
    notices = []
    store = threads.ThreadStore(path, notice_callback=notices.append)

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(atomic, "atomic_write_json", boom)
    with caplog.at_level(logging.WARNING):
        assert store.open("the dentist", NOW, _CFG) is True
        assert store.save() is False
        assert store.save() is False

    assert len(store) == 1
    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING and "thread store" in r.message]
    assert len(warnings) == 1
    assert "disk full" in warnings[0].getMessage()
    assert len(notices) == 1


def test_thread_store_save_recovers_on_the_next_write(
        tmp_path, monkeypatch):
    import core.atomic as atomic

    path = tmp_path / "threads_state.json"
    store = threads.ThreadStore(path)
    real = atomic.atomic_write_json
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] <= 2:                 # first save: both attempts fail
            raise OSError("transient")
        return real(*args, **kwargs)

    monkeypatch.setattr(atomic, "atomic_write_json", flaky)
    assert store.open("the dentist", NOW, _CFG) is True
    assert path.exists() is False
    assert store.save() is True
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["threads"][0]["topic"] == "the dentist"
