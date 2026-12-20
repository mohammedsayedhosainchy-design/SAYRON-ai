"""Managed local file storage & SQLite metadata service.

Strictly confines all stored file reads and deletions inside SAYRON's managed
directory. Never deletes or accesses user files outside managed_files_dir.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path
from typing import Any

from app.db.database import Database
from app.db.migrations import utc_now_iso

FILENAME_SAFE_RE = re.compile(r"[^a-zA-Z0-9._-]")
IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "gif", "svg", "bmp"}
VIDEO_EXTS = {"mp4", "mov", "mkv", "webm", "avi"}
AUDIO_EXTS = {"mp3", "wav", "ogg", "m4a", "flac"}


def classify_file_kind(mime_type: str, filename: str) -> str:
    lower_mime = (mime_type or "").lower()
    if lower_mime.startswith("image/"):
        return "image"
    if lower_mime.startswith("video/"):
        return "video"
    if lower_mime.startswith("audio/"):
        return "audio"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    return "document"


def sanitize_filename(original_name: str) -> str:
    base = Path(original_name).name or "file"
    cleaned = FILENAME_SAFE_RE.sub("_", base).strip("._")
    return cleaned[:120] or "file"


class FilesService:
    def __init__(self, db: Database, managed_dir: Path, max_upload_bytes: int = 50 * 1024 * 1024) -> None:
        self.db = db
        self.managed_dir = Path(managed_dir).resolve()
        self.max_upload_bytes = max_upload_bytes
        self.managed_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_confined(self, relative_path: str) -> Path:
        candidate = (self.managed_dir / relative_path).resolve()
        try:
            candidate.relative_to(self.managed_dir)
        except ValueError as exc:
            raise ValueError("Refused access to path outside SAYRON managed directory.") from exc
        return candidate

    def save_uploaded_bytes(
        self,
        original_name: str,
        data: bytes,
        mime_type: str = "application/octet-stream",
        conversation_id: str | None = None,
        message_id: str | None = None,
    ) -> dict[str, Any]:
        if len(data) > self.max_upload_bytes:
            raise ValueError(
                f"File exceeds maximum allowed size ({self.max_upload_bytes // (1024 * 1024)} MB)."
            )

        safe_original = Path(original_name).name.strip() or "file"
        safe_suffix = sanitize_filename(safe_original)
        file_id = f"file-{uuid.uuid4().hex[:12]}"
        stored_name = f"{file_id}_{safe_suffix}"
        relative_path = stored_name
        target_path = self._resolve_confined(relative_path)

        sha256 = hashlib.sha256(data).hexdigest()
        kind = classify_file_kind(mime_type, safe_original)
        now = utc_now_iso()

        self.managed_dir.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(data)

        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO files (
                        id, original_name, stored_name, relative_path,
                        mime_type, kind, size_bytes, sha256,
                        conversation_id, message_id, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        file_id,
                        safe_original,
                        stored_name,
                        relative_path,
                        mime_type or "application/octet-stream",
                        kind,
                        len(data),
                        sha256,
                        conversation_id,
                        message_id,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    ("file_stored", "file", file_id, "info", f"Stored managed file '{safe_original}'.", now),
                )
        except Exception:
            # Clean up written file if database insert fails.
            if target_path.exists():
                try:
                    target_path.unlink()
                except OSError:
                    pass
            raise

        return {
            "id": file_id,
            "name": safe_original,
            "original_name": safe_original,
            "stored_name": stored_name,
            "mime_type": mime_type or "application/octet-stream",
            "kind": kind,
            "size_bytes": len(data),
            "sha256": sha256,
            "conversation_id": conversation_id,
            "message_id": message_id,
            "created_at": now,
        }

    def list_files(
        self,
        kind: str | None = None,
        search: str = "",
        conversation_id: str | None = None,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: list[Any] = []

        if kind:
            where.append("f.kind = ?")
            params.append(kind)
        if conversation_id:
            where.append("f.conversation_id = ?")
            params.append(conversation_id)
        if search.strip():
            where.append("(f.original_name LIKE ? OR COALESCE(c.title, '') LIKE ?)")
            like = f"%{search.strip()}%"
            params.extend([like, like])

        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        with self.db.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    f.id,
                    f.original_name,
                    f.stored_name,
                    f.mime_type,
                    f.kind,
                    f.size_bytes,
                    f.sha256,
                    f.conversation_id,
                    f.message_id,
                    f.created_at,
                    c.title AS conversation_title
                FROM files f
                LEFT JOIN conversations c ON c.id = f.conversation_id
                {where_sql}
                ORDER BY f.created_at DESC
                """,
                params,
            ).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["name"] = item["original_name"]
            results.append(item)
        return results

    def get_managed_file(self, file_id: str) -> tuple[dict[str, Any], Path] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT id, original_name, stored_name, relative_path, mime_type, kind, size_bytes, sha256, conversation_id, message_id, created_at
                FROM files
                WHERE id = ?
                """,
                (file_id,),
            ).fetchone()
        if not row:
            return None
        path = self._resolve_confined(row["relative_path"])
        return dict(row), path

    def delete_file(self, file_id: str) -> bool:
        entry = self.get_managed_file(file_id)
        if not entry:
            return False
        record, target_path = entry
        now = utc_now_iso()

        # Safety check: ONLY remove file if strictly inside SAYRON managed_dir.
        if target_path.exists() and target_path.is_file():
            target_path.unlink()

        with self.db.connection() as conn:
            conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("file_deleted", "file", file_id, "info", f"Deleted managed file '{record['original_name']}'.", now),
            )
        return True
