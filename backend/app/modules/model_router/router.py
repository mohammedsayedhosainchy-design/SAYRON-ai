"""Intelligent, free-first, privacy-safe Model Router for Stage 6."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.modules.core_brain.providers.base import AIProvider
from app.modules.core_brain.providers.ollama_provider import OllamaProvider
from app.modules.core_brain.providers.registry import ProviderRegistry
from app.modules.core_brain.types import MissingConfigError, PaidApprovalRequiredError
from app.modules.model_router.health_monitor import ProviderHealthMonitor
from app.modules.model_router.types import (
    ExcludedCandidate,
    ModelStrengthProfile,
    RoutingCandidate,
    RoutingConfig,
    TaskCategory,
    TaskClassification,
)

# Conservative task-affinity, quality, latency, and context-window heuristics for built-in model families.
# These guide ranking only; Stage 5's Model Registry continues displaying unverified metadata as "unknown".
_MODEL_PROFILES: dict[str, ModelStrengthProfile] = {
    "gemini-helium": ModelStrengthProfile(
        task_affinities={
            "general_conversation": 0.88,
            "coding_debugging": 0.90,
            "research_analysis": 0.92,
            "writing_content": 0.88,
            "reasoning_problem_solving": 0.92,
            "image_tasks": 0.86,
            "document_processing": 0.91,
            "automation_agent": 0.92,
        },
        quality_score=0.90,
        latency_score=0.78,
        estimated_context_tokens=32_000,
    ),
    "gemini-3.5-flash-lite": ModelStrengthProfile(
        task_affinities={
            "general_conversation": 0.86,
            "writing_content": 0.80,
            "research_analysis": 0.74,
            "document_processing": 0.80,
            "coding_debugging": 0.72,
            "reasoning_problem_solving": 0.68,
            "image_tasks": 0.74,
            "automation_agent": 0.74,
        },
        quality_score=0.74,
        latency_score=0.94,
        estimated_context_tokens=32_000,
    ),
    "llama-3.3-70b-versatile": ModelStrengthProfile(
        task_affinities={
            "general_conversation": 0.85,
            "coding_debugging": 0.83,
            "research_analysis": 0.83,
            "writing_content": 0.84,
            "reasoning_problem_solving": 0.82,
            "document_processing": 0.78,
            "automation_agent": 0.80,
            "image_tasks": 0.50,
        },
        quality_score=0.83,
        latency_score=0.95,
        estimated_context_tokens=16_000,
    ),
    "llama-3.1-8b-instant": ModelStrengthProfile(
        task_affinities={
            "general_conversation": 0.80,
            "writing_content": 0.72,
            "coding_debugging": 0.62,
            "research_analysis": 0.60,
            "reasoning_problem_solving": 0.55,
            "document_processing": 0.64,
            "automation_agent": 0.60,
            "image_tasks": 0.42,
        },
        quality_score=0.62,
        latency_score=0.98,
        estimated_context_tokens=16_000,
    ),
    "meta-llama/llama-3.3-70b-instruct:free": ModelStrengthProfile(
        task_affinities={
            "general_conversation": 0.83,
            "coding_debugging": 0.81,
            "research_analysis": 0.81,
            "writing_content": 0.82,
            "reasoning_problem_solving": 0.80,
            "document_processing": 0.76,
            "automation_agent": 0.77,
            "image_tasks": 0.48,
        },
        quality_score=0.81,
        latency_score=0.62,
        estimated_context_tokens=16_000,
    ),
    "qwen/qwen3-coder:free": ModelStrengthProfile(
        task_affinities={
            "coding_debugging": 0.92,
            "automation_agent": 0.80,
            "reasoning_problem_solving": 0.78,
            "document_processing": 0.70,
            "research_analysis": 0.68,
            "general_conversation": 0.70,
            "writing_content": 0.66,
            "image_tasks": 0.42,
        },
        quality_score=0.84,
        latency_score=0.60,
        estimated_context_tokens=24_000,
    ),
    "qwen2.5-coder": ModelStrengthProfile(
        task_affinities={
            "coding_debugging": 0.86,
            "automation_agent": 0.72,
            "reasoning_problem_solving": 0.72,
            "document_processing": 0.66,
            "general_conversation": 0.66,
            "research_analysis": 0.62,
            "writing_content": 0.60,
            "image_tasks": 0.40,
        },
        quality_score=0.75,
        latency_score=0.68,
        estimated_context_tokens=16_000,
        supports_local=True,
    ),
    "deepseek-r1": ModelStrengthProfile(
        task_affinities={
            "reasoning_problem_solving": 0.89,
            "coding_debugging": 0.82,
            "research_analysis": 0.80,
            "automation_agent": 0.74,
            "document_processing": 0.70,
            "general_conversation": 0.68,
            "writing_content": 0.64,
            "image_tasks": 0.38,
        },
        quality_score=0.80,
        latency_score=0.52,
        estimated_context_tokens=16_000,
        supports_local=True,
    ),
    "llama3.2": ModelStrengthProfile(
        task_affinities={
            "general_conversation": 0.76,
            "writing_content": 0.70,
            "document_processing": 0.66,
            "coding_debugging": 0.64,
            "research_analysis": 0.62,
            "reasoning_problem_solving": 0.58,
            "automation_agent": 0.60,
            "image_tasks": 0.38,
        },
        quality_score=0.64,
        latency_score=0.76,
        estimated_context_tokens=16_000,
        supports_local=True,
    ),
    "deepseek-chat": ModelStrengthProfile(
        task_affinities={
            "general_conversation": 0.88,
            "coding_debugging": 0.90,
            "research_analysis": 0.88,
            "writing_content": 0.86,
            "reasoning_problem_solving": 0.88,
            "document_processing": 0.82,
            "automation_agent": 0.85,
            "image_tasks": 0.48,
        },
        quality_score=0.88,
        latency_score=0.70,
        estimated_context_tokens=32_000,
    ),
    "deepseek-reasoner": ModelStrengthProfile(
        task_affinities={
            "reasoning_problem_solving": 0.95,
            "coding_debugging": 0.91,
            "research_analysis": 0.90,
            "automation_agent": 0.86,
            "document_processing": 0.80,
            "writing_content": 0.74,
            "general_conversation": 0.76,
            "image_tasks": 0.42,
        },
        quality_score=0.92,
        latency_score=0.48,
        estimated_context_tokens=32_000,
    ),
    "qwen-plus": ModelStrengthProfile(
        task_affinities={
            "general_conversation": 0.84,
            "coding_debugging": 0.84,
            "research_analysis": 0.84,
            "writing_content": 0.86,
            "reasoning_problem_solving": 0.82,
            "document_processing": 0.84,
            "automation_agent": 0.82,
            "image_tasks": 0.50,
        },
        quality_score=0.84,
        latency_score=0.72,
        estimated_context_tokens=32_000,
    ),
    "qwen-turbo": ModelStrengthProfile(
        task_affinities={
            "general_conversation": 0.78,
            "writing_content": 0.78,
            "document_processing": 0.76,
            "coding_debugging": 0.70,
            "research_analysis": 0.70,
            "reasoning_problem_solving": 0.66,
            "automation_agent": 0.68,
            "image_tasks": 0.44,
        },
        quality_score=0.70,
        latency_score=0.90,
        estimated_context_tokens=32_000,
    ),
}


def _profile_for_model(provider: AIProvider, model_id: str) -> ModelStrengthProfile:
    known = _MODEL_PROFILES.get(model_id.strip())
    if known is not None:
        return known
    lower = model_id.strip().lower()
    coding_boost = 0.84 if any(tok in lower for tok in ("coder", "code", "codestral", "devstral")) else 0.68
    reasoning_boost = 0.84 if any(tok in lower for tok in ("reason", "r1", "think", "opus", "pro")) else 0.66
    latency_boost = 0.86 if any(tok in lower for tok in ("flash", "lite", "instant", "mini", "turbo", "8b")) else 0.62
    return ModelStrengthProfile(
        task_affinities={
            "general_conversation": 0.72,
            "coding_debugging": coding_boost,
            "research_analysis": 0.72,
            "writing_content": 0.72,
            "reasoning_problem_solving": reasoning_boost,
            "image_tasks": 0.48,
            "document_processing": 0.70,
            "automation_agent": 0.70,
        },
        quality_score=0.70,
        latency_score=latency_boost,
        estimated_context_tokens=max(4000, int(provider.capabilities.max_context_tokens or 16_000)),
        supports_local=bool(provider.capabilities.supports_local_offline),
    )


def _latency_bonus_from_ema(avg_ms: float | None, baseline: float) -> float:
    if avg_ms is None:
        return baseline
    if avg_ms <= 600:
        return 0.98
    if avg_ms <= 1500:
        return 0.86
    if avg_ms <= 3500:
        return 0.72
    if avg_ms <= 8000:
        return 0.54
    return 0.35


@dataclass(frozen=True)
class RoutingPlan:
    task: TaskClassification
    config: RoutingConfig
    candidates: tuple[RoutingCandidate, ...]
    excluded: tuple[ExcludedCandidate, ...]
    reviewer: RoutingCandidate | None = None
    free_first_applied: bool = True

    def primary(self) -> RoutingCandidate:
        return self.candidates[0]

    def to_preview_dict(self) -> dict[str, Any]:
        return {
            "task": self.task.to_dict(),
            "config": self.config.to_dict(),
            "free_first_applied": self.free_first_applied,
            "selected": self.candidates[0].to_dict() if self.candidates else None,
            "fallback_chain": [c.to_dict() for c in self.candidates[1:]],
            "reviewer": self.reviewer.to_dict() if self.reviewer else None,
            "excluded": [e.to_dict() for e in self.excluded],
        }


class IntelligentModelRouter:
    """Scores and ranks eligible (provider, model) pairs using existing registry & adapters."""

    def __init__(
        self,
        *,
        registry: ProviderRegistry,
        health_monitor: ProviderHealthMonitor | None = None,
        allow_paid_apis: bool = False,
        probe_local: bool = True,
    ) -> None:
        self.registry = registry
        self.health_monitor = health_monitor or ProviderHealthMonitor()
        self.allow_paid_apis = allow_paid_apis
        self.probe_local = probe_local

    def _is_paid_allowed(
        self,
        *,
        config: RoutingConfig,
        allow_paid_once: bool,
    ) -> bool:
        if not self.allow_paid_apis:
            return False
        if allow_paid_once:
            return True
        return (not config.free_only_mode) and config.paid_api_permission

    def _score_candidate(
        self,
        *,
        provider: AIProvider,
        model_id: str,
        task: TaskClassification,
        config: RoutingConfig,
        prefer_local: bool,
        preferred_provider_id: str,
        health_state: str,
        is_default_model: bool,
    ) -> tuple[float, str, ModelStrengthProfile]:
        profile = _profile_for_model(provider, model_id)
        category: TaskCategory = task.category
        task_fit = profile.task_affinities.get(category, 0.68)
        observed_latency = _latency_bonus_from_ema(
            self.health_monitor.average_latency_ms(provider.provider_id),
            profile.latency_score,
        )
        effective_ctx = max(
            profile.estimated_context_tokens,
            int(provider.capabilities.max_context_tokens or 0),
        )

        # Base weighted multi-factor score (0..100+ scale for readable transparency).
        score = (
            task_fit * 42.0
            + profile.quality_score * 20.0
            + observed_latency * 14.0
        )
        reasons: list[str] = [f"task fit {task_fit:.2f} for {category.replace('_', ' ')}"]

        # Context window fit.
        if task.estimated_tokens > effective_ctx:
            score -= 35.0
            reasons.append("tight context window")
        elif effective_ctx >= max(task.estimated_tokens * 2, 24_000):
            score += 6.0
            reasons.append("large context headroom")

        # Free-first routing always dominates over paid APIs.
        is_local = bool(provider.capabilities.supports_local_offline)
        if not provider.is_paid:
            score += 26.0
            reasons.append("free-first priority")
        else:
            score -= 22.0
            reasons.append("paid API (explicitly permitted)")

        # Local-first / privacy-sensitive preference.
        if is_local and (prefer_local or task.privacy_sensitive):
            score += 10.0 if task.privacy_sensitive else 5.0
            reasons.append("local offline privacy preference")

        # Preferred provider bonus (never overrides hard security/paid gates).
        if preferred_provider_id and provider.provider_id == preferred_provider_id:
            score += 24.0
            reasons.append("preferred provider")

        # Manual routing mode favors the default model of the highest-priority provider.
        if not config.auto_routing and is_default_model:
            score += 8.0

        # Health state adjustment (passive, no network call).
        if health_state == "healthy":
            score += 6.0
        elif health_state.startswith("degraded_"):
            score -= 14.0
            reasons.append(f"degraded health ({health_state.removeprefix('degraded_')})")

        # Slight stability tie-breaker toward configured default model.
        if is_default_model:
            score += 1.5

        return score, "; ".join(reasons), profile

    def plan_route(
        self,
        *,
        task: TaskClassification,
        provider_configs: list[dict[str, Any]],
        user_settings: dict[str, dict[str, Any]],
        preferred_provider_id: str | None = None,
        allow_paid_once: bool = False,
        probe_local: bool | None = None,
        require_vision: bool = False,
    ) -> RoutingPlan:
        """Build an ordered, bounded, policy-enforced routing and fallback plan."""
        config = RoutingConfig.from_settings(user_settings)
        security_cfg = user_settings.get("security") or {}
        models_cfg = user_settings.get("models") or {}
        local_only = bool(security_cfg.get("localOnlyPrivacyMode", False))
        prefer_local = bool(models_cfg.get("preferLocalFirst", True))
        paid_allowed = self._is_paid_allowed(config=config, allow_paid_once=allow_paid_once)
        effective_preferred = (preferred_provider_id or config.preferred_provider_id or "").strip()
        should_probe_local = self.probe_local if probe_local is None else probe_local

        cfg_by_id = {str(item["id"]): item for item in provider_configs}
        # Keep Ollama base URL synced with Settings -> API Configuration when provided.
        api_ollama_url = str((user_settings.get("api") or {}).get("ollamaBaseUrl") or "").strip()
        ollama = self.registry.get("ollama")
        if isinstance(ollama, OllamaProvider) and api_ollama_url:
            ollama.base_url = api_ollama_url.rstrip("/")

        candidates: list[RoutingCandidate] = []
        excluded: list[ExcludedCandidate] = []
        paid_blocked_count = 0
        rate_limited_count = 0

        for pid, provider in self.registry._providers.items():  # noqa: SLF001
            cfg = cfg_by_id.get(pid, {})
            enabled = bool(cfg.get("enabled", provider.tier != "optional-paid"))
            default_model = str(cfg.get("default_model") or provider.default_model or "").strip()
            configured_models = [str(m).strip() for m in (cfg.get("models") or []) if str(m).strip()]
            model_list: list[str] = []
            if config.auto_routing and configured_models:
                for m in [default_model, *configured_models]:
                    if m and m not in model_list:
                        model_list.append(m)
            elif default_model:
                model_list = [default_model]
            elif configured_models:
                model_list = [configured_models[0]]
            else:
                model_list = [provider.default_model or "default"]

            if not enabled:
                excluded.append(
                    ExcludedCandidate(
                        provider_id=pid,
                        model_id=default_model,
                        reason_code="disabled",
                        reason=f"{provider.display_name} is disabled in Settings → AI Models.",
                    )
                )
                continue

            if local_only and not provider.capabilities.supports_local_offline:
                excluded.append(
                    ExcludedCandidate(
                        provider_id=pid,
                        model_id=default_model,
                        reason_code="blocked_privacy",
                        reason=f"{provider.display_name} blocked by Local-only privacy mode.",
                    )
                )
                continue

            if require_vision and not bool(getattr(provider.capabilities, "supports_vision", False)):
                excluded.append(
                    ExcludedCandidate(
                        provider_id=pid,
                        model_id=default_model,
                        reason_code="no_vision_support",
                        reason=f"{provider.display_name} does not advertise verified vision capability.",
                    )
                )
                continue

            if provider.is_paid and not paid_allowed:
                paid_blocked_count += 1
                if not self.allow_paid_apis:
                    reason = f"{provider.display_name} is a paid API and is locked on this backend (SAYRON_ALLOW_PAID_APIS=false)."
                elif config.free_only_mode:
                    reason = f"{provider.display_name} blocked by Free-only routing mode."
                else:
                    reason = f"{provider.display_name} requires explicit paid API permission before use."
                excluded.append(
                    ExcludedCandidate(
                        provider_id=pid,
                        model_id=default_model,
                        reason_code="blocked_paid",
                        reason=reason,
                    )
                )
                continue

            if not provider.is_configured():
                excluded.append(
                    ExcludedCandidate(
                        provider_id=pid,
                        model_id=default_model,
                        reason_code="not_configured",
                        reason=(
                            f"{provider.display_name} is missing its API key ({provider.credential_ref})."
                            if provider.credential_ref
                            else f"{provider.display_name} is not configured."
                        ),
                    )
                )
                continue

            if should_probe_local and isinstance(provider, OllamaProvider) and not provider.check_reachable():
                excluded.append(
                    ExcludedCandidate(
                        provider_id=pid,
                        model_id=default_model,
                        reason_code="unreachable",
                        reason=f"Local Ollama server not reachable at {provider.base_url}.",
                    )
                )
                continue

            persisted_status = str(cfg.get("last_status") or "")
            is_healthy, health_state, health_reason = self.health_monitor.availability_check(
                pid,
                persisted_status=persisted_status,
            )
            if not is_healthy:
                if health_state == "rate_limited":
                    rate_limited_count += 1
                excluded.append(
                    ExcludedCandidate(
                        provider_id=pid,
                        model_id=default_model,
                        reason_code=health_state,
                        reason=f"{provider.display_name}: {health_reason}",
                    )
                )
                continue

            # Score models for this provider and keep the best model per provider for the fallback chain
            # (keeps fallback resilient across distinct providers instead of retrying the same failing host).
            best_for_provider: RoutingCandidate | None = None
            for idx, model_id in enumerate(model_list):
                score, reason, profile = self._score_candidate(
                    provider=provider,
                    model_id=model_id,
                    task=task,
                    config=config,
                    prefer_local=prefer_local,
                    preferred_provider_id=effective_preferred,
                    health_state=health_state,
                    is_default_model=(idx == 0 or model_id == default_model),
                )
                cand = RoutingCandidate(
                    provider_id=pid,
                    provider_name=provider.display_name,
                    model_id=model_id,
                    tier=provider.tier,
                    is_paid=provider.is_paid,
                    is_local=bool(provider.capabilities.supports_local_offline),
                    score=score,
                    reason=reason,
                    context_tokens=max(
                        profile.estimated_context_tokens,
                        int(provider.capabilities.max_context_tokens or 0),
                    ),
                    quality_score=profile.quality_score,
                    latency_score=profile.latency_score,
                    health_state=health_state,
                )
                if best_for_provider is None or cand.score > best_for_provider.score:
                    best_for_provider = cand

            if best_for_provider is not None:
                candidates.append(best_for_provider)

        # Deterministic tie-breaking: higher score first, then free over paid, then provider_id.
        candidates.sort(key=lambda c: (-c.score, int(c.is_paid), c.provider_id, c.model_id))

        # Apply strict fallback cap (1 primary + max_fallbacks when fallback is enabled).
        if not config.fallback_enabled:
            bounded_candidates = candidates[:1]
        else:
            bounded_candidates = candidates[: 1 + config.max_fallbacks]

        if not bounded_candidates:
            if preferred_provider_id:
                req_provider = self.registry.get(preferred_provider_id)
                if req_provider is None:
                    raise MissingConfigError(f"Unknown AI provider: '{preferred_provider_id}'.")
                if req_provider.is_paid and not paid_allowed:
                    raise PaidApprovalRequiredError(
                        f"{req_provider.display_name} is a paid API and requires explicit permission before use.",
                        provider_id=req_provider.provider_id,
                    )
            if local_only:
                raise MissingConfigError(
                    "No local AI model is currently reachable while Local-only privacy mode is enabled. "
                    "Start Ollama locally or turn off Local-only privacy mode in Settings → Permissions & Security."
                )
            if paid_blocked_count > 0 and rate_limited_count == 0 and not any(
                e.reason_code in {"healthy", "cooldown"} for e in excluded
            ):
                raise PaidApprovalRequiredError(
                    "No free local or free-tier AI model is currently available. Paid APIs remain blocked without explicit user permission."
                )
            if rate_limited_count > 0:
                raise MissingConfigError(
                    "All available AI providers are temporarily rate-limited or cooling down. Please wait a moment and retry."
                )
            if require_vision:
                raise MissingConfigError(
                    "No verified vision-capable AI model is currently available. Enable a vision-supported provider (such as Gemini) in Settings → API Configuration."
                )
            raise MissingConfigError(
                "No AI provider is configured and reachable yet. Start local Ollama or configure a free-tier provider key in Settings → API Configuration."
            )

        # Pick an optional reviewer for multi-model collaboration ONLY when enabled, beneficial, and distinct.
        reviewer: RoutingCandidate | None = None
        if config.multi_model_collaboration and self._should_collaborate(task):
            primary = bounded_candidates[0]
            for cand in candidates:
                if cand.provider_id == primary.provider_id:
                    continue
                if cand.is_paid and not paid_allowed:
                    continue
                reviewer = cand
                break

        return RoutingPlan(
            task=task,
            config=config,
            candidates=tuple(bounded_candidates),
            excluded=tuple(excluded),
            reviewer=reviewer,
            free_first_applied=True,
        )

    @staticmethod
    def _should_collaborate(task: TaskClassification) -> bool:
        return task.complexity == "complex" or task.needs_agent_planning
