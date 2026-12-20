"""Stage 9 Autonomous Agent Mode FastAPI endpoints (authenticated via X-SAYRON-Token)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.modules.autonomous_agent.types import (
    AgentApprovalRequiredError,
    AutonomousAgentError,
)

router = APIRouter(prefix="/api/v1/agent", tags=["autonomous-agent"])


def _error_response(request: Request, exc: AutonomousAgentError) -> JSONResponse:
    error_payload: dict[str, Any] = {
        "code": exc.code,
        "message": exc.message,
        "request_id": getattr(request.state, "request_id", None),
    }
    if isinstance(exc, AgentApprovalRequiredError):
        error_payload["approval"] = exc.approval
    return JSONResponse(
        status_code=exc.http_status,
        content={"ok": False, "error": error_payload},
    )


class CreateAgentTaskRequest(BaseModel):
    goal: str = Field(..., min_length=1, max_length=2000)
    priority: str | None = Field(default=None, max_length=24)
    project_id: str | None = Field(default=None, max_length=80)
    focus_category: str | None = Field(default=None, max_length=40)
    fresh_start: bool = False
    privacy_session: bool = False
    allow_parallel: bool = True
    allow_replan: bool = True
    notify_voice: bool = False
    allow_paid_once: bool = False


class GeneratePlanRequest(BaseModel):
    use_ai_planner: bool = True
    custom_steps: list[dict[str, Any]] | None = Field(default=None, max_length=16)


class EditPlanRequest(BaseModel):
    steps: list[dict[str, Any]] = Field(..., min_length=1, max_length=16)
    summary_note: str = Field(default="", max_length=240)


class DecisionNoteRequest(BaseModel):
    note: str = Field(default="", max_length=240)


class StepApprovalDecisionRequest(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=240)


class ReplanRequest(BaseModel):
    reason: str = Field(default="", max_length=240)
    failed_step_id: str = Field(default="", max_length=64)


@router.get("/status")
async def get_agent_status(request: Request) -> dict[str, Any]:
    return request.app.state.autonomous_agent.get_status()


@router.get("/tasks")
async def list_agent_tasks(
    request: Request,
    project_id: str | None = Query(default=None),
    focus_category: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    tasks = request.app.state.autonomous_agent.list_tasks(
        project_id=project_id,
        focus_category=focus_category,
        status=status,
        limit=limit,
    )
    return {"tasks": tasks, "count": len(tasks)}


@router.post("/tasks")
async def create_agent_task(request: Request, body: CreateAgentTaskRequest) -> Any:
    try:
        task = request.app.state.autonomous_agent.create_task(
            goal=body.goal,
            priority=body.priority,
            project_id=body.project_id,
            focus_category=body.focus_category,
            fresh_start=body.fresh_start,
            privacy_session=body.privacy_session,
            allow_parallel=body.allow_parallel,
            allow_replan=body.allow_replan,
            notify_voice=body.notify_voice,
            allow_paid_once=body.allow_paid_once,
        )
        return {"task": task}
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.get("/tasks/{task_id}")
async def get_agent_task(request: Request, task_id: str) -> Any:
    try:
        return request.app.state.autonomous_agent.get_task_detail(task_id)
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.post("/tasks/{task_id}/plan")
async def generate_agent_plan(
    request: Request,
    task_id: str,
    body: GeneratePlanRequest | None = None,
) -> Any:
    try:
        return request.app.state.autonomous_agent.generate_plan(
            task_id,
            custom_steps=body.custom_steps if body else None,
            use_ai_planner=body.use_ai_planner if body else True,
        )
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.get("/tasks/{task_id}/plan")
async def preview_agent_plan(request: Request, task_id: str) -> Any:
    try:
        return request.app.state.autonomous_agent.preview_plan(task_id)
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.put("/tasks/{task_id}/plan")
async def edit_agent_plan(request: Request, task_id: str, body: EditPlanRequest) -> Any:
    try:
        return request.app.state.autonomous_agent.edit_plan(
            task_id,
            steps=body.steps,
            summary_note=body.summary_note,
        )
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.post("/tasks/{task_id}/plan/approve")
async def approve_agent_plan(
    request: Request,
    task_id: str,
    body: DecisionNoteRequest | None = None,
) -> Any:
    try:
        return request.app.state.autonomous_agent.approve_plan(
            task_id,
            note=body.note if body else "",
        )
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.post("/tasks/{task_id}/plan/reject")
async def reject_agent_plan(
    request: Request,
    task_id: str,
    body: DecisionNoteRequest | None = None,
) -> Any:
    try:
        return request.app.state.autonomous_agent.reject_plan(
            task_id,
            note=body.note if body else "",
        )
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.post("/tasks/{task_id}/replan")
async def replan_agent_task(
    request: Request,
    task_id: str,
    body: ReplanRequest | None = None,
) -> Any:
    try:
        return request.app.state.autonomous_agent.replan(
            task_id,
            reason=body.reason if body else "",
            failed_step_id=body.failed_step_id if body else "",
        )
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.post("/tasks/{task_id}/start")
async def start_agent_task(request: Request, task_id: str) -> Any:
    try:
        return request.app.state.autonomous_agent.start_task(task_id)
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.post("/tasks/{task_id}/pause")
async def pause_agent_task(request: Request, task_id: str) -> Any:
    try:
        return request.app.state.autonomous_agent.pause_task(task_id)
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.post("/tasks/{task_id}/resume")
async def resume_agent_task(request: Request, task_id: str) -> Any:
    try:
        return request.app.state.autonomous_agent.resume_task(task_id)
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.post("/tasks/{task_id}/cancel")
async def cancel_agent_task(request: Request, task_id: str) -> Any:
    try:
        return request.app.state.autonomous_agent.cancel_task(task_id)
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.post("/tasks/{task_id}/approvals/{approval_id}")
async def resolve_agent_step_approval(
    request: Request,
    task_id: str,
    approval_id: str,
    body: StepApprovalDecisionRequest,
) -> Any:
    try:
        return request.app.state.autonomous_agent.resolve_step_approval(
            task_id,
            approval_id,
            approved=body.approved,
            note=body.note,
        )
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.get("/tasks/{task_id}/timeline")
async def get_agent_timeline(request: Request, task_id: str) -> Any:
    try:
        return request.app.state.autonomous_agent.get_timeline(task_id)
    except AutonomousAgentError as exc:
        return _error_response(request, exc)


@router.post("/emergency-stop")
async def agent_emergency_stop(request: Request) -> dict[str, Any]:
    return request.app.state.autonomous_agent.emergency_stop()


@router.post("/emergency-stop/reset")
async def agent_reset_emergency_stop(request: Request) -> dict[str, Any]:
    return request.app.state.autonomous_agent.reset_emergency_stop()
