"""Stage 7 Advanced Memory & Context Management FastAPI routes (additive, non-breaking)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.modules.memory_knowledge.types import (
    MemoryConflictError,
    MemoryError,
)

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])


def _error_response(request: Request, exc: MemoryError) -> JSONResponse:
    error_body: dict[str, Any] = {
        "code": exc.code,
        "message": exc.message,
        "request_id": getattr(request.state, "request_id", None),
    }
    if isinstance(exc, MemoryConflictError):
        error_body["conflicting_memory"] = exc.conflicting_memory
        error_body["reason"] = exc.reason
    return JSONResponse(
        status_code=exc.http_status,
        content={"ok": False, "error": error_body},
    )


class CreateMemoryRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=2000)
    scope: str = Field(default="global", max_length=32)
    category: str = Field(default="fact", max_length=32)
    memory_key: str = Field(default="", max_length=120)
    project_id: str | None = Field(default=None, max_length=120)
    conversation_id: str | None = Field(default=None, max_length=120)
    focus_category: str | None = Field(default=None, max_length=40)
    source_type: str = Field(default="manual", max_length=40)
    source_ref: str = Field(default="", max_length=160)
    status: str = Field(default="active", max_length=32)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    is_pinned: bool = False
    confirm_replace: bool = False
    replace_conflicting_id: str | None = Field(default=None, max_length=120)
    privacy_session: bool = False


class UpdateMemoryRequest(BaseModel):
    content: str | None = Field(default=None, min_length=1, max_length=2000)
    memory_key: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=32)
    status: str | None = Field(default=None, max_length=32)
    is_pinned: bool | None = None
    change_reason: str = Field(default="updated", max_length=40)


class ApproveSuggestionRequest(BaseModel):
    confirm_replace: bool = False


class SearchMemoriesRequest(BaseModel):
    query: str = Field(default="", max_length=500)
    project_id: str | None = Field(default=None, max_length=120)
    focus_category: str | None = Field(default=None, max_length=40)
    include_global: bool = True
    include_archived: bool = False
    semantic_enabled: bool | None = None
    limit: int = Field(default=10, ge=1, le=50)


class SuggestMemoriesRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    project_id: str | None = Field(default=None, max_length=120)
    conversation_id: str | None = Field(default=None, max_length=120)
    focus_category: str | None = Field(default=None, max_length=40)
    privacy_session: bool = False
    persist_pending: bool = False


class CompressSummaryRequest(BaseModel):
    privacy_session: bool = False


@router.get("/status")
async def get_memory_status(request: Request) -> dict[str, Any]:
    return request.app.state.memory.get_status()


@router.get("/memories")
async def list_memories(
    request: Request,
    scope: str | None = Query(default=None, max_length=32),
    project_id: str | None = Query(default=None, max_length=120),
    focus_category: str | None = Query(default=None, max_length=40),
    status: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=100, ge=1, le=300),
) -> dict[str, Any]:
    items = request.app.state.memory.list_memories(
        scope=scope,
        project_id=project_id,
        focus_category=focus_category,
        status=status,
        limit=limit,
    )
    return {"count": len(items), "memories": items}


@router.post("/memories")
async def create_memory(request: Request, body: CreateMemoryRequest) -> Any:
    try:
        item = request.app.state.memory.create_memory(
            content=body.content,
            scope=body.scope,
            category=body.category,
            memory_key=body.memory_key,
            project_id=body.project_id,
            conversation_id=body.conversation_id,
            focus_category=body.focus_category,
            source_type=body.source_type,
            source_ref=body.source_ref,
            status=body.status,
            confidence=body.confidence,
            is_pinned=body.is_pinned,
            confirm_replace=body.confirm_replace,
            replace_conflicting_id=body.replace_conflicting_id,
            privacy_session=body.privacy_session,
        )
        return {"memory": item}
    except MemoryError as exc:
        return _error_response(request, exc)


@router.get("/memories/{memory_id}")
async def get_memory(request: Request, memory_id: str) -> Any:
    try:
        return {"memory": request.app.state.memory.get_memory(memory_id)}
    except MemoryError as exc:
        return _error_response(request, exc)


@router.get("/memories/{memory_id}/history")
async def get_memory_history(request: Request, memory_id: str) -> Any:
    try:
        history = request.app.state.memory.get_memory_history(memory_id)
        return {"memory_id": memory_id, "count": len(history), "history": history}
    except MemoryError as exc:
        return _error_response(request, exc)


@router.patch("/memories/{memory_id}")
async def update_memory(request: Request, memory_id: str, body: UpdateMemoryRequest) -> Any:
    try:
        item = request.app.state.memory.update_memory(
            memory_id,
            content=body.content,
            memory_key=body.memory_key,
            category=body.category,
            status=body.status,
            is_pinned=body.is_pinned,
            change_reason=body.change_reason,
        )
        return {"memory": item}
    except MemoryError as exc:
        return _error_response(request, exc)


@router.post("/memories/{memory_id}/approve")
async def approve_memory_suggestion(
    request: Request,
    memory_id: str,
    body: ApproveSuggestionRequest,
) -> Any:
    try:
        item = request.app.state.memory.approve_suggestion(
            memory_id,
            confirm_replace=body.confirm_replace,
        )
        return {"memory": item}
    except MemoryError as exc:
        return _error_response(request, exc)


@router.delete("/memories/{memory_id}")
async def delete_memory(request: Request, memory_id: str) -> Any:
    try:
        request.app.state.memory.delete_memory(memory_id)
        return {"deleted": True, "id": memory_id}
    except MemoryError as exc:
        return _error_response(request, exc)


@router.delete("/memories")
async def clear_memories(
    request: Request,
    project_id: str | None = Query(default=None, max_length=120),
) -> dict[str, Any]:
    deleted_count = request.app.state.memory.clear_memories(project_id=project_id)
    return {"deleted_count": deleted_count, "project_id": project_id}


@router.post("/search")
async def search_memories(request: Request, body: SearchMemoriesRequest) -> dict[str, Any]:
    results = request.app.state.memory.search_memories(
        body.query,
        project_id=body.project_id,
        focus_category=body.focus_category,
        include_global=body.include_global,
        include_archived=body.include_archived,
        semantic_enabled=body.semantic_enabled,
        limit=body.limit,
    )
    return {"query": body.query, "count": len(results), "results": results}


@router.post("/suggest")
async def suggest_memories(request: Request, body: SuggestMemoriesRequest) -> Any:
    try:
        suggestions = request.app.state.memory.suggest_from_message(
            body.text,
            project_id=body.project_id,
            conversation_id=body.conversation_id,
            focus_category=body.focus_category,
            privacy_session=body.privacy_session,
            persist_pending=body.persist_pending,
        )
        return {"count": len(suggestions), "suggestions": suggestions}
    except MemoryError as exc:
        return _error_response(request, exc)


@router.get("/summaries")
async def list_summaries(
    request: Request,
    project_id: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=30, ge=1, le=100),
) -> dict[str, Any]:
    items = request.app.state.memory.list_conversation_summaries(
        project_id=project_id,
        limit=limit,
    )
    return {"count": len(items), "summaries": items}


@router.get("/summaries/{conversation_id}")
async def get_summary(request: Request, conversation_id: str) -> Any:
    summary = request.app.state.memory.get_conversation_summary(conversation_id)
    if summary is None:
        return JSONResponse(
            status_code=404,
            content={
                "ok": False,
                "error": {
                    "code": "summary_not_found",
                    "message": f"No summary found for conversation: {conversation_id}",
                    "request_id": getattr(request.state, "request_id", None),
                },
            },
        )
    return {"summary": summary}


@router.post("/summaries/{conversation_id}")
async def compress_conversation_summary(
    request: Request,
    conversation_id: str,
    body: CompressSummaryRequest,
) -> Any:
    try:
        summary = request.app.state.memory.compress_conversation(
            conversation_id,
            privacy_session=body.privacy_session,
        )
        return {"summary": summary}
    except MemoryError as exc:
        return _error_response(request, exc)
