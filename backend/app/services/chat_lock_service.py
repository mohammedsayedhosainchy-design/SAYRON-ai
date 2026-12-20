"""Backend-verified Chat Lock service using salted scrypt hashes and RAM-only unlock tokens.

Security properties:
- Never stores passcodes in plaintext (only random-salted scrypt digest in SQLite system_preferences).
- Never logs passcodes or unlock tokens.
- Uses constant-time hmac.compare_digest for both passcode and unlock-token checks.
- Unlock tokens live strictly in process memory and expire automatically or on re-lock / restart.
- Applies a lightweight cooldown after consecutive failed verification attempts.
- Note: Does not encrypt the SQLite database file at rest and does not integrate Windows Hello yet.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from typing import Any

from app.db.database import Database
from app.db.migrations import utc_now_iso

PASSCODE_PREF_KEY = "chat_lock_passcode"
MIN_PASSCODE_LENGTH = 6
MAX_PASSCODE_LENGTH = 128
UNLOCK_TOKEN_TTL_SECONDS = 30 * 60
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 15.0

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


class ChatLockAuthError(Exception):
    """Raised when chat lock passcode verification fails or rate limiting is active."""


class ChatLockService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._lock = threading.Lock()
        # Maps conversation_id -> dict[token_str, expires_monotonic]
        self._unlock_tokens: dict[str, dict[str, float]] = {}
        self._failed_attempts = 0
        self._locked_until = 0.0

    def _get_stored_record(self) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT value_json FROM system_preferences WHERE key = ?",
                (PASSCODE_PREF_KEY,),
            ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(str(row["value_json"]))
        except (TypeError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("algorithm") != "scrypt":
            return None
        if not data.get("salt") or not data.get("hash"):
            return None
        return data

    def is_passcode_configured(self) -> bool:
        return self._get_stored_record() is not None

    def get_status(self) -> dict[str, Any]:
        return {
            "passcode_configured": self.is_passcode_configured(),
            "min_passcode_length": MIN_PASSCODE_LENGTH,
            "mechanism": "scrypt_passcode",
            "database_encrypted_at_rest": False,
        }

    @staticmethod
    def _validate_passcode_format(passcode: str) -> str:
        if not isinstance(passcode, str):
            raise ValueError("Passcode must be text.")
        if len(passcode) < MIN_PASSCODE_LENGTH:
            raise ValueError(f"Passcode must be at least {MIN_PASSCODE_LENGTH} characters.")
        if len(passcode) > MAX_PASSCODE_LENGTH:
            raise ValueError(f"Passcode must be at most {MAX_PASSCODE_LENGTH} characters.")
        return passcode

    @staticmethod
    def _derive_hash(passcode: str, salt: bytes, *, n: int = _SCRYPT_N, r: int = _SCRYPT_R, p: int = _SCRYPT_P) -> bytes:
        return hashlib.scrypt(
            passcode.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=_SCRYPT_DKLEN,
        )

    def _save_passcode_hash(self, passcode: str) -> None:
        salt = secrets.token_bytes(16)
        digest = self._derive_hash(passcode, salt)
        record = {
            "algorithm": "scrypt",
            "n": _SCRYPT_N,
            "r": _SCRYPT_R,
            "p": _SCRYPT_P,
            "salt": base64.b64encode(salt).decode("ascii"),
            "hash": base64.b64encode(digest).decode("ascii"),
            "updated_at": utc_now_iso(),
        }
        now = utc_now_iso()
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO system_preferences (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (PASSCODE_PREF_KEY, json.dumps(record), now),
            )
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "chat_lock_passcode_updated",
                    "security",
                    None,
                    "info",
                    "Chat lock passcode configured (salted scrypt hash stored; no plaintext saved).",
                    now,
                ),
            )

    def setup_passcode(self, passcode: str) -> dict[str, Any]:
        clean = self._validate_passcode_format(passcode)
        if self.is_passcode_configured():
            raise ValueError("A chat lock passcode is already configured. Verify it to continue.")
        self._save_passcode_hash(clean)
        return self.get_status()

    def verify_passcode(self, passcode: str) -> None:
        if not isinstance(passcode, str) or not passcode:
            raise ChatLockAuthError("Enter your chat lock passcode.")
        with self._lock:
            now_mono = time.monotonic()
            if now_mono < self._locked_until:
                wait_s = max(1, int(self._locked_until - now_mono + 0.99))
                raise ChatLockAuthError(f"Too many incorrect attempts. Try again in {wait_s}s.")

        record = self._get_stored_record()
        if not record:
            raise ChatLockAuthError("No chat lock passcode has been configured yet.")

        try:
            salt = base64.b64decode(str(record["salt"]))
            expected = base64.b64decode(str(record["hash"]))
            n = int(record.get("n", _SCRYPT_N))
            r = int(record.get("r", _SCRYPT_R))
            p = int(record.get("p", _SCRYPT_P))
        except Exception as exc:
            raise ChatLockAuthError("Stored passcode verifier is unreadable.") from exc

        actual = self._derive_hash(passcode, salt, n=n, r=r, p=p)
        if not hmac.compare_digest(actual, expected):
            with self._lock:
                self._failed_attempts += 1
                if self._failed_attempts >= MAX_FAILED_ATTEMPTS:
                    self._locked_until = time.monotonic() + LOCKOUT_SECONDS
                    self._failed_attempts = 0
            raise ChatLockAuthError("Incorrect chat lock passcode.")

        with self._lock:
            self._failed_attempts = 0
            self._locked_until = 0.0

    def change_passcode(self, current_passcode: str, new_passcode: str) -> dict[str, Any]:
        self.verify_passcode(current_passcode)
        clean_new = self._validate_passcode_format(new_passcode)
        self._save_passcode_hash(clean_new)
        self.clear_all_tokens()
        return self.get_status()

    def issue_unlock_token(self, conversation_id: str) -> str:
        token = secrets.token_urlsafe(32)
        expires = time.monotonic() + UNLOCK_TOKEN_TTL_SECONDS
        with self._lock:
            bucket = self._unlock_tokens.setdefault(conversation_id, {})
            # Prune expired entries opportunistically.
            now = time.monotonic()
            for existing_tok in [t for t, exp in bucket.items() if exp <= now]:
                bucket.pop(existing_tok, None)
            bucket[token] = expires
        return token

    def verify_unlock_token(self, conversation_id: str, token: str | None) -> bool:
        if not token:
            return False
        now = time.monotonic()
        with self._lock:
            bucket = self._unlock_tokens.get(conversation_id)
            if not bucket:
                return False
            matched_key: str | None = None
            for candidate, exp in list(bucket.items()):
                if exp <= now:
                    bucket.pop(candidate, None)
                    continue
                if hmac.compare_digest(candidate.encode("utf-8"), token.encode("utf-8")):
                    matched_key = candidate
            if matched_key is None:
                return False
            # Sliding expiration while actively unlocked in this session.
            bucket[matched_key] = now + UNLOCK_TOKEN_TTL_SECONDS
            return True

    def revoke_conversation(self, conversation_id: str) -> None:
        with self._lock:
            self._unlock_tokens.pop(conversation_id, None)

    def clear_all_tokens(self) -> None:
        with self._lock:
            self._unlock_tokens.clear()
