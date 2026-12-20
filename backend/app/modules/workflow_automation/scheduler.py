"""Stage 13: Foreground-only schedule evaluator for workflow triggers.

Does NOT spawn persistent background daemons when SAYRON is stopped.
Callers invoke tick() while the desktop app / backend is active.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.modules.workflow_automation.trigger_manager import parse_iso_utc
from app.modules.workflow_automation.types import TriggerType, WorkflowTrigger

_TIME_TRIGGER_TYPES = frozenset(
    {
        TriggerType.ONE_TIME,
        TriggerType.SCHEDULED,
        TriggerType.RECURRING,
    }
)


class ForegroundScheduler:
    """Evaluates time-based workflow triggers strictly in the active foreground runtime."""

    def __init__(self) -> None:
        self.foreground_only = True
        self.last_tick_at: str | None = None

    def status(self) -> dict[str, Any]:
        return {
            "mode": "foreground_only",
            "background_daemon_active": False,
            "note": "Scheduled and recurring triggers execute only while SAYRON and the local backend are running.",
            "last_tick_at": self.last_tick_at,
        }

    def collect_due_triggers(
        self,
        triggers: list[WorkflowTrigger],
        *,
        now: datetime | None = None,
    ) -> list[WorkflowTrigger]:
        ts = now or datetime.now(timezone.utc)
        self.last_tick_at = ts.isoformat()
        due: list[WorkflowTrigger] = []
        for trg in triggers:
            if not trg.enabled or trg.trigger_type not in _TIME_TRIGGER_TYPES:
                continue
            next_dt = parse_iso_utc(trg.next_run_at)
            if next_dt is not None and next_dt <= ts:
                due.append(trg)
        return due
