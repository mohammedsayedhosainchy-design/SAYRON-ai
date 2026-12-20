"""Types, enums, schemas, and structured exceptions for Stage 8 Computer Operator Engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PermissionKey(str, Enum):
    OBSERVE_SCREEN = "observe_screen"
    MOUSE_CONTROL = "mouse_control"
    KEYBOARD_CONTROL = "keyboard_control"
    APPLICATION_LAUNCH = "application_launch"
    BROWSER_AUTOMATION = "browser_automation"
    FILE_ACCESS = "file_access"


PERMISSION_LABELS: dict[PermissionKey, str] = {
    PermissionKey.OBSERVE_SCREEN: "Observe Screen",
    PermissionKey.MOUSE_CONTROL: "Mouse Control",
    PermissionKey.KEYBOARD_CONTROL: "Keyboard Control",
    PermissionKey.APPLICATION_LAUNCH: "Application Launch",
    PermissionKey.BROWSER_AUTOMATION: "Browser Automation",
    PermissionKey.FILE_ACCESS: "File Access",
}


class ActionType(str, Enum):
    # Application control
    LIST_APPS = "list_apps"
    LAUNCH_APP = "launch_app"
    SWITCH_WINDOW = "switch_window"
    LIST_WINDOWS = "list_windows"
    CLOSE_APP = "close_app"
    # Screen understanding
    CAPTURE_SCREEN = "capture_screen"
    ANALYZE_SCREEN = "analyze_screen"
    # Mouse control
    MOUSE_MOVE = "mouse_move"
    MOUSE_CLICK = "mouse_click"
    MOUSE_DOUBLE_CLICK = "mouse_double_click"
    MOUSE_RIGHT_CLICK = "mouse_right_click"
    MOUSE_SCROLL = "mouse_scroll"
    MOUSE_DRAG = "mouse_drag"
    # Keyboard control
    KEYBOARD_TYPE = "keyboard_type"
    KEYBOARD_SHORTCUT = "keyboard_shortcut"
    KEYBOARD_KEY = "keyboard_key"
    # Browser control (Chrome & Edge)
    BROWSER_OPEN = "browser_open"
    BROWSER_NAVIGATE = "browser_navigate"
    BROWSER_CLICK = "browser_click"
    BROWSER_FILL = "browser_fill"
    BROWSER_READ = "browser_read"
    BROWSER_TABS = "browser_tabs"
    BROWSER_DOWNLOAD = "browser_download"
    # File management
    FILE_SEARCH = "file_search"
    FILE_OPEN = "file_open"
    FILE_CREATE_FOLDER = "file_create_folder"
    FILE_COPY = "file_copy"
    FILE_MOVE = "file_move"
    FILE_RENAME = "file_rename"
    FILE_READ = "file_read"
    FILE_DELETE = "file_delete"


ACTION_PERMISSION_MAP: dict[ActionType, PermissionKey] = {
    ActionType.LIST_APPS: PermissionKey.APPLICATION_LAUNCH,
    ActionType.LAUNCH_APP: PermissionKey.APPLICATION_LAUNCH,
    ActionType.SWITCH_WINDOW: PermissionKey.APPLICATION_LAUNCH,
    ActionType.LIST_WINDOWS: PermissionKey.APPLICATION_LAUNCH,
    ActionType.CLOSE_APP: PermissionKey.APPLICATION_LAUNCH,
    ActionType.CAPTURE_SCREEN: PermissionKey.OBSERVE_SCREEN,
    ActionType.ANALYZE_SCREEN: PermissionKey.OBSERVE_SCREEN,
    ActionType.MOUSE_MOVE: PermissionKey.MOUSE_CONTROL,
    ActionType.MOUSE_CLICK: PermissionKey.MOUSE_CONTROL,
    ActionType.MOUSE_DOUBLE_CLICK: PermissionKey.MOUSE_CONTROL,
    ActionType.MOUSE_RIGHT_CLICK: PermissionKey.MOUSE_CONTROL,
    ActionType.MOUSE_SCROLL: PermissionKey.MOUSE_CONTROL,
    ActionType.MOUSE_DRAG: PermissionKey.MOUSE_CONTROL,
    ActionType.KEYBOARD_TYPE: PermissionKey.KEYBOARD_CONTROL,
    ActionType.KEYBOARD_SHORTCUT: PermissionKey.KEYBOARD_CONTROL,
    ActionType.KEYBOARD_KEY: PermissionKey.KEYBOARD_CONTROL,
    ActionType.BROWSER_OPEN: PermissionKey.BROWSER_AUTOMATION,
    ActionType.BROWSER_NAVIGATE: PermissionKey.BROWSER_AUTOMATION,
    ActionType.BROWSER_CLICK: PermissionKey.BROWSER_AUTOMATION,
    ActionType.BROWSER_FILL: PermissionKey.BROWSER_AUTOMATION,
    ActionType.BROWSER_READ: PermissionKey.BROWSER_AUTOMATION,
    ActionType.BROWSER_TABS: PermissionKey.BROWSER_AUTOMATION,
    ActionType.BROWSER_DOWNLOAD: PermissionKey.BROWSER_AUTOMATION,
    ActionType.FILE_SEARCH: PermissionKey.FILE_ACCESS,
    ActionType.FILE_OPEN: PermissionKey.FILE_ACCESS,
    ActionType.FILE_CREATE_FOLDER: PermissionKey.FILE_ACCESS,
    ActionType.FILE_COPY: PermissionKey.FILE_ACCESS,
    ActionType.FILE_MOVE: PermissionKey.FILE_ACCESS,
    ActionType.FILE_RENAME: PermissionKey.FILE_ACCESS,
    ActionType.FILE_READ: PermissionKey.FILE_ACCESS,
    ActionType.FILE_DELETE: PermissionKey.FILE_ACCESS,
}


class OperatorState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTED = "connected"
    ACTIVE = "active"
    EMERGENCY_STOPPED = "emergency_stopped"


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RiskLevel(str, Enum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    CRITICAL = "critical"


# --- Structured Exceptions ---


class OperatorError(Exception):
    code: str = "operator_error"
    http_status: int = 400

    def __init__(self, message: str, *, code: str | None = None, http_status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if http_status is not None:
            self.http_status = http_status


class PermissionDeniedError(OperatorError):
    code = "permission_denied"
    http_status = 403


class ConfirmationRequiredError(OperatorError):
    code = "confirmation_required"
    http_status = 409

    def __init__(self, message: str, *, approval: ApprovalRequest) -> None:
        super().__init__(message)
        self.approval = approval


class EmergencyStopActiveError(OperatorError):
    code = "emergency_stop_active"
    http_status = 423


class ValidationError(OperatorError):
    code = "validation_error"
    http_status = 400


class UnsupportedPlatformError(OperatorError):
    code = "unsupported_platform"
    http_status = 501


class VisionModelUnavailableError(OperatorError):
    code = "vision_model_unavailable"
    http_status = 503


# --- Domain Dataclasses ---


@dataclass(frozen=True)
class ScreenSize:
    width: int
    height: int

    def contains(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def to_dict(self) -> dict[str, int]:
        return {"width": self.width, "height": self.height}


@dataclass(frozen=True)
class WindowInfo:
    window_id: str
    title: str
    app_name: str
    process_id: int | None = None
    is_active: bool = False
    may_have_unsaved_work: bool = False
    bounds: dict[str, int] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "title": self.title,
            "app_name": self.app_name,
            "process_id": self.process_id,
            "is_active": self.is_active,
            "may_have_unsaved_work": self.may_have_unsaved_work,
            "bounds": self.bounds,
        }


@dataclass(frozen=True)
class AppInfo:
    app_id: str
    name: str
    executable_path: str
    source: str = "discovered"  # "start_menu" | "registry" | "path" | "browser"

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "name": self.name,
            "executable_path": self.executable_path,
            "source": self.source,
        }


@dataclass(frozen=True)
class ScreenElement:
    role: str
    label: str
    bounds: dict[str, int] | None = None
    confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "label": self.label,
            "bounds": self.bounds,
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class ScreenSnapshot:
    snapshot_id: str
    captured_at: str
    width: int
    height: int
    mime_type: str = "image/png"
    image_bytes: bytes = b""
    active_window: str = ""
    visible_windows: tuple[str, ...] = ()
    elements: tuple[ScreenElement, ...] = ()
    analysis_summary: str = ""
    analyzed_by: str = ""

    def to_dict(self, *, include_image_size: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "snapshot_id": self.snapshot_id,
            "captured_at": self.captured_at,
            "width": self.width,
            "height": self.height,
            "mime_type": self.mime_type,
            "active_window": self.active_window,
            "visible_windows": list(self.visible_windows),
            "elements": [el.to_dict() for el in self.elements],
            "analysis_summary": self.analysis_summary,
            "analyzed_by": self.analyzed_by,
        }
        if include_image_size:
            payload["byte_size"] = len(self.image_bytes)
        return payload


@dataclass(frozen=True)
class OperatorCapabilities:
    platform: str
    is_windows: bool
    screen_capture_available: bool
    gui_input_available: bool
    window_control_available: bool
    app_discovery_available: bool
    browser_automation_available: bool
    supported_browsers: tuple[str, ...] = ()
    missing_dependencies: tuple[str, ...] = ()
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "is_windows": self.is_windows,
            "screen_capture_available": self.screen_capture_available,
            "gui_input_available": self.gui_input_available,
            "window_control_available": self.window_control_available,
            "app_discovery_available": self.app_discovery_available,
            "browser_automation_available": self.browser_automation_available,
            "supported_browsers": list(self.supported_browsers),
            "missing_dependencies": list(self.missing_dependencies),
            "notes": self.notes,
        }


@dataclass(frozen=True)
class PlannedAction:
    action_id: str
    action_type: ActionType
    params: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    verify_after: bool = False
    expected_window_title: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "action_type": self.action_type.value,
            "params": self.params,
            "description": self.description,
            "verify_after": self.verify_after,
            "expected_window_title": self.expected_window_title,
        }


@dataclass(frozen=True)
class ActionResult:
    action_id: str
    action_type: ActionType
    ok: bool
    message: str
    data: dict[str, Any] = field(default_factory=dict)
    verified: bool | None = None
    verification_note: str = ""
    error_code: str = ""
    executed_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "action_type": self.action_type.value,
            "ok": self.ok,
            "message": self.message,
            "data": self.data,
            "verified": self.verified,
            "verification_note": self.verification_note,
            "error_code": self.error_code,
            "executed_at": self.executed_at,
        }


@dataclass
class ApprovalRequest:
    approval_id: str
    action_type: ActionType
    summary: str
    risk_level: RiskLevel
    reason: str
    params_preview: dict[str, Any] = field(default_factory=dict)
    task_id: str | None = None
    status: str = "pending"  # "pending" | "approved" | "denied"
    created_at: str = field(default_factory=utc_now_iso)
    resolved_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "action_type": self.action_type.value,
            "summary": self.summary,
            "risk_level": self.risk_level.value,
            "reason": self.reason,
            "params_preview": self.params_preview,
            "task_id": self.task_id,
            "status": self.status,
            "created_at": self.created_at,
            "resolved_at": self.resolved_at,
        }


@dataclass
class OperatorTask:
    task_id: str
    instruction: str
    status: TaskStatus
    privacy_session: bool = False
    plan: list[PlannedAction] = field(default_factory=list)
    completed_actions: list[ActionResult] = field(default_factory=list)
    incomplete_actions: list[PlannedAction] = field(default_factory=list)
    pending_approval_id: str | None = None
    error_message: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "instruction": self.instruction,
            "status": self.status.value,
            "privacy_session": self.privacy_session,
            "plan": [p.to_dict() for p in self.plan],
            "completed_actions": [r.to_dict() for r in self.completed_actions],
            "incomplete_actions": [a.to_dict() for a in self.incomplete_actions],
            "pending_approval_id": self.pending_approval_id,
            "error_message": self.error_message,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class ActivityRecord:
    record_id: str
    event_type: str  # "task_started" | "app_opened" | "action_executed" | "error" | "user_approval" | "task_completed" | "emergency_stop"
    severity: str  # "info" | "warning" | "error"
    message: str
    action_type: str = ""
    task_id: str = ""
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "event_type": self.event_type,
            "severity": self.severity,
            "message": self.message,
            "action_type": self.action_type,
            "task_id": self.task_id,
            "created_at": self.created_at,
        }
