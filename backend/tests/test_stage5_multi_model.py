"""Stage 5 unit & loopback HTTP tests for SAYRON Multi-Model AI Integration.

Uses pure Python stdlib unittest + local mock HTTP server. Does NOT claim live
cloud or local Ollama providers were tested.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from app.core.credentials import (
    CredentialStorageInfo,
    CredentialStorageUnavailableError,
    EnvCredentialStore,
    KeyringCredentialStore,
    mask_secret,
)
from app.db.database import Database
from app.db.migrations import MIGRATION_V1_SQL, MIGRATION_V2_SQL
from app.modules.core_brain import CoreAIBrain
from app.modules.multi_model import (
    MultiModelManager,
    build_model_registry,
    test_provider_connection,
    validate_base_url,
)
from app.services.conversations_service import ConversationsService
from app.services.settings_service import SettingsService


class _MemoryCredentialStore:
    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self._data: dict[str, str] = dict(initial or {})

    def is_configured(self, credential_ref: str) -> bool:
        return bool(self.get_secret(credential_ref))

    def get_secret(self, credential_ref: str) -> str | None:
        val = self._data.get(credential_ref)
        return val.strip() if val and val.strip() else None

    def get_masked_hint(self, credential_ref: str) -> str:
        return mask_secret(self.get_secret(credential_ref))

    def get_source(self, credential_ref: str) -> str:
        return "os_keyring" if self.is_configured(credential_ref) else "none"

    def set_secret(self, credential_ref: str, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("API key value cannot be empty.")
        self._data[credential_ref] = cleaned
        return mask_secret(cleaned)

    def delete_secret(self, credential_ref: str) -> bool:
        return self._data.pop(credential_ref, None) is not None

    def storage_info(self) -> CredentialStorageInfo:
        return CredentialStorageInfo(backend="memory_test", can_write=True, detail="In-memory test store.")


class _FakeKeyringModule:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self.items.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self.items[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        self.items.pop((service, account), None)


class _MockServerState:
    def __init__(self) -> None:
        self.get_status = 200
        self.get_body: dict[str, Any] = {}
        self.post_body: dict[str, Any] = {}
        self.post_content_type = "text/event-stream"
        self.post_bytes = b""
        self.last_path = ""
        self.last_headers: dict[str, str] = {}
        self.sleep_seconds = 0.0


def _start_server(state: _MockServerState) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if state.sleep_seconds > 0:
                time.sleep(state.sleep_seconds)
            state.last_path = self.path
            state.last_headers = {k.lower(): v for k, v in self.headers.items()}
            payload = json.dumps(state.get_body).encode("utf-8")
            self.send_response(state.get_status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except BrokenPipeError:
                pass

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            state.last_path = self.path
            state.last_headers = {k.lower(): v for k, v in self.headers.items()}
            try:
                state.post_body = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                state.post_body = {}
            self.send_response(200)
            self.send_header("Content-Type", state.post_content_type)
            self.send_header("Content-Length", str(len(state.post_bytes)))
            self.end_headers()
            self.wfile.write(state.post_bytes)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


class TestStage5MultiModel(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "sayron.db"
        self.creds = _MemoryCredentialStore()
        self.db = Database(self.db_path, backups_dir=self.root / "backups")
        self.db.initialize()
        self.conv_svc = ConversationsService(self.db)
        self.settings = SettingsService(self.db, credential_store=self.creds)
        self.settings.seed_defaults()
        self.brain = CoreAIBrain(
            db=self.db,
            conversations=self.conv_svc,
            settings_svc=self.settings,
            credential_store=self.creds,
            allow_paid_apis=False,
            probe_local_providers=False,
        )
        self.manager = MultiModelManager(
            db=self.db,
            settings_svc=self.settings,
            credential_store=self.creds,
            brain=self.brain,
            allow_paid_apis=False,
        )
        self.manager.sync_brain_registry()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_v2_to_v3_migration_preserves_existing_rows(self) -> None:
        legacy_db_path = self.root / "legacy_v2.db"
        conn = sqlite3.connect(legacy_db_path)
        conn.executescript(MIGRATION_V1_SQL)
        conn.executescript(MIGRATION_V2_SQL)
        conn.execute(
            "INSERT INTO schema_meta (key, value, updated_at) VALUES ('schema_version', '2', '2026-01-01T00:00:00Z')"
        )
        conn.execute(
            """
            INSERT INTO provider_configs (id, name, tier, enabled, base_url, credential_ref, is_configured, note, updated_at)
            VALUES ('ollama', 'Ollama', 'free-local', 1, 'http://127.0.0.1:11434', '', 1, 'local', '2026-01-01T00:00:00Z')
            """
        )
        conn.commit()
        conn.close()

        upgraded = Database(legacy_db_path)
        upgraded.initialize()
        self.assertGreaterEqual(upgraded.health_check()["schema_version"], 5)
        svc = SettingsService(upgraded, credential_store=self.creds)
        svc.seed_defaults()
        ollama = svc.get_provider("ollama")
        assert ollama is not None
        self.assertEqual(ollama["provider_type"], "ollama")
        self.assertEqual(ollama["default_model"], "llama3.2")

    def test_credential_masking_env_refusal_and_keyring_store(self) -> None:
        self.assertEqual(mask_secret("sk-1234567890abcd"), "••••••••abcd")
        self.assertEqual(mask_secret("short"), "••••••")
        self.assertEqual(mask_secret(""), "")

        env_store = EnvCredentialStore()
        with self.assertRaises(CredentialStorageUnavailableError):
            env_store.set_secret("env:GEMINI_API_KEY", "never-save-plaintext")
        with self.assertRaises(CredentialStorageUnavailableError):
            env_store.delete_secret("env:GEMINI_API_KEY")

        fake_kr = _FakeKeyringModule()
        kr_store = KeyringCredentialStore()
        kr_store._keyring = fake_kr  # noqa: SLF001
        kr_store._detail = "Fake keyring for unit test."  # noqa: SLF001
        masked = kr_store.set_secret("env:GROQ_API_KEY", "gsk_test_secret_123456")
        self.assertTrue(masked.endswith("3456"))
        self.assertEqual(kr_store.get_source("env:GROQ_API_KEY"), "os_keyring")
        self.assertTrue(kr_store.delete_secret("env:GROQ_API_KEY"))
        self.assertEqual(kr_store.get_source("env:GROQ_API_KEY"), "none")

        # SQLite settings explicitly block Qwen & custom secrets
        with self.assertRaises(ValueError):
            self.settings.update_settings({"api": {"qwen_api_key": "nope"}})
        with self.assertRaises(ValueError):
            self.settings.update_settings({"api": {"custom_api_key": "nope"}})

    def test_custom_provider_crud_validation_and_registry(self) -> None:
        with self.assertRaises(ValueError):
            validate_base_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            self.settings.delete_custom_provider("ollama")

        custom = self.settings.create_custom_provider(
            name="LM Studio Local",
            base_url="http://127.0.0.1:1234/v1",
            default_model="llama-3.2-3b-instruct",
            models=["qwen2.5-7b-instruct"],
            tier="free-local",
        )
        self.assertTrue(custom["is_custom"])
        self.assertEqual(custom["last_status"], "untested")

        # Registry keeps unknown capabilities honestly None and configured != connected
        self.creds.set_secret("env:GEMINI_API_KEY", "gm-secret-val-112233")
        models = build_model_registry(self.settings.list_providers())
        custom_entry = next(m for m in models if m["model_id"] == "llama-3.2-3b-instruct")
        self.assertIsNone(custom_entry["context_window"])
        self.assertIsNone(custom_entry["tool_calling"])
        gemini_entry = next(m for m in models if m["provider_id"] == "gemini")
        self.assertEqual(gemini_entry["availability"], "configured_untested")
        self.assertNotIn("gm-secret-val-112233", json.dumps(models))

        # Delete custom endpoint cleanly
        self.assertTrue(self.settings.delete_custom_provider(custom["id"]))
        self.assertIsNone(self.settings.get_provider(custom["id"]))

    def test_health_checks_all_provider_families_and_error_states(self) -> None:
        state = _MockServerState()
        server, base_url = _start_server(state)
        try:
            # 1. Ollama connected + model list discovery
            self.settings.update_provider("ollama", base_url=base_url, default_model="llama3.2")
            state.get_status = 200
            state.get_body = {"models": [{"name": "llama3.2:latest"}, {"name": "qwen2.5-coder"}]}
            ollama_res = self.manager.test_provider("ollama")
            self.assertTrue(ollama_res.ok)
            self.assertTrue(ollama_res.model_found)
            self.assertIn("llama3.2:latest", ollama_res.discovered_models)

            # 2. Gemini connected + secret sent in header only
            gemini_secret = "gm-live-check-secret-7788"
            self.creds.set_secret("env:GEMINI_API_KEY", gemini_secret)
            self.settings.update_provider("gemini", base_url=f"{base_url}/v1beta")
            state.get_body = {"models": [{"name": "models/gemini-helium"}]}
            gem_res = self.manager.test_provider("gemini")
            self.assertTrue(gem_res.ok)
            self.assertEqual(state.last_headers.get("x-goog-api-key"), gemini_secret)
            self.assertNotIn(gemini_secret, state.last_path)
            self.assertIsNotNone(self.settings.get_provider("gemini")["last_connected_at"])

            # 3. Groq auth error + redaction
            groq_secret = "gsk_bad_key_99887766"
            self.creds.set_secret("env:GROQ_API_KEY", groq_secret)
            self.settings.update_provider("groq", base_url=f"{base_url}/openai/v1")
            state.get_status = 401
            state.get_body = {"error": {"message": f"Invalid key {groq_secret}"}}
            groq_res = self.manager.test_provider("groq")
            self.assertFalse(groq_res.ok)
            self.assertEqual(groq_res.status, "auth_error")
            self.assertNotIn(groq_secret, groq_res.message)

            # 4. OpenRouter rate limit (429)
            self.creds.set_secret("env:OPENROUTER_API_KEY", "or-test-key-445566")
            self.settings.update_provider("openrouter", base_url=f"{base_url}/api/v1")
            state.get_status = 429
            state.get_body = {"error": {"message": "Rate limit exceeded"}}
            or_res = self.manager.test_provider("openrouter")
            self.assertFalse(or_res.ok)
            self.assertEqual(or_res.status, "rate_limited")

            # 5. DeepSeek & Qwen remain blocked by paid-API gate by default
            self.creds.set_secret("env:DEEPSEEK_API_KEY", "ds-test-key-1111")
            self.creds.set_secret("env:QWEN_API_KEY", "qw-test-key-2222")
            self.assertEqual(self.manager.test_provider("deepseek").status, "blocked_paid")
            self.assertEqual(self.manager.test_provider("qwen").status, "blocked_paid")

            # 6. Paid test allowed ONLY when explicitly approved (mocked DeepSeek check)
            approved_manager = MultiModelManager(
                db=self.db,
                settings_svc=self.settings,
                credential_store=self.creds,
                brain=self.brain,
                allow_paid_apis=True,
            )
            self.settings.update_settings({"security": {"requireApprovalForPaidApis": False}})
            self.settings.update_provider("deepseek", base_url=f"{base_url}/v1")
            state.get_status = 200
            state.get_body = {"data": [{"id": "deepseek-chat"}]}
            ds_res = approved_manager.test_provider("deepseek")
            self.assertTrue(ds_res.ok)
            self.assertTrue(ds_res.model_found)

            # 7. Qwen Cloud check (approved context)
            self.settings.update_provider("qwen", base_url=f"{base_url}/v1")
            state.get_body = {"data": [{"id": "qwen-plus"}]}
            qw_res = approved_manager.test_provider("qwen")
            self.assertTrue(qw_res.ok)

            # 8. Custom OpenAI-compatible endpoint works end-to-end with CoreAIBrain streaming!
            self.settings.update_settings({"security": {"localOnlyPrivacyMode": False}})
            custom = self.settings.create_custom_provider(
                name="Custom Llama Gateway",
                base_url=f"{base_url}/v1",
                default_model="llama-custom",
                tier="free-local",
            )
            self.manager.sync_brain_registry()
            state.post_content_type = "text/event-stream"
            state.post_bytes = (
                'data: {"model":"llama-custom","choices":[{"delta":{"content":"Custom "}}]}\n\n'
                'data: {"model":"llama-custom","choices":[{"delta":{"content":"streamed OK"},"finish_reason":"stop"}]}\n\n'
                'data: [DONE]\n\n'
            ).encode("utf-8")
            events = list(
                self.brain.stream_turn(
                    conversation_id=None,
                    content="Test custom endpoint",
                    preferred_provider_id=custom["id"],
                )
            )
            self.assertEqual(events[-1]["type"], "done")
            self.assertEqual(events[-1]["assistant_message"]["content"], "Custom streamed OK")

            # 9. Timeout handling (direct call with 2.0s timeout so suite stays fast; SettingsService clamps UI min to 5.0s)
            ollama_cfg = dict(self.settings.get_provider("ollama") or {})
            ollama_cfg["timeout_seconds"] = 2.0
            state.sleep_seconds = 2.6
            timeout_res = test_provider_connection(
                provider=ollama_cfg,
                api_key=None,
                checked_at="2026-12-19T00:00:00Z",
                allow_paid_apis=False,
                local_only_privacy_mode=False,
            )
            state.sleep_seconds = 0.0
            self.assertFalse(timeout_res.ok)
            self.assertEqual(timeout_res.status, "timeout")

            # 10. Local-only privacy mode blocks cloud providers
            self.settings.update_settings({"security": {"localOnlyPrivacyMode": True}})
            priv_res = self.manager.test_provider("gemini")
            self.assertFalse(priv_res.ok)
            self.assertEqual(priv_res.status, "blocked_privacy")

            # Verify zero secrets persisted anywhere in SQLite
            with self.db.connection() as conn:
                provider_dump = json.dumps([dict(r) for r in conn.execute("SELECT * FROM provider_configs").fetchall()])
                log_dump = json.dumps([dict(r) for r in conn.execute("SELECT * FROM activity_logs").fetchall()])
            for raw_secret in (gemini_secret, groq_secret, "or-test-key-445566", "ds-test-key-1111", "qw-test-key-2222"):
                self.assertNotIn(raw_secret, provider_dump)
                self.assertNotIn(raw_secret, log_dump)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
