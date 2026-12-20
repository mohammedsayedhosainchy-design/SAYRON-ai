"""Stage 10: Browser Automation — High-level service with SQLite persistence and Privacy Session isolation."""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
import uuid
from typing import Any
from urllib.parse import urlparse

from app.db.database import Database
from app.modules.browser_automation.engine import BrowserAutomationEngine
from app.modules.browser_automation.security import (
    classify_action_risk,
    classify_download_risk,
    ensure_allowed_url,
)
from app.modules.browser_automation.types import (
    BrowserActionResult,
    BrowserApprovalRecord,
    BrowserApprovalStatus,
    BrowserAutomationError,
    BrowserDownloadRecord,
    BrowserRiskLevel,
    BrowserSecurityRefusedError,
    BrowserSessionInfo,
    BrowserStatus,
    BrowserTabInfo,
    BrowserTaskRecord,
    BrowserTaskStatus,
    DOMElementInfo,
    PageExtractionResult,
    compute_action_fingerprint,
    utc_now_iso,
)

logger = logging.getLogger("sayron.browser.service")


class BrowserAutomationService:
    """Coordinates browser automation with SQLite persistence, Stage 7 Memory, Core AI Brain,

    and Privacy Session RAM-only isolation.
    """

    def __init__(
        self,
        *,
        db: Database | None = None,
        engine: BrowserAutomationEngine | None = None,
        brain: Any = None,
        memory_service: Any = None,
        computer_operator: Any = None,
    ) -> None:
        self.db = db
        self.engine = engine or BrowserAutomationEngine()
        self.brain = brain
        self.memory_service = memory_service
        self.computer_operator = computer_operator

        # Ephemeral RAM store for Privacy Session tasks (zero SQLite writes)
        self._ram_tasks: dict[str, BrowserTaskRecord] = {}
        self._ram_history: list[dict[str, Any]] = []
        self._ram_downloads: list[BrowserDownloadRecord] = []

    @property
    def emergency_stopped(self) -> bool:
        return self.engine.emergency_stopped

    def emergency_stop(self) -> None:
        """Cascade emergency stop across the browser engine."""
        self.engine.emergency_stop()
        if self.db:
            try:
                self.db.record_event(
                    event_type="browser_emergency_stop",
                    severity="warning",
                    message="Browser Automation Engine emergency stopped.",
                )
            except Exception:
                pass

    def reset_emergency_stop(self) -> None:
        self.engine.reset_emergency_stop()
        if self.db:
            try:
                self.db.record_event(
                    event_type="browser_reset_stop",
                    severity="info",
                    message="Browser Automation Engine emergency stop reset.",
                )
            except Exception:
                pass

    def get_status(self) -> BrowserSessionInfo:
        return self.engine.get_status()

    def launch(self, *, headless: bool = True, user_data_dir: str | None = None) -> BrowserSessionInfo:
        res = self.engine.launch(headless=headless, user_data_dir=user_data_dir)
        if self.db:
            try:
                self.db.record_event(
                    event_type="browser_launched",
                    severity="info",
                    message=f"Browser launched (driver={res.driver_type}, headless={res.headless}).",
                )
            except Exception:
                pass
        return res

    def close(self) -> None:
        self.engine.close()
        if self.db:
            try:
                self.db.record_event(
                    event_type="browser_closed",
                    severity="info",
                    message="Browser closed.",
                )
            except Exception:
                pass

    # ---------------------------------------------------------------------------
    # Navigation & History
    # ---------------------------------------------------------------------------

    def navigate(
        self,
        url: str,
        *,
        privacy_session: bool = False,
        timeout_ms: int | None = None,
    ) -> BrowserTabInfo:
        tab = self.engine.navigate(url, timeout_ms=timeout_ms)
        self._record_history(url=tab.url, title=tab.title, privacy_session=privacy_session)
        return tab

    def _record_history(self, url: str, title: str, privacy_session: bool) -> None:
        if privacy_session:
            self._ram_history.append({"url": url, "title": title, "visited_at": utc_now_iso()})
            return

        if self.db:
            try:
                now = utc_now_iso()
                hist_id = f"hist-{uuid.uuid4().hex[:8]}"
                with self.db.connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO browser_history (history_id, url, title, visited_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (hist_id, url, title, now),
                    )
            except Exception as exc:
                logger.warning("Could not persist browser history: %s", exc)

    def list_history(self, limit: int = 50, privacy_session: bool = False) -> list[dict[str, Any]]:
        if privacy_session:
            return list(reversed(self._ram_history))[:limit]

        if not self.db:
            return []

        try:
            with self.db.connection() as conn:
                rows = conn.execute(
                    """
                    SELECT history_id, url, title, visited_at
                    FROM browser_history
                    ORDER BY visited_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                return [
                    {
                        "history_id": r["history_id"],
                        "url": r["url"],
                        "title": r["title"],
                        "visited_at": r["visited_at"],
                    }
                    for r in rows
                ]
        except Exception as exc:
            logger.warning("Could not list browser history: %s", exc)
            return []

    # ---------------------------------------------------------------------------
    # Page Content & DOM
    # ---------------------------------------------------------------------------

    def extract_page(self) -> PageExtractionResult:
        return self.engine.extract_page()

    def inspect_dom(self, selector: str | None = None) -> list[DOMElementInfo]:
        return self.engine.inspect_dom(selector)

    def capture_screenshot(self) -> str:
        return self.engine.capture_screenshot()

    # ---------------------------------------------------------------------------
    # Action Execution & Approval
    # ---------------------------------------------------------------------------

    def execute_action(
        self,
        action_type: str,
        params: dict[str, Any],
        *,
        confirmed_approval_id: str | None = None,
        task_id: str | None = None,
        privacy_session: bool = False,
    ) -> BrowserActionResult:
        result = self.engine.execute_action(
            action_type,
            params,
            confirmed_approval_id=confirmed_approval_id,
            task_id=task_id,
        )
        if result.action_type == "navigate" and result.verified:
            url = str(params.get("url") or "")
            self._record_history(url=url, title=result.summary, privacy_session=privacy_session)
        elif result.action_type == "download" and result.verified:
            self._record_download(
                filename=str(result.data.get("filename") or os.path.basename(str(result.data.get("file_path") or "")) or "download.dat"),
                url=str(result.data.get("url") or params.get("url") or ""),
                file_path=str(result.data.get("file_path") or ""),
                size_bytes=int(result.data.get("size_bytes") or 0),
                risk_level=str(result.data.get("risk_level") or "low"),
                approved=bool(confirmed_approval_id),
                privacy_session=privacy_session,
            )
        return result

    def _record_download(
        self,
        *,
        filename: str,
        url: str,
        file_path: str,
        size_bytes: int,
        risk_level: str,
        approved: bool,
        privacy_session: bool,
    ) -> None:
        record = BrowserDownloadRecord(
            download_id=f"dl-{uuid.uuid4().hex[:8]}",
            filename=filename,
            url=url,
            file_path=file_path,
            size_bytes=size_bytes,
            mime_type=mimetypes.guess_type(filename)[0] or "application/octet-stream",
            risk_level=BrowserRiskLevel(risk_level) if risk_level in {r.value for r in BrowserRiskLevel} else BrowserRiskLevel.LOW,
            approved=approved,
            status="completed",
        )
        if privacy_session:
            self._ram_downloads.append(record)
            return
        if self.db:
            try:
                with self.db.connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO browser_downloads (
                            download_id, filename, url, file_path, size_bytes,
                            mime_type, risk_level, approved, status, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            record.download_id,
                            record.filename,
                            record.url,
                            record.file_path,
                            record.size_bytes,
                            record.mime_type,
                            record.risk_level.value,
                            1 if record.approved else 0,
                            record.status,
                            record.created_at,
                        ),
                    )
            except Exception as exc:
                logger.warning("Could not persist browser download: %s", exc)

    def list_downloads(self, limit: int = 50, privacy_session: bool = False) -> list[dict[str, Any]]:
        if privacy_session:
            return [d.to_dict() for d in reversed(self._ram_downloads)][:limit]
        if not self.db:
            return [d.to_dict() for d in reversed(self._ram_downloads)][:limit]
        try:
            with self.db.connection() as conn:
                rows = conn.execute(
                    """
                    SELECT download_id, filename, url, file_path, size_bytes,
                           mime_type, risk_level, approved, status, created_at
                    FROM browser_downloads
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                return [
                    {
                        "download_id": r["download_id"],
                        "filename": r["filename"],
                        "url": r["url"],
                        "file_path": r["file_path"],
                        "size_bytes": int(r["size_bytes"] or 0),
                        "mime_type": r["mime_type"],
                        "risk_level": r["risk_level"],
                        "approved": bool(r["approved"]),
                        "status": r["status"],
                        "created_at": r["created_at"],
                    }
                    for r in rows
                ]
        except Exception as exc:
            logger.warning("Could not list browser downloads: %s", exc)
            return []

    def resolve_approval(
        self,
        approval_id: str,
        approved: bool,
        decision_note: str = "",
    ) -> BrowserApprovalRecord:
        return self.engine.resolve_approval(approval_id, approved, decision_note)

    def list_pending_approvals(self) -> list[BrowserApprovalRecord]:
        return self.engine.list_pending_approvals()

    # ---------------------------------------------------------------------------
    # Multi-Step Browser Task Runner
    # ---------------------------------------------------------------------------

    def run_browser_task(
        self,
        instruction: str,
        *,
        url: str | None = None,
        privacy_session: bool = False,
        project_id: str | None = None,
        focus_category: str | None = None,
    ) -> BrowserTaskRecord:
        """Run an autonomous or natural language multi-step browser task.

        Understands instructions like:
          - "Open https://example.com and read the article"
          - "Search for latest research on example.com and extract information"
          - "Download the file from https://example.com/doc.pdf"
        """
        task_id = f"browsertask-{uuid.uuid4().hex[:8]}"
        now = utc_now_iso()

        # Step 1: Detect target URL
        target_url = url
        if not target_url:
            url_match = re.search(r"https?://[^\s'\"]+", instruction)
            if url_match:
                target_url = url_match.group(0)

        task = BrowserTaskRecord(
            task_id=task_id,
            instruction=instruction,
            status=BrowserTaskStatus.RUNNING,
            current_url=target_url or "",
            current_step="Initializing browser",
            progress_pct=10,
            privacy_session=privacy_session,
        )

        if not privacy_session and self.db:
            self._persist_task(task)
        else:
            self._ram_tasks[task_id] = task

        # Step 2: Launch & Navigate
        try:
            self.launch()
            if target_url:
                task.current_step = f"Navigating to {target_url}"
                task.progress_pct = 40
                tab = self.navigate(target_url, privacy_session=privacy_session)
                task.current_url = tab.url
                task.results.append({"step": "navigation", "url": tab.url, "title": tab.title})

            # Step 3: Extract & Analyze
            task.current_step = "Extracting webpage content"
            task.progress_pct = 70
            page_data = self.extract_page()
            task.results.append(
                {
                    "step": "extraction",
                    "title": page_data.title,
                    "headings": page_data.headings[:5],
                    "links_count": len(page_data.links),
                    "forms_count": len(page_data.forms),
                    "sanitized_preview": page_data.sanitized_content[:300],
                }
            )

            # Step 4: Summarize / answer user intent using Core AI Brain if available
            summary = page_data.title
            if self.brain and hasattr(self.brain, "generate"):
                try:
                    ai_resp = self.brain.generate(
                        prompt=f"User request: {instruction}\n\nWebpage content:\n{page_data.sanitized_content[:2500]}",
                        system_instruction="You are SAYRON Browser Assistant. Answer the user's request accurately using ONLY the provided webpage text data.",
                        temperature=0.2,
                    )
                    if ai_resp and hasattr(ai_resp, "content"):
                        summary = ai_resp.content
                except Exception as exc:
                    logger.debug("Brain summary skipped: %s", exc)

            task.status = BrowserTaskStatus.COMPLETED
            task.current_step = "Task completed successfully"
            task.progress_pct = 100
            task.results.append({"step": "summary", "text": summary})
            task.updated_at = utc_now_iso()

            # Store approved knowledge in Stage 7 Memory if applicable
            if not privacy_session and self.memory_service and summary != page_data.title:
                try:
                    self.memory_service.create_memory(
                        content=f"Browser research from {task.current_url}: {summary[:400]}",
                        scope="project" if project_id else ("focus" if focus_category else "global"),
                        category="fact",
                        project_id=project_id,
                        focus_category=focus_category,
                        source_type="approved_suggestion",
                        source_ref=task_id,
                        privacy_session=False,
                    )
                except Exception as exc:
                    logger.debug("Could not store browser knowledge in memory: %s", exc)

        except Exception as exc:
            task.status = BrowserTaskStatus.FAILED
            task.error_message = str(exc)
            task.current_step = f"Failed: {exc}"
            task.updated_at = utc_now_iso()

        if not privacy_session and self.db:
            self._persist_task(task)
        else:
            self._ram_tasks[task_id] = task

        return task

    def _persist_task(self, task: BrowserTaskRecord) -> None:
        if not self.db or task.privacy_session:
            return
        try:
            results_json = json.dumps(task.results)
            with self.db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO browser_tasks (
                        task_id, instruction, status, current_url, current_step,
                        progress_pct, results_json, error_message, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(task_id) DO UPDATE SET
                        status = excluded.status,
                        current_url = excluded.current_url,
                        current_step = excluded.current_step,
                        progress_pct = excluded.progress_pct,
                        results_json = excluded.results_json,
                        error_message = excluded.error_message,
                        updated_at = excluded.updated_at
                    """,
                    (
                        task.task_id,
                        task.instruction,
                        task.status.value,
                        task.current_url,
                        task.current_step,
                        task.progress_pct,
                        results_json,
                        task.error_message,
                        task.created_at,
                        task.updated_at,
                    ),
                )
        except Exception as exc:
            logger.warning("Could not persist browser task: %s", exc)

    def get_task(self, task_id: str, privacy_session: bool = False) -> BrowserTaskRecord | None:
        if privacy_session or task_id in self._ram_tasks:
            return self._ram_tasks.get(task_id)

        if not self.db:
            return None

        try:
            with self.db.connection() as conn:
                row = conn.execute(
                    """
                    SELECT task_id, instruction, status, current_url, current_step,
                           progress_pct, results_json, error_message, created_at, updated_at
                    FROM browser_tasks
                    WHERE task_id = ?
                    """,
                    (task_id,),
                ).fetchone()
                if not row:
                    return None
                results = json.loads(row["results_json"] or "[]")
                return BrowserTaskRecord(
                    task_id=row["task_id"],
                    instruction=row["instruction"],
                    status=BrowserTaskStatus(row["status"]),
                    current_url=row["current_url"] or "",
                    current_step=row["current_step"] or "",
                    progress_pct=int(row["progress_pct"] or 0),
                    results=results,
                    error_message=row["error_message"] or "",
                    privacy_session=False,
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
        except Exception as exc:
            logger.warning("Could not get browser task: %s", exc)
            return None

    def list_tasks(self, limit: int = 30, privacy_session: bool = False) -> list[BrowserTaskRecord]:
        if privacy_session:
            return list(self._ram_tasks.values())[:limit]

        if not self.db:
            return list(self._ram_tasks.values())[:limit]

        try:
            with self.db.connection() as conn:
                rows = conn.execute(
                    """
                    SELECT task_id, instruction, status, current_url, current_step,
                           progress_pct, results_json, error_message, created_at, updated_at
                    FROM browser_tasks
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                tasks: list[BrowserTaskRecord] = []
                for row in rows:
                    results = json.loads(row["results_json"] or "[]")
                    tasks.append(
                        BrowserTaskRecord(
                            task_id=row["task_id"],
                            instruction=row["instruction"],
                            status=BrowserTaskStatus(row["status"]),
                            current_url=row["current_url"] or "",
                            current_step=row["current_step"] or "",
                            progress_pct=int(row["progress_pct"] or 0),
                            results=results,
                            error_message=row["error_message"] or "",
                            privacy_session=False,
                            created_at=row["created_at"],
                            updated_at=row["updated_at"],
                        )
                    )
                return tasks
        except Exception as exc:
            logger.warning("Could not list browser tasks: %s", exc)
            return []
