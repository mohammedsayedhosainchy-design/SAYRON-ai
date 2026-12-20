"""Stage 13 Advanced Workflow Automation FastAPI endpoints (authenticated via X-SAYRON-Token)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.modules.workflow_automation.types import WorkflowError

router = APIRouter(prefix="/api/v1/workflows", tags=["workflow-automation"])


def _error_response(request: Request, exc: WorkflowError) -> JSONResponse:
    payload: dict[str, Any] = {
        "code": exc.code,
        "message": exc.message,
        "request_id": getattr(request.state, "request_id", None),
    }
    return JSONResponse(status_code=exc.status_code, content={"ok": False, "error": payload})


class CreateWorkflowRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    description: str = Field(default="", max_length=600)
    steps: list[dict[str, Any]] = Field(default_factory=list)
    variables: dict[str, Any] = Field(default_factory=dict)
    status: str = Field(default="draft", max_length=24)
    max_parallel: int = Field(default=3, ge=1, le=5)
    project_id: str | None = Field(default=None, max_length=80)
    focus_category: str | None = Field(default=None, max_length=40)
    fresh_start: bool = False
    privacy_session: bool = False
    source: str = Field(default="structured", max_length=40)


class CreateFromPromptRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=1200)
    name: str | None = Field(default=None, max_length=160)
    project_id: str | None = Field(default=None, max_length=80)
    focus_category: str | None = Field(default=None, max_length=40)
    fresh_start: bool = False
    privacy_session: bool = False


class UpdateWorkflowRequest(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=600)
    status: str | None = Field(default=None, max_length=24)
    steps: list[dict[str, Any]] | None = None
    variables: dict[str, Any] | None = None
    max_parallel: int | None = Field(default=None, ge=1, le=5)
    privacy_session: bool = False
    note: str = Field(default="Updated workflow", max_length=200)


class DuplicateWorkflowRequest(BaseModel):
    new_name: str | None = Field(default=None, max_length=160)
    privacy_session: bool = False


class RunWorkflowRequest(BaseModel):
    trigger_type: str = Field(default="manual", max_length=32)
    variables: dict[str, Any] = Field(default_factory=dict)
    privacy_session: bool = False


class ResolveApprovalRequest(BaseModel):
    approved: bool
    decision_note: str = Field(default="", max_length=240)
    privacy_session: bool = False


class CreateTriggerRequest(BaseModel):
    trigger_type: str = Field(..., min_length=1, max_length=32)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    privacy_session: bool = False


class FireTriggerRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)
    privacy_session: bool = False


class DispatchEventRequest(BaseModel):
    trigger_type: str = Field(..., min_length=1, max_length=32)
    payload: dict[str, Any] = Field(default_factory=dict)
    privacy_session: bool = False


# ------------------------------------------------------------------
# Static routes MUST appear before parameterized /{wf_id} routes
# ------------------------------------------------------------------
@router.get("/status")
async def get_status(request: Request) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    return {"ok": True, "status": svc.get_status()}


@router.get("/nodes")
async def list_nodes(request: Request) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    nodes = svc.list_nodes()
    return {"ok": True, "nodes": nodes, "count": len(nodes)}


@router.get("/templates")
async def list_templates(request: Request) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    templates = svc.list_templates()
    return {"ok": True, "templates": templates, "count": len(templates)}


@router.get("/approvals")
async def list_approvals(
    request: Request,
    pending_only: bool = Query(default=False),
    privacy_session: bool = Query(default=False),
) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    items = svc.list_approvals(pending_only=pending_only, privacy_session=privacy_session)
    return {"ok": True, "approvals": [a.to_dict() for a in items], "count": len(items)}


@router.post("/approvals/{approval_id}")
async def resolve_approval(request: Request, approval_id: str, body: ResolveApprovalRequest) -> Any:
    svc = request.app.state.workflow_automation
    try:
        rec = svc.resolve_approval(
            approval_id,
            approved=body.approved,
            decision_note=body.decision_note,
            privacy_session=body.privacy_session,
        )
        return {"ok": True, "approval": rec.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.get("/runs")
async def list_all_runs(
    request: Request,
    privacy_session: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    runs = svc.list_runs(privacy_session=privacy_session, limit=limit)
    return {"ok": True, "runs": [r.to_dict() for r in runs], "count": len(runs)}


@router.get("/runs/{run_id}")
async def get_run(request: Request, run_id: str, privacy_session: bool = Query(default=False)) -> Any:
    svc = request.app.state.workflow_automation
    try:
        run = svc.get_run(run_id, privacy_session=privacy_session)
        return {"ok": True, "run": run.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.post("/runs/{run_id}/pause")
async def pause_run(request: Request, run_id: str) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    return svc.pause_run(run_id)


@router.post("/runs/{run_id}/resume")
async def resume_run(request: Request, run_id: str) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    return svc.resume_run(run_id)


@router.post("/runs/{run_id}/cancel")
async def cancel_run(request: Request, run_id: str, privacy_session: bool = Query(default=False)) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    return svc.cancel_run(run_id, privacy_session=privacy_session)


@router.post("/from-prompt")
async def create_from_prompt(request: Request, body: CreateFromPromptRequest) -> Any:
    svc = request.app.state.workflow_automation
    try:
        wf = svc.create_from_natural_language(
            body.prompt,
            name=body.name,
            project_id=body.project_id,
            focus_category=body.focus_category,
            fresh_start=body.fresh_start,
            privacy_session=body.privacy_session,
        )
        return {"ok": True, "workflow": wf.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.post("/emergency-stop")
async def emergency_stop(request: Request) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    return {"ok": True, **svc.emergency_stop()}


@router.post("/emergency-stop/reset")
async def reset_emergency_stop(request: Request) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    return {"ok": True, **svc.reset_emergency_stop()}


@router.post("/events/dispatch")
async def dispatch_event(request: Request, body: DispatchEventRequest) -> Any:
    svc = request.app.state.workflow_automation
    try:
        runs = svc.dispatch_event(body.trigger_type, body.payload, privacy_session=body.privacy_session)
        return {"ok": True, "runs": [r.to_dict() for r in runs], "count": len(runs)}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.post("/webhooks/{trigger_id}")
async def webhook_trigger(request: Request, trigger_id: str, body: FireTriggerRequest) -> Any:
    svc = request.app.state.workflow_automation
    try:
        run = svc.fire_trigger(trigger_id, payload=body.payload, privacy_session=body.privacy_session)
        return {"ok": True, "run": run.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.post("/triggers/{trigger_id}/fire")
async def fire_trigger(request: Request, trigger_id: str, body: FireTriggerRequest) -> Any:
    svc = request.app.state.workflow_automation
    try:
        run = svc.fire_trigger(trigger_id, payload=body.payload, privacy_session=body.privacy_session)
        return {"ok": True, "run": run.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.delete("/triggers/{trigger_id}")
async def delete_trigger(request: Request, trigger_id: str, privacy_session: bool = Query(default=False)) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    deleted = svc.delete_trigger(trigger_id, privacy_session=privacy_session)
    return {"ok": True, "deleted": deleted}


# ------------------------------------------------------------------
# Collection & parameterized /{wf_id} routes
# ------------------------------------------------------------------
@router.post("")
async def create_workflow(request: Request, body: CreateWorkflowRequest) -> Any:
    svc = request.app.state.workflow_automation
    try:
        wf = svc.create_workflow(
            name=body.name,
            description=body.description,
            steps=body.steps,
            variables=body.variables,
            status=body.status,
            max_parallel=body.max_parallel,
            project_id=body.project_id,
            focus_category=body.focus_category,
            fresh_start=body.fresh_start,
            privacy_session=body.privacy_session,
            source=body.source,
        )
        return {"ok": True, "workflow": wf.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.get("")
async def list_workflows(
    request: Request,
    project_id: str | None = Query(default=None),
    focus_category: str | None = Query(default=None),
    privacy_session: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    items = svc.list_workflows(
        project_id=project_id,
        focus_category=focus_category,
        privacy_session=privacy_session,
        limit=limit,
    )
    return {"ok": True, "workflows": [w.to_dict() for w in items], "count": len(items)}


@router.get("/{wf_id}")
async def get_workflow(request: Request, wf_id: str, privacy_session: bool = Query(default=False)) -> Any:
    svc = request.app.state.workflow_automation
    try:
        wf = svc.get_workflow(wf_id, privacy_session=privacy_session)
        return {"ok": True, "workflow": wf.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.patch("/{wf_id}")
async def update_workflow(request: Request, wf_id: str, body: UpdateWorkflowRequest) -> Any:
    svc = request.app.state.workflow_automation
    try:
        wf = svc.update_workflow(
            wf_id,
            name=body.name,
            description=body.description,
            status=body.status,
            steps=body.steps,
            variables=body.variables,
            max_parallel=body.max_parallel,
            privacy_session=body.privacy_session,
            note=body.note,
        )
        return {"ok": True, "workflow": wf.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.delete("/{wf_id}")
async def delete_workflow(request: Request, wf_id: str, privacy_session: bool = Query(default=False)) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    deleted = svc.delete_workflow(wf_id, privacy_session=privacy_session)
    return {"ok": True, "deleted": deleted}


@router.post("/{wf_id}/duplicate")
async def duplicate_workflow(request: Request, wf_id: str, body: DuplicateWorkflowRequest) -> Any:
    svc = request.app.state.workflow_automation
    try:
        wf = svc.duplicate_workflow(wf_id, new_name=body.new_name, privacy_session=body.privacy_session)
        return {"ok": True, "workflow": wf.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.post("/{wf_id}/validate")
async def validate_workflow_endpoint(request: Request, wf_id: str, privacy_session: bool = Query(default=False)) -> Any:
    svc = request.app.state.workflow_automation
    try:
        report = svc.validate_by_id(wf_id, privacy_session=privacy_session)
        return {"ok": True, **report}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.get("/{wf_id}/versions")
async def list_versions(request: Request, wf_id: str, privacy_session: bool = Query(default=False)) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    versions = svc.list_versions(wf_id, privacy_session=privacy_session)
    return {"ok": True, "versions": versions, "count": len(versions)}


@router.post("/{wf_id}/versions/{version}/restore")
async def restore_version(request: Request, wf_id: str, version: int, privacy_session: bool = Query(default=False)) -> Any:
    svc = request.app.state.workflow_automation
    try:
        wf = svc.restore_version(wf_id, version, privacy_session=privacy_session)
        return {"ok": True, "workflow": wf.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.post("/{wf_id}/run")
async def run_workflow(request: Request, wf_id: str, body: RunWorkflowRequest) -> Any:
    svc = request.app.state.workflow_automation
    try:
        run = svc.execute_workflow(
            wf_id,
            trigger_type=body.trigger_type,
            runtime_variables=body.variables,
            privacy_session=body.privacy_session,
        )
        return {"ok": True, "run": run.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)


@router.get("/{wf_id}/runs")
async def list_workflow_runs(
    request: Request,
    wf_id: str,
    privacy_session: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    runs = svc.list_runs(workflow_id=wf_id, privacy_session=privacy_session, limit=limit)
    return {"ok": True, "runs": [r.to_dict() for r in runs], "count": len(runs)}


@router.get("/{wf_id}/triggers")
async def list_workflow_triggers(
    request: Request,
    wf_id: str,
    privacy_session: bool = Query(default=False),
) -> dict[str, Any]:
    svc = request.app.state.workflow_automation
    items = svc.list_triggers(workflow_id=wf_id, privacy_session=privacy_session)
    return {"ok": True, "triggers": [t.to_dict() for t in items], "count": len(items)}


@router.post("/{wf_id}/triggers")
async def add_workflow_trigger(request: Request, wf_id: str, body: CreateTriggerRequest) -> Any:
    svc = request.app.state.workflow_automation
    try:
        trg = svc.add_trigger(
            wf_id,
            trigger_type=body.trigger_type,
            config=body.config,
            enabled=body.enabled,
            privacy_session=body.privacy_session,
        )
        return {"ok": True, "trigger": trg.to_dict()}
    except WorkflowError as exc:
        return _error_response(request, exc)
