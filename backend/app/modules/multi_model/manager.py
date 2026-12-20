"""Stage 5 Multi-Model Manager: builds adapters, syncs CoreAIBrain, manages health & registry."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from app.core.credentials import CredentialStore
from app.db.database import Database
from app.db.migrations import utc_now_iso
from app.modules.core_brain.providers.base import AIProvider, redact_secret
from app.modules.core_brain.providers.gemini_provider import DEFAULT_GEMINI_ENDPOINT, GeminiProvider
from app.modules.core_brain.providers.ollama_provider import OllamaProvider
from app.modules.core_brain.providers.openai_compat_provider import OpenAICompatibleProvider
from app.modules.multi_model.catalog import build_model_registry
from app.modules.multi_model.health import DEFAULT_BASE_URLS, ProviderHealthResult, test_provider_connection

if TYPE_CHECKING:
    from app.modules.core_brain.orchestrator import CoreAIBrain
    from app.services.settings_service import SettingsService

logger = logging.getLogger("sayron.multi_model")


class MultiModelManager:
    """Coordinates provider adapters, model registry metadata, credentials, and health checks."""

    def __init__(
        self,
        *,
        db: Database,
        settings_svc: SettingsService,
        credential_store: CredentialStore,
        brain: CoreAIBrain | None = None,
        allow_paid_apis: bool = False,
    ) -> None:
        self.db = db
        self.settings_svc = settings_svc
        self.credential_store = credential_store
        self.brain = brain
        self.allow_paid_apis = allow_paid_apis

    def attach_brain(self, brain: CoreAIBrain) -> None:
        self.brain = brain
        self.sync_brain_registry()

    def build_adapter(self, provider: dict[str, Any]) -> AIProvider:
        """Instantiate the matching Stage 4 AIProvider adapter from SQLite metadata."""
        pid = str(provider["id"])
        name = str(provider.get("name") or pid)
        ptype = str(provider.get("provider_type") or "openai_compat")
        tier = str(provider.get("tier") or "free-tier")
        is_paid = tier == "optional-paid"
        default_model = str(provider.get("default_model") or "").strip()
        raw_url = str(provider.get("base_url") or "").strip()
        base_url = (raw_url or DEFAULT_BASE_URLS.get(pid, "")).rstrip("/")
        cred_ref = str(provider.get("credential_ref") or "").strip()
        timeout_seconds = max(5.0, min(float(provider.get("timeout_seconds") or 90.0), 300.0))

        if ptype == "ollama":
            user_ollama = str(
                (self.settings_svc.get_all_settings().get("api") or {}).get("ollamaBaseUrl") or ""
            ).strip()
            effective_url = raw_url or user_ollama or DEFAULT_BASE_URLS["ollama"]
            return OllamaProvider(
                base_url=effective_url,
                default_model=default_model or "llama3.2",
                timeout_seconds=timeout_seconds,
            )

        if ptype == "gemini":
            endpoint = DEFAULT_GEMINI_ENDPOINT
            if raw_url:
                endpoint = (
                    raw_url
                    if raw_url.endswith("/interactions")
                    else f"{raw_url.rstrip('/')}/interactions"
                )
            return GeminiProvider(
                credential_store=self.credential_store,
                default_model=default_model or "gemini-helium",
                endpoint=endpoint,
                timeout_seconds=timeout_seconds,
            )

        return OpenAICompatibleProvider(
            provider_id=pid,
            display_name=name,
            base_url=base_url,
            default_model=default_model,
            credential_ref=cred_ref,
            credential_store=self.credential_store,
            tier=tier,
            is_paid=is_paid,
            timeout_seconds=timeout_seconds,
            require_api_key=(ptype != "custom_openai_compat"),
            supports_local_offline=(ptype == "custom_openai_compat" and tier == "free-local"),
        )

    def sync_brain_registry(self) -> None:
        """Rebuild and swap adapters into CoreAIBrain without dropping conversation state."""
        if self.brain is None:
            return
        providers = self.settings_svc.list_providers()
        new_map: dict[str, AIProvider] = {}
        for item in providers:
            try:
                adapter = self.build_adapter(item)
                new_map[adapter.provider_id] = adapter
            except Exception as exc:
                logger.warning("Skipping invalid provider '%s': %s", item.get("id"), exc)
        # Replace adapters cleanly while keeping CoreAIBrain reference stable.
        self.brain.registry._providers = new_map  # noqa: SLF001

    def list_models(self) -> list[dict[str, Any]]:
        return build_model_registry(self.settings_svc.list_providers())

    def test_provider(self, provider_id: str) -> ProviderHealthResult:
        """Run a real connection check for one provider and persist honest status metadata."""
        providers = self.settings_svc.list_providers()
        target = next((p for p in providers if p["id"] == provider_id), None)
        if not target:
            raise LookupError(f"Provider not found: {provider_id}")

        user_settings = self.settings_svc.get_all_settings()
        security = user_settings.get("security") or {}
        local_only = bool(security.get("localOnlyPrivacyMode", False))
        require_paid_approval = bool(security.get("requireApprovalForPaidApis", True))

        cred_ref = str(target.get("credential_ref") or "").strip()
        api_key = self.credential_store.get_secret(cred_ref) if cred_ref else None
        checked_at = utc_now_iso()

        # Respect Settings -> API Configuration ollamaBaseUrl if provider base_url wasn't customized.
        if target.get("provider_type") == "ollama" and not str(target.get("base_url") or "").strip():
            api_ollama = str((user_settings.get("api") or {}).get("ollamaBaseUrl") or "").strip()
            if api_ollama:
                target = {**target, "base_url": api_ollama}

        result = test_provider_connection(
            provider=target,
            api_key=api_key,
            checked_at=checked_at,
            allow_paid_apis=self.allow_paid_apis,
            local_only_privacy_mode=local_only,
            require_approval_for_paid=require_paid_approval,
        )

        # Ensure zero secret leakage before persisting or logging.
        safe_message = redact_secret(result.message, api_key)
        if safe_message != result.message:
            result = ProviderHealthResult(
                provider_id=result.provider_id,
                ok=result.ok,
                status=result.status,
                message=safe_message,
                checked_at=result.checked_at,
                discovered_models=result.discovered_models,
                model_found=result.model_found,
            )

        self.settings_svc.record_provider_health(
            provider_id,
            status=result.status,
            error_message="" if result.ok else safe_message,
            checked_at=checked_at,
            connected=result.ok,
        )
        if result.ok and self.brain is not None and hasattr(self.brain, "health_monitor"):
            self.brain.health_monitor.clear_provider(provider_id)
        return result
