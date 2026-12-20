"""Conversation context management: isolation, deduplication, token budgets, and summarization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.modules.core_brain.types import ChatTurn


def estimate_tokens(text: str) -> int:
    """Conservative heuristic (~4 characters per token) with zero external tokenizer dependency."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


@dataclass(frozen=True)
class PreparedContext:
    turns: tuple[ChatTurn, ...]
    summary: str
    estimated_tokens: int
    summarized_count: int
    dropped_duplicate_count: int


class ContextManager:
    """Builds clean, bounded, isolated prompt history from a single conversation's SQLite rows."""

    def __init__(
        self,
        *,
        max_context_tokens: int = 8000,
        summary_max_chars: int = 1200,
        min_recent_turns: int = 4,
    ) -> None:
        self.max_context_tokens = max(512, max_context_tokens)
        self.summary_max_chars = max(240, summary_max_chars)
        self.min_recent_turns = max(1, min_recent_turns)

    def prepare(
        self,
        messages: list[dict[str, Any]],
        *,
        target_conversation_id: str | None = None,
        system_overhead_tokens: int = 450,
    ) -> PreparedContext:
        """Select and optionally summarize messages strictly from one conversation."""
        filtered: list[ChatTurn] = []
        seen_adjacent: tuple[str, str] | None = None
        dropped_duplicates = 0

        for row in messages:
            # Strict cross-conversation isolation guard.
            row_conv_id = row.get("conversation_id")
            if target_conversation_id and row_conv_id and row_conv_id != target_conversation_id:
                continue

            role = str(row.get("role", "")).strip()
            if role not in {"user", "assistant"}:
                continue

            # Exclude failed/unconfigured notices from prior turns so models don't echo old errors.
            status = str(row.get("status", "sent")).strip()
            if role == "assistant" and status in {"error", "unconfigured"}:
                continue

            content = str(row.get("content", "")).strip()
            if not content:
                continue

            key = (role, content)
            if seen_adjacent == key:
                dropped_duplicates += 1
                continue
            seen_adjacent = key
            filtered.append(ChatTurn(role=role, content=content))  # type: ignore[arg-type]

        if not filtered:
            return PreparedContext(
                turns=(),
                summary="",
                estimated_tokens=0,
                summarized_count=0,
                dropped_duplicate_count=dropped_duplicates,
            )

        budget = max(256, self.max_context_tokens - max(0, system_overhead_tokens))
        total_tokens = sum(estimate_tokens(t.content) + 4 for t in filtered)
        if total_tokens <= budget:
            return PreparedContext(
                turns=tuple(filtered),
                summary="",
                estimated_tokens=total_tokens,
                summarized_count=0,
                dropped_duplicate_count=dropped_duplicates,
            )

        # Keep the newest turns that fit within the reserved budget and summarize older turns.
        recent_budget = max(200, budget - estimate_tokens("x" * self.summary_max_chars))
        kept_reversed: list[ChatTurn] = []
        used = 0
        idx = len(filtered) - 1

        while idx >= 0:
            turn = filtered[idx]
            cost = estimate_tokens(turn.content) + 4
            if kept_reversed and used + cost > recent_budget and len(kept_reversed) >= self.min_recent_turns:
                break
            if kept_reversed and used + cost > budget:
                break
            kept_reversed.append(turn)
            used += cost
            idx -= 1

        kept = list(reversed(kept_reversed))
        older = filtered[: len(filtered) - len(kept)]
        summary = self._summarize_turns(older) if older else ""
        total_used = used + (estimate_tokens(summary) if summary else 0)

        return PreparedContext(
            turns=tuple(kept),
            summary=summary,
            estimated_tokens=total_used,
            summarized_count=len(older),
            dropped_duplicate_count=dropped_duplicates,
        )

    def _summarize_turns(self, turns: list[ChatTurn]) -> str:
        """Create a concise deterministic extractive summary of older turns."""
        lines: list[str] = []
        remaining = self.summary_max_chars
        for turn in turns:
            speaker = "User" if turn.role == "user" else "SAYRON"
            compact = " ".join(turn.content.split())
            snippet = compact[:180] + ("…" if len(compact) > 180 else "")
            line = f"- {speaker}: {snippet}"
            if len(line) + 1 > remaining:
                if lines:
                    break
                line = line[: max(40, remaining - 1)].rstrip() + "…"
            lines.append(line)
            remaining -= len(line) + 1
            if remaining <= 20:
                break

        omitted = max(0, len(turns) - len(lines))
        if omitted > 0:
            lines.append(f"({omitted} earlier turn(s) omitted to stay within context budget.)")
        return "\n".join(lines)
