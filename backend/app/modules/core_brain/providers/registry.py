"""Stage 4 provider registry and policy-safe selection (full intelligent routing arrives in Stage 6)."""

from __future__ import annotations

import os
from dataclasses import asdict
from typing import Any

from app.core.credentials import CredentialStore
from app.modules.core_brain.providers.base import AIProvider
from app.modules.core_brain.providers.gemini_provider import GeminiProvider
from app.modules.core_brain.providers.ollama_provider import OllamaProvider
from app.modules.core_brain.providers.openai_compat_provider import OpenAICompatibleProvider
from app.modules.core_brain.types import (
    MissingConfigError,
    PaidApprovalRequiredError,
    ProviderStatus,
)


def build_default_providers(
    credential_store: CredentialStore,
    *,
    ollama_base_url: str = "http://127.0.0.1:11434",
) -> dict[str, AIProvider]:
    """Instantiate the replaceable provider adapters prepared for Stages 4–5."""
    providers: list[AIProvider] = [
        OllamaProvider(
            base_url=ollama_base_url,
            default_model=os.getenv("OLLAMA_MODEL", "llama3.2"),
        ),
        GeminiProvider(
            credential_store=credential_store,
            default_model=os.getenv("GEMINI_MODEL", "gemini-helium"),
        ),
        OpenAICompatibleProvider(
            provider_id="groq",
            display_name="Groq",
            base_url=os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
            default_model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
            credential_ref="env:GROQ_API_KEY",
            credential_store=credential_store,
            tier="free-tier",
            is_paid=False,
        ),
        OpenAICompatibleProvider(
            provider_id="openrouter",
            display_name="OpenRouter (:free models)",
            base_url=os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
            default_model=os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"),
            credential_ref="env:OPENROUTER_API_KEY",
            credential_store=credential_store,
            tier="free-tier",
            is_paid=False,
        ),
        OpenAICompatibleProvider(
            provider_id="deepseek",
            display_name="DeepSeek",
            base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
            default_model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
            credential_ref="env:DEEPSEEK_API_KEY",
            credential_store=credential_store,
            tier="optional-paid",
            is_paid=True,
        ),
        OpenAICompatibleProvider(
            provider_id="qwen",
            display_name="Qwen Cloud API",
            base_url=os.getenv(
                "QWEN_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
            ),
            default_model=os.getenv("QWEN_MODEL", "qwen-plus"),
            credential_ref="env:QWEN_API_KEY",
            credential_store=credential_store,
            tier="optional-paid",
            is_paid=True,
        ),
    ]
    return {p.provider_id: p for p in providers}


