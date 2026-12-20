"""Unit tests for SAYRON top bar features: Fresh Start, Focus Mode, and Privacy Session."""

from __future__ import annotations

import logging
import sqlite3
import tempfile
import threading
import unittest
from collections.abc import Iterator
from pathlib import Path

from app.core.credentials import CredentialStorageInfo, mask_secret
from app.db.database import Database
from app.db.migrations import (
    LATEST_SCHEMA_VERSION,
    MIGRATION_V1_SQL,
    MIGRATION_V2_SQL,
    _ensure_provider_v3_columns,
)
from app.modules.core_brain import CoreAIBrain
from app.modules.core_brain.identity import FOCUS_MODE_GUIDANCE
from app.modules.core_brain.providers.base import AIProvider
from app.modules.core_brain.providers.registry import ProviderRegistry
from app.modules.core_brain.types import (
    AIRequest,
    AIResponse,
    GenerationCancelledError,
    ProviderCapabilities,
    StreamChunk,
)
from app.services.conversations_service import (
    VALID_FOCUS_CATEGORIES,
    ConversationsService,
)
from app.services.settings_service import SettingsService


class _MemoryCredentialStore:
    def is_configured(self, credential_ref: str) -> bool:
        return False

    def get_secret(self, credential_ref: str) -> str | None:
        return None

    def get_masked_hint(self, credential_ref: str) -> str:
        return mask_secret(None)

    def get_source(self, credential_ref: str) -> str:
        return "none"

    def set_secret(self, credential_ref: str, value: str) -> str:
        return mask_secret(value)

    def delete_secret(self, credential_ref: str) -> bool:
        return False

    def storage_info(self) -> CredentialStorageInfo:
        return CredentialStorageInfo(backend="memory_test", can_write=True, detail="test")


