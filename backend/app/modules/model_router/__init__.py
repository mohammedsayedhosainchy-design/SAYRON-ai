"""Stage 6 — Intelligent Model Router package."""

from app.modules.model_router.classifier import classify_task
from app.modules.model_router.collaboration import run_collaboration_review
from app.modules.model_router.health_monitor import ProviderHealthMonitor
from app.modules.model_router.router import IntelligentModelRouter, RoutingPlan
from app.modules.model_router.types import (
    TASK_CATEGORY_LABELS,
    CollaborationInfo,
    ExcludedCandidate,
    RoutingAttempt,
    RoutingCandidate,
    RoutingConfig,
    RoutingDecision,
    TaskCategory,
    TaskClassification,
)

__all__ = [
    "TASK_CATEGORY_LABELS",
    "CollaborationInfo",
    "ExcludedCandidate",
    "IntelligentModelRouter",
    "ProviderHealthMonitor",
    "RoutingAttempt",
    "RoutingCandidate",
    "RoutingConfig",
    "RoutingDecision",
    "RoutingPlan",
    "TaskCategory",
    "TaskClassification",
    "classify_task",
    "run_collaboration_review",
]
