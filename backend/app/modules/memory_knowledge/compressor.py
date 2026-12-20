"""Deterministic context compressor preserving instructions, decisions, project details, and unresolved tasks."""

from __future__ import annotations

import re
from typing import Any

from app.modules.memory_knowledge.security import redact_secrets

_DECISION_RE = re.compile(
    r"\b(decided|decision|let's use|we will use|chosen|approved|switched to|use\s+[a-z0-9]+|finalized)\b|"
    r"(সিদ্ধান্ত|ব্যবহার করব|নির্বাচন করা হয়েছে)",
    re.IGNORECASE,
)
_TASK_RE = re.compile(
    r"\b(todo|pending|next step|need to|remaining|unresolved|still need|later|follow up|fix later)\b|"
    r"(বাকি আছে|করতে হবে|পরবর্তী ধাপ)",
    re.IGNORECASE,
)
_INSTRUCTION_RE = re.compile(
    r"\b(always|never|must|prefer|do not|don't|make sure|remember to|keep it)\b|"
    r"(সবসময়|কখনোই|মনে রাখবে|পছন্দ করি)",
    re.IGNORECASE,
)


def compress_messages(
    messages: list[dict[str, Any]],
    *,
    max_summary_chars: int = 1600,
) -> tuple[str, list[str], list[str], int]:
    """Compress a conversation into (summary, key_decisions, unresolved_tasks, message_count).

    Redacts secret patterns so credentials are never copied into persisted summaries.
    """
    usable: list[tuple[str, str]] = []
    for msg in messages:
        role = str(msg.get("role") or "").strip().lower()
        if role not in {"user", "assistant"}:
            continue
        status = str(msg.get("status") or "sent").strip().lower()
        if role == "assistant" and status in {"error", "unconfigured"}:
            continue
        content = redact_secrets(str(msg.get("content") or "").strip())
        if not content:
            continue
        usable.append((role, " ".join(content.split())))

    if not usable:
        return "No conversation content available to summarize yet.", [], [], 0

    instructions: list[str] = []
    decisions: list[str] = []
    tasks: list[str] = []
    highlights: list[str] = []

    for role, text in usable:
        snippet = text[:200] + ("…" if len(text) > 200 else "")
        label = "User" if role == "user" else "SAYRON"
        if role == "user" and _INSTRUCTION_RE.search(text) and len(instructions) < 4:
            instructions.append(snippet)
        if _DECISION_RE.search(text) and len(decisions) < 5:
            decisions.append(f"{label}: {snippet}")
        if _TASK_RE.search(text) and len(tasks) < 5:
            tasks.append(f"{label}: {snippet}")
        if len(highlights) < 6:
            highlights.append(f"- {label}: {snippet}")

    sections: list[str] = []
    if instructions:
        sections.append("Key instructions:\n" + "\n".join(f"- {i}" for i in instructions))
    if decisions:
        sections.append("Decisions:\n" + "\n".join(f"- {d}" for d in decisions))
    if tasks:
        sections.append("Unresolved tasks:\n" + "\n".join(f"- {t}" for t in tasks))
    if highlights:
        sections.append("Conversation highlights:\n" + "\n".join(highlights[:4]))

    summary = "\n\n".join(sections).strip()
    if len(summary) > max_summary_chars:
        summary = summary[: max(200, max_summary_chars - 1)].rstrip() + "…"

    return summary, decisions, tasks, len(usable)
