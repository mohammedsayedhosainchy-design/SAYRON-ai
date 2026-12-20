"""FastAPI router for tasks and activity logs."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/v1", tags=["tasks_activity"])


class CreateTaskRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    task_type: str = Field(default="general", max_length=60)
    detail: str = Field(default="", max_length=1000)
    conversation_id: str | None = Field(default=None, max_length=64)
    project_id: str | None = Field(default=None, max_length=64)


class UpdateTaskRequest(BaseModel):
    status: Literal["queued", "running", "paused", "completed", "failed", "cancelled"]
    detail: str | None = Field(default=None, max_length=1000)


@router.get("/tasks")
async def list_tasks(
    request: Request,
    status: str | None = Query(default=None, max_length=32),
) -> dict[str, object]:
    items = request.app.state.tasks_activity.list_tasks(status=status)
    return {"count": len(items), "tasks": items}


@router.post("/tasks", status_code=201)
async def create_task(request: Request, body: CreateTaskRequest) -> dict[str, object]:
    try:
        task = request.app.state.tasks_activity.create_task(
            title=body.title,
            task_type=body.task_type,
            detail=body.detail,
            conversation_id=body.conversation_id,
            project_id=body.project_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task": task}


@router.patch("/tasks/{task_id}")
async def update_task(
    request: Request,
    task_id: str,
    body: UpdateTaskRequest,
) -> dict[str, object]:
    try:
        task = request.app.state.tasks_activity.update_task_status(
            task_id=task_id,
            status=body.status,
            detail=body.detail,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    return {"task": task}


@router.delete("/tasks/{task_id}")
async def delete_task(request: Request, task_id: str) -> dict[str, object]:
    deleted = request.app.state.tasks_activity.delete_task(task_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Task not found.")
    return {"ok": True, "id": task_id}


@router.get("/activity")
async def list_activity(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, object]:
    items = request.app.state.tasks_activity.list_activity(limit=limit)
    return {"count": len(items), "activity": items}
