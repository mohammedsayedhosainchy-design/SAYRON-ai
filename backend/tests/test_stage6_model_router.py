"""Stage 6 unit & integration tests for SAYRON Intelligent Model Router (pure stdlib unittest).

All provider interactions use deterministic in-memory stubs. Live cloud APIs, live
rate limits, local Ollama, and Windows Credential Manager require real desktop testing.
"""

from __future__ import annotations

import tempfile
import threading
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from app.core.credentials import CredentialStore
from app.db.database import Database
from app.db.migrations import LATEST_SCHEMA_VERSION
from app.modules.core_brain.orchestrator import CoreAIBrain
from app.modules.core_brain.providers.base import AIProvider
from app.modules.core_brain.providers.registry import ProviderRegistry
from app.modules.core_brain.types import (
    AIRequest,
    AIResponse,
    MissingConfigError,
    PaidApprovalRequiredError,
    ProviderCapabilities,
    ProviderError,
    RateLimitError,
    StreamChunk,
)
from app.modules.model_router import (
    IntelligentModelRouter,
    ProviderHealthMonitor,
    classify_task,
)
from app.services.conversations_service import ConversationsService
from app.services.settings_service import SettingsService


class _MemoryCredentialStore(CredentialStore):
    def __init__(self, secrets: dict[str, str] | None = None) -> None:
        self._secrets = dict(secrets or {})

    def is_configured(self, credential_ref: str) -> bool:
        val = self.get_secret(credential_ref)
        return bool(val and val.strip())

    def get_secret(self, credential_ref: str) -> str | None:
        return self._secrets.get(credential_ref)


