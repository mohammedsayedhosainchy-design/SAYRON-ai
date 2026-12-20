import { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  Brain,
  Check,
  History,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
} from 'lucide-react';
import { ApiClientError, sayronApi } from '../services/api';
import type {
  ConversationSummaryRecord,
  MemoryCategory,
  MemoryHistoryEntry,
  MemoryRecord,
  MemoryScope,
  MemorySearchResult,
  MemoryStatusResponse,
} from '../types/api';
import type { ProjectItem, UserSettings } from '../types/app';

interface MemoryManagementPanelProps {
  settings: UserSettings;
  onUpdateSettings: (next: UserSettings) => void;
  projects: ProjectItem[];
  backendStatus: 'checking' | 'connected' | 'offline';
  backendBaseUrl: string;
}

const DEFAULT_MEM_CONFIG = {
  enabled: true,
  autoSuggest: true,
  allowProjectMemory: true,
  allowConversationContinuity: true,
  allowInPrivacySession: false,
  maxRetrievedItems: 6,
  maxContextTokens: 800,
  semanticSearchEnabled: true,
};

const SCOPE_OPTIONS: Array<{ value: MemoryScope; label: string }> = [
  { value: 'global', label: 'Long-term (Global)' },
  { value: 'preference', label: 'User Preference' },
  { value: 'project', label: 'Project Specific' },
  { value: 'focus', label: 'Focus Mode' },
];

const CATEGORY_OPTIONS: Array<{ value: MemoryCategory; label: string }> = [
  { value: 'fact', label: 'Fact' },
  { value: 'preference', label: 'Preference' },
  { value: 'instruction', label: 'Instruction' },
  { value: 'project_goal', label: 'Project Goal' },
  { value: 'architecture', label: 'Architecture' },
  { value: 'decision', label: 'Decision' },
  { value: 'progress', label: 'Progress' },
  { value: 'pending_task', label: 'Pending Task' },
];

function MemoryToggle({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-6 w-11 shrink-0 rounded-full border border-transparent transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/40 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${
        checked ? 'bg-[#087F5B]' : 'bg-surface-hover border-line'
      }`}
    >
      <span
        className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow transition-transform ${
          checked ? 'translate-x-5' : 'translate-x-0.5'
        } mt-[1px]`}
      />
    </button>
  );
}

