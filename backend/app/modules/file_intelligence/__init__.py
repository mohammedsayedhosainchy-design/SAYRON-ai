"""Stage 11: File & Document Intelligence Engine."""

from app.modules.file_intelligence.parsers import detect_document_capabilities, parse_document
from app.modules.file_intelligence.service import FileIntelligenceService
from app.modules.file_intelligence.types import (
    DocumentChunk,
    ExtractedDocument,
    FileApprovalRecord,
    FileApprovalRequiredError,
    FileApprovalStatus,
    FileIntelStatus,
    FileIntelligenceError,
    FileNotFoundIntelError,
    FileRiskLevel,
    FileSecurityError,
)

__all__ = [
    "DocumentChunk",
    "ExtractedDocument",
    "FileApprovalRecord",
    "FileApprovalRequiredError",
    "FileApprovalStatus",
    "FileIntelStatus",
    "FileIntelligenceError",
    "FileIntelligenceService",
    "FileNotFoundIntelError",
    "FileRiskLevel",
    "FileSecurityError",
    "detect_document_capabilities",
    "parse_document",
]
