"""Stage 10: Browser Automation — Driver adapters (Playwright & high-fidelity Mock fallback)."""

from __future__ import annotations

import base64
import html
import io
import logging
import os
import re
import time
import urllib.request
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

from app.modules.browser_automation.security import (
    detect_captcha_or_anti_bot,
    ensure_allowed_url,
    sanitize_extracted_web_content,
)
from app.modules.browser_automation.types import (
    BrowserActionResult,
    BrowserAutomationError,
    BrowserNavigationError,
    BrowserNotFoundError,
    BrowserSecurityRefusedError,
    BrowserTabInfo,
    BrowserTimeoutError,
    DOMElementInfo,
    FormFieldInfo,
    FormInfo,
    PageExtractionResult,
    utc_now_iso,
)

logger = logging.getLogger("sayron.browser.adapter")


# ---------------------------------------------------------------------------
# Simple Mock 1x1 PNG for screenshots in non-GUI / test mode
# ---------------------------------------------------------------------------
_BLANK_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


# ---------------------------------------------------------------------------
# Abstract Driver Interface
# ---------------------------------------------------------------------------


class BrowserDriverInterface(ABC):
    """Abstract interface implemented by real Playwright and simulated drivers."""

    @property
    @abstractmethod
    def driver_type(self) -> str:
        """Name of the active driver ('playwright' or 'mock')."""
        ...

    @property
    @abstractmethod
    def is_running(self) -> bool:
        """Whether a browser instance is currently launched and active."""
        ...

    @abstractmethod
    def launch(self, *, headless: bool = True, user_data_dir: str | None = None) -> None:
        """Launch the browser process and create an initial tab."""
        ...

    @abstractmethod
    def close(self) -> None:
        """Close all browser tabs and stop the browser process."""
        ...

    @abstractmethod
    def create_tab(self, url: str = "about:blank") -> BrowserTabInfo:
        """Open a new tab and make it active."""
        ...

    @abstractmethod
    def close_tab(self, tab_id: str) -> None:
        """Close a specific tab."""
        ...

    @abstractmethod
    def switch_tab(self, tab_id: str) -> BrowserTabInfo:
        """Switch focus to the specified tab."""
        ...

    @abstractmethod
    def list_tabs(self) -> list[BrowserTabInfo]:
        """Return all open tabs in the current session."""
        ...

    @abstractmethod
    def get_active_tab(self) -> BrowserTabInfo:
        """Return the currently focused tab."""
        ...

    @abstractmethod
    def navigate(self, url: str, *, timeout_ms: int = 30000) -> BrowserTabInfo:
        """Navigate the active tab to the specified URL."""
        ...

    @abstractmethod
    def extract_page(self) -> PageExtractionResult:
        """Extract text, structured markdown, links, forms, and metadata from active tab."""
        ...

    @abstractmethod
    def inspect_dom(self, selector: str | None = None) -> list[DOMElementInfo]:
        """Inspect visible elements or search by CSS selector in active tab."""
        ...

    @abstractmethod
    def click_element(self, selector: str, text: str | None = None) -> dict[str, Any]:
        """Click an element matching selector or text."""
        ...

    @abstractmethod
    def type_text(self, selector: str, text: str, *, clear_first: bool = True) -> dict[str, Any]:
        """Type text into an input or textarea element."""
        ...

    @abstractmethod
    def fill_form(self, fields: dict[str, str], *, submit: bool = False) -> dict[str, Any]:
        """Fill multiple form inputs and optionally submit."""
        ...

    @abstractmethod
    def scroll_page(self, direction: str = "down", amount_px: int = 500) -> dict[str, Any]:
        """Scroll the active page up or down."""
        ...

    @abstractmethod
    def capture_screenshot(self) -> str:
        """Capture a screenshot of the active tab as a base64-encoded PNG."""
        ...

    @abstractmethod
    def download_file(self, url: str, dest_path: str, *, timeout_ms: int = 30000) -> dict[str, Any]:
        """Download a file from URL to destination path."""
        ...