class _StubProvider(AIProvider):
    def __init__(
        self,
        provider_id: str,
        *,
        display_name: str | None = None,
        default_model: str = "stub-model",
        is_paid: bool = False,
        supports_local: bool = False,
        configured: bool = True,
        credential_ref: str = "",
        max_context_tokens: int = 32_000,
        chunks: list[str] | None = None,
        raise_before_delta: Exception | None = None,
        raise_after_first_delta: Exception | None = None,
        raise_on_generate: Exception | None = None,
        empty_response: bool = False,
    ) -> None:
        self.provider_id = provider_id
        self.display_name = display_name or f"Stub {provider_id}"
        self.tier = "optional-paid" if is_paid else ("free-local" if supports_local else "free-tier")
        self.is_paid = is_paid
        self.default_model = default_model
        self.credential_ref = credential_ref
        self._configured = configured
        self._chunks = chunks if chunks is not None else [f"Reply from {provider_id}."]
        self._raise_before_delta = raise_before_delta
        self._raise_after_first_delta = raise_after_first_delta
        self._raise_on_generate = raise_on_generate
        self._empty_response = empty_response
        self.generate_calls: list[AIRequest] = []
        self.stream_calls: list[AIRequest] = []
        self.capabilities = ProviderCapabilities(
            streaming=True,
            system_instruction=True,
            max_context_tokens=max_context_tokens,
            supports_local_offline=supports_local,
        )

    def is_configured(self) -> bool:
        return self._configured

    def generate(self, request: AIRequest, *, cancel_event: threading.Event | None = None) -> AIResponse:
        self.generate_calls.append(request)
        if self._raise_on_generate:
            raise self._raise_on_generate
        text = "" if self._empty_response else "".join(self._chunks)
        return AIResponse(
            text=text,
            provider_id=self.provider_id,
            model=request.model or self.default_model,
        )

    def stream_generate(
        self,
        request: AIRequest,
        *,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[StreamChunk]:
        self.stream_calls.append(request)
        if self._raise_before_delta:
            raise self._raise_before_delta
        if self._empty_response:
            yield StreamChunk(kind="done", model=request.model or self.default_model)
            return
        for idx, text in enumerate(self._chunks):
            yield StreamChunk(kind="delta", text=text, model=request.model or self.default_model)
            if idx == 0 and self._raise_after_first_delta:
                raise self._raise_after_first_delta
        yield StreamChunk(kind="done", model=request.model or self.default_model)


class _FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Stage6ModelRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "sayron_test.db"
        self.backups_dir = Path(self._tmpdir.name) / "backups"
        self.db = Database(self.db_path, backups_dir=self.backups_dir)
        self.db.initialize()
        self.creds = _MemoryCredentialStore(
            {
                "env:GEMINI_API_KEY": "sk-super-secret-gemini-1234567890",
                "env:GROQ_API_KEY": "sk-super-secret-groq-1234567890",
                "env:OPENROUTER_API_KEY": "sk-super-secret-or-1234567890",
                "env:DEEPSEEK_API_KEY": "sk-super-secret-ds-1234567890",
            }
        )
        self.settings = SettingsService(self.db, credential_store=self.creds)
        self.settings.seed_defaults()
        self.conversations = ConversationsService(self.db)
        self.clock = _FakeClock()
        self.health_monitor = ProviderHealthMonitor(
            rate_limit_cooldown_seconds=60.0,
            failure_cooldown_seconds=20.0,
            clock=self.clock,
        )

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _build_brain(
        self,
        providers: dict[str, AIProvider],
        *,
        allow_paid_apis: bool = False,
    ) -> CoreAIBrain:
        registry = ProviderRegistry(providers)
        router = IntelligentModelRouter(
            registry=registry,
            health_monitor=self.health_monitor,
            allow_paid_apis=allow_paid_apis,
            probe_local=False,
        )
        return CoreAIBrain(
            db=self.db,
            conversations=self.conversations,
            settings_svc=self.settings,
            registry=registry,
            credential_store=self.creds,
            allow_paid_apis=allow_paid_apis,
            probe_local_providers=False,
            router=router,
            health_monitor=self.health_monitor,
        )

    def _enable_providers(self, enabled_map: dict[str, bool]) -> None:
        for pid, enabled in enabled_map.items():
            self.settings.update_provider(pid, enabled=enabled)

    # 1. Task classification (all 8 categories + attachments + Focus bias + privacy)
    def test_task_classification_all_eight_categories(self) -> None:
        cases = [
            ("Hey there, how are you today?", False, [], [], None, "general_conversation"),
            ("Fix the Python traceback in my FastAPI endpoint and refactor the function", False, [], [], None, "coding_debugging"),
            ("Compare market trends and research renewable energy adoption with sources", False, [], [], None, "research_analysis"),
            ("Draft a warm client email and rewrite this blog post headline", False, [], [], None, "writing_content"),
            ("Prove whether this algorithm terminates and analyze the logical trade-offs step by step", False, [], [], None, "reasoning_problem_solving"),
            ("Describe what is in this screenshot and inspect the image layout", False, ["image"], ["shot.png"], None, "image_tasks"),
            ("Summarize the attached PDF contract and extract the key invoice clauses", False, ["document"], ["contract.pdf"], None, "document_processing"),
            ("Automate my Windows backup workflow and schedule a multi-step agent plan", True, [], [], None, "automation_agent"),
        ]
        for prompt, agent_mode, kinds, names, focus, expected in cases:
            with self.subTest(expected=expected):
                res = classify_task(
                    prompt,
                    agent_mode=agent_mode,
                    has_attachments=bool(names),
                    attachment_kinds=kinds,
                    attachment_names=names,
                    focus_category=focus,
                )
                self.assertEqual(res.category, expected)

        # Focus Mode bias applies when text itself is generic.
        focus_res = classify_task("Let's get started", focus_category="coding")
        self.assertEqual(focus_res.category, "coding_debugging")

        # Privacy-sensitive prompt detection.
        priv_res = classify_task("Review this confidential client payroll invoice")
        self.assertTrue(priv_res.privacy_sensitive)

    # 2. Intelligent model selection + context headroom + preferred provider + latency EMA
    def test_model_selection_prefers_task_specialist_and_respects_preference(self) -> None:
        gemini = _StubProvider("gemini", default_model="gemini-3.5-flash-lite", credential_ref="env:GEMINI_API_KEY")
        openrouter = _StubProvider("openrouter", default_model="qwen/qwen3-coder:free", credential_ref="env:OPENROUTER_API_KEY")
        self._enable_providers({"ollama": False, "gemini": True, "groq": False, "openrouter": True, "deepseek": False, "qwen": False})
        self.settings.update_provider("openrouter", default_model="qwen/qwen3-coder:free", models=["qwen/qwen3-coder:free"])
        self.settings.update_provider("gemini", default_model="gemini-3.5-flash-lite", models=["gemini-3.5-flash-lite"])

        brain = self._build_brain({"gemini": gemini, "openrouter": openrouter})
        preview = brain.preview_routing("Debug this TypeScript async function and fix the SQL query bug")
        self.assertEqual(preview["selected"]["provider_id"], "openrouter")
        self.assertEqual(preview["selected"]["model_id"], "qwen/qwen3-coder:free")

        # Preferred provider boosts Gemini cleanly when explicitly requested.
        self.settings.update_settings({"routing": {"preferredProviderId": "gemini"}})
        pref_preview = brain.preview_routing("Debug this TypeScript async function and fix the SQL query bug")
        self.assertEqual(pref_preview["selected"]["provider_id"], "gemini")

    def test_observed_latency_ema_influences_ranking(self) -> None:
        groq = _StubProvider("groq", default_model="llama-3.3-70b-versatile", credential_ref="env:GROQ_API_KEY")
        gemini = _StubProvider("gemini", default_model="gemini-3.5-flash-lite", credential_ref="env:GEMINI_API_KEY")
        self._enable_providers({"ollama": False, "gemini": True, "groq": True, "openrouter": False, "deepseek": False, "qwen": False})
        brain = self._build_brain({"groq": groq, "gemini": gemini})

        # Mark groq very slow and gemini very fast via passive monitor.
        self.health_monitor.record_success("groq", latency_ms=12_000)
        self.health_monitor.record_success("gemini", latency_ms=250)
        preview = brain.preview_routing("Say hi")
        self.assertEqual(preview["selected"]["provider_id"], "gemini")

    # 3. Free-first routing
    def test_free_first_routing_beats_paid_even_when_paid_permitted(self) -> None:
        gemini = _StubProvider("gemini", default_model="gemini-3.5-flash-lite", credential_ref="env:GEMINI_API_KEY")
        deepseek = _StubProvider("deepseek", default_model="deepseek-reasoner", is_paid=True, credential_ref="env:DEEPSEEK_API_KEY")
        self._enable_providers({"ollama": False, "gemini": True, "groq": False, "openrouter": False, "deepseek": True, "qwen": False})
        self.settings.update_settings({"routing": {"freeOnlyMode": False, "paidApiPermission": True}})

        brain = self._build_brain({"gemini": gemini, "deepseek": deepseek}, allow_paid_apis=True)
        res = brain.run_turn(conversation_id=None, content="Solve this hard math proof step by step")
        self.assertEqual(res.provider_id, "gemini")
        self.assertIsNotNone(res.routing)
        self.assertTrue(res.routing.free_first_applied)
        self.assertFalse(res.routing.selected_is_paid)
        self.assertEqual(len(deepseek.generate_calls), 0)

    # 4. Paid API permission enforcement (double gate)
    def test_paid_api_blocked_without_explicit_permission_and_server_flag(self) -> None:
        deepseek = _StubProvider("deepseek", default_model="deepseek-chat", is_paid=True, credential_ref="env:DEEPSEEK_API_KEY")
        self._enable_providers({"ollama": False, "gemini": False, "groq": False, "openrouter": False, "deepseek": True, "qwen": False})

        # Gate 1: Server flag false blocks paid even if UI requests it.
        self.settings.update_settings({"routing": {"freeOnlyMode": False, "paidApiPermission": True}})
        locked_brain = self._build_brain({"deepseek": deepseek}, allow_paid_apis=False)
        with self.assertRaises(PaidApprovalRequiredError):
            locked_brain.run_turn(conversation_id=None, content="Hello", allow_paid_once=True)
        self.assertEqual(len(deepseek.generate_calls), 0)

        # Gate 2: Server flag true, but freeOnlyMode=True blocks paid.
        self.settings.update_settings({"routing": {"freeOnlyMode": True, "paidApiPermission": False}})
        brain = self._build_brain({"deepseek": deepseek}, allow_paid_apis=True)
        with self.assertRaises(PaidApprovalRequiredError):
            brain.run_turn(conversation_id=None, content="Hello")
        self.assertEqual(len(deepseek.generate_calls), 0)

        # Explicit one-turn user approval allows the request.
        res = brain.run_turn(conversation_id=None, content="Hello", allow_paid_once=True)
        self.assertEqual(res.provider_id, "deepseek")
        self.assertTrue(res.routing.selected_is_paid)

    # 5 & 6. Provider failure, secret redaction, automatic fallback, bounds, no partial splice
    def test_automatic_fallback_and_secret_redaction(self) -> None:
        secret = "sk-super-secret-gemini-1234567890"
        failing_gemini = _StubProvider(
            "gemini",
            default_model="gemini-helium",
            credential_ref="env:GEMINI_API_KEY",
            raise_on_generate=ProviderError(f"Upstream rejected key {secret}", provider_id="gemini"),
        )
        healthy_groq = _StubProvider(
            "groq",
            default_model="llama-3.3-70b-versatile",
            credential_ref="env:GROQ_API_KEY",
            chunks=["Recovered via Groq."],
        )
        self._enable_providers({"ollama": False, "gemini": True, "groq": True, "openrouter": False, "deepseek": False, "qwen": False})

        brain = self._build_brain({"gemini": failing_gemini, "groq": healthy_groq})
        res = brain.run_turn(conversation_id=None, content="Write a clean architecture summary")
        self.assertEqual(res.provider_id, "groq")
        self.assertEqual(res.assistant_message["content"], "Recovered via Groq.")
        self.assertTrue(res.routing.fallback_used)
        self.assertEqual(res.routing.fallback_count, 1)
        # Ensure user message was persisted exactly once (no duplicate on fallback).
        conv = self.conversations.get_conversation(res.conversation_id)
        user_msgs = [m for m in conv["messages"] if m["role"] == "user"]
        self.assertEqual(len(user_msgs), 1)
        # Ensure secret was redacted from routing attempt error message.
        first_attempt = res.routing.attempts[0]
        self.assertNotIn(secret, first_attempt.error_message)

    def test_stream_fallback_before_delta_and_no_splice_after_delta(self) -> None:
        failing_before = _StubProvider(
            "gemini",
            default_model="gemini-helium",
            credential_ref="env:GEMINI_API_KEY",
            raise_before_delta=ProviderError("Network timeout", provider_id="gemini", code="timeout"),
        )
        healthy_groq = _StubProvider(
            "groq",
            default_model="llama-3.3-70b-versatile",
            credential_ref="env:GROQ_API_KEY",
            chunks=["Clean ", "streamed reply."],
        )
        self._enable_providers({"ollama": False, "gemini": True, "groq": True, "openrouter": False, "deepseek": False, "qwen": False})
        brain = self._build_brain({"gemini": failing_before, "groq": healthy_groq})

        events = list(brain.stream_turn(conversation_id=None, content="Analyze this architecture"))
        types = [e["type"] for e in events]
        self.assertEqual(types[0], "meta")
        self.assertEqual(types[-1], "done")
        self.assertEqual(events[0]["provider_id"], "groq")
        self.assertEqual(events[-1]["routing"]["fallback_used"], True)

        # Now verify NO mid-sentence splice if failure happens AFTER the first delta.
        partial_fail = _StubProvider(
            "gemini",
            default_model="gemini-helium",
            credential_ref="env:GEMINI_API_KEY",
            chunks=["Started ", "sentence"],
            raise_after_first_delta=ProviderError("Connection dropped mid-stream", provider_id="gemini"),
        )
        backup_groq = _StubProvider("groq", default_model="llama-3.3-70b-versatile", credential_ref="env:GROQ_API_KEY")
        self.health_monitor.clear_provider("gemini")
        self.health_monitor.clear_provider("groq")
        brain2 = self._build_brain({"gemini": partial_fail, "groq": backup_groq})
        events2 = list(brain2.stream_turn(conversation_id=None, content="Analyze this architecture"))
        self.assertEqual(events2[0]["provider_id"], "gemini")
        self.assertEqual(events2[-1]["type"], "error")
        self.assertEqual(len(backup_groq.stream_calls), 0)

    def test_all_providers_failing_reports_clear_error_without_loop(self) -> None:
        g = _StubProvider("gemini", raise_on_generate=ProviderError("Down 1", provider_id="gemini"))
        q = _StubProvider("groq", raise_on_generate=ProviderError("Down 2", provider_id="groq"))
        o = _StubProvider("openrouter", raise_on_generate=ProviderError("Down 3", provider_id="openrouter"))
        self._enable_providers({"ollama": False, "gemini": True, "groq": True, "openrouter": True, "deepseek": False, "qwen": False})
        self.settings.update_settings({"routing": {"maxFallbacks": 1}})

        brain = self._build_brain({"gemini": g, "groq": q, "openrouter": o})
        with self.assertRaises(ProviderError) as ctx:
            brain.run_turn(conversation_id=None, content="Test bounded retry")
        self.assertIn("All 2 suitable AI models failed", str(ctx.exception))
        total_calls = len(g.generate_calls) + len(q.generate_calls) + len(o.generate_calls)
        self.assertEqual(total_calls, 2)

    # 7. Rate limit handling & cooldown recovery
    def test_rate_limit_cooldown_skips_provider_then_recovers(self) -> None:
        gemini = _StubProvider(
            "gemini",
            default_model="gemini-helium",
            credential_ref="env:GEMINI_API_KEY",
            raise_on_generate=RateLimitError("429 quota exceeded", provider_id="gemini"),
        )
        groq = _StubProvider("groq", default_model="llama-3.3-70b-versatile", credential_ref="env:GROQ_API_KEY")
        self._enable_providers({"ollama": False, "gemini": True, "groq": True, "openrouter": False, "deepseek": False, "qwen": False})
        brain = self._build_brain({"gemini": gemini, "groq": groq})

        # First call hits gemini 429 and falls back to groq.
        res1 = brain.run_turn(conversation_id=None, content="Research AI routing")
        self.assertEqual(res1.provider_id, "groq")
        self.assertEqual(len(gemini.generate_calls), 1)

        # Second call immediately skips rate-limited gemini (0 extra calls to gemini).
        res2 = brain.run_turn(conversation_id=None, content="Research AI routing again")
        self.assertEqual(res2.provider_id, "groq")
        self.assertEqual(len(gemini.generate_calls), 1)
        excluded_codes = {e.provider_id: e.reason_code for e in res2.routing.excluded_candidates}
        self.assertEqual(excluded_codes.get("gemini"), "rate_limited")

        # After cooldown elapses, gemini exits rate_limited exclusion and is eligible again.
        self.clock.advance(65.0)
        gemini._raise_on_generate = None
        preview_after = brain.preview_routing("Research AI routing after cooldown")
        excluded_after = {e["provider_id"]: e["reason_code"] for e in preview_after["excluded"]}
        self.assertNotIn("gemini", excluded_after)
        res3 = brain.run_turn(
            conversation_id=None,
            content="Research AI routing after cooldown",
            preferred_provider_id="gemini",
        )
        self.assertEqual(res3.provider_id, "gemini")

    # 8. Unavailable providers excluded honestly
    def test_unavailable_providers_excluded_with_reason_codes(self) -> None:
        unconf = _StubProvider("gemini", configured=False, credential_ref="env:GEMINI_API_KEY")
        disabled = _StubProvider("groq", configured=True, credential_ref="env:GROQ_API_KEY")
        self._enable_providers({"ollama": False, "gemini": True, "groq": False, "openrouter": False, "deepseek": False, "qwen": False})
        brain = self._build_brain({"gemini": unconf, "groq": disabled})

        with self.assertRaises(MissingConfigError):
            brain.preview_routing("Hello")

        status = brain.get_routing_status()
        self.assertEqual(status["router_stage"], 6)
        by_id = {p["provider_id"]: p for p in status["providers"]}
        self.assertFalse(by_id["gemini"]["is_configured"])
        self.assertFalse(by_id["groq"]["enabled"])

    # 9. Privacy & local-only restrictions
    def test_local_only_and_privacy_session_isolation(self) -> None:
        ollama = _StubProvider("ollama", default_model="llama3.2", supports_local=True, chunks=["Local private reply."])
        gemini = _StubProvider("gemini", default_model="gemini-helium", credential_ref="env:GEMINI_API_KEY")
        self._enable_providers({"ollama": True, "gemini": True, "groq": False, "openrouter": False, "deepseek": False, "qwen": False})
        self.settings.update_settings(
            {
                "security": {"localOnlyPrivacyMode": True},
                "routing": {"multiModelCollaboration": True},
            }
        )

        brain = self._build_brain({"ollama": ollama, "gemini": gemini})
        # Privacy Session with local-only mode MUST use Ollama, skip cloud even for collaboration, and write 0 DB rows.
        events = list(
            brain.stream_private_turn(
                history=[],
                content="Compare options and write a detailed multi-step security architecture plan",
                agent_mode=True,
            )
        )
        self.assertEqual(events[-1]["type"], "done")
        self.assertEqual(events[-1]["provider_id"], "ollama")
        self.assertEqual(len(gemini.generate_calls), 0)
        self.assertEqual(len(gemini.stream_calls), 0)

        # Verify zero SQLite writes to conversations, messages, or activity_logs.
        with self.db.connection() as conn:
            conv_count = conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            msg_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            act_count = conn.execute("SELECT COUNT(*) FROM activity_logs").fetchone()[0]
        self.assertEqual(conv_count, 0)
        self.assertEqual(msg_count, 0)
        # Only provider_updated logs from setUp/test helper may exist, zero ai_response_generated entries.
        with self.db.connection() as conn:
            ai_act = conn.execute(
                "SELECT COUNT(*) FROM activity_logs WHERE event_type LIKE 'ai_%'"
            ).fetchone()[0]
        self.assertEqual(ai_act, 0)
        self.assertGreaterEqual(act_count, 0)

        # When local-only is ON and Ollama is disabled, cloud MUST remain blocked.
        self._enable_providers({"ollama": False})
        err_events = list(brain.stream_private_turn(history=[], content="Hello"))
        self.assertEqual(err_events[-1]["type"], "error")
        self.assertEqual(err_events[-1]["code"], MissingConfigError.code)

    # 10. Multi-model collaboration (works even when fallback disabled, graceful reviewer failure)
    def test_multi_model_collaboration_and_graceful_reviewer_failure(self) -> None:
        gemini = _StubProvider(
            "gemini",
            default_model="gemini-helium",
            credential_ref="env:GEMINI_API_KEY",
            chunks=["Initial draft answer."],
        )
        groq = _StubProvider(
            "groq",
            default_model="llama-3.3-70b-versatile",
            credential_ref="env:GROQ_API_KEY",
            chunks=["Refined final answer."],
        )
        self._enable_providers({"ollama": False, "gemini": True, "groq": True, "openrouter": False, "deepseek": False, "qwen": False})
        self.settings.update_settings(
            {
                "routing": {
                    "multiModelCollaboration": True,
                    "fallbackEnabled": False,  # Reviewer must still be selected!
                }
            }
        )

        brain = self._build_brain({"gemini": gemini, "groq": groq})
        # Simple greeting skips collaboration.
        simple = brain.run_turn(conversation_id=None, content="Hi")
        self.assertFalse(simple.routing.collaboration.used)

        # Complex / agent task triggers draft -> review.
        complex_prompt = "Design a distributed caching and database migration architecture and compare trade-offs step by step"
        res = brain.run_turn(conversation_id=None, content=complex_prompt, agent_mode=True)
        self.assertTrue(res.routing.collaboration.used)
        self.assertEqual(res.assistant_message["content"], "Refined final answer.")
        self.assertEqual(res.routing.collaboration.reviewer_provider_id, "groq")

        # Streaming collaboration delivers refined output without flashing the unreviewed draft.
        events = list(brain.stream_turn(conversation_id=None, content=complex_prompt, agent_mode=True))
        deltas = "".join(e["text"] for e in events if e["type"] == "delta")
        self.assertEqual(deltas, "Refined final answer.")
        self.assertTrue(events[-1]["routing"]["collaboration"]["used"])

        # If reviewer fails, keep primary answer cleanly.
        groq._raise_on_generate = ProviderError("Reviewer unavailable", provider_id="groq")
        self.health_monitor.clear_provider("groq")
        res_fallback = brain.run_turn(conversation_id=None, content=complex_prompt, agent_mode=True)
        self.assertEqual(res_fallback.assistant_message["content"], "Initial draft answer.")
        self.assertFalse(res_fallback.routing.collaboration.used)
        self.assertIn("kept primary answer", res_fallback.routing.collaboration.note)

    # 11. Settings persistence & non-breaking version contracts
    def test_routing_settings_persistence_and_stage_compatibility(self) -> None:
        self.assertGreaterEqual(LATEST_SCHEMA_VERSION, 5)
        updated = self.settings.update_settings(
            {
                "routing": {
                    "autoRouting": False,
                    "preferredProviderId": "groq",
                    "maxFallbacks": 99,  # must clamp to 5
                    "showRoutingDetails": True,
                }
            }
        )
        self.assertFalse(updated["routing"]["autoRouting"])
        self.assertEqual(updated["routing"]["preferredProviderId"], "groq")
        self.assertEqual(updated["routing"]["maxFallbacks"], 5)
        self.assertTrue(updated["routing"]["showRoutingDetails"])

        brain = self._build_brain({})
        status = brain.get_status(probe_local=False)
        # Preserve Stage 4 contract asserted by test_api.py while exposing Stage 6 additively.
        self.assertEqual(status["stage"], 4)
        self.assertEqual(status["router_stage"], 6)


if __name__ == "__main__":
    unittest.main()
