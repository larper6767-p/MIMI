"""Regression tests for memory dedupe, supersession, and extraction cadence."""
import itertools
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

# test_headless.py stubs core.*/dotenv at import time; drop poisoned entries.
for _m in ("core", "core.config", "core.memory", "core.fact_extraction",
           "core.fact_reconciliation", "memory", "memory.vector_store"):
    sys.modules.pop(_m, None)

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from core.fact_extraction import (                                   # noqa: E402
    DEFAULT_SEMANTIC_DUPLICATE_THRESHOLD,
    PURE_DUPLICATE_THRESHOLD,
    extract_and_validate,
    semantic_dedupe,
)
from core.fact_reconciliation import (                               # noqa: E402
    classify_fact_relation,
    facts_equivalent,
    parse_fact_slot,
)
from core.memory import MemoryManager                               # noqa: E402

_counter = itertools.count()


def _purge_poisoned():
    for name in list(sys.modules):
        if (name == "dotenv" or name.startswith("dotenv.")
                or name == "pydantic_settings" or name.startswith("pydantic_settings.")
                or name == "chromadb" or name.startswith("chromadb.")):
            sys.modules.pop(name, None)


@pytest.fixture
def store():
    _purge_poisoned()
    chromadb = pytest.importorskip("chromadb")
    from memory.vector_store import HashingEmbeddingFunction, VectorStore
    return VectorStore(
        path=Path("unused"),
        collection_name=f"fix1_mem_{next(_counter)}",
        client=chromadb.EphemeralClient(),
        embedding_function=HashingEmbeddingFunction(dim=64),
    )


def _word_chat(replies):
    """Fake model stream_chat yielding scripted JSON strings in order."""
    class _Model:
        def __init__(self):
            self.replies = list(replies)
            self.calls = 0

        def stream_chat(self, messages, temperature=0.1):
            self.calls += 1
            raw = self.replies.pop(0)
            yield {"message": {"content": raw}}
    return _Model()


def _scripted_turn(manager, store, facts):
    raw = '{"facts": ' + __import__("json").dumps(facts) + '}'
    result = extract_and_validate(
        raw,
        existing_facts=manager.get_facts(),
        vector_store=store,
        enable_semantic_dedupe=True,
    )
    for fact in result.facts:
        manager.add_fact(fact)
    return result


# ── pure threshold / reconciliation ──────────────────────────────────────────

def test_pure_duplicate_threshold_is_raised():
    assert PURE_DUPLICATE_THRESHOLD >= 0.97
    assert DEFAULT_SEMANTIC_DUPLICATE_THRESHOLD == PURE_DUPLICATE_THRESHOLD


def test_high_cosine_correction_is_not_deduped():
    store = MagicMock(enabled=True, space="l2")
    store.search_memories.return_value = [
        {"text": "The user is allergic to peanuts", "cosine": 0.951},
    ]
    unique, duplicates = semantic_dedupe(
        ["The user is no longer allergic to peanuts"], [], store)
    assert unique == ["The user is no longer allergic to peanuts"]
    assert duplicates == []

    # A negation with very high cosine must also never be dropped.
    store.search_memories.return_value = [
        {"text": "The user likes coffee", "cosine": 0.99},
    ]
    unique, duplicates = semantic_dedupe(
        ["The user no longer likes coffee"], [], store)
    assert unique == ["The user no longer likes coffee"]
    assert duplicates == []


def test_paraphrase_above_threshold_still_dedupes():
    store = MagicMock(enabled=True, space="l2")
    store.search_memories.return_value = [
        {"text": "The user enjoys pizza", "cosine": 0.975},
    ]
    unique, duplicates = semantic_dedupe(["The user likes pizza"], [], store)
    assert unique == []
    assert duplicates and duplicates[0][2] == pytest.approx(0.975)


def test_allergy_paraphrase_dedupes_by_slot_even_below_old_threshold():
    store = MagicMock(enabled=True, space="l2")
    store.search_memories.return_value = [
        {"text": "The user is allergic to peanuts", "cosine": 0.898},
    ]
    unique, duplicates = semantic_dedupe(
        ["The user has a peanut allergy"], [], store)
    assert unique == []
    assert duplicates and duplicates[0][1] == "The user is allergic to peanuts"


def test_extract_and_validate_keeps_high_similarity_allergy_correction():
    store = MagicMock(enabled=True, space="l2")
    store.search_memories.return_value = [
        {"text": "The user is allergic to peanuts", "cosine": 0.951},
    ]
    result = extract_and_validate(
        '{"facts": ["The user is no longer allergic to peanuts"]}',
        existing_facts=["The user is allergic to peanuts"],
        vector_store=store,
        enable_semantic_dedupe=True,
    )
    assert result.success
    assert result.facts == ["The user is no longer allergic to peanuts"]
    assert result.rejected == []


def test_slot_reconciliation_cases():
    assert parse_fact_slot("The user moved to Mumbai last month").value == "mumbai"
    assert parse_fact_slot("The user lives in Delhi").value == "delhi"
    assert classify_fact_relation(
        "The user lives in Delhi", "The user moved to Mumbai last month",
        cosine=0.7458) == "supersede"
    assert classify_fact_relation(
        "The user works as a nurse at City Hospital",
        "The user started a new job as a teacher",
        cosine=0.4858) == "supersede"
    assert facts_equivalent(
        "The user works as a nurse at City Hospital",
        "The user is employed as a nurse at City Hospital")
    assert classify_fact_relation(
        "The user is allergic to peanuts",
        "The user is no longer allergic to peanuts", cosine=0.951) == "supersede"
    assert classify_fact_relation(
        "The user loves dark chocolate",
        "The user really loves dark chocolate a lot",
        cosine=0.9828) == "equivalent"


