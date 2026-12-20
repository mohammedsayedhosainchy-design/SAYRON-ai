import { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FileText,
  Film,
  FolderKanban,
  FolderOpen,
  Image as ImageIcon,
  Music,
  PanelLeftOpen,
  Copy,
  Play,
  Plus,
  Search,
  ShieldAlert,
  Square,
  Trash2,
  Workflow,
  XCircle,
} from 'lucide-react';
import { sayronApi } from '../services/api';
import { formatFileSize } from '../services/storage';
import type {
  AgentTask,
  AgentTimelineEvent,
  BackendActivityEntry,
  BackendFileAttachment,
  SystemEvent,
  WorkflowApproval,
  WorkflowDefinition,
  WorkflowRun,
  WorkflowStatusResponse,
  WorkflowTemplate,
} from '../types/api';
import type { AttachmentItem, Conversation, ProjectItem } from '../types/app';

interface CommonHeaderProps {
  title: string;
  subtitle: string;
  sidebarOpen: boolean;
  onOpenSidebar: () => void;
  action?: React.ReactNode;
}

function ViewHeader({ title, subtitle, sidebarOpen, onOpenSidebar, action }: CommonHeaderProps) {
  return (
    <header className="h-14 px-4 sm:px-6 flex items-center justify-between gap-4 border-b border-line bg-surface shrink-0">
      <div className="flex items-center gap-3 min-w-0">
        {!sidebarOpen && (
          <button
            type="button"
            onClick={onOpenSidebar}
            title="Open sidebar (Ctrl+B)"
            aria-label="Open sidebar"
            className="p-1.5 rounded-md text-ink-secondary hover:text-ink hover:bg-brand-soft transition-colors cursor-pointer shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/40"
          >
            <PanelLeftOpen className="w-4 h-4" />
          </button>
        )}
        <div className="flex items-baseline gap-3 min-w-0">
          <h1 className="text-sm font-semibold tracking-tight text-ink truncate">
            {title}
          </h1>
          <span className="hidden md:inline text-xs text-ink-secondary truncate">
            {subtitle}
          </span>
        </div>
      </div>
      {action}
    </header>
  );
}

interface AttachmentWithSource extends AttachmentItem {
  conversationId: string;
  conversationTitle: string;
}

function collectAttachments(conversations: Conversation[]): AttachmentWithSource[] {
  const items: AttachmentWithSource[] = [];
  for (const conv of conversations) {
    for (const msg of conv.messages) {
      for (const att of msg.attachments ?? []) {
        items.push({
          ...att,
          conversationId: conv.id,
          conversationTitle: conv.title,
        });
      }
    }
  }
  return items.sort((a, b) => b.addedAt.localeCompare(a.addedAt));
}

interface ProjectsViewProps {
  sidebarOpen: boolean;
  onOpenSidebar: () => void;
  projects: ProjectItem[];
  onCreateProject: (name: string, description: string) => void;
  onDeleteProject: (id: string) => void;
}

