"""Unit tests for SAYRON's Stage 1 SQLite database foundation.

Uses only Python standard library modules so tests can run cleanly on any machine
before or after installing FastAPI dependencies.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.db.database import SCHEMA_VERSION, Database


class TestDatabaseFoundation(unittest.TestCase):
    def test_initialize_health_and_events_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_file = Path(tmp_dir) / "test_sayron.db"
            db = Database(db_file)
            db.initialize()

            event_id = db.record_event("unit_test", "Foundation database check passed.")
            self.assertGreater(event_id, 0)

            events = db.get_recent_events(limit=5)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["event_type"], "unit_test")
            self.assertEqual(events[0]["message"], "Foundation database check passed.")

            health = db.health_check()
            self.assertTrue(health["connected"])
            self.assertEqual(health["engine"], "sqlite")
            self.assertEqual(health["schema_version"], SCHEMA_VERSION)
            self.assertEqual(health["event_count"], 1)
            self.assertIn("system_events", health["tables"])
            self.assertIn("schema_meta", health["tables"])
            self.assertIn("app_settings", health["tables"])

    def test_reinitialize_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_file = Path(tmp_dir) / "idempotent.db"
            db = Database(db_file)
            db.initialize()
            db.record_event("startup", "first")
            db.initialize()

            health = db.health_check()
            self.assertTrue(health["connected"])
            self.assertEqual(health["event_count"], 1)


if __name__ == "__main__":
    unittest.main()