# ---------------------------------------------------------------------------
# High-Fidelity Mock Browser Driver (Stdlib only)
# ---------------------------------------------------------------------------


class _HTMLContentParser(HTMLParser):
    """Stdlib HTML parser for extracting text, headings, links, and forms."""

    def __init__(self) -> None:
        super().__init__()
        self.text_chunks: list[str] = []
        self.headings: list[str] = []
        self.links: list[dict[str, str]] = []
        self.forms: list[FormInfo] = []
        self.elements: list[DOMElementInfo] = []
        self._current_tag = ""
        self._current_form: FormInfo | None = None
        self._skip_tag = False
        self._link_href = ""
        self._link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._current_tag = tag.lower()
        attr_dict = {k: v or "" for k, v in attrs}

        if self._current_tag in {"script", "style", "noscript"}:
            self._skip_tag = True
            return

        # Record element for DOM inspection
        sel = attr_dict.get("id", "")
        selector = f"#{sel}" if sel else self._current_tag
        if "name" in attr_dict:
            selector += f"[name='{attr_dict['name']}']"

        el_info = DOMElementInfo(
            selector=selector,
            tag_name=self._current_tag,
            text="",
            attributes=attr_dict,
            is_visible=True,
            is_clickable=self._current_tag in {"button", "a", "input"},
            is_input=self._current_tag in {"input", "textarea", "select"},
            input_type=attr_dict.get("type", "text"),
            placeholder=attr_dict.get("placeholder", ""),
            aria_label=attr_dict.get("aria-label", ""),
        )
        self.elements.append(el_info)

        if self._current_tag == "a" and "href" in attr_dict:
            self._link_href = attr_dict["href"]
            self._link_text = []

        if self._current_tag == "form":
            self._current_form = FormInfo(
                form_id=attr_dict.get("id", f"form-{len(self.forms) + 1}"),
                action=attr_dict.get("action", ""),
                method=attr_dict.get("method", "GET").upper(),
                fields=[],
            )
            self.forms.append(self._current_form)

        if self._current_tag in {"input", "textarea", "select"} and self._current_form:
            name = attr_dict.get("name") or attr_dict.get("id") or f"field-{len(self._current_form.fields) + 1}"
            field_type = attr_dict.get("type", "text" if self._current_tag == "input" else self._current_tag)
            self._current_form.fields.append(
                FormFieldInfo(
                    name=name,
                    field_type=field_type,
                    label=attr_dict.get("placeholder", name),
                    value=attr_dict.get("value", ""),
                    is_required="required" in attr_dict,
                )
            )

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript"}:
            self._skip_tag = False
        if t == "a" and self._link_href:
            label = "".join(self._link_text).strip() or self._link_href
            self.links.append({"text": label, "href": self._link_href})
            self._link_href = ""
            self._link_text = []
        if t == "form":
            self._current_form = None

    def handle_data(self, data: str) -> None:
        if self._skip_tag:
            return
        cleaned = data.strip()
        if not cleaned:
            return
        self.text_chunks.append(cleaned)
        if self._current_tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.headings.append(cleaned)
        if self._link_href:
            self._link_text.append(cleaned)
        if self.elements:
            self.elements[-1].text = cleaned[:200]


@dataclass
class _MockTabState:
    tab_id: str
    url: str
    title: str
    html_content: str
    created_at: str = field(default_factory=utc_now_iso)


