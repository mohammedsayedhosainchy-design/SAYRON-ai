import { useState } from 'react';
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Monitor,
  OctagonX,
  RotateCcw,
  ShieldAlert,
  X,
  XCircle,
} from 'lucide-react';
import type {
  ComputerApprovalRequest,
  ComputerStatusResponse,
  ComputerTaskRecord,
} from '../types/api';

interface ComputerInlinePanelProps {
  status: ComputerStatusResponse | null;
  task: ComputerTaskRecord | null;
  pendingApprovals: ComputerApprovalRequest[];
  busy: boolean;
  error: string | null;
  onResolveApproval: (approvalId: string, approved: boolean) => void;
  onEmergencyStop: () => void;
  onResetEmergencyStop: () => void;
  onOpenSettings: () => void;
  onDismiss: () => void;
}

function formatStatus(status: string): string {
  return status.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

function riskBadge(risk: ComputerApprovalRequest['risk_level']): string {
  switch (risk) {
    case 'critical':
      return 'bg-red-500/12 text-red-700 dark:text-red-300 border-red-500/30';
    case 'high':
      return 'bg-amber-500/12 text-amber-700 dark:text-amber-300 border-amber-500/30';
    default:
      return 'bg-brand-soft text-brand-soft-text border-line';
  }
}

export function ComputerInlinePanel({
  status,
  task,
  pendingApprovals,
  busy,
  error,
  onResolveApproval,
  onEmergencyStop,
  onResetEmergencyStop,
  onOpenSettings,
  onDismiss,
}: ComputerInlinePanelProps) {
  const [expanded, setExpanded] = useState(true);

  const emergencyStopped = Boolean(status?.emergency_stopped);
  const isActive = status?.state === 'active' || task?.status === 'running';

  // Completely hidden when idle so Chat stays uncluttered.
  if (!task && pendingApprovals.length === 0 && !emergencyStopped && !error && !isActive) {
    return null;
  }

  const isTerminal = task
    ? ['completed', 'partial', 'cancelled', 'failed'].includes(task.status)
    : !isActive;

  return (
    <div className="mb-2.5 rounded-xl border border-line bg-surface shadow-sm overflow-hidden">
      <div className="flex items-center justify-between gap-2 px-3.5 py-2 border-b border-line bg-surface-muted/50">
        <div className="flex items-center gap-2 min-w-0">
          <Monitor className="h-3.5 w-3.5 shrink-0 text-brand" />
          <span className="truncate text-xs font-semibold text-ink">
            {emergencyStopped
              ? 'Computer Control Emergency Stopped'
              : task
              ? `Computer · ${formatStatus(task.status)}`
              : 'Computer Control Active'}
          </span>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          {emergencyStopped ? (
            <button
              type="button"
              disabled={busy}
              onClick={onResetEmergencyStop}
              className="btn-secondary flex items-center gap-1 px-2 py-1 text-[11px] cursor-pointer"
            >
              <RotateCcw className="h-3 w-3" />
              Reset
            </button>
          ) : (
            <button
              type="button"
              disabled={busy}
              onClick={onEmergencyStop}
              className="flex items-center gap-1 rounded-md border border-red-500/35 bg-red-500/10 px-2 py-1 text-[11px] font-medium text-red-700 hover:bg-red-500/20 dark:text-red-300 cursor-pointer"
            >
              <OctagonX className="h-3 w-3" />
              Emergency Stop
            </button>
          )}
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink cursor-pointer"
            aria-label={expanded ? 'Collapse computer panel' : 'Expand computer panel'}
          >
            {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
          </button>
          {isTerminal && pendingApprovals.length === 0 && (
            <button
              type="button"
              onClick={onDismiss}
              className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink cursor-pointer"
              aria-label="Dismiss computer panel"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {expanded && (
        <div className="px-3.5 py-2.5 space-y-2.5 text-xs">
          {(error || task?.error_message) && (
            <div className="flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 px-2.5 py-2 text-red-700 dark:text-red-300">
              <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span className="break-words">{error || task?.error_message}</span>
            </div>
          )}

          {task && (
            <div className="space-y-1">
              <div className="text-ink-secondary line-clamp-2">
                <span className="font-medium text-ink">Instruction:</span> {task.instruction}
              </div>
              {task.completed_actions.length > 0 && (
                <div className="space-y-1 pt-0.5">
                  {task.completed_actions.slice(-4).map((act) => (
                    <div
                      key={act.action_id}
                      className="flex items-center gap-1.5 text-[11px] text-ink-secondary"
                    >
                      {act.ok ? (
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-brand" />
                      ) : (
                        <XCircle className="h-3.5 w-3.5 shrink-0 text-red-500" />
                      )}
                      <span className="truncate">{act.message || act.action_type}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {pendingApprovals.length > 0 && (
            <div className="space-y-2 rounded-lg border border-amber-500/35 bg-amber-500/8 p-2.5">
              <div className="flex items-center gap-1.5 font-semibold text-amber-800 dark:text-amber-300">
                <ShieldAlert className="h-3.5 w-3.5" />
                <span>Approval required before computer action</span>
              </div>
              {pendingApprovals.map((appr) => (
                <div
                  key={appr.approval_id}
                  className="rounded-md border border-amber-500/25 bg-surface p-2 space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium text-ink">{appr.summary}</span>
                    <span
                      className={`rounded border px-1.5 py-0.5 text-[10px] uppercase ${riskBadge(
                        appr.risk_level,
                      )}`}
                    >
                      {appr.risk_level}
                    </span>
                  </div>
                  <p className="text-[11px] text-ink-secondary">{appr.reason}</p>
                  <div className="flex items-center gap-2 pt-0.5">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onResolveApproval(appr.approval_id, true)}
                      className="btn-primary px-2.5 py-1 text-[11px] cursor-pointer"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onResolveApproval(appr.approval_id, false)}
                      className="btn-outline px-2.5 py-1 text-[11px] text-red-600 dark:text-red-400 cursor-pointer"
                    >
                      Reject
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          <div className="flex items-center justify-between gap-2 pt-0.5 text-[11px] text-ink-muted">
            <span className="truncate font-mono">
              {status?.capabilities.is_windows
                ? 'Windows Computer Operator'
                : 'Non-Windows host (honest capability mode)'}
            </span>
            <button
              type="button"
              onClick={onOpenSettings}
              className="font-medium text-brand-soft-text hover:underline cursor-pointer shrink-0"
            >
              Permissions &amp; Security
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
