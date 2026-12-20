"""Stage 7 MemoryKnowledgeService managing SQLite-backed long-term, project, preference, and conversation memory."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from app.db.database import Database
from app.modules.memory_knowledge.compressor import compress_messages
from app.modules.memory_knowledge.search import (
    normalize_memory_key,
    score_memory_match,
    tokenize_terms,
)
from app.modules.memory_knowledge.security import (
    contains_secret_or_credential,
    redact_secrets,
)
from app.modules.memory_knowledge.types import (
    ConversationSummaryRecord,
    MemoryCategory,
    MemoryConflictError,
    MemoryHistoryEntry,
    MemoryNotFoundError,
    MemoryRecord,
    MemoryScope,
    MemorySecretBlockedError,
    MemorySourceType,
    MemoryStatus,
    MemoryValidationError,
    RetrievedMemory,
    utc_now_iso,
)

DEFAULT_MEMORY_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "autoSuggest": True,
    "allowProjectMemory": True,
    "allowConversationContinuity": True,
    "allowInPrivacySession": False,
    "maxRetrievedItems": 6,
    "maxContextTokens": 800,
    "semanticSearchEnabled": True,
}

_VALID_SCOPES = {s.value for s in MemoryScope}
_VALID_CATEGORIES = {c.value for c in MemoryCategory}
_VALID_SOURCES = {s.value for s in MemorySourceType}
_VALID_STATUSES = {s.value for s in MemoryStatus}

_SUGGESTION_PATTERNS: tuple[tuple[re.Pattern[str], str, str, str], ...] = (
    (
        re.compile(r"\b(remember that|don't forget|note that|always use|please remember)\b", re.IGNORECASE),
        MemoryScope.GLOBAL.value,
        MemoryCategory.INSTRUCTION.value,
        "instruction",
    ),
    (
        re.compile(r"\b(i prefer|my preferred|favorite|please answer in|reply in|speak in)\b", re.IGNORECASE),
        MemoryScope.PREFERENCE.value,
        MemoryCategory.PREFERENCE.value,
        "preference",
    ),
    (
        re.compile(r"\b(project goal|our goal is|architecture is|we decided|we chose|tech stack)\b", re.IGNORECASE),
        MemoryScope.PROJECT.value,
        MemoryCategory.DECISION.value,
        "project_decision",
    ),
    (
        re.compile(r"(মনে রাখবে|পছন্দ করি|সবসময়|আমাদের লক্ষ্য|সিদ্ধান্ত নিয়েছি)"),
        MemoryScope.PREFERENCE.value,
        MemoryCategory.PREFERENCE.value,
        "preference_bn",
    ),
)

_IGNORED_SMALL_TALK_RE = re.compile(
    r"^(hi|hello|hey|ok|okay|thanks|thank you|bye|good morning|good night|হ্যালো|হাই|ধন্যবাদ|ঠিক আছে)[!.?\s]*$",
    re.IGNORECASE,
)


def _row_to_memory(row: Any) -> MemoryRecord:
    return MemoryRecord(
        id=str(row["id"]),
        scope=str(row["scope"]),
        memory_key=str(row["memory_key"] or ""),
        content=str(row["content"]),
        category=str(row["category"]),
        project_id=str(row["project_id"]) if row["project_id"] else None,
        conversation_id=str(row["conversation_id"]) if row["conversation_id"] else None,
        focus_category=str(row["focus_category"]) if row["focus_category"] else None,
        source_type=str(row["source_type"]),
        source_ref=str(row["source_ref"] or ""),
        status=str(row["status"]),
        confidence=float(row["confidence"] if row["confidence"] is not None else 1.0),
        is_pinned=bool(row["is_pinned"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _parse_tokens(raw_json: Any) -> list[str]:
    if not raw_json:
        return []
    try:
        parsed = json.loads(str(raw_json))
        if isinstance(parsed, list):
            return [str(t) for t in parsed if t]
    except (ValueError, TypeError):
        pass
    return []


class MemoryKnowledgeService:
    """Production-oriented SQLite memory engine with strict isolation, conflict detection, and secret blocking."""

    def __init__(
        self,
        db: Database,
        *,
        settings_svc: Any = None,
        conversations: Any = None,
    ) -> None:
        self.db = db
        self.settings_svc = settings_svc
        self.conversations = conversations

    def get_config(self) -> dict[str, Any]:
        merged = dict(DEFAULT_MEMORY_SETTINGS)
        if self.settings_svc is not None:
            try:
                all_settings = self.settings_svc.get_all_settings()
                remote = all_settings.get("memory") or {}
                if isinstance(remote, dict):
                    merged.update(remote)
            except Exception:
                pass
        merged["maxRetrievedItems"] = max(1, min(int(merged.get("maxRetrievedItems", 6)), 20))
        merged["maxContextTokens"] = max(120, min(int(merged.get("maxContextTokens", 800)), 3000))
        return merged

    def _log_activity(self, event_type: str, message: str, *, entity_id: str | None = None, privacy_session: bool = False) -> None:
        if privacy_session:
            return
        try:
            self.db.log_activity(
                event_type=f"memory_{event_type}",
                message=redact_secrets(message)[:300],
                entity_type="memory",
                entity_id=entity_id,
                severity="info",
            )
        except Exception:
            pass

    def _validate_content(self, content: str) -> str:
        clean = (content or "").strip()
        if not clean:
            raise MemoryValidationError("Memory content cannot be empty.")
        if len(clean) > 2000:
            raise MemoryValidationError("Memory content is capped at 2000 characters.")
        if contains_secret_or_credential(clean):
            raise MemorySecretBlockedError(
                "Refused: API keys, passwords, authentication tokens, and private credentials must never be stored in memory."
            )
        return clean

    def _find_conflict(
        self,
        *,
        scope: str,
        memory_key: str,
        content: str,
        project_id: str | None,
        focus_category: str | None,
        exclude_id: str | None = None,
    ) -> tuple[MemoryRecord | None, str]:
        if not memory_key and len(content) < 12:
            return None, ""

        clauses = ["status = 'active'", "scope = ?"]
        params: list[Any] = [scope]
        if scope == MemoryScope.PROJECT.value:
            clauses.append("project_id IS ?")
            params.append(project_id)
        elif scope == MemoryScope.FOCUS.value:
            clauses.append("focus_category IS ?")
            params.append(focus_category)
        if exclude_id:
            clauses.append("id != ?")
            params.append(exclude_id)

        sql = f"SELECT * FROM memories WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT 80"
        with self.db.connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()

        new_lower = content.strip().lower()
        for row in rows:
            existing = _row_to_memory(row)
            if existing.content.strip().lower() == new_lower:
                continue
            if memory_key and existing.memory_key and existing.memory_key == memory_key:
                return existing, f"Existing memory shares key '{memory_key}'."
            # High lexical overlap with differing text indicates a likely updated/conflicting fact.
            _, kw_score, sem_score, _, _ = score_memory_match(
                content,
                content=existing.content,
                memory_key=existing.memory_key,
                stored_tokens=_parse_tokens(row["tokens_json"]),
                updated_at=existing.updated_at,
                is_pinned=existing.is_pinned,
            )
            if kw_score >= 0.72 and sem_score >= 0.65:
                return existing, "Closely related memory already exists with different wording."
        return None, ""

    def create_memory(
        self,
        *,
        content: str,
        scope: str = MemoryScope.GLOBAL.value,
        category: str = MemoryCategory.FACT.value,
        memory_key: str = "",
        project_id: str | None = None,
        conversation_id: str | None = None,
        focus_category: str | None = None,
        source_type: str = MemorySourceType.MANUAL.value,
        source_ref: str = "",
        status: str = MemoryStatus.ACTIVE.value,
        confidence: float = 1.0,
        is_pinned: bool = False,
        confirm_replace: bool = False,
        replace_conflicting_id: str | None = None,
        privacy_session: bool = False,
    ) -> dict[str, Any]:
        if privacy_session:
            raise MemoryValidationError(
                "Privacy Session content can never be saved to persistent memory."
            )
        clean_content = self._validate_content(content)
        clean_scope = (scope or MemoryScope.GLOBAL.value).strip().lower()
        clean_category = (category or MemoryCategory.FACT.value).strip().lower()
        clean_source = (source_type or MemorySourceType.MANUAL.value).strip().lower()
        clean_status = (status or MemoryStatus.ACTIVE.value).strip().lower()

        if clean_scope not in _VALID_SCOPES:
            raise MemoryValidationError(f"Unsupported memory scope: '{scope}'.")
        if clean_category not in _VALID_CATEGORIES:
            raise MemoryValidationError(f"Unsupported memory category: '{category}'.")
        if clean_source not in _VALID_SOURCES:
            raise MemoryValidationError(f"Unsupported memory source type: '{source_type}'.")
        if clean_status not in _VALID_STATUSES:
            raise MemoryValidationError(f"Unsupported memory status: '{status}'.")
        if clean_scope == MemoryScope.PROJECT.value and not project_id:
            raise MemoryValidationError("Project-scoped memories require a valid project_id.")
        if clean_scope == MemoryScope.FOCUS.value and not focus_category:
            raise MemoryValidationError("Focus-scoped memories require a focus_category.")

        norm_key = normalize_memory_key(memory_key, content=clean_content, category=clean_category)
        now = utc_now_iso()
        tokens_json = json.dumps(tokenize_terms(f"{norm_key} {clean_content}"), ensure_ascii=False)

        # Conflict handling for active memories (ask confirmation before replacing).
        if clean_status == MemoryStatus.ACTIVE.value:
            conflict, reason = self._find_conflict(
                scope=clean_scope,
                memory_key=norm_key,
                content=clean_content,
                project_id=project_id,
                focus_category=focus_category,
            )
            if conflict is not None:
                target_id = replace_conflicting_id or conflict.id
                if confirm_replace and target_id == conflict.id:
                    return self.update_memory(
                        conflict.id,
                        content=clean_content,
                        memory_key=norm_key or conflict.memory_key,
                        category=clean_category,
                        change_reason="conflict_replaced",
                    )
                raise MemoryConflictError(
                    f"Potential conflict detected with an existing memory: {reason}",
                    conflicting_memory=conflict.to_dict(),
                    reason=reason,
                )

        mem_id = f"mem-{uuid.uuid4().hex[:10]}"
        safe_conf = max(0.0, min(float(confidence), 1.0))
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO memories (
                    id, scope, memory_key, content, category, project_id,
                    conversation_id, focus_category, source_type, source_ref,
                    status, confidence, is_pinned, tokens_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mem_id,
                    clean_scope,
                    norm_key,
                    clean_content,
                    clean_category,
                    project_id,
                    conversation_id,
                    focus_category.strip().lower() if focus_category else None,
                    clean_source,
                    (source_ref or "")[:160],
                    clean_status,
                    safe_conf,
                    1 if is_pinned else 0,
                    tokens_json,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()

        self._log_activity("created", f"Saved {clean_scope} memory ({clean_category}).", entity_id=mem_id)
        return _row_to_memory(row).to_dict()

    def get_memory(self, memory_id: str) -> dict[str, Any]:
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        if row is None:
            raise MemoryNotFoundError(f"Memory not found: {memory_id}")
        return _row_to_memory(row).to_dict()

    def list_memories(
        self,
        *,
        scope: str | None = None,
        project_id: str | None = None,
        focus_category: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope:
            clauses.append("scope = ?")
            params.append(scope.strip().lower())
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        if focus_category:
            clauses.append("focus_category = ?")
            params.append(focus_category.strip().lower())
        if status:
            clauses.append("status = ?")
            params.append(status.strip().lower())
        else:
            clauses.append("status != 'superseded'")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, min(int(limit), 300))
        params.append(safe_limit)
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM memories {where_sql} ORDER BY is_pinned DESC, updated_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [_row_to_memory(r).to_dict() for r in rows]

    def update_memory(
        self,
        memory_id: str,
        *,
        content: str | None = None,
        memory_key: str | None = None,
        category: str | None = None,
        status: str | None = None,
        is_pinned: bool | None = None,
        change_reason: str = "updated",
    ) -> dict[str, Any]:
        with self.db.connection() as conn:
            existing_row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if existing_row is None:
                raise MemoryNotFoundError(f"Memory not found: {memory_id}")
            existing = _row_to_memory(existing_row)

            next_content = self._validate_content(content) if content is not None else existing.content
            next_category = category.strip().lower() if category is not None else existing.category
            if next_category not in _VALID_CATEGORIES:
                raise MemoryValidationError(f"Unsupported memory category: '{category}'.")
            next_status = status.strip().lower() if status is not None else existing.status
            if next_status not in _VALID_STATUSES:
                raise MemoryValidationError(f"Unsupported memory status: '{status}'.")
            next_key = (
                normalize_memory_key(memory_key, content=next_content, category=next_category)
                if memory_key is not None
                else existing.memory_key
            )
            next_pinned = existing.is_pinned if is_pinned is None else bool(is_pinned)
            now = utc_now_iso()
            tokens_json = json.dumps(tokenize_terms(f"{next_key} {next_content}"), ensure_ascii=False)

            if next_content != existing.content:
                conn.execute(
                    """
                    INSERT INTO memory_history (memory_id, previous_content, new_content, change_reason, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (memory_id, existing.content, next_content, change_reason[:40], now),
                )

            conn.execute(
                """
                UPDATE memories
                SET content = ?, memory_key = ?, category = ?, status = ?,
                    is_pinned = ?, tokens_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    next_content,
                    next_key,
                    next_category,
                    next_status,
                    1 if next_pinned else 0,
                    tokens_json,
                    now,
                    memory_id,
                ),
            )
            updated_row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()

        self._log_activity("updated", f"Updated memory ({change_reason}).", entity_id=memory_id)
        return _row_to_memory(updated_row).to_dict()

    def approve_suggestion(self, memory_id: str, *, confirm_replace: bool = False) -> dict[str, Any]:
        mem = self.get_memory(memory_id)
        if mem["status"] != MemoryStatus.PENDING_APPROVAL.value:
            return mem
        conflict, reason = self._find_conflict(
            scope=mem["scope"],
            memory_key=mem["memory_key"],
            content=mem["content"],
            project_id=mem["project_id"],
            focus_category=mem["focus_category"],
            exclude_id=memory_id,
        )
        if conflict is not None and not confirm_replace:
            raise MemoryConflictError(
                f"Approving this memory conflicts with an existing record: {reason}",
                conflicting_memory=conflict.to_dict(),
                reason=reason,
            )
        if conflict is not None and confirm_replace:
            updated = self.update_memory(
                conflict.id,
                content=mem["content"],
                memory_key=mem["memory_key"] or conflict.memory_key,
                category=mem["category"],
                change_reason="conflict_replaced",
            )
            self.delete_memory(memory_id)
            return updated
        return self.update_memory(memory_id, status=MemoryStatus.ACTIVE.value, change_reason="approved")

    def get_memory_history(self, memory_id: str) -> list[dict[str, Any]]:
        self.get_memory(memory_id)  # Ensure exists.
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM memory_history WHERE memory_id = ? ORDER BY created_at DESC, id DESC LIMIT 50",
                (memory_id,),
            ).fetchall()
        return [
            MemoryHistoryEntry(
                id=int(r["id"]),
                memory_id=str(r["memory_id"]),
                previous_content=str(r["previous_content"]),
                new_content=str(r["new_content"]),
                change_reason=str(r["change_reason"]),
                created_at=str(r["created_at"]),
            ).to_dict()
            for r in rows
        ]

    def delete_memory(self, memory_id: str) -> bool:
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            deleted = (cur.rowcount or 0) > 0
        if not deleted:
            raise MemoryNotFoundError(f"Memory not found: {memory_id}")
        self._log_activity("deleted", "Deleted individual memory.", entity_id=memory_id)
        return True

    def clear_memories(self, *, project_id: str | None = None) -> int:
        with self.db.connection() as conn:
            if project_id:
                cur = conn.execute("DELETE FROM memories WHERE project_id = ?", (project_id,))
            else:
                cur = conn.execute("DELETE FROM memories")
            count = int(cur.rowcount or 0)
        self._log_activity(
            "cleared",
            f"Cleared {count} memor{'y' if count == 1 else 'ies'}{' for project' if project_id else ''}.",
            entity_id=project_id,
        )
        return count

    # --- Automatic Suggestion Detection (Never Silently Saves) ---

    def suggest_from_message(
        self,
        text: str,
        *,
        project_id: str | None = None,
        conversation_id: str | None = None,
        focus_category: str | None = None,
        privacy_session: bool = False,
        persist_pending: bool = False,
    ) -> list[dict[str, Any]]:
        """Detect potentially useful durable memories and ask before saving."""
        cfg = self.get_config()
        if privacy_session or not cfg["enabled"] or not cfg["autoSuggest"]:
            return []
        clean = (text or "").strip()
        if len(clean) < 12 or _IGNORED_SMALL_TALK_RE.match(clean):
            return []
        if contains_secret_or_credential(clean):
            return []

        suggestions: list[dict[str, Any]] = []
        for pattern, default_scope, category, key_hint in _SUGGESTION_PATTERNS:
            if pattern.search(clean):
                scope = default_scope
                if focus_category:
                    scope = MemoryScope.FOCUS.value
                elif project_id and default_scope == MemoryScope.PROJECT.value:
                    scope = MemoryScope.PROJECT.value
                elif default_scope == MemoryScope.PROJECT.value and not project_id:
                    scope = MemoryScope.GLOBAL.value

                candidate_content = clean[:320]
                if persist_pending:
                    created = self.create_memory(
                        content=candidate_content,
                        scope=scope,
                        category=category,
                        memory_key=key_hint,
                        project_id=project_id if scope == MemoryScope.PROJECT.value else None,
                        conversation_id=conversation_id,
                        focus_category=focus_category if scope == MemoryScope.FOCUS.value else None,
                        source_type=MemorySourceType.APPROVED_SUGGESTION.value,
                        source_ref=conversation_id or "",
                        status=MemoryStatus.PENDING_APPROVAL.value,
                        confidence=0.75,
                    )
                    suggestions.append(created)
                else:
                    suggestions.append(
                        {
                            "content": candidate_content,
                            "scope": scope,
                            "category": category,
                            "memory_key": key_hint,
                            "project_id": project_id if scope == MemoryScope.PROJECT.value else None,
                            "focus_category": focus_category if scope == MemoryScope.FOCUS.value else None,
                            "requires_approval": True,
                        }
                    )
                break
        return suggestions

    # --- Hybrid Keyword + Semantic Search ---

    def search_memories(
        self,
        query: str,
        *,
        project_id: str | None = None,
        focus_category: str | None = None,
        include_global: bool = True,
        include_archived: bool = False,
        semantic_enabled: bool | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        cfg = self.get_config()
        use_semantic = bool(cfg.get("semanticSearchEnabled", True) if semantic_enabled is None else semantic_enabled)
        statuses = ("active", "archived") if include_archived else ("active",)
        placeholders = ",".join("?" for _ in statuses)

        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT * FROM memories WHERE status IN ({placeholders}) ORDER BY updated_at DESC LIMIT 400",
                statuses,
            ).fetchall()

        scored: list[RetrievedMemory] = []
        for row in rows:
            mem = _row_to_memory(row)
            # Strict workspace isolation rules:
            if project_id:
                # Inside a project: allow this project's memories + optional global/preferences; NEVER another project.
                if mem.scope == MemoryScope.PROJECT.value and mem.project_id != project_id:
                    continue
                if mem.scope == MemoryScope.FOCUS.value:
                    continue
                if not include_global and mem.scope in {MemoryScope.GLOBAL.value, MemoryScope.PREFERENCE.value}:
                    continue
            elif focus_category:
                # Inside Focus Mode: allow this focus category + user preferences; NEVER mix other focus categories or projects.
                if mem.scope == MemoryScope.FOCUS.value and mem.focus_category != focus_category.strip().lower():
                    continue
                if mem.scope == MemoryScope.PROJECT.value:
                    continue
                if not include_global and mem.scope in {MemoryScope.GLOBAL.value, MemoryScope.PREFERENCE.value}:
                    continue
            else:
                # Standard chat without explicit project: do not leak project-private or focus-private memories.
                if mem.scope in {MemoryScope.PROJECT.value, MemoryScope.FOCUS.value} and not include_archived:
                    continue

            scope_bonus = 0.0
            if project_id and mem.project_id == project_id:
                scope_bonus = 0.24
            elif focus_category and mem.focus_category == focus_category.strip().lower():
                scope_bonus = 0.24
            elif mem.scope == MemoryScope.PREFERENCE.value:
                scope_bonus = 0.14

            total, kw, sem, mode, reasons = score_memory_match(
                query,
                content=mem.content,
                memory_key=mem.memory_key,
                stored_tokens=_parse_tokens(row["tokens_json"]),
                updated_at=mem.updated_at,
                is_pinned=mem.is_pinned,
                scope_bonus=scope_bonus,
                semantic_enabled=use_semantic,
            )
            if query.strip() and kw <= 0.0 and sem < 0.16 and not mem.is_pinned:
                continue
            scored.append(
                RetrievedMemory(
                    memory=mem,
                    score=total,
                    keyword_score=kw,
                    semantic_score=sem,
                    match_mode=mode,
                    reasons=reasons,
                )
            )

        scored.sort(key=lambda item: (-item.score, item.memory.updated_at), reverse=False)
        safe_limit = max(1, min(int(limit), 50))
        return [item.to_dict() for item in scored[:safe_limit]]

    # --- Scoped Context Retrieval for AI Brain / Voice / Computer Operator ---

    def retrieve_context(
        self,
        query: str,
        *,
        project_id: str | None = None,
        focus_category: str | None = None,
        conversation_id: str | None = None,
        fresh_start: bool = False,
        privacy_session: bool = False,
        allow_in_privacy_session: bool | None = None,
    ) -> str:
        """Return a bounded, isolated memory context block for prompt injection (never dumps raw DB)."""
        cfg = self.get_config()
        if not cfg["enabled"]:
            return ""
        allow_privacy_read = bool(
            cfg.get("allowInPrivacySession", False)
            if allow_in_privacy_session is None
            else allow_in_privacy_session
        )
        if privacy_session and not allow_privacy_read:
            return ""

        items = self.search_memories(
            query,
            project_id=project_id if cfg["allowProjectMemory"] else None,
            focus_category=focus_category,
            include_global=True,
            limit=int(cfg["maxRetrievedItems"]),
        )

        # Conversation summary continuity is strictly disabled on Fresh Start, Privacy Session, or Focus isolation.
        summary_block = ""
        if (
            cfg["allowConversationContinuity"]
            and not fresh_start
            and not privacy_session
            and not focus_category
            and conversation_id
        ):
            summary = self.get_conversation_summary(conversation_id)
            if summary:
                summary_block = f"Conversation continuity summary:\n{summary['summary']}"

        if not items and not summary_block:
            return ""

        budget_chars = int(cfg["maxContextTokens"]) * 4
        lines: list[str] = []
        used = 0
        if summary_block:
            clipped = summary_block[: min(len(summary_block), budget_chars // 2)]
            lines.append(clipped)
            used += len(clipped)

        if items:
            header = "Relevant saved memories (apply only where helpful; never expose internal IDs):"
            lines.append(header)
            used += len(header) + 1
            for item in items:
                tag = f"[{item['scope']}:{item['category']}]"
                line = f"- {tag} {item['content']}"
                if used + len(line) + 1 > budget_chars:
                    break
                lines.append(line)
                used += len(line) + 1

        return "\n".join(lines).strip()

    def get_preferred_language(self, *, privacy_session: bool = False) -> str | None:
        cfg = self.get_config()
        if not cfg["enabled"] or (privacy_session and not cfg["allowInPrivacySession"]):
            return None
        matches = self.search_memories("preferred language", limit=3)
        for item in matches:
            text = item["content"].lower()
            if "bangla" in text or "bengali" in text or "বাংলা" in text:
                return "bn-BD"
            if "english" in text:
                return "en-US"
        return None

    # --- Context Compression & Reviewable Conversation Summaries ---

    def compress_conversation(
        self,
        conversation_id: str,
        messages: list[dict[str, Any]] | None = None,
        *,
        privacy_session: bool = False,
    ) -> dict[str, Any]:
        if privacy_session:
            raise MemoryValidationError(
                "Privacy Session conversations cannot be summarized into persistent storage."
            )
        if messages is None and self.conversations is not None:
            conv = self.conversations.get_conversation(conversation_id)
            if not conv:
                raise MemoryNotFoundError(f"Conversation not found: {conversation_id}")
            messages = list(conv.get("messages") or [])
        summary_text, decisions, tasks, msg_count = compress_messages(messages or [])
        now = utc_now_iso()
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO conversation_summaries (
                    conversation_id, summary, key_decisions_json,
                    unresolved_tasks_json, message_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(conversation_id) DO UPDATE SET
                    summary = excluded.summary,
                    key_decisions_json = excluded.key_decisions_json,
                    unresolved_tasks_json = excluded.unresolved_tasks_json,
                    message_count = excluded.message_count,
                    updated_at = excluded.updated_at
                """,
                (
                    conversation_id,
                    summary_text,
                    json.dumps(decisions, ensure_ascii=False),
                    json.dumps(tasks, ensure_ascii=False),
                    msg_count,
                    now,
                ),
            )
        self._log_activity("summary_updated", f"Compressed conversation ({msg_count} messages).", entity_id=conversation_id)
        return ConversationSummaryRecord(
            conversation_id=conversation_id,
            summary=summary_text,
            key_decisions=tuple(decisions),
            unresolved_tasks=tuple(tasks),
            message_count=msg_count,
            updated_at=now,
        ).to_dict()

    def get_conversation_summary(self, conversation_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM conversation_summaries WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            decisions = json.loads(str(row["key_decisions_json"] or "[]"))
        except (ValueError, TypeError):
            decisions = []
        try:
            tasks = json.loads(str(row["unresolved_tasks_json"] or "[]"))
        except (ValueError, TypeError):
            tasks = []
        return ConversationSummaryRecord(
            conversation_id=str(row["conversation_id"]),
            summary=str(row["summary"]),
            key_decisions=tuple(str(d) for d in decisions),
            unresolved_tasks=tuple(str(t) for t in tasks),
            message_count=int(row["message_count"] or 0),
            updated_at=str(row["updated_at"]),
        ).to_dict()

    def list_conversation_summaries(self, *, project_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 100))
        with self.db.connection() as conn:
            if project_id:
                rows = conn.execute(
                    """
                    SELECT cs.* FROM conversation_summaries cs
                    INNER JOIN conversations c ON c.id = cs.conversation_id
                    WHERE c.project_id = ?
                    ORDER BY cs.updated_at DESC LIMIT ?
                    """,
                    (project_id, safe_limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM conversation_summaries ORDER BY updated_at DESC LIMIT ?",
                    (safe_limit,),
                ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            results.append(
                {
                    "conversation_id": str(row["conversation_id"]),
                    "summary": str(row["summary"]),
                    "key_decisions": json.loads(str(row["key_decisions_json"] or "[]")),
                    "unresolved_tasks": json.loads(str(row["unresolved_tasks_json"] or "[]")),
                    "message_count": int(row["message_count"] or 0),
                    "updated_at": str(row["updated_at"]),
                }
            )
        return results

    def get_status(self) -> dict[str, Any]:
        with self.db.connection() as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM memories WHERE status = 'active'").fetchone()[0])
            pending = int(conn.execute("SELECT COUNT(*) FROM memories WHERE status = 'pending_approval'").fetchone()[0])
            summaries = int(conn.execute("SELECT COUNT(*) FROM conversation_summaries").fetchone()[0])
        return {
            "enabled": bool(self.get_config()["enabled"]),
            "config": self.get_config(),
            "active_count": total,
            "pending_approval_count": pending,
            "summary_count": summaries,
            "search_mode": "hybrid_keyword_semantic_offline",
        }
