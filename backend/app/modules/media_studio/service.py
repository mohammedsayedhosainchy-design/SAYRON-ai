"""Stage 12: MediaStudioService — image/audio/video intelligence, real FFmpeg jobs, cancellation, and Privacy isolation."""

from __future__ import annotations

import json
import logging
import shutil
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

from app.db.database import Database
from app.modules.media_studio.engines import (
    build_subtitles_text,
    convert_audio,
    convert_or_compress_video,
    detect_media_capabilities,
    detect_scenes,
    detect_voice_activity,
    extract_audio_from_video,
    extract_embedded_subtitles,
    extract_frames,
    generate_thumbnail,
    process_image_ffmpeg,
    remove_background_optional,
    run_ffprobe,
    run_image_ocr_optional,
    trim_audio,
    trim_video,
)
from app.modules.media_studio.providers import MediaProviderRegistry
from app.modules.media_studio.security import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    detect_media_type,
    get_extension,
    guess_mime_type,
    resolve_confined_path,
    sanitize_filename,
    validate_media_upload,
    validate_safe_ffmpeg_format,
)
from app.modules.media_studio.types import (
    MediaAsset,
    MediaCancelledError,
    MediaJob,
    MediaJobStatus,
    MediaNotFoundError,
    MediaOutput,
    MediaStudioError,
    MediaType,
    MediaUnavailableError,
    utc_now_iso,
)

logger = logging.getLogger("sayron.media_studio")


