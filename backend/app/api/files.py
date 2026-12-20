"""FastAPI router for managed local file uploads and Stage 11 File & Document Intelligence."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.modules.file_intelligence.types import (
    FileApprovalRequiredError,
    FileIntelligenceError,
    FileNotFoundIntelError,
    FileSecurityError,
)

router = APIRouter(prefix="/api/v1/files", tags=["files"])


def _handle_file_intel_error(exc: Exception) -> JSONResponse | None:
    if isinstance(exc, FileApprovalRequiredError):
        return JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": {
                    "code": exc.code,
                    "message": str(exc),
                    "approval_id": exc.approval_id,
                    "action_fingerprint": exc.action_fingerprint,
                },
            },
        )
    if isinstance(exc, FileNotFoundIntelError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, FileSecurityError):
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if isinstance(exc, FileIntelligenceError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return None


class FileSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    file_ids: list[str] | None = None
    project_id: str | None = None
    focus_category: str | None = None
    privacy_session: bool = False
    limit: int = Field(default=8, ge=1, le=50)


class FileAnalyzeRequest(BaseModel):
    file_ids: list[str] = Field(..., min_length=1, max_length=25)
    question: str | None = Field(default=None, max_length=1000)
    project_id: str | None = None
    focus_category: str | None = None
    privacy_session: bool = False


class FileCompareRequest(BaseModel):
    file_id_a: str = Field(..., min_length=1, max_length=128)
    file_id_b: str = Field(..., min_length=1, max_length=128)
    project_id: str | None = None
    focus_category: str | None = None
    privacy_session: bool = False


class FileCreateRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=200)
    doc_format: str = Field(..., min_length=1, max_length=16)
    title: str = Field(default="", max_length=300)
    content: str = Field(default="", max_length=200_000)
    paragraphs: list[str] | None = None
    sheets: list[dict[str, Any]] | None = None
    slides: list[dict[str, Any]] | None = None
    rows: list[list[Any]] | None = None
    data: Any = None
    sections: list[dict[str, str]] | None = None
    project_id: str | None = None
    focus_category: str | None = None
    privacy_session: bool = False


class FileSummarizeRequest(BaseModel):
    question: str | None = Field(default=None, max_length=1000)
    project_id: str | None = None
    focus_category: str | None = None
    privacy_session: bool = False


class FileEditRequest(BaseModel):
    new_content: str | None = Field(default=None, max_length=200_000)
    append_paragraphs: list[str] | None = None
    overwrite_original: bool = False
    confirmed_approval_id: str | None = None
    project_id: str | None = None
    focus_category: str | None = None
    privacy_session: bool = False


class FileConvertRequest(BaseModel):
    target_format: str = Field(..., min_length=1, max_length=16)
    project_id: str | None = None
    focus_category: str | None = None
    privacy_session: bool = False


class FileSafeDeleteRequest(BaseModel):
    confirmed_approval_id: str | None = None
    privacy_session: bool = False


class FileApprovalDecisionRequest(BaseModel):
    approved: bool
    decision_note: str = Field(default="", max_length=500)


# ------------------------------------------------------------------
# Existing core routes (preserved unchanged)
# ------------------------------------------------------------------

@router.get("")
async def list_files(
    request: Request,
    kind: Literal["image", "video", "audio", "document"] | None = Query(default=None),
    search: str = Query(default="", max_length=200),
    conversation_id: str | None = Query(default=None, max_length=64),
) -> dict[str, object]:
    items = request.app.state.files.list_files(
        kind=kind,
        search=search,
        conversation_id=conversation_id,
    )
    return {"count": len(items), "files": items}


@router.post("", status_code=201)
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    conversation_id: str | None = Form(default=None),
    message_id: str | None = Form(default=None),
) -> dict[str, object]:
    svc = request.app.state.files
    max_bytes = svc.max_upload_bytes
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).",
        )
    try:
        saved = svc.save_uploaded_bytes(
            original_name=file.filename or "upload",
            data=data,
            mime_type=file.content_type or "application/octet-stream",
            conversation_id=conversation_id or None,
            message_id=message_id or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"file": saved}


# ------------------------------------------------------------------
# Stage 11 static routes (declared BEFORE /{file_id} routes)
# ------------------------------------------------------------------

@router.get("/capabilities")
async def get_file_intelligence_capabilities(request: Request) -> dict[str, Any]:
    return request.app.state.file_intelligence.get_capabilities()


@router.post("/upload", status_code=201)
async def upload_and_extract_document(
    request: Request,
    file: UploadFile = File(...),
    project_id: str | None = Form(default=None),
    focus_category: str | None = Form(default=None),
    privacy_session: bool = Form(default=False),
    fresh_start: bool = Form(default=False),
) -> Any:
    svc = request.app.state.file_intelligence
    max_bytes = svc.max_upload_bytes
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).",
        )
    try:
        return svc.register_and_extract(
            filename=file.filename or "upload",
            data=data,
            mime_type=file.content_type or "application/octet-stream",
            project_id=project_id or None,
            focus_category=focus_category or None,
            privacy_session=privacy_session,
            fresh_start=fresh_start,
        )
    except (FileIntelligenceError, ValueError) as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/search")
async def search_documents(request: Request, payload: FileSearchRequest) -> Any:
    try:
        results = request.app.state.file_intelligence.search_documents(
            payload.query,
            file_ids=payload.file_ids,
            project_id=payload.project_id,
            focus_category=payload.focus_category,
            privacy_session=payload.privacy_session,
            limit=payload.limit,
        )
        return {"count": len(results), "results": results}
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


@router.post("/analyze")
async def analyze_multiple_documents(request: Request, payload: FileAnalyzeRequest) -> Any:
    try:
        return request.app.state.file_intelligence.analyze_multiple(
            payload.file_ids,
            question=payload.question,
            privacy_session=payload.privacy_session,
            project_id=payload.project_id,
            focus_category=payload.focus_category,
        )
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


@router.post("/compare")
async def compare_documents(request: Request, payload: FileCompareRequest) -> Any:
    try:
        return request.app.state.file_intelligence.compare_documents(
            payload.file_id_a,
            payload.file_id_b,
            privacy_session=payload.privacy_session,
            project_id=payload.project_id,
            focus_category=payload.focus_category,
        )
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


@router.post("/create", status_code=201)
async def create_document(request: Request, payload: FileCreateRequest) -> Any:
    try:
        return request.app.state.file_intelligence.create_document(
            filename=payload.filename,
            doc_format=payload.doc_format,
            title=payload.title,
            content=payload.content,
            paragraphs=payload.paragraphs,
            sheets=payload.sheets,
            slides=payload.slides,
            rows=payload.rows,
            data=payload.data,
            sections=payload.sections,
            project_id=payload.project_id,
            focus_category=payload.focus_category,
            privacy_session=payload.privacy_session,
        )
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


@router.post("/approvals/{approval_id}")
async def resolve_file_approval(
    request: Request, approval_id: str, payload: FileApprovalDecisionRequest
) -> Any:
    try:
        rec = request.app.state.file_intelligence.resolve_approval(
            approval_id,
            approved=payload.approved,
            decision_note=payload.decision_note,
        )
        return {"approval": rec.to_dict()}
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


# ------------------------------------------------------------------
# Stage 11 parameterized routes
# ------------------------------------------------------------------

@router.get("/{file_id}/inspect")
async def inspect_file(
    request: Request,
    file_id: str,
    project_id: str | None = Query(default=None),
    focus_category: str | None = Query(default=None),
    privacy_session: bool = Query(default=False),
) -> Any:
    try:
        doc = request.app.state.file_intelligence.inspect_file(
            file_id,
            project_id=project_id,
            focus_category=focus_category,
            privacy_session=privacy_session,
        )
        return {"document": doc.to_dict()}
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


@router.post("/{file_id}/extract")
async def extract_file(
    request: Request,
    file_id: str,
    project_id: str | None = Query(default=None),
    focus_category: str | None = Query(default=None),
    privacy_session: bool = Query(default=False),
) -> Any:
    try:
        doc = request.app.state.file_intelligence.inspect_file(
            file_id,
            project_id=project_id,
            focus_category=focus_category,
            privacy_session=privacy_session,
        )
        return {"document": doc.to_dict()}
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


@router.post("/{file_id}/ocr")
async def ocr_file(
    request: Request,
    file_id: str,
    project_id: str | None = Query(default=None),
    focus_category: str | None = Query(default=None),
    privacy_session: bool = Query(default=False),
) -> Any:
    try:
        return request.app.state.file_intelligence.run_ocr(
            file_id,
            project_id=project_id,
            focus_category=focus_category,
            privacy_session=privacy_session,
        )
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


@router.post("/{file_id}/summarize")
async def summarize_file(
    request: Request, file_id: str, payload: FileSummarizeRequest
) -> Any:
    try:
        return request.app.state.file_intelligence.summarize_document(
            file_id,
            question=payload.question,
            privacy_session=payload.privacy_session,
            project_id=payload.project_id,
            focus_category=payload.focus_category,
        )
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


@router.post("/{file_id}/edit")
async def edit_file(request: Request, file_id: str, payload: FileEditRequest) -> Any:
    try:
        return request.app.state.file_intelligence.edit_document(
            file_id,
            new_content=payload.new_content,
            append_paragraphs=payload.append_paragraphs,
            overwrite_original=payload.overwrite_original,
            confirmed_approval_id=payload.confirmed_approval_id,
            privacy_session=payload.privacy_session,
            project_id=payload.project_id,
            focus_category=payload.focus_category,
        )
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


@router.post("/{file_id}/convert")
async def convert_file(
    request: Request, file_id: str, payload: FileConvertRequest
) -> Any:
    try:
        return request.app.state.file_intelligence.convert_document(
            file_id,
            payload.target_format,
            privacy_session=payload.privacy_session,
            project_id=payload.project_id,
            focus_category=payload.focus_category,
        )
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


@router.post("/{file_id}/safe-delete")
async def safe_delete_file(
    request: Request, file_id: str, payload: FileSafeDeleteRequest
) -> Any:
    try:
        return request.app.state.file_intelligence.request_delete_file(
            file_id,
            confirmed_approval_id=payload.confirmed_approval_id,
            privacy_session=payload.privacy_session,
        )
    except FileIntelligenceError as exc:
        resp = _handle_file_intel_error(exc)
        if resp is not None:
            return resp
        raise


# ------------------------------------------------------------------
# Existing download / delete routes (preserved unchanged)
# ------------------------------------------------------------------

@router.get("/{file_id}/download")
async def download_file(request: Request, file_id: str) -> FileResponse:
    entry = request.app.state.files.get_managed_file(file_id)
    if not entry:
        raise HTTPException(status_code=404, detail="File not found.")
    record, path = entry
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Managed file missing on disk.")
    return FileResponse(
        path=str(path),
        media_type=record["mime_type"] or "application/octet-stream",
        filename=record["original_name"],
    )


@router.delete("/{file_id}")
async def delete_file(request: Request, file_id: str) -> dict[str, object]:
    try:
        deleted = request.app.state.files.delete_file(file_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="File not found.")
    return {"ok": True, "id": file_id}
