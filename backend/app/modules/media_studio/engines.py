"""Stage 12: Real FFmpeg/FFprobe media engines and honest optional library detection.

Security:
- Always invokes ffmpeg/ffprobe via subprocess list arguments (NEVER shell=True).
- Supports cooperative cancellation by terminating active subprocesses via threading.Event.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from app.modules.media_studio.security import redact_metadata_secrets
from app.modules.media_studio.types import (
    MediaCancelledError,
    MediaStudioError,
    MediaUnavailableError,
)


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def detect_media_capabilities() -> dict[str, Any]:
    """Detect real installed media binaries and optional Python engines honestly."""
    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    pillow = _has_module("PIL")
    pytesseract = _has_module("pytesseract")
    rembg = _has_module("rembg")
    faster_whisper = _has_module("faster_whisper")
    whisper = _has_module("whisper")
    edge_tts = _has_module("edge_tts")
    pyttsx3 = _has_module("pyttsx3")
    opencv = _has_module("cv2")

    return {
        "ffmpeg": bool(ffmpeg_path),
        "ffmpeg_path": ffmpeg_path or None,
        "ffprobe": bool(ffprobe_path),
        "ffprobe_path": ffprobe_path or None,
        "pillow": pillow,
        "pytesseract": pytesseract,
        "ocr_available": bool(pillow and pytesseract),
        "background_removal_available": rembg,
        "stt_whisper_local": bool(faster_whisper or whisper),
        "stt_engine": "faster_whisper" if faster_whisper else ("whisper" if whisper else None),
        "tts_available": bool(edge_tts or pyttsx3),
        "tts_engine": "edge_tts" if edge_tts else ("pyttsx3" if pyttsx3 else None),
        "opencv": opencv,
        "real_image_processing": bool(ffmpeg_path or pillow),
        "real_audio_processing": bool(ffmpeg_path),
        "real_video_processing": bool(ffmpeg_path and ffprobe_path),
    }


def _require_binary(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise MediaUnavailableError(
            f"Required media binary '{name}' is not installed on this system.",
            code=f"{name}_unavailable",
        )
    return path


def _run_subprocess(
    args: list[str],
    *,
    cancel_event: threading.Event | None = None,
    timeout_sec: float = 120.0,
) -> tuple[int, str, str]:
    """Execute a subprocess safely with list args (never shell=True) and cancellation support."""
    if cancel_event is not None and cancel_event.is_set():
        raise MediaCancelledError()

    proc = subprocess.Popen(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
    )
    deadline = time.monotonic() + timeout_sec
    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise MediaCancelledError()
            if time.monotonic() > deadline:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise MediaStudioError("Media operation timed out.", code="media_timeout", status_code=504)
            rc = proc.poll()
            if rc is not None:
                stdout, stderr = proc.communicate()
                return rc, stdout or "", stderr or ""
            time.sleep(0.05)
    finally:
        if proc.poll() is None:
            proc.terminate()


def run_ffprobe(input_path: Path, *, cancel_event: threading.Event | None = None) -> dict[str, Any]:
    """Inspect real container, stream, codec, duration, resolution, and tags via ffprobe."""
    ffprobe = _require_binary("ffprobe")
    rc, stdout, stderr = _run_subprocess(
        [
            ffprobe,
            "-v", "error",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(input_path),
        ],
        cancel_event=cancel_event,
        timeout_sec=30.0,
    )
    if rc != 0:
        raise MediaStudioError(
            f"Could not inspect media file (ffprobe failed): {(stderr or '').strip()[:240]}",
            code="ffprobe_failed",
        )
    try:
        raw = json.loads(stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaStudioError("Invalid metadata returned by ffprobe.", code="ffprobe_parse_error") from exc

    fmt = raw.get("format") or {}
    streams = raw.get("streams") or []
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    subtitle_streams = [s for s in streams if s.get("codec_type") == "subtitle"]

    duration = None
    try:
        if fmt.get("duration") is not None:
            duration = round(float(fmt["duration"]), 3)
    except (TypeError, ValueError):
        duration = None

    bitrate = None
    try:
        if fmt.get("bit_rate") is not None:
            bitrate = int(fmt["bit_rate"])
    except (TypeError, ValueError):
        bitrate = None

    info: dict[str, Any] = {
        "engine": "ffprobe",
        "format_name": fmt.get("format_name"),
        "duration_seconds": duration,
        "bit_rate": bitrate,
        "stream_count": len(streams),
        "has_video": video_stream is not None,
        "has_audio": audio_stream is not None,
        "subtitle_stream_count": len(subtitle_streams),
        "tags": redact_metadata_secrets(fmt.get("tags") or {}),
    }
    if video_stream:
        info["video"] = {
            "codec": video_stream.get("codec_name"),
            "width": video_stream.get("width"),
            "height": video_stream.get("height"),
            "pix_fmt": video_stream.get("pix_fmt"),
            "frame_rate": video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate"),
        }
    if audio_stream:
        info["audio"] = {
            "codec": audio_stream.get("codec_name"),
            "sample_rate": int(audio_stream["sample_rate"]) if str(audio_stream.get("sample_rate") or "").isdigit() else None,
            "channels": audio_stream.get("channels"),
            "channel_layout": audio_stream.get("channel_layout"),
        }
    return info


# ------------------------------------------------------------------
# Image operations (real FFmpeg backend — zero Pillow required)
# ------------------------------------------------------------------

def process_image_ffmpeg(
    input_path: Path,
    output_path: Path,
    *,
    width: int | None = None,
    height: int | None = None,
    crop: dict[str, int] | None = None,
    quality: int | None = None,
    enhance: bool = False,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Resize, crop, convert, compress, or lightly enhance an image using FFmpeg."""
    ffmpeg = _require_binary("ffmpeg")
    filters: list[str] = []
    if crop:
        cx = max(0, int(crop.get("x", 0)))
        cy = max(0, int(crop.get("y", 0)))
        cw = max(1, int(crop.get("width", 1)))
        ch = max(1, int(crop.get("height", 1)))
        filters.append(f"crop={cw}:{ch}:{cx}:{cy}")
    if width or height:
        tw = max(1, int(width)) if width else -2
        th = max(1, int(height)) if height else -2
        filters.append(f"scale={tw}:{th}")
    if enhance:
        filters.append("eq=contrast=1.08:saturation=1.08:brightness=0.02")

    args = [ffmpeg, "-y", "-i", str(input_path)]
    if filters:
        args.extend(["-vf", ",".join(filters)])
    args.extend(["-frames:v", "1"])

    ext = output_path.suffix.lower()
    if quality is not None:
        q_clamped = max(1, min(int(quality), 100))
        if ext in {".jpg", ".jpeg"}:
            # FFmpeg q:v scale is 2 (best) .. 31 (smallest)
            qv = max(2, min(31, int(round(31 - (q_clamped / 100.0) * 29))))
            args.extend(["-q:v", str(qv)])
        elif ext == ".webp":
            args.extend(["-quality", str(q_clamped)])

    args.append(str(output_path))
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=60.0)
    if rc != 0 or not output_path.is_file():
        raise MediaStudioError(
            f"Image processing failed: {(stderr or '').strip()[:240]}",
            code="image_process_failed",
        )
    return {"engine": "ffmpeg", "filters": filters, "output_bytes": output_path.stat().st_size}