export function MemoryManagementPanel({
  settings,
  onUpdateSettings,
  projects,
  backendStatus,
  backendBaseUrl,
}: MemoryManagementPanelProps) {
  const memCfg = { ...DEFAULT_MEM_CONFIG, ...(settings.memory ?? {}) };
  const backendOnline = backendStatus === 'connected';

  const [status, setStatus] = useState<MemoryStatusResponse | null>(null);
  const [memories, setMemories] = useState<MemoryRecord[]>([]);
  const [searchResults, setSearchResults] = useState<MemorySearchResult[] | null>(null);
  const [summaries, setSummaries] = useState<ConversationSummaryRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [feedbackMsg, setFeedbackMsg] = useState<string | null>(null);

  // Filters & search
  const [projectFilter, setProjectFilter] = useState<string>('');
  const [searchQuery, setSearchQuery] = useState('');
  const [searching, setSearching] = useState(false);

  // Create form
  const [newScope, setNewScope] = useState<MemoryScope>('global');
  const [newCategory, setNewCategory] = useState<MemoryCategory>('fact');
  const [newKey, setNewKey] = useState('');
  const [newContent, setNewContent] = useState('');
  const [newProjectId, setNewProjectId] = useState<string>('');
  const [saving, setSaving] = useState(false);
  const [conflictState, setConflictState] = useState<{
    message: string;
    existing: MemoryRecord;
    payload: {
      content: string;
      scope: MemoryScope;
      category: MemoryCategory;
      memory_key: string;
      project_id: string | null;
    };
  } | null>(null);

  // Inline edit & history
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editContent, setEditContent] = useState('');
  const [editCategory, setEditCategory] = useState<MemoryCategory>('fact');
  const [historyMap, setHistoryMap] = useState<Record<string, MemoryHistoryEntry[]>>({});
  const [openHistoryId, setOpenHistoryId] = useState<string | null>(null);

  // Inline clear confirmation (never window.confirm)
  const [confirmClearAll, setConfirmClearAll] = useState(false);
  const [clearing, setClearing] = useState(false);

  const loadAll = useCallback(async () => {
    if (!backendOnline) {
      setStatus(null);
      setMemories([]);
      setSummaries([]);
      setSearchResults(null);
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const [st, listRes, sumRes] = await Promise.all([
        sayronApi.getMemoryStatus(backendBaseUrl),
        sayronApi.listMemories(
          { projectId: projectFilter || undefined, limit: 150 },
          backendBaseUrl,
        ),
        sayronApi.listMemorySummaries(projectFilter || undefined, backendBaseUrl),
      ]);
      setStatus(st);
      setMemories(listRes.memories);
      setSummaries(sumRes.summaries);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError
          ? err.message
          : 'Could not load saved memories from the local backend.',
      );
    } finally {
      setLoading(false);
    }
  }, [backendOnline, backendBaseUrl, projectFilter]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const updateMemConfig = (patch: Partial<typeof DEFAULT_MEM_CONFIG>) => {
    const next = { ...memCfg, ...patch };
    onUpdateSettings({
      ...settings,
      memory: next,
    });
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!backendOnline) return;
    const q = searchQuery.trim();
    if (!q) {
      setSearchResults(null);
      return;
    }
    setSearching(true);
    setErrorMsg(null);
    try {
      const res = await sayronApi.searchMemories(
        {
          query: q,
          project_id: projectFilter || null,
          include_global: true,
          semantic_enabled: memCfg.semanticSearchEnabled,
          limit: 20,
        },
        backendBaseUrl,
      );
      setSearchResults(res.results);
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : 'Memory search failed.');
    } finally {
      setSearching(false);
    }
  };

  const submitNewMemory = async (confirmReplace = false, replaceId?: string) => {
    if (!backendOnline) return;
    const content = conflictState?.payload.content ?? newContent.trim();
    if (!content) {
      setErrorMsg('Please enter memory content before saving.');
      return;
    }
    const scope = conflictState?.payload.scope ?? newScope;
    const category = conflictState?.payload.category ?? newCategory;
    const memory_key = conflictState?.payload.memory_key ?? newKey.trim();
    const project_id =
      scope === 'project'
        ? (conflictState?.payload.project_id ?? (newProjectId || projects[0]?.id || null))
        : null;

    if (scope === 'project' && !project_id) {
      setErrorMsg('Create or select a project first to save a project-specific memory.');
      return;
    }

    setSaving(true);
    setErrorMsg(null);
    setFeedbackMsg(null);
    try {
      await sayronApi.createMemory(
        {
          content,
          scope,
          category,
          memory_key,
          project_id,
          confirm_replace: confirmReplace,
          replace_conflicting_id: replaceId ?? null,
        },
        backendBaseUrl,
      );
      setNewContent('');
      setNewKey('');
      setConflictState(null);
      setFeedbackMsg(
        confirmReplace
          ? 'Conflicting memory updated and previous version saved to history.'
          : 'Memory saved to local SQLite.',
      );
      setSearchResults(null);
      await loadAll();
    } catch (err) {
      if (
        err instanceof ApiClientError &&
        err.status === 409 &&
        err.detail?.conflicting_memory
      ) {
        setConflictState({
          message: err.message,
          existing: err.detail.conflicting_memory,
          payload: { content, scope, category, memory_key, project_id },
        });
      } else {
        setErrorMsg(err instanceof ApiClientError ? err.message : 'Failed to save memory.');
      }
    } finally {
      setSaving(false);
    }
  };

  const handleSaveEdit = async (memoryId: string) => {
    if (!backendOnline) return;
    setErrorMsg(null);
    setFeedbackMsg(null);
    try {
      await sayronApi.updateMemory(
        memoryId,
        {
          content: editContent.trim(),
          category: editCategory,
          change_reason: 'user_edit',
        },
        backendBaseUrl,
      );
      setEditingId(null);
      setFeedbackMsg('Memory updated; previous wording recorded in history.');
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : 'Failed to update memory.');
    }
  };

  const handleApprove = async (memoryId: string) => {
    if (!backendOnline) return;
    setErrorMsg(null);
    try {
      await sayronApi.approveMemorySuggestion(memoryId, false, backendBaseUrl);
      setFeedbackMsg('Suggested memory approved and activated.');
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : 'Could not approve suggestion.');
    }
  };

  const handleDelete = async (memoryId: string) => {
    if (!backendOnline) return;
    setErrorMsg(null);
    try {
      await sayronApi.deleteMemory(memoryId, backendBaseUrl);
      setFeedbackMsg('Memory deleted.');
      setSearchResults((prev) => (prev ? prev.filter((item) => item.id !== memoryId) : null));
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : 'Failed to delete memory.');
    }
  };

  const handleToggleHistory = async (memoryId: string) => {
    if (openHistoryId === memoryId) {
      setOpenHistoryId(null);
      return;
    }
    setOpenHistoryId(memoryId);
    if (!historyMap[memoryId] && backendOnline) {
      try {
        const res = await sayronApi.getMemoryHistory(memoryId, backendBaseUrl);
        setHistoryMap((prev) => ({ ...prev, [memoryId]: res.history }));
      } catch (err) {
        setErrorMsg(err instanceof ApiClientError ? err.message : 'Could not load history.');
      }
    }
  };

  const handleClearAll = async () => {
    if (!backendOnline) return;
    setClearing(true);
    setErrorMsg(null);
    try {
      const res = await sayronApi.clearMemories(projectFilter || undefined, backendBaseUrl);
      setConfirmClearAll(false);
      setSearchResults(null);
      setFeedbackMsg(
        `Cleared ${res.deleted_count} memor${res.deleted_count === 1 ? 'y' : 'ies'}${
          projectFilter ? ' in selected project' : ''
        }.`,
      );
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : 'Failed to clear memories.');
    } finally {
      setClearing(false);
    }
  };

  const displayedItems: Array<MemoryRecord | MemorySearchResult> = searchResults ?? memories;
  const projectNameById = new Map(projects.map((p) => [p.id, p.name]));

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold tracking-tight text-ink flex items-center gap-2">
            <Brain className="w-5 h-5 text-[#087F5B] dark:text-[#66D1A8]" />
            Memory Management
          </h2>
          <p className="text-xs text-ink-secondary leading-relaxed mt-1">
            Control persistent long-term, preference, project, and conversation summary memory.
            API keys, passwords, and Privacy Session chats are strictly blocked from memory.
          </p>
        </div>
        {backendOnline && (
          <button
            type="button"
            onClick={() => void loadAll()}
            disabled={loading}
            className="btn-outline inline-flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer shrink-0"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        )}
      </div>

      {!backendOnline && (
        <div
          role="status"
          className="p-4 rounded-xl border border-amber-500/30 bg-amber-500/5 text-xs space-y-1.5"
        >
          <div className="flex items-center gap-2 font-semibold text-amber-800 dark:text-amber-300">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            Local Windows backend offline — persistent memory unavailable
          </div>
          <p className="text-ink-secondary leading-relaxed">
            In web/mobile Preview without the local FastAPI + SQLite backend connected, saved
            memories cannot be read or persisted. Preferences below apply when connected to your
            Windows Desktop backend.
          </p>
        </div>
      )}

      {errorMsg && (
        <div className="p-3 rounded-xl border border-rose-500/30 bg-rose-500/5 text-xs text-rose-700 dark:text-rose-300 flex items-start justify-between gap-2">
          <span>{errorMsg}</span>
          <button
            type="button"
            onClick={() => setErrorMsg(null)}
            className="shrink-0 opacity-70 hover:opacity-100 cursor-pointer"
            aria-label="Dismiss error"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {feedbackMsg && (
        <div className="p-3 rounded-xl border border-[#087F5B]/30 bg-[#087F5B]/5 text-xs text-[#087F5B] dark:text-[#66D1A8] flex items-start justify-between gap-2">
          <span>{feedbackMsg}</span>
          <button
            type="button"
            onClick={() => setFeedbackMsg(null)}
            className="shrink-0 opacity-70 hover:opacity-100 cursor-pointer"
            aria-label="Dismiss notice"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {/* Summary metrics strip when online */}
      {backendOnline && status && (
        <div className="grid grid-cols-3 gap-3">
          <div className="p-3 rounded-xl border border-line bg-surface">
            <div className="text-[11px] text-ink-muted">Active Memories</div>
            <div className="text-lg font-semibold text-ink tabular-nums">{status.active_count}</div>
          </div>
          <div className="p-3 rounded-xl border border-line bg-surface">
            <div className="text-[11px] text-ink-muted">Pending Approval</div>
            <div className="text-lg font-semibold text-ink tabular-nums">
              {status.pending_approval_count}
            </div>
          </div>
          <div className="p-3 rounded-xl border border-line bg-surface">
            <div className="text-[11px] text-ink-muted">Saved Summaries</div>
            <div className="text-lg font-semibold text-ink tabular-nums">{status.summary_count}</div>
          </div>
        </div>
      )}

      {/* Settings toggles */}
      <div className="divide-y divide-line border-t border-b border-line">
        <div className="py-3.5 flex items-center justify-between gap-4">
          <div className="space-y-0.5 max-w-md">
            <div className="text-sm font-medium text-ink">Enable Memory</div>
            <p className="text-xs text-ink-secondary">
              Allow SAYRON to store approved memories and retrieve relevant context across chats.
            </p>
          </div>
          <MemoryToggle
            checked={memCfg.enabled}
            onChange={(enabled) => updateMemConfig({ enabled })}
            label="Enable Memory"
          />
        </div>

        <div className="py-3.5 flex items-center justify-between gap-4">
          <div className="space-y-0.5 max-w-md">
            <div className="text-sm font-medium text-ink">Auto-suggest useful memories</div>
            <p className="text-xs text-ink-secondary">
              Detect preferences and project decisions and ask before saving (never saves silently).
            </p>
          </div>
          <MemoryToggle
            checked={memCfg.autoSuggest}
            onChange={(autoSuggest) => updateMemConfig({ autoSuggest })}
            label="Auto-suggest useful memories"
          />
        </div>

        <div className="py-3.5 flex items-center justify-between gap-4">
          <div className="space-y-0.5 max-w-md">
            <div className="text-sm font-medium text-ink">Isolated Project Memory</div>
            <p className="text-xs text-ink-secondary">
              Keep each project&apos;s goals, decisions, and pending tasks strictly separated.
            </p>
          </div>
          <MemoryToggle
            checked={memCfg.allowProjectMemory}
            onChange={(allowProjectMemory) => updateMemConfig({ allowProjectMemory })}
            label="Isolated Project Memory"
          />
        </div>

        <div className="py-3.5 flex items-center justify-between gap-4">
          <div className="space-y-0.5 max-w-md">
            <div className="text-sm font-medium text-ink">Conversation continuity summaries</div>
            <p className="text-xs text-ink-secondary">
              Include reviewable conversation summaries on ongoing chats (skipped on Fresh Start).
            </p>
          </div>
          <MemoryToggle
            checked={memCfg.allowConversationContinuity}
            onChange={(allowConversationContinuity) =>
              updateMemConfig({ allowConversationContinuity })
            }
            label="Conversation continuity summaries"
          />
        </div>

        <div className="py-3.5 flex items-center justify-between gap-4">
          <div className="space-y-0.5 max-w-md">
            <div className="text-sm font-medium text-ink">Semantic similarity ranking</div>
            <p className="text-xs text-ink-secondary">
              Combine offline keyword + semantic similarity scoring (falls back to keywords when off).
            </p>
          </div>
          <MemoryToggle
            checked={memCfg.semanticSearchEnabled}
            onChange={(semanticSearchEnabled) => updateMemConfig({ semanticSearchEnabled })}
            label="Semantic similarity ranking"
          />
        </div>

        <div className="py-3.5 flex items-center justify-between gap-4">
          <div className="space-y-0.5 max-w-md">
            <div className="text-sm font-medium text-ink">Allow reading memory in Privacy Session</div>
            <p className="text-xs text-ink-secondary">
              OFF by default. Privacy Session chats can never save or log new memories regardless.
            </p>
          </div>
          <MemoryToggle
            checked={memCfg.allowInPrivacySession}
            onChange={(allowInPrivacySession) => updateMemConfig({ allowInPrivacySession })}
            label="Allow reading memory in Privacy Session"
          />
        </div>
      </div>

      {/* Add Memory Form */}
      <section className="p-4 rounded-xl border border-line bg-surface space-y-3">
        <div className="text-sm font-medium text-ink flex items-center gap-1.5">
          <Plus className="w-4 h-4 text-[#087F5B] dark:text-[#66D1A8]" />
          Add Memory
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
          <select
            value={newScope}
            onChange={(e) => setNewScope(e.target.value as MemoryScope)}
            disabled={!backendOnline}
            className="sayron-input px-3 py-1.5 text-xs"
          >
            {SCOPE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          <select
            value={newCategory}
            onChange={(e) => setNewCategory(e.target.value as MemoryCategory)}
            disabled={!backendOnline}
            className="sayron-input px-3 py-1.5 text-xs"
          >
            {CATEGORY_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          <input
            type="text"
            value={newKey}
            onChange={(e) => setNewKey(e.target.value)}
            disabled={!backendOnline}
            placeholder="Optional key (e.g. preferred_language)"
            className="sayron-input px-3 py-1.5 text-xs"
          />
        </div>
        {newScope === 'project' && (
          <select
            value={newProjectId}
            onChange={(e) => setNewProjectId(e.target.value)}
            disabled={!backendOnline}
            className="sayron-input w-full sm:w-72 px-3 py-1.5 text-xs"
          >
            <option value="">Select project…</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        )}
        <textarea
          rows={2}
          value={newContent}
          onChange={(e) => setNewContent(e.target.value)}
          disabled={!backendOnline}
          placeholder="Example: Prefer concise Bengali explanations with code examples."
          className="sayron-input w-full px-3 py-2 text-xs resize-none"
        />
        <div className="flex justify-end">
          <button
            type="button"
            disabled={!backendOnline || saving || !newContent.trim()}
            onClick={() => void submitNewMemory(false)}
            className="btn-primary inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs cursor-pointer disabled:opacity-50"
          >
            {saving && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Save Memory
          </button>
        </div>

        {conflictState && (
          <div className="p-3 rounded-lg border border-amber-500/40 bg-amber-500/10 space-y-2 text-xs">
            <div className="font-semibold text-amber-800 dark:text-amber-300">
              Conflicting memory detected
            </div>
            <p className="text-ink-secondary">{conflictState.message}</p>
            <div className="p-2 rounded bg-surface border border-line text-ink">
              <span className="text-[11px] text-ink-muted block mb-0.5">Existing record:</span>
              {conflictState.existing.content}
            </div>
            <div className="flex items-center gap-2 justify-end">
              <button
                type="button"
                onClick={() => setConflictState(null)}
                className="btn-outline px-3 py-1.5 text-xs cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => void submitNewMemory(true, conflictState.existing.id)}
                className="btn-primary px-3 py-1.5 text-xs cursor-pointer"
              >
                Replace &amp; Save History
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Search + Project Filter + Saved List */}
      <section className="space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-center gap-2">
          <form onSubmit={(e) => void handleSearch(e)} className="flex-1 flex gap-2">
            <div className="relative flex-1">
              <Search className="w-3.5 h-3.5 text-ink-muted absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value);
                  if (!e.target.value.trim()) setSearchResults(null);
                }}
                disabled={!backendOnline}
                placeholder="Search memories (English or বাংলা)…"
                className="sayron-input w-full pl-8 pr-3 py-1.5 text-xs"
              />
            </div>
            <button
              type="submit"
              disabled={!backendOnline || searching}
              className="btn-secondary px-3 py-1.5 text-xs cursor-pointer shrink-0"
            >
              {searching ? 'Searching…' : 'Search'}
            </button>
          </form>

          <select
            value={projectFilter}
            onChange={(e) => setProjectFilter(e.target.value)}
            disabled={!backendOnline}
            className="sayron-input px-3 py-1.5 text-xs sm:w-44"
          >
            <option value="">All scopes</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                Project: {p.name}
              </option>
            ))}
          </select>

          {backendOnline && (
            confirmClearAll ? (
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  disabled={clearing}
                  onClick={() => void handleClearAll()}
                  className="px-2.5 py-1.5 rounded-lg bg-rose-600 text-white text-xs font-medium cursor-pointer"
                >
                  {clearing ? 'Clearing…' : 'Confirm Clear'}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmClearAll(false)}
                  className="btn-outline px-2.5 py-1.5 text-xs cursor-pointer"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                type="button"
                disabled={memories.length === 0}
                onClick={() => setConfirmClearAll(true)}
                className="btn-outline inline-flex items-center gap-1 px-2.5 py-1.5 text-xs text-rose-600 dark:text-rose-400 cursor-pointer disabled:opacity-40 shrink-0"
              >
                <Trash2 className="w-3.5 h-3.5" />
                Clear All
              </button>
            )
          )}
        </div>

        <div className="space-y-2">
          {displayedItems.length === 0 ? (
            <div className="p-6 rounded-xl border border-line bg-surface text-center text-xs text-ink-muted">
              {backendOnline
                ? searchResults
                  ? 'No memories matched your search query.'
                  : 'No saved memories yet. Add one above or approve suggestions during chat.'
                : 'Connect the local Windows backend to view and manage saved memories.'}
            </div>
          ) : (
            displayedItems.map((item) => {
              const isResult = 'score' in item;
              const isEditing = editingId === item.id;
              const histOpen = openHistoryId === item.id;
              const histEntries = historyMap[item.id] ?? [];

              return (
                <div
                  key={item.id}
                  className="p-3.5 rounded-xl border border-line bg-surface space-y-2 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-mono text-ink-muted">
                      <span className="text-[#087F5B] dark:text-[#66D1A8]">{item.scope}</span>
                      <span>·</span>
                      <span>{item.category}</span>
                      {item.project_id && (
                        <>
                          <span>·</span>
                          <span>{projectNameById.get(item.project_id) ?? item.project_id}</span>
                        </>
                      )}
                      {item.status === 'pending_approval' && (
                        <>
                          <span>·</span>
                          <span className="text-amber-700 dark:text-amber-300">pending approval</span>
                        </>
                      )}
                      {isResult && (
                        <>
                          <span>·</span>
                          <span>
                            score {item.score.toFixed(2)} ({item.match_mode})
                          </span>
                        </>
                      )}
                    </div>

                    <div className="flex items-center gap-1">
                      {item.status === 'pending_approval' && (
                        <button
                          type="button"
                          onClick={() => void handleApprove(item.id)}
                          className="btn-secondary inline-flex items-center gap-1 px-2 py-1 text-[11px] cursor-pointer"
                        >
                          <Check className="w-3 h-3" />
                          Approve
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void handleToggleHistory(item.id)}
                        className="btn-outline p-1.5 cursor-pointer"
                        title="View edit history"
                      >
                        <History className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingId(item.id);
                          setEditContent(item.content);
                          setEditCategory(item.category);
                        }}
                        className="btn-outline p-1.5 cursor-pointer"
                        title="Edit memory"
                      >
                        <Pencil className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDelete(item.id)}
                        className="btn-outline p-1.5 text-rose-600 dark:text-rose-400 cursor-pointer"
                        title="Delete memory"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>

                  {isEditing ? (
                    <div className="space-y-2">
                      <textarea
                        rows={2}
                        value={editContent}
                        onChange={(e) => setEditContent(e.target.value)}
                        className="sayron-input w-full px-2.5 py-1.5 text-xs"
                      />
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <select
                          value={editCategory}
                          onChange={(e) => setEditCategory(e.target.value as MemoryCategory)}
                          className="sayron-input px-2.5 py-1 text-xs"
                        >
                          {CATEGORY_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => setEditingId(null)}
                            className="btn-outline px-2.5 py-1 text-xs cursor-pointer"
                          >
                            Cancel
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleSaveEdit(item.id)}
                            className="btn-primary px-2.5 py-1 text-xs cursor-pointer"
                          >
                            Save
                          </button>
                        </div>
                      </div>
                    </div>
                  ) : (
                    <p className="text-ink leading-relaxed">{item.content}</p>
                  )}

                  <div className="text-[11px] text-ink-muted font-mono">
                    Source: {item.source_type}
                    {item.memory_key ? ` · key: ${item.memory_key}` : ''} · Updated{' '}
                    {new Date(item.updated_at).toLocaleString()}
                  </div>

                  {histOpen && (
                    <div className="pt-2 border-t border-line space-y-1.5">
                      <div className="text-[11px] font-medium text-ink-secondary">
                        Revision History
                      </div>
                      {histEntries.length === 0 ? (
                        <p className="text-[11px] text-ink-muted">No previous versions recorded.</p>
                      ) : (
                        histEntries.map((h) => (
                          <div
                            key={h.id}
                            className="p-2 rounded border border-line bg-surface-muted/40 text-[11px] space-y-0.5"
                          >
                            <div className="text-ink-muted font-mono">
                              {h.change_reason} · {new Date(h.created_at).toLocaleString()}
                            </div>
                            <div className="text-ink-secondary line-through">{h.previous_content}</div>
                            <div className="text-ink">{h.new_content}</div>
                          </div>
                        ))
                      )}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </div>
      </section>

      {/* Reviewable Conversation Summaries */}
      {backendOnline && (
        <section className="space-y-2.5">
          <h3 className="text-sm font-medium text-ink">
            Conversation Summaries ({summaries.length})
          </h3>
          {summaries.length === 0 ? (
            <p className="text-xs text-ink-muted">
              No compressed conversation summaries stored yet.
            </p>
          ) : (
            <div className="space-y-2">
              {summaries.map((s) => (
                <div
                  key={s.conversation_id}
                  className="p-3.5 rounded-xl border border-line bg-surface text-xs space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2 text-[11px] font-mono text-ink-muted">
                    <span>{s.message_count} messages compressed</span>
                    <span>{new Date(s.updated_at).toLocaleString()}</span>
                  </div>
                  <p className="text-ink leading-relaxed">{s.summary}</p>
                  {s.key_decisions.length > 0 && (
                    <div className="text-[11px] text-ink-secondary">
                      <span className="font-medium text-ink">Decisions:</span>{' '}
                      {s.key_decisions.join(' · ')}
                    </div>
                  )}
                  {s.unresolved_tasks.length > 0 && (
                    <div className="text-[11px] text-ink-secondary">
                      <span className="font-medium text-ink">Open tasks:</span>{' '}
                      {s.unresolved_tasks.join(' · ')}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
