"""FastAPI router for SQLite-backed projects."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


class CreateProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class UpdateProjectRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


@router.get("")
async def list_projects(request: Request) -> dict[str, object]:
    items = request.app.state.projects.list_projects()
    return {"count": len(items), "projects": items}


@router.post("", status_code=201)
async def create_project(request: Request, body: CreateProjectRequest) -> dict[str, object]:
    try:
        item = request.app.state.projects.create_project(
            name=body.name,
            description=body.description,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"project": item}


@router.get("/{project_id}")
async def get_project(request: Request, project_id: str) -> dict[str, object]:
    item = request.app.state.projects.get_project(project_id)
    if not item:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"project": item}


@router.patch("/{project_id}")
async def update_project(
    request: Request,
    project_id: str,
    body: UpdateProjectRequest,
) -> dict[str, object]:
    try:
        item = request.app.state.projects.update_project(
            project_id=project_id,
            name=body.name,
            description=body.description,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not item:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"project": item}


@router.delete("/{project_id}")
async def delete_project(request: Request, project_id: str) -> dict[str, object]:
    deleted = request.app.state.projects.delete_project(project_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"ok": True, "id": project_id}
