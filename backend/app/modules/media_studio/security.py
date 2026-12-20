"""Stage 12: Security, path confinement, format validation, and privacy controls for Media Studio."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from app.modules.media_studio.types import MediaSecurityError, MediaType

IMAGE_EXTENSIONS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tiff"})
AUDIO_EXTENSIONS: frozenset[str] = frozenset({".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus"})
VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mkv", ".mov", ".webm", ".avi", ".wmv", ".m4v"})

ALLOWED_MEDIA_EXTENSIONS: frozenset[str] = IMAGE_EXTENSIONS | AUDIO_EXTENSIONS | VIDEO_EXTENSIONS

BLOCKED_EXECUTABLE_EXTENSIONS: frozenset[str] = frozenset(
    {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".dll", ".scr", ".sh", ".py", ".php"}
)

_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._\-\u0980-\u09FF]+")
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\bsk-[0-9A-Za-z_\-]{16,}\b"),
    re.compile(r"\bgsk_[0-9A-Za-z_\-]{16,}\b"),
    re.compile(r"(?i)\b(?:api[_-]?key|password|secret|bearer)\s*[:=]\s*[^\s,;\"']+"),
)

_DEFAULT_MAX_MEDIA_BYTES = 150 * 1024 * 1024  # 150 MB


def get_extension(filename: str) -> str:
    return Path(filename or "").suffix.lower()


def detect_media_type(filename: str, mime_type: str = "") -> MediaType:
    ext = get_extension(filename)
    if ext in IMAGE_EXTENSIONS:
        return MediaType.IMAGE
    if ext in AUDIO_EXTENSIONS:
        return MediaType.AUDIO
    if ext in VIDEO_EXTENSIONS:
        return MediaType.VIDEO
    mime = (mime_type or "").lower()
    if mime.startswith("image/"):
        return MediaType.IMAGE
    if mime.startswith("audio/"):
        return MediaType.AUDIO
    if mime.startswith("video/"):
        return MediaType.VIDEO
    return MediaType.UNKNOWN


def sanitize_filename(filename: str, fallback: str = "media.bin") -> str:
    raw = os.path.basename((filename or "").replace("\\", "/")).strip()
    if not raw or raw in {".", ".."}:
        return fallback
    cleaned = _SAFE_NAME_RE.sub("_", raw).strip("._")
    if not cleaned:
        return fallback
    if len(cleaned) > 120:
        stem, ext = os.path.splitext(cleaned)
        cleaned = f"{stem[:100]}{ext[:18]}"
    return cleaned


def resolve_confined_path(base_dir: Path, relative_or_name: str) -> Path:
    """Resolve a path strictly inside base_dir preventing traversal and symlink escapes."""
    base_real = os.path.realpath(str(base_dir))
    candidate = os.path.realpath(os.path.join(base_real, relative_or_name))
    if candidate != base_real and not candidate.startswith(base_real + os.sep):
        raise MediaSecurityError(
            "Access denied: resolved media path escapes managed workspace.",
            code="path_traversal_blocked",
        )
    return Path(candidate)


def validate_media_upload(
    filename: str,
    size_bytes: int,
    max_bytes: int = _DEFAULT_MAX_MEDIA_BYTES,
) -> MediaType:
    if size_bytes <= 0:
        raise MediaSecurityError("Empty media file rejected.", code="empty_media")
    if size_bytes > max_bytes:
        raise MediaSecurityError(
            f"Media file exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).",
            code="media_too_large",
        )
    ext = get_extension(filename)
    if ext in BLOCKED_EXECUTABLE_EXTENSIONS:
        raise MediaSecurityError(
            f"Executable/script extension '{ext}' is blocked for safety.",
            code="blocked_extension",
        )
    if ext not in ALLOWED_MEDIA_EXTENSIONS:
        raise MediaSecurityError(
            f"Unsupported media format '{ext or '(none)'}'.",
            code="unsupported_media_format",
        )
    return detect_media_type(filename)


def redact_metadata_secrets(value: Any) -> Any:
    """Recursively redact secret-like tokens from untrusted media container tags/metadata."""
    if isinstance(value, str):
        out = value
        for pat in _SECRET_PATTERNS:
            out = pat.sub("[REDACTED]", out)
        return out[:2000]
    if isinstance(value, dict):
        return {str(k)[:80]: redact_metadata_secrets(v) for k, v in list(value.items())[:80]}
    if isinstance(value, list):
        return [redact_metadata_secrets(v) for v in value[:50]]
    return value


def guess_mime_type(ext: str, media_type: MediaType) -> str:
    ext_l = ext.lower()
    mapping = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".gif": "image/gif",
        ".tiff": "image/tiff",
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
        ".ogg": "audio/ogg",
        ".flac": "audio/flac",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
        ".opus": "audio/opus",
        ".mp4": "video/mp4",
        ".mkv": "video/x-matroska",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
        ".avi": "video/x-msvideo",
        ".srt": "text/plain",
        ".vtt": "text/vtt",
    }
    if ext_l in mapping:
        return mapping[ext_l]
    if media_type == MediaType.IMAGE:
        return "application/octet-stream"
    if media_type == MediaType.AUDIO:
        return "audio/octet-stream"
    if media_type == MediaType.VIDEO:
        return "video/octet-stream"
    return "application/octet-stream"


def validate_safe_ffmpeg_format(fmt: str, allowed: frozenset[str]) -> str:
    clean = (fmt or "").strip().lower().lstrip(".")
    if not clean or not re.fullmatch(r"[a-z0-9]{2,5}", clean):
        raise MediaSecurityError(f"Invalid output format '{fmt}'.", code="invalid_format")
    ext = f".{clean}"
    if ext not in allowed:
        raise MediaSecurityError(f"Output format '.{clean}' is not allowed for this operation.", code="unsupported_format")
    return clean
