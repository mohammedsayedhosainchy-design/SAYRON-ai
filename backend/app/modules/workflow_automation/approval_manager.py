"""Stage 13: Action-fingerprint-bound human approval manager for workflows."""

from __future__ import annotations

import uuid
from typing import Any

from app.modules.workflow_automation.safety import sanitize_params, scrub_text
from app.modules.workflow_automation.types import (
    ApprovalStatus,
    RiskLevel,
    WorkflowApprovalRecord,
    WorkflowNotFoundError,
    WorkflowStep,
    WorkflowValidationError,
    utc_now_iso,
)


class WorkflowApprovalManager:
    """Creates, validates, resolves, and invalidates approval records bound to SHA-256 fingerprints."""

    def create_request(
        self,
        *,
        run_id: str,
        workflow_id: str,
        step: WorkflowStep,
        resolved_params: dict[str, Any],
        privacy_session: bool = False,
    ) -> WorkflowApprovalRecord:
        return WorkflowApprovalRecord(
            approval_id=f"wappr-{uuid.uuid4().hex[:12]}",
            run_id=run_id,
            workflow_id=workflow_id,
            step_id=step.step_id,
            node_type=step.node_type,
            summary=scrub_text(step.title or step.node_type, max_len=240),
            risk_level=step.risk_level if isinstance(step.risk_level, RiskLevel) else RiskLevel(str(step.risk_level)),
            reason=scrub_text(step.approval_reason or "Sensitive workflow action requires explicit user approval.", max_len=320),
            action_fingerprint=step.action_fingerprint,
            params_preview=sanitize_params(resolved_params),
            status=ApprovalStatus.PENDING,
            privacy_session=bool(privacy_session),
            created_at=utc_now_iso(),
        )

    def resolve(
        self,
        record: WorkflowApprovalRecord,
        *,
        approved: bool,
        decision_note: str = "",
    ) -> WorkflowApprovalRecord:
        if record.status != ApprovalStatus.PENDING:
            raise WorkflowValidationError(
                f"Approval '{record.approval_id}' is already {record.status.value} and cannot be resolved again."
            )
        record.status = ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED
        record.decision_note = scrub_text(decision_note, max_len=240)
        record.resolved_at = utc_now_iso()
        return record

    def is_approved_for_step(
        self,
        approvals: list[WorkflowApprovalRecord],
        *,
        workflow_id: str,
        step: WorkflowStep,
    ) -> bool:
        """Approval is valid ONLY when workflow_id, step_id, status==approved, and exact fingerprint match."""
        if not step.action_fingerprint:
            return False
        for rec in approvals:
            if (
                rec.workflow_id == workflow_id
                and rec.step_id == step.step_id
                and rec.status == ApprovalStatus.APPROVED
                and rec.action_fingerprint == step.action_fingerprint
            ):
                return True
        return False

    def invalidate_for_workflow(
        self,
        approvals: list[WorkflowApprovalRecord],
        workflow_id: str,
        *,
        reason: str = "Workflow definition modified.",
    ) -> list[WorkflowApprovalRecord]:
        changed: list[WorkflowApprovalRecord] = []
        now = utc_now_iso()
        for rec in approvals:
            if rec.workflow_id == workflow_id and rec.status in {ApprovalStatus.PENDING, ApprovalStatus.APPROVED}:
                rec.status = ApprovalStatus.INVALIDATED
                rec.decision_note = scrub_text(reason, max_len=240)
                rec.resolved_at = now
                changed.append(rec)
        return changed

    def invalidate_all_pending(
        self,
        approvals: list[WorkflowApprovalRecord],
        *,
        reason: str = "Emergency Stop activated.",
    ) -> list[WorkflowApprovalRecord]:
        changed: list[WorkflowApprovalRecord] = []
        now = utc_now_iso()
        for rec in approvals:
            if rec.status == ApprovalStatus.PENDING:
                rec.status = ApprovalStatus.INVALIDATED
                rec.decision_note = scrub_text(reason, max_len=240)
                rec.resolved_at = now
                changed.append(rec)
        return changed

    def find_or_raise(
        self,
        approvals: list[WorkflowApprovalRecord],
        approval_id: str,
    ) -> WorkflowApprovalRecord:
        for rec in approvals:
            if rec.approval_id == approval_id:
                return rec
        raise WorkflowNotFoundError(f"Workflow approval '{approval_id}' not found.")