export function ProjectsView({
  sidebarOpen,
  onOpenSidebar,
  projects,
  onCreateProject,
  onDeleteProject,
}: ProjectsViewProps) {
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) return;
    onCreateProject(trimmed, description.trim());
    setName('');
    setDescription('');
    setCreating(false);
  };

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full bg-app text-ink">
      <ViewHeader
        title="Projects"
        subtitle="Organized local workspaces"
        sidebarOpen={sidebarOpen}
        onOpenSidebar={onOpenSidebar}
        action={
          <button
            type="button"
            onClick={() => setCreating((prev) => !prev)}
            className="btn-primary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer whitespace-nowrap shrink-0"
          >
            <Plus className="w-3.5 h-3.5" />
            New Project
          </button>
        }
      />

      <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-8">
        <div className="max-w-4xl mx-auto space-y-6">
          {creating && (
            <form
              onSubmit={handleSubmit}
              className="p-4 rounded-xl border border-line bg-surface space-y-3"
            >
              <div className="space-y-1">
                <label htmlFor="project-name" className="text-xs font-medium text-ink">
                  Project name
                </label>
                <input
                  id="project-name"
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g., OSBD Client Campaign"
                  required
                  autoFocus
                  className="sayron-input w-full px-3 py-2 text-sm"
                />
              </div>
              <div className="space-y-1">
                <label htmlFor="project-desc" className="text-xs font-medium text-ink">
                  Description (optional)
                </label>
                <input
                  id="project-desc"
                  type="text"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Brief workspace note"
                  className="sayron-input w-full px-3 py-2 text-sm"
                />
              </div>
              <div className="flex items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => setCreating(false)}
                  className="btn-secondary px-3 py-1.5 text-xs cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="btn-primary px-3 py-1.5 text-xs cursor-pointer"
                >
                  Save Project
                </button>
              </div>
            </form>
          )}

          {projects.length === 0 ? (
            <div className="py-20 text-center space-y-2.5">
              <FolderKanban className="w-8 h-8 mx-auto text-brand-accent stroke-[1.5]" />
              <h2 className="text-base font-medium text-ink">
                No projects yet
              </h2>
              <p className="text-sm text-ink-secondary max-w-md mx-auto">
                Create a local project to organize upcoming work. SQLite sync and folder isolation
                connect in Stages 3 and 7.
              </p>
            </div>
          ) : (
            <div className="border border-line bg-surface rounded-xl divide-y divide-line overflow-hidden">
              {projects.map((project) => (
                <div
                  key={project.id}
                  className="px-4 py-3.5 flex items-center justify-between gap-4 hover:bg-surface-hover transition-colors"
                >
                  <div className="min-w-0 space-y-0.5">
                    <div className="text-sm font-medium text-ink truncate">
                      {project.name}
                    </div>
                    <div className="text-xs text-ink-secondary truncate">
                      {project.description || 'Local workspace'}
                      <span aria-hidden="true" className="mx-1.5">·</span>
                      <span className="tabular-nums font-mono text-ink-muted">
                        {new Date(project.createdAt).toLocaleDateString()}
                      </span>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => onDeleteProject(project.id)}
                    title={`Delete ${project.name}`}
                    aria-label={`Delete project ${project.name}`}
                    className="p-1.5 rounded-md text-ink-muted hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/40 transition-colors cursor-pointer shrink-0"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

interface FilesCollectionViewProps {
  mode: 'media' | 'files';
  sidebarOpen: boolean;
  onOpenSidebar: () => void;
  conversations: Conversation[];
  managedFiles: BackendFileAttachment[];
  backendConnected: boolean;
  onOpenConversation: (id: string) => void;
  onDeleteManagedFile: (fileId: string) => void;
}

export function FilesCollectionView({
  mode,
  sidebarOpen,
  onOpenSidebar,
  conversations,
  managedFiles,
  backendConnected,
  onOpenConversation,
  onDeleteManagedFile,
}: FilesCollectionViewProps) {
  const [filterText, setFilterText] = useState('');
  const [inspectingId, setInspectingId] = useState<string | null>(null);
  const [inspectedSummary, setInspectedSummary] = useState<{
    fileId: string;
    name: string;
    status: string;
    text: string;
    warnings: string[];
  } | null>(null);

  const handleInspectFile = async (fileId: string, name: string) => {
    setInspectingId(fileId);
    try {
      const res = await sayronApi.summarizeManagedFile(fileId);
      setInspectedSummary({
        fileId,
        name,
        status: res.status,
        text: res.summary || res.answer || 'No extractable text found.',
        warnings: res.warnings || [],
      });
    } catch (err) {
      setInspectedSummary({
        fileId,
        name,
        status: 'error',
        text: err instanceof Error ? err.message : 'Could not inspect file.',
        warnings: [],
      });
    } finally {
      setInspectingId(null);
    }
  };

  const items = useMemo(() => {
    const source: AttachmentWithSource[] =
      backendConnected
        ? managedFiles.map((f) => ({
            id: f.id,
            name: f.original_name || f.name,
            sizeBytes: f.size_bytes,
            mimeType: f.mime_type,
            kind: f.kind,
            addedAt: f.created_at || f.added_at || new Date().toISOString(),
            conversationId: f.conversation_id ?? '',
            conversationTitle: f.conversation_title ?? 'Managed upload',
            managedInBackend: true,
          }))
        : collectAttachments(conversations);
    const scoped =
      mode === 'media'
        ? source.filter((item) => item.kind === 'image' || item.kind === 'video' || item.kind === 'audio')
        : source;
    const query = filterText.trim().toLowerCase();
    if (!query) return scoped;
    return scoped.filter(
      (item) =>
        item.name.toLowerCase().includes(query) ||
        item.conversationTitle.toLowerCase().includes(query),
    );
  }, [conversations, managedFiles, backendConnected, mode, filterText]);

  const title = mode === 'media' ? 'Media Library' : 'My Files';
  const subtitle =
    mode === 'media'
      ? 'Images, video, and audio in managed storage'
      : 'Managed files stored safely by SAYRON';
  const EmptyIcon = mode === 'media' ? ImageIcon : FolderOpen;

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full bg-app text-ink">
      <ViewHeader
        title={title}
        subtitle={subtitle}
        sidebarOpen={sidebarOpen}
        onOpenSidebar={onOpenSidebar}
      />

      <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-8">
        <div className="max-w-4xl mx-auto space-y-5">
          {(conversations.length > 0 || managedFiles.length > 0) && (
            <div className="relative max-w-sm">
              <Search
                aria-hidden="true"
                className="w-3.5 h-3.5 text-ink-muted absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
              />
              <input
                type="text"
                value={filterText}
                onChange={(e) => setFilterText(e.target.value)}
                placeholder={`Filter ${mode === 'media' ? 'media' : 'files'}…`}
                className="sayron-input w-full pl-8 pr-3 py-1.5 text-xs"
              />
            </div>
          )}

          {items.length === 0 ? (
            <div className="py-20 text-center space-y-2.5">
              <EmptyIcon className="w-8 h-8 mx-auto text-brand-accent stroke-[1.5]" />
              <h2 className="text-base font-medium text-ink">
                {mode === 'media' ? 'No media items yet' : 'No attached files yet'}
              </h2>
              <p className="text-sm text-ink-secondary max-w-md mx-auto">
                {mode === 'media'
                  ? 'Images, audio, and video attached in conversations appear here with local FFmpeg processing when the backend is connected.'
                  : 'Files attached to messages are indexed here with document extraction, search, and comparison when the backend is connected.'}
              </p>
            </div>
          ) : (
            <div className="border border-line bg-surface rounded-xl overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-line bg-surface-muted text-ink-secondary">
                  <tr>
                    <th className="py-2.5 px-4 font-medium">Name</th>
                    <th className="py-2.5 px-4 font-medium hidden sm:table-cell">Source</th>
                    <th className="py-2.5 px-4 font-medium text-right">Size</th>
                    {backendConnected && (
                      <th className="py-2.5 px-3 font-medium w-12 text-right" aria-label="Actions" />
                    )}
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {items.map((item) => {
                    const Icon =
                      item.kind === 'image'
                        ? ImageIcon
                        : item.kind === 'video'
                        ? Film
                        : item.kind === 'audio'
                        ? Music
                        : FileText;
                    return (
                      <tr
                        key={item.id}
                        className="hover:bg-surface-hover transition-colors"
                      >
                        <td className="py-2.5 px-4">
                          <div className="flex items-center gap-2 font-medium text-ink">
                            <Icon className="w-3.5 h-3.5 text-brand-accent shrink-0" />
                            <span className="truncate max-w-[260px]">{item.name}</span>
                          </div>
                        </td>
                        <td className="py-2.5 px-4 hidden sm:table-cell">
                          {item.conversationId ? (
                            <button
                              type="button"
                              onClick={() => onOpenConversation(item.conversationId)}
                              className="text-ink-secondary hover:text-brand-soft-text underline-offset-2 hover:underline truncate max-w-[220px] cursor-pointer"
                            >
                              {item.conversationTitle}
                            </button>
                          ) : (
                            <span className="text-ink-muted">
                              {item.conversationTitle}
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 px-4 text-right font-mono tabular-nums text-ink-secondary">
                          {formatFileSize(item.sizeBytes)}
                        </td>
                        {backendConnected && (
                          <td className="py-2.5 px-3 text-right whitespace-nowrap">
                            {mode === 'files' && (
                              <button
                                type="button"
                                onClick={() => void handleInspectFile(item.id, item.name)}
                                disabled={inspectingId === item.id}
                                className="px-2 py-1 mr-1 rounded text-[11px] font-medium text-brand-soft-text hover:bg-brand-soft transition-colors cursor-pointer disabled:opacity-50"
                              >
                                {inspectingId === item.id ? 'Reading…' : 'Inspect'}
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => onDeleteManagedFile(item.id)}
                              title={`Delete managed file ${item.name}`}
                              aria-label={`Delete managed file ${item.name}`}
                              className="p-1 rounded text-ink-muted hover:text-rose-600 dark:hover:text-rose-400 cursor-pointer"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </td>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {inspectedSummary && (
            <div className="p-4 rounded-xl border border-line bg-surface space-y-2 text-xs">
              <div className="flex items-center justify-between gap-2">
                <div className="font-medium text-ink truncate">
                  {inspectedSummary.name} · <span className="font-mono text-ink-secondary">{inspectedSummary.status}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setInspectedSummary(null)}
                  className="text-ink-muted hover:text-ink cursor-pointer"
                >
                  Close
                </button>
              </div>
              <pre className="whitespace-pre-wrap font-sans text-ink-secondary leading-relaxed max-h-48 overflow-y-auto">
                {inspectedSummary.text}
              </pre>
              {inspectedSummary.warnings.length > 0 && (
                <p className="text-[11px] text-amber-700 dark:text-amber-300">
                  {inspectedSummary.warnings.join(' · ')}
                </p>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export function AutomationsView({
  sidebarOpen,
  onOpenSidebar,
  backendConnected = false,
  backendBaseUrl,
  privacySessionActive = false,
  activeFocusCategory = null,
}: {
  sidebarOpen: boolean;
  onOpenSidebar: () => void;
  backendConnected?: boolean;
  backendBaseUrl?: string;
  privacySessionActive?: boolean;
  activeFocusCategory?: string | null;
}) {
  const [status, setStatus] = useState<WorkflowStatusResponse | null>(null);
  const [workflows, setWorkflows] = useState<WorkflowDefinition[]>([]);
  const [templates, setTemplates] = useState<WorkflowTemplate[]>([]);
  const [runs, setRuns] = useState<WorkflowRun[]>([]);
  const [approvals, setApprovals] = useState<WorkflowApproval[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [prompt, setPrompt] = useState('');
  const [renameDraft, setRenameDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const selected = useMemo(
    () => workflows.find((w) => w.workflow_id === selectedId) ?? workflows[0] ?? null,
    [workflows, selectedId],
  );

  const refresh = async () => {
    if (!backendConnected) return;
    try {
      const [stRes, wfRes, tplRes, runRes, apprRes] = await Promise.all([
        sayronApi.getWorkflowStatus(backendBaseUrl),
        sayronApi.listWorkflows(
          {
            focus_category: activeFocusCategory ?? undefined,
            privacy_session: privacySessionActive,
          },
          backendBaseUrl,
        ),
        sayronApi.listWorkflowTemplates(backendBaseUrl),
        sayronApi.listWorkflowRuns(undefined, privacySessionActive, backendBaseUrl),
        sayronApi.listWorkflowApprovals(true, privacySessionActive, backendBaseUrl),
      ]);
      setStatus(stRes.status);
      setWorkflows(wfRes.workflows);
      setTemplates(tplRes.templates);
      setRuns(runRes.runs);
      setApprovals(apprRes.approvals);
      if (!selectedId && wfRes.workflows.length > 0) {
        setSelectedId(wfRes.workflows[0].workflow_id);
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Unable to load workflows.');
    }
  };

  useEffect(() => {
    void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [backendConnected, backendBaseUrl, privacySessionActive, activeFocusCategory]);

  const handleCreateFromPrompt = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim() || !backendConnected) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await sayronApi.createWorkflowFromPrompt(
        {
          prompt: prompt.trim(),
          focus_category: activeFocusCategory,
          privacy_session: privacySessionActive,
        },
        backendBaseUrl,
      );
      setPrompt('');
      setSelectedId(res.workflow.workflow_id);
      await refresh();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Could not create workflow.');
    } finally {
      setBusy(false);
    }
  };

  const handleCreateFromTemplate = async (tpl: WorkflowTemplate) => {
    if (!backendConnected) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await sayronApi.createWorkflow(
        {
          name: tpl.name,
          description: tpl.description,
          steps: tpl.steps,
          variables: tpl.variables,
          focus_category: activeFocusCategory,
          privacy_session: privacySessionActive,
          source: 'template',
        },
        backendBaseUrl,
      );
      setSelectedId(res.workflow.workflow_id);
      await refresh();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Could not create workflow from template.');
    } finally {
      setBusy(false);
    }
  };

  const handleRun = async (wf: WorkflowDefinition) => {
    setBusy(true);
    setNotice(null);
    try {
      const res = await sayronApi.runWorkflow(
        wf.workflow_id,
        { privacy_session: wf.privacy_session },
        backendBaseUrl,
      );
      setNotice(`Run finished: ${formatAgentStatus(res.run.status)}`);
      await refresh();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Workflow run failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleRename = async (wf: WorkflowDefinition) => {
    const next = renameDraft.trim();
    if (!next) return;
    setBusy(true);
    try {
      await sayronApi.updateWorkflow(wf.workflow_id, { name: next, privacy_session: wf.privacy_session }, backendBaseUrl);
      setRenameDraft('');
      await refresh();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Rename failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleDuplicate = async (wf: WorkflowDefinition) => {
    setBusy(true);
    try {
      const res = await sayronApi.duplicateWorkflow(wf.workflow_id, wf.privacy_session, backendBaseUrl);
      setSelectedId(res.workflow.workflow_id);
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (wf: WorkflowDefinition) => {
    setBusy(true);
    try {
      await sayronApi.deleteWorkflow(wf.workflow_id, wf.privacy_session, backendBaseUrl);
      setSelectedId(null);
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const handleApproval = async (appr: WorkflowApproval, approved: boolean) => {
    setBusy(true);
    try {
      await sayronApi.resolveWorkflowApproval(
        appr.approval_id,
        approved,
        approved ? 'Approved in Automations view' : 'Rejected in Automations view',
        appr.privacy_session,
        backendBaseUrl,
      );
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const handleToggleEmergencyStop = async () => {
    setBusy(true);
    try {
      if (status?.emergency_stopped) {
        await sayronApi.resetWorkflowEmergencyStop(backendBaseUrl);
      } else {
        await sayronApi.emergencyStopWorkflows(backendBaseUrl);
      }
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const selectedRuns = useMemo(
    () => (selected ? runs.filter((r) => r.workflow_id === selected.workflow_id).slice(0, 8) : []),
    [runs, selected],
  );

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full bg-app text-ink">
      <ViewHeader
        title="Automations"
        subtitle="Multi-step workflows & foreground triggers"
        sidebarOpen={sidebarOpen}
        onOpenSidebar={onOpenSidebar}
        action={
          backendConnected ? (
            <button
              type="button"
              disabled={busy}
              onClick={handleToggleEmergencyStop}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                status?.emergency_stopped
                  ? 'bg-emerald-700/20 text-emerald-300 border border-emerald-500/40'
                  : 'bg-red-500/10 text-red-400 border border-red-500/30 hover:bg-red-500/20'
              }`}
            >
              {status?.emergency_stopped ? <Play className="w-3.5 h-3.5" /> : <Square className="w-3.5 h-3.5" />}
              {status?.emergency_stopped ? 'Reset Stop' : 'Emergency Stop'}
            </button>
          ) : undefined
        }
      />

      {!backendConnected ? (
        <div className="flex-1 overflow-y-auto px-4 sm:px-6 flex items-center justify-center">
          <div className="max-w-md text-center space-y-2.5 py-12">
            <Workflow className="w-8 h-8 mx-auto text-brand-accent stroke-[1.5]" />
            <h2 className="text-base font-medium text-ink">Backend offline</h2>
            <p className="text-sm text-ink-secondary leading-relaxed">
              Connect the local SAYRON backend to create, run, and manage multi-step workflows.
              Scheduled triggers are foreground-only and do not run when the backend is stopped.
            </p>
          </div>
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-5 space-y-5 max-w-6xl w-full mx-auto">
          <form onSubmit={handleCreateFromPrompt} className="flex gap-2">
            <input
              type="text"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Describe a workflow (e.g., Search project documents, summarize findings, and create a report)..."
              className="flex-1 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-muted focus:outline-none focus:ring-2 focus:ring-brand/40"
            />
            <button
              type="submit"
              disabled={busy || !prompt.trim()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-brand px-3.5 py-2 text-sm font-medium text-white hover:bg-brand-hover disabled:opacity-50 transition-colors cursor-pointer"
            >
              <Plus className="w-4 h-4" />
              Create
            </button>
          </form>

          {notice && (
            <div className="rounded-lg border border-line bg-surface px-3.5 py-2 text-xs text-ink-secondary">
              {notice}
            </div>
          )}

          {approvals.length > 0 && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3.5 space-y-2.5">
              <div className="flex items-center gap-2 text-xs font-medium text-amber-300">
                <ShieldAlert className="w-4 h-4" />
                Pending Approvals ({approvals.length})
              </div>
              {approvals.map((appr) => (
                <div key={appr.approval_id} className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-line bg-surface px-3 py-2">
                  <div className="min-w-0">
                    <p className="text-xs font-medium text-ink truncate">{appr.summary}</p>
                    <p className="text-[11px] text-ink-secondary truncate">{appr.reason} · Risk: {appr.risk_level}</p>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleApproval(appr, true)}
                      className="rounded-md bg-brand px-2.5 py-1 text-xs font-medium text-white hover:bg-brand-hover cursor-pointer"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleApproval(appr, false)}
                      className="rounded-md border border-line px-2.5 py-1 text-xs text-ink-secondary hover:text-ink cursor-pointer"
                    >
                      Reject
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="space-y-3">
              <div className="rounded-lg border border-line bg-surface p-3 space-y-2">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary">
                  Workflows ({workflows.length})
                </h2>
                {workflows.length === 0 ? (
                  <p className="text-xs text-ink-muted py-2">No workflows yet. Describe one above or start from a template.</p>
                ) : (
                  <div className="space-y-1">
                    {workflows.map((wf) => {
                      const active = selected?.workflow_id === wf.workflow_id;
                      return (
                        <button
                          key={wf.workflow_id}
                          type="button"
                          onClick={() => setSelectedId(wf.workflow_id)}
                          className={`w-full text-left rounded-md px-2.5 py-2 text-xs transition-colors cursor-pointer ${
                            active
                              ? 'bg-brand-soft text-ink border border-brand/30'
                              : 'hover:bg-app text-ink-secondary border border-transparent'
                          }`}
                        >
                          <div className="font-medium text-ink truncate">{wf.name}</div>
                          <div className="text-[11px] text-ink-muted">
                            v{wf.version} · {wf.steps.length} steps · {wf.status}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="rounded-lg border border-line bg-surface p-3 space-y-2">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary">
                  Templates
                </h2>
                <div className="space-y-1.5">
                  {templates.map((tpl) => (
                    <button
                      key={tpl.template_id}
                      type="button"
                      disabled={busy}
                      onClick={() => void handleCreateFromTemplate(tpl)}
                      className="w-full text-left rounded-md border border-line px-2.5 py-2 hover:bg-brand-soft/60 transition-colors cursor-pointer"
                    >
                      <div className="text-xs font-medium text-ink">{tpl.name}</div>
                      <div className="text-[11px] text-ink-muted line-clamp-2">{tpl.description}</div>
                    </button>
                  ))}
                </div>
              </div>

              <p className="text-[11px] text-ink-muted px-1">
                {status?.scheduler.note ?? 'Triggers are foreground-only and run while SAYRON and the local backend are running.'}
                {privacySessionActive ? ' · Privacy Session: RAM-only.' : ''}
              </p>
            </div>

            <div className="lg:col-span-2 space-y-4">
              {selected ? (
                <>
                  <div className="rounded-lg border border-line bg-surface p-4 space-y-3">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0 space-y-1">
                        <h2 className="text-sm font-semibold text-ink">{selected.name}</h2>
                        <p className="text-xs text-ink-secondary">{selected.description || 'Multi-step workflow'}</p>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={busy || Boolean(status?.emergency_stopped)}
                          onClick={() => void handleRun(selected)}
                          className="inline-flex items-center gap-1 rounded-md bg-brand px-2.5 py-1.5 text-xs font-medium text-white hover:bg-brand-hover disabled:opacity-50 cursor-pointer"
                        >
                          <Play className="w-3.5 h-3.5" />
                          Run
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleDuplicate(selected)}
                          title="Duplicate workflow"
                          className="p-1.5 rounded-md border border-line text-ink-secondary hover:text-ink cursor-pointer"
                        >
                          <Copy className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleDelete(selected)}
                          title="Delete workflow"
                          className="p-1.5 rounded-md border border-line text-ink-secondary hover:text-red-400 cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>

                    <div className="flex gap-2">
                      <input
                        type="text"
                        value={renameDraft}
                        onChange={(e) => setRenameDraft(e.target.value)}
                        placeholder="Rename workflow..."
                        className="flex-1 rounded-md border border-line bg-app px-2.5 py-1 text-xs text-ink focus:outline-none focus:ring-1 focus:ring-brand/40"
                      />
                      <button
                        type="button"
                        disabled={busy || !renameDraft.trim()}
                        onClick={() => void handleRename(selected)}
                        className="rounded-md border border-line px-2.5 py-1 text-xs text-ink-secondary hover:text-ink disabled:opacity-50 cursor-pointer"
                      >
                        Rename
                      </button>
                    </div>

                    <div className="space-y-1.5 pt-1">
                      <h3 className="text-[11px] font-semibold uppercase tracking-wide text-ink-secondary">
                        Steps ({selected.steps.length})
                      </h3>
                      <div className="space-y-1.5">
                        {selected.steps.map((step, idx) => (
                          <div key={step.step_id} className="flex items-center justify-between gap-2 rounded-md border border-line bg-app px-3 py-2 text-xs">
                            <div className="min-w-0">
                              <span className="text-ink-muted mr-2">{idx + 1}.</span>
                              <span className="font-medium text-ink">{step.title}</span>
                              <span className="text-ink-muted ml-2">({step.node_type})</span>
                              {step.depends_on.length > 0 && (
                                <span className="text-[11px] text-ink-muted ml-2">after {step.depends_on.join(', ')}</span>
                              )}
                            </div>
                            <span className={`text-[11px] shrink-0 ${step.requires_approval ? 'text-amber-300' : 'text-ink-muted'}`}>
                              {step.requires_approval ? `Approval (${step.risk_level})` : step.risk_level}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>

                  <div className="rounded-lg border border-line bg-surface p-4 space-y-2.5">
                    <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary">
                      Execution History ({selectedRuns.length})
                    </h3>
                    {selectedRuns.length === 0 ? (
                      <p className="text-xs text-ink-muted">No runs recorded yet.</p>
                    ) : (
                      <div className="space-y-2">
                        {selectedRuns.map((run) => (
                          <div key={run.run_id} className="rounded-md border border-line bg-app p-2.5 space-y-1">
                            <div className="flex items-center justify-between text-xs">
                              <span className="font-medium text-ink">
                                {formatAgentStatus(run.status)} · {run.progress_pct}%
                              </span>
                              <span className="text-[11px] text-ink-muted">{run.trigger_type} · v{run.workflow_version}</span>
                            </div>
                            {run.error_message && (
                              <p className="text-[11px] text-red-400">{run.error_message}</p>
                            )}
                            <div className="space-y-0.5">
                              {run.step_results.map((sr) => (
                                <div key={sr.step_id} className="text-[11px] text-ink-secondary flex justify-between gap-2">
                                  <span className="truncate">{sr.step_id}: {sr.summary || sr.status}</span>
                                  <span className="shrink-0 text-ink-muted">{sr.status}</span>
                                </div>
                              ))}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </>
              ) : (
                <div className="rounded-lg border border-line bg-surface p-8 text-center text-xs text-ink-muted">
                  Select a workflow or create one from a natural-language prompt or template.
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

interface ActivityViewProps {
  sidebarOpen: boolean;
  onOpenSidebar: () => void;
  conversations: Conversation[];
  backendEvents: SystemEvent[];
  activityLogs: BackendActivityEntry[];
  backendConnected: boolean;
  backendBaseUrl?: string;
  privacySessionActive?: boolean;
}

function formatAgentStatus(status: string): string {
  return status.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

export function ActivityView({
  sidebarOpen,
  onOpenSidebar,
  conversations,
  backendEvents,
  activityLogs,
  backendConnected,
  backendBaseUrl,
  privacySessionActive = false,
}: ActivityViewProps) {
  const [agentTasks, setAgentTasks] = useState<AgentTask[]>([]);
  const [agentError, setAgentError] = useState<string | null>(null);
  const [expandedTaskId, setExpandedTaskId] = useState<string | null>(null);
  const [timelines, setTimelines] = useState<Record<string, AgentTimelineEvent[]>>({});
  const [loadingTimelineId, setLoadingTimelineId] = useState<string | null>(null);

  useEffect(() => {
    if (!backendConnected || privacySessionActive) {
      setAgentTasks([]);
      setAgentError(null);
      setExpandedTaskId(null);
      return;
    }
    let cancelled = false;
    setAgentError(null);
    void sayronApi
      .listAgentTasks({ limit: 30 }, backendBaseUrl)
      .then((res) => {
        if (!cancelled) setAgentTasks(res.tasks);
      })
      .catch((err) => {
        if (!cancelled) {
          setAgentError(
            err instanceof Error ? err.message : 'Unable to load agent execution history.',
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [backendConnected, backendBaseUrl, privacySessionActive]);

  const handleToggleTimeline = (taskId: string) => {
    if (expandedTaskId === taskId) {
      setExpandedTaskId(null);
      return;
    }
    setExpandedTaskId(taskId);
    if (!backendConnected || timelines[taskId]) return;
    setLoadingTimelineId(taskId);
    void sayronApi
      .getAgentTimeline(taskId, backendBaseUrl)
      .then((res) => {
        setTimelines((prev) => ({ ...prev, [taskId]: res.timeline }));
      })
      .catch(() => {
        setTimelines((prev) => ({ ...prev, [taskId]: [] }));
      })
      .finally(() => {
        setLoadingTimelineId((curr) => (curr === taskId ? null : curr));
      });
  };

  const localActivity = useMemo(() => {
    if (backendConnected && activityLogs.length > 0) {
      return activityLogs.map((entry) => ({
        id: `log-${entry.id}`,
        label: entry.event_type.replace(/_/g, ' '),
        detail: entry.message,
        time: entry.created_at,
      }));
    }
    const entries: Array<{ id: string; label: string; detail: string; time: string }> = [];
    for (const conv of conversations) {
      entries.push({
        id: `conv-${conv.id}`,
        label: conv.agentModeUsed ? 'Agent Mode prompt saved' : 'Conversation updated',
        detail: `${conv.title} · ${conv.messages.length} message${conv.messages.length === 1 ? '' : 's'}`,
        time: conv.updatedAt,
      });
    }
    return entries.sort((a, b) => b.time.localeCompare(a.time));
  }, [conversations, activityLogs, backendConnected]);

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full bg-app text-ink">
      <ViewHeader
        title="Tasks & Activity"
        subtitle="Real local session, agent execution history, and SQLite events"
        sidebarOpen={sidebarOpen}
        onOpenSidebar={onOpenSidebar}
      />

      <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-8">
        <div className="max-w-4xl mx-auto space-y-8">
          <section className="space-y-3">
            <div className="flex items-baseline justify-between gap-2">
              <h2 className="text-xs font-medium text-ink-secondary">
                Autonomous Agent Runs
              </h2>
              <span className="text-xs text-ink-muted">
                {privacySessionActive
                  ? 'Hidden in Privacy Session'
                  : backendConnected
                  ? `${agentTasks.length} recorded`
                  : 'Backend offline'}
              </span>
            </div>

            {privacySessionActive ? (
              <p className="border border-line bg-surface rounded-xl px-4 py-4 text-xs text-ink-secondary">
                Privacy Session is active. Temporary agent runs stay strictly in memory and are never persisted or shown in history.
              </p>
            ) : !backendConnected ? (
              <p className="border border-line bg-surface rounded-xl px-4 py-4 text-xs text-ink-secondary">
                Connect the local Windows backend to inspect persisted Autonomous Agent plans, approvals, and verification timelines.
              </p>
            ) : agentError ? (
              <p className="border border-red-500/30 bg-red-500/10 rounded-xl px-4 py-3 text-xs text-red-700 dark:text-red-300">
                {agentError}
              </p>
            ) : agentTasks.length === 0 ? (
              <p className="border border-line bg-surface rounded-xl px-4 py-4 text-xs text-ink-secondary">
                No Autonomous Agent runs recorded yet. Enable Agent Mode in Chat to create a plan.
              </p>
            ) : (
              <ul className="border border-line bg-surface rounded-xl divide-y divide-line overflow-hidden">
                {agentTasks.map((task) => {
                  const isOpen = expandedTaskId === task.task_id;
                  const events = timelines[task.task_id];
                  const isLoading = loadingTimelineId === task.task_id;
                  return (
                    <li key={task.task_id} className="text-xs">
                      <button
                        type="button"
                        onClick={() => handleToggleTimeline(task.task_id)}
                        aria-expanded={isOpen}
                        className="w-full px-4 py-3 flex items-center justify-between gap-3 text-left hover:bg-surface-hover transition-colors cursor-pointer"
                      >
                        <div className="flex items-start gap-2 min-w-0">
                          {isOpen ? (
                            <ChevronDown className="w-3.5 h-3.5 mt-0.5 shrink-0 text-ink-muted" />
                          ) : (
                            <ChevronRight className="w-3.5 h-3.5 mt-0.5 shrink-0 text-ink-muted" />
                          )}
                          <div className="min-w-0 space-y-0.5">
                            <div className="font-medium text-ink truncate">{task.goal}</div>
                            <div className="text-[11px] text-ink-muted flex flex-wrap items-center gap-2">
                              <span>{formatAgentStatus(task.status)}</span>
                              <span aria-hidden="true">·</span>
                              <span className="tabular-nums">{task.progress_pct}% verified</span>
                              {task.replan_count > 0 && (
                                <>
                                  <span aria-hidden="true">·</span>
                                  <span>{task.replan_count} replan{task.replan_count === 1 ? '' : 's'}</span>
                                </>
                              )}
                            </div>
                          </div>
                        </div>
                        <span className="font-mono tabular-nums text-[11px] text-ink-muted shrink-0">
                          {new Date(task.updated_at).toLocaleString()}
                        </span>
                      </button>

                      {isOpen && (
                        <div className="border-t border-line bg-surface-muted/40 px-4 py-3 space-y-2">
                          {task.error_message && (
                            <div className="text-[11px] text-red-700 dark:text-red-300">
                              Error: {task.error_message}
                            </div>
                          )}
                          {isLoading ? (
                            <p className="text-[11px] text-ink-muted">Loading execution timeline…</p>
                          ) : !events || events.length === 0 ? (
                            <p className="text-[11px] text-ink-muted">No timeline events recorded.</p>
                          ) : (
                            <ol className="space-y-2">
                              {events.map((evt, idx) => (
                                <li
                                  key={`${task.task_id}-evt-${idx}`}
                                  className="flex items-start justify-between gap-3 rounded-lg border border-line bg-surface px-3 py-2"
                                >
                                  <div className="flex items-start gap-2 min-w-0">
                                    {evt.kind === 'step_result' && evt.verified ? (
                                      <CheckCircle2 className="w-3.5 h-3.5 mt-0.5 shrink-0 text-brand" />
                                    ) : evt.status === 'failed' || evt.status === 'rejected' ? (
                                      <XCircle className="w-3.5 h-3.5 mt-0.5 shrink-0 text-red-500" />
                                    ) : (
                                      <span className="w-2 h-2 mt-1.5 shrink-0 rounded-full bg-ink-muted/60" />
                                    )}
                                    <div className="min-w-0 space-y-0.5">
                                      <div className="font-medium text-ink">{evt.title}</div>
                                      {evt.detail && (
                                        <div className="text-[11px] text-ink-secondary break-words">
                                          {evt.detail}
                                        </div>
                                      )}
                                      {evt.verification_note && (
                                        <div className="text-[11px] text-brand-soft-text break-words">
                                          Verification: {evt.verification_note}
                                        </div>
                                      )}
                                    </div>
                                  </div>
                                  <div className="text-right shrink-0 space-y-0.5">
                                    <div className="text-[10px] font-medium text-ink-muted">
                                      {formatAgentStatus(evt.status)}
                                    </div>
                                    <div className="font-mono tabular-nums text-[10px] text-ink-muted">
                                      {new Date(evt.timestamp).toLocaleTimeString()}
                                    </div>
                                  </div>
                                </li>
                              ))}
                            </ol>
                          )}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <section className="space-y-3">
            <h2 className="text-xs font-medium text-ink-secondary">
              Recent Local Activity
            </h2>
            {localActivity.length === 0 ? (
              <div className="border border-line bg-surface rounded-xl px-4 py-8 text-center space-y-1.5">
                <Activity className="w-6 h-6 mx-auto text-brand-accent stroke-[1.5]" />
                <p className="text-sm text-ink-secondary">No local activity yet</p>
              </div>
            ) : (
              <ul className="border border-line bg-surface rounded-xl divide-y divide-line overflow-hidden">
                {localActivity.map((item) => (
                  <li
                    key={item.id}
                    className="px-4 py-3 flex flex-wrap items-baseline justify-between gap-2 text-xs hover:bg-surface-hover transition-colors"
                  >
                    <div className="space-x-2 min-w-0">
                      <span className="font-medium text-ink">
                        {item.label}
                      </span>
                      <span className="text-ink-secondary">{item.detail}</span>
                    </div>
                    <span className="font-mono tabular-nums text-ink-muted">
                      {new Date(item.time).toLocaleString()}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="space-y-3">
            <div className="flex items-baseline justify-between gap-2">
              <h2 className="text-xs font-medium text-ink-secondary">
                SQLite Backend Lifecycle Events
              </h2>
              <span className="text-xs text-ink-muted">
                {backendConnected ? 'Live from local FastAPI' : 'Backend offline'}
              </span>
            </div>

            {backendEvents.length === 0 ? (
              <p className="border border-line bg-surface rounded-xl px-4 py-4 text-xs text-ink-secondary">
                {backendConnected
                  ? 'No SQLite lifecycle events recorded yet.'
                  : 'Launch SAYRON via Tauri 2 or run scripts/start-backend.ps1 to inspect local SQLite events.'}
              </p>
            ) : (
              <ul className="border border-line bg-surface rounded-xl divide-y divide-line overflow-hidden">
                {backendEvents.map((event) => (
                  <li
                    key={event.id}
                    className="px-4 py-2.5 flex flex-wrap items-baseline justify-between gap-2 text-xs hover:bg-surface-hover transition-colors"
                  >
                    <div className="space-x-2">
                      <span className="font-mono font-medium text-ink">
                        {event.event_type}
                      </span>
                      <span className="text-ink-secondary">{event.message}</span>
                    </div>
                    <span className="font-mono tabular-nums text-ink-muted">
                      {new Date(event.created_at).toLocaleString()}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
