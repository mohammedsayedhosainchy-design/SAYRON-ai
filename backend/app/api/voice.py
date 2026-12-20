"""Stage 15 Advanced Voice Assistant FastAPI routes (additive, non-breaking)."""

from __future__ import annotations

import base64
import binascii
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.modules.voice_assistant.types import VoiceError

router = APIRouter(prefix="/api/v1/voice", tags=["voice-assistant"])


def _error_response(request: Request, exc: VoiceError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.http_status,
        content={
            "ok": False,
            "error": {
                "code": exc.code,
                "message": exc.message,
                "request_id": getattr(request.state, "request_id", None),
            },
        },
    )


class TranscribeRequest(BaseModel):
    audio_base64: str = Field(..., min_length=1, max_length=15_000_000)
    mime_type: str = Field(default="audio/wav", max_length=64)
    language: str = Field(default="auto", max_length=16)
    mic_permission_granted: bool = False
    privacy_session: bool = False


class SynthesizeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=5000)
    language: str = Field(default="auto", max_length=16)
    voice_id: str = Field(default="", max_length=160)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    volume: float = Field(default=1.0, ge=0.0, le=1.0)
    output_enabled: bool = True
    privacy_session: bool = False
    include_base64: bool = False


class VoiceTurnRequest(BaseModel):
    transcript: str = Field(..., min_length=1, max_length=8000)
    language: str = Field(default="auto", max_length=16)
    conversation_id: str | None = Field(default=None, max_length=120)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=40)
    deliberate_activation: bool = False
    computer_commands_enabled: bool = False
    privacy_session: bool = False
    preferred_provider_id: str | None = Field(default=None, max_length=120)
    allow_paid_once: bool = False
    agent_mode: bool = False


class InterruptRequest(BaseModel):
    privacy_session: bool = False


class PlaybackStateRequest(BaseModel):
    state: str = Field(..., min_length=1, max_length=24)
    utterance_id: str | None = Field(default=None, max_length=64)


@router.get("/status")
async def get_voice_status(request: Request) -> dict[str, Any]:
    return request.app.state.voice_assistant.get_status()


@router.get("/providers")
async def get_voice_providers(request: Request) -> dict[str, Any]:
    items = request.app.state.voice_assistant.get_providers_status()
    return {"count": len(items), "providers": items}


@router.post("/transcribe")
async def transcribe_voice(request: Request, body: TranscribeRequest) -> Any:
    try:
        audio_bytes = base64.b64decode(body.audio_base64, validate=True)
    except (binascii.Error, ValueError):
        return _error_response(request, VoiceError("Invalid base64 audio payload."))
    try:
        return request.app.state.voice_assistant.transcribe_audio(
            audio_bytes,
            mime_type=body.mime_type,
            language=body.language,
            mic_permission_granted=body.mic_permission_granted,
            privacy_session=body.privacy_session,
        )
    except VoiceError as exc:
        return _error_response(request, exc)


@router.post("/synthesize")
async def synthesize_voice(request: Request, body: SynthesizeRequest) -> Any:
    try:
        return request.app.state.voice_assistant.synthesize_speech(
            body.text,
            language=body.language,
            voice_id=body.voice_id,
            speed=body.speed,
            volume=body.volume,
            output_enabled=body.output_enabled,
            privacy_session=body.privacy_session,
            include_base64=body.include_base64,
        )
    except VoiceError as exc:
        return _error_response(request, exc)


@router.post("/turn")
async def process_voice_turn(request: Request, body: VoiceTurnRequest) -> Any:
    try:
        return request.app.state.voice_assistant.process_voice_turn(
            body.transcript,
            language=body.language,
            conversation_id=body.conversation_id,
            history=body.history,
            deliberate_activation=body.deliberate_activation,
            computer_commands_enabled=body.computer_commands_enabled,
            privacy_session=body.privacy_session,
            preferred_provider_id=body.preferred_provider_id,
            allow_paid_once=body.allow_paid_once,
            agent_mode=body.agent_mode,
        )
    except VoiceError as exc:
        return _error_response(request, exc)


@router.post("/interrupt")
async def interrupt_voice(request: Request, body: InterruptRequest | None = None) -> dict[str, Any]:
    return request.app.state.voice_assistant.interrupt(
        privacy_session=bool(body.privacy_session) if body else False
    )


@router.post("/state")
async def update_playback_state(request: Request, body: PlaybackStateRequest) -> Any:
    try:
        return request.app.state.voice_assistant.set_playback_state(
            body.state,
            utterance_id=body.utterance_id,
        )
    except VoiceError as exc:
        return _error_response(request, exc)
