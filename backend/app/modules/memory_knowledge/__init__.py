"""Stage 7 Advanced Memory & Context Management public exports."""

from app.modules.memory_knowledge.compressor import compress_messages
from app.modules.memory_knowledge.search import normalize_memory_key, score_memory_match, tokenize_terms
from app.modules.memory_knowledge.security import contains_secret_or_credential, redact_secrets
from app.modules.memory_knowledge.service import DEFAULT_MEMORY_SETTINGS, MemoryKnowledgeService
from app.modules.memory_knowledge.types import (
    ConversationSummaryRecord,
    MemoryCategory,
    MemoryConflictError,
    MemoryError,
    MemoryHistoryEntry,
    MemoryNotFoundError,
    MemoryRecord,
    MemoryScope,
    MemorySecretBlockedError,
    MemorySourceType,
    MemoryStatus,
    MemoryValidationError,
    RetrievedMemory,
)

__all__ = [
    "DEFAULT_MEMORY_SETTINGS",
    "ConversationSummaryRecord",
    "MemoryCategory",
    "MemoryConflictError",
    "MemoryError",
    "MemoryHistoryEntry",
    "MemoryKnowledgeService",
    "MemoryNotFoundError",
    "MemoryRecord",
    "MemoryScope",
    "MemorySecretBlockedError",
    "MemorySourceType",
    "MemoryStatus",
    "MemoryValidationError",
    "RetrievedMemory",
    "compress_messages",
    "contains_secret_or_credential",
    "normalize_memory_key",
    "redact_secrets",
    "score_memory_match",
    "tokenize_terms",
]
