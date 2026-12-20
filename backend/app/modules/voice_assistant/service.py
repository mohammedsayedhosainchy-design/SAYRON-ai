"""Stage 15 Advanced Voice Assistant orchestration service."""

from __future__ import annotations

import threading
import uuid
from collections import deque
from typing import Any

from app.db.database import Database
from app.modules.computer_operator.engine import ComputerOperatorEngine
from app.modules.computer_operator.permissions import (
    is_forbidden_security_bypass,
    redact_sensitive_text,
)
from app.modules.computer_operator.types import ConfirmationRequiredError, OperatorError
from app.modules.core_brain.orchestrator import CoreAIBrain
from app.modules.core_brain.types import CoreBrainError
from app.modules.voice_assistant.commands import detect_computer_intent
from app.modules.voice_assistant.providers import (
    LocalVoiceSpeechAdapter,
    VoiceSpeechAdapter,
    inspect_audio_providers,
)
from app.modules.voice_assistant.types import (
    SUPPORTED_LANGUAGES,
    VoiceCommandAuthError,
    VoiceError,
    VoicePermissionError,
    VoiceState,
    clamp_speed,
    clamp_volume,
    detect_text_language,
    normalize_language,
    utc_now_iso,
)

MAX_AUDIO_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB hard cap (in-memory only, never persisted)


