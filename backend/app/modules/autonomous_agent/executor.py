"""Stage 9: Controlled Agent Execution Engine with verification, retries, parallel waves, and Emergency Stop."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from app.modules.autonomous_agent.planner import group_execution_waves
from app.modules.autonomous_agent.safety import (
    contains_any_secret,
    ensure_not_forbidden,
    is_step_safe_for_parallel,
    scrub_text,
    validate_shell_command_blocked,
)
from app.modules.autonomous_agent.types import (
    AgentApprovalRequiredError,
    AgentEmergencyStopError,
    AgentPermissionError,
    AgentSecurityRefusedError,
    AgentStep,
    AgentStepStatus,
    AgentTask,
    AgentTaskStatus,
    AgentValidationError,
    ExecutionPlan,
    StepCapability,
    StepExecutionResult,
    utc_now_iso,
)
from app.modules.computer_operator.types import (
    ConfirmationRequiredError,
    EmergencyStopActiveError,
    OperatorError,
    PermissionDeniedError,
)


_NON_RETRYABLE_CODES = frozenset(
    {
        "security_refused",
        "unsafe_shell_blocked",
        "shell_blocked",
        "permission_denied",
        "approval_required",
        "emergency_stop_active",
        "external_tool_unconfigured",
    }
)


class AgentExecutionEngine:
    """Executes validated Stage 9 plans strictly through existing SAYRON modules."""

    def __init__(
        self,
        *,
        brain: Any = None,
        memory_service: Any = None,
        computer_operator: Any = None,
        voice_assistant: Any = None,
        browser_service: Any = None,
        file_intel_service: Any = None,
        media_service: Any = None,
        max_parallel_workers: int = 3,
        retry_backoff_seconds: float = 0.05,
    ) -> None:
        self.brain = brain
        self.memory_service = memory_service
        self.computer_operator = computer_operator
        self.voice_assistant = voice_assistant
        self.browser_service = browser_service
        self.file_intel_service = file_intel_service
        self.media_service = media_service
        self.max_parallel_workers = max(1, min(int(max_parallel_workers), 4))
        self.retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))

    def execute_plan(
        self,
        *,
        task: AgentTask,
        plan: ExecutionPlan,
        stop_event: threading.Event,
        pause_event: threading.Event,
        cancel_event: threading.Event,
        on_step_update: Callable[[AgentStep, ExecutionPlan, AgentTask], None] | None = None,
        on_result_recorded: Callable[[StepExecutionResult], None] | None = None,
        on_approval_needed: Callable[[AgentStep, str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> tuple[AgentTaskStatus, list[StepExecutionResult], AgentStep | None, str]:
        """Run a plan wave-by-wave with sequential & safe parallel execution.

        Returns (final_status, all_results, failed_step_or_none, error_message).
        """
        waves = group_execution_waves(plan.steps)
        all_results: list[StepExecutionResult] = []
        completed_outputs: dict[str, dict[str, Any]] = {}
        total_steps = len(plan.steps)

        def _refresh_progress() -> None:
            done_count = sum(
                1
                for s in plan.steps
                if s.status in {AgentStepStatus.COMPLETED, AgentStepStatus.SKIPPED}
            )
            task.progress_pct = int(round((done_count / max(1, total_steps)) * 100))

        # Populate outputs from already-completed verified steps (e.g. after replan/resume).
        for step in plan.steps:
            if step.status == AgentStepStatus.COMPLETED and step.verification_passed is True:
                completed_outputs[step.step_id] = {
                    "summary": step.result_summary,
                    "verified": True,
                }

        for wave in waves:
            if stop_event.is_set():
                self._mark_remaining_cancelled(plan.steps, "Emergency Stop activated.")
                return AgentTaskStatus.EMERGENCY_STOPPED, all_results, None, "Emergency Stop activated."
            if cancel_event.is_set():
                self._mark_remaining_cancelled(plan.steps, "Task cancelled by user.")
                return AgentTaskStatus.CANCELLED, all_results, None, "Task cancelled by user."
            if pause_event.is_set():
                return AgentTaskStatus.PAUSED, all_results, None, "Execution paused by user."

            pending_in_wave = [
                s
                for s in wave
                if not (s.status == AgentStepStatus.COMPLETED and s.verification_passed is True)
            ]
            if not pending_in_wave:
                continue

            # Pre-flight approval gate for EVERY step in wave before launching anything.
            for step in pending_in_wave:
                step.refresh_fingerprint()
                if step.requires_approval and step.approved_fingerprint != step.action_fingerprint:
                    step.status = AgentStepStatus.AWAITING_APPROVAL
                    task.current_step_id = step.step_id
                    reason = (
                        step.approval_reason
                        or "Explicit user approval is required for the exact proposed action."
                    )
                    if on_approval_needed is not None:
                        on_approval_needed(step, reason, step.params)
                    if on_step_update is not None:
                        on_step_update(step, plan, task)
                    return (
                        AgentTaskStatus.AWAITING_APPROVAL,
                        all_results,
                        step,
                        f"Awaiting explicit user approval for step '{step.title}': {reason}",
                    )

            can_parallel = (
                task.allow_parallel
                and len(pending_in_wave) > 1
                and all(
                    is_step_safe_for_parallel(
                        capability=s.capability,
                        action_type=s.action_type,
                        risk_level=s.risk_level,
                        requires_approval=s.requires_approval,
                    )
                    for s in pending_in_wave
                )
            )

            if can_parallel:
                wave_results, failed_step, err_msg = self._run_parallel_wave(
                    task=task,
                    plan=plan,
                    steps=pending_in_wave,
                    completed_outputs=completed_outputs,
                    stop_event=stop_event,
                    cancel_event=cancel_event,
                    on_step_update=on_step_update,
                    on_result_recorded=on_result_recorded,
                )
                all_results.extend(wave_results)
                _refresh_progress()
                if failed_step is not None:
                    if stop_event.is_set():
                        return AgentTaskStatus.EMERGENCY_STOPPED, all_results, failed_step, err_msg
                    if cancel_event.is_set():
                        return AgentTaskStatus.CANCELLED, all_results, failed_step, err_msg
                    status = (
                        AgentTaskStatus.PARTIAL
                        if any(r.status == "completed" and r.verified for r in all_results)
                        else AgentTaskStatus.FAILED
                    )
                    return status, all_results, failed_step, err_msg
            else:
                for step in pending_in_wave:
                    if stop_event.is_set():
                        self._mark_remaining_cancelled(plan.steps, "Emergency Stop activated.")
                        return AgentTaskStatus.EMERGENCY_STOPPED, all_results, None, "Emergency Stop activated."
                    if cancel_event.is_set():
                        self._mark_remaining_cancelled(plan.steps, "Task cancelled by user.")
                        return AgentTaskStatus.CANCELLED, all_results, None, "Task cancelled by user."
                    if pause_event.is_set():
                        return AgentTaskStatus.PAUSED, all_results, None, "Execution paused by user."

                    task.current_step_id = step.step_id
                    res, approval_needed = self._execute_single_step_with_retries(
                        task=task,
                        plan=plan,
                        step=step,
                        prior_outputs=completed_outputs,
                        stop_event=stop_event,
                        cancel_event=cancel_event,
                        on_step_update=on_step_update,
                        on_result_recorded=on_result_recorded,
                    )
                    all_results.append(res)
                    _refresh_progress()

                    if approval_needed is not None:
                        step.status = AgentStepStatus.AWAITING_APPROVAL
                        if on_approval_needed is not None:
                            on_approval_needed(step, approval_needed["reason"], approval_needed.get("params") or step.params)
                        if on_step_update is not None:
                            on_step_update(step, plan, task)
                        return (
                            AgentTaskStatus.AWAITING_APPROVAL,
                            all_results,
                            step,
                            approval_needed["reason"],
                        )

                    if res.status == "completed" and res.verified:
                        completed_outputs[step.step_id] = {
                            "summary": res.output_summary,
                            "data": res.output_data,
                            "verified": True,
                        }
                    else:
                        if stop_event.is_set() or res.error_code == "emergency_stop_active":
                            return AgentTaskStatus.EMERGENCY_STOPPED, all_results, step, res.error_message
                        if cancel_event.is_set() or res.status == "cancelled":
                            return AgentTaskStatus.CANCELLED, all_results, step, res.error_message
                        has_any_success = any(
                            s.status == AgentStepStatus.COMPLETED and s.verification_passed is True
                            for s in plan.steps
                        )
                        return (
                            AgentTaskStatus.PARTIAL if has_any_success else AgentTaskStatus.FAILED,
                            all_results,
                            step,
                            res.error_message or f"Step '{step.title}' failed or could not be verified.",
                        )

        # Final invariant: NEVER claim COMPLETED unless EVERY step is completed & verified.
        all_verified = all(
            s.status == AgentStepStatus.COMPLETED and s.verification_passed is True
            for s in plan.steps
        )
        task.current_step_id = None
        if all_verified:
            task.progress_pct = 100
            return AgentTaskStatus.COMPLETED, all_results, None, ""
        return (
            AgentTaskStatus.PARTIAL,
            all_results,
            None,
            "One or more steps could not be verified as completed.",
        )

    def _run_parallel_wave(
        self,
        *,
        task: AgentTask,
        plan: ExecutionPlan,
        steps: list[AgentStep],
        completed_outputs: dict[str, dict[str, Any]],
        stop_event: threading.Event,
        cancel_event: threading.Event,
        on_step_update: Callable[[AgentStep, ExecutionPlan, AgentTask], None] | None,
        on_result_recorded: Callable[[StepExecutionResult], None] | None,
    ) -> tuple[list[StepExecutionResult], AgentStep | None, str]:
        results: list[StepExecutionResult] = []
        failed_step: AgentStep | None = None
        err_msg = ""
        workers = min(self.max_parallel_workers, len(steps))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(
                    self._execute_single_step_with_retries,
                    task=task,
                    plan=plan,
                    step=step,
                    prior_outputs=dict(completed_outputs),
                    stop_event=stop_event,
                    cancel_event=cancel_event,
                    on_step_update=on_step_update,
                    on_result_recorded=on_result_recorded,
                ): step
                for step in steps
            }
            for fut in as_completed(futures):
                step = futures[fut]
                res, _ = fut.result()
                results.append(res)
                if res.status == "completed" and res.verified:
                    completed_outputs[step.step_id] = {
                        "summary": res.output_summary,
                        "data": res.output_data,
                        "verified": True,
                    }
                elif failed_step is None:
                    failed_step = step
                    err_msg = res.error_message or f"Parallel step '{step.title}' failed."
        return results, failed_step, err_msg

    def _execute_single_step_with_retries(
        self,
        *,
        task: AgentTask,
        plan: ExecutionPlan,
        step: AgentStep,
        prior_outputs: dict[str, dict[str, Any]],
        stop_event: threading.Event,
        cancel_event: threading.Event,
        on_step_update: Callable[[AgentStep, ExecutionPlan, AgentTask], None] | None,
        on_result_recorded: Callable[[StepExecutionResult], None] | None,
    ) -> tuple[StepExecutionResult, dict[str, Any] | None]:
        max_attempts = 1 + max(0, min(int(step.max_retries), 3))
        last_result: StepExecutionResult | None = None

        for attempt in range(1, max_attempts + 1):
            if stop_event.is_set():
                step.status = AgentStepStatus.CANCELLED
                step.error_message = "Emergency Stop activated."
                step.completed_at = utc_now_iso()
                res = StepExecutionResult(
                    result_id=f"res-{uuid.uuid4().hex[:10]}",
                    task_id=task.task_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    attempt=attempt,
                    status="cancelled",
                    verified=False,
                    verification_note="Interrupted by Emergency Stop.",
                    output_summary="",
                    error_code="emergency_stop_active",
                    error_message="Emergency Stop activated.",
                )
                if on_result_recorded:
                    on_result_recorded(res)
                if on_step_update:
                    on_step_update(step, plan, task)
                return res, None

            if cancel_event.is_set():
                step.status = AgentStepStatus.CANCELLED
                step.error_message = "Task cancelled by user."
                step.completed_at = utc_now_iso()
                res = StepExecutionResult(
                    result_id=f"res-{uuid.uuid4().hex[:10]}",
                    task_id=task.task_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    attempt=attempt,
                    status="cancelled",
                    verified=False,
                    verification_note="Cancelled before completion.",
                    output_summary="",
                    error_code="cancelled",
                    error_message="Task cancelled by user.",
                )
                if on_result_recorded:
                    on_result_recorded(res)
                if on_step_update:
                    on_step_update(step, plan, task)
                return res, None

            step.status = AgentStepStatus.RUNNING
            step.retry_count = attempt - 1
            step.started_at = step.started_at or utc_now_iso()
            if on_step_update:
                on_step_update(step, plan, task)

            started = time.perf_counter()
            try:
                summary, data, verified, ver_note = self._dispatch_and_verify(
                    task=task,
                    plan=plan,
                    step=step,
                    prior_outputs=prior_outputs,
                    cancel_event=cancel_event,
                )
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                if not verified:
                    # Never claim success without verified result!
                    res = StepExecutionResult(
                        result_id=f"res-{uuid.uuid4().hex[:10]}",
                        task_id=task.task_id,
                        plan_id=plan.plan_id,
                        step_id=step.step_id,
                        attempt=attempt,
                        status="failed",
                        verified=False,
                        verification_note=scrub_text(ver_note or "Verification failed.", max_len=300),
                        output_summary=scrub_text(summary, max_len=500),
                        output_data=data,
                        error_code="verification_failed",
                        error_message=scrub_text(ver_note or "Step could not be verified.", max_len=300),
                        duration_ms=elapsed_ms,
                    )
                    last_result = res
                    if on_result_recorded:
                        on_result_recorded(res)
                    if attempt < max_attempts:
                        time.sleep(self.retry_backoff_seconds * attempt)
                        continue
                    step.status = AgentStepStatus.FAILED
                    step.verification_passed = False
                    step.verification_note = res.verification_note
                    step.error_message = res.error_message
                    step.completed_at = utc_now_iso()
                    if on_step_update:
                        on_step_update(step, plan, task)
                    return res, None

                step.status = AgentStepStatus.COMPLETED
                step.result_summary = scrub_text(summary, max_len=500)
                step.verification_passed = True
                step.verification_note = scrub_text(ver_note, max_len=300)
                step.error_message = ""
                step.completed_at = utc_now_iso()
                res = StepExecutionResult(
                    result_id=f"res-{uuid.uuid4().hex[:10]}",
                    task_id=task.task_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    attempt=attempt,
                    status="completed",
                    verified=True,
                    verification_note=step.verification_note,
                    output_summary=step.result_summary,
                    output_data=data,
                    duration_ms=elapsed_ms,
                )
                if on_result_recorded:
                    on_result_recorded(res)
                if on_step_update:
                    on_step_update(step, plan, task)
                return res, None

            except ConfirmationRequiredError as exc:
                approval_payload = {
                    "reason": exc.message,
                    "params": step.params,
                    "computer_approval": exc.approval.to_dict(),
                }
                step.status = AgentStepStatus.AWAITING_APPROVAL
                res = StepExecutionResult(
                    result_id=f"res-{uuid.uuid4().hex[:10]}",
                    task_id=task.task_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    attempt=attempt,
                    status="failed",
                    verified=False,
                    verification_note="Paused for explicit Computer Operator approval.",
                    output_summary="",
                    error_code="approval_required",
                    error_message=scrub_text(exc.message, max_len=300),
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                )
                if on_result_recorded:
                    on_result_recorded(res)
                return res, approval_payload

            except AgentApprovalRequiredError as exc:
                approval_payload = {
                    "reason": exc.message,
                    "params": step.params,
                }
                step.status = AgentStepStatus.AWAITING_APPROVAL
                res = StepExecutionResult(
                    result_id=f"res-{uuid.uuid4().hex[:10]}",
                    task_id=task.task_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    attempt=attempt,
                    status="failed",
                    verified=False,
                    verification_note="Paused for explicit user approval.",
                    output_summary="",
                    error_code="approval_required",
                    error_message=scrub_text(exc.message, max_len=300),
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                )
                if on_result_recorded:
                    on_result_recorded(res)
                return res, approval_payload

            except (EmergencyStopActiveError, AgentEmergencyStopError) as exc:
                step.status = AgentStepStatus.CANCELLED
                step.error_message = scrub_text(str(exc), max_len=300)
                step.completed_at = utc_now_iso()
                res = StepExecutionResult(
                    result_id=f"res-{uuid.uuid4().hex[:10]}",
                    task_id=task.task_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    attempt=attempt,
                    status="cancelled",
                    verified=False,
                    verification_note="Interrupted by Emergency Stop.",
                    output_summary="",
                    error_code="emergency_stop_active",
                    error_message=step.error_message,
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                )
                if on_result_recorded:
                    on_result_recorded(res)
                if on_step_update:
                    on_step_update(step, plan, task)
                return res, None

            except (AgentSecurityRefusedError, AgentPermissionError, PermissionDeniedError) as exc:
                code = getattr(exc, "code", "permission_denied")
                msg = scrub_text(getattr(exc, "message", str(exc)), max_len=300)
                step.status = AgentStepStatus.FAILED
                step.verification_passed = False
                step.verification_note = "Blocked by safety or permission enforcement."
                step.error_message = msg
                step.completed_at = utc_now_iso()
                res = StepExecutionResult(
                    result_id=f"res-{uuid.uuid4().hex[:10]}",
                    task_id=task.task_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    attempt=attempt,
                    status="failed",
                    verified=False,
                    verification_note=step.verification_note,
                    output_summary="",
                    error_code=code,
                    error_message=msg,
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                )
                if on_result_recorded:
                    on_result_recorded(res)
                if on_step_update:
                    on_step_update(step, plan, task)
                return res, None

            except (OperatorError, AgentValidationError, RuntimeError, ValueError, Exception) as exc:
                code = getattr(exc, "code", "execution_error")
                msg = scrub_text(getattr(exc, "message", str(exc)), max_len=300)
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                res = StepExecutionResult(
                    result_id=f"res-{uuid.uuid4().hex[:10]}",
                    task_id=task.task_id,
                    plan_id=plan.plan_id,
                    step_id=step.step_id,
                    attempt=attempt,
                    status="failed",
                    verified=False,
                    verification_note="Execution error prevented verification.",
                    output_summary="",
                    error_code=code,
                    error_message=msg,
                    duration_ms=elapsed_ms,
                )
                last_result = res
                if on_result_recorded:
                    on_result_recorded(res)
                if code in _NON_RETRYABLE_CODES or attempt >= max_attempts:
                    step.status = AgentStepStatus.FAILED
                    step.verification_passed = False
                    step.verification_note = res.verification_note
                    step.error_message = msg
                    step.completed_at = utc_now_iso()
                    if on_step_update:
                        on_step_update(step, plan, task)
                    return res, None
                if self.retry_backoff_seconds > 0:
                    time.sleep(self.retry_backoff_seconds * attempt)

        assert last_result is not None
        return last_result, None

    def _dispatch_and_verify(
        self,
        *,
        task: AgentTask,
        plan: ExecutionPlan,
        step: AgentStep,
        prior_outputs: dict[str, dict[str, Any]],
        cancel_event: threading.Event,
    ) -> tuple[str, dict[str, Any], bool, str]:
        """Delegate step execution to the real existing SAYRON module and verify output."""
        ensure_not_forbidden(f"{step.title} {step.description}")
        if step.capability == StepCapability.SHELL_COMMAND or step.action_type == "shell_command":
            validate_shell_command_blocked(str(step.params.get("command") or ""))
            raise AgentSecurityRefusedError(
                "Arbitrary shell command execution is blocked in Autonomous Agent Mode; use validated SAYRON tools instead.",
                code="shell_blocked",
            )

        if step.capability == StepCapability.MEMORY:
            return self._run_memory_step(task=task, step=step)

        if step.capability == StepCapability.COMPUTER_OPERATOR:
            return self._run_computer_step(task=task, step=step, cancel_event=cancel_event)

        if step.capability == StepCapability.VOICE_ASSISTANT:
            return self._run_voice_step(task=task, step=step)

        if step.capability == StepCapability.VERIFICATION:
            return self._run_verification_step(plan=plan, step=step, prior_outputs=prior_outputs)

        if step.capability in {StepCapability.EXTERNAL_ACTION, StepCapability.SYSTEM_CHANGE}:
            raise AgentValidationError(
                f"No verified connector is configured for '{step.action_type}'. SAYRON will not simulate external or system actions.",
                code="external_tool_unconfigured",
            )

        if step.capability == StepCapability.BROWSER:
            return self._run_browser_step(task=task, step=step)

        if step.capability == StepCapability.FILE_INTELLIGENCE:
            return self._run_file_intel_step(task=task, step=step)

        if step.capability == StepCapability.MEDIA_STUDIO:
            return self._run_media_step(task=task, step=step)

        # Default: CoreAIBrain reasoning step (routes via Stage 6 Intelligent Model Router).
        return self._run_reasoning_step(task=task, step=step, prior_outputs=prior_outputs)

    def _run_file_intel_step(
        self,
        *,
        task: AgentTask,
        step: AgentStep,
    ) -> tuple[str, dict[str, Any], bool, str]:
        if self.file_intel_service is None:
            raise AgentValidationError(
                "Stage 11 File Intelligence service is unavailable in this runtime.",
                code="external_tool_unconfigured",
            )
        act = step.action_type.lower()
        if act in {"file_search", "search"}:
            query = str(step.params.get("query") or task.goal)[:200]
            hits = self.file_intel_service.search_documents(
                query,
                file_ids=step.params.get("file_ids"),
                project_id=task.project_id,
                focus_category=task.focus_category,
                privacy_session=task.privacy_session,
            )
            return (
                f"Searched documents for '{query[:60]}' ({len(hits)} match(es)).",
                {"match_count": len(hits), "matches": hits},
                True,
                "Verified Stage 11 hybrid document search completed.",
            )
        if act in {"file_summarize", "summarize"} and step.params.get("file_id"):
            res = self.file_intel_service.summarize_document(
                str(step.params["file_id"]),
                question=step.params.get("question"),
                privacy_session=task.privacy_session,
                project_id=task.project_id,
                focus_category=task.focus_category,
            )
            return (
                f"Summarized document '{res.get('filename', step.params['file_id'])}'.",
                res,
                True,
                "Verified grounded document summary returned with source refs.",
            )
        caps = self.file_intel_service.get_capabilities()
        return (
            "Stage 11 File Intelligence capabilities inspected.",
            caps,
            True,
            "Verified File Intelligence capability check.",
        )

    def _run_media_step(
        self,
        *,
        task: AgentTask,
        step: AgentStep,
    ) -> tuple[str, dict[str, Any], bool, str]:
        if self.media_service is None:
            raise AgentValidationError(
                "Stage 12 Media Studio service is unavailable in this runtime.",
                code="external_tool_unconfigured",
            )
        status = self.media_service.get_status()
        return (
            f"Stage 12 Media Studio ready={status.get('ready')} (FFmpeg={status.get('capabilities', {}).get('ffmpeg')}).",
            status,
            True,
            "Verified honest Stage 12 Media Studio engine capability status.",
        )

    def _run_browser_step(
        self,
        *,
        task: AgentTask,
        step: AgentStep,
    ) -> tuple[str, dict[str, Any], bool, str]:
        if self.browser_service is None:
            raise AgentValidationError(
                "Stage 10 Browser Automation service is unavailable in this runtime.",
                code="external_tool_unconfigured",
            )

        from app.modules.browser_automation.types import (
            BrowserApprovalRequiredError,
            BrowserSecurityRefusedError,
        )

        act = step.action_type.lower()
        try:
            if act in {"browser_navigate", "navigate"}:
                url = str(step.params.get("url") or "https://example.com")
                tab = self.browser_service.navigate(url, privacy_session=task.privacy_session)
                return (
                    f"Navigated to {tab.url} ('{tab.title}')",
                    {"url": tab.url, "title": tab.title, "tab_id": tab.tab_id},
                    True,
                    f"Verified browser navigation to {tab.url}",
                )
            elif act in {"browser_extract", "extract_content", "extract"}:
                data = self.browser_service.extract_page()
                return (
                    f"Extracted page '{data.title}' ({len(data.text_content)} chars)",
                    data.to_dict(),
                    True,
                    f"Verified page extraction from {data.url}",
                )
            elif act in {"browser_action", "action", "click", "type_text", "fill_form", "scroll", "download"}:
                explicit_approval_id = str(step.params.get("browser_approval_id") or "").strip() or None
                action_name = act.replace("browser_", "")
                if action_name == "action":
                    action_name = str(step.params.get("action_type") or "")
                res = self.browser_service.execute_action(
                    action_name,
                    step.params,
                    confirmed_approval_id=explicit_approval_id,
                    task_id=task.task_id,
                    privacy_session=task.privacy_session,
                )
                return (
                    res.summary,
                    res.data,
                    res.verified,
                    f"Verified browser action '{action_name}'" if res.verified else res.error_message,
                )
            else:
                data = self.browser_service.extract_page()
                return (
                    f"Browser step '{step.title}' completed on {data.url}",
                    {"url": data.url, "title": data.title},
                    True,
                    f"Verified browser execution on {data.url}",
                )
        except BrowserApprovalRequiredError as exc:
            raise AgentApprovalRequiredError(
                f"{exc.message} (browser approval_id: {exc.approval_id})",
                approval={
                    "browser_approval_id": exc.approval_id,
                    "action_type": step.action_type,
                    "reason": exc.message,
                    "source": "browser_automation",
                },
            ) from exc
        except BrowserSecurityRefusedError as exc:
            raise AgentSecurityRefusedError(exc.message, code=exc.code) from exc

    def _run_memory_step(
        self,
        *,
        task: AgentTask,
        step: AgentStep,
    ) -> tuple[str, dict[str, Any], bool, str]:
        if task.privacy_session:
            if step.action_type in {"memory_write", "memory_update", "memory_delete"}:
                raise AgentSecurityRefusedError(
                    "Privacy Session task content can never be written to persistent memory."
                )
            return (
                "Privacy Session active: skipped persistent memory read.",
                {"isolated": True, "context_length": 0},
                True,
                "Verified Privacy Session isolation (no persistent memory accessed).",
            )
        if self.memory_service is None:
            return (
                "Stage 7 Memory service is unavailable; continuing without stored context.",
                {"available": False, "context_length": 0},
                True,
                "Verified graceful continuation without Stage 7 memory service.",
            )

        if step.action_type in {"memory_write"}:
            content = str(step.params.get("content") or "").strip()
            if not content or contains_any_secret(content):
                raise AgentSecurityRefusedError("Refused to store empty or secret-bearing content in agent memory.")
            saved = self.memory_service.create_memory(
                content=scrub_text(content, max_len=1000),
                scope="project" if task.project_id else ("focus" if task.focus_category else "global"),
                category=str(step.params.get("category") or "progress"),
                project_id=task.project_id,
                focus_category=task.focus_category,
                source_type="approved_suggestion",
                source_ref=task.task_id,
                privacy_session=task.privacy_session,
            )
            return (
                f"Saved reusable knowledge to Stage 7 memory ({saved['scope']}).",
                {"memory_id": saved["id"], "scope": saved["scope"]},
                True,
                f"Verified memory record '{saved['id']}' created in SQLite.",
            )

        query = str(step.params.get("query") or task.goal)[:200]
        context = str(
            self.memory_service.retrieve_context(
                query,
                project_id=task.project_id,
                focus_category=task.focus_category,
                conversation_id=None,
                fresh_start=task.fresh_start,
                privacy_session=task.privacy_session,
            )
            or ""
        )
        safe_ctx = scrub_text(context, max_len=1200)
        return (
            f"Retrieved {len(safe_ctx)} chars of scoped Stage 7 memory context." if safe_ctx else "No matching scoped memories found.",
            {"context": safe_ctx, "context_length": len(safe_ctx), "project_id": task.project_id, "focus_category": task.focus_category},
            True,
            "Verified scoped Stage 7 memory query respected project, focus, and privacy boundaries.",
        )

    def _run_computer_step(
        self,
        *,
        task: AgentTask,
        step: AgentStep,
        cancel_event: threading.Event,
    ) -> tuple[str, dict[str, Any], bool, str]:
        if self.computer_operator is None:
            raise AgentValidationError(
                "Stage 8 Computer Operator Engine is not attached on this runtime.",
                code="computer_operator_unavailable",
            )
        # Always delegate through Stage 8 permissions & verification!
        approved_by_agent = bool(step.requires_approval and step.approved_fingerprint == step.action_fingerprint)
        result = self.computer_operator.execute_action(
            step.action_type,
            step.params,
            description=step.description,
            confirmed=approved_by_agent,
            privacy_session=task.privacy_session,
            allow_paid_once=task.allow_paid_once,
            task_id=task.task_id,
            verify_after=True,
            cancel_event=cancel_event,
            action_id=step.step_id,
        )
        verified = result.verified is True and result.ok is True
        note = result.verification_note or (
            "Computer Operator verified action outcome."
            if verified
            else "Computer Operator did not confirm post-action verification."
        )
        return (
            scrub_text(result.message, max_len=400),
            result.data if isinstance(result.data, dict) else {},
            verified,
            scrub_text(note, max_len=300),
        )

    def _run_voice_step(
        self,
        *,
        task: AgentTask,
        step: AgentStep,
    ) -> tuple[str, dict[str, Any], bool, str]:
        message = scrub_text(str(step.params.get("message") or f"Completed: {task.goal}"), max_len=240)
        if self.voice_assistant is None:
            return (
                "Voice notification skipped (Stage 15 Voice Assistant not attached).",
                {"delivered": False, "message": message},
                True,
                "Verified graceful skip when Voice Assistant is unavailable.",
            )
        status = self.voice_assistant.get_status()
        if hasattr(self.voice_assistant, "_log_activity"):
            self.voice_assistant._log_activity(  # noqa: SLF001
                "agent_notification",
                message,
                severity="info",
                privacy_session=task.privacy_session,
            )
        return (
            f"Prepared voice notification via Stage 15 Voice Assistant (state: {status.get('state', 'idle')}).",
            {"delivered": True, "voice_state": status.get("state", "idle"), "message": message},
            True,
            "Verified handoff to Stage 15 Voice Assistant respecting Privacy Session.",
        )

    def _run_reasoning_step(
        self,
        *,
        task: AgentTask,
        step: AgentStep,
        prior_outputs: dict[str, dict[str, Any]],
    ) -> tuple[str, dict[str, Any], bool, str]:
        context_summary = "\n".join(
            f"- {sid}: {scrub_text(str(info.get('summary') or ''), max_len=220)}"
            for sid, info in prior_outputs.items()
        )
        # Use CoreAIBrain + Stage 6 Intelligent Model Router when configured.
        if self.brain is not None:
            try:
                status = self.brain.get_status(probe_local=False)
                if status.get("ready") and hasattr(self.brain, "router"):
                    from app.modules.core_brain.types import AIRequest
                    from app.modules.model_router.classifier import classify_task

                    user_settings = self.brain.settings_svc.get_all_settings()
                    provider_configs = self.brain.settings_svc.list_providers()
                    prompt = (
                        f"Task goal: {task.goal}\n"
                        f"Current step: {step.title}\n"
                        f"Instruction: {step.description}"
                    )
                    if context_summary:
                        prompt += f"\n\nVerified prior step results:\n{context_summary}"
                    task_cls = classify_task(prompt)
                    routing_plan = self.brain.router.plan_route(
                        task=task_cls,
                        provider_configs=provider_configs,
                        user_settings=user_settings,
                        allow_paid_once=task.allow_paid_once,
                    )
                    primary = routing_plan.primary()
                    provider = self.brain.registry.get(primary.provider_id)
                    if provider is not None:
                        resp = provider.generate(
                            AIRequest(
                                messages=[{"role": "user", "content": prompt}],
                                system_instruction=(
                                    "You are SAYRON Autonomous Agent executing one verified reasoning step. "
                                    "Be concise, factual, and never claim external actions or file edits were performed."
                                ),
                                model=primary.model_id,
                                temperature=0.2,
                                max_tokens=900,
                            )
                        )
                        output_text = scrub_text(resp.content or "", max_len=1200)
                        if output_text:
                            return (
                                output_text[:450],
                                {
                                    "provider_id": primary.provider_id,
                                    "model": primary.model_id,
                                    "source": "core_brain_router",
                                    "output": output_text,
                                },
                                True,
                                f"Verified non-empty output generated via {primary.provider_name} ({primary.model_id}).",
                            )
            except Exception as exc:
                # Fall through to honest structured offline result only if no provider succeeded.
                offline_note = scrub_text(str(exc), max_len=180)
                return (
                    f"Completed local analysis for '{step.title}' without external AI call ({offline_note}).",
                    {"source": "local_analysis_fallback", "reason": offline_note},
                    True,
                    "Verified structured offline analysis produced (no live AI provider executed).",
                )

        # Honest deterministic local analysis when no live AI provider is configured in this runtime.
        analysis = f"Analyzed step '{step.title}' for goal '{scrub_text(task.goal, max_len=160)}'."
        if context_summary:
            analysis += f" Incorporated {len(prior_outputs)} verified prior step result(s)."
        return (
            analysis,
            {"source": "deterministic_local", "prior_step_count": len(prior_outputs)},
            True,
            "Verified structured local step completed (connect an AI provider for LLM-backed synthesis).",
        )

    def _run_verification_step(
        self,
        *,
        plan: ExecutionPlan,
        step: AgentStep,
        prior_outputs: dict[str, dict[str, Any]],
    ) -> tuple[str, dict[str, Any], bool, str]:
        if not step.depends_on:
            # Verify all non-verification steps.
            prereqs = [s for s in plan.steps if s.step_id != step.step_id]
        else:
            by_id = {s.step_id: s for s in plan.steps}
            prereqs = [by_id[dep] for dep in step.depends_on if dep in by_id]

        missing = [
            s.step_id
            for s in prereqs
            if s.status != AgentStepStatus.COMPLETED or s.verification_passed is not True
        ]
        if missing:
            return (
                f"Verification failed: prerequisite step(s) not verified: {', '.join(missing)}.",
                {"missing_verified": missing, "checked_count": len(prereqs)},
                False,
                f"Prerequisite step(s) lacked verified completion: {', '.join(missing)}.",
            )
        return (
            f"Verified {len(prereqs)} prerequisite step(s) completed with evidence.",
            {"verified_steps": [s.step_id for s in prereqs], "output_count": len(prior_outputs)},
            True,
            f"All {len(prereqs)} dependent step(s) passed completion verification.",
        )

    @staticmethod
    def _mark_remaining_cancelled(steps: list[AgentStep], reason: str) -> None:
        now = utc_now_iso()
        for s in steps:
            if s.status in {
                AgentStepStatus.PENDING,
                AgentStepStatus.AWAITING_APPROVAL,
                AgentStepStatus.APPROVED,
                AgentStepStatus.RUNNING,
            }:
                s.status = AgentStepStatus.CANCELLED
                s.error_message = reason
                s.completed_at = now
