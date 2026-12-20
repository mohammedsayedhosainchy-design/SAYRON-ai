"""Stage 10: Browser Automation Engine — core domain types, enums, and exceptions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def compute_action_fingerprint(action_type: str, params: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 fingerprint for a browser action and its parameters."""
    normalized = json.dumps(
        {"action_type": action_type.strip().lower(), "params": params},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class BrowserStatus(str, Enum):
    IDLE = "idle"
    LAUNCHING = "launching"
    RUNNING = "running"
    NAVIGATING = "navigating"
    INSPECTING = "inspecting"
    EXTRACTING = "extracting"
    WAITING_APPROVAL = "waiting_approval"
    ERROR = "error"
    CLOSED = "closed"


class BrowserActionType(str, Enum):
    NAVIGATE = "navigate"
    CLICK = "click"
    TYPE_TEXT = "type_text"
    SCROLL = "scroll"
    FILL_FORM = "fill_form"
    DOWNLOAD = "download"
    SCREENSHOT = "screenshot"
    INSPECT_DOM = "inspect_dom"
    EXTRACT_CONTENT = "extract_content"
    OPEN_TAB = "open_tab"
    CLOSE_TAB = "close_tab"
    SWITCH_TAB = "switch_tab"
    GO_BACK = "go_back"
    GO_FORWARD = "go_forward"
    REFRESH = "refresh"


class BrowserTaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EMERGENCY_STOPPED = "emergency_stopped"


class BrowserRiskLevel(str, Enum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    CRITICAL = "critical"


class BrowserApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    INVALIDATED = "invalidated"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class BrowserAutomationError(Exception):
    """Base error for Stage 10 Browser Automation."""

    def __init__(self, message: str, *, code: str = "browser_error", http_status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status


class BrowserSecurityRefusedError(BrowserAutomationError):
    def __init__(self, message: str, code: str = "browser_security_refusal") -> None:
        super().__init__(message, code=code, http_status=403)


class BrowserApprovalRequiredError(BrowserAutomationError):
    def __init__(self, message: str, approval_id: str, code: str = "approval_required") -> None:
        super().__init__(message, code=code, http_status=409)
        self.approval_id = approval_id


class BrowserTimeoutError(BrowserAutomationError):
    def __init__(self, message: str, code: str = "browser_timeout") -> None:
        super().__init__(message, code=code, http_status=408)


class BrowserNavigationError(BrowserAutomationError):
    def __init__(self, message: str, code: str = "navigation_error") -> None:
        super().__init__(message, code=code, http_status=400)


class BrowserNotFoundError(BrowserAutomationError):
    def __init__(self, message: str, code: str = "browser_not_found") -> None:
        super().__init__(message, code=code, http_status=404)


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass
class BrowserTabInfo:
    tab_id: str
    url: str
    title: str
    is_active: bool = False
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tab_id": self.tab_id,
            "url": self.url,
            "title": self.title,
            "is_active": self.is_active,
            "created_at": self.created_at,
        }


@dataclass
class DOMElementInfo:
    selector: str
    tag_name: str
    text: str = ""
    attributes: dict[str, str] = field(default_factory=dict)
    is_visible: bool = True
    is_clickable: bool = False
    is_input: bool = False
    input_type: str = ""
    placeholder: str = ""
    aria_label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "selector": self.selector,
            "tag_name": self.tag_name,
            "text": self.text[:200],
            "attributes": self.attributes,
            "is_visible": self.is_visible,
            "is_clickable": self.is_clickable,
            "is_input": self.is_input,
            "input_type": self.input_type,
            "placeholder": self.placeholder,
            "aria_label": self.aria_label,
        }


@dataclass
class FormFieldInfo:
    name: str
    field_type: str
    label: str = ""
    value: str = ""
    is_required: bool = False
    options: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "field_type": self.field_type,
            "label": self.label,
            "value": self.value,
            "is_required": self.is_required,
            "options": self.options,
        }


@dataclass
class FormInfo:
    form_id: str
    action: str
    method: str
    fields: list[FormFieldInfo] = field(default_factory=list)
    has_submit_button: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "form_id": self.form_id,
            "action": self.action,
            "method": self.method,
            "fields": [f.to_dict() for f in self.fields],
            "has_submit_button": self.has_submit_button,
        }


