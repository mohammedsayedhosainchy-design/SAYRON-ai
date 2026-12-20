"""Stage 13: Workflow validator — dependencies, cycle detection, loop caps, safety, and fingerprinting."""

from __future__ import annotations

from collections import deque
from typing import Any

from app.modules.workflow_automation.node_registry import NodeRegistry
from app.modules.workflow_automation.safety import (
    classify_step_approval,
    ensure_safe_workflow_text,
    sanitize_params,
)
from app.modules.workflow_automation.types import (
    WorkflowDefinition,
    WorkflowStep,
    WorkflowValidationError,
    compute_action_fingerprint,
)

MAX_WORKFLOW_STEPS = 40
MAX_LOOP_ITERATIONS = 25
MAX_PARALLEL_LIMIT = 5
MAX_RETRIES_LIMIT = 5
MAX_TIMEOUT_SECONDS = 300.0


def validate_workflow(wf: WorkflowDefinition, registry: NodeRegistry) -> list[str]:
    """Validate workflow structure, safety, bounds, and dependencies; return topological step order.

    Also enriches each step with normalized risk level, approval flags, and action_fingerprint.
    """
    errors: list[str] = []
    if not (wf.name or "").strip():
        errors.append("Workflow name cannot be empty.")
    ensure_safe_workflow_text(f"{wf.name} {wf.description}")

    if not wf.steps:
        raise WorkflowValidationError("Workflow must contain at least one step.", errors=["Workflow must contain at least one step."])
    if len(wf.steps) > MAX_WORKFLOW_STEPS:
        raise WorkflowValidationError(f"Workflow cannot exceed {MAX_WORKFLOW_STEPS} steps.")

    wf.max_parallel = max(1, min(int(wf.max_parallel or 1), MAX_PARALLEL_LIMIT))

    by_id: dict[str, WorkflowStep] = {}
    for step in wf.steps:
        sid = (step.step_id or "").strip()
        if not sid:
            errors.append("Every step must have a non-empty step_id.")
            continue
        if sid in by_id:
            errors.append(f"Duplicate step_id '{sid}'.")
            continue
        step.step_id = sid
        by_id[sid] = step

        node = registry.get(step.node_type)
        if node is None:
            errors.append(f"Step '{sid}' uses unknown node_type '{step.node_type}'.")
            continue

        step.node_type = node.node_type
        step.params = sanitize_params(step.params)
        ensure_safe_workflow_text(f"{step.title} {step.params}")

        for req in node.required_params:
            val = step.params.get(req)
            if val is None or (isinstance(val, str) and not val.strip() and req not in step.input_mapping):
                # Allow empty string placeholders only for draft workflows or template variables
                if wf.status.value == "active":
                    errors.append(f"Step '{sid}' ({node.node_type}) missing required parameter '{req}'.")

        step.max_iterations = max(1, min(int(step.max_iterations or 1), MAX_LOOP_ITERATIONS))
        step.max_retries = max(0, min(int(step.max_retries or 0), MAX_RETRIES_LIMIT))
        step.timeout_seconds = max(1.0, min(float(step.timeout_seconds or 30.0), MAX_TIMEOUT_SECONDS))

        risk, req_appr, reason = classify_step_approval(
            node_type=node.node_type,
            params=step.params,
            base_risk=node.risk_level,
            base_requires_approval=node.requires_approval,
            base_reason=node.approval_reason,
        )
        step.risk_level = risk
        step.requires_approval = req_appr
        step.approval_reason = reason
        step.action_fingerprint = compute_action_fingerprint(
            workflow_id=wf.workflow_id,
            step_id=step.step_id,
            node_type=step.node_type,
            params=step.params,
            risk_level=risk.value,
        )

    # Validate dependency links & cycle detection
    in_degree: dict[str, int] = {sid: 0 for sid in by_id}
    dependents: dict[str, list[str]] = {sid: [] for sid in by_id}
    for sid, step in by_id.items():
        seen: set[str] = set()
        for dep in step.depends_on:
            if dep == sid:
                errors.append(f"Step '{sid}' cannot depend on itself.")
                continue
            if dep not in by_id:
                errors.append(f"Step '{sid}' depends on unknown step '{dep}'.")
                continue
            if dep not in seen:
                seen.add(dep)
                in_degree[sid] += 1
                dependents[dep].append(sid)
        for bid in step.true_branch + step.false_branch:
            if bid not in by_id:
                errors.append(f"Step '{sid}' references unknown branch step '{bid}'.")

    if errors:
        raise WorkflowValidationError(f"Workflow validation failed ({len(errors)} issue(s)).", errors=errors)

    queue: deque[str] = deque([sid for sid, deg in in_degree.items() if deg == 0])
    order: list[str] = []
    while queue:
        cur = queue.popleft()
        order.append(cur)
        for nxt in dependents[cur]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if len(order) != len(by_id):
        raise WorkflowValidationError("Workflow contains a cyclic dependency between steps.")

    return order


def group_execution_waves(wf: WorkflowDefinition, order: list[str]) -> list[list[str]]:
    """Group topologically ordered step IDs into dependency waves for safe parallel execution."""
    by_id = {s.step_id: s for s in wf.steps}
    done: set[str] = set()
    remaining = list(order)
    waves: list[list[str]] = []
    while remaining:
        ready = [sid for sid in remaining if all(d in done for d in by_id[sid].depends_on)]
        if not ready:
            raise WorkflowValidationError("Cannot resolve execution wave due to invalid dependencies.")
        waves.append(ready)
        for sid in ready:
            done.add(sid)
            remaining.remove(sid)
    return waves
