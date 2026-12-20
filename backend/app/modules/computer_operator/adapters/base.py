"""Abstract platform and browser adapter interfaces for Stage 8 Computer Operator Engine."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from app.modules.computer_operator.types import (
    AppInfo,
    OperatorCapabilities,
    ScreenSize,
    ScreenSnapshot,
    WindowInfo,
)


class ComputerPlatformAdapter(ABC):
    """Local OS automation boundary (implemented by WindowsPlatformAdapter and mocked in unit tests)."""

    @abstractmethod
    def get_capabilities(self) -> OperatorCapabilities:
        """Report honest OS/library readiness without faking availability."""

    @abstractmethod
    def get_screen_size(self) -> ScreenSize:
        """Return primary display pixel dimensions."""

    @abstractmethod
    def list_installed_apps(self) -> list[AppInfo]:
        """Discover installed applications safely."""

    @abstractmethod
    def launch_app(self, app: AppInfo) -> dict[str, Any]:
        """Launch a validated, discovered application using safe non-shell invocation."""

    @abstractmethod
    def list_windows(self) -> list[WindowInfo]:
        """Return currently visible top-level application windows."""

    @abstractmethod
    def get_active_window(self) -> WindowInfo | None:
        """Return the foreground window when available."""

    @abstractmethod
    def switch_window(self, window_id_or_title: str) -> WindowInfo:
        """Focus an existing application window."""

    @abstractmethod
    def close_window(self, window_id_or_title: str) -> dict[str, Any]:
        """Politely request closing a window (WM_CLOSE)."""

    @abstractmethod
    def capture_screen(self) -> ScreenSnapshot:
        """Capture the current screen into an in-memory PNG ScreenSnapshot."""

    @abstractmethod
    def mouse_move(self, x: int, y: int) -> None:
        """Move cursor to validated screen coordinates."""

    @abstractmethod
    def mouse_click(self, x: int, y: int, *, button: str = "left", double: bool = False) -> None:
        """Click or double-click at validated screen coordinates."""

    @abstractmethod
    def mouse_scroll(self, delta_y: int, *, x: int | None = None, y: int | None = None) -> None:
        """Scroll vertically at current or given coordinates."""

    @abstractmethod
    def mouse_drag(self, start_x: int, start_y: int, end_x: int, end_y: int) -> None:
        """Drag from start coordinates to end coordinates."""

    @abstractmethod
    def keyboard_type(self, text: str) -> None:
        """Type plain text into the active window."""

    @abstractmethod
    def keyboard_shortcut(self, keys: list[str]) -> None:
        """Press a validated key combination (e.g. ['ctrl', 'c'])."""

    @abstractmethod
    def keyboard_key(self, key: str) -> None:
        """Press a single navigation or control key (e.g. 'enter', 'tab', 'esc')."""

    @abstractmethod
    def release_all_inputs(self) -> None:
        """Emergency Stop safeguard: release any held mouse buttons or modifier keys."""


class BrowserAutomationAdapter(ABC):
    """Authorized browser automation interface for Chrome and Edge only."""

    @abstractmethod
    def supported_browsers(self) -> list[str]:
        """Return installed/supported browsers among ['chrome', 'edge']."""

    @abstractmethod
    def open_browser(self, browser: str, url: str = "") -> dict[str, Any]:
        """Launch Chrome or Edge safely with an optional validated http/https URL."""

    @abstractmethod
    def navigate(self, url: str) -> dict[str, Any]:
        """Navigate the active authorized tab to a validated http/https URL."""

    @abstractmethod
    def click_element(self, selector: str) -> dict[str, Any]:
        """Click a visible element matching a CSS selector or accessible label."""

    @abstractmethod
    def fill_field(self, selector: str, value: str) -> dict[str, Any]:
        """Fill a form field without bypassing authentication or logging secrets."""

    @abstractmethod
    def read_page_content(self, *, max_chars: int = 8000) -> dict[str, Any]:
        """Read visible text content from the current authorized page."""

    @abstractmethod
    def manage_tabs(self, operation: str, *, tab_index: int | None = None, url: str = "") -> dict[str, Any]:
        """List, open, switch, or close tabs in the authorized browser context."""

    @abstractmethod
    def download_file(self, url: str, target_path: str) -> dict[str, Any]:
        """Download a file from an authorized URL into an allowed local folder."""