class _RecordingProvider(AIProvider):
    """Fake local provider that records received requests for context-isolation assertions."""

    provider_id = "ollama"
    display_name = "Recording Test Provider"
    tier = "free-local"
    is_paid = False
    default_model = "test-model"
    credential_ref = ""
    capabilities = ProviderCapabilities(
        streaming=True,
        max_context_tokens=8192,
        system_instruction=True,
        supports_local_offline=True,
    )

    def __init__(self, reply_text: str = "Recorded reply.", *, chunks: list[str] | None = None) -> None:
        self.reply_text = reply_text
        self.chunks = chunks
        self.requests: list[AIRequest] = []

    def is_configured(self) -> bool:
        return True

    def generate(
        self,
        request: AIRequest,
        *,
        cancel_event: threading.Event | None = None,
    ) -> AIResponse:
        self.requests.append(request)
        if cancel_event and cancel_event.is_set():
            raise GenerationCancelledError("Cancelled", provider_id=self.provider_id)
        return AIResponse(
            text=self.reply_text,
            provider_id=self.provider_id,
            model=self.default_model,
        )

    def stream_generate(
        self,
        request: AIRequest,
        *,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[StreamChunk]:
        self.requests.append(request)
        parts = self.chunks if self.chunks is not None else [self.reply_text]
        for part in parts:
            if cancel_event and cancel_event.is_set():
                raise GenerationCancelledError("Cancelled", provider_id=self.provider_id)
            yield StreamChunk(kind="delta", text=part, model=self.default_model)
        yield StreamChunk(kind="done", text="", model=self.default_model)


class TestTopBarFeatures(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "sayron.db"
        self.log_path = self.root / "sayron.log"
        self.db = Database(self.db_path, backups_dir=self.root / "backups")
        self.db.initialize()
        self.creds = _MemoryCredentialStore()
        self.conv_svc = ConversationsService(self.db)
        self.settings = SettingsService(self.db, credential_store=self.creds)
        self.settings.seed_defaults()
        self.provider = _RecordingProvider()
        self.brain = CoreAIBrain(
            db=self.db,
            conversations=self.conv_svc,
            settings_svc=self.settings,
            registry=ProviderRegistry({self.provider.provider_id: self.provider}),
            credential_store=self.creds,
            allow_paid_apis=False,
            probe_local_providers=False,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _table_counts(self) -> dict[str, int]:
        tables = ("conversations", "messages", "activity_logs", "system_events")
        with self.db.connection() as conn:
            return {
                t: int(conn.execute(f"SELECT COUNT(*) AS c FROM {t}").fetchone()["c"])
                for t in tables
            }

    def test_v3_to_v4_migration_preserves_standard_conversations(self) -> None:
        legacy_db_path = self.root / "legacy_v3.db"
        conn = sqlite3.connect(legacy_db_path)
        conn.row_factory = sqlite3.Row
        conn.executescript(MIGRATION_V1_SQL)
        conn.executescript(MIGRATION_V2_SQL)
        _ensure_provider_v3_columns(conn)
        conn.execute(
            "INSERT INTO schema_meta (key, value, updated_at) VALUES ('schema_version', '3', '2026-01-01T00:00:00Z')"
        )
        conn.execute(
            """
            INSERT INTO conversations (id, title, created_at, updated_at)
            VALUES ('conv-legacy-1', 'Existing Chat', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """
        )
        conn.commit()
        conn.close()

        upgraded = Database(legacy_db_path)
        upgraded.initialize()
        self.assertEqual(upgraded.health_check()["schema_version"], LATEST_SCHEMA_VERSION)
        self.assertGreaterEqual(LATEST_SCHEMA_VERSION, 5)

        svc = ConversationsService(upgraded)
        conv = svc.get_conversation("conv-legacy-1")
        assert conv is not None
        self.assertEqual(conv["title"], "Existing Chat")
        self.assertEqual(conv["workspace_type"], "standard")
        self.assertIsNone(conv["focus_category"])

    def test_focus_mode_crud_filtering_and_validation(self) -> None:
        standard = self.conv_svc.create_conversation(title="Regular Chat")
        self.assertEqual(standard["workspace_type"], "standard")
        self.assertIsNone(standard["focus_category"])

        created_focus: dict[str, str] = {}
        for category in sorted(VALID_FOCUS_CATEGORIES):
            conv = self.conv_svc.create_conversation(
                title=f"{category.title()} Workspace",
                workspace_type="focus",
                focus_category=category,
            )
            self.assertEqual(conv["workspace_type"], "focus")
            self.assertEqual(conv["focus_category"], category)
            created_focus[category] = conv["id"]

        with self.assertRaises(ValueError):
            self.conv_svc.create_conversation(
                title="Bad Focus",
                workspace_type="focus",
                focus_category="gaming",
            )
        with self.assertRaises(ValueError):
            self.conv_svc.create_conversation(
                title="Bad Type",
                workspace_type="secret",
            )

        all_focus = self.conv_svc.list_conversations(workspace_type="focus")
        self.assertEqual(len(all_focus), len(VALID_FOCUS_CATEGORIES))
        self.assertNotIn(standard["id"], [c["id"] for c in all_focus])

        coding_only = self.conv_svc.list_conversations(
            workspace_type="focus",
            focus_category="coding",
        )
        self.assertEqual([c["id"] for c in coding_only], [created_focus["coding"]])

        standard_only = self.conv_svc.list_conversations(workspace_type="standard")
        self.assertEqual([c["id"] for c in standard_only], [standard["id"]])

    def test_focus_mode_context_isolation_and_guidance_preserved_on_resume_and_retry(self) -> None:
        # 1. Seed a standard chat with a distinct secret marker.
        std_result = self.brain.run_turn(
            conversation_id=None,
            content="STANDARD_MARKER_ALPHA",
        )
        self.assertNotEqual(std_result.conversation_id, "")

        # 2. Start a Coding Focus workspace.
        coding_events = list(
            self.brain.stream_turn(
                conversation_id=None,
                content="CODING_MARKER_BETA",
                workspace_type="focus",
                focus_category="coding",
            )
        )
        self.assertEqual(coding_events[-1]["type"], "done")
        coding_conv_id = coding_events[-1]["conversation_id"]
        coding_req = self.provider.requests[-1]
        coding_history = " ".join(m.content for m in coding_req.messages)
        self.assertIn("CODING_MARKER_BETA", coding_history)
        self.assertNotIn("STANDARD_MARKER_ALPHA", coding_history)
        self.assertIn(FOCUS_MODE_GUIDANCE["coding"], coding_req.system_instruction)

        # 3. Start a Research Focus workspace (must not see Standard or Coding context).
        research_res = self.brain.run_turn(
            conversation_id=None,
            content="RESEARCH_MARKER_GAMMA",
            workspace_type="focus",
            focus_category="research",
        )
        research_req = self.provider.requests[-1]
        research_history = " ".join(m.content for m in research_req.messages)
        self.assertIn("RESEARCH_MARKER_GAMMA", research_history)
        self.assertNotIn("STANDARD_MARKER_ALPHA", research_history)
        self.assertNotIn("CODING_MARKER_BETA", research_history)
        self.assertIn(FOCUS_MODE_GUIDANCE["research"], research_req.system_instruction)
        self.assertNotEqual(research_res.conversation_id, coding_conv_id)

        # 4. Resume the Coding workspace without re-specifying focus_category.
        follow_up = self.brain.run_turn(
            conversation_id=coding_conv_id,
            content="FOLLOWUP_CODING_DELTA",
        )
        self.assertEqual(follow_up.conversation_id, coding_conv_id)
        resume_req = self.provider.requests[-1]
        resume_history = " ".join(m.content for m in resume_req.messages)
        self.assertIn("CODING_MARKER_BETA", resume_history)
        self.assertIn("FOLLOWUP_CODING_DELTA", resume_history)
        self.assertNotIn("STANDARD_MARKER_ALPHA", resume_history)
        self.assertNotIn("RESEARCH_MARKER_GAMMA", resume_history)
        self.assertIn(FOCUS_MODE_GUIDANCE["coding"], resume_req.system_instruction)

        # 5. Retry inside the Coding workspace also keeps Focus category guidance.
        self.brain.run_turn(
            conversation_id=coding_conv_id,
            content="",
            is_retry=True,
        )
        retry_req = self.provider.requests[-1]
        self.assertIn(FOCUS_MODE_GUIDANCE["coding"], retry_req.system_instruction)
        self.assertNotIn("RESEARCH_MARKER_GAMMA", " ".join(m.content for m in retry_req.messages))

    def test_privacy_session_zero_persistence_zero_logs_and_cancel(self) -> None:
        # Seed a saved conversation to verify it is never pulled into Privacy Session context.
        self.brain.run_turn(conversation_id=None, content="SAVED_HISTORY_SHOULD_NOT_LEAK")

        handler = logging.FileHandler(self.log_path, encoding="utf-8")
        root_logger = logging.getLogger("sayron")
        root_logger.addHandler(handler)
        prev_level = root_logger.level
        root_logger.setLevel(logging.DEBUG)
        try:
            before_counts = self._table_counts()
            secret_prompt = "PRIVATE_SESSION_EPHEMERAL_TOKEN_98765"
            secret_reply = "PRIVATE_REPLY_EPHEMERAL_43210"
            self.provider.chunks = [secret_reply]

            events = list(
                self.brain.stream_private_turn(
                    history=[
                        {"role": "user", "content": "TEMP_PRIOR_USER"},
                        {"role": "assistant", "content": "TEMP_PRIOR_ASSISTANT"},
                    ],
                    content=secret_prompt,
                )
            )
            self.assertEqual(events[0]["type"], "meta")
            self.assertTrue(events[0]["private"])
            self.assertEqual(events[-1]["type"], "done")
            self.assertEqual(events[-1]["content"], secret_reply)

            # Verify strictly ephemeral context & Privacy Session system guidance.
            priv_req = self.provider.requests[-1]
            priv_history = " ".join(m.content for m in priv_req.messages)
            self.assertIn("TEMP_PRIOR_USER", priv_history)
            self.assertIn("TEMP_PRIOR_ASSISTANT", priv_history)
            self.assertIn(secret_prompt, priv_history)
            self.assertNotIn("SAVED_HISTORY_SHOULD_NOT_LEAK", priv_history)
            self.assertIn("Privacy Session active:", priv_req.system_instruction)

            # Zero new rows in conversations, messages, activity_logs, system_events.
            after_counts = self._table_counts()
            self.assertEqual(after_counts, before_counts)

            # Cancellation emits error cleanly without writing anything to SQLite.
            cancel = threading.Event()
            cancel.set()
            self.provider.chunks = ["should_not_finish"]
            cancel_events = list(
                self.brain.stream_private_turn(
                    history=[],
                    content="CANCEL_PRIVATE_PROMPT_55555",
                    cancel_event=cancel,
                )
            )
            self.assertEqual(cancel_events[-1]["type"], "error")
            self.assertEqual(cancel_events[-1]["code"], GenerationCancelledError.code)
            self.assertEqual(self._table_counts(), before_counts)

            # Ensure no private text appeared in log files.
            handler.flush()
            log_contents = self.log_path.read_text(encoding="utf-8") if self.log_path.exists() else ""
            for marker in (secret_prompt, secret_reply, "TEMP_PRIOR_USER", "CANCEL_PRIVATE_PROMPT_55555"):
                self.assertNotIn(marker, log_contents)
        finally:
            root_logger.removeHandler(handler)
            root_logger.setLevel(prev_level)
            handler.close()

    def test_private_stream_api_endpoint_if_available(self) -> None:
        try:
            from fastapi.testclient import TestClient  # noqa: PLC0415
        except ImportError:
            self.skipTest("fastapi.testclient is not installed in this environment.")

        import os  # noqa: PLC0415

        prev_env = {
            k: os.environ.get(k)
            for k in (
                "SAYRON_DATA_DIR",
                "SAYRON_DB_PATH",
                "SAYRON_LOG_FILE",
                "SAYRON_FILES_DIR",
                "SAYRON_BACKUPS_DIR",
                "SAYRON_SESSION_TOKEN",
            )
        }
        token = "topbar-api-test-token"
        os.environ["SAYRON_DATA_DIR"] = str(self.root / "api")
        os.environ["SAYRON_DB_PATH"] = str(self.root / "api" / "sayron.db")
        os.environ["SAYRON_LOG_FILE"] = str(self.root / "api" / "sayron.log")
        os.environ["SAYRON_FILES_DIR"] = str(self.root / "api" / "files")
        os.environ["SAYRON_BACKUPS_DIR"] = str(self.root / "api" / "backups")
        os.environ["SAYRON_SESSION_TOKEN"] = token
        try:
            from app.main import create_app  # noqa: PLC0415

            with TestClient(create_app()) as client:
                headers = {"X-SAYRON-Token": token}
                created = client.post(
                    "/api/v1/conversations",
                    json={"title": "API Focus", "workspace_type": "focus", "focus_category": "business"},
                    headers=headers,
                )
                self.assertEqual(created.status_code, 201)
                conv = created.json()["conversation"]
                self.assertEqual(conv["workspace_type"], "focus")
                self.assertEqual(conv["focus_category"], "business")

                invalid = client.post(
                    "/api/v1/conversations",
                    json={"title": "Invalid Focus", "workspace_type": "focus", "focus_category": "invalid"},
                    headers=headers,
                )
                self.assertEqual(invalid.status_code, 400)

                filtered = client.get(
                    "/api/v1/conversations?workspace_type=focus&focus_category=business",
                    headers=headers,
                )
                self.assertEqual(filtered.status_code, 200)
                self.assertEqual(filtered.json()["count"], 1)

                before = client.get("/api/v1/conversations", headers=headers).json()["count"]
                priv_resp = client.post(
                    "/api/v1/chat/private/stream",
                    json={"history": [], "content": "PRIVATE_API_MARKER_111"},
                    headers=headers,
                )
                self.assertEqual(priv_resp.status_code, 200)
                self.assertIn("no-store", priv_resp.headers.get("cache-control", ""))
                self.assertIn("data: ", priv_resp.text)
                after = client.get("/api/v1/conversations", headers=headers).json()["count"]
                self.assertEqual(after, before)
        finally:
            for k, v in prev_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
