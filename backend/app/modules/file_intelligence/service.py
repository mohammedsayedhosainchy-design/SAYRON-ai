"""Stage 11: File & Document Intelligence — high-level service with SQLite v9, approvals, and Privacy Session isolation."""

from __future__ import annotations

import difflib
import json
import logging
import math
import re
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from app.db.database import Database
from app.modules.file_intelligence.creators import (
    create_csv_bytes,
    create_docx_bytes,
    create_html_report_bytes,
    create_json_bytes,
    create_pdf_report_bytes,
    create_pptx_bytes,
    create_text_bytes,
    create_xlsx_bytes,
)
from app.modules.file_intelligence.parsers import (
    detect_document_capabilities,
    parse_document,
)
from app.modules.file_intelligence.security import (
    get_extension,
    redact_secrets,
    sanitize_filename,
    validate_document_upload,
)
from app.modules.file_intelligence.types import (
    DocumentChunk,
    ExtractedDocument,
    FileApprovalRecord,
    FileApprovalRequiredError,
    FileApprovalStatus,
    FileIntelStatus,
    FileIntelligenceError,
    FileNotFoundIntelError,
    FileRiskLevel,
    FileSecurityError,
    compute_action_fingerprint,
    utc_now_iso,
)

logger = logging.getLogger("sayron.file_intelligence")

_WORD_RE = re.compile(r"[a-zA-Z0-9\u0980-\u09FF]{2,}")


def _tokenize(text: str) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(text or "")]


