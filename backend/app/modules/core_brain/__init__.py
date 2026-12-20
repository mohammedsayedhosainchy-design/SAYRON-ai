"""Core AI Brain and Orchestrator (Stage 4 active)."""

from app.modules.core_brain.context import ContextManager, PreparedContext, estimate_tokens
from app.modules.core_brain.identity import IdentityConfig, SAYRON_CORE_IDENTITY, build_system_instruction
from app.modules.core_brain.intent import build_task_description, classify_intent
from app.modules.core_brain.orchestrator import ChatTurnResult, CoreAIBrain
from app.modules.core_brain.providers import (
    AIProvider,
    GeminiProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    ProviderRegistry,
    build_default_providers,
)

__all__ = [
    "AIProvider",
    "ChatTurnResult",
    "ContextManager",
    "CoreAIBrain",
    "GeminiProvider",
    "IdentityConfig",
    "OllamaProvider",
    "OpenAICompatibleProvider",
    "PreparedContext",
    "ProviderRegistry",
    "SAYRON_CORE_IDENTITY",
    "build_default_providers",
    "build_system_instruction",
    "build_task_description",
    "classify_intent",
    "estimate_tokens",
]
