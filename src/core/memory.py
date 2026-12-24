"""Episodic memory: timestamped conversation log, relationship progression, closeness tiers."""
import json
import logging
import re
import threading
import time
from datetime import datetime, date
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import shutil

from core.notices import RateLimitedWarner, notify_safely
from core.fact_reconciliation import classify_fact_relation, facts_equivalent

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

logger = logging.getLogger(__name__)


# Very short or purely social turns ("hi", "thanks", "good morning") do not
# benefit from semantic recall; skipping them saves the whole embedding +
# Chroma query on a large fraction of casual turns.
_SEMANTIC_SKIP_RE = re.compile(
    r"^(?:hi|hello|hey|yo|sup|good(?:morning|afternoon|evening|night)|"
    r"howareyou(?:doing|today)?|howisitgoing|whatsup|thanks(?:you)?|"
    r"ok(?:ay)?|yes|no|bye|goodbye|seeyou(?:later)?|nicetomeetyou)"
    r"(?:evelyn|there)?$"
)


def should_skip_semantic_retrieval(query: str) -> bool:
    """True for empty, very short (<=2 words) or greeting-only queries."""
    text = (query or "").strip().lower()
    if not text:
        return True
    words = re.sub(r"[^a-z0-9 ]+", " ", text).split()
    if len(words) <= 2:
        return True
    return bool(_SEMANTIC_SKIP_RE.match("".join(words)))


class EpisodeStore:
    """Persists daily conversation episode files under config/episodes/.

    Each file is named YYYY-MM-DD.json and contains a list of episode entries:
        {
            "ts":   "2026-10-09T14:32:01",
            "role": "user" | "assistant",
            "text": "...",
            "mood": "joyful" | null
        }

    Summaries are stored in config/episodes/summaries.json as a list of
        {"date": "YYYY-MM-DD", "summary": "..."}
    """

    def __init__(self, episode_dir: Path):
        self.episode_dir = Path(episode_dir)
        self.episode_dir.mkdir(parents=True, exist_ok=True)
        self._summary_file = self.episode_dir / "summaries.json"
        self._lock = threading.Lock()
        self._pending_summary: Optional[tuple[str, str]] = None
        self._warn = RateLimitedWarner("memory.episodes", logger)

    # ── Write ─────────────────────────────────────────────────────────────────

    def record(self, role: str, text: str, mood: Optional[str] = None,
               interrupted: bool = False) -> None:
        """Append one turn to today's episode file."""
        entry: Dict[str, Any] = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "role": role,
            "text": text[:2000],  # hard cap per entry
            "mood": mood,
        }
        if interrupted:
            entry["interrupted"] = True
        path = self._today_file()
        with self._lock:
            episodes = self._read_file(path)
            episodes.append(entry)
            self._write_file(path, episodes)

    def save_summary(self, day: str, summary: str) -> bool:
        """Persist a summary, retrying once and queueing on final failure.

        Returns False when the summary is only queued in memory; the next
        summary write (or :meth:`flush_pending_summaries`) retries it.
        """
        with self._lock:
            if self._pending_summary is not None:
                self._flush_pending_locked()
            summaries = self._read_file(self._summary_file)
            # Replace existing entry for the same date or append
            summaries = [s for s in summaries if s.get("date") != day]
            summaries.append({"date": day, "summary": summary})
            if self._write_with_retry(summaries):
                logger.info(f"Saved summary for {day}")
                return True
            self._pending_summary = (day, summary)
            logger.warning(
                "Could not save summary for %s; queued for the next write",
                day)
            return False

    def flush_pending_summaries(self) -> bool:
        """Retry a summary that could not be written earlier."""
        with self._lock:
            return self._flush_pending_locked()

    def _flush_pending_locked(self) -> bool:
        pending = self._pending_summary
        if pending is None:
            return True
        day, summary = pending
        summaries = self._read_file(self._summary_file)
        summaries = [s for s in summaries if s.get("date") != day]
        summaries.append({"date": day, "summary": summary})
        if not self._write_with_retry(summaries):
            return False
        self._pending_summary = None
        logger.info("Queued summary for %s saved on retry", day)
        return True

    def _write_with_retry(self, summaries: list) -> bool:
        for attempt in range(2):
            try:
                self._write_file(self._summary_file, summaries)
                return True
            except Exception as exc:                   # noqa: BLE001
                if attempt == 0:
                    logger.debug("Retrying summary save after %s", exc)
                else:
                    self._warn.warn(
                        "Could not write summaries file %s: %s",
                        self._summary_file, exc, exc_info=True)
        return False

    # ── Read ──────────────────────────────────────────────────────────────────

    def today_messages(self) -> List[Dict[str, str]]:
        """Return today's entries as role/content dicts (compatible with LLM history)."""
        raw = self._read_file(self._today_file())
        return [{"role": e["role"], "content": e["text"]} for e in raw]

    def recent_summaries(self, n: int = 5) -> str:
        """Return the last n daily summaries as a formatted string."""
        summaries = self._read_file(self._summary_file)
        recent = summaries[-n:] if len(summaries) > n else summaries
        if not recent:
            return ""
        lines = [f"[{s['date']}] {s['summary']}" for s in recent]
        return "\n".join(lines)

    def get_all_episode_dates(self) -> List[str]:
        """Return list of YYYY-MM-DD strings for which episodes exist."""
        return sorted(
            p.stem for p in self.episode_dir.glob("????-??-??.json")
        )

    def summary_pairs(self) -> List[tuple]:
        """Current ``(date, summary)`` pairs from summaries.json, oldest first.

        Used to mirror the semantic store: a summary was previously embedded
        with a content-derived id, so re-summarising the same day appended a
        new vector instead of replacing the old one.
        """
        raw = self._read_file(self._summary_file)
        out: List[tuple] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            day = str(item.get("date") or "").strip()
            text = str(item.get("summary") or "").strip()
            if day and text:
                out.append((day, text))
        return out

    # ── Private ───────────────────────────────────────────────────────────────

    def _today_file(self) -> Path:
        return self.episode_dir / f"{date.today().isoformat()}.json"

    @staticmethod
    def _read_file(path: Path) -> list:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except FileNotFoundError:
            return []
        except json.JSONDecodeError as exc:
            from core.notices import quarantine_corrupt_file
            backup = quarantine_corrupt_file(path, logger, reason=str(exc))
            logger.warning(
                "Episode file %s was corrupt%s; starting a fresh file",
                path, f" (backup: {backup})" if backup else "")
            return []

    @staticmethod
    def _write_file(path: Path, data: list) -> None:
        from core.atomic import atomic_write_json
        atomic_write_json(path, data)


