"""Local STT/TTS capability detection and fail-closed audio provider inspection for Stage 15."""

from __future__ import annotations

from abc import ABC, abstractmethod
import importlib.util
import sys
from typing import Any

from app.modules.core_brain.providers.registry import ProviderRegistry
from app.modules.voice_assistant.types import (
    VoiceCapabilities,
    VoiceProviderCapability,
    VoiceSynthesisResult,
    VoiceTranscriptionResult,
    VoiceUnavailableError,
    clamp_speed,
    clamp_volume,
    detect_text_language,
    normalize_language,
)


class VoiceSpeechAdapter(ABC):
    """Boundary for local speech-to-text / text-to-speech engines (mocked in unit tests)."""

    @abstractmethod
    def get_capabilities(self) -> VoiceCapabilities:
        """Report honest local speech engine availability."""

    @abstractmethod
    def transcribe(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/wav",
        language: str = "auto",
    ) -> VoiceTranscriptionResult:
        """Transcribe audio bytes locally without storing raw recordings."""

    @abstractmethod
    def synthesize(
        self,
        text: str,
        *,
        language: str = "en-US",
        voice_id: str = "",
        speed: float = 1.0,
        volume: float = 1.0,
    ) -> VoiceSynthesisResult:
        """Synthesize text into audio bytes locally."""


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


class LocalVoiceSpeechAdapter(VoiceSpeechAdapter):
    """Honest local speech adapter detecting optional Python/Windows speech packages.

    Never fabricates transcription or synthesis output when local engines are unavailable.
    """

    def get_capabilities(self) -> VoiceCapabilities:
        is_windows = sys.platform == "win32"
        has_faster_whisper = _has_module("faster_whisper")
        has_whisper = _has_module("whisper")
        has_pyttsx3 = _has_module("pyttsx3")
        has_sapi = is_windows and _has_module("win32com")
        has_wake = _has_module("openwakeword") or _has_module("pvporcupine")

        stt_engine = (
            "faster_whisper"
            if has_faster_whisper
            else ("whisper" if has_whisper else "none")
        )
        tts_engine = (
            "pyttsx3"
            if has_pyttsx3
            else ("windows_sapi" if has_sapi else "none")
        )

        missing: list[str] = []
        if stt_engine == "none":
            missing.append("faster-whisper (or openai-whisper) for offline STT")
        if tts_engine == "none":
            missing.append("pyttsx3 (or Windows SAPI / pywin32) for offline TTS")
        if not has_wake:
            missing.append("openwakeword (optional local wake-word engine)")

        notes = (
            "Browser Web Speech API and SpeechSynthesis handle Preview voice where supported; "
            "offline local Whisper STT and Windows TTS require installing the optional desktop packages on Windows 10/11."
        )
        if not is_windows:
            notes = (
                f"Running on {sys.platform}. Local Windows SAPI/desktop audio hooks are unavailable here; "
                "browser-side Web Speech API may still be used in Preview where supported."
            )

        return VoiceCapabilities(
            platform=sys.platform,
            is_windows=is_windows,
            local_stt_available=(stt_engine != "none"),
            local_stt_engine=stt_engine,
            local_tts_available=(tts_engine != "none"),
            local_tts_engine=tts_engine,
            local_wake_word_available=has_wake,
            browser_audio_fallback_supported=True,
            raw_audio_stored_by_default=False,
            missing_dependencies=tuple(missing),
            notes=notes,
        )

    def transcribe(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/wav",
        language: str = "auto",
    ) -> VoiceTranscriptionResult:
        caps = self.get_capabilities()
        if not caps.local_stt_available:
            raise VoiceUnavailableError(
                "Offline speech-to-text is not installed on this backend. "
                "Use browser speech recognition in Preview, or install 'faster-whisper' on Windows Desktop."
            )
        # Keep in-memory only; never persist raw microphone recordings.
        del audio_bytes, mime_type
        norm_lang = normalize_language(language)
        raise VoiceUnavailableError(
            f"Local STT package '{caps.local_stt_engine}' was detected, "
            f"but model weights must be configured locally for language '{norm_lang}' on Windows Desktop."
        )

    def synthesize(
        self,
        text: str,
        *,
        language: str = "en-US",
        voice_id: str = "",
        speed: float = 1.0,
        volume: float = 1.0,
    ) -> VoiceSynthesisResult:
        caps = self.get_capabilities()
        if not caps.local_tts_available:
            raise VoiceUnavailableError(
                "Offline text-to-speech is not installed on this backend. "
                "Browser SpeechSynthesis handles spoken playback where available, or install 'pyttsx3' on Windows Desktop."
            )
        resolved_lang = detect_text_language(text, language)
        safe_speed = clamp_speed(speed)
        safe_vol = clamp_volume(volume)
        raise VoiceUnavailableError(
            f"Local TTS engine '{caps.local_tts_engine}' requires active Windows audio hardware "
            f"verification (voice='{voice_id or 'default'}', lang='{resolved_lang}', speed={safe_speed:.2f}, volume={safe_vol:.2f})."
        )


def inspect_audio_providers(
    registry: ProviderRegistry | None,
    provider_configs: list[dict[str, Any]] | None = None,
) -> list[VoiceProviderCapability]:
    """Classify registered AI providers strictly by explicit audio capabilities (never assume text-only supports audio)."""
    if registry is None:
        return []
    cfg_by_id = {str(item.get("id") or ""): item for item in (provider_configs or [])}
    items: list[VoiceProviderCapability] = []
    for pid, provider in registry._providers.items():  # noqa: SLF001
        cfg = cfg_by_id.get(pid, {})
        caps = getattr(provider, "capabilities", None)
        audio_in = bool(getattr(caps, "supports_audio_input", False))
        audio_out = bool(getattr(caps, "supports_audio_output", False))
        enabled = bool(cfg.get("enabled", provider.tier != "optional-paid"))
        items.append(
            VoiceProviderCapability(
                provider_id=pid,
                name=provider.display_name,
                tier=provider.tier,
                configured=bool(provider.is_configured()),
                enabled=enabled,
                supports_audio_input=audio_in,
                supports_audio_output=audio_out,
                classification="audio_capable" if (audio_in or audio_out) else "text_only",
            )
        )
    return items