def remove_background_optional(input_path: Path, output_path: Path) -> dict[str, Any]:
    """Optional background removal using rembg when installed; otherwise honest unavailable."""
    if not _has_module("rembg"):
        raise MediaUnavailableError(
            "Background removal unavailable (install optional 'rembg' package on Windows).",
            code="rembg_unavailable",
        )
    from rembg import remove  # type: ignore

    data = input_path.read_bytes()
    out = remove(data)
    output_path.write_bytes(out)
    return {"engine": "rembg", "output_bytes": output_path.stat().st_size}


def run_image_ocr_optional(input_path: Path, *, lang: str = "eng") -> dict[str, Any]:
    """Optional OCR using Pillow + pytesseract; otherwise honest unavailable."""
    caps = detect_media_capabilities()
    if not caps["ocr_available"]:
        return {
            "ok": False,
            "status": "unavailable",
            "text": "",
            "message": "OCR unavailable (install Pillow, pytesseract, and Tesseract OCR on Windows).",
        }
    from PIL import Image  # type: ignore
    import pytesseract  # type: ignore

    img = Image.open(input_path)
    text = pytesseract.image_to_string(img, lang=lang)
    return {"ok": True, "status": "completed", "engine": "pytesseract", "text": text}


# ------------------------------------------------------------------
# Audio operations (real FFmpeg backend)
# ------------------------------------------------------------------