class VoiceAssistantService:
    """Coordinates bidirectional voice capabilities while reusing CoreAIBrain, Stage 6 Router, and Stage 8 Computer Operator."""

    def __init__(
        self,
        *,
        speech_adapter: VoiceSpeechAdapter | None = None,
        brain: CoreAIBrain | None = None,
        computer_operator: ComputerOperatorEngine | None = None,
        db: Database | None = None,
        memory_service: Any = None,
        max_activity_items: int = 100,
    ) -> None:
        self.speech_adapter = speech_adapter or LocalVoiceSpeechAdapter()
        self.brain = brain
        self.computer_operator = computer_operator
        self.db = db
        self.memory_service = memory_service

        self._lock = threading.RLock()
        self._state: VoiceState = VoiceState.IDLE
        self._mic_active: bool = False
        self._cancel_event = threading.Event()
        self._active_utterance_id: str | None = None
        self._last_error: str = ""
        self._activity: deque[dict[str, Any]] = deque(maxlen=max(20, max_activity_items))

    # --- Activity (Strictly Privacy-Isolated & Secret-Redacted) ---

    def _log_activity(
        self,
        event_type: str,
        message: str,
        *,
        severity: str = "info",
        privacy_session: bool = False,
    ) -> None:
        if privacy_session:
            # Hard Privacy Session isolation: never write anywhere.
            return
        safe_msg = redact_sensitive_text(message)[:320]
        record = {
            "id": f"voice-{uuid.uuid4().hex[:8]}",
            "event_type": event_type,
            "severity": severity,
            "message": safe_msg,
            "created_at": utc_now_iso(),
        }
        with self._lock:
            self._activity.appendleft(record)
        if self.db is not None:
            try:
                self.db.log_activity(
                    event_type=f"voice_{event_type}",
                    message=safe_msg,
                    entity_type="voice_assistant",
                    entity_id=None,
                    severity=severity,
                )
            except Exception:
                pass

    def get_activity(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._activity)[: max(1, min(int(limit), 100))]

    # --- Status & Capabilities ---

    def get_providers_status(self) -> list[dict[str, Any]]:
        if self.brain is None:
            return []
        try:
            configs = self.brain.settings_svc.list_providers()
        except Exception:
            configs = []
        return [
            item.to_dict()
            for item in inspect_audio_providers(self.brain.registry, configs)
        ]

    def get_status(self) -> dict[str, Any]:
        caps = self.speech_adapter.get_capabilities()
        with self._lock:
            state = self._state.value
            mic_active = self._mic_active
            last_error = self._last_error
            active_utterance_id = self._active_utterance_id

        return {
            "state": state,
            "mic_active": mic_active,
            "active_utterance_id": active_utterance_id,
            "last_error": last_error,
            "supported_languages": list(SUPPORTED_LANGUAGES),
            "capabilities": caps.to_dict(),
            "audio_providers": self.get_providers_status(),
            "recent_activity": self.get_activity(20),
        }

    # --- Playback / Interruption Controls (Prevents Overlapping Speech) ---

    def interrupt(self, *, privacy_session: bool = False) -> dict[str, Any]:
        """Immediately stop active generation/listening/speaking to prevent overlapping audio."""
        self._cancel_event.set()
        with self._lock:
            prev = self._state
            self._state = VoiceState.STOPPED
            self._mic_active = False
            self._active_utterance_id = None
        if prev in {VoiceState.SPEAKING, VoiceState.PROCESSING, VoiceState.LISTENING, VoiceState.PAUSED}:
            self._log_activity("interrupted", f"Voice state interrupted from '{prev.value}'.", privacy_session=privacy_session)
        return self.get_status()

    def set_playback_state(self, next_state: str, *, utterance_id: str | None = None) -> dict[str, Any]:
        allowed = {
            "idle": VoiceState.IDLE,
            "listening": VoiceState.LISTENING,
            "processing": VoiceState.PROCESSING,
            "speaking": VoiceState.SPEAKING,
            "paused": VoiceState.PAUSED,
            "stopped": VoiceState.STOPPED,
        }
        resolved = allowed.get((next_state or "").strip().lower())
        if resolved is None:
            raise VoiceError(f"Unsupported playback state: '{next_state}'.")
        with self._lock:
            if resolved == VoiceState.SPEAKING and utterance_id and self._active_utterance_id and self._active_utterance_id != utterance_id:
                # Replace prior utterance so playback never overlaps.
                self._cancel_event.set()
            if resolved != VoiceState.STOPPED:
                self._cancel_event.clear()
            self._state = resolved
            self._mic_active = (resolved == VoiceState.LISTENING)
            if resolved in {VoiceState.IDLE, VoiceState.STOPPED}:
                self._active_utterance_id = None
            elif utterance_id:
                self._active_utterance_id = utterance_id
        return self.get_status()

    # --- Speech-to-Text (In-Memory Only, Permission-Gated) ---

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        *,
        mime_type: str = "audio/wav",
        language: str = "auto",
        mic_permission_granted: bool = False,
        privacy_session: bool = False,
    ) -> dict[str, Any]:
        if not mic_permission_granted:
            raise VoicePermissionError(
                "Microphone permission has not been granted. Enable microphone access before recording."
            )
        if not audio_bytes:
            raise VoiceError("Audio payload cannot be empty.")
        if len(audio_bytes) > MAX_AUDIO_UPLOAD_BYTES:
            raise VoiceError(
                f"Audio payload exceeds {MAX_AUDIO_UPLOAD_BYTES // (1024 * 1024)} MB safety limit."
            )
        if not mime_type.startswith("audio/"):
            raise VoiceError(f"Unsupported audio MIME type: '{mime_type}'.")

        norm_lang = normalize_language(language)
        self._cancel_event.clear()
        with self._lock:
            self._state = VoiceState.PROCESSING
            self._mic_active = False
            self._last_error = ""

        try:
            res = self.speech_adapter.transcribe(
                audio_bytes,
                mime_type=mime_type,
                language=norm_lang,
            )
        except VoiceError as exc:
            with self._lock:
                self._state = VoiceState.ERROR
                self._last_error = exc.message
            self._log_activity("stt_unavailable", exc.message, severity="warning", privacy_session=privacy_session)
            raise

        # Redact any spoken secret patterns from log summaries (never store raw audio).
        redacted_text = redact_sensitive_text(res.text)
        has_redaction = redacted_text != res.text
        with self._lock:
            self._state = VoiceState.IDLE

        self._log_activity(
            "transcribed",
            f"Transcribed speech via {res.engine} ({res.language}, {len(res.text)} chars).",
            privacy_session=privacy_session,
        )
        return {
            "text": res.text,
            "language": detect_text_language(res.text, res.language or norm_lang),
            "engine": res.engine,
            "processing_mode": res.processing_mode,
            "contains_sensitive_redaction": has_redaction,
            "raw_audio_retained": False,
        }

    # --- Text-to-Speech ---

    def synthesize_speech(
        self,
        text: str,
        *,
        language: str = "auto",
        voice_id: str = "",
        speed: float = 1.0,
        volume: float = 1.0,
        output_enabled: bool = True,
        privacy_session: bool = False,
        include_base64: bool = False,
    ) -> dict[str, Any]:
        if not output_enabled:
            raise VoiceError("Voice output is disabled in Settings → Voice Assistant.")
        clean_text = (text or "").strip()
        if not clean_text:
            raise VoiceError("Text to speak cannot be empty.")
        if len(clean_text) > 5000:
            raise VoiceError("Speech text is capped at 5000 characters per utterance.")

        resolved_lang = detect_text_language(clean_text, language)
        safe_speed = clamp_speed(speed)
        safe_volume = clamp_volume(volume)

        # Ensure single active speech playback (interrupt prior utterance).
        self.interrupt(privacy_session=privacy_session)
        utterance_id = f"utt-{uuid.uuid4().hex[:8]}"
        self._cancel_event.clear()
        with self._lock:
            self._state = VoiceState.SPEAKING
            self._active_utterance_id = utterance_id
            self._last_error = ""

        try:
            result = self.speech_adapter.synthesize(
                clean_text,
                language=resolved_lang,
                voice_id=voice_id.strip(),
                speed=safe_speed,
                volume=safe_volume,
            )
        except VoiceError as exc:
            with self._lock:
                self._state = VoiceState.ERROR
                self._active_utterance_id = None
                self._last_error = exc.message
            self._log_activity("tts_unavailable", exc.message, severity="warning", privacy_session=privacy_session)
            raise

        self._log_activity(
            "synthesized",
            f"Synthesized {len(clean_text)} chars via {result.engine} ({resolved_lang}).",
            privacy_session=privacy_session,
        )
        payload = result.to_dict(include_base64=include_base64)
        payload["utterance_id"] = utterance_id
        return payload

    # --- Bidirectional Voice Turn (CoreAIBrain + Router + Authorized Computer Operator) ---

    def process_voice_turn(
        self,
        transcript: str,
        *,
        language: str = "auto",
        conversation_id: str | None = None,
        history: list[dict[str, str]] | None = None,
        deliberate_activation: bool = False,
        computer_commands_enabled: bool = False,
        privacy_session: bool = False,
        preferred_provider_id: str | None = None,
        allow_paid_once: bool = False,
        agent_mode: bool = False,
    ) -> dict[str, Any]:
        clean = (transcript or "").strip()
        if not clean:
            raise VoiceError("Spoken transcript cannot be empty.")

        effective_language = language
        if (
            self.memory_service is not None
            and (not language or language.strip().lower() == "auto")
        ):
            try:
                mem_lang = self.memory_service.get_preferred_language(
                    privacy_session=privacy_session
                )
                if mem_lang:
                    effective_language = mem_lang
            except Exception:
                pass

        resolved_lang = detect_text_language(clean, effective_language)
        safe_log_text = redact_sensitive_text(clean)
        if is_forbidden_security_bypass(clean):
            raise VoiceCommandAuthError(
                "Refused: SAYRON cannot execute security, CAPTCHA, or access-control bypass commands."
            )

        self._cancel_event.clear()
        with self._lock:
            self._state = VoiceState.PROCESSING
            self._last_error = ""

        # 1. Check if the utterance is a Computer Operator command.
        matched_cmd = detect_computer_intent(clean)
        if matched_cmd is not None:
            if not deliberate_activation:
                with self._lock:
                    self._state = VoiceState.IDLE
                raise VoiceCommandAuthError(
                    "Ignored background audio command. Activate the microphone deliberately before issuing Computer Control voice commands."
                )
            if not matched_cmd.is_emergency_stop and not computer_commands_enabled:
                with self._lock:
                    self._state = VoiceState.IDLE
                raise VoiceCommandAuthError(
                    "Computer Control voice commands are disabled. Enable them explicitly in Voice settings first."
                )
            if matched_cmd.intent == "forbidden_bypass":
                with self._lock:
                    self._state = VoiceState.IDLE
                raise VoiceCommandAuthError("Refused security bypass voice command.")

            return self._execute_voice_computer_command(
                matched_cmd,
                resolved_lang=resolved_lang,
                privacy_session=privacy_session,
            )

        # 2. Normal conversational turn -> reuse existing CoreAIBrain + IntelligentModelRouter.
        if self.brain is None:
            with self._lock:
                self._state = VoiceState.ERROR
                self._last_error = "AI Brain is not connected."
            raise VoiceError("AI Brain is not connected.", code="brain_unavailable", http_status=503)

        try:
            if privacy_session:
                reply_text = ""
                provider_id = ""
                model = ""
                routing_info: dict[str, Any] | None = None
                for evt in self.brain.stream_private_turn(
                    history=list(history or []),
                    content=clean,
                    agent_mode=agent_mode,
                    preferred_provider_id=preferred_provider_id,
                    allow_paid_once=allow_paid_once,
                    cancel_event=self._cancel_event,
                ):
                    if evt.get("type") == "done":
                        reply_text = str(evt.get("content") or "")
                        provider_id = str(evt.get("provider_id") or "")
                        model = str(evt.get("model") or "")
                        routing_info = evt.get("routing") if isinstance(evt.get("routing"), dict) else None
                    elif evt.get("type") == "error":
                        raise VoiceError(
                            str(evt.get("message") or "AI generation failed."),
                            code=str(evt.get("code") or "ai_error"),
                            http_status=502,
                        )
                with self._lock:
                    self._state = VoiceState.IDLE
                return {
                    "kind": "chat",
                    "transcript": clean,
                    "reply": reply_text,
                    "language": detect_text_language(reply_text or clean, resolved_lang),
                    "provider_id": provider_id,
                    "model": model,
                    "routing": routing_info,
                    "privacy_session": True,
                    "conversation_id": None,
                }

            turn_result = self.brain.run_turn(
                conversation_id=conversation_id,
                content=clean,
                agent_mode=agent_mode,
                preferred_provider_id=preferred_provider_id,
                allow_paid_once=allow_paid_once,
                cancel_event=self._cancel_event,
            )
            assistant_msg = turn_result.assistant_message or {}
            reply_text = str(assistant_msg.get("content") or "")
            with self._lock:
                self._state = VoiceState.IDLE
            self._log_activity(
                "turn_completed",
                f"Voice turn completed ({resolved_lang}, {len(safe_log_text)} chars).",
                privacy_session=False,
            )
            return {
                "kind": "chat",
                "transcript": clean,
                "reply": reply_text,
                "language": detect_text_language(reply_text or clean, resolved_lang),
                "provider_id": turn_result.provider_id,
                "model": turn_result.model,
                "routing": turn_result.routing,
                "privacy_session": False,
                "conversation_id": turn_result.conversation_id,
            }
        except CoreBrainError as exc:
            with self._lock:
                self._state = VoiceState.ERROR
                self._last_error = exc.message
            self._log_activity("turn_failed", exc.message, severity="error", privacy_session=privacy_session)
            raise VoiceError(exc.message, code=exc.code, http_status=exc.http_status) from exc

    def _execute_voice_computer_command(
        self,
        matched_cmd,
        *,
        resolved_lang: str,
        privacy_session: bool,
    ) -> dict[str, Any]:
        if self.computer_operator is None:
            with self._lock:
                self._state = VoiceState.IDLE
            raise VoiceError(
                "Computer Operator Engine is not attached in this environment.",
                code="computer_operator_unavailable",
                http_status=503,
            )

        if matched_cmd.is_emergency_stop:
            snap = self.computer_operator.emergency_stop()
            with self._lock:
                self._state = VoiceState.IDLE
            self._log_activity(
                "emergency_stop",
                "Emergency Stop executed via authorized voice command.",
                severity="warning",
                privacy_session=privacy_session,
            )
            reply = (
                "জরুরি বন্ধ কার্যকর করা হয়েছে।"
                if resolved_lang.startswith("bn")
                else "Emergency Stop activated. All computer automation has halted."
            )
            return {
                "kind": "computer_command",
                "command": matched_cmd.to_dict(),
                "reply": reply,
                "language": resolved_lang,
                "status": "completed",
                "result": {"emergency_stopped": snap.get("emergency_stopped", True)},
                "privacy_session": privacy_session,
            }

        try:
            res = self.computer_operator.execute_action(
                matched_cmd.action_type,
                matched_cmd.params,
                description=matched_cmd.description,
                privacy_session=privacy_session,
                verify_after=True,
            )
            with self._lock:
                self._state = VoiceState.IDLE
            self._log_activity(
                "computer_command",
                f"Executed authorized voice command '{matched_cmd.action_type}'.",
                privacy_session=privacy_session,
            )
            return {
                "kind": "computer_command",
                "command": matched_cmd.to_dict(),
                "reply": res.message,
                "language": resolved_lang,
                "status": "completed",
                "result": res.to_dict(),
                "privacy_session": privacy_session,
            }
        except ConfirmationRequiredError as exc:
            with self._lock:
                self._state = VoiceState.IDLE
            return {
                "kind": "computer_command",
                "command": matched_cmd.to_dict(),
                "reply": f"Confirmation required before running this action: {exc.message}",
                "language": resolved_lang,
                "status": "confirmation_required",
                "approval": exc.approval.to_dict(),
                "privacy_session": privacy_session,
            }
        except OperatorError as exc:
            with self._lock:
                self._state = VoiceState.IDLE
            raise VoiceError(exc.message, code=exc.code, http_status=exc.http_status) from exc
