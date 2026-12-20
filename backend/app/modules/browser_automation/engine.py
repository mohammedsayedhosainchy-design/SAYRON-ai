"""Stage 10: Browser Automation — Execution engine with session recovery and approval enforcement."""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from typing import Any

from app.modules.browser_automation.adapter import (
    BrowserDriverInterface,
    get_browser_driver,
)
from app.modules.browser_automation.security import (
    classify_action_risk,
    classify_download_risk,
    ensure_allowed_url,
    redact_secrets,
)
from app.modules.browser_automation.types import (
    BrowserActionResult,
    BrowserApprovalRecord,
    BrowserApprovalRequiredError,
    BrowserApprovalStatus,
    BrowserAutomationError,
    BrowserDownloadRecord,
    BrowserRiskLevel,
    BrowserSecurityRefusedError,
    BrowserSessionInfo,
    BrowserStatus,
    BrowserTabInfo,
    DOMElementInfo,
    PageExtractionResult,
    compute_action_fingerprint,
    utc_now_iso,
)

logger = logging.getLogger("sayron.browser.engine")


class BrowserAutomationEngine:
    """Core controller for launching, controlling, and interacting with browsers."""

    def __init__(
        self,
        *,
        driver: BrowserDriverInterface | None = None,
        downloads_dir: str | None = None,
        allowed_domains: list[str] | None = None,
        default_timeout_ms: int = 30000,
    ) -> None:
        self.driver = driver or get_browser_driver()
        self.downloads_dir = downloads_dir or os.path.join(os.path.expanduser("~"), "Downloads", "SAYRON")
        self.allowed_domains = allowed_domains or []
        self.default_timeout_ms = default_timeout_ms

        self._lock = threading.RLock()
        self._session_id = f"browsesess-{uuid.uuid4().hex[:8]}"
        self._status = BrowserStatus.IDLE
        self._headless = True
        self._emergency_stopped = False
        self._approvals: dict[str, BrowserApprovalRecord] = {}

    @property
    def emergency_stopped(self) -> bool:
        return self._emergency_stopped

    def emergency_stop(self) -> None:
        """Immediately halt all browser tasks, mark emergency stopped, and close browser."""
        with self._lock:
            self._emergency_stopped = True
            self._status = BrowserStatus.CLOSED
            try:
                if self.driver.is_running:
                    self.driver.close()
            except Exception as exc:
                logger.warning("Error during browser emergency stop: %s", exc)

    def reset_emergency_stop(self) -> None:
        with self._lock:
            self._emergency_stopped = False
            self._status = BrowserStatus.IDLE

    def get_status(self) -> BrowserSessionInfo:
        """Return truthful status of the browser engine and active tabs."""
        with self._lock:
            playwright_avail = False
            try:
                import playwright  # noqa: F401
                playwright_avail = True
            except ImportError:
                pass

            if not self.driver.is_running:
                return BrowserSessionInfo(
                    session_id=self._session_id,
                    status=BrowserStatus.CLOSED if (self._emergency_stopped or self._status == BrowserStatus.CLOSED) else BrowserStatus.IDLE,
                    headless=self._headless,
                    current_url="",
                    current_title="",
                    tabs=[],
                    active_tab_id="",
                    driver_type=self.driver.driver_type,
                    playwright_available=playwright_avail,
                    emergency_stopped=self._emergency_stopped,
                )

            tabs = self.driver.list_tabs()
            active_tab = self.driver.get_active_tab()
            return BrowserSessionInfo(
                session_id=self._session_id,
                status=self._status,
                headless=self._headless,
                current_url=active_tab.url,
                current_title=active_tab.title,
                tabs=tabs,
                active_tab_id=active_tab.tab_id,
                driver_type=self.driver.driver_type,
                playwright_available=playwright_avail,
                emergency_stopped=self._emergency_stopped,
            )

    def launch(self, *, headless: bool = True, user_data_dir: str | None = None) -> BrowserSessionInfo:
        """Launch browser session if not already running."""
        with self._lock:
            if self._emergency_stopped:
                raise BrowserSecurityRefusedError(
                    "Emergency Stop is active. Reset Emergency Stop before launching browser.",
                    code="emergency_stop_active",
                )
            if self.driver.is_running:
                return self.get_status()

            self._status = BrowserStatus.LAUNCHING
            self._headless = bool(headless)
            try:
                self.driver.launch(headless=headless, user_data_dir=user_data_dir)
                self._status = BrowserStatus.RUNNING
                return self.get_status()
            except Exception as exc:
                self._status = BrowserStatus.ERROR
                raise BrowserAutomationError(f"Failed to launch browser: {exc}", code="launch_failed") from exc

    def close(self) -> None:
        """Close browser process cleanly."""
        with self._lock:
            try:
                if self.driver.is_running:
                    self.driver.close()
            finally:
                self._status = BrowserStatus.CLOSED

    def _ensure_active(self) -> None:
        if self._emergency_stopped:
            raise BrowserSecurityRefusedError("Emergency Stop is active.", code="emergency_stop_active")
        if not self.driver.is_running:
            self.launch()

    # ---------------------------------------------------------------------------
    # Tab Management
    # ---------------------------------------------------------------------------

    def create_tab(self, url: str = "about:blank") -> BrowserTabInfo:
        with self._lock:
            self._ensure_active()
            return self.driver.create_tab(url)

    def close_tab(self, tab_id: str) -> None:
        with self._lock:
            self._ensure_active()
            self.driver.close_tab(tab_id)

    def switch_tab(self, tab_id: str) -> BrowserTabInfo:
        with self._lock:
            self._ensure_active()
            return self.driver.switch_tab(tab_id)

    def list_tabs(self) -> list[BrowserTabInfo]:
        with self._lock:
            self._ensure_active()
            return self.driver.list_tabs()

    # ---------------------------------------------------------------------------
    # Navigation & Inspection
    # ---------------------------------------------------------------------------

    def navigate(self, url: str, *, timeout_ms: int | None = None) -> BrowserTabInfo:
        """Navigate to target URL with scheme validation and timeout protection."""
        with self._lock:
            self._ensure_active()
            ensure_allowed_url(url, self.allowed_domains)
            self._status = BrowserStatus.NAVIGATING
            t = timeout_ms or self.default_timeout_ms
            try:
                tab = self.driver.navigate(url, timeout_ms=t)
                self._status = BrowserStatus.RUNNING
                return tab
            except Exception as exc:
                self._status = BrowserStatus.RUNNING
                raise exc

    def extract_page(self) -> PageExtractionResult:
        """Extract sanitized text, links, forms, headings, and injection warnings from active tab."""
        with self._lock:
            self._ensure_active()
            self._status = BrowserStatus.EXTRACTING
            try:
                result = self.driver.extract_page()
                self._status = BrowserStatus.RUNNING
                return result
            finally:
                self._status = BrowserStatus.RUNNING

    def inspect_dom(self, selector: str | None = None) -> list[DOMElementInfo]:
        """Inspect visible elements matching selector."""
        with self._lock:
            self._ensure_active()
            self._status = BrowserStatus.INSPECTING
            try:
                elements = self.driver.inspect_dom(selector)
                self._status = BrowserStatus.RUNNING
                return elements
            finally:
                self._status = BrowserStatus.RUNNING

    def capture_screenshot(self) -> str:
        """Capture screenshot of the active tab as base64 PNG."""
        with self._lock:
            self._ensure_active()
            return self.driver.capture_screenshot()

    # ---------------------------------------------------------------------------
    # Action Execution & Human Approval Enforcement
    # ---------------------------------------------------------------------------

    def execute_action(
        self,
        action_type: str,
        params: dict[str, Any],
        *,
        confirmed_approval_id: str | None = None,
        task_id: str | None = None,
    ) -> BrowserActionResult:
        """Execute a browser action (click, type, fill_form, download, scroll).

        Requires explicit user approval for sensitive actions (payments, form submissions,
        risky downloads, destructive buttons).
        """
        with self._lock:
            self._ensure_active()
            active_tab = self.driver.get_active_tab()
            current_url = active_tab.url

            # 1. Classify Risk & Human Approval
            risk, requires_approval, reason = classify_action_risk(action_type, params, current_url)
            fingerprint = compute_action_fingerprint(action_type, params)

            if requires_approval:
                # Check if a matching valid approval already exists
                approval = self._approvals.get(confirmed_approval_id) if confirmed_approval_id else None
                if not approval or approval.status != BrowserApprovalStatus.APPROVED:
                    # Create approval request
                    approval_id = f"appr-{uuid.uuid4().hex[:8]}"
                    safe_preview = _sanitize_params_preview(params)
                    record = BrowserApprovalRecord(
                        approval_id=approval_id,
                        task_id=task_id,
                        action_type=action_type,
                        summary=f"{action_type.replace('_', ' ').capitalize()} on {current_url}",
                        risk_level=risk,
                        reason=reason,
                        action_fingerprint=fingerprint,
                        params_preview=safe_preview,
                        status=BrowserApprovalStatus.PENDING,
                    )
                    self._approvals[approval_id] = record
                    self._status = BrowserStatus.WAITING_APPROVAL
                    raise BrowserApprovalRequiredError(
                        f"Action '{action_type}' requires explicit human approval: {reason}",
                        approval_id=approval_id,
                    )

                # Ensure approval matches exact fingerprint
                if approval.action_fingerprint != fingerprint:
                    approval.status = BrowserApprovalStatus.INVALIDATED
                    raise BrowserSecurityRefusedError(
                        "Action parameters were modified after approval was granted. Fresh approval required.",
                        code="stale_approval",
                    )

            # 2. Execute Action on Driver
            started = time.perf_counter()
            action_id = f"act-{uuid.uuid4().hex[:8]}"
            act = action_type.strip().lower()

            try:
                data: dict[str, Any] = {}
                summary = ""

                if act == "navigate":
                    target_url = str(params.get("url") or "")
                    tab = self.navigate(target_url)
                    data = {"tab": tab.to_dict()}
                    summary = f"Navigated to {tab.url}"

                elif act == "click":
                    selector = str(params.get("selector") or "")
                    text = params.get("text")
                    data = self.driver.click_element(selector, str(text) if text else None)
                    summary = f"Clicked {selector}"

                elif act == "type_text":
                    selector = str(params.get("selector") or "")
                    text = str(params.get("text") or "")
                    clear_first = bool(params.get("clear_first", True))
                    data = self.driver.type_text(selector, text, clear_first=clear_first)
                    summary = f"Typed into {selector}"

                elif act == "fill_form":
                    fields = params.get("fields") or {}
                    submit = bool(params.get("submit", False))
                    data = self.driver.fill_form(fields, submit=submit)
                    summary = f"Filled {len(fields)} form fields"

                elif act == "scroll":
                    direction = str(params.get("direction") or "down")
                    amount = int(params.get("amount_px") or 500)
                    data = self.driver.scroll_page(direction, amount)
                    summary = f"Scrolled {direction} {amount}px"

                elif act == "download":
                    url = str(params.get("url") or "")
                    ensure_allowed_url(url, self.allowed_domains)
                    raw_fn = str(params.get("filename") or os.path.basename(url.split("?")[0].split("#")[0]) or "download.dat")
                    safe_fn = _sanitize_download_filename(raw_fn)
                    base_dir = os.path.realpath(self.downloads_dir)
                    os.makedirs(base_dir, exist_ok=True)
                    dest = os.path.realpath(os.path.join(base_dir, safe_fn))
                    if not dest.startswith(base_dir + os.sep):
                        raise BrowserSecurityRefusedError(
                            f"Download filename '{raw_fn}' attempted to escape the downloads directory.",
                            code="path_traversal_blocked",
                        )
                    data = self.driver.download_file(url, dest)
                    data["filename"] = safe_fn
                    data["risk_level"] = risk.value
                    summary = f"Downloaded {safe_fn} ({data.get('size_bytes', 0)} bytes)"

                else:
                    raise BrowserAutomationError(f"Unsupported browser action type: '{action_type}'", code="unknown_action")

                self._status = BrowserStatus.RUNNING
                duration_ms = (time.perf_counter() - started) * 1000.0
                return BrowserActionResult(
                    action_id=action_id,
                    action_type=action_type,
                    params=params,
                    status="completed",
                    verified=True,
                    summary=summary,
                    data=data,
                    duration_ms=duration_ms,
                )

            except Exception as exc:
                duration_ms = (time.perf_counter() - started) * 1000.0
                code = getattr(exc, "code", "action_failed")
                return BrowserActionResult(
                    action_id=action_id,
                    action_type=action_type,
                    params=params,
                    status="failed",
                    verified=False,
                    summary=f"Failed to execute {action_type}: {exc}",
                    error_code=code,
                    error_message=str(exc),
                    duration_ms=duration_ms,
                )

    def resolve_approval(self, approval_id: str, approved: bool, decision_note: str = "") -> BrowserApprovalRecord:
        """Approve or reject a pending browser approval request."""
        with self._lock:
            if approval_id not in self._approvals:
                raise BrowserNotFoundError(f"Approval request '{approval_id}' not found.", code="approval_not_found")
            record = self._approvals[approval_id]
            record.status = BrowserApprovalStatus.APPROVED if approved else BrowserApprovalStatus.REJECTED
            record.decision_note = decision_note
            record.resolved_at = utc_now_iso()
            self._status = BrowserStatus.RUNNING
            return record

    def list_pending_approvals(self) -> list[BrowserApprovalRecord]:
        with self._lock:
            return [a for a in self._approvals.values() if a.status == BrowserApprovalStatus.PENDING]


