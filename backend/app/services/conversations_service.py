"""SQLite service for persistent conversations and ordered messages."""

from __future__ import annotations

import uuid
from typing import Any

from app.db.database import Database
from app.db.migrations import utc_now_iso

VALID_ROLES = {"user", "assistant", "system"}
VALID_STATUSES = {"sent", "pending", "unconfigured", "error"}
VALID_WORKSPACE_TYPES = {"standard", "focus"}
VALID_FOCUS_CATEGORIES = {"coding", "research", "business", "writing", "general"}


class ConversationsService:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_conversations(
        self,
        search: str = "",
        project_id: str | None = None,
        workspace_type: str | None = None,
        focus_category: str | None = None,
        archived: bool | None = None,
        pinned: bool | None = None,
        include_messages: bool = False,
    ) -> list[dict[str, Any]]:
        query = search.strip()
        params: list[Any] = []
        where: list[str] = []

        if project_id:
            where.append("c.project_id = ?")
            params.append(project_id)

        if workspace_type:
            if workspace_type not in VALID_WORKSPACE_TYPES:
                raise ValueError(f"Invalid workspace_type: {workspace_type}")
            where.append("c.workspace_type = ?")
            params.append(workspace_type)

        if focus_category:
            if focus_category not in VALID_FOCUS_CATEGORIES:
                raise ValueError(f"Invalid focus_category: {focus_category}")
            where.append("c.focus_category = ?")
            params.append(focus_category)

        if archived is not None:
            where.append("c.is_archived = ?")
            params.append(1 if archived else 0)

        if pinned is not None:
            where.append("c.is_pinned = ?")
            params.append(1 if pinned else 0)

        if query:
            like = f"%{query}%"
            # Match titles for all conversations, and message content only for unlocked chats
            # so locked conversation contents cannot be inferred via search probing.
            where.append(
                """
                (
                    c.title LIKE ?
                    OR (
                        c.is_locked = 0
                        AND EXISTS (
                            SELECT 1 FROM messages m
                            WHERE m.conversation_id = c.id AND m.content LIKE ?
                        )
                    )
                )
                """
            )
            params.extend([like, like])

        where_sql = f"WHERE {' AND '.join(where)}" if where else ""

        with self.db.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    c.id,
                    c.title,
                    c.project_id,
                    c.agent_mode_used,
                    c.workspace_type,
                    c.focus_category,
                    c.is_pinned,
                    c.pinned_at,
                    c.is_archived,
                    c.archived_at,
                    c.is_locked,
                    c.locked_at,
                    c.created_at,
                    c.updated_at,
                    (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
                FROM conversations c
                {where_sql}
                ORDER BY c.is_archived ASC, c.is_pinned DESC, c.updated_at DESC
                """,
                params,
            ).fetchall()

            results = [self._serialize_conversation(dict(row)) for row in rows]
            if include_messages and results:
                unlocked_ids = [item["id"] for item in results if not item["is_locked"]]
                msgs_by_conv: dict[str, list[dict[str, Any]]] = {}

                if unlocked_ids:
                    placeholders = ",".join("?" for _ in unlocked_ids)
                    msg_rows = conn.execute(
                        f"""
                        SELECT id, conversation_id, seq, role, content, agent_mode, status, created_at
                        FROM messages
                        WHERE conversation_id IN ({placeholders})
                        ORDER BY conversation_id, seq ASC
                        """,
                        unlocked_ids,
                    ).fetchall()

                    file_rows = conn.execute(
                        f"""
                        SELECT id, original_name, mime_type, kind, size_bytes, conversation_id, message_id, created_at
                        FROM files
                        WHERE conversation_id IN ({placeholders}) AND message_id IS NOT NULL
                        ORDER BY created_at ASC
                        """,
                        unlocked_ids,
                    ).fetchall()

                    files_by_msg: dict[str, list[dict[str, Any]]] = {}
                    for frow in file_rows:
                        msg_id = str(frow["message_id"])
                        files_by_msg.setdefault(msg_id, []).append(
                            {
                                "id": frow["id"],
                                "name": frow["original_name"],
                                "mime_type": frow["mime_type"],
                                "kind": frow["kind"],
                                "size_bytes": frow["size_bytes"],
                                "added_at": frow["created_at"],
                            }
                        )

                    for mrow in msg_rows:
                        m = self._serialize_message(dict(mrow))
                        m["attachments"] = files_by_msg.get(m["id"], [])
                        msgs_by_conv.setdefault(m["conversation_id"], []).append(m)

                for item in results:
                    item["messages"] = [] if item["is_locked"] else msgs_by_conv.get(item["id"], [])
            return results

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    id, title, project_id, agent_mode_used, workspace_type, focus_category,
                    is_pinned, pinned_at, is_archived, archived_at, is_locked, locked_at,
                    created_at, updated_at
                FROM conversations
                WHERE id = ?
                """,
                (conversation_id,),
            ).fetchone()
            if not row:
                return None

            msg_rows = conn.execute(
                """
                SELECT id, conversation_id, seq, role, content, agent_mode, status, created_at
                FROM messages
                WHERE conversation_id = ?
                ORDER BY seq ASC
                """,
                (conversation_id,),
            ).fetchall()

            file_rows = conn.execute(
                """
                SELECT id, original_name, mime_type, kind, size_bytes, message_id, created_at
                FROM files
                WHERE conversation_id = ? AND message_id IS NOT NULL
                ORDER BY created_at ASC
                """,
                (conversation_id,),
            ).fetchall()

        files_by_msg: dict[str, list[dict[str, Any]]] = {}
        for frow in file_rows:
            files_by_msg.setdefault(str(frow["message_id"]), []).append(
                {
                    "id": frow["id"],
                    "name": frow["original_name"],
                    "mime_type": frow["mime_type"],
                    "kind": frow["kind"],
                    "size_bytes": frow["size_bytes"],
                    "added_at": frow["created_at"],
                }
            )

        conv = self._serialize_conversation(dict(row))
        messages = []
        for mrow in msg_rows:
            msg = self._serialize_message(dict(mrow))
            msg["attachments"] = files_by_msg.get(msg["id"], [])
            messages.append(msg)
        conv["messages"] = messages
        conv["message_count"] = len(messages)
        return conv

    def get_conversation_metadata(self, conversation_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    c.id, c.title, c.project_id, c.agent_mode_used, c.workspace_type, c.focus_category,
                    c.is_pinned, c.pinned_at, c.is_archived, c.archived_at, c.is_locked, c.locked_at,
                    c.created_at, c.updated_at,
                    (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
                FROM conversations c
                WHERE c.id = ?
                """,
                (conversation_id,),
            ).fetchone()
        if not row:
            return None
        conv = self._serialize_conversation(dict(row))
        conv["messages"] = []
        return conv

    def create_conversation(
        self,
        title: str = "New Chat",
        project_id: str | None = None,
        agent_mode_used: bool = False,
        workspace_type: str = "standard",
        focus_category: str | None = None,
    ) -> dict[str, Any]:
        clean_title = title.strip() or "New Chat"
        ws_type = (workspace_type or "standard").strip().lower()
        if ws_type not in VALID_WORKSPACE_TYPES:
            raise ValueError(f"Invalid workspace_type: {workspace_type}")

        cat: str | None = focus_category.strip().lower() if isinstance(focus_category, str) and focus_category.strip() else None
        if ws_type == "focus":
            if cat is None:
                cat = "general"
            if cat not in VALID_FOCUS_CATEGORIES:
                raise ValueError(f"Invalid focus_category: {focus_category}")
        else:
            cat = None

        now = utc_now_iso()
        conv_id = f"conv-{uuid.uuid4().hex[:12]}"

        with self.db.connection() as conn:
            if project_id:
                exists = conn.execute(
                    "SELECT 1 FROM projects WHERE id = ?",
                    (project_id,),
                ).fetchone()
                if not exists:
                    raise ValueError(f"Project not found: {project_id}")

            conn.execute(
                """
                INSERT INTO conversations (id, title, project_id, agent_mode_used, workspace_type, focus_category, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conv_id,
                    clean_title[:200],
                    project_id,
                    1 if agent_mode_used else 0,
                    ws_type,
                    cat,
                    now,
                    now,
                ),
            )
            activity_label = (
                f"Created focus workspace '{clean_title[:80]}' ({cat})."
                if ws_type == "focus"
                else f"Created conversation '{clean_title[:80]}'."
            )
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "conversation_created",
                    "conversation",
                    conv_id,
                    "info",
                    activity_label,
                    now,
                ),
            )

        return {
            "id": conv_id,
            "title": clean_title[:200],
            "project_id": project_id,
            "agent_mode_used": bool(agent_mode_used),
            "workspace_type": ws_type,
            "focus_category": cat,
            "is_pinned": False,
            "pinned_at": None,
            "is_archived": False,
            "archived_at": None,
            "is_locked": False,
            "locked_at": None,
            "created_at": now,
            "updated_at": now,
            "message_count": 0,
            "messages": [],
        }

    def update_conversation(
        self,
        conversation_id: str,
        title: str | None = None,
        project_id: str | None = None,
        update_project_id: bool = False,
        is_pinned: bool | None = None,
        is_archived: bool | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_conversation_metadata(conversation_id)
        if not existing:
            return None

        next_title = existing["title"] if title is None else title.strip()
        if not next_title:
            raise ValueError("Conversation title cannot be empty.")

        next_project = existing["project_id"] if not update_project_id else project_id
        now = utc_now_iso()

        next_pinned = existing["is_pinned"] if is_pinned is None else bool(is_pinned)
        next_pinned_at = (
            existing["pinned_at"]
            if is_pinned is None
            else (now if next_pinned else None)
        )

        next_archived = existing["is_archived"] if is_archived is None else bool(is_archived)
        next_archived_at = (
            existing["archived_at"]
            if is_archived is None
            else (now if next_archived else None)
        )
        # Keep unarchived conversations cleanly separated from archived pinned ones.
        if next_archived and is_archived is True:
            next_pinned = False
            next_pinned_at = None

        # Preserve updated_at so organizing (pin/archive/project/rename) never scrambles message activity timestamps.
        changes: list[str] = []
        if title is not None and next_title != existing["title"]:
            changes.append(f"renamed to '{next_title[:60]}'")
        if update_project_id and next_project != existing["project_id"]:
            changes.append("assigned to project" if next_project else "removed from project")
        if is_pinned is not None and next_pinned != existing["is_pinned"]:
            changes.append("pinned" if next_pinned else "unpinned")
        if is_archived is not None and next_archived != existing["is_archived"]:
            changes.append("archived" if next_archived else "restored from archive")

        with self.db.connection() as conn:
            if update_project_id and next_project is not None:
                exists = conn.execute(
                    "SELECT 1 FROM projects WHERE id = ?",
                    (next_project,),
                ).fetchone()
                if not exists:
                    raise ValueError(f"Project not found: {next_project}")

            conn.execute(
                """
                UPDATE conversations
                SET title = ?, project_id = ?, is_pinned = ?, pinned_at = ?, is_archived = ?, archived_at = ?
                WHERE id = ?
                """,
                (
                    next_title[:200],
                    next_project,
                    1 if next_pinned else 0,
                    next_pinned_at,
                    1 if next_archived else 0,
                    next_archived_at,
                    conversation_id,
                ),
            )
            if changes:
                conn.execute(
                    """
                    INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "conversation_updated",
                        "conversation",
                        conversation_id,
                        "info",
                        f"Conversation '{next_title[:60]}': {', '.join(changes)}.",
                        now,
                    ),
                )

        if existing["is_locked"]:
            return self.get_conversation_metadata(conversation_id)
        return self.get_conversation(conversation_id)

    def set_locked(self, conversation_id: str, locked: bool) -> dict[str, Any] | None:
        existing = self.get_conversation_metadata(conversation_id)
        if not existing:
            return None
        now = utc_now_iso()
        locked_at = now if locked else None
        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE conversations
                SET is_locked = ?, locked_at = ?
                WHERE id = ?
                """,
                (1 if locked else 0, locked_at, conversation_id),
            )
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "conversation_lock_changed",
                    "conversation",
                    conversation_id,
                    "info",
                    f"{'Locked' if locked else 'Unlocked'} conversation '{existing['title'][:60]}'.",
                    now,
                ),
            )
        if locked:
            return self.get_conversation_metadata(conversation_id)
        return self.get_conversation(conversation_id)

    def delete_conversation(self, conversation_id: str) -> bool:
        existing = self.get_conversation_metadata(conversation_id)
        if not existing:
            return False
        now = utc_now_iso()
        with self.db.connection() as conn:
            conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "conversation_deleted",
                    "conversation",
                    conversation_id,
                    "info",
                    f"Deleted conversation '{existing['title'][:80]}'.",
                    now,
                ),
            )
        return True

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        agent_mode: bool = False,
        status: str = "sent",
        file_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        if role not in VALID_ROLES:
            raise ValueError(f"Invalid message role: {role}")
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid message status: {status}")

        now = utc_now_iso()
        msg_id = f"msg-{uuid.uuid4().hex[:12]}"

        with self.db.connection() as conn:
            conv_row = conn.execute(
                "SELECT id, agent_mode_used FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
            if not conv_row:
                raise LookupError(f"Conversation not found: {conversation_id}")

            seq_row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM messages WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            next_seq = int(seq_row["next_seq"])

            conn.execute(
                """
                INSERT INTO messages (id, conversation_id, seq, role, content, agent_mode, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (msg_id, conversation_id, next_seq, role, content, 1 if agent_mode else 0, status, now),
            )

            next_agent_flag = 1 if (conv_row["agent_mode_used"] or agent_mode) else 0
            conn.execute(
                """
                UPDATE conversations
                SET updated_at = ?, agent_mode_used = ?
                WHERE id = ?
                """,
                (now, next_agent_flag, conversation_id),
            )

            attached_files: list[dict[str, Any]] = []
            for fid in file_ids or []:
                conn.execute(
                    """
                    UPDATE files
                    SET conversation_id = ?, message_id = ?
                    WHERE id = ?
                    """,
                    (conversation_id, msg_id, fid),
                )
                frow = conn.execute(
                    """
                    SELECT id, original_name, mime_type, kind, size_bytes, created_at
                    FROM files
                    WHERE id = ?
                    """,
                    (fid,),
                ).fetchone()
                if frow:
                    attached_files.append(
                        {
                            "id": frow["id"],
                            "name": frow["original_name"],
                            "mime_type": frow["mime_type"],
                            "kind": frow["kind"],
                            "size_bytes": frow["size_bytes"],
                            "added_at": frow["created_at"],
                        }
                    )

        return {
            "id": msg_id,
            "conversation_id": conversation_id,
            "seq": next_seq,
            "role": role,
            "content": content,
            "agent_mode": bool(agent_mode),
            "status": status,
            "created_at": now,
            "attachments": attached_files,
        }

    def delete_message(self, message_id: str) -> bool:
        """Delete a single message row (used when retrying a failed assistant response)."""
        with self.db.connection() as conn:
            cursor = conn.execute("DELETE FROM messages WHERE id = ?", (message_id,))
            return cursor.rowcount > 0

    def clear_all_conversations(self) -> int:
        with self.db.connection() as conn:
            count_row = conn.execute("SELECT COUNT(*) AS count FROM conversations").fetchone()
            deleted = int(count_row["count"]) if count_row else 0
            conn.execute("DELETE FROM conversations")
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "conversations_cleared",
                    "conversation",
                    None,
                    "warning",
                    f"Cleared {deleted} conversation(s).",
                    utc_now_iso(),
                ),
            )
            return deleted

    @staticmethod
    def _serialize_conversation(row: dict[str, Any]) -> dict[str, Any]:
        row["agent_mode_used"] = bool(row.get("agent_mode_used"))
        row["workspace_type"] = row.get("workspace_type") or "standard"
        row["focus_category"] = row.get("focus_category") or None
        return row

    @staticmethod
    def _serialize_message(row: dict[str, Any]) -> dict[str, Any]:
        row["agent_mode"] = bool(row.get("agent_mode"))
        return row
