"""Permission-gated screen observation & vision-capable AI analysis for Stage 8."""

from __future__ import annotations

import json
import threading
from typing import Any

from app.modules.computer_operator.adapters.base import ComputerPlatformAdapter
from app.modules.computer_operator.permissions import PermissionManager
from app.modules.computer_operator.types import (
    ActionType,
    ScreenElement,
    ScreenSnapshot,
    VisionModelUnavailableError,
)
from app.modules.core_brain.orchestrator import CoreAIBrain
from app.modules.core_brain.types import AIRequest, ChatTurn, CoreBrainError
from app.modules.model_router.classifier import classify_task


def _parse_elements_from_text(text: str) -> tuple[str, tuple[ScreenElement, ...]]:
    """Best-effort parser for structured JSON or plain-text vision summaries."""
    cleaned = (text or "").strip()
    if not cleaned:
        return "No visual details returned by the model.", ()
    try:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            parsed = json.loads(cleaned[start : end + 1])
            summary = str(parsed.get("summary") or "").strip() or cleaned[:400]
            elements: list[ScreenElement] = []
            for raw in parsed.get("elements") or []:
                if isinstance(raw, dict) and raw.get("label"):
                    elements.append(
                        ScreenElement(
                            role=str(raw.get("role") or "element")[:40],
                            label=str(raw.get("label") or "")[:160],
                            bounds=raw.get("bounds") if isinstance(raw.get("bounds"), dict) else None,
                            confidence=float(raw["confidence"]) if isinstance(raw.get("confidence"), (int, float)) else None,
                        )
                    )
            return summary, tuple(elements[:40])
    except (ValueError, TypeError):
        pass
    return cleaned[:600], ()


class ScreenUnderstandingService:
    """Manages permission-gated screen capture, task-scoped context, and vision-only model routing."""

    def __init__(
        self,
        *,
        adapter: ComputerPlatformAdapter,
        permissions: PermissionManager,
        brain: CoreAIBrain | None = None,
    ) -> None:
        self.adapter = adapter
        self.permissions = permissions
        self.brain = brain
        self._lock = threading.Lock()
        self._latest_snapshot: ScreenSnapshot | None = None

    def get_latest_snapshot(self) -> ScreenSnapshot | None:
        with self._lock:
            return self._latest_snapshot

    def clear_context(self) -> None:
        """Immediately purge in-memory screenshot bytes and context (on Stop/Emergency Stop/Disconnect)."""
        with self._lock:
            self._latest_snapshot = None

    def capture(self) -> ScreenSnapshot:
        """Capture the screen ONLY if Observe Screen permission is explicitly granted."""
        self.permissions.ensure_permission(ActionType.CAPTURE_SCREEN)
        snap = self.adapter.capture_screen()
        with self._lock:
            self._latest_snapshot = snap
        return snap

    def analyze(
        self,
        *,
        question: str = "Identify visible windows, buttons, menus, dialogs, and key interface elements.",
        snapshot: ScreenSnapshot | None = None,
        allow_paid_once: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> ScreenSnapshot:
        """Analyze a screenshot using a verified vision-capable model routed via Stage 6 Router."""
        self.permissions.ensure_permission(ActionType.ANALYZE_SCREEN)
        target_snap = snapshot or self.get_latest_snapshot() or self.capture()

        if self.brain is None:
            raise VisionModelUnavailableError(
                "No AI Brain is attached for screen understanding. Connect SAYRON backend first."
            )

        user_settings = self.brain.settings_svc.get_all_settings()
        provider_configs = self.brain.settings_svc.list_providers()
        classification = classify_task(
            question,
            has_attachments=True,
            attachment_kinds=["image"],
            attachment_names=["screen.png"],
        )

        # Explicitly filter to verified vision-capable models BEFORE routing.
        # Never assume every configured model supports vision; never auto-call paid APIs.
        try:
            plan = self.brain.router.plan_route(
                task=classification,
                provider_configs=provider_configs,
                user_settings=user_settings,
                allow_paid_once=allow_paid_once,
                probe_local=False,
                require_vision=True,
            )
        except CoreBrainError as exc:
            raise VisionModelUnavailableError(exc.message) from exc

        selected = plan.primary()
        provider = self.brain.registry.get(selected.provider_id)
        if provider is None or not bool(getattr(provider.capabilities, "supports_vision", False)):
            raise VisionModelUnavailableError(
                "No available vision-capable AI model is configured. Enable a vision-supported provider (such as Gemini) in Settings."
            )

        prompt = (
            "You are analyzing a user-authorized desktop screenshot metadata frame for SAYRON Computer Operator.\n"
            f"Active window: {target_snap.active_window or 'Unknown'}\n"
            f"Visible windows: {', '.join(target_snap.visible_windows) or 'None reported'}\n"
            f"Resolution: {target_snap.width}x{target_snap.height}\n"
            f"Screenshot byte size: {len(target_snap.image_bytes)} bytes ({target_snap.mime_type})\n\n"
            f"User question: {question}\n\n"
            'Respond in compact JSON with keys "summary" (string) and "elements" '
            '(array of objects with "role", "label"). Do not invent invisible credentials or secrets.'
        )

        req = AIRequest(
            messages=(ChatTurn(role="user", content=prompt),),
            system_instruction=(
                "Describe only verified interface elements and window context. "
                "Never report passwords, tokens, or authentication codes."
            ),
            model=selected.model_id,
            stream=False,
            thinking_level="low",
        )
        resp = provider.generate(req, cancel_event=cancel_event)
        summary, elements = _parse_elements_from_text(resp.text)

        enriched = ScreenSnapshot(
            snapshot_id=target_snap.snapshot_id,
            captured_at=target_snap.captured_at,
            width=target_snap.width,
            height=target_snap.height,
            mime_type=target_snap.mime_type,
            image_bytes=target_snap.image_bytes,
            active_window=target_snap.active_window,
            visible_windows=target_snap.visible_windows,
            elements=elements,
            analysis_summary=summary,
            analyzed_by=f"{resp.provider_id}/{resp.model}",
        )
        with self._lock:
            self._latest_snapshot = enriched
        return enriched
