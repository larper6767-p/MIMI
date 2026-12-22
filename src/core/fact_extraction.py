"""Phase 4: Hybrid fact extraction with structured outputs and validation.

This module improves the fact extraction pipeline with:
- Structured JSON schema for model outputs
- Validation and fallback patterns
- Semantic deduplication using embeddings
- Durability classification
- Measured extraction quality

The original memory_hygiene.py is preserved for backward compatibility.
This module wraps and extends it with Phase 4 improvements.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core.memory_hygiene import clean_fact, is_durable_fact, parse_facts
from core.fact_reconciliation import (
    DEFAULT_SEMANTIC_DUPLICATE_THRESHOLD,
    PURE_DUPLICATE_THRESHOLD,
    classify_fact_relation,
)

logger = logging.getLogger(__name__)


# ── Schema and validation ─────────────────────────────────────────────────────

@dataclass
class FactExtraction:
    """Structured result from fact extraction."""
    facts: List[str] = field(default_factory=list)
    rejected: List[Tuple[str, str]] = field(default_factory=list)  # (fact, reason)
    method: str = "structured"  # structured, regex_fallback, or failed
    raw_output: str = ""
    
    @property
    def success(self) -> bool:
        """True if at least one fact was extracted."""
        return len(self.facts) > 0
    
    @property
    def total_candidates(self) -> int:
        """Total number of candidates extracted (accepted + rejected)."""
        return len(self.facts) + len(self.rejected)


def _extract_json_from_markdown(text: str) -> Optional[str]:
    """Extract JSON from markdown code blocks."""
    # Try ```json block first
    match = re.search(r'```json\s*\n(.*?)\n```', text, re.DOTALL)
    if match:
        return match.group(1).strip()
    
    # Try any ``` block
    match = re.search(r'```\s*\n(.*?)\n```', text, re.DOTALL)
    if match:
        return match.group(1).strip()
    
    # Try bare JSON
    if text.strip().startswith(('[', '{')):
        return text.strip()
    
    return None


def validate_extraction_schema(data: Any) -> Tuple[bool, List[str]]:
    """Validate extracted data matches expected schema.
    
    Expected schema:
    - List of strings: ["fact1", "fact2"]
    - Object with facts key: {"facts": ["fact1", "fact2"]}
    
    Returns (is_valid, facts_list)
    """
    if isinstance(data, list):
        if all(isinstance(item, str) for item in data):
            return True, [str(item) for item in data]
    
    if isinstance(data, dict):
        if "facts" in data and isinstance(data["facts"], list):
            if all(isinstance(item, str) for item in data["facts"]):
                return True, [str(item) for item in data["facts"]]
    
    return False, []


def extract_facts_structured(
    raw_output: str,
    existing_facts: Optional[List[str]] = None
) -> FactExtraction:
    """Extract and validate facts using structured JSON parsing.
    
    This is the Phase 4 structured extraction path with validation.
    Falls back to regex patterns if JSON parsing fails.
    """
    result = FactExtraction(raw_output=raw_output)
    existing_facts = existing_facts or []
    existing_keys = {clean_fact(f).casefold() for f in existing_facts if f}
    
    # Try structured JSON extraction
    json_text = _extract_json_from_markdown(raw_output)
    if json_text:
        try:
            data = json.loads(json_text)
            valid, candidates = validate_extraction_schema(data)
            
            if valid:
                result.method = "structured"
                for candidate in candidates:
                    fact = clean_fact(candidate)
                    if not fact:
                        result.rejected.append((candidate, "empty_after_cleaning"))
                        continue
                    
                    if not is_durable_fact(fact):
                        result.rejected.append((fact, "not_durable"))
                        continue
                    
                    key = fact.casefold()
                    if key in existing_keys:
                        result.rejected.append((fact, "duplicate"))
                        continue
                    
                    result.facts.append(fact)
                    existing_keys.add(key)
                
                return result
        except json.JSONDecodeError as e:
            logger.debug(f"[fact-extraction] JSON parse failed: {e}")
    
    # Fallback to regex patterns
    result.method = "regex_fallback"
    facts = parse_facts(raw_output)
    
    for fact in facts:
        key = fact.casefold()
        if key in existing_keys:
            result.rejected.append((fact, "duplicate"))
            continue
        result.facts.append(fact)
        existing_keys.add(key)
    
    if not result.facts and not result.rejected:
        result.method = "failed"
    
    return result


# ── Semantic deduplication ───────────────────────────────────────────────────

#: Warn once per process when the similarity search itself fails; a broken
#: store must not spam the log on every extracted fact.
_DEDUPE_WARNING_SHOWN = False

#: chromadb's default HNSW space; ``VectorStore`` reports the real one.
_DEFAULT_SPACE = "l2"


def _cosine_from_hit(hit: Any, space: str) -> Optional[float]:
    """Return the cosine similarity for one ``search_memories`` hit.

    Real hits are dicts ``{"text", "distance", "score", "cosine", ...}`` (see
    :meth:`memory.vector_store.VectorStore.search_memories`).  ``score`` there
    is ``1/(1+distance)``, which is *not* a cosine, so it is only a fallback.
    """
    if isinstance(hit, dict):
        if hit.get("cosine") is not None:
            return float(hit["cosine"])
        distance = hit.get("distance")
        # Imported lazily so this module stays importable without chromadb.
        try:
            from memory.vector_store import distance_to_cosine
        except Exception:  # pragma: no cover - defensive
            distance_to_cosine = None  # type: ignore[assignment]
        if distance is not None:
            if distance_to_cosine is not None:
                return distance_to_cosine(distance, space)
            d = float(distance)
            return max(-1.0, min(1.0, 1.0 - (d if space in ("cosine", "ip") else d / 2.0)))
        score = hit.get("score")
        return None if score is None else float(score)
    if isinstance(hit, (tuple, list)) and len(hit) >= 2:
        return float(hit[1])
    return None


def _hit_text(hit: Any) -> str:
    if isinstance(hit, dict):
        return str(hit.get("text") or "")
    if isinstance(hit, (tuple, list)) and hit:
        return str(hit[0])
    return ""


def semantic_dedupe(
    new_facts: List[str],
    existing_facts: List[str],
    vector_store: Optional[Any] = None,
    threshold: float = DEFAULT_SEMANTIC_DUPLICATE_THRESHOLD
) -> Tuple[List[str], List[Tuple[str, str, float]]]:
    """Deduplicate facts using semantic similarity and slot reconciliation.

    Args:
        new_facts: New facts to check
        existing_facts: Existing facts in memory (kept for API compatibility;
            the vector store is the source of truth)
        vector_store: Optional vector store with ``search_memories()``
        threshold: **Cosine similarity** threshold for pure paraphrases
            (0.97 by default).  Near-matches below this threshold are still
            checked by slot/polarity rules so paraphrases dedupe and
            corrections/updates are never dropped.

    Returns:
        (unique_facts, duplicates) where duplicates is list of
        (new_fact, similar_to, cosine).  A fact that looks like a correction
        or same-slot update is returned as unique so MemoryManager can mark
        the old fact historical.
    """
    global _DEDUPE_WARNING_SHOWN

    if not vector_store or not hasattr(vector_store, 'enabled') or not vector_store.enabled:
        # No vector store, return all facts as unique
        return new_facts, []

    space = str(getattr(vector_store, "space", _DEFAULT_SPACE) or _DEFAULT_SPACE)
    unique = []
    duplicates = []

    for fact in new_facts:
        try:
            # The real store exposes search_memories(); VectorStore used to be
            # called with a non-existent query() and the error was swallowed at
            # DEBUG, so dedupe silently never ran.
            results = vector_store.search_memories(fact, top_k=3)
        except Exception as e:
            if not _DEDUPE_WARNING_SHOWN:
                logger.warning(
                    "[semantic-dedupe] similarity search failed (%s); "
                    "keeping every fact", e)
                _DEDUPE_WARNING_SHOWN = True
            unique.append(fact)
            continue

        found_duplicate = False
        found_supersede = False
        for hit in results or []:
            cosine = _cosine_from_hit(hit, space)
            text = _hit_text(hit)
            if not text:
                continue
            relation = classify_fact_relation(
                text, fact, cosine, threshold=threshold)
            if relation == "supersede":
                # Same slot/topic with a new value or polarity; keep the new
                # fact so MemoryManager can retire the old one.  Never let
                # another similar hit turn a correction into a duplicate.
                found_supersede = True
                logger.info(
                    "[semantic-dedupe] update/correction: %r supersedes %r",
                    fact, text)
                continue
            if relation != "equivalent":
                continue
            duplicates.append((fact, text, cosine if cosine is not None else 0.0))
            found_duplicate = True
            logger.info(
                f"[semantic-dedupe] rejected: {fact!r} "
                f"(similar to: {text!r}, cosine={cosine if cosine is not None else 0.0:.3f})"
            )
            break

        if found_supersede:
            unique.append(fact)
        elif not found_duplicate:
            unique.append(fact)

    return unique, duplicates


# ── Durability classifier ─────────────────────────────────────────────────────

def classify_durability(fact: str) -> Tuple[str, float]:
    """Classify fact durability using pattern matching.
    
    Returns (category, confidence) where category is:
    - "durable": Long-term fact (preferences, identity, routines)
    - "temporal": Time-bound fact (appointments, current events)
    - "ephemeral": Momentary state (current feelings, plans for today)
    
    Confidence is 0.0-1.0
    """
    fact_lower = fact.lower()
    
    # Ephemeral patterns
    ephemeral_patterns = [
        r'\b(right now|currently|today|tonight|this morning)\b',
        r'\b(at the moment|just now|i\'m feeling|my head is)\b',
        r'\b(i have (chicken|dinner|breakfast))\b',
        r'\b(i\'m (planning|thinking|gonna|going to))\b',
    ]
    
    for pattern in ephemeral_patterns:
        if re.search(pattern, fact_lower):
            return "ephemeral", 0.9
    
    # Temporal patterns
    temporal_patterns = [
        r'\b(tomorrow|yesterday|next week|last week)\b',
        r'\b(appointment|deadline|exam|interview)\b',
        r'\b(will (be|have|go))\b',
    ]
    
    for pattern in temporal_patterns:
        if re.search(pattern, fact_lower):
            return "temporal", 0.7
    
    # Durable patterns
    durable_patterns = [
        r'^the user (likes|loves|enjoys|prefers|hates|dislikes)',
        r'^the user (lives|works|studies|plays|draws|writes)',
        r'^the user\'s (favorite|name|birthday|occupation)',
        r'\b(always|usually|often|regularly|every (day|week|month))\b',
    ]
    
    for pattern in durable_patterns:
        if re.search(pattern, fact_lower):
            return "durable", 0.9
    
    # Default: assume durable if it passed is_durable_fact
    return "durable", 0.6


# ── Prompt templates ──────────────────────────────────────────────────────────

def build_extraction_prompt(user_text: str, reply_text: str, structured: bool = True) -> str:
    """Build the fact extraction prompt.
    
    Args:
        user_text: What the user said
        reply_text: What the assistant replied
        structured: If True, request JSON schema output
    
    Returns:
        The extraction prompt
    """
    if structured:
        return (
            "Extract durable facts the USER explicitly stated about themselves "
            "in this exchange.\n\n"
            "Rules:\n"
            "- Write each fact as a standalone third-person sentence starting with 'The user'\n"
            "- Keep only: preferences, routines, people, dates, places, ongoing projects\n"
            "- Exclude: greetings, questions, plans for today, temporary feelings, "
            "anything the assistant said, instructions about tools/internet/roleplay, "
            "anything you inferred\n\n"
            "Output ONLY valid JSON in this exact format:\n"
            '{"facts": ["The user likes X", "The user works as Y"]}\n'
            "or empty array if none:\n"
            '{"facts": []}\n\n'
            f"User: {user_text}\n"
            f"Assistant: {reply_text}"
        )
    else:
        # Fallback: less structured prompt
        return (
            "Extract durable facts the USER explicitly stated about themselves. "
            "Write each fact as 'The user ...'. "
            "Output ONLY a JSON list or [] if none.\n\n"
            f"User: {user_text}\nAssistant: {reply_text}"
        )


# ── Integration helpers ───────────────────────────────────────────────────────

def extract_and_validate(
    raw_output: str,
    existing_facts: List[str],
    vector_store: Optional[Any] = None,
    enable_semantic_dedupe: bool = True,
) -> FactExtraction:
    """Complete extraction pipeline with all Phase 4 improvements.
    
    This is the main entry point for Phase 4 fact extraction.
    """
    # Step 1: Structured extraction with validation
    result = extract_facts_structured(raw_output, existing_facts)
    
    if not result.facts:
        return result
    
    # Step 2: Semantic deduplication (if vector store available)
    if enable_semantic_dedupe and vector_store:
        unique, sem_dupes = semantic_dedupe(
            result.facts,
            existing_facts,
            vector_store
        )
        
        # Move semantic duplicates to rejected list
        for fact, similar_to, score in sem_dupes:
            result.rejected.append((fact, f"semantic_duplicate:{similar_to}:{score:.3f}"))
        
        result.facts = unique
    
    # Step 3: Classify durability for logging/metrics
    for fact in result.facts:
        category, confidence = classify_durability(fact)
        if category != "durable":
            logger.info(
                f"[durability] {fact!r} classified as {category} "
                f"(confidence={confidence:.2f})"
            )
    
    return result


__all__ = [
    "FactExtraction",
    "extract_facts_structured",
    "semantic_dedupe",
    "classify_durability",
    "build_extraction_prompt",
    "extract_and_validate",
    "DEFAULT_SEMANTIC_DUPLICATE_THRESHOLD",
    "PURE_DUPLICATE_THRESHOLD",
]

