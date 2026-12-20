"""Stage 8 Computer Operator Engine orchestrating controlled Windows automation."""

from __future__ import annotations

import threading
import uuid
from collections import deque
from typing import Any

from app.db.database import Database
from app.modules.computer_operator.adapters.base import (
    BrowserAutomationAdapter,
    ComputerPlatformAdapter,
)
from app.modules.computer_operator.adapters.windows import (
    WindowsBrowserAdapter,
    WindowsPlatformAdapter,
    validate_browser_url,
    validate_download_url,
)
from app.modules.computer_operator.file_manager import ControlledFileManager
from app.modules.computer_operator.permissions import (
    PermissionManager,
    is_forbidden_security_bypass,
    is_sensitive_field_hint,
    redact_sensitive_text,
    sanitize_params_for_log,
)
from app.modules.computer_operator.planner import ActionPlanner, validate_action_payload
from app.modules.computer_operator.screen import ScreenUnderstandingService
from app.modules.computer_operator.types import (
    ActionResult,
    ActionType,
    ActivityRecord,
    AppInfo,
    ConfirmationRequiredError,
    EmergencyStopActiveError,
    OperatorError,
    OperatorState,
    OperatorTask,
    PlannedAction,
    TaskStatus,
    ValidationError,
    WindowInfo,
    utc_now_iso,
)
from app.modules.core_brain.orchestrator import CoreAIBrain

_READ_ONLY_CONNECTED_ACTIONS = frozenset(
    {
        ActionType.LIST_APPS,
        ActionType.LIST_WINDOWS,
        ActionType.CAPTURE_SCREEN,
        ActionType.ANALYZE_SCREEN,
        ActionType.FILE_SEARCH,
        ActionType.FILE_READ,
    }
)

_MOUSE_ACTIONS = frozenset(
    {
        ActionType.MOUSE_MOVE,
        ActionType.MOUSE_CLICK,
        ActionType.MOUSE_DOUBLE_CLICK,
        ActionType.MOUSE_RIGHT_CLICK,
        ActionType.MOUSE_SCROLL,
        ActionType.MOUSE_DRAG,
    }
)

_ALLOWED_BROWSERS = frozenset({"chrome", "edge"})
_ALLOWED_SHORTCUT_KEYS = frozenset(
    {
        "ctrl",
        "alt",
        "shift",
        "win",
        "enter",
        "tab",
        "esc",
        "escape",
        "space",
        "backspace",
        "delete",
        "up",
        "down",
        "left",
        "right",
        "home",
        "end",
        "pageup",
        "pagedown",
        *[chr(c) for c in range(ord("a"), ord("z") + 1)],
        *[str(d) for d in range(10)],
        *[f"f{i}" for i in range(1, 13)],
    }
)


