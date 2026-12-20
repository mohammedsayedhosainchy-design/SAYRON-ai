"""Unit tests for SAYRON Advanced Chat History Management & Chat Lock."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.db.database import Database
from app.db.migrations import (
    LATEST_SCHEMA_VERSION,
    MIGRATION_V1_SQL,
    MIGRATION_V2_SQL,
    _ensure_conversation_v4_columns,
    _ensure_provider_v3_columns,
)
from app.services.chat_lock_service import ChatLockAuthError, ChatLockService
from app.services.conversations_service import ConversationsService
from app.services.projects_service import ProjectsService


class TestChatHistoryManagement(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "sayron.db"
        self.db = Database(self.db_path, backups_dir=self.root / "backups")
        self.db.initialize()
        self.conv_svc = ConversationsService(self.db)
        self.proj_svc = ProjectsService(self.db)
        self.lock_svc = ChatLockService(self.db)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_v4_to_v5_migration_preserves_existing_conversations_and_timestamps(self) -> None:
        legacy_path = self.root / "legacy_v4.db"
        conn = sqlite3.connect(legacy_path)
        conn.row_factory = sqlite3.Row
        conn.executescript(MIGRATION_V1_SQL)
        conn.executescript(MIGRATION_V2_SQL)
        _ensure_provider_v3_columns(conn)
        _ensure_conversation_v4_columns(conn)
        conn.execute(
            "INSERT INTO schema_meta (key, value, updated_at) VALUES ('schema_version', '4', '2026-01-01T00:00:00Z')"
        )
        conn.execute(
            """
            INSERT INTO conversations (id, title, workspace_type, focus_category, created_at, updated_at)
            VALUES ('conv-v4-1', 'Legacy Focus', 'focus', 'coding', '2026-02-01T10:00:00Z', '2026-02-02T12:30:00Z')
            """
        )
        conn.commit()
        conn.close()

        upgraded = Database(legacy_path)
        upgraded.initialize()
        self.assertEqual(upgraded.health_check()["schema_version"], LATEST_SCHEMA_VERSION)
        self.assertGreaterEqual(LATEST_SCHEMA_VERSION, 5)

        conv = ConversationsService(upgraded).get_conversation("conv-v4-1")
        assert conv is not None
        self.assertEqual(conv["title"], "Legacy Focus")
        self.assertEqual(conv["workspace_type"], "focus")
        self.assertEqual(conv["focus_category"], "coding")
        self.assertEqual(conv["created_at"], "2026-02-01T10:00:00Z")
        self.assertEqual(conv["updated_at"], "2026-02-02T12:30:00Z")
        self.assertFalse(conv["is_pinned"])
        self.assertFalse(conv["is_archived"])
        self.assertFalse(conv["is_locked"])

    def test_pin_rename_project_archive_restore_and_persistence(self) -> None:
        c1 = self.conv_svc.create_conversation(title="First Chat")
        self.conv_svc.add_message(c1["id"], role="user", content="Alpha message body")
        c2 = self.conv_svc.create_conversation(title="Second Chat")
        self.conv_svc.add_message(c2["id"], role="user", content="Beta archive needle")

        c1_orig_updated = self.conv_svc.get_conversation(c1["id"])["updated_at"]
        c2_orig_updated = self.conv_svc.get_conversation(c2["id"])["updated_at"]

        # Pin first chat (older) so it sorts ahead of second chat while preserving updated_at.
        pinned = self.conv_svc.update_conversation(c1["id"], is_pinned=True)
        assert pinned is not None
        self.assertTrue(pinned["is_pinned"])
        self.assertIsNotNone(pinned["pinned_at"])
        self.assertEqual(pinned["updated_at"], c1_orig_updated)

        ordered = self.conv_svc.list_conversations()
        self.assertEqual([c["id"] for c in ordered], [c1["id"], c2["id"]])

        # Rename persists and keeps created_at & updated_at unchanged.
        renamed = self.conv_svc.update_conversation(c1["id"], title="Renamed First Chat")
        assert renamed is not None
        self.assertEqual(renamed["title"], "Renamed First Chat")
        self.assertEqual(renamed["created_at"], c1["created_at"])
        self.assertEqual(renamed["updated_at"], c1_orig_updated)

        # Assign to project, verify count, then remove from project (project preserved).
        proj = self.proj_svc.create_project("Agency Ops", "Internal workflows")
        assigned = self.conv_svc.update_conversation(c1["id"], project_id=proj["id"], update_project_id=True)
        assert assigned is not None
        self.assertEqual(assigned["project_id"], proj["id"])
        self.assertEqual(self.proj_svc.list_projects()[0]["conversation_count"], 1)

        removed = self.conv_svc.update_conversation(c1["id"], project_id=None, update_project_id=True)
        assert removed is not None
        self.assertIsNone(removed["project_id"])
        self.assertIsNotNone(self.proj_svc.get_project(proj["id"]))

        # Re-assign and test archive clears pin and preserves updated_at & searchability.
        archived = self.conv_svc.update_conversation(c1["id"], is_archived=True)
        assert archived is not None
        self.assertTrue(archived["is_archived"])
        self.assertFalse(archived["is_pinned"])
        self.assertEqual(archived["updated_at"], c1_orig_updated)

        # Archived conversation remains searchable by both title and message content.
        by_content = self.conv_svc.list_conversations(search="Alpha message")
        self.assertEqual([c["id"] for c in by_content], [c1["id"]])
        only_active = self.conv_svc.list_conversations(archived=False)
        self.assertEqual([c["id"] for c in only_active], [c2["id"]])

        # Simulate backend restart with a fresh Database & ConversationsService instance.
        restarted_db = Database(self.db_path)
        restarted_db.initialize()
        restarted_svc = ConversationsService(restarted_db)
        reloaded = restarted_svc.get_conversation(c1["id"])
        assert reloaded is not None
        self.assertEqual(reloaded["title"], "Renamed First Chat")
        self.assertTrue(reloaded["is_archived"])
        self.assertFalse(reloaded["is_pinned"])
        self.assertEqual(reloaded["updated_at"], c1_orig_updated)

        # Restore from archive preserves message history & timestamp.
        restored = restarted_svc.update_conversation(c1["id"], is_archived=False)
        assert restored is not None
        self.assertFalse(restored["is_archived"])
        self.assertIsNone(restored["archived_at"])
        self.assertEqual(restored["updated_at"], c1_orig_updated)
        self.assertEqual(len(restored["messages"]), 1)

        # Verify c2 untouched.
        c2_reloaded = restarted_svc.get_conversation(c2["id"])
        assert c2_reloaded is not None
        self.assertEqual(c2_reloaded["updated_at"], c2_orig_updated)

    def test_lock_scrypt_no_plaintext_redaction_and_search_safety(self) -> None:
        secret_passcode = "Sayron!Lock#2026"
        conv = self.conv_svc.create_conversation(title="Confidential Client Deal")
        self.conv_svc.add_message(conv["id"], role="user", content="SECRET_BODY_MARKER_777")

        # Configure passcode and lock conversation.
        self.lock_svc.setup_passcode(secret_passcode)
        self.assertTrue(self.lock_svc.is_passcode_configured())
        locked = self.conv_svc.set_locked(conv["id"], True)
        assert locked is not None
        self.assertTrue(locked["is_locked"])
        self.assertEqual(locked["messages"], [])

        # Confirm zero plaintext passcode anywhere in SQLite system_preferences or activity_logs.
        with self.db.connection() as conn:
            prefs_dump = json.dumps([dict(r) for r in conn.execute("SELECT * FROM system_preferences").fetchall()])
            logs_dump = json.dumps([dict(r) for r in conn.execute("SELECT * FROM activity_logs").fetchall()])
        self.assertNotIn(secret_passcode, prefs_dump)
        self.assertNotIn(secret_passcode, logs_dump)
        self.assertIn("scrypt", prefs_dump)

        # list_conversations(include_messages=True) omits locked message bodies.
        listed = self.conv_svc.list_conversations(include_messages=True)
        entry = next(c for c in listed if c["id"] == conv["id"])
        self.assertTrue(entry["is_locked"])
        self.assertEqual(entry["messages"], [])

        # Search by message body does NOT expose locked conversation; search by title still finds it.
        self.assertEqual(self.conv_svc.list_conversations(search="SECRET_BODY_MARKER_777"), [])
        by_title = self.conv_svc.list_conversations(search="Confidential Client")
        self.assertEqual([c["id"] for c in by_title], [conv["id"]])

        # Wrong passcode fails; correct passcode succeeds and issues ephemeral unlock token.
        with self.assertRaises(ChatLockAuthError):
            self.lock_svc.verify_passcode("wrong-passcode")
        self.lock_svc.verify_passcode(secret_passcode)
        token = self.lock_svc.issue_unlock_token(conv["id"])
        self.assertTrue(self.lock_svc.verify_unlock_token(conv["id"], token))
        self.assertFalse(self.lock_svc.verify_unlock_token("other-conv", token))

        # Re-lock invalidates token.
        self.lock_svc.revoke_conversation(conv["id"])
        self.assertFalse(self.lock_svc.verify_unlock_token(conv["id"], token))

        # Unlock permanently works after verifying passcode.
        unlocked = self.conv_svc.set_locked(conv["id"], False)
        assert unlocked is not None
        self.assertFalse(unlocked["is_locked"])
        self.assertEqual(len(unlocked["messages"]), 1)

        # Passcode change rejects wrong current passcode and rotates cleanly.
        with self.assertRaises(ChatLockAuthError):
            self.lock_svc.change_passcode("bad-current", "NewValidPass99!")
        self.lock_svc.change_passcode(secret_passcode, "NewValidPass99!")
        with self.assertRaises(ChatLockAuthError):
            self.lock_svc.verify_passcode(secret_passcode)
        self.lock_svc.verify_passcode("NewValidPass99!")

    def test_delete_conversation_preserves_unrelated_chats_and_projects(self) -> None:
        proj = self.proj_svc.create_project("Client Alpha", "Keep intact")
        target = self.conv_svc.create_conversation(title="Delete Me", project_id=proj["id"])
        self.conv_svc.add_message(target["id"], role="user", content="Gone after delete")
        keeper = self.conv_svc.create_conversation(title="Keep Me", project_id=proj["id"])
        self.conv_svc.add_message(keeper["id"], role="user", content="Still here")

        self.assertTrue(self.conv_svc.delete_conversation(target["id"]))
        self.assertIsNone(self.conv_svc.get_conversation(target["id"]))
        self.assertIsNotNone(self.conv_svc.get_conversation(keeper["id"]))
        self.assertEqual(len(self.conv_svc.get_conversation(keeper["id"])["messages"]), 1)
        self.assertIsNotNone(self.proj_svc.get_project(proj["id"]))


if __name__ == "__main__":
    unittest.main()
