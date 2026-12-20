"""Permission, sensitive-field guard, and explicit user confirmation manager for Stage 8."""

from __future__ import annotations

import re
import threading
import uuid
from typing import Any

from app.modules.computer_operator.types import (
    ACTION_PERMISSION_MAP,
    PERMISSION_LABELS,
    ActionType,
    ApprovalRequest,
    ConfirmationRequiredError,
    PermissionDeniedError,
    PermissionKey,
    RiskLevel,
    utc_now_iso,
)

# Keywords identifying sensitive input fields or windows where keyboard text must NEVER be logged or captured.
_SENSITIVE_FIELD_RE = re.compile(
    r"\b(password|passwd|passcode|pin\s*code|otp|one[- ]time|2fa|mfa|verification\s*code|"
    r"api[- ]?key|secret|access[- ]?token|auth[- ]?token|private[- ]?key|cvv|cvc|"
    r"card\s*number|credit\s*card|bank\s*account|routing\s*number|ssn|seed\s*phrase|recovery\s*phrase)\b",
    re.IGNORECASE,
)

# Keywords indicating sensitive actions requiring explicit user confirmation (never run silently).
_HIGH_RISK_ACTION_RE = re.compile(
    r"\b(delete|remove|wipe|format|uninstall|registry|firewall|defender|uac|admin|privilege|"
    r"password|credential|payment|checkout|purchase|buy\s+now|transfer|wire|send\s+money|bank|"
    r"send\s+email|post\s+comment|publish\s+post|submit\s+order|send\s+message|tweet|dm\b)\b",
    re.IGNORECASE,
)

# Explicit security/anti-bot bypass phrases that must ALWAYS be refused.
_FORBIDDEN_BYPASS_RE = re.compile(
    r"\b(bypass\s+captcha|solve\s+captcha\s+automatically|bypass\s+mfa|bypass\s+2fa|"
    r"crack\s+password|steal\s+cookie|dump\s+credential|disable\s+defender|"
    r"disable\s+firewall|privilege\s+escalation|bypass\s+access\s+control)\b",
    re.IGNORECASE,
)

# Secret-like strings that must always be redacted from logs and previews.
_SECRET_VALUE_RE = re.compile(
    r"(AIza[0-9A-Za-z\-_]{16,}|sk-[0-9A-Za-z\-_]{16,}|gsk_[0-9A-Za-z\-_]{16,}|ghp_[0-9A-Za-z]{16,})"
)


def is_sensitive_field_hint(*hints: str) -> bool:
    combined = " ".join(h for h in hints if h)
    return bool(combined and _SENSITIVE_FIELD_RE.search(combined))


def is_forbidden_security_bypass(text: str) -> bool:
    return bool(text and _FORBIDDEN_BYPASS_RE.search(text))


def redact_sensitive_text(text: str) -> str:
    if not text:
        return ""
    return _SECRET_VALUE_RE.sub("[REDACTED]", text)


def sanitize_params_for_log(action_type: ActionType, params: dict[str, Any]) -> dict[str, Any]:
    """Strip passwords, typed secrets, and raw binary content before logging or previewing."""
    clean: dict[str, Any] = {}
    field_hint = " ".join(
        str(params.get(k) or "")
        for k in ("field_label", "selector", "expected_window_title", "window_title", "target_label")
    )
    is_secret_target = bool(params.get("is_sensitive_field")) or is_sensitive_field_hint(field_hint)

    for key, value in params.items():
        lower_key = key.lower()
        if any(tok in lower_key for tok in ("password", "secret", "token", "api_key", "passcode", "otp", "cvv")):
            clean[key] = "[REDACTED]"
        elif action_type in {ActionType.KEYBOARD_TYPE, ActionType.BROWSER_FILL} and key in {"text", "value"}:
            if is_secret_target:
                clean[key] = "[REDACTED_SENSITIVE_FIELD]"
            else:
                text = redact_sensitive_text(str(value or ""))
                clean[key] = f"({len(text)} chars)" if len(text) > 80 else text
        elif isinstance(value, bytes):
            clean[key] = f"<{len(value)} bytes>"
        elif isinstance(value, str):
            clean[key] = redact_sensitive_text(value)[:240]
        else:
            clean[key] = value
    return clean


