"""Foundation fix 5: restart history and the daily summary surface failures.

The old handlers returned 0 / did nothing at DEBUG, so a broken continuity
path looked exactly like a quiet day.  These tests force config, replay and
summary-save failures and assert one warning + one user notice, plus the
summary retry queue and corrupt-summary quarantine.
"""
import json
import logging
import sys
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

    obj = object.__new__(VoiceCompanion)
    obj.notices = []
    obj._notify_user = obj.notices.append
    obj.history = []
    obj.last_exchange = None
    return obj


def test_restart_history_config_failure_warns_and_notifies_once(
        monkeypatch, caplog):
    obj = _companion()
    obj.config = SimpleNamespace(aliveness_file=Path("missing.yaml"))
    from core import aliveness
    monkeypatch.setattr(
        aliveness, "load_config",
        lambda *a, **k: (_ for _ in ()).throw(OSError("config boom")))

    with caplog.at_level(logging.WARNING, logger="she"):
        assert obj._load_today_history() == 0
        assert obj._load_today_history() == 0

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING
                and "restart-continuity settings" in r.getMessage()]
    assert len(warnings) == 1
    assert "config boom" in warnings[0].getMessage()
    assert len(obj.notices) == 1


def test_restart_history_replay_failure_warns_and_notifies_once(
        monkeypatch, caplog):
    obj = _companion()
    obj.config = SimpleNamespace(
        aliveness_file=Path("aliveness.yaml"),
        max_history=30, summarize_after=50)
    obj.memory = SimpleNamespace(episode_store=SimpleNamespace(
        today_messages=lambda: (_ for _ in ()).throw(OSError("read boom"))))
    from core import aliveness
    monkeypatch.setattr(
        aliveness, "load_config", lambda *a, **k: {"restart_history": 10})

    with caplog.at_level(logging.WARNING, logger="she"):
        assert obj._load_today_history() == 0
        assert obj._load_today_history() == 0

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING
                and "restore today's conversation" in r.getMessage()]
    assert len(warnings) == 1
    assert len(obj.notices) == 1


def test_daily_summary_save_failure_warns_and_notifies_once(
        monkeypatch, caplog):
    obj = _companion()
    obj.config = SimpleNamespace(
        aliveness_file=Path("aliveness.yaml"),
        persona={"name": "Evelyn"})
    obj.history = [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "two"},
        {"role": "user", "content": "three"},
        {"role": "assistant", "content": "four"},
    ]
    obj.model = SimpleNamespace(summarize=lambda *a, **k: "a summary")
    obj.memory = SimpleNamespace(
        save_summary=lambda *a, **k: False,
        episode_store=SimpleNamespace(today_messages=lambda: []),
    )
    from core import aliveness
    monkeypatch.setattr(
        aliveness, "load_config", lambda *a, **k: {"daily_summary": True})

    with caplog.at_level(logging.WARNING, logger="she"):
        obj._summarize_session()
        obj._summarize_session()

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING
                and "Could not save today's summary" in r.getMessage()]
    assert len(warnings) == 1
    assert len(obj.notices) == 1
    assert "queued" in obj.notices[0].lower()


def test_summary_save_retries_then_queues_for_the_next_write(
        tmp_path, monkeypatch, caplog):
    from core.memory import EpisodeStore

    store = EpisodeStore(tmp_path / "episodes")
    real = store._write_file
    calls = {"n": 0}

    def flaky(path, data):
        calls["n"] += 1
        if calls["n"] <= 2:                 # save_summary's two attempts fail
            raise OSError("disk full")
        return real(path, data)

    monkeypatch.setattr(store, "_write_file", flaky)
    with caplog.at_level(logging.WARNING, logger="core.memory"):
        assert store.save_summary("2026-12-24", "kept in memory") is False
    assert store._pending_summary == ("2026-12-24", "kept in memory")
    assert any("queued" in r.getMessage().lower()
               for r in caplog.records if r.levelno == logging.WARNING)

    assert store.flush_pending_summaries() is True
    summary_file = tmp_path / "episodes" / "summaries.json"
    rows = json.loads(summary_file.read_text(encoding="utf-8"))
    assert rows == [{"date": "2026-12-24", "summary": "kept in memory"}]
    assert store._pending_summary is None


def test_corrupt_summary_store_is_backed_up_before_rewrite(
        tmp_path, caplog):
    from core.memory import EpisodeStore

    episode_dir = tmp_path / "episodes"
    episode_dir.mkdir()
    summary_file = episode_dir / "summaries.json"
    summary_file.write_text("[ not json", encoding="utf-8")
    store = EpisodeStore(episode_dir)

    with caplog.at_level(logging.WARNING, logger="core.memory"):
        assert store.save_summary("2026-12-24", "fresh") is True

    backups = list(episode_dir.glob("summaries.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "[ not json"
    rows = json.loads(summary_file.read_text(encoding="utf-8"))
    assert rows == [{"date": "2026-12-24", "summary": "fresh"}]
    assert any("corrupt" in r.getMessage().lower()
               for r in caplog.records if r.levelno == logging.WARNING)
