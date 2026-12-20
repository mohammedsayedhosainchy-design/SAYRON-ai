"""Stage 9: Agent Planning Engine (goal understanding, decomposition, dependencies, risk, replanning)."""

from __future__ import annotations

import json
import re
import uuid
from collections import deque
from typing import Any

from app.modules.autonomous_agent.safety import (
    classify_step_risk,
    ensure_not_forbidden,
    is_step_safe_for_parallel,
    sanitize_params,
    scrub_text,
)
from app.modules.autonomous_agent.types import (
    AgentDependencyError,
    AgentStep,
    AgentStepStatus,
    AgentValidationError,
    ComplexityLevel,
    ExecutionPlan,
    RiskLevel,
    StepCapability,
    TaskPriority,
    utc_now_iso,
)

_MAX_STEPS_PER_PLAN = 16


def _infer_priority(goal: str, explicit_priority: str | None = None) -> TaskPriority:
    if explicit_priority:
        try:
            return TaskPriority(explicit_priority.strip().lower())
        except ValueError:
            pass
    lower = goal.lower()
    if any(w in lower for w in ("urgent", "critical", "asap", "emergency", "immediately", "জরুরি")):
        return TaskPriority.CRITICAL
    if any(w in lower for w in ("important", "priority", "deadline", "client", "production")):
        return TaskPriority.HIGH
    if any(w in lower for w in ("optional", "later", "whenever", "low priority")):
        return TaskPriority.LOW
    return TaskPriority.NORMAL


def _infer_complexity(step_count: int, goal: str) -> ComplexityLevel:
    if step_count >= 6 or len(goal) > 220:
        return ComplexityLevel.COMPLEX
    if step_count >= 3 or len(goal) > 80:
        return ComplexityLevel.MODERATE
    return ComplexityLevel.SIMPLE


def _normalize_capability(raw: str | StepCapability) -> StepCapability:
    if isinstance(raw, StepCapability):
        return raw
    value = str(raw or "reasoning").strip().lower()
    try:
        return StepCapability(value)
    except ValueError:
        aliases = {
            "brain": StepCapability.REASONING,
            "llm": StepCapability.REASONING,
            "ai": StepCapability.REASONING,
            "computer": StepCapability.COMPUTER_OPERATOR,
            "desktop": StepCapability.COMPUTER_OPERATOR,
            "voice": StepCapability.VOICE_ASSISTANT,
            "verify": StepCapability.VERIFICATION,
            "external": StepCapability.EXTERNAL_ACTION,
            "system": StepCapability.SYSTEM_CHANGE,
            "shell": StepCapability.SHELL_COMMAND,
            "browser": StepCapability.BROWSER,
            "web": StepCapability.BROWSER,
            "file": StepCapability.FILE_INTELLIGENCE,
            "files": StepCapability.FILE_INTELLIGENCE,
            "document": StepCapability.FILE_INTELLIGENCE,
            "documents": StepCapability.FILE_INTELLIGENCE,
            "media": StepCapability.MEDIA_STUDIO,
            "image": StepCapability.MEDIA_STUDIO,
            "audio": StepCapability.MEDIA_STUDIO,
            "video": StepCapability.MEDIA_STUDIO,
        }
        return aliases.get(value, StepCapability.REASONING)


