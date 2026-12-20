"""FastAPI router for SQLite backup, integrity check, and safe recovery."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/api/v1/backups", tags=["backups"])


@router.get("")
async def list_backups(request: Request) -> dict[str, object]:
    backups = request.app.state.db.list_backups()
    return {"count": len(backups), "backups": backups}


@router.post("", status_code=201)
async def create_backup(request: Request) -> dict[str, object]:
    db = request.app.state.db
    backup = db.create_backup(reason="manual")
    db.log_activity(
        event_type="backup_created",
        entity_type="database",
        entity_id=backup["filename"],
        message=f"Created database backup '{backup['filename']}'.",
    )
    return {"backup": backup}


@router.post("/{filename}/restore")
async def restore_backup(request: Request, filename: str) -> dict[str, object]:
    db = request.app.state.db
    try:
        result = db.restore_backup(filename)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    db.log_activity(
        event_type="backup_restored",
        entity_type="database",
        entity_id=filename,
        severity="warning",
        message=f"Restored database from backup '{filename}'.",
    )
    request.app.state.settings_svc.seed_defaults()
    return {"ok": True, **result}
