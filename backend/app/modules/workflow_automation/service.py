"""Stage 13: WorkflowAutomationService — high-level orchestrator for workflows, triggers, runs, approvals, and Emergency Stop."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime
from typing import Any, Callable

from app.db.database import Database
from app.modules.workflow_automation.approval_manager import WorkflowApprovalManager
from app.modules.workflow_automation.executor import WorkflowExecutionEngine
from app.modules.workflow_automation.history import WorkflowHistoryStore
from app.modules.workflow_automation.node_registry import NodeRegistry
from app.modules.workflow_automation.safety import ensure_safe_workflow_text, sanitize_params, scrub_text
from app.modules.workflow_automation.scheduler import ForegroundScheduler
from app.modules.workflow_automation.templates import get_builtin_templates
from app.modules.workflow_automation.trigger_manager import TriggerManager
from app.modules.workflow_automation.types import (
    ApprovalStatus,
    RunStatus,
    TriggerType,
    WorkflowApprovalRecord,
    WorkflowDefinition,
    WorkflowEmergencyStopError,
    WorkflowNotFoundError,
    WorkflowRun,
    WorkflowStatus,
    WorkflowStep,
    WorkflowTrigger,
    WorkflowValidationError,
    utc_now_iso,
)
from app.modules.workflow_automation.validator import validate_workflow


def _build_steps_from_raw(raw_steps: list[dict[str, Any]]) -> list[WorkflowStep]:
    steps: list[WorkflowStep] = []
    for idx, item in enumerate(raw_steps or []):
        sid = str(item.get("step_id") or f"s{idx + 1}").strip()
        steps.append(
            WorkflowStep(
                step_id=sid,
                node_type=str(item.get("node_type") or "ai_prompt").strip().lower(),
                title=str(item.get("title") or sid).strip(),
                params=dict(item.get("params") or {}),
                depends_on=[str(d) for d in (item.get("depends_on") or [])],
                output_key=str(item.get("output_key") or ""),
                input_mapping={str(k): str(v) for k, v in (item.get("input_mapping") or {}).items()},
                condition=item.get("condition") if isinstance(item.get("condition"), dict) else None,
                true_branch=[str(b) for b in (item.get("true_branch") or [])],
                false_branch=[str(b) for b in (item.get("false_branch") or [])],
                max_iterations=int(item.get("max_iterations") or 1),
                max_retries=int(item.get("max_retries") or 1),
                timeout_seconds=float(item.get("timeout_seconds") or 30.0),
                parallel_group=str(item["parallel_group"]) if item.get("parallel_group") else None,
            )
        )
    return steps


class WorkflowAutomationService:
    """Thread-safe service coordinating Stage 13 Advanced Workflow Automation Engine."""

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
        agent_service: Any = None,
        custom_handlers: dict[str, Callable[[WorkflowStep, dict[str, Any], WorkflowRun], dict[str, Any]]] | None = None,
    ) -> None:
        self.db = db
        self.brain = brain
        self.memory_service = memory_service
        self.computer_operator = computer_operator
        self.voice_assistant = voice_assistant
        self.browser_service = browser_service
        self.file_intel_service = file_intel_service
        self.media_service = media_service
        self.agent_service = agent_service

        self.registry = NodeRegistry()
        self.trigger_manager = TriggerManager()
        self.scheduler = ForegroundScheduler()
        self.approval_manager = WorkflowApprovalManager()
        self.history = WorkflowHistoryStore(db=db)
        self.executor = WorkflowExecutionEngine(
            registry=self.registry,
            approval_manager=self.approval_manager,
            brain=brain,
            memory_service=memory_service,
            computer_operator=computer_operator,
            voice_assistant=voice_assistant,
            browser_service=browser_service,
            file_intel_service=file_intel_service,
            media_service=media_service,
            agent_service=agent_service,
            custom_handlers=custom_handlers,
        )

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._emergency_stopped = False
        self._pause_events: dict[str, threading.Event] = {}
        self._cancel_events: dict[str, threading.Event] = {}

    # ------------------------------------------------------------------
    # Status, Node Catalog & Templates
    # ------------------------------------------------------------------
    def get_status(self) -> dict[str, Any]:
        return {
            "active": True,
            "stage": 13,
            "emergency_stopped": self._emergency_stopped,
            "node_count": len(self.registry.list_nodes()),
            "template_count": len(get_builtin_templates()),
            "scheduler": self.scheduler.status(),
            "integrations": {
                "core_brain": self.brain is not None,
                "memory_knowledge": self.memory_service is not None,
                "computer_operator": self.computer_operator is not None,
                "browser_automation": self.browser_service is not None,
                "file_intelligence": self.file_intel_service is not None,
                "media_studio": self.media_service is not None,
                "voice_assistant": self.voice_assistant is not None,
                "autonomous_agent": self.agent_service is not None,
                "email_connector": False,
                "messaging_connector": False,
                "payment_connector": False,
            },
        }

    def list_nodes(self) -> list[dict[str, Any]]:
        return self.registry.list_nodes()

    def list_templates(self) -> list[dict[str, Any]]:
        return [t.to_dict() for t in get_builtin_templates()]

    # ------------------------------------------------------------------
    # Emergency Stop
    # ------------------------------------------------------------------
    def emergency_stop(self) -> dict[str, Any]:
        with self._lock:
            self._emergency_stopped = True
            self._stop_event.set()
            for ev in self._cancel_events.values():
                ev.set()
        pending = self.history.list_approvals(status=ApprovalStatus.PENDING, privacy_session=False) + self.history.list_approvals(status=ApprovalStatus.PENDING, privacy_session=True)
        invalidated = self.approval_manager.invalidate_all_pending(pending, reason="Emergency Stop activated.")
        for rec in invalidated:
            self.history.save_approval(rec)
        # Cascade to connected engines without letting one failure block stop.
        for svc in (self.agent_service, self.browser_service, self.computer_operator, self.voice_assistant):
            if svc is not None:
                for method_name in ("emergency_stop", "interrupt"):
                    fn = getattr(svc, method_name, None)
                    if callable(fn):
                        try:
                            fn()
                        except Exception:
                            pass
                        break
        return {"emergency_stopped": True, "invalidated_approvals": len(invalidated)}

    def reset_emergency_stop(self) -> dict[str, Any]:
        with self._lock:
            self._emergency_stopped = False
            self._stop_event.clear()
        return {"emergency_stopped": False}

    # ------------------------------------------------------------------
    # Workflow CRUD, Duplicate, Versioning & Validation
    # ------------------------------------------------------------------
    def create_workflow(
        self,
        *,
        name: str,
        steps: list[dict[str, Any]],
        description: str = "",
        variables: dict[str, Any] | None = None,
        status: str = "draft",
        max_parallel: int = 3,
        project_id: str | None = None,
        focus_category: str | None = None,
        fresh_start: bool = False,
        privacy_session: bool = False,
        source: str = "structured",
    ) -> WorkflowDefinition:
        try:
            wf_status = WorkflowStatus(str(status or "draft").strip().lower())
        except ValueError:
            wf_status = WorkflowStatus.DRAFT
        wf = WorkflowDefinition(
            workflow_id=f"wf-{uuid.uuid4().hex[:12]}",
            name=scrub_text(name, max_len=160).strip(),
            description=scrub_text(description, max_len=600).strip(),
            version=1,
            status=wf_status,
            steps=_build_steps_from_raw(steps),
            variables=sanitize_params(variables or {}),
            max_parallel=max_parallel,
            project_id=project_id,
            focus_category=focus_category,
            fresh_start=bool(fresh_start),
            privacy_session=bool(privacy_session),
            source=source,
            created_at=utc_now_iso(),
            updated_at=utc_now_iso(),
        )
        validate_workflow(wf, self.registry)
        self.history.save_workflow(wf, record_version=True, note="Initial version")
        return wf

    def create_from_natural_language(
        self,
        prompt: str,
        *,
        name: str | None = None,
        project_id: str | None = None,
        focus_category: str | None = None,
        fresh_start: bool = False,
        privacy_session: bool = False,
    ) -> WorkflowDefinition:
        clean_prompt = scrub_text(prompt, max_len=1200).strip()
        if not clean_prompt:
            raise WorkflowValidationError("Workflow instruction cannot be empty.")
        ensure_safe_workflow_text(clean_prompt)

        lower = clean_prompt.lower()
        steps: list[dict[str, Any]] = []
        if any(k in lower for k in ("website", "browse", "url", "research", "webpage", "http")):
            url = "https://example.com"
            for tok in clean_prompt.split():
                if tok.startswith("http://") or tok.startswith("https://"):
                    url = tok.rstrip(".,;")
                    break
            steps.append({"step_id": "s1", "node_type": "browser_navigate", "title": "Open website", "params": {"url": url}})
            steps.append({"step_id": "s2", "node_type": "browser_extract", "title": "Extract webpage", "depends_on": ["s1"], "params": {}})
            steps.append({"step_id": "s3", "node_type": "summarize", "title": "Summarize findings", "depends_on": ["s2"], "params": {"text": "{{steps.s2.text}}"}})
            if any(k in lower for k in ("save", "report", "document", "file")):
                steps.append({"step_id": "s4", "node_type": "file_create", "title": "Save report", "depends_on": ["s3"], "params": {"filename": "research_report.md", "doc_format": "md", "title": "Research Report", "content": "{{steps.s3.text}}"}})
        elif any(k in lower for k in ("document", "pdf", "file", "download", "organize", "folder")):
            steps.append({"step_id": "s1", "node_type": "file_search", "title": "Search matching files", "params": {"query": clean_prompt[:80]}})
            steps.append({"step_id": "s2", "node_type": "summarize", "title": "Summarize results", "depends_on": ["s1"], "params": {"text": "{{steps.s1.summary}}"}})
            if any(k in lower for k in ("report", "create", "save")):
                steps.append({"step_id": "s3", "node_type": "file_create", "title": "Create report", "depends_on": ["s2"], "params": {"filename": "document_report.md", "doc_format": "md", "title": "Document Report", "content": "{{steps.s2.text}}"}})
            else:
                steps.append({"step_id": "s3", "node_type": "draft_message", "title": "Draft summary note", "depends_on": ["s2"], "params": {"body": "{{steps.s2.text}}"}})
        elif any(k in lower for k in ("image", "video", "audio", "media", "batch")):
            steps.append({"step_id": "s1", "node_type": "loop", "title": "Iterate media items (bounded)", "params": {"items": "{{items}}"}, "max_iterations": 10})
            steps.append({"step_id": "s2", "node_type": "draft_message", "title": "Draft batch summary", "depends_on": ["s1"], "params": {"body": "Queued {{steps.s1.iteration_count}} media item(s)."}})
        else:
            steps.append({"step_id": "s1", "node_type": "ai_prompt", "title": "Analyze instruction", "params": {"prompt": clean_prompt}})
            steps.append({"step_id": "s2", "node_type": "draft_message", "title": "Prepare output draft", "depends_on": ["s1"], "params": {"body": "{{steps.s1.text}}"}})

        if any(k in lower for k in ("send email", "email client", "mail to")):
            last_id = steps[-1]["step_id"]
            steps.append({"step_id": f"s{len(steps) + 1}", "node_type": "send_email", "title": "Send email (approval required)", "depends_on": [last_id], "params": {"to": "recipient@example.com", "subject": "SAYRON Workflow Output", "body": f"{{{{steps.{last_id}.summary}}}}"}})

        wf_name = (name or clean_prompt[:56]).strip()
        return self.create_workflow(
            name=wf_name,
            description=clean_prompt,
            steps=steps,
            variables={"source_prompt": clean_prompt},
            project_id=project_id,
            focus_category=focus_category,
            fresh_start=fresh_start,
            privacy_session=privacy_session,
            source="natural_language",
        )

    def get_workflow(self, workflow_id: str, *, privacy_session: bool = False) -> WorkflowDefinition:
        wf = self.history.get_workflow(workflow_id, privacy_session=privacy_session)
        if wf is None:
            raise WorkflowNotFoundError(f"Workflow '{workflow_id}' not found.")
        return wf

    def list_workflows(
        self,
        *,
        project_id: str | None = None,
        focus_category: str | None = None,
        privacy_session: bool = False,
        limit: int = 100,
    ) -> list[WorkflowDefinition]:
        return self.history.list_workflows(
            project_id=project_id,
            focus_category=focus_category,
            privacy_session=privacy_session,
            limit=limit,
        )

    def update_workflow(
        self,
        workflow_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        status: str | None = None,
        steps: list[dict[str, Any]] | None = None,
        variables: dict[str, Any] | None = None,
        max_parallel: int | None = None,
        privacy_session: bool = False,
        note: str = "Updated workflow",
    ) -> WorkflowDefinition:
        wf = self.get_workflow(workflow_id, privacy_session=privacy_session)
        material_change = False
        if name is not None:
            wf.name = scrub_text(name, max_len=160).strip()
        if description is not None:
            wf.description = scrub_text(description, max_len=600).strip()
        if status is not None:
            try:
                wf.status = WorkflowStatus(str(status).strip().lower())
            except ValueError as exc:
                raise WorkflowValidationError(f"Invalid workflow status '{status}'.") from exc
        if steps is not None:
            wf.steps = _build_steps_from_raw(steps)
            material_change = True
        if variables is not None:
            wf.variables = sanitize_params(variables)
            material_change = True
        if max_parallel is not None:
            wf.max_parallel = max_parallel

        validate_workflow(wf, self.registry)
        wf.version += 1
        wf.updated_at = utc_now_iso()
        self.history.save_workflow(wf, record_version=True, note=note)

        # Material edits invalidate prior approvals so stale approvals cannot authorize changed steps.
        if material_change:
            existing = self.history.list_approvals(workflow_id=wf.workflow_id, privacy_session=wf.privacy_session)
            for rec in self.approval_manager.invalidate_for_workflow(
                existing, wf.workflow_id, reason="Workflow modified; re-approval required."
            ):
                self.history.save_approval(rec)
        return wf

    def delete_workflow(self, workflow_id: str, *, privacy_session: bool = False) -> bool:
        return self.history.delete_workflow(workflow_id, privacy_session=privacy_session)

    def duplicate_workflow(self, workflow_id: str, *, new_name: str | None = None, privacy_session: bool = False) -> WorkflowDefinition:
        src = self.get_workflow(workflow_id, privacy_session=privacy_session)
        return self.create_workflow(
            name=new_name or f"{src.name} (Copy)",
            description=src.description,
            steps=[s.to_dict() for s in src.steps],
            variables=dict(src.variables),
            status="draft",
            max_parallel=src.max_parallel,
            project_id=src.project_id,
            focus_category=src.focus_category,
            fresh_start=src.fresh_start,
            privacy_session=src.privacy_session,
            source="duplicate",
        )

    def validate_by_id(self, workflow_id: str, *, privacy_session: bool = False) -> dict[str, Any]:
        wf = self.get_workflow(workflow_id, privacy_session=privacy_session)
        order = validate_workflow(wf, self.registry)
        return {
            "valid": True,
            "execution_order": order,
            "approval_required_steps": [s.step_id for s in wf.steps if s.requires_approval],
        }

    def list_versions(self, workflow_id: str, *, privacy_session: bool = False) -> list[dict[str, Any]]:
        return self.history.list_versions(workflow_id, privacy_session=privacy_session)

    def restore_version(self, workflow_id: str, version: int, *, privacy_session: bool = False) -> WorkflowDefinition:
        versions = self.history.list_versions(workflow_id, privacy_session=privacy_session)
        target = next((v for v in versions if int(v["version"]) == int(version)), None)
        if not target:
            raise WorkflowNotFoundError(f"Version {version} not found for workflow '{workflow_id}'.")
        snap = target["snapshot"]
        return self.update_workflow(
            workflow_id,
            name=snap.get("name"),
            description=snap.get("description"),
            steps=snap.get("steps"),
            variables=snap.get("variables"),
            max_parallel=snap.get("max_parallel"),
            privacy_session=privacy_session,
            note=f"Restored from v{version}",
        )

    # ------------------------------------------------------------------
    # Triggers & Scheduler
    # ------------------------------------------------------------------
    def add_trigger(
        self,
        workflow_id: str,
        *,
        trigger_type: str,
        config: dict[str, Any] | None = None,
        enabled: bool = True,
        privacy_session: bool = False,
    ) -> WorkflowTrigger:
        wf = self.get_workflow(workflow_id, privacy_session=privacy_session)
        trg = self.trigger_manager.build_trigger(
            workflow_id=wf.workflow_id,
            trigger_type=trigger_type,
            config=config,
            enabled=enabled,
            privacy_session=wf.privacy_session,
        )
        self.history.save_trigger(trg)
        return trg

    def list_triggers(self, workflow_id: str | None = None, *, privacy_session: bool = False) -> list[WorkflowTrigger]:
        return self.history.list_triggers(workflow_id=workflow_id, privacy_session=privacy_session)

    def delete_trigger(self, trigger_id: str, *, privacy_session: bool = False) -> bool:
        return self.history.delete_trigger(trigger_id, privacy_session=privacy_session)

    def fire_trigger(
        self,
        trigger_id: str,
        *,
        payload: dict[str, Any] | None = None,
        privacy_session: bool = False,
    ) -> WorkflowRun:
        trg = self.history.get_trigger(trigger_id, privacy_session=privacy_session)
        if not trg:
            raise WorkflowNotFoundError(f"Trigger '{trigger_id}' not found.")
        self.trigger_manager.mark_fired(trg)
        self.history.save_trigger(trg)
        return self.execute_workflow(
            trg.workflow_id,
            trigger_type=trg.trigger_type.value,
            runtime_variables=sanitize_params(payload or {}),
            privacy_session=trg.privacy_session or privacy_session,
        )

    def dispatch_event(
        self,
        trigger_type: str,
        payload: dict[str, Any],
        *,
        privacy_session: bool = False,
    ) -> list[WorkflowRun]:
        tt = TriggerType(str(trigger_type).strip().lower())
        triggers = self.history.list_triggers(privacy_session=privacy_session)
        runs: list[WorkflowRun] = []
        for trg in triggers:
            if self.trigger_manager.matches_event(trg, trigger_type=tt, payload=payload):
                self.trigger_manager.mark_fired(trg)
                self.history.save_trigger(trg)
                runs.append(
                    self.execute_workflow(
                        trg.workflow_id,
                        trigger_type=tt.value,
                        runtime_variables=sanitize_params(payload),
                        privacy_session=trg.privacy_session or privacy_session,
                    )
                )
        return runs

    def run_due_scheduled_triggers(self, *, now: datetime | None = None, privacy_session: bool = False) -> list[WorkflowRun]:
        triggers = self.history.list_triggers(privacy_session=privacy_session)
        due = self.scheduler.collect_due_triggers(triggers, now=now)
        runs: list[WorkflowRun] = []
        for trg in due:
            self.trigger_manager.mark_fired(trg, now=now)
            self.history.save_trigger(trg)
            runs.append(
                self.execute_workflow(
                    trg.workflow_id,
                    trigger_type=trg.trigger_type.value,
                    privacy_session=trg.privacy_session or privacy_session,
                )
            )
        return runs

    # ------------------------------------------------------------------
    # Execution, Controls & Approvals
    # ------------------------------------------------------------------
    def execute_workflow(
        self,
        workflow_id: str,
        *,
        trigger_type: str = "manual",
        runtime_variables: dict[str, Any] | None = None,
        privacy_session: bool = False,
        _cascade_depth: int = 0,
    ) -> WorkflowRun:
        if self._emergency_stopped:
            raise WorkflowEmergencyStopError()
        wf = self.get_workflow(workflow_id, privacy_session=privacy_session)
        run = WorkflowRun(
            run_id=f"wrun-{uuid.uuid4().hex[:12]}",
            workflow_id=wf.workflow_id,
            workflow_name=wf.name,
            workflow_version=wf.version,
            status=RunStatus.QUEUED,
            trigger_type=trigger_type,
            variables={**wf.variables, **sanitize_params(runtime_variables or {})},
            project_id=wf.project_id,
            focus_category=wf.focus_category,
            fresh_start=wf.fresh_start,
            privacy_session=wf.privacy_session,
            started_at=utc_now_iso(),
        )
        pause_ev = threading.Event()
        cancel_ev = threading.Event()
        with self._lock:
            self._pause_events[run.run_id] = pause_ev
            self._cancel_events[run.run_id] = cancel_ev

        approvals = self.history.list_approvals(workflow_id=wf.workflow_id, privacy_session=wf.privacy_session)
        self.history.save_run(run)
        try:
            run = self.executor.execute(
                wf=wf,
                run=run,
                approvals=approvals,
                stop_event=self._stop_event,
                pause_event=pause_ev,
                cancel_event=cancel_ev,
                on_progress=self.history.save_run,
                on_approval_created=self.history.save_approval,
            )
        finally:
            with self._lock:
                self._pause_events.pop(run.run_id, None)
                self._cancel_events.pop(run.run_id, None)

        # Chain workflow_complete triggers with bounded cascade depth (no infinite loops).
        if run.status == RunStatus.COMPLETED and _cascade_depth < 3:
            for trg in self.history.list_triggers(privacy_session=wf.privacy_session):
                if self.trigger_manager.matches_event(
                    trg,
                    trigger_type=TriggerType.WORKFLOW_COMPLETE,
                    payload={"workflow_id": wf.workflow_id, "run_id": run.run_id},
                ) and trg.workflow_id != wf.workflow_id:
                    self.trigger_manager.mark_fired(trg)
                    self.history.save_trigger(trg)
                    self.execute_workflow(
                        trg.workflow_id,
                        trigger_type=TriggerType.WORKFLOW_COMPLETE.value,
                        runtime_variables={"parent_run_id": run.run_id, "parent_workflow_id": wf.workflow_id},
                        privacy_session=trg.privacy_session or wf.privacy_session,
                        _cascade_depth=_cascade_depth + 1,
                    )
        return run

    def pause_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            ev = self._pause_events.get(run_id)
            if ev is None:
                return {"ok": False, "paused": False, "note": "Run is not currently executing."}
            ev.set()
        return {"ok": True, "paused": True}

    def resume_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            ev = self._pause_events.get(run_id)
            if ev is None:
                return {"ok": False, "paused": False, "note": "Run is not currently executing."}
            ev.clear()
        return {"ok": True, "paused": False}

    def cancel_run(self, run_id: str, *, privacy_session: bool = False) -> dict[str, Any]:
        with self._lock:
            ev = self._cancel_events.get(run_id)
            if ev is not None:
                ev.set()
                return {"ok": True, "cancelled": True}
        run = self.history.get_run(run_id, privacy_session=privacy_session)
        if run and run.status in {RunStatus.QUEUED, RunStatus.PAUSED, RunStatus.AWAITING_APPROVAL}:
            run.status = RunStatus.CANCELLED
            run.completed_at = utc_now_iso()
            self.history.save_run(run)
            return {"ok": True, "cancelled": True}
        return {"ok": False, "cancelled": False}

    def resolve_approval(
        self,
        approval_id: str,
        *,
        approved: bool,
        decision_note: str = "",
        privacy_session: bool = False,
    ) -> WorkflowApprovalRecord:
        all_apprs = self.history.list_approvals(privacy_session=privacy_session)
        rec = self.approval_manager.find_or_raise(all_apprs, approval_id)
        self.approval_manager.resolve(rec, approved=approved, decision_note=decision_note)
        self.history.save_approval(rec)
        return rec

    def list_runs(self, workflow_id: str | None = None, *, privacy_session: bool = False, limit: int = 50) -> list[WorkflowRun]:
        return self.history.list_runs(workflow_id=workflow_id, privacy_session=privacy_session, limit=limit)

    def get_run(self, run_id: str, *, privacy_session: bool = False) -> WorkflowRun:
        run = self.history.get_run(run_id, privacy_session=privacy_session)
        if not run:
            raise WorkflowNotFoundError(f"Workflow run '{run_id}' not found.")
        return run

    def list_approvals(
        self,
        *,
        workflow_id: str | None = None,
        pending_only: bool = False,
        privacy_session: bool = False,
    ) -> list[WorkflowApprovalRecord]:
        return self.history.list_approvals(
            workflow_id=workflow_id,
            status=ApprovalStatus.PENDING if pending_only else None,
            privacy_session=privacy_session,
        )

    def cleanup_privacy_session(self) -> int:
        return self.history.cleanup_privacy_session()
