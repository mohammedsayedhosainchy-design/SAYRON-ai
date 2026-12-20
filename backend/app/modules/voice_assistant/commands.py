"""Deliberate voice command intent detection & Computer Operator authorization guard."""

from __future__ import annotations

import re

from app.modules.computer_operator.permissions import is_forbidden_security_bypass
from app.modules.voice_assistant.types import VoiceCommandMatch

_EMERGENCY_STOP_RE = re.compile(
    r"\b(emergency\s+stop|stop\s+everything|halt\s+computer|kill\s+automation)\b|"
    r"(ইমার্জেন্সি\s*স্টপ|জরুরি\s*বন্ধ|সব\s*বন্ধ\s*করো)",
    re.IGNORECASE,
)

_LIST_APPS_RE = re.compile(
    r"\b(list|show|discover)\s+(installed\s+)?(apps|applications|programs)\b|"
    r"(অ্যাপ\s*তালিকা|অ্যাপগুলো\s*দেখাও)",
    re.IGNORECASE,
)

_LIST_WINDOWS_RE = re.compile(
    r"\b(list|show)\s+(open\s+)?windows\b|"
    r"(উইন্ডো\s*তালিকা|খোলা\s*উইন্ডো)",
    re.IGNORECASE,
)

_CAPTURE_SCREEN_RE = re.compile(
    r"\b(take\s+a?\s*screenshot|capture\s+(the\s+)?screen|look\s+at\s+(my\s+)?screen)\b|"
    r"(স্ক্রিনশট\s*নাও|স্ক্রিন\s*দেখো)",
    re.IGNORECASE,
)

_OPEN_BROWSER_RE = re.compile(
    r"\b(open|launch)\s+(chrome|google\s+chrome|edge|microsoft\s+edge)\b",
    re.IGNORECASE,
)

_OPEN_APP_RE = re.compile(
    r"\b(open|launch)\s+(notepad|calculator|explorer|paint|settings)\b",
    re.IGNORECASE,
)

_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)


def detect_computer_intent(transcript: str) -> VoiceCommandMatch | None:
    """Detect allowlisted Computer Operator voice commands in English or Bengali.

    Returns None for normal conversational queries.
    """
    clean = (transcript or "").strip()
    if not clean:
        return None
    if is_forbidden_security_bypass(clean):
        return VoiceCommandMatch(
            intent="forbidden_bypass",
            action_type="",
            params={},
            description="Refused security bypass voice command.",
            is_emergency_stop=False,
            requires_computer_permission=True,
        )

    if _EMERGENCY_STOP_RE.search(clean):
        return VoiceCommandMatch(
            intent="emergency_stop",
            action_type="emergency_stop",
            params={},
            description="Emergency Stop triggered by authorized voice command.",
            is_emergency_stop=True,
            requires_computer_permission=False,
        )

    if _LIST_APPS_RE.search(clean):
        return VoiceCommandMatch(
            intent="list_apps",
            action_type="list_apps",
            params={},
            description="Discover installed applications via voice command.",
        )

    if _LIST_WINDOWS_RE.search(clean):
        return VoiceCommandMatch(
            intent="list_windows",
            action_type="list_windows",
            params={},
            description="List open windows via voice command.",
        )

    if _CAPTURE_SCREEN_RE.search(clean):
        return VoiceCommandMatch(
            intent="capture_screen",
            action_type="capture_screen",
            params={},
            description="Capture screen with Observe Screen permission.",
        )

    browser_match = _OPEN_BROWSER_RE.search(clean)
    if browser_match:
        raw_browser = browser_match.group(2).lower()
        browser = "edge" if "edge" in raw_browser else "chrome"
        url_match = _URL_RE.search(clean)
        params: dict[str, str] = {"browser": browser}
        if url_match:
            params["url"] = url_match.group(0)
        return VoiceCommandMatch(
            intent="open_browser",
            action_type="browser_open",
            params=params,
            description=f"Open {browser.title()} via authorized voice command.",
        )

    app_match = _OPEN_APP_RE.search(clean)
    if app_match:
        app_name = app_match.group(2).strip().title()
        return VoiceCommandMatch(
            intent="launch_app",
            action_type="launch_app",
            params={"app_name": app_name},
            description=f"Launch {app_name} via authorized voice command.",
        )

    return None
