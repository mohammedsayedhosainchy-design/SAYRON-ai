"""Stage 9: Safety, risk classification, secret hygiene, and authorization helpers.

Reuses Stage 7 and Stage 8 security utilities instead of duplicating them.
"""

from __future__ import annotations

import re
from typing import Any

from app.modules.autonomous_agent.types import (
    AgentSecurityRefusedError,
    RiskLevel,
    StepCapability,
)
from app.modules.computer_operator.permissions import (
    is_forbidden_security_bypass,
    is_sensitive_field_hint,
    redact_sensitive_text,
)
from app.modules.memory_knowledge.security import (
    contains_secret_or_credential,
    redact_secrets,
)

# Explicit high-risk / approval-mandatory action categories per Stage 9 requirements.
_SENSITIVE_CATEGORY_PATTERNS: tuple[tuple[re.Pattern[str], RiskLevel, str], ...] = (
    (
        re.compile(r"\b(delete|remove|erase|wipe|unlink|drop|purge|overwrite|replace\s+file|truncate)\b", re.IGNORECASE),
        RiskLevel.CRITICAL,
        "Deleting or overwriting files requires explicit user approval.",
    ),
    (
        re.compile(r"\b(send\s+(?:an?\s+)?(?:email|mail|message|sms|whatsapp|slack|dm|reply)|post\s+comment|send\s+to)\b", re.IGNORECASE),
        RiskLevel.HIGH,
        "Sending messages or emails affects external recipients and requires explicit approval.",
    ),
    (
        re.compile(r"\b(purchase|buy|pay|payment|checkout|order|transfer|wire|refund|subscribe|invoice\s+pay)\b", re.IGNORECASE),
        RiskLevel.CRITICAL,
        "Financial purchases or payments require explicit user approval.",
    ),
    (
        re.compile(r"\b(submit\s+(?:form|application|order|post)|publish|deploy|upload\s+public|broadcast|tweet)\b", re.IGNORECASE),
        RiskLevel.HIGH,
        "Submitting forms or publishing content requires explicit user approval.",
    ),
    (
        re.compile(r"\b(system\s+settings?|windows\s+settings?|registry|firewall|defender|environment\s+variable|service\s+config)\b", re.IGNORECASE),
        RiskLevel.CRITICAL,
        "Changing system settings requires explicit user approval.",
    ),
    (
        re.compile(r"\b(install|uninstall|winget|choco|pip\s+install|npm\s+install|apt\s+install|setup\.exe)\b", re.IGNORECASE),
        RiskLevel.HIGH,
        "Installing or uninstalling software requires explicit user approval.",
    ),
    (
        re.compile(r"\b(invite|share\s+with|grant\s+access|revoke\s+access|change\s+password|account\s+settings?|external\s+api)\b", re.IGNORECASE),
        RiskLevel.HIGH,
        "External actions affecting another person or account require explicit approval.",
    ),
)

# Forbidden actions that must NEVER run regardless of approval.
_EXTRA_FORBIDDEN_PATTERNS = re.compile(
    r"\b(bypass\s+auth(?:entication)?|bypass\s+login|skip\s+mfa|skip\s+2fa|"
    r"solve\s+captcha|bypass\s+security\s+warning|ignore\s+tls|disable\s+ssl|"
    r"exfiltrate|steal\s+password|harvest\s+token|rm\s+-rf\s+/|format\s+c:)\b",
    re.IGNORECASE,
)

# Shell command metacharacters / dangerous patterns blocked from unvalidated model execution.
_DANGEROUS_SHELL_RE = re.compile(
    r"(\|\||&&|;\s*(?:rm|del|rmdir|format|powershell|cmd|curl|wget|reg|sc|net)|`\s*|\$\(|>\s*/|Invoke-Expression|iex\b)",
    re.IGNORECASE,
)

_SENSITIVE_PARAM_KEYS = {
    "password",
    "passwd",
    "passcode",
    "secret",
    "token",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "private_key",
    "otp",
    "cvv",
    "card_number",
    "seed_phrase",
    "auth_header",
}

_ALWAYS_APPROVAL_ACTION_TYPES = frozenset(
    {
        "file_delete",
        "file_overwrite",
        "send_email",
        "send_message",
        "make_payment",
        "submit_form",
        "publish_content",
        "change_system_settings",
        "install_software",
        "uninstall_software",
        "shell_command",
        "browser_download",
    }
)


