"""SQLite service for user settings, system preferences, and multi-model provider metadata.

Explicitly forbids persisting raw API keys or secrets inside SQLite.
All credential values live exclusively in the injected CredentialStore
(OS Credential Manager / Keychain via `keyring`, or read-only env fallback).
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from app.core.credentials import (
    CredentialStore,
    build_default_credential_store,
)
from app.core.security import contains_forbidden_secret_keys, validate_base_url
from app.db.database import Database
from app.db.migrations import utc_now_iso

DEFAULT_SETTINGS_NAMESPACES: dict[str, dict[str, Any]] = {
    "general": {
        "displayName": "Owner",
        "organization": "OSBD Digital Agency",
        "startupView": "chat",
        "sendOnEnter": True,
    },
    "appearance": {
        "theme": "dark",
        "fontScale": "default",
        "density": "comfortable",
    },
    "voice": {
        "inputEnabled": True,
        "outputEnabled": True,
        "language": "auto",
        "autoDetectLanguage": True,
        "voiceId": "",
        "speechSpeed": 1.0,
        "volume": 1.0,
        "autoReadReplies": False,
        "pushToTalk": False,
        "continuousMode": False,
        "wakeWordEnabled": False,
        "wakeWord": "hey sayron",
        "computerCommandsEnabled": False,
    },
    "models": {
        "preferLocalFirst": True,
        "allowPaidWithoutPrompt": False,
    },
    "api": {
        "backendBaseUrl": "http://127.0.0.1:8000",
        "ollamaBaseUrl": "http://127.0.0.1:11434",
    },
    "security": {
        "requireApprovalForPaidApis": True,
        "requireApprovalForFileWrites": True,
        "computerControlEnabled": False,
        "localOnlyPrivacyMode": False,
    },
    "routing": {
        "autoRouting": True,
        "preferredProviderId": "",
        "freeOnlyMode": True,
        "paidApiPermission": False,
        "fallbackEnabled": True,
        "maxFallbacks": 3,
        "multiModelCollaboration": False,
        "showRoutingDetails": False,
    },
    "memory": {
        "enabled": True,
        "autoSuggest": True,
        "allowProjectMemory": True,
        "allowConversationContinuity": True,
        "allowInPrivacySession": False,
        "maxRetrievedItems": 6,
        "maxContextTokens": 800,
        "semanticSearchEnabled": True,
    },
}

DEFAULT_SYSTEM_PREFERENCES: dict[str, Any] = {
    "auto_backup_on_start": True,
    "max_auto_backups": 10,
    "paid_apis_global_lock": True,
}

DEFAULT_PROVIDERS: tuple[dict[str, Any], ...] = (
    {
        "id": "ollama",
        "name": "Ollama (Local Offline)",
        "provider_type": "ollama",
        "tier": "free-local",
        "enabled": 1,
        "base_url": "http://127.0.0.1:11434",
        "default_model": "llama3.2",
        "models": ["llama3.2", "qwen2.5-coder", "deepseek-r1"],
        "timeout_seconds": 120.0,
        "credential_ref": "",
        "is_custom": 0,
        "note": "Runs Llama, Qwen, or DeepSeek locally on your PC.",
    },
    {
        "id": "gemini",
        "name": "Google Gemini",
        "provider_type": "gemini",
        "tier": "free-tier",
        "enabled": 1,
        "base_url": "",
        "default_model": "gemini-helium",
        "models": ["gemini-helium", "gemini-3.5-flash-lite"],
        "timeout_seconds": 90.0,
        "credential_ref": "env:GEMINI_API_KEY",
        "is_custom": 0,
        "note": "Cloud reasoning, coding, and general chat via Gemini Interactions API.",
    },
    {
        "id": "groq",
        "name": "Groq",
        "provider_type": "openai_compat",
        "tier": "free-tier",
        "enabled": 1,
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
        "timeout_seconds": 90.0,
        "credential_ref": "env:GROQ_API_KEY",
        "is_custom": 0,
        "note": "Fast inference for supported open models (verify current quota/pricing).",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter (:free models)",
        "provider_type": "openai_compat",
        "tier": "free-tier",
        "enabled": 1,
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "meta-llama/llama-3.3-70b-instruct:free",
        "models": [
            "meta-llama/llama-3.3-70b-instruct:free",
            "qwen/qwen3-coder:free",
        ],
        "timeout_seconds": 90.0,
        "credential_ref": "env:OPENROUTER_API_KEY",
        "is_custom": 0,
        "note": "Access to community models including :free routes (quota limits apply).",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "provider_type": "openai_compat",
        "tier": "optional-paid",
        "enabled": 0,
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "timeout_seconds": 90.0,
        "credential_ref": "env:DEEPSEEK_API_KEY",
        "is_custom": 0,
        "note": "Optional paid API — always blocked unless explicitly approved.",
    },
    {
        "id": "qwen",
        "name": "Qwen Cloud API",
        "provider_type": "openai_compat",
        "tier": "optional-paid",
        "enabled": 0,
        "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "models": ["qwen-plus", "qwen-turbo"],
        "timeout_seconds": 90.0,
        "credential_ref": "env:QWEN_API_KEY",
        "is_custom": 0,
        "note": "Optional paid API — local Qwen via Ollama stays free.",
    },
)

VALID_TIERS = {"free-local", "free-tier", "optional-paid"}


def _parse_models_json(raw: Any, default_model: str) -> list[str]:
    models: list[str] = []
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                models = [str(item).strip() for item in parsed if str(item).strip()]
        except json.JSONDecodeError:
            models = []
    elif isinstance(raw, list):
        models = [str(item).strip() for item in raw if str(item).strip()]
    clean_default = default_model.strip()
    deduped: list[str] = []
    for mid in ([clean_default] if clean_default else []) + models:
        if mid and mid not in deduped:
            deduped.append(mid)
    return deduped


def _slugify_provider_id(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")[:24]
    suffix = uuid.uuid4().hex[:6]
    return f"custom-{slug or 'endpoint'}-{suffix}"


class SettingsService:
    def __init__(
        self,
        db: Database,
        credential_store: CredentialStore | None = None,
    ) -> None:
        self.db = db
        self.credentials: CredentialStore = credential_store or build_default_credential_store()

    def seed_defaults(self) -> None:
        """Insert initial settings, preferences, and provider metadata idempotently."""
        now = utc_now_iso()
        with self.db.connection() as conn:
            for namespace, payload in DEFAULT_SETTINGS_NAMESPACES.items():
                conn.execute(
                    """
                    INSERT INTO user_settings (namespace, data_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(namespace) DO NOTHING
                    """,
                    (namespace, json.dumps(payload), now),
                )

            for key, value in DEFAULT_SYSTEM_PREFERENCES.items():
                conn.execute(
                    """
                    INSERT INTO system_preferences (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO NOTHING
                    """,
                    (key, json.dumps(value), now),
                )

            for provider in DEFAULT_PROVIDERS:
                configured = (
                    1
                    if (
                        not provider["credential_ref"]
                        or self.credentials.is_configured(provider["credential_ref"])
                    )
                    else 0
                )
                models_json = json.dumps(provider["models"])
                conn.execute(
                    """
                    INSERT INTO provider_configs (
                        id, name, tier, enabled, base_url, credential_ref,
                        is_configured, note, updated_at,
                        provider_type, default_model, models_json, timeout_seconds, is_custom
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        is_configured = excluded.is_configured,
                        provider_type = CASE
                            WHEN provider_configs.provider_type = 'openai_compat'
                                 AND excluded.provider_type != 'openai_compat'
                            THEN excluded.provider_type
                            ELSE provider_configs.provider_type
                        END,
                        default_model = CASE
                            WHEN trim(provider_configs.default_model) = ''
                            THEN excluded.default_model
                            ELSE provider_configs.default_model
                        END,
                        models_json = CASE
                            WHEN trim(provider_configs.models_json) IN ('', '[]')
                            THEN excluded.models_json
                            ELSE provider_configs.models_json
                        END,
                        base_url = CASE
                            WHEN trim(provider_configs.base_url) = '' AND trim(excluded.base_url) != ''
                            THEN excluded.base_url
                            ELSE provider_configs.base_url
                        END
                    """,
                    (
                        provider["id"],
                        provider["name"],
                        provider["tier"],
                        provider["enabled"],
                        provider["base_url"],
                        provider["credential_ref"],
                        configured,
                        provider["note"],
                        now,
                        provider["provider_type"],
                        provider["default_model"],
                        models_json,
                        provider["timeout_seconds"],
                        provider["is_custom"],
                    ),
                )

    def get_all_settings(self) -> dict[str, dict[str, Any]]:
        result = {ns: dict(val) for ns, val in DEFAULT_SETTINGS_NAMESPACES.items()}
        with self.db.connection() as conn:
            rows = conn.execute("SELECT namespace, data_json FROM user_settings").fetchall()
        for row in rows:
            try:
                parsed = json.loads(row["data_json"])
                if isinstance(parsed, dict):
                    base = result.get(row["namespace"], {})
                    result[row["namespace"]] = {**base, **parsed}
            except json.JSONDecodeError:
                continue
        return result

    def update_settings(self, updates: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        forbidden = contains_forbidden_secret_keys(updates)
        if forbidden is not None:
            raise ValueError(
                f"Refused to store secret field '{forbidden}' in SQLite. Use OS Credential storage."
            )

        now = utc_now_iso()
        current = self.get_all_settings()

        with self.db.connection() as conn:
            for namespace, patch in updates.items():
                if not isinstance(patch, dict):
                    continue
                if namespace not in DEFAULT_SETTINGS_NAMESPACES:
                    raise ValueError(f"Unknown settings namespace: {namespace}")
                merged = {**current.get(namespace, {}), **patch}
                if namespace == "models":
                    merged["allowPaidWithoutPrompt"] = False
                if namespace == "routing":
                    try:
                        raw_fb = int(merged.get("maxFallbacks", 3))
                    except (TypeError, ValueError):
                        raw_fb = 3
                    merged["maxFallbacks"] = max(0, min(raw_fb, 5))
                    merged["preferredProviderId"] = str(merged.get("preferredProviderId") or "").strip()[:120]
                    for flag in (
                        "autoRouting",
                        "freeOnlyMode",
                        "paidApiPermission",
                        "fallbackEnabled",
                        "multiModelCollaboration",
                        "showRoutingDetails",
                    ):
                        merged[flag] = bool(merged.get(flag, DEFAULT_SETTINGS_NAMESPACES["routing"][flag]))
                if namespace == "memory":
                    try:
                        raw_items = int(merged.get("maxRetrievedItems", 6))
                    except (TypeError, ValueError):
                        raw_items = 6
                    try:
                        raw_tokens = int(merged.get("maxContextTokens", 800))
                    except (TypeError, ValueError):
                        raw_tokens = 800
                    merged["maxRetrievedItems"] = max(1, min(raw_items, 20))
                    merged["maxContextTokens"] = max(120, min(raw_tokens, 3000))
                    for flag in (
                        "enabled",
                        "autoSuggest",
                        "allowProjectMemory",
                        "allowConversationContinuity",
                        "allowInPrivacySession",
                        "semanticSearchEnabled",
                    ):
                        merged[flag] = bool(merged.get(flag, DEFAULT_SETTINGS_NAMESPACES["memory"][flag]))
                conn.execute(
                    """
                    INSERT INTO user_settings (namespace, data_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(namespace) DO UPDATE SET
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (namespace, json.dumps(merged), now),
                )
        return self.get_all_settings()

    def get_preferences(self) -> dict[str, Any]:
        result = dict(DEFAULT_SYSTEM_PREFERENCES)
        with self.db.connection() as conn:
            rows = conn.execute("SELECT key, value_json FROM system_preferences").fetchall()
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value_json"])
            except json.JSONDecodeError:
                continue
        return result

    def update_preferences(self, updates: dict[str, Any]) -> dict[str, Any]:
        forbidden = contains_forbidden_secret_keys(updates)
        if forbidden is not None:
            raise ValueError(f"Refused to store secret field '{forbidden}' in SQLite.")

        now = utc_now_iso()
        with self.db.connection() as conn:
            for key, value in updates.items():
                clean_key = str(key).strip()
                if not clean_key:
                    continue
                conn.execute(
                    """
                    INSERT INTO system_preferences (key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (clean_key, json.dumps(value), now),
                )
        return self.get_preferences()

    def _serialize_provider_row(self, row: Any) -> dict[str, Any]:
        item = dict(row)
        cred_ref = str(item.get("credential_ref") or "").strip()
        is_custom = bool(item.get("is_custom"))
        ptype = str(item.get("provider_type") or "openai_compat")
        default_model = str(item.get("default_model") or "").strip()
        models = _parse_models_json(item.pop("models_json", "[]"), default_model)

        if not cred_ref:
            is_configured = bool(item.get("base_url") or ptype == "ollama")
            masked_key = ""
            cred_source = "none"
        else:
            is_configured = self.credentials.is_configured(cred_ref)
            masked_key = self.credentials.get_masked_hint(cred_ref) if is_configured else ""
            cred_source = self.credentials.get_source(cred_ref) if is_configured else "none"

        return {
            "id": item["id"],
            "name": item["name"],
            "provider_type": ptype,
            "tier": item["tier"],
            "enabled": bool(item["enabled"]),
            "base_url": item.get("base_url") or "",
            "default_model": default_model,
            "models": models,
            "timeout_seconds": float(item.get("timeout_seconds") or 90.0),
            "credential_ref": cred_ref,
            "is_configured": is_configured,
            "masked_key": masked_key,
            "credential_source": cred_source,
            "is_custom": is_custom,
            "note": item.get("note") or "",
            "last_checked_at": item.get("last_checked_at"),
            "last_connected_at": item.get("last_connected_at"),
            "last_status": item.get("last_status") or "untested",
            "last_error": item.get("last_error") or "",
            "updated_at": item.get("updated_at"),
        }

    def list_providers(self) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    id, name, tier, enabled, base_url, credential_ref,
                    is_configured, note, updated_at,
                    provider_type, default_model, models_json, timeout_seconds,
                    is_custom, last_checked_at, last_connected_at, last_status, last_error
                FROM provider_configs
                ORDER BY
                    is_custom ASC,
                    CASE tier
                        WHEN 'free-local' THEN 1
                        WHEN 'free-tier' THEN 2
                        ELSE 3
                    END,
                    name ASC
                """
            ).fetchall()
        return [self._serialize_provider_row(row) for row in rows]

    def get_provider(self, provider_id: str) -> dict[str, Any] | None:
        return next((p for p in self.list_providers() if p["id"] == provider_id), None)

    def create_custom_provider(
        self,
        *,
        name: str,
        base_url: str,
        default_model: str,
        models: list[str] | None = None,
        tier: str = "optional-paid",
        timeout_seconds: float = 90.0,
        note: str = "",
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Provider name cannot be empty.")
        clean_url = validate_base_url(base_url, allow_empty=False)
        clean_model = default_model.strip()
        if not clean_model:
            raise ValueError("Default model ID cannot be empty.")
        clean_tier = tier.strip() if tier.strip() in VALID_TIERS else "optional-paid"
        clean_timeout = max(5.0, min(float(timeout_seconds), 300.0))
        model_list = _parse_models_json(models or [], clean_model)

        provider_id = _slugify_provider_id(clean_name)
        env_key = re.sub(r"[^A-Z0-9]+", "_", provider_id.upper()).strip("_")
        cred_ref = f"keyring:{env_key}_API_KEY"
        now = utc_now_iso()
        clean_note = note.strip() or "Custom OpenAI-compatible endpoint (verify pricing & capabilities)."

        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO provider_configs (
                    id, name, tier, enabled, base_url, credential_ref,
                    is_configured, note, updated_at,
                    provider_type, default_model, models_json, timeout_seconds,
                    is_custom, last_status, last_error
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    provider_id,
                    clean_name[:120],
                    clean_tier,
                    1 if clean_tier != "optional-paid" else 0,
                    clean_url,
                    cred_ref,
                    0,
                    clean_note[:240],
                    now,
                    "custom_openai_compat",
                    clean_model[:160],
                    json.dumps(model_list[:50]),
                    clean_timeout,
                    1,
                    "untested",
                    "",
                ),
            )
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "provider_created",
                    "provider",
                    provider_id,
                    "info",
                    f"Added custom provider '{clean_name[:80]}'.",
                    now,
                ),
            )

        created = self.get_provider(provider_id)
        assert created is not None
        return created

    def update_provider(
        self,
        provider_id: str,
        *,
        name: str | None = None,
        enabled: bool | None = None,
        base_url: str | None = None,
        default_model: str | None = None,
        models: list[str] | None = None,
        timeout_seconds: float | None = None,
        note: str | None = None,
    ) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    id, name, tier, enabled, base_url, credential_ref,
                    is_configured, note, updated_at,
                    provider_type, default_model, models_json, timeout_seconds,
                    is_custom, last_checked_at, last_connected_at, last_status, last_error
                FROM provider_configs
                WHERE id = ?
                """,
                (provider_id,),
            ).fetchone()
            if not row:
                return None

            next_name = row["name"] if name is None else (name.strip() or row["name"])
            next_enabled = int(row["enabled"]) if enabled is None else (1 if enabled else 0)
            if base_url is None:
                next_base_url = row["base_url"] or ""
            else:
                next_base_url = validate_base_url(
                    base_url, allow_empty=(row["provider_type"] == "gemini")
                )
            next_default_model = (
                row["default_model"] if default_model is None else default_model.strip()
            )
            if models is None:
                next_models = _parse_models_json(row["models_json"], next_default_model)
            else:
                next_models = _parse_models_json(models, next_default_model)
            next_timeout = (
                float(row["timeout_seconds"] or 90.0)
                if timeout_seconds is None
                else max(5.0, min(float(timeout_seconds), 300.0))
            )
            next_note = row["note"] if note is None else note.strip()[:240]
            now = utc_now_iso()

            conn.execute(
                """
                UPDATE provider_configs
                SET
                    name = ?,
                    enabled = ?,
                    base_url = ?,
                    default_model = ?,
                    models_json = ?,
                    timeout_seconds = ?,
                    note = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    next_name[:120],
                    next_enabled,
                    next_base_url,
                    next_default_model[:160],
                    json.dumps(next_models[:50]),
                    next_timeout,
                    next_note,
                    now,
                    provider_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "provider_updated",
                    "provider",
                    provider_id,
                    "info",
                    f"Updated provider '{next_name[:80]}' (enabled={bool(next_enabled)}).",
                    now,
                ),
            )

        return self.get_provider(provider_id)

    def delete_custom_provider(self, provider_id: str) -> bool:
        existing = self.get_provider(provider_id)
        if not existing:
            return False
        if not existing["is_custom"]:
            raise ValueError("Built-in providers cannot be deleted. Disable them instead.")

        cred_ref = existing.get("credential_ref") or ""
        if cred_ref:
            try:
                self.credentials.delete_secret(cred_ref)
            except Exception:
                pass

        now = utc_now_iso()
        with self.db.connection() as conn:
            conn.execute("DELETE FROM provider_configs WHERE id = ?", (provider_id,))
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "provider_deleted",
                    "provider",
                    provider_id,
                    "info",
                    f"Removed custom provider '{existing['name'][:80]}'.",
                    now,
                ),
            )
        return True

    def record_provider_health(
        self,
        provider_id: str,
        *,
        status: str,
        error_message: str,
        checked_at: str,
        connected: bool,
    ) -> None:
        with self.db.connection() as conn:
            if connected:
                conn.execute(
                    """
                    UPDATE provider_configs
                    SET last_checked_at = ?, last_connected_at = ?, last_status = ?, last_error = ''
                    WHERE id = ?
                    """,
                    (checked_at, checked_at, status, provider_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE provider_configs
                    SET last_checked_at = ?, last_status = ?, last_error = ?
                    WHERE id = ?
                    """,
                    (checked_at, status, error_message[:300], provider_id),
                )
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "provider_health_check",
                    "provider",
                    provider_id,
                    "info" if connected else "warning",
                    f"Connection check for '{provider_id}': {status}."
                    + (f" {error_message[:140]}" if error_message else ""),
                    checked_at,
                ),
            )

    def refresh_provider_configured_flag(self, provider_id: str) -> dict[str, Any] | None:
        provider = self.get_provider(provider_id)
        if not provider:
            return None
        now = utc_now_iso()
        with self.db.connection() as conn:
            conn.execute(
                "UPDATE provider_configs SET is_configured = ?, updated_at = ? WHERE id = ?",
                (1 if provider["is_configured"] else 0, now, provider_id),
            )
        return self.get_provider(provider_id)
