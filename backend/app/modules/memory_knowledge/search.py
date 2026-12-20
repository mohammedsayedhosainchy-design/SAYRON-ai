"""Offline hybrid keyword + semantic token/bigram similarity ranking (English & Bengali safe)."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import math
import re

# Unicode-aware word matcher supporting Latin letters, digits, and Bengali script (\u0980-\u09FF).
_WORD_RE = re.compile(r"[a-z0-9\u0980-\u09FF]+", re.IGNORECASE)

_STOP_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "that",
        "this",
        "with",
        "from",
        "are",
        "was",
        "were",
        "have",
        "has",
        "had",
        "not",
        "but",
        "you",
        "your",
        "about",
        "into",
        "what",
        "when",
        "where",
        "will",
        "would",
        "can",
        "could",
        "should",
        "please",
        "tell",
        "show",
        "make",
        "just",
        "very",
        "also",
    }
)


def tokenize_terms(text: str) -> list[str]:
    """Extract normalized unigram terms for lexical matching and memory storage."""
    if not text:
        return []
    raw_words = [w.lower() for w in _WORD_RE.findall(text)]
    terms = [w for w in raw_words if len(w) >= 2 and w not in _STOP_WORDS]
    return terms[:120]


def _char_trigrams(text: str) -> Counter[str]:
    compact = re.sub(r"\s+", " ", (text or "").strip().lower())
    if len(compact) < 3:
        return Counter([compact]) if compact else Counter()
    grams = [compact[i : i + 3] for i in range(len(compact) - 2)]
    return Counter(grams[:240])


def _cosine_similarity(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _recency_boost(updated_at_iso: str) -> float:
    try:
        dt = datetime.fromisoformat(updated_at_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0)
        return 0.12 / (1.0 + (age_days / 30.0))
    except (ValueError, TypeError):
        return 0.0


def score_memory_match(
    query: str,
    *,
    content: str,
    memory_key: str,
    stored_tokens: list[str] | None,
    updated_at: str,
    is_pinned: bool,
    scope_bonus: float = 0.0,
    semantic_enabled: bool = True,
) -> tuple[float, float, float, str, tuple[str, ...]]:
    """Score a memory against a query using hybrid keyword + semantic similarity with safe fallback.

    Returns: (total_score, keyword_score, semantic_score, match_mode, reasons)
    """
    clean_query = (query or "").strip().lower()
    if not clean_query:
        rec = _recency_boost(updated_at)
        pin = 0.25 if is_pinned else 0.0
        return (scope_bonus + rec + pin, 0.0, 0.0, "keyword_fallback", ("recent" if rec > 0.06 else "scope",))

    q_terms = tokenize_terms(clean_query)
    doc_terms = stored_tokens if stored_tokens else tokenize_terms(f"{memory_key} {content}")

    reasons: list[str] = []
    keyword_score = 0.0
    if q_terms and doc_terms:
        doc_set = set(doc_terms)
        hits = sum(1 for t in set(q_terms) if t in doc_set)
        keyword_score = hits / max(1, len(set(q_terms)))
        if hits > 0:
            reasons.append(f"{hits} keyword match(es)")
    if clean_query in content.lower() or (memory_key and clean_query in memory_key.lower()):
        keyword_score = min(1.0, keyword_score + 0.35)
        reasons.append("exact phrase match")

    semantic_score = 0.0
    match_mode = "keyword_fallback"
    if semantic_enabled:
        q_vec = _char_trigrams(clean_query)
        d_vec = _char_trigrams(f"{memory_key} {content}")
        token_sim = _cosine_similarity(Counter(q_terms), Counter(doc_terms)) if (q_terms and doc_terms) else 0.0
        trigram_sim = _cosine_similarity(q_vec, d_vec)
        semantic_score = (0.55 * token_sim) + (0.45 * trigram_sim)
        match_mode = "hybrid"
        if semantic_score >= 0.25:
            reasons.append("semantic similarity")

    recency = _recency_boost(updated_at)
    pin_bonus = 0.18 if is_pinned else 0.0
    if is_pinned:
        reasons.append("pinned")
    if scope_bonus > 0:
        reasons.append("matching scope")

    if match_mode == "hybrid":
        total = (0.52 * keyword_score) + (0.38 * semantic_score) + scope_bonus + recency + pin_bonus
    else:
        total = (0.85 * keyword_score) + scope_bonus + recency + pin_bonus

    return total, keyword_score, semantic_score, match_mode, tuple(reasons)


def normalize_memory_key(raw_key: str, *, content: str = "", category: str = "fact") -> str:
    """Create a deterministic normalized key used for conflict detection."""
    source = (raw_key or "").strip().lower()
    if not source and category in {"preference", "project_goal", "architecture"}:
        # Derive a compact stable hint from explicit phrasing like "preferred language is ..."
        lower = (content or "").strip().lower()
        for cue in ("preferred language", "response style", "theme", "database", "framework", "goal", "stack"):
            if cue in lower:
                source = cue
                break
    words = [w for w in _WORD_RE.findall(source) if len(w) >= 2]
    return "_".join(words[:6])
