import { useState } from 'react';
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  OctagonX,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Square,
  X,
  XCircle,
} from 'lucide-react';
import type {
  AgentApprovalRecord,
  AgentPlan,
  AgentRiskLevel,
  AgentTask,
} from '../types/api';

interface AgentInlinePanelProps {
  task: AgentTask | null;
  plan: AgentPlan | null;
  approvals: AgentApprovalRecord[];
  emergencyStopped: boolean;
  busy: boolean;
  error: string | null;
  backendConnected: boolean;
  agentModeActive: boolean;
  onApprovePlan: () => void;
  onRejectPlan: () => void;
  onStart: () => void;
  onPause: () => void;
  onResume: () => void;
  onCancel: () => void;
  onReplan: () => void;
  onResolveApproval: (approvalId: string, approved: boolean) => void;
  onEmergencyStop: () => void;
  onResetEmergencyStop: () => void;
  onOpenActivity: () => void;
  onDismiss: () => void;
}

function riskLabel(risk: AgentRiskLevel): string {
  switch (risk) {
    case 'critical':
      return 'bg-red-500/12 text-red-700 dark:text-red-300 border-red-500/30';
    case 'high':
      return 'bg-amber-500/12 text-amber-700 dark:text-amber-300 border-amber-500/30';
    default:
      return 'bg-brand-soft text-brand-soft-text border-line';
  }
}

