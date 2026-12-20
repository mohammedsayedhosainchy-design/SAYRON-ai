import { useEffect, useState } from 'react';
import {
  Check,
  FolderKanban,
  FolderPlus,
  Lock,
  LockOpen,
  Plus,
  Trash2,
  X,
} from 'lucide-react';
import type { Conversation, ProjectItem } from '../types/app';

interface ProjectAssignDialogProps {
  open: boolean;
  conversation: Conversation | null;
  projects: ProjectItem[];
  onAssign: (conversationId: string, projectId: string | null) => void;
  onCreateAndAssign: (
    conversationId: string,
    name: string,
    description: string,
  ) => Promise<void> | void;
  onClose: () => void;
}

export function ProjectAssignDialog({
  open,
  conversation,
  projects,
  onAssign,
  onCreateAndAssign,
  onClose,
}: ProjectAssignDialogProps) {
  const [creating, setCreating] = useState(false);
  const [projectName, setProjectName] = useState('');
  const [projectDesc, setProjectDesc] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) {
      setCreating(false);
      setProjectName('');
      setProjectDesc('');
      setBusy(false);
      setError(null);
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open || !conversation) return null;

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = projectName.trim();
    if (!trimmed) {
      setError('Enter a project name.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onCreateAndAssign(conversation.id, trimmed, projectDesc.trim());
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create project.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="sayron-project-dialog-title"
      onClick={onClose}
    >
      <div
        className="w-full max-w-sm rounded-xl border border-line bg-surface text-ink shadow-xl p-5 space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="space-y-1 min-w-0">
            <h2
              id="sayron-project-dialog-title"
              className="text-sm font-semibold text-ink flex items-center gap-2"
            >
              <FolderKanban className="w-4 h-4 text-brand shrink-0" />
              <span>Add to Project</span>
            </h2>
            <p className="text-xs text-ink-secondary truncate">{conversation.title}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close project dialog"
            className="p-1 rounded-md text-ink-muted hover:text-ink hover:bg-surface-hover transition-colors cursor-pointer shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)]"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="space-y-1 max-h-56 overflow-y-auto pr-0.5">
          {projects.length === 0 ? (
            <p className="text-xs text-ink-muted py-3 text-center">
              No projects yet. Create one below to organize this conversation.
            </p>
          ) : (
            projects.map((proj) => {
              const selected = conversation.projectId === proj.id;
              return (
                <button
                  key={proj.id}
                  type="button"
                  onClick={() => {
                    onAssign(conversation.id, proj.id);
                    onClose();
                  }}
                  className={`w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg text-left text-xs transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                    selected
                      ? 'bg-brand-soft text-brand-soft-text font-medium'
                      : 'text-ink hover:bg-surface-hover'
                  }`}
                >
                  <span className="truncate flex-1">{proj.name}</span>
                  {selected && <Check className="w-3.5 h-3.5 shrink-0" />}
                </button>
              );
            })
          )}
        </div>

        {conversation.projectId && (
          <button
            type="button"
            onClick={() => {
              onAssign(conversation.id, null);
              onClose();
            }}
            className="w-full flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs rounded-lg border border-line text-ink-secondary hover:text-ink hover:bg-surface-hover transition-colors cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
            <span>Remove from Project</span>
          </button>
        )}

        <div className="border-t border-line pt-3">
          {!creating ? (
            <button
              type="button"
              onClick={() => setCreating(true)}
              className="btn-outline w-full flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer"
            >
              <FolderPlus className="w-3.5 h-3.5" />
              <span>Create New Project</span>
            </button>
          ) : (
            <form onSubmit={(e) => void handleCreateSubmit(e)} className="space-y-2.5">
              <div className="space-y-1">
                <label
                  htmlFor="sayron-new-project-name"
                  className="block text-[11px] font-medium text-ink-secondary"
                >
                  Project Name
                </label>
                <input
                  id="sayron-new-project-name"
                  type="text"
                  value={projectName}
                  onChange={(e) => setProjectName(e.target.value)}
                  placeholder="e.g. Client Website Redesign"
                  autoFocus
                  className="sayron-input w-full px-2.5 py-1.5 text-xs"
                />
              </div>
              <div className="space-y-1">
                <label
                  htmlFor="sayron-new-project-desc"
                  className="block text-[11px] font-medium text-ink-secondary"
                >
                  Description (optional)
                </label>
                <input
                  id="sayron-new-project-desc"
                  type="text"
                  value={projectDesc}
                  onChange={(e) => setProjectDesc(e.target.value)}
                  placeholder="Short workspace note"
                  className="sayron-input w-full px-2.5 py-1.5 text-xs"
                />
              </div>
              {error && <p className="text-[11px] text-rose-600 dark:text-rose-400">{error}</p>}
              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setCreating(false);
                    setError(null);
                  }}
                  className="btn-outline px-3 py-1.5 text-xs cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="btn-primary px-3 py-1.5 text-xs flex items-center gap-1 cursor-pointer disabled:opacity-60"
                >
                  <Plus className="w-3.5 h-3.5" />
                  <span>{busy ? 'Creating…' : 'Create & Assign'}</span>
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}

export type LockDialogMode = 'setup' | 'unlock_open' | 'remove_lock' | 'delete_locked' | 'offline';

interface LockPasscodeDialogProps {
  open: boolean;
  mode: LockDialogMode;
  conversationTitle: string;
  minLength?: number;
  error?: string | null;
  busy?: boolean;
  onSubmit: (passcode: string) => void;
  onClose: () => void;
}

export function LockPasscodeDialog({
  open,
  mode,
  conversationTitle,
  minLength = 6,
  error,
  busy = false,
  onSubmit,
  onClose,
}: LockPasscodeDialogProps) {
  const [passcode, setPasscode] = useState('');
  const [confirmPasscode, setConfirmPasscode] = useState('');
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) {
      setPasscode('');
      setConfirmPasscode('');
      setLocalError(null);
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const isSetup = mode === 'setup';
  const isOffline = mode === 'offline';
  const isDelete = mode === 'delete_locked';

  const heading =
    mode === 'setup'
      ? 'Set Chat Lock Passcode'
      : mode === 'unlock_open'
        ? 'Unlock Conversation'
        : mode === 'remove_lock'
          ? 'Remove Chat Lock'
          : mode === 'delete_locked'
            ? 'Delete Locked Conversation'
            : 'Backend Required for Chat Lock';

  const description =
    mode === 'setup'
      ? `Create a passcode (minimum ${minLength} characters) to lock "${conversationTitle}". SAYRON stores only a salted scrypt hash on your local backend—never plaintext. Note: full SQLite disk encryption is not enabled yet.`
      : mode === 'unlock_open'
        ? `Enter your chat lock passcode to open "${conversationTitle}" for this session.`
        : mode === 'remove_lock'
          ? `Verify your chat lock passcode to permanently remove the lock from "${conversationTitle}".`
          : mode === 'delete_locked'
            ? `Verify your passcode to permanently delete "${conversationTitle}" and all its messages. This cannot be undone and does not affect other conversations or project files.`
            : 'Backend Offline — Run SAYRON Desktop to use backend-verified chat locking. Passcodes are never stored in browser storage.';

  const submitLabel =
    mode === 'setup'
      ? 'Save Passcode & Lock'
      : mode === 'unlock_open'
        ? 'Unlock Chat'
        : mode === 'remove_lock'
          ? 'Remove Lock'
          : 'Verify & Delete';

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setLocalError(null);
    if (isOffline) {
      onClose();
      return;
    }
    if (!passcode) {
      setLocalError('Enter your passcode.');
      return;
    }
    if (isSetup) {
      if (passcode.length < minLength) {
        setLocalError(`Passcode must be at least ${minLength} characters.`);
        return;
      }
      if (passcode !== confirmPasscode) {
        setLocalError('Passcodes do not match.');
        return;
      }
    }
    onSubmit(passcode);
  };

  const displayError = localError || error;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="sayron-lock-dialog-title"
      onClick={onClose}
    >
      <div
        className="w-full max-w-sm rounded-xl border border-line bg-surface text-ink shadow-xl p-5 space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="space-y-1">
            <h2
              id="sayron-lock-dialog-title"
              className={`text-sm font-semibold flex items-center gap-2 ${
                isDelete ? 'text-rose-600 dark:text-rose-400' : 'text-ink'
              }`}
            >
              {isDelete ? (
                <Trash2 className="w-4 h-4 shrink-0" />
              ) : mode === 'remove_lock' || mode === 'unlock_open' ? (
                <LockOpen className="w-4 h-4 text-brand shrink-0" />
              ) : (
                <Lock className="w-4 h-4 text-brand shrink-0" />
              )}
              <span>{heading}</span>
            </h2>
            <p className="text-xs text-ink-secondary leading-relaxed">{description}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close passcode dialog"
            className="p-1 rounded-md text-ink-muted hover:text-ink hover:bg-surface-hover transition-colors cursor-pointer shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)]"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {isOffline ? (
          <div className="flex items-center justify-end">
            <button
              type="button"
              onClick={onClose}
              className="btn-primary px-3 py-1.5 text-xs cursor-pointer"
            >
              Close
            </button>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-3">
            <div className="space-y-1">
              <label
                htmlFor="sayron-lock-passcode-input"
                className="block text-[11px] font-medium text-ink-secondary"
              >
                {isSetup ? 'New Passcode' : 'Chat Lock Passcode'}
              </label>
              <input
                id="sayron-lock-passcode-input"
                type="password"
                autoComplete={isSetup ? 'new-password' : 'current-password'}
                value={passcode}
                onChange={(e) => setPasscode(e.target.value)}
                autoFocus
                className="sayron-input w-full px-2.5 py-1.5 text-xs"
              />
            </div>

            {isSetup && (
              <div className="space-y-1">
                <label
                  htmlFor="sayron-lock-passcode-confirm"
                  className="block text-[11px] font-medium text-ink-secondary"
                >
                  Confirm Passcode
                </label>
                <input
                  id="sayron-lock-passcode-confirm"
                  type="password"
                  autoComplete="new-password"
                  value={confirmPasscode}
                  onChange={(e) => setConfirmPasscode(e.target.value)}
                  className="sayron-input w-full px-2.5 py-1.5 text-xs"
                />
              </div>
            )}

            {displayError && (
              <p className="text-[11px] text-rose-600 dark:text-rose-400 leading-snug">
                {displayError}
              </p>
            )}

            <div className="flex items-center justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={onClose}
                className="btn-outline px-3 py-1.5 text-xs cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy}
                className={
                  isDelete
                    ? 'px-3 py-1.5 text-xs font-medium rounded-lg bg-rose-600 text-white hover:bg-rose-700 transition-colors cursor-pointer disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500/40'
                    : 'btn-primary px-3 py-1.5 text-xs cursor-pointer disabled:opacity-60'
                }
              >
                {busy ? 'Verifying…' : submitLabel}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
