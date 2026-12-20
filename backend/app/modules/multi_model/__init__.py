"""Module 2: Multi-Model AI Integration (Stage 5 active)."""

from app.modules.multi_model.catalog import ModelEntry, build_model_registry
from app.modules.multi_model.health import (
    DEFAULT_BASE_URLS,
    ProviderHealthResult,
    test_provider_connection,
    validate_base_url,
)
from app.modules.multi_model.manager import MultiModelManager

__all__ = [
    "DEFAULT_BASE_URLS",
    "ModelEntry",
    "MultiModelManager",
    "ProviderHealthResult",
    "build_model_registry",
    "test_provider_connection",
    "validate_base_url",
]
