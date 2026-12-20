"""Security helpers for local-only Tauri <-> FastAPI communication and secret hygiene."""

from __future__ import annotations

import hmac
import urllib.parse
from typing import Any

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}

# Field names that must never be persisted as raw values inside SQLite.
FORBIDDEN_SECRET_KEYS = {
    "api_key",
    "apikey",
    "secret",
    "secret_key",
    "password",
    "access_token",
    "refresh_token",
    "private_key",
    "gemini_api_key",
    "groq_api_key",
    "openrouter_api_key",
    "deepseek_api_key",
    "qwen_api_key",
    "custom_api_key",
    "bearer_token",
    "auth_token",
}


def is_allowed_host(host_header: str) -> bool:
    """Reject unexpected Host headers to mitigate DNS rebinding against localhost."""
    if not host_header:
        return True
    host_only = host_header.split(":", 1)[0].strip().lower()
    if host_only.startswith("[") and host_header.startswith("[::1]"):
        return True
    return host_only in ALLOWED_HOSTS


def verify_session_token(expected_token: str, provided_token: str | None) -> bool:
    """Verify per-launch Tauri desktop session token in constant time."""
    if not expected_token:
        # Standalone local dev mode without Tauri supervisor token.
        return True
    if not provided_token:
        return False
    return hmac.compare_digest(expected_token.encode("utf-8"), provided_token.encode("utf-8"))


def contains_forbidden_secret_keys(payload: Any) -> str | None:
    """Recursively check JSON settings payloads so raw secrets are never saved into SQLite."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            normalized = str(key).strip().lower()
            if normalized in FORBIDDEN_SECRET_KEYS and value not in (None, ""):
                return str(key)
            nested = contains_forbidden_secret_keys(value)
            if nested is not None:
                return nested
    elif isinstance(payload, list):
        for item in payload:
            nested = contains_forbidden_secret_keys(item)
            if nested is not None:
                return nested
    return None


def validate_base_url(raw_url: str, *, allow_empty: bool = False) -> str:
    """Allow only clean http(s) URLs (rejects file://, ftp://, javascript:, etc.)."""
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        if allow_empty:
            return ""
        raise ValueError("Base URL cannot be empty.")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Base URL must start with http:// or https:// and include a valid host.")
    return cleaned

