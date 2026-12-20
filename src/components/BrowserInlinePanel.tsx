import { useState } from 'react';
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Globe,
  OctagonX,
  RotateCcw,
  ShieldAlert,
  X,
  XCircle,
} from 'lucide-react';
import type {
  BrowserApprovalRecord,
  BrowserRiskLevel,
  BrowserSessionInfo,
  BrowserTaskRecord,
} from '../types/api';

interface BrowserInlinePanelProps {
  session: BrowserSessionInfo | null;
  task: BrowserTaskRecord | null;
  pendingApprovals: BrowserApprovalRecord[];
  busy: boolean;
  error: string | null;
  onResolveApproval: (approvalId: string, approved: boolean) => void;
  onEmergencyStop: () => void;
  onResetEmergencyStop: () => void;
  onOpenSettings: () => void;
  onDismiss: () => void;
}

function riskBadge(risk: BrowserRiskLevel): string {
  switch (risk) {
    case 'critical':
      return 'bg-red-500/12 text-red-700 dark:text-red-300 border-red-500/30';
    case 'high':
      return 'bg-amber-500/12 text-amber-700 dark:text-amber-300 border-amber-500/30';
    default:
      return 'bg-brand-soft text-brand-soft-text border-line';
  }
}

function formatStatus(status: string): string {
  return status.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

function safeHostname(url: string): string {
  if (!url || url === 'about:blank') return 'Blank tab';
  try {
    return new URL(url).hostname || url;
  } catch {
    return url;
  }
}

export function BrowserInlinePanel({
  session,
  task,
  pendingApprovals,
  busy,
  error,
  onResolveApproval,
  onEmergencyStop,
  onResetEmergencyStop,
  onOpenSettings,
  onDismiss,
}: BrowserInlinePanelProps) {
  const [expanded, setExpanded] = useState(true);

  const emergencyStopped = Boolean(session?.emergency_stopped);
  const hasActiveSession =
    session !== null &&
    session.status !== 'idle' &&
    session.status !== 'closed' &&
    Boolean(session.current_url);

  // Stay completely hidden when browser automation is idle.
  if (!task && pendingApprovals.length === 0 && !emergencyStopped && !hasActiveSession && !error) {
    return null;
  }

  const currentUrl = task?.current_url || session?.current_url || '';
  const summaryItem = task?.results.find((r) => r.step === 'summary');
  const summaryText = typeof summaryItem?.text === 'string' ? summaryItem.text : '';
  const isTerminal = task
    ? ['completed', 'cancelled', 'failed', 'emergency_stopped'].includes(task.status)
    : !hasActiveSession;

  return (
    <div className="mb-2.5 rounded-xl border border-line bg-surface shadow-sm overflow-hidden">
      {/* Compact Header */}
      <div className="flex items-center justify-between gap-2 px-3.5 py-2 border-b border-line bg-surface-muted/50">
        <div className="flex items-center gap-2 min-w-0">
          <Globe className="h-3.5 w-3.5 shrink-0 text-brand" />
          <span className="truncate text-xs font-semibold text-ink">
            {emergencyStopped
              ? 'Browser Emergency Stopped'
              : task
              ? `Browser · ${formatStatus(task.status)}${task.progress_pct ? ` · ${task.progress_pct}%` : ''}`
              : `Browser · ${safeHostname(currentUrl)}`}
          </span>
          {currentUrl && !emergencyStopped && (
            <span className="hidden sm:inline truncate max-w-[180px] text-[11px] font-mono text-ink-muted">
              {safeHostname(currentUrl)}
            </span>
          )}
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
            (hasActiveSession || task?.status === 'running' || pendingApprovals.length > 0) && (
              <button
                type="button"
                disabled={busy}
                onClick={onEmergencyStop}
                className="flex items-center gap-1 rounded-md border border-red-500/35 bg-red-500/10 px-2 py-1 text-[11px] font-medium text-red-700 hover:bg-red-500/20 dark:text-red-300 cursor-pointer"
              >
                <OctagonX className="h-3 w-3" />
                Stop
              </button>
            )
          )}
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink cursor-pointer"
            aria-label={expanded ? 'Collapse browser panel' : 'Expand browser panel'}
          >
            {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
          </button>
          {isTerminal && pendingApprovals.length === 0 && (
            <button
              type="button"
              onClick={onDismiss}
              className="rounded-md p-1 text-ink-muted hover:bg-surface-hover hover:text-ink cursor-pointer"
              aria-label="Dismiss browser panel"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Progress bar */}
      {task && (
        <div className="h-1 w-full bg-surface-muted">
          <div
            className="h-full bg-brand transition-all duration-300"
            style={{ width: `${Math.max(0, Math.min(100, task.progress_pct))}%` }}
          />
        </div>
      )}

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
                <span className="font-medium text-ink">Task:</span> {task.instruction}
              </div>
              <div className="flex items-center gap-1.5 text-[11px] text-ink-muted">
                {task.status === 'completed' ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-brand" />
                ) : null}
                <span className="truncate">{task.current_step}</span>
              </div>
            </div>
          )}

          {/* Contextual Human Approval Prompt */}
          {pendingApprovals.length > 0 && (
            <div className="space-y-2 rounded-lg border border-amber-500/35 bg-amber-500/8 p-2.5">
              <div className="flex items-center gap-1.5 font-semibold text-amber-800 dark:text-amber-300">
                <ShieldAlert className="h-3.5 w-3.5" />
                <span>Approval required before browser action</span>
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

          {/* Result Summary */}
          {summaryText && task?.status === 'completed' && (
            <div className="rounded-lg border border-line bg-surface-muted/40 px-2.5 py-2 text-[11px] text-ink-secondary line-clamp-3">
              {summaryText}
            </div>
          )}

          <div className="flex items-center justify-between gap-2 pt-0.5 text-[11px] text-ink-muted">
            <span className="truncate font-mono">
              {session?.driver_type === 'playwright'
                ? 'Playwright Chromium'
                : session?.driver_type === 'mock'
                ? 'Simulated driver (Playwright not installed)'
                : 'Browser ready'}
            </span>
            <button
              type="button"
              onClick={onOpenSettings}
              className="font-medium text-brand-soft-text hover:underline cursor-pointer shrink-0"
            >
              Browser settings
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
