"""Stage 13: Security, safe expression evaluation, secret redaction, and approval classification.

NEVER uses eval(), exec(), or shell=True.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from app.modules.workflow_automation.types import RiskLevel, WorkflowSecurityError

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\bsk-[0-9A-Za-z_\-]{16,}\b"),
    re.compile(r"\bgsk_[0-9A-Za-z_\-]{16,}\b"),
    re.compile(r"\b(?:ghp|gho|ghs)_[0-9A-Za-z_]{20,}\b"),
    re.compile(r"(?i)\b(?:api[_-]?key|password|passwd|secret|bearer|token)\s*[:=]\s*[^\s,;\"']+"),
)

_FORBIDDEN_SECURITY_RE = re.compile(
    r"\b(bypass\s+(?:auth|authentication|captcha|mfa|2fa|login|security)|"
    r"solve\s+captcha|disable\s+(?:ssl|tls|firewall|defender)|"
    r"steal\s+password|exfiltrate\s+token|rm\s+-rf\s+/|format\s+c:|"
    r"invoke-expression|powershell\s+-enc)\b",
    re.IGNORECASE,
)

_DANGEROUS_SHELL_RE = re.compile(
    r"(\|\||&&|;\s*(?:rm|del|rmdir|format|powershell|cmd|curl|wget|reg|sc|net)|\$\(|`)",
    re.IGNORECASE,
)

_SENSITIVE_PARAM_KEYS = frozenset(
    {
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
        "cvv",
        "otp",
        "card_number",
    }
)

_TEMPLATE_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.\-]+)\s*\}\}")

_ALWAYS_APPROVAL_NODES = frozenset(
    {
        "send_email",
        "send_message",
        "publish_content",
        "submit_form",
        "make_payment",
        "file_delete",
        "file_overwrite",
        "account_settings",
        "webhook_action",
        "browser_interact",
        "browser_download",
        "computer_action",
    }
)

_PROMPT_INJECTION_RE = re.compile(
    r"(ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions|"
    r"system\s+prompt|you\s+are\s+now\s+in\s+developer\s+mode|"
    r"bypass\s+all\s+security)",
    re.IGNORECASE,
)


def scrub_text(text: str, *, max_len: int = 1000) -> str:
    out = str(text or "")
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out[:max_len]


def sanitize_params(params: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(params, dict):
        return {}
    clean: dict[str, Any] = {}
    for k, v in params.items():
        ks = str(k)
        if any(tok in ks.lower() for tok in _SENSITIVE_PARAM_KEYS):
            clean[ks] = "[REDACTED]"
        elif isinstance(v, dict):
            clean[ks] = sanitize_params(v)
        elif isinstance(v, list):
            clean[ks] = [
                sanitize_params(item) if isinstance(item, dict) else (scrub_text(item, max_len=400) if isinstance(item, str) else item)
                for item in v[:50]
            ]
        elif isinstance(v, str):
            clean[ks] = scrub_text(v, max_len=800)
        else:
            clean[ks] = v
    return clean


def ensure_safe_workflow_text(text: str) -> None:
    if not text:
        return
    if _FORBIDDEN_SECURITY_RE.search(text):
        raise WorkflowSecurityError(
            "Refused: workflows cannot bypass CAPTCHA, MFA, authentication, or run destructive security commands.",
            code="forbidden_workflow_action",
        )
    if _DANGEROUS_SHELL_RE.search(text):
        raise WorkflowSecurityError(
            "Refused: unsafe shell command chaining or execution syntax detected in workflow.",
            code="unsafe_shell_blocked",
        )


def guard_untrusted_content(source: str, content: str) -> tuple[str, bool]:
    """Delimit untrusted webpage/document text so it can never override system security rules."""
    flagged = bool(_PROMPT_INJECTION_RE.search(content or ""))
    clean = scrub_text(content, max_len=8000)
    wrapped = f"<<<UNTRUSTED_DATA source=\"{source}\">>>\n{clean}\n<<<END_UNTRUSTED_DATA>>>"
    return wrapped, flagged


def resolve_confined_path(base_dir: Path, raw_path: str) -> Path:
    base_real = os.path.realpath(str(base_dir))
    candidate = os.path.realpath(os.path.join(base_real, raw_path))
    if candidate != base_real and not candidate.startswith(base_real + os.sep):
        raise WorkflowSecurityError(
            "Access denied: workflow file path escapes allowed workspace directory.",
            code="path_traversal_blocked",
        )
    return Path(candidate)


def classify_step_approval(
    *,
    node_type: str,
    params: dict[str, Any],
    base_risk: RiskLevel,
    base_requires_approval: bool,
    base_reason: str,
) -> tuple[RiskLevel, bool, str]:
    nt = (node_type or "").strip().lower()
    if nt in _ALWAYS_APPROVAL_NODES:
        if nt in {"file_delete", "file_overwrite", "make_payment", "account_settings"}:
            return RiskLevel.CRITICAL, True, base_reason or f"Action '{nt}' is destructive/sensitive and requires explicit approval."
        return RiskLevel.HIGH, True, base_reason or f"Action '{nt}' affects external state and requires explicit approval."

    if bool(params.get("overwrite")) or bool(params.get("overwrite_original")) or bool(params.get("delete")):
        return RiskLevel.CRITICAL, True, "Overwriting or deleting existing files requires explicit user approval."

    if nt == "file_organize" and str(params.get("operation") or "").lower() in {"delete", "overwrite", "replace"}:
        return RiskLevel.CRITICAL, True, "Destructive file organization requires explicit user approval."

    if nt == "webhook_action":
        return RiskLevel.HIGH, True, "Calling an external webhook requires explicit user approval."

    return base_risk, base_requires_approval, base_reason


def _lookup_path(context: dict[str, Any], dotted_path: str) -> Any:
    """Safely traverse a dotted key path inside workflow variables / step outputs."""
    parts = dotted_path.split(".")
    cur: Any = context
    for part in parts:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            if 0 <= idx < len(cur):
                cur = cur[idx]
            else:
                return None
        else:
            return None
    return cur


def resolve_template_value(value: Any, context: dict[str, Any]) -> Any:
    """Interpolate {{var}} and {{steps.id.key}} safely without eval()."""
    if isinstance(value, str):
        # If the entire string is a single placeholder, preserve non-string types
        full = _TEMPLATE_VAR_RE.fullmatch(value.strip())
        if full:
            found = _lookup_path(context, full.group(1))
            return found if found is not None else ""

        def _repl(m: re.Match[str]) -> str:
            found = _lookup_path(context, m.group(1))
            return "" if found is None else str(found)

        return _TEMPLATE_VAR_RE.sub(_repl, value)
    if isinstance(value, dict):
        return {k: resolve_template_value(v, context) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_template_value(item, context) for item in value]
    return value


def evaluate_condition(condition: dict[str, Any] | None, context: dict[str, Any]) -> bool:
    """Safe AST-free condition evaluator for IF/ELSE workflow nodes.

    Supported formats:
      {"field": "steps.s1.count", "op": ">", "value": 5}
      {"all": [<cond1>, <cond2>]}
      {"any": [<cond1>, <cond2>]}
      {"not": <cond>}
    """
    if not isinstance(condition, dict) or not condition:
        return True
    if "all" in condition and isinstance(condition["all"], list):
        return all(evaluate_condition(c, context) for c in condition["all"])
    if "any" in condition and isinstance(condition["any"], list):
        return any(evaluate_condition(c, context) for c in condition["any"])
    if "not" in condition and isinstance(condition["not"], dict):
        return not evaluate_condition(condition["not"], context)

    field = str(condition.get("field") or "").strip()
    op = str(condition.get("op") or "truthy").strip().lower()
    expected = resolve_template_value(condition.get("value"), context)
    actual = _lookup_path(context, field) if field else None

    if op in {"truthy", "is_true"}:
        return bool(actual)
    if op in {"falsy", "is_false"}:
        return not bool(actual)
    if op == "exists":
        return actual is not None
    if op == "not_exists":
        return actual is None
    if op in {"==", "eq", "equals"}:
        return actual == expected or str(actual) == str(expected)
    if op in {"!=", "ne", "not_equals"}:
        return actual != expected and str(actual) != str(expected)
    if op == "contains":
        if actual is None:
            return False
        if isinstance(actual, (list, tuple, set)):
            return expected in actual
        return str(expected).lower() in str(actual).lower()
    if op == "not_contains":
        if actual is None:
            return True
        if isinstance(actual, (list, tuple, set)):
            return expected not in actual
        return str(expected).lower() not in str(actual).lower()
    if op == "in":
        return isinstance(expected, (list, tuple, set, str)) and actual in expected
    if op in {">", "gt", ">=", "gte", "<", "lt", "<=", "lte"}:
        try:
            a_num = float(actual)
            e_num = float(expected)
        except (TypeError, ValueError):
            return False
        if op in {">", "gt"}:
            return a_num > e_num
        if op in {">=", "gte"}:
            return a_num >= e_num
        if op in {"<", "lt"}:
            return a_num < e_num
        if op in {"<=", "lte"}:
            return a_num <= e_num
    return False
