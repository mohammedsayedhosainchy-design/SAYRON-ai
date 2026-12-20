"""FastAPI router for Stage 12 Advanced Media Studio (/api/v1/media)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.modules.media_studio.types import MediaStudioError

router = APIRouter(prefix="/api/v1/media", tags=["media"])


def _raise_http(exc: MediaStudioError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


class ImageProcessRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=128)
    operation: str = Field(default="convert", max_length=40)
    target_format: str = Field(default="png", max_length=12)
    width: int | None = Field(default=None, ge=1, le=8192)
    height: int | None = Field(default=None, ge=1, le=8192)
    crop: dict[str, int] | None = None
    quality: int | None = Field(default=None, ge=1, le=100)
    enhance: bool = False


class AssetIdRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=128)


class AudioTranscribeRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=128)
    language: str = Field(default="auto", max_length=16)


class AudioTTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    language: str = Field(default="en", max_length=16)
    voice: str = Field(default="", max_length=80)


class AudioProcessRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=128)
    operation: str = Field(default="convert", max_length=32)
    target_format: str = Field(default="wav", max_length=12)
    start_sec: float = Field(default=0.0, ge=0.0)
    end_sec: float | None = Field(default=None, gt=0.0)
    sample_rate: int | None = Field(default=None, ge=8000, le=96000)
    channels: int | None = Field(default=None, ge=1, le=2)
    bitrate: str | None = Field(default=None, max_length=12)
    noise_db: float = -35.0
    min_silence_sec: float = 0.4


class VideoAnalyzeRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=128)
    scene_threshold: float = Field(default=0.35, ge=0.05, le=0.95)


class VideoThumbnailRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=128)
    at_seconds: float = Field(default=0.5, ge=0.0)
    width: int = Field(default=480, ge=64, le=1920)


class VideoFramesRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=128)
    fps: float = Field(default=1.0, ge=0.1, le=10.0)
    max_frames: int = Field(default=6, ge=1, le=30)


class VideoSubtitlesRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=128)
    segments: list[dict[str, Any]] | None = None
    fmt: str = Field(default="srt", max_length=8)


class VideoProcessRequest(BaseModel):
    asset_id: str = Field(..., min_length=1, max_length=128)
    operation: str = Field(default="convert", max_length=32)
    target_format: str = Field(default="mp4", max_length=12)
    start_sec: float = Field(default=0.0, ge=0.0)
    end_sec: float | None = Field(default=None, gt=0.0)
    crf: int | None = Field(default=None, ge=18, le=50)
    width: int | None = Field(default=None, ge=128, le=3840)


class MediaGenerateRequest(BaseModel):
    modality: str = Field(..., min_length=1, max_length=24)
    prompt: str = Field(..., min_length=1, max_length=2000)
    allow_paid_once: bool = False


@router.get("/status")
async def get_media_status(request: Request) -> dict[str, Any]:
    return request.app.state.media_studio.get_status()


@router.get("/capabilities")
async def get_media_capabilities(request: Request) -> dict[str, Any]:
    return request.app.state.media_studio.get_capabilities()


@router.get("/providers")
async def list_media_providers(request: Request) -> dict[str, Any]:
    providers = request.app.state.media_studio.list_providers()
    return {"count": len(providers), "providers": providers}


@router.post("/upload", status_code=201)
async def upload_media(
    request: Request,
    file: UploadFile = File(...),
    project_id: str | None = Form(default=None),
    focus_category: str | None = Form(default=None),
    privacy_session: bool = Form(default=False),
    retain_raw_audio: bool = Form(default=False),
) -> dict[str, Any]:
    svc = request.app.state.media_studio
    data = await file.read(svc.max_upload_bytes + 1)
    if len(data) > svc.max_upload_bytes:
        raise HTTPException(status_code=413, detail="Media file exceeds maximum allowed size.")
    try:
        asset = svc.register_media_bytes(
            filename=file.filename or "media.bin",
            data=data,
            mime_type=file.content_type or "",
            project_id=project_id or None,
            focus_category=focus_category or None,
            privacy_session=privacy_session,
            retain_raw_audio=retain_raw_audio,
        )
        return {"asset": asset.to_dict()}
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/inspect")
async def inspect_media(request: Request, payload: AssetIdRequest) -> dict[str, Any]:
    try:
        return {"asset": request.app.state.media_studio.inspect_asset(payload.asset_id)}
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/image/analyze")
async def analyze_image(request: Request, payload: AssetIdRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.analyze_image(payload.asset_id)
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/image/ocr")
async def image_ocr(request: Request, payload: AssetIdRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.image_ocr(payload.asset_id)
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/image/process")
async def process_image(request: Request, payload: ImageProcessRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.process_image(
            payload.asset_id,
            operation=payload.operation,
            target_format=payload.target_format,
            width=payload.width,
            height=payload.height,
            crop=payload.crop,
            quality=payload.quality,
            enhance=payload.enhance,
        )
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/image/generate")
async def generate_image(request: Request, payload: MediaGenerateRequest) -> dict[str, Any]:
    return request.app.state.media_studio.generate_media(
        modality="image",
        prompt=payload.prompt,
        allow_paid_once=payload.allow_paid_once,
    )


@router.post("/image/edit")
async def edit_image(request: Request, payload: MediaGenerateRequest) -> dict[str, Any]:
    return request.app.state.media_studio.generate_media(
        modality="image_edit",
        prompt=payload.prompt,
        allow_paid_once=payload.allow_paid_once,
    )


@router.post("/audio/transcribe")
async def transcribe_audio(request: Request, payload: AudioTranscribeRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.transcribe_audio(payload.asset_id, language=payload.language)
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/audio/tts")
async def tts_audio(request: Request, payload: AudioTTSRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.synthesize_tts(payload.text, language=payload.language, voice=payload.voice)
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/audio/process")
async def process_audio(request: Request, payload: AudioProcessRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.process_audio(
            payload.asset_id,
            operation=payload.operation,
            target_format=payload.target_format,
            start_sec=payload.start_sec,
            end_sec=payload.end_sec,
            sample_rate=payload.sample_rate,
            channels=payload.channels,
            bitrate=payload.bitrate,
            noise_db=payload.noise_db,
            min_silence_sec=payload.min_silence_sec,
        )
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/video/analyze")
async def analyze_video(request: Request, payload: VideoAnalyzeRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.analyze_video(payload.asset_id, scene_threshold=payload.scene_threshold)
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/video/thumbnail")
async def video_thumbnail(request: Request, payload: VideoThumbnailRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.generate_video_thumbnail(
            payload.asset_id,
            at_seconds=payload.at_seconds,
            width=payload.width,
        )
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/video/frames")
async def video_frames(request: Request, payload: VideoFramesRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.extract_video_frames(
            payload.asset_id,
            fps=payload.fps,
            max_frames=payload.max_frames,
        )
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/video/subtitles")
async def video_subtitles(request: Request, payload: VideoSubtitlesRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.generate_subtitles(
            payload.asset_id,
            segments=payload.segments,
            fmt=payload.fmt,
        )
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/video/process")
async def process_video(request: Request, payload: VideoProcessRequest) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.process_video(
            payload.asset_id,
            operation=payload.operation,
            target_format=payload.target_format,
            start_sec=payload.start_sec,
            end_sec=payload.end_sec,
            crf=payload.crf,
            width=payload.width,
        )
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/generate")
async def generate_media(request: Request, payload: MediaGenerateRequest) -> dict[str, Any]:
    return request.app.state.media_studio.generate_media(
        modality=payload.modality,
        prompt=payload.prompt,
        allow_paid_once=payload.allow_paid_once,
    )


@router.get("/jobs")
async def list_media_jobs(request: Request) -> dict[str, Any]:
    jobs = request.app.state.media_studio.list_jobs()
    return {"count": len(jobs), "jobs": jobs}


@router.get("/jobs/{job_id}")
async def get_media_job(request: Request, job_id: str) -> dict[str, Any]:
    try:
        return {"job": request.app.state.media_studio.get_job(job_id)}
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.post("/jobs/{job_id}/cancel")
async def cancel_media_job(request: Request, job_id: str) -> dict[str, Any]:
    try:
        return {"job": request.app.state.media_studio.cancel_job(job_id)}
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.get("/outputs")
async def list_media_outputs(request: Request) -> dict[str, Any]:
    outputs = request.app.state.media_studio.list_outputs()
    return {"count": len(outputs), "outputs": outputs}


@router.get("/outputs/{output_id}/download")
async def download_media_output(request: Request, output_id: str) -> FileResponse:
    try:
        out, path = request.app.state.media_studio.get_output_file(output_id)
        return FileResponse(path=str(path), media_type=out.mime_type, filename=out.filename)
    except MediaStudioError as exc:
        _raise_http(exc)
        raise


@router.delete("/outputs/{output_id}")
async def delete_media_output(request: Request, output_id: str) -> dict[str, Any]:
    try:
        return request.app.state.media_studio.delete_output(output_id)
    except MediaStudioError as exc:
        _raise_http(exc)
        raise
