"""Secure OS credential storage with strict secret hygiene (Stage 5).

Secrets are NEVER written to SQLite, JSON config files, logs, or browser storage.
When Python `keyring` and an OS credential backend (e.g. Windows Credential Manager)
are available, keys can be added, updated, and deleted safely from SAYRON Settings.
When `keyring` is unavailable, read-only environment lookup remains active and
write attempts fail loudly instead of silently falling back to plaintext storage.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger("sayron.credentials")

KEYRING_SERVICE_NAME = "SAYRON Desktop"


class CredentialStorageUnavailableError(RuntimeError):
    """Raised when attempting to write/delete secrets without secure OS storage."""


def mask_secret(secret: str | None) -> str:
    """Return a safe display mask (never exposes the full key)."""
    if not secret:
        return ""
    cleaned = secret.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "•" * max(6, len(cleaned))
    return f"{'•' * 8}{cleaned[-4:]}"


def normalize_credential_ref(credential_ref: str) -> str:
    """Normalize refs such as 'env:GEMINI_API_KEY' or 'keyring:custom_1' to an identifier."""
    if ":" in credential_ref:
        _, name = credential_ref.split(":", 1)
        return name.strip().upper()
    return credential_ref.strip().upper()


@dataclass(frozen=True)
class CredentialStorageInfo:
    backend: str  # "os_keyring" | "env_only" | "memory_test"
    can_write: bool
    detail: str

    def to_dict(self) -> dict[str, object]:
        return {
            "backend": self.backend,
            "can_write": self.can_write,
            "detail": self.detail,
        }


class CredentialStore(Protocol):
    """Contract for reading/managing provider secrets outside SQLite."""

    def is_configured(self, credential_ref: str) -> bool: ...
    def get_secret(self, credential_ref: str) -> str | None: ...
    def get_masked_hint(self, credential_ref: str) -> str: ...
    def get_source(self, credential_ref: str) -> str: ...
    def set_secret(self, credential_ref: str, value: str) -> str: ...
    def delete_secret(self, credential_ref: str) -> bool: ...
    def storage_info(self) -> CredentialStorageInfo: ...


class EnvCredentialStore:
    """Read-only environment fallback (reads env vars, never writes plaintext)."""

    def is_configured(self, credential_ref: str) -> bool:
        value = self.get_secret(credential_ref)
        return bool(value and value.strip())

    def get_secret(self, credential_ref: str) -> str | None:
        env_name = normalize_credential_ref(credential_ref)
        if not env_name:
            return None
        value = os.getenv(env_name)
        return value.strip() if value and value.strip() else None

    def get_masked_hint(self, credential_ref: str) -> str:
        return mask_secret(self.get_secret(credential_ref))

    def get_source(self, credential_ref: str) -> str:
        return "env" if self.is_configured(credential_ref) else "none"

    def set_secret(self, credential_ref: str, value: str) -> str:
        raise CredentialStorageUnavailableError(
            "OS secure credential storage (keyring) is not available in this runtime. "
            "Install `keyring` on Windows (or set the key in backend/.env) — SAYRON will not save plaintext secrets."
        )

    def delete_secret(self, credential_ref: str) -> bool:
        raise CredentialStorageUnavailableError(
            "Cannot remove an environment variable from Settings when OS secure credential storage is unavailable."
        )

    def storage_info(self) -> CredentialStorageInfo:
        return CredentialStorageInfo(
            backend="env_only",
            can_write=False,
            detail="Read-only environment fallback. Install `keyring` with Windows Credential Manager to add/update/remove keys in Settings.",
        )


def _load_usable_keyring():
    """Import keyring and verify a non-fail backend is available."""
    try:
        import keyring  # type: ignore[import-not-found]
        from keyring.errors import NoKeyringError  # type: ignore[import-not-found]
    except Exception:
        return None, "Python package `keyring` is not installed."

    try:
        backend = keyring.get_keyring()
        backend_name = type(backend).__name__
        if backend_name in {"FailKeyring", "NullKeyring"} or "fail" in backend_name.lower():
            return None, f"No usable OS keyring backend detected ({backend_name})."
        return keyring, f"OS secure storage active ({backend_name})."
    except NoKeyringError:
        return None, "No OS keyring backend is available on this machine."
    except Exception as exc:
        logger.warning("Could not initialize OS keyring backend: %s", exc)
        return None, "OS keyring backend could not be initialized."


class KeyringCredentialStore:
    """Uses OS Credential Manager / Keychain via `keyring`, with read-only env fallback."""

    def __init__(self, *, service_name: str = KEYRING_SERVICE_NAME) -> None:
        self.service_name = service_name
        self._env_fallback = EnvCredentialStore()
        self._keyring, self._detail = _load_usable_keyring()

    @property
    def can_write(self) -> bool:
        return self._keyring is not None

    def _keyring_account(self, credential_ref: str) -> str:
        return normalize_credential_ref(credential_ref)

    def get_secret(self, credential_ref: str) -> str | None:
        account = self._keyring_account(credential_ref)
        if not account:
            return None

        if self._keyring is not None:
            try:
                stored = self._keyring.get_password(self.service_name, account)
                if stored and stored.strip():
                    return stored.strip()
            except Exception as exc:
                logger.warning("OS keyring read failed for %s: %s", account, exc)

        return self._env_fallback.get_secret(credential_ref)

    def get_source(self, credential_ref: str) -> str:
        account = self._keyring_account(credential_ref)
        if not account:
            return "none"
        if self._keyring is not None:
            try:
                stored = self._keyring.get_password(self.service_name, account)
                if stored and stored.strip():
                    return "os_keyring"
            except Exception:
                pass
        if self._env_fallback.is_configured(credential_ref):
            return "env"
        return "none"

    def is_configured(self, credential_ref: str) -> bool:
        value = self.get_secret(credential_ref)
        return bool(value and value.strip())

    def get_masked_hint(self, credential_ref: str) -> str:
        return mask_secret(self.get_secret(credential_ref))

    def set_secret(self, credential_ref: str, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("API key value cannot be empty.")
        if self._keyring is None:
            raise CredentialStorageUnavailableError(
                f"{self._detail} Install `keyring` on Windows or configure the key in backend/.env. "
                "SAYRON refuses to store plaintext secrets in SQLite or browser storage."
            )
        account = self._keyring_account(credential_ref)
        if not account:
            raise ValueError("Invalid credential reference.")
        self._keyring.set_password(self.service_name, account, cleaned)
        return mask_secret(cleaned)

    def delete_secret(self, credential_ref: str) -> bool:
        if self._keyring is None:
            raise CredentialStorageUnavailableError(
                f"{self._detail} Remove the key from backend/.env or environment variables manually."
            )
        account = self._keyring_account(credential_ref)
        if not account:
            return False
        try:
            existing = self._keyring.get_password(self.service_name, account)
            if existing is None:
                return False
            self._keyring.delete_password(self.service_name, account)
            return True
        except Exception as exc:
            logger.warning("OS keyring delete failed for %s: %s", account, exc)
            return False

    def storage_info(self) -> CredentialStorageInfo:
        if self._keyring is not None:
            return CredentialStorageInfo(
                backend="os_keyring",
                can_write=True,
                detail=self._detail,
            )
        return CredentialStorageInfo(
            backend="env_only",
            can_write=False,
            detail=(
                f"{self._detail} Read-only environment fallback active; "
                "raw secrets are never saved in plaintext."
            ),
        )


def build_default_credential_store() -> CredentialStore:
    """Return OS Keyring store when available, otherwise safe read-only env fallback."""
    return KeyringCredentialStore()
