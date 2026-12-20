"""Stage 13: Trigger Manager for manual, scheduled, recurring, file, event, webhook, and chained triggers.

NOTE: All automated triggers are honestly reported as foreground-only — they execute
only while SAYRON and the local FastAPI backend are running.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.modules.workflow_automation.safety import ensure_safe_workflow_text, sanitize_params
from app.modules.workflow_automation.types import (
    TriggerType,
    WorkflowTrigger,
    WorkflowValidationError,
    utc_now_iso,
)


def parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def compute_next_run_at(trigger_type: TriggerType, config: dict[str, Any], *, now: datetime | None = None) -> str | None:
    base = now or datetime.now(timezone.utc)
    if trigger_type == TriggerType.ONE_TIME:
        run_at = config.get("run_at")
        parsed = parse_iso_utc(str(run_at)) if run_at else None
        if parsed is not None:
            return parsed.isoformat()
        return (base + timedelta(minutes=5)).isoformat()

    if trigger_type == TriggerType.SCHEDULED:
        run_at = config.get("run_at")
        parsed = parse_iso_utc(str(run_at)) if run_at else None
        if parsed is not None:
            return parsed.isoformat()
        # Optional daily HH:MM format
        time_str = str(config.get("time_of_day") or "").strip()
        if ":" in time_str:
            parts = time_str.split(":", 1)
            try:
                hh, mm = max(0, min(23, int(parts[0]))), max(0, min(59, int(parts[1])))
                candidate = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if candidate <= base:
                    candidate += timedelta(days=1)
                return candidate.isoformat()
            except ValueError:
                pass
        return (base + timedelta(hours=1)).isoformat()

    if trigger_type == TriggerType.RECURRING:
        interval_minutes = config.get("interval_minutes")
        if interval_minutes is not None:
            try:
                mins = max(1, min(10080, int(interval_minutes)))
                return (base + timedelta(minutes=mins)).isoformat()
            except (TypeError, ValueError):
                pass
        schedule = str(config.get("schedule") or "hourly").strip().lower()
        if schedule in {"daily", "every day"}:
            return (base + timedelta(days=1)).isoformat()
        if schedule in {"weekly", "every week"}:
            return (base + timedelta(days=7)).isoformat()
        if schedule.startswith("every ") and schedule.endswith("m"):
            try:
                mins = max(1, min(10080, int(schedule[6:-1].strip())))
                return (base + timedelta(minutes=mins)).isoformat()
            except ValueError:
                pass
        if schedule.startswith("every ") and schedule.endswith("h"):
            try:
                hrs = max(1, min(168, int(schedule[6:-1].strip())))
                return (base + timedelta(hours=hrs)).isoformat()
            except ValueError:
                pass
        return (base + timedelta(hours=1)).isoformat()

    return None


class TriggerManager:
    """Validates, creates, and matches Stage 13 workflow triggers."""

    def build_trigger(
        self,
        *,
        workflow_id: str,
        trigger_type: str | TriggerType,
        config: dict[str, Any] | None = None,
        enabled: bool = True,
        privacy_session: bool = False,
    ) -> WorkflowTrigger:
        try:
            tt = trigger_type if isinstance(trigger_type, TriggerType) else TriggerType(str(trigger_type).strip().lower())
        except ValueError as exc:
            valid = ", ".join(t.value for t in TriggerType)
            raise WorkflowValidationError(f"Unsupported trigger_type '{trigger_type}'. Valid: {valid}.") from exc

        clean_config = sanitize_params(config or {})
        ensure_safe_workflow_text(str(clean_config))

        if tt == TriggerType.WORKFLOW_COMPLETE and not clean_config.get("source_workflow_id"):
            raise WorkflowValidationError("workflow_complete trigger requires 'source_workflow_id'.")
        if tt == TriggerType.MODULE_EVENT and not clean_config.get("event_name"):
            raise WorkflowValidationError("module_event trigger requires 'event_name'.")

        next_run_at = compute_next_run_at(tt, clean_config) if enabled else None
        return WorkflowTrigger(
            trigger_id=f"trg-{uuid.uuid4().hex[:12]}",
            workflow_id=workflow_id,
            trigger_type=tt,
            enabled=bool(enabled),
            config=clean_config,
            next_run_at=next_run_at,
            privacy_session=bool(privacy_session),
            created_at=utc_now_iso(),
        )

    def matches_event(
        self,
        trigger: WorkflowTrigger,
        *,
        trigger_type: TriggerType,
        payload: dict[str, Any],
    ) -> bool:
        if not trigger.enabled or trigger.trigger_type != trigger_type:
            return False
        cfg = trigger.config or {}
        if trigger_type == TriggerType.WORKFLOW_COMPLETE:
            target = str(cfg.get("source_workflow_id") or "")
            return bool(target) and target == str(payload.get("workflow_id") or "")
        if trigger_type == TriggerType.MODULE_EVENT:
            target = str(cfg.get("event_name") or "").strip().lower()
            actual = str(payload.get("event_name") or "").strip().lower()
            return bool(target) and target == actual
        if trigger_type == TriggerType.FILE_CHANGE:
            ext_filter = str(cfg.get("extension") or "").strip().lower().lstrip(".")
            filename = str(payload.get("filename") or payload.get("path") or "").strip().lower()
            if ext_filter and not filename.endswith(f".{ext_filter}"):
                return False
            folder_hint = str(cfg.get("folder") or "").strip().lower()
            if folder_hint and folder_hint not in filename:
                return False
            return True
        if trigger_type == TriggerType.WEBHOOK:
            return True
        return False

    def mark_fired(self, trigger: WorkflowTrigger, *, now: datetime | None = None) -> WorkflowTrigger:
        ts = now or datetime.now(timezone.utc)
        trigger.last_fired_at = ts.isoformat()
        if trigger.trigger_type == TriggerType.ONE_TIME:
            trigger.enabled = False
            trigger.next_run_at = None
        elif trigger.trigger_type in {TriggerType.SCHEDULED, TriggerType.RECURRING}:
            trigger.next_run_at = compute_next_run_at(trigger.trigger_type, trigger.config, now=ts)
        return trigger
