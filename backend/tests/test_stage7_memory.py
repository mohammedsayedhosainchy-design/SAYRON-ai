"""Stage 7 Advanced Memory & Context Management verification tests."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.core.credentials import EnvCredentialStore
from app.db.database import Database
from app.db.migrations import (
    LATEST_SCHEMA_VERSION,
    MIGRATION_V1_SQL,
    MIGRATION_V2_SQL,
    _ensure_conversation_v4_columns,
    _ensure_conversation_v5_columns,
    _ensure_provider_v3_columns,
)
from app.modules.computer_operator.engine import ComputerOperatorEngine
from app.modules.core_brain.identity import build_system_instruction
from app.modules.core_brain.orchestrator import CoreAIBrain
from app.modules.core_brain.providers.base import AIProvider
from app.modules.core_brain.providers.registry import ProviderRegistry
from app.modules.core_brain.types import AIRequest, AIResponse, ProviderCapabilities, StreamChunk
from app.modules.memory_knowledge import (
    MemoryConflictError,
    MemoryKnowledgeService,
    MemorySecretBlockedError,
    MemoryValidationError,
)
from app.modules.voice_assistant.service import VoiceAssistantService
from app.services.conversations_service import ConversationsService
from app.services.projects_service import ProjectsService
from app.services.settings_service import SettingsService


class _CapturingFakeProvider(AIProvider):
    """Minimal mock AI provider that records received system instructions."""

    provider_id = "gemini"
    display_name = "Fake Gemini"
    tier = "free-tier"
    is_paid = False
    default_model = "fake-gemini"

    def __init__(self) -> None:
        self.captured_requests: list[AIRequest] = []
        self.capabilities = ProviderCapabilities(
            streaming=True,
            system_instruction=True,
            max_context_tokens=16000,
            supports_local_offline=False,
        )

    def is_configured(self) -> bool:
        return True

    def generate(self, request: AIRequest, *, cancel_event=None) -> AIResponse:
        self.captured_requests.append(request)
        return AIResponse(
            text="Mock reply from SAYRON.",
            provider_id=self.provider_id,
            model=self.default_model,
        )

    def stream_generate(self, request: AIRequest, *, cancel_event=None):
        self.captured_requests.append(request)
        yield StreamChunk(kind="delta", text="Mock reply from SAYRON.", model=self.default_model)
        yield StreamChunk(kind="done", model=self.default_model)


class TestStage7Memory(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "sayron.db"
        self.backups_dir = self.root / "backups"
        self.db = Database(self.db_path, backups_dir=self.backups_dir)
        self.db.initialize()
        self.creds = EnvCredentialStore()
        self.settings_svc = SettingsService(self.db, credential_store=self.creds)
        self.settings_svc.seed_defaults()
        self.projects_svc = ProjectsService(self.db)
        self.conversations_svc = ConversationsService(self.db)
        self.memory = MemoryKnowledgeService(
            db=self.db,
            settings_svc=self.settings_svc,
            conversations=self.conversations_svc,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _activity_count(self, prefix: str = "memory_") -> int:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM activity_logs WHERE event_type LIKE ?",
                (f"{prefix}%",),
            ).fetchone()
        return int(row[0])

    # 1. CRUD + revision history + clear all
    def test_memory_crud_history_and_clear(self) -> None:
        created = self.memory.create_memory(
            content="Owner prefers concise technical summaries.",
            scope="preference",
            category="preference",
            memory_key="response_style",
        )
        self.assertEqual(created["status"], "active")
        fetched = self.memory.get_memory(created["id"])
        self.assertEqual(fetched["content"], created["content"])

        updated = self.memory.update_memory(
            created["id"],
            content="Owner prefers concise Bengali and English technical summaries.",
            change_reason="user_edit",
        )
        self.assertIn("Bengali", updated["content"])

        history = self.memory.get_memory_history(created["id"])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["previous_content"], created["content"])
        self.assertEqual(history[0]["new_content"], updated["content"])
        self.assertEqual(history[0]["change_reason"], "user_edit")

        second = self.memory.create_memory(
            content="Agency name is OSBD Digital Agency.",
            scope="global",
            category="fact",
            memory_key="agency_name",
        )
        self.assertTrue(self.memory.delete_memory(second["id"]))
        self.assertEqual(len(self.memory.list_memories()), 1)

        cleared = self.memory.clear_memories()
        self.assertEqual(cleared, 1)
        self.assertEqual(len(self.memory.list_memories()), 0)

    # 2. Hybrid keyword + semantic search ranking & keyword fallback (English + Bengali)
    def test_search_ranking_and_keyword_fallback_multilingual(self) -> None:
        self.memory.create_memory(
            content="We use FastAPI and SQLite with WAL mode for desktop persistence.",
            scope="global",
            category="architecture",
            memory_key="db_arch",
        )
        self.memory.create_memory(
            content="Preferred language is বাংলা for everyday explanations.",
            scope="preference",
            category="preference",
            memory_key="preferred_language",
        )
        self.memory.create_memory(
            content="Friday team standup starts at 10am.",
            scope="global",
            category="fact",
            memory_key="standup_time",
        )

        # Hybrid search ranks FastAPI/SQLite architecture highest.
        hybrid = self.memory.search_memories("sqlite desktop persistence", semantic_enabled=True)
        self.assertGreaterEqual(len(hybrid), 1)
        self.assertIn("SQLite", hybrid[0]["content"])
        self.assertGreater(hybrid[0]["score"], 0.0)
        self.assertIn(hybrid[0]["match_mode"], {"hybrid", "semantic"})

        # Keyword fallback mode works cleanly with Bengali query too.
        fallback = self.memory.search_memories("বাংলা", semantic_enabled=False)
        self.assertEqual(len(fallback), 1)
        self.assertEqual(fallback[0]["match_mode"], "keyword_fallback")
        self.assertIn("বাংলা", fallback[0]["content"])

    # 3. Strict Project isolation
    def test_project_memory_strict_isolation(self) -> None:
        proj_a = self.projects_svc.create_project(name="Alpha Website", description="Client A")
        proj_b = self.projects_svc.create_project(name="Beta App", description="Client B")

        self.memory.create_memory(
            content="Alpha uses Next.js static export for client landing pages.",
            scope="project",
            category="architecture",
            project_id=proj_a["id"],
            memory_key="alpha_stack",
        )
        self.memory.create_memory(
            content="Beta uses Flutter mobile app targeting Android first.",
            scope="project",
            category="architecture",
            project_id=proj_b["id"],
            memory_key="beta_stack",
        )

        res_a = self.memory.search_memories("stack architecture", project_id=proj_a["id"])
        contents_a = " ".join(r["content"] for r in res_a)
        self.assertIn("Alpha", contents_a)
        self.assertNotIn("Beta", contents_a)

        res_global = self.memory.search_memories("Alpha Beta architecture", project_id=None)
        contents_global = " ".join(r["content"] for r in res_global)
        self.assertNotIn("Alpha", contents_global)
        self.assertNotIn("Beta", contents_global)

        # Clear scoped to Project A leaves Project B untouched.
        deleted = self.memory.clear_memories(project_id=proj_a["id"])
        self.assertEqual(deleted, 1)
        remaining_b = self.memory.list_memories(project_id=proj_b["id"])
        self.assertEqual(len(remaining_b), 1)

    # 4. Context compression & conversation continuity
    def test_conversation_compression_and_fresh_start_isolation(self) -> None:
        conv = self.conversations_svc.create_conversation(title="Architecture Plan")
        self.conversations_svc.add_message(
            conv["id"],
            role="user",
            content="Always keep API keys strictly in Windows CredentialStore. We decided to use SQLite WAL mode.",
        )
        self.conversations_svc.add_message(
            conv["id"],
            role="assistant",
            content="Agreed. Pending task: add automated backup restore verification on Windows 10.",
        )

        summary = self.memory.compress_conversation(conv["id"])
        self.assertEqual(summary["message_count"], 2)
        self.assertTrue(len(summary["key_decisions"]) >= 1 or "SQLite" in summary["summary"])
        self.assertTrue(len(summary["unresolved_tasks"]) >= 1 or "backup" in summary["summary"].lower())

        # Ongoing chat includes continuity summary.
        ctx_ongoing = self.memory.retrieve_context(
            "What is our next step?",
            conversation_id=conv["id"],
            fresh_start=False,
        )
        self.assertIn("Conversation continuity summary", ctx_ongoing)

        # Fresh Start NEVER injects prior conversation summary.
        ctx_fresh = self.memory.retrieve_context(
            "Hello fresh topic",
            conversation_id=conv["id"],
            fresh_start=True,
        )
        self.assertNotIn("Conversation continuity summary", ctx_fresh)

    # 5. Conflict detection & confirmed replacement preserving history
    def test_conflict_detection_and_confirmed_replace(self) -> None:
        original = self.memory.create_memory(
            content="Use dark Emerald Green theme by default.",
            scope="preference",
            category="preference",
            memory_key="ui_theme",
        )
        with self.assertRaises(MemoryConflictError) as ctx:
            self.memory.create_memory(
                content="Use light soft-white Emerald Green theme by default.",
                scope="preference",
                category="preference",
                memory_key="ui_theme",
            )
        self.assertEqual(ctx.exception.conflicting_memory["id"], original["id"])
        self.assertEqual(ctx.exception.http_status, 409)

        replaced = self.memory.create_memory(
            content="Use light soft-white Emerald Green theme by default.",
            scope="preference",
            category="preference",
            memory_key="ui_theme",
            confirm_replace=True,
            replace_conflicting_id=original["id"],
        )
        self.assertEqual(replaced["id"], original["id"])
        self.assertIn("light soft-white", replaced["content"])

        hist = self.memory.get_memory_history(original["id"])
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["change_reason"], "conflict_replaced")

    # 6. Auto-suggest ignores small talk & secrets, requires explicit approval
    def test_auto_suggest_and_approval_flow(self) -> None:
        self.assertEqual(self.memory.suggest_from_message("hi"), [])
        self.assertEqual(self.memory.suggest_from_message("ধন্যবাদ"), [])
        self.assertEqual(
            self.memory.suggest_from_message("Remember that my api_key = AIzaSyDummySecretValue1234567890"),
            [],
        )

        pending = self.memory.suggest_from_message(
            "I prefer concise Bengali explanations for Python code.",
            persist_pending=True,
        )
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["status"], "pending_approval")

        # Pending suggestions are NOT injected into context until approved.
        ctx_before = self.memory.retrieve_context("Bengali explanations Python")
        self.assertNotIn("concise Bengali", ctx_before)

        approved = self.memory.approve_suggestion(pending[0]["id"])
        self.assertEqual(approved["status"], "active")
        ctx_after = self.memory.retrieve_context("Bengali explanations Python")
        self.assertIn("concise Bengali", ctx_after)

    # 7. Secret & credential blocking
    def test_secret_and_credential_blocking(self) -> None:
        secrets = [
            "My Gemini key is AIzaSyABCDEF1234567890123456789012345",
            "OpenAI token sk-proj-1234567890abcdefghijklmnop",
            "password = MySuperSecretPassword!",
            "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxIn0.abc",
            "Groq key gsk_1234567890abcdefghijklmnop",
        ]
        for s in secrets:
            with self.assertRaises(MemorySecretBlockedError):
                self.memory.create_memory(content=s, scope="global", category="fact")

    # 8. Focus Mode isolation
    def test_focus_mode_isolation(self) -> None:
        self.memory.create_memory(
            content="Coding focus uses pytest and strict typing.",
            scope="focus",
            category="instruction",
            focus_category="coding",
            memory_key="coding_rule",
        )
        self.memory.create_memory(
            content="Writing focus prefers warm editorial storytelling.",
            scope="focus",
            category="instruction",
            focus_category="writing",
            memory_key="writing_rule",
        )

        coding_ctx = self.memory.retrieve_context("focus rule", focus_category="coding")
        self.assertIn("pytest", coding_ctx)
        self.assertNotIn("editorial storytelling", coding_ctx)

        writing_ctx = self.memory.retrieve_context("focus rule", focus_category="writing")
        self.assertIn("editorial storytelling", writing_ctx)
        self.assertNotIn("pytest", writing_ctx)

    # 9. Privacy Session isolation (no write, no read by default, explicit opt-in read only)
    def test_privacy_session_isolation(self) -> None:
        self.memory.create_memory(
            content="Owner works at OSBD Digital Agency.",
            scope="global",
            category="fact",
            memory_key="org",
        )
        logs_before = self._activity_count()

        with self.assertRaises(MemoryValidationError):
            self.memory.create_memory(
                content="Secret private session note",
                scope="global",
                category="fact",
                privacy_session=True,
            )

        conv = self.conversations_svc.create_conversation(title="Temp")
        with self.assertRaises(MemoryValidationError):
            self.memory.compress_conversation(conv["id"], privacy_session=True)

        self.assertEqual(
            self.memory.suggest_from_message(
                "Please remember I am researching a private project.",
                privacy_session=True,
                persist_pending=True,
            ),
            [],
        )

        # Default: allowInPrivacySession is False -> ZERO memory retrieved.
        ctx_default = self.memory.retrieve_context("OSBD Digital Agency", privacy_session=True)
        self.assertEqual(ctx_default, "")
        self.assertIsNone(self.memory.get_preferred_language(privacy_session=True))
        self.assertEqual(self._activity_count(), logs_before)

        # Explicit opt-in allows read-only context retrieval (still cannot save).
        self.settings_svc.update_settings({"memory": {"allowInPrivacySession": True}})
        ctx_opt_in = self.memory.retrieve_context("OSBD Digital Agency", privacy_session=True)
        self.assertIn("OSBD Digital Agency", ctx_opt_in)
        self.assertEqual(self._activity_count(), logs_before)

    # 10. Real SQLite v5 -> v6 migration preserves existing data and creates backup
    def test_v5_to_v6_migration_preserves_existing_data_and_backs_up(self) -> None:
        legacy_path = self.root / "legacy_v5.db"
        legacy_backups = self.root / "legacy_backups"
        conn = sqlite3.connect(legacy_path)
        conn.row_factory = sqlite3.Row
        conn.executescript(MIGRATION_V1_SQL)
        conn.executescript(MIGRATION_V2_SQL)
        _ensure_provider_v3_columns(conn)
        _ensure_conversation_v4_columns(conn)
        _ensure_conversation_v5_columns(conn)
        conn.execute(
            "INSERT INTO schema_meta (key, value, updated_at) VALUES ('schema_version', '5', '2026-01-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO projects (id, name, description, created_at, updated_at) VALUES ('p1', 'Keep Me', 'Existing', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO conversations (id, title, project_id, created_at, updated_at) VALUES ('c1', 'Saved Chat', 'p1', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO messages (id, conversation_id, seq, role, content, created_at) VALUES ('m1', 'c1', 1, 'user', 'Hello legacy', '2026-01-01T00:00:00Z')"
        )
        conn.commit()
        conn.close()

        upgraded = Database(legacy_path, backups_dir=legacy_backups)
        upgraded.initialize()
        health = upgraded.health_check()
        self.assertEqual(health["schema_version"], LATEST_SCHEMA_VERSION)
        self.assertIn("memories", health["tables"])
        self.assertIn("memory_history", health["tables"])
        self.assertIn("conversation_summaries", health["tables"])

        # Pre-existing project/conversation/message survived intact.
        conv = ConversationsService(upgraded).get_conversation("c1")
        assert conv is not None
        self.assertEqual(conv["title"], "Saved Chat")
        self.assertEqual(conv["messages"][0]["content"], "Hello legacy")

        # Pre-migration backup was created.
        backups = upgraded.list_backups()
        self.assertTrue(any(f"pre-v{LATEST_SCHEMA_VERSION}" in b["filename"] for b in backups))

    # 11. Integration check with CoreAIBrain, ComputerOperatorEngine, and VoiceAssistantService
    def test_integrations_brain_computer_and_voice(self) -> None:
        self.memory.create_memory(
            content="Preferred language is বাংলা for voice and chat.",
            scope="preference",
            category="preference",
            memory_key="preferred_language",
        )
        fake_provider = _CapturingFakeProvider()
        registry = ProviderRegistry({"gemini": fake_provider})
        brain = CoreAIBrain(
            db=self.db,
            conversations=self.conversations_svc,
            settings_svc=self.settings_svc,
            registry=registry,
            credential_store=self.creds,
            probe_local_providers=False,
            memory_service=self.memory,
        )
        brain.run_turn(conversation_id=None, content="Tell me my preferred language")
        self.assertEqual(len(fake_provider.captured_requests), 1)
        sys_prompt = fake_provider.captured_requests[0].system_instruction
        self.assertIn("বাংলা", sys_prompt)
        self.assertIn("Stage 7 Advanced Memory", build_system_instruction())

        # Privacy turn does NOT include memory when allowInPrivacySession is False.
        private_events = list(
            brain.stream_private_turn(
                history=[],
                content="Tell me my preferred language",
            )
        )
        self.assertTrue(any(e.get("type") == "done" for e in private_events))
        self.assertNotIn("Relevant saved memories", fake_provider.captured_requests[-1].system_instruction)

        # Computer Operator reads memory context only when allowed.
        operator = ComputerOperatorEngine(brain=brain, db=self.db, memory_service=self.memory)
        self.assertIn("বাংলা", operator.get_memory_context("preferred language", privacy_session=False))
        self.assertEqual(operator.get_memory_context("preferred language", privacy_session=True), "")

        # Voice Assistant resolves preferred language from memory (Bengali) on non-private turn.
        voice = VoiceAssistantService(
            brain=brain,
            computer_operator=operator,
            db=self.db,
            memory_service=self.memory,
        )
        voice_res = voice.process_voice_turn(
            "Tell me my preferred language",
            language="auto",
            privacy_session=False,
        )
        self.assertEqual(voice_res["language"], "bn-BD")


if __name__ == "__main__":
    unittest.main()
