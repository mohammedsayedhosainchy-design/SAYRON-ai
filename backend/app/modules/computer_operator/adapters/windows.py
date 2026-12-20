"""Windows 10/11 local execution adapter with safe Win32/non-shell APIs and honest availability reporting."""

from __future__ import annotations

import ctypes
import importlib.util
import io
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from app.modules.computer_operator.adapters.base import (
    BrowserAutomationAdapter,
    ComputerPlatformAdapter,
)
from app.modules.computer_operator.types import (
    AppInfo,
    OperatorCapabilities,
    ScreenSize,
    ScreenSnapshot,
    UnsupportedPlatformError,
    ValidationError,
    WindowInfo,
    utc_now_iso,
)

_ALLOWED_BROWSERS = {
    "chrome": (
        "Google Chrome",
        (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ),
        ("chrome", "google-chrome"),
    ),
    "edge": (
        "Microsoft Edge",
        (
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ),
        ("msedge", "microsoft-edge"),
    ),
}

_ALLOWED_SHORTCUT_KEYS = {
    "ctrl",
    "control",
    "alt",
    "shift",
    "win",
    "super",
    "enter",
    "return",
    "tab",
    "esc",
    "escape",
    "space",
    "backspace",
    "delete",
    "home",
    "end",
    "pageup",
    "pagedown",
    "up",
    "down",
    "left",
    "right",
    "f1",
    "f2",
    "f3",
    "f4",
    "f5",
    "f6",
    "f7",
    "f8",
    "f9",
    "f10",
    "f11",
    "f12",
}

_MODIFIER_KEYS = ("ctrl", "alt", "shift", "win")
_UNSAVED_WORK_HINTS = ("*", "unsaved", "untitled", "notepad", "word", "excel", "visual studio code", "code -")
_MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024  # 50 MB safety cap


def _module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def validate_browser_url(raw_url: str) -> str:
    """Allow only safe http/https URLs; block javascript:, data:, file:, and invalid hosts."""
    url = (raw_url or "").strip()
    if not url:
        raise ValidationError("URL cannot be empty.")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValidationError(
            f"Unsupported URL scheme '{parsed.scheme or 'none'}'. Only http:// and https:// URLs are allowed."
        )
    if not parsed.netloc or not parsed.hostname:
        raise ValidationError("URL must include a valid hostname.")
    return url


def validate_download_url(raw_url: str) -> str:
    """Validate public http/https URL for downloads and block loopback/private/link-local addresses."""
    url = validate_browser_url(raw_url)
    parsed = urllib.parse.urlparse(url)
    hostname = (parsed.hostname or "").strip().lower()
    if hostname in {"localhost", "metadata.google.internal"}:
        raise ValidationError("Downloads from loopback or metadata hosts are blocked.")
    try:
        ip = ipaddress.ip_address(hostname)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValidationError("Downloads from private, loopback, or link-local IP ranges are blocked.")
    except ValueError:
        # Resolve DNS to guard against private/metadata IP resolution.
        try:
            infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
            for info in infos:
                addr = info[4][0]
                ip = ipaddress.ip_address(addr)
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                    raise ValidationError("Download target resolved to a blocked private/internal address.")
        except socket.gaierror as exc:
            raise ValidationError(f"Could not resolve download host '{hostname}'.") from exc
    return url


def normalize_key_name(key: str) -> str:
    clean = (key or "").strip().lower()
    if not clean:
        raise ValidationError("Key name cannot be empty.")
    if len(clean) == 1 and clean.isprintable():
        return clean
    if clean in _ALLOWED_SHORTCUT_KEYS:
        return "ctrl" if clean == "control" else ("esc" if clean == "escape" else clean)
    raise ValidationError(f"Unsupported key name: '{key}'.")


