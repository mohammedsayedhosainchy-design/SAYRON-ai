"""Types, enums, and structured exceptions for Stage 7 Advanced Memory & Context Management."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryScope(str, Enum):
    GLOBAL = "global"
    PROJECT = "project"
    CONVERSATION = "conversation"
    FOCUS = "focus"
    PREFERENCE = "preference"


class MemoryCategory(str, Enum):
    FACT = "fact"
    PREFERENCE = "preference"
    INSTRUCTION = "instruction"
    PROJECT_GOAL = "project_goal"
    ARCHITECTURE = "architecture"
    DECISION = "decision"
    PROGRESS = "progress"
    PENDING_TASK = "pending_task"
    SUMMARY = "summary"


class MemorySourceType(str, Enum):
    MANUAL = "manual"
    CONVERSATION = "conversation"
    APPROVED_SUGGESTION = "approved_suggestion"
    PROJECT = "project"
    VOICE = "voice"
    COMPUTER_OPERATOR = "computer_operator"


class MemoryStatus(str, Enum):
    ACTIVE = "active"
    PENDING_APPROVAL = "pending_approval"
    SUPERSEDED = "superseded"
    ARCHIVED = "archived"


class MemoryError(Exception):
    code: str = "memory_error"
    http_status: int = 400

    def __init__(self, message: str, *, code: str | None = None, http_status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if http_status is not None:
            self.http_status = http_status


class MemoryValidationError(MemoryError):
    code = "memory_validation_error"
    http_status = 400


class MemorySecretBlockedError(MemoryError):
    code = "memory_secret_blocked"
    http_status = 422


class MemoryNotFoundError(MemoryError):
    code = "memory_not_found"
    http_status = 404


class MemoryConflictError(MemoryError):
    code = "memory_conflict"
    http_status = 409

    def __init__(self, message: str, *, conflicting_memory: dict[str, Any], reason: str) -> None:
        super().__init__(message)
        self.conflicting_memory = conflicting_memory
        self.reason = reason


@dataclass(frozen=True)
class MemoryRecord:
    id: str
    scope: str
    memory_key: str
    content: str
    category: str
    project_id: str | None
    conversation_id: str | None
    focus_category: str | None
    source_type: str
    source_ref: str
    status: str
    confidence: float
    is_pinned: bool
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scope": self.scope,
            "memory_key": self.memory_key,
            "content": self.content,
            "category": self.category,
            "project_id": self.project_id,
            "conversation_id": self.conversation_id,
            "focus_category": self.focus_category,
            "source_type": self.source_type,
            "source_ref": self.source_ref,
            "status": self.status,
            "confidence": self.confidence,
            "is_pinned": self.is_pinned,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class RetrievedMemory:
    memory: MemoryRecord
    score: float
    keyword_score: float
    semantic_score: float
    match_mode: str  # "hybrid" | "keyword_fallback"
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.memory.to_dict(),
            "score": round(self.score, 4),
            "keyword_score": round(self.keyword_score, 4),
            "semantic_score": round(self.semantic_score, 4),
            "match_mode": self.match_mode,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class MemoryHistoryEntry:
    id: int
    memory_id: str
    previous_content: str
    new_content: str
    change_reason: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "memory_id": self.memory_id,
            "previous_content": self.previous_content,
            "new_content": self.new_content,
            "change_reason": self.change_reason,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class ConversationSummaryRecord:
    conversation_id: str
    summary: str
    key_decisions: tuple[str, ...]
    unresolved_tasks: tuple[str, ...]
    message_count: int
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "summary": self.summary,
            "key_decisions": list(self.key_decisions),
            "unresolved_tasks": list(self.unresolved_tasks),
            "message_count": self.message_count,
            "updated_at": self.updated_at,
        }
