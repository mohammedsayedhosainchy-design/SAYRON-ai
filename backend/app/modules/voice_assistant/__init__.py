"""Stage 15 Advanced Voice Assistant module exports."""

from app.modules.voice_assistant.commands import detect_computer_intent
from app.modules.voice_assistant.providers import (
    LocalVoiceSpeechAdapter,
    VoiceSpeechAdapter,
    inspect_audio_providers,
)
from app.modules.voice_assistant.service import VoiceAssistantService
from app.modules.voice_assistant.types import (
    SUPPORTED_LANGUAGES,
    VoiceCapabilities,
    VoiceCapabilityError,
    VoiceCommandAuthError,
    VoiceCommandMatch,
    VoiceError,
    VoicePermissionError,
    VoiceProviderCapability,
    VoiceState,
    VoiceSynthesisResult,
    VoiceTranscriptionResult,
    VoiceUnavailableError,
    clamp_speed,
    clamp_volume,
    detect_text_language,
    normalize_language,
)

__all__ = [
    "SUPPORTED_LANGUAGES",
    "LocalVoiceSpeechAdapter",
    "VoiceAssistantService",
    "VoiceCapabilities",
    "VoiceCapabilityError",
    "VoiceCommandAuthError",
    "VoiceCommandMatch",
    "VoiceError",
    "VoicePermissionError",
    "VoiceProviderCapability",
    "VoiceSpeechAdapter",
    "VoiceState",
    "VoiceSynthesisResult",
    "VoiceTranscriptionResult",
    "VoiceUnavailableError",
    "clamp_speed",
    "clamp_volume",
    "detect_computer_intent",
    "detect_text_language",
    "inspect_audio_providers",
    "normalize_language",
]
