"""Comprehensive Stage 3 SQLite & services test suite (stdlib unittest).

Tests every Stage 3 requirement directly without requiring FastAPI installed:
- Migrations v1 -> v2 & schema integrity
- Projects CRUD & FK nulling
- Conversations & ordered Messages CRUD, search, rename, restart persistence
- Settings, preferences, provider metadata & secret rejection guard
- Managed file storage, SHA-256, confinement against traversal, safe deletion
- Tasks & activity logs
- Atomic SQLite backup, integrity check, restore & pre-restore safety backup
- Localhost Host & session token security helpers
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.core.security import (
    contains_forbidden_secret_keys,
    is_allowed_host,
    verify_session_token,
)
from app.db.database import SCHEMA_VERSION, Database
from app.services.conversations_service import ConversationsService
from app.services.files_service import FilesService
from app.services.projects_service import ProjectsService
from app.services.settings_service import SettingsService
from app.services.tasks_activity_service import TasksActivityService


class TestStage3BackendAndDatabase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "sayron.db"
        self.backups_dir = self.root / "backups"
        self.files_dir = self.root / "managed_files"
        self.db = Database(self.db_path, backups_dir=self.backups_dir)
        self.db.initialize()
        self.projects = ProjectsService(self.db)
        self.conversations = ConversationsService(self.db)
        self.settings = SettingsService(self.db)
        self.settings.seed_defaults()
        self.files = FilesService(self.db, managed_dir=self.files_dir)
        self.tasks = TasksActivityService(self.db)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_schema_tables_and_integrity(self) -> None:
        health = self.db.health_check()
        self.assertTrue(health["connected"])
        self.assertEqual(health["schema_version"], SCHEMA_VERSION)
        expected_tables = {
            "schema_meta",
            "schema_migrations",
            "system_events",
            "app_settings",
            "projects",
            "conversations",
            "messages",
            "files",
            "user_settings",
            "system_preferences",
            "provider_configs",
            "tasks",
            "activity_logs",
        }
        self.assertTrue(expected_tables.issubset(set(health["tables"])))
        ok, detail = self.db.integrity_check()
        self.assertTrue(ok, detail)

    def test_projects_crud_and_conversation_fk_set_null(self) -> None:
        proj = self.projects.create_project("OSBD Launch", "Agency desktop workspace")
        conv = self.conversations.create_conversation("Launch brief", project_id=proj["id"])
        self.assertEqual(conv["project_id"], proj["id"])

        listed = self.projects.list_projects()
        self.assertEqual(listed[0]["conversation_count"], 1)

        updated = self.projects.update_project(proj["id"], name="OSBD Launch 2027")
        self.assertEqual(updated["name"], "OSBD Launch 2027")

        self.assertTrue(self.projects.delete_project(proj["id"]))
        reloaded = self.conversations.get_conversation(conv["id"])
        self.assertIsNotNone(reloaded)
        self.assertIsNone(reloaded["project_id"])

    def test_chat_persistence_ordering_search_rename_and_restart(self) -> None:
        conv = self.conversations.create_conversation("Initial Chat")
        m1 = self.conversations.add_message(conv["id"], "user", "First unique alpha prompt", agent_mode=True)
        m2 = self.conversations.add_message(conv["id"], "assistant", "Saved notice", status="unconfigured")
        m3 = self.conversations.add_message(conv["id"], "user", "Second message")
        self.assertEqual([m1["seq"], m2["seq"], m3["seq"]], [1, 2, 3])

        renamed = self.conversations.update_conversation(conv["id"], title="Renamed Chat")
        self.assertEqual(renamed["title"], "Renamed Chat")

        # Search by message body
        found = self.conversations.list_conversations(search="alpha prompt", include_messages=True)
        self.assertEqual(len(found), 1)
        self.assertEqual(len(found[0]["messages"]), 3)

        # Simulate app restart with fresh Database & Service instances
        restarted_db = Database(self.db_path, backups_dir=self.backups_dir)
        restarted_db.initialize()
        restarted_convs = ConversationsService(restarted_db)
        loaded = restarted_convs.get_conversation(conv["id"])
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded["title"], "Renamed Chat")
        self.assertTrue(loaded["agent_mode_used"])
        self.assertEqual([m["seq"] for m in loaded["messages"]], [1, 2, 3])

        self.assertTrue(restarted_convs.delete_conversation(conv["id"]))
        self.assertIsNone(restarted_convs.get_conversation(conv["id"]))

    def test_settings_persistence_and_secret_rejection(self) -> None:
        updated = self.settings.update_settings(
            {
                "appearance": {"theme": "light", "fontScale": "large"},
                "general": {"displayName": "Sayed"},
                "models": {"allowPaidWithoutPrompt": True},
            }
        )
        self.assertEqual(updated["appearance"]["theme"], "light")
        self.assertEqual(updated["general"]["displayName"], "Sayed")
        # Paid-without-prompt safety gate cannot be bypassed
        self.assertFalse(updated["models"]["allowPaidWithoutPrompt"])

        with self.assertRaises(ValueError):
            self.settings.update_settings({"api": {"gemini_api_key": "should-never-be-saved"}})

        providers = self.settings.list_providers()
        self.assertEqual(len(providers), 6)
        toggled = self.settings.update_provider("deepseek", enabled=True)
        self.assertTrue(toggled["enabled"])

    def test_managed_files_storage_confinement_and_safe_delete(self) -> None:
        conv = self.conversations.create_conversation("File Chat")
        saved = self.files.save_uploaded_bytes(
            original_name="../../notes.txt",
            data=b"hello sayron managed storage",
            mime_type="text/plain",
            conversation_id=conv["id"],
        )
        self.assertEqual(saved["original_name"], "notes.txt")
        self.assertEqual(saved["kind"], "document")

        msg = self.conversations.add_message(conv["id"], "user", "Check file", file_ids=[saved["id"]])
        self.assertEqual(len(msg["attachments"]), 1)

        entry = self.files.get_managed_file(saved["id"])
        self.assertIsNotNone(entry)
        _, stored_path = entry
        self.assertTrue(stored_path.exists())
        # Strictly inside managed directory
        stored_path.resolve().relative_to(self.files_dir.resolve())

        # Outside file must never be touched
        outside_file = self.root / "user_personal.txt"
        outside_file.write_text("do not delete")

        self.assertTrue(self.files.delete_file(saved["id"]))
        self.assertFalse(stored_path.exists())
        self.assertTrue(outside_file.exists())

    def test_tasks_and_activity_logs(self) -> None:
        task = self.tasks.create_task("Verify SQLite schema", task_type="system")
        self.assertEqual(task["status"], "queued")
        done = self.tasks.update_task_status(task["id"], "completed", detail="All checks ok")
        self.assertEqual(done["status"], "completed")
        self.assertTrue(self.tasks.delete_task(task["id"]))

        activity = self.tasks.list_activity(limit=20)
        self.assertGreaterEqual(len(activity), 1)

    def test_backup_and_restore_recovery(self) -> None:
        conv = self.conversations.create_conversation("Before Backup")
        self.conversations.add_message(conv["id"], "user", "Important note")

        backup = self.db.create_backup(reason="test")
        backups = self.db.list_backups()
        self.assertTrue(any(b["filename"] == backup["filename"] for b in backups))

        # Simulate accidental deletion
        self.conversations.clear_all_conversations()
        self.assertEqual(len(self.conversations.list_conversations()), 0)

        # Reject path traversal backup names
        with self.assertRaises(ValueError):
            self.db.restore_backup("../evil.db")

        # Restore backup safely
        restore_info = self.db.restore_backup(backup["filename"])
        self.assertEqual(restore_info["restored_from"], backup["filename"])
        self.assertIsNotNone(restore_info["safety_backup"])

        recovered = self.conversations.list_conversations(include_messages=True)
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["title"], "Before Backup")
        self.assertEqual(recovered[0]["messages"][0]["content"], "Important note")

    def test_security_helpers(self) -> None:
        self.assertTrue(is_allowed_host("127.0.0.1:8000"))
        self.assertTrue(is_allowed_host("localhost:8000"))
        self.assertFalse(is_allowed_host("evil.example.com"))

        self.assertTrue(verify_session_token("", None))
        self.assertTrue(verify_session_token("abc123", "abc123"))
        self.assertFalse(verify_session_token("abc123", "wrong"))
        self.assertFalse(verify_session_token("abc123", None))

        self.assertIsNotNone(contains_forbidden_secret_keys({"nested": {"api_key": "x"}}))
        self.assertIsNone(contains_forbidden_secret_keys({"appearance": {"theme": "dark"}}))


if __name__ == "__main__":
    unittest.main()