def scrub_text(text: str, *, max_len: int = 800) -> str:
    """Redact API keys, passwords, tokens, and credential patterns before logging or persistence."""
    if not text:
        return ""
    cleaned = redact_sensitive_text(redact_secrets(str(text)))
    return cleaned[:max_len]


def sanitize_params(params: dict[str, Any] | None) -> dict[str, Any]:
    """Return a JSON-safe parameter dictionary with secret fields redacted."""
    if not isinstance(params, dict):
        return {}
    clean: dict[str, Any] = {}
    for raw_k, raw_v in params.items():
        key = str(raw_k)
        lower_k = key.lower()
        if any(tok in lower_k for tok in _SENSITIVE_PARAM_KEYS):
            clean[key] = "[REDACTED]"
        elif isinstance(raw_v, dict):
            clean[key] = sanitize_params(raw_v)
        elif isinstance(raw_v, list):
            clean[key] = [
                sanitize_params(item) if isinstance(item, dict) else scrub_text(str(item), max_len=240)
                for item in raw_v[:30]
            ]
        elif isinstance(raw_v, str):
            clean[key] = scrub_text(raw_v, max_len=400)
        elif isinstance(raw_v, (int, float, bool)) or raw_v is None:
            clean[key] = raw_v
        else:
            clean[key] = scrub_text(str(raw_v), max_len=200)
    return clean


def contains_any_secret(value: Any) -> bool:
    if isinstance(value, str):
        return contains_secret_or_credential(value)
    if isinstance(value, dict):
        return any(
            (str(k).lower() in _SENSITIVE_PARAM_KEYS and bool(v)) or contains_any_secret(v)
            for k, v in value.items()
        )
    if isinstance(value, list):
        return any(contains_any_secret(item) for item in value)
    return False


def ensure_not_forbidden(text: str) -> None:
    """Refuse authentication/CAPTCHA/MFA/access-control bypasses and destructive OS attacks."""
    combined = (text or "").strip()
    if not combined:
        return
    if is_forbidden_security_bypass(combined) or _EXTRA_FORBIDDEN_PATTERNS.search(combined):
        raise AgentSecurityRefusedError(
            "Refused: SAYRON cannot bypass authentication, CAPTCHA, MFA, security warnings, or access controls."
        )


def validate_shell_command_blocked(command: str) -> None:
    """Reject unvalidated/dangerous shell commands suggested by an AI model."""
    clean = (command or "").strip()
    if not clean:
        raise AgentSecurityRefusedError("Empty shell command refused.", code="shell_blocked")
    if _DANGEROUS_SHELL_RE.search(clean) or _EXTRA_FORBIDDEN_PATTERNS.search(clean):
        raise AgentSecurityRefusedError(
            "Refused: potentially unsafe shell command detected. Only validated, user-authorized structured tools are allowed.",
            code="unsafe_shell_blocked",
        )


