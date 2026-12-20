"""Provider-independent AI adapter contract for SAYRON Core AI Brain."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Iterator

from app.modules.core_brain.types import AIRequest, AIResponse, ProviderCapabilities, StreamChunk


def redact_secret(text: str, secret: str | None) -> str:
    """Ensure a credential value can never appear inside an exception message or log line."""
    if not secret or len(secret) < 6 or not text:
        return text
    return text.replace(secret, "[REDACTED]")


class AIProvider(ABC):
    """Abstract interface implemented by all local and cloud model providers."""

    provider_id: str
    display_name: str
    tier: str  # "free-local" | "free-tier" | "optional-paid"
    is_paid: bool = False
    default_model: str = ""
    credential_ref: str = ""
    capabilities: ProviderCapabilities = ProviderCapabilities()

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True when required local URL or backend credential is present."""

    @abstractmethod
    def generate(
        self,
        request: AIRequest,
        *,
        cancel_event: threading.Event | None = None,
    ) -> AIResponse:
        """Generate a complete assistant response."""

    @abstractmethod
    def stream_generate(
        self,
        request: AIRequest,
        *,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[StreamChunk]:
        """Yield incremental assistant text deltas followed by a 'done' chunk."""