def validate_and_order_steps(steps: list[AgentStep]) -> list[AgentStep]:
    """Validate step IDs, dependencies, and return topologically ordered execution sequence.

    Raises AgentDependencyError on unknown dependencies or cycles.
    """
    if not steps:
        raise AgentValidationError("Execution plan must contain at least one step.")
    if len(steps) > _MAX_STEPS_PER_PLAN:
        raise AgentValidationError(f"Execution plan cannot exceed {_MAX_STEPS_PER_PLAN} steps.")

    by_id: dict[str, AgentStep] = {}
    for step in steps:
        if not step.step_id or not step.step_id.strip():
            raise AgentValidationError("Every plan step requires a non-empty step_id.")
        if step.step_id in by_id:
            raise AgentValidationError(f"Duplicate step_id in plan: '{step.step_id}'.")
        by_id[step.step_id] = step

    in_degree: dict[str, int] = {s.step_id: 0 for s in steps}
    dependents: dict[str, list[str]] = {s.step_id: [] for s in steps}

    for step in steps:
        seen_deps: set[str] = set()
        for dep in step.depends_on:
            if dep == step.step_id:
                raise AgentDependencyError(f"Step '{step.step_id}' cannot depend on itself.")
            if dep not in by_id:
                raise AgentDependencyError(f"Step '{step.step_id}' depends on unknown step '{dep}'.")
            if dep in seen_deps:
                continue
            seen_deps.add(dep)
            in_degree[step.step_id] += 1
            dependents[dep].append(step.step_id)

    queue: deque[str] = deque([s.step_id for s in steps if in_degree[s.step_id] == 0])
    ordered: list[AgentStep] = []
    while queue:
        sid = queue.popleft()
        ordered.append(by_id[sid])
        for nxt in dependents[sid]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if len(ordered) != len(steps):
        raise AgentDependencyError("Execution plan contains a cyclic dependency between steps.")

    for idx, step in enumerate(ordered, start=1):
        step.order_index = idx
        step.refresh_fingerprint()
    return ordered


def group_execution_waves(steps: list[AgentStep]) -> list[list[AgentStep]]:
    """Group topologically ordered steps into dependency waves for safe parallel execution."""
    ordered = validate_and_order_steps(steps)
    completed: set[str] = set()
    remaining = list(ordered)
    waves: list[list[AgentStep]] = []

    while remaining:
        ready = [s for s in remaining if all(dep in completed for dep in s.depends_on)]
        if not ready:
            raise AgentDependencyError("Could not resolve execution wave due to invalid dependencies.")
        waves.append(ready)
        for s in ready:
            completed.add(s.step_id)
            remaining.remove(s)
    return waves


def _build_step(
    *,
    step_id: str,
    order_index: int,
    title: str,
    description: str,
    capability: StepCapability | str,
    action_type: str,
    params: dict[str, Any] | None = None,
    depends_on: list[str] | None = None,
    verification_rule: str = "",
    max_retries: int = 1,
) -> AgentStep:
    cap = _normalize_capability(capability)
    safe_params = sanitize_params(params)
    risk, requires_approval, reason = classify_step_risk(
        capability=cap,
        action_type=action_type,
        title=title,
        description=description,
        params=safe_params,
    )
    safe_parallel = is_step_safe_for_parallel(
        capability=cap,
        action_type=action_type,
        risk_level=risk,
        requires_approval=requires_approval,
    )
    step = AgentStep(
        step_id=step_id,
        order_index=order_index,
        title=scrub_text(title, max_len=140),
        description=scrub_text(description, max_len=500),
        capability=cap,
        action_type=(action_type or "reason").strip().lower(),
        params=safe_params,
        depends_on=list(depends_on or []),
        risk_level=risk,
        requires_approval=requires_approval,
        approval_reason=reason,
        safe_parallel=safe_parallel,
        verification_rule=scrub_text(verification_rule or "Confirm step output is non-empty and matches the goal.", max_len=240),
        max_retries=max(0, min(int(max_retries), 3)),
    )
    step.refresh_fingerprint()
    return step