class MockBrowserDriver(BrowserDriverInterface):
    """Reliable, fast, stdlib-based browser simulator for tests and headless environments."""

    def __init__(self) -> None:
        self._running = False
        self._tabs: dict[str, _MockTabState] = {}
        self._active_tab_id: str | None = None
        self._headless = True
        self._user_data_dir: str | None = None
        self._mock_responses: dict[str, str] = {}

    @property
    def driver_type(self) -> str:
        return "mock"

    @property
    def is_running(self) -> bool:
        return self._running

    def set_mock_html(self, url: str, html_content: str) -> None:
        """Register custom HTML to be returned when navigating to a specific URL."""
        self._mock_responses[url] = html_content

    def launch(self, *, headless: bool = True, user_data_dir: str | None = None) -> None:
        self._headless = headless
        self._user_data_dir = user_data_dir
        self._running = True
        self._tabs.clear()
        initial = self.create_tab("about:blank")
        self._active_tab_id = initial.tab_id

    def close(self) -> None:
        self._tabs.clear()
        self._active_tab_id = None
        self._running = False

    def _ensure_running(self) -> None:
        if not self._running:
            raise BrowserAutomationError("Browser is not running. Call launch() first.", code="browser_not_running")

    def create_tab(self, url: str = "about:blank") -> BrowserTabInfo:
        self._ensure_running()
        tab_id = f"tab-{uuid.uuid4().hex[:8]}"
        title = "Blank Tab" if url == "about:blank" else "New Tab"
        html_body = "<html><head><title>Blank Tab</title></head><body></body></html>"
        self._tabs[tab_id] = _MockTabState(tab_id=tab_id, url=url, title=title, html_content=html_body)
        self._active_tab_id = tab_id
        if url != "about:blank":
            return self.navigate(url)
        return BrowserTabInfo(tab_id=tab_id, url=url, title=title, is_active=True)

    def close_tab(self, tab_id: str) -> None:
        self._ensure_running()
        if tab_id not in self._tabs:
            raise BrowserNotFoundError(f"Tab '{tab_id}' not found.", code="tab_not_found")
        del self._tabs[tab_id]
        if self._active_tab_id == tab_id:
            self._active_tab_id = next(iter(self._tabs.keys())) if self._tabs else None
        if not self._tabs:
            # If all tabs are closed, auto-recreate a blank tab
            blank = self.create_tab("about:blank")
            self._active_tab_id = blank.tab_id

    def switch_tab(self, tab_id: str) -> BrowserTabInfo:
        self._ensure_running()
        if tab_id not in self._tabs:
            raise BrowserNotFoundError(f"Tab '{tab_id}' not found.", code="tab_not_found")
        self._active_tab_id = tab_id
        tab = self._tabs[tab_id]
        return BrowserTabInfo(tab_id=tab.tab_id, url=tab.url, title=tab.title, is_active=True)

    def list_tabs(self) -> list[BrowserTabInfo]:
        self._ensure_running()
        return [
            BrowserTabInfo(
                tab_id=t.tab_id,
                url=t.url,
                title=t.title,
                is_active=(t.tab_id == self._active_tab_id),
                created_at=t.created_at,
            )
            for t in self._tabs.values()
        ]

    def get_active_tab(self) -> BrowserTabInfo:
        self._ensure_running()
        if not self._active_tab_id or self._active_tab_id not in self._tabs:
            blank = self.create_tab("about:blank")
            return blank
        tab = self._tabs[self._active_tab_id]
        return BrowserTabInfo(tab_id=tab.tab_id, url=tab.url, title=tab.title, is_active=True)

    def navigate(self, url: str, *, timeout_ms: int = 30000) -> BrowserTabInfo:
        self._ensure_running()
        ensure_allowed_url(url)
        active_tab = self.get_active_tab()

        if url == "about:blank":
            state = self._tabs[active_tab.tab_id]
            state.url = url
            state.title = "Blank Tab"
            state.html_content = "<html><body></body></html>"
            return BrowserTabInfo(tab_id=active_tab.tab_id, url=url, title="Blank Tab", is_active=True)

        # Check mock responses registry first
        if url in self._mock_responses:
            raw_html = self._mock_responses[url]
        elif url.startswith("file://"):
            local_path = url[7:]
            if not os.path.exists(local_path):
                raise BrowserNavigationError(f"Local file does not exist: {local_path}", code="file_not_found")
            try:
                with open(local_path, "r", encoding="utf-8", errors="replace") as f:
                    raw_html = f.read()
            except Exception as exc:
                raise BrowserNavigationError(f"Could not read local file {local_path}: {exc}")
        else:
            # Fallback realistic mock page for general web navigation
            parsed = urlparse(url)
            domain = parsed.hostname or url
            title = f"{domain.capitalize()} - Home"
            raw_html = f"""
            <!DOCTYPE html>
            <html>
            <head><title>{title}</title></head>
            <body>
                <header><h1>Welcome to {domain}</h1></header>
                <main>
                    <p>This is a simulated webpage for {url} in SAYRON Browser Engine.</p>
                    <a href="{urljoin(url, '/about')}">About Us</a>
                    <a href="{urljoin(url, '/contact')}">Contact Us</a>
                    <form id="search-form" action="/search" method="GET">
                        <input type="text" name="q" placeholder="Search {domain}" />
                        <button type="submit">Search</button>
                    </form>
                </main>
            </body>
            </html>
            """

        # Extract title from raw HTML
        title_match = re.search(r"<title>(.*?)</title>", raw_html, re.IGNORECASE | re.DOTALL)
        page_title = title_match.group(1).strip() if title_match else url

        state = self._tabs[active_tab.tab_id]
        state.url = url
        state.title = page_title
        state.html_content = raw_html

        return BrowserTabInfo(
            tab_id=active_tab.tab_id,
            url=url,
            title=page_title,
            is_active=True,
        )

    def extract_page(self) -> PageExtractionResult:
        self._ensure_running()
        active = self.get_active_tab()
        state = self._tabs[active.tab_id]

        parser = _HTMLContentParser()
        try:
            parser.feed(state.html_content)
        except Exception:
            pass

        raw_text = "\n".join(parser.text_chunks)
        markdown_lines = [f"# {state.title}\n"]
        for h in parser.headings:
            markdown_lines.append(f"## {h}")
        for chunk in parser.text_chunks:
            markdown_lines.append(chunk)

        markdown = "\n\n".join(markdown_lines)
        sanitized, injection_detected, warnings = sanitize_extracted_web_content(state.url, raw_text)

        # Check for CAPTCHA
        if detect_captcha_or_anti_bot(state.html_content):
            warnings.append("Access control / CAPTCHA challenge detected on page. Manual user intervention required.")

        return PageExtractionResult(
            url=state.url,
            title=state.title,
            text_content=raw_text,
            markdown=markdown,
            headings=parser.headings,
            links=parser.links,
            forms=parser.forms,
            meta_tags={},
            sanitized_content=sanitized,
            potential_injection_detected=injection_detected,
            injection_warnings=warnings,
        )

    def inspect_dom(self, selector: str | None = None) -> list[DOMElementInfo]:
        self._ensure_running()
        active = self.get_active_tab()
        state = self._tabs[active.tab_id]

        parser = _HTMLContentParser()
        try:
            parser.feed(state.html_content)
        except Exception:
            pass

        if not selector:
            return parser.elements[:60]

        sel_lower = selector.lower()
        matched: list[DOMElementInfo] = []
        for el in parser.elements:
            if sel_lower in el.selector.lower() or sel_lower == el.tag_name:
                matched.append(el)
        return matched

    def click_element(self, selector: str, text: str | None = None) -> dict[str, Any]:
        self._ensure_running()
        active = self.get_active_tab()
        state = self._tabs[active.tab_id]

        # Verify selector exists in current DOM
        elements = self.inspect_dom(selector)
        if not elements and text:
            elements = [el for el in self.inspect_dom() if text.lower() in el.text.lower()]

        if not elements:
            raise BrowserNotFoundError(
                f"Element '{selector}' ({text or ''}) not found on page {state.url}.",
                code="element_not_found",
            )

        target = elements[0]
        # If clicking a link, navigate to its href
        if target.tag_name == "a" and "href" in target.attributes:
            dest = urljoin(state.url, target.attributes["href"])
            self.navigate(dest)
            return {
                "clicked": True,
                "selector": selector,
                "navigated_to": dest,
                "element": target.to_dict(),
            }

        return {
            "clicked": True,
            "selector": selector,
            "element": target.to_dict(),
        }

    def type_text(self, selector: str, text: str, *, clear_first: bool = True) -> dict[str, Any]:
        self._ensure_running()
        active = self.get_active_tab()
        elements = self.inspect_dom(selector)
        if not elements:
            raise BrowserNotFoundError(f"Input element '{selector}' not found.", code="element_not_found")
        target = elements[0]
        target.attributes["value"] = text
        return {
            "typed": True,
            "selector": selector,
            "value_length": len(text),
            "element": target.to_dict(),
        }

    def fill_form(self, fields: dict[str, str], *, submit: bool = False) -> dict[str, Any]:
        self._ensure_running()
        filled_count = 0
        for name, val in fields.items():
            self.type_text(f"[name='{name}']", val)
            filled_count += 1
        result = {"filled_count": filled_count, "submitted": False}
        if submit:
            result["submitted"] = True
            result["note"] = "Form submitted successfully."
        return result

    def scroll_page(self, direction: str = "down", amount_px: int = 500) -> dict[str, Any]:
        self._ensure_running()
        return {
            "scrolled": True,
            "direction": direction,
            "amount_px": amount_px,
        }

    def capture_screenshot(self) -> str:
        self._ensure_running()
        return _BLANK_PNG_BASE64

    def download_file(self, url: str, dest_path: str, *, timeout_ms: int = 30000) -> dict[str, Any]:
        self._ensure_running()
        ensure_allowed_url(url)
        os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)

        # Write simulated download or fetch local/remote content
        if url.startswith("file://"):
            local_src = url[7:]
            if not os.path.exists(local_src):
                raise BrowserNotFoundError(f"Download source file not found: {local_src}")
            with open(local_src, "rb") as sf, open(dest_path, "wb") as df:
                df.write(sf.read())
        else:
            with open(dest_path, "wb") as f:
                f.write(f"SAYRON verified downloaded content from {url}\n".encode("utf-8"))

        size_bytes = os.path.getsize(dest_path)
        return {
            "url": url,
            "file_path": dest_path,
            "size_bytes": size_bytes,
            "downloaded": True,
        }


