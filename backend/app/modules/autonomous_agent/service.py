"""Stage 9: AutonomousAgentService — persistence, Privacy Session isolation, approvals, and lifecycle orchestration."""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any

from app.db.database import Database
from app.modules.autonomous_agent.executor import AgentExecutionEngine
from app.modules.autonomous_agent.planner import AgentPlanningEngine, group_execution_waves
from app.modules.autonomous_agent.safety import (
    contains_any_secret,
    ensure_not_forbidden,
    sanitize_params,
    scrub_text,
)
from app.modules.autonomous_agent.types import (
    AgentApprovalRecord,
    AgentConflictError,
    AgentEmergencyStopError,
    AgentNotFoundError,
    AgentStep,
    AgentStepStatus,
    AgentTask,
    AgentTaskStatus,
    AgentValidationError,
    ApprovalStatus,
    ComplexityLevel,
    ExecutionPlan,
    RiskLevel,
    StepCapability,
    StepExecutionResult,
    TaskPriority,
    utc_now_iso,
)


def _safe_json_loads(raw: Any, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(str(raw))
    except (TypeError, ValueError):
        return default


class AutonomousAgentService:
    """Thread-safe controller for Stage 9 Autonomous Agent Mode.

    - Non-privacy tasks persist in SQLite using parameterized queries & rollback-safe transactions.
    - Privacy Session tasks live strictly in RAM and never write to SQLite, activity logs, or memory.
    """

    def __init__(
        self,
        *,
        db: Database | None = None,
        brain: Any = None,
        memory_service: Any = None,
        computer_operator: Any = None,
        voice_assistant: Any = None,
        browser_service: Any = None,
        file_intel_service: Any = None,
        media_service: Any = None,
        planner: AgentPlanningEngine | None = None,
        executor: AgentExecutionEngine | None = None,
    ) -> None:
        self.db = db
        self.brain = brain
        self.memory_service = memory_service
        self.computer_operator = computer_operator
        self.voice_assistant = voice_assistant
        self.browser_service = browser_service
        self.file_intel_service = file_intel_service
        self.media_service = media_service
        self.planner = planner or AgentPlanningEngine(brain=brain)
        self.executor = executor or AgentExecutionEngine(
            brain=brain,
            memory_service=memory_service,
            computer_operator=computer_operator,
            voice_assistant=voice_assistant,
            browser_service=browser_service,
            file_intel_service=file_intel_service,
            media_service=media_service,
        )

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._emergency_stopped = False

        # Strictly RAM-only storage for Privacy Session tasks (never persisted).
        self._privacy_tasks: dict[str, AgentTask] = {}
        self._privacy_plans: dict[str, list[ExecutionPlan]] = {}
        self._privacy_approvals: dict[str, list[AgentApprovalRecord]] = {}
        self._privacy_results: dict[str, list[StepExecutionResult]] = {}

        # Per-task runtime pause/cancel controls.
        self._pause_events: dict[str, threading.Event] = {}
        self._cancel_events: dict[str, threading.Event] = {}

    # --- Internal Event Logging (Privacy Isolated & Secret Scrubbed) ---

    def _log_activity(
        self,
        event_type: str,
        message: str,
        *,
        task_id: str | None = None,
        severity: str = "info",
        privacy_session: bool = False,
    ) -> None:
        if privacy_session or self.db is None:
            return
        try:
            self.db.log_activity(
                event_type=f"agent_{event_type}",
                message=scrub_text(message, max_len=360),
                entity_type="agent_task",
                entity_id=task_id,
                severity=severity,
            )
        except Exception:
            pass

    def _ensure_not_emergency_stopped(self) -> None:
        with self._lock:
            if self._emergency_stopped or self._stop_event.is_set():
                raise AgentEmergencyStopError()

    # --- Status ---

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            stopped = self._emergency_stopped or self._stop_event.is_set()
        brain_ready = False
        try:
            brain_ready = bool(self.brain and self.brain.get_status(probe_local=False).get("ready"))
        except Exception:
            brain_ready = False

        computer_state = "unavailable"
        try:
            if self.computer_operator is not None:
                computer_state = str(self.computer_operator.get_status().get("state") or "disconnected")
        except Exception:
            computer_state = "disconnected"

        voice_state = "unavailable"
        try:
            if self.voice_assistant is not None:
                voice_state = str(self.voice_assistant.get_status().get("state") or "idle")
        except Exception:
            voice_state = "idle"

        task_count = 0
        pending_approvals = 0
        if self.db is not None:
            try:
                with self.db.connection() as conn:
                    task_count = int(conn.execute("SELECT COUNT(*) FROM agent_tasks").fetchone()[0])
                    pending_approvals = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM agent_approvals WHERE status = 'pending'"
                        ).fetchone()[0]
                    )
            except Exception:
                pass

        return {
            "stage": 9,
            "ready": not stopped,
            "emergency_stopped": stopped,
            "integrations": {
                "core_brain_ready": brain_ready,
                "model_router_available": bool(self.brain and hasattr(self.brain, "router")),
                "memory_available": self.memory_service is not None,
                "computer_operator_state": computer_state,
                "voice_assistant_state": voice_state,
                "browser_automation_available": self.browser_service is not None,
                "file_intelligence_available": self.file_intel_service is not None,
                "media_studio_available": self.media_service is not None,
            },
            "persisted_task_count": task_count,
            "pending_approval_count": pending_approvals,
            "privacy_session_isolation": True,
        }

    # --- Emergency Stop ---

    def emergency_stop(self) -> dict[str, Any]:
        """Halt all autonomous agent runs and cascade Emergency Stop to Stage 8 & Stage 15."""
        self._stop_event.set()
        with self._lock:
            self._emergency_stopped = True
            for ev in self._cancel_events.values():
                ev.set()
            for ev in self._pause_events.values():
                ev.set()
            for task in self._privacy_tasks.values():
                if task.status in {
                    AgentTaskStatus.RUNNING,
                    AgentTaskStatus.PAUSED,
                    AgentTaskStatus.AWAITING_APPROVAL,
                    AgentTaskStatus.APPROVED,
                }:
                    task.status = AgentTaskStatus.EMERGENCY_STOPPED
                    task.error_message = "Emergency Stop activated."
                    task.updated_at = utc_now_iso()
            for appr_list in self._privacy_approvals.values():
                for appr in appr_list:
                    if appr.status == ApprovalStatus.PENDING:
                        appr.status = ApprovalStatus.INVALIDATED
                        appr.resolved_at = utc_now_iso()

        if self.db is not None:
            now = utc_now_iso()
            with self.db.connection() as conn:
                conn.execute(
                    """
                    UPDATE agent_tasks
                    SET status = ?, error_message = ?, updated_at = ?
                    WHERE status IN ('running', 'paused', 'awaiting_approval', 'approved')
                    """,
                    (AgentTaskStatus.EMERGENCY_STOPPED.value, "Emergency Stop activated.", now),
                )
                conn.execute(
                    """
                    UPDATE agent_approvals
                    SET status = ?, decision_note = ?, resolved_at = ?
                    WHERE status = 'pending'
                    """,
                    (ApprovalStatus.INVALIDATED.value, "Invalidated by Emergency Stop.", now),
                )

        # Cascade Emergency Stop to Stage 8 Computer Operator & Stage 15 Voice Assistant.
        if self.computer_operator is not None:
            try:
                self.computer_operator.emergency_stop()
            except Exception:
                pass
        if self.voice_assistant is not None:
            try:
                self.voice_assistant.interrupt()
            except Exception:
                pass
        if self.browser_service is not None:
            try:
                self.browser_service.emergency_stop()
            except Exception:
                pass

        self._log_activity("emergency_stop", "Emergency Stop activated across Autonomous Agent, Computer Operator, Voice, and Browser.", severity="warning")
        return self.get_status()

    def reset_emergency_stop(self) -> dict[str, Any]:
        """Clear Emergency Stop flag without auto-resuming any task."""
        with self._lock:
            self._emergency_stopped = False
            self._stop_event.clear()
        if self.computer_operator is not None:
            try:
                st = self.computer_operator.get_status()
                if st.get("emergency_stopped"):
                    self.computer_operator.reset_emergency_stop()
            except Exception:
                pass
        if self.browser_service is not None:
            try:
                self.browser_service.reset_emergency_stop()
            except Exception:
                pass
        self._log_activity("emergency_stop_reset", "Emergency Stop cleared. Tasks remain stopped until restarted.")
        return self.get_status()

    # --- CRUD / Persistence Helpers ---

    def _is_privacy_task(self, task_id: str) -> bool:
        with self._lock:
            return task_id in self._privacy_tasks

    def _get_controls(self, task_id: str) -> tuple[threading.Event, threading.Event]:
        with self._lock:
            if task_id not in self._pause_events:
                self._pause_events[task_id] = threading.Event()
            if task_id not in self._cancel_events:
                self._cancel_events[task_id] = threading.Event()
            return self._pause_events[task_id], self._cancel_events[task_id]

    def _save_task(self, task: AgentTask) -> None:
        task.updated_at = utc_now_iso()
        if task.privacy_session:
            with self._lock:
                self._privacy_tasks[task.task_id] = task
            return
        if self.db is None:
            return
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO agent_tasks (
                    task_id, goal, status, priority, complexity, project_id, focus_category,
                    fresh_start, allow_parallel, allow_replan, notify_voice, allow_paid_once,
                    current_plan_id, current_step_id, progress_pct, error_message, replan_count,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status = excluded.status,
                    priority = excluded.priority,
                    complexity = excluded.complexity,
                    current_plan_id = excluded.current_plan_id,
                    current_step_id = excluded.current_step_id,
                    progress_pct = excluded.progress_pct,
                    error_message = excluded.error_message,
                    replan_count = excluded.replan_count,
                    updated_at = excluded.updated_at
                """,
                (
                    task.task_id,
                    scrub_text(task.goal, max_len=2000),
                    task.status.value,
                    task.priority.value,
                    task.complexity.value,
                    task.project_id,
                    task.focus_category,
                    1 if task.fresh_start else 0,
                    1 if task.allow_parallel else 0,
                    1 if task.allow_replan else 0,
                    1 if task.notify_voice else 0,
                    1 if task.allow_paid_once else 0,
                    task.current_plan_id,
                    task.current_step_id,
                    int(max(0, min(task.progress_pct, 100))),
                    scrub_text(task.error_message, max_len=500),
                    int(task.replan_count),
                    task.created_at,
                    task.updated_at,
                ),
            )

    def _save_plan(self, task: AgentTask, plan: ExecutionPlan) -> None:
        if task.privacy_session:
            with self._lock:
                plans = self._privacy_plans.setdefault(task.task_id, [])
                plans[:] = [p for p in plans if p.plan_id != plan.plan_id]
                plans.append(plan)
            return
        if self.db is None:
            return
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO agent_plans (
                    plan_id, task_id, revision, summary, goal_interpretation, complexity,
                    priority, planner_source, required_capabilities_json, parent_plan_id,
                    replan_reason, status, created_at, approved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(plan_id) DO UPDATE SET
                    status = excluded.status,
                    approved_at = excluded.approved_at,
                    summary = excluded.summary
                """,
                (
                    plan.plan_id,
                    plan.task_id,
                    plan.revision,
                    scrub_text(plan.summary, max_len=400),
                    scrub_text(plan.goal_interpretation, max_len=600),
                    plan.complexity.value,
                    plan.priority.value,
                    plan.planner_source,
                    json.dumps(plan.required_capabilities),
                    plan.parent_plan_id,
                    scrub_text(plan.replan_reason, max_len=300),
                    plan.status,
                    plan.created_at,
                    plan.approved_at,
                ),
            )
            for step in plan.steps:
                self._upsert_step_conn(conn, plan.plan_id, step)

    @staticmethod
    def _upsert_step_conn(conn: Any, plan_id: str, step: AgentStep) -> None:
        conn.execute(
            """
            INSERT INTO agent_plan_steps (
                plan_id, step_id, order_index, title, description, capability, action_type,
                params_json, depends_on_json, risk_level, requires_approval, approval_reason,
                safe_parallel, verification_rule, max_retries, retry_count, status,
                action_fingerprint, approved_fingerprint, result_summary, verification_passed,
                verification_note, error_message, started_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(plan_id, step_id) DO UPDATE SET
                order_index = excluded.order_index,
                title = excluded.title,
                description = excluded.description,
                params_json = excluded.params_json,
                depends_on_json = excluded.depends_on_json,
                risk_level = excluded.risk_level,
                requires_approval = excluded.requires_approval,
                approval_reason = excluded.approval_reason,
                safe_parallel = excluded.safe_parallel,
                retry_count = excluded.retry_count,
                status = excluded.status,
                action_fingerprint = excluded.action_fingerprint,
                approved_fingerprint = excluded.approved_fingerprint,
                result_summary = excluded.result_summary,
                verification_passed = excluded.verification_passed,
                verification_note = excluded.verification_note,
                error_message = excluded.error_message,
                started_at = excluded.started_at,
                completed_at = excluded.completed_at
            """,
            (
                plan_id,
                step.step_id,
                step.order_index,
                scrub_text(step.title, max_len=140),
                scrub_text(step.description, max_len=500),
                step.capability.value,
                step.action_type,
                json.dumps(sanitize_params(step.params), ensure_ascii=False),
                json.dumps(step.depends_on),
                step.risk_level.value,
                1 if step.requires_approval else 0,
                scrub_text(step.approval_reason, max_len=300),
                1 if step.safe_parallel else 0,
                scrub_text(step.verification_rule, max_len=300),
                step.max_retries,
                step.retry_count,
                step.status.value,
                step.action_fingerprint,
                step.approved_fingerprint,
                scrub_text(step.result_summary, max_len=600),
                None if step.verification_passed is None else (1 if step.verification_passed else 0),
                scrub_text(step.verification_note, max_len=300),
                scrub_text(step.error_message, max_len=400),
                step.started_at,
                step.completed_at,
            ),
        )

    def _save_approval(self, task: AgentTask, record: AgentApprovalRecord) -> None:
        if task.privacy_session:
            with self._lock:
                items = self._privacy_approvals.setdefault(task.task_id, [])
                items[:] = [a for a in items if a.approval_id != record.approval_id]
                items.append(record)
            return
        if self.db is None:
            return
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO agent_approvals (
                    approval_id, task_id, plan_id, step_id, scope, action_type, summary,
                    risk_level, reason, action_fingerprint, params_preview_json, status,
                    decision_note, created_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(approval_id) DO UPDATE SET
                    status = excluded.status,
                    decision_note = excluded.decision_note,
                    resolved_at = excluded.resolved_at
                """,
                (
                    record.approval_id,
                    record.task_id,
                    record.plan_id,
                    record.step_id,
                    record.scope,
                    record.action_type,
                    scrub_text(record.summary, max_len=240),
                    record.risk_level.value,
                    scrub_text(record.reason, max_len=360),
                    record.action_fingerprint,
                    json.dumps(sanitize_params(record.params_preview), ensure_ascii=False),
                    record.status.value,
                    scrub_text(record.decision_note, max_len=240),
                    record.created_at,
                    record.resolved_at,
                ),
            )

    def _save_result(self, task: AgentTask, result: StepExecutionResult) -> None:
        if task.privacy_session:
            with self._lock:
                self._privacy_results.setdefault(task.task_id, []).append(result)
            return
        if self.db is None:
            return
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO agent_execution_results (
                    result_id, task_id, plan_id, step_id, attempt, status, verified,
                    verification_note, output_summary, output_data_json, error_code,
                    error_message, duration_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.result_id,
                    result.task_id,
                    result.plan_id,
                    result.step_id,
                    result.attempt,
                    result.status,
                    1 if result.verified else 0,
                    scrub_text(result.verification_note, max_len=300),
                    scrub_text(result.output_summary, max_len=600),
                    json.dumps(sanitize_params(result.output_data), ensure_ascii=False),
                    result.error_code,
                    scrub_text(result.error_message, max_len=400),
                    float(result.duration_ms),
                    result.created_at,
                ),
            )

    def _load_task(self, task_id: str) -> AgentTask:
        with self._lock:
            if task_id in self._privacy_tasks:
                return self._privacy_tasks[task_id]
        if self.db is None:
            raise AgentNotFoundError(f"Agent task not found: {task_id}")
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise AgentNotFoundError(f"Agent task not found: {task_id}")
        return AgentTask(
            task_id=str(row["task_id"]),
            goal=str(row["goal"]),
            status=AgentTaskStatus(str(row["status"])),
            priority=TaskPriority(str(row["priority"])),
            complexity=ComplexityLevel(str(row["complexity"])),
            project_id=str(row["project_id"]) if row["project_id"] else None,
            focus_category=str(row["focus_category"]) if row["focus_category"] else None,
            fresh_start=bool(row["fresh_start"]),
            privacy_session=False,
            allow_parallel=bool(row["allow_parallel"]),
            allow_replan=bool(row["allow_replan"]),
            notify_voice=bool(row["notify_voice"]),
            allow_paid_once=bool(row["allow_paid_once"]),
            current_plan_id=str(row["current_plan_id"]) if row["current_plan_id"] else None,
            current_step_id=str(row["current_step_id"]) if row["current_step_id"] else None,
            progress_pct=int(row["progress_pct"] or 0),
            error_message=str(row["error_message"] or ""),
            replan_count=int(row["replan_count"] or 0),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def _load_plan(self, task: AgentTask, plan_id: str | None = None) -> ExecutionPlan | None:
        target_plan_id = plan_id or task.current_plan_id
        if not target_plan_id:
            return None
        if task.privacy_session:
            with self._lock:
                for p in self._privacy_plans.get(task.task_id, []):
                    if p.plan_id == target_plan_id:
                        return p
            return None
        if self.db is None:
            return None
        with self.db.connection() as conn:
            prow = conn.execute("SELECT * FROM agent_plans WHERE plan_id = ?", (target_plan_id,)).fetchone()
            if prow is None:
                return None
            srows = conn.execute(
                "SELECT * FROM agent_plan_steps WHERE plan_id = ? ORDER BY order_index ASC",
                (target_plan_id,),
            ).fetchall()
        steps = [
            AgentStep(
                step_id=str(r["step_id"]),
                order_index=int(r["order_index"]),
                title=str(r["title"]),
                description=str(r["description"]),
                capability=StepCapability(str(r["capability"])),
                action_type=str(r["action_type"]),
                params=_safe_json_loads(r["params_json"], {}),
                depends_on=_safe_json_loads(r["depends_on_json"], []),
                risk_level=RiskLevel(str(r["risk_level"])),
                requires_approval=bool(r["requires_approval"]),
                approval_reason=str(r["approval_reason"] or ""),
                safe_parallel=bool(r["safe_parallel"]),
                verification_rule=str(r["verification_rule"] or ""),
                max_retries=int(r["max_retries"] or 0),
                retry_count=int(r["retry_count"] or 0),
                status=AgentStepStatus(str(r["status"])),
                action_fingerprint=str(r["action_fingerprint"] or ""),
                approved_fingerprint=str(r["approved_fingerprint"] or ""),
                result_summary=str(r["result_summary"] or ""),
                verification_passed=(None if r["verification_passed"] is None else bool(r["verification_passed"])),
                verification_note=str(r["verification_note"] or ""),
                error_message=str(r["error_message"] or ""),
                started_at=str(r["started_at"]) if r["started_at"] else None,
                completed_at=str(r["completed_at"]) if r["completed_at"] else None,
            )
            for r in srows
        ]
        return ExecutionPlan(
            plan_id=str(prow["plan_id"]),
            task_id=str(prow["task_id"]),
            revision=int(prow["revision"]),
            summary=str(prow["summary"]),
            goal_interpretation=str(prow["goal_interpretation"]),
            complexity=ComplexityLevel(str(prow["complexity"])),
            priority=TaskPriority(str(prow["priority"])),
            planner_source=str(prow["planner_source"]),
            required_capabilities=_safe_json_loads(prow["required_capabilities_json"], []),
            steps=steps,
            parent_plan_id=str(prow["parent_plan_id"]) if prow["parent_plan_id"] else None,
            replan_reason=str(prow["replan_reason"] or ""),
            status=str(prow["status"]),
            created_at=str(prow["created_at"]),
            approved_at=str(prow["approved_at"]) if prow["approved_at"] else None,
        )

    def _load_approvals(self, task: AgentTask) -> list[AgentApprovalRecord]:
        if task.privacy_session:
            with self._lock:
                return list(self._privacy_approvals.get(task.task_id, []))
        if self.db is None:
            return []
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_approvals WHERE task_id = ? ORDER BY created_at DESC",
                (task.task_id,),
            ).fetchall()
        return [
            AgentApprovalRecord(
                approval_id=str(r["approval_id"]),
                task_id=str(r["task_id"]),
                plan_id=str(r["plan_id"]),
                step_id=str(r["step_id"]) if r["step_id"] else None,
                scope=str(r["scope"]),
                action_type=str(r["action_type"]),
                summary=str(r["summary"]),
                risk_level=RiskLevel(str(r["risk_level"])),
                reason=str(r["reason"]),
                action_fingerprint=str(r["action_fingerprint"]),
                params_preview=_safe_json_loads(r["params_preview_json"], {}),
                status=ApprovalStatus(str(r["status"])),
                decision_note=str(r["decision_note"] or ""),
                created_at=str(r["created_at"]),
                resolved_at=str(r["resolved_at"]) if r["resolved_at"] else None,
            )
            for r in rows
        ]

    def _load_results(self, task: AgentTask) -> list[StepExecutionResult]:
        if task.privacy_session:
            with self._lock:
                return list(self._privacy_results.get(task.task_id, []))
        if self.db is None:
            return []
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_execution_results WHERE task_id = ? ORDER BY created_at ASC, attempt ASC",
                (task.task_id,),
            ).fetchall()
        return [
            StepExecutionResult(
                result_id=str(r["result_id"]),
                task_id=str(r["task_id"]),
                plan_id=str(r["plan_id"]),
                step_id=str(r["step_id"]),
                attempt=int(r["attempt"]),
                status=str(r["status"]),
                verified=bool(r["verified"]),
                verification_note=str(r["verification_note"] or ""),
                output_summary=str(r["output_summary"] or ""),
                output_data=_safe_json_loads(r["output_data_json"], {}),
                error_code=str(r["error_code"] or ""),
                error_message=str(r["error_message"] or ""),
                duration_ms=float(r["duration_ms"] or 0.0),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    # --- Public Operations ---

    def create_task(
        self,
        *,
        goal: str,
        priority: str | None = None,
        project_id: str | None = None,
        focus_category: str | None = None,
        fresh_start: bool = False,
        privacy_session: bool = False,
        allow_parallel: bool = True,
        allow_replan: bool = True,
        notify_voice: bool = False,
        allow_paid_once: bool = False,
    ) -> dict[str, Any]:
        clean_goal = (goal or "").strip()
        if not clean_goal:
            raise AgentValidationError("Goal cannot be empty.")
        ensure_not_forbidden(clean_goal)
        if contains_any_secret(clean_goal):
            raise AgentValidationError(
                "Refused: never include passwords, API keys, or secret tokens in agent goals."
            )

        prio = TaskPriority.NORMAL
        if priority:
            try:
                prio = TaskPriority(priority.strip().lower())
            except ValueError as exc:
                raise AgentValidationError(f"Invalid priority: '{priority}'.") from exc

        task = AgentTask(
            task_id=f"agt-{uuid.uuid4().hex[:10]}",
            goal=scrub_text(clean_goal, max_len=2000),
            status=AgentTaskStatus.DRAFT,
            priority=prio,
            project_id=None if privacy_session else (project_id or None),
            focus_category=focus_category.strip().lower() if focus_category else None,
            fresh_start=bool(fresh_start),
            privacy_session=bool(privacy_session),
            allow_parallel=bool(allow_parallel),
            allow_replan=bool(allow_replan),
            notify_voice=bool(notify_voice),
            allow_paid_once=bool(allow_paid_once),
        )
        self._save_task(task)
        self._log_activity("task_created", f"Created agent task: {task.goal[:120]}", task_id=task.task_id, privacy_session=task.privacy_session)
        return task.to_dict()

    def list_tasks(
        self,
        *,
        project_id: str | None = None,
        focus_category: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List persisted task history (NEVER returns Privacy Session tasks)."""
        if self.db is None:
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if focus_category:
            clauses.append("focus_category = ?")
            params.append(focus_category.strip().lower())
        if status:
            clauses.append("status = ?")
            params.append(status.strip().lower())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, min(int(limit), 200))
        params.append(safe_limit)
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM agent_tasks {where_sql} ORDER BY updated_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [
            {
                "task_id": str(r["task_id"]),
                "goal": str(r["goal"]),
                "status": str(r["status"]),
                "priority": str(r["priority"]),
                "complexity": str(r["complexity"]),
                "project_id": str(r["project_id"]) if r["project_id"] else None,
                "focus_category": str(r["focus_category"]) if r["focus_category"] else None,
                "fresh_start": bool(r["fresh_start"]),
                "privacy_session": False,
                "allow_parallel": bool(r["allow_parallel"]),
                "allow_replan": bool(r["allow_replan"]),
                "notify_voice": bool(r["notify_voice"]),
                "current_plan_id": str(r["current_plan_id"]) if r["current_plan_id"] else None,
                "current_step_id": str(r["current_step_id"]) if r["current_step_id"] else None,
                "progress_pct": int(r["progress_pct"] or 0),
                "error_message": str(r["error_message"] or ""),
                "replan_count": int(r["replan_count"] or 0),
                "created_at": str(r["created_at"]),
                "updated_at": str(r["updated_at"]),
            }
            for r in rows
        ]

    def get_task_detail(self, task_id: str) -> dict[str, Any]:
        task = self._load_task(task_id)
        plan = self._load_plan(task)
        approvals = self._load_approvals(task)
        return {
            "task": task.to_dict(),
            "plan": plan.to_dict() if plan else None,
            "approvals": [a.to_dict() for a in approvals],
            "pending_approvals": [a.to_dict() for a in approvals if a.status == ApprovalStatus.PENDING],
        }

    def generate_plan(
        self,
        task_id: str,
        *,
        custom_steps: list[dict[str, Any]] | None = None,
        use_ai_planner: bool = True,
    ) -> dict[str, Any]:
        task = self._load_task(task_id)
        self._ensure_not_emergency_stopped()
        prev_plan = self._load_plan(task)
        next_rev = (prev_plan.revision + 1) if prev_plan else 1

        memory_context = ""
        if self.memory_service is not None and not task.privacy_session:
            try:
                memory_context = str(
                    self.memory_service.retrieve_context(
                        task.goal,
                        project_id=task.project_id,
                        focus_category=task.focus_category,
                        fresh_start=task.fresh_start,
                        privacy_session=task.privacy_session,
                    )
                    or ""
                )
            except Exception:
                memory_context = ""

        plan = self.planner.generate_plan(
            task_id=task.task_id,
            goal=task.goal,
            revision=next_rev,
            priority=task.priority.value,
            privacy_session=task.privacy_session,
            notify_voice=task.notify_voice,
            memory_context=memory_context,
            custom_steps=custom_steps,
            use_ai_planner=use_ai_planner,
            allow_paid_once=task.allow_paid_once,
            parent_plan_id=prev_plan.plan_id if prev_plan else None,
        )
        if prev_plan is not None:
            prev_plan.status = "superseded"
            self._save_plan(task, prev_plan)

        task.current_plan_id = plan.plan_id
        task.complexity = plan.complexity
        task.priority = plan.priority
        task.status = AgentTaskStatus.PLAN_PREVIEW
        task.error_message = ""
        self._save_plan(task, plan)
        self._save_task(task)

        # Create explicit approval records for every sensitive step requiring approval.
        created_approvals: list[dict[str, Any]] = []
        for step in plan.steps:
            if step.requires_approval:
                rec = AgentApprovalRecord(
                    approval_id=f"apr-{uuid.uuid4().hex[:10]}",
                    task_id=task.task_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    scope="step",
                    action_type=step.action_type,
                    summary=f"{step.title}",
                    risk_level=step.risk_level,
                    reason=step.approval_reason or "Explicit approval required before executing sensitive action.",
                    action_fingerprint=step.action_fingerprint,
                    params_preview=sanitize_params(step.params),
                )
                self._save_approval(task, rec)
                created_approvals.append(rec.to_dict())

        self._log_activity("plan_generated", f"Generated plan rev {plan.revision} ({len(plan.steps)} steps).", task_id=task.task_id, privacy_session=task.privacy_session)
        return {
            "task": task.to_dict(),
            "plan": plan.to_dict(),
            "waves": [[s.step_id for s in wave] for wave in group_execution_waves(plan.steps)],
            "approvals": created_approvals,
        }

    def preview_plan(self, task_id: str) -> dict[str, Any]:
        task = self._load_task(task_id)
        plan = self._load_plan(task)
        if plan is None:
            raise AgentNotFoundError("No execution plan exists for this task yet.")
        approvals = self._load_approvals(task)
        plan_approvals = [a.to_dict() for a in approvals if a.plan_id == plan.plan_id]
        return {
            "task": task.to_dict(),
            "plan": plan.to_dict(),
            "waves": [[s.step_id for s in wave] for wave in group_execution_waves(plan.steps)],
            "approvals": plan_approvals,
        }

    def edit_plan(
        self,
        task_id: str,
        *,
        steps: list[dict[str, Any]],
        summary_note: str = "",
    ) -> dict[str, Any]:
        task = self._load_task(task_id)
        if task.status == AgentTaskStatus.RUNNING:
            raise AgentConflictError("Pause or cancel the running task before editing its plan.")
        existing = self._load_plan(task)
        if existing is None:
            return self.generate_plan(task_id, custom_steps=steps, use_ai_planner=False)

        updated, material_change = self.planner.edit_plan(
            existing,
            new_steps=steps,
            goal=task.goal,
            summary_note=summary_note,
        )
        existing.status = "superseded"
        self._save_plan(task, existing)

        if material_change:
            # Invalidate prior pending/approved records for superseded plan revision.
            now = utc_now_iso()
            for appr in self._load_approvals(task):
                if appr.plan_id == existing.plan_id and appr.status in {ApprovalStatus.PENDING, ApprovalStatus.APPROVED}:
                    appr.status = ApprovalStatus.INVALIDATED
                    appr.decision_note = "Invalidated by material plan edit; fresh approval required."
                    appr.resolved_at = now
                    self._save_approval(task, appr)

        task.current_plan_id = updated.plan_id
        task.complexity = updated.complexity
        if material_change:
            task.status = AgentTaskStatus.PLAN_PREVIEW
        self._save_plan(task, updated)
        self._save_task(task)

        new_approvals: list[dict[str, Any]] = []
        for step in updated.steps:
            if step.requires_approval and step.approved_fingerprint != step.action_fingerprint:
                rec = AgentApprovalRecord(
                    approval_id=f"apr-{uuid.uuid4().hex[:10]}",
                    task_id=task.task_id,
                    plan_id=updated.plan_id,
                    step_id=step.step_id,
                    scope="step",
                    action_type=step.action_type,
                    summary=step.title,
                    risk_level=step.risk_level,
                    reason=step.approval_reason or "Fresh approval required after material edit.",
                    action_fingerprint=step.action_fingerprint,
                    params_preview=sanitize_params(step.params),
                )
                self._save_approval(task, rec)
                new_approvals.append(rec.to_dict())

        self._log_activity("plan_edited", f"Edited plan to rev {updated.revision} (material_change={material_change}).", task_id=task.task_id, privacy_session=task.privacy_session)
        return {
            "task": task.to_dict(),
            "plan": updated.to_dict(),
            "material_change": material_change,
            "fresh_approval_required": material_change and any(s.requires_approval for s in updated.steps),
            "approvals": new_approvals,
        }

    def approve_plan(self, task_id: str, *, note: str = "") -> dict[str, Any]:
        task = self._load_task(task_id)
        self._ensure_not_emergency_stopped()
        plan = self._load_plan(task)
        if plan is None:
            raise AgentNotFoundError("Generate a plan before approving.")
        now = utc_now_iso()
        plan.status = "approved"
        plan.approved_at = now
        # Note: Approving the overall plan unlocks planning phase; individual sensitive
        # steps with requires_approval=True STILL require explicit action-level approval!
        task.status = AgentTaskStatus.APPROVED
        self._save_plan(task, plan)
        self._save_task(task)
        rec = AgentApprovalRecord(
            approval_id=f"apr-{uuid.uuid4().hex[:10]}",
            task_id=task.task_id,
            plan_id=plan.plan_id,
            step_id=None,
            scope="plan",
            action_type="approve_plan",
            summary=f"Approved plan rev {plan.revision}",
            risk_level=RiskLevel.MODERATE,
            reason="User approved plan preview for execution.",
            action_fingerprint=f"plan:{plan.plan_id}:rev:{plan.revision}",
            status=ApprovalStatus.APPROVED,
            decision_note=scrub_text(note, max_len=200),
            resolved_at=now,
        )
        self._save_approval(task, rec)
        self._log_activity("plan_approved", f"Approved plan rev {plan.revision}.", task_id=task.task_id, privacy_session=task.privacy_session)
        return self.get_task_detail(task.task_id)

    def reject_plan(self, task_id: str, *, note: str = "") -> dict[str, Any]:
        task = self._load_task(task_id)
        plan = self._load_plan(task)
        if plan is None:
            raise AgentNotFoundError("No execution plan exists for this task.")
        now = utc_now_iso()
        plan.status = "rejected"
        task.status = AgentTaskStatus.REJECTED
        task.error_message = scrub_text(note or "Plan rejected by user.", max_len=240)
        for appr in self._load_approvals(task):
            if appr.plan_id == plan.plan_id and appr.status == ApprovalStatus.PENDING:
                appr.status = ApprovalStatus.REJECTED
                appr.decision_note = task.error_message
                appr.resolved_at = now
                self._save_approval(task, appr)
        self._save_plan(task, plan)
        self._save_task(task)
        self._log_activity("plan_rejected", f"Rejected plan rev {plan.revision}.", task_id=task.task_id, severity="warning", privacy_session=task.privacy_session)
        return self.get_task_detail(task.task_id)

    def resolve_step_approval(
        self,
        task_id: str,
        approval_id: str,
        *,
        approved: bool,
        note: str = "",
    ) -> dict[str, Any]:
        task = self._load_task(task_id)
        if approved:
            self._ensure_not_emergency_stopped()
        plan = self._load_plan(task)
        if plan is None:
            raise AgentNotFoundError("Plan not found for task.")

        approvals = self._load_approvals(task)
        target = next((a for a in approvals if a.approval_id == approval_id), None)
        if target is None:
            raise AgentNotFoundError(f"Approval record not found: {approval_id}")
        if target.status == ApprovalStatus.INVALIDATED:
            raise AgentConflictError(
                "This approval was invalidated because the plan changed materially or Emergency Stop occurred. Generate fresh approval."
            )

        now = utc_now_iso()
        target.decision_note = scrub_text(note, max_len=240)
        target.resolved_at = now

        if target.step_id:
            step = next((s for s in plan.steps if s.step_id == target.step_id), None)
            if step is None:
                raise AgentConflictError("Referenced step no longer exists in the current plan.")
            step.refresh_fingerprint()
            if target.action_fingerprint != step.action_fingerprint:
                target.status = ApprovalStatus.INVALIDATED
                target.decision_note = "Step changed since approval request; fresh approval required."
                self._save_approval(task, target)
                raise AgentConflictError(target.decision_note)

            if approved:
                target.status = ApprovalStatus.APPROVED
                step.approved_fingerprint = step.action_fingerprint
                step.status = AgentStepStatus.APPROVED
                if task.status == AgentTaskStatus.AWAITING_APPROVAL:
                    task.status = AgentTaskStatus.APPROVED
                    task.error_message = ""
            else:
                target.status = ApprovalStatus.REJECTED
                step.approved_fingerprint = ""
                step.status = AgentStepStatus.REJECTED
                task.status = AgentTaskStatus.CANCELLED
                task.error_message = f"User rejected sensitive action '{step.title}'."

        self._save_approval(task, target)
        self._save_plan(task, plan)
        self._save_task(task)
        self._log_activity(
            "step_approval",
            f"Approval {approval_id} {'approved' if approved else 'rejected'} for step '{target.step_id}'.",
            task_id=task.task_id,
            severity="info" if approved else "warning",
            privacy_session=task.privacy_session,
        )
        return self.get_task_detail(task.task_id)

    def start_task(self, task_id: str) -> dict[str, Any]:
        task = self._load_task(task_id)
        self._ensure_not_emergency_stopped()
        plan = self._load_plan(task)
        if plan is None:
            raise AgentNotFoundError("Generate and approve an execution plan before starting.")
        if plan.status not in {"approved"}:
            raise AgentConflictError("Plan must be approved before execution can start.")

        pause_ev, cancel_ev = self._get_controls(task.task_id)
        pause_ev.clear()
        cancel_ev.clear()

        task.status = AgentTaskStatus.RUNNING
        task.error_message = ""
        self._save_task(task)

        def _on_step_update(step: AgentStep, cur_plan: ExecutionPlan, cur_task: AgentTask) -> None:
            self._save_plan(cur_task, cur_plan)
            self._save_task(cur_task)

        def _on_result(res: StepExecutionResult) -> None:
            self._save_result(task, res)

        def _on_approval_needed(step: AgentStep, reason: str, params: dict[str, Any]) -> dict[str, Any]:
            existing = [
                a
                for a in self._load_approvals(task)
                if a.plan_id == plan.plan_id
                and a.step_id == step.step_id
                and a.action_fingerprint == step.action_fingerprint
                and a.status == ApprovalStatus.PENDING
            ]
            if existing:
                return existing[0].to_dict()
            rec = AgentApprovalRecord(
                approval_id=f"apr-{uuid.uuid4().hex[:10]}",
                task_id=task.task_id,
                plan_id=plan.plan_id,
                step_id=step.step_id,
                scope="step",
                action_type=step.action_type,
                summary=step.title,
                risk_level=step.risk_level,
                reason=reason,
                action_fingerprint=step.action_fingerprint,
                params_preview=sanitize_params(params),
            )
            self._save_approval(task, rec)
            return rec.to_dict()

        final_status, _, failed_step, err_msg = self.executor.execute_plan(
            task=task,
            plan=plan,
            stop_event=self._stop_event,
            pause_event=pause_ev,
            cancel_event=cancel_ev,
            on_step_update=_on_step_update,
            on_result_recorded=_on_result,
            on_approval_needed=_on_approval_needed,
        )

        # Auto-replan hook: create a recovery plan revision when allowed and a recoverable step fails.
        replan_created: dict[str, Any] | None = None
        if (
            final_status in {AgentTaskStatus.FAILED, AgentTaskStatus.PARTIAL}
            and failed_step is not None
            and task.allow_replan
            and task.replan_count < 1
        ):
            replan_created = self._create_replan(task, plan, failed_step.step_id, err_msg)

        task.status = final_status
        task.error_message = scrub_text(err_msg, max_len=400)
        self._save_plan(task, plan)
        self._save_task(task)

        # Save concise task outcome into Stage 7 Memory when completed & non-privacy.
        if (
            final_status == AgentTaskStatus.COMPLETED
            and not task.privacy_session
            and self.memory_service is not None
        ):
            try:
                outcome_text = f"Autonomous task completed ({len(plan.steps)} verified steps): {scrub_text(task.goal, max_len=180)}"
                if not contains_any_secret(outcome_text):
                    self.memory_service.create_memory(
                        content=outcome_text,
                        scope="project" if task.project_id else ("focus" if task.focus_category else "global"),
                        category="progress",
                        project_id=task.project_id,
                        focus_category=task.focus_category,
                        source_type="approved_suggestion",
                        source_ref=task.task_id,
                        status="pending_approval",
                        privacy_session=False,
                    )
            except Exception:
                pass

        self._log_activity(
            "task_finished",
            f"Task finished with status '{final_status.value}' ({task.progress_pct}%).",
            task_id=task.task_id,
            severity="info" if final_status == AgentTaskStatus.COMPLETED else "warning",
            privacy_session=task.privacy_session,
        )
        detail = self.get_task_detail(task.task_id)
        if replan_created is not None:
            detail["recovery_plan"] = replan_created
        return detail

    def _create_replan(
        self,
        task: AgentTask,
        current_plan: ExecutionPlan,
        failed_step_id: str,
        error_message: str,
    ) -> dict[str, Any]:
        new_plan = self.planner.replan_after_failure(
            existing=current_plan,
            goal=task.goal,
            failed_step_id=failed_step_id,
            error_message=error_message,
        )
        current_plan.status = "superseded"
        self._save_plan(task, current_plan)
        task.current_plan_id = new_plan.plan_id
        task.replan_count += 1
        self._save_plan(task, new_plan)
        self._save_task(task)
        return new_plan.to_dict()

    def replan(self, task_id: str, *, reason: str = "", failed_step_id: str = "") -> dict[str, Any]:
        task = self._load_task(task_id)
        self._ensure_not_emergency_stopped()
        current_plan = self._load_plan(task)
        if current_plan is None:
            return self.generate_plan(task_id)
        target_failed = failed_step_id or next(
            (s.step_id for s in current_plan.steps if s.status == AgentStepStatus.FAILED),
            current_plan.steps[-1].step_id,
        )
        new_plan_dict = self._create_replan(
            task,
            current_plan,
            target_failed,
            reason or task.error_message or "User requested replanning.",
        )
        task.status = AgentTaskStatus.PLAN_PREVIEW
        task.error_message = ""
        self._save_task(task)
        self._log_activity("replanned", f"Created recovery plan rev {new_plan_dict['revision']}.", task_id=task.task_id, privacy_session=task.privacy_session)
        return self.get_task_detail(task.task_id)

    def pause_task(self, task_id: str) -> dict[str, Any]:
        task = self._load_task(task_id)
        pause_ev, _ = self._get_controls(task.task_id)
        pause_ev.set()
        if task.status in {AgentTaskStatus.RUNNING, AgentTaskStatus.APPROVED, AgentTaskStatus.AWAITING_APPROVAL}:
            task.status = AgentTaskStatus.PAUSED
            self._save_task(task)
        self._log_activity("task_paused", "Paused agent task execution.", task_id=task.task_id, privacy_session=task.privacy_session)
        return self.get_task_detail(task.task_id)

    def resume_task(self, task_id: str) -> dict[str, Any]:
        task = self._load_task(task_id)
        self._ensure_not_emergency_stopped()
        if task.status != AgentTaskStatus.PAUSED:
            raise AgentConflictError("Only paused tasks can be resumed.")
        pause_ev, _ = self._get_controls(task.task_id)
        pause_ev.clear()
        task.status = AgentTaskStatus.APPROVED
        self._save_task(task)
        return self.start_task(task.task_id)

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        task = self._load_task(task_id)
        _, cancel_ev = self._get_controls(task.task_id)
        cancel_ev.set()
        plan = self._load_plan(task)
        now = utc_now_iso()
        if plan is not None:
            for s in plan.steps:
                if s.status in {AgentStepStatus.PENDING, AgentStepStatus.AWAITING_APPROVAL, AgentStepStatus.APPROVED, AgentStepStatus.RUNNING}:
                    s.status = AgentStepStatus.CANCELLED
                    s.error_message = "Task cancelled by user."
                    s.completed_at = now
            self._save_plan(task, plan)
        for appr in self._load_approvals(task):
            if appr.status == ApprovalStatus.PENDING:
                appr.status = ApprovalStatus.INVALIDATED
                appr.decision_note = "Cancelled with task."
                appr.resolved_at = now
                self._save_approval(task, appr)
        task.status = AgentTaskStatus.CANCELLED
        task.error_message = "Task cancelled by user."
        self._save_task(task)
        self._log_activity("task_cancelled", "Cancelled agent task.", task_id=task.task_id, severity="warning", privacy_session=task.privacy_session)
        return self.get_task_detail(task.task_id)

    def get_timeline(self, task_id: str) -> dict[str, Any]:
        task = self._load_task(task_id)
        plan = self._load_plan(task)
        results = self._load_results(task)
        approvals = self._load_approvals(task)
        events: list[dict[str, Any]] = []
        events.append(
            {
                "kind": "task_created",
                "timestamp": task.created_at,
                "title": "Goal created",
                "detail": task.goal,
                "status": task.status.value,
            }
        )
        if plan is not None:
            events.append(
                {
                    "kind": "plan_created",
                    "timestamp": plan.created_at,
                    "title": f"Plan revision {plan.revision} ({plan.planner_source})",
                    "detail": plan.summary,
                    "status": plan.status,
                }
            )
        for appr in approvals:
            events.append(
                {
                    "kind": "approval",
                    "timestamp": appr.resolved_at or appr.created_at,
                    "title": f"Approval {appr.status.value}: {appr.summary}",
                    "detail": appr.reason,
                    "status": appr.status.value,
                    "step_id": appr.step_id,
                    "approval_id": appr.approval_id,
                }
            )
        for res in results:
            events.append(
                {
                    "kind": "step_result",
                    "timestamp": res.created_at,
                    "title": f"Step {res.step_id} (attempt {res.attempt})",
                    "detail": res.output_summary or res.error_message or res.verification_note,
                    "status": res.status,
                    "verified": res.verified,
                    "verification_note": res.verification_note,
                    "duration_ms": res.duration_ms,
                    "step_id": res.step_id,
                    "error_code": res.error_code,
                }
            )
        events.sort(key=lambda e: str(e.get("timestamp") or ""))
        return {
            "task": task.to_dict(),
            "plan": plan.to_dict() if plan else None,
            "timeline": events,
            "results": [r.to_dict() for r in results],
            "approvals": [a.to_dict() for a in approvals],
        }
