"""Memory retrieval latency regressions: skipping, query cache, n_results.

No model download and no network: the store is a bare VectorStore whose
embedder and chroma collection are deterministic fakes.
"""
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

# test_headless stubs core.* at import time; drop those before importing real.
for _m in ("core", "core.memory", "memory", "memory.vector_store"):
    sys.modules.pop(_m, None)

from core.memory import MemoryManager, should_skip_semantic_retrieval  # noqa: E402
from memory.vector_store import VectorStore                           # noqa: E402


class _CountingEmbed:
    def __init__(self):
        self.calls = []

    def __call__(self, texts):
        self.calls.append(list(texts))
        return [[float(len(t)), 0.0, 1.0] for t in texts]


class _Collection:
    """Returns scripted query responses and records n_results."""

    def __init__(self, responses, total=100):
        self.responses = responses
        self.total = total
        self.calls = []

    def count(self):
        return self.total

    def query(self, query_embeddings, n_results):
        self.calls.append(n_results)
        response = self.responses.get(n_results)
        if callable(response):
            response = response()
        return response or {
            "ids": [[]], "documents": [[]], "distances": [[]], "metadatas": [[]]}


def _rows_with_metadata(items):
    ids = [f"id-{i}" for i in range(len(items))]
    return {
        "ids": [ids],
        "documents": [[text for text, _ in items]],
        "distances": [[float(i) for i in range(len(items))]],
        "metadatas": [[meta for _, meta in items]],
    }


def _bare_store(embed=None, collection=None):
    obj = object.__new__(VectorStore)
    obj.top_k = 4
    obj.max_distance = None
    obj.space = "l2"
    obj.on_error = None
    obj._embed = embed or _CountingEmbed()
    obj._query_cache = {}
    obj._query_cache_lock = threading.Lock()
    obj._query_cache_max = 64
    obj._collection = collection
    return obj


def test_short_and_greeting_queries_are_skipped():
    for text in ("", "hi", "Hey Evelyn", "good morning", "how are you?",
                 "thanks!", "see you later", "coffee"):
        assert should_skip_semantic_retrieval(text), text
    for text in ("Where does the user live?",
                 "what do you remember about my sister"):
        assert not should_skip_semantic_retrieval(text), text


def test_memory_manager_skips_greeting_without_calling_store(tmp_path):
    class _Store:
        enabled = True

        def __init__(self):
            self.calls = 0

        def search_memories(self, *a, **k):
            self.calls += 1
            return []

    store = _Store()
    manager = MemoryManager(tmp_path, tiers={})
    manager.attach_vector_store(store)
    assert manager.relevant_memories("Hello Evelyn!") == []
    assert store.calls == 0
    assert manager.last_retrieval_skipped is True
    assert manager.last_retrieval_s is not None


def test_query_embedding_is_cached():
    embed = _CountingEmbed()
    store = _bare_store(embed=embed)
    first = store._embed_query("what is my favorite food?")
    second = store._embed_query("what is my favorite food?")
    assert first == second
    assert len(embed.calls) == 1
    store._embed_query("where do I live?")
    assert len(embed.calls) == 2


def test_query_cache_is_bounded():
    embed = _CountingEmbed()
    store = _bare_store(embed=embed)
    store._query_cache_max = 2
    store._embed_query("one two three")
    store._embed_query("four five six")
    store._embed_query("seven eight nine")
    assert len(store._query_cache) == 2
    assert "one two three" not in store._query_cache


def test_search_requests_fewer_rows_when_enough_active_hits():
    rows = [(f"active {i}", {}) for i in range(6)]
    collection = _Collection({6: _rows_with_metadata(rows)})
    store = _bare_store(collection=collection)
    hits = store.search_memories("meaningful query here", top_k=4)
    assert len(hits) == 4
    assert collection.calls == [6]


def test_search_falls_back_when_historical_rows_crowd_out_active():
    # Top 6 are mostly historical: only one active hit survives filtering.
    crowded = ([("old fact", {"historical": True}) for _ in range(5)]
               + [("active nearest", {})])
    # The wider fallback sees the active rows after the historical ones.
    wide = ([("old fact", {"historical": True}) for _ in range(5)]
            + [("active nearest", {})]
            + [(f"active {i}", {}) for i in range(10)])
    collection = _Collection({
        6: _rows_with_metadata(crowded),
        16: _rows_with_metadata(wide),
    })
    store = _bare_store(collection=collection)
    hits = store.search_memories("meaningful query here", top_k=4)
    assert collection.calls == [6, 16]
    assert [h["text"] for h in hits] == [
        "active nearest", "active 0", "active 1", "active 2"]
    # No duplicate of the first-phase hit.
    assert len({h["id"] for h in hits}) == 4


def test_warmup_calls_the_embedder_once():
    embed = _CountingEmbed()
    store = _bare_store(embed=embed)
    assert store.warmup() is True
    assert embed.calls == [["warmup"]]
