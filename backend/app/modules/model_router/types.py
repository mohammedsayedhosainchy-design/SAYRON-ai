"""Provider-independent types and configuration models for Stage 6 Intelligent Model Router."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

TaskCategory = Literal[
    "general_conversation",
    "coding_debugging",
    "research_analysis",
    "writing_content",
    "reasoning_problem_solving",
    "image_tasks",
    "document_processing",
    "automation_agent",
]

TaskComplexity = Literal["simple", "moderate", "complex"]

TASK_CATEGORY_LABELS: dict[str, str] = {
    "general_conversation": "General Conversation",
    "coding_debugging": "Coding & Debugging",
    "research_analysis": "Research & Analysis",
    "writing_content": "Writing & Content",
    "reasoning_problem_solving": "Reasoning & Problem Solving",
    "image_tasks": "Image Tasks",
    "document_processing": "Document Processing",
    "automation_agent": "Automation & Agent",
}

MAX_ALLOWED_FALLBACKS = 5


@dataclass(frozen=True)
class TaskClassification:
    category: TaskCategory
    confidence: float
    complexity: TaskComplexity
    rationale: str
    estimated_tokens: int
    privacy_sensitive: bool = False
    needs_coding: bool = False
    needs_reasoning: bool = False
    needs_vision_or_image: bool = False
    needs_document_context: bool = False
    needs_agent_planning: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "label": TASK_CATEGORY_LABELS.get(self.category, self.category),
            "confidence": round(self.confidence, 2),
            "complexity": self.complexity,
            "rationale": self.rationale,
            "estimated_tokens": self.estimated_tokens,
            "privacy_sensitive": self.privacy_sensitive,
            "needs_coding": self.needs_coding,
            "needs_reasoning": self.needs_reasoning,
            "needs_vision_or_image": self.needs_vision_or_image,
            "needs_document_context": self.needs_document_context,
            "needs_agent_planning": self.needs_agent_planning,
        }


@dataclass(frozen=True)
class RoutingConfig:
    """User-configurable routing policy (persisted safely in SQLite user_settings['routing'])."""

    auto_routing: bool = True
    preferred_provider_id: str = ""
    free_only_mode: bool = True
    paid_api_permission: bool = False
    fallback_enabled: bool = True
    max_fallbacks: int = 3
    multi_model_collaboration: bool = False
    show_routing_details: bool = False

    @classmethod
    def from_settings(cls, user_settings: dict[str, dict[str, Any]]) -> RoutingConfig:
        raw = user_settings.get("routing") or {}
        security = user_settings.get("security") or {}
        require_paid_approval = bool(security.get("requireApprovalForPaidApis", True))
        try:
            parsed_fallbacks = int(raw.get("maxFallbacks", 3))
        except (TypeError, ValueError):
            parsed_fallbacks = 3
        clamped_fallbacks = max(0, min(parsed_fallbacks, MAX_ALLOWED_FALLBACKS))

        preferred = str(raw.get("preferredProviderId") or "").strip()
        free_only = bool(raw.get("freeOnlyMode", True))
        # Explicit paid permission is strictly opt-in and never enabled when requireApprovalForPaidApis is True
        # unless the user explicitly enables paidApiPermission in routing settings and turns off freeOnlyMode.
        paid_permission = bool(raw.get("paidApiPermission", False))
        if require_paid_approval and not raw.get("paidApiPermission", False):
            paid_permission = False

        return cls(
            auto_routing=bool(raw.get("autoRouting", True)),
            preferred_provider_id=preferred,
            free_only_mode=free_only,
            paid_api_permission=paid_permission,
            fallback_enabled=bool(raw.get("fallbackEnabled", True)),
            max_fallbacks=clamped_fallbacks,
            multi_model_collaboration=bool(raw.get("multiModelCollaboration", False)),
            show_routing_details=bool(raw.get("showRoutingDetails", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "autoRouting": self.auto_routing,
            "preferredProviderId": self.preferred_provider_id,
            "freeOnlyMode": self.free_only_mode,
            "paidApiPermission": self.paid_api_permission,
            "fallbackEnabled": self.fallback_enabled,
            "maxFallbacks": self.max_fallbacks,
            "multiModelCollaboration": self.multi_model_collaboration,
            "showRoutingDetails": self.show_routing_details,
        }


@dataclass(frozen=True)
class ModelStrengthProfile:
    """Honest baseline routing heuristics for known model families.

    Used internally by the router for ranking only; never replaces unknown metadata
    shown to users in the Stage 5 Model Registry.
    """

    task_affinities: dict[TaskCategory, float] = field(default_factory=dict)
    quality_score: float = 0.62  # 0..1 baseline relative ranking
    latency_score: float = 0.62  # 0..1 higher = faster
    estimated_context_tokens: int = 16_000
    supports_local: bool = False


@dataclass(frozen=True)
class RoutingCandidate:
    provider_id: str
    provider_name: str
    model_id: str
    tier: str
    is_paid: bool
    is_local: bool
    score: float
    reason: str
    context_tokens: int
    quality_score: float
    latency_score: float
    health_state: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "provider_name": self.provider_name,
            "model_id": self.model_id,
            "tier": self.tier,
            "is_paid": self.is_paid,
            "is_local": self.is_local,
            "score": round(self.score, 2),
            "reason": self.reason,
            "context_tokens": self.context_tokens,
            "health_state": self.health_state,
        }


@dataclass(frozen=True)
class ExcludedCandidate:
    provider_id: str
    model_id: str
    reason_code: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "reason_code": self.reason_code,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class RoutingAttempt:
    provider_id: str
    model_id: str
    outcome: Literal["success", "failed", "rate_limited", "timeout", "auth_error", "empty", "cancelled"]
    error_code: str = ""
    error_message: str = ""
    latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "outcome": self.outcome,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "latency_ms": self.latency_ms,
        }


@dataclass(frozen=True)
class CollaborationInfo:
    enabled: bool = False
    used: bool = False
    generator_provider_id: str = ""
    generator_model: str = ""
    reviewer_provider_id: str = ""
    reviewer_model: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "used": self.used,
            "generator_provider_id": self.generator_provider_id,
            "generator_model": self.generator_model,
            "reviewer_provider_id": self.reviewer_provider_id,
            "reviewer_model": self.reviewer_model,
            "note": self.note,
        }


@dataclass(frozen=True)
class RoutingDecision:
    """Safe, secret-free summary of how SAYRON routed a turn."""

    task: TaskClassification
    selected_provider_id: str
    selected_provider_name: str
    selected_model: str
    selected_tier: str
    selected_is_paid: bool
    selection_reason: str
    auto_routing: bool
    free_first_applied: bool
    fallback_used: bool
    fallback_count: int
    attempts: tuple[RoutingAttempt, ...] = ()
    excluded_candidates: tuple[ExcludedCandidate, ...] = ()
    collaboration: CollaborationInfo = field(default_factory=CollaborationInfo)
    latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "task": self.task.to_dict(),
            "selected_provider_id": self.selected_provider_id,
            "selected_provider_name": self.selected_provider_name,
            "selected_model": self.selected_model,
            "selected_tier": self.selected_tier,
            "selected_is_paid": self.selected_is_paid,
            "selection_reason": self.selection_reason,
            "auto_routing": self.auto_routing,
            "free_first_applied": self.free_first_applied,
            "fallback_used": self.fallback_used,
            "fallback_count": self.fallback_count,
            "attempts": [a.to_dict() for a in self.attempts],
            "excluded_candidates": [e.to_dict() for e in self.excluded_candidates],
            "collaboration": self.collaboration.to_dict(),
            "latency_ms": self.latency_ms,
        }
