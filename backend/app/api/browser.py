"""Stage 10 Browser Automation FastAPI endpoints (authenticated via X-SAYRON-Token)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.modules.browser_automation.types import (
    BrowserApprovalRequiredError,
    BrowserAutomationError,
)

router = APIRouter(prefix="/api/v1/browser", tags=["browser-automation"])


def _error_response(request: Request, exc: BrowserAutomationError) -> JSONResponse:
    error_payload: dict[str, Any] = {
        "code": exc.code,
        "message": exc.message,
        "request_id": getattr(request.state, "request_id", None),
    }
    if isinstance(exc, BrowserApprovalRequiredError):
        error_payload["approval_id"] = exc.approval_id
    return JSONResponse(
        status_code=exc.http_status,
        content={"ok": False, "error": error_payload},
    )


class LaunchBrowserRequest(BaseModel):
    headless: bool = True
    user_data_dir: str | None = Field(default=None, max_length=240)


class CreateTabRequest(BaseModel):
    url: str = Field(default="about:blank", max_length=1000)


class NavigateRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=1000)
    timeout_ms: int | None = Field(default=None, ge=1000, le=120000)
    privacy_session: bool = False


class InspectDomRequest(BaseModel):
    selector: str | None = Field(default=None, max_length=300)


class ActionRequest(BaseModel):
    action_type: str = Field(..., min_length=1, max_length=40)
    params: dict[str, Any] = Field(default_factory=dict)
    confirmed_approval_id: str | None = Field(default=None, max_length=80)
    task_id: str | None = Field(default=None, max_length=80)
    privacy_session: bool = False


class DownloadRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=1000)
    filename: str | None = Field(default=None, max_length=120)
    confirmed_approval_id: str | None = Field(default=None, max_length=80)
    privacy_session: bool = False


class ResolveApprovalRequest(BaseModel):
    approved: bool
    decision_note: str = Field(default="", max_length=240)


class RunBrowserTaskRequest(BaseModel):
    instruction: str = Field(..., min_length=1, max_length=2000)
    url: str | None = Field(default=None, max_length=1000)
    privacy_session: bool = False
    project_id: str | None = Field(default=None, max_length=80)
    focus_category: str | None = Field(default=None, max_length=40)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/status")
async def get_browser_status(request: Request) -> dict[str, Any]:
    svc = request.app.state.browser_automation
    status = svc.get_status()
    pending = svc.list_pending_approvals()
    return {
        "ok": True,
        "session": status.to_dict(),
        "pending_approvals": [a.to_dict() for a in pending],
    }


@router.post("/launch")
async def launch_browser(request: Request, body: LaunchBrowserRequest) -> Any:
    svc = request.app.state.browser_automation
    try:
        session = svc.launch(headless=body.headless, user_data_dir=body.user_data_dir)
        return {"ok": True, "session": session.to_dict()}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.post("/close")
async def close_browser(request: Request) -> dict[str, Any]:
    svc = request.app.state.browser_automation
    svc.close()
    return {"ok": True, "closed": True}


@router.get("/tabs")
async def list_tabs(request: Request) -> Any:
    svc = request.app.state.browser_automation
    try:
        tabs = svc.engine.list_tabs()
        return {"ok": True, "tabs": [t.to_dict() for t in tabs], "count": len(tabs)}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.post("/tabs")
async def create_tab(request: Request, body: CreateTabRequest) -> Any:
    svc = request.app.state.browser_automation
    try:
        tab = svc.engine.create_tab(body.url)
        return {"ok": True, "tab": tab.to_dict()}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.post("/tabs/{tab_id}/switch")
async def switch_tab(request: Request, tab_id: str) -> Any:
    svc = request.app.state.browser_automation
    try:
        tab = svc.engine.switch_tab(tab_id)
        return {"ok": True, "tab": tab.to_dict()}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.delete("/tabs/{tab_id}")
async def close_tab(request: Request, tab_id: str) -> Any:
    svc = request.app.state.browser_automation
    try:
        svc.engine.close_tab(tab_id)
        return {"ok": True, "closed_tab_id": tab_id}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.post("/navigate")
async def navigate_browser(request: Request, body: NavigateRequest) -> Any:
    svc = request.app.state.browser_automation
    try:
        tab = svc.navigate(body.url, timeout_ms=body.timeout_ms, privacy_session=body.privacy_session)
        return {"ok": True, "tab": tab.to_dict()}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.post("/extract")
async def extract_page(request: Request) -> Any:
    svc = request.app.state.browser_automation
    try:
        extraction = svc.extract_page()
        return {"ok": True, "extraction": extraction.to_dict()}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.post("/inspect")
async def inspect_dom(request: Request, body: InspectDomRequest) -> Any:
    svc = request.app.state.browser_automation
    try:
        elements = svc.inspect_dom(body.selector)
        return {
            "ok": True,
            "elements": [el.to_dict() for el in elements],
            "count": len(elements),
        }
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.post("/action")
async def execute_action(request: Request, body: ActionRequest) -> Any:
    svc = request.app.state.browser_automation
    try:
        result = svc.execute_action(
            body.action_type,
            body.params,
            confirmed_approval_id=body.confirmed_approval_id,
            task_id=body.task_id,
            privacy_session=body.privacy_session,
        )
        return {"ok": True, "result": result.to_dict()}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.post("/download")
async def download_file(request: Request, body: DownloadRequest) -> Any:
    svc = request.app.state.browser_automation
    try:
        params: dict[str, Any] = {"url": body.url}
        if body.filename:
            params["filename"] = body.filename
        result = svc.execute_action(
            "download",
            params,
            confirmed_approval_id=body.confirmed_approval_id,
            privacy_session=body.privacy_session,
        )
        return {"ok": True, "result": result.to_dict()}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.get("/screenshot")
async def get_screenshot(request: Request) -> Any:
    svc = request.app.state.browser_automation
    try:
        screenshot_b64 = svc.capture_screenshot()
        return {"ok": True, "screenshot_base64": screenshot_b64}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.post("/stop")
async def stop_browser(request: Request) -> dict[str, Any]:
    svc = request.app.state.browser_automation
    svc.emergency_stop()
    return {"ok": True, "emergency_stopped": True}


@router.post("/stop/reset")
async def reset_stop_browser(request: Request) -> dict[str, Any]:
    svc = request.app.state.browser_automation
    svc.reset_emergency_stop()
    return {"ok": True, "emergency_stopped": False}


@router.post("/tasks")
async def run_browser_task(request: Request, body: RunBrowserTaskRequest) -> Any:
    svc = request.app.state.browser_automation
    try:
        task = svc.run_browser_task(
            body.instruction,
            url=body.url,
            privacy_session=body.privacy_session,
            project_id=body.project_id,
            focus_category=body.focus_category,
        )
        return {"ok": True, "task": task.to_dict()}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.get("/tasks")
async def list_browser_tasks(
    request: Request,
    limit: int = Query(default=30, ge=1, le=100),
    privacy_session: bool = Query(default=False),
) -> dict[str, Any]:
    svc = request.app.state.browser_automation
    tasks = svc.list_tasks(limit=limit, privacy_session=privacy_session)
    return {"ok": True, "tasks": [t.to_dict() for t in tasks], "count": len(tasks)}


@router.get("/tasks/{task_id}")
async def get_browser_task(
    request: Request,
    task_id: str,
    privacy_session: bool = Query(default=False),
) -> Any:
    svc = request.app.state.browser_automation
    task = svc.get_task(task_id, privacy_session=privacy_session)
    if not task:
        return JSONResponse(
            status_code=404,
            content={"ok": False, "error": {"code": "not_found", "message": f"Task '{task_id}' not found."}},
        )
    return {"ok": True, "task": task.to_dict()}


@router.post("/approvals/{approval_id}")
async def resolve_approval(request: Request, approval_id: str, body: ResolveApprovalRequest) -> Any:
    svc = request.app.state.browser_automation
    try:
        record = svc.resolve_approval(approval_id, body.approved, body.decision_note)
        return {"ok": True, "approval": record.to_dict()}
    except BrowserAutomationError as exc:
        return _error_response(request, exc)


@router.get("/history")
async def list_browser_history(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    privacy_session: bool = Query(default=False),
) -> dict[str, Any]:
    svc = request.app.state.browser_automation
    history = svc.list_history(limit=limit, privacy_session=privacy_session)
    return {"ok": True, "history": history, "count": len(history)}


@router.get("/downloads")
async def list_browser_downloads(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    privacy_session: bool = Query(default=False),
) -> dict[str, Any]:
    svc = request.app.state.browser_automation
    downloads = svc.list_downloads(limit=limit, privacy_session=privacy_session)
    return {"ok": True, "downloads": downloads, "count": len(downloads)}
