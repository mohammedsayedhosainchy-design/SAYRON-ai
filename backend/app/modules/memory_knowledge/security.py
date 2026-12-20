"""Secret & credential guard ensuring sensitive values are never stored in Stage 7 memory."""

from __future__ import annotations

import re

# Matches known API key prefixes, private key blocks, JWTs, and explicit secret assignments.
_KNOWN_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z\-_]{16,}"),
    re.compile(r"sk-[0-9A-Za-z\-_]{16,}"),
    re.compile(r"gsk_[0-9A-Za-z\-_]{16,}"),
    re.compile(r"gh[pousr]_[0-9A-Za-z]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"eyJ[0-9A-Za-z\-_]{12,}\.eyJ[0-9A-Za-z\-_]{12,}\.[0-9A-Za-z\-_]{8,}"),
    re.compile(r"-----BEGIN\s+[A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"Bearer\s+[0-9A-Za-z\-_\.]{16,}", re.IGNORECASE),
    re.compile(
        r"\b(api[-_\s]?key|secret[-_\s]?key|access[-_\s]?token|auth[-_\s]?token|"
        r"password|passwd|passcode|pin\s*code|otp|one[- ]time\s+code|cvv|cvc|"
        r"seed\s+phrase|recovery\s+phrase|client[-_\s]?secret)(?:\s*[:=]\s*|\s+is\s+)['\"]?[^\s'\"]{4,}",
        re.IGNORECASE,
    ),
)

_SECRET_REDACT_RE = re.compile(
    r"(AIza[0-9A-Za-z\-_]{16,}|sk-[0-9A-Za-z\-_]{16,}|gsk_[0-9A-Za-z\-_]{16,}|"
    r"gh[pousr]_[0-9A-Za-z]{16,}|AKIA[0-9A-Z]{16}|Bearer\s+[0-9A-Za-z\-_\.]{16,})",
    re.IGNORECASE,
)


def contains_secret_or_credential(text: str) -> bool:
    """Return True if text appears to contain an API key, password, token, or private credential."""
    if not text:
        return False
    return any(pattern.search(text) for pattern in _KNOWN_SECRET_PATTERNS)


def redact_secrets(text: str) -> str:
    """Redact recognizable secret patterns from summaries and log messages."""
    if not text:
        return ""
    cleaned = _SECRET_REDACT_RE.sub("[REDACTED]", text)
    if contains_secret_or_credential(cleaned):
        return "[REDACTED_SENSITIVE_CONTENT]"
    return cleaned
