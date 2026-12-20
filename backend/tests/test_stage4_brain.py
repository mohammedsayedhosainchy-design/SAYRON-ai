"""Stage 4 unit & transport tests for SAYRON Core AI Brain (pure stdlib unittest).

Uses a local loopback HTTP server to verify HTTP headers, payloads, SSE/NDJSON
streaming, error mapping, and cancellation WITHOUT claiming live cloud/Ollama
providers were tested.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from app.core.credentials import CredentialStore
from app.db.database import Database
from app.modules.core_brain import (
    AIProvider,
    ContextManager,
    CoreAIBrain,
    GeminiProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    ProviderRegistry,
    build_system_instruction,
    build_task_description,
    classify_intent,
)
from app.modules.core_brain.types import (
    AIRequest,
    AIResponse,
    AuthError,
    ChatTurn,
    ContextLengthError,
    GenerationCancelledError,
    MissingConfigError,
    PaidApprovalRequiredError,
    ProviderCapabilities,
    RateLimitError,
    StreamChunk,
)
from app.services.conversations_service import ConversationsService
from app.services.settings_service import SettingsService


class _MemoryCredentialStore(CredentialStore):
    def __init__(self, secrets: dict[str, str]) -> None:
        self._secrets = dict(secrets)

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
        is_paid: bool = False,
        supports_local: bool = False,
        configured: bool = True,
        chunks: list[str] | None = None,
        credential_ref: str = "",
        raise_on_stream: Exception | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.display_name = f"Stub {provider_id}"
        self.tier = "optional-paid" if is_paid else ("free-local" if supports_local else "free-tier")
        self.is_paid = is_paid
        self.default_model = "stub-model"
        self.credential_ref = credential_ref
        self._configured = configured
        self._chunks = chunks or ["Hello ", "from ", "stub."]
        self._raise_on_stream = raise_on_stream
        self.last_request: AIRequest | None = None
        self.capabilities = ProviderCapabilities(
            streaming=True,
            system_instruction=True,
            max_context_tokens=16000,
            supports_local_offline=supports_local,
        )

    def is_configured(self) -> bool:
        return self._configured

    def generate(self, request: AIRequest, *, cancel_event: threading.Event | None = None) -> AIResponse:
        self.last_request = request
        if cancel_event and cancel_event.is_set():
            raise GenerationCancelledError("stopped", provider_id=self.provider_id)
        if self._raise_on_stream:
            raise self._raise_on_stream
        return AIResponse(
            text="".join(self._chunks),
            provider_id=self.provider_id,
            model=self.default_model,
        )

    def stream_generate(self, request: AIRequest, *, cancel_event: threading.Event | None = None):
        self.last_request = request
        for part in self._chunks:
            if cancel_event and cancel_event.is_set():
                raise GenerationCancelledError("stopped", provider_id=self.provider_id)
            yield StreamChunk(kind="delta", text=part, provider_id=self.provider_id, model=self.default_model)
        if self._raise_on_stream:
            raise self._raise_on_stream
        yield StreamChunk(kind="done", provider_id=self.provider_id, model=self.default_model, finish_reason="stop")


class _MockHTTPState:
    def __init__(self) -> None:
        self.last_path: str = ""
        self.last_headers: dict[str, str] = {}
        self.last_body: dict[str, Any] = {}
        self.status_code: int = 200
        self.content_type: str = "application/json"
        self.response_bytes: bytes = b"{}"


def _start_mock_server(state: _MockHTTPState) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            state.last_path = self.path
            state.last_headers = {k.lower(): v for k, v in self.headers.items()}
            try:
                state.last_body = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                state.last_body = {}
            self.send_response(state.status_code)
            self.send_header("Content-Type", state.content_type)
            self.send_header("Content-Length", str(len(state.response_bytes)))
            self.end_headers()
            self.wfile.write(state.response_bytes)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


class TestStage4CoreBrain(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "sayron.db"
        self.backups_dir = self.root / "backups"
        self.db = Database(self.db_path, backups_dir=self.backups_dir)
        self.db.initialize()
        self.conv_svc = ConversationsService(self.db)
        self.settings_svc = SettingsService(self.db)
        self.settings_svc.seed_defaults()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_identity_and_intent_classification(self) -> None:
        prompt = build_system_instruction(
            agent_mode=True,
            context_summary="User asked about React architecture.",
            attachment_names=["brief.pdf"],
            organization="OSBD Digital Agency",
            display_name="Owner",
        )
        self.assertIn("SAYRON", prompt)
        self.assertIn("OSBD Digital Agency", prompt)
        self.assertIn("Stage 4", prompt)
        self.assertIn("brief.pdf", prompt)
        self.assertIn("Agent Mode", prompt)
        self.assertIn("React architecture", prompt)

        self.assertEqual(classify_intent("Fix this Python FastAPI bug").category, "coding")
        self.assertEqual(classify_intent("Open my browser and click submit").category, "computer_control")
        self.assertEqual(classify_intent("Draft a client proposal email for our agency").category, "business_automation")
        self.assertEqual(classify_intent("", has_attachments=True).category, "file_analysis")

        task = build_task_description("Compare the latest research benchmarks", agent_mode=True)
        self.assertEqual(task.intent, "research")
        self.assertTrue(task.needs_reasoning)
        self.assertTrue(task.needs_future_tools)
        self.assertEqual(task.suggested_thinking_level, "high")

    def test_unified_chat_intent_detection(self) -> None:
        self.assertEqual(classify_intent("Write an email").category, "writing")
        self.assertNotEqual(classify_intent("How do I open Chrome?").category, "computer_control")
        self.assertNotEqual(classify_intent("কিভাবে ক্রোম খুলবো?").category, "computer_control")
        self.assertEqual(classify_intent("Open Chrome").category, "computer_control")
        self.assertEqual(classify_intent("ক্রোম খোলো").category, "computer_control")
        self.assertEqual(classify_intent("Search Google for React").category, "research")
        self.assertEqual(classify_intent("Find my PDF file").category, "file_analysis")
        self.assertEqual(classify_intent("Summarize this video").category, "creative_media")
        self.assertEqual(classify_intent("Create a workflow to organize downloads").category, "business_automation")

    def test_context_manager_isolation_dedup_and_summary(self) -> None:
        mgr = ContextManager(max_context_tokens=560, summary_max_chars=300, min_recent_turns=2)
        rows = [
            {"conversation_id": "conv-a", "role": "user", "content": "Alpha intro " * 80, "status": "sent"},
            {"conversation_id": "conv-b", "role": "user", "content": "SHOULD NOT LEAK", "status": "sent"},
            {"conversation_id": "conv-a", "role": "assistant", "content": "Error noise", "status": "error"},
            {"conversation_id": "conv-a", "role": "user", "content": "Alpha intro " * 80, "status": "sent"},  # duplicate adjacent
            {"conversation_id": "conv-a", "role": "assistant", "content": "Reply one " * 70, "status": "sent"},
            {"conversation_id": "conv-a", "role": "user", "content": "Question two " * 70, "status": "sent"},
            {"conversation_id": "conv-a", "role": "assistant", "content": "Answer two " * 60, "status": "sent"},
            {"conversation_id": "conv-a", "role": "user", "content": "Latest question", "status": "sent"},
        ]
        prepared = mgr.prepare(rows, target_conversation_id="conv-a", system_overhead_tokens=100)
        joined = " ".join(t.content for t in prepared.turns)
        self.assertNotIn("SHOULD NOT LEAK", joined)
        self.assertNotIn("Error noise", joined)
        self.assertGreaterEqual(prepared.dropped_duplicate_count, 1)
        self.assertGreaterEqual(prepared.summarized_count, 1)
        self.assertIn("Alpha intro", prepared.summary)
        self.assertEqual(prepared.turns[-1].content, "Latest question")

    def test_gemini_transport_payload_headers_streaming_and_errors(self) -> None:
        state = _MockHTTPState()
        server, base_url = _start_mock_server(state)
        try:
            secret = "gm-test-secret-do-not-leak-9999"
            creds = _MemoryCredentialStore({"env:GEMINI_API_KEY": secret})
            provider = GeminiProvider(
                credential_store=creds,
                endpoint=f"{base_url}/v1beta/interactions",
            )
            req = AIRequest(
                messages=(ChatTurn(role="user", content="Say hi"),),
                system_instruction="Be concise.",
                thinking_level="low",
            )

            # Non-streaming check
            state.status_code = 200
            state.content_type = "application/json"
            state.response_bytes = json.dumps(
                {
                    "output_text": "Hi there!",
                    "steps": [{"type": "model_output", "content": [{"type": "text", "text": "Hi there!"}]}],
                }
            ).encode("utf-8")
            resp = provider.generate(req)
            self.assertEqual(resp.text, "Hi there!")
            self.assertEqual(resp.model, "gemini-helium")
            self.assertEqual(state.last_headers.get("x-goog-api-key"), secret)
            self.assertNotIn(secret, state.last_path)
            self.assertIs(state.last_body.get("store"), False)
            self.assertNotIn("temperature", state.last_body.get("generation_config", {}))
            self.assertNotIn("top_p", state.last_body.get("generation_config", {}))
            self.assertNotIn("top_k", state.last_body.get("generation_config", {}))
            self.assertEqual(state.last_body.get("generation_config", {}).get("thinking_level"), "low")

            # Streaming SSE check
            state.content_type = "text/event-stream"
            state.response_bytes = (
                'data: {"event_type":"interaction.created","interaction":{"id":"i1"}}\n\n'
                'data: {"event_type":"step.delta","delta":{"type":"text","text":"One "}}\n\n'
                'data: {"event_type":"step.delta","delta":{"type":"text","text":"two"}}\n\n'
                'data: {"event_type":"interaction.completed"}\n\n'
            ).encode("utf-8")
            chunks = list(provider.stream_generate(req))
            self.assertEqual("".join(c.text for c in chunks if c.kind == "delta"), "One two")
            self.assertIn("alt=sse", state.last_path)

            # Auth error scrubbing check
            state.status_code = 403
            state.content_type = "application/json"
            state.response_bytes = json.dumps({"error": {"message": f"bad key {secret}"}}).encode("utf-8")
            with self.assertRaises(AuthError) as auth_ctx:
                provider.generate(req)
            self.assertNotIn(secret, auth_ctx.exception.message)

            # Rate limit check
            state.status_code = 429
            state.response_bytes = json.dumps({"error": {"message": "quota exceeded"}}).encode("utf-8")
            with self.assertRaises(RateLimitError):
                provider.generate(req)
        finally:
            server.shutdown()
            server.server_close()

    def test_openai_compat_and_ollama_transport(self) -> None:
        state = _MockHTTPState()
        server, base_url = _start_mock_server(state)
        try:
            secret = "groq-secret-value-xyz-123"
            creds = _MemoryCredentialStore({"env:GROQ_API_KEY": secret})
            openai_provider = OpenAICompatibleProvider(
                provider_id="groq",
                display_name="Groq",
                base_url=f"{base_url}/v1",
                default_model="llama-3.3-70b-versatile",
                credential_ref="env:GROQ_API_KEY",
                credential_store=creds,
            )
            req = AIRequest(messages=(ChatTurn(role="user", content="Hello"),), system_instruction="Sys")
            state.status_code = 200
            state.content_type = "text/event-stream"
            state.response_bytes = (
                'data: {"model":"llama-3.3-70b-versatile","choices":[{"delta":{"content":"Stream "}}]}\n\n'
                'data: {"model":"llama-3.3-70b-versatile","choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\n'
                'data: [DONE]\n\n'
            ).encode("utf-8")
            text = "".join(c.text for c in openai_provider.stream_generate(req) if c.kind == "delta")
            self.assertEqual(text, "Stream OK")
            self.assertEqual(state.last_headers.get("authorization"), f"Bearer {secret}")

            # Context length error mapping
            state.status_code = 400
            state.content_type = "application/json"
            state.response_bytes = json.dumps(
                {"error": {"message": "maximum context length exceeded"}}
            ).encode("utf-8")
            with self.assertRaises(ContextLengthError):
                openai_provider.generate(req)

            # Ollama NDJSON stream check
            ollama = OllamaProvider(base_url=base_url, default_model="llama3.2")
            state.status_code = 200
            state.content_type = "application/x-ndjson"
            state.response_bytes = (
                '{"message":{"content":"Local "},"done":false}\n'
                '{"message":{"content":"reply"},"done":true,"done_reason":"stop"}\n'
            ).encode("utf-8")
            ollama_text = "".join(c.text for c in ollama.stream_generate(req) if c.kind == "delta")
            self.assertEqual(ollama_text, "Local reply")
            self.assertEqual(state.last_path, "/api/chat")
        finally:
            server.shutdown()
            server.server_close()

    def test_orchestrator_persistence_restart_cancel_retry_and_secret_protection(self) -> None:
        secret = "super-secret-gemini-key-88888"
        creds = _MemoryCredentialStore({"env:GEMINI_API_KEY": secret})
        stub = _StubProvider("gemini", chunks=["Answer ", "one."], credential_ref="env:GEMINI_API_KEY")
        registry = ProviderRegistry({"gemini": stub})

        brain = CoreAIBrain(
            db=self.db,
            conversations=self.conv_svc,
            settings_svc=self.settings_svc,
            registry=registry,
            credential_store=creds,
            allow_paid_apis=False,
            probe_local_providers=False,
        )

        # Streaming turn saved in SQLite
        events = list(brain.stream_turn(conversation_id=None, content="Remember my name is Tariq."))
        self.assertEqual(events[0]["type"], "meta")
        self.assertEqual(events[-1]["type"], "done")
        conv_id = events[-1]["conversation_id"]
        self.assertEqual(events[-1]["assistant_message"]["content"], "Answer one.")

        # Simulated restart: new DB handle + new CoreAIBrain sees persisted conversation history
        restarted_db = Database(self.db_path, backups_dir=self.backups_dir)
        restarted_conv = ConversationsService(restarted_db)
        restarted_settings = SettingsService(restarted_db)
        restarted_brain = CoreAIBrain(
            db=restarted_db,
            conversations=restarted_conv,
            settings_svc=restarted_settings,
            registry=registry,
            credential_store=creds,
            probe_local_providers=False,
        )
        turn2 = restarted_brain.run_turn(conversation_id=conv_id, content="What is my name?")
        self.assertEqual(turn2.assistant_message["status"], "sent")
        assert stub.last_request is not None
        self.assertEqual(len(stub.last_request.messages), 3)
        self.assertIn("Tariq", stub.last_request.messages[0].content)

        # Cancellation mid-stream records honest partial error
        cancel_ev = threading.Event()
        stream_gen = restarted_brain.stream_turn(
            conversation_id=conv_id,
            content="Stream something long",
            cancel_event=cancel_ev,
        )
        seen_types = []
        for ev in stream_gen:
            seen_types.append(ev["type"])
            if ev["type"] == "delta":
                cancel_ev.set()
        self.assertIn("error", seen_types)
        conv_after_cancel = restarted_conv.get_conversation(conv_id)
        assert conv_after_cancel is not None
        self.assertEqual(conv_after_cancel["messages"][-1]["status"], "error")
        self.assertIn("Generation interrupted", conv_after_cancel["messages"][-1]["content"])

        # Retry replaces the errored assistant message without duplicating user turn
        user_count_before = sum(1 for m in conv_after_cancel["messages"] if m["role"] == "user")
        retry_events = list(restarted_brain.stream_turn(conversation_id=conv_id, content="", is_retry=True))
        self.assertEqual(retry_events[-1]["type"], "done")
        conv_after_retry = restarted_conv.get_conversation(conv_id)
        assert conv_after_retry is not None
        user_count_after = sum(1 for m in conv_after_retry["messages"] if m["role"] == "user")
        self.assertEqual(user_count_before, user_count_after)
        self.assertEqual(conv_after_retry["messages"][-1]["status"], "sent")

        # Secret must NEVER leak in status, messages, or activity logs
        status_json = json.dumps(restarted_brain.get_status())
        self.assertNotIn(secret, status_json)
        failing_stub = _StubProvider(
            "gemini",
            credential_ref="env:GEMINI_API_KEY",
            raise_on_stream=AuthError(f"Rejected key {secret}", provider_id="gemini"),
        )
        leak_brain = CoreAIBrain(
            db=restarted_db,
            conversations=restarted_conv,
            settings_svc=restarted_settings,
            registry=ProviderRegistry({"gemini": failing_stub}),
            credential_store=creds,
            probe_local_providers=False,
        )
        fail_events = list(leak_brain.stream_turn(conversation_id=conv_id, content="Trigger error"))
        self.assertEqual(fail_events[-1]["type"], "error")
        self.assertNotIn(secret, json.dumps(fail_events))
        with restarted_db.connection() as conn:
            all_msgs = " ".join(r["content"] for r in conn.execute("SELECT content FROM messages").fetchall())
            all_logs = " ".join(r["message"] for r in conn.execute("SELECT message FROM activity_logs").fetchall())
        self.assertNotIn(secret, all_msgs)
        self.assertNotIn(secret, all_logs)

    def test_paid_gate_local_only_and_missing_config(self) -> None:
        # Unconfigured free providers + configured paid provider MUST be blocked by default
        paid_stub = _StubProvider("deepseek", is_paid=True, configured=True)
        self.settings_svc.update_provider("deepseek", enabled=True)
        brain = CoreAIBrain(
            db=self.db,
            conversations=self.conv_svc,
            settings_svc=self.settings_svc,
            registry=ProviderRegistry({"deepseek": paid_stub}),
            allow_paid_apis=False,
            probe_local_providers=False,
        )
        with self.assertRaises(PaidApprovalRequiredError):
            brain.run_turn(conversation_id=None, content="Hello paid")

        # Local-only privacy mode blocks cloud providers
        cloud_stub = _StubProvider("gemini", is_paid=False, supports_local=False, configured=True)
        self.settings_svc.update_settings({"security": {"localOnlyPrivacyMode": True}})
        brain_local = CoreAIBrain(
            db=self.db,
            conversations=self.conv_svc,
            settings_svc=self.settings_svc,
            registry=ProviderRegistry({"gemini": cloud_stub}),
            probe_local_providers=False,
        )
        with self.assertRaises(MissingConfigError) as ctx:
            brain_local.run_turn(conversation_id=None, content="Private data")
        self.assertIn("Local-only", ctx.exception.message)


if __name__ == "__main__":
    unittest.main()
