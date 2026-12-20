"""SQLite service for managing SAYRON projects."""

from __future__ import annotations

import uuid
from typing import Any

from app.db.database import Database
from app.db.migrations import utc_now_iso


class ProjectsService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_projects(self) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    p.id,
                    p.name,
                    p.description,
                    p.created_at,
                    p.updated_at,
                    COUNT(c.id) AS conversation_count
                FROM projects p
                LEFT JOIN conversations c ON c.project_id = p.id
                GROUP BY p.id
                ORDER BY p.updated_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT id, name, description, created_at, updated_at
                FROM projects
                WHERE id = ?
                """,
                (project_id,),
            ).fetchone()
        return dict(row) if row else None

    def create_project(self, name: str, description: str = "") -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Project name cannot be empty.")
        clean_desc = description.strip()
        now = utc_now_iso()
        project_id = f"proj-{uuid.uuid4().hex[:12]}"

        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO projects (id, name, description, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (project_id, clean_name, clean_desc, now, now),
            )
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("project_created", "project", project_id, "info", f"Created project '{clean_name}'.", now),
            )
        return {
            "id": project_id,
            "name": clean_name,
            "description": clean_desc,
            "created_at": now,
            "updated_at": now,
            "conversation_count": 0,
        }

    def update_project(
        self,
        project_id: str,
        name: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_project(project_id)
        if not existing:
            return None

        next_name = existing["name"] if name is None else name.strip()
        if not next_name:
            raise ValueError("Project name cannot be empty.")
        next_desc = existing["description"] if description is None else description.strip()
        now = utc_now_iso()

        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE projects
                SET name = ?, description = ?, updated_at = ?
                WHERE id = ?
                """,
                (next_name, next_desc, now, project_id),
            )
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("project_updated", "project", project_id, "info", f"Updated project '{next_name}'.", now),
            )
        return {
            "id": project_id,
            "name": next_name,
            "description": next_desc,
            "created_at": existing["created_at"],
            "updated_at": now,
        }

    def delete_project(self, project_id: str) -> bool:
        existing = self.get_project(project_id)
        if not existing:
            return False
        now = utc_now_iso()
        with self.db.connection() as conn:
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("project_deleted", "project", project_id, "info", f"Deleted project '{existing['name']}'.", now),
            )
        return True
