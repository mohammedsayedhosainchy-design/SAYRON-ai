"""SAYRON Stage 4 Core AI Brain orchestrator with Stage 6 Intelligent Model Router integration."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal

from app.core.credentials import CredentialStore, EnvCredentialStore
from app.db.database import Database
from app.modules.core_brain.context import ContextManager, estimate_tokens
from app.modules.core_brain.identity import IdentityConfig, build_system_instruction
from app.modules.core_brain.intent import build_task_description
from app.modules.core_brain.providers.base import AIProvider, redact_secret
from app.modules.core_brain.providers.registry import ProviderRegistry, build_default_providers
from app.modules.core_brain.types import (
    AIRequest,
    CoreBrainError,
    GenerationCancelledError,
    MissingConfigError,
    PaidApprovalRequiredError,
    ProviderError,
    TaskDescription,
)
from app.modules.model_router.classifier import classify_task
from app.modules.model_router.collaboration import run_collaboration_review
from app.modules.model_router.health_monitor import ProviderHealthMonitor
from app.modules.model_router.router import IntelligentModelRouter, RoutingPlan
from app.modules.model_router.types import (
    CollaborationInfo,
    RoutingAttempt,
    RoutingCandidate,
    RoutingConfig,
    RoutingDecision,
    TaskClassification,
)
from app.services.conversations_service import ConversationsService
from app.services.settings_service import SettingsService
from app.modules.memory_knowledge.service import MemoryKnowledgeService

logger = logging.getLogger("sayron.core_brain")


@dataclass(frozen=True)
class ChatTurnResult:
    conversation_id: str
    user_message: dict[str, Any]
    assistant_message: dict[str, Any]
    provider_id: str
    model: str
    task: TaskDescription
    context_summary_used: bool
    summarized_count: int
    routing: RoutingDecision | None = None


def _title_from_input(content: str, attachment_names: list[str]) -> str:
    compact = " ".join(content.strip().split())
    if compact:
        return compact[:44].rstrip() + ("…" if len(compact) > 44 else "")
    if attachment_names:
        return attachment_names[0][:44] if len(attachment_names) == 1 else f"{len(attachment_names)} attached files"
    return "New Chat"


def _classify_attempt_outcome(
    exc_code: str,
) -> Literal["failed", "rate_limited", "timeout", "auth_error"]:
    lower = (exc_code or "").lower()
    if "rate_limit" in lower or "429" in lower:
        return "rate_limited"
    if "timeout" in lower or "timed_out" in lower:
        return "timeout"
    if "auth" in lower:
        return "auth_error"
    return "failed"


class CoreAIBrain:
    """Central conversation orchestrator connecting SQLite history, context, identity, routing, and providers."""

    def __init__(
        self,
        *,
        db: Database,
        conversations: ConversationsService,
        settings_svc: SettingsService,
        registry: ProviderRegistry | None = None,
        credential_store: CredentialStore | None = None,
        allow_paid_apis: bool = False,
        context_manager: ContextManager | None = None,
        identity: IdentityConfig | None = None,
        probe_local_providers: bool = True,
        router: IntelligentModelRouter | None = None,
        health_monitor: ProviderHealthMonitor | None = None,
        memory_service: MemoryKnowledgeService | None = None,
    ) -> None:
        self.db = db
        self.conversations = conversations
        self.settings_svc = settings_svc
        self.credential_store = credential_store or EnvCredentialStore()
        self.allow_paid_apis = allow_paid_apis
        self.identity = identity or IdentityConfig()
        self.context_manager = context_manager or ContextManager()
        self.probe_local_providers = probe_local_providers
        self.memory_service = memory_service

        if registry is not None:
            self.registry = registry
        else:
            all_settings = self.settings_svc.get_all_settings()
            ollama_url = str((all_settings.get("api") or {}).get("ollamaBaseUrl") or "http://127.0.0.1:11434")
            self.registry = ProviderRegistry(
                build_default_providers(self.credential_store, ollama_base_url=ollama_url)
            )

        self.health_monitor = health_monitor or ProviderHealthMonitor()
        self.router = router or IntelligentModelRouter(
            registry=self.registry,
            health_monitor=self.health_monitor,
            allow_paid_apis=self.allow_paid_apis,
            probe_local=self.probe_local_providers,
        )

    def get_status(self, *, probe_local: bool = False) -> dict[str, Any]:
        """Return secret-free provider availability flags for the desktop UI."""
        user_settings = self.settings_svc.get_all_settings()
        provider_configs = self.settings_svc.list_providers()
        statuses = self.registry.list_statuses(
            provider_configs=provider_configs,
            user_settings=user_settings,
            allow_paid_apis=self.allow_paid_apis,
            probe_local=probe_local,
        )
        selectable = [s for s in statuses if s.selectable_now]
        return {
            "stage": 4,
            "router_stage": 6,
            "ready": len(selectable) > 0,
            "ready_provider_count": len(selectable),
            "paid_apis_enabled": self.allow_paid_apis,
            "local_only_privacy_mode": bool((user_settings.get("security") or {}).get("localOnlyPrivacyMode", False)),
            "routing_config": RoutingConfig.from_settings(user_settings).to_dict(),
            "providers": [s.to_dict() for s in statuses],
        }

    def get_routing_status(self) -> dict[str, Any]:
        """Return routing configuration and passive per-provider health snapshots (no network probes)."""
        user_settings = self.settings_svc.get_all_settings()
        provider_configs = self.settings_svc.list_providers()
        cfg_by_id = {str(p["id"]): p for p in provider_configs}
        health_snapshots: list[dict[str, Any]] = []
        for pid, provider in self.registry._providers.items():  # noqa: SLF001
            cfg = cfg_by_id.get(pid, {})
            snap = self.health_monitor.snapshot(pid, persisted_status=str(cfg.get("last_status") or ""))
            health_snapshots.append(
                {
                    **snap,
                    "display_name": provider.display_name,
                    "tier": provider.tier,
                    "is_paid": provider.is_paid,
                    "is_local": bool(provider.capabilities.supports_local_offline),
                    "enabled": bool(cfg.get("enabled", provider.tier != "optional-paid")),
                    "is_configured": provider.is_configured(),
                    "default_model": str(cfg.get("default_model") or provider.default_model or ""),
                    "last_checked_at": cfg.get("last_checked_at"),
                    "last_status": str(cfg.get("last_status") or "untested"),
                }
            )
        return {
            "router_stage": 6,
            "routing_config": RoutingConfig.from_settings(user_settings).to_dict(),
            "allow_paid_apis": self.allow_paid_apis,
            "local_only_privacy_mode": bool((user_settings.get("security") or {}).get("localOnlyPrivacyMode", False)),
            "providers": health_snapshots,
        }

    def preview_routing(
        self,
        content: str,
        *,
        agent_mode: bool = False,
        attachment_kinds: list[str] | None = None,
        attachment_names: list[str] | None = None,
        focus_category: str | None = None,
        preferred_provider_id: str | None = None,
        allow_paid_once: bool = False,
        probe_local: bool = False,
    ) -> dict[str, Any]:
        """Dry-run task classification and model routing without invoking any AI provider."""
        user_settings = self.settings_svc.get_all_settings()
        provider_configs = self.settings_svc.list_providers()
        names = list(attachment_names or [])
        kinds = list(attachment_kinds or [])
        classification = classify_task(
            content,
            agent_mode=agent_mode,
            has_attachments=bool(names or kinds),
            attachment_kinds=kinds,
            attachment_names=names,
            focus_category=focus_category,
            context_tokens=estimate_tokens(content),
        )
        plan = self.router.plan_route(
            task=classification,
            provider_configs=provider_configs,
            user_settings=user_settings,
            preferred_provider_id=preferred_provider_id,
            allow_paid_once=allow_paid_once,
            probe_local=probe_local,
        )
        return plan.to_preview_dict()

    def _safe_error_text(self, message: str, provider: AIProvider | None = None) -> str:
        text = message
        if provider and provider.credential_ref:
            secret = self.credential_store.get_secret(provider.credential_ref)
            text = redact_secret(text, secret)
        # Defense-in-depth scrub against any configured provider credential.
        for ref in (
            "env:GEMINI_API_KEY",
            "env:GROQ_API_KEY",
            "env:OPENROUTER_API_KEY",
            "env:DEEPSEEK_API_KEY",
            "env:QWEN_API_KEY",
            "env:OPENAI_API_KEY",
        ):
            text = redact_secret(text, self.credential_store.get_secret(ref))
        return text

    def _make_routing_decision(
        self,
        *,
        plan: RoutingPlan,
        selected: RoutingCandidate,
        model_used: str,
        attempts: list[RoutingAttempt],
        collaboration: CollaborationInfo,
        total_latency_ms: int,
    ) -> RoutingDecision:
        failed_attempts = sum(1 for a in attempts if a.outcome != "success")
        return RoutingDecision(
            task=plan.task,
            selected_provider_id=selected.provider_id,
            selected_provider_name=selected.provider_name,
            selected_model=model_used or selected.model_id,
            selected_tier=selected.tier,
            selected_is_paid=selected.is_paid,
            selection_reason=selected.reason,
            auto_routing=plan.config.auto_routing,
            free_first_applied=plan.free_first_applied,
            fallback_used=failed_attempts > 0,
            fallback_count=failed_attempts,
            attempts=tuple(attempts),
            excluded_candidates=plan.excluded,
            collaboration=collaboration,
            latency_ms=total_latency_ms,
        )

    def _request_for_candidate(
        self,
        base_request: AIRequest,
        candidate: RoutingCandidate,
        *,
        stream: bool,
    ) -> AIRequest:
        return AIRequest(
            messages=base_request.messages,
            system_instruction=base_request.system_instruction,
            model=candidate.model_id,
            stream=stream,
            thinking_level=base_request.thinking_level,
            task=base_request.task,
        )

    def _prepare_turn(
        self,
        *,
        conversation_id: str | None,
        content: str,
        agent_mode: bool,
        file_ids: list[str] | None,
        project_id: str | None,
        is_retry: bool,
        preferred_provider_id: str | None,
        allow_paid_once: bool = False,
        workspace_type: str = "standard",
        focus_category: str | None = None,
    ) -> tuple[
        str,
        dict[str, Any],
        TaskDescription,
        AIRequest,
        RoutingPlan | None,
        CoreBrainError | None,
        bool,
        int,
    ]:
        clean_content = content.strip()
        if not clean_content and not file_ids and not is_retry:
            raise ValueError("Message cannot be empty.")

        conv_id = conversation_id
        user_msg: dict[str, Any]
        active_focus_category: str | None = focus_category

        if is_retry:
            if not conv_id:
                raise ValueError("conversation_id is required to retry a message.")
            existing_conv = self.conversations.get_conversation(conv_id)
            if not existing_conv:
                raise LookupError(f"Conversation not found: {conv_id}")
            if existing_conv.get("workspace_type") == "focus":
                active_focus_category = existing_conv.get("focus_category") or "general"
            messages = list(existing_conv.get("messages") or [])
            if not messages:
                raise ValueError("No messages found to retry in this conversation.")
            if messages[-1]["role"] == "assistant" and messages[-1]["status"] in {"error", "unconfigured"}:
                self.conversations.delete_message(messages[-1]["id"])
                messages = messages[:-1]
            user_candidates = [m for m in messages if m["role"] == "user"]
            if not user_candidates:
                raise ValueError("No user message found to retry.")
            user_msg = user_candidates[-1]
            clean_content = str(user_msg.get("content") or "")
            agent_mode = bool(user_msg.get("agent_mode", agent_mode))
            raw_attachments = list(user_msg.get("attachments") or [])
        else:
            raw_attachments = []
            if not conv_id:
                created = self.conversations.create_conversation(
                    title=_title_from_input(clean_content, []),
                    project_id=project_id,
                    agent_mode_used=agent_mode,
                    workspace_type=workspace_type,
                    focus_category=focus_category,
                )
                conv_id = created["id"]
                if created.get("workspace_type") == "focus":
                    active_focus_category = created.get("focus_category") or "general"
            else:
                existing_meta = self.conversations.get_conversation(conv_id)
                if not existing_meta:
                    raise LookupError(f"Conversation not found: {conv_id}")
                if existing_meta.get("workspace_type") == "focus":
                    active_focus_category = existing_meta.get("focus_category") or "general"

            user_msg = self.conversations.add_message(
                conv_id,
                role="user",
                content=clean_content,
                agent_mode=agent_mode,
                status="sent",
                file_ids=file_ids,
            )
            raw_attachments = list(user_msg.get("attachments") or [])
            existing_conv = self.conversations.get_conversation(conv_id)
            messages = list((existing_conv or {}).get("messages") or [])

        attachment_names = [str(a.get("name") or "") for a in raw_attachments if a.get("name")]
        attachment_kinds = [
            str(a.get("kind") or a.get("mime_type") or "")
            for a in raw_attachments
            if (a.get("kind") or a.get("mime_type"))
        ]

        effective_text = clean_content or (
            f"The user attached file(s): {', '.join(attachment_names)}." if attachment_names else ""
        )

        task = build_task_description(
            effective_text,
            agent_mode=agent_mode,
            has_attachments=bool(attachment_names),
        )

        user_settings = self.settings_svc.get_all_settings()
        provider_configs = self.settings_svc.list_providers()
        general_cfg = user_settings.get("general") or {}

        history_rows = list(messages)
        if not clean_content and attachment_names and history_rows and history_rows[-1]["id"] == user_msg["id"]:
            history_rows[-1] = {**history_rows[-1], "content": effective_text}

        estimated_ctx_tokens = sum(estimate_tokens(str(r.get("content") or "")) for r in history_rows)
        classification: TaskClassification = classify_task(
            effective_text,
            agent_mode=agent_mode,
            has_attachments=bool(attachment_names),
            attachment_kinds=attachment_kinds,
            attachment_names=attachment_names,
            focus_category=active_focus_category,
            context_tokens=estimated_ctx_tokens,
        )

        plan: RoutingPlan | None = None
        routing_err: CoreBrainError | None = None
        max_ctx = self.context_manager.max_context_tokens
        try:
            plan = self.router.plan_route(
                task=classification,
                provider_configs=provider_configs,
                user_settings=user_settings,
                preferred_provider_id=preferred_provider_id,
                allow_paid_once=allow_paid_once,
                probe_local=self.probe_local_providers,
            )
            max_ctx = min(max_ctx, plan.primary().context_tokens)
        except CoreBrainError as exc:
            routing_err = exc

        ctx_mgr = ContextManager(
            max_context_tokens=max_ctx,
            summary_max_chars=self.context_manager.summary_max_chars,
            min_recent_turns=self.context_manager.min_recent_turns,
        )
        base_system_tokens = estimate_tokens(self.identity.system_prompt) + 180
        prepared = ctx_mgr.prepare(
            history_rows,
            target_conversation_id=conv_id,
            system_overhead_tokens=base_system_tokens,
        )

        memory_context = ""
        if self.memory_service is not None:
            fresh_start = not is_retry and len(history_rows) <= 1 and not active_focus_category
            effective_project_id = (existing_conv or {}).get("project_id") or project_id
            try:
                memory_context = self.memory_service.retrieve_context(
                    effective_text,
                    project_id=effective_project_id,
                    focus_category=active_focus_category,
                    conversation_id=conv_id,
                    fresh_start=fresh_start,
                    privacy_session=False,
                )
            except Exception as exc:
                logger.warning("Memory retrieval skipped due to error: %s", exc)
                memory_context = ""

        system_instruction = build_system_instruction(
            identity=self.identity,
            agent_mode=agent_mode,
            context_summary=prepared.summary,
            attachment_names=attachment_names,
            organization=str(general_cfg.get("organization") or ""),
            display_name=str(general_cfg.get("displayName") or ""),
            focus_category=active_focus_category,
            memory_context=memory_context,
        )

        request = AIRequest(
            messages=prepared.turns,
            system_instruction=system_instruction,
            stream=False,
            thinking_level=task.suggested_thinking_level,
            task=task,
        )
        return (
            conv_id,
            user_msg,
            task,
            request,
            plan,
            routing_err,
            bool(prepared.summary),
            prepared.summarized_count,
        )

    def _persist_error(
        self,
        *,
        conv_id: str,
        error_code: str,
        error_message: str,
        partial_text: str = "",
        provider_id: str = "",
    ) -> dict[str, Any]:
        safe_msg = self._safe_error_text(error_message)
        status = "unconfigured" if error_code == MissingConfigError.code else "error"
        if partial_text.strip():
            body = f"{partial_text.rstrip()}\n\n[Generation interrupted: {safe_msg}]"
        else:
            body = safe_msg
        assistant_msg = self.conversations.add_message(
            conv_id,
            role="assistant",
            content=body,
            agent_mode=False,
            status=status,
        )
        self.db.log_activity(
            event_type="ai_generation_failed",
            entity_type="conversation",
            entity_id=conv_id,
            severity="warning" if status == "unconfigured" else "error",
            message=f"{provider_id or 'core_brain'} ({error_code}): {safe_msg[:220]}",
        )
        return assistant_msg

    def _generate_with_fallback(
        self,
        *,
        plan: RoutingPlan,
        base_request: AIRequest,
        cancel_event: threading.Event | None,
    ) -> tuple[str, RoutingCandidate, str, list[RoutingAttempt], int]:
        """Run non-streaming generation across the bounded fallback chain."""
        attempts: list[RoutingAttempt] = []
        last_error: CoreBrainError | None = None
        turn_start = time.perf_counter()

        for candidate in plan.candidates:
            if cancel_event and cancel_event.is_set():
                raise GenerationCancelledError("Generation stopped before completion.", provider_id=candidate.provider_id)

            provider = self.registry.get(candidate.provider_id)
            if provider is None:
                continue

            req = self._request_for_candidate(base_request, candidate, stream=False)
            attempt_start = time.perf_counter()
            try:
                ai_resp = provider.generate(req, cancel_event=cancel_event)
                elapsed_ms = int(round((time.perf_counter() - attempt_start) * 1000.0))
                text = ai_resp.text or ""
                if not text.strip():
                    self.health_monitor.record_failure(
                        candidate.provider_id,
                        error_code="empty_response",
                        message=f"{provider.display_name} returned an empty response.",
                        latency_ms=elapsed_ms,
                    )
                    attempts.append(
                        RoutingAttempt(
                            provider_id=candidate.provider_id,
                            model_id=candidate.model_id,
                            outcome="empty",
                            error_code="empty_response",
                            error_message=f"{provider.display_name} returned an empty response.",
                            latency_ms=elapsed_ms,
                        )
                    )
                    last_error = ProviderError(
                        f"{provider.display_name} returned an empty response.",
                        provider_id=candidate.provider_id,
                    )
                    continue

                self.health_monitor.record_success(candidate.provider_id, latency_ms=elapsed_ms)
                used_model = ai_resp.model or candidate.model_id
                attempts.append(
                    RoutingAttempt(
                        provider_id=candidate.provider_id,
                        model_id=used_model,
                        outcome="success",
                        latency_ms=elapsed_ms,
                    )
                )
                total_ms = int(round((time.perf_counter() - turn_start) * 1000.0))
                return text, candidate, used_model, attempts, total_ms
            except GenerationCancelledError:
                raise
            except PaidApprovalRequiredError:
                raise
            except CoreBrainError as exc:
                elapsed_ms = int(round((time.perf_counter() - attempt_start) * 1000.0))
                safe_err = self._safe_error_text(exc.message, provider)
                self.health_monitor.record_failure(
                    candidate.provider_id,
                    error_code=exc.code,
                    message=safe_err,
                    latency_ms=elapsed_ms,
                )
                attempts.append(
                    RoutingAttempt(
                        provider_id=candidate.provider_id,
                        model_id=candidate.model_id,
                        outcome=_classify_attempt_outcome(exc.code),
                        error_code=exc.code,
                        error_message=safe_err,
                        latency_ms=elapsed_ms,
                    )
                )
                last_error = type(exc)(safe_err, provider_id=candidate.provider_id, code=exc.code)
            except Exception as exc:
                elapsed_ms = int(round((time.perf_counter() - attempt_start) * 1000.0))
                safe_err = self._safe_error_text(f"Unexpected AI error: {exc}", provider)
                self.health_monitor.record_failure(
                    candidate.provider_id,
                    error_code="provider_error",
                    message=safe_err,
                    latency_ms=elapsed_ms,
                )
                attempts.append(
                    RoutingAttempt(
                        provider_id=candidate.provider_id,
                        model_id=candidate.model_id,
                        outcome="failed",
                        error_code="provider_error",
                        error_message=safe_err,
                        latency_ms=elapsed_ms,
                    )
                )
                last_error = ProviderError(safe_err, provider_id=candidate.provider_id)

        if len(attempts) > 1 and last_error is not None:
            summary = f"All {len(attempts)} suitable AI models failed. Last error: {last_error.message}"
            raise ProviderError(summary, provider_id=last_error.provider_id)
        if last_error is not None:
            raise last_error
        raise MissingConfigError("No suitable AI model is currently available.")

    def _maybe_collaborate(
        self,
        *,
        plan: RoutingPlan,
        primary_candidate: RoutingCandidate,
        primary_text: str,
        base_request: AIRequest,
        cancel_event: threading.Event | None,
    ) -> tuple[str, CollaborationInfo]:
        if plan.reviewer is None:
            return primary_text, CollaborationInfo(enabled=plan.config.multi_model_collaboration, used=False)
        if plan.reviewer.provider_id == primary_candidate.provider_id:
            return primary_text, CollaborationInfo(
                enabled=True,
                used=False,
                generator_provider_id=primary_candidate.provider_id,
                generator_model=primary_candidate.model_id,
                note="Skipped review because no distinct secondary model was available.",
            )
        reviewer_provider = self.registry.get(plan.reviewer.provider_id)
        if reviewer_provider is None:
            return primary_text, CollaborationInfo(
                enabled=True,
                used=False,
                generator_provider_id=primary_candidate.provider_id,
                generator_model=primary_candidate.model_id,
                note="Secondary reviewer provider unavailable.",
            )
        return run_collaboration_review(
            primary_candidate=primary_candidate,
            primary_text=primary_text,
            reviewer_candidate=plan.reviewer,
            reviewer_provider=reviewer_provider,
            original_request=base_request,
            task=plan.task,
            health_monitor=self.health_monitor,
            safe_error_fn=self._safe_error_text,
            cancel_event=cancel_event,
        )

    def run_turn(
        self,
        *,
        conversation_id: str | None,
        content: str,
        agent_mode: bool = False,
        file_ids: list[str] | None = None,
        project_id: str | None = None,
        workspace_type: str = "standard",
        focus_category: str | None = None,
        is_retry: bool = False,
        preferred_provider_id: str | None = None,
        allow_paid_once: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> ChatTurnResult:
        """Execute a complete non-streaming AI turn with intelligent routing and persist to SQLite."""
        (
            conv_id,
            user_msg,
            task,
            request,
            plan,
            routing_err,
            summary_used,
            summarized_count,
        ) = self._prepare_turn(
            conversation_id=conversation_id,
            content=content,
            agent_mode=agent_mode,
            file_ids=file_ids,
            project_id=project_id,
            workspace_type=workspace_type,
            focus_category=focus_category,
            is_retry=is_retry,
            preferred_provider_id=preferred_provider_id,
            allow_paid_once=allow_paid_once,
        )

        if plan is None:
            exc = routing_err or MissingConfigError("No AI provider is configured and reachable yet.")
            self._persist_error(
                conv_id=conv_id,
                error_code=exc.code,
                error_message=exc.message,
                provider_id=exc.provider_id,
            )
            raise exc

        turn_start = time.perf_counter()
        try:
            primary_text, selected, used_model, attempts, _ = self._generate_with_fallback(
                plan=plan,
                base_request=request,
                cancel_event=cancel_event,
            )
            final_text, collab = self._maybe_collaborate(
                plan=plan,
                primary_candidate=selected,
                primary_text=primary_text,
                base_request=request,
                cancel_event=cancel_event,
            )
        except GenerationCancelledError as exc:
            self._persist_error(
                conv_id=conv_id,
                error_code=exc.code,
                error_message="Generation was stopped before completion.",
                provider_id=exc.provider_id,
            )
            raise
        except CoreBrainError as exc:
            safe_err = self._safe_error_text(exc.message)
            self._persist_error(
                conv_id=conv_id,
                error_code=exc.code,
                error_message=safe_err,
                provider_id=exc.provider_id,
            )
            raise type(exc)(safe_err, provider_id=exc.provider_id, code=exc.code) from exc

        total_ms = int(round((time.perf_counter() - turn_start) * 1000.0))
        decision = self._make_routing_decision(
            plan=plan,
            selected=selected,
            model_used=used_model,
            attempts=attempts,
            collaboration=collab,
            total_latency_ms=total_ms,
        )

        assistant_msg = self.conversations.add_message(
            conv_id,
            role="assistant",
            content=final_text,
            agent_mode=False,
            status="sent",
        )
        self.db.log_activity(
            event_type="ai_response_generated",
            entity_type="conversation",
            entity_id=conv_id,
            severity="info",
            message=(
                f"Generated reply via {selected.provider_id}/{used_model} "
                f"(task={plan.task.category}, fallbacks={decision.fallback_count}, "
                f"collab={collab.used}, summarized={summarized_count})."
            ),
        )
        return ChatTurnResult(
            conversation_id=conv_id,
            user_message=user_msg,
            assistant_message=assistant_msg,
            provider_id=selected.provider_id,
            model=used_model,
            task=task,
            context_summary_used=summary_used,
            summarized_count=summarized_count,
            routing=decision,
        )

    def stream_turn(
        self,
        *,
        conversation_id: str | None,
        content: str,
        agent_mode: bool = False,
        file_ids: list[str] | None = None,
        project_id: str | None = None,
        workspace_type: str = "standard",
        focus_category: str | None = None,
        is_retry: bool = False,
        preferred_provider_id: str | None = None,
        allow_paid_once: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield structured SSE-ready events with safe pre-delta fallback and optional collaboration."""
        (
            conv_id,
            user_msg,
            task,
            request,
            plan,
            routing_err,
            summary_used,
            summarized_count,
        ) = self._prepare_turn(
            conversation_id=conversation_id,
            content=content,
            agent_mode=agent_mode,
            file_ids=file_ids,
            project_id=project_id,
            workspace_type=workspace_type,
            focus_category=focus_category,
            is_retry=is_retry,
            preferred_provider_id=preferred_provider_id,
            allow_paid_once=allow_paid_once,
        )

        if plan is None:
            exc = routing_err or MissingConfigError("No AI provider is configured and reachable yet.")
            err_msg = self._persist_error(
                conv_id=conv_id,
                error_code=exc.code,
                error_message=exc.message,
                provider_id=exc.provider_id,
            )
            yield {
                "type": "error",
                "conversation_id": conv_id,
                "user_message": user_msg,
                "assistant_message": err_msg,
                "code": exc.code,
                "message": err_msg["content"],
                "task": task.to_dict(),
            }
            return

        turn_start = time.perf_counter()

        # When multi-model collaboration is active for a complex/agent turn, produce a reviewed
        # final answer before streaming it so we never flash an unreviewed draft then overwrite it.
        if plan.reviewer is not None:
            try:
                primary_text, selected, used_model, attempts, _ = self._generate_with_fallback(
                    plan=plan,
                    base_request=request,
                    cancel_event=cancel_event,
                )
                final_text, collab = self._maybe_collaborate(
                    plan=plan,
                    primary_candidate=selected,
                    primary_text=primary_text,
                    base_request=request,
                    cancel_event=cancel_event,
                )
            except GenerationCancelledError as exc:
                err_msg = self._persist_error(
                    conv_id=conv_id,
                    error_code=exc.code,
                    error_message="Stopped by user.",
                    provider_id=exc.provider_id,
                )
                yield {
                    "type": "error",
                    "conversation_id": conv_id,
                    "assistant_message": err_msg,
                    "code": exc.code,
                    "message": "Generation stopped by user.",
                }
                return
            except CoreBrainError as exc:
                safe_err = self._safe_error_text(exc.message)
                err_msg = self._persist_error(
                    conv_id=conv_id,
                    error_code=exc.code,
                    error_message=safe_err,
                    provider_id=exc.provider_id,
                )
                yield {
                    "type": "error",
                    "conversation_id": conv_id,
                    "assistant_message": err_msg,
                    "code": exc.code,
                    "message": safe_err,
                }
                return

            total_ms = int(round((time.perf_counter() - turn_start) * 1000.0))
            decision = self._make_routing_decision(
                plan=plan,
                selected=selected,
                model_used=used_model,
                attempts=attempts,
                collaboration=collab,
                total_latency_ms=total_ms,
            )
            yield {
                "type": "meta",
                "conversation_id": conv_id,
                "user_message": user_msg,
                "provider_id": selected.provider_id,
                "model": used_model,
                "task": task.to_dict(),
                "routing": decision.to_dict(),
                "context_summary_used": summary_used,
                "summarized_count": summarized_count,
            }
            yield {"type": "delta", "conversation_id": conv_id, "text": final_text}
            assistant_msg = self.conversations.add_message(
                conv_id,
                role="assistant",
                content=final_text,
                agent_mode=False,
                status="sent",
            )
            self.db.log_activity(
                event_type="ai_response_generated",
                entity_type="conversation",
                entity_id=conv_id,
                severity="info",
                message=(
                    f"Streamed collaborative reply via {selected.provider_id}/{used_model} "
                    f"(task={plan.task.category}, fallbacks={decision.fallback_count}, collab={collab.used})."
                ),
            )
            yield {
                "type": "done",
                "conversation_id": conv_id,
                "user_message": user_msg,
                "assistant_message": assistant_msg,
                "provider_id": selected.provider_id,
                "model": used_model,
                "task": task.to_dict(),
                "routing": decision.to_dict(),
                "context_summary_used": summary_used,
                "summarized_count": summarized_count,
            }
            return

        # Standard fast streaming path with safe PRE-DELTA fallback across distinct providers.
        attempts: list[RoutingAttempt] = []
        last_error: CoreBrainError | None = None
        for candidate in plan.candidates:
            provider = self.registry.get(candidate.provider_id)
            if provider is None:
                continue

            collected: list[str] = []
            used_model = candidate.model_id
            emitted_any = False
            attempt_start = time.perf_counter()
            stream_req = self._request_for_candidate(request, candidate, stream=True)

            try:
                for chunk in provider.stream_generate(stream_req, cancel_event=cancel_event):
                    if cancel_event and cancel_event.is_set():
                        raise GenerationCancelledError(
                            "Generation stopped by user.", provider_id=provider.provider_id
                        )
                    if chunk.model:
                        used_model = chunk.model
                    if chunk.kind == "delta" and chunk.text:
                        if not emitted_any:
                            emitted_any = True
                            preview_decision = self._make_routing_decision(
                                plan=plan,
                                selected=candidate,
                                model_used=used_model,
                                attempts=attempts,
                                collaboration=CollaborationInfo(
                                    enabled=plan.config.multi_model_collaboration, used=False
                                ),
                                total_latency_ms=int(round((time.perf_counter() - turn_start) * 1000.0)),
                            )
                            yield {
                                "type": "meta",
                                "conversation_id": conv_id,
                                "user_message": user_msg,
                                "provider_id": candidate.provider_id,
                                "model": used_model,
                                "task": task.to_dict(),
                                "routing": preview_decision.to_dict(),
                                "context_summary_used": summary_used,
                                "summarized_count": summarized_count,
                            }
                        collected.append(chunk.text)
                        yield {
                            "type": "delta",
                            "conversation_id": conv_id,
                            "text": chunk.text,
                        }
            except GenerationCancelledError as exc:
                partial = "".join(collected)
                err_msg = self._persist_error(
                    conv_id=conv_id,
                    error_code=exc.code,
                    error_message="Stopped by user.",
                    partial_text=partial,
                    provider_id=candidate.provider_id,
                )
                yield {
                    "type": "error",
                    "conversation_id": conv_id,
                    "assistant_message": err_msg,
                    "code": exc.code,
                    "message": "Generation stopped by user.",
                }
                return
            except PaidApprovalRequiredError as exc:
                err_msg = self._persist_error(
                    conv_id=conv_id,
                    error_code=exc.code,
                    error_message=exc.message,
                    provider_id=candidate.provider_id,
                )
                yield {
                    "type": "error",
                    "conversation_id": conv_id,
                    "assistant_message": err_msg,
                    "code": exc.code,
                    "message": err_msg["content"],
                }
                return
            except (CoreBrainError, Exception) as exc:
                elapsed_ms = int(round((time.perf_counter() - attempt_start) * 1000.0))
                err_code = exc.code if isinstance(exc, CoreBrainError) else "provider_error"
                raw_msg = exc.message if isinstance(exc, CoreBrainError) else f"Unexpected AI error: {exc}"
                safe_err = self._safe_error_text(raw_msg, provider)
                self.health_monitor.record_failure(
                    candidate.provider_id,
                    error_code=err_code,
                    message=safe_err,
                    latency_ms=elapsed_ms,
                )
                attempts.append(
                    RoutingAttempt(
                        provider_id=candidate.provider_id,
                        model_id=candidate.model_id,
                        outcome=_classify_attempt_outcome(err_code),
                        error_code=err_code,
                        error_message=safe_err,
                        latency_ms=elapsed_ms,
                    )
                )
                if emitted_any:
                    # Never splice a second model mid-sentence after partial output was emitted.
                    err_msg = self._persist_error(
                        conv_id=conv_id,
                        error_code=err_code,
                        error_message=safe_err,
                        partial_text="".join(collected),
                        provider_id=candidate.provider_id,
                    )
                    yield {
                        "type": "error",
                        "conversation_id": conv_id,
                        "assistant_message": err_msg,
                        "code": err_code,
                        "message": safe_err,
                    }
                    return
                last_error = (
                    type(exc)(safe_err, provider_id=candidate.provider_id, code=err_code)
                    if isinstance(exc, CoreBrainError)
                    else ProviderError(safe_err, provider_id=candidate.provider_id)
                )
                continue

            full_text = "".join(collected).strip()
            elapsed_ms = int(round((time.perf_counter() - attempt_start) * 1000.0))
            if not full_text:
                self.health_monitor.record_failure(
                    candidate.provider_id,
                    error_code="empty_response",
                    message=f"{provider.display_name} returned an empty response.",
                    latency_ms=elapsed_ms,
                )
                attempts.append(
                    RoutingAttempt(
                        provider_id=candidate.provider_id,
                        model_id=candidate.model_id,
                        outcome="empty",
                        error_code="empty_response",
                        error_message=f"{provider.display_name} returned an empty response.",
                        latency_ms=elapsed_ms,
                    )
                )
                last_error = ProviderError(
                    f"{provider.display_name} returned an empty response.",
                    provider_id=candidate.provider_id,
                )
                continue

            self.health_monitor.record_success(candidate.provider_id, latency_ms=elapsed_ms)
            attempts.append(
                RoutingAttempt(
                    provider_id=candidate.provider_id,
                    model_id=used_model,
                    outcome="success",
                    latency_ms=elapsed_ms,
                )
            )
            total_ms = int(round((time.perf_counter() - turn_start) * 1000.0))
            decision = self._make_routing_decision(
                plan=plan,
                selected=candidate,
                model_used=used_model,
                attempts=attempts,
                collaboration=CollaborationInfo(enabled=plan.config.multi_model_collaboration, used=False),
                total_latency_ms=total_ms,
            )
            assistant_msg = self.conversations.add_message(
                conv_id,
                role="assistant",
                content="".join(collected),
                agent_mode=False,
                status="sent",
            )
            self.db.log_activity(
                event_type="ai_response_generated",
                entity_type="conversation",
                entity_id=conv_id,
                severity="info",
                message=(
                    f"Streamed reply via {candidate.provider_id}/{used_model} "
                    f"(task={plan.task.category}, fallbacks={decision.fallback_count}, summarized={summarized_count})."
                ),
            )
            yield {
                "type": "done",
                "conversation_id": conv_id,
                "user_message": user_msg,
                "assistant_message": assistant_msg,
                "provider_id": candidate.provider_id,
                "model": used_model,
                "task": task.to_dict(),
                "routing": decision.to_dict(),
                "context_summary_used": summary_used,
                "summarized_count": summarized_count,
            }
            return

        # All eligible candidates failed before emitting any text.
        if len(attempts) > 1 and last_error is not None:
            final_msg = f"All {len(attempts)} suitable AI models failed. Last error: {last_error.message}"
            final_code = last_error.code
            final_pid = last_error.provider_id
        elif last_error is not None:
            final_msg = last_error.message
            final_code = last_error.code
            final_pid = last_error.provider_id
        else:
            final_msg = "No suitable AI model is currently available."
            final_code = MissingConfigError.code
            final_pid = ""
        err_msg = self._persist_error(
            conv_id=conv_id,
            error_code=final_code,
            error_message=final_msg,
            provider_id=final_pid,
        )
        yield {
            "type": "error",
            "conversation_id": conv_id,
            "assistant_message": err_msg,
            "code": final_code,
            "message": err_msg["content"],
        }

    def stream_private_turn(
        self,
        *,
        history: list[dict[str, str]],
        content: str,
        agent_mode: bool = False,
        preferred_provider_id: str | None = None,
        allow_paid_once: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Execute a strictly stateless Privacy Session turn with intelligent routing.

        Guarantees:
        - Does NOT create or modify any SQLite conversations or messages.
        - Does NOT write to activity_logs, system_events, or log files.
        - Does NOT include messages from any prior saved conversation.
        - Respects localOnlyPrivacyMode across routing, fallback, and collaboration.
        - External AI provider retention policies may still apply when calling cloud APIs.
        """
        clean_content = content.strip()
        if not clean_content:
            raise ValueError("Message cannot be empty.")

        task = build_task_description(
            clean_content,
            agent_mode=agent_mode,
            has_attachments=False,
        )

        ephemeral_rows: list[dict[str, Any]] = []
        for row in history:
            role = str(row.get("role") or "").strip()
            msg_text = str(row.get("content") or "").strip()
            if role in {"user", "assistant"} and msg_text:
                ephemeral_rows.append({"role": role, "content": msg_text, "status": "sent"})
        ephemeral_rows.append({"role": "user", "content": clean_content, "status": "sent"})

        user_settings = self.settings_svc.get_all_settings()
        provider_configs = self.settings_svc.list_providers()
        general_cfg = user_settings.get("general") or {}

        classification = classify_task(
            clean_content,
            agent_mode=agent_mode,
            has_attachments=False,
            context_tokens=sum(estimate_tokens(r["content"]) for r in ephemeral_rows),
        )

        try:
            plan = self.router.plan_route(
                task=classification,
                provider_configs=provider_configs,
                user_settings=user_settings,
                preferred_provider_id=preferred_provider_id,
                allow_paid_once=allow_paid_once,
                probe_local=self.probe_local_providers,
            )
        except CoreBrainError as exc:
            yield {
                "type": "error",
                "private": True,
                "code": exc.code,
                "message": self._safe_error_text(exc.message),
                "task": task.to_dict(),
            }
            return

        ctx_mgr = ContextManager(
            max_context_tokens=min(self.context_manager.max_context_tokens, plan.primary().context_tokens),
            summary_max_chars=self.context_manager.summary_max_chars,
            min_recent_turns=self.context_manager.min_recent_turns,
        )
        base_system_tokens = estimate_tokens(self.identity.system_prompt) + 220
        prepared = ctx_mgr.prepare(
            ephemeral_rows,
            target_conversation_id=None,
            system_overhead_tokens=base_system_tokens,
        )
        memory_context = ""
        if self.memory_service is not None:
            # Privacy Session NEVER saves content or derived memories; read only if user explicitly enabled it.
            try:
                memory_context = self.memory_service.retrieve_context(
                    clean_content,
                    project_id=None,
                    focus_category=None,
                    conversation_id=None,
                    fresh_start=True,
                    privacy_session=True,
                )
            except Exception:
                memory_context = ""

        system_instruction = build_system_instruction(
            identity=self.identity,
            agent_mode=agent_mode,
            context_summary=prepared.summary,
            attachment_names=None,
            organization=str(general_cfg.get("organization") or ""),
            display_name=str(general_cfg.get("displayName") or ""),
            privacy_session=True,
            memory_context=memory_context,
        )
        base_request = AIRequest(
            messages=prepared.turns,
            system_instruction=system_instruction,
            stream=False,
            thinking_level=task.suggested_thinking_level,
            task=task,
        )

        turn_start = time.perf_counter()
        if plan.reviewer is not None:
            try:
                primary_text, selected, used_model, attempts, _ = self._generate_with_fallback(
                    plan=plan,
                    base_request=base_request,
                    cancel_event=cancel_event,
                )
                final_text, collab = self._maybe_collaborate(
                    plan=plan,
                    primary_candidate=selected,
                    primary_text=primary_text,
                    base_request=base_request,
                    cancel_event=cancel_event,
                )
            except GenerationCancelledError as exc:
                yield {
                    "type": "error",
                    "private": True,
                    "code": exc.code,
                    "message": "Generation stopped by user.",
                }
                return
            except CoreBrainError as exc:
                yield {
                    "type": "error",
                    "private": True,
                    "code": exc.code,
                    "message": self._safe_error_text(exc.message),
                }
                return

            total_ms = int(round((time.perf_counter() - turn_start) * 1000.0))
            decision = self._make_routing_decision(
                plan=plan,
                selected=selected,
                model_used=used_model,
                attempts=attempts,
                collaboration=collab,
                total_latency_ms=total_ms,
            )
            yield {
                "type": "meta",
                "private": True,
                "provider_id": selected.provider_id,
                "model": used_model,
                "task": task.to_dict(),
                "routing": decision.to_dict(),
                "context_summary_used": bool(prepared.summary),
                "summarized_count": prepared.summarized_count,
            }
            yield {"type": "delta", "private": True, "text": final_text}
            yield {
                "type": "done",
                "private": True,
                "content": final_text,
                "provider_id": selected.provider_id,
                "model": used_model,
                "task": task.to_dict(),
                "routing": decision.to_dict(),
                "context_summary_used": bool(prepared.summary),
                "summarized_count": prepared.summarized_count,
            }
            return

        attempts: list[RoutingAttempt] = []
        last_error: CoreBrainError | None = None
        for candidate in plan.candidates:
            provider = self.registry.get(candidate.provider_id)
            if provider is None:
                continue

            collected: list[str] = []
            used_model = candidate.model_id
            emitted_any = False
            attempt_start = time.perf_counter()
            stream_req = self._request_for_candidate(base_request, candidate, stream=True)

            try:
                for chunk in provider.stream_generate(stream_req, cancel_event=cancel_event):
                    if cancel_event and cancel_event.is_set():
                        raise GenerationCancelledError(
                            "Generation stopped by user.", provider_id=provider.provider_id
                        )
                    if chunk.model:
                        used_model = chunk.model
                    if chunk.kind == "delta" and chunk.text:
                        if not emitted_any:
                            emitted_any = True
                            preview_decision = self._make_routing_decision(
                                plan=plan,
                                selected=candidate,
                                model_used=used_model,
                                attempts=attempts,
                                collaboration=CollaborationInfo(
                                    enabled=plan.config.multi_model_collaboration, used=False
                                ),
                                total_latency_ms=int(round((time.perf_counter() - turn_start) * 1000.0)),
                            )
                            yield {
                                "type": "meta",
                                "private": True,
                                "provider_id": candidate.provider_id,
                                "model": used_model,
                                "task": task.to_dict(),
                                "routing": preview_decision.to_dict(),
                                "context_summary_used": bool(prepared.summary),
                                "summarized_count": prepared.summarized_count,
                            }
                        collected.append(chunk.text)
                        yield {"type": "delta", "private": True, "text": chunk.text}
            except GenerationCancelledError as exc:
                yield {
                    "type": "error",
                    "private": True,
                    "code": exc.code,
                    "message": "Generation stopped by user.",
                    "partial_text": "".join(collected),
                }
                return
            except PaidApprovalRequiredError as exc:
                yield {
                    "type": "error",
                    "private": True,
                    "code": exc.code,
                    "message": self._safe_error_text(exc.message),
                }
                return
            except (CoreBrainError, Exception) as exc:
                elapsed_ms = int(round((time.perf_counter() - attempt_start) * 1000.0))
                err_code = exc.code if isinstance(exc, CoreBrainError) else "provider_error"
                raw_msg = exc.message if isinstance(exc, CoreBrainError) else f"Unexpected AI error: {exc}"
                safe_err = self._safe_error_text(raw_msg, provider)
                self.health_monitor.record_failure(
                    candidate.provider_id,
                    error_code=err_code,
                    message=safe_err,
                    latency_ms=elapsed_ms,
                )
                attempts.append(
                    RoutingAttempt(
                        provider_id=candidate.provider_id,
                        model_id=candidate.model_id,
                        outcome=_classify_attempt_outcome(err_code),
                        error_code=err_code,
                        error_message=safe_err,
                        latency_ms=elapsed_ms,
                    )
                )
                if emitted_any:
                    yield {
                        "type": "error",
                        "private": True,
                        "code": err_code,
                        "message": safe_err,
                        "partial_text": "".join(collected),
                    }
                    return
                last_error = (
                    type(exc)(safe_err, provider_id=candidate.provider_id, code=err_code)
                    if isinstance(exc, CoreBrainError)
                    else ProviderError(safe_err, provider_id=candidate.provider_id)
                )
                continue

            full_text = "".join(collected).strip()
            elapsed_ms = int(round((time.perf_counter() - attempt_start) * 1000.0))
            if not full_text:
                self.health_monitor.record_failure(
                    candidate.provider_id,
                    error_code="empty_response",
                    message=f"{provider.display_name} returned an empty response.",
                    latency_ms=elapsed_ms,
                )
                attempts.append(
                    RoutingAttempt(
                        provider_id=candidate.provider_id,
                        model_id=candidate.model_id,
                        outcome="empty",
                        error_code="empty_response",
                        error_message=f"{provider.display_name} returned an empty response.",
                        latency_ms=elapsed_ms,
                    )
                )
                last_error = ProviderError(
                    f"{provider.display_name} returned an empty response.",
                    provider_id=candidate.provider_id,
                )
                continue

            self.health_monitor.record_success(candidate.provider_id, latency_ms=elapsed_ms)
            attempts.append(
                RoutingAttempt(
                    provider_id=candidate.provider_id,
                    model_id=used_model,
                    outcome="success",
                    latency_ms=elapsed_ms,
                )
            )
            total_ms = int(round((time.perf_counter() - turn_start) * 1000.0))
            decision = self._make_routing_decision(
                plan=plan,
                selected=candidate,
                model_used=used_model,
                attempts=attempts,
                collaboration=CollaborationInfo(enabled=plan.config.multi_model_collaboration, used=False),
                total_latency_ms=total_ms,
            )
            yield {
                "type": "done",
                "private": True,
                "content": "".join(collected),
                "provider_id": candidate.provider_id,
                "model": used_model,
                "task": task.to_dict(),
                "routing": decision.to_dict(),
                "context_summary_used": bool(prepared.summary),
                "summarized_count": prepared.summarized_count,
            }
            return

        if len(attempts) > 1 and last_error is not None:
            final_msg = f"All {len(attempts)} suitable AI models failed. Last error: {last_error.message}"
            final_code = last_error.code
        elif last_error is not None:
            final_msg = last_error.message
            final_code = last_error.code
        else:
            final_msg = "No suitable AI model is currently available."
            final_code = MissingConfigError.code
        yield {
            "type": "error",
            "private": True,
            "code": final_code,
            "message": final_msg,
        }
