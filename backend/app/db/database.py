"""SQLite database connection, migrations, backup, and safe recovery manager.

Uses Python's built-in sqlite3 module so Windows setup requires no C++ compiler
or external database service. All queries are strictly parameterized.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.db.migrations import LATEST_SCHEMA_VERSION, run_migrations, utc_now_iso

logger = logging.getLogger("sayron.db")

SCHEMA_VERSION = LATEST_SCHEMA_VERSION
BACKUP_NAME_RE = re.compile(r"^sayron-backup-[0-9A-Za-z_-]+\.db$")
MAX_AUTOMATIC_BACKUPS = 10


class Database:
    """Thread-safe local SQLite manager with migrations, WAL mode, and atomic backups."""

    def __init__(self, db_path: Path, backups_dir: Path | None = None) -> None:
        self.db_path = Path(db_path).resolve()
        self.backups_dir = (
            Path(backups_dir).resolve()
            if backups_dir is not None
            else (self.db_path.parent / "backups").resolve()
        )

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a managed SQLite connection that commits on success or rolls back on error."""
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        """Create required directories, run pending migrations, and ensure automatic daily backup."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)

        existed_before = self.db_path.exists() and self.db_path.stat().st_size > 0
        if existed_before:
            self.create_auto_daily_backup()
            try:
                from app.db.migrations import get_current_schema_version

                with self.connection() as check_conn:
                    current_ver = get_current_schema_version(check_conn)
                if 0 < current_ver < LATEST_SCHEMA_VERSION:
                    self.create_backup(reason=f"pre-v{LATEST_SCHEMA_VERSION}")
            except Exception as exc:
                logger.warning("Could not create pre-migration backup: %s", exc)

        with self.connection() as conn:
            applied_version = run_migrations(conn)

        logger.info(
            "SQLite database ready at %s (schema v%d)",
            self.db_path,
            applied_version,
        )

    def integrity_check(self) -> tuple[bool, str]:
        """Run SQLite PRAGMA integrity_check safely."""
        try:
            with self.connection() as conn:
                row = conn.execute("PRAGMA integrity_check;").fetchone()
                result = str(row[0]) if row else "unknown"
                return result == "ok", result
        except Exception as exc:
            logger.exception("SQLite integrity check failed: %s", exc)
            return False, str(exc)

    def create_backup(self, reason: str = "manual") -> dict[str, Any]:
        """Create a consistent atomic SQLite backup inside backups_dir."""
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        safe_reason = re.sub(r"[^a-zA-Z0-9_-]", "", reason)[:20] or "manual"
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        filename = f"sayron-backup-{timestamp}-{safe_reason}.db"
        target_path = (self.backups_dir / filename).resolve()

        if not self._is_inside_backups_dir(target_path):
            raise ValueError("Resolved backup path is outside the managed backups directory.")

        # Ensure unique filename if two backups run in the same second.
        counter = 1
        while target_path.exists():
            filename = f"sayron-backup-{timestamp}-{safe_reason}-{counter}.db"
            target_path = (self.backups_dir / filename).resolve()
            counter += 1

        src = self._connect()
        dst = sqlite3.connect(str(target_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        self._prune_old_backups(max_keep=MAX_AUTOMATIC_BACKUPS)
        stat = target_path.stat()
        logger.info("Created SQLite backup %s (%d bytes)", filename, stat.st_size)
        return {
            "filename": filename,
            "size_bytes": stat.st_size,
            "created_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            "reason": safe_reason,
        }

    def create_auto_daily_backup(self) -> dict[str, Any] | None:
        """Create one automatic startup backup per UTC day if database already exists."""
        today = datetime.now(timezone.utc).strftime("%Y%m%d")
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        existing = [
            p for p in self.backups_dir.glob(f"sayron-backup-{today}*-auto.db")
            if p.is_file()
        ]
        if existing:
            return None
        try:
            return self.create_backup(reason="auto")
        except Exception as exc:
            logger.warning("Automatic daily backup skipped due to error: %s", exc)
            return None

    def list_backups(self) -> list[dict[str, Any]]:
        """List valid backup files inside the managed backups directory."""
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        items: list[dict[str, Any]] = []
        for path in sorted(self.backups_dir.iterdir(), key=lambda p: p.name, reverse=True):
            if not path.is_file() or not BACKUP_NAME_RE.match(path.name):
                continue
            stat = path.stat()
            items.append(
                {
                    "filename": path.name,
                    "size_bytes": stat.st_size,
                    "created_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                }
            )
        return items

    def restore_backup(self, filename: str) -> dict[str, Any]:
        """Validate integrity of a managed backup, snapshot current DB, and restore atomically."""
        if not BACKUP_NAME_RE.match(filename):
            raise ValueError("Invalid backup filename.")

        backup_path = (self.backups_dir / filename).resolve()
        if not self._is_inside_backups_dir(backup_path) or not backup_path.is_file():
            raise FileNotFoundError(f"Backup not found: {filename}")

        # Verify backup integrity before overwriting the live database.
        check_conn = sqlite3.connect(str(backup_path))
        try:
            row = check_conn.execute("PRAGMA integrity_check;").fetchone()
            if not row or str(row[0]) != "ok":
                raise ValueError("Selected backup failed SQLite integrity verification.")
        finally:
            check_conn.close()

        safety_backup = None
        if self.db_path.exists() and self.db_path.stat().st_size > 0:
            safety_backup = self.create_backup(reason="pre_restore")

        src = sqlite3.connect(str(backup_path))
        dst = self._connect()
        try:
            src.backup(dst)
            dst.commit()
            run_migrations(dst)
            dst.commit()
        finally:
            dst.close()
            src.close()

        logger.warning("Restored SQLite database from backup %s", filename)
        return {
            "restored_from": filename,
            "safety_backup": safety_backup["filename"] if safety_backup else None,
            "restored_at": utc_now_iso(),
        }

    def _is_inside_backups_dir(self, candidate: Path) -> bool:
        try:
            candidate.resolve().relative_to(self.backups_dir.resolve())
            return True
        except ValueError:
            return False

    def _prune_old_backups(self, max_keep: int = MAX_AUTOMATIC_BACKUPS) -> None:
        auto_files = sorted(
            (p for p in self.backups_dir.glob("sayron-backup-*.db") if p.is_file() and "-auto" in p.name),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for obsolete in auto_files[max_keep:]:
            try:
                obsolete.unlink()
            except OSError:
                pass

    def record_event(self, event_type: str, message: str, severity: str = "info") -> int:
        """Persist a local lifecycle event (preserves Stage 1 system_events table)."""
        safe_severity = severity if severity in {"debug", "info", "warning", "error"} else "info"
        with self.connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO system_events (event_type, severity, message, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (event_type, safe_severity, message, utc_now_iso()),
            )
            return int(cursor.lastrowid or 0)

    def get_recent_events(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return the latest recorded Stage 1 system events."""
        safe_limit = max(1, min(limit, 100))
        with self.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, event_type, severity, message, created_at
                FROM system_events
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def log_activity(
        self,
        event_type: str,
        message: str,
        entity_type: str | None = None,
        entity_id: str | None = None,
        severity: str = "info",
    ) -> int:
        """Record a structured Stage 3 user/system activity log entry."""
        safe_severity = severity if severity in {"debug", "info", "warning", "error"} else "info"
        with self.connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO activity_logs (event_type, entity_type, entity_id, severity, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (event_type, entity_type, entity_id, safe_severity, message, utc_now_iso()),
            )
            return int(cursor.lastrowid or 0)

    def health_check(self) -> dict[str, Any]:
        """Verify live read access to SQLite and return honest diagnostic details."""
        try:
            with self.connection() as conn:
                conn.execute("SELECT 1;").fetchone()
                version_row = conn.execute(
                    "SELECT value FROM schema_meta WHERE key = ?",
                    ("schema_version",),
                ).fetchone()
                event_count_row = conn.execute(
                    "SELECT COUNT(*) AS count FROM system_events;"
                ).fetchone()
                tables = [
                    row["name"]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
                    ).fetchall()
                ]
                counts: dict[str, int] = {}
                for table in ("conversations", "messages", "projects", "files", "tasks", "activity_logs", "agent_tasks", "browser_tasks", "file_intelligence_records", "media_jobs", "workflows", "workflow_runs"):
                    if table in tables:
                        counts[table] = int(
                            conn.execute(f"SELECT COUNT(*) AS c FROM {table};").fetchone()["c"]
                        )
                return {
                    "connected": True,
                    "engine": "sqlite",
                    "sqlite_version": sqlite3.sqlite_version,
                    "schema_version": int(version_row["value"]) if version_row else None,
                    "path": str(self.db_path),
                    "backups_dir": str(self.backups_dir),
                    "tables": tables,
                    "table_counts": counts,
                    "event_count": int(event_count_row["count"]) if event_count_row else 0,
                }
        except Exception as exc:
            logger.exception("Database health check failed: %s", exc)
            return {
                "connected": False,
                "engine": "sqlite",
                "sqlite_version": sqlite3.sqlite_version,
                "schema_version": None,
                "path": str(self.db_path),
                "backups_dir": str(self.backups_dir),
                "tables": [],
                "table_counts": {},
                "event_count": 0,
                "error": str(exc),
            }
