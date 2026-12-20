"""Types, enums, and structured exceptions for Stage 15 Advanced Voice Assistant."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import re
from typing import Any

_BENGALI_SCRIPT_RE = re.compile(r"[\u0980-\u09FF]")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def detect_text_language(text: str, requested: str = "auto") -> str:
    """Detect Bengali vs English from script when language is 'auto'."""
    norm = (requested or "auto").strip()
    if norm and norm.lower() != "auto":
        return norm
    if _BENGALI_SCRIPT_RE.search(text or ""):
        return "bn-BD"
    return "en-US"


class VoiceState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    PAUSED = "paused"
    STOPPED = "stopped"
    ERROR = "error"


SUPPORTED_LANGUAGES: tuple[dict[str, str], ...] = (
    {"code": "auto", "label": "Auto-detect (English / বাংলা)"},
    {"code": "en-US", "label": "English (US)"},
    {"code": "en-GB", "label": "English (UK)"},
    {"code": "bn-BD", "label": "বাংলা (Bangladesh)"},
    {"code": "bn-IN", "label": "বাংলা (India)"},
)
SUPPORTED_LANGUAGE_CODES = frozenset(item["code"] for item in SUPPORTED_LANGUAGES)


def normalize_language(raw: str | None) -> str:
    clean = (raw or "auto").strip()
    if clean in SUPPORTED_LANGUAGE_CODES:
        return clean
    lower = clean.lower()
    if lower in {"bn", "bangla", "bengali"}:
        return "bn-BD"
    if lower in {"en", "english"}:
        return "en-US"
    return "auto"


def clamp_speed(value: float | int | None) -> float:
    try:
        num = float(value if value is not None else 1.0)
    except (TypeError, ValueError):
        return 1.0
    return max(0.5, min(num, 2.0))


def clamp_volume(value: float | int | None) -> float:
    try:
        num = float(value if value is not None else 1.0)
    except (TypeError, ValueError):
        return 1.0
    return max(0.0, min(num, 1.0))


# --- Structured Exceptions ---


class VoiceError(Exception):
    code: str = "voice_error"
    http_status: int = 400

    def __init__(self, message: str, *, code: str | None = None, http_status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if http_status is not None:
            self.http_status = http_status


class VoicePermissionError(VoiceError):
    code = "microphone_permission_required"
    http_status = 403


class VoiceUnavailableError(VoiceError):
    code = "voice_engine_unavailable"
    http_status = 501


class VoiceCapabilityError(VoiceError):
    code = "audio_capability_unsupported"
    http_status = 422


class VoiceCommandAuthError(VoiceError):
    code = "voice_command_not_authorized"
    http_status = 403


# --- Domain Dataclasses ---


@dataclass(frozen=True)
class VoiceProviderCapability:
    provider_id: str
    name: str
    tier: str
    configured: bool
    enabled: bool
    supports_audio_input: bool
    supports_audio_output: bool
    classification: str  # "audio_capable" | "text_only"

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "name": self.name,
            "tier": self.tier,
            "configured": self.configured,
            "enabled": self.enabled,
            "supports_audio_input": self.supports_audio_input,
            "supports_audio_output": self.supports_audio_output,
            "classification": self.classification,
        }


@dataclass(frozen=True)
class VoiceCapabilities:
    platform: str
    is_windows: bool
    local_stt_available: bool
    local_stt_engine: str
    local_tts_available: bool
    local_tts_engine: str
    local_wake_word_available: bool
    browser_audio_fallback_supported: bool
    raw_audio_stored_by_default: bool = False
    missing_dependencies: tuple[str, ...] = ()
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "is_windows": self.is_windows,
            "local_stt_available": self.local_stt_available,
            "local_stt_engine": self.local_stt_engine,
            "local_tts_available": self.local_tts_available,
            "local_tts_engine": self.local_tts_engine,
            "local_wake_word_available": self.local_wake_word_available,
            "browser_audio_fallback_supported": self.browser_audio_fallback_supported,
            "raw_audio_stored_by_default": self.raw_audio_stored_by_default,
            "missing_dependencies": list(self.missing_dependencies),
            "notes": self.notes,
        }


@dataclass(frozen=True)
class VoiceTranscriptionResult:
    text: str
    language: str
    engine: str
    processing_mode: str  # "local" | "cloud_audio" | "browser"
    contains_sensitive_redaction: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "language": self.language,
            "engine": self.engine,
            "processing_mode": self.processing_mode,
            "contains_sensitive_redaction": self.contains_sensitive_redaction,
        }


@dataclass(frozen=True)
class VoiceSynthesisResult:
    audio_bytes: bytes
    mime_type: str
    language: str
    voice_id: str
    speed: float
    volume: float
    engine: str
    processing_mode: str  # "local" | "cloud_audio" | "browser"

    def to_dict(self, *, include_base64: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "mime_type": self.mime_type,
            "byte_size": len(self.audio_bytes),
            "language": self.language,
            "voice_id": self.voice_id,
            "speed": self.speed,
            "volume": self.volume,
            "engine": self.engine,
            "processing_mode": self.processing_mode,
        }
        if include_base64 and self.audio_bytes:
            import base64

            payload["audio_base64"] = base64.b64encode(self.audio_bytes).decode("ascii")
        return payload


@dataclass(frozen=True)
class VoiceCommandMatch:
    intent: str
    action_type: str
    params: dict[str, Any]
    description: str
    is_emergency_stop: bool = False
    requires_computer_permission: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "action_type": self.action_type,
            "params": self.params,
            "description": self.description,
            "is_emergency_stop": self.is_emergency_stop,
            "requires_computer_permission": self.requires_computer_permission,
        }
