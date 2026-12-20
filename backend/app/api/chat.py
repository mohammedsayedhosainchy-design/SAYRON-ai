"""Stage 4 Core AI Brain REST & SSE streaming endpoints."""

from __future__ import annotations

import asyncio
import json
import queue
import threading
from typing import Any, AsyncIterator, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.modules.core_brain.types import CoreBrainError

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])

_STREAM_SENTINEL = object()


class ChatRequest(BaseModel):
    conversation_id: str | None = Field(default=None, max_length=120)
    content: str = Field(default="", max_length=100_000)
    agent_mode: bool = False
    file_ids: list[str] = Field(default_factory=list, max_length=32)
    project_id: str | None = Field(default=None, max_length=120)
    workspace_type: Literal["standard", "focus"] = "standard"
    focus_category: Literal["coding", "research", "business", "writing", "general"] | None = None
    preferred_provider_id: str | None = Field(default=None, max_length=120)
    allow_paid_once: bool = False


class PrivateMessageItem(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(default="", max_length=100_000)


class PrivateChatRequest(BaseModel):
    messages: list[PrivateMessageItem] = Field(default_factory=list, max_length=200)
    content: str = Field(default="", max_length=100_000)
    agent_mode: bool = False
    preferred_provider_id: str | None = Field(default=None, max_length=120)
    allow_paid_once: bool = False


class RetryChatRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=120)


def _error_json(request: Request, status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "ok": False,
            "error": {
                "code": code,
                "message": message,
                "request_id": getattr(request.state, "request_id", None),
            },
        },
    )


def _format_sse(event: dict[str, Any]) -> str:
    event_name = str(event.get("type") or "message")
    payload = json.dumps(event, ensure_ascii=False)
    return f"event: {event_name}\ndata: {payload}\n\n"


async def _stream_brain_sse(
    request: Request,
    *,
    conversation_id: str | None,
    content: str,
    agent_mode: bool,
    file_ids: list[str],
    project_id: str | None,
    workspace_type: str = "standard",
    focus_category: str | None = None,
    preferred_provider_id: str | None = None,
    allow_paid_once: bool = False,
    is_retry: bool,
) -> AsyncIterator[str]:
    brain = request.app.state.brain
    cancel_event = threading.Event()
    out_queue: queue.Queue[Any] = queue.Queue()

    def _worker() -> None:
        try:
            for item in brain.stream_turn(
                conversation_id=conversation_id,
                content=content,
                agent_mode=agent_mode,
                file_ids=file_ids,
                project_id=project_id,
                workspace_type=workspace_type,
                focus_category=focus_category,
                preferred_provider_id=preferred_provider_id,
                allow_paid_once=allow_paid_once,
                is_retry=is_retry,
                cancel_event=cancel_event,
            ):
                out_queue.put(item)
                if cancel_event.is_set():
                    break
        except ValueError as exc:
            out_queue.put({"type": "error", "code": "invalid_request", "message": str(exc)})
        except LookupError as exc:
            out_queue.put({"type": "error", "code": "not_found", "message": str(exc)})
        except CoreBrainError as exc:
            out_queue.put({"type": "error", "code": exc.code, "message": exc.message})
        except Exception as exc:
            out_queue.put({"type": "error", "code": "internal_error", "message": f"Chat failed: {exc}"})
        finally:
            out_queue.put(_STREAM_SENTINEL)

    worker = threading.Thread(target=_worker, daemon=True)
    worker.start()

    try:
        while True:
            if await request.is_disconnected():
                cancel_event.set()
                break
            try:
                item = out_queue.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.03)
                continue
            if item is _STREAM_SENTINEL:
                break
            yield _format_sse(item)
    finally:
        cancel_event.set()