def convert_audio(
    input_path: Path,
    output_path: Path,
    *,
    sample_rate: int | None = None,
    channels: int | None = None,
    bitrate: str | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    ffmpeg = _require_binary("ffmpeg")
    args = [ffmpeg, "-y", "-i", str(input_path), "-vn"]
    if sample_rate:
        args.extend(["-ar", str(max(8000, min(int(sample_rate), 96000)))])
    if channels:
        args.extend(["-ac", str(max(1, min(int(channels), 2)))])
    if bitrate and re.fullmatch(r"\d{2,3}k", bitrate.strip().lower()):
        args.extend(["-b:a", bitrate.strip().lower()])
    args.append(str(output_path))
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=120.0)
    if rc != 0 or not output_path.is_file():
        raise MediaStudioError(
            f"Audio conversion failed: {(stderr or '').strip()[:240]}",
            code="audio_convert_failed",
        )
    return {"engine": "ffmpeg", "output_bytes": output_path.stat().st_size}


def trim_audio(
    input_path: Path,
    output_path: Path,
    *,
    start_sec: float,
    end_sec: float,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    if start_sec < 0 or end_sec <= start_sec:
        raise MediaStudioError("Invalid trim window: end_sec must be greater than start_sec >= 0.")
    ffmpeg = _require_binary("ffmpeg")
    args = [
        ffmpeg, "-y",
        "-i", str(input_path),
        "-ss", f"{start_sec:.3f}",
        "-to", f"{end_sec:.3f}",
        "-vn",
        str(output_path),
    ]
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=120.0)
    if rc != 0 or not output_path.is_file():
        raise MediaStudioError(
            f"Audio trim failed: {(stderr or '').strip()[:240]}",
            code="audio_trim_failed",
        )
    return {"engine": "ffmpeg", "start_sec": start_sec, "end_sec": end_sec, "output_bytes": output_path.stat().st_size}


