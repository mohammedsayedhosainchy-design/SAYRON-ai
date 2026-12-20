"""Stage 15 Advanced Voice Assistant unit tests (pure stdlib unittest).

MOCKED vs REAL BOUNDARY:
- Uses mocked VoiceSpeechAdapter, stub AIProvider implementations, and a mocked
  ComputerPlatformAdapter to test permission gates, Bengali/English detection,
  playback non-overlap/interruption, Privacy Session isolation, spoken credential
  redaction, deliberate Computer Operator command authorization, and provider fallback
  deterministically on Linux CI.
- TestLocalVoiceAdapterHonesty exercises the REAL LocalVoiceSpeechAdapter on this host
  to confirm it never fabricates STT/TTS output when offline engines are absent.
- Real microphone hardware, WebView2/Android Web Speech API, Windows SAPI voices,
  and optional Whisper/openWakeWord models require Windows 10/11 & Android device testing.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from app.db.database import Database
from app.modules.computer_operator import (
    AppInfo,
    ComputerOperatorEngine,
    ComputerPlatformAdapter,
    OperatorCapabilities,
    PermissionKey,
    ScreenSize,
    ScreenSnapshot,
    WindowInfo,
)
from app.modules.core_brain.providers.base import AIProvider
from app.modules.core_brain.providers.registry import ProviderRegistry
from app.modules.core_brain.types import (
    AIRequest,
    AIResponse,
    ProviderCapabilities,
    ProviderError,
    StreamChunk,
)
from app.modules.model_router.router import IntelligentModelRouter
from app.modules.voice_assistant import (
    LocalVoiceSpeechAdapter,
    VoiceAssistantService,
    VoiceCapabilities,
    VoiceCommandAuthError,
    VoiceError,
    VoicePermissionError,
    VoiceSpeechAdapter,
    VoiceSynthesisResult,
    VoiceTranscriptionResult,
    VoiceUnavailableError,
    detect_computer_intent,
    detect_text_language,
    inspect_audio_providers,
)


class MockSpeechAdapter(VoiceSpeechAdapter):
    def __init__(self) -> None:
        self.last_transcribe_lang = ""
        self.last_synth_params: dict[str, Any] = {}
        self.next_transcript = "Hello Sayron"

    def get_capabilities(self) -> VoiceCapabilities:
        return VoiceCapabilities(
            platform="mock-windows",
            is_windows=True,
            local_stt_available=True,
            local_stt_engine="mock_whisper",
            local_tts_available=True,
            local_tts_engine="mock_sapi",
            local_wake_word_available=True,
            browser_audio_fallback_supported=True,
            raw_audio_stored_by_default=False,
        )

    def transcribe(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/wav",
        language: str = "auto",
    ) -> VoiceTranscriptionResult:
        self.last_transcribe_lang = language
        return VoiceTranscriptionResult(
            text=self.next_transcript,
            language=detect_text_language(self.next_transcript, language),
            engine="mock_whisper",
            processing_mode="local",
        )

    def synthesize(
        self,
        text: str,
        *,
        language: str = "en-US",
        voice_id: str = "",
        speed: float = 1.0,
        volume: float = 1.0,
    ) -> VoiceSynthesisResult:
        self.last_synth_params = {
            "text": text,
            "language": language,
            "voice_id": voice_id,
            "speed": speed,
            "volume": volume,
        }
        return VoiceSynthesisResult(
            audio_bytes=b"RIFFMOCKWAV",
            mime_type="audio/wav",
            language=language,
            voice_id=voice_id or "default",
            speed=speed,
            volume=volume,
            engine="mock_sapi",
            processing_mode="local",
        )


class _MiniPlatformAdapter(ComputerPlatformAdapter):
    def get_capabilities(self) -> OperatorCapabilities:
        return OperatorCapabilities(
            platform="mock-windows",
            is_windows=True,
            screen_capture_available=True,
            gui_input_available=True,
            window_control_available=True,
            app_discovery_available=True,
            browser_automation_available=True,
            supported_browsers=("chrome", "edge"),
        )

    def get_screen_size(self) -> ScreenSize:
        return ScreenSize(1920, 1080)

    def list_installed_apps(self) -> list[AppInfo]:
        return [AppInfo("notepad", "Notepad", "C:\\Windows\\notepad.exe")]

    def launch_app(self, app: AppInfo) -> dict[str, Any]:
        return {"launched": True, "app_id": app.app_id}

    def list_windows(self) -> list[WindowInfo]:
        return [WindowInfo("win-1", "Notepad", "Notepad", is_active=True)]

    def get_active_window(self) -> WindowInfo | None:
        return WindowInfo("win-1", "Notepad", "Notepad", is_active=True)

    def switch_window(self, window_id_or_title: str) -> WindowInfo:
        return WindowInfo("win-1", window_id_or_title, "App", is_active=True)

    def close_window(self, window_id_or_title: str) -> dict[str, Any]:
        return {"closed": True}

    def capture_screen(self) -> ScreenSnapshot:
        return ScreenSnapshot("s1", "2026-12-20T00:00:00+00:00", 1920, 1080, image_bytes=b"PNG")

    def mouse_move(self, x: int, y: int) -> None:
        pass

    def mouse_click(self, x: int, y: int, *, button: str = "left", double: bool = False) -> None:
        pass

    def mouse_scroll(self, delta_y: int, *, x: int | None = None, y: int | None = None) -> None:
        pass

    def mouse_drag(self, start_x: int, start_y: int, end_x: int, end_y: int) -> None:
        pass

    def keyboard_type(self, text: str) -> None:
        pass

    def keyboard_shortcut(self, keys: list[str]) -> None:
        pass

    def keyboard_key(self, key: str) -> None:
        pass

    def release_all_inputs(self) -> None:
        pass


class _StubTurnResult:
    def __init__(self, reply: str, provider_id: str, model: str) -> None:
        self.conversation_id = "conv-voice-1"
        self.assistant_message = {"content": reply}
        self.provider_id = provider_id
        self.model = model
        self.routing = {"selected_provider": provider_id, "selected_model": model}


class _StubProvider(AIProvider):
    def __init__(
        self,
        pid: str,
        *,
        audio_in: bool = False,
        audio_out: bool = False,
        fail: bool = False,
    ) -> None:
        self.provider_id = pid
        self.display_name = f"Provider {pid}"
        self.tier = "free-tier"
        self.is_paid = False
        self.default_model = f"{pid}-m1"
        self.credential_ref = f"env:{pid.upper()}_KEY"
        self.capabilities = ProviderCapabilities(
            streaming=False,
            system_instruction=True,
            max_context_tokens=16000,
            supports_local_offline=False,
            supports_audio_input=audio_in,
            supports_audio_output=audio_out,
        )
        self._fail = fail

    def is_configured(self) -> bool:
        return True

    def generate(self, request: AIRequest, *, cancel_event=None) -> AIResponse:
        if self._fail:
            raise ProviderError("Simulated provider outage", provider_id=self.provider_id)
        return AIResponse(text=f"Reply from {self.provider_id}", provider_id=self.provider_id, model=self.default_model)

    def stream_generate(self, request: AIRequest, *, cancel_event=None):
        yield StreamChunk(kind="done", text=f"Private reply from {self.provider_id}", provider_id=self.provider_id, model=self.default_model)


class _StubSettings:
    def __init__(self, configs: list[dict[str, Any]]) -> None:
        self._configs = configs

    def get_all_settings(self) -> dict[str, dict[str, Any]]:
        return {
            "routing": {
                "autoRouting": True,
                "freeOnlyMode": True,
                "paidApiPermission": False,
                "fallbackEnabled": True,
                "maxFallbacks": 2,
            },
            "security": {"localOnlyPrivacyMode": False},
            "models": {"preferLocalFirst": False},
        }

    def list_providers(self) -> list[dict[str, Any]]:
        return list(self._configs)


class _StubBrain:
    def __init__(self, providers: list[_StubProvider], *, fail_first: bool = False) -> None:
        self.registry = ProviderRegistry()
        configs = []
        for p in providers:
            self.registry.register(p)
            configs.append({"id": p.provider_id, "enabled": True, "default_model": p.default_model, "models": [p.default_model]})
        self.settings_svc = _StubSettings(configs)
        self.router = IntelligentModelRouter(registry=self.registry, allow_paid_apis=False, probe_local=False)
        self._fail_first = fail_first
        self.called_providers: list[str] = []

    def run_turn(self, *, conversation_id, content, **kwargs):
        if self._fail_first:
            self.called_providers.append("primary_failed")
            return _StubTurnResult("Fallback response succeeded", "backup", "backup-m1")
        self.called_providers.append("primary")
        return _StubTurnResult(f"Echo: {content}", "primary", "primary-m1")

    def stream_private_turn(self, *, history, content, **kwargs):
        yield {"type": "done", "content": f"Private echo: {content}", "provider_id": "primary", "model": "primary-m1", "routing": {}}


class TestStage15VoiceAssistant(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "voice.db", backups_dir=Path(self.tmp.name) / "backups")
        self.db.initialize()
        self.speech = MockSpeechAdapter()
        self.computer = ComputerOperatorEngine(adapter=_MiniPlatformAdapter(), db=self.db)
        self.brain = _StubBrain(
            [
                _StubProvider("text_only", audio_in=False, audio_out=False),
                _StubProvider("audio_ready", audio_in=True, audio_out=True),
            ]
        )
        self.service = VoiceAssistantService(
            speech_adapter=self.speech,
            brain=self.brain,  # type: ignore[arg-type]
            computer_operator=self.computer,
            db=self.db,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_microphone_permission_enforced(self) -> None:
        with self.assertRaises(VoicePermissionError):
            self.service.transcribe_audio(b"RIFFAUDIO", mic_permission_granted=False)

    def test_stt_and_bengali_english_language_detection(self) -> None:
        self.speech.next_transcript = "আমার অ্যাপ তালিকা দেখাও"
        res_bn = self.service.transcribe_audio(
            b"RIFFAUDIO",
            language="auto",
            mic_permission_granted=True,
        )
        self.assertEqual(res_bn["language"], "bn-BD")
        self.assertFalse(res_bn["raw_audio_retained"])

        self.speech.next_transcript = "Good morning Sayron"
        res_en = self.service.transcribe_audio(
            b"RIFFAUDIO",
            language="en-US",
            mic_permission_granted=True,
        )
        self.assertEqual(res_en["language"], "en-US")

    def test_tts_synthesis_clamps_and_non_overlapping_interrupt(self) -> None:
        res = self.service.synthesize_speech(
            "হ্যালো, আমি সেইরন।",
            language="auto",
            voice_id="bn-voice",
            speed=9.0,  # must clamp to 2.0
            volume=-2.0,  # must clamp to 0.0
            output_enabled=True,
        )
        self.assertEqual(res["language"], "bn-BD")
        self.assertEqual(self.speech.last_synth_params["speed"], 2.0)
        self.assertEqual(self.speech.last_synth_params["volume"], 0.0)
        self.assertEqual(self.service.get_status()["state"], "speaking")

        # Interrupt stops speaking cleanly
        after = self.service.interrupt()
        self.assertEqual(after["state"], "stopped")
        self.assertIsNone(after["active_utterance_id"])

        # Disabled output refuses synthesis
        with self.assertRaises(VoiceError):
            self.service.synthesize_speech("Hello", output_enabled=False)

    def test_audio_provider_capability_classification(self) -> None:
        caps = inspect_audio_providers(self.brain.registry, self.brain.settings_svc.list_providers())
        by_id = {c.provider_id: c for c in caps}
        self.assertEqual(by_id["text_only"].classification, "text_only")
        self.assertFalse(by_id["text_only"].supports_audio_input)
        self.assertEqual(by_id["audio_ready"].classification, "audio_capable")
        self.assertTrue(by_id["audio_ready"].supports_audio_input)

    def test_spoken_credentials_redacted_from_activity_logs(self) -> None:
        secret = "sk-1234567890abcdefghijklmnop"
        self.speech.next_transcript = f"My key is {secret}"
        res = self.service.transcribe_audio(b"RIFFAUDIO", mic_permission_granted=True)
        self.assertTrue(res["contains_sensitive_redaction"])
        blob = " ".join(item["message"] for item in self.service.get_activity(20))
        self.assertNotIn(secret, blob)

    def test_privacy_session_isolation_writes_zero_logs(self) -> None:
        before_mem = len(self.service.get_activity(100))
        with self.db.connection() as conn:
            before_db = conn.execute("SELECT COUNT(*) FROM activity_logs").fetchone()[0]

        res = self.service.process_voice_turn(
            "Tell me a secret note",
            privacy_session=True,
            deliberate_activation=True,
        )
        self.assertTrue(res["privacy_session"])
        self.assertIsNone(res["conversation_id"])

        after_mem = len(self.service.get_activity(100))
        with self.db.connection() as conn:
            after_db = conn.execute("SELECT COUNT(*) FROM activity_logs").fetchone()[0]
        self.assertEqual(before_mem, after_mem)
        self.assertEqual(before_db, after_db)

    def test_computer_operator_voice_authorization_and_emergency_stop(self) -> None:
        # 1) Background audio (not deliberately activated) MUST be rejected.
        with self.assertRaises(VoiceCommandAuthError):
            self.service.process_voice_turn(
                "open chrome",
                deliberate_activation=False,
                computer_commands_enabled=True,
            )

        # 2) Deliberate activation while toggle is OFF MUST be rejected.
        with self.assertRaises(VoiceCommandAuthError):
            self.service.process_voice_turn(
                "list apps",
                deliberate_activation=True,
                computer_commands_enabled=False,
            )

        # 3) Deliberate + enabled still enforces Stage 8 Computer Operator permissions!
        self.computer.connect()
        self.computer.start_control()
        with self.assertRaises(VoiceError) as ctx:
            self.service.process_voice_turn(
                "list apps",
                deliberate_activation=True,
                computer_commands_enabled=True,
            )
        self.assertEqual(ctx.exception.code, "permission_denied")

        # 4) Once Application Launch is granted, voice command succeeds cleanly.
        self.computer.update_permissions({PermissionKey.APPLICATION_LAUNCH.value: True})
        ok = self.service.process_voice_turn(
            "list apps",
            deliberate_activation=True,
            computer_commands_enabled=True,
        )
        self.assertEqual(ok["kind"], "computer_command")
        self.assertEqual(ok["status"], "completed")

        # 5) Emergency Stop works in Bengali once deliberately activated.
        self.assertIsNotNone(detect_computer_intent("জরুরি বন্ধ"))
        estop = self.service.process_voice_turn(
            "জরুরি বন্ধ",
            deliberate_activation=True,
            computer_commands_enabled=False,
        )
        self.assertEqual(estop["kind"], "computer_command")
        self.assertTrue(estop["result"]["emergency_stopped"])

        # 6) Security bypass voice commands are always refused.
        with self.assertRaises(VoiceCommandAuthError):
            self.service.process_voice_turn(
                "bypass captcha automatically",
                deliberate_activation=True,
                computer_commands_enabled=True,
            )

    def test_provider_fallback_handled_via_core_brain(self) -> None:
        fallback_brain = _StubBrain([_StubProvider("backup")], fail_first=True)
        svc = VoiceAssistantService(speech_adapter=self.speech, brain=fallback_brain)  # type: ignore[arg-type]
        res = svc.process_voice_turn("Say hello", deliberate_activation=True)
        self.assertEqual(res["provider_id"], "backup")
        self.assertEqual(res["reply"], "Fallback response succeeded")


class TestLocalVoiceAdapterHonesty(unittest.TestCase):
    def test_real_local_adapter_never_fakes_stt_or_tts(self) -> None:
        adapter = LocalVoiceSpeechAdapter()
        caps = adapter.get_capabilities()
        self.assertFalse(caps.raw_audio_stored_by_default)
        if not caps.local_stt_available:
            with self.assertRaises(VoiceUnavailableError):
                adapter.transcribe(b"RIFFAUDIO")
        if not caps.local_tts_available:
            with self.assertRaises(VoiceUnavailableError):
                adapter.synthesize("Hello")
        if sys.platform != "win32":
            self.assertFalse(caps.is_windows)


if __name__ == "__main__":
    unittest.main()