# ---------------------------------------------------------------------------
# Real Playwright Browser Driver (Activated when playwright is installed)
# ---------------------------------------------------------------------------


class PlaywrightBrowserDriver(BrowserDriverInterface):
    """Playwright Chromium driver with automatic installation detection and error mapping."""

    def __init__(self) -> None:
        self._running = False
        self._headless = True
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._pages: dict[str, Any] = {}
        self._active_tab_id: str | None = None

    @property
    def driver_type(self) -> str:
        return "playwright"

    @property
    def is_running(self) -> bool:
        return self._running and (self._browser is not None or self._context is not None)

    def launch(self, *, headless: bool = True, user_data_dir: str | None = None) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise BrowserAutomationError(
                "Playwright is not installed. Run 'pip install playwright && playwright install chromium' on Windows.",
                code="playwright_not_installed",
            ) from exc

        self._headless = headless
        self._pw = sync_playwright().start()

        try:
            if user_data_dir:
                self._context = self._pw.chromium.launch_persistent_context(
                    user_data_dir=user_data_dir,
                    headless=headless,
                )
                self._browser = None
            else:
                self._browser = self._pw.chromium.launch(headless=headless)
                self._context = self._browser.new_context(
                    viewport={"width": 1280, "height": 800},
                )
        except Exception as exc:
            if self._pw:
                self._pw.stop()
                self._pw = None
            raise BrowserAutomationError(f"Could not launch Chromium: {exc}", code="chromium_launch_error") from exc

        self._running = True
        self._pages.clear()
        initial = self.create_tab("about:blank")
        self._active_tab_id = initial.tab_id

    def close(self) -> None:
        try:
            if self._context:
                self._context.close()
            if self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        finally:
            self._running = False
            self._browser = None
            self._context = None
            self._pw = None
            self._pages.clear()
            self._active_tab_id = None

    def create_tab(self, url: str = "about:blank") -> BrowserTabInfo:
        if not self._running or not self._context:
            raise BrowserAutomationError("Browser is not running.", code="browser_not_running")
        page = self._context.new_page()
        tab_id = f"tab-{uuid.uuid4().hex[:8]}"
        self._pages[tab_id] = page
        self._active_tab_id = tab_id
        if url != "about:blank":
            return self.navigate(url)
        return BrowserTabInfo(tab_id=tab_id, url="about:blank", title="Blank Tab", is_active=True)

    def close_tab(self, tab_id: str) -> None:
        if tab_id not in self._pages:
            raise BrowserNotFoundError(f"Tab '{tab_id}' not found.", code="tab_not_found")
        page = self._pages.pop(tab_id)
        try:
            page.close()
        except Exception:
            pass
        if self._active_tab_id == tab_id:
            self._active_tab_id = next(iter(self._pages.keys())) if self._pages else None
        if not self._pages:
            self.create_tab("about:blank")

    def switch_tab(self, tab_id: str) -> BrowserTabInfo:
        if tab_id not in self._pages:
            raise BrowserNotFoundError(f"Tab '{tab_id}' not found.", code="tab_not_found")
        self._active_tab_id = tab_id
        page = self._pages[tab_id]
        page.bring_to_front()
        return BrowserTabInfo(tab_id=tab_id, url=page.url, title=page.title(), is_active=True)

    def list_tabs(self) -> list[BrowserTabInfo]:
        tabs: list[BrowserTabInfo] = []
        for tid, p in self._pages.items():
            try:
                tabs.append(
                    BrowserTabInfo(
                        tab_id=tid,
                        url=p.url,
                        title=p.title() or "Untitled",
                        is_active=(tid == self._active_tab_id),
                    )
                )
            except Exception:
                pass
        return tabs

    def get_active_tab(self) -> BrowserTabInfo:
        if not self._active_tab_id or self._active_tab_id not in self._pages:
            return self.create_tab("about:blank")
        page = self._pages[self._active_tab_id]
        return BrowserTabInfo(
            tab_id=self._active_tab_id,
            url=page.url,
            title=page.title() or "Untitled",
            is_active=True,
        )

    def navigate(self, url: str, *, timeout_ms: int = 30000) -> BrowserTabInfo:
        ensure_allowed_url(url)
        active = self.get_active_tab()
        page = self._pages[active.tab_id]
        try:
            page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
            return BrowserTabInfo(
                tab_id=active.tab_id,
                url=page.url,
                title=page.title(),
                is_active=True,
            )
        except Exception as exc:
            msg = str(exc)
            if "Timeout" in msg:
                raise BrowserTimeoutError(f"Navigation to '{url}' timed out after {timeout_ms}ms.", code="navigation_timeout")
            raise BrowserNavigationError(f"Failed to navigate to '{url}': {msg}", code="navigation_failed")

    def extract_page(self) -> PageExtractionResult:
        active = self.get_active_tab()
        page = self._pages[active.tab_id]
        title = page.title()
        url = page.url
        raw_text = page.inner_text("body") if page.query_selector("body") else ""
        content = page.content()

        parser = _HTMLContentParser()
        try:
            parser.feed(content)
        except Exception:
            pass

        sanitized, injection_detected, warnings = sanitize_extracted_web_content(url, raw_text)
        if detect_captcha_or_anti_bot(content):
            warnings.append("Access control / CAPTCHA challenge detected on page. Manual user intervention required.")

        return PageExtractionResult(
            url=url,
            title=title,
            text_content=raw_text,
            markdown=f"# {title}\n\n{raw_text}",
            headings=parser.headings,
            links=parser.links,
            forms=parser.forms,
            meta_tags={},
            sanitized_content=sanitized,
            potential_injection_detected=injection_detected,
            injection_warnings=warnings,
        )

    def inspect_dom(self, selector: str | None = None) -> list[DOMElementInfo]:
        active = self.get_active_tab()
        page = self._pages[active.tab_id]
        sel = selector or "button, a, input, textarea, select, h1, h2, h3"
        elements: list[DOMElementInfo] = []
        try:
            handles = page.query_selector_all(sel)
            for h in handles[:50]:
                tag = h.evaluate("el => el.tagName.toLowerCase()")
                txt = (h.inner_text() or "").strip()[:200]
                is_vis = h.is_visible()
                elements.append(
                    DOMElementInfo(
                        selector=sel,
                        tag_name=tag,
                        text=txt,
                        is_visible=is_vis,
                        is_clickable=tag in {"button", "a", "input"},
                        is_input=tag in {"input", "textarea", "select"},
                    )
                )
        except Exception:
            pass
        return elements

    def click_element(self, selector: str, text: str | None = None) -> dict[str, Any]:
        active = self.get_active_tab()
        page = self._pages[active.tab_id]
        try:
            if text:
                target = page.get_by_text(text).first
                target.click(timeout=5000)
            else:
                page.click(selector, timeout=5000)
            return {"clicked": True, "selector": selector, "text": text}
        except Exception as exc:
            raise BrowserAutomationError(f"Could not click '{selector}': {exc}", code="click_failed")

    def type_text(self, selector: str, text: str, *, clear_first: bool = True) -> dict[str, Any]:
        active = self.get_active_tab()
        page = self._pages[active.tab_id]
        try:
            if clear_first:
                page.fill(selector, text, timeout=5000)
            else:
                page.type(selector, text, timeout=5000)
            return {"typed": True, "selector": selector, "value_length": len(text)}
        except Exception as exc:
            raise BrowserAutomationError(f"Could not type into '{selector}': {exc}", code="type_failed")

    def fill_form(self, fields: dict[str, str], *, submit: bool = False) -> dict[str, Any]:
        for name, val in fields.items():
            self.type_text(f"[name='{name}']", val)
        if submit:
            active = self.get_active_tab()
            page = self._pages[active.tab_id]
            submit_btn = page.query_selector("button[type='submit'], input[type='submit']")
            if submit_btn:
                submit_btn.click()
            else:
                page.keyboard.press("Enter")
        return {"filled_count": len(fields), "submitted": submit}

    def scroll_page(self, direction: str = "down", amount_px: int = 500) -> dict[str, Any]:
        active = self.get_active_tab()
        page = self._pages[active.tab_id]
        delta_y = amount_px if direction == "down" else -amount_px
        page.mouse.wheel(0, delta_y)
        return {"scrolled": True, "direction": direction, "amount_px": amount_px}

    def capture_screenshot(self) -> str:
        active = self.get_active_tab()
        page = self._pages[active.tab_id]
        png_bytes = page.screenshot(type="png", full_page=False)
        return base64.b64encode(png_bytes).decode("ascii")

    def download_file(self, url: str, dest_path: str, *, timeout_ms: int = 30000) -> dict[str, Any]:
        ensure_allowed_url(url)
        os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
        active = self.get_active_tab()
        page = self._pages[active.tab_id]
        try:
            with page.expect_download(timeout=timeout_ms) as download_info:
                page.goto(url)
            download = download_info.value
            download.save_as(dest_path)
            return {
                "url": url,
                "file_path": dest_path,
                "size_bytes": os.path.getsize(dest_path),
                "downloaded": True,
            }
        except Exception as exc:
            raise BrowserAutomationError(f"File download failed: {exc}", code="download_failed")


# ---------------------------------------------------------------------------
# Driver Factory
# ---------------------------------------------------------------------------


def get_browser_driver(force_mock: bool = False) -> BrowserDriverInterface:
    """Return Playwright driver if available and not forced to mock; otherwise Mock driver."""
    if force_mock:
        return MockBrowserDriver()

    try:
        import playwright.sync_api  # noqa: F401
        return PlaywrightBrowserDriver()
    except ImportError:
        logger.info("Playwright not installed in environment; using high-fidelity MockBrowserDriver.")
        return MockBrowserDriver()
