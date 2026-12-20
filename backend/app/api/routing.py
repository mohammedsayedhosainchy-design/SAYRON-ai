"""Stage 6 Intelligent Model Router inspection & dry-run endpoints (additive, non-breaking)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.modules.core_brain.types import CoreBrainError

router = APIRouter(prefix="/api/v1/routing", tags=["routing"])


class RoutingPreviewRequest(BaseModel):
    content: str = Field(default="", max_length=100_000)
    agent_mode: bool = False
    attachment_kinds: list[str] = Field(default_factory=list, max_length=32)
    attachment_names: list[str] = Field(default_factory=list, max_length=32)
    focus_category: Literal["coding", "research", "business", "writing", "general"] | None = None
    preferred_provider_id: str | None = Field(default=None, max_length=120)
    allow_paid_once: bool = False
    probe_local: bool = False


@router.get("/status")
async def get_routing_status(request: Request) -> dict[str, Any]:
    """Return routing policy and passive per-provider health snapshots (no network probes, no secrets)."""
    return request.app.state.brain.get_routing_status()


@router.post("/preview")
async def preview_routing(request: Request, body: RoutingPreviewRequest) -> Any:
    """Dry-run task classification and model selection without calling any AI provider."""
    brain = request.app.state.brain
    try:
        return brain.preview_routing(
            content=body.content,
            agent_mode=body.agent_mode,
            attachment_kinds=body.attachment_kinds,
            attachment_names=body.attachment_names,
            focus_category=body.focus_category,
            preferred_provider_id=body.preferred_provider_id,
            allow_paid_once=body.allow_paid_once,
            probe_local=body.probe_local,
        )
    except CoreBrainError as exc:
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