class RelationshipTracker:
    """Tracks closeness score and persists it to disk.

    The score starts at 0 and increments after each successful conversation turn.
    Config-defined closeness_tiers map score thresholds → behaviour hints injected
    into the system prompt.
    """

    _SAVE_KEY = "closeness"

    def __init__(self, save_path: Path, tiers: Dict[str, str]):
        self.save_path = Path(save_path)
        self.tiers = tiers           # {"0": "...", "10": "...", ...}
        self._score: int = 0
        self._lock = threading.Lock()
        self._load()

    # ── Public API ────────────────────────────────────────────────────────────

    @property
    def score(self) -> int:
        return self._score

    def increment(self, amount: int = 1) -> None:
        with self._lock:
            self._score = min(self._score + amount, 200)  # soft cap
        self._save()

    def current_hint(self) -> str:
        """Return the behaviour hint for the current score."""
        best = max((int(k) for k in self.tiers if int(k) <= self._score), default=0)
        return self.tiers.get(str(best), "")

    def tier_name(self) -> str:
        """Human-readable tier for display (e.g. 'Acquaintance', 'Close')."""
        score = self._score
        if score < 10:
            return "Strangers"
        if score < 30:
            return "Acquaintances"
        if score < 60:
            return "Friends"
        if score < 100:
            return "Close"
        return "Devoted"

    # ── Persistence ───────────────────────────────────────────────────────────

    def _load(self) -> None:
        try:
            with open(self.save_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._score = int(data.get(self._SAVE_KEY, 0))
            logger.info(f"Closeness score loaded: {self._score} ({self.tier_name()})")
        except (FileNotFoundError, json.JSONDecodeError, ValueError):
            self._score = 0

    def _save(self) -> None:
        try:
            # Merge with existing data so we don't clobber other keys
            existing: dict = {}
            try:
                with open(self.save_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            existing[self._SAVE_KEY] = self._score
            with open(self.save_path, "w", encoding="utf-8") as f:
                json.dump(existing, f, indent=2)
        except Exception as e:
            logger.warning(f"Could not save closeness score: {e}")


class MemoryManager:
    """Combines flat facts, episodic log, and relationship tracking in one place.

    This is what VoiceCompanion interacts with directly.
    """

    def __init__(
        self,
        config_dir: Optional[Path] = None,
        state_dir: Optional[Path] = None,
        tiers: Optional[Dict[str, str]] = None,
        closeness_enabled: bool = True,
        vector_store: Any = None,
        data_dir: Optional[Path] = None,
        runtime_dir: Optional[Path] = None,
        notice_callback: Optional[Callable[[str], None]] = None,
    ):
        provided_config_dir = config_dir is not None
        if config_dir is None:
            config_dir = PROJECT_ROOT / "config"
        if state_dir is None:
            state_dir = data_dir if data_dir is not None else runtime_dir
        # Backward-compatible default: callers that only name a config directory
        # keep runtime state beside it.  New callers pass state_dir explicitly.
        if state_dir is None:
            state_dir = config_dir
        self._config_dir_provided = provided_config_dir
        self.config_dir = Path(config_dir)
        self.state_dir = Path(state_dir)
        self.data_dir = self.state_dir
        self.runtime_dir = self.state_dir
        self.history_file = self.state_dir / "memory_history.json"
        if tiers is None:
            tiers = {}
        self._migrate_runtime_state()
        self.episode_store = EpisodeStore(self.state_dir / "episodes")
        self.relationship = RelationshipTracker(
            save_path=self.state_dir / "relationship.json",
            tiers=tiers,
        )
        self.closeness_enabled = closeness_enabled
        self._facts: List[str] = []
        # Feature 2: optional semantic memory store. None (default) keeps the
        # exact pre-feature behaviour — nothing is embedded or searched.
        self.vector_store: Any = vector_store
        self._vector_top_k: int = 4
        self.notice_callback: Optional[Callable[[str], None]] = notice_callback
        self._vector_search_warn = RateLimitedWarner(
            "memory.vector_search", logger)
        self._vector_clear_warn = RateLimitedWarner(
            "memory.vector_clear", logger)
        self._history_warn = RateLimitedWarner("memory.history", logger)
        self._vector_retire_warn = RateLimitedWarner(
            "memory.vector_retire", logger)
        # If /forget cannot erase the fact embeddings, hide semantic recall
        # until a later clear succeeds instead of resurrecting old memories.
        self._vector_fact_recall_blocked = False
        # Superseded facts are archived here (and marked historical in the
        # vector store) so they survive for audit but are not recalled.
        self._historical_facts: List[Dict[str, Any]] = []
        # Latest semantic retrieval timing / skip marker for per-turn telemetry.
        self.last_retrieval_s: Optional[float] = None
        self.last_retrieval_skipped: bool = False
        self._load_history()

    def set_notice_callback(self, callback: Optional[Callable[[str], None]]) -> None:
        self.notice_callback = callback

    def _notify(self, message: str) -> None:
        notify_safely(getattr(self, "notice_callback", None), message)

    def _search_warner(self) -> RateLimitedWarner:
        warner = getattr(self, "_vector_search_warn", None)
        if warner is None:
            warner = RateLimitedWarner("memory.vector_search", logger)
            self._vector_search_warn = warner
        return warner

    def _clear_warner(self) -> RateLimitedWarner:
        warner = getattr(self, "_vector_clear_warn", None)
        if warner is None:
            warner = RateLimitedWarner("memory.vector_clear", logger)
            self._vector_clear_warn = warner
        return warner

    def _history_warner(self) -> RateLimitedWarner:
        warner = getattr(self, "_history_warn", None)
        if warner is None:
            warner = RateLimitedWarner("memory.history", logger)
            self._history_warn = warner
        return warner

    def _retire_warner(self) -> RateLimitedWarner:
        warner = getattr(self, "_vector_retire_warn", None)
        if warner is None:
            warner = RateLimitedWarner("memory.vector_retire", logger)
            self._vector_retire_warn = warner
        return warner

    def _load_history(self) -> None:
        self._historical_facts = []
        path = getattr(self, "history_file", None)
        if path is None:
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except Exception as e:
            if self._history_warner().warn(
                    "Could not load historical memory: %s", e):
                self._notify(
                    "Memory warning: couldn't load archived facts; "
                    "continuing with active facts only.")
            return
        if not isinstance(raw, list):
            if self._history_warner().warn(
                    "Historical memory file is not a list; ignoring it"):
                self._notify(
                    "Memory warning: archived facts file is invalid; "
                    "continuing with active facts only.")
            return
        for item in raw:
            if isinstance(item, str) and item.strip():
                self._historical_facts.append({"text": item.strip()})
            elif (isinstance(item, dict)
                  and isinstance(item.get("text"), str)
                  and item["text"].strip()):
                self._historical_facts.append(dict(item))

    def _save_history(self) -> bool:
        path = getattr(self, "history_file", None)
        if path is None:
            return False
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(
                json.dumps(self._historical_facts, indent=2,
                           ensure_ascii=False),
                encoding="utf-8",
            )
            tmp.replace(path)
            return True
        except Exception as e:
            if self._history_warner().warn(
                    "Could not save historical memory: %s", e, exc_info=True):
                self._notify(
                    "Memory warning: couldn't save archived facts; they "
                    "are still available this session but may not survive "
                    "a restart.")
            return False

    def _migrate_runtime_state(self) -> None:
        if not getattr(self, "_config_dir_provided", False):
            return
        if self.state_dir.resolve() == self.config_dir.resolve():
            return
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return
        for name in ("memory.json", "memory_history.json", "relationship.json"):
            source = self.config_dir / name
            target = self.state_dir / name
            if source.is_file() and not target.exists():
                try:
                    shutil.copy2(source, target)
                except OSError:
                    pass
        source_episodes = self.config_dir / "episodes"
        target_episodes = self.state_dir / "episodes"
        if source_episodes.is_dir():
            if not target_episodes.exists():
                try:
                    shutil.copytree(source_episodes, target_episodes)
                except OSError:
                    pass
            else:
                for item in source_episodes.rglob("*"):
                    if not item.is_file():
                        continue
                    relative = item.relative_to(source_episodes)
                    destination = target_episodes / relative
                    if destination.exists():
                        continue
                    try:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, destination)
                    except OSError:
                        pass

    # ── Vector memory (Feature 2) ─────────────────────────────────────────────

    def attach_vector_store(self, store: Any, top_k: int = 4) -> None:
        """Attach a semantic store; subsequently added facts/summaries embed too."""
        self.vector_store = store
        self._vector_top_k = max(1, int(top_k))

    def relevant_memories(
        self,
        query: str,
        top_k: Optional[int] = None,
        include_historical: bool = False,
    ) -> List[str]:
        """Return memory texts semantically relevant to ``query`` (may be empty).

        Superseded (historical) facts are excluded by default; pass
        ``include_historical=True`` for explicit history views.
        """
        started = time.monotonic()
        skipped = True
        try:
            if (not query or self.vector_store is None
                    or getattr(self, "_vector_fact_recall_blocked", False)):
                return []
            if (not include_historical
                    and should_skip_semantic_retrieval(query)):
                return []
            skipped = False
            kwargs = {"top_k": top_k or self._vector_top_k}
            try:
                if include_historical:
                    try:
                        hits = self.vector_store.search_memories(
                            query, include_historical=True, **kwargs)
                    except TypeError:
                        hits = self.vector_store.search_memories(query, **kwargs)
                else:
                    hits = self.vector_store.search_memories(query, **kwargs)
            except Exception as e:
                if self._search_warner().warn(
                        "Vector search failed: %s", e, exc_info=True):
                    self._notify(
                        "Memory warning: semantic recall failed; continuing "
                        "without it for now.")
                return []
            historical_texts = set()
            if not include_historical:
                historical_texts = {
                    str(rec.get("text", "")).casefold()
                    for rec in getattr(self, "_historical_facts", [])
                    if isinstance(rec, dict) and rec.get("text")
                }
            results: List[str] = []
            for hit in hits or []:
                if not isinstance(hit, dict):
                    continue
                text = hit.get("text")
                if not text:
                    continue
                meta = hit.get("metadata") or {}
                if not include_historical:
                    if isinstance(meta, dict) and meta.get("historical"):
                        continue
                    if str(text).casefold() in historical_texts:
                        continue
                results.append(text)
            return results
        finally:
            self.last_retrieval_s = max(0.0, time.monotonic() - started)
            self.last_retrieval_skipped = skipped

    # ── Facts ─────────────────────────────────────────────────────────────────

    def load_facts(self, facts: List[str]) -> None:
        self._facts = list(facts)

    def get_facts(self, include_historical: bool = False) -> List[str]:
        active = list(self._facts)
        if not include_historical:
            return active
        historical = [
            str(rec.get("text")) for rec in getattr(self, "_historical_facts", [])
            if isinstance(rec, dict) and rec.get("text")
        ]
        return active + historical

    def get_historical_facts(self) -> List[str]:
        """Return archived old fact texts (not recalled by default)."""
        return [
            str(rec.get("text")) for rec in getattr(self, "_historical_facts", [])
            if isinstance(rec, dict) and rec.get("text")
        ]

    def get_fact_history(self) -> List[Dict[str, Any]]:
        """Return copies of archived fact records (text + superseded_by)."""
        return [dict(rec) for rec in getattr(self, "_historical_facts", [])
                if isinstance(rec, dict)]

    @property
    def historical_facts(self) -> List[str]:
        return self.get_historical_facts()

    def _archive_fact(self, old: str, new: str) -> None:
        self._historical_facts.append({
            "text": old,
            "superseded_by": new,
            "superseded_at": datetime.now().isoformat(timespec="seconds"),
        })
        self._save_history()

    def _retire_in_vector_store(self, old: str, new: str) -> bool:
        """Mark old fact historical in the vector store.

        Returns True when caller should fall back to syncing active facts to
        prune the stale vector (unsupported store or failed metadata update).
        """
        store = self.vector_store
        if store is None:
            return False
        marker = getattr(store, "mark_fact_historical", None)
        if callable(marker):
            try:
                marked = marker(old, superseded_by=new)
                return marked is False
            except Exception as e:
                if self._retire_warner().warn(
                        "Could not mark old fact historical: %s", e,
                        exc_info=True):
                    self._notify(
                        "Memory warning: couldn't archive an older fact "
                        "in semantic memory.")
                return True
        return True

    def add_fact(self, fact: str) -> None:
        if not isinstance(fact, str) or not fact.strip():
            return
        # Supersede old active facts with the same slot/topic first.  This is
        # also done when the new fact is equivalent to another active fact so
        # a stale contradictory opposite (e.g. re-allergic after a negative)
        # is retired rather than left alongside it.
        superseded = [
            old for old in self._facts
            if classify_fact_relation(old, fact) == "supersede"
        ]
        needs_sync_fallback = False
        for old in superseded:
            if old in self._facts:
                self._facts.remove(old)
            self._archive_fact(old, fact)
            needs_sync_fallback = (
                self._retire_in_vector_store(old, fact)
                or needs_sync_fallback
            )

        already_present = any(
            facts_equivalent(existing, fact) for existing in self._facts)
        if not already_present:
            self._facts.append(fact)
            if self.vector_store is not None:
                self.vector_store.add_memory(
                    fact,
                    metadata={"kind": "fact", "historical": False},
                )

        if needs_sync_fallback and self.vector_store is not None:
            sync = getattr(self.vector_store, "sync_facts", None)
            if callable(sync):
                try:
                    sync(self._facts)
                except Exception as e:
                    if self._retire_warner().warn(
                            "Could not prune superseded fact vector: %s", e):
                        self._notify(
                            "Memory warning: an older fact may still be "
                            "in semantic memory, but it is hidden from recall.")

    def clear_facts(self) -> bool:
        """Clear facts locally, in the vector store, and from history.

        Returns False if the flat list was cleared but the semantic embeddings
        could not be erased; semantic fact recall is then blocked until a
        later clear succeeds so /forget cannot be undone by old vectors.
        """
        self._facts.clear()
        if getattr(self, "_historical_facts", None):
            self._historical_facts.clear()
            self._save_history()
        elif getattr(self, "history_file", None) is not None:
            # Also remove an on-disk archive from an earlier run if any.
            try:
                if self.history_file.exists():
                    self.history_file.unlink()
            except Exception:
                self._save_history()
        # Forgetting must also forget the embeddings, or semantic recall would
        # keep resurrecting the facts the user just wiped.
        if self.vector_store is not None:
            try:
                self.vector_store.clear_facts()
                self._vector_fact_recall_blocked = False
            except Exception as e:
                self._vector_fact_recall_blocked = True
                if self._clear_warner().warn(
                        "Vector fact clear failed: %s", e, exc_info=True):
                    self._notify(
                        "Memory warning: couldn't erase old semantic "
                        "memories; their recall is hidden for now.")
                return False
        else:
            self._vector_fact_recall_blocked = False
        return True

    def sync_vector_store(self) -> int:
        """Mirror flat facts and current summaries into the semantic store.

        The flat list and summaries.json are the sources of truth.  This adds
        missing vectors, removes stale fact vectors, and replaces old
        content-addressed summary vectors with one per date.  Idempotent; safe
        to call on every startup.
        """
        if self.vector_store is None:
            return 0
        changed = 0
        try:
            changed += int(self.vector_store.sync_facts(self._facts))
        except Exception as e:
            logger.warning("Vector fact sync skipped: %s", e)
        try:
            changed += int(self.vector_store.sync_summaries(
                self.episode_store.summary_pairs()))
        except Exception as e:
            logger.warning("Vector summary sync skipped: %s", e)
        return changed

    # ── Episodes ──────────────────────────────────────────────────────────────

    def log_turn(self, role: str, text: str, mood: Optional[str] = None,
                 interrupted: bool = False) -> None:
        self.episode_store.record(role, text, mood, interrupted=interrupted)

    def save_summary(self, day: str, summary: str) -> bool:
        saved = self.episode_store.save_summary(day, summary)
        if saved is False:
            return False
        # Feature 2: summaries are recallable across old conversations.
        # The id is per-date, not per-text: re-summarising the same day must
        # replace the previous vector instead of stacking stale variants.
        if self.vector_store is not None and summary:
            self.vector_store.add_memory(
                f"[{day}] {summary}",
                metadata={"kind": "summary", "date": day},
                mem_id=f"summary:{day}",
            )
        return True

    def recent_context(self, n_summaries: int = 3) -> str:
        """A paragraph of recent memory to inject into the system prompt."""
        summaries = self.episode_store.recent_summaries(n_summaries)
        if not summaries:
            return ""
        return f"Recent conversation history:\n{summaries}"

    # ── Relationship ──────────────────────────────────────────────────────────

    def after_turn(self) -> None:
        """Call after each successful conversation turn."""
        if self.closeness_enabled:
            self.relationship.increment(1)

    def closeness_hint(self) -> str:
        return self.relationship.current_hint() if self.closeness_enabled else ""

    def closeness_score(self) -> int:
        return self.relationship.score

    def tier_name(self) -> str:
        return self.relationship.tier_name()

    # ── System prompt additions ───────────────────────────────────────────────

    def build_context_block(
        self,
        max_facts: Optional[int] = None,
        query: Optional[str] = None,
    ) -> str:
        """Return a block to append to the system prompt.

        Injects the most recent `max_facts` facts (newest win) to keep the
        context window from bloating as the fact list grows. None = no cap.

        When ``query`` is given and a vector store is attached (Feature 2), the
        memories most semantically relevant to it are appended — the semantic
        complement to the flat fact list. Memories already shown in the fact
        line are not repeated.
        """
        lines: List[str] = []
        injected_facts: List[str] = []

        hint = self.closeness_hint()
        if hint:
            lines.append(f"[Relationship level — {self.tier_name()} ({self.relationship.score} pts)]: {hint}")

        if self._facts:
            facts = self._facts
            if max_facts is not None and len(facts) > max_facts:
                facts = facts[-max_facts:]
            injected_facts = facts
            lines.append("Things you know about the user: " + "; ".join(facts) + ".")

        if query:
            relevant: List[str] = []
            for mem in self.relevant_memories(query):
                if mem not in injected_facts and mem not in relevant:
                    relevant.append(mem)
            if relevant:
                bullet = "\n".join(f"- {m}" for m in relevant)
                lines.append("Relevant context from past conversations:\n" + bullet)

        recent = self.recent_context()
        if recent:
            lines.append(recent)

        return "\n\n".join(lines)