@dataclass
class PageExtractionResult:
    url: str
    title: str
    text_content: str
    markdown: str
    headings: list[str] = field(default_factory=list)
    links: list[dict[str, str]] = field(default_factory=list)
    forms: list[FormInfo] = field(default_factory=list)
    meta_tags: dict[str, str] = field(default_factory=dict)
    sanitized_content: str = ""
    potential_injection_detected: bool = False
    injection_warnings: list[str] = field(default_factory=list)
    extracted_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "text_content": self.text_content[:4000],
            "markdown": self.markdown[:6000],
            "headings": self.headings[:20],
            "links": self.links[:50],
            "forms": [f.to_dict() for f in self.forms],
            "meta_tags": self.meta_tags,
            "sanitized_content": self.sanitized_content[:6000],
            "potential_injection_detected": self.potential_injection_detected,
            "injection_warnings": self.injection_warnings,
            "extracted_at": self.extracted_at,
        }


@dataclass
class BrowserActionResult:
    action_id: str
    action_type: str
    params: dict[str, Any]
    status: str  # "completed" | "failed" | "cancelled" | "awaiting_approval"
    verified: bool
    summary: str
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    error_message: str = ""
    duration_ms: float = 0.0
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "action_type": self.action_type,
            "params": self.params,
            "status": self.status,
            "verified": self.verified,
            "summary": self.summary,
            "data": self.data,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "duration_ms": self.duration_ms,
            "created_at": self.created_at,
        }


@dataclass
class BrowserApprovalRecord:
    approval_id: str
    task_id: str | None
    action_type: str
    summary: str
    risk_level: BrowserRiskLevel
    reason: str
    action_fingerprint: str
    params_preview: dict[str, Any]
    status: BrowserApprovalStatus = BrowserApprovalStatus.PENDING
    decision_note: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    resolved_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "task_id": self.task_id,
            "action_type": self.action_type,
            "summary": self.summary,
            "risk_level": self.risk_level.value,
            "reason": self.reason,
            "action_fingerprint": self.action_fingerprint,
            "params_preview": self.params_preview,
            "status": self.status.value,
            "decision_note": self.decision_note,
            "created_at": self.created_at,
            "resolved_at": self.resolved_at,
        }


@dataclass
class BrowserDownloadRecord:
    download_id: str
    filename: str
    url: str
    file_path: str
    size_bytes: int
    mime_type: str
    risk_level: BrowserRiskLevel
    approved: bool
    status: str  # "completed" | "blocked" | "pending_approval" | "failed"
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "download_id": self.download_id,
            "filename": self.filename,
            "url": self.url,
            "file_path": self.file_path,
            "size_bytes": self.size_bytes,
            "mime_type": self.mime_type,
            "risk_level": self.risk_level.value,
            "approved": self.approved,
            "status": self.status,
            "created_at": self.created_at,
        }


@dataclass
class BrowserTaskRecord:
    task_id: str
    instruction: str
    status: BrowserTaskStatus
    current_url: str
    current_step: str
    progress_pct: int
    results: list[dict[str, Any]] = field(default_factory=list)
    pending_approval: BrowserApprovalRecord | None = None
    error_message: str = ""
    privacy_session: bool = False
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "instruction": self.instruction,
            "status": self.status.value,
            "current_url": self.current_url,
            "current_step": self.current_step,
            "progress_pct": self.progress_pct,
            "results": self.results,
            "pending_approval": self.pending_approval.to_dict() if self.pending_approval else None,
            "error_message": self.error_message,
            "privacy_session": self.privacy_session,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class BrowserSessionInfo:
    session_id: str
    status: BrowserStatus
    headless: bool
    current_url: str
    current_title: str
    tabs: list[BrowserTabInfo] = field(default_factory=list)
    active_tab_id: str = ""
    driver_type: str = "mock"
    playwright_available: bool = False
    emergency_stopped: bool = False
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "status": self.status.value,
            "headless": self.headless,
            "current_url": self.current_url,
            "current_title": self.current_title,
            "tabs": [t.to_dict() for t in self.tabs],
            "active_tab_id": self.active_tab_id,
            "driver_type": self.driver_type,
            "playwright_available": self.playwright_available,
            "emergency_stopped": self.emergency_stopped,
            "created_at": self.created_at,
        }
