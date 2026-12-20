"""Stage 12: Advanced Media Studio package."""

from app.modules.media_studio.engines import detect_media_capabilities
from app.modules.media_studio.providers import MediaProviderRegistry
from app.modules.media_studio.service import MediaStudioService
from app.modules.media_studio.types import (
    MediaAsset,
    MediaCapabilityStatus,
    MediaJob,
    MediaJobStatus,
    MediaNotFoundError,
    MediaOutput,
    MediaProviderInfo,
    MediaSecurityError,
    MediaStudioError,
    MediaType,
    MediaUnavailableError,
)

__all__ = [
    "MediaAsset",
    "MediaCapabilityStatus",
    "MediaJob",
    "MediaJobStatus",
    "MediaNotFoundError",
    "MediaOutput",
    "MediaProviderInfo",
    "MediaProviderRegistry",
    "MediaSecurityError",
    "MediaStudioError",
    "MediaStudioService",
    "MediaType",
    "MediaUnavailableError",
    "detect_media_capabilities",
]