# ── scripted conversations through extraction + MemoryManager ────────────────

def test_delhi_mumbai_supersedes_and_hides_old(tmp_path, store):
    manager = MemoryManager(tmp_path, tiers={})
    manager.attach_vector_store(store)

    assert _scripted_turn(
        manager, store, ["The user lives in Delhi"]).success
    assert _scripted_turn(
        manager, store, ["The user moved to Mumbai last month"]).success

    assert manager.get_facts() == ["The user moved to Mumbai last month"]
    assert manager.get_historical_facts() == ["The user lives in Delhi"]
    rec = manager.get_fact_history()[0]
    assert rec["superseded_by"] == "The user moved to Mumbai last month"
    assert rec["superseded_at"]

    # Persistent history survives a reload, but is never injected by default.
    reloaded = MemoryManager(tmp_path, tiers={})
    assert reloaded.get_historical_facts() == ["The user lives in Delhi"]
    assert reloaded.get_facts() == []
    assert "The user lives in Delhi" not in manager.relevant_memories(
        "Where does the user live?", top_k=5)
    assert all("Delhi" not in h["text"] for h in store.search_memories(
        "Delhi", top_k=10))
    all_hits = store.search_memories("Delhi", top_k=10, include_historical=True)
    old = next(h for h in all_hits if h["text"] == "The user lives in Delhi")
    assert old["metadata"].get("historical") is True
    assert old["metadata"].get("superseded_by") == (
        "The user moved to Mumbai last month")


def test_nurse_teacher_supersedes_and_sync_preserves_history(tmp_path, store):
    manager = MemoryManager(tmp_path, tiers={})
    manager.attach_vector_store(store)

    _scripted_turn(manager, store,
                   ["The user works as a nurse at City Hospital"])
    _scripted_turn(manager, store,
                   ["The user started a new job as a teacher"])

    assert manager.get_facts() == ["The user started a new job as a teacher"]
    assert manager.get_historical_facts() == [
        "The user works as a nurse at City Hospital"]
    assert all("nurse" not in h["text"].lower()
               for h in store.search_memories("nurse", top_k=10))

    # sync_facts mirrors active facts but must keep the historical vector.
    before = store.count()
    store.sync_facts(manager.get_facts())
    assert store.count() == before == 2
    all_hits = store.search_memories(
        "nurse", top_k=10, include_historical=True)
    assert any(h["text"] == "The user works as a nurse at City Hospital"
               and h["metadata"].get("historical") is True for h in all_hits)


def test_allergy_paraphrase_dedupes_then_correction_supersedes(tmp_path, store):
    manager = MemoryManager(tmp_path, tiers={})
    manager.attach_vector_store(store)

    _scripted_turn(manager, store, ["The user is allergic to peanuts"])
    dup = _scripted_turn(manager, store, ["The user has a peanut allergy"])
    assert not dup.success
    assert manager.get_facts() == ["The user is allergic to peanuts"]

    fix = _scripted_turn(
        manager, store, ["The user is no longer allergic to peanuts"])
    assert fix.success
    assert manager.get_facts() == ["The user is no longer allergic to peanuts"]
    assert manager.get_historical_facts() == ["The user is allergic to peanuts"]
    default_hits = store.search_memories("peanuts", top_k=10)
    assert all(h["text"] != "The user is allergic to peanuts"
               for h in default_hits)
    assert any(h["text"] == "The user is no longer allergic to peanuts"
               for h in default_hits)
    assert manager.relevant_memories("am I allergic to peanuts?") == [
        "The user is no longer allergic to peanuts"]
    all_hits = store.search_memories(
        "peanuts", top_k=10, include_historical=True)
    old = next(h for h in all_hits
               if h["text"] == "The user is allergic to peanuts")
    assert old["metadata"].get("historical") is True


def test_clear_facts_clears_history_and_vectors(tmp_path, store):
    manager = MemoryManager(tmp_path, tiers={})
    manager.attach_vector_store(store)
    manager.add_fact("The user lives in Delhi")
    manager.add_fact("The user moved to Mumbai last month")
    assert manager.get_historical_facts()
    assert manager.clear_facts() is True
    assert manager.get_facts() == []
    assert manager.get_historical_facts() == []
    assert store.count() == 0


# ── extraction cadence ───────────────────────────────────────────────────────

def test_extract_facts_runs_every_turn(tmp_path):
    from she import VoiceCompanion

    saved = []
    obj = object.__new__(VoiceCompanion)
    obj.config = SimpleNamespace(
        auto_extract_facts=True,
        save_memory=lambda facts: saved.append(list(facts)),
    )
    obj.memory = MemoryManager(tmp_path, tiers={})
    obj.model = _word_chat([
        '{"facts": ["The user lives in Delhi"]}',
        '{"facts": ["The user is allergic to peanuts"]}',
    ])

    obj._extract_facts("I live in Delhi.", "Delhi is lovely.")
    assert obj.model.calls == 1
    assert obj.memory.get_facts() == ["The user lives in Delhi"]

    obj._extract_facts("I'm allergic to peanuts.", "Good to know.")
    assert obj.model.calls == 2
    assert obj.memory.get_facts() == [
        "The user lives in Delhi",
        "The user is allergic to peanuts",
    ]
    assert len(saved) == 2
