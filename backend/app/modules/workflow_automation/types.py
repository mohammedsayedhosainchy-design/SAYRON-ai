"""Stage 13: Advanced Workflow Automation Engine — domain types, enums, and exceptions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class WorkflowStatus(str, Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"
    ARCHIVED = "archived"


class RunStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EMERGENCY_STOPPED = "emergency_stopped"


class StepRunStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"
    UNAVAILABLE = "unavailable"


class NodeCategory(str, Enum):
    AI_REASONING = "ai_reasoning"
    FILE_DOCUMENT = "file_document"
    BROWSER = "browser"
    MEDIA = "media"
    COMPUTER_OPS = "computer_ops"
    COMMUNICATION = "communication"
    CONTROL_FLOW = "control_flow"
    MEMORY_VOICE = "memory_voice"


class TriggerType(str, Enum):
    MANUAL = "manual"
    SCHEDULED = "scheduled"
    ONE_TIME = "one_time"
    RECURRING = "recurring"
    FILE_CHANGE = "file_change"
    WORKFLOW_COMPLETE = "workflow_complete"
    WEBHOOK = "webhook"
    MODULE_EVENT = "module_event"


class RiskLevel(str, Enum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    CRITICAL = "critical"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    INVALIDATED = "invalidated"


class WorkflowError(Exception):
    """Base structured error for Stage 13 Workflow Automation."""

    def __init__(self, message: str, *, code: str = "workflow_error", status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


class WorkflowValidationError(WorkflowError):
    def __init__(self, message: str, *, errors: list[str] | None = None) -> None:
        super().__init__(message, code="workflow_validation_error", status_code=400)
        self.errors = errors or [message]


class WorkflowNotFoundError(WorkflowError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="workflow_not_found", status_code=404)


class WorkflowSecurityError(WorkflowError):
    def __init__(self, message: str, *, code: str = "workflow_security_error") -> None:
        super().__init__(message, code=code, status_code=403)


class WorkflowApprovalRequiredError(WorkflowError):
    def __init__(self, message: str, *, approval_id: str, action_fingerprint: str) -> None:
        super().__init__(message, code="approval_required", status_code=409)
        self.approval_id = approval_id
        self.action_fingerprint = action_fingerprint


class WorkflowEmergencyStopError(WorkflowError):
    def __init__(self, message: str = "Emergency Stop is active. Reset before running workflows.") -> None:
        super().__init__(message, code="emergency_stop_active", status_code=423)


class WorkflowCancelledError(WorkflowError):
    def __init__(self, message: str = "Workflow execution cancelled by user.") -> None:
        super().__init__(message, code="workflow_cancelled", status_code=499)


class WorkflowTimeoutError(WorkflowError):
    def __init__(self, message: str = "Workflow step timed out.") -> None:
        super().__init__(message, code="workflow_timeout", status_code=504)


def compute_action_fingerprint(
    *,
    workflow_id: str,
    step_id: str,
    node_type: str,
    params: dict[str, Any],
    risk_level: str,
) -> str:
    """Deterministic SHA-256 fingerprint binding approval to an exact workflow step action."""
    canonical = json.dumps(
        {
            "workflow_id": workflow_id,
            "step_id": step_id,
            "node_type": node_type.strip().lower(),
            "params": params,
            "risk_level": risk_level,
        },
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class NodeDefinition:
    node_type: str
    category: NodeCategory
    label: str
    description: str
    risk_level: RiskLevel = RiskLevel.LOW
    requires_approval: bool = False
    approval_reason: str = ""
    safe_parallel: bool = False
    required_params: list[str] = field(default_factory=list)
    integration_stage: int | None = None
    available_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_type": self.node_type,
            "category": self.category.value,
            "label": self.label,
            "description": self.description,
            "risk_level": self.risk_level.value,
            "requires_approval": self.requires_approval,
            "approval_reason": self.approval_reason,
            "safe_parallel": self.safe_parallel,
            "required_params": list(self.required_params),
            "integration_stage": self.integration_stage,
            "available_note": self.available_note,
        }


@dataclass
class WorkflowStep:
    step_id: str
    node_type: str
    title: str
    params: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    output_key: str = ""
    input_mapping: dict[str, str] = field(default_factory=dict)
    condition: dict[str, Any] | None = None  # For IF/ELSE branching
    true_branch: list[str] = field(default_factory=list)
    false_branch: list[str] = field(default_factory=list)
    max_iterations: int = 1  # Hard-capped for loop nodes
    max_retries: int = 1
    timeout_seconds: float = 30.0
    parallel_group: str | None = None
    risk_level: RiskLevel = RiskLevel.LOW
    requires_approval: bool = False
    approval_reason: str = ""
    action_fingerprint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "node_type": self.node_type,
            "title": self.title,
            "params": self.params,
            "depends_on": list(self.depends_on),
            "output_key": self.output_key,
            "input_mapping": dict(self.input_mapping),
            "condition": self.condition,
            "true_branch": list(self.true_branch),
            "false_branch": list(self.false_branch),
            "max_iterations": self.max_iterations,
            "max_retries": self.max_retries,
            "timeout_seconds": self.timeout_seconds,
            "parallel_group": self.parallel_group,
            "risk_level": self.risk_level.value if isinstance(self.risk_level, RiskLevel) else str(self.risk_level),
            "requires_approval": self.requires_approval,
            "approval_reason": self.approval_reason,
            "action_fingerprint": self.action_fingerprint,
        }


@dataclass
class WorkflowDefinition:
    workflow_id: str
    name: str
    description: str = ""
    version: int = 1
    status: WorkflowStatus = WorkflowStatus.DRAFT
    steps: list[WorkflowStep] = field(default_factory=list)
    variables: dict[str, Any] = field(default_factory=dict)
    max_parallel: int = 3
    project_id: str | None = None
    focus_category: str | None = None
    fresh_start: bool = False
    privacy_session: bool = False
    source: str = "structured"  # "structured" | "natural_language" | "template" | "duplicate"
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "status": self.status.value if isinstance(self.status, WorkflowStatus) else str(self.status),
            "steps": [s.to_dict() for s in self.steps],
            "variables": dict(self.variables),
            "max_parallel": self.max_parallel,
            "project_id": self.project_id,
            "focus_category": self.focus_category,
            "fresh_start": self.fresh_start,
            "privacy_session": self.privacy_session,
            "source": self.source,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class WorkflowTrigger:
    trigger_id: str
    workflow_id: str
    trigger_type: TriggerType
    enabled: bool = True
    config: dict[str, Any] = field(default_factory=dict)
    last_fired_at: str | None = None
    next_run_at: str | None = None
    privacy_session: bool = False
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger_id": self.trigger_id,
            "workflow_id": self.workflow_id,
            "trigger_type": self.trigger_type.value if isinstance(self.trigger_type, TriggerType) else str(self.trigger_type),
            "enabled": self.enabled,
            "config": dict(self.config),
            "last_fired_at": self.last_fired_at,
            "next_run_at": self.next_run_at,
            "background_note": (
                "Foreground-only: triggers execute while SAYRON and the local backend are running."
                if self.trigger_type != TriggerType.MANUAL
                else "Runs on demand when triggered manually."
            ),
            "privacy_session": self.privacy_session,
            "created_at": self.created_at,
        }


@dataclass
class StepRunRecord:
    step_id: str
    node_type: str
    title: str
    status: StepRunStatus = StepRunStatus.PENDING
    attempt: int = 1
    output: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    verified: bool = False
    error_code: str = ""
    error_message: str = ""
    duration_ms: float = 0.0
    started_at: str | None = None
    completed_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value if isinstance(self.status, StepRunStatus) else str(self.status)
        d["duration_ms"] = round(self.duration_ms, 2)
        return d


@dataclass
class WorkflowRun:
    run_id: str
    workflow_id: str
    workflow_name: str
    workflow_version: int
    status: RunStatus = RunStatus.QUEUED
    trigger_type: str = "manual"
    progress_pct: int = 0
    current_step_id: str | None = None
    variables: dict[str, Any] = field(default_factory=dict)
    step_results: list[StepRunRecord] = field(default_factory=list)
    logs: list[dict[str, Any]] = field(default_factory=list)
    error_message: str = ""
    project_id: str | None = None
    focus_category: str | None = None
    fresh_start: bool = False
    privacy_session: bool = False
    started_at: str = field(default_factory=utc_now_iso)
    completed_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "workflow_id": self.workflow_id,
            "workflow_name": self.workflow_name,
            "workflow_version": self.workflow_version,
            "status": self.status.value if isinstance(self.status, RunStatus) else str(self.status),
            "trigger_type": self.trigger_type,
            "progress_pct": self.progress_pct,
            "current_step_id": self.current_step_id,
            "variables": dict(self.variables),
            "step_results": [s.to_dict() for s in self.step_results],
            "logs": list(self.logs),
            "error_message": self.error_message,
            "project_id": self.project_id,
            "focus_category": self.focus_category,
            "fresh_start": self.fresh_start,
            "privacy_session": self.privacy_session,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }


@dataclass
class WorkflowApprovalRecord:
    approval_id: str
    run_id: str
    workflow_id: str
    step_id: str
    node_type: str
    summary: str
    risk_level: RiskLevel
    reason: str
    action_fingerprint: str
    params_preview: dict[str, Any] = field(default_factory=dict)
    status: ApprovalStatus = ApprovalStatus.PENDING
    decision_note: str = ""
    privacy_session: bool = False
    created_at: str = field(default_factory=utc_now_iso)
    resolved_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "run_id": self.run_id,
            "workflow_id": self.workflow_id,
            "step_id": self.step_id,
            "node_type": self.node_type,
            "summary": self.summary,
            "risk_level": self.risk_level.value if isinstance(self.risk_level, RiskLevel) else str(self.risk_level),
            "reason": self.reason,
            "action_fingerprint": self.action_fingerprint,
            "params_preview": self.params_preview,
            "status": self.status.value if isinstance(self.status, ApprovalStatus) else str(self.status),
            "decision_note": self.decision_note,
            "privacy_session": self.privacy_session,
            "created_at": self.created_at,
            "resolved_at": self.resolved_at,
        }


@dataclass
class WorkflowTemplate:
    template_id: str
    name: str
    description: str
    category: str
    steps: list[dict[str, Any]]
    variables: dict[str, Any] = field(default_factory=dict)
    suggested_trigger: str = "manual"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