class MediaStudioService:
    """Unified Stage 12 Advanced Media Studio engine."""

    def __init__(
        self,
        *,
        db: Database | None = None,
        storage_dir: Path | None = None,
        credential_store: Any = None,
        brain: Any = None,
        voice_assistant: Any = None,
        allow_paid_apis: bool = False,
        max_upload_bytes: int = 150 * 1024 * 1024,
    ) -> None:
        self.db = db
        self.storage_dir = Path(storage_dir) if storage_dir else Path(tempfile.gettempdir()) / "sayron_media_studio"
        self.assets_dir = self.storage_dir / "assets"
        self.outputs_dir = self.storage_dir / "outputs"
        self.temp_dir = self.storage_dir / "tmp"
        self.max_upload_bytes = max_upload_bytes
        self.voice_assistant = voice_assistant
        self.providers = MediaProviderRegistry(
            credential_store=credential_store,
            brain=brain,
            allow_paid_apis=allow_paid_apis,
        )

        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._assets: dict[str, tuple[MediaAsset, Path]] = {}
        self._outputs: dict[str, tuple[MediaOutput, Path]] = {}
        self._jobs: dict[str, MediaJob] = {}
        self._cancel_events: dict[str, threading.Event] = {}

    def get_status(self) -> dict[str, Any]:
        caps = detect_media_capabilities()
        return {
            "stage": 12,
            "ready": bool(caps["ffmpeg"] and caps["ffprobe"]),
            "capabilities": caps,
            "providers": [p.to_dict() for p in self.providers.list_providers()],
            "raw_audio_retained_by_default": False,
            "privacy_session_isolation": True,
            "active_jobs": sum(1 for j in self._jobs.values() if j.status == MediaJobStatus.RUNNING),
            "output_count": len(self._outputs),
        }

    def get_capabilities(self) -> dict[str, Any]:
        return detect_media_capabilities()

    def list_providers(self) -> list[dict[str, Any]]:
        return [p.to_dict() for p in self.providers.list_providers()]

    # ------------------------------------------------------------------
    # Asset registration & inspection
    # ------------------------------------------------------------------

    def register_media_bytes(
        self,
        *,
        filename: str,
        data: bytes,
        mime_type: str = "",
        project_id: str | None = None,
        focus_category: str | None = None,
        privacy_session: bool = False,
        retain_raw_audio: bool = False,
    ) -> MediaAsset:
        safe_name = sanitize_filename(filename, fallback="media.bin")
        media_type = validate_media_upload(safe_name, len(data), self.max_upload_bytes)
        ext = get_extension(safe_name)
        resolved_mime = mime_type or guess_mime_type(ext, media_type)

        prefix = "privmedia" if privacy_session else "media"
        asset_id = f"{prefix}-{uuid.uuid4().hex[:10]}"
        stored_name = f"{asset_id}{ext}"

        # Raw voice/audio recordings are ephemeral unless explicitly requested by user
        is_ephemeral_audio = media_type == MediaType.AUDIO and (not retain_raw_audio or privacy_session)
        target_dir = self.temp_dir if (privacy_session or is_ephemeral_audio) else self.assets_dir
        dest_path = resolve_confined_path(target_dir, stored_name)
        dest_path.write_bytes(data)

        metadata: dict[str, Any] = {}
        if detect_media_capabilities().get("ffprobe"):
            try:
                metadata = run_ffprobe(dest_path)
            except MediaStudioError as exc:
                metadata = {"inspection_warning": exc.message}

        asset = MediaAsset(
            asset_id=asset_id,
            filename=safe_name,
            media_type=media_type,
            mime_type=resolved_mime,
            size_bytes=len(data),
            extension=ext,
            metadata=metadata,
            privacy_session=privacy_session,
            project_id=None if privacy_session else project_id,
            focus_category=focus_category,
            ephemeral_raw_audio=is_ephemeral_audio,
        )
        with self._lock:
            self._assets[asset_id] = (asset, dest_path)

        if not privacy_session and not is_ephemeral_audio:
            self._persist_asset(asset, dest_path)
        return asset

    def _get_asset(self, asset_id: str, *, privacy_session: bool = False) -> tuple[MediaAsset, Path]:
        with self._lock:
            entry = self._assets.get(asset_id)
        if not entry:
            raise MediaNotFoundError(f"Media asset '{asset_id}' not found.")
        asset, path = entry
        if privacy_session and not asset.privacy_session:
            return asset, path
        if not path.is_file():
            raise MediaNotFoundError(f"Media asset '{asset_id}' file is missing on disk.")
        return asset, path

    def inspect_asset(self, asset_id: str) -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        if detect_media_capabilities().get("ffprobe"):
            asset.metadata = run_ffprobe(path)
        return asset.to_dict()

    def _create_job(self, operation: str, media_type: MediaType, *, asset_id: str | None = None, privacy_session: bool = False) -> tuple[MediaJob, threading.Event]:
        prefix = "privjob" if privacy_session else "mjob"
        job = MediaJob(
            job_id=f"{prefix}-{uuid.uuid4().hex[:10]}",
            operation=operation,
            media_type=media_type,
            status=MediaJobStatus.RUNNING,
            asset_id=asset_id,
            privacy_session=privacy_session,
        )
        ev = threading.Event()
        with self._lock:
            self._jobs[job.job_id] = job
            self._cancel_events[job.job_id] = ev
        if not privacy_session:
            self._persist_job(job)
        return job, ev

    def _finish_job(self, job: MediaJob, status: MediaJobStatus, *, result: dict[str, Any] | None = None, error: str = "", engine: str = "") -> MediaJob:
        job.status = status
        job.progress_pct = 100 if status == MediaJobStatus.COMPLETED else job.progress_pct
        job.updated_at = utc_now_iso()
        if engine:
            job.engine = engine
        if result is not None:
            job.result = result
        if error:
            job.error_message = error
        if not job.privacy_session:
            self._persist_job(job)
        return job

    def _register_output(self, job: MediaJob, path: Path, filename: str, media_type: MediaType) -> MediaOutput:
        ext = get_extension(filename)
        out_id = f"{'privout' if job.privacy_session else 'mout'}-{uuid.uuid4().hex[:10]}"
        out = MediaOutput(
            output_id=out_id,
            job_id=job.job_id,
            filename=sanitize_filename(filename),
            media_type=media_type,
            mime_type=guess_mime_type(ext, media_type),
            size_bytes=path.stat().st_size if path.is_file() else 0,
            privacy_session=job.privacy_session,
        )
        with self._lock:
            self._outputs[out_id] = (out, path)
            job.output_ids.append(out_id)
        if not job.privacy_session:
            self._persist_output(out, path)
        return out

    # ------------------------------------------------------------------
    # Image Intelligence
    # ------------------------------------------------------------------

    def analyze_image(self, asset_id: str) -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        if asset.media_type != MediaType.IMAGE:
            raise MediaStudioError("Asset is not an image.", code="wrong_media_type")
        info = run_ffprobe(path) if detect_media_capabilities().get("ffprobe") else asset.metadata
        ocr = run_image_ocr_optional(path)
        return {
            "asset": asset.to_dict(),
            "metadata": info,
            "ocr": ocr,
        }

    def image_ocr(self, asset_id: str, *, lang: str = "eng") -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        if asset.media_type != MediaType.IMAGE:
            raise MediaStudioError("Asset is not an image.", code="wrong_media_type")
        return run_image_ocr_optional(path, lang=lang)

    def process_image(
        self,
        asset_id: str,
        *,
        operation: str = "convert",
        target_format: str = "png",
        width: int | None = None,
        height: int | None = None,
        crop: dict[str, int] | None = None,
        quality: int | None = None,
        enhance: bool = False,
    ) -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        if asset.media_type != MediaType.IMAGE:
            raise MediaStudioError("Asset is not an image.", code="wrong_media_type")
        fmt = validate_safe_ffmpeg_format(target_format, IMAGE_EXTENSIONS)
        job, ev = self._create_job(f"image_{operation}", MediaType.IMAGE, asset_id=asset_id, privacy_session=asset.privacy_session)
        try:
            stem = Path(asset.filename).stem
            out_name = f"{stem}_{operation}.{fmt}"
            out_dir = self.temp_dir if asset.privacy_session else self.outputs_dir
            out_path = resolve_confined_path(out_dir, f"{job.job_id}_{out_name}")

            if operation == "remove_background":
                res = remove_background_optional(path, out_path)
            else:
                res = process_image_ffmpeg(
                    path,
                    out_path,
                    width=width,
                    height=height,
                    crop=crop,
                    quality=quality,
                    enhance=enhance or operation == "enhance",
                    cancel_event=ev,
                )
            output = self._register_output(job, out_path, out_name, MediaType.IMAGE)
            self._finish_job(job, MediaJobStatus.COMPLETED, result=res, engine=res.get("engine", "ffmpeg"))
            return {"job": job.to_dict(), "output": output.to_dict()}
        except MediaCancelledError as exc:
            self._finish_job(job, MediaJobStatus.CANCELLED, error=exc.message)
            raise
        except MediaUnavailableError as exc:
            self._finish_job(job, MediaJobStatus.UNAVAILABLE, error=exc.message)
            raise
        except MediaStudioError as exc:
            self._finish_job(job, MediaJobStatus.FAILED, error=exc.message)
            raise

    # ------------------------------------------------------------------
    # Audio Intelligence (BN/EN STT adapter, TTS adapter, real FFmpeg/VAD)
    # ------------------------------------------------------------------

    def transcribe_audio(self, asset_id: str, *, language: str = "auto") -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        if asset.media_type != MediaType.AUDIO:
            raise MediaStudioError("Asset is not an audio file.", code="wrong_media_type")
        caps = detect_media_capabilities()
        if not caps["stt_whisper_local"]:
            return {
                "ok": False,
                "status": "unavailable",
                "language_requested": language,
                "supported_languages": ["bn", "en"],
                "transcript": "",
                "message": "Local STT engine unavailable (install faster-whisper or openai-whisper for Bengali/English transcription).",
                "raw_audio_retained": not asset.ephemeral_raw_audio,
            }
        return {
            "ok": False,
            "status": "unavailable",
            "language_requested": language,
            "message": f"Detected {caps['stt_engine']}, model download required on Windows before transcription.",
        }

    def synthesize_tts(self, text: str, *, language: str = "en", voice: str = "") -> dict[str, Any]:
        clean = (text or "").strip()
        if not clean:
            raise MediaStudioError("TTS text cannot be empty.")
        caps = detect_media_capabilities()
        if not caps["tts_available"]:
            return {
                "ok": False,
                "status": "unavailable",
                "language": language,
                "message": "No local TTS engine installed (install pyttsx3 or edge-tts on Windows, or use browser Web Speech via Stage 15 Voice Assistant).",
            }
        return {
            "ok": False,
            "status": "unavailable",
            "engine": caps["tts_engine"],
            "language": language,
            "message": f"TTS adapter '{caps['tts_engine']}' detected; synthesis requires configured voice profile on Windows.",
        }

    def process_audio(
        self,
        asset_id: str,
        *,
        operation: str = "convert",
        target_format: str = "wav",
        start_sec: float = 0.0,
        end_sec: float | None = None,
        sample_rate: int | None = None,
        channels: int | None = None,
        bitrate: str | None = None,
        noise_db: float = -35.0,
        min_silence_sec: float = 0.4,
    ) -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        if asset.media_type != MediaType.AUDIO:
            raise MediaStudioError("Asset is not an audio file.", code="wrong_media_type")
        job, ev = self._create_job(f"audio_{operation}", MediaType.AUDIO, asset_id=asset_id, privacy_session=asset.privacy_session)
        try:
            if operation == "vad":
                res = detect_voice_activity(path, noise_db=noise_db, min_silence_sec=min_silence_sec, cancel_event=ev)
                self._finish_job(job, MediaJobStatus.COMPLETED, result=res, engine=res.get("engine", "ffmpeg"))
                return {"job": job.to_dict(), "vad": res}

            fmt = validate_safe_ffmpeg_format(target_format, AUDIO_EXTENSIONS)
            stem = Path(asset.filename).stem
            out_name = f"{stem}_{operation}.{fmt}"
            out_dir = self.temp_dir if asset.privacy_session else self.outputs_dir
            out_path = resolve_confined_path(out_dir, f"{job.job_id}_{out_name}")

            if operation == "trim":
                if end_sec is None:
                    raise MediaStudioError("end_sec is required for audio trim.")
                res = trim_audio(path, out_path, start_sec=start_sec, end_sec=end_sec, cancel_event=ev)
            else:
                res = convert_audio(path, out_path, sample_rate=sample_rate, channels=channels, bitrate=bitrate, cancel_event=ev)

            output = self._register_output(job, out_path, out_name, MediaType.AUDIO)
            self._finish_job(job, MediaJobStatus.COMPLETED, result=res, engine=res.get("engine", "ffmpeg"))
            return {"job": job.to_dict(), "output": output.to_dict()}
        except MediaCancelledError as exc:
            self._finish_job(job, MediaJobStatus.CANCELLED, error=exc.message)
            raise
        except MediaStudioError as exc:
            self._finish_job(job, MediaJobStatus.FAILED, error=exc.message)
            raise
        finally:
            # Never retain ephemeral raw audio files after processing unless opted in
            if asset.ephemeral_raw_audio and operation != "vad":
                self._purge_ephemeral_if_temp(asset, path)

    def _purge_ephemeral_if_temp(self, asset: MediaAsset, path: Path) -> None:
        try:
            temp_real = str(self.temp_dir.resolve())
            if str(path.resolve()).startswith(temp_real) and path.is_file():
                path.unlink(missing_ok=True)
                with self._lock:
                    self._assets.pop(asset.asset_id, None)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Video Intelligence (real FFmpeg / FFprobe)
    # ------------------------------------------------------------------

    def analyze_video(self, asset_id: str, *, scene_threshold: float = 0.35) -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        if asset.media_type != MediaType.VIDEO:
            raise MediaStudioError("Asset is not a video file.", code="wrong_media_type")
        meta = run_ffprobe(path)
        scenes = detect_scenes(path, threshold=scene_threshold)
        return {
            "asset": asset.to_dict(),
            "metadata": meta,
            "scenes": scenes,
            "summary": (
                f"Video '{asset.filename}' · duration {meta.get('duration_seconds')}s · "
                f"{(meta.get('video') or {}).get('width')}x{(meta.get('video') or {}).get('height')} · "
                f"{len(scenes.get('scene_changes_seconds') or [])} detected scene change(s)."
            ),
        }

    def generate_video_thumbnail(self, asset_id: str, *, at_seconds: float = 0.5, width: int = 480) -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        if asset.media_type != MediaType.VIDEO:
            raise MediaStudioError("Asset is not a video file.", code="wrong_media_type")
        job, ev = self._create_job("video_thumbnail", MediaType.VIDEO, asset_id=asset_id, privacy_session=asset.privacy_session)
        try:
            out_name = f"{Path(asset.filename).stem}_thumb.jpg"
            out_dir = self.temp_dir if asset.privacy_session else self.outputs_dir
            out_path = resolve_confined_path(out_dir, f"{job.job_id}_{out_name}")
            res = generate_thumbnail(path, out_path, at_seconds=at_seconds, width=width, cancel_event=ev)
            output = self._register_output(job, out_path, out_name, MediaType.IMAGE)
            self._finish_job(job, MediaJobStatus.COMPLETED, result=res, engine="ffmpeg")
            return {"job": job.to_dict(), "output": output.to_dict()}
        except MediaStudioError as exc:
            self._finish_job(job, MediaJobStatus.FAILED, error=exc.message)
            raise

    def extract_video_frames(self, asset_id: str, *, fps: float = 1.0, max_frames: int = 6) -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        if asset.media_type != MediaType.VIDEO:
            raise MediaStudioError("Asset is not a video file.", code="wrong_media_type")
        job, ev = self._create_job("video_frames", MediaType.VIDEO, asset_id=asset_id, privacy_session=asset.privacy_session)
        try:
            frames_dir = resolve_confined_path(self.temp_dir, f"{job.job_id}_frames")
            frame_paths = extract_frames(path, frames_dir, fps=fps, max_frames=max_frames, cancel_event=ev)
            outputs = [self._register_output(job, fp, fp.name, MediaType.IMAGE).to_dict() for fp in frame_paths]
            self._finish_job(job, MediaJobStatus.COMPLETED, result={"frame_count": len(outputs)}, engine="ffmpeg")
            return {"job": job.to_dict(), "outputs": outputs}
        except MediaStudioError as exc:
            self._finish_job(job, MediaJobStatus.FAILED, error=exc.message)
            raise

    def generate_subtitles(
        self,
        asset_id: str,
        *,
        segments: list[dict[str, Any]] | None = None,
        fmt: str = "srt",
    ) -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        sub_fmt = "vtt" if fmt.strip().lower() == "vtt" else "srt"
        job, ev = self._create_job("video_subtitles", asset.media_type, asset_id=asset_id, privacy_session=asset.privacy_session)
        try:
            out_name = f"{Path(asset.filename).stem}.{sub_fmt}"
            out_dir = self.temp_dir if asset.privacy_session else self.outputs_dir
            out_path = resolve_confined_path(out_dir, f"{job.job_id}_{out_name}")

            if segments:
                text = build_subtitles_text(segments, fmt=sub_fmt)
                out_path.write_text(text, encoding="utf-8")
                output = self._register_output(job, out_path, out_name, MediaType.UNKNOWN)
                self._finish_job(job, MediaJobStatus.COMPLETED, result={"segment_count": len(segments), "format": sub_fmt}, engine="sayron_subtitle_formatter")
                return {"job": job.to_dict(), "output": output.to_dict(), "subtitles": text}

            res = extract_embedded_subtitles(path, out_path, cancel_event=ev)
            if not res.get("ok"):
                self._finish_job(job, MediaJobStatus.UNAVAILABLE, error=str(res.get("message") or ""))
                return {"job": job.to_dict(), "status": "unavailable", "message": res.get("message")}
            output = self._register_output(job, out_path, out_name, MediaType.UNKNOWN)
            self._finish_job(job, MediaJobStatus.COMPLETED, result=res, engine="ffmpeg")
            return {"job": job.to_dict(), "output": output.to_dict()}
        except MediaStudioError as exc:
            self._finish_job(job, MediaJobStatus.FAILED, error=exc.message)
            raise

    def process_video(
        self,
        asset_id: str,
        *,
        operation: str = "convert",
        target_format: str = "mp4",
        start_sec: float = 0.0,
        end_sec: float | None = None,
        crf: int | None = None,
        width: int | None = None,
    ) -> dict[str, Any]:
        asset, path = self._get_asset(asset_id)
        if asset.media_type != MediaType.VIDEO:
            raise MediaStudioError("Asset is not a video file.", code="wrong_media_type")
        job, ev = self._create_job(f"video_{operation}", MediaType.VIDEO, asset_id=asset_id, privacy_session=asset.privacy_session)
        try:
            stem = Path(asset.filename).stem
            out_dir = self.temp_dir if asset.privacy_session else self.outputs_dir
            if operation == "extract_audio":
                fmt = validate_safe_ffmpeg_format(target_format or "wav", AUDIO_EXTENSIONS)
                out_name = f"{stem}_audio.{fmt}"
                out_path = resolve_confined_path(out_dir, f"{job.job_id}_{out_name}")
                res = extract_audio_from_video(path, out_path, cancel_event=ev)
                out_type = MediaType.AUDIO
            elif operation == "trim":
                if end_sec is None:
                    raise MediaStudioError("end_sec is required for video trim.")
                fmt = validate_safe_ffmpeg_format(target_format or "mp4", VIDEO_EXTENSIONS)
                out_name = f"{stem}_trimmed.{fmt}"
                out_path = resolve_confined_path(out_dir, f"{job.job_id}_{out_name}")
                res = trim_video(path, out_path, start_sec=start_sec, end_sec=end_sec, cancel_event=ev)
                out_type = MediaType.VIDEO
            else:
                fmt = validate_safe_ffmpeg_format(target_format or "mp4", VIDEO_EXTENSIONS)
                out_name = f"{stem}_{operation}.{fmt}"
                out_path = resolve_confined_path(out_dir, f"{job.job_id}_{out_name}")
                res = convert_or_compress_video(path, out_path, crf=crf, width=width, cancel_event=ev)
                out_type = MediaType.VIDEO

            output = self._register_output(job, out_path, out_name, out_type)
            self._finish_job(job, MediaJobStatus.COMPLETED, result=res, engine="ffmpeg")
            return {"job": job.to_dict(), "output": output.to_dict()}
        except MediaCancelledError as exc:
            self._finish_job(job, MediaJobStatus.CANCELLED, error=exc.message)
            raise
        except MediaStudioError as exc:
            self._finish_job(job, MediaJobStatus.FAILED, error=exc.message)
            raise

    # ------------------------------------------------------------------
    # Generation adapters, Job control, Output management, Cleanup
    # ------------------------------------------------------------------

    def generate_media(self, *, modality: str, prompt: str, allow_paid_once: bool = False) -> dict[str, Any]:
        return self.providers.check_generation_request(
            modality=modality,
            prompt=prompt,
            allow_paid_once=allow_paid_once,
        )

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [j.to_dict() for j in self._jobs.values() if not j.privacy_session]

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            raise MediaNotFoundError(f"Media job '{job_id}' not found.")
        return job.to_dict()

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            ev = self._cancel_events.get(job_id)
        if not job:
            raise MediaNotFoundError(f"Media job '{job_id}' not found.")
        if ev:
            ev.set()
        if job.status in {MediaJobStatus.QUEUED, MediaJobStatus.RUNNING}:
            self._finish_job(job, MediaJobStatus.CANCELLED, error="Cancelled by user.")
        return job.to_dict()

    def list_outputs(self) -> list[dict[str, Any]]:
        with self._lock:
            return [o.to_dict() for o, _ in self._outputs.values() if not o.privacy_session]

    def get_output_file(self, output_id: str) -> tuple[MediaOutput, Path]:
        with self._lock:
            entry = self._outputs.get(output_id)
        if not entry:
            raise MediaNotFoundError(f"Media output '{output_id}' not found.")
        out, path = entry
        if not path.is_file():
            raise MediaNotFoundError(f"Media output '{output_id}' missing on disk.")
        return out, path

    def delete_output(self, output_id: str) -> dict[str, Any]:
        with self._lock:
            entry = self._outputs.pop(output_id, None)
        if not entry:
            raise MediaNotFoundError(f"Media output '{output_id}' not found.")
        out, path = entry
        path.unlink(missing_ok=True)
        if not out.privacy_session and self.db:
            with self.db.connection() as conn:
                conn.execute("DELETE FROM media_outputs WHERE output_id = ?", (output_id,))
        return {"ok": True, "deleted_output_id": output_id}

    def cleanup_temp_files(self) -> int:
        removed = 0
        if self.temp_dir.is_dir():
            for child in self.temp_dir.iterdir():
                try:
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    pass
        return removed

    def cleanup_privacy_session(self) -> int:
        removed = 0
        with self._lock:
            for aid in [k for k, (a, _) in self._assets.items() if a.privacy_session]:
                _, p = self._assets.pop(aid)
                p.unlink(missing_ok=True)
                removed += 1
            for oid in [k for k, (o, _) in self._outputs.items() if o.privacy_session]:
                _, p = self._outputs.pop(oid)
                p.unlink(missing_ok=True)
                removed += 1
            for jid in [k for k, j in self._jobs.items() if j.privacy_session]:
                self._jobs.pop(jid, None)
                self._cancel_events.pop(jid, None)
        return removed

    # ------------------------------------------------------------------
    # SQLite v9 Persistence Helpers (never called in Privacy Session)
    # ------------------------------------------------------------------

    def _persist_asset(self, asset: MediaAsset, path: Path) -> None:
        if not self.db or asset.privacy_session:
            return
        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO media_assets (
                        asset_id, filename, media_type, mime_type, size_bytes,
                        extension, file_path, metadata_json, project_id, focus_category, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(asset_id) DO NOTHING
                    """,
                    (
                        asset.asset_id,
                        asset.filename,
                        asset.media_type.value,
                        asset.mime_type,
                        asset.size_bytes,
                        asset.extension,
                        str(path),
                        json.dumps(asset.metadata),
                        asset.project_id,
                        asset.focus_category,
                        asset.created_at,
                    ),
                )
        except Exception as exc:
            logger.warning("Could not persist media asset: %s", exc)

    def _persist_job(self, job: MediaJob) -> None:
        if not self.db or job.privacy_session:
            return
        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO media_jobs (
                        job_id, operation, media_type, status, asset_id, progress_pct,
                        engine, result_json, output_ids_json, error_message, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(job_id) DO UPDATE SET
                        status = excluded.status,
                        progress_pct = excluded.progress_pct,
                        engine = excluded.engine,
                        result_json = excluded.result_json,
                        output_ids_json = excluded.output_ids_json,
                        error_message = excluded.error_message,
                        updated_at = excluded.updated_at
                    """,
                    (
                        job.job_id,
                        job.operation,
                        job.media_type.value,
                        job.status.value,
                        job.asset_id,
                        job.progress_pct,
                        job.engine,
                        json.dumps(job.result),
                        json.dumps(job.output_ids),
                        job.error_message,
                        job.created_at,
                        job.updated_at,
                    ),
                )
        except Exception as exc:
            logger.warning("Could not persist media job: %s", exc)

    def _persist_output(self, out: MediaOutput, path: Path) -> None:
        if not self.db or out.privacy_session:
            return
        try:
            with self.db.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO media_outputs (
                        output_id, job_id, filename, media_type, mime_type, size_bytes, file_path, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(output_id) DO NOTHING
                    """,
                    (
                        out.output_id,
                        out.job_id,
                        out.filename,
                        out.media_type.value,
                        out.mime_type,
                        out.size_bytes,
                        str(path),
                        out.created_at,
                    ),
                )
        except Exception as exc:
            logger.warning("Could not persist media output: %s", exc)