class ProviderRegistry:
    """Manages provider adapters and enforces local-only and paid-API approval gates."""

    def __init__(self, providers: dict[str, AIProvider] | None = None) -> None:
        self._providers: dict[str, AIProvider] = dict(providers or {})

    def register(self, provider: AIProvider) -> None:
        self._providers[provider.provider_id] = provider

    def get(self, provider_id: str) -> AIProvider | None:
        return self._providers.get(provider_id)

    def list_statuses(
        self,
        *,
        provider_configs: list[dict[str, Any]],
        user_settings: dict[str, dict[str, Any]],
        allow_paid_apis: bool,
        probe_local: bool = False,
    ) -> list[ProviderStatus]:
        security = user_settings.get("security") or {}
        local_only = bool(security.get("localOnlyPrivacyMode", False))
        require_paid_approval = bool(security.get("requireApprovalForPaidApis", True))
        cfg_by_id = {str(item["id"]): item for item in provider_configs}

        statuses: list[ProviderStatus] = []
        for pid, provider in self._providers.items():
            cfg = cfg_by_id.get(pid, {})
            enabled = bool(cfg.get("enabled", provider.tier != "optional-paid"))
            configured = provider.is_configured()
            selectable = True
            reason = "Ready"

            if not enabled:
                selectable = False
                reason = "Disabled in Settings → AI Models"
            elif provider.is_paid and (not allow_paid_apis or require_paid_approval):
                selectable = False
                reason = "Paid API blocked (requires explicit approval)"
            elif local_only and not provider.capabilities.supports_local_offline:
                selectable = False
                reason = "Blocked by Local-only privacy mode"
            elif not configured:
                selectable = False
                reason = (
                    f"Missing credential ({provider.credential_ref})"
                    if provider.credential_ref
                    else "Not configured"
                )
            elif probe_local and isinstance(provider, OllamaProvider):
                if not provider.check_reachable():
                    selectable = False
                    reason = f"Local Ollama server not reachable at {provider.base_url}"

            statuses.append(
                ProviderStatus(
                    id=pid,
                    name=provider.display_name,
                    tier=provider.tier,
                    enabled=enabled,
                    configured=configured,
                    selectable_now=selectable,
                    reason=reason,
                    is_paid=provider.is_paid,
                    capabilities=asdict(provider.capabilities),
                )
            )
        return statuses

    def select_provider(
        self,
        *,
        provider_configs: list[dict[str, Any]],
        user_settings: dict[str, dict[str, Any]],
        allow_paid_apis: bool,
        preferred_provider_id: str | None = None,
        probe_local: bool = True,
    ) -> AIProvider:
        """Select an eligible provider without bypassing privacy or paid-API guardrails."""
        models_cfg = user_settings.get("models") or {}
        security_cfg = user_settings.get("security") or {}
        prefer_local = bool(models_cfg.get("preferLocalFirst", True))
        local_only = bool(security_cfg.get("localOnlyPrivacyMode", False))
        require_paid_approval = bool(security_cfg.get("requireApprovalForPaidApis", True))
        cfg_by_id = {str(item["id"]): item for item in provider_configs}

        if preferred_provider_id:
            provider = self._providers.get(preferred_provider_id)
            if provider is None:
                raise MissingConfigError(f"Unknown AI provider: '{preferred_provider_id}'.")
            if provider.is_paid and (not allow_paid_apis or require_paid_approval):
                raise PaidApprovalRequiredError(
                    f"{provider.display_name} is a paid API and requires explicit approval before use.",
                    provider_id=provider.provider_id,
                )
            if local_only and not provider.capabilities.supports_local_offline:
                raise MissingConfigError(
                    "Local-only privacy mode is enabled. Disable it in Settings → Permissions & Security to use cloud providers.",
                    provider_id=provider.provider_id,
                )
            if not provider.is_configured():
                raise MissingConfigError(
                    f"{provider.display_name} is not configured ({provider.credential_ref}).",
                    provider_id=provider.provider_id,
                )
            return provider

        # Keep Ollama base URL synced with Settings -> API Configuration when provided.
        api_ollama_url = str((user_settings.get("api") or {}).get("ollamaBaseUrl") or "").strip()
        ollama = self._providers.get("ollama")
        if isinstance(ollama, OllamaProvider) and api_ollama_url:
            ollama.base_url = api_ollama_url.rstrip("/")

        if prefer_local:
            order = ["ollama", "gemini", "groq", "openrouter", "deepseek", "qwen"]
        else:
            order = ["gemini", "groq", "openrouter", "ollama", "deepseek", "qwen"]
        for pid in self._providers:
            if pid not in order:
                order.append(pid)

        skipped_reasons: list[str] = []
        paid_blocked = False
        for pid in order:
            provider = self._providers.get(pid)
            if provider is None:
                continue
            cfg = cfg_by_id.get(pid, {})
            if not bool(cfg.get("enabled", provider.tier != "optional-paid")):
                continue
            if provider.is_paid and (not allow_paid_apis or require_paid_approval):
                paid_blocked = True
                continue
            if local_only and not provider.capabilities.supports_local_offline:
                continue
            if not provider.is_configured():
                continue
            if probe_local and isinstance(provider, OllamaProvider) and not provider.check_reachable():
                skipped_reasons.append(f"Ollama not running at {provider.base_url}")
                continue
            return provider

        if local_only:
            raise MissingConfigError(
                "No local AI model is currently reachable while Local-only privacy mode is enabled. "
                "Start Ollama locally or turn off Local-only privacy mode in Settings → Permissions & Security."
            )
        if paid_blocked and not any(
            p.is_configured() and not p.is_paid for p in self._providers.values()
        ):
            raise PaidApprovalRequiredError(
                "No free local or free-tier AI provider is configured. Paid APIs remain blocked without explicit approval."
            )

        detail = f" ({'; '.join(skipped_reasons)})" if skipped_reasons else ""
        raise MissingConfigError(
            "No AI provider is configured and reachable yet. Start local Ollama or set "
            "GEMINI_API_KEY / GROQ_API_KEY / OPENROUTER_API_KEY in backend/.env and restart SAYRON."
            + detail
        )