class PermissionManager:
    """Thread-safe manager for the 6 granular Stage 8 permissions and explicit confirmations.

    All permissions default to False (fail-closed) until explicitly granted by the user.
    """

    def __init__(self, initial: dict[PermissionKey | str, bool] | None = None) -> None:
        self._lock = threading.Lock()
        self._permissions: dict[PermissionKey, bool] = {key: False for key in PermissionKey}
        if initial:
            for k, v in initial.items():
                try:
                    pk = k if isinstance(k, PermissionKey) else PermissionKey(str(k))
                    self._permissions[pk] = bool(v)
                except ValueError:
                    continue
        self._approvals: dict[str, ApprovalRequest] = {}
        self._approved_tokens: set[str] = set()

    def get_all(self) -> dict[str, bool]:
        with self._lock:
            return {k.value: v for k, v in self._permissions.items()}

    def is_granted(self, key: PermissionKey) -> bool:
        with self._lock:
            return bool(self._permissions.get(key, False))

    def set_permission(self, key: PermissionKey, granted: bool) -> dict[str, bool]:
        with self._lock:
            self._permissions[key] = bool(granted)
            return {k.value: v for k, v in self._permissions.items()}

    def update_permissions(self, patch: dict[str, bool]) -> dict[str, bool]:
        with self._lock:
            for raw_key, raw_val in patch.items():
                try:
                    pk = PermissionKey(raw_key)
                except ValueError as exc:
                    raise ValueError(f"Unknown permission key: {raw_key}") from exc
                self._permissions[pk] = bool(raw_val)
            return {k.value: v for k, v in self._permissions.items()}

    def required_permission(self, action_type: ActionType) -> PermissionKey:
        return ACTION_PERMISSION_MAP[action_type]

    def ensure_permission(self, action_type: ActionType) -> None:
        perm = self.required_permission(action_type)
        if not self.is_granted(perm):
            label = PERMISSION_LABELS.get(perm, perm.value)
            raise PermissionDeniedError(
                f"Permission '{label}' is disabled. Enable it in Computer Control permissions before running '{action_type.value}'."
            )

    def assess_confirmation_need(
        self,
        action_type: ActionType,
        params: dict[str, Any],
        *,
        description: str = "",
        window_may_have_unsaved_work: bool = False,
        target_exists: bool = False,
    ) -> tuple[bool, RiskLevel, str]:
        """Determine whether an action requires explicit user confirmation before execution."""
        if action_type == ActionType.FILE_DELETE:
            return True, RiskLevel.CRITICAL, "Permanent file deletion cannot be undone."
        if action_type in {ActionType.FILE_COPY, ActionType.FILE_MOVE, ActionType.FILE_RENAME} and (
            target_exists or bool(params.get("overwrite"))
        ):
            return True, RiskLevel.HIGH, "Destination already exists and may be overwritten."
        if action_type == ActionType.CLOSE_APP and window_may_have_unsaved_work:
            return True, RiskLevel.HIGH, "Closing this application may lose unsaved work."
        if action_type == ActionType.BROWSER_DOWNLOAD:
            return True, RiskLevel.MODERATE, "Downloading a file from a website requires explicit approval."
        if action_type in {ActionType.KEYBOARD_TYPE, ActionType.BROWSER_FILL}:
            hint = " ".join(
                str(params.get(k) or "")
                for k in ("field_label", "selector", "expected_window_title", "window_title", "target_label")
            )
            if bool(params.get("is_sensitive_field")) or is_sensitive_field_hint(hint):
                return (
                    True,
                    RiskLevel.CRITICAL,
                    "Sensitive input field detected (password, code, or credential). Explicit confirmation is required and input will not be logged.",
                )

        # Detect financial, security, destructive, or external communication actions from text cues.
        combined_text = " ".join(
            [
                description,
                str(params.get("target_label") or ""),
                str(params.get("selector") or ""),
                str(params.get("expected_window_title") or ""),
                str(params.get("url") or ""),
            ]
        )
        if _HIGH_RISK_ACTION_RE.search(combined_text):
            return (
                True,
                RiskLevel.HIGH,
                "Action appears sensitive (destructive, financial, security, or external communication).",
            )
        return False, RiskLevel.LOW, ""

    def request_approval(
        self,
        *,
        action_type: ActionType,
        summary: str,
        risk_level: RiskLevel,
        reason: str,
        params: dict[str, Any],
        task_id: str | None = None,
    ) -> ApprovalRequest:
        approval = ApprovalRequest(
            approval_id=f"apr-{uuid.uuid4().hex[:10]}",
            action_type=action_type,
            summary=summary[:200],
            risk_level=risk_level,
            reason=reason,
            params_preview=sanitize_params_for_log(action_type, params),
            task_id=task_id,
        )
        with self._lock:
            self._approvals[approval.approval_id] = approval
            # Keep pending/history bounded.
            if len(self._approvals) > 200:
                oldest = next(iter(self._approvals))
                if oldest != approval.approval_id:
                    self._approvals.pop(oldest, None)
        return approval

    def resolve_approval(self, approval_id: str, *, approved: bool) -> ApprovalRequest:
        with self._lock:
            req = self._approvals.get(approval_id)
            if req is None:
                raise LookupError(f"Approval request not found: {approval_id}")
            if req.status != "pending":
                return req
            req.status = "approved" if approved else "denied"
            req.resolved_at = utc_now_iso()
            if approved:
                self._approved_tokens.add(approval_id)
            return req

    def consume_approval(self, approval_id: str | None) -> bool:
        if not approval_id:
            return False
        with self._lock:
            if approval_id in self._approved_tokens:
                self._approved_tokens.discard(approval_id)
                return True
            return False

    def list_pending_approvals(self) -> list[ApprovalRequest]:
        with self._lock:
            return [a for a in self._approvals.values() if a.status == "pending"]

    def clear_pending_approvals(self) -> int:
        with self._lock:
            count = 0
            now = utc_now_iso()
            for req in self._approvals.values():
                if req.status == "pending":
                    req.status = "denied"
                    req.resolved_at = now
                    count += 1
            self._approved_tokens.clear()
            return count

    def ensure_confirmation(
        self,
        *,
        action_type: ActionType,
        params: dict[str, Any],
        description: str = "",
        confirmed: bool = False,
        approval_id: str | None = None,
        window_may_have_unsaved_work: bool = False,
        target_exists: bool = False,
        task_id: str | None = None,
    ) -> None:
        needed, risk, reason = self.assess_confirmation_need(
            action_type,
            params,
            description=description,
            window_may_have_unsaved_work=window_may_have_unsaved_work,
            target_exists=target_exists,
        )
        if not needed:
            return
        if confirmed or self.consume_approval(approval_id):
            return
        approval = self.request_approval(
            action_type=action_type,
            summary=description or f"Confirm {action_type.value}",
            risk_level=risk,
            reason=reason,
            params=params,
            task_id=task_id,
        )
        raise ConfirmationRequiredError(
            f"Confirmation required before '{action_type.value}': {reason}",
            approval=approval,
        )