class ComputerOperatorEngine:
    """Permission-gated, Emergency-Stop-capable desktop automation engine (Stage 8)."""

    def __init__(
        self,
        *,
        adapter: ComputerPlatformAdapter | None = None,
        browser: BrowserAutomationAdapter | None = None,
        file_manager: ControlledFileManager | None = None,
        permissions: PermissionManager | None = None,
        screen_service: ScreenUnderstandingService | None = None,
        planner: ActionPlanner | None = None,
        brain: CoreAIBrain | None = None,
        db: Database | None = None,
        memory_service: Any = None,
        max_activity_items: int = 200,
    ) -> None:
        self.adapter = adapter or WindowsPlatformAdapter()
        self.browser = browser or WindowsBrowserAdapter()
        self.file_manager = file_manager or ControlledFileManager()
        self.permissions = permissions or PermissionManager()
        self.brain = brain
        self.db = db
        self.memory_service = memory_service
        self.screen_service = screen_service or ScreenUnderstandingService(
            adapter=self.adapter,
            permissions=self.permissions,
            brain=brain,
        )
        self.planner = planner or ActionPlanner(brain=brain)

        self._lock = threading.RLock()
        self._state: OperatorState = OperatorState.DISCONNECTED
        self._stop_event = threading.Event()
        self._tasks: dict[str, OperatorTask] = {}
        self._task_cancel_events: dict[str, threading.Event] = {}
        self._active_task_id: str | None = None
        self._activity: deque[ActivityRecord] = deque(maxlen=max(20, max_activity_items))

    def get_memory_context(
        self,
        query: str,
        *,
        project_id: str | None = None,
        privacy_session: bool = False,
    ) -> str:
        """Read bounded relevant memory context for task planning while honoring Privacy Session isolation."""
        if self.memory_service is None:
            return ""
        try:
            return str(
                self.memory_service.retrieve_context(
                    query,
                    project_id=project_id,
                    focus_category=None,
                    conversation_id=None,
                    fresh_start=True,
                    privacy_session=privacy_session,
                )
                or ""
            )
        except Exception:
            return ""

    # --- Lifecycle & Emergency Stop ---

    def connect(self) -> dict[str, Any]:
        with self._lock:
            if self._state == OperatorState.EMERGENCY_STOPPED:
                raise EmergencyStopActiveError(
                    "Emergency Stop is active. Reset Emergency Stop before reconnecting."
                )
            self._state = OperatorState.CONNECTED
            self._stop_event.clear()
        self._log_activity("connection", "info", "Computer Operator connected.")
        return self.get_status()

    def disconnect(self) -> dict[str, Any]:
        self._safe_release_inputs()
        self.screen_service.clear_context()
        with self._lock:
            self._cancel_running_tasks_locked("Operator disconnected.")
            if self._state != OperatorState.EMERGENCY_STOPPED:
                self._state = OperatorState.DISCONNECTED
        self._log_activity("connection", "info", "Computer Operator disconnected.")
        return self.get_status()

    def start_control(self) -> dict[str, Any]:
        with self._lock:
            if self._state == OperatorState.EMERGENCY_STOPPED:
                raise EmergencyStopActiveError(
                    "Emergency Stop is active. Reset Emergency Stop before starting control."
                )
            if self._state == OperatorState.DISCONNECTED:
                raise OperatorError(
                    "Connect the Computer Operator before starting control.",
                    code="not_connected",
                    http_status=409,
                )
            self._stop_event.clear()
            self._state = OperatorState.ACTIVE
        self._log_activity("control_started", "info", "Computer control session started.")
        return self.get_status()

    def stop_control(self) -> dict[str, Any]:
        self._safe_release_inputs()
        self.screen_service.clear_context()
        with self._lock:
            self._cancel_running_tasks_locked("Computer control stopped by user.")
            if self._state == OperatorState.ACTIVE:
                self._state = OperatorState.CONNECTED
        self._log_activity("control_stopped", "info", "Computer control session stopped.")
        return self.get_status()

    def emergency_stop(self) -> dict[str, Any]:
        """Immediately halt automation, cancel tasks, clear approvals, purge screen context, and release inputs."""
        self._stop_event.set()
        with self._lock:
            self._state = OperatorState.EMERGENCY_STOPPED
            cancelled_count = self._cancel_running_tasks_locked("Emergency Stop activated.")
        cleared_approvals = self.permissions.clear_pending_approvals()
        self.screen_service.clear_context()
        self._safe_release_inputs()
        self._log_activity(
            "emergency_stop",
            "warning",
            f"Emergency Stop activated. Cancelled {cancelled_count} task(s), cleared {cleared_approvals} pending approval(s), and released held inputs.",
        )
        return self.get_status()

    def reset_emergency_stop(self) -> dict[str, Any]:
        """Clear Emergency Stop and return to CONNECTED (never auto-resumes ACTIVE control)."""
        with self._lock:
            self._stop_event.clear()
            self._state = OperatorState.CONNECTED
        self._log_activity(
            "emergency_stop_reset",
            "info",
            "Emergency Stop cleared. Control remains paused until you click Start Control.",
        )
        return self.get_status()

    def _safe_release_inputs(self) -> None:
        try:
            self.adapter.release_all_inputs()
        except Exception:
            pass

    def _cancel_running_tasks_locked(self, reason: str) -> int:
        count = 0
        now = utc_now_iso()
        for tid, task in self._tasks.items():
            if task.status in {TaskStatus.PENDING, TaskStatus.RUNNING, TaskStatus.AWAITING_APPROVAL}:
                ev = self._task_cancel_events.get(tid)
                if ev is not None:
                    ev.set()
                task.status = TaskStatus.CANCELLED
                task.error_message = reason
                task.pending_approval_id = None
                task.updated_at = now
                count += 1
        self._active_task_id = None
        return count

    # --- Permissions & Roots ---

    def update_permissions(self, patch: dict[str, bool], *, privacy_session: bool = False) -> dict[str, bool]:
        try:
            updated = self.permissions.update_permissions(patch)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        if not updated.get("observe_screen", False):
            self.screen_service.clear_context()
        summary = ", ".join(f"{k}={'on' if v else 'off'}" for k, v in patch.items())
        self._log_activity(
            "permissions_updated",
            "info",
            f"Updated permissions: {summary}",
            privacy_session=privacy_session,
        )
        return updated

    def set_allowed_roots(self, roots: list[str], *, privacy_session: bool = False) -> list[str]:
        updated = self.file_manager.set_allowed_roots(list(roots))
        self._log_activity(
            "allowed_roots_updated",
            "info",
            f"Authorized {len(updated)} folder(s) for controlled file access.",
            privacy_session=privacy_session,
        )
        return updated

    def resolve_approval(self, approval_id: str, *, approved: bool, privacy_session: bool = False) -> dict[str, Any]:
        try:
            req = self.permissions.resolve_approval(approval_id, approved=approved)
        except LookupError as exc:
            raise OperatorError(str(exc), code="approval_not_found", http_status=404) from exc
        self._log_activity(
            "user_approval",
            "info" if approved else "warning",
            f"Approval {approval_id} {'approved' if approved else 'denied'} for {req.action_type.value}.",
            action_type=req.action_type.value,
            task_id=req.task_id or "",
            privacy_session=privacy_session,
        )
        with self._lock:
            if req.task_id and req.task_id in self._tasks:
                task = self._tasks[req.task_id]
                if not approved and task.status == TaskStatus.AWAITING_APPROVAL:
                    task.status = TaskStatus.CANCELLED
                    task.pending_approval_id = None
                    task.error_message = "User denied required approval."
                    task.updated_at = utc_now_iso()
        return req.to_dict()

    # --- Activity Log (Privacy Session Strictly Isolated) ---

    def _log_activity(
        self,
        event_type: str,
        severity: str,
        message: str,
        *,
        action_type: str = "",
        task_id: str = "",
        privacy_session: bool = False,
    ) -> None:
        if privacy_session:
            # Hard Privacy Session isolation: never store in memory buffer or SQLite.
            return
        safe_message = redact_sensitive_text(message)[:400]
        record = ActivityRecord(
            record_id=f"log-{uuid.uuid4().hex[:10]}",
            event_type=event_type,
            severity=severity if severity in {"info", "warning", "error"} else "info",
            message=safe_message,
            action_type=action_type,
            task_id=task_id,
        )
        with self._lock:
            self._activity.appendleft(record)
        if self.db is not None:
            try:
                self.db.log_activity(
                    event_type=f"computer_{event_type}",
                    message=safe_message,
                    entity_type="computer_operator",
                    entity_id=task_id or action_type or None,
                    severity=record.severity,
                )
            except Exception:
                pass

    def get_activity(self, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        with self._lock:
            return [item.to_dict() for item in list(self._activity)[:safe_limit]]

    # --- Discovery Helpers ---

    def list_apps(self) -> list[dict[str, Any]]:
        self._ensure_not_stopped_or_disconnected(ActionType.LIST_APPS)
        self.permissions.ensure_permission(ActionType.LIST_APPS)
        return [app.to_dict() for app in self.adapter.list_installed_apps()]

    def list_windows(self) -> list[dict[str, Any]]:
        self._ensure_not_stopped_or_disconnected(ActionType.LIST_WINDOWS)
        self.permissions.ensure_permission(ActionType.LIST_WINDOWS)
        return [win.to_dict() for win in self.adapter.list_windows()]

    # --- Action Execution ---

    def _ensure_not_stopped_or_disconnected(self, action_type: ActionType) -> None:
        with self._lock:
            state = self._state
            stopped = self._stop_event.is_set()
        if stopped or state == OperatorState.EMERGENCY_STOPPED:
            raise EmergencyStopActiveError(
                "Emergency Stop is active. Reset Emergency Stop before running actions."
            )
        if state == OperatorState.DISCONNECTED:
            raise OperatorError(
                "Computer Operator is disconnected. Click Connect first.",
                code="not_connected",
                http_status=409,
            )
        if state != OperatorState.ACTIVE and action_type not in _READ_ONLY_CONNECTED_ACTIONS:
            raise OperatorError(
                "Computer control is paused. Click Start Control before executing interactive actions.",
                code="control_not_active",
                http_status=409,
            )

    def _validate_coordinates(self, params: dict[str, Any], action_type: ActionType) -> tuple[int, int]:
        size = self.adapter.get_screen_size()
        try:
            x = int(params["x"])
            y = int(params["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError(f"Action '{action_type.value}' requires integer coordinates x and y.") from exc
        if not size.contains(x, y):
            raise ValidationError(
                f"Coordinates ({x}, {y}) are outside display bounds ({size.width}x{size.height})."
            )
        return x, y

    def _verify_active_window(self, expected_window_title: str) -> WindowInfo | None:
        active = self.adapter.get_active_window()
        expected = (expected_window_title or "").strip().lower()
        if expected:
            actual = (active.title if active else "").strip().lower()
            if expected not in actual:
                raise ValidationError(
                    f"Active window mismatch: expected '{expected_window_title}', found '{active.title if active else 'none'}'."
                )
        return active

    def _find_window(self, identifier: str) -> WindowInfo | None:
        needle = (identifier or "").strip().lower()
        if not needle:
            return None
        for win in self.adapter.list_windows():
            if win.window_id.lower() == needle or needle in win.title.lower() or needle in win.app_name.lower():
                return win
        return None

    def _find_app(self, params: dict[str, Any]) -> AppInfo:
        apps = self.adapter.list_installed_apps()
        app_id = str(params.get("app_id") or "").strip().lower()
        app_name = str(params.get("app_name") or "").strip().lower()
        if not app_id and not app_name:
            raise ValidationError("Specify 'app_id' or 'app_name' from discovered applications.")
        for app in apps:
            if app_id and app.app_id.lower() == app_id:
                return app
        for app in apps:
            if app_name and (app.name.lower() == app_name or app_name in app.name.lower()):
                return app
        raise ValidationError(
            f"Application '{params.get('app_name') or params.get('app_id')}' was not found in discovered applications."
        )

    def _check_bypass_strings(self, description: str, params: dict[str, Any]) -> None:
        parts = [
            description,
            str(params.get("url") or ""),
            str(params.get("selector") or ""),
            str(params.get("target_label") or ""),
            str(params.get("app_name") or ""),
        ]
        if is_forbidden_security_bypass(" ".join(parts)):
            raise ValidationError(
                "Refused: SAYRON cannot bypass CAPTCHA, MFA, passwords, firewalls, or access controls."
            )

    def execute_action(
        self,
        raw_action_type: str | ActionType,
        params: dict[str, Any] | None = None,
        *,
        description: str = "",
        confirmed: bool = False,
        approval_id: str | None = None,
        expected_window_title: str = "",
        privacy_session: bool = False,
        allow_paid_once: bool = False,
        task_id: str | None = None,
        verify_after: bool = False,
        cancel_event: threading.Event | None = None,
        action_id: str | None = None,
    ) -> ActionResult:
        aid = action_id or f"act-{uuid.uuid4().hex[:8]}"
        raw_str = raw_action_type.value if isinstance(raw_action_type, ActionType) else str(raw_action_type)
        action_type, safe_params = validate_action_payload(raw_str, params)

        if cancel_event is not None and cancel_event.is_set():
            raise EmergencyStopActiveError("Task was cancelled before this action executed.")

        self._ensure_not_stopped_or_disconnected(action_type)
        self._check_bypass_strings(description, safe_params)
        self.permissions.ensure_permission(action_type)

        # Pre-flight context inspection for confirmation rules.
        may_have_unsaved = False
        target_exists = False
        if action_type == ActionType.CLOSE_APP:
            win_ref = str(safe_params.get("window_id") or safe_params.get("title") or safe_params.get("app_name") or "")
            win = self._find_window(win_ref)
            if win is not None:
                may_have_unsaved = bool(win.may_have_unsaved_work)
        elif action_type in {ActionType.FILE_COPY, ActionType.FILE_MOVE}:
            dst = str(safe_params.get("destination_path") or "")
            if dst:
                target_exists = self.file_manager.destination_exists(dst)
        elif action_type == ActionType.FILE_RENAME:
            src = str(safe_params.get("source_path") or "")
            new_name = str(safe_params.get("new_name") or "").strip()
            if src and new_name:
                try:
                    resolved_src = self.file_manager.resolve_safe_path(src, allow_nonexistent=False)
                    target_exists = self.file_manager.destination_exists(str(resolved_src.parent / new_name))
                except ValidationError:
                    pass

        self.permissions.ensure_confirmation(
            action_type=action_type,
            params=safe_params,
            description=description,
            confirmed=confirmed,
            approval_id=approval_id,
            window_may_have_unsaved_work=may_have_unsaved,
            target_exists=target_exists,
            task_id=task_id,
        )

        # Validate active window for interactive mouse/keyboard input when expected_window_title is supplied.
        window_hint = expected_window_title or str(safe_params.get("expected_window_title") or "")
        if action_type in _MOUSE_ACTIONS or action_type in {
            ActionType.KEYBOARD_TYPE,
            ActionType.KEYBOARD_SHORTCUT,
            ActionType.KEYBOARD_KEY,
        }:
            if window_hint:
                self._verify_active_window(window_hint)

        # Final stop check immediately before dispatching to OS/browser/file adapter.
        if self._stop_event.is_set() or (cancel_event is not None and cancel_event.is_set()):
            raise EmergencyStopActiveError("Emergency Stop or cancellation interrupted this action.")

        try:
            data, message = self._dispatch_action(
                action_type,
                safe_params,
                allow_paid_once=allow_paid_once,
                cancel_event=cancel_event,
            )
        except OperatorError as exc:
            self._log_activity(
                "error",
                "error",
                f"Action '{action_type.value}' failed: {exc.message}",
                action_type=action_type.value,
                task_id=task_id or "",
                privacy_session=privacy_session,
            )
            raise

        verified: bool | None = None
        verification_note = ""
        if verify_after:
            verified, verification_note = self._verify_post_action(action_type, safe_params, data)

        event_type = "app_opened" if action_type == ActionType.LAUNCH_APP else "action_executed"
        safe_preview = sanitize_params_for_log(action_type, safe_params)
        self._log_activity(
            event_type,
            "info",
            f"{message} | params={safe_preview}",
            action_type=action_type.value,
            task_id=task_id or "",
            privacy_session=privacy_session,
        )

        return ActionResult(
            action_id=aid,
            action_type=action_type,
            ok=True,
            message=message,
            data=data,
            verified=verified,
            verification_note=verification_note,
        )

    def _dispatch_action(
        self,
        action_type: ActionType,
        params: dict[str, Any],
        *,
        allow_paid_once: bool,
        cancel_event: threading.Event | None,
    ) -> tuple[dict[str, Any], str]:
        # Application Control
        if action_type == ActionType.LIST_APPS:
            apps = [a.to_dict() for a in self.adapter.list_installed_apps()]
            return {"apps": apps, "count": len(apps)}, f"Discovered {len(apps)} installed application(s)."
        if action_type == ActionType.LAUNCH_APP:
            app = self._find_app(params)
            res = self.adapter.launch_app(app)
            return {"app": app.to_dict(), **res}, f"Launched {app.name}."
        if action_type == ActionType.LIST_WINDOWS:
            wins = [w.to_dict() for w in self.adapter.list_windows()]
            return {"windows": wins, "count": len(wins)}, f"Detected {len(wins)} open window(s)."
        if action_type == ActionType.SWITCH_WINDOW:
            target = str(params.get("window_id") or params.get("title") or "").strip()
            if not target:
                raise ValidationError("Provide 'window_id' or 'title' to switch windows.")
            win = self.adapter.switch_window(target)
            return {"window": win.to_dict()}, f"Switched to '{win.title}'."
        if action_type == ActionType.CLOSE_APP:
            target = str(params.get("window_id") or params.get("title") or params.get("app_name") or "").strip()
            if not target:
                raise ValidationError("Provide 'window_id', 'title', or 'app_name' to close.")
            res = self.adapter.close_window(target)
            return res, f"Requested polite close for '{target}'."

        # Screen Understanding
        if action_type == ActionType.CAPTURE_SCREEN:
            snap = self.screen_service.capture()
            return {"snapshot": snap.to_dict()}, f"Captured screen ({snap.width}x{snap.height})."
        if action_type == ActionType.ANALYZE_SCREEN:
            question = str(params.get("question") or "Identify visible windows, buttons, menus, dialogs, and interface elements.").strip()
            enriched = self.screen_service.analyze(
                question=question,
                allow_paid_once=allow_paid_once,
                cancel_event=cancel_event,
            )
            return {"snapshot": enriched.to_dict()}, f"Analyzed screen with {enriched.analyzed_by}."

        # Mouse Control
        if action_type == ActionType.MOUSE_MOVE:
            x, y = self._validate_coordinates(params, action_type)
            self.adapter.mouse_move(x, y)
            return {"x": x, "y": y}, f"Moved cursor to ({x}, {y})."
        if action_type in {ActionType.MOUSE_CLICK, ActionType.MOUSE_DOUBLE_CLICK, ActionType.MOUSE_RIGHT_CLICK}:
            x, y = self._validate_coordinates(params, action_type)
            button = "right" if action_type == ActionType.MOUSE_RIGHT_CLICK else str(params.get("button") or "left").lower()
            if button not in {"left", "right", "middle"}:
                raise ValidationError(f"Invalid mouse button: '{button}'.")
            double = action_type == ActionType.MOUSE_DOUBLE_CLICK or bool(params.get("double", False))
            self.adapter.mouse_click(x, y, button=button, double=double)
            verb = "Double-clicked" if double else f"{button.title()}-clicked"
            return {"x": x, "y": y, "button": button, "double": double}, f"{verb} at ({x}, {y})."
        if action_type == ActionType.MOUSE_SCROLL:
            try:
                delta_y = int(params.get("delta_y", 0))
            except (TypeError, ValueError) as exc:
                raise ValidationError("Parameter 'delta_y' must be an integer.") from exc
            x: int | None = None
            y: int | None = None
            if params.get("x") is not None and params.get("y") is not None:
                x, y = self._validate_coordinates(params, action_type)
            self.adapter.mouse_scroll(delta_y, x=x, y=y)
            return {"delta_y": delta_y, "x": x, "y": y}, f"Scrolled by {delta_y}."
        if action_type == ActionType.MOUSE_DRAG:
            size = self.adapter.get_screen_size()
            try:
                sx, sy = int(params["start_x"]), int(params["start_y"])
                ex, ey = int(params["end_x"]), int(params["end_y"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValidationError("Drag requires integer start_x, start_y, end_x, and end_y.") from exc
            if not size.contains(sx, sy) or not size.contains(ex, ey):
                raise ValidationError(
                    f"Drag coordinates ({sx},{sy}) -> ({ex},{ey}) exceed display bounds ({size.width}x{size.height})."
                )
            self.adapter.mouse_drag(sx, sy, ex, ey)
            return {"start_x": sx, "start_y": sy, "end_x": ex, "end_y": ey}, f"Dragged from ({sx}, {sy}) to ({ex}, {ey})."

        # Keyboard Control
        if action_type == ActionType.KEYBOARD_TYPE:
            text = str(params.get("text") or "")
            if not text:
                raise ValidationError("Parameter 'text' cannot be empty.")
            if len(text) > 2000:
                raise ValidationError("Keyboard text input is capped at 2000 characters per action.")
            sensitive = bool(params.get("is_sensitive_field")) or is_sensitive_field_hint(
                str(params.get("field_label") or ""),
                str(params.get("expected_window_title") or ""),
            )
            self.adapter.keyboard_type(text)
            if sensitive:
                return {"typed": True, "sensitive": True}, "Entered input into sensitive field (content not logged)."
            return {"typed": True, "length": len(text)}, f"Typed {len(text)} character(s)."
        if action_type == ActionType.KEYBOARD_SHORTCUT:
            raw_keys = params.get("keys")
            if not isinstance(raw_keys, list) or not raw_keys:
                raise ValidationError("Shortcut requires a non-empty list of keys.")
            keys = [str(k).strip().lower() for k in raw_keys if str(k).strip()]
            for k in keys:
                if k not in _ALLOWED_SHORTCUT_KEYS:
                    raise ValidationError(f"Unsupported key in shortcut: '{k}'.")
            self.adapter.keyboard_shortcut(keys)
            return {"keys": keys}, f"Pressed shortcut {'+'.join(keys)}."
        if action_type == ActionType.KEYBOARD_KEY:
            key = str(params.get("key") or "").strip().lower()
            if key not in _ALLOWED_SHORTCUT_KEYS:
                raise ValidationError(f"Unsupported key: '{key}'.")
            self.adapter.keyboard_key(key)
            return {"key": key}, f"Pressed key '{key}'."

        # Browser Control (Chrome & Edge only)
        if action_type == ActionType.BROWSER_OPEN:
            browser = str(params.get("browser") or "chrome").strip().lower()
            if browser not in _ALLOWED_BROWSERS:
                raise ValidationError("Only 'chrome' and 'edge' browsers are supported.")
            url = str(params.get("url") or "").strip()
            if url:
                url = validate_browser_url(url)
            res = self.browser.open_browser(browser, url)
            return res, f"Opened {browser.title()}{f' at {url}' if url else ''}."
        if action_type == ActionType.BROWSER_NAVIGATE:
            url = validate_browser_url(str(params.get("url") or ""))
            res = self.browser.navigate(url)
            return res, f"Navigated browser to {url}."
        if action_type == ActionType.BROWSER_CLICK:
            selector = str(params.get("selector") or "").strip()
            if not selector:
                raise ValidationError("Provide a visible element 'selector' or label to click.")
            res = self.browser.click_element(selector)
            return res, f"Clicked browser element '{selector}'."
        if action_type == ActionType.BROWSER_FILL:
            selector = str(params.get("selector") or "").strip()
            value = str(params.get("value") or "")
            if not selector:
                raise ValidationError("Provide a form field 'selector' to fill.")
            sensitive = bool(params.get("is_sensitive_field")) or is_sensitive_field_hint(
                selector,
                str(params.get("field_label") or ""),
            )
            res = self.browser.fill_field(selector, value)
            if sensitive:
                return {"filled": True, "selector": selector, "sensitive": True}, "Filled sensitive form field (value not logged)."
            return res, f"Filled browser field '{selector}'."
        if action_type == ActionType.BROWSER_READ:
            max_chars = int(params.get("max_chars", 8000))
            res = self.browser.read_page_content(max_chars=max(200, min(max_chars, 20000)))
            return res, "Read visible content from current browser page."
        if action_type == ActionType.BROWSER_TABS:
            operation = str(params.get("operation") or "list").strip().lower()
            if operation not in {"list", "open", "switch", "close"}:
                raise ValidationError("Browser tab operation must be list, open, switch, or close.")
            url = validate_browser_url(str(params.get("url") or "")) if params.get("url") else ""
            tab_index = int(params["tab_index"]) if params.get("tab_index") is not None else None
            res = self.browser.manage_tabs(operation, tab_index=tab_index, url=url)
            return res, f"Executed browser tab operation '{operation}'."
        if action_type == ActionType.BROWSER_DOWNLOAD:
            url = validate_download_url(str(params.get("url") or ""))
            target_path = str(params.get("target_path") or "").strip()
            safe_target = self.file_manager.resolve_safe_path(target_path, allow_nonexistent=True)
            res = self.browser.download_file(url, str(safe_target))
            return res, f"Downloaded authorized file to {safe_target.name}."

        # File Management (strictly confined to authorized roots)
        if action_type == ActionType.FILE_SEARCH:
            matches = self.file_manager.search(
                str(params.get("query") or ""),
                root=str(params.get("root")) if params.get("root") else None,
                limit=int(params.get("limit", 50)),
            )
            return {"matches": matches, "count": len(matches)}, f"Found {len(matches)} matching file(s)."
        if action_type == ActionType.FILE_OPEN:
            res = self.file_manager.open_file(str(params.get("path") or ""))
            return res, f"Opened file '{res['path']}'."
        if action_type == ActionType.FILE_CREATE_FOLDER:
            res = self.file_manager.create_folder(str(params.get("path") or ""))
            return res, f"Created folder '{res['path']}'."
        if action_type == ActionType.FILE_COPY:
            res = self.file_manager.copy_item(
                str(params.get("source_path") or ""),
                str(params.get("destination_path") or ""),
                overwrite=bool(params.get("overwrite", False)),
            )
            return res, f"Copied to '{res['destination']}'."
        if action_type == ActionType.FILE_MOVE:
            res = self.file_manager.move_item(
                str(params.get("source_path") or ""),
                str(params.get("destination_path") or ""),
                overwrite=bool(params.get("overwrite", False)),
            )
            return res, f"Moved to '{res['destination']}'."
        if action_type == ActionType.FILE_RENAME:
            res = self.file_manager.rename_item(
                str(params.get("source_path") or ""),
                str(params.get("new_name") or ""),
                overwrite=bool(params.get("overwrite", False)),
            )
            return res, f"Renamed to '{res['destination']}'."
        if action_type == ActionType.FILE_READ:
            res = self.file_manager.read_document(
                str(params.get("path") or ""),
                max_chars=int(params.get("max_chars", 12000)),
            )
            return res, f"Read {res['format'].upper()} document."
        if action_type == ActionType.FILE_DELETE:
            res = self.file_manager.delete_item(str(params.get("path") or ""))
            return res, f"Deleted '{res['path']}'."

        raise ValidationError(f"Action '{action_type.value}' is not implemented.")

    def _verify_post_action(
        self,
        action_type: ActionType,
        params: dict[str, Any],
        data: dict[str, Any],
    ) -> tuple[bool, str]:
        """Post-action observation & verification step (permission-gated)."""
        try:
            if action_type in {ActionType.FILE_CREATE_FOLDER, ActionType.FILE_COPY, ActionType.FILE_MOVE, ActionType.FILE_RENAME}:
                check_path = data.get("destination") or data.get("path")
                exists = bool(check_path and self.file_manager.destination_exists(str(check_path)))
                return exists, "Verified path exists inside authorized folder." if exists else "Path was not found after action."
            if action_type == ActionType.FILE_DELETE:
                check_path = data.get("path")
                gone = bool(check_path and not self.file_manager.destination_exists(str(check_path)))
                return gone, "Verified target was removed." if gone else "Target still exists after deletion."
            if self.permissions.is_granted(self.permissions.required_permission(ActionType.CAPTURE_SCREEN)):
                snap = self.screen_service.capture()
                return True, f"Observed screen after action ({snap.width}x{snap.height}, window='{snap.active_window or 'unknown'}')."
            active = self.adapter.get_active_window()
            if action_type == ActionType.LAUNCH_APP:
                app_name = str(params.get("app_name") or (data.get("app") or {}).get("name") or "").lower()
                if active and app_name and app_name in (active.title + " " + active.app_name).lower():
                    return True, f"Verified active window is '{active.title}'."
                return False, "Window focus could not be verified without Observe Screen permission."
            return True, f"Verified state via active window '{active.title if active else 'none'}'."
        except Exception as exc:
            return False, f"Verification could not complete: {exc}"

    # --- Task Execution Engine ---

    def run_task(
        self,
        instruction: str,
        *,
        actions: list[dict[str, Any]] | None = None,
        use_ai_planner: bool = False,
        privacy_session: bool = False,
        allow_paid_once: bool = False,
        confirmed_approval_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute a structured plan step-by-step with verification, recovery, cancellation, and privacy isolation."""
        clean_instruction = (instruction or "").strip()
        if not clean_instruction:
            raise ValidationError("Task instruction cannot be empty.")
        if is_forbidden_security_bypass(clean_instruction):
            raise ValidationError(
                "Refused: SAYRON cannot bypass CAPTCHA, MFA, passwords, firewalls, or access controls."
            )

        with self._lock:
            if self._stop_event.is_set() or self._state == OperatorState.EMERGENCY_STOPPED:
                raise EmergencyStopActiveError(
                    "Emergency Stop is active. Reset Emergency Stop before running tasks."
                )
            if self._state != OperatorState.ACTIVE:
                raise OperatorError(
                    "Connect and click Start Control before running a computer task.",
                    code="control_not_active",
                    http_status=409,
                )

        if actions:
            plan: list[PlannedAction] = []
            for raw in actions[:20]:
                atype, sparams = validate_action_payload(
                    str(raw.get("action_type") or ""),
                    raw.get("params") if isinstance(raw.get("params"), dict) else {},
                )
                plan.append(
                    PlannedAction(
                        action_id=str(raw.get("action_id") or f"act-{uuid.uuid4().hex[:8]}"),
                        action_type=atype,
                        params=sparams,
                        description=str(raw.get("description") or atype.value)[:200],
                        verify_after=bool(raw.get("verify_after", True)),
                        expected_window_title=str(raw.get("expected_window_title") or "")[:160],
                    )
                )
        else:
            plan = self.planner.plan_instruction(
                clean_instruction,
                use_ai=use_ai_planner,
                allow_paid_once=allow_paid_once,
            )

        task_id = f"task-{uuid.uuid4().hex[:10]}"
        cancel_event = threading.Event()
        task = OperatorTask(
            task_id=task_id,
            instruction=redact_sensitive_text(clean_instruction)[:300],
            status=TaskStatus.RUNNING,
            privacy_session=privacy_session,
            plan=list(plan),
            incomplete_actions=list(plan),
        )
        with self._lock:
            self._tasks[task_id] = task
            self._task_cancel_events[task_id] = cancel_event
            self._active_task_id = task_id

        self._log_activity(
            "task_started",
            "info",
            f"Started computer task ({len(plan)} step(s)): {task.instruction}",
            task_id=task_id,
            privacy_session=privacy_session,
        )

        remaining = list(plan)
        try:
            for step in plan:
                if self._stop_event.is_set() or cancel_event.is_set():
                    task.status = TaskStatus.CANCELLED
                    task.error_message = (
                        "Emergency Stop activated."
                        if self._stop_event.is_set()
                        else "Task cancelled by user."
                    )
                    break

                try:
                    result = self.execute_action(
                        step.action_type,
                        step.params,
                        description=step.description,
                        approval_id=confirmed_approval_id,
                        expected_window_title=step.expected_window_title,
                        privacy_session=privacy_session,
                        allow_paid_once=allow_paid_once,
                        task_id=task_id,
                        verify_after=step.verify_after,
                        cancel_event=cancel_event,
                        action_id=step.action_id,
                    )
                    confirmed_approval_id = None  # consume only on first eligible step
                    task.completed_actions.append(result)
                    remaining = remaining[1:]
                except ConfirmationRequiredError as exc:
                    task.status = TaskStatus.AWAITING_APPROVAL
                    task.pending_approval_id = exc.approval.approval_id
                    task.error_message = exc.message
                    break
                except EmergencyStopActiveError as exc:
                    task.status = TaskStatus.CANCELLED
                    task.error_message = exc.message
                    break
                except OperatorError as exc:
                    task.completed_actions.append(
                        ActionResult(
                            action_id=step.action_id,
                            action_type=step.action_type,
                            ok=False,
                            message=exc.message,
                            error_code=exc.code,
                        )
                    )
                    task.status = TaskStatus.PARTIAL if any(r.ok for r in task.completed_actions) else TaskStatus.FAILED
                    task.error_message = exc.message
                    break

            task.incomplete_actions = remaining
            if task.status == TaskStatus.RUNNING:
                task.status = TaskStatus.COMPLETED
            task.updated_at = utc_now_iso()
        finally:
            with self._lock:
                if self._active_task_id == task_id:
                    self._active_task_id = None
            if privacy_session:
                # Never retain privacy task details inside the engine after returning response.
                with self._lock:
                    self._tasks.pop(task_id, None)
                    self._task_cancel_events.pop(task_id, None)

        self._log_activity(
            "task_completed",
            "info" if task.status == TaskStatus.COMPLETED else "warning",
            f"Task finished with status '{task.status.value}' ({sum(1 for r in task.completed_actions if r.ok)}/{len(plan)} succeeded).",
            task_id=task_id,
            privacy_session=privacy_session,
        )
        return task.to_dict()

    def cancel_task(self, task_id: str, *, privacy_session: bool = False) -> dict[str, Any]:
        with self._lock:
            ev = self._task_cancel_events.get(task_id)
            if ev is not None:
                ev.set()
            task = self._tasks.get(task_id)
            if task is None:
                raise OperatorError(f"Task not found: {task_id}", code="task_not_found", http_status=404)
            if task.status in {TaskStatus.PENDING, TaskStatus.RUNNING, TaskStatus.AWAITING_APPROVAL}:
                task.status = TaskStatus.CANCELLED
                task.pending_approval_id = None
                task.error_message = "Task cancelled by user."
                task.updated_at = utc_now_iso()
            if self._active_task_id == task_id:
                self._active_task_id = None
        self._safe_release_inputs()
        self._log_activity(
            "task_cancelled",
            "warning",
            f"Cancelled task {task_id}.",
            task_id=task_id,
            privacy_session=privacy_session,
        )
        return task.to_dict()

    # --- Status Snapshot ---

    def get_status(self) -> dict[str, Any]:
        caps = self.adapter.get_capabilities()
        active_window: dict[str, Any] | None = None
        if self.permissions.is_granted(self.permissions.required_permission(ActionType.LIST_WINDOWS)) and self._state != OperatorState.DISCONNECTED:
            try:
                win = self.adapter.get_active_window()
                active_window = win.to_dict() if win is not None else None
            except Exception:
                active_window = None

        latest_snap = self.screen_service.get_latest_snapshot()
        with self._lock:
            active_task = (
                self._tasks[self._active_task_id].to_dict()
                if self._active_task_id and self._active_task_id in self._tasks
                else None
            )
            recent_tasks = [t.to_dict() for t in list(self._tasks.values())[-5:]][::-1]
            state = self._state.value
            emergency_stopped = self._stop_event.is_set() or self._state == OperatorState.EMERGENCY_STOPPED

        return {
            "state": state,
            "emergency_stopped": emergency_stopped,
            "capabilities": caps.to_dict(),
            "permissions": self.permissions.get_all(),
            "allowed_roots": self.file_manager.get_allowed_roots(),
            "active_window": active_window,
            "active_task": active_task,
            "recent_tasks": recent_tasks,
            "latest_snapshot": latest_snap.to_dict(include_image_size=True) if latest_snap else None,
            "pending_approvals": [a.to_dict() for a in self.permissions.list_pending_approvals()],
            "recent_activity": self.get_activity(25),
        }
