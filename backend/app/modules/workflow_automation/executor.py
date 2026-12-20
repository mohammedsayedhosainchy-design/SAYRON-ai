"""Stage 13: Workflow Execution Engine — wave scheduling, branching, bounded loops, retries, timeouts, and module delegation."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from app.modules.workflow_automation.approval_manager import WorkflowApprovalManager
from app.modules.workflow_automation.node_registry import NodeRegistry
from app.modules.workflow_automation.safety import (
    ensure_safe_workflow_text,
    evaluate_condition,
    guard_untrusted_content,
    resolve_template_value,
    sanitize_params,
    scrub_text,
)
from app.modules.workflow_automation.types import (
    RunStatus,
    StepRunRecord,
    StepRunStatus,
    WorkflowApprovalRecord,
    WorkflowCancelledError,
    WorkflowDefinition,
    WorkflowEmergencyStopError,
    WorkflowRun,
    WorkflowSecurityError,
    WorkflowStep,
    WorkflowTimeoutError,
    utc_now_iso,
)
from app.modules.workflow_automation.validator import MAX_LOOP_ITERATIONS, group_execution_waves, validate_workflow


def _log(run: WorkflowRun, level: str, message: str, *, step_id: str | None = None) -> None:
    run.logs.append(
        {
            "timestamp": utc_now_iso(),
            "level": level,
            "step_id": step_id,
            "message": scrub_text(message, max_len=400),
        }
    )


class WorkflowExecutionEngine:
    """Executes validated Stage 13 workflows strictly through existing SAYRON modules."""

    def __init__(
        self,
        *,
        registry: NodeRegistry,
        approval_manager: WorkflowApprovalManager,
        brain: Any = None,
        memory_service: Any = None,
        computer_operator: Any = None,
        voice_assistant: Any = None,
        browser_service: Any = None,
        file_intel_service: Any = None,
        media_service: Any = None,
        agent_service: Any = None,
        custom_handlers: dict[str, Callable[[WorkflowStep, dict[str, Any], WorkflowRun], dict[str, Any]]] | None = None,
        retry_backoff_seconds: float = 0.02,
    ) -> None:
        self.registry = registry
        self.approval_manager = approval_manager
        self.brain = brain
        self.memory_service = memory_service
        self.computer_operator = computer_operator
        self.voice_assistant = voice_assistant
        self.browser_service = browser_service
        self.file_intel_service = file_intel_service
        self.media_service = media_service
        self.agent_service = agent_service
        self.custom_handlers = dict(custom_handlers or {})
        self.retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))

    def execute(
        self,
        *,
        wf: WorkflowDefinition,
        run: WorkflowRun,
        approvals: list[WorkflowApprovalRecord],
        stop_event: threading.Event,
        pause_event: threading.Event,
        cancel_event: threading.Event,
        on_progress: Callable[[WorkflowRun], None] | None = None,
        on_approval_created: Callable[[WorkflowApprovalRecord], None] | None = None,
    ) -> WorkflowRun:
        order = validate_workflow(wf, self.registry)
        waves = group_execution_waves(wf, order)
        by_id = {s.step_id: s for s in wf.steps}

        run.status = RunStatus.RUNNING
        run.variables = dict(wf.variables)
        context: dict[str, Any] = dict(run.variables)
        context["steps"] = {}
        context["run_id"] = run.run_id

        step_records: dict[str, StepRunRecord] = {
            s.step_id: StepRunRecord(step_id=s.step_id, node_type=s.node_type, title=s.title)
            for s in wf.steps
        }
        run.step_results = [step_records[sid] for sid in order]
        skipped_ids: set[str] = set()
        total = max(1, len(wf.steps))
        done_count = 0
        had_failure = False
        had_unavailable = False

        _log(run, "info", f"Started workflow '{wf.name}' v{wf.version} ({len(wf.steps)} steps).")
        if on_progress:
            on_progress(run)

        try:
            for wave in waves:
                self._check_controls(stop_event, pause_event, cancel_event, run, on_progress)

                runnable: list[WorkflowStep] = []
                for sid in wave:
                    step = by_id[sid]
                    if sid in skipped_ids:
                        rec = step_records[sid]
                        rec.status = StepRunStatus.SKIPPED
                        rec.summary = "Skipped due to conditional branch."
                        rec.completed_at = utc_now_iso()
                        done_count += 1
                        continue
                    if any(step_records[d].status in {StepRunStatus.FAILED, StepRunStatus.CANCELLED} for d in step.depends_on):
                        rec = step_records[sid]
                        rec.status = StepRunStatus.SKIPPED
                        rec.summary = "Skipped because a dependency did not succeed."
                        rec.completed_at = utc_now_iso()
                        done_count += 1
                        continue
                    runnable.append(step)

                if not runnable:
                    run.progress_pct = min(100, int((done_count / total) * 100))
                    if on_progress:
                        on_progress(run)
                    continue

                can_parallel = (
                    len(runnable) > 1
                    and wf.max_parallel > 1
                    and all((self.registry.get(s.node_type).safe_parallel if self.registry.get(s.node_type) else False) for s in runnable)
                    and all(not s.requires_approval for s in runnable)
                )

                if can_parallel:
                    workers = min(wf.max_parallel, len(runnable))
                    _log(run, "info", f"Executing {len(runnable)} independent steps in parallel (limit={workers}).")
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        futures = {
                            pool.submit(
                                self._run_single_step,
                                wf=wf,
                                step=step,
                                rec=step_records[step.step_id],
                                context=dict(context),
                                run=run,
                                approvals=approvals,
                                stop_event=stop_event,
                                cancel_event=cancel_event,
                                on_approval_created=on_approval_created,
                            ): step
                            for step in runnable
                        }
                        for fut in as_completed(futures):
                            step = futures[fut]
                            outcome = fut.result()
                            done_count += 1
                            self._apply_step_outcome(step, outcome, context, run, skipped_ids)
                            if outcome.status == StepRunStatus.FAILED:
                                had_failure = True
                            elif outcome.status == StepRunStatus.UNAVAILABLE:
                                had_unavailable = True
                            elif outcome.status == StepRunStatus.AWAITING_APPROVAL:
                                run.status = RunStatus.AWAITING_APPROVAL
                                run.current_step_id = step.step_id
                                run.progress_pct = min(99, int((done_count / total) * 100))
                                if on_progress:
                                    on_progress(run)
                                return run
                else:
                    for step in runnable:
                        self._check_controls(stop_event, pause_event, cancel_event, run, on_progress)
                        run.current_step_id = step.step_id
                        outcome = self._run_single_step(
                            wf=wf,
                            step=step,
                            rec=step_records[step.step_id],
                            context=context,
                            run=run,
                            approvals=approvals,
                            stop_event=stop_event,
                            cancel_event=cancel_event,
                            on_approval_created=on_approval_created,
                        )
                        done_count += 1
                        self._apply_step_outcome(step, outcome, context, run, skipped_ids)
                        if outcome.status == StepRunStatus.FAILED:
                            had_failure = True
                        elif outcome.status == StepRunStatus.UNAVAILABLE:
                            had_unavailable = True
                        elif outcome.status == StepRunStatus.AWAITING_APPROVAL:
                            run.status = RunStatus.AWAITING_APPROVAL
                            run.current_step_id = step.step_id
                            run.progress_pct = min(99, int((done_count / total) * 100))
                            if on_progress:
                                on_progress(run)
                            return run

                run.progress_pct = min(100, int((done_count / total) * 100))
                if on_progress:
                    on_progress(run)

            run.current_step_id = None
            run.progress_pct = 100
            if had_failure:
                any_completed = any(r.status == StepRunStatus.COMPLETED for r in run.step_results)
                run.status = RunStatus.PARTIAL if any_completed else RunStatus.FAILED
                _log(run, "warning", f"Workflow finished with status '{run.status.value}'.")
            elif had_unavailable:
                run.status = RunStatus.PARTIAL
                _log(run, "warning", "Workflow completed with one or more unavailable connectors.")
            else:
                run.status = RunStatus.COMPLETED
                _log(run, "info", f"Workflow '{wf.name}' completed successfully.")
            run.completed_at = utc_now_iso()
            if on_progress:
                on_progress(run)
            return run

        except WorkflowEmergencyStopError as exc:
            run.status = RunStatus.EMERGENCY_STOPPED
            run.error_message = exc.message
            run.completed_at = utc_now_iso()
            _log(run, "warning", exc.message)
            if on_progress:
                on_progress(run)
            return run
        except WorkflowCancelledError as exc:
            run.status = RunStatus.CANCELLED
            run.error_message = exc.message
            run.completed_at = utc_now_iso()
            _log(run, "warning", exc.message)
            if on_progress:
                on_progress(run)
            return run

    def _check_controls(
        self,
        stop_event: threading.Event,
        pause_event: threading.Event,
        cancel_event: threading.Event,
        run: WorkflowRun,
        on_progress: Callable[[WorkflowRun], None] | None,
    ) -> None:
        if stop_event.is_set():
            raise WorkflowEmergencyStopError()
        if cancel_event.is_set():
            raise WorkflowCancelledError()
        while pause_event.is_set():
            if run.status != RunStatus.PAUSED:
                run.status = RunStatus.PAUSED
                _log(run, "info", "Workflow execution paused.")
                if on_progress:
                    on_progress(run)
            if stop_event.is_set():
                raise WorkflowEmergencyStopError()
            if cancel_event.is_set():
                raise WorkflowCancelledError()
            time.sleep(0.05)
        if run.status == RunStatus.PAUSED:
            run.status = RunStatus.RUNNING
            _log(run, "info", "Workflow execution resumed.")
            if on_progress:
                on_progress(run)

    def _apply_step_outcome(
        self,
        step: WorkflowStep,
        rec: StepRunRecord,
        context: dict[str, Any],
        run: WorkflowRun,
        skipped_ids: set[str],
    ) -> None:
        if rec.status == StepRunStatus.COMPLETED:
            context["steps"][step.step_id] = rec.output
            if step.output_key:
                context[step.output_key] = rec.output
                run.variables[step.output_key] = rec.output
            if step.node_type == "set_variable":
                var_name = str(rec.output.get("name") or "")
                if var_name:
                    context[var_name] = rec.output.get("value")
                    run.variables[var_name] = rec.output.get("value")
            if step.node_type == "condition":
                matched = bool(rec.output.get("matched"))
                skip_list = step.false_branch if matched else step.true_branch
                skipped_ids.update(skip_list)

    def _run_single_step(
        self,
        *,
        wf: WorkflowDefinition,
        step: WorkflowStep,
        rec: StepRunRecord,
        context: dict[str, Any],
        run: WorkflowRun,
        approvals: list[WorkflowApprovalRecord],
        stop_event: threading.Event,
        cancel_event: threading.Event,
        on_approval_created: Callable[[WorkflowApprovalRecord], None] | None,
    ) -> StepRunRecord:
        started = time.perf_counter()
        rec.started_at = utc_now_iso()
        rec.status = StepRunStatus.RUNNING

        resolved_params = resolve_template_value(step.params, context)
        if not isinstance(resolved_params, dict):
            resolved_params = {}
        for target_key, expr in (step.input_mapping or {}).items():
            resolved_params[target_key] = resolve_template_value(expr, context)

        try:
            ensure_safe_workflow_text(str(resolved_params))
        except WorkflowSecurityError as exc:
            rec.status = StepRunStatus.FAILED
            rec.error_code = exc.code
            rec.error_message = exc.message
            rec.duration_ms = (time.perf_counter() - started) * 1000.0
            rec.completed_at = utc_now_iso()
            _log(run, "error", exc.message, step_id=step.step_id)
            return rec

        # Approval gate bound to exact SHA-256 fingerprint.
        if step.requires_approval and not self.approval_manager.is_approved_for_step(
            approvals, workflow_id=wf.workflow_id, step=step
        ):
            appr = self.approval_manager.create_request(
                run_id=run.run_id,
                workflow_id=wf.workflow_id,
                step=step,
                resolved_params=resolved_params,
                privacy_session=wf.privacy_session,
            )
            approvals.append(appr)
            if on_approval_created:
                on_approval_created(appr)
            rec.status = StepRunStatus.AWAITING_APPROVAL
            rec.summary = f"Approval required ({appr.risk_level.value}): {appr.reason}"
            rec.duration_ms = (time.perf_counter() - started) * 1000.0
            _log(run, "warning", rec.summary, step_id=step.step_id)
            return rec

        attempts = max(1, step.max_retries + 1)
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            if stop_event.is_set():
                raise WorkflowEmergencyStopError()
            if cancel_event.is_set():
                raise WorkflowCancelledError()
            rec.attempt = attempt
            try:
                output = self._invoke_with_timeout(step, resolved_params, context, run, step.timeout_seconds)
                if output.get("unavailable"):
                    rec.status = StepRunStatus.UNAVAILABLE
                    rec.output = sanitize_params(output)
                    rec.summary = scrub_text(str(output.get("message") or "Required integration is unavailable."))
                    rec.verified = False
                else:
                    rec.status = StepRunStatus.COMPLETED
                    rec.output = output
                    rec.summary = scrub_text(str(output.get("summary") or f"Completed {step.node_type}."))
                    rec.verified = True
                rec.duration_ms = (time.perf_counter() - started) * 1000.0
                rec.completed_at = utc_now_iso()
                _log(run, "info", f"[{step.step_id}] {rec.summary}", step_id=step.step_id)
                return rec
            except WorkflowSecurityError as exc:
                last_exc = exc
                break
            except Exception as exc:
                last_exc = exc
                _log(run, "warning", f"[{step.step_id}] Attempt {attempt}/{attempts} failed: {exc}", step_id=step.step_id)
                if attempt < attempts and self.retry_backoff_seconds > 0:
                    time.sleep(self.retry_backoff_seconds * attempt)

        rec.status = StepRunStatus.FAILED
        rec.error_code = getattr(last_exc, "code", type(last_exc).__name__ if last_exc else "step_failed")
        rec.error_message = scrub_text(str(last_exc or "Step failed."))
        rec.summary = rec.error_message
        rec.duration_ms = (time.perf_counter() - started) * 1000.0
        rec.completed_at = utc_now_iso()
        return rec

    def _invoke_with_timeout(
        self,
        step: WorkflowStep,
        params: dict[str, Any],
        context: dict[str, Any],
        run: WorkflowRun,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(self._dispatch_node, step, params, context, run)
            try:
                return fut.result(timeout=timeout_seconds)
            except TimeoutError as exc:
                raise WorkflowTimeoutError(f"Step '{step.step_id}' exceeded timeout of {timeout_seconds:.1f}s.") from exc

    def _dispatch_node(
        self,
        step: WorkflowStep,
        params: dict[str, Any],
        context: dict[str, Any],
        run: WorkflowRun,
    ) -> dict[str, Any]:
        nt = step.node_type
        if nt in self.custom_handlers:
            return self.custom_handlers[nt](step, params, run)

        # --- Control Flow ---
        if nt == "condition":
            matched = evaluate_condition(step.condition or params.get("condition"), context)
            return {"matched": matched, "summary": f"Condition evaluated to {matched}."}
        if nt == "loop":
            items = params.get("items") or []
            if not isinstance(items, list):
                items = [items]
            cap = min(step.max_iterations, MAX_LOOP_ITERATIONS)
            limited = items[:cap]
            return {
                "items": limited,
                "iteration_count": len(limited),
                "capped": len(items) > cap,
                "summary": f"Bounded loop processed {len(limited)} item(s) (cap={cap}).",
            }
        if nt == "set_variable":
            name = str(params.get("name") or "").strip()
            value = params.get("value")
            return {"name": name, "value": value, "summary": f"Set variable '{name}'."}

        # --- Communication Drafts vs Approval-Gated External Actions ---
        if nt == "draft_email":
            return {
                "draft_type": "email",
                "to": str(params.get("to") or ""),
                "subject": str(params.get("subject") or ""),
                "body": scrub_text(str(params.get("body") or ""), max_len=2000),
                "summary": f"Prepared email draft: {params.get('subject') or 'Untitled'}.",
            }
        if nt == "draft_message":
            return {
                "draft_type": "message",
                "recipient": str(params.get("recipient") or ""),
                "body": scrub_text(str(params.get("body") or ""), max_len=2000),
                "summary": "Prepared message draft locally (not sent).",
            }
        if nt in {"send_email", "send_message", "publish_content", "submit_form", "make_payment", "account_settings", "webhook_action", "invoke_integration"}:
            return {
                "unavailable": True,
                "message": f"Action '{nt}' is approved, but no external connector is configured in this environment.",
            }

        # --- AI & Reasoning ---
        if nt in {"ai_prompt", "text_generate", "summarize", "classify", "extract", "translate"}:
            source_text = str(params.get("prompt") or params.get("text") or "")
            if self.brain is not None and hasattr(self.brain, "process_message"):
                try:
                    resp = self.brain.process_message(
                        source_text,
                        privacy_session=run.privacy_session,
                        project_id=run.project_id,
                    )
                    reply = str(resp.get("reply") or resp.get("content") or resp) if isinstance(resp, dict) else str(resp)
                    return {"text": scrub_text(reply, max_len=4000), "summary": f"Completed {nt} via CoreAIBrain."}
                except Exception as exc:
                    return {"text": scrub_text(source_text, max_len=1000), "warning": str(exc), "summary": f"Fallback text returned for {nt}."}
            # Honest deterministic offline summary/processing when no LLM provider is attached
            if nt == "summarize":
                snippet = scrub_text(source_text, max_len=360)
                return {"text": snippet, "engine": "local_extractive", "summary": f"Summarized text locally ({len(snippet)} chars)."}
            return {"text": scrub_text(source_text, max_len=1000), "engine": "local_passthrough", "summary": f"No live AI model configured; processed {nt} locally."}

        # --- File & Document (Stage 11) ---
        if nt == "file_search":
            if self.file_intel_service is None:
                return {"unavailable": True, "message": "Stage 11 File Intelligence service is not attached."}
            res = self.file_intel_service.search_documents(
                str(params.get("query") or ""),
                project_id=run.project_id,
                focus_category=run.focus_category,
                privacy_session=run.privacy_session,
            )
            matches = res.get("results") or [] if isinstance(res, dict) else list(res)
            return {
                "matches": matches,
                "match_count": len(matches),
                "summary": f"Found {len(matches)} matching document chunk(s).",
            }
        if nt in {"file_read", "file_extract"}:
            if self.file_intel_service is None:
                return {"unavailable": True, "message": "Stage 11 File Intelligence service is not attached."}
            doc = self.file_intel_service.inspect_file(str(params.get("file_id") or ""))
            text = str(doc.get("sanitized_text") or "")
            guarded, flagged = guard_untrusted_content("document", text)
            return {"document": doc, "text": guarded, "prompt_injection_flagged": flagged, "summary": f"Inspected file '{doc.get('filename')}'."}
        if nt == "file_analyze":
            if self.file_intel_service is None:
                return {"unavailable": True, "message": "Stage 11 File Intelligence service is not attached."}
            file_ids = params.get("file_ids") or []
            res = self.file_intel_service.analyze_multiple(file_ids, question=str(params.get("question") or "Summarize key points"))
            return {"analysis": res, "summary": f"Analyzed {len(file_ids)} document(s)."}
        if nt == "file_create":
            if self.file_intel_service is None:
                return {"unavailable": True, "message": "Stage 11 File Intelligence service is not attached."}
            res = self.file_intel_service.create_document(
                filename=str(params.get("filename") or "workflow_output.txt"),
                doc_format=str(params.get("doc_format") or "txt"),
                title=str(params.get("title") or "Workflow Output"),
                content=str(params.get("content") or ""),
                privacy_session=run.privacy_session,
            )
            return {"file": res, "summary": f"Created document '{params.get('filename')}'."}
        if nt == "file_delete":
            if self.file_intel_service is None:
                return {"unavailable": True, "message": "Stage 11 File Intelligence service is not attached."}
            rec = self.file_intel_service.request_delete_file(str(params.get("file_id") or ""))
            return {"approval": rec.to_dict() if hasattr(rec, "to_dict") else rec, "summary": "Requested Stage 11 deletion approval."}
        if nt in {"file_organize", "file_overwrite"}:
            return {"unavailable": True, "message": f"File action '{nt}' requires explicit Stage 11 target configuration."}

        # --- Browser (Stage 10) ---
        if nt in {"browser_open", "browser_navigate"}:
            if self.browser_service is None:
                return {"unavailable": True, "message": "Stage 10 Browser Automation service is not attached."}
            url = str(params.get("url") or "")
            tab = self.browser_service.navigate(url, privacy_session=run.privacy_session)
            return {"tab": tab.to_dict() if hasattr(tab, "to_dict") else tab, "url": url, "summary": f"Navigated to {url}."}
        if nt == "browser_extract":
            if self.browser_service is None:
                return {"unavailable": True, "message": "Stage 10 Browser Automation service is not attached."}
            ext = self.browser_service.extract_page()
            raw = getattr(ext, "text", "") if not isinstance(ext, dict) else ext.get("text", "")
            guarded, flagged = guard_untrusted_content("webpage", str(raw))
            return {"text": guarded, "prompt_injection_flagged": flagged, "summary": "Extracted sanitized webpage content."}
        if nt == "browser_search":
            if self.browser_service is None:
                return {"unavailable": True, "message": "Stage 10 Browser Automation service is not attached."}
            task = self.browser_service.run_browser_task(
                str(params.get("instruction") or ""),
                url=params.get("url"),
                privacy_session=run.privacy_session,
                project_id=run.project_id,
                focus_category=run.focus_category,
            )
            return {"task": task.to_dict() if hasattr(task, "to_dict") else task, "summary": "Completed Stage 10 browser task."}
        if nt in {"browser_download", "browser_interact"}:
            if self.browser_service is None:
                return {"unavailable": True, "message": "Stage 10 Browser Automation service is not attached."}
            action_type = "download" if nt == "browser_download" else str(params.get("action_type") or "click")
            res = self.browser_service.execute_action(action_type, params, privacy_session=run.privacy_session)
            return {"result": res.to_dict() if hasattr(res, "to_dict") else res, "summary": f"Executed browser action '{action_type}'."}

        # --- Media (Stage 12) ---
        if nt == "media_image_analyze":
            if self.media_service is None:
                return {"unavailable": True, "message": "Stage 12 Media Studio service is not attached."}
            return {"analysis": self.media_service.analyze_image(str(params.get("asset_id") or "")), "summary": "Analyzed image via Stage 12."}
        if nt == "media_image_process":
            if self.media_service is None:
                return {"unavailable": True, "message": "Stage 12 Media Studio service is not attached."}
            return {"job": self.media_service.process_image(str(params.get("asset_id") or ""), **{k: v for k, v in params.items() if k != "asset_id"}), "summary": "Processed image via Stage 12."}
        if nt == "media_audio_transcribe":
            if self.media_service is None:
                return {"unavailable": True, "message": "Stage 12 Media Studio service is not attached."}
            return {"job": self.media_service.transcribe_audio(str(params.get("asset_id") or ""), language=str(params.get("language") or "auto")), "summary": "Transcribed audio via Stage 12."}
        if nt == "media_tts":
            if self.media_service is None:
                return {"unavailable": True, "message": "Stage 12 Media Studio service is not attached."}
            return {"job": self.media_service.synthesize_tts(str(params.get("text") or ""), language=str(params.get("language") or "en")), "summary": "Synthesized speech via Stage 12."}
        if nt == "media_video_analyze":
            if self.media_service is None:
                return {"unavailable": True, "message": "Stage 12 Media Studio service is not attached."}
            return {"analysis": self.media_service.analyze_video(str(params.get("asset_id") or "")), "summary": "Analyzed video via Stage 12."}
        if nt == "media_video_frames":
            if self.media_service is None:
                return {"unavailable": True, "message": "Stage 12 Media Studio service is not attached."}
            return {"job": self.media_service.extract_video_frames(str(params.get("asset_id") or "")), "summary": "Extracted video frames via Stage 12."}
        if nt == "media_convert":
            if self.media_service is None:
                return {"unavailable": True, "message": "Stage 12 Media Studio service is not attached."}
            return {"job": self.media_service.process_video(str(params.get("asset_id") or ""), operation="convert"), "summary": "Converted media via Stage 12."}

        # --- Computer Ops (Stage 8) ---
        if nt in {"computer_launch_app", "computer_action", "computer_capture_screen"}:
            if self.computer_operator is None:
                return {"unavailable": True, "message": "Stage 8 Computer Operator is not attached."}
            action_name = "capture_screen" if nt == "computer_capture_screen" else ("launch_app" if nt == "computer_launch_app" else str(params.get("action_type") or ""))
            res = self.computer_operator.execute_action(action_name, params, privacy_session=run.privacy_session)
            return {"result": res, "summary": f"Completed Stage 8 action '{action_name}'."}

        # --- Memory, Voice & Agent ---
        if nt == "memory_read":
            if self.memory_service is None or run.fresh_start or run.privacy_session:
                return {"context": "", "matches": [], "summary": "Memory skipped (unavailable or isolated by Fresh Start / Privacy Session)."}
            res = self.memory_service.search_memories(
                str(params.get("query") or ""),
                project_id=run.project_id,
                focus_category=run.focus_category,
            )
            matches = res if isinstance(res, list) else res.get("results", [])
            ctx = "\n".join(str(m.get("content", "")) for m in matches[:5] if isinstance(m, dict))
            return {"matches": matches, "context": ctx, "summary": f"Retrieved {len(matches)} scoped memory entry(ies)."}
        if nt == "memory_write":
            if self.memory_service is None or run.privacy_session:
                return {"unavailable": True, "message": "Memory write skipped (unavailable or Privacy Session active)."}
            rec = self.memory_service.create_memory(
                content=scrub_text(str(params.get("content") or ""), max_len=1000),
                scope="project" if run.project_id else "global",
                project_id=run.project_id,
                focus_category=run.focus_category,
                privacy_session=run.privacy_session,
            )
            return {"memory": rec, "summary": "Saved scoped memory entry."}
        if nt == "voice_notify":
            if self.voice_assistant is None:
                return {"unavailable": True, "message": "Stage 15 Voice Assistant is not attached."}
            msg = scrub_text(str(params.get("message") or ""), max_len=300)
            if hasattr(self.voice_assistant, "synthesize"):
                self.voice_assistant.synthesize(msg)
            return {"message": msg, "summary": f"Sent voice notification: {msg[:60]}"}
        if nt == "agent_delegate":
            if self.agent_service is None:
                return {"unavailable": True, "message": "Stage 9 Autonomous Agent service is not attached."}
            task = self.agent_service.create_task(
                goal=str(params.get("goal") or ""),
                project_id=run.project_id,
                focus_category=run.focus_category,
                fresh_start=run.fresh_start,
                privacy_session=run.privacy_session,
            )
            return {"task": task.to_dict() if hasattr(task, "to_dict") else task, "summary": "Created delegated Stage 9 Agent task."}

        return {"unavailable": True, "message": f"No handler implemented for node_type '{nt}'."}