def _sanitize_download_filename(raw_name: str) -> str:
    """Strictly confine downloaded filenames to a single safe basename with no traversal."""
    normalized = (raw_name or "").replace("\\", "/").strip()
    if not normalized or "/" in normalized and normalized.startswith(".."):
        raise BrowserSecurityRefusedError(
            "Invalid download filename (path traversal rejected).",
            code="path_traversal_blocked",
        )
    if ".." in normalized.split("/"):
        raise BrowserSecurityRefusedError(
            "Invalid download filename (path traversal rejected).",
            code="path_traversal_blocked",
        )
    base = os.path.basename(normalized).strip()
    if not base or base in {".", ".."}:
        raise BrowserSecurityRefusedError(
            "Download filename cannot be empty or a relative directory reference.",
            code="invalid_filename",
        )
    cleaned = "".join(ch for ch in base if ch.isalnum() or ch in {".", "_", "-", " "}).strip()
    if not cleaned or cleaned in {".", ".."}:
        return "download.dat"
    return cleaned[:120]


def _sanitize_params_preview(params: dict[str, Any]) -> dict[str, Any]:
    """Never store passwords, tokens, or raw secret values inside approval preview payloads."""
    sensitive_keys = {"password", "passwd", "pass", "secret", "token", "api_key", "credit_card", "card_number", "cvv", "pin"}
    sanitized: dict[str, Any] = {}
    for key, value in params.items():
        lk = str(key).lower()
        if any(sk in lk for sk in sensitive_keys):
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = _sanitize_params_preview(value)
        elif isinstance(value, str):
            sanitized[key] = redact_secrets(value)
        else:
            sanitized[key] = value
    return sanitized