class AgentPlanningEngine:
    """Decomposes user goals into validated, dependency-ordered, risk-classified execution plans."""

    def __init__(self, *, brain: Any = None) -> None:
        self.brain = brain

    def _try_brain_decomposition(
        self,
        goal: str,
        *,
        memory_context: str,
        allow_paid_once: bool,
    ) -> tuple[str, list[dict[str, Any]]] | None:
        """Ask CoreAIBrain (via Stage 6 Model Router) for a structured JSON plan when configured."""
        if self.brain is None:
            return None
        try:
            status = self.brain.get_status(probe_local=False)
            if not status.get("ready"):
                return None
        except Exception:
            return None

        system_prompt = (
            "You are SAYRON Stage 9 Planning Engine. Return ONLY a strict JSON object with keys: "
            "'goal_interpretation' (string) and 'steps' (array of 2-8 step objects). "
            "Each step object must have: step_id (e.g. 'step-1'), title, description, "
            "capability (one of: reasoning, memory, computer_operator, voice_assistant, verification, external_action, system_change), "
            "action_type (e.g. memory_search, analyze_goal, draft_solution, list_apps, list_windows, file_search, file_read, file_delete, send_email, verify_output), "
            "params (object), depends_on (array of step_ids), verification_rule (string). "
            "NEVER suggest bypassing CAPTCHA, MFA, auth, or executing destructive shell commands."
        )
        user_prompt = f"Goal: {goal}"
        if memory_context:
            user_prompt += f"\n\nRelevant Scoped Context:\n{memory_context[:1500]}"

        try:
            if not hasattr(self.brain, "router"):
                return None
            from app.modules.core_brain.types import AIRequest
            from app.modules.model_router.classifier import classify_task

            user_settings = self.brain.settings_svc.get_all_settings()
            provider_configs = self.brain.settings_svc.list_providers()
            task_cls = classify_task(user_prompt)
            routing_plan = self.brain.router.plan_route(
                task=task_cls,
                provider_configs=provider_configs,
                user_settings=user_settings,
                allow_paid_once=allow_paid_once,
            )
            primary = routing_plan.primary()
            provider = self.brain.registry.get(primary.provider_id)
            if provider is None:
                return None
            req = AIRequest(
                messages=[{"role": "user", "content": user_prompt}],
                system_instruction=system_prompt,
                model=primary.model_id,
                temperature=0.2,
                max_tokens=1200,
            )
            resp = provider.generate(req)
            text = (resp.content or "").strip()
            # Extract JSON block cleanly.
            match = re.search(r"\{[\s\S]*\}", text)
            if not match:
                return None
            parsed = json.loads(match.group(0))
            steps = parsed.get("steps")
            if isinstance(steps, list) and len(steps) >= 1:
                interp = str(parsed.get("goal_interpretation") or f"Execute goal: {goal}")
                return interp, steps[:_MAX_STEPS_PER_PLAN]
        except Exception:
            return None
        return None

    def _deterministic_steps(
        self,
        goal: str,
        *,
        privacy_session: bool,
        notify_voice: bool,
    ) -> tuple[str, list[AgentStep]]:
        """Deterministic goal understanding & task decomposition using explicit capability rules."""
        lower = goal.lower()
        steps: list[AgentStep] = []

        # Step 1: Gather scoped context from Stage 7 Memory (only if not Privacy Session).
        if not privacy_session:
            steps.append(
                _build_step(
                    step_id="step-context",
                    order_index=1,
                    title="Retrieve relevant context",
                    description="Query Stage 7 memory for project context, approved preferences, and related past task outcomes.",
                    capability=StepCapability.MEMORY,
                    action_type="memory_search",
                    params={"query": goal[:160]},
                    depends_on=[],
                    verification_rule="Confirm memory retrieval returned cleanly without secret leakage.",
                    max_retries=1,
                )
            )

        # Step 2: Safe goal analysis step (can run in parallel with memory_search!).
        steps.append(
            _build_step(
                step_id="step-analyze",
                order_index=len(steps) + 1,
                title="Analyze goal and constraints",
                description=f"Break down the objective, prerequisites, and verification criteria for: {scrub_text(goal, max_len=240)}",
                capability=StepCapability.REASONING,
                action_type="analyze_goal",
                params={"goal": scrub_text(goal, max_len=400)},
                depends_on=[],
                verification_rule="Confirm structured goal analysis and constraints are produced.",
                max_retries=2,
            )
        )

        last_deps = [s.step_id for s in steps]

        # Detect specific sensitive / external / desktop intents accurately.
        if re.search(r"\b(delete|remove|wipe|erase)\b.*\b(file|folder|doc|document|note|report)\b", lower):
            steps.append(
                _build_step(
                    step_id="step-file-delete",
                    order_index=len(steps) + 1,
                    title="Delete requested file or folder",
                    description=f"Perform deletion requested by goal: {scrub_text(goal, max_len=220)}",
                    capability=StepCapability.COMPUTER_OPERATOR,
                    action_type="file_delete",
                    params={"path": ""},
                    depends_on=last_deps,
                    verification_rule="Verify target path no longer exists after user-approved deletion.",
                    max_retries=0,
                )
            )
            last_deps = ["step-file-delete"]
        elif re.search(r"\b(overwrite|replace)\b.*\b(file|document|config)\b", lower):
            steps.append(
                _build_step(
                    step_id="step-file-overwrite",
                    order_index=len(steps) + 1,
                    title="Overwrite target file",
                    description=f"Replace file contents requested by goal: {scrub_text(goal, max_len=220)}",
                    capability=StepCapability.COMPUTER_OPERATOR,
                    action_type="file_overwrite",
                    params={"overwrite": True},
                    depends_on=last_deps,
                    verification_rule="Verify updated file exists and matches expected content.",
                    max_retries=0,
                )
            )
            last_deps = ["step-file-overwrite"]
        elif re.search(r"\b(email|mail|message|sms|whatsapp|slack|dm)\b", lower) and re.search(r"\b(send|reply|forward|post)\b", lower):
            steps.append(
                _build_step(
                    step_id="step-draft-message",
                    order_index=len(steps) + 1,
                    title="Draft outbound message",
                    description="Prepare the message content for review before any external action.",
                    capability=StepCapability.REASONING,
                    action_type="draft_solution",
                    params={"goal": scrub_text(goal, max_len=400)},
                    depends_on=last_deps,
                    verification_rule="Confirm draft message is non-empty and free of secrets.",
                    max_retries=1,
                )
            )
            steps.append(
                _build_step(
                    step_id="step-send-external",
                    order_index=len(steps) + 1,
                    title="Send message or email",
                    description=f"Send external communication requested by goal: {scrub_text(goal, max_len=220)}",
                    capability=StepCapability.EXTERNAL_ACTION,
                    action_type="send_message",
                    params={"requires_external_confirmation": True},
                    depends_on=["step-draft-message"],
                    verification_rule="Confirm explicit approval and delivery confirmation from target tool.",
                    max_retries=0,
                )
            )
            last_deps = ["step-send-external"]
        elif re.search(r"\b(pay|payment|purchase|buy|checkout|transfer)\b", lower):
            steps.append(
                _build_step(
                    step_id="step-payment",
                    order_index=len(steps) + 1,
                    title="Execute approved financial action",
                    description=f"Payment/purchase action requested by goal: {scrub_text(goal, max_len=220)}",
                    capability=StepCapability.EXTERNAL_ACTION,
                    action_type="make_payment",
                    params={"requires_financial_confirmation": True},
                    depends_on=last_deps,
                    verification_rule="Require explicit approval and external payment confirmation receipt.",
                    max_retries=0,
                )
            )
            last_deps = ["step-payment"]
        elif re.search(r"\b(install|uninstall)\b", lower):
            action = "uninstall_software" if "uninstall" in lower else "install_software"
            steps.append(
                _build_step(
                    step_id="step-software",
                    order_index=len(steps) + 1,
                    title="Install or uninstall software",
                    description=f"Software management requested by goal: {scrub_text(goal, max_len=220)}",
                    capability=StepCapability.SYSTEM_CHANGE,
                    action_type=action,
                    params={},
                    depends_on=last_deps,
                    verification_rule="Confirm explicit user approval and verify software state after change.",
                    max_retries=0,
                )
            )
            last_deps = ["step-software"]
        elif re.search(r"\b(system\s+settings?|registry|firewall|windows\s+settings?)\b", lower):
            steps.append(
                _build_step(
                    step_id="step-system-settings",
                    order_index=len(steps) + 1,
                    title="Modify system settings",
                    description=f"System configuration requested by goal: {scrub_text(goal, max_len=220)}",
                    capability=StepCapability.SYSTEM_CHANGE,
                    action_type="change_system_settings",
                    params={},
                    depends_on=last_deps,
                    verification_rule="Confirm explicit approval and read back modified setting value.",
                    max_retries=0,
                )
            )
            last_deps = ["step-system-settings"]
        elif re.search(r"\b(publish|submit\s+form|submit\s+order|deploy)\b", lower):
            steps.append(
                _build_step(
                    step_id="step-publish",
                    order_index=len(steps) + 1,
                    title="Publish or submit content",
                    description=f"External publish/submission requested by goal: {scrub_text(goal, max_len=220)}",
                    capability=StepCapability.EXTERNAL_ACTION,
                    action_type="publish_content",
                    params={},
                    depends_on=last_deps,
                    verification_rule="Confirm explicit user approval and external confirmation status.",
                    max_retries=0,
                )
            )
            last_deps = ["step-publish"]
        elif re.search(r"\b(list|find|search|check|open|launch|inspect)\b.*\b(app|apps|window|windows|file|files|folder|screen)\b", lower):
            if "app" in lower:
                op_action, op_title = "list_apps", "Inspect installed applications"
            elif "window" in lower:
                op_action, op_title = "list_windows", "Inspect open desktop windows"
            elif "screen" in lower:
                op_action, op_title = "capture_screen", "Capture current screen"
            else:
                op_action, op_title = "file_search", "Search authorized local folders"
            steps.append(
                _build_step(
                    step_id="step-computer-op",
                    order_index=len(steps) + 1,
                    title=op_title,
                    description="Delegate read-only desktop inspection to Stage 8 Computer Operator Engine.",
                    capability=StepCapability.COMPUTER_OPERATOR,
                    action_type=op_action,
                    params={"query": ""} if op_action == "file_search" else {},
                    depends_on=last_deps,
                    verification_rule="Verify Computer Operator returned structured result with active permissions.",
                    max_retries=1,
                )
            )
            last_deps = ["step-computer-op"]
        elif re.search(r"\b(browser|website|webpage|web|url|https?://|scrape|extract\s+page|read\s+page|search\s+web|fill\s+form\s+on)\b", lower):
            url_match = re.search(r"https?://[^\s'\"]+", goal)
            target_url = url_match.group(0) if url_match else "https://example.com"
            steps.append(
                _build_step(
                    step_id="step-browser-navigate",
                    order_index=len(steps) + 1,
                    title="Navigate to target webpage",
                    description=f"Open browser and navigate to {target_url}.",
                    capability=StepCapability.BROWSER,
                    action_type="browser_navigate",
                    params={"url": target_url},
                    depends_on=last_deps,
                    verification_rule="Confirm browser successfully navigated and loaded target page.",
                    max_retries=1,
                )
            )
            steps.append(
                _build_step(
                    step_id="step-browser-extract",
                    order_index=len(steps) + 1,
                    title="Extract webpage content",
                    description="Extract text and headings from webpage with prompt-injection defense.",
                    capability=StepCapability.BROWSER,
                    action_type="browser_extract",
                    params={},
                    depends_on=["step-browser-navigate"],
                    verification_rule="Verify sanitized webpage content extracted without security exceptions.",
                    max_retries=1,
                )
            )
            last_deps = ["step-browser-extract"]
        elif re.search(r"\b(pdf|docx|xlsx|pptx|csv|spreadsheet|slide|summarize\s+document|compare\s+documents|read\s+document|extract\s+text)\b", lower):
            steps.append(
                _build_step(
                    step_id="step-file-intel",
                    order_index=len(steps) + 1,
                    title="Analyze document with File Intelligence",
                    description="Delegate document extraction, search, summarization, or comparison to Stage 11 File Intelligence.",
                    capability=StepCapability.FILE_INTELLIGENCE,
                    action_type="file_search",
                    params={"query": scrub_text(goal, max_len=200)},
                    depends_on=last_deps,
                    verification_rule="Verify Stage 11 returned structured source-grounded output.",
                    max_retries=1,
                )
            )
            last_deps = ["step-file-intel"]
        elif re.search(r"\b(video|audio|thumbnail|subtitle|srt|vtt|transcribe|resize\s+image|crop\s+image|compress\s+video|extract\s+frames|ffmpeg)\b", lower):
            steps.append(
                _build_step(
                    step_id="step-media-studio",
                    order_index=len(steps) + 1,
                    title="Process media with Media Studio",
                    description="Delegate media inspection or processing to Stage 12 Advanced Media Studio.",
                    capability=StepCapability.MEDIA_STUDIO,
                    action_type="media_capabilities",
                    params={"goal": scrub_text(goal, max_len=200)},
                    depends_on=last_deps,
                    verification_rule="Verify Stage 12 reported real engine capabilities and processing status.",
                    max_retries=1,
                )
            )
            last_deps = ["step-media-studio"]
        else:
            steps.append(
                _build_step(
                    step_id="step-execute",
                    order_index=len(steps) + 1,
                    title="Draft actionable solution",
                    description="Use Core AI Brain (via Stage 6 Model Router) to execute the reasoning and drafting step.",
                    capability=StepCapability.REASONING,
                    action_type="draft_solution",
                    params={"goal": scrub_text(goal, max_len=400)},
                    depends_on=last_deps,
                    verification_rule="Confirm solution directly addresses the goal with actionable output.",
                    max_retries=2,
                )
            )
            last_deps = ["step-execute"]

        # Final verification step (never claim success without verification).
        steps.append(
            _build_step(
                step_id="step-verify",
                order_index=len(steps) + 1,
                title="Verify goal completion",
                description="Verify that prior steps completed with real evidence before reporting task success.",
                capability=StepCapability.VERIFICATION,
                action_type="verify_output",
                params={"goal": scrub_text(goal, max_len=240)},
                depends_on=last_deps,
                verification_rule="All prerequisite steps must be completed and verified.",
                max_retries=0,
            )
        )

        # Optional Stage 15 Voice notification.
        if notify_voice:
            steps.append(
                _build_step(
                    step_id="step-voice-notify",
                    order_index=len(steps) + 1,
                    title="Announce completion via Voice Assistant",
                    description="Send completion status through Stage 15 Voice Assistant.",
                    capability=StepCapability.VOICE_ASSISTANT,
                    action_type="voice_notify",
                    params={"message": f"Task verified: {scrub_text(goal, max_len=140)}"},
                    depends_on=["step-verify"],
                    verification_rule="Confirm Voice Assistant accepted notification safely.",
                    max_retries=0,
                )
            )

        interpretation = (
            f"Decomposed goal into {len(steps)} controlled step(s) with dependency ordering, "
            "explicit risk classification, and mandatory result verification."
        )
        return interpretation, steps

    def generate_plan(
        self,
        *,
        task_id: str,
        goal: str,
        revision: int = 1,
        priority: str | None = None,
        privacy_session: bool = False,
        notify_voice: bool = False,
        memory_context: str = "",
        custom_steps: list[dict[str, Any]] | None = None,
        use_ai_planner: bool = True,
        allow_paid_once: bool = False,
        parent_plan_id: str | None = None,
        replan_reason: str = "",
    ) -> ExecutionPlan:
        clean_goal = (goal or "").strip()
        if not clean_goal:
            raise AgentValidationError("Task goal cannot be empty.")
        ensure_not_forbidden(clean_goal)

        planner_source = "deterministic_fallback"
        goal_interpretation = ""
        steps: list[AgentStep] = []

        if custom_steps is not None:
            planner_source = "user_edited"
            goal_interpretation = f"User-supplied plan for goal: {scrub_text(clean_goal, max_len=240)}"
            steps = self._steps_from_raw(custom_steps)
        else:
            ai_result = (
                self._try_brain_decomposition(
                    clean_goal,
                    memory_context=memory_context,
                    allow_paid_once=allow_paid_once,
                )
                if use_ai_planner
                else None
            )
            if ai_result is not None:
                planner_source = "core_brain"
                goal_interpretation, raw_steps = ai_result
                steps = self._steps_from_raw(raw_steps)
            else:
                goal_interpretation, steps = self._deterministic_steps(
                    clean_goal,
                    privacy_session=privacy_session,
                    notify_voice=notify_voice,
                )

        ordered = validate_and_order_steps(steps)
        required_caps = sorted({s.capability.value for s in ordered})
        task_priority = _infer_priority(clean_goal, priority)
        complexity = _infer_complexity(len(ordered), clean_goal)

        approval_count = sum(1 for s in ordered if s.requires_approval)
        summary = (
            f"{len(ordered)} step(s) planned · {approval_count} requiring explicit approval · "
            f"complexity: {complexity.value}"
        )

        return ExecutionPlan(
            plan_id=f"plan-{uuid.uuid4().hex[:10]}",
            task_id=task_id,
            revision=revision,
            summary=summary,
            goal_interpretation=scrub_text(goal_interpretation, max_len=400),
            complexity=complexity,
            priority=task_priority,
            planner_source="replan" if parent_plan_id else planner_source,
            required_capabilities=required_caps,
            steps=ordered,
            parent_plan_id=parent_plan_id,
            replan_reason=scrub_text(replan_reason, max_len=240),
            status="preview",
            created_at=utc_now_iso(),
        )

    def _steps_from_raw(self, raw_steps: list[dict[str, Any]]) -> list[AgentStep]:
        if not raw_steps:
            raise AgentValidationError("Plan must include at least one step.")
        result: list[AgentStep] = []
        for idx, raw in enumerate(raw_steps[:_MAX_STEPS_PER_PLAN], start=1):
            step_id = str(raw.get("step_id") or f"step-{idx}").strip()
            title = str(raw.get("title") or f"Step {idx}").strip()
            description = str(raw.get("description") or title).strip()
            capability = raw.get("capability") or StepCapability.REASONING.value
            action_type = str(raw.get("action_type") or "analyze_goal").strip()
            params = raw.get("params") if isinstance(raw.get("params"), dict) else {}
            depends_on = (
                [str(d).strip() for d in raw.get("depends_on", []) if str(d).strip()]
                if isinstance(raw.get("depends_on"), list)
                else []
            )
            verification_rule = str(raw.get("verification_rule") or "")
            max_retries = int(raw.get("max_retries", 1))
            result.append(
                _build_step(
                    step_id=step_id,
                    order_index=idx,
                    title=title,
                    description=description,
                    capability=capability,
                    action_type=action_type,
                    params=params,
                    depends_on=depends_on,
                    verification_rule=verification_rule,
                    max_retries=max_retries,
                )
            )
        return result

    def edit_plan(
        self,
        existing: ExecutionPlan,
        *,
        new_steps: list[dict[str, Any]],
        goal: str,
        summary_note: str = "",
    ) -> tuple[ExecutionPlan, bool]:
        """Edit an existing plan and detect material changes that require fresh approval."""
        ensure_not_forbidden(goal)
        parsed_steps = validate_and_order_steps(self._steps_from_raw(new_steps))

        old_fps = {s.step_id: s.action_fingerprint for s in existing.steps}
        new_fps = {s.step_id: s.action_fingerprint for s in parsed_steps}
        material_change = old_fps != new_fps

        # Preserve prior approval fingerprint ONLY for steps whose exact action fingerprint is unchanged.
        old_approved = {s.step_id: s.approved_fingerprint for s in existing.steps}
        for step in parsed_steps:
            if not material_change or old_fps.get(step.step_id) == step.action_fingerprint:
                if old_approved.get(step.step_id) == step.action_fingerprint:
                    step.approved_fingerprint = step.action_fingerprint

        required_caps = sorted({s.capability.value for s in parsed_steps})
        complexity = _infer_complexity(len(parsed_steps), goal)
        approval_count = sum(1 for s in parsed_steps if s.requires_approval)
        updated = ExecutionPlan(
            plan_id=f"plan-{uuid.uuid4().hex[:10]}",
            task_id=existing.task_id,
            revision=existing.revision + 1,
            summary=summary_note.strip() or (
                f"{len(parsed_steps)} step(s) edited · {approval_count} requiring explicit approval"
            ),
            goal_interpretation=existing.goal_interpretation,
            complexity=complexity,
            priority=existing.priority,
            planner_source="user_edited",
            required_capabilities=required_caps,
            steps=parsed_steps,
            parent_plan_id=existing.plan_id,
            replan_reason="Plan edited by user; fresh approval required for material changes." if material_change else "Minor non-material plan edit.",
            status="preview" if material_change else existing.status,
            created_at=utc_now_iso(),
            approved_at=None if material_change else existing.approved_at,
        )
        return updated, material_change

    def replan_after_failure(
        self,
        *,
        existing: ExecutionPlan,
        goal: str,
        failed_step_id: str,
        error_message: str,
    ) -> ExecutionPlan:
        """Create a recovery plan revision keeping verified completed steps and adding safe fallback steps."""
        kept_steps: list[AgentStep] = []
        completed_ids: list[str] = []
        for s in existing.steps:
            if s.status == AgentStepStatus.COMPLETED and s.verification_passed is True:
                kept_steps.append(s)
                completed_ids.append(s.step_id)

        recovery_id = f"step-recover-{uuid.uuid4().hex[:5]}"
        verify_id = f"step-verify-{uuid.uuid4().hex[:5]}"
        recovery_step = _build_step(
            step_id=recovery_id,
            order_index=len(kept_steps) + 1,
            title=f"Recover safely from '{failed_step_id}'",
            description=(
                f"Alternative safe approach after step '{failed_step_id}' failed: "
                f"{scrub_text(error_message, max_len=200)}. Analyze blocker and prepare corrected action or user guidance."
            ),
            capability=StepCapability.REASONING,
            action_type="recovery_analysis",
            params={
                "failed_step_id": failed_step_id,
                "error_summary": scrub_text(error_message, max_len=240),
                "goal": scrub_text(goal, max_len=240),
            },
            depends_on=completed_ids[-1:] if completed_ids else [],
            verification_rule="Confirm root cause and safe alternative guidance are documented.",
            max_retries=1,
        )
        verify_step = _build_step(
            step_id=verify_id,
            order_index=len(kept_steps) + 2,
            title="Verify recovery outcome",
            description="Verify recovery step produced a clear, honest outcome without claiming unverified success.",
            capability=StepCapability.VERIFICATION,
            action_type="verify_output",
            params={"goal": scrub_text(goal, max_len=200), "recovery": True},
            depends_on=[recovery_id],
            verification_rule="Confirm prerequisite recovery step completed and verified.",
            max_retries=0,
        )
        all_steps = validate_and_order_steps([*kept_steps, recovery_step, verify_step])
        required_caps = sorted({s.capability.value for s in all_steps})
        return ExecutionPlan(
            plan_id=f"plan-{uuid.uuid4().hex[:10]}",
            task_id=existing.task_id,
            revision=existing.revision + 1,
            summary=f"Recovery plan rev {existing.revision + 1} after failure in '{failed_step_id}'",
            goal_interpretation=existing.goal_interpretation,
            complexity=_infer_complexity(len(all_steps), goal),
            priority=existing.priority,
            planner_source="replan",
            required_capabilities=required_caps,
            steps=all_steps,
            parent_plan_id=existing.plan_id,
            replan_reason=scrub_text(f"Step '{failed_step_id}' failed: {error_message}", max_len=240),
            status="preview",
            created_at=utc_now_iso(),
        )
