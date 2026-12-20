"""Stage 13: Workflow persistence & execution history store (SQLite v10 + Privacy RAM store).

All SQLite queries are strictly parameterized. Privacy Session data NEVER touches disk.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from app.db.database import Database
from app.modules.workflow_automation.types import (
    ApprovalStatus,
    RiskLevel,
    RunStatus,
    StepRunRecord,
    StepRunStatus,
    TriggerType,
    WorkflowApprovalRecord,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowStatus,
    WorkflowStep,
    WorkflowTrigger,
    utc_now_iso,
)


def _loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except (TypeError, ValueError):
        return default


def _dumps(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False, default=str)


def _step_from_dict(d: dict[str, Any]) -> WorkflowStep:
    risk_raw = str(d.get("risk_level") or "low").lower()
    try:
        risk = RiskLevel(risk_raw)
    except ValueError:
        risk = RiskLevel.LOW
    return WorkflowStep(
        step_id=str(d.get("step_id") or ""),
        node_type=str(d.get("node_type") or ""),
        title=str(d.get("title") or ""),
        params=dict(d.get("params") or {}),
        depends_on=[str(x) for x in (d.get("depends_on") or [])],
        output_key=str(d.get("output_key") or ""),
        input_mapping={str(k): str(v) for k, v in (d.get("input_mapping") or {}).items()},
        condition=d.get("condition") if isinstance(d.get("condition"), dict) else None,
        true_branch=[str(x) for x in (d.get("true_branch") or [])],
        false_branch=[str(x) for x in (d.get("false_branch") or [])],
        max_iterations=int(d.get("max_iterations") or 1),
        max_retries=int(d.get("max_retries") or 1),
        timeout_seconds=float(d.get("timeout_seconds") or 30.0),
        parallel_group=str(d["parallel_group"]) if d.get("parallel_group") else None,
        risk_level=risk,
        requires_approval=bool(d.get("requires_approval")),
        approval_reason=str(d.get("approval_reason") or ""),
        action_fingerprint=str(d.get("action_fingerprint") or ""),
    )


class WorkflowHistoryStore:
    """Unified repository storing non-private workflows in SQLite v10 and privacy ones strictly in RAM."""

    def __init__(self, db: Database | None = None) -> None:
        self.db = db
        self._lock = threading.RLock()
        self._ram_workflows: dict[str, WorkflowDefinition] = {}
        self._ram_versions: dict[str, list[dict[str, Any]]] = {}
        self._ram_triggers: dict[str, WorkflowTrigger] = {}
        self._ram_runs: dict[str, WorkflowRun] = {}
        self._ram_approvals: dict[str, WorkflowApprovalRecord] = {}

    def _use_ram(self, privacy_session: bool) -> bool:
        return bool(privacy_session) or self.db is None

    # ------------------------------------------------------------------
    # Workflows & Versions
    # ------------------------------------------------------------------
    def save_workflow(self, wf: WorkflowDefinition, *, record_version: bool = True, note: str = "") -> None:
        if self._use_ram(wf.privacy_session):
            with self._lock:
                self._ram_workflows[wf.workflow_id] = wf
                if record_version:
                    self._ram_versions.setdefault(wf.workflow_id, []).append(
                        {
                            "workflow_id": wf.workflow_id,
                            "version": wf.version,
                            "snapshot": wf.to_dict(),
                            "note": note,
                            "created_at": utc_now_iso(),
                        }
                    )
            return

        assert self.db is not None
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO workflows (
                    workflow_id, name, description, version, status, steps_json,
                    variables_json, max_parallel, project_id, focus_category,
                    fresh_start, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workflow_id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    version = excluded.version,
                    status = excluded.status,
                    steps_json = excluded.steps_json,
                    variables_json = excluded.variables_json,
                    max_parallel = excluded.max_parallel,
                    project_id = excluded.project_id,
                    focus_category = excluded.focus_category,
                    fresh_start = excluded.fresh_start,
                    source = excluded.source,
                    updated_at = excluded.updated_at
                """,
                (
                    wf.workflow_id,
                    wf.name,
                    wf.description,
                    wf.version,
                    wf.status.value if isinstance(wf.status, WorkflowStatus) else str(wf.status),
                    _dumps([s.to_dict() for s in wf.steps]),
                    _dumps(wf.variables),
                    wf.max_parallel,
                    wf.project_id,
                    wf.focus_category,
                    1 if wf.fresh_start else 0,
                    wf.source,
                    wf.created_at,
                    wf.updated_at,
                ),
            )
            if record_version:
                conn.execute(
                    """
                    INSERT INTO workflow_versions (workflow_id, version, snapshot_json, note, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(workflow_id, version) DO UPDATE SET
                        snapshot_json = excluded.snapshot_json,
                        note = excluded.note
                    """,
                    (wf.workflow_id, wf.version, _dumps(wf.to_dict()), note, utc_now_iso()),
                )

    def _row_to_workflow(self, row: Any) -> WorkflowDefinition:
        status_raw = str(row["status"] or "draft")
        try:
            status = WorkflowStatus(status_raw)
        except ValueError:
            status = WorkflowStatus.DRAFT
        steps = [_step_from_dict(d) for d in _loads(row["steps_json"], [])]
        return WorkflowDefinition(
            workflow_id=str(row["workflow_id"]),
            name=str(row["name"]),
            description=str(row["description"] or ""),
            version=int(row["version"] or 1),
            status=status,
            steps=steps,
            variables=_loads(row["variables_json"], {}),
            max_parallel=int(row["max_parallel"] or 3),
            project_id=row["project_id"],
            focus_category=row["focus_category"],
            fresh_start=bool(row["fresh_start"]),
            privacy_session=False,
            source=str(row["source"] or "structured"),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def get_workflow(self, workflow_id: str, *, privacy_session: bool = False) -> WorkflowDefinition | None:
        with self._lock:
            if workflow_id in self._ram_workflows:
                wf = self._ram_workflows[workflow_id]
                if privacy_session or not wf.privacy_session:
                    return wf
        if privacy_session or self.db is None:
            return None
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM workflows WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
        return self._row_to_workflow(row) if row else None

    def list_workflows(
        self,
        *,
        project_id: str | None = None,
        focus_category: str | None = None,
        privacy_session: bool = False,
        limit: int = 100,
    ) -> list[WorkflowDefinition]:
        safe_limit = max(1, min(limit, 200))
        if privacy_session:
            with self._lock:
                items = [
                    wf
                    for wf in self._ram_workflows.values()
                    if wf.privacy_session
                    and (project_id is None or wf.project_id == project_id)
                    and (focus_category is None or wf.focus_category == focus_category)
                ]
            items.sort(key=lambda w: w.updated_at, reverse=True)
            return items[:safe_limit]

        results: list[WorkflowDefinition] = []
        if self.db is None:
            with self._lock:
                items = [
                    wf
                    for wf in self._ram_workflows.values()
                    if not wf.privacy_session
                    and (project_id is None or wf.project_id == project_id)
                    and (focus_category is None or wf.focus_category == focus_category)
                ]
            items.sort(key=lambda w: w.updated_at, reverse=True)
            return items[:safe_limit]

        clauses: list[str] = []
        params: list[Any] = []
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        if focus_category is not None:
            clauses.append("focus_category = ?")
            params.append(focus_category)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(safe_limit)
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM workflows {where} ORDER BY updated_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        results.extend(self._row_to_workflow(r) for r in rows)
        return results

    def delete_workflow(self, workflow_id: str, *, privacy_session: bool = False) -> bool:
        removed = False
        with self._lock:
            if workflow_id in self._ram_workflows:
                del self._ram_workflows[workflow_id]
                self._ram_versions.pop(workflow_id, None)
                for tid in [k for k, v in self._ram_triggers.items() if v.workflow_id == workflow_id]:
                    del self._ram_triggers[tid]
                for rid in [k for k, v in self._ram_runs.items() if v.workflow_id == workflow_id]:
                    del self._ram_runs[rid]
                for aid in [k for k, v in self._ram_approvals.items() if v.workflow_id == workflow_id]:
                    del self._ram_approvals[aid]
                removed = True
        if privacy_session or self.db is None:
            return removed
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM workflows WHERE workflow_id = ?", (workflow_id,))
            return removed or cur.rowcount > 0

    def list_versions(self, workflow_id: str, *, privacy_session: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            if workflow_id in self._ram_versions:
                return list(reversed(self._ram_versions[workflow_id]))
        if privacy_session or self.db is None:
            return []
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT workflow_id, version, snapshot_json, note, created_at
                FROM workflow_versions
                WHERE workflow_id = ?
                ORDER BY version DESC
                """,
                (workflow_id,),
            ).fetchall()
        return [
            {
                "workflow_id": str(r["workflow_id"]),
                "version": int(r["version"]),
                "snapshot": _loads(r["snapshot_json"], {}),
                "note": str(r["note"] or ""),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Triggers
    # ------------------------------------------------------------------
    def save_trigger(self, trg: WorkflowTrigger) -> None:
        if self._use_ram(trg.privacy_session):
            with self._lock:
                self._ram_triggers[trg.trigger_id] = trg
            return
        assert self.db is not None
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO workflow_triggers (
                    trigger_id, workflow_id, trigger_type, enabled, config_json,
                    last_fired_at, next_run_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trigger_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    config_json = excluded.config_json,
                    last_fired_at = excluded.last_fired_at,
                    next_run_at = excluded.next_run_at
                """,
                (
                    trg.trigger_id,
                    trg.workflow_id,
                    trg.trigger_type.value if isinstance(trg.trigger_type, TriggerType) else str(trg.trigger_type),
                    1 if trg.enabled else 0,
                    _dumps(trg.config),
                    trg.last_fired_at,
                    trg.next_run_at,
                    trg.created_at,
                ),
            )

    def _row_to_trigger(self, row: Any) -> WorkflowTrigger:
        return WorkflowTrigger(
            trigger_id=str(row["trigger_id"]),
            workflow_id=str(row["workflow_id"]),
            trigger_type=TriggerType(str(row["trigger_type"])),
            enabled=bool(row["enabled"]),
            config=_loads(row["config_json"], {}),
            last_fired_at=row["last_fired_at"],
            next_run_at=row["next_run_at"],
            privacy_session=False,
            created_at=str(row["created_at"]),
        )

    def list_triggers(self, *, workflow_id: str | None = None, privacy_session: bool = False) -> list[WorkflowTrigger]:
        if privacy_session:
            with self._lock:
                return [
                    t for t in self._ram_triggers.values()
                    if t.privacy_session and (workflow_id is None or t.workflow_id == workflow_id)
                ]
        if self.db is None:
            with self._lock:
                return [
                    t for t in self._ram_triggers.values()
                    if not t.privacy_session and (workflow_id is None or t.workflow_id == workflow_id)
                ]
        with self.db.connection() as conn:
            if workflow_id:
                rows = conn.execute(
                    "SELECT * FROM workflow_triggers WHERE workflow_id = ? ORDER BY created_at DESC",
                    (workflow_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM workflow_triggers ORDER BY created_at DESC"
                ).fetchall()
        return [self._row_to_trigger(r) for r in rows]

    def get_trigger(self, trigger_id: str, *, privacy_session: bool = False) -> WorkflowTrigger | None:
        with self._lock:
            if trigger_id in self._ram_triggers:
                t = self._ram_triggers[trigger_id]
                if privacy_session or not t.privacy_session:
                    return t
        if privacy_session or self.db is None:
            return None
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_triggers WHERE trigger_id = ?",
                (trigger_id,),
            ).fetchone()
        return self._row_to_trigger(row) if row else None

    def delete_trigger(self, trigger_id: str, *, privacy_session: bool = False) -> bool:
        removed = False
        with self._lock:
            if trigger_id in self._ram_triggers:
                del self._ram_triggers[trigger_id]
                removed = True
        if privacy_session or self.db is None:
            return removed
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM workflow_triggers WHERE trigger_id = ?", (trigger_id,))
            return removed or cur.rowcount > 0

    # ------------------------------------------------------------------
    # Runs & Step Runs
    # ------------------------------------------------------------------
    def save_run(self, run: WorkflowRun) -> None:
        if self._use_ram(run.privacy_session):
            with self._lock:
                self._ram_runs[run.run_id] = run
            return
        assert self.db is not None
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO workflow_runs (
                    run_id, workflow_id, workflow_name, workflow_version, status,
                    trigger_type, progress_pct, current_step_id, variables_json,
                    logs_json, error_message, project_id, focus_category,
                    fresh_start, started_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status = excluded.status,
                    progress_pct = excluded.progress_pct,
                    current_step_id = excluded.current_step_id,
                    variables_json = excluded.variables_json,
                    logs_json = excluded.logs_json,
                    error_message = excluded.error_message,
                    completed_at = excluded.completed_at
                """,
                (
                    run.run_id,
                    run.workflow_id,
                    run.workflow_name,
                    run.workflow_version,
                    run.status.value if isinstance(run.status, RunStatus) else str(run.status),
                    run.trigger_type,
                    run.progress_pct,
                    run.current_step_id,
                    _dumps(run.variables),
                    _dumps(run.logs),
                    run.error_message,
                    run.project_id,
                    run.focus_category,
                    1 if run.fresh_start else 0,
                    run.started_at,
                    run.completed_at,
                ),
            )
            for sr in run.step_results:
                conn.execute(
                    """
                    INSERT INTO workflow_step_runs (
                        run_id, step_id, node_type, title, status, attempt,
                        output_json, summary, verified, error_code, error_message,
                        duration_ms, started_at, completed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, step_id) DO UPDATE SET
                        status = excluded.status,
                        attempt = excluded.attempt,
                        output_json = excluded.output_json,
                        summary = excluded.summary,
                        verified = excluded.verified,
                        error_code = excluded.error_code,
                        error_message = excluded.error_message,
                        duration_ms = excluded.duration_ms,
                        started_at = excluded.started_at,
                        completed_at = excluded.completed_at
                    """,
                    (
                        run.run_id,
                        sr.step_id,
                        sr.node_type,
                        sr.title,
                        sr.status.value if isinstance(sr.status, StepRunStatus) else str(sr.status),
                        sr.attempt,
                        _dumps(sr.output),
                        sr.summary,
                        1 if sr.verified else 0,
                        sr.error_code,
                        sr.error_message,
                        sr.duration_ms,
                        sr.started_at,
                        sr.completed_at,
                    ),
                )

    def _row_to_run(self, row: Any, step_rows: list[Any]) -> WorkflowRun:
        steps = [
            StepRunRecord(
                step_id=str(s["step_id"]),
                node_type=str(s["node_type"]),
                title=str(s["title"]),
                status=StepRunStatus(str(s["status"])),
                attempt=int(s["attempt"] or 1),
                output=_loads(s["output_json"], {}),
                summary=str(s["summary"] or ""),
                verified=bool(s["verified"]),
                error_code=str(s["error_code"] or ""),
                error_message=str(s["error_message"] or ""),
                duration_ms=float(s["duration_ms"] or 0.0),
                started_at=s["started_at"],
                completed_at=s["completed_at"],
            )
            for s in step_rows
        ]
        return WorkflowRun(
            run_id=str(row["run_id"]),
            workflow_id=str(row["workflow_id"]),
            workflow_name=str(row["workflow_name"]),
            workflow_version=int(row["workflow_version"] or 1),
            status=RunStatus(str(row["status"])),
            trigger_type=str(row["trigger_type"] or "manual"),
            progress_pct=int(row["progress_pct"] or 0),
            current_step_id=row["current_step_id"],
            variables=_loads(row["variables_json"], {}),
            step_results=steps,
            logs=_loads(row["logs_json"], []),
            error_message=str(row["error_message"] or ""),
            project_id=row["project_id"],
            focus_category=row["focus_category"],
            fresh_start=bool(row["fresh_start"]),
            privacy_session=False,
            started_at=str(row["started_at"]),
            completed_at=row["completed_at"],
        )

    def get_run(self, run_id: str, *, privacy_session: bool = False) -> WorkflowRun | None:
        with self._lock:
            if run_id in self._ram_runs:
                r = self._ram_runs[run_id]
                if privacy_session or not r.privacy_session:
                    return r
        if privacy_session or self.db is None:
            return None
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)).fetchone()
            if not row:
                return None
            step_rows = conn.execute(
                "SELECT * FROM workflow_step_runs WHERE run_id = ? ORDER BY rowid ASC",
                (run_id,),
            ).fetchall()
        return self._row_to_run(row, step_rows)

    def list_runs(
        self,
        *,
        workflow_id: str | None = None,
        privacy_session: bool = False,
        limit: int = 50,
    ) -> list[WorkflowRun]:
        safe_limit = max(1, min(limit, 200))
        if privacy_session:
            with self._lock:
                runs = [
                    r for r in self._ram_runs.values()
                    if r.privacy_session and (workflow_id is None or r.workflow_id == workflow_id)
                ]
            runs.sort(key=lambda r: r.started_at, reverse=True)
            return runs[:safe_limit]
        if self.db is None:
            with self._lock:
                runs = [
                    r for r in self._ram_runs.values()
                    if not r.privacy_session and (workflow_id is None or r.workflow_id == workflow_id)
                ]
            runs.sort(key=lambda r: r.started_at, reverse=True)
            return runs[:safe_limit]
        with self.db.connection() as conn:
            if workflow_id:
                rows = conn.execute(
                    "SELECT * FROM workflow_runs WHERE workflow_id = ? ORDER BY started_at DESC LIMIT ?",
                    (workflow_id, safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM workflow_runs ORDER BY started_at DESC LIMIT ?",
                    (safe_limit,),
                ).fetchall()
            out: list[WorkflowRun] = []
            for row in rows:
                srows = conn.execute(
                    "SELECT * FROM workflow_step_runs WHERE run_id = ? ORDER BY rowid ASC",
                    (row["run_id"],),
                ).fetchall()
                out.append(self._row_to_run(row, srows))
        return out

    # ------------------------------------------------------------------
    # Approvals
    # ------------------------------------------------------------------
    def save_approval(self, rec: WorkflowApprovalRecord) -> None:
        if self._use_ram(rec.privacy_session):
            with self._lock:
                self._ram_approvals[rec.approval_id] = rec
            return
        assert self.db is not None
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO workflow_approvals (
                    approval_id, run_id, workflow_id, step_id, node_type, summary,
                    risk_level, reason, action_fingerprint, params_preview_json,
                    status, decision_note, created_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(approval_id) DO UPDATE SET
                    status = excluded.status,
                    decision_note = excluded.decision_note,
                    resolved_at = excluded.resolved_at
                """,
                (
                    rec.approval_id,
                    rec.run_id,
                    rec.workflow_id,
                    rec.step_id,
                    rec.node_type,
                    rec.summary,
                    rec.risk_level.value if isinstance(rec.risk_level, RiskLevel) else str(rec.risk_level),
                    rec.reason,
                    rec.action_fingerprint,
                    _dumps(rec.params_preview),
                    rec.status.value if isinstance(rec.status, ApprovalStatus) else str(rec.status),
                    rec.decision_note,
                    rec.created_at,
                    rec.resolved_at,
                ),
            )

    def _row_to_approval(self, row: Any) -> WorkflowApprovalRecord:
        return WorkflowApprovalRecord(
            approval_id=str(row["approval_id"]),
            run_id=str(row["run_id"]),
            workflow_id=str(row["workflow_id"]),
            step_id=str(row["step_id"]),
            node_type=str(row["node_type"]),
            summary=str(row["summary"]),
            risk_level=RiskLevel(str(row["risk_level"])),
            reason=str(row["reason"] or ""),
            action_fingerprint=str(row["action_fingerprint"]),
            params_preview=_loads(row["params_preview_json"], {}),
            status=ApprovalStatus(str(row["status"])),
            decision_note=str(row["decision_note"] or ""),
            privacy_session=False,
            created_at=str(row["created_at"]),
            resolved_at=row["resolved_at"],
        )

    def list_approvals(
        self,
        *,
        workflow_id: str | None = None,
        status: ApprovalStatus | None = None,
        privacy_session: bool = False,
    ) -> list[WorkflowApprovalRecord]:
        if privacy_session:
            with self._lock:
                items = [
                    a for a in self._ram_approvals.values()
                    if a.privacy_session
                    and (workflow_id is None or a.workflow_id == workflow_id)
                    and (status is None or a.status == status)
                ]
            items.sort(key=lambda a: a.created_at, reverse=True)
            return items
        if self.db is None:
            with self._lock:
                items = [
                    a for a in self._ram_approvals.values()
                    if not a.privacy_session
                    and (workflow_id is None or a.workflow_id == workflow_id)
                    and (status is None or a.status == status)
                ]
            items.sort(key=lambda a: a.created_at, reverse=True)
            return items
        clauses: list[str] = []
        params: list[Any] = []
        if workflow_id is not None:
            clauses.append("workflow_id = ?")
            params.append(workflow_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM workflow_approvals {where} ORDER BY created_at DESC",
                tuple(params),
            ).fetchall()
        return [self._row_to_approval(r) for r in rows]

    def cleanup_privacy_session(self) -> int:
        with self._lock:
            count = 0
            for k in [k for k, v in self._ram_workflows.items() if v.privacy_session]:
                del self._ram_workflows[k]
                self._ram_versions.pop(k, None)
                count += 1
            for k in [k for k, v in self._ram_triggers.items() if v.privacy_session]:
                del self._ram_triggers[k]
                count += 1
            for k in [k for k, v in self._ram_runs.items() if v.privacy_session]:
                del self._ram_runs[k]
                count += 1
            for k in [k for k, v in self._ram_approvals.items() if v.privacy_session]:
                del self._ram_approvals[k]
                count += 1
            return count
