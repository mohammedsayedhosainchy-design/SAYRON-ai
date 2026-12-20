"""Safe instruction-to-action planner converting user goals into allowlisted structured actions."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from app.modules.computer_operator.permissions import is_forbidden_security_bypass
from app.modules.computer_operator.types import (
    ActionType,
    PlannedAction,
    ValidationError,
)
from app.modules.core_brain.orchestrator import CoreAIBrain
from app.modules.core_brain.types import AIRequest, ChatTurn, CoreBrainError
from app.modules.model_router.classifier import classify_task

_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_VALID_ACTION_VALUES = {a.value for a in ActionType}


def validate_action_payload(raw_type: str, params: dict[str, Any] | None = None) -> tuple[ActionType, dict[str, Any]]:
    clean_type = (raw_type or "").strip().lower()
    if clean_type not in _VALID_ACTION_VALUES:
        raise ValidationError(
            f"Unsupported action type '{raw_type}'. Arbitrary OS commands are not allowed."
        )
    action_type = ActionType(clean_type)
    safe_params = dict(params or {})

    # Block any forbidden keys attempting shell execution.
    for forbidden in ("command", "shell", "cmd", "powershell", "bash", "script", "exec"):
        if forbidden in safe_params:
            raise ValidationError(
                f"Parameter '{forbidden}' is forbidden. SAYRON only runs allowlisted structured actions."
            )
    return action_type, safe_params


class ActionPlanner:
    """Translates natural language instructions into validated, allowlisted PlannedAction lists."""

    def __init__(self, brain: CoreAIBrain | None = None) -> None:
        self.brain = brain

    def plan_instruction(
        self,
        instruction: str,
        *,
        use_ai: bool = False,
        allow_paid_once: bool = False,
    ) -> list[PlannedAction]:
        clean = (instruction or "").strip()
        if not clean:
            raise ValidationError("Task instruction cannot be empty.")
        if is_forbidden_security_bypass(clean):
            raise ValidationError(
                "Refused: SAYRON cannot bypass CAPTCHA, MFA, passwords, firewalls, or access controls."
            )

        if use_ai and self.brain is not None:
            ai_steps = self._try_ai_plan(clean, allow_paid_once=allow_paid_once)
            if ai_steps:
                return ai_steps

        return self._deterministic_plan(clean)

    def _deterministic_plan(self, text: str) -> list[PlannedAction]:
        lower = text.lower()
        steps: list[PlannedAction] = []

        url_match = _URL_RE.search(text)
        if url_match and any(w in lower for w in ("open", "go to", "navigate", "visit", "browse", "chrome", "edge")):
            browser = "edge" if "edge" in lower else "chrome"
            steps.append(
                PlannedAction(
                    action_id=f"act-{uuid.uuid4().hex[:8]}",
                    action_type=ActionType.BROWSER_OPEN,
                    params={"browser": browser, "url": url_match.group(0)},
                    description=f"Open {browser.title()} at {url_match.group(0)}",
                    verify_after=True,
                )
            )
            return steps

        if "list" in lower and ("app" in lower or "program" in lower):
            return [
                PlannedAction(
                    action_id=f"act-{uuid.uuid4().hex[:8]}",
                    action_type=ActionType.LIST_APPS,
                    params={},
                    description="Discover installed applications",
                )
            ]

        if "list" in lower and "window" in lower:
            return [
                PlannedAction(
                    action_id=f"act-{uuid.uuid4().hex[:8]}",
                    action_type=ActionType.LIST_WINDOWS,
                    params={},
                    description="List running application windows",
                )
            ]

        if any(p in lower for p in ("capture screen", "take screenshot", "screenshot", "look at screen", "analyze screen")):
            steps.append(
                PlannedAction(
                    action_id=f"act-{uuid.uuid4().hex[:8]}",
                    action_type=ActionType.CAPTURE_SCREEN,
                    params={},
                    description="Capture current screen with permission",
                )
            )
            if any(p in lower for p in ("analyze", "understand", "describe", "look at", "identify")):
                steps.append(
                    PlannedAction(
                        action_id=f"act-{uuid.uuid4().hex[:8]}",
                        action_type=ActionType.ANALYZE_SCREEN,
                        params={"question": text},
                        description="Analyze captured screen with a vision-capable model",
                    )
                )
            return steps

        if lower.startswith("open ") or lower.startswith("launch "):
            target_name = re.sub(r"^(open|launch)\s+", "", text, flags=re.IGNORECASE).strip(" .")
            if target_name:
                return [
                    PlannedAction(
                        action_id=f"act-{uuid.uuid4().hex[:8]}",
                        action_type=ActionType.LAUNCH_APP,
                        params={"app_name": target_name},
                        description=f"Launch application '{target_name}'",
                        verify_after=True,
                    )
                ]

        raise ValidationError(
            "Could not build a safe structured action plan automatically. "
            "Provide explicit structured actions or enable AI planning with a configured free model."
        )

    def _try_ai_plan(self, instruction: str, *, allow_paid_once: bool) -> list[PlannedAction]:
        assert self.brain is not None
        user_settings = self.brain.settings_svc.get_all_settings()
        provider_configs = self.brain.settings_svc.list_providers()
        classification = classify_task(instruction, agent_mode=True)
        try:
            plan = self.brain.router.plan_route(
                task=classification,
                provider_configs=provider_configs,
                user_settings=user_settings,
                allow_paid_once=allow_paid_once,
                probe_local=False,
            )
        except CoreBrainError:
            return []

        selected = plan.primary()
        provider = self.brain.registry.get(selected.provider_id)
        if provider is None:
            return []

        allowed_list = ", ".join(sorted(_VALID_ACTION_VALUES))
        prompt = (
            "Convert the user's desktop instruction into a JSON array of safe structured actions.\n"
            f"Allowed action_type values ONLY: {allowed_list}\n"
            "Never emit shell commands, powershell, cmd, or security bypass actions.\n"
            'Each item must have: {"action_type": "...", "description": "...", "params": {...}, "verify_after": bool}.\n\n'
            f"Instruction: {instruction}"
        )
        req = AIRequest(
            messages=(ChatTurn(role="user", content=prompt),),
            system_instruction="Return ONLY valid JSON array of allowlisted desktop actions.",
            model=selected.model_id,
            stream=False,
            thinking_level="low",
        )
        try:
            resp = provider.generate(req)
            start = resp.text.find("[")
            end = resp.text.rfind("]")
            if start == -1 or end <= start:
                return []
            raw_steps = json.loads(resp.text[start : end + 1])
            if not isinstance(raw_steps, list):
                return []
            validated: list[PlannedAction] = []
            for item in raw_steps[:12]:
                if not isinstance(item, dict):
                    continue
                atype, sparams = validate_action_payload(
                    str(item.get("action_type") or ""),
                    item.get("params") if isinstance(item.get("params"), dict) else {},
                )
                validated.append(
                    PlannedAction(
                        action_id=f"act-{uuid.uuid4().hex[:8]}",
                        action_type=atype,
                        params=sparams,
                        description=str(item.get("description") or atype.value)[:200],
                        verify_after=bool(item.get("verify_after", False)),
                        expected_window_title=str(item.get("expected_window_title") or "")[:160],
                    )
                )
            return validated
        except Exception:
            return []