function statusText(status: string): string {
  return status.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export function AgentInlinePanel({
  task,
  plan,
  approvals,
  emergencyStopped,
  busy,
  error,
  backendConnected,
  agentModeActive,
  onApprovePlan,
  onRejectPlan,
  onStart,
  onPause,
  onResume,
  onCancel,
  onReplan,
  onResolveApproval,
  onEmergencyStop,
  onResetEmergencyStop,
  onOpenActivity,
  onDismiss,
}: AgentInlinePanelProps) {
  const [expanded, setExpanded] = useState(true);

  // Stay completely hidden during normal chat!
  if (!task && !emergencyStopped && !(agentModeActive && !backendConnected)) {
    return null;
  }

  // Minimal honest offline notice when Agent Mode is toggled without local backend.
  if (!task && !emergencyStopped && agentModeActive && !backendConnected) {
    return (
      <div className="mb-2.5 flex items-center justify-between gap-2 rounded-xl border border-line bg-surface-muted px-3 py-2 text-xs text-ink-secondary">
        <span>
          Agent Mode autonomous planning and local execution require the local Windows backend. Chat continues in Preview mode.
        </span>
      </div>
    );
  }

  const pendingApprovals = approvals.filter((a) => a.status === 'pending');
  const isTerminal = task
    ? ['completed', 'cancelled', 'rejected', 'emergency_stopped'].includes(task.status)
    : false;
  const isActiveOrPaused = task
    ? ['running', 'paused', 'awaiting_approval', 'approved'].includes(task.status)
    : false;

  return (
    <div className="mb-3 rounded-xl border border-line bg-surface shadow-sm overflow-hidden">
      {/* Compact Header */}
      <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 border-b border-line bg-surface-muted/50">
        <div className="flex items-center gap-2 min-w-0">
          <span className="h-2 w-2 shrink-0 rounded-full bg-brand" />
          <span className="truncate text-xs font-semibold text-ink">
            {emergencyStopped
              ? 'Agent Emergency Stopped'
              : task
              ? `${statusText(task.status)} · ${task.progress_pct}%`
              : 'Autonomous Agent'}
          </span>
          {plan && (
            <span className="hidden sm:inline text-[11px] text-ink-muted">
              Rev {plan.revision} · {plan.steps.length} steps
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {emergencyStopped ? (
            <button
              type="button"
              disabled={busy}
              onClick={onResetEmergencyStop}
              className="btn-secondary flex items-center gap-1 px-2 py-1 text-[11px]"
            >
              <RotateCcw className="h-3 w-3" />
              Reset
            </button>
          ) : (
            isActiveOrPaused && (
              <button
                type="button"
                disabled={busy}
                onClick={onEmergencyStop}
                className="flex items-center gap-1 rounded-md border border-red-500/35 bg-red-500/10 px-2 py-1 text-[11px] font-medium text-red-700 hover:bg-red-500/20 dark:text-red-300"
              >
                <OctagonX className="h-3 w-3" />
                Stop
              </button>
            )
          )}
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
            aria-label={expanded ? 'Collapse agent panel' : 'Expand agent panel'}
          >
            {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
          </button>
          {isTerminal && (
            <button
              type="button"
              onClick={onDismiss}
              className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink"
              aria-label="Dismiss completed agent card"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Progress Bar */}
      {task && (
        <div className="h-1 w-full bg-surface-muted">
          <div
            className="h-full bg-brand transition-all duration-300"
            style={{ width: `${Math.max(0, Math.min(100, task.progress_pct))}%` }}
          />
        </div>
      )}

      {expanded && (
        <div className="px-3.5 py-3 space-y-3 text-xs">
          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 px-2.5 py-2 text-red-700 dark:text-red-300">
              <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {task && (
            <div className="text-ink-secondary line-clamp-2">
              <span className="font-medium text-ink">Goal:</span> {task.goal}
            </div>
          )}

          {/* Contextual Action-Level Approval Prompt */}
          {pendingApprovals.length > 0 && (
            <div className="space-y-2 rounded-lg border border-amber-500/35 bg-amber-500/8 p-2.5">
              <div className="flex items-center gap-1.5 font-semibold text-amber-800 dark:text-amber-300">
                <ShieldAlert className="h-3.5 w-3.5" />
                <span>Permission required before continuing</span>
              </div>
              {pendingApprovals.map((appr) => (
                <div
                  key={appr.approval_id}
                  className="rounded-md border border-amber-500/25 bg-surface p-2 space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium text-ink">{appr.summary}</span>
                    <span className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${riskLabel(appr.risk_level)}`}>
                      {appr.risk_level}
                    </span>
                  </div>
                  <p className="text-[11px] text-ink-secondary">{appr.reason}</p>
                  <div className="flex items-center gap-2 pt-0.5">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onResolveApproval(appr.approval_id, true)}
                      className="btn-primary px-2.5 py-1 text-[11px]"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onResolveApproval(appr.approval_id, false)}
                      className="btn-outline px-2.5 py-1 text-[11px] text-red-600 dark:text-red-400"
                    >
                      Reject
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Compact Step Checklist */}
          {plan && plan.steps.length > 0 && (
            <ul className="space-y-1.5 max-h-44 overflow-y-auto pr-1">
              {plan.steps.map((step) => (
                <li
                  key={step.step_id}
                  className="flex items-start justify-between gap-2 rounded-md border border-line bg-surface-muted/40 px-2.5 py-1.5"
                >
                  <div className="flex items-start gap-2 min-w-0">
                    {step.status === 'completed' && step.verification_passed ? (
                      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-brand" />
                    ) : step.status === 'failed' || step.status === 'rejected' ? (
                      <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-500" />
                    ) : (
                      <span className="mt-1 h-2 w-2 shrink-0 rounded-full bg-ink-muted/50" />
                    )}
                    <div className="min-w-0">
                      <div className="truncate font-medium text-ink">{step.title}</div>
                      {step.error_message && (
                        <div className="text-[11px] text-red-600 dark:text-red-400 truncate">
                          {step.error_message}
                        </div>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    {step.requires_approval && (
                      <span className={`rounded border px-1 py-0.5 text-[9px] uppercase ${riskLabel(step.risk_level)}`}>
                        {step.risk_level}
                      </span>
                    )}
                    <span className="text-[10px] text-ink-muted">{statusText(step.status)}</span>
                  </div>
                </li>
              ))}
            </ul>
          )}

          {/* Contextual Lifecycle Controls */}
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <div className="flex flex-wrap items-center gap-1.5">
              {plan?.status === 'preview' && (
                <>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={onApprovePlan}
                    className="btn-primary flex items-center gap-1 px-2.5 py-1 text-[11px]"
                  >
                    <CheckCircle2 className="h-3 w-3" />
                    Approve Plan
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={onRejectPlan}
                    className="btn-outline px-2.5 py-1 text-[11px]"
                  >
                    Reject
                  </button>
                </>
              )}
              {plan?.status === 'approved' && task && (task.status === 'approved' || task.status === 'awaiting_approval') && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={onStart}
                  className="btn-primary flex items-center gap-1 px-2.5 py-1 text-[11px]"
                >
                  <Play className="h-3 w-3" />
                  Run
                </button>
              )}
              {task?.status === 'running' && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={onPause}
                  className="btn-secondary flex items-center gap-1 px-2.5 py-1 text-[11px]"
                >
                  <Pause className="h-3 w-3" />
                  Pause
                </button>
              )}
              {task?.status === 'paused' && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={onResume}
                  className="btn-primary flex items-center gap-1 px-2.5 py-1 text-[11px]"
                >
                  <Play className="h-3 w-3" />
                  Resume
                </button>
              )}
              {task && (task.status === 'failed' || task.status === 'partial') && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={onReplan}
                  className="btn-secondary flex items-center gap-1 px-2.5 py-1 text-[11px]"
                >
                  <RefreshCw className="h-3 w-3" />
                  Replan
                </button>
              )}
              {task && !isTerminal && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={onCancel}
                  className="btn-outline flex items-center gap-1 px-2 py-1 text-[11px]"
                >
                  <Square className="h-2.5 w-2.5" />
                  Cancel
                </button>
              )}
            </div>

            {backendConnected && (
              <button
                type="button"
                onClick={onOpenActivity}
                className="text-[11px] font-medium text-brand-soft-text hover:underline"
              >
                History
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