def detect_voice_activity(
    input_path: Path,
    *,
    noise_db: float = -35.0,
    min_silence_sec: float = 0.4,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Detect silence and speech/activity segments using FFmpeg silencedetect."""
    ffmpeg = _require_binary("ffmpeg")
    meta = run_ffprobe(input_path, cancel_event=cancel_event)
    duration = float(meta.get("duration_seconds") or 0.0)

    args = [
        ffmpeg,
        "-i", str(input_path),
        "-af", f"silencedetect=noise={noise_db:.1f}dB:d={max(0.1, min_silence_sec):.2f}",
        "-f", "null",
        "-",
    ]
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=60.0)
    if rc != 0:
        raise MediaStudioError(
            f"Voice activity detection failed: {(stderr or '').strip()[:240]}",
            code="vad_failed",
        )

    silence_segments: list[dict[str, float]] = []
    cur_start: float | None = None
    for line in (stderr or "").splitlines():
        m_start = re.search(r"silence_start:\s*([0-9.]+)", line)
        m_end = re.search(r"silence_end:\s*([0-9.]+)", line)
        if m_start:
            cur_start = float(m_start.group(1))
        if m_end and cur_start is not None:
            silence_segments.append({"start": round(cur_start, 3), "end": round(float(m_end.group(1)), 3)})
            cur_start = None
    if cur_start is not None and duration > cur_start:
        silence_segments.append({"start": round(cur_start, 3), "end": round(duration, 3)})

    # Compute active segments as complement of silence intervals
    active_segments: list[dict[str, float]] = []
    cursor = 0.0
    for seg in silence_segments:
        if seg["start"] > cursor + 0.05:
            active_segments.append({"start": round(cursor, 3), "end": round(seg["start"], 3)})
        cursor = max(cursor, seg["end"])
    if duration > cursor + 0.05:
        active_segments.append({"start": round(cursor, 3), "end": round(duration, 3)})

    return {
        "engine": "ffmpeg_silencedetect",
        "duration_seconds": duration,
        "noise_db": noise_db,
        "min_silence_sec": min_silence_sec,
        "silence_segments": silence_segments,
        "active_segments": active_segments,
    }


# ------------------------------------------------------------------
# Video operations (real FFmpeg / FFprobe backend)
# ------------------------------------------------------------------

def generate_thumbnail(
    input_path: Path,
    output_path: Path,
    *,
    at_seconds: float = 0.5,
    width: int | None = 480,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    ffmpeg = _require_binary("ffmpeg")
    args = [
        ffmpeg, "-y",
        "-ss", f"{max(0.0, at_seconds):.3f}",
        "-i", str(input_path),
        "-frames:v", "1",
    ]
    if width:
        args.extend(["-vf", f"scale={max(64, min(int(width), 1920))}:-2"])
    args.extend(["-q:v", "3", str(output_path)])
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=60.0)
    if rc != 0 or not output_path.is_file():
        raise MediaStudioError(
            f"Thumbnail generation failed: {(stderr or '').strip()[:240]}",
            code="thumbnail_failed",
        )
    return {"engine": "ffmpeg", "at_seconds": at_seconds, "output_bytes": output_path.stat().st_size}


def extract_frames(
    input_path: Path,
    out_dir: Path,
    *,
    fps: float = 1.0,
    max_frames: int = 8,
    cancel_event: threading.Event | None = None,
) -> list[Path]:
    ffmpeg = _require_binary("ffmpeg")
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_fps = max(0.1, min(float(fps), 10.0))
    safe_max = max(1, min(int(max_frames), 30))
    pattern = str(out_dir / "frame_%03d.jpg")
    args = [
        ffmpeg, "-y",
        "-i", str(input_path),
        "-vf", f"fps={safe_fps:.2f}",
        "-frames:v", str(safe_max),
        "-q:v", "4",
        pattern,
    ]
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=120.0)
    if rc != 0:
        raise MediaStudioError(
            f"Frame extraction failed: {(stderr or '').strip()[:240]}",
            code="frame_extract_failed",
        )
    return sorted(out_dir.glob("frame_*.jpg"))


def detect_scenes(
    input_path: Path,
    *,
    threshold: float = 0.35,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    ffmpeg = _require_binary("ffmpeg")
    safe_thresh = max(0.05, min(float(threshold), 0.95))
    args = [
        ffmpeg,
        "-i", str(input_path),
        "-vf", f"select='gt(scene,{safe_thresh:.2f})',showinfo",
        "-f", "null",
        "-",
    ]
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=90.0)
    if rc != 0:
        raise MediaStudioError(
            f"Scene detection failed: {(stderr or '').strip()[:240]}",
            code="scene_detect_failed",
        )
    cuts: list[float] = []
    for line in (stderr or "").splitlines():
        if "pts_time:" in line:
            m = re.search(r"pts_time:\s*([0-9.]+)", line)
            if m:
                cuts.append(round(float(m.group(1)), 3))
    return {"engine": "ffmpeg_scene", "threshold": safe_thresh, "scene_changes_seconds": cuts[:100]}


def extract_audio_from_video(
    input_path: Path,
    output_path: Path,
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    ffmpeg = _require_binary("ffmpeg")
    args = [ffmpeg, "-y", "-i", str(input_path), "-vn", str(output_path)]
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=120.0)
    if rc != 0 or not output_path.is_file():
        raise MediaStudioError(
            f"Audio extraction failed: {(stderr or '').strip()[:240]}",
            code="audio_extract_failed",
        )
    return {"engine": "ffmpeg", "output_bytes": output_path.stat().st_size}


def trim_video(
    input_path: Path,
    output_path: Path,
    *,
    start_sec: float,
    end_sec: float,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    if start_sec < 0 or end_sec <= start_sec:
        raise MediaStudioError("Invalid trim window: end_sec must be greater than start_sec >= 0.")
    ffmpeg = _require_binary("ffmpeg")
    args = [
        ffmpeg, "-y",
        "-ss", f"{start_sec:.3f}",
        "-to", f"{end_sec:.3f}",
        "-i", str(input_path),
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-c:a", "aac",
        "-movflags", "+faststart",
        str(output_path),
    ]
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=180.0)
    if rc != 0 or not output_path.is_file():
        raise MediaStudioError(
            f"Video trim failed: {(stderr or '').strip()[:240]}",
            code="video_trim_failed",
        )
    return {"engine": "ffmpeg", "start_sec": start_sec, "end_sec": end_sec, "output_bytes": output_path.stat().st_size}


def convert_or_compress_video(
    input_path: Path,
    output_path: Path,
    *,
    crf: int | None = None,
    width: int | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    ffmpeg = _require_binary("ffmpeg")
    args = [ffmpeg, "-y", "-i", str(input_path)]
    if width:
        args.extend(["-vf", f"scale={max(128, min(int(width), 3840))}:-2"])
    ext = output_path.suffix.lower()
    if ext == ".webm":
        args.extend(["-c:v", "libvpx-vp9", "-crf", str(max(18, min(int(crf or 32), 50))), "-b:v", "0"])
    else:
        args.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", str(max(18, min(int(crf or 26), 40)))])
        args.extend(["-c:a", "aac", "-movflags", "+faststart"])
    args.append(str(output_path))
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=180.0)
    if rc != 0 or not output_path.is_file():
        raise MediaStudioError(
            f"Video conversion/compression failed: {(stderr or '').strip()[:240]}",
            code="video_convert_failed",
        )
    return {"engine": "ffmpeg", "crf": crf, "output_bytes": output_path.stat().st_size}


def extract_embedded_subtitles(
    input_path: Path,
    output_path: Path,
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    ffmpeg = _require_binary("ffmpeg")
    meta = run_ffprobe(input_path, cancel_event=cancel_event)
    if not meta.get("subtitle_stream_count"):
        return {"ok": False, "status": "unavailable", "message": "No embedded subtitle streams found in video."}
    args = [ffmpeg, "-y", "-i", str(input_path), "-map", "0:s:0", str(output_path)]
    rc, _, stderr = _run_subprocess(args, cancel_event=cancel_event, timeout_sec=60.0)
    if rc != 0 or not output_path.is_file():
        raise MediaStudioError(
            f"Subtitle extraction failed: {(stderr or '').strip()[:240]}",
            code="subtitle_extract_failed",
        )
    return {"ok": True, "status": "completed", "engine": "ffmpeg", "output_bytes": output_path.stat().st_size}


def _format_ts(seconds: float, *, vtt: bool = False) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    sep = "." if vtt else ","
    return f"{hrs:02d}:{mins:02d}:{secs:02d}{sep}{ms:03d}"


def build_subtitles_text(segments: list[dict[str, Any]], *, fmt: str = "srt") -> str:
    """Format timestamped segments into real SRT or WebVTT subtitles."""
    vtt = fmt.strip().lower() == "vtt"
    lines: list[str] = ["WEBVTT", ""] if vtt else []
    for idx, seg in enumerate(segments, start=1):
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", start + 2.0))
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        if not vtt:
            lines.append(str(idx))
        lines.append(f"{_format_ts(start, vtt=vtt)} --> {_format_ts(end, vtt=vtt)}")
        lines.append(text)
        lines.append("")
    return "\n".join(lines).strip() + "\n"
