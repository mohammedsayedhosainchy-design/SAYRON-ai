"""Stage 12: Provider-independent AI media adapters (free-first, honest unavailable states).

Integrates with existing SAYRON CredentialStore and Stage 6 Model Router without
duplicating provider plumbing, exposing keys, or fabricating media outputs.
"""

from __future__ import annotations

from typing import Any

from app.modules.media_studio.engines import detect_media_capabilities
from app.modules.media_studio.types import MediaCapabilityStatus, MediaProviderInfo


class MediaProviderRegistry:
    """Lists and checks honest availability for STT, TTS, Image Gen/Edit, Audio Gen, and Video Gen."""

    def __init__(self, *, credential_store: Any = None, brain: Any = None, allow_paid_apis: bool = False) -> None:
        self.credential_store = credential_store
        self.brain = brain
        self.allow_paid_apis = allow_paid_apis

    def _has_credential(self, ref: str) -> bool:
        if not self.credential_store:
            return False
        try:
            val = self.credential_store.get_secret(ref)
            return bool(val and str(val).strip())
        except Exception:
            return False

    def list_providers(self) -> list[MediaProviderInfo]:
        caps = detect_media_capabilities()
        providers: list[MediaProviderInfo] = [
            MediaProviderInfo(
                provider_id="local_ffmpeg",
                name="Local FFmpeg / FFprobe Engine",
                capabilities=["image_process", "audio_process", "audio_vad", "video_process", "video_frames", "video_thumbnail", "subtitles"],
                tier="free-local",
                status=MediaCapabilityStatus.AVAILABLE if caps["ffmpeg"] and caps["ffprobe"] else MediaCapabilityStatus.UNAVAILABLE,
                configured=bool(caps["ffmpeg"] and caps["ffprobe"]),
                note="Installed locally for real image, audio, and video processing." if caps["ffmpeg"] else "Install FFmpeg on Windows PATH to enable local media processing.",
            ),
            MediaProviderInfo(
                provider_id="local_ocr",
                name="Local Tesseract OCR",
                capabilities=["image_ocr"],
                tier="free-local",
                status=MediaCapabilityStatus.AVAILABLE if caps["ocr_available"] else MediaCapabilityStatus.UNAVAILABLE,
                configured=bool(caps["ocr_available"]),
                note="Local OCR ready." if caps["ocr_available"] else "Install Pillow, pytesseract, and Tesseract OCR on Windows.",
            ),
            MediaProviderInfo(
                provider_id="local_whisper",
                name="Local Whisper STT (Bengali & English)",
                capabilities=["audio_transcribe"],
                tier="free-local",
                status=MediaCapabilityStatus.AVAILABLE if caps["stt_whisper_local"] else MediaCapabilityStatus.UNAVAILABLE,
                configured=bool(caps["stt_whisper_local"]),
                note=f"Detected {caps['stt_engine']}." if caps["stt_whisper_local"] else "Install faster-whisper or openai-whisper for offline BN/EN transcription.",
            ),
            MediaProviderInfo(
                provider_id="local_tts",
                name="Local / Free TTS Adapter",
                capabilities=["audio_tts"],
                tier="free-local",
                status=MediaCapabilityStatus.AVAILABLE if caps["tts_available"] else MediaCapabilityStatus.UNAVAILABLE,
                configured=bool(caps["tts_available"]),
                note=f"Detected {caps['tts_engine']}." if caps["tts_available"] else "Install pyttsx3 or edge-tts (or use browser/Stage 15 speech synthesis on Windows).",
            ),
            MediaProviderInfo(
                provider_id="local_rembg",
                name="Local Background Removal (rembg)",
                capabilities=["image_bg_remove"],
                tier="free-local",
                status=MediaCapabilityStatus.AVAILABLE if caps["background_removal_available"] else MediaCapabilityStatus.UNAVAILABLE,
                configured=bool(caps["background_removal_available"]),
                note="Local rembg ready." if caps["background_removal_available"] else "Install optional 'rembg' package for offline background removal.",
            ),
            MediaProviderInfo(
                provider_id="gemini_media",
                name="Gemini Media Adapter",
                capabilities=["image_analyze", "image_generate", "image_edit"],
                tier="free-tier",
                status=MediaCapabilityStatus.NOT_CONFIGURED if not self._has_credential("gemini") else MediaCapabilityStatus.AVAILABLE,
                configured=self._has_credential("gemini"),
                note="Uses backend-stored Gemini credential (never exposed to frontend)." if self._has_credential("gemini") else "Configure Gemini API key in Settings → Models to enable cloud media generation.",
            ),
            MediaProviderInfo(
                provider_id="local_sd_adapter",
                name="Local Stable Diffusion / ComfyUI Adapter",
                capabilities=["image_generate", "image_edit"],
                tier="free-local",
                status=MediaCapabilityStatus.NOT_CONFIGURED,
                configured=False,
                note="Connect a local Stable Diffusion / ComfyUI endpoint on Windows when available.",
            ),
            MediaProviderInfo(
                provider_id="audio_gen_adapter",
                name="AI Audio / Music Generation Adapter",
                capabilities=["audio_generate"],
                tier="optional-paid",
                status=MediaCapabilityStatus.NOT_CONFIGURED,
                configured=False,
                note="No free local audio generation engine configured; paid APIs require explicit approval.",
            ),
            MediaProviderInfo(
                provider_id="video_gen_adapter",
                name="AI Video Generation Adapter",
                capabilities=["video_generate"],
                tier="optional-paid",
                status=MediaCapabilityStatus.NOT_CONFIGURED,
                configured=False,
                note="No video generation model configured; paid APIs require explicit approval.",
            ),
        ]
        return providers

    def check_generation_request(
        self,
        *,
        modality: str,
        prompt: str,
        allow_paid_once: bool = False,
    ) -> dict[str, Any]:
        """Validate generation request honestly; never fabricate media when no provider is configured."""
        mod = (modality or "").strip().lower()
        if mod not in {"image", "image_edit", "audio", "video"}:
            return {
                "ok": False,
                "status": MediaCapabilityStatus.UNSUPPORTED.value,
                "modality": mod,
                "message": f"Unsupported generation modality '{mod}'.",
            }
        if not (prompt or "").strip():
            return {
                "ok": False,
                "status": "invalid_request",
                "modality": mod,
                "message": "Generation prompt cannot be empty.",
            }

        # Free-first routing check: never invoke paid APIs without explicit user approval.
        if mod in {"audio", "video"}:
            if not (self.allow_paid_apis or allow_paid_once):
                return {
                    "ok": False,
                    "status": MediaCapabilityStatus.NOT_CONFIGURED.value,
                    "modality": mod,
                    "paid_approval_required": True,
                    "message": (
                        f"No free local {mod} generation provider is configured. "
                        "Configure a provider in Settings or grant explicit one-time paid API approval."
                    ),
                }
            return {
                "ok": False,
                "status": MediaCapabilityStatus.NOT_CONFIGURED.value,
                "modality": mod,
                "message": f"No {mod} generation adapter endpoint is currently configured in this runtime.",
            }

        # Image / image_edit
        has_gemini = self._has_credential("gemini")
        if not has_gemini:
            return {
                "ok": False,
                "status": MediaCapabilityStatus.NOT_CONFIGURED.value,
                "modality": mod,
                "message": (
                    "No image generation provider is configured (connect Gemini API key in Settings "
                    "or a local Stable Diffusion / ComfyUI server on Windows). SAYRON will not fabricate generated images."
                ),
            }
        return {
            "ok": False,
            "status": MediaCapabilityStatus.UNAVAILABLE.value,
            "modality": mod,
            "provider": "gemini_media",
            "message": "Gemini credential detected; live external generation is disabled in offline verification mode.",
        }
