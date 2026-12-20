"""Honest Stage 5 model catalog and registry metadata.

Capabilities that are not confirmed for a model or custom endpoint are explicitly
represented as None ("unknown") rather than invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

DeploymentKind = Literal["local", "cloud"]


@dataclass(frozen=True)
class ModelEntry:
    provider_id: str
    provider_name: str
    provider_type: str  # "gemini" | "ollama" | "openai_compat" | "custom_openai_compat"
    model_id: str
    display_name: str
    context_window: int | None  # None => unknown
    streaming: bool | None  # None => unknown
    tool_calling: bool | None  # None => unknown
    deployment: DeploymentKind
    pricing_note: str
    is_default: bool = False
    is_custom: bool = False

    def to_dict(
        self,
        *,
        availability: str = "untested",
        configured: bool = False,
        enabled: bool = False,
    ) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "provider_name": self.provider_name,
            "provider_type": self.provider_type,
            "model_id": self.model_id,
            "display_name": self.display_name,
            "context_window": self.context_window,
            "streaming": self.streaming,
            "tool_calling": self.tool_calling,
            "deployment": self.deployment,
            "pricing_note": self.pricing_note,
            "is_default": self.is_default,
            "is_custom": self.is_custom,
            "enabled": enabled,
            "configured": configured,
            "availability": availability,
        }


# Only verified/known baseline metadata is populated here. Unknown values stay None.
KNOWN_MODEL_CATALOG: dict[str, dict[str, dict[str, Any]]] = {
    "ollama": {
        "llama3.2": {
            "display_name": "Llama 3.2 (Local Ollama)",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Runs locally on your PC (no API billing).",
        },
        "qwen2.5-coder": {
            "display_name": "Qwen 2.5 Coder (Local Ollama)",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Runs locally on your PC (no API billing).",
        },
        "deepseek-r1": {
            "display_name": "DeepSeek R1 (Local Ollama)",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Runs locally on your PC (no API billing).",
        },
    },
    "gemini": {
        "gemini-helium": {
            "display_name": "Gemini Helium",
            "context_window": None,
            "streaming": True,
            "tool_calling": True,
            "pricing_note": "Check current Google AI Studio quota/pricing for your key.",
        },
        "gemini-3.5-flash-lite": {
            "display_name": "Gemini 3.5 Flash-Lite",
            "context_window": None,
            "streaming": True,
            "tool_calling": True,
            "pricing_note": "Check current Google AI Studio quota/pricing for your key.",
        },
    },
    "groq": {
        "llama-3.3-70b-versatile": {
            "display_name": "Llama 3.3 70B Versatile (Groq)",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Subject to Groq free/paid quota limits; verify current pricing.",
        },
        "llama-3.1-8b-instant": {
            "display_name": "Llama 3.1 8B Instant (Groq)",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Subject to Groq free/paid quota limits; verify current pricing.",
        },
    },
    "openrouter": {
        "meta-llama/llama-3.3-70b-instruct:free": {
            "display_name": "Llama 3.3 70B Instruct (:free)",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Community :free route; verify OpenRouter availability & limits.",
        },
        "qwen/qwen3-coder:free": {
            "display_name": "Qwen 3 Coder (:free)",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Community :free route; verify OpenRouter availability & limits.",
        },
    },
    "deepseek": {
        "deepseek-chat": {
            "display_name": "DeepSeek Chat",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Optional paid API — blocked unless explicitly approved.",
        },
        "deepseek-reasoner": {
            "display_name": "DeepSeek Reasoner",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Optional paid API — blocked unless explicitly approved.",
        },
    },
    "qwen": {
        "qwen-plus": {
            "display_name": "Qwen Plus (Cloud)",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Optional paid API — blocked unless explicitly approved.",
        },
        "qwen-turbo": {
            "display_name": "Qwen Turbo (Cloud)",
            "context_window": None,
            "streaming": True,
            "tool_calling": None,
            "pricing_note": "Optional paid API — blocked unless explicitly approved.",
        },
    },
}


def build_model_registry(providers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build the truthful Stage 5 model registry from active SQLite provider configs."""
    entries: list[dict[str, Any]] = []

    for provider in providers:
        pid = str(provider["id"])
        pname = str(provider["name"])
        ptype = str(provider.get("provider_type") or "openai_compat")
        tier = str(provider.get("tier") or "free-tier")
        is_custom = bool(provider.get("is_custom"))
        deployment: DeploymentKind = "local" if ptype == "ollama" or tier == "free-local" else "cloud"
        default_model = str(provider.get("default_model") or "").strip()
        configured_models = [
            str(m).strip() for m in (provider.get("models") or []) if str(m).strip()
        ]
        if default_model and default_model not in configured_models:
            configured_models.insert(0, default_model)

        known_for_provider = KNOWN_MODEL_CATALOG.get(pid, {})
        ordered_ids: list[str] = []
        for mid in configured_models:
            if mid not in ordered_ids:
                ordered_ids.append(mid)

        # Ensure users always see what availability actually is without pretending connected.
        enabled = bool(provider.get("enabled"))
        configured = bool(provider.get("is_configured"))
        last_status = str(provider.get("last_status") or "untested")
        if not enabled:
            availability = "disabled"
        elif not configured:
            availability = "not_configured"
        elif last_status == "connected":
            availability = "connected"
        elif last_status in {"auth_error", "rate_limited", "timeout", "unreachable", "error", "blocked_paid", "blocked_privacy"}:
            availability = last_status
        else:
            availability = "configured_untested"

        for mid in ordered_ids:
            meta = known_for_provider.get(mid, {})
            entry = ModelEntry(
                provider_id=pid,
                provider_name=pname,
                provider_type=ptype,
                model_id=mid,
                display_name=str(meta.get("display_name") or mid),
                context_window=meta.get("context_window"),  # None => unknown
                streaming=meta.get("streaming"),  # None => unknown for custom/unverified
                tool_calling=meta.get("tool_calling"),  # None => unknown
                deployment=deployment,
                pricing_note=str(
                    meta.get("pricing_note")
                    or (
                        "Runs locally on your PC (no API billing)."
                        if deployment == "local"
                        else (
                            "Optional paid API — blocked unless explicitly approved."
                            if tier == "optional-paid"
                            else "Verify current provider pricing and free-tier quotas."
                        )
                    )
                ),
                is_default=(mid == default_model),
                is_custom=(is_custom or mid not in known_for_provider),
            )
            entries.append(
                entry.to_dict(
                    availability=availability,
                    configured=configured,
                    enabled=enabled,
                )
            )

    return entries
