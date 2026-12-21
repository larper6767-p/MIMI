"""Pure slot-aware reconciliation for extracted user facts.

Semantic similarity alone cannot tell a duplicate from a correction:

* "allergic to peanuts" -> "no longer allergic to peanuts" is highly similar
  (~0.95) but is an UPDATE; rejecting it as a duplicate loses the correction.
* "lives in Delhi" -> "moved to Mumbai" is much less similar (~0.58) but is
  still the same slot with a new value and must retire the old fact.
* "has a peanut allergy" vs "allergic to peanuts" is the same value said two
  ways and should be deduplicated.

This module classifies a fact into a small subject/predicate/value slot and
provides relation checks used by semantic dedupe and MemoryManager.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Set

#: A pure paraphrase must be at least this cosine-similar before it is dropped
#: solely on embedding similarity.  The old 0.92 let corrections such as the
#: 0.951 allergy flip be discarded as duplicates.
PURE_DUPLICATE_THRESHOLD = 0.97
DEFAULT_SEMANTIC_DUPLICATE_THRESHOLD = PURE_DUPLICATE_THRESHOLD

_SPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z0-9']+")
_UPDATE_OR_NEGATION_RE = re.compile(
    r"\b(?:no longer|not any ?more|not|never|isn't|aren't|wasn't|weren't|"
    r"doesn't|don't|didn't|has no|have no|had no|without|stopped|stop|quit|"
    r"gave up|cut out|cut down|avoid(?:s|ing)?|moved|move|moves|relocated|"
    r"relocates|started|start|starts|switched|switch|changed|change|"
    r"instead(?: of)?|rather than|used to|now|anymore|new job|new role|"
    r"new position|cancelled|canceled|updated|replaced)\b",
    re.IGNORECASE,
)

# Filler/auxiliary words ignored for output-insensitive token comparison.
# Negation/update words are deliberately NOT in this set.
_FILLER_TOKENS = {
    "the", "a", "an", "user", "users", "is", "are", "am", "was", "were",
    "be", "been", "being", "has", "have", "had", "do", "does", "did", "to",
    "of", "in", "on", "at", "for", "with", "as", "by", "from", "and", "or",
    "but", "that", "this", "it", "its", "their", "they", "he", "she", "i",
    "my", "your", "really", "very", "so", "too", "quite", "pretty", "super",
    "truly", "absolutely", "totally", "just", "also", "still", "actually",
    "lot", "lots", "much", "more", "most", "some", "any",
}

# Generic relation words removed when deciding whether two facts are about
# the same topic for a generic negation/update correction.
_TOPIC_SKIP = {
    "no", "not", "never", "longer", "anymore", "any", "more", "stopped",
    "stop", "quit", "moved", "move", "moves", "relocated", "relocates",
    "started", "start", "starts", "switched", "switch", "changed", "change",
    "used", "new", "job", "jobs", "role", "position", "instead", "rather",
    "than", "now", "gave", "up", "cut", "out", "down", "without", "avoid",
    "avoids", "avoiding", "likes", "like", "liked", "liking", "loves",
    "love", "loved", "loving", "enjoys", "enjoy", "enjoyed", "enjoying",
    "prefers", "prefer", "preferred", "preferring", "hates", "hate",
    "hated", "hating", "dislikes", "dislike", "disliked", "disliking",
    "works", "work", "worked", "working", "lives", "live", "lived",
    "living", "allergic", "allergy", "allergies", "is", "are", "was",
    "were", "be", "been", "being", "has", "have", "had", "does", "do",
    "did", "doesn't", "don't", "didn't", "isn't", "aren't", "wasn't",
    "weren't", "a", "an", "the", "user", "users", "to", "in", "on", "at",
    "of", "for", "with", "as", "by", "from", "and", "or", "but", "that",
    "this", "it", "its", "really", "very", "so", "too", "just", "also",
    "still", "actually", "currently",
}


@dataclass(frozen=True)
class FactSlot:
    """A comparable fact slot, e.g. location=delhi or allergy:peanut/positive."""

    key: str
    value: str
    polarity: str = "positive"


def _normalize_text(text: object) -> str:
    s = str(text or "").strip()
    s = (s.replace("\u2019", "'").replace("\u2018", "'")
          .replace("\u201c", '"').replace("\u201d", '"'))
    s = _SPACE_RE.sub(" ", s).strip()
    return s.strip(" .!?;:")


def _lower(text: object) -> str:
    return _normalize_text(text).casefold()


def _singular(token: str) -> str:
    if len(token) > 3 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _core_tokens(text: object) -> Set[str]:
    low = _lower(text)
    return {
        tok for tok in _TOKEN_RE.findall(low)
        if tok not in _FILLER_TOKENS
    }


def _topic_tokens(text: object) -> Set[str]:
    low = _lower(text)
    return {
        _singular(tok) for tok in _TOKEN_RE.findall(low)
        if tok not in _FILLER_TOKENS and tok not in _TOPIC_SKIP
        and len(tok) > 1
    }


def _strip_temporal_suffix(value: str) -> str:
    v = _lower(value)
    v = re.sub(
        r"\s+(?:last|this)\s+(?:month|week|year|summer|winter|spring|"
        r"fall|autumn)$", "", v)
    v = re.sub(r"\s+(?:recently|now|anymore|currently)$", "", v)
    v = re.sub(r"^(?:the|a|an)\s+", "", v).strip()
    return v


def _normalize_allergen(raw: str) -> str:
    v = _strip_temporal_suffix(raw)
    v = re.sub(r"\s+allergy$", "", v).strip()
    words = [_singular(tok) for tok in _TOKEN_RE.findall(v)]
    return " ".join(words)


def _parse_allergy(low: str) -> Optional[FactSlot]:
    # "The user is [no longer/not] allergic to X"
    m = re.match(
        r"^(?:the user|user)\s+(?:is|was|has been|isn't|is not)\s+"
        r"(?:(?:no longer|not|never)\s+)?allergic\s+to\s+(.+)$", low)
    if m:
        negative = bool(re.search(
            r"\b(?:no longer|not|never|isn't)\b", low))
        allergen = _normalize_allergen(m.group(1))
        if allergen:
            return FactSlot(
                f"allergy:{allergen}", allergen,
                "negative" if negative else "positive")
    # "The user has [no/a/an] X allergy"
    m = re.match(
        r"^(?:the user|user)\s+(?:has|have|had)\s+"
        r"(?:(no|a|an)\s+)?(.+?)\s+allergy$", low)
    if m:
        negative = bool(re.search(r"\b(?:no|not|never)\b", low))
        allergen = _normalize_allergen(m.group(2))
        if allergen:
            return FactSlot(
                f"allergy:{allergen}", allergen,
                "negative" if negative else "positive")
    # "The user has [no/an] allergy to X"
    m = re.match(
        r"^(?:the user|user)\s+(?:has|have|had)\s+"
        r"(?:(no|an?)\s+)?allergy\s+to\s+(.+)$", low)
    if m:
        negative = bool(re.search(r"\b(?:no|not|never)\b", low))
        allergen = _normalize_allergen(m.group(2))
        if allergen:
            return FactSlot(
                f"allergy:{allergen}", allergen,
                "negative" if negative else "positive")
    # "The user suffers from [a/an] X allergy"
    m = re.match(
        r"^(?:the user|user)\s+(?:suffers?|suffered)\s+from\s+"
        r"(?:a|an)\s+(.+?)\s+allergy$", low)
    if m:
        allergen = _normalize_allergen(m.group(1))
        if allergen:
            return FactSlot(f"allergy:{allergen}", allergen, "positive")
    return None


def _parse_location(low: str) -> Optional[FactSlot]:
    patterns = (
        r"^(?:the user|user)\s+(?:lives?|is living|is based)\s+in\s+(.+)$",
        r"^(?:the user|user)\s+(?:moved|has moved|moves|relocated|"
        r"has relocated)\s+(?:to|into)\s+(.+)$",
        r"^(?:the user|user)\s+(?:moved|relocated)\s+from\s+.+?\s+to\s+(.+)$",
        r"^(?:the user's|user's)\s+(?:home|house|apartment|residence)\s+"
        r"is\s+in\s+(.+)$",
    )
    for pat in patterns:
        m = re.match(pat, low)
        if m:
            value = _strip_temporal_suffix(m.group(1))
            if value:
                return FactSlot("location", value)
    return None


def _occupation_value(rest: str) -> str:
    value = _strip_temporal_suffix(rest)
    value = re.sub(r"^(?:a|an)\s+", "", value).strip()
    for sep in (" at ", " for ", " with "):
        if sep in value:
            role, org = value.split(sep, 1)
            return f"role={role.strip()};org={org.strip()}"
    return f"role={value};org="


def _parse_occupation(low: str) -> Optional[FactSlot]:
    patterns = (
        r"^(?:the user|user)\s+(?:just\s+)?(?:started|began|got)\s+"
        r"(?:a\s+)?(?:new\s+)?(?:job|position|role)\s+as\s+(.+)$",
        r"^(?:the user|user)\s+(?:started|began)\s+working\s+as\s+(.+)$",
        r"^(?:the user|user)\s+(?:works?|is employed|was employed|"
        r"is working)\s+as\s+(.+)$",
        r"^(?:the user's|user's)\s+(?:job|occupation|profession)\s+"
        r"is\s+(.+)$",
        r"^(?:the user|user)\s+(?:is|became)\s+(?:a|an)\s+(.+)$",
    )
    for pat in patterns:
        m = re.match(pat, low)
        if m:
            value = _occupation_value(m.group(1))
            if value and value not in ("role=;org=",):
                return FactSlot("occupation", value)
    return None


def _parse_favorite(low: str) -> Optional[FactSlot]:
    m = re.match(
        r"^(?:the user's|user's)\s+favorite\s+([a-z][a-z\s'-]*?)\s+"
        r"(?:is|are)\s+(.+)$", low)
    if not m:
        m = re.match(
            r"^(?:the user|user)\s+favorite\s+([a-z][a-z\s'-]*?)\s+"
            r"(?:is|are)\s+(.+)$", low)
    if m:
        thing = _singular(m.group(1).strip())
        value = _strip_temporal_suffix(m.group(2))
        if thing and value:
            return FactSlot(f"favorite:{thing}", value)
    return None


def _parse_attribute(low: str) -> Optional[FactSlot]:
    m = re.match(
        r"^(?:the user's|user's)\s+"
        r"(name|birthday|age|pronouns|height|weight|hometown|nationality|"
        r"religion|relationship status|pet|pets)\s+(?:is|are)\s+(.+)$",
        low)
    if m:
        value = _strip_temporal_suffix(m.group(2))
        if value:
            return FactSlot(f"attr:{m.group(1)}", value)
    m = re.match(r"^(?:the user|user)\s+is\s+(\d{1,3})\s+years?\s+old$", low)
    if m:
        return FactSlot("attr:age", m.group(1))
    # Generic single-valued attribute: "The user's partner is Sam",
    # "The user's dog is Max", "The user's employer is Acme".
    m = re.match(
        r"^(?:the user's|user's)\s+([a-z][a-z\s'-]{0,30}?)\s+"
        r"(?:is|are)\s+(.+)$", low)
    if m:
        thing = m.group(1).strip()
        value = _strip_temporal_suffix(m.group(2))
        if thing and value:
            return FactSlot(f"attr:{thing}", value)
    return None


def parse_fact_slot(text: object) -> Optional[FactSlot]:
    """Return a comparable slot for a known durable-fact shape, else None."""
    low = _lower(text)
    if not low:
        return None
    for parser in (
        _parse_allergy,
        _parse_location,
        _parse_occupation,
        _parse_favorite,
        _parse_attribute,
    ):
        slot = parser(low)
        if slot is not None:
            return slot
    return None


def _has_correction_or_update_marker(text: object) -> bool:
    return bool(_UPDATE_OR_NEGATION_RE.search(_lower(text)))


def _shares_topic(a: object, b: object) -> bool:
    ta, tb = _topic_tokens(a), _topic_tokens(b)
    return bool(ta and tb and (ta & tb))


def facts_equivalent(a: object, b: object) -> bool:
    """True when two facts state the same value (ignoring harmless wording)."""
    na, nb = _normalize_text(a), _normalize_text(b)
    if not na or not nb:
        return False
    if na.casefold() == nb.casefold():
        return True
    ta, tb = _core_tokens(na), _core_tokens(nb)
    if ta and ta == tb:
        return True
    sa, sb = parse_fact_slot(na), parse_fact_slot(nb)
    if sa is not None and sb is not None:
        return (sa.key == sb.key and sa.value == sb.value
                and sa.polarity == sb.polarity)
    return False


def classify_fact_relation(
    old_fact: object,
    new_fact: object,
    cosine: Optional[float] = None,
    threshold: float = PURE_DUPLICATE_THRESHOLD,
) -> str:
    """Classify how ``new_fact`` relates to ``old_fact``.

    Returns one of:
    * ``"equivalent"`` - same fact; reject the new wording as a duplicate.
    * ``"supersede"`` - same slot/topic with a changed value or polarity;
      keep the new fact and mark the old one historical.
    * ``"distinct"`` - unrelated facts; keep both.

    A negation/correction is never classified as ``"equivalent"`` merely from
    cosine similarity, regardless of how high the cosine is.
    """
    old_n, new_n = _normalize_text(old_fact), _normalize_text(new_fact)
    if not old_n or not new_n:
        return "distinct"

    old_slot, new_slot = parse_fact_slot(old_n), parse_fact_slot(new_n)
    if old_slot is not None and new_slot is not None:
        if old_slot.key == new_slot.key:
            if (old_slot.value == new_slot.value
                    and old_slot.polarity == new_slot.polarity):
                return "equivalent"
            return "supersede"

    new_marker = _has_correction_or_update_marker(new_n)
    old_marker = _has_correction_or_update_marker(old_n)
    if new_marker != old_marker and _shares_topic(old_n, new_n):
        return "supersede"

    if facts_equivalent(old_n, new_n):
        return "equivalent"

    if (cosine is not None and float(cosine) >= float(threshold)
            and not new_marker):
        return "equivalent"

    return "distinct"


__all__ = [
    "FactSlot",
    "PURE_DUPLICATE_THRESHOLD",
    "DEFAULT_SEMANTIC_DUPLICATE_THRESHOLD",
    "parse_fact_slot",
    "facts_equivalent",
    "classify_fact_relation",
]
