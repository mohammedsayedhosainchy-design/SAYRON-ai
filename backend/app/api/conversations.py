"""FastAPI router for SQLite-backed conversations and ordered messages."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.services.chat_lock_service import ChatLockAuthError

router = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])


class CreateConversationRequest(BaseModel):
    title: str = Field(default="New Chat", min_length=1, max_length=200)
    project_id: str | None = Field(default=None, max_length=64)
    agent_mode_used: bool = False
    workspace_type: Literal["standard", "focus"] = "standard"
    focus_category: Literal["coding", "research", "business", "writing", "general"] | None = None


class UpdateConversationRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    project_id: str | None = Field(default=None, max_length=64)
    is_pinned: bool | None = None
    is_archived: bool | None = None


class LockPasscodeSetupRequest(BaseModel):
    passcode: str = Field(min_length=6, max_length=128)


class LockPasscodeChangeRequest(BaseModel):
    current_passcode: str = Field(min_length=1, max_length=128)
    new_passcode: str = Field(min_length=6, max_length=128)


class SetConversationLockRequest(BaseModel):
    locked: bool
    passcode: str | None = Field(default=None, max_length=128)


class UnlockConversationRequest(BaseModel):
    passcode: str = Field(min_length=1, max_length=128)


class AddMessageRequest(BaseModel):
    role: Literal["user", "assistant", "system"] = "user"
    content: str = Field(default="", max_length=100_000)
    agent_mode: bool = False
    status: Literal["sent", "pending", "unconfigured", "error"] = "sent"
    file_ids: list[str] = Field(default_factory=list, max_length=20)


@router.get("/lock/status")
async def get_lock_status(request: Request) -> dict[str, object]:
    return request.app.state.chat_lock.get_status()


@router.post("/lock/setup")
async def setup_lock_passcode(
    request: Request,
    body: LockPasscodeSetupRequest,
) -> dict[str, object]:
    try:
        return request.app.state.chat_lock.setup_passcode(body.passcode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/lock/change")
async def change_lock_passcode(
    request: Request,
    body: LockPasscodeChangeRequest,
) -> dict[str, object]:
    try:
        return request.app.state.chat_lock.change_passcode(body.current_passcode, body.new_passcode)
    except ChatLockAuthError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("")
async def list_conversations(
    request: Request,
    search: str = Query(default="", max_length=200),
    project_id: str | None = Query(default=None, max_length=64),
    workspace_type: Literal["standard", "focus"] | None = Query(default=None),
    focus_category: Literal["coding", "research", "business", "writing", "general"] | None = Query(default=None),
    archived: bool | None = Query(default=None),
    pinned: bool | None = Query(default=None),
    include_messages: bool = Query(default=False),
) -> dict[str, object]:
    svc = request.app.state.conversations
    try:
        items = svc.list_conversations(
            search=search,
            project_id=project_id,
            workspace_type=workspace_type,
            focus_category=focus_category,
            archived=archived,
            pinned=pinned,
            include_messages=include_messages,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"count": len(items), "conversations": items}


@router.post("", status_code=201)
async def create_conversation(
    request: Request,
    body: CreateConversationRequest,
) -> dict[str, object]:
    svc = request.app.state.conversations
    try:
        item = svc.create_conversation(
            title=body.title,
            project_id=body.project_id,
            agent_mode_used=body.agent_mode_used,
            workspace_type=body.workspace_type,
            focus_category=body.focus_category,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"conversation": item}


@router.delete("")
async def clear_all_conversations(request: Request) -> dict[str, object]:
    svc = request.app.state.conversations
    deleted = svc.clear_all_conversations()
    request.app.state.chat_lock.clear_all_tokens()
    return {"ok": True, "deleted_count": deleted}


@router.get("/{conversation_id}")
async def get_conversation(request: Request, conversation_id: str) -> dict[str, object]:
    svc = request.app.state.conversations
    meta = svc.get_conversation_metadata(conversation_id)
    if not meta:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    if meta["is_locked"]:
        unlock_token = request.headers.get("X-SAYRON-Unlock-Token")
        if not request.app.state.chat_lock.verify_unlock_token(conversation_id, unlock_token):
            raise HTTPException(
                status_code=403,
                detail="This conversation is locked. Enter your chat lock passcode to open it.",
            )
    item = svc.get_conversation(conversation_id)
    return {"conversation": item}


@router.patch("/{conversation_id}")
async def update_conversation(
    request: Request,
    conversation_id: str,
    body: UpdateConversationRequest,
) -> dict[str, object]:
    svc = request.app.state.conversations
    fields = body.model_fields_set
    try:
        item = svc.update_conversation(
            conversation_id=conversation_id,
            title=body.title,
            project_id=body.project_id,
            update_project_id="project_id" in fields,
            is_pinned=body.is_pinned,
            is_archived=body.is_archived,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not item:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return {"conversation": item}


@router.post("/{conversation_id}/lock")
async def set_conversation_lock(
    request: Request,
    conversation_id: str,
    body: SetConversationLockRequest,
) -> dict[str, object]:
    svc = request.app.state.conversations
    lock_svc = request.app.state.chat_lock
    meta = svc.get_conversation_metadata(conversation_id)
    if not meta:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    if body.locked:
        if not lock_svc.is_passcode_configured():
            if not body.passcode:
                raise HTTPException(
                    status_code=400,
                    detail="Create a chat lock passcode before locking conversations.",
                )
            try:
                lock_svc.setup_passcode(body.passcode)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        updated = svc.set_locked(conversation_id, True)
        lock_svc.revoke_conversation(conversation_id)
        return {"conversation": updated, "passcode_configured": True}

    # Permanently removing lock always requires passcode verification.
    try:
        lock_svc.verify_passcode(body.passcode or "")
    except ChatLockAuthError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    updated = svc.set_locked(conversation_id, False)
    lock_svc.revoke_conversation(conversation_id)
    return {"conversation": updated, "passcode_configured": lock_svc.is_passcode_configured()}


@router.post("/{conversation_id}/unlock")
async def unlock_conversation(
    request: Request,
    conversation_id: str,
    body: UnlockConversationRequest,
) -> dict[str, object]:
    svc = request.app.state.conversations
    lock_svc = request.app.state.chat_lock
    meta = svc.get_conversation_metadata(conversation_id)
    if not meta:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    try:
        lock_svc.verify_passcode(body.passcode)
    except ChatLockAuthError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    token = lock_svc.issue_unlock_token(conversation_id)
    full = svc.get_conversation(conversation_id)
    return {"conversation": full, "unlock_token": token}


@router.post("/{conversation_id}/relock")
async def relock_conversation(request: Request, conversation_id: str) -> dict[str, object]:
    request.app.state.chat_lock.revoke_conversation(conversation_id)
    return {"ok": True, "id": conversation_id}


@router.delete("/{conversation_id}")
async def delete_conversation(request: Request, conversation_id: str) -> dict[str, object]:
    svc = request.app.state.conversations
    lock_svc = request.app.state.chat_lock
    meta = svc.get_conversation_metadata(conversation_id)
    if not meta:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    if meta["is_locked"]:
        unlock_token = request.headers.get("X-SAYRON-Unlock-Token")
        passcode_header = request.headers.get("X-SAYRON-Lock-Passcode")
        if not lock_svc.verify_unlock_token(conversation_id, unlock_token):
            if passcode_header:
                try:
                    lock_svc.verify_passcode(passcode_header)
                except ChatLockAuthError as exc:
                    raise HTTPException(status_code=403, detail=str(exc)) from exc
            else:
                raise HTTPException(
                    status_code=403,
                    detail="Verify your chat lock passcode before deleting this locked conversation.",
                )
    deleted = svc.delete_conversation(conversation_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    lock_svc.revoke_conversation(conversation_id)
    return {"ok": True, "id": conversation_id}


@router.post("/{conversation_id}/messages", status_code=201)
async def add_message(
    request: Request,
    conversation_id: str,
    body: AddMessageRequest,
) -> dict[str, object]:
    if not body.content.strip() and not body.file_ids:
        raise HTTPException(status_code=400, detail="Message content or attachment is required.")
    svc = request.app.state.conversations
    meta = svc.get_conversation_metadata(conversation_id)
    if not meta:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    if meta["is_locked"]:
        unlock_token = request.headers.get("X-SAYRON-Unlock-Token")
        if not request.app.state.chat_lock.verify_unlock_token(conversation_id, unlock_token):
            raise HTTPException(
                status_code=403,
                detail="This conversation is locked. Unlock it before sending messages.",
            )
    try:
        message = svc.add_message(
            conversation_id=conversation_id,
            role=body.role,
            content=body.content,
            agent_mode=body.agent_mode,
            status=body.status,
            file_ids=body.file_ids,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": message}
