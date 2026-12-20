"""Stage 9: Autonomous Agent Mode — core domain types and exceptions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentTaskStatus(str, Enum):
    DRAFT = "draft"
    PLANNING = "planning"
    PLAN_PREVIEW = "plan_preview"
    APPROVED = "approved"
    RUNNING = "running"
    PAUSED = "paused"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EMERGENCY_STOPPED = "emergency_stopped"


class AgentStepStatus(str, Enum):
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class RiskLevel(str, Enum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    CRITICAL = "critical"


class StepCapability(str, Enum):
    REASONING = "reasoning"
    MEMORY = "memory"
    COMPUTER_OPERATOR = "computer_operator"
    VOICE_ASSISTANT = "voice_assistant"
    VERIFICATION = "verification"
    EXTERNAL_ACTION = "external_action"
    SYSTEM_CHANGE = "system_change"
    SHELL_COMMAND = "shell_command"
    BROWSER = "browser"
    FILE_INTELLIGENCE = "file_intelligence"
    MEDIA_STUDIO = "media_studio"


class TaskPriority(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class ComplexityLevel(str, Enum):
    SIMPLE = "simple"
    MODERATE = "moderate"
    COMPLEX = "complex"


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    INVALIDATED = "invalidated"


class AutonomousAgentError(Exception):
    """Base structured error for Stage 9 Autonomous Agent Mode."""

    def __init__(self, message: str, *, code: str = "agent_error", http_status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status


class AgentValidationError(AutonomousAgentError):
    def __init__(self, message: str, code: str = "validation_error") -> None:
        super().__init__(message, code=code, http_status=400)


class AgentNotFoundError(AutonomousAgentError):
    def __init__(self, message: str, code: str = "not_found") -> None:
        super().__init__(message, code=code, http_status=404)


class AgentSecurityRefusedError(AutonomousAgentError):
    def __init__(self, message: str, code: str = "security_refused") -> None:
        super().__init__(message, code=code, http_status=403)


class AgentPermissionError(AutonomousAgentError):
    def __init__(self, message: str, code: str = "permission_denied") -> None:
        super().__init__(message, code=code, http_status=403)


class AgentApprovalRequiredError(AutonomousAgentError):
    def __init__(self, message: str, *, approval: dict[str, Any], code: str = "approval_required") -> None:
        super().__init__(message, code=code, http_status=409)
        self.approval = approval


class AgentEmergencyStopError(AutonomousAgentError):
    def __init__(self, message: str = "Emergency Stop is active. Reset before running agent tasks.") -> None:
        super().__init__(message, code="emergency_stop_active", http_status=423)


class AgentConflictError(AutonomousAgentError):
    def __init__(self, message: str, code: str = "state_conflict") -> None:
        super().__init__(message, code=code, http_status=409)


class AgentDependencyError(AutonomousAgentError):
    def __init__(self, message: str, code: str = "dependency_error") -> None:
        super().__init__(message, code=code, http_status=400)


def compute_action_fingerprint(
    *,
    step_id: str,
    capability: str,
    action_type: str,
    params: dict[str, Any],
    description: str,
    risk_level: str,
) -> str:
    """Bind approvals to the exact proposed action via deterministic SHA-256 fingerprint."""
    canonical = json.dumps(
        {
            "step_id": step_id,
            "capability": capability,
            "action_type": action_type,
            "params": params,
            "description": description.strip(),
            "risk_level": risk_level,
        },
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class AgentStep:
    step_id: str
    order_index: int
    title: str
    description: str
    capability: StepCapability
    action_type: str
    params: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    risk_level: RiskLevel = RiskLevel.LOW
    requires_approval: bool = False
    approval_reason: str = ""
    safe_parallel: bool = False
    verification_rule: str = ""
    max_retries: int = 1
    retry_count: int = 0
    status: AgentStepStatus = AgentStepStatus.PENDING
    action_fingerprint: str = ""
    approved_fingerprint: str = ""
    result_summary: str = ""
    verification_passed: bool | None = None
    verification_note: str = ""
    error_message: str = ""
    started_at: str | None = None
    completed_at: str | None = None

    def refresh_fingerprint(self) -> str:
        fp = compute_action_fingerprint(
            step_id=self.step_id,
            capability=self.capability.value if isinstance(self.capability, StepCapability) else str(self.capability),
            action_type=self.action_type,
            params=self.params,
            description=f"{self.title}|{self.description}",
            risk_level=self.risk_level.value if isinstance(self.risk_level, RiskLevel) else str(self.risk_level),
        )
        self.action_fingerprint = fp
        return fp

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "order_index": self.order_index,
            "title": self.title,
            "description": self.description,
            "capability": self.capability.value if isinstance(self.capability, StepCapability) else str(self.capability),
            "action_type": self.action_type,
            "params": self.params,
            "depends_on": list(self.depends_on),
            "risk_level": self.risk_level.value if isinstance(self.risk_level, RiskLevel) else str(self.risk_level),
            "requires_approval": self.requires_approval,
            "approval_reason": self.approval_reason,
            "safe_parallel": self.safe_parallel,
            "verification_rule": self.verification_rule,
            "max_retries": self.max_retries,
            "retry_count": self.retry_count,
            "status": self.status.value if isinstance(self.status, AgentStepStatus) else str(self.status),
            "action_fingerprint": self.action_fingerprint,
            "approved_fingerprint": self.approved_fingerprint,
            "result_summary": self.result_summary,
            "verification_passed": self.verification_passed,
            "verification_note": self.verification_note,
            "error_message": self.error_message,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }


@dataclass
class ExecutionPlan:
    plan_id: str
    task_id: str
    revision: int
    summary: str
    goal_interpretation: str
    complexity: ComplexityLevel
    priority: TaskPriority
    planner_source: str  # "core_brain" | "deterministic_fallback" | "user_edited" | "replan"
    required_capabilities: list[str] = field(default_factory=list)
    steps: list[AgentStep] = field(default_factory=list)
    parent_plan_id: str | None = None
    replan_reason: str = ""
    status: str = "preview"  # "preview" | "approved" | "rejected" | "superseded"
    created_at: str = field(default_factory=utc_now_iso)
    approved_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "task_id": self.task_id,
            "revision": self.revision,
            "summary": self.summary,
            "goal_interpretation": self.goal_interpretation,
            "complexity": self.complexity.value if isinstance(self.complexity, ComplexityLevel) else str(self.complexity),
            "priority": self.priority.value if isinstance(self.priority, TaskPriority) else str(self.priority),
            "planner_source": self.planner_source,
            "required_capabilities": list(self.required_capabilities),
            "steps": [s.to_dict() for s in self.steps],
            "parent_plan_id": self.parent_plan_id,
            "replan_reason": self.replan_reason,
            "status": self.status,
            "created_at": self.created_at,
            "approved_at": self.approved_at,
        }


@dataclass
class AgentApprovalRecord:
    approval_id: str
    task_id: str
    plan_id: str
    step_id: str | None
    scope: str  # "plan" | "step"
    action_type: str
    summary: str
    risk_level: RiskLevel
    reason: str
    action_fingerprint: str
    params_preview: dict[str, Any] = field(default_factory=dict)
    status: ApprovalStatus = ApprovalStatus.PENDING
    decision_note: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    resolved_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "task_id": self.task_id,
            "plan_id": self.plan_id,
            "step_id": self.step_id,
            "scope": self.scope,
            "action_type": self.action_type,
            "summary": self.summary,
            "risk_level": self.risk_level.value if isinstance(self.risk_level, RiskLevel) else str(self.risk_level),
            "reason": self.reason,
            "action_fingerprint": self.action_fingerprint,
            "params_preview": self.params_preview,
            "status": self.status.value if isinstance(self.status, ApprovalStatus) else str(self.status),
            "decision_note": self.decision_note,
            "created_at": self.created_at,
            "resolved_at": self.resolved_at,
        }


@dataclass
class StepExecutionResult:
    result_id: str
    task_id: str
    plan_id: str
    step_id: str
    attempt: int
    status: str  # "completed" | "failed" | "skipped" | "cancelled"
    verified: bool
    verification_note: str
    output_summary: str
    output_data: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    error_message: str = ""
    duration_ms: float = 0.0
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "result_id": self.result_id,
            "task_id": self.task_id,
            "plan_id": self.plan_id,
            "step_id": self.step_id,
            "attempt": self.attempt,
            "status": self.status,
            "verified": self.verified,
            "verification_note": self.verification_note,
            "output_summary": self.output_summary,
            "output_data": self.output_data,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "duration_ms": round(self.duration_ms, 2),
            "created_at": self.created_at,
        }


@dataclass
class AgentTask:
    task_id: str
    goal: str
    status: AgentTaskStatus = AgentTaskStatus.DRAFT
    priority: TaskPriority = TaskPriority.NORMAL
    complexity: ComplexityLevel = ComplexityLevel.SIMPLE
    project_id: str | None = None
    focus_category: str | None = None
    fresh_start: bool = False
    privacy_session: bool = False
    allow_parallel: bool = True
    allow_replan: bool = True
    notify_voice: bool = False
    allow_paid_once: bool = False
    current_plan_id: str | None = None
    current_step_id: str | None = None
    progress_pct: int = 0
    error_message: str = ""
    replan_count: int = 0
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "goal": self.goal,
            "status": self.status.value if isinstance(self.status, AgentTaskStatus) else str(self.status),
            "priority": self.priority.value if isinstance(self.priority, TaskPriority) else str(self.priority),
            "complexity": self.complexity.value if isinstance(self.complexity, ComplexityLevel) else str(self.complexity),
            "project_id": self.project_id,
            "focus_category": self.focus_category,
            "fresh_start": self.fresh_start,
            "privacy_session": self.privacy_session,
            "allow_parallel": self.allow_parallel,
            "allow_replan": self.allow_replan,
            "notify_voice": self.notify_voice,
            "allow_paid_once": self.allow_paid_once,
            "current_plan_id": self.current_plan_id,
            "current_step_id": self.current_step_id,
            "progress_pct": self.progress_pct,
            "error_message": self.error_message,
            "replan_count": self.replan_count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