async def _stream_private_brain_sse(
    request: Request,
    *,
    history: list[dict[str, str]],
    content: str,
    agent_mode: bool,
    preferred_provider_id: str | None = None,
    allow_paid_once: bool = False,
) -> AsyncIterator[str]:
    brain = request.app.state.brain
    cancel_event = threading.Event()
    out_queue: queue.Queue[Any] = queue.Queue()

    def _worker() -> None:
        try:
            for item in brain.stream_private_turn(
                history=history,
                content=content,
                agent_mode=agent_mode,
                preferred_provider_id=preferred_provider_id,
                allow_paid_once=allow_paid_once,
                cancel_event=cancel_event,
            ):
                out_queue.put(item)
                if cancel_event.is_set():
                    break
        except ValueError as exc:
            out_queue.put({"type": "error", "private": True, "code": "invalid_request", "message": str(exc)})
        except CoreBrainError as exc:
            out_queue.put({"type": "error", "private": True, "code": exc.code, "message": exc.message})
        except Exception as exc:
            out_queue.put(
                {
                    "type": "error",
                    "private": True,
                    "code": "internal_error",
                    "message": f"Private session request failed: {exc}",
                }
            )
        finally:
            out_queue.put(_STREAM_SENTINEL)

    worker = threading.Thread(target=_worker, daemon=True)
    worker.start()

    try:
        while True:
            if await request.is_disconnected():
                cancel_event.set()
                break
            try:
                item = out_queue.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.03)
                continue
            if item is _STREAM_SENTINEL:
                break
            yield _format_sse(item)
    finally:
        cancel_event.set()


@router.get("/status")
async def get_chat_status(
    request: Request,
    probe_local: bool = Query(default=False),
) -> dict[str, Any]:
    """Return secret-free provider readiness flags for the Core AI Brain."""
    return request.app.state.brain.get_status(probe_local=probe_local)


@router.post("")
async def send_chat_message(request: Request, body: ChatRequest) -> Any:
    """Execute a non-streaming Core AI Brain conversation turn saved in SQLite."""
    brain = request.app.state.brain
    try:
        result = await asyncio.to_thread(
            brain.run_turn,
            conversation_id=body.conversation_id,
            content=body.content,
            agent_mode=body.agent_mode,
            file_ids=body.file_ids,
            project_id=body.project_id,
            workspace_type=body.workspace_type,
            focus_category=body.focus_category,
            preferred_provider_id=body.preferred_provider_id,
            allow_paid_once=body.allow_paid_once,
        )
    except ValueError as exc:
        return _error_json(request, 400, "invalid_request", str(exc))
    except LookupError as exc:
        return _error_json(request, 404, "not_found", str(exc))
    except CoreBrainError as exc:
        return _error_json(request, exc.http_status, exc.code, exc.message)

    return {
        "conversation_id": result.conversation_id,
        "user_message": result.user_message,
        "assistant_message": result.assistant_message,
        "provider_id": result.provider_id,
        "model": result.model,
        "task": result.task.to_dict(),
        "routing": result.routing.to_dict() if result.routing else None,
        "context_summary_used": result.context_summary_used,
        "summarized_count": result.summarized_count,
    }


@router.post("/stream")
async def stream_chat_message(request: Request, body: ChatRequest) -> StreamingResponse:
    """Stream an AI reply over Server-Sent Events with clean disconnect cancellation."""
    return StreamingResponse(
        _stream_brain_sse(
            request,
            conversation_id=body.conversation_id,
            content=body.content,
            agent_mode=body.agent_mode,
            file_ids=body.file_ids,
            project_id=body.project_id,
            workspace_type=body.workspace_type,
            focus_category=body.focus_category,
            preferred_provider_id=body.preferred_provider_id,
            allow_paid_once=body.allow_paid_once,
            is_retry=False,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/private/stream")
async def stream_private_chat_message(request: Request, body: PrivateChatRequest) -> StreamingResponse:
    """Stream a temporary Privacy Session reply without writing to SQLite, logs, or activity history."""
    history = [{"role": m.role, "content": m.content} for m in body.messages]
    return StreamingResponse(
        _stream_private_brain_sse(
            request,
            history=history,
            content=body.content,
            agent_mode=body.agent_mode,
            preferred_provider_id=body.preferred_provider_id,
            allow_paid_once=body.allow_paid_once,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store, no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/retry")
async def retry_chat_message(request: Request, body: RetryChatRequest) -> StreamingResponse:
    """Retry the last user turn in a conversation without duplicating the user message."""
    return StreamingResponse(
        _stream_brain_sse(
            request,
            conversation_id=body.conversation_id,
            content="",
            agent_mode=False,
            file_ids=[],
            project_id=None,
            is_retry=True,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
