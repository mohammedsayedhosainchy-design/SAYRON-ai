"""Stage 1 foundation REST endpoints for SAYRON."""

from __future__ import annotations

import platform
import sys
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Query, Request

from app.core.module_registry import list_modules

router = APIRouter(prefix="/api/v1", tags=["foundation"])


def _uptime_seconds(started_at: datetime) -> float:
    return round((datetime.now(timezone.utc) - started_at).total_seconds(), 2)


@router.get("/health")
async def get_health(request: Request) -> dict[str, Any]:
    """Return live backend and SQLite health status."""
    settings = request.app.state.settings
    db = request.app.state.db
    db_status = db.health_check()
    overall = "ok" if db_status["connected"] else "degraded"
    return {
        "status": overall,
        "service": settings.app_name,
        "version": settings.app_version,
        "stage": settings.stage,
        "environment": settings.env,
        "uptime_seconds": _uptime_seconds(request.app.state.started_at),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "database": db_status,
        "paid_apis_enabled": settings.allow_paid_apis,
    }


@router.get("/system")
async def get_system_info(request: Request) -> dict[str, Any]:
    """Return non-sensitive host runtime diagnostics."""
    settings = request.app.state.settings
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "architecture": platform.machine(),
        "python_version": sys.version.split()[0],
        "host": settings.host,
        "port": settings.port,
        "log_file": str(settings.log_file),
        "data_dir": str(settings.data_dir),
    }


@router.get("/modules")
async def get_modules() -> dict[str, Any]:
    """Return the exact Stage 1 status of all 18 planned SAYRON modules."""
    modules = list_modules()
    return {
        "count": len(modules),
        "modules": modules,
    }


@router.get("/events")
async def get_events(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    """Return recent persisted system lifecycle events from SQLite."""
    db = request.app.state.db
    events = db.get_recent_events(limit=limit)
    return {
        "count": len(events),
        "events": events,
    }
