"""Stage 8 Computer Operator Engine FastAPI endpoints (additive, non-breaking)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.modules.computer_operator.types import ConfirmationRequiredError, OperatorError

router = APIRouter(prefix="/api/v1/computer", tags=["computer-operator"])


def _error_response(request: Request, exc: OperatorError) -> JSONResponse:
    error_payload: dict[str, Any] = {
        "code": exc.code,
        "message": exc.message,
        "request_id": getattr(request.state, "request_id", None),
    }
    if isinstance(exc, ConfirmationRequiredError):
        error_payload["approval"] = exc.approval.to_dict()
    return JSONResponse(
        status_code=exc.http_status,
        content={"ok": False, "error": error_payload},
    )


class PermissionsUpdateRequest(BaseModel):
    permissions: dict[str, bool] = Field(default_factory=dict)
    privacy_session: bool = False


class AllowedRootsRequest(BaseModel):
    roots: list[str] = Field(default_factory=list, max_length=20)
    privacy_session: bool = False


class ExecuteActionRequest(BaseModel):
    action_type: str = Field(..., min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    description: str = Field(default="", max_length=240)
    confirmed: bool = False
    approval_id: str | None = Field(default=None, max_length=64)
    expected_window_title: str = Field(default="", max_length=200)
    privacy_session: bool = False
    allow_paid_once: bool = False
    verify_after: bool = False


class TaskActionStep(BaseModel):
    action_id: str | None = Field(default=None, max_length=64)
    action_type: str = Field(..., min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    description: str = Field(default="", max_length=240)
    verify_after: bool = True
    expected_window_title: str = Field(default="", max_length=200)


class RunTaskRequest(BaseModel):
    instruction: str = Field(..., min_length=1, max_length=2000)
    actions: list[TaskActionStep] | None = Field(default=None, max_length=20)
    use_ai_planner: bool = False
    privacy_session: bool = False
    allow_paid_once: bool = False
    confirmed_approval_id: str | None = Field(default=None, max_length=64)


class ApprovalDecisionRequest(BaseModel):
    approved: bool
    privacy_session: bool = False


class CancelTaskRequest(BaseModel):
    privacy_session: bool = False


@router.get("/status")
async def get_computer_status(request: Request) -> dict[str, Any]:
    return request.app.state.computer_operator.get_status()


@router.post("/connect")
async def connect_computer(request: Request) -> Any:
    try:
        return request.app.state.computer_operator.connect()
    except OperatorError as exc:
        return _error_response(request, exc)


@router.post("/disconnect")
async def disconnect_computer(request: Request) -> dict[str, Any]:
    return request.app.state.computer_operator.disconnect()


@router.post("/start")
async def start_computer_control(request: Request) -> Any:
    try:
        return request.app.state.computer_operator.start_control()
    except OperatorError as exc:
        return _error_response(request, exc)


@router.post("/stop")
async def stop_computer_control(request: Request) -> dict[str, Any]:
    return request.app.state.computer_operator.stop_control()


@router.post("/emergency-stop")
async def emergency_stop(request: Request) -> dict[str, Any]:
    return request.app.state.computer_operator.emergency_stop()


@router.post("/emergency-stop/reset")
async def reset_emergency_stop(request: Request) -> dict[str, Any]:
    return request.app.state.computer_operator.reset_emergency_stop()


@router.put("/permissions")
async def update_permissions(request: Request, body: PermissionsUpdateRequest) -> Any:
    try:
        updated = request.app.state.computer_operator.update_permissions(
            body.permissions,
            privacy_session=body.privacy_session,
        )
        return {"permissions": updated}
    except OperatorError as exc:
        return _error_response(request, exc)


@router.put("/allowed-roots")
async def update_allowed_roots(request: Request, body: AllowedRootsRequest) -> Any:
    try:
        roots = request.app.state.computer_operator.set_allowed_roots(
            body.roots,
            privacy_session=body.privacy_session,
        )
        return {"allowed_roots": roots}
    except OperatorError as exc:
        return _error_response(request, exc)


@router.get("/apps")
async def list_installed_apps(request: Request) -> Any:
    try:
        apps = request.app.state.computer_operator.list_apps()
        return {"apps": apps, "count": len(apps)}
    except OperatorError as exc:
        return _error_response(request, exc)


@router.get("/windows")
async def list_open_windows(request: Request) -> Any:
    try:
        windows = request.app.state.computer_operator.list_windows()
        return {"windows": windows, "count": len(windows)}
    except OperatorError as exc:
        return _error_response(request, exc)


@router.post("/action")
async def execute_action(request: Request, body: ExecuteActionRequest) -> Any:
    try:
        result = request.app.state.computer_operator.execute_action(
            body.action_type,
            body.params,
            description=body.description,
            confirmed=body.confirmed,
            approval_id=body.approval_id,
            expected_window_title=body.expected_window_title,
            privacy_session=body.privacy_session,
            allow_paid_once=body.allow_paid_once,
            verify_after=body.verify_after,
        )
        return result.to_dict()
    except OperatorError as exc:
        return _error_response(request, exc)


@router.post("/tasks")
async def run_task(request: Request, body: RunTaskRequest) -> Any:
    try:
        raw_actions = [step.model_dump() for step in body.actions] if body.actions else None
        return request.app.state.computer_operator.run_task(
            body.instruction,
            actions=raw_actions,
            use_ai_planner=body.use_ai_planner,
            privacy_session=body.privacy_session,
            allow_paid_once=body.allow_paid_once,
            confirmed_approval_id=body.confirmed_approval_id,
        )
    except OperatorError as exc:
        return _error_response(request, exc)


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(
    request: Request,
    task_id: str,
    body: CancelTaskRequest | None = None,
) -> Any:
    try:
        return request.app.state.computer_operator.cancel_task(
            task_id,
            privacy_session=bool(body.privacy_session) if body else False,
        )
    except OperatorError as exc:
        return _error_response(request, exc)


@router.post("/approvals/{approval_id}")
async def resolve_approval(
    request: Request,
    approval_id: str,
    body: ApprovalDecisionRequest,
) -> Any:
    try:
        return request.app.state.computer_operator.resolve_approval(
            approval_id,
            approved=body.approved,
            privacy_session=body.privacy_session,
        )
    except OperatorError as exc:
        return _error_response(request, exc)


@router.get("/activity")
async def get_computer_activity(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    items = request.app.state.computer_operator.get_activity(limit=limit)
    return {"activity": items, "count": len(items)}
