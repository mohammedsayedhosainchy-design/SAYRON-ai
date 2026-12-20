"""SQLite service for tasks and activity logs."""

from __future__ import annotations

import uuid
from typing import Any

from app.db.database import Database
from app.db.migrations import utc_now_iso

VALID_TASK_STATUSES = {"queued", "running", "paused", "completed", "failed", "cancelled"}


class TasksActivityService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_tasks(self, status: str | None = None) -> list[dict[str, Any]]:
        if status and status in VALID_TASK_STATUSES:
            sql = """
                SELECT id, title, task_type, status, detail, conversation_id, project_id, created_at, updated_at
                FROM tasks
                WHERE status = ?
                ORDER BY updated_at DESC
            """
            params: tuple[Any, ...] = (status,)
        else:
            sql = """
                SELECT id, title, task_type, status, detail, conversation_id, project_id, created_at, updated_at
                FROM tasks
                ORDER BY updated_at DESC
            """
            params = ()

        with self.db.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def create_task(
        self,
        title: str,
        task_type: str = "general",
        detail: str = "",
        conversation_id: str | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("Task title cannot be empty.")
        now = utc_now_iso()
        task_id = f"task-{uuid.uuid4().hex[:12]}"

        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO tasks (id, title, task_type, status, detail, conversation_id, project_id, created_at, updated_at)
                VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?)
                """,
                (task_id, clean_title, task_type.strip() or "general", detail.strip(), conversation_id, project_id, now, now),
            )
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("task_created", "task", task_id, "info", f"Queued task '{clean_title}'.", now),
            )
        return {
            "id": task_id,
            "title": clean_title,
            "task_type": task_type.strip() or "general",
            "status": "queued",
            "detail": detail.strip(),
            "conversation_id": conversation_id,
            "project_id": project_id,
            "created_at": now,
            "updated_at": now,
        }

    def update_task_status(
        self,
        task_id: str,
        status: str,
        detail: str | None = None,
    ) -> dict[str, Any] | None:
        if status not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status: {status}")

        now = utc_now_iso()
        with self.db.connection() as conn:
            existing = conn.execute(
                "SELECT id, title, detail FROM tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
            if not existing:
                return None

            next_detail = existing["detail"] if detail is None else detail.strip()
            conn.execute(
                """
                UPDATE tasks
                SET status = ?, detail = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, next_detail, now, task_id),
            )
            row = conn.execute(
                """
                SELECT id, title, task_type, status, detail, conversation_id, project_id, created_at, updated_at
                FROM tasks
                WHERE id = ?
                """,
                (task_id,),
            ).fetchone()
        return dict(row) if row else None

    def delete_task(self, task_id: str) -> bool:
        with self.db.connection() as conn:
            cursor = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cursor.rowcount > 0

    def list_activity(self, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(limit, 200))
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, event_type, entity_type, entity_id, severity, message, created_at
                FROM activity_logs
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [dict(row) for row in rows]
