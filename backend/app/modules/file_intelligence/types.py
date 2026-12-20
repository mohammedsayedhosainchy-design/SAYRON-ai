"""Stage 11: File & Document Intelligence — core domain types and exceptions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def compute_action_fingerprint(operation: str, params: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 fingerprint for approval-gated file operations."""
    canonical = json.dumps(
        {"operation": operation.strip().lower(), "params": params},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class FileIntelStatus(str, Enum):
    READY = "ready"
    INDEXED = "indexed"
    UNSUPPORTED = "unsupported"
    CORRUPTED = "corrupted"
    ENCRYPTED = "encrypted"
    NEEDS_OCR = "needs_ocr"
    ERROR = "error"


class FileApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    INVALIDATED = "invalidated"


class FileRiskLevel(str, Enum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    CRITICAL = "critical"


class FileIntelligenceError(Exception):
    """Structured base error for Stage 11 File Intelligence."""

    def __init__(self, message: str, *, code: str = "file_intel_error", http_status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status


class FileSecurityError(FileIntelligenceError):
    def __init__(self, message: str, code: str = "file_security_refused") -> None:
        super().__init__(message, code=code, http_status=403)


class FileNotFoundIntelError(FileIntelligenceError):
    def __init__(self, message: str, code: str = "file_not_found") -> None:
        super().__init__(message, code=code, http_status=404)


class FileApprovalRequiredError(FileIntelligenceError):
    def __init__(self, message: str, *, approval_id: str, action_fingerprint: str) -> None:
        super().__init__(message, code="approval_required", http_status=409)
        self.approval_id = approval_id
        self.action_fingerprint = action_fingerprint


@dataclass
class DocumentChunk:
    chunk_id: str
    file_id: str
    chunk_index: int
    source_ref: str  # e.g. "page:2", "sheet:Sales!row:1-25", "slide:3", "lines:1-80"
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ExtractedDocument:
    file_id: str
    filename: str
    extension: str
    category: str  # pdf | docx | spreadsheet | presentation | text | structured | image | legacy | unknown
    status: FileIntelStatus
    raw_text: str
    sanitized_text: str
    chunks: list[DocumentChunk] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    pages: list[dict[str, Any]] = field(default_factory=list)
    sheets: list[dict[str, Any]] = field(default_factory=list)
    slides: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    formulas: list[dict[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    prompt_injection_detected: bool = False
    has_macros_or_scripts: bool = False
    needs_ocr: bool = False
    engine: str = "stdlib"
    error_message: str = ""

    def to_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "file_id": self.file_id,
            "filename": self.filename,
            "extension": self.extension,
            "category": self.category,
            "status": self.status.value,
            "sanitized_text": self.sanitized_text,
            "chunk_count": len(self.chunks),
            "chunks": [c.to_dict() for c in self.chunks],
            "metadata": self.metadata,
            "pages": self.pages,
            "sheets": self.sheets,
            "slides": self.slides,
            "tables": self.tables,
            "formulas": self.formulas,
            "warnings": self.warnings,
            "prompt_injection_detected": self.prompt_injection_detected,
            "has_macros_or_scripts": self.has_macros_or_scripts,
            "needs_ocr": self.needs_ocr,
            "engine": self.engine,
            "error_message": self.error_message,
        }
        if include_raw:
            data["raw_text"] = self.raw_text
        return data


@dataclass
class FileApprovalRecord:
    approval_id: str
    file_id: str | None
    operation: str  # overwrite | delete | edit_in_place
    target_name: str
    risk_level: FileRiskLevel
    reason: str
    action_fingerprint: str
    status: FileApprovalStatus = FileApprovalStatus.PENDING
    decision_note: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    resolved_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["risk_level"] = self.risk_level.value
        d["status"] = self.status.value
        return d