def _cosine_tf(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    dot = sum(a[k] * b[k] for k in common)
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class FileIntelligenceService:
    """Reads, analyzes, searches, compares, creates, edits, and converts authorized files."""

    def __init__(
        self,
        *,
        db: Database | None = None,
        files_service: Any = None,
        brain: Any = None,
        memory_service: Any = None,
        max_upload_bytes: int = 50 * 1024 * 1024,
    ) -> None:
        self.db = db
        self.files_service = files_service
        self.brain = brain
        self.memory_service = memory_service
        self.max_upload_bytes = max_upload_bytes

        # RAM-only stores for Privacy Session (zero SQLite writes)
        self._ram_docs: dict[str, ExtractedDocument] = {}
        self._ram_raw_bytes: dict[str, bytes] = {}
        self._ram_scopes: dict[str, dict[str, str | None]] = {}
        self._approvals: dict[str, FileApprovalRecord] = {}

    def get_capabilities(self) -> dict[str, Any]:
        optional = detect_document_capabilities()
        return {
            "stage": 11,
            "optional_engines": optional,
            "supported_read_formats": [
                ".pdf", ".docx", ".xlsx", ".csv", ".tsv", ".pptx",
                ".txt", ".md", ".json", ".xml", ".html", ".htm",
                ".yaml", ".yml", ".log", ".jpg", ".jpeg", ".png", ".webp", ".bmp",
            ],
            "legacy_guidance_formats": [".doc", ".xls", ".ppt"],
            "supported_create_formats": [".txt", ".md", ".json", ".csv", ".html", ".docx", ".xlsx", ".pptx", ".pdf"],
            "ocr_available": bool(optional.get("pillow") and optional.get("pytesseract")),
            "pdf_parser": "pypdf" if optional.get("pypdf") else "stdlib_pdf",
            "pdf_creator": "stdlib_pdf_1_4",
        }

    # ------------------------------------------------------------------
    # Upload / Inspection / Extraction
    # ------------------------------------------------------------------

    def register_and_extract(
        self,
        *,
        filename: str,
        data: bytes,
        mime_type: str = "application/octet-stream",
        project_id: str | None = None,
        focus_category: str | None = None,
        privacy_session: bool = False,
        fresh_start: bool = False,
    ) -> dict[str, Any]:
        safe_name = sanitize_filename(filename)
        validate_document_upload(safe_name, len(data), self.max_upload_bytes)

        if privacy_session:
            file_id = f"privfile-{uuid.uuid4().hex[:10]}"
            doc = parse_document(file_id, safe_name, data)
            self._ram_docs[file_id] = doc
            self._ram_raw_bytes[file_id] = data
            self._ram_scopes[file_id] = {"project_id": project_id, "focus_category": focus_category}
            return {"file_id": file_id, "privacy_session": True, "document": doc.to_dict()}

        if self.files_service is not None:
            saved = self.files_service.save_uploaded_bytes(
                original_name=safe_name,
                data=data,
                mime_type=mime_type,
            )
            file_id = str(saved["id"])
        else:
            file_id = f"doc-{uuid.uuid4().hex[:10]}"
            self._ram_raw_bytes[file_id] = data

        doc = parse_document(file_id, safe_name, data)
        if self.files_service is None:
            self._ram_docs[file_id] = doc
        self._ram_scopes[file_id] = {"project_id": project_id, "focus_category": focus_category}
        self._persist_extracted_doc(doc, project_id=project_id, focus_category=focus_category, fresh_start=fresh_start)
        return {"file_id": file_id, "privacy_session": False, "document": doc.to_dict()}

    def _load_file_bytes_and_name(self, file_id: str, *, privacy_session: bool = False) -> tuple[str, bytes]:
        if file_id in self._ram_raw_bytes:
            doc = self._ram_docs.get(file_id)
            return (doc.filename if doc else file_id), self._ram_raw_bytes[file_id]
        if privacy_session:
            raise FileNotFoundIntelError(f"Private file '{file_id}' not found in current session.")
        if self.files_service is not None:
            entry = self.files_service.get_managed_file(file_id)
            if entry:
                record, path = entry
                if Path(path).is_file():
                    return str(record["original_name"]), Path(path).read_bytes()
        raise FileNotFoundIntelError(f"File '{file_id}' not found.")

    def _assert_scope_allowed(
        self,
        file_id: str,
        *,
        project_id: str | None = None,
        focus_category: str | None = None,
    ) -> None:
        scope = self._ram_scopes.get(file_id)
        if not scope and self.db:
            try:
                with self.db.connection() as conn:
                    row = conn.execute(
                        "SELECT project_id, focus_category FROM file_intelligence_records WHERE file_id = ?",
                        (file_id,),
                    ).fetchone()
                    if row:
                        scope = {"project_id": row["project_id"], "focus_category": row["focus_category"]}
            except Exception:
                scope = None
        if not scope:
            return
        if scope.get("project_id") and project_id and scope["project_id"] != project_id:
            raise FileSecurityError(
                "File belongs to a different project workspace.",
                code="project_scope_denied",
            )
        if scope.get("focus_category") and focus_category and scope["focus_category"] != focus_category:
            raise FileSecurityError(
                "File belongs to a different Focus Mode workspace.",
                code="focus_scope_denied",
            )

    def inspect_file(
        self,
        file_id: str,
        *,
        project_id: str | None = None,
        focus_category: str | None = None,
        privacy_session: bool = False,
    ) -> ExtractedDocument:
        self._assert_scope_allowed(file_id, project_id=project_id, focus_category=focus_category)
        if file_id in self._ram_docs:
            return self._ram_docs[file_id]
        name, data = self._load_file_bytes_and_name(file_id, privacy_session=privacy_session)
        doc = parse_document(file_id, name, data)
        if privacy_session:
            self._ram_docs[file_id] = doc
        else:
            self._persist_extracted_doc(doc, project_id=project_id, focus_category=focus_category)
        return doc

    def run_ocr(
        self,
        file_id: str,
        *,
        privacy_session: bool = False,
        project_id: str | None = None,
        focus_category: str | None = None,
    ) -> dict[str, Any]:
        doc = self.inspect_file(
            file_id,
            project_id=project_id,
            focus_category=focus_category,
            privacy_session=privacy_session,
        )
        caps = detect_document_capabilities()
        if not (caps.get("pillow") and caps.get("pytesseract")):
            return {
                "ok": False,
                "status": "unavailable",
                "file_id": file_id,
                "text": "",
                "message": "OCR engine unavailable (install Pillow, pytesseract, and Tesseract OCR on Windows).",
            }
        return {
            "ok": True,
            "status": doc.status.value,
            "file_id": file_id,
            "text": doc.sanitized_text,
            "engine": doc.engine,
            "warnings": doc.warnings,
        }

    # ------------------------------------------------------------------
    # Search, Summarization, QA, Multi-Document Analysis & Comparison
    # ------------------------------------------------------------------

    def search_documents(
        self,
        query: str,
        *,
        file_ids: list[str] | None = None,
        project_id: str | None = None,
        focus_category: str | None = None,
        privacy_session: bool = False,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        q_tokens = _tokenize(query)
        q_tf = Counter(q_tokens)
        q_lower = (query or "").strip().lower()
        results: list[dict[str, Any]] = []

        candidate_chunks: list[tuple[str, str, str, str]] = []  # (file_id, filename, source_ref, text)
        if file_ids:
            for fid in file_ids:
                doc = self.inspect_file(
                    fid,
                    project_id=project_id,
                    focus_category=focus_category,
                    privacy_session=privacy_session,
                )
                for ch in doc.chunks:
                    candidate_chunks.append((fid, doc.filename, ch.source_ref, ch.text))
        elif privacy_session:
            for fid, doc in self._ram_docs.items():
                scope = self._ram_scopes.get(fid) or {}
                if project_id and scope.get("project_id") not in (None, project_id):
                    continue
                if focus_category and scope.get("focus_category") not in (None, focus_category):
                    continue
                for ch in doc.chunks:
                    candidate_chunks.append((fid, doc.filename, ch.source_ref, ch.text))
        elif self.db:
            with self.db.connection() as conn:
                where: list[str] = []
                params: list[Any] = []
                if project_id:
                    where.append("(r.project_id = ? OR r.project_id IS NULL)")
                    params.append(project_id)
                if focus_category:
                    where.append("(r.focus_category = ? OR r.focus_category IS NULL)")
                    params.append(focus_category)
                where_sql = f"WHERE {' AND '.join(where)}" if where else ""
                rows = conn.execute(
                    f"""
                    SELECT c.file_id, r.filename, c.source_ref, c.text_preview
                    FROM file_intelligence_chunks c
                    JOIN file_intelligence_records r ON r.file_id = c.file_id
                    {where_sql}
                    ORDER BY c.chunk_index ASC
                    LIMIT 500
                    """,
                    params,
                ).fetchall()
                for r in rows:
                    candidate_chunks.append((r["file_id"], r["filename"], r["source_ref"], r["text_preview"]))

        for fid, fname, ref, txt in candidate_chunks:
            t_tf = Counter(_tokenize(txt))
            semantic_score = _cosine_tf(q_tf, t_tf)
            keyword_hits = sum(1 for tok in q_tokens if tok in txt.lower())
            exact_bonus = 0.25 if q_lower and q_lower in txt.lower() else 0.0
            score = semantic_score + (0.15 * keyword_hits) + exact_bonus
            if score > 0:
                results.append(
                    {
                        "file_id": fid,
                        "filename": fname,
                        "source_ref": ref,
                        "score": round(score, 4),
                        "snippet": redact_secrets(txt[:320]),
                    }
                )
        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:limit]

    def summarize_document(
        self,
        file_id: str,
        *,
        question: str | None = None,
        privacy_session: bool = False,
        project_id: str | None = None,
        focus_category: str | None = None,
    ) -> dict[str, Any]:
        doc = self.inspect_file(
            file_id,
            project_id=project_id,
            focus_category=focus_category,
            privacy_session=privacy_session,
        )
        if doc.status not in {FileIntelStatus.READY, FileIntelStatus.INDEXED}:
            return {
                "file_id": file_id,
                "filename": doc.filename,
                "status": doc.status.value,
                "summary": "",
                "sources": [],
                "warnings": doc.warnings,
                "error_message": doc.error_message,
            }

        if question:
            hits = self.search_documents(
                question,
                file_ids=[file_id],
                privacy_session=privacy_session,
                project_id=project_id,
                focus_category=focus_category,
                limit=5,
            )
            sources = [{"source_ref": h["source_ref"], "excerpt": h["snippet"]} for h in hits]
            if not hits:
                return {
                    "file_id": file_id,
                    "filename": doc.filename,
                    "status": "ready",
                    "answer": "Not found in the provided document.",
                    "sources": [],
                    "source_mode": "extractive_grounded",
                    "warnings": doc.warnings,
                }
            answer_text = " ".join(h["snippet"] for h in hits[:3])
            return {
                "file_id": file_id,
                "filename": doc.filename,
                "status": "ready",
                "answer": redact_secrets(answer_text[:1000]),
                "sources": sources,
                "source_mode": "extractive_grounded",
                "warnings": doc.warnings,
            }

        # Deterministic extractive summary grounded strictly in document chunks (never invents facts)
        lead_chunks = doc.chunks[:4]
        summary_lines = [f"[{c.source_ref}] {redact_secrets(c.text[:220])}" for c in lead_chunks]
        return {
            "file_id": file_id,
            "filename": doc.filename,
            "status": "ready",
            "summary": "\n".join(summary_lines) or "Document contains no extractable text.",
            "sources": [{"source_ref": c.source_ref} for c in lead_chunks],
            "metadata": doc.metadata,
            "warnings": doc.warnings,
            "source_mode": "extractive_grounded",
        }

    def analyze_multiple(
        self,
        file_ids: list[str],
        *,
        question: str | None = None,
        privacy_session: bool = False,
        project_id: str | None = None,
        focus_category: str | None = None,
    ) -> dict[str, Any]:
        docs = [
            self.inspect_file(
                fid,
                project_id=project_id,
                focus_category=focus_category,
                privacy_session=privacy_session,
            )
            for fid in file_ids
        ]
        summary_items = [
            {
                "file_id": d.file_id,
                "filename": d.filename,
                "category": d.category,
                "status": d.status.value,
                "chunk_count": len(d.chunks),
                "word_count": d.metadata.get("word_count", 0),
                "warnings": d.warnings,
            }
            for d in docs
        ]
        matches = (
            self.search_documents(
                question,
                file_ids=file_ids,
                privacy_session=privacy_session,
                project_id=project_id,
                focus_category=focus_category,
                limit=8,
            )
            if question
            else []
        )
        return {
            "count": len(docs),
            "documents": summary_items,
            "matches": matches,
            "total_words": sum(int(d.metadata.get("word_count", 0)) for d in docs),
        }

    def compare_documents(
        self,
        file_id_a: str,
        file_id_b: str,
        *,
        privacy_session: bool = False,
        project_id: str | None = None,
        focus_category: str | None = None,
    ) -> dict[str, Any]:
        doc_a = self.inspect_file(file_id_a, project_id=project_id, focus_category=focus_category, privacy_session=privacy_session)
        doc_b = self.inspect_file(file_id_b, project_id=project_id, focus_category=focus_category, privacy_session=privacy_session)

        lines_a = redact_secrets(doc_a.raw_text).splitlines()
        lines_b = redact_secrets(doc_b.raw_text).splitlines()
        ratio = difflib.SequenceMatcher(None, lines_a, lines_b).ratio()
        diff = list(
            difflib.unified_diff(
                lines_a,
                lines_b,
                fromfile=doc_a.filename,
                tofile=doc_b.filename,
                lineterm="",
            )
        )
        added = sum(1 for ln in diff if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff if ln.startswith("-") and not ln.startswith("---"))
        return {
            "file_a": {"file_id": doc_a.file_id, "filename": doc_a.filename},
            "file_b": {"file_id": doc_b.file_id, "filename": doc_b.filename},
            "similarity_ratio": round(ratio, 4),
            "added_lines": added,
            "removed_lines": removed,
            "diff_lines": diff[:200],
            "truncated": len(diff) > 200,
        }

    # ------------------------------------------------------------------
    # Creation, Safe Editing, Format Conversion & Approval Gates
    # ------------------------------------------------------------------

    def create_document(
        self,
        *,
        filename: str,
        doc_format: str,
        title: str = "",
        content: str = "",
        paragraphs: list[str] | None = None,
        sheets: list[dict[str, Any]] | None = None,
        slides: list[dict[str, Any]] | None = None,
        rows: list[list[Any]] | None = None,
        data: Any = None,
        sections: list[dict[str, str]] | None = None,
        project_id: str | None = None,
        focus_category: str | None = None,
        privacy_session: bool = False,
    ) -> dict[str, Any]:
        fmt = doc_format.strip().lower().lstrip(".")
        safe_base = sanitize_filename(filename or f"document.{fmt}")
        if not safe_base.lower().endswith(f".{fmt}"):
            safe_base = sanitize_filename(f"{safe_base}.{fmt}")

        if fmt in {"txt", "md"}:
            payload = create_text_bytes(content or "\n\n".join(paragraphs or []))
            mime = "text/markdown" if fmt == "md" else "text/plain"
        elif fmt == "json":
            payload = create_json_bytes(data if data is not None else {"title": title, "content": content})
            mime = "application/json"
        elif fmt == "csv":
            payload = create_csv_bytes(rows or [[title or "content"], [content]])
            mime = "text/csv"
        elif fmt == "html":
            sec_list = sections or [{"heading": title, "content": content}]
            payload = create_html_report_bytes(title or safe_base, sec_list)
            mime = "text/html"
        elif fmt == "docx":
            p_list = paragraphs if paragraphs is not None else [ln for ln in content.splitlines() if ln.strip()]
            payload = create_docx_bytes(title or safe_base, p_list)
            mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        elif fmt == "xlsx":
            s_list = sheets if sheets is not None else [{"name": "Sheet1", "rows": rows or []}]
            payload = create_xlsx_bytes(s_list)
            mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        elif fmt == "pptx":
            sl_list = slides if slides is not None else [{"title": title or "Slide 1", "body": content}]
            payload = create_pptx_bytes(sl_list)
            mime = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        elif fmt == "pdf":
            pdf_lines = paragraphs if paragraphs is not None else content.splitlines()
            payload = create_pdf_report_bytes(title or safe_base, pdf_lines)
            mime = "application/pdf"
        else:
            raise FileIntelligenceError(f"Unsupported creation format '.{fmt}'.", code="unsupported_format")

        return self.register_and_extract(
            filename=safe_name_check(safe_base),
            data=payload,
            mime_type=mime,
            project_id=project_id,
            focus_category=focus_category,
            privacy_session=privacy_session,
        )

    def edit_document(
        self,
        file_id: str,
        *,
        new_content: str | None = None,
        append_paragraphs: list[str] | None = None,
        overwrite_original: bool = False,
        confirmed_approval_id: str | None = None,
        privacy_session: bool = False,
        project_id: str | None = None,
        focus_category: str | None = None,
    ) -> dict[str, Any]:
        doc = self.inspect_file(file_id, project_id=project_id, focus_category=focus_category, privacy_session=privacy_session)

        # Require explicit confirmation before overwriting original file
        if overwrite_original:
            self._enforce_file_approval(
                file_id=file_id,
                operation="overwrite",
                target_name=doc.filename,
                params={"file_id": file_id, "overwrite": True},
                risk_level=FileRiskLevel.HIGH,
                reason=f"Overwriting original file '{doc.filename}' requires explicit user approval.",
                confirmed_approval_id=confirmed_approval_id,
                privacy_session=privacy_session,
            )

        ext = doc.extension or ".txt"
        base_name = doc.filename.rsplit(".", 1)[0] if "." in doc.filename else doc.filename
        out_name = doc.filename if overwrite_original else f"{base_name}_edited{ext}"

        if ext == ".docx":
            paras = [p for p in doc.raw_text.splitlines() if p.strip() and not p.startswith("[paragraph:")]
            if new_content is not None:
                paras = [ln for ln in new_content.splitlines() if ln.strip()]
            if append_paragraphs:
                paras.extend(append_paragraphs)
            payload = create_docx_bytes(str(doc.metadata.get("title") or base_name), paras)
            mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        else:
            updated = new_content if new_content is not None else doc.raw_text
            if append_paragraphs:
                updated = (updated + "\n\n" + "\n\n".join(append_paragraphs)).strip()
            payload = create_text_bytes(updated)
            mime = "text/plain"

        if overwrite_original and file_id in self._ram_raw_bytes:
            self._ram_raw_bytes[file_id] = payload
            new_doc = parse_document(file_id, doc.filename, payload)
            self._ram_docs[file_id] = new_doc
            return {"file_id": file_id, "overwritten": True, "document": new_doc.to_dict()}

        return self.register_and_extract(
            filename=out_name,
            data=payload,
            mime_type=mime,
            project_id=project_id,
            focus_category=focus_category,
            privacy_session=privacy_session,
        )

    def convert_document(
        self,
        file_id: str,
        target_format: str,
        *,
        privacy_session: bool = False,
        project_id: str | None = None,
        focus_category: str | None = None,
    ) -> dict[str, Any]:
        doc = self.inspect_file(file_id, project_id=project_id, focus_category=focus_category, privacy_session=privacy_session)
        tgt = target_format.strip().lower().lstrip(".")
        base = doc.filename.rsplit(".", 1)[0] if "." in doc.filename else doc.filename
        plain_lines = [c.text for c in doc.chunks]
        joined = "\n\n".join(plain_lines)
        rows = doc.sheets[0]["rows"] if doc.sheets else [[c.source_ref, c.text] for c in doc.chunks]
        return self.create_document(
            filename=f"{base}.{tgt}",
            doc_format=tgt,
            title=str(doc.metadata.get("title") or base),
            content=joined,
            paragraphs=plain_lines,
            rows=rows,
            data={"source": doc.filename, "metadata": doc.metadata, "chunks": [c.to_dict() for c in doc.chunks]},
            project_id=project_id,
            focus_category=focus_category,
            privacy_session=privacy_session,
        )

    def request_delete_file(
        self,
        file_id: str,
        *,
        confirmed_approval_id: str | None = None,
        privacy_session: bool = False,
    ) -> dict[str, Any]:
        name = file_id
        if file_id in self._ram_docs:
            name = self._ram_docs[file_id].filename
        elif self.files_service is not None:
            entry = self.files_service.get_managed_file(file_id)
            if not entry:
                raise FileNotFoundIntelError(f"File '{file_id}' not found.")
            name = str(entry[0]["original_name"])

        self._enforce_file_approval(
            file_id=file_id,
            operation="delete",
            target_name=name,
            params={"file_id": file_id, "operation": "delete"},
            risk_level=FileRiskLevel.HIGH,
            reason=f"Deleting file '{name}' is permanent and requires explicit user approval.",
            confirmed_approval_id=confirmed_approval_id,
            privacy_session=privacy_session,
        )

        self._ram_docs.pop(file_id, None)
        self._ram_raw_bytes.pop(file_id, None)
        self._ram_scopes.pop(file_id, None)
        if not privacy_session and self.files_service is not None:
            self.files_service.delete_file(file_id)
        if not privacy_session and self.db:
            with self.db.connection() as conn:
                conn.execute("DELETE FROM file_intelligence_records WHERE file_id = ?", (file_id,))
        return {"ok": True, "deleted_file_id": file_id}

    def _enforce_file_approval(
        self,
        *,
        file_id: str,
        operation: str,
        target_name: str,
        params: dict[str, Any],
        risk_level: FileRiskLevel,
        reason: str,
        confirmed_approval_id: str | None,
        privacy_session: bool,
    ) -> None:
        fp = compute_action_fingerprint(operation, params)
        appr = self._approvals.get(confirmed_approval_id) if confirmed_approval_id else None
        if not appr or appr.status != FileApprovalStatus.APPROVED:
            appr_id = f"fappr-{uuid.uuid4().hex[:8]}"
            rec = FileApprovalRecord(
                approval_id=appr_id,
                file_id=file_id,
                operation=operation,
                target_name=target_name,
                risk_level=risk_level,
                reason=reason,
                action_fingerprint=fp,
            )
            self._approvals[appr_id] = rec
            if not privacy_session and self.db:
                self._persist_approval(rec)
            raise FileApprovalRequiredError(reason, approval_id=appr_id, action_fingerprint=fp)
        if appr.action_fingerprint != fp:
            appr.status = FileApprovalStatus.INVALIDATED
            raise FileSecurityError(
                "Approval fingerprint mismatch after parameters changed. Fresh approval required.",
                code="stale_approval",
            )

    def resolve_approval(self, approval_id: str, approved: bool, decision_note: str = "") -> FileApprovalRecord:
        rec = self._approvals.get(approval_id)
        if not rec:
            raise FileNotFoundIntelError(f"File approval '{approval_id}' not found.", code="approval_not_found")
        rec.status = FileApprovalStatus.APPROVED if approved else FileApprovalStatus.REJECTED
        rec.decision_note = decision_note
        rec.resolved_at = utc_now_iso()
        if self.db and rec.file_id and not rec.file_id.startswith("privfile-"):
            self._persist_approval(rec)
        return rec

    def cleanup_privacy_session(self) -> int:
        """Clear all RAM-only Privacy Session documents and raw bytes."""
        removed = 0
        for fid in list(self._ram_docs.keys()):
            if fid.startswith("privfile-"):
                self._ram_docs.pop(fid, None)
                self._ram_raw_bytes.pop(fid, None)
                self._ram_scopes.pop(fid, None)
                removed += 1
        return removed

    # ------------------------------------------------------------------
    # SQLite v9 Persistence Helpers (never called in Privacy Session)
    # ------------------------------------------------------------------

    def _persist_extracted_doc(
        self,
        doc: ExtractedDocument,
        *,
        project_id: str | None = None,
        focus_category: str | None = None,
        fresh_start: bool = False,
    ) -> None:
        if not self.db or doc.file_id.startswith("privfile-"):
            return
        now = utc_now_iso()
        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO file_intelligence_records (
                        file_id, filename, extension, category, status,
                        chunk_count, page_count, sheet_count, slide_count,
                        project_id, focus_category, metadata_json, warnings_json,
                        prompt_injection_detected, has_macros, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(file_id) DO UPDATE SET
                        status = excluded.status,
                        chunk_count = excluded.chunk_count,
                        page_count = excluded.page_count,
                        sheet_count = excluded.sheet_count,
                        slide_count = excluded.slide_count,
                        metadata_json = excluded.metadata_json,
                        warnings_json = excluded.warnings_json,
                        prompt_injection_detected = excluded.prompt_injection_detected,
                        has_macros = excluded.has_macros,
                        updated_at = excluded.updated_at
                    """,
                    (
                        doc.file_id,
                        doc.filename,
                        doc.extension,
                        doc.category,
                        doc.status.value,
                        len(doc.chunks),
                        len(doc.pages),
                        len(doc.sheets),
                        len(doc.slides),
                        None if fresh_start else project_id,
                        None if fresh_start else focus_category,
                        json.dumps(doc.metadata),
                        json.dumps(doc.warnings),
                        1 if doc.prompt_injection_detected else 0,
                        1 if doc.has_macros_or_scripts else 0,
                        now,
                        now,
                    ),
                )
                conn.execute("DELETE FROM file_intelligence_chunks WHERE file_id = ?", (doc.file_id,))
                for ch in doc.chunks[:200]:
                    conn.execute(
                        """
                        INSERT INTO file_intelligence_chunks (
                            chunk_id, file_id, chunk_index, source_ref, text_preview, keywords_json
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ch.chunk_id,
                            doc.file_id,
                            ch.chunk_index,
                            ch.source_ref,
                            redact_secrets(ch.text[:2000]),
                            json.dumps(list(dict.fromkeys(_tokenize(ch.text)))[:30]),
                        ),
                    )
        except Exception as exc:
            logger.warning("Could not persist file intelligence metadata: %s", exc)

    def _persist_approval(self, rec: FileApprovalRecord) -> None:
        if not self.db:
            return
        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO file_intelligence_approvals (
                        approval_id, file_id, operation, target_name, risk_level,
                        reason, action_fingerprint, status, decision_note, created_at, resolved_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(approval_id) DO UPDATE SET
                        status = excluded.status,
                        decision_note = excluded.decision_note,
                        resolved_at = excluded.resolved_at
                    """,
                    (
                        rec.approval_id,
                        rec.file_id,
                        rec.operation,
                        rec.target_name,
                        rec.risk_level.value,
                        rec.reason,
                        rec.action_fingerprint,
                        rec.status.value,
                        rec.decision_note,
                        rec.created_at,
                        rec.resolved_at,
                    ),
                )
        except Exception as exc:
            logger.warning("Could not persist file approval record: %s", exc)


def safe_name_check(name: str) -> str:
    return sanitize_filename(name)
