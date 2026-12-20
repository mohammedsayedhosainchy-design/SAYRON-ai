"""Stage 12: Advanced Media Studio — core domain types and exceptions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class MediaType(str, Enum):
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    UNKNOWN = "unknown"


class MediaJobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNAVAILABLE = "unavailable"


class MediaCapabilityStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    NOT_CONFIGURED = "not_configured"
    UNSUPPORTED = "unsupported"


class MediaStudioError(Exception):
    """Base structured error for Stage 12 Media Studio."""

    def __init__(self, message: str, *, code: str = "media_error", status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


class MediaSecurityError(MediaStudioError):
    def __init__(self, message: str, *, code: str = "media_security_error") -> None:
        super().__init__(message, code=code, status_code=403)


class MediaNotFoundError(MediaStudioError):
    def __init__(self, message: str, *, code: str = "media_not_found") -> None:
        super().__init__(message, code=code, status_code=404)


class MediaUnavailableError(MediaStudioError):
    def __init__(self, message: str, *, code: str = "media_unavailable") -> None:
        super().__init__(message, code=code, status_code=503)


class MediaCancelledError(MediaStudioError):
    def __init__(self, message: str = "Media job cancelled by user.") -> None:
        super().__init__(message, code="media_cancelled", status_code=499)


@dataclass
class MediaAsset:
    asset_id: str
    filename: str
    media_type: MediaType
    mime_type: str
    size_bytes: int
    extension: str
    metadata: dict[str, Any] = field(default_factory=dict)
    privacy_session: bool = False
    project_id: str | None = None
    focus_category: str | None = None
    ephemeral_raw_audio: bool = False
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "filename": self.filename,
            "media_type": self.media_type.value,
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
            "extension": self.extension,
            "metadata": self.metadata,
            "privacy_session": self.privacy_session,
            "project_id": self.project_id,
            "focus_category": self.focus_category,
            "ephemeral_raw_audio": self.ephemeral_raw_audio,
            "created_at": self.created_at,
        }


@dataclass
class MediaJob:
    job_id: str
    operation: str
    media_type: MediaType
    status: MediaJobStatus = MediaJobStatus.QUEUED
    asset_id: str | None = None
    progress_pct: int = 0
    engine: str = ""
    result: dict[str, Any] = field(default_factory=dict)
    output_ids: list[str] = field(default_factory=list)
    error_message: str = ""
    privacy_session: bool = False
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "operation": self.operation,
            "media_type": self.media_type.value,
            "status": self.status.value,
            "asset_id": self.asset_id,
            "progress_pct": self.progress_pct,
            "engine": self.engine,
            "result": self.result,
            "output_ids": list(self.output_ids),
            "error_message": self.error_message,
            "privacy_session": self.privacy_session,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class MediaOutput:
    output_id: str
    job_id: str
    filename: str
    media_type: MediaType
    mime_type: str
    size_bytes: int
    privacy_session: bool = False
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_id": self.output_id,
            "job_id": self.job_id,
            "filename": self.filename,
            "media_type": self.media_type.value,
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
            "privacy_session": self.privacy_session,
            "created_at": self.created_at,
        }


@dataclass
class MediaProviderInfo:
    provider_id: str
    name: str
    capabilities: list[str]
    tier: str  # "free-local" | "free-tier" | "optional-paid"
    status: MediaCapabilityStatus
    configured: bool
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "name": self.name,
            "capabilities": list(self.capabilities),
            "tier": self.tier,
            "status": self.status.value,
            "configured": self.configured,
            "note": self.note,
        }
