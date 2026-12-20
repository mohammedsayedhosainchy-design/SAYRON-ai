"""Stage 8 Computer Operator Engine unit tests (pure stdlib unittest).

MOCKED vs REAL WINDOWS BOUNDARY:
- Most tests below use in-memory mocked ComputerPlatformAdapter, BrowserAutomationAdapter,
  and stub AIProvider implementations so all security, permission, validation, Emergency Stop,
  task verification, and Privacy Session invariants can run deterministically on Linux CI.
- TestRealWindowsAdapterHonesty explicitly exercises the REAL WindowsPlatformAdapter on the
  current host to verify it never fakes capabilities or actions when running off Windows.
- Real Win32 window switching, Start Menu discovery, mss screen capture, pyautogui cursor/key
  events, and Playwright Chrome/Edge automation MUST be verified on Windows 10/11 hardware.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from app.db.database import Database
from app.modules.computer_operator import (
    ActionType,
    AppInfo,
    BrowserAutomationAdapter,
    ComputerOperatorEngine,
    ComputerPlatformAdapter,
    ConfirmationRequiredError,
    ControlledFileManager,
    EmergencyStopActiveError,
    OperatorCapabilities,
    PermissionDeniedError,
    PermissionKey,
    ScreenSize,
    ScreenSnapshot,
    UnsupportedPlatformError,
    ValidationError,
    VisionModelUnavailableError,
    WindowInfo,
    WindowsPlatformAdapter,
    validate_browser_url,
    validate_download_url,
)
from app.modules.core_brain.providers.base import AIProvider
from app.modules.core_brain.providers.registry import ProviderRegistry
from app.modules.core_brain.types import (
    AIRequest,
    AIResponse,
    ProviderCapabilities,
    StreamChunk,
)
from app.modules.model_router.router import IntelligentModelRouter


class MockPlatformAdapter(ComputerPlatformAdapter):
    def __init__(self) -> None:
        self.screen_size = ScreenSize(1920, 1080)
        self.apps = [
            AppInfo(app_id="notepad", name="Notepad", executable_path="C:\\Windows\\notepad.exe", source="start_menu"),
            AppInfo(app_id="calc", name="Calculator", executable_path="C:\\Windows\\calc.exe", source="start_menu"),
        ]
        self.windows = [
            WindowInfo(
                window_id="win-1",
                title="Untitled - Notepad",
                app_name="Notepad",
                process_id=101,
                is_active=True,
                may_have_unsaved_work=True,
            ),
            WindowInfo(
                window_id="win-2",
                title="Settings",
                app_name="Settings",
                process_id=202,
                is_active=False,
                may_have_unsaved_work=False,
            ),
        ]
        self.launched: list[str] = []
        self.closed: list[str] = []
        self.mouse_events: list[tuple[Any, ...]] = []
        self.keyboard_events: list[tuple[Any, ...]] = []
        self.release_calls = 0
        self.capture_calls = 0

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
            notes="Injected test double.",
        )

    def get_screen_size(self) -> ScreenSize:
        return self.screen_size

    def list_installed_apps(self) -> list[AppInfo]:
        return list(self.apps)

    def launch_app(self, app: AppInfo) -> dict[str, Any]:
        if app.app_id == "broken":
            raise ValidationError("Simulated launch failure.")
        self.launched.append(app.app_id)
        return {"launched": True, "app_id": app.app_id}

    def list_windows(self) -> list[WindowInfo]:
        return list(self.windows)

    def get_active_window(self) -> WindowInfo | None:
        return next((w for w in self.windows if w.is_active), None)

    def switch_window(self, window_id_or_title: str) -> WindowInfo:
        for w in self.windows:
            if window_id_or_title.lower() in {w.window_id.lower(), w.title.lower()}:
                self.windows = [
                    WindowInfo(
                        window_id=item.window_id,
                        title=item.title,
                        app_name=item.app_name,
                        process_id=item.process_id,
                        is_active=(item.window_id == w.window_id),
                        may_have_unsaved_work=item.may_have_unsaved_work,
                    )
                    for item in self.windows
                ]
                return next(item for item in self.windows if item.window_id == w.window_id)
        raise ValidationError(f"Window not found: {window_id_or_title}")

    def close_window(self, window_id_or_title: str) -> dict[str, Any]:
        self.closed.append(window_id_or_title)
        return {"closed_requested": True, "window": window_id_or_title}

    def capture_screen(self) -> ScreenSnapshot:
        self.capture_calls += 1
        active = self.get_active_window()
        return ScreenSnapshot(
            snapshot_id=f"snap-{self.capture_calls}",
            captured_at="2026-12-20T00:00:00+00:00",
            width=self.screen_size.width,
            height=self.screen_size.height,
            image_bytes=b"\x89PNG\r\n\x1a\nMOCK",
            active_window=active.title if active else "",
            visible_windows=tuple(w.title for w in self.windows),
        )

    def mouse_move(self, x: int, y: int) -> None:
        self.mouse_events.append(("move", x, y))

    def mouse_click(self, x: int, y: int, *, button: str = "left", double: bool = False) -> None:
        self.mouse_events.append(("click", x, y, button, double))

    def mouse_scroll(self, delta_y: int, *, x: int | None = None, y: int | None = None) -> None:
        self.mouse_events.append(("scroll", delta_y, x, y))

    def mouse_drag(self, start_x: int, start_y: int, end_x: int, end_y: int) -> None:
        self.mouse_events.append(("drag", start_x, start_y, end_x, end_y))

    def keyboard_type(self, text: str) -> None:
        self.keyboard_events.append(("type", text))

    def keyboard_shortcut(self, keys: list[str]) -> None:
        self.keyboard_events.append(("shortcut", tuple(keys)))

    def keyboard_key(self, key: str) -> None:
        self.keyboard_events.append(("key", key))

    def release_all_inputs(self) -> None:
        self.release_calls += 1


class MockBrowserAdapter(BrowserAutomationAdapter):
    def __init__(self) -> None:
        self.opened: list[tuple[str, str]] = []
        self.navigated: list[str] = []
        self.downloaded: list[tuple[str, str]] = []

    def supported_browsers(self) -> list[str]:
        return ["chrome", "edge"]

    def open_browser(self, browser: str, url: str = "") -> dict[str, Any]:
        self.opened.append((browser, url))
        return {"opened": True, "browser": browser, "url": url}

    def navigate(self, url: str) -> dict[str, Any]:
        self.navigated.append(url)
        return {"navigated": True, "url": url}

    def click_element(self, selector: str) -> dict[str, Any]:
        return {"clicked": True, "selector": selector}

    def fill_field(self, selector: str, value: str) -> dict[str, Any]:
        return {"filled": True, "selector": selector}

    def read_page_content(self, *, max_chars: int = 8000) -> dict[str, Any]:
        return {"content": "Example Page Content"[:max_chars], "title": "Example"}

    def manage_tabs(self, operation: str, *, tab_index: int | None = None, url: str = "") -> dict[str, Any]:
        return {"operation": operation, "tab_index": tab_index, "url": url}

    def download_file(self, url: str, target_path: str) -> dict[str, Any]:
        self.downloaded.append((url, target_path))
        return {"downloaded": True, "path": target_path}


class _StubProvider(AIProvider):
    def __init__(self, pid: str, *, supports_vision: bool, is_paid: bool = False, text: str = "") -> None:
        self.provider_id = pid
        self.display_name = f"Stub {pid}"
        self.tier = "optional-paid" if is_paid else "free-tier"
        self.is_paid = is_paid
        self.default_model = f"{pid}-model"
        self.credential_ref = f"env:{pid.upper()}_KEY"
        self.capabilities = ProviderCapabilities(
            streaming=False,
            system_instruction=True,
            max_context_tokens=16000,
            supports_local_offline=False,
            supports_vision=supports_vision,
        )
        self._text = text or '{"summary":"Mock screen analysis","elements":[{"role":"button","label":"Save"}]}'

    def is_configured(self) -> bool:
        return True

    def generate(self, request: AIRequest, *, cancel_event=None) -> AIResponse:
        return AIResponse(text=self._text, provider_id=self.provider_id, model=self.default_model)

    def stream_generate(self, request: AIRequest, *, cancel_event=None):
        yield StreamChunk(kind="done", text=self._text, provider_id=self.provider_id, model=self.default_model)


class _StubSettings:
    def __init__(self, provider_configs: list[dict[str, Any]]) -> None:
        self._provider_configs = provider_configs

    def get_all_settings(self) -> dict[str, dict[str, Any]]:
        return {
            "routing": {
                "autoRouting": True,
                "freeOnlyMode": True,
                "paidApiPermission": False,
                "fallbackEnabled": True,
                "maxFallbacks": 2,
            },
            "security": {"localOnlyPrivacyMode": False},
            "models": {"preferLocalFirst": False},
        }

    def list_providers(self) -> list[dict[str, Any]]:
        return list(self._provider_configs)


class _StubBrain:
    def __init__(self, providers: list[_StubProvider], *, allow_paid_apis: bool = False) -> None:
        self.registry = ProviderRegistry()
        configs = []
        for p in providers:
            self.registry.register(p)
            configs.append({"id": p.provider_id, "enabled": True, "default_model": p.default_model, "models": [p.default_model]})
        self.settings_svc = _StubSettings(configs)
        self.router = IntelligentModelRouter(registry=self.registry, allow_paid_apis=allow_paid_apis, probe_local=False)


class TestStage8ComputerOperator(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "workspace"
        self.root.mkdir()
        self.db_path = Path(self.tmp.name) / "sayron_test.db"
        self.db = Database(self.db_path, backups_dir=Path(self.tmp.name) / "backups")
        self.db.initialize()
        self.adapter = MockPlatformAdapter()
        self.browser = MockBrowserAdapter()
        self.files = ControlledFileManager(allowed_roots=[self.root])
        self.engine = ComputerOperatorEngine(
            adapter=self.adapter,
            browser=self.browser,
            file_manager=self.files,
            db=self.db,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _activate_all(self, engine: ComputerOperatorEngine | None = None) -> ComputerOperatorEngine:
        eng = engine or self.engine
        eng.connect()
        eng.start_control()
        eng.update_permissions({k.value: True for k in PermissionKey})
        return eng

    def test_permissions_default_off_and_block_actions(self) -> None:
        status = self.engine.get_status()
        self.assertEqual(status["state"], "disconnected")
        self.assertTrue(all(v is False for v in status["permissions"].values()))

        self.engine.connect()
        self.engine.start_control()
        for action_type, params in (
            (ActionType.LIST_APPS, {}),
            (ActionType.CAPTURE_SCREEN, {}),
            (ActionType.MOUSE_CLICK, {"x": 100, "y": 100}),
            (ActionType.KEYBOARD_TYPE, {"text": "hello"}),
            (ActionType.BROWSER_OPEN, {"browser": "chrome", "url": "https://example.com"}),
            (ActionType.FILE_SEARCH, {"query": ""}),
        ):
            with self.assertRaises(PermissionDeniedError):
                self.engine.execute_action(action_type, params)

    def test_app_discovery_safe_launch_and_unsaved_close_confirmation(self) -> None:
        self._activate_all()
        apps_res = self.engine.execute_action(ActionType.LIST_APPS, {})
        self.assertEqual(apps_res.data["count"], 2)

        launch_res = self.engine.execute_action(
            ActionType.LAUNCH_APP,
            {"app_name": "Notepad"},
            verify_after=True,
        )
        self.assertTrue(launch_res.ok)
        self.assertEqual(self.adapter.launched, ["notepad"])
        self.assertTrue(launch_res.verified)

        # Unlisted/arbitrary executable name must fail
        with self.assertRaises(ValidationError):
            self.engine.execute_action(ActionType.LAUNCH_APP, {"app_name": "unknown_binary.exe"})

        # Closing a window with unsaved work requires confirmation
        with self.assertRaises(ConfirmationRequiredError) as ctx:
            self.engine.execute_action(ActionType.CLOSE_APP, {"window_id": "win-1"})
        approval_id = ctx.exception.approval.approval_id
        self.engine.resolve_approval(approval_id, approved=True)
        close_res = self.engine.execute_action(
            ActionType.CLOSE_APP,
            {"window_id": "win-1"},
            approval_id=approval_id,
        )
        self.assertTrue(close_res.ok)
        self.assertEqual(self.adapter.closed, ["win-1"])

    def test_screen_capture_and_vision_capability_enforcement(self) -> None:
        # 1) Non-vision-only brain MUST be rejected for screen analysis.
        non_vision_brain = _StubBrain([_StubProvider("groq", supports_vision=False)])
        eng_nv = ComputerOperatorEngine(
            adapter=self.adapter,
            browser=self.browser,
            file_manager=self.files,
            brain=non_vision_brain,  # type: ignore[arg-type]
        )
        self._activate_all(eng_nv)
        with self.assertRaises(VisionModelUnavailableError):
            eng_nv.execute_action(ActionType.ANALYZE_SCREEN, {"question": "What is on screen?"})

        # 2) Paid vision provider MUST be blocked when paid APIs are disabled.
        paid_vision_brain = _StubBrain(
            [_StubProvider("paid_vis", supports_vision=True, is_paid=True)],
            allow_paid_apis=False,
        )
        eng_paid = ComputerOperatorEngine(
            adapter=self.adapter,
            browser=self.browser,
            file_manager=self.files,
            brain=paid_vision_brain,  # type: ignore[arg-type]
        )
        self._activate_all(eng_paid)
        with self.assertRaises(VisionModelUnavailableError):
            eng_paid.execute_action(ActionType.ANALYZE_SCREEN, {"question": "Describe UI"})

        # 3) Free vision provider succeeds and context is cleared on stop_control().
        vision_brain = _StubBrain([_StubProvider("gemini", supports_vision=True)])
        eng_ok = ComputerOperatorEngine(
            adapter=self.adapter,
            browser=self.browser,
            file_manager=self.files,
            brain=vision_brain,  # type: ignore[arg-type]
        )
        self._activate_all(eng_ok)
        res = eng_ok.execute_action(ActionType.ANALYZE_SCREEN, {"question": "Find Save button"})
        self.assertEqual(res.data["snapshot"]["analyzed_by"], "gemini/gemini-model")
        self.assertIsNotNone(eng_ok.get_status()["latest_snapshot"])
        eng_ok.stop_control()
        self.assertIsNone(eng_ok.get_status()["latest_snapshot"])

    def test_mouse_coordinate_and_active_window_validation(self) -> None:
        self._activate_all()
        with self.assertRaises(ValidationError):
            self.engine.execute_action(ActionType.MOUSE_CLICK, {"x": 5000, "y": 100})
        with self.assertRaises(ValidationError):
            self.engine.execute_action(ActionType.MOUSE_CLICK, {"x": -1, "y": 10})
        with self.assertRaises(ValidationError):
            self.engine.execute_action(
                ActionType.MOUSE_CLICK,
                {"x": 200, "y": 200},
                expected_window_title="Wrong Window",
            )
        ok = self.engine.execute_action(
            ActionType.MOUSE_CLICK,
            {"x": 200, "y": 200},
            expected_window_title="Notepad",
        )
        self.assertTrue(ok.ok)
        self.assertEqual(self.adapter.mouse_events[-1], ("click", 200, 200, "left", False))

    def test_keyboard_sensitive_field_guard_and_redaction(self) -> None:
        self._activate_all()
        secret = "SuperSecretPassw0rd!"
        with self.assertRaises(ConfirmationRequiredError):
            self.engine.execute_action(
                ActionType.KEYBOARD_TYPE,
                {"text": secret, "field_label": "Password input"},
            )
        res = self.engine.execute_action(
            ActionType.KEYBOARD_TYPE,
            {"text": secret, "field_label": "Password input"},
            confirmed=True,
        )
        self.assertTrue(res.ok)
        self.assertTrue(res.data["sensitive"])
        activity_blob = " ".join(item["message"] for item in self.engine.get_activity(50))
        self.assertNotIn(secret, activity_blob)

    def test_browser_allowlist_url_safety_and_bypass_refusal(self) -> None:
        self._activate_all()
        with self.assertRaises(ValidationError):
            self.engine.execute_action(ActionType.BROWSER_OPEN, {"browser": "firefox", "url": "https://example.com"})
        with self.assertRaises(ValidationError):
            validate_browser_url("javascript:alert(1)")
        with self.assertRaises(ValidationError):
            validate_browser_url("file:///etc/passwd")
        with self.assertRaises(ValidationError):
            validate_download_url("http://127.0.0.1/secret")
        with self.assertRaises(ValidationError):
            validate_download_url("http://169.254.169.254/latest/meta-data/")
        with self.assertRaises(ValidationError):
            self.engine.execute_action(
                ActionType.BROWSER_CLICK,
                {"selector": "#btn"},
                description="bypass captcha automatically",
            )
        ok = self.engine.execute_action(
            ActionType.BROWSER_OPEN,
            {"browser": "edge", "url": "https://example.com"},
        )
        self.assertTrue(ok.ok)
        self.assertEqual(self.browser.opened[-1], ("edge", "https://example.com"))

        # Authorized download requires confirmation and stays inside allowed root
        dst = self.root / "report.pdf"
        with self.assertRaises(ConfirmationRequiredError):
            self.engine.execute_action(
                ActionType.BROWSER_DOWNLOAD,
                {"url": "https://example.com/report.pdf", "target_path": str(dst)},
            )

    def test_file_restrictions_overwrite_and_delete_confirmation(self) -> None:
        self._activate_all()
        outside = Path(self.tmp.name) / "outside.txt"
        outside.write_text("do not touch", encoding="utf-8")

        with self.assertRaises(ValidationError):
            self.engine.execute_action(ActionType.FILE_READ, {"path": str(outside)})

        note = self.root / "notes.txt"
        note.write_text("hello sayron", encoding="utf-8")
        read_res = self.engine.execute_action(ActionType.FILE_READ, {"path": str(note)})
        self.assertEqual(read_res.data["content"], "hello sayron")

        copy_dst = self.root / "notes_copy.txt"
        copy_dst.write_text("existing", encoding="utf-8")
        with self.assertRaises(ConfirmationRequiredError):
            self.engine.execute_action(
                ActionType.FILE_COPY,
                {"source_path": str(note), "destination_path": str(copy_dst), "overwrite": True},
            )

        with self.assertRaises(ConfirmationRequiredError):
            self.engine.execute_action(ActionType.FILE_DELETE, {"path": str(note)})
        del_res = self.engine.execute_action(
            ActionType.FILE_DELETE,
            {"path": str(note)},
            confirmed=True,
            verify_after=True,
        )
        self.assertTrue(del_res.verified)
        self.assertFalse(note.exists())

    def test_rejects_arbitrary_shell_keys(self) -> None:
        self._activate_all()
        with self.assertRaises(ValidationError):
            self.engine.execute_action("run_shell", {"command": "dir"})
        with self.assertRaises(ValidationError):
            self.engine.execute_action(ActionType.LAUNCH_APP, {"app_name": "Notepad", "powershell": "Get-Process"})

    def test_emergency_stop_halts_actions_clears_approvals_and_releases_inputs(self) -> None:
        self._activate_all()
        with self.assertRaises(ConfirmationRequiredError):
            self.engine.execute_action(ActionType.FILE_DELETE, {"path": str(self.root / "a.txt")})
        self.assertEqual(len(self.engine.get_status()["pending_approvals"]), 1)

        snap = self.engine.emergency_stop()
        self.assertTrue(snap["emergency_stopped"])
        self.assertEqual(snap["state"], "emergency_stopped")
        self.assertEqual(len(snap["pending_approvals"]), 0)
        self.assertGreaterEqual(self.adapter.release_calls, 1)

        with self.assertRaises(EmergencyStopActiveError):
            self.engine.execute_action(ActionType.MOUSE_MOVE, {"x": 10, "y": 10})

        reset_snap = self.engine.reset_emergency_stop()
        self.assertFalse(reset_snap["emergency_stopped"])
        # Reset MUST return to paused CONNECTED, never auto-ACTIVE
        self.assertEqual(reset_snap["state"], "connected")

    def test_task_execution_partial_recovery_and_verification(self) -> None:
        self._activate_all()
        task = self.engine.run_task(
            "Launch Notepad then fail on missing app",
            actions=[
                {
                    "action_type": "launch_app",
                    "params": {"app_name": "Notepad"},
                    "description": "Launch Notepad",
                    "verify_after": True,
                },
                {
                    "action_type": "launch_app",
                    "params": {"app_name": "DoesNotExist"},
                    "description": "Launch missing app",
                    "verify_after": True,
                },
                {
                    "action_type": "mouse_move",
                    "params": {"x": 50, "y": 50},
                    "description": "Move cursor after",
                },
            ],
        )
        self.assertEqual(task["status"], "partial")
        self.assertEqual(len(task["completed_actions"]), 2)
        self.assertTrue(task["completed_actions"][0]["ok"])
        self.assertFalse(task["completed_actions"][1]["ok"])
        self.assertEqual(len(task["incomplete_actions"]), 2)

    def test_privacy_session_isolation_writes_zero_logs(self) -> None:
        self._activate_all()
        before_mem = len(self.engine.get_activity(200))
        with self.db.connection() as conn:
            before_db = conn.execute("SELECT COUNT(*) FROM activity_logs").fetchone()[0]

        res = self.engine.run_task(
            "Open private note",
            actions=[
                {
                    "action_type": "launch_app",
                    "params": {"app_name": "Calculator"},
                    "description": "Private calc launch",
                    "verify_after": False,
                }
            ],
            privacy_session=True,
        )
        self.assertEqual(res["status"], "completed")
        after_mem = len(self.engine.get_activity(200))
        with self.db.connection() as conn:
            after_db = conn.execute("SELECT COUNT(*) FROM activity_logs").fetchone()[0]
        self.assertEqual(before_mem, after_mem)
        self.assertEqual(before_db, after_db)
        # Ensure private task is not retained in recent_tasks
        self.assertFalse(
            any(t["task_id"] == res["task_id"] for t in self.engine.get_status()["recent_tasks"])
        )


class TestRealWindowsAdapterHonesty(unittest.TestCase):
    def test_non_windows_adapter_is_honest(self) -> None:
        if sys.platform == "win32":
            self.skipTest("Running on real Windows; non-Windows check not applicable.")
        adapter = WindowsPlatformAdapter()
        caps = adapter.get_capabilities()
        self.assertFalse(caps.is_windows)
        self.assertFalse(caps.gui_input_available)
        self.assertFalse(caps.screen_capture_available)
        with self.assertRaises(UnsupportedPlatformError):
            adapter.capture_screen()
        with self.assertRaises(UnsupportedPlatformError):
            adapter.mouse_click(10, 10)


if __name__ == "__main__":
    unittest.main()
