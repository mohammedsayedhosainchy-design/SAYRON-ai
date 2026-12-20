"""FastAPI router for user settings, preferences, multi-model providers, credentials, and model registry."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.credentials import CredentialStorageUnavailableError
from app.db.migrations import utc_now_iso

router = APIRouter(prefix="/api/v1", tags=["settings"])


class UpdateSettingsRequest(BaseModel):
    settings: dict[str, dict[str, Any]]


class UpdatePreferencesRequest(BaseModel):
    preferences: dict[str, Any]


class UpdateProviderRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    enabled: bool | None = None
    base_url: str | None = Field(default=None, max_length=300)
    default_model: str | None = Field(default=None, max_length=160)
    models: list[str] | None = Field(default=None, max_length=50)
    timeout_seconds: float | None = Field(default=None, ge=5.0, le=300.0)
    note: str | None = Field(default=None, max_length=240)


class CreateCustomProviderRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    base_url: str = Field(min_length=1, max_length=300)
    default_model: str = Field(min_length=1, max_length=160)
    models: list[str] = Field(default_factory=list, max_length=50)
    tier: str = Field(default="optional-paid")
    timeout_seconds: float = Field(default=90.0, ge=5.0, le=300.0)
    note: str = Field(default="", max_length=240)


class SetCredentialRequest(BaseModel):
    api_key: str = Field(min_length=1, max_length=512)


@router.get("/settings")
async def get_settings(request: Request) -> dict[str, object]:
    return {"settings": request.app.state.settings_svc.get_all_settings()}


@router.put("/settings")
async def update_settings(request: Request, body: UpdateSettingsRequest) -> dict[str, object]:
    try:
        updated = request.app.state.settings_svc.update_settings(body.settings)
        if hasattr(request.app.state, "multi_model"):
            request.app.state.multi_model.sync_brain_registry()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"settings": updated}


@router.get("/preferences")
async def get_preferences(request: Request) -> dict[str, object]:
    return {"preferences": request.app.state.settings_svc.get_preferences()}


@router.put("/preferences")
async def update_preferences(
    request: Request,
    body: UpdatePreferencesRequest,
) -> dict[str, object]:
    try:
        updated = request.app.state.settings_svc.update_preferences(body.preferences)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"preferences": updated}


@router.get("/credentials/status")
async def get_credential_storage_status(request: Request) -> dict[str, object]:
    info = request.app.state.settings_svc.credentials.storage_info()
    return {"storage": info.to_dict()}


@router.get("/providers")
async def list_providers(request: Request) -> dict[str, object]:
    items = request.app.state.settings_svc.list_providers()
    storage = request.app.state.settings_svc.credentials.storage_info().to_dict()
    return {"count": len(items), "providers": items, "credential_storage": storage}


@router.post("/providers", status_code=201)
async def create_custom_provider(
    request: Request,
    body: CreateCustomProviderRequest,
) -> dict[str, object]:
    try:
        created = request.app.state.settings_svc.create_custom_provider(
            name=body.name,
            base_url=body.base_url,
            default_model=body.default_model,
            models=body.models,
            tier=body.tier,
            timeout_seconds=body.timeout_seconds,
            note=body.note,
        )
        if hasattr(request.app.state, "multi_model"):
            request.app.state.multi_model.sync_brain_registry()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"provider": created}


@router.patch("/providers/{provider_id}")
async def update_provider(
    request: Request,
    provider_id: str,
    body: UpdateProviderRequest,
) -> dict[str, object]:
    try:
        item = request.app.state.settings_svc.update_provider(
            provider_id=provider_id,
            name=body.name,
            enabled=body.enabled,
            base_url=body.base_url,
            default_model=body.default_model,
            models=body.models,
            timeout_seconds=body.timeout_seconds,
            note=body.note,
        )
        if item and hasattr(request.app.state, "multi_model"):
            request.app.state.multi_model.sync_brain_registry()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not item:
        raise HTTPException(status_code=404, detail="Provider not found.")
    return {"provider": item}


@router.delete("/providers/{provider_id}")
async def delete_custom_provider(request: Request, provider_id: str) -> dict[str, object]:
    try:
        deleted = request.app.state.settings_svc.delete_custom_provider(provider_id)
        if deleted and hasattr(request.app.state, "multi_model"):
            request.app.state.multi_model.sync_brain_registry()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Provider not found.")
    return {"ok": True, "deleted_id": provider_id}


@router.put("/providers/{provider_id}/credential")
async def set_provider_credential(
    request: Request,
    provider_id: str,
    body: SetCredentialRequest,
) -> dict[str, object]:
    svc = request.app.state.settings_svc
    provider = svc.get_provider(provider_id)
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found.")
    cred_ref = str(provider.get("credential_ref") or "").strip()
    if not cred_ref:
        raise HTTPException(
            status_code=400,
            detail="This provider runs locally and does not use an API key.",
        )

    try:
        masked = svc.credentials.set_secret(cred_ref, body.api_key)
    except CredentialStorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    updated = svc.refresh_provider_configured_flag(provider_id)
    # Reset last_status so a newly saved key is never assumed connected until tested.
    svc.record_provider_health(
        provider_id,
        status="untested",
        error_message="",
        checked_at=utc_now_iso(),
        connected=False,
    )
    if hasattr(request.app.state, "multi_model"):
        request.app.state.multi_model.sync_brain_registry()
    request.app.state.db.log_activity(
        event_type="credential_updated",
        entity_type="provider",
        entity_id=provider_id,
        severity="info",
        message=f"Updated API key in secure credential storage for '{provider_id}' ({masked}).",
    )
    return {
        "ok": True,
        "provider": svc.get_provider(provider_id) or updated,
        "masked_key": masked,
    }


@router.delete("/providers/{provider_id}/credential")
async def delete_provider_credential(request: Request, provider_id: str) -> dict[str, object]:
    svc = request.app.state.settings_svc
    provider = svc.get_provider(provider_id)
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found.")
    cred_ref = str(provider.get("credential_ref") or "").strip()
    if not cred_ref:
        raise HTTPException(status_code=400, detail="This provider does not use an API key.")

    try:
        removed = svc.credentials.delete_secret(cred_ref)
    except CredentialStorageUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    svc.refresh_provider_configured_flag(provider_id)
    svc.record_provider_health(
        provider_id,
        status="not_configured" if not svc.credentials.is_configured(cred_ref) else "untested",
        error_message="",
        checked_at=utc_now_iso(),
        connected=False,
    )
    if hasattr(request.app.state, "multi_model"):
        request.app.state.multi_model.sync_brain_registry()
    request.app.state.db.log_activity(
        event_type="credential_removed",
        entity_type="provider",
        entity_id=provider_id,
        severity="info",
        message=f"Removed API key from secure credential storage for '{provider_id}'.",
    )
    return {"ok": True, "removed": removed, "provider": svc.get_provider(provider_id)}


@router.post("/providers/{provider_id}/test")
async def test_provider_endpoint(request: Request, provider_id: str) -> dict[str, object]:
    try:
        result = await asyncio.to_thread(request.app.state.multi_model.test_provider, provider_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "result": result.to_dict(),
        "provider": request.app.state.settings_svc.get_provider(provider_id),
    }


@router.get("/models")
async def list_models(request: Request) -> dict[str, object]:
    models = request.app.state.multi_model.list_models()
    return {"count": len(models), "models": models}