def _slugify_id(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug[:40] or uuid.uuid4().hex[:8]


def _discover_windows_browsers() -> dict[str, str]:
    found: dict[str, str] = {}
    for bid, (_label, win_paths, path_names) in _ALLOWED_BROWSERS.items():
        if sys.platform == "win32":
            for candidate in win_paths:
                if os.path.isfile(candidate):
                    found[bid] = candidate
                    break
        if bid not in found:
            for bin_name in path_names:
                located = shutil.which(bin_name)
                if located:
                    found[bid] = located
                    break
    return found


class WindowsPlatformAdapter(ComputerPlatformAdapter):
    """Windows 10/11 desktop automation adapter using Win32 APIs and optional open-source GUI libs.

    Honesty guarantee: on Linux/macOS or when optional Windows packages (mss, Pillow, pyautogui)
    are absent, methods raise UnsupportedPlatformError instead of simulating success.
    """

    def __init__(self) -> None:
        self._is_windows = sys.platform == "win32"

    def get_capabilities(self) -> OperatorCapabilities:
        has_mss = _module_available("mss")
        has_pil = _module_available("PIL")
        has_pyautogui = _module_available("pyautogui")
        has_playwright = _module_available("playwright")
        browsers = tuple(_discover_windows_browsers().keys())

        missing: list[str] = []
        if not (has_mss or has_pil):
            missing.append("mss (or Pillow) for screen capture")
        if not has_pyautogui:
            missing.append("pyautogui for mouse and keyboard control")
        if not has_playwright:
            missing.append("playwright for full DOM browser automation (open/launch works without it)")

        screen_capture_ok = self._is_windows and (has_mss or has_pil)
        gui_input_ok = self._is_windows and has_pyautogui
        window_ok = self._is_windows
        app_discovery_ok = self._is_windows
        browser_ok = bool(browsers) and has_playwright

        if not self._is_windows:
            notes = (
                "Running on a non-Windows host. Live Windows screen capture, window control, "
                "mouse, and keyboard execution are disabled until run on Windows 10 or later."
            )
        elif missing:
            notes = (
                "Running on Windows. Install optional packages listed in missing_dependencies "
                "for full screen capture, input control, and DOM browser automation."
            )
        else:
            notes = "Windows desktop automation dependencies are installed and ready."

        return OperatorCapabilities(
            platform=sys.platform,
            is_windows=self._is_windows,
            screen_capture_available=screen_capture_ok,
            gui_input_available=gui_input_ok,
            window_control_available=window_ok,
            app_discovery_available=app_discovery_ok,
            browser_automation_available=browser_ok,
            supported_browsers=browsers,
            missing_dependencies=tuple(missing),
            notes=notes,
        )

    def _require_windows(self, feature: str) -> None:
        if not self._is_windows:
            raise UnsupportedPlatformError(
                f"{feature} requires Windows 10 or later (current runtime: {sys.platform})."
            )

    def _require_pyautogui(self) -> Any:
        self._require_windows("Mouse and keyboard control")
        try:
            import pyautogui  # type: ignore[import-not-found]
        except ImportError as exc:
            raise UnsupportedPlatformError(
                "Mouse and keyboard control requires optional package 'pyautogui' on Windows."
            ) from exc
        pyautogui.FAILSAFE = True
        return pyautogui

    def get_screen_size(self) -> ScreenSize:
        self._require_windows("Screen size inspection")
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        width = int(user32.GetSystemMetrics(0))
        height = int(user32.GetSystemMetrics(1))
        return ScreenSize(width=max(1, width), height=max(1, height))

    def list_installed_apps(self) -> list[AppInfo]:
        self._require_windows("Installed application discovery")
        apps: dict[str, AppInfo] = {}

        # 1. Include discovered Chrome & Edge browsers.
        for bid, exe_path in _discover_windows_browsers().items():
            label = _ALLOWED_BROWSERS[bid][0]
            apps[bid] = AppInfo(app_id=bid, name=label, executable_path=exe_path, source="browser")

        # 2. Safe built-in Windows utilities on PATH.
        for app_name, binary in (
            ("Notepad", "notepad.exe"),
            ("Calculator", "calc.exe"),
            ("File Explorer", "explorer.exe"),
            ("Paint", "mspaint.exe"),
        ):
            located = shutil.which(binary)
            if located:
                aid = _slugify_id(app_name)
                apps.setdefault(aid, AppInfo(app_id=aid, name=app_name, executable_path=located, source="path"))

        # 3. Start Menu shortcuts (read-only traversal, no shell).
        start_dirs = [
            Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        ]
        for sdir in start_dirs:
            if not sdir.is_dir():
                continue
            for lnk in sdir.rglob("*.lnk"):
                if len(apps) >= 120:
                    break
                name = lnk.stem.strip()
                if not name or "uninstall" in name.lower():
                    continue
                aid = _slugify_id(name)
                apps.setdefault(aid, AppInfo(app_id=aid, name=name, executable_path=str(lnk), source="start_menu"))

        return sorted(apps.values(), key=lambda a: a.name.lower())

    def launch_app(self, app: AppInfo) -> dict[str, Any]:
        self._require_windows("Application launching")
        exe = Path(app.executable_path)
        if not exe.exists():
            raise ValidationError(f"Application path not found: '{app.executable_path}'.")
        if exe.suffix.lower() == ".lnk" and hasattr(os, "startfile"):
            os.startfile(str(exe))  # type: ignore[attr-defined]  # noqa: S606
            return {"app_id": app.app_id, "name": app.name, "launched": True}
        subprocess.Popen([str(exe)], shell=False)  # noqa: S603
        return {"app_id": app.app_id, "name": app.name, "launched": True}

    def list_windows(self) -> list[WindowInfo]:
        self._require_windows("Window enumeration")
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        fg_hwnd = int(user32.GetForegroundWindow())
        windows: list[WindowInfo] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = int(user32.GetWindowTextLengthW(hwnd))
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            lower = title.lower()
            may_unsaved = any(h in lower for h in _UNSAVED_WORK_HINTS)
            windows.append(
                WindowInfo(
                    window_id=str(int(hwnd)),
                    title=title,
                    app_name=title.split(" - ")[-1][:80] if " - " in title else title[:80],
                    process_id=int(pid.value) or None,
                    is_active=(int(hwnd) == fg_hwnd),
                    may_have_unsaved_work=may_unsaved,
                )
            )
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        return windows

    def get_active_window(self) -> WindowInfo | None:
        if not self._is_windows:
            return None
        for win in self.list_windows():
            if win.is_active:
                return win
        return None

    def _find_window(self, window_id_or_title: str) -> WindowInfo:
        needle = window_id_or_title.strip().lower()
        for win in self.list_windows():
            if win.window_id == window_id_or_title.strip() or needle in win.title.lower():
                return win
        raise ValidationError(f"Window not found: '{window_id_or_title}'.")

    def switch_window(self, window_id_or_title: str) -> WindowInfo:
        self._require_windows("Window switching")
        target = self._find_window(window_id_or_title)
        hwnd = int(target.window_id)
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return WindowInfo(
            window_id=target.window_id,
            title=target.title,
            app_name=target.app_name,
            process_id=target.process_id,
            is_active=True,
            may_have_unsaved_work=target.may_have_unsaved_work,
        )

    def close_window(self, window_id_or_title: str) -> dict[str, Any]:
        self._require_windows("Closing application windows")
        target = self._find_window(window_id_or_title)
        hwnd = int(target.window_id)
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE (polite close allowing save prompt)
        return {"window_id": target.window_id, "title": target.title, "close_requested": True}

    def capture_screen(self) -> ScreenSnapshot:
        self._require_windows("Screen capture")
        active = self.get_active_window()
        visible = tuple(w.title for w in self.list_windows()[:20])

        if _module_available("mss"):
            import mss  # type: ignore[import-not-found]
            import mss.tools  # type: ignore[import-not-found]

            with mss.mss() as sct:
                monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                shot = sct.grab(monitor)
                png_bytes = mss.tools.to_png(shot.rgb, shot.size)
                return ScreenSnapshot(
                    snapshot_id=f"scr-{uuid.uuid4().hex[:10]}",
                    captured_at=utc_now_iso(),
                    width=int(shot.width),
                    height=int(shot.height),
                    mime_type="image/png",
                    image_bytes=png_bytes,
                    active_window=active.title if active else "",
                    visible_windows=visible,
                )

        if _module_available("PIL"):
            from PIL import ImageGrab  # type: ignore[import-not-found]

            img = ImageGrab.grab()
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return ScreenSnapshot(
                snapshot_id=f"scr-{uuid.uuid4().hex[:10]}",
                captured_at=utc_now_iso(),
                width=int(img.width),
                height=int(img.height),
                mime_type="image/png",
                image_bytes=buf.getvalue(),
                active_window=active.title if active else "",
                visible_windows=visible,
            )

        raise UnsupportedPlatformError(
            "Screen capture requires optional package 'mss' or 'Pillow' on Windows."
        )

    def mouse_move(self, x: int, y: int) -> None:
        pyautogui = self._require_pyautogui()
        pyautogui.moveTo(x, y, duration=0.05)

    def mouse_click(self, x: int, y: int, *, button: str = "left", double: bool = False) -> None:
        pyautogui = self._require_pyautogui()
        if double:
            pyautogui.doubleClick(x=x, y=y, button=button)
        else:
            pyautogui.click(x=x, y=y, button=button)

    def mouse_scroll(self, delta_y: int, *, x: int | None = None, y: int | None = None) -> None:
        pyautogui = self._require_pyautogui()
        if x is not None and y is not None:
            pyautogui.moveTo(x, y)
        pyautogui.scroll(int(delta_y))

    def mouse_drag(self, start_x: int, start_y: int, end_x: int, end_y: int) -> None:
        pyautogui = self._require_pyautogui()
        pyautogui.moveTo(start_x, start_y)
        pyautogui.dragTo(end_x, end_y, duration=0.15, button="left")

    def keyboard_type(self, text: str) -> None:
        pyautogui = self._require_pyautogui()
        pyautogui.write(text, interval=0.01)

    def keyboard_shortcut(self, keys: list[str]) -> None:
        pyautogui = self._require_pyautogui()
        normalized = [normalize_key_name(k) for k in keys]
        pyautogui.hotkey(*normalized)

    def keyboard_key(self, key: str) -> None:
        pyautogui = self._require_pyautogui()
        pyautogui.press(normalize_key_name(key))

    def release_all_inputs(self) -> None:
        if not self._is_windows or not _module_available("pyautogui"):
            return
        try:
            import pyautogui  # type: ignore[import-not-found]

            for btn in ("left", "right", "middle"):
                try:
                    pyautogui.mouseUp(button=btn)
                except Exception:
                    pass
            for mod in _MODIFIER_KEYS:
                try:
                    pyautogui.keyUp(mod)
                except Exception:
                    pass
        except Exception:
            pass


class WindowsBrowserAdapter(BrowserAutomationAdapter):
    """Authorized Chrome & Edge browser adapter (Playwright when installed, safe launch fallback)."""

    def __init__(self) -> None:
        self._active_browser: str = ""
        self._tabs: list[str] = []

    def supported_browsers(self) -> list[str]:
        return list(_discover_windows_browsers().keys())

    def open_browser(self, browser: str, url: str = "") -> dict[str, Any]:
        clean_browser = (browser or "chrome").strip().lower()
        if clean_browser not in _ALLOWED_BROWSERS:
            raise ValidationError("Only 'chrome' and 'edge' browsers are supported.")
        found = _discover_windows_browsers()
        exe = found.get(clean_browser)
        if not exe:
            raise UnsupportedPlatformError(
                f"{_ALLOWED_BROWSERS[clean_browser][0]} is not installed on this system."
            )
        args = [exe]
        validated_url = ""
        if url.strip():
            validated_url = validate_browser_url(url)
            args.append(validated_url)
        subprocess.Popen(args, shell=False)  # noqa: S603
        self._active_browser = clean_browser
        if validated_url:
            self._tabs.append(validated_url)
        return {"browser": clean_browser, "url": validated_url, "opened": True}

    def navigate(self, url: str) -> dict[str, Any]:
        validated = validate_browser_url(url)
        target_browser = self._active_browser or (self.supported_browsers()[0] if self.supported_browsers() else "")
        if not target_browser:
            raise UnsupportedPlatformError("Neither Chrome nor Edge is available on this system.")
        return self.open_browser(target_browser, validated)

    def _require_playwright(self) -> None:
        if not _module_available("playwright"):
            raise UnsupportedPlatformError(
                "DOM interaction (click, fill, read page, tab switching) requires optional package 'playwright' on Windows."
            )

    def click_element(self, selector: str) -> dict[str, Any]:
        if not selector.strip():
            raise ValidationError("Element selector cannot be empty.")
        self._require_playwright()
        raise UnsupportedPlatformError(
            "Connect an authorized Chrome/Edge Playwright session on Windows to click DOM elements."
        )

    def fill_field(self, selector: str, value: str) -> dict[str, Any]:
        if not selector.strip():
            raise ValidationError("Field selector cannot be empty.")
        self._require_playwright()
        raise UnsupportedPlatformError(
            "Connect an authorized Chrome/Edge Playwright session on Windows to fill form fields."
        )

    def read_page_content(self, *, max_chars: int = 8000) -> dict[str, Any]:
        self._require_playwright()
        raise UnsupportedPlatformError(
            "Connect an authorized Chrome/Edge Playwright session on Windows to read active page DOM text."
        )

    def manage_tabs(self, operation: str, *, tab_index: int | None = None, url: str = "") -> dict[str, Any]:
        op = (operation or "list").strip().lower()
        if op not in {"list", "open", "switch", "close"}:
            raise ValidationError("Tab operation must be one of: list, open, switch, close.")
        if op == "list":
            return {"operation": "list", "tabs": list(self._tabs)}
        if op == "open":
            validated = validate_browser_url(url) if url.strip() else ""
            if validated:
                self.navigate(validated)
            return {"operation": "open", "tabs": list(self._tabs)}
        self._require_playwright()
        raise UnsupportedPlatformError(
            "Tab switch/close requires an active authorized Playwright browser session on Windows."
        )

    def download_file(self, url: str, target_path: str) -> dict[str, Any]:
        safe_url = validate_download_url(url)
        dest = Path(target_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(safe_url, headers={"User-Agent": "SAYRON-Desktop/1.0"})
        total = 0
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            with dest.open("wb") as fh:
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > _MAX_DOWNLOAD_BYTES:
                        raise ValidationError("Download exceeded the 50 MB safety limit.")
                    fh.write(chunk)
        return {"url": safe_url, "path": str(dest), "size_bytes": total, "downloaded": True}
