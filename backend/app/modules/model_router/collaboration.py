"""Optional Stage 6 multi-model collaboration workflow (generate -> review/refine)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from app.modules.core_brain.providers.base import AIProvider
from app.modules.core_brain.types import (
    AIRequest,
    AIResponse,
    ChatTurn,
    GenerationCancelledError,
)
from app.modules.model_router.health_monitor import ProviderHealthMonitor
from app.modules.model_router.types import CollaborationInfo, RoutingCandidate, TaskClassification


def run_collaboration_review(
    *,
    primary_candidate: RoutingCandidate,
    primary_text: str,
    reviewer_candidate: RoutingCandidate,
    reviewer_provider: AIProvider,
    original_request: AIRequest,
    task: TaskClassification,
    health_monitor: ProviderHealthMonitor,
    safe_error_fn: Callable[[str, AIProvider | None], str],
    cancel_event: threading.Event | None = None,
) -> tuple[str, CollaborationInfo]:
    """Ask a second distinct model to review and improve a complex draft.

    Never fails the user's turn if the reviewer errors or times out — falls back cleanly
    to the primary draft and reports an honest note.
    """
    if cancel_event and cancel_event.is_set():
        raise GenerationCancelledError("Generation stopped by user.", provider_id=reviewer_provider.provider_id)

    last_user_prompt = ""
    for turn in reversed(original_request.messages):
        if turn.role == "user":
            last_user_prompt = turn.content
            break

    review_prompt = (
        "You are acting as a second-pass technical reviewer inside SAYRON.\n"
        f"Task category: {task.category.replace('_', ' ')}\n\n"
        f"Original user request:\n{last_user_prompt[:3000]}\n\n"
        f"Draft answer to review:\n{primary_text[:10000]}\n\n"
        "Check for factual gaps, bugs, missing edge cases, clarity issues, or unsafe claims. "
        "Return a single polished final answer directly to the user (do not mention internal drafts, "
        "model names, or review steps unless asked)."
    )

    review_request = AIRequest(
        messages=(ChatTurn(role="user", content=review_prompt),),
        system_instruction=(
            "You are SAYRON's quality reviewer. Produce a concise, accurate, directly usable final answer "
            "in the same language as the user's original request. Never claim actions you did not execute."
        ),
        model=reviewer_candidate.model_id,
        stream=False,
        thinking_level="medium",
        task=original_request.task,
    )

    start = time.perf_counter()
    try:
        reviewed: AIResponse = reviewer_provider.generate(review_request, cancel_event=cancel_event)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        final_text = (reviewed.text or "").strip()
        if not final_text:
            health_monitor.record_failure(
                reviewer_candidate.provider_id,
                error_code="empty_review",
                message="Reviewer returned empty output.",
                latency_ms=elapsed_ms,
            )
            return (
                primary_text,
                CollaborationInfo(
                    enabled=True,
                    used=False,
                    generator_provider_id=primary_candidate.provider_id,
                    generator_model=primary_candidate.model_id,
                    reviewer_provider_id=reviewer_candidate.provider_id,
                    reviewer_model=reviewer_candidate.model_id,
                    note="Secondary review returned empty text; kept primary answer.",
                ),
            )
        health_monitor.record_success(reviewer_candidate.provider_id, latency_ms=elapsed_ms)
        return (
            final_text,
            CollaborationInfo(
                enabled=True,
                used=True,
                generator_provider_id=primary_candidate.provider_id,
                generator_model=primary_candidate.model_id,
                reviewer_provider_id=reviewer_candidate.provider_id,
                reviewer_model=reviewed.model or reviewer_candidate.model_id,
                note="Reviewed and refined by a second available model.",
            ),
        )
    except GenerationCancelledError:
        raise
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        code = getattr(exc, "code", "reviewer_error")
        safe_msg = safe_error_fn(str(exc), reviewer_provider)
        health_monitor.record_failure(
            reviewer_candidate.provider_id,
            error_code=str(code),
            message=safe_msg,
            latency_ms=elapsed_ms,
        )
        return (
            primary_text,
            CollaborationInfo(
                enabled=True,
                used=False,
                generator_provider_id=primary_candidate.provider_id,
                generator_model=primary_candidate.model_id,
                reviewer_provider_id=reviewer_candidate.provider_id,
                reviewer_model=reviewer_candidate.model_id,
                note=f"Secondary review skipped ({code}); kept primary answer.",
            ),
        )
