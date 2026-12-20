"""Provider-independent types and structured error hierarchy for Stage 4 Core AI Brain."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Role = Literal["user", "assistant", "system"]
IntentCategory = Literal[
    "general_chat",
    "research",
    "coding",
    "writing",
    "business_automation",
    "file_analysis",
    "computer_control",
    "creative_media",
]


@dataclass(frozen=True)
class ChatTurn:
    role: Role
    content: str


@dataclass(frozen=True)
class IntentResult:
    category: IntentCategory
    confidence: float
    rationale: str


@dataclass(frozen=True)
class TaskDescription:
    intent: IntentCategory
    summary: str
    needs_reasoning: bool
    needs_coding: bool
    needs_future_tools: bool
    privacy_sensitive: bool
    agent_mode: bool
    suggested_thinking_level: Literal["minimal", "low", "medium", "high"] = "medium"

    def to_dict(self) -> dict[str, object]:
        return {
            "intent": self.intent,
            "summary": self.summary,
            "needs_reasoning": self.needs_reasoning,
            "needs_coding": self.needs_coding,
            "needs_future_tools": self.needs_future_tools,
            "privacy_sensitive": self.privacy_sensitive,
            "agent_mode": self.agent_mode,
            "suggested_thinking_level": self.suggested_thinking_level,
        }


@dataclass(frozen=True)
class ProviderCapabilities:
    streaming: bool = True
    system_instruction: bool = True
    max_context_tokens: int = 16000
    supports_local_offline: bool = False
    supports_vision: bool = False
    supports_audio_input: bool = False
    supports_audio_output: bool = False


@dataclass(frozen=True)
class AIRequest:
    messages: tuple[ChatTurn, ...]
    system_instruction: str
    model: str | None = None
    stream: bool = False
    thinking_level: Literal["minimal", "low", "medium", "high"] | None = None
    task: TaskDescription | None = None


@dataclass(frozen=True)
class AIResponse:
    text: str
    provider_id: str
    model: str
    finish_reason: str = "stop"
    estimated_input_tokens: int = 0
    estimated_output_tokens: int = 0


@dataclass(frozen=True)
class StreamChunk:
    kind: Literal["delta", "done"]
    text: str = ""
    provider_id: str = ""
    model: str = ""
    finish_reason: str = ""


class CoreBrainError(Exception):
    """Base error for Stage 4 Core AI Brain with safe user-facing messages."""

    code: str = "ai_error"
    http_status: int = 502

    def __init__(self, message: str, *, provider_id: str = "", code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.provider_id = provider_id
        if code:
            self.code = code


class MissingConfigError(CoreBrainError):
    code = "provider_not_configured"
    http_status = 503


class AuthError(CoreBrainError):
    code = "provider_auth_error"
    http_status = 401


class RateLimitError(CoreBrainError):
    code = "provider_rate_limited"
    http_status = 429


class ContextLengthError(CoreBrainError):
    code = "context_length_exceeded"
    http_status = 400


class NetworkError(CoreBrainError):
    code = "provider_network_error"
    http_status = 502


class ProviderError(CoreBrainError):
    code = "provider_error"
    http_status = 502


class PaidApprovalRequiredError(CoreBrainError):
    code = "paid_api_approval_required"
    http_status = 403


class GenerationCancelledError(CoreBrainError):
    code = "generation_cancelled"
    http_status = 499


@dataclass(frozen=True)
class ProviderStatus:
    id: str
    name: str
    tier: str
    enabled: bool
    configured: bool
    selectable_now: bool
    reason: str
    is_paid: bool
    capabilities: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "tier": self.tier,
            "enabled": self.enabled,
            "configured": self.configured,
            "selectable_now": self.selectable_now,
            "reason": self.reason,
            "is_paid": self.is_paid,
            "capabilities": self.capabilities,
        }