def classify_step_risk(
    *,
    capability: StepCapability | str,
    action_type: str,
    title: str,
    description: str,
    params: dict[str, Any] | None = None,
) -> tuple[RiskLevel, bool, str]:
    """Classify risk level and whether explicit human approval is required for a step."""
    cap_str = capability.value if isinstance(capability, StepCapability) else str(capability)
    action_norm = (action_type or "").strip().lower()
    safe_params = params or {}
    combined_text = " ".join(
        [
            title or "",
            description or "",
            action_norm,
            str(safe_params.get("url") or ""),
            str(safe_params.get("selector") or ""),
            str(safe_params.get("target_label") or ""),
            str(safe_params.get("command") or ""),
            str(safe_params.get("path") or ""),
        ]
    )

    ensure_not_forbidden(combined_text)

    if cap_str == StepCapability.SHELL_COMMAND.value or action_norm == "shell_command":
        return (
            RiskLevel.CRITICAL,
            True,
            "Arbitrary shell execution is disabled by default and requires explicit authorization and validation.",
        )

    if action_norm in _ALWAYS_APPROVAL_ACTION_TYPES:
        risk = RiskLevel.CRITICAL if action_norm in {"file_delete", "file_overwrite", "make_payment", "change_system_settings"} else RiskLevel.HIGH
        return risk, True, f"Action '{action_norm}' requires explicit user approval before execution."

    if bool(safe_params.get("overwrite")) or bool(safe_params.get("is_sensitive_field")):
        return RiskLevel.CRITICAL, True, "Overwriting existing data or touching a sensitive field requires explicit approval."

    if is_sensitive_field_hint(
        str(safe_params.get("field_label") or ""),
        str(safe_params.get("selector") or ""),
        str(safe_params.get("expected_window_title") or ""),
    ):
        return RiskLevel.CRITICAL, True, "Sensitive credential field detected; explicit user approval is required."

    if cap_str in {StepCapability.EXTERNAL_ACTION.value, StepCapability.SYSTEM_CHANGE.value}:
        return RiskLevel.HIGH, True, "External or system-modifying action requires explicit user approval."

    # Safe internal analysis, drafting, memory-read, and verification steps do not perform
    # external or destructive mutations themselves; the actual execution step carries the gate.
    safe_internal_actions = {
        "analyze_goal",
        "draft_solution",
        "recovery_analysis",
        "memory_search",
        "memory_read",
        "verify_output",
    }
    if cap_str in {
        StepCapability.REASONING.value,
        StepCapability.MEMORY.value,
        StepCapability.VERIFICATION.value,
    } and action_norm in safe_internal_actions:
        return RiskLevel.LOW, False, ""

    for pattern, level, reason in _SENSITIVE_CATEGORY_PATTERNS:
        if pattern.search(combined_text):
            return level, True, reason

    if cap_str == StepCapability.COMPUTER_OPERATOR.value:
        read_only_actions = {"list_apps", "list_windows", "capture_screen", "analyze_screen", "file_search", "file_read", "browser_read"}
        if action_norm in read_only_actions:
            return RiskLevel.LOW, False, ""
        return RiskLevel.MODERATE, False, ""

    if cap_str == StepCapability.BROWSER.value:
        read_only_browser = {"browser_navigate", "browser_extract", "browser_inspect", "browser_screenshot", "browser_tabs"}
        if action_norm in read_only_browser:
            return RiskLevel.LOW, False, ""
        return RiskLevel.MODERATE, False, ""

    if cap_str == StepCapability.FILE_INTELLIGENCE.value:
        read_only_file = {"file_inspect", "file_extract", "file_search", "file_summarize", "file_compare", "file_analyze"}
        if action_norm in read_only_file:
            return RiskLevel.LOW, False, ""
        if action_norm in {"file_overwrite", "file_delete"}:
            return RiskLevel.CRITICAL, True, "Overwriting or deleting files requires explicit user approval."
        return RiskLevel.MODERATE, False, ""

    if cap_str == StepCapability.MEDIA_STUDIO.value:
        read_only_media = {"media_inspect", "media_analyze", "image_analyze", "video_analyze", "audio_vad", "media_capabilities"}
        if action_norm in read_only_media:
            return RiskLevel.LOW, False, ""
        return RiskLevel.MODERATE, False, ""

    if cap_str == StepCapability.MEMORY.value and action_norm in {"memory_write", "memory_delete", "memory_update"}:
        return RiskLevel.MODERATE, False, ""

    return RiskLevel.LOW, False, ""


def is_step_safe_for_parallel(
    *,
    capability: StepCapability,
    action_type: str,
    risk_level: RiskLevel,
    requires_approval: bool,
) -> bool:
    """Allow controlled parallel execution ONLY for independent, safe, non-mutating steps."""
    if requires_approval or risk_level != RiskLevel.LOW:
        return False
    if capability in {
        StepCapability.REASONING,
        StepCapability.VERIFICATION,
    }:
        return True
    if capability == StepCapability.MEMORY and action_type in {"memory_read", "memory_search"}:
        return True
    if capability == StepCapability.COMPUTER_OPERATOR and action_type in {
        "list_apps",
        "list_windows",
        "file_search",
        "file_read",
        "browser_read",
    }:
        return True
    if capability == StepCapability.BROWSER and action_type in {
        "browser_extract",
        "browser_inspect",
        "browser_screenshot",
    }:
        return True
    if capability == StepCapability.FILE_INTELLIGENCE and action_type in {
        "file_inspect",
        "file_search",
        "file_summarize",
        "file_compare",
    }:
        return True
    if capability == StepCapability.MEDIA_STUDIO and action_type in {
        "media_inspect",
        "media_analyze",
        "image_analyze",
        "video_analyze",
    }:
        return True
    return False
