/**
 * @license
 * SPDX-License-Identifier: Apache-2.0
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { AgentInlinePanel } from './components/AgentInlinePanel';
import { BrowserInlinePanel } from './components/BrowserInlinePanel';
import { ChatView } from './components/ChatView';
import { ComputerInlinePanel } from './components/ComputerInlinePanel';
import { ConfirmDialog } from './components/ConfirmDialog';
import {
  LockPasscodeDialog,
  ProjectAssignDialog,
  type LockDialogMode,
} from './components/HistoryDialogs';
import { SettingsView } from './components/SettingsView';
import { Sidebar } from './components/Sidebar';
import {
  ActivityView,
  AutomationsView,
  FilesCollectionView,
  ProjectsView,
} from './components/WorkspaceViews';
import { PLANNED_MODULES } from './config/modules';
import {
  ApiClientError,
  getApiBaseUrl,
  previewGeminiApi,
  previewProvidersApi,
  sayronApi,
  setApiSessionToken,
} from './services/api';
import {
  applyThemeToDocument,
  loadConversations,
  loadProjects,
  loadSettings,
  saveConversations,
  saveProjects,
  saveSettings,
} from './services/storage';
import { fetchDesktopRuntimeInfo, isTauriRuntime } from './services/tauri';
import type {
  AgentApprovalRecord,
  AgentPlan,
  AgentTask,
  BackendActivityEntry,
  BackendBackupRecord,
  BackendConversation,
  BackendFileAttachment,
  BackendMessage,
  BackendProviderConfig,
  BrowserApprovalRecord,
  BrowserSessionInfo,
  BrowserTaskRecord,
  ComputerApprovalRequest,
  ComputerPermissionKey,
  ComputerStatusResponse,
  ComputerTaskRecord,
  CredentialStorageInfo,
  DesktopRuntimeInfo,
  HealthResponse,
  ModelRegistryEntry,
  ModuleDescriptor,
  PreviewCredentialStorageInfo,
  PreviewProviderRecord,
  ProviderHealthResult,
  RoutingDecisionInfo,
  RoutingStatusResponse,
  SystemEvent,
  SystemInfoResponse,
} from './types/api';
import type {
  AttachmentItem,
  ChatMessage,
  Conversation,
  FocusCategory,
  ModelProviderPreference,
  NavSection,
  PrivacySessionState,
  ProjectItem,
  SettingsSection,
  UserSettings,
} from './types/app';

function createConversationTitle(text: string, attachments: AttachmentItem[]): string {
  const cleaned = text.replace(/\s+/g, ' ').trim();
  if (cleaned) {
    return cleaned.length > 44 ? `${cleaned.slice(0, 44).trim()}…` : cleaned;
  }
  if (attachments.length > 0) {
    return attachments.length === 1 ? attachments[0].name : `${attachments.length} attached files`;
  }
  return 'New Chat';
}

function mapBackendMessage(msg: BackendMessage): ChatMessage {
  return {
    id: msg.id,
    role: msg.role,
    content: msg.content,
    createdAt: msg.created_at,
    agentMode: msg.agent_mode,
    status: msg.status,
    attachments: (msg.attachments ?? []).map((att) => ({
      id: att.id,
      name: att.original_name || att.name,
      sizeBytes: att.size_bytes,
      mimeType: att.mime_type,
      kind: att.kind,
      addedAt: att.added_at || att.created_at || msg.created_at,
      managedInBackend: true,
    })),
  };
}

function mapBackendConversation(conv: BackendConversation): Conversation {
  return {
    id: conv.id,
    title: conv.title,
    createdAt: conv.created_at,
    updatedAt: conv.updated_at,
    projectId: conv.project_id,
    agentModeUsed: conv.agent_mode_used,
    workspaceType: conv.workspace_type ?? 'standard',
    focusCategory: conv.focus_category ?? null,
    isPinned: Boolean(conv.is_pinned),
    pinnedAt: conv.pinned_at ?? null,
    isArchived: Boolean(conv.is_archived),
    archivedAt: conv.archived_at ?? null,
    isLocked: Boolean(conv.is_locked),
    lockedAt: conv.locked_at ?? null,
    messageCount: conv.message_count ?? (conv.messages ? conv.messages.length : undefined),
    messages: (conv.messages ?? []).map(mapBackendMessage),
  };
}

function mapBackendProvider(p: BackendProviderConfig): ModelProviderPreference {
  return {
    id: p.id,
    name: p.name,
    providerType: p.provider_type,
    tier: p.tier,
    enabled: p.enabled,
    note: p.note,
    baseUrl: p.base_url,
    defaultModel: p.default_model,
    models: p.models,
    timeoutSeconds: p.timeout_seconds,
    credentialRef: p.credential_ref,
    isConfigured: p.is_configured,
    maskedKey: p.masked_key,
    credentialSource: p.credential_source,
    isCustom: p.is_custom,
    lastCheckedAt: p.last_checked_at,
    lastConnectedAt: p.last_connected_at,
    lastStatus: p.last_status,
    lastError: p.last_error,
  };
}

function mergeSettingsFromBackend(
  base: UserSettings,
  remote: Record<string, Record<string, unknown>>,
): UserSettings {
  const mergedGeneral = { ...base.general, ...(remote.general ?? {}) } as UserSettings['general'];
  const rawStartup = mergedGeneral.startupView as string;
  if (rawStartup === 'voice' || rawStartup === 'computer' || !rawStartup) {
    mergedGeneral.startupView = 'chat';
  }
  return {
    general: mergedGeneral,
    appearance: { ...base.appearance, ...(remote.appearance ?? {}) } as UserSettings['appearance'],
    voice: { ...base.voice, ...(remote.voice ?? {}) } as UserSettings['voice'],
    models: {
      ...base.models,
      ...(remote.models ?? {}),
      allowPaidWithoutPrompt: false,
      providers: base.models.providers,
    },
    api: {
      backendBaseUrl:
        typeof remote.api?.backendBaseUrl === 'string' && remote.api.backendBaseUrl.trim()
          ? remote.api.backendBaseUrl
          : base.api.backendBaseUrl,
      ollamaBaseUrl:
        typeof remote.api?.ollamaBaseUrl === 'string' && remote.api.ollamaBaseUrl.trim()
          ? remote.api.ollamaBaseUrl
          : base.api.ollamaBaseUrl,
    },
    security: { ...base.security, ...(remote.security ?? {}) } as UserSettings['security'],
    routing: {
      ...base.routing,
      ...(remote.routing ?? {}),
      maxFallbacks:
        typeof remote.routing?.maxFallbacks === 'number' && Number.isFinite(remote.routing.maxFallbacks)
          ? Math.max(0, Math.min(5, Math.round(remote.routing.maxFallbacks)))
          : base.routing.maxFallbacks,
    } as UserSettings['routing'],
  };
}

type UnifiedDispatchIntent = 'none' | 'computer' | 'browser' | 'workflow';

const EXPLANATORY_OR_WRITING_RE =
  /^\s*(how\s+(do|can|to|does|would|should)|what\s+(is|are|does)|why\s+(is|do|does)|explain|teach\s+me|tell\s+me\s+(about|how)|write\s+(an?|me|the)?\s*(email|letter|essay|post|message|reply|blog|article|story)|draft\s+(an?|a)?|compose\s+(an?|a)?|কিভাবে|কীভাবে|ব্যাখ্যা|লিখো|ইমেইল)/i;

const COMPUTER_ACTION_RE =
  /\b(open|launch|start|close|quit|exit)\s+(google\s+)?(chrome|edge|notepad|calc|calculator|explorer|file\s+explorer|vscode|vs\s+code|terminal|cmd|powershell)\b|\btake\s+(a\s+)?screenshot\b|\borganize\s+(my\s+)?downloads\b|(ক্রোম\s*খোলো|নোটপ্যাড\s*খোলো|স্ক্রিনশট\s*নাও)/i;

const BROWSER_ACTION_RE =
  /\b(open|visit|go\s+to|navigate\s+to)\s+https?:\/\/\S+|\bsearch\s+(google|the\s+web|online)\s+(for\s+)?\S+/i;

const WORKFLOW_CREATE_RE =
  /^\s*(please\s+)?(create|build|make)\s+(a\s+)?(new\s+)?workflow\b/i;

function classifyUnifiedChatDispatch(text: string): {
  intent: UnifiedDispatchIntent;
  url?: string;
} {
  const cleaned = text.trim();
  if (!cleaned) return { intent: 'none' };
  // Never execute side effects for explanatory questions or writing requests.
  if (EXPLANATORY_OR_WRITING_RE.test(cleaned)) {
    return { intent: 'none' };
  }
  const urlMatch = cleaned.match(/https?:\/\/[^\s<>"{}|\\^`[\]]+/i);
  if (BROWSER_ACTION_RE.test(cleaned)) {
    return { intent: 'browser', url: urlMatch?.[0] };
  }
  if (COMPUTER_ACTION_RE.test(cleaned)) {
    return { intent: 'computer' };
  }
  if (WORKFLOW_CREATE_RE.test(cleaned)) {
    return { intent: 'workflow' };
  }
  return { intent: 'none' };
}

export default function App() {
  const [settings, setSettings] = useState<UserSettings>(() => loadSettings());
  const [conversations, setConversations] = useState<Conversation[]>(() => loadConversations());
  const [projects, setProjects] = useState<ProjectItem[]>(() => loadProjects());

  const [sidebarOpen, setSidebarOpen] = useState<boolean>(() =>
    typeof window !== 'undefined' ? window.innerWidth >= 900 : true,
  );
  const [activeNav, setActiveNav] = useState<NavSection>('chat');
  const [activeSettingsSection, setActiveSettingsSection] = useState<SettingsSection>('general');
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [activeFocusCategory, setActiveFocusCategory] = useState<FocusCategory | null>(null);
  // Strictly RAM-only Privacy Session state (NEVER written to SQLite, localStorage, or logs).
  const [privacySession, setPrivacySession] = useState<PrivacySessionState | null>(null);
  const [sessionResetCounter, setSessionResetCounter] = useState(0);
  // Strictly RAM-only unlock tokens for locked chats (never persisted to browser storage).
  const [unlockTokens, setUnlockTokens] = useState<Record<string, string>>({});
  const [passcodeConfigured, setPasscodeConfigured] = useState(false);
  const [minPasscodeLength, setMinPasscodeLength] = useState(6);
  const [projectAssignConv, setProjectAssignConv] = useState<Conversation | null>(null);
  const [deleteConfirmConv, setDeleteConfirmConv] = useState<Conversation | null>(null);
  const [lockDialog, setLockDialog] = useState<{
    open: boolean;
    mode: LockDialogMode;
    conversation: Conversation | null;
    error: string | null;
    busy: boolean;
  }>({ open: false, mode: 'unlock_open', conversation: null, error: null, busy: false });
  const [searchQuery, setSearchQuery] = useState('');
  const [agentMode, setAgentMode] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [streamingText, setStreamingText] = useState('');

  // Stage 1 & 3 backend state
  const [backendStatus, setBackendStatus] = useState<'checking' | 'connected' | 'offline'>('checking');
  const [backendError, setBackendError] = useState<string | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [systemInfo, setSystemInfo] = useState<SystemInfoResponse | null>(null);
  const [desktopInfo, setDesktopInfo] = useState<DesktopRuntimeInfo | null>(null);
  const [modules, setModules] = useState<ModuleDescriptor[]>(PLANNED_MODULES);
  const [modulesFromBackend, setModulesFromBackend] = useState(false);
  const [backendEvents, setBackendEvents] = useState<SystemEvent[]>([]);
  const [activityLogs, setActivityLogs] = useState<BackendActivityEntry[]>([]);
  const [managedFiles, setManagedFiles] = useState<BackendFileAttachment[]>([]);
  const [backups, setBackups] = useState<BackendBackupRecord[]>([]);
  const [backupBusy, setBackupBusy] = useState(false);
  const [backupMessage, setBackupMessage] = useState<string | null>(null);
  const [credentialStorage, setCredentialStorage] = useState<CredentialStorageInfo | null>(null);
  const [modelRegistry, setModelRegistry] = useState<ModelRegistryEntry[]>([]);
  const [routingStatus, setRoutingStatus] = useState<RoutingStatusResponse | null>(null);
  // Strictly RAM-only technical routing metadata keyed by assistant message ID (no SQLite schema change).
  const [messageRoutingMap, setMessageRoutingMap] = useState<Record<string, RoutingDecisionInfo>>({});
  // Server-side Gemini proxy readiness for mobile/browser preview when local FastAPI is offline.
  const [previewGeminiReady, setPreviewGeminiReady] = useState(false);
  // Separate Preview provider status/testing state (never mixed with Windows CredentialStore).
  const [previewServerStatus, setPreviewServerStatus] = useState<'checking' | 'connected' | 'offline'>('checking');
  const [previewCredentialStorage, setPreviewCredentialStorage] =
    useState<PreviewCredentialStorageInfo | null>(null);
  const [previewProviders, setPreviewProviders] = useState<PreviewProviderRecord[]>([]);
  const [previewPaidApisEnabled, setPreviewPaidApisEnabled] = useState(false);

  // Stage 9 contextual Autonomous Agent state (RAM mirror of active run in Chat).
  const [agentTask, setAgentTask] = useState<AgentTask | null>(null);
  const [agentPlan, setAgentPlan] = useState<AgentPlan | null>(null);
  const [agentApprovals, setAgentApprovals] = useState<AgentApprovalRecord[]>([]);
  const [agentEmergencyStopped, setAgentEmergencyStopped] = useState(false);
  const [agentBusy, setAgentBusy] = useState(false);
  const [agentError, setAgentError] = useState<string | null>(null);

  // Stage 10 contextual Browser Automation state (RAM mirror of active session in Chat).
  const [browserSession, setBrowserSession] = useState<BrowserSessionInfo | null>(null);
  const [browserTask, setBrowserTask] = useState<BrowserTaskRecord | null>(null);
  const [browserApprovals, setBrowserApprovals] = useState<BrowserApprovalRecord[]>([]);
  const [browserHistoryCount, setBrowserHistoryCount] = useState(0);
  const [browserBusy, setBrowserBusy] = useState(false);
  const [browserError, setBrowserError] = useState<string | null>(null);

  // Stage 8 contextual Computer Operator state (RAM mirror surfaced inside Chat & Settings).
  const [computerStatus, setComputerStatus] = useState<ComputerStatusResponse | null>(null);
  const [computerTask, setComputerTask] = useState<ComputerTaskRecord | null>(null);
  const [computerApprovals, setComputerApprovals] = useState<ComputerApprovalRequest[]>([]);
  const [computerBusy, setComputerBusy] = useState(false);
  const [computerError, setComputerError] = useState<string | null>(null);

  const searchInputRef = useRef<HTMLInputElement>(null);
  const settingsSyncTimer = useRef<number | null>(null);
  const activeStreamRef = useRef<AbortController | null>(null);
  const runningInTauri = isTauriRuntime();
  const backendBaseUrl = settings.api.backendBaseUrl.trim() || getApiBaseUrl();

  // Apply and persist theme preference (Light / Dark / System)
  useEffect(() => {
    applyThemeToDocument(settings.appearance.theme);
    saveSettings(settings);

    if (settings.appearance.theme !== 'system') {
      return;
    }
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = () => applyThemeToDocument('system');
    media.addEventListener('change', onChange);
    return () => media.removeEventListener('change', onChange);
  }, [settings]);

  // Keep offline preview fallback synced locally (SQLite stays source of truth when connected).
  useEffect(() => {
    if (backendStatus !== 'connected') {
      saveConversations(conversations);
    }
  }, [conversations, backendStatus]);

  useEffect(() => {
    if (backendStatus !== 'connected') {
      saveProjects(projects);
    }
  }, [projects, backendStatus]);

  const hydrateFromBackend = useCallback(async (baseUrl: string) => {
    const [
      systemRes,
      modulesRes,
      eventsRes,
      convRes,
      projRes,
      settingsRes,
      providersRes,
      filesRes,
      activityRes,
      backupsRes,
      modelsRes,
      lockStatusRes,
      routingRes,
      agentStatusRes,
      browserStatusRes,
      browserHistoryRes,
      computerStatusRes,
    ] = await Promise.allSettled([
      sayronApi.getSystemInfo(baseUrl),
      sayronApi.getModules(baseUrl),
      sayronApi.getEvents(15, baseUrl),
      sayronApi.listConversations({ includeMessages: true, baseUrl }),
      sayronApi.listProjects(baseUrl),
      sayronApi.getSettings(baseUrl),
      sayronApi.listProviders(baseUrl),
      sayronApi.listFiles(undefined, baseUrl),
      sayronApi.listActivity(50, baseUrl),
      sayronApi.listBackups(baseUrl),
      sayronApi.listModels(baseUrl),
      sayronApi.getChatLockStatus(baseUrl),
      sayronApi.getRoutingStatus(baseUrl),
      sayronApi.getAgentStatus(baseUrl),
      sayronApi.getBrowserStatus(baseUrl),
      sayronApi.listBrowserHistory({ limit: 50 }, baseUrl),
      sayronApi.getComputerStatus(baseUrl),
    ]);

    if (systemRes.status === 'fulfilled') setSystemInfo(systemRes.value);
    if (modulesRes.status === 'fulfilled') {
      setModules(modulesRes.value.modules);
      setModulesFromBackend(true);
    } else {
      setModulesFromBackend(false);
    }
    if (eventsRes.status === 'fulfilled') setBackendEvents(eventsRes.value.events);
    if (lockStatusRes.status === 'fulfilled') {
      setPasscodeConfigured(lockStatusRes.value.passcode_configured);
      setMinPasscodeLength(lockStatusRes.value.min_passcode_length || 6);
    }
    if (convRes.status === 'fulfilled') {
      setConversations((prev) => {
        const prevMap = new Map(prev.map((c) => [c.id, c]));
        return convRes.value.conversations.map((raw) => {
          const mapped = mapBackendConversation(raw);
          const existing = prevMap.get(mapped.id);
          // Preserve messages already unlocked in RAM during this session.
          if (mapped.isLocked && existing && existing.messages.length > 0 && mapped.messages.length === 0) {
            return { ...mapped, messages: existing.messages };
          }
          return mapped;
        });
      });
    }
    if (projRes.status === 'fulfilled') {
      setProjects(
        projRes.value.projects.map((p) => ({
          id: p.id,
          name: p.name,
          description: p.description,
          createdAt: p.created_at,
          conversationCount: p.conversation_count,
        })),
      );
    }
    if (providersRes.status === 'fulfilled' && providersRes.value.credential_storage) {
      setCredentialStorage(providersRes.value.credential_storage);
    }
    if (settingsRes.status === 'fulfilled' || providersRes.status === 'fulfilled') {
      setSettings((prev) => {
        let next =
          settingsRes.status === 'fulfilled'
            ? mergeSettingsFromBackend(prev, settingsRes.value.settings)
            : prev;
        if (providersRes.status === 'fulfilled') {
          next = {
            ...next,
            models: {
              ...next.models,
              providers: providersRes.value.providers.map(mapBackendProvider),
            },
          };
        }
        return next;
      });
    }
    if (filesRes.status === 'fulfilled') setManagedFiles(filesRes.value.files);
    if (activityRes.status === 'fulfilled') setActivityLogs(activityRes.value.activity);
    if (backupsRes.status === 'fulfilled') setBackups(backupsRes.value.backups);
    if (modelsRes.status === 'fulfilled') setModelRegistry(modelsRes.value.models);
    if (routingRes.status === 'fulfilled') setRoutingStatus(routingRes.value);
    if (agentStatusRes.status === 'fulfilled') {
      setAgentEmergencyStopped(Boolean(agentStatusRes.value.emergency_stopped));
    }
    if (browserStatusRes.status === 'fulfilled') {
      setBrowserSession(browserStatusRes.value.session);
      setBrowserApprovals(browserStatusRes.value.pending_approvals);
    }
    if (browserHistoryRes.status === 'fulfilled') {
      setBrowserHistoryCount(browserHistoryRes.value.count);
    }
    if (computerStatusRes.status === 'fulfilled') {
      setComputerStatus(computerStatusRes.value);
      setComputerApprovals(computerStatusRes.value.pending_approvals ?? []);
    }
  }, []);

  const refreshSystemStatus = useCallback(async () => {
    setBackendStatus('checking');
    setBackendError(null);

    try {
      const tauriRuntime = await fetchDesktopRuntimeInfo().catch(() => null);
      if (tauriRuntime?.session_token) {
        setApiSessionToken(tauriRuntime.session_token);
      }
      setDesktopInfo(tauriRuntime);

      const healthData = await sayronApi.getHealth(backendBaseUrl);
      setHealth(healthData);
      setBackendStatus('connected');
      await hydrateFromBackend(backendBaseUrl);
    } catch (error) {
      setHealth(null);
      setSystemInfo(null);
      setBackendEvents([]);
      setActivityLogs([]);
      setManagedFiles([]);
      setBackups([]);
      setCredentialStorage(null);
      setModelRegistry([]);
      setRoutingStatus(null);
      setAgentEmergencyStopped(false);
      setBrowserSession(null);
      setBrowserTask(null);
      setBrowserApprovals([]);
      setBrowserHistoryCount(0);
      setComputerStatus(null);
      setComputerTask(null);
      setComputerApprovals([]);
      setComputerError(null);
      setUnlockTokens({});
      setPasscodeConfigured(false);
      setModules(PLANNED_MODULES);
      setModulesFromBackend(false);
      // Never show stale online credential/connection flags while the backend is unreachable.
      setSettings((prev) => ({
        ...prev,
        models: {
          ...prev.models,
          providers: prev.models.providers.map((p) => ({
            ...p,
            isConfigured: false,
            maskedKey: undefined,
            credentialSource: undefined,
            lastCheckedAt: null,
            lastConnectedAt: null,
            lastStatus: undefined,
            lastError: undefined,
          })),
        },
      }));
      setBackendStatus('offline');
      if (error instanceof ApiClientError) {
        setBackendError(error.message);
      } else {
        setBackendError(`Could not reach local FastAPI backend at ${backendBaseUrl}.`);
      }
    }
  }, [backendBaseUrl, hydrateFromBackend]);

  const refreshPreviewProviders = useCallback(async () => {
    setPreviewServerStatus('checking');
    try {
      const data = await previewProvidersApi.listProviders();
      setPreviewServerStatus('connected');
      setPreviewCredentialStorage(data.credential_storage);
      setPreviewProviders(data.providers);
      setPreviewPaidApisEnabled(Boolean(data.paid_apis_enabled));
      const gemini = data.providers.find((p) => p.id === 'gemini');
      if (gemini) {
        setPreviewGeminiReady(Boolean(gemini.is_configured));
      }
    } catch {
      setPreviewServerStatus('offline');
      setPreviewCredentialStorage(null);
      setPreviewProviders([]);
      setPreviewPaidApisEnabled(false);
    }
  }, []);

  useEffect(() => {
    void refreshSystemStatus();
    void refreshPreviewProviders();
    void previewGeminiApi
      .getStatus()
      .then((status) => setPreviewGeminiReady(status.configured))
      .catch(() => setPreviewGeminiReady(false));
  }, [refreshPreviewProviders, refreshSystemStatus]);

  // Persist user settings updates to SQLite (debounced cleanly) when backend is connected.
  const handleUpdateSettings = useCallback(
    (next: UserSettings) => {
      const prevProviders = settings.models.providers;
      setSettings(next);

      if (backendStatus !== 'connected') {
        return;
      }

      // Sync changed provider toggles immediately and surface errors honestly.
      for (const provider of next.models.providers) {
        const previous = prevProviders.find((p) => p.id === provider.id);
        if (previous && previous.enabled !== provider.enabled) {
          void sayronApi
            .updateProvider(provider.id, { enabled: provider.enabled }, backendBaseUrl)
            .catch((err) => {
              if (err instanceof ApiClientError && err.code === 'unreachable') {
                setBackendStatus('offline');
              }
              setBackendError(
                err instanceof Error ? err.message : 'Failed to update provider setting.',
              );
              setSettings((curr) => ({
                ...curr,
                models: {
                  ...curr.models,
                  providers: curr.models.providers.map((p) =>
                    p.id === provider.id ? { ...p, enabled: previous.enabled } : p,
                  ),
                },
              }));
            });
        }
      }

      if (settingsSyncTimer.current !== null) {
        window.clearTimeout(settingsSyncTimer.current);
      }
      settingsSyncTimer.current = window.setTimeout(() => {
        void sayronApi
          .updateSettings(
            {
              general: next.general,
              appearance: next.appearance,
              voice: next.voice,
              models: {
                preferLocalFirst: next.models.preferLocalFirst,
                allowPaidWithoutPrompt: false,
              },
              api: next.api,
              security: next.security,
              routing: next.routing,
            },
            backendBaseUrl,
          )
          .then(() => sayronApi.getRoutingStatus(backendBaseUrl))
          .then((status) => setRoutingStatus(status))
          .catch(() => {});
      }, 250);
    },
    [backendStatus, backendBaseUrl, settings.models.providers],
  );

  useEffect(() => {
    return () => {
      if (settingsSyncTimer.current !== null) {
        window.clearTimeout(settingsSyncTimer.current);
      }
      activeStreamRef.current?.abort();
    };
  }, []);

  const handleStopGeneration = useCallback(() => {
    activeStreamRef.current?.abort();
    activeStreamRef.current = null;
  }, []);

  const abortActiveStream = useCallback(() => {
    activeStreamRef.current?.abort();
    activeStreamRef.current = null;
    setStreamingText('');
    setIsSending(false);
  }, []);

  const handleFreshStart = useCallback(() => {
    abortActiveStream();
    setPrivacySession(null);
    setActiveFocusCategory(null);
    setActiveConversationId(null);
    setAgentTask((prev) => (prev?.privacy_session ? null : prev));
    setAgentPlan((prev) => (prev ? (agentTask?.privacy_session ? null : prev) : null));
    setAgentApprovals((prev) => (agentTask?.privacy_session ? [] : prev));
    setAgentError(null);
    setBrowserTask((prev) => (prev?.privacy_session ? null : prev));
    setBrowserError(null);
    setSessionResetCounter((prev) => prev + 1);
    setActiveNav('chat');
    if (window.innerWidth < 768) {
      setSidebarOpen(false);
    }
  }, [abortActiveStream, agentTask?.privacy_session]);

  const handleNewChat = handleFreshStart;

  const handleStartFocusMode = useCallback(
    (category: FocusCategory) => {
      abortActiveStream();
      setPrivacySession(null);
      setActiveConversationId(null);
      setActiveFocusCategory(category);
      setSessionResetCounter((prev) => prev + 1);
      setActiveNav('chat');
      if (window.innerWidth < 768) {
        setSidebarOpen(false);
      }
    },
    [abortActiveStream],
  );

  const handleResumeFocusWorkspace = useCallback(
    (id: string) => {
      abortActiveStream();
      setPrivacySession(null);
      const target = conversations.find((conv) => conv.id === id);
      setActiveFocusCategory(
        target?.workspaceType === 'focus' ? target.focusCategory ?? 'general' : null,
      );
      setActiveConversationId(id);
      setSessionResetCounter((prev) => prev + 1);
      setActiveNav('chat');
      if (window.innerWidth < 768) {
        setSidebarOpen(false);
      }
    },
    [abortActiveStream, conversations],
  );

  const handleExitFocusMode = useCallback(() => {
    abortActiveStream();
    setActiveFocusCategory(null);
    setActiveConversationId(null);
    setSessionResetCounter((prev) => prev + 1);
  }, [abortActiveStream]);

  const handleStartPrivacySession = useCallback(() => {
    abortActiveStream();
    setAgentTask(null);
    setAgentPlan(null);
    setAgentApprovals([]);
    setAgentError(null);
    setBrowserTask(null);
    setBrowserError(null);
    setPrivacySession({
      id: `priv-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      startedAt: new Date().toISOString(),
      messages: [],
    });
    setSessionResetCounter((prev) => prev + 1);
    setActiveNav('chat');
    if (window.innerWidth < 768) {
      setSidebarOpen(false);
    }
  }, [abortActiveStream]);

  const handleEndPrivacySession = useCallback(() => {
    abortActiveStream();
    setPrivacySession(null);
    setAgentTask(null);
    setAgentPlan(null);
    setAgentApprovals([]);
    setAgentError(null);
    setBrowserTask(null);
    setBrowserError(null);
    setSessionResetCounter((prev) => prev + 1);
  }, [abortActiveStream]);

  const applyAgentDetail = useCallback(
    (detail: { task: AgentTask; plan: AgentPlan | null; approvals: AgentApprovalRecord[] }) => {
      setAgentTask(detail.task);
      setAgentPlan(detail.plan);
      setAgentApprovals(detail.approvals);
      if (detail.task.status === 'emergency_stopped') {
        setAgentEmergencyStopped(true);
      }
    },
    [],
  );

  const runAgentAction = useCallback(
    async (
      fn: () => Promise<{ task: AgentTask; plan: AgentPlan | null; approvals: AgentApprovalRecord[] }>,
    ) => {
      setAgentBusy(true);
      setAgentError(null);
      try {
        const res = await fn();
        applyAgentDetail(res);
      } catch (err) {
        setAgentError(err instanceof Error ? err.message : 'Agent action failed.');
      } finally {
        setAgentBusy(false);
      }
    },
    [applyAgentDetail],
  );

  const launchChatAgentPlan = useCallback(
    (goal: string, opts: { isPrivacy: boolean; projectId: string | null; focusCategory: FocusCategory | null }) => {
      if (backendStatus !== 'connected') return;
      const trimmed = goal.trim();
      if (!trimmed) return;
      setAgentBusy(true);
      setAgentError(null);
      void (async () => {
        try {
          const created = await sayronApi.createAgentTask(
            {
              goal: trimmed,
              project_id: opts.isPrivacy ? null : opts.projectId,
              focus_category: opts.isPrivacy ? null : opts.focusCategory,
              privacy_session: opts.isPrivacy,
            },
            backendBaseUrl,
          );
          setAgentTask(created.task);
          const planned = await sayronApi.generateAgentPlan(
            created.task.task_id,
            { use_ai_planner: true },
            backendBaseUrl,
          );
          setAgentTask(planned.task);
          setAgentPlan(planned.plan);
          setAgentApprovals(planned.approvals);
        } catch (err) {
          setAgentError(err instanceof Error ? err.message : 'Could not create agent plan.');
        } finally {
          setAgentBusy(false);
        }
      })();
    },
    [backendBaseUrl, backendStatus],
  );

  const handleAgentEmergencyStop = useCallback(() => {
    setAgentBusy(true);
    setAgentError(null);
    void sayronApi
      .agentEmergencyStop(backendBaseUrl)
      .then((status) => {
        setAgentEmergencyStopped(Boolean(status.emergency_stopped));
        if (agentTask) {
          return sayronApi.getAgentTask(agentTask.task_id, backendBaseUrl).then(applyAgentDetail);
        }
        return undefined;
      })
      .catch((err) => {
        setAgentError(err instanceof Error ? err.message : 'Emergency stop failed.');
      })
      .finally(() => setAgentBusy(false));
  }, [agentTask, applyAgentDetail, backendBaseUrl]);

  const refreshBrowserStatus = useCallback(() => {
    if (backendStatus !== 'connected') return;
    setBrowserBusy(true);
    setBrowserError(null);
    void Promise.allSettled([
      sayronApi.getBrowserStatus(backendBaseUrl),
      sayronApi.listBrowserHistory({ limit: 50 }, backendBaseUrl),
    ])
      .then(([statusRes, histRes]) => {
        if (statusRes.status === 'fulfilled') {
          setBrowserSession(statusRes.value.session);
          setBrowserApprovals(statusRes.value.pending_approvals);
        }
        if (histRes.status === 'fulfilled') {
          setBrowserHistoryCount(histRes.value.count);
        }
      })
      .finally(() => setBrowserBusy(false));
  }, [backendBaseUrl, backendStatus]);

  const handleResolveBrowserApproval = useCallback(
    (approvalId: string, approved: boolean) => {
      setBrowserBusy(true);
      setBrowserError(null);
      void sayronApi
        .resolveBrowserApproval(approvalId, approved, '', backendBaseUrl)
        .then(() => sayronApi.getBrowserStatus(backendBaseUrl))
        .then((res) => {
          setBrowserSession(res.session);
          setBrowserApprovals(res.pending_approvals);
        })
        .catch((err) => {
          setBrowserError(err instanceof Error ? err.message : 'Could not update browser approval.');
        })
        .finally(() => setBrowserBusy(false));
    },
    [backendBaseUrl],
  );

  const handleBrowserEmergencyStop = useCallback(() => {
    setBrowserBusy(true);
    setBrowserError(null);
    void sayronApi
      .stopBrowser(backendBaseUrl)
      .then(() => sayronApi.getBrowserStatus(backendBaseUrl))
      .then((res) => {
        setBrowserSession(res.session);
        setBrowserApprovals(res.pending_approvals);
      })
      .catch((err) => {
        setBrowserError(err instanceof Error ? err.message : 'Browser emergency stop failed.');
      })
      .finally(() => setBrowserBusy(false));
  }, [backendBaseUrl]);

  const handleBrowserResetEmergencyStop = useCallback(() => {
    setBrowserBusy(true);
    setBrowserError(null);
    void sayronApi
      .resetBrowserStop(backendBaseUrl)
      .then(() => sayronApi.getBrowserStatus(backendBaseUrl))
      .then((res) => {
        setBrowserSession(res.session);
        setBrowserApprovals(res.pending_approvals);
      })
      .catch((err) => {
        setBrowserError(err instanceof Error ? err.message : 'Could not reset browser stop.');
      })
      .finally(() => setBrowserBusy(false));
  }, [backendBaseUrl]);

  const handleLaunchBrowser = useCallback(
    (headless: boolean) => {
      setBrowserBusy(true);
      setBrowserError(null);
      void sayronApi
        .launchBrowser({ headless }, backendBaseUrl)
        .then((res) => setBrowserSession(res.session))
        .catch((err) => {
          setBrowserError(err instanceof Error ? err.message : 'Could not launch browser.');
        })
        .finally(() => setBrowserBusy(false));
    },
    [backendBaseUrl],
  );

  const handleCloseBrowser = useCallback(() => {
    setBrowserBusy(true);
    setBrowserError(null);
    void sayronApi
      .closeBrowser(backendBaseUrl)
      .then(() => sayronApi.getBrowserStatus(backendBaseUrl))
      .then((res) => {
        setBrowserSession(res.session);
        setBrowserApprovals(res.pending_approvals);
      })
      .catch((err) => {
        setBrowserError(err instanceof Error ? err.message : 'Could not close browser.');
      })
      .finally(() => setBrowserBusy(false));
  }, [backendBaseUrl]);

  const handleAgentResetEmergencyStop = useCallback(() => {
    setAgentBusy(true);
    setAgentError(null);
    void sayronApi
      .agentResetEmergencyStop(backendBaseUrl)
      .then((status) => {
        setAgentEmergencyStopped(Boolean(status.emergency_stopped));
        refreshBrowserStatus();
      })
      .catch((err) => {
        setAgentError(err instanceof Error ? err.message : 'Could not reset emergency stop.');
      })
      .finally(() => setAgentBusy(false));
  }, [backendBaseUrl, refreshBrowserStatus]);

  const refreshComputerStatus = useCallback(() => {
    if (backendStatus !== 'connected') return;
    setComputerBusy(true);
    setComputerError(null);
    void sayronApi
      .getComputerStatus(backendBaseUrl)
      .then((res) => {
        setComputerStatus(res);
        setComputerApprovals(res.pending_approvals ?? []);
        if (res.active_task) setComputerTask(res.active_task);
      })
      .catch((err) => {
        setComputerError(err instanceof Error ? err.message : 'Could not refresh Computer Operator status.');
      })
      .finally(() => setComputerBusy(false));
  }, [backendBaseUrl, backendStatus]);

  const handleComputerConnect = useCallback(() => {
    setComputerBusy(true);
    setComputerError(null);
    void sayronApi
      .connectComputer(backendBaseUrl)
      .then((res) => {
        setComputerStatus(res);
        setComputerApprovals(res.pending_approvals ?? []);
      })
      .catch((err) => {
        setComputerError(err instanceof Error ? err.message : 'Could not connect Computer Operator.');
      })
      .finally(() => setComputerBusy(false));
  }, [backendBaseUrl]);

  const handleComputerDisconnect = useCallback(() => {
    setComputerBusy(true);
    setComputerError(null);
    void sayronApi
      .disconnectComputer(backendBaseUrl)
      .then((res) => {
        setComputerStatus(res);
        setComputerApprovals(res.pending_approvals ?? []);
      })
      .catch((err) => {
        setComputerError(err instanceof Error ? err.message : 'Could not disconnect Computer Operator.');
      })
      .finally(() => setComputerBusy(false));
  }, [backendBaseUrl]);

  const handleToggleComputerPermission = useCallback(
    (key: ComputerPermissionKey, value: boolean) => {
      setComputerBusy(true);
      setComputerError(null);
      void sayronApi
        .updateComputerPermissions(
          { [key]: value },
          { privacySession: Boolean(privacySession), baseUrl: backendBaseUrl },
        )
        .then(() => sayronApi.getComputerStatus(backendBaseUrl))
        .then((res) => {
          setComputerStatus(res);
          setComputerApprovals(res.pending_approvals ?? []);
        })
        .catch((err) => {
          setComputerError(err instanceof Error ? err.message : 'Could not update computer permission.');
        })
        .finally(() => setComputerBusy(false));
    },
    [backendBaseUrl, privacySession],
  );

  const handleResolveComputerApproval = useCallback(
    (approvalId: string, approved: boolean) => {
      setComputerBusy(true);
      setComputerError(null);
      void sayronApi
        .resolveComputerApproval(approvalId, approved, {
          privacySession: Boolean(privacySession),
          baseUrl: backendBaseUrl,
        })
        .then(() => sayronApi.getComputerStatus(backendBaseUrl))
        .then((res) => {
          setComputerStatus(res);
          setComputerApprovals(res.pending_approvals ?? []);
          if (res.active_task) setComputerTask(res.active_task);
        })
        .catch((err) => {
          setComputerError(err instanceof Error ? err.message : 'Could not update computer approval.');
        })
        .finally(() => setComputerBusy(false));
    },
    [backendBaseUrl, privacySession],
  );

  const handleComputerEmergencyStop = useCallback(() => {
    setComputerBusy(true);
    setComputerError(null);
    void sayronApi
      .emergencyStopComputer(backendBaseUrl)
      .then((res) => {
        setComputerStatus(res);
        setComputerApprovals(res.pending_approvals ?? []);
      })
      .catch((err) => {
        setComputerError(err instanceof Error ? err.message : 'Computer emergency stop failed.');
      })
      .finally(() => setComputerBusy(false));
  }, [backendBaseUrl]);

  const handleComputerResetEmergencyStop = useCallback(() => {
    setComputerBusy(true);
    setComputerError(null);
    void sayronApi
      .resetEmergencyStopComputer(backendBaseUrl)
      .then((res) => {
        setComputerStatus(res);
        setComputerApprovals(res.pending_approvals ?? []);
      })
      .catch((err) => {
        setComputerError(err instanceof Error ? err.message : 'Could not reset emergency stop.');
      })
      .finally(() => setComputerBusy(false));
  }, [backendBaseUrl]);

  const dispatchUnifiedChatIntent = useCallback(
    (
      text: string,
      opts: { isPrivacy: boolean; projectId: string | null; focusCategory: FocusCategory | null },
    ) => {
      if (backendStatus !== 'connected') return;
      const { intent, url } = classifyUnifiedChatDispatch(text);
      if (intent === 'none') return;

      if (intent === 'browser') {
        setBrowserBusy(true);
        setBrowserError(null);
        void sayronApi
          .runBrowserTask(
            {
              instruction: text,
              url: url ?? null,
              privacy_session: opts.isPrivacy,
              project_id: opts.isPrivacy ? null : opts.projectId,
              focus_category: opts.isPrivacy ? null : opts.focusCategory,
            },
            backendBaseUrl,
          )
          .then((res) => {
            setBrowserTask(res.task);
            refreshBrowserStatus();
          })
          .catch((err) => {
            setBrowserError(err instanceof Error ? err.message : 'Browser task could not start.');
          })
          .finally(() => setBrowserBusy(false));
        return;
      }

      if (intent === 'computer') {
        if (!settings.security.computerControlEnabled) {
          setComputerError(
            'Computer control is disabled. Enable "Allow computer control" in Settings → Permissions & Security.',
          );
          return;
        }
        setComputerBusy(true);
        setComputerError(null);
        void sayronApi
          .runComputerTask(
            {
              instruction: text,
              use_ai_planner: true,
              privacy_session: opts.isPrivacy,
            },
            backendBaseUrl,
          )
          .then((task) => {
            setComputerTask(task);
            refreshComputerStatus();
          })
          .catch((err) => {
            setComputerError(err instanceof Error ? err.message : 'Computer task could not start.');
          })
          .finally(() => setComputerBusy(false));
        return;
      }

      if (intent === 'workflow') {
        void sayronApi
          .createWorkflowFromPrompt(
            {
              prompt: text,
              privacy_session: opts.isPrivacy,
              project_id: opts.isPrivacy ? null : opts.projectId,
              focus_category: opts.isPrivacy ? null : opts.focusCategory,
            },
            backendBaseUrl,
          )
          .catch(() => {
            // Core AI Brain still responds normally; workflow draft errors are non-blocking in Chat.
          });
      }
    },
    [
      backendBaseUrl,
      backendStatus,
      refreshBrowserStatus,
      refreshComputerStatus,
      settings.security.computerControlEnabled,
    ],
  );

  // Desktop keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey;
      if (!mod) return;
      const key = e.key.toLowerCase();
      if (key === 'b') {
        e.preventDefault();
        setSidebarOpen((prev) => !prev);
      } else if (key === 'n') {
        e.preventDefault();
        handleNewChat();
      } else if (key === 'k') {
        e.preventDefault();
        setSidebarOpen(true);
        window.setTimeout(() => searchInputRef.current?.focus(), 20);
      } else if (e.key === ',') {
        e.preventDefault();
        setActiveNav('settings');
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [handleNewChat]);

  const handleSelectNav = (nav: NavSection) => {
    setActiveNav(nav);
    if (window.innerWidth < 768) {
      setSidebarOpen(false);
    }
  };

  const openConversationDirect = useCallback(
    (id: string, target?: Conversation) => {
      if (id !== activeConversationId || privacySession !== null) {
        abortActiveStream();
      }
      const resolved = target ?? conversations.find((conv) => conv.id === id);
      setPrivacySession(null);
      setActiveFocusCategory(
        resolved?.workspaceType === 'focus' ? resolved.focusCategory ?? 'general' : null,
      );
      setActiveConversationId(id);
      setActiveNav('chat');
      if (window.innerWidth < 768) {
        setSidebarOpen(false);
      }
    },
    [abortActiveStream, activeConversationId, conversations, privacySession],
  );

  const handleSelectConversation = (id: string) => {
    const target = conversations.find((conv) => conv.id === id);
    if (target?.isLocked && !unlockTokens[id]) {
      setLockDialog({
        open: true,
        mode: backendStatus === 'connected' ? 'unlock_open' : 'offline',
        conversation: target,
        error: null,
        busy: false,
      });
      return;
    }
    openConversationDirect(id, target);
  };

  const mergeUpdatedConversation = useCallback((raw: BackendConversation) => {
    const mapped = mapBackendConversation(raw);
    setConversations((prev) =>
      prev.map((conv) => {
        if (conv.id !== mapped.id) return conv;
        if (mapped.isLocked && conv.messages.length > 0 && mapped.messages.length === 0) {
          return { ...mapped, messages: conv.messages };
        }
        return mapped;
      }),
    );
  }, []);

  const handleRenameConversation = (id: string, title: string) => {
    setConversations((prev) =>
      prev.map((conv) => (conv.id === id ? { ...conv, title } : conv)),
    );
    if (backendStatus === 'connected') {
      void sayronApi
        .updateConversation(id, { title }, backendBaseUrl)
        .then((res) => mergeUpdatedConversation(res.conversation))
        .catch(() => {});
    }
  };

  const handleTogglePinConversation = (id: string, nextPinned: boolean) => {
    const pinnedAt = nextPinned ? new Date().toISOString() : null;
    setConversations((prev) =>
      prev.map((conv) =>
        conv.id === id ? { ...conv, isPinned: nextPinned, pinnedAt } : conv,
      ),
    );
    if (backendStatus === 'connected') {
      void sayronApi
        .updateConversation(id, { is_pinned: nextPinned }, backendBaseUrl)
        .then((res) => mergeUpdatedConversation(res.conversation))
        .catch(() => {});
    }
  };

  const handleToggleArchiveConversation = (id: string, nextArchived: boolean) => {
    const archivedAt = nextArchived ? new Date().toISOString() : null;
    setConversations((prev) =>
      prev.map((conv) =>
        conv.id === id
          ? {
              ...conv,
              isArchived: nextArchived,
              archivedAt,
              isPinned: nextArchived ? false : conv.isPinned,
              pinnedAt: nextArchived ? null : conv.pinnedAt,
            }
          : conv,
      ),
    );
    if (backendStatus === 'connected') {
      void sayronApi
        .updateConversation(id, { is_archived: nextArchived }, backendBaseUrl)
        .then((res) => mergeUpdatedConversation(res.conversation))
        .catch(() => {});
    }
  };

  const refreshProjectsList = useCallback(() => {
    if (backendStatus !== 'connected') return;
    void sayronApi
      .listProjects(backendBaseUrl)
      .then((res) => {
        setProjects(
          res.projects.map((p) => ({
            id: p.id,
            name: p.name,
            description: p.description,
            createdAt: p.created_at,
            conversationCount: p.conversation_count,
          })),
        );
      })
      .catch(() => {});
  }, [backendBaseUrl, backendStatus]);

  const handleAssignConversationProject = (conversationId: string, projectId: string | null) => {
    setConversations((prev) =>
      prev.map((conv) => (conv.id === conversationId ? { ...conv, projectId } : conv)),
    );
    if (backendStatus === 'connected') {
      void sayronApi
        .updateConversation(conversationId, { project_id: projectId }, backendBaseUrl)
        .then((res) => {
          mergeUpdatedConversation(res.conversation);
          refreshProjectsList();
        })
        .catch(() => {});
    }
  };

  const handleCreateProjectAndAssign = async (
    conversationId: string,
    name: string,
    description: string,
  ) => {
    if (backendStatus === 'connected') {
      const created = await sayronApi.createProject({ name, description }, backendBaseUrl);
      const p = created.project;
      setProjects((prev) => [
        {
          id: p.id,
          name: p.name,
          description: p.description,
          createdAt: p.created_at,
          conversationCount: 1,
        },
        ...prev,
      ]);
      const updated = await sayronApi.updateConversation(
        conversationId,
        { project_id: p.id },
        backendBaseUrl,
      );
      mergeUpdatedConversation(updated.conversation);
      refreshProjectsList();
      return;
    }

    const nextId = `proj-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    const nextProj: ProjectItem = {
      id: nextId,
      name,
      description,
      createdAt: new Date().toISOString(),
    };
    setProjects((prev) => [nextProj, ...prev]);
    setConversations((prev) =>
      prev.map((conv) => (conv.id === conversationId ? { ...conv, projectId: nextId } : conv)),
    );
  };

  const applyRelockLocal = useCallback(
    (id: string) => {
      setUnlockTokens((prev) => {
        if (!(id in prev)) return prev;
        const next = { ...prev };
        delete next[id];
        return next;
      });
      setConversations((prev) =>
        prev.map((conv) => (conv.id === id ? { ...conv, messages: [] } : conv)),
      );
      if (activeConversationId === id) {
        abortActiveStream();
        setActiveConversationId(null);
        setActiveFocusCategory(null);
      }
    },
    [abortActiveStream, activeConversationId],
  );

  const handleRequestLockAction = (
    conv: Conversation,
    action: 'lock' | 'relock' | 'unlock_permanent',
  ) => {
    if (backendStatus !== 'connected') {
      setLockDialog({
        open: true,
        mode: 'offline',
        conversation: conv,
        error: null,
        busy: false,
      });
      return;
    }

    if (action === 'relock') {
      void sayronApi.relockConversation(conv.id, backendBaseUrl).catch(() => {});
      applyRelockLocal(conv.id);
      return;
    }

    if (action === 'unlock_permanent') {
      setLockDialog({
        open: true,
        mode: 'remove_lock',
        conversation: conv,
        error: null,
        busy: false,
      });
      return;
    }

    if (!passcodeConfigured) {
      setLockDialog({
        open: true,
        mode: 'setup',
        conversation: conv,
        error: null,
        busy: false,
      });
      return;
    }

    void sayronApi
      .setConversationLock(conv.id, { locked: true }, backendBaseUrl)
      .then((res) => {
        setPasscodeConfigured(res.passcode_configured);
        setConversations((prev) =>
          prev.map((c) => (c.id === conv.id ? mapBackendConversation(res.conversation) : c)),
        );
        applyRelockLocal(conv.id);
      })
      .catch((err) => {
        setLockDialog({
          open: true,
          mode: 'setup',
          conversation: conv,
          error: err instanceof Error ? err.message : 'Could not lock conversation.',
          busy: false,
        });
      });
  };

  const handleDeleteConversation = (
    id: string,
    opts?: { unlockToken?: string; passcode?: string },
  ) => {
    setConversations((prev) => prev.filter((conv) => conv.id !== id));
    setUnlockTokens((prev) => {
      if (!(id in prev)) return prev;
      const next = { ...prev };
      delete next[id];
      return next;
    });
    if (activeConversationId === id) {
      abortActiveStream();
      setActiveConversationId(null);
      setActiveFocusCategory(null);
    }
    if (backendStatus === 'connected') {
      void sayronApi
        .deleteConversation(id, backendBaseUrl, opts)
        .then(() => {
          refreshProjectsList();
          return sayronApi.listActivity(50, backendBaseUrl);
        })
        .then((res) => setActivityLogs(res.activity))
        .catch(() => {});
    }
  };

  const handleRequestDeleteConversation = (conv: Conversation) => {
    if (conv.isLocked) {
      if (backendStatus !== 'connected') {
        setLockDialog({
          open: true,
          mode: 'offline',
          conversation: conv,
          error: null,
          busy: false,
        });
        return;
      }
      setLockDialog({
        open: true,
        mode: 'delete_locked',
        conversation: conv,
        error: null,
        busy: false,
      });
      return;
    }
    setDeleteConfirmConv(conv);
  };

  const handleLockDialogSubmit = (passcode: string) => {
    const conv = lockDialog.conversation;
    if (!conv || backendStatus !== 'connected') {
      setLockDialog((prev) => ({ ...prev, open: false, conversation: null, error: null }));
      return;
    }
    setLockDialog((prev) => ({ ...prev, busy: true, error: null }));

    if (lockDialog.mode === 'setup') {
      void sayronApi
        .setConversationLock(conv.id, { locked: true, passcode }, backendBaseUrl)
        .then((res) => {
          setPasscodeConfigured(res.passcode_configured);
          setConversations((prev) =>
            prev.map((c) => (c.id === conv.id ? mapBackendConversation(res.conversation) : c)),
          );
          applyRelockLocal(conv.id);
          setLockDialog({ open: false, mode: 'unlock_open', conversation: null, error: null, busy: false });
        })
        .catch((err) => {
          setLockDialog((prev) => ({
            ...prev,
            busy: false,
            error: err instanceof Error ? err.message : 'Could not set chat lock passcode.',
          }));
        });
      return;
    }

    if (lockDialog.mode === 'unlock_open') {
      void sayronApi
        .unlockConversation(conv.id, passcode, backendBaseUrl)
        .then((res) => {
          const mapped = mapBackendConversation(res.conversation);
          setUnlockTokens((prev) => ({ ...prev, [conv.id]: res.unlock_token }));
          setConversations((prev) => prev.map((c) => (c.id === conv.id ? mapped : c)));
          setLockDialog({ open: false, mode: 'unlock_open', conversation: null, error: null, busy: false });
          openConversationDirect(conv.id, mapped);
        })
        .catch((err) => {
          setLockDialog((prev) => ({
            ...prev,
            busy: false,
            error: err instanceof Error ? err.message : 'Incorrect passcode.',
          }));
        });
      return;
    }

    if (lockDialog.mode === 'remove_lock') {
      void sayronApi
        .setConversationLock(conv.id, { locked: false, passcode }, backendBaseUrl)
        .then((res) => {
          const mapped = mapBackendConversation(res.conversation);
          setUnlockTokens((prev) => {
            if (!(conv.id in prev)) return prev;
            const next = { ...prev };
            delete next[conv.id];
            return next;
          });
          setConversations((prev) => prev.map((c) => (c.id === conv.id ? mapped : c)));
          setLockDialog({ open: false, mode: 'unlock_open', conversation: null, error: null, busy: false });
        })
        .catch((err) => {
          setLockDialog((prev) => ({
            ...prev,
            busy: false,
            error: err instanceof Error ? err.message : 'Incorrect passcode.',
          }));
        });
      return;
    }

    if (lockDialog.mode === 'delete_locked') {
      void sayronApi
        .deleteConversation(conv.id, backendBaseUrl, { passcode })
        .then(() => {
          setConversations((prev) => prev.filter((c) => c.id !== conv.id));
          setUnlockTokens((prev) => {
            if (!(conv.id in prev)) return prev;
            const next = { ...prev };
            delete next[conv.id];
            return next;
          });
          if (activeConversationId === conv.id) {
            abortActiveStream();
            setActiveConversationId(null);
            setActiveFocusCategory(null);
          }
          refreshProjectsList();
          setLockDialog({ open: false, mode: 'unlock_open', conversation: null, error: null, busy: false });
          return sayronApi.listActivity(50, backendBaseUrl);
        })
        .then((res) => {
          if (res) setActivityLogs(res.activity);
        })
        .catch((err) => {
          setLockDialog((prev) => ({
            ...prev,
            busy: false,
            error: err instanceof Error ? err.message : 'Incorrect passcode.',
          }));
        });
    }
  };

  const handleClearAllConversations = () => {
    setConversations([]);
    setUnlockTokens({});
    setActiveConversationId(null);
    setActiveFocusCategory(null);
    if (backendStatus === 'connected') {
      void sayronApi
        .clearConversations(backendBaseUrl)
        .then(() => {
          refreshProjectsList();
          return sayronApi.listActivity(50, backendBaseUrl);
        })
        .then((res) => setActivityLogs(res.activity))
        .catch(() => {});
    }
  };

  const handleCreateProject = (name: string, description: string) => {
    if (backendStatus === 'connected') {
      void sayronApi
        .createProject({ name, description }, backendBaseUrl)
        .then((res) => {
          const p = res.project;
          setProjects((prev) => [
            {
              id: p.id,
              name: p.name,
              description: p.description,
              createdAt: p.created_at,
              conversationCount: p.conversation_count,
            },
            ...prev,
          ]);
        })
        .catch(() => {});
      return;
    }

    const next: ProjectItem = {
      id: `proj-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      name,
      description,
      createdAt: new Date().toISOString(),
    };
    setProjects((prev) => [next, ...prev]);
  };

  const handleDeleteProject = (id: string) => {
    setProjects((prev) => prev.filter((proj) => proj.id !== id));
    if (backendStatus === 'connected') {
      void sayronApi.deleteProject(id, backendBaseUrl).catch(() => {});
    }
  };

  const handleDeleteManagedFile = (fileId: string) => {
    if (backendStatus !== 'connected') return;
    void sayronApi
      .deleteFile(fileId, backendBaseUrl)
      .then(() =>
        Promise.all([
          sayronApi.listFiles(undefined, backendBaseUrl),
          sayronApi.listConversations({ includeMessages: true, baseUrl: backendBaseUrl }),
        ]),
      )
      .then(([filesRes, convRes]) => {
        setManagedFiles(filesRes.files);
        setConversations(convRes.conversations.map(mapBackendConversation));
      })
      .catch(() => {});
  };

  const handleCreateBackup = () => {
    if (backendStatus !== 'connected') return;
    setBackupBusy(true);
    setBackupMessage(null);
    void sayronApi
      .createBackup(backendBaseUrl)
      .then(async (res) => {
        setBackupMessage(`Created backup ${res.backup.filename}.`);
        const listRes = await sayronApi.listBackups(backendBaseUrl);
        setBackups(listRes.backups);
      })
      .catch((err) => {
        setBackupMessage(err instanceof Error ? err.message : 'Backup failed.');
      })
      .finally(() => setBackupBusy(false));
  };

  const handleRestoreBackup = (filename: string) => {
    if (backendStatus !== 'connected') return;
    setBackupBusy(true);
    setBackupMessage(null);
    void sayronApi
      .restoreBackup(filename, backendBaseUrl)
      .then(async (res) => {
        setBackupMessage(
          `Restored from ${res.restored_from}${
            res.safety_backup ? ` (safety backup: ${res.safety_backup})` : ''
          }.`,
        );
        await hydrateFromBackend(backendBaseUrl);
      })
      .catch((err) => {
        setBackupMessage(err instanceof Error ? err.message : 'Restore failed.');
      })
      .finally(() => setBackupBusy(false));
  };

  // Stage 5 multi-model provider & OS keyring credential actions
  const refreshProvidersAndModels = useCallback(async () => {
    const [provRes, modelRes, routingRes] = await Promise.all([
      sayronApi.listProviders(backendBaseUrl),
      sayronApi.listModels(backendBaseUrl),
      sayronApi.getRoutingStatus(backendBaseUrl).catch(() => null),
    ]);
    if (provRes.credential_storage) {
      setCredentialStorage(provRes.credential_storage);
    }
    setSettings((prev) => ({
      ...prev,
      models: {
        ...prev.models,
        providers: provRes.providers.map(mapBackendProvider),
      },
    }));
    setModelRegistry(modelRes.models);
    if (routingRes) {
      setRoutingStatus(routingRes);
    }
  }, [backendBaseUrl]);

  const assertBackendOnline = useCallback(() => {
    if (backendStatus !== 'connected') {
      throw new Error('Backend Offline — Run SAYRON Desktop to use this feature');
    }
  }, [backendStatus]);

  const handleBackendActionError = useCallback((err: unknown): never => {
    if (err instanceof ApiClientError && err.code === 'unreachable') {
      setBackendStatus('offline');
      setCredentialStorage(null);
      setModelRegistry([]);
      setBackendError(err.message);
      throw new Error('Backend Offline — Run SAYRON Desktop to use this feature');
    }
    throw err;
  }, []);

  const handleSaveProviderConfig = useCallback(
    async (
      providerId: string,
      patch: {
        base_url?: string;
        default_model?: string;
        models?: string[];
        enabled?: boolean;
        timeout_seconds?: number;
      },
    ) => {
      assertBackendOnline();
      try {
        await sayronApi.updateProvider(providerId, patch, backendBaseUrl);
        await refreshProvidersAndModels();
      } catch (err) {
        handleBackendActionError(err);
      }
    },
    [assertBackendOnline, backendBaseUrl, handleBackendActionError, refreshProvidersAndModels],
  );

  const handleCreateCustomProvider = useCallback(
    async (payload: {
      name: string;
      base_url: string;
      default_model: string;
      models?: string[];
      tier?: 'free-local' | 'free-tier' | 'optional-paid';
      note?: string;
    }) => {
      assertBackendOnline();
      try {
        await sayronApi.createCustomProvider(payload, backendBaseUrl);
        await refreshProvidersAndModels();
      } catch (err) {
        handleBackendActionError(err);
      }
    },
    [assertBackendOnline, backendBaseUrl, handleBackendActionError, refreshProvidersAndModels],
  );

  const handleDeleteCustomProvider = useCallback(
    async (providerId: string) => {
      assertBackendOnline();
      try {
        await sayronApi.deleteCustomProvider(providerId, backendBaseUrl);
        await refreshProvidersAndModels();
      } catch (err) {
        handleBackendActionError(err);
      }
    },
    [assertBackendOnline, backendBaseUrl, handleBackendActionError, refreshProvidersAndModels],
  );

  const handleSaveProviderCredential = useCallback(
    async (providerId: string, apiKey: string): Promise<string> => {
      assertBackendOnline();
      try {
        const res = await sayronApi.setProviderCredential(providerId, apiKey, backendBaseUrl);
        await refreshProvidersAndModels();
        return res.masked_key;
      } catch (err) {
        return handleBackendActionError(err);
      }
    },
    [assertBackendOnline, backendBaseUrl, handleBackendActionError, refreshProvidersAndModels],
  );

  const handleDeleteProviderCredential = useCallback(
    async (providerId: string) => {
      assertBackendOnline();
      try {
        await sayronApi.deleteProviderCredential(providerId, backendBaseUrl);
        await refreshProvidersAndModels();
      } catch (err) {
        handleBackendActionError(err);
      }
    },
    [assertBackendOnline, backendBaseUrl, handleBackendActionError, refreshProvidersAndModels],
  );

  const handleTestProvider = useCallback(
    async (providerId: string): Promise<ProviderHealthResult> => {
      assertBackendOnline();
      try {
        const res = await sayronApi.testProvider(providerId, backendBaseUrl);
        await refreshProvidersAndModels();
        return res.result;
      } catch (err) {
        return handleBackendActionError(err);
      }
    },
    [assertBackendOnline, backendBaseUrl, handleBackendActionError, refreshProvidersAndModels],
  );

  const handleTestPreviewProvider = useCallback(
    async (providerId: string): Promise<ProviderHealthResult> => {
      const res = await previewProvidersApi.testProvider(providerId);
      setPreviewProviders((prev) =>
        prev.map((p) => (p.id === res.provider.id ? res.provider : p)),
      );
      if (res.provider.id === 'gemini') {
        setPreviewGeminiReady(Boolean(res.provider.is_configured));
      }
      return res.result;
    },
    [],
  );

  const refreshChatStateFromBackend = useCallback(async () => {
    const [convRes, filesRes, activityRes, routingRes] = await Promise.all([
      sayronApi.listConversations({ includeMessages: true, baseUrl: backendBaseUrl }),
      sayronApi.listFiles(undefined, backendBaseUrl),
      sayronApi.listActivity(50, backendBaseUrl),
      sayronApi.getRoutingStatus(backendBaseUrl).catch(() => null),
    ]);
    setConversations((prev) => {
      const prevMap = new Map(prev.map((c) => [c.id, c]));
      return convRes.conversations.map((raw) => {
        const mapped = mapBackendConversation(raw);
        const existing = prevMap.get(mapped.id);
        if (mapped.isLocked && existing && existing.messages.length > 0 && mapped.messages.length === 0) {
          return { ...mapped, messages: existing.messages };
        }
        return mapped;
      });
    });
    setManagedFiles(filesRes.files);
    setActivityLogs(activityRes.activity);
    if (routingRes) {
      setRoutingStatus(routingRes);
    }
  }, [backendBaseUrl]);

  const streamPrivateTurn = useCallback(
    (
      userText: string,
      priorHistory: Array<{ role: 'user' | 'assistant'; content: string }>,
      useAgentMode: boolean,
    ) => {
      const controller = new AbortController();
      activeStreamRef.current = controller;
      setIsSending(true);
      setStreamingText('');

      void (async () => {
        let collected = '';
        let terminalAdded = false;
        try {
          await sayronApi.streamPrivateChat(
            {
              messages: priorHistory,
              content: userText,
              agent_mode: useAgentMode,
            },
            (event) => {
              if (event.type === 'delta') {
                collected += event.text;
                setStreamingText((prev) => prev + event.text);
              } else if (event.type === 'done') {
                terminalAdded = true;
                setStreamingText('');
                const assistantMsg: ChatMessage = {
                  id: `priv-a-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                  role: 'assistant',
                  content: event.content,
                  createdAt: new Date().toISOString(),
                  agentMode: false,
                  status: 'sent',
                  routing: event.routing ?? null,
                };
                setPrivacySession((prev) =>
                  prev ? { ...prev, messages: [...prev.messages, assistantMsg] } : null,
                );
              } else if (event.type === 'error') {
                terminalAdded = true;
                setStreamingText('');
                const partial = (event.partial_text ?? collected).trim();
                const errorBody = partial
                  ? `${partial}\n\n[Generation interrupted: ${event.message}]`
                  : event.message;
                const assistantMsg: ChatMessage = {
                  id: `priv-e-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                  role: 'assistant',
                  content: errorBody,
                  createdAt: new Date().toISOString(),
                  agentMode: false,
                  status: event.code === 'missing_config' ? 'unconfigured' : 'error',
                };
                setPrivacySession((prev) =>
                  prev ? { ...prev, messages: [...prev.messages, assistantMsg] } : null,
                );
              }
            },
            { baseUrl: backendBaseUrl, signal: controller.signal },
          );
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') {
            if (!terminalAdded && collected.trim()) {
              const partialMsg: ChatMessage = {
                id: `priv-s-${Date.now()}`,
                role: 'assistant',
                content: `${collected.trim()}\n\n[Generation stopped by user.]`,
                createdAt: new Date().toISOString(),
                agentMode: false,
                status: 'error',
              };
              setPrivacySession((prev) =>
                prev ? { ...prev, messages: [...prev.messages, partialMsg] } : null,
              );
            }
            return;
          }
          if (err instanceof ApiClientError && err.code === 'unreachable') {
            setBackendStatus('offline');
          }
          const errMsg: ChatMessage = {
            id: `priv-e-${Date.now()}`,
            role: 'assistant',
            content:
              err instanceof Error
                ? err.message
                : `Could not reach local FastAPI backend at ${backendBaseUrl}.`,
            createdAt: new Date().toISOString(),
            agentMode: false,
            status: 'error',
          };
          setPrivacySession((prev) =>
            prev ? { ...prev, messages: [...prev.messages, errMsg] } : null,
          );
        } finally {
          if (activeStreamRef.current === controller) {
            activeStreamRef.current = null;
          }
          setStreamingText('');
          setIsSending(false);
        }
      })();
    },
    [backendBaseUrl],
  );

  const streamPreviewGeminiTurn = useCallback(
    (opts: {
      targetConversationId: string | null;
      isPrivacy: boolean;
      userText: string;
      priorHistory: Array<{ role: 'user' | 'assistant'; content: string }>;
      useAgentMode: boolean;
      focusCategory: FocusCategory | null;
    }) => {
      const controller = new AbortController();
      activeStreamRef.current = controller;
      setIsSending(true);
      setStreamingText('');

      const appendAssistant = (msg: ChatMessage) => {
        if (opts.isPrivacy) {
          setPrivacySession((prev) =>
            prev ? { ...prev, messages: [...prev.messages, msg] } : null,
          );
          return;
        }
        if (!opts.targetConversationId) return;
        const targetId = opts.targetConversationId;
        setConversations((prev) =>
          prev
            .map((conv) =>
              conv.id === targetId
                ? { ...conv, updatedAt: msg.createdAt, messages: [...conv.messages, msg] }
                : conv,
            )
            .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)),
        );
      };

      void (async () => {
        let collected = '';
        let terminalAdded = false;
        try {
          await previewGeminiApi.streamChat(
            {
              messages: opts.priorHistory,
              content: opts.userText,
              agent_mode: opts.useAgentMode,
              focus_category: opts.focusCategory,
              privacy_session: opts.isPrivacy,
            },
            (event) => {
              if (event.type === 'delta') {
                collected += event.text;
                setStreamingText((prev) => prev + event.text);
              } else if (event.type === 'done') {
                terminalAdded = true;
                setStreamingText('');
                appendAssistant({
                  id: `${opts.isPrivacy ? 'priv-a' : 'msg-a'}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                  role: 'assistant',
                  content: event.content,
                  createdAt: new Date().toISOString(),
                  agentMode: false,
                  status: 'sent',
                });
              } else if (event.type === 'error') {
                terminalAdded = true;
                setStreamingText('');
                if (event.code === 'missing_config') {
                  setPreviewGeminiReady(false);
                }
                const partial = (event.partial_text ?? collected).trim();
                const body = partial
                  ? `${partial}\n\n[Generation interrupted: ${event.message}]`
                  : event.message;
                appendAssistant({
                  id: `${opts.isPrivacy ? 'priv-e' : 'msg-e'}-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                  role: 'assistant',
                  content: body,
                  createdAt: new Date().toISOString(),
                  agentMode: false,
                  status: event.code === 'missing_config' ? 'unconfigured' : 'error',
                });
              }
            },
            controller.signal,
          );
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') {
            if (!terminalAdded && collected.trim()) {
              appendAssistant({
                id: `${opts.isPrivacy ? 'priv-s' : 'msg-s'}-${Date.now()}`,
                role: 'assistant',
                content: `${collected.trim()}\n\n[Generation stopped by user.]`,
                createdAt: new Date().toISOString(),
                agentMode: false,
                status: 'error',
              });
            }
            return;
          }
          appendAssistant({
            id: `${opts.isPrivacy ? 'priv-e' : 'msg-e'}-${Date.now()}`,
            role: 'assistant',
            content:
              err instanceof Error
                ? err.message
                : 'Could not reach the server-side Gemini endpoint.',
            createdAt: new Date().toISOString(),
            agentMode: false,
            status: 'error',
          });
        } finally {
          if (activeStreamRef.current === controller) {
            activeStreamRef.current = null;
          }
          setStreamingText('');
          setIsSending(false);
        }
      })();
    },
    [],
  );

  const handleRetryLastMessage = useCallback(() => {
    if (isSending) return;
    if (backendStatus !== 'connected' && !previewGeminiReady) return;

    // Retry strictly in memory when inside a Privacy Session.
    if (privacySession) {
      const msgs = [...privacySession.messages];
      if (msgs.length === 0) return;
      const last = msgs[msgs.length - 1];
      if (last.role === 'assistant' && (last.status === 'error' || last.status === 'unconfigured')) {
        msgs.pop();
      }
      const lastUserIndex = msgs.map((m) => m.role).lastIndexOf('user');
      if (lastUserIndex === -1) return;
      const targetUser = msgs[lastUserIndex];
      const priorHistory = msgs
        .slice(0, lastUserIndex)
        .filter(
          (m): m is ChatMessage & { role: 'user' | 'assistant' } =>
            (m.role === 'user' || m.role === 'assistant') &&
            m.status !== 'error' &&
            m.status !== 'unconfigured' &&
            m.content.trim().length > 0,
        )
        .map((m) => ({ role: m.role, content: m.content }));

      setPrivacySession((prev) => (prev ? { ...prev, messages: msgs } : null));
      if (backendStatus === 'connected') {
        streamPrivateTurn(targetUser.content, priorHistory, targetUser.agentMode);
      } else {
        streamPreviewGeminiTurn({
          targetConversationId: null,
          isPrivacy: true,
          userText: targetUser.content,
          priorHistory,
          useAgentMode: targetUser.agentMode,
          focusCategory: null,
        });
      }
      return;
    }

    if (!activeConversationId) return;
    const convId = activeConversationId;

    // Preview/mobile server-side Gemini retry path when local FastAPI backend is offline.
    if (backendStatus !== 'connected') {
      const targetConv = conversations.find((c) => c.id === convId);
      if (!targetConv) return;
      const msgs = [...targetConv.messages];
      const last = msgs[msgs.length - 1];
      if (last && last.role === 'assistant' && (last.status === 'error' || last.status === 'unconfigured')) {
        msgs.pop();
      }
      const lastUserIndex = msgs.map((m) => m.role).lastIndexOf('user');
      if (lastUserIndex === -1) return;
      const targetUser = msgs[lastUserIndex];
      const priorHistory = msgs
        .slice(0, lastUserIndex)
        .filter(
          (m): m is ChatMessage & { role: 'user' | 'assistant' } =>
            (m.role === 'user' || m.role === 'assistant') &&
            m.status !== 'error' &&
            m.status !== 'unconfigured' &&
            m.content.trim().length > 0,
        )
        .map((m) => ({ role: m.role, content: m.content }));
      setConversations((prev) =>
        prev.map((c) => (c.id === convId ? { ...c, messages: msgs } : c)),
      );
      streamPreviewGeminiTurn({
        targetConversationId: convId,
        isPrivacy: false,
        userText: targetUser.content,
        priorHistory,
        useAgentMode: targetUser.agentMode,
        focusCategory: targetConv.workspaceType === 'focus' ? targetConv.focusCategory ?? 'general' : null,
      });
      return;
    }

    const controller = new AbortController();
    activeStreamRef.current = controller;
    setIsSending(true);
    setStreamingText('');

    void (async () => {
      try {
        await sayronApi.retryChat(
          convId,
          (event) => {
            if (event.type === 'delta') {
              setStreamingText((prev) => prev + event.text);
            } else if (event.type === 'done') {
              setStreamingText('');
              if (event.routing && event.assistant_message?.id) {
                const msgId = event.assistant_message.id;
                const info = event.routing;
                setMessageRoutingMap((prev) => ({ ...prev, [msgId]: info }));
              }
            } else if (event.type === 'error') {
              setStreamingText('');
            }
          },
          { baseUrl: backendBaseUrl, signal: controller.signal },
        );
        await refreshChatStateFromBackend();
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') {
          await refreshChatStateFromBackend().catch(() => {});
          return;
        }
        setBackendError(
          err instanceof Error
            ? err.message
            : `Could not reach local FastAPI backend at ${backendBaseUrl}.`,
        );
      } finally {
        if (activeStreamRef.current === controller) {
          activeStreamRef.current = null;
        }
        setStreamingText('');
        setIsSending(false);
      }
    })();
  }, [
    activeConversationId,
    backendBaseUrl,
    backendStatus,
    conversations,
    isSending,
    previewGeminiReady,
    privacySession,
    refreshChatStateFromBackend,
    streamPreviewGeminiTurn,
    streamPrivateTurn,
  ]);

  const handleSendMessage = (text: string, attachments: AttachmentItem[], rawFiles: File[]) => {
    // Privacy Session path: strictly RAM-only, never writes to SQLite, localStorage, files, or logs.
    if (privacySession) {
      const now = new Date().toISOString();
      const userMessage: ChatMessage = {
        id: `priv-u-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
        role: 'user',
        content: text,
        createdAt: now,
        agentMode,
        status: 'sent',
      };

      const priorHistory = privacySession.messages
        .filter(
          (m): m is ChatMessage & { role: 'user' | 'assistant' } =>
            (m.role === 'user' || m.role === 'assistant') &&
            m.status !== 'error' &&
            m.status !== 'unconfigured' &&
            m.content.trim().length > 0,
        )
        .map((m) => ({ role: m.role, content: m.content }));

      if (backendStatus === 'connected') {
        setPrivacySession((prev) =>
          prev ? { ...prev, messages: [...prev.messages, userMessage] } : null,
        );
        streamPrivateTurn(text, priorHistory, agentMode);
        dispatchUnifiedChatIntent(text, {
          isPrivacy: true,
          projectId: null,
          focusCategory: null,
        });
        if (agentMode && text.trim()) {
          launchChatAgentPlan(text, {
            isPrivacy: true,
            projectId: null,
            focusCategory: null,
          });
        }
        return;
      }

      if (previewGeminiReady) {
        setPrivacySession((prev) =>
          prev ? { ...prev, messages: [...prev.messages, userMessage] } : null,
        );
        streamPreviewGeminiTurn({
          targetConversationId: null,
          isPrivacy: true,
          userText: text,
          priorHistory,
          useAgentMode: agentMode,
          focusCategory: null,
        });
        return;
      }

      const offlineNotice: ChatMessage = {
        id: `priv-s-${Date.now()}`,
        role: 'assistant',
        content:
          'GEMINI_API_KEY is not configured in Settings > Secrets yet, and the local FastAPI backend is offline. Add GEMINI_API_KEY in Settings > Secrets to chat from mobile/preview, or run SAYRON Desktop.',
        createdAt: now,
        agentMode: false,
        status: 'unconfigured',
      };
      setPrivacySession((prev) =>
        prev ? { ...prev, messages: [...prev.messages, userMessage, offlineNotice] } : null,
      );
      return;
    }

    const title = createConversationTitle(text, attachments);
    const createWorkspaceType = activeFocusCategory ? 'focus' : 'standard';
    const createFocusCategory = activeFocusCategory ?? null;

    // Online path: persist files & messages in SQLite and stream real replies from Core AI Brain.
    if (backendStatus === 'connected') {
      const existingConv = activeConversationId
        ? conversations.find((c) => c.id === activeConversationId)
        : null;
      dispatchUnifiedChatIntent(text, {
        isPrivacy: false,
        projectId: existingConv?.projectId ?? null,
        focusCategory: createFocusCategory,
      });
      if (agentMode && text.trim()) {
        launchChatAgentPlan(text, {
          isPrivacy: false,
          projectId: existingConv?.projectId ?? null,
          focusCategory: createFocusCategory,
        });
      }
      const controller = new AbortController();
      activeStreamRef.current = controller;
      setIsSending(true);
      setStreamingText('');

      void (async () => {
        try {
          let convId = activeConversationId;
          if (!convId) {
            const created = await sayronApi.createConversation(
              {
                title,
                agent_mode_used: agentMode,
                workspace_type: createWorkspaceType,
                focus_category: createFocusCategory,
              },
              backendBaseUrl,
            );
            convId = created.conversation.id;
            setActiveConversationId(convId);
            setConversations((prev) => [mapBackendConversation(created.conversation), ...prev]);
          }

          const uploadedIds: string[] = [];
          for (const rawFile of rawFiles) {
            const uploaded = await sayronApi.uploadFile(rawFile, {
              conversationId: convId,
              baseUrl: backendBaseUrl,
            });
            uploadedIds.push(uploaded.file.id);
          }

          // Optimistically show the user message while streaming begins.
          const optimisticId = `pending-${Date.now()}`;
          const now = new Date().toISOString();
          setConversations((prev) =>
            prev.map((conv) =>
              conv.id === convId
                ? {
                    ...conv,
                    updatedAt: now,
                    messages: [
                      ...conv.messages,
                      {
                        id: optimisticId,
                        role: 'user',
                        content: text,
                        createdAt: now,
                        agentMode,
                        attachments: attachments.length > 0 ? attachments : undefined,
                        status: 'sent',
                      },
                    ],
                  }
                : conv,
            ),
          );

          await sayronApi.streamChat(
            {
              conversation_id: convId,
              content: text,
              agent_mode: agentMode,
              file_ids: uploadedIds,
              workspace_type: createWorkspaceType,
              focus_category: createFocusCategory,
            },
            (event) => {
              if (event.type === 'meta') {
                setConversations((prev) =>
                  prev.map((conv) =>
                    conv.id === convId
                      ? {
                          ...conv,
                          messages: conv.messages.map((m) =>
                            m.id === optimisticId ? mapBackendMessage(event.user_message) : m,
                          ),
                        }
                      : conv,
                  ),
                );
              } else if (event.type === 'delta') {
                setStreamingText((prev) => prev + event.text);
              } else if (event.type === 'done') {
                setStreamingText('');
                if (event.routing && event.assistant_message?.id) {
                  const msgId = event.assistant_message.id;
                  const info = event.routing;
                  setMessageRoutingMap((prev) => ({ ...prev, [msgId]: info }));
                }
              } else if (event.type === 'error') {
                setStreamingText('');
              }
            },
            { baseUrl: backendBaseUrl, signal: controller.signal },
          );

          await refreshChatStateFromBackend();
        } catch (err) {
          if (err instanceof DOMException && err.name === 'AbortError') {
            await refreshChatStateFromBackend().catch(() => {});
            return;
          }
          if (err instanceof ApiClientError && err.code === 'unreachable') {
            setBackendStatus('offline');
          }
          setBackendError(
            err instanceof Error
              ? err.message
              : `Could not reach local FastAPI backend at ${backendBaseUrl}.`,
          );
          await refreshChatStateFromBackend().catch(() => {});
        } finally {
          if (activeStreamRef.current === controller) {
            activeStreamRef.current = null;
          }
          setStreamingText('');
          setIsSending(false);
        }
      })();
      return;
    }

    // Preview/mobile fallback path: use server-side /api/gemini/stream when GEMINI_API_KEY is set in Secrets.
    const now = new Date().toISOString();
    const userMessage: ChatMessage = {
      id: `msg-${Date.now()}-u`,
      role: 'user',
      content: text,
      createdAt: now,
      agentMode,
      attachments: attachments.length > 0 ? attachments : undefined,
      status: 'sent',
    };

    let targetId = activeConversationId;
    let priorHistory: Array<{ role: 'user' | 'assistant'; content: string }> = [];
    let resolvedFocusCategory: FocusCategory | null = createFocusCategory;

    if (targetId) {
      const existing = conversations.find((conv) => conv.id === targetId);
      if (existing) {
        resolvedFocusCategory =
          existing.workspaceType === 'focus' ? existing.focusCategory ?? 'general' : createFocusCategory;
        priorHistory = existing.messages
          .filter(
            (m): m is ChatMessage & { role: 'user' | 'assistant' } =>
              (m.role === 'user' || m.role === 'assistant') &&
              m.status !== 'error' &&
              m.status !== 'unconfigured' &&
              m.content.trim().length > 0,
          )
          .map((m) => ({ role: m.role, content: m.content }));
      }
    }

    if (previewGeminiReady) {
      if (!targetId) {
        targetId = `conv-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
        setConversations((prev) => [
          {
            id: targetId!,
            title,
            createdAt: now,
            updatedAt: now,
            projectId: null,
            agentModeUsed: agentMode,
            workspaceType: createWorkspaceType,
            focusCategory: createFocusCategory,
            messages: [userMessage],
          },
          ...prev,
        ]);
        setActiveConversationId(targetId);
      } else {
        const currentTargetId = targetId;
        setConversations((prev) =>
          prev
            .map((conv) =>
              conv.id === currentTargetId
                ? {
                    ...conv,
                    updatedAt: now,
                    agentModeUsed: conv.agentModeUsed || agentMode,
                    messages: [...conv.messages, userMessage],
                  }
                : conv,
            )
            .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)),
        );
      }

      streamPreviewGeminiTurn({
        targetConversationId: targetId,
        isPrivacy: false,
        userText: text,
        priorHistory,
        useAgentMode: agentMode,
        focusCategory: resolvedFocusCategory,
      });
      return;
    }

    const notice: ChatMessage = {
      id: `msg-${Date.now()}-s`,
      role: 'assistant',
      content:
        'GEMINI_API_KEY is not configured in Settings > Secrets yet, and the local FastAPI backend is offline. Add GEMINI_API_KEY in Settings > Secrets to chat right from mobile or preview, or run SAYRON Desktop on Windows.',
      createdAt: now,
      agentMode: false,
      status: 'unconfigured',
    };

    if (!targetId) {
      targetId = `conv-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
      setConversations((prev) => [
        {
          id: targetId!,
          title,
          createdAt: now,
          updatedAt: now,
          projectId: null,
          agentModeUsed: agentMode,
          workspaceType: createWorkspaceType,
          focusCategory: createFocusCategory,
          messages: [userMessage, notice],
        },
        ...prev,
      ]);
      setActiveConversationId(targetId);
    } else {
      const currentTargetId = targetId;
      setConversations((prev) =>
        prev
          .map((conv) =>
            conv.id === currentTargetId
              ? {
                  ...conv,
                  updatedAt: now,
                  agentModeUsed: conv.agentModeUsed || agentMode,
                  messages: [...conv.messages, userMessage, notice],
                }
              : conv,
          )
          .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)),
      );
    }
  };

  const activeConversation =
    activeConversationId !== null
      ? conversations.find((conv) => conv.id === activeConversationId) ?? null
      : null;

  const focusWorkspaces = conversations.filter((conv) => conv.workspaceType === 'focus');

  const densityClass = settings.appearance.density === 'compact' ? 'text-[13px]' : '';

  return (
    <div
      className={`h-screen w-screen overflow-hidden flex bg-app text-ink ${densityClass}`}
    >
      {sidebarOpen && (
        <div
          aria-hidden="true"
          onClick={() => setSidebarOpen(false)}
          className="fixed inset-0 bg-overlay z-20 md:hidden"
        />
      )}

      <div
        className={
          sidebarOpen
            ? 'fixed inset-y-0 left-0 z-30 md:static md:z-auto h-full shrink-0'
            : 'hidden'
        }
      >
        <Sidebar
          open={sidebarOpen}
          activeNav={activeNav}
          activeConversationId={privacySession ? null : activeConversationId}
          conversations={conversations}
          projects={projects}
          unlockedConversationIds={new Set(Object.keys(unlockTokens))}
          searchQuery={searchQuery}
          searchInputRef={searchInputRef}
          onSearchChange={setSearchQuery}
          onToggleOpen={() => setSidebarOpen((prev) => !prev)}
          onNewChat={handleNewChat}
          onSelectNav={handleSelectNav}
          onSelectConversation={handleSelectConversation}
          onRenameConversation={handleRenameConversation}
          onTogglePinConversation={handleTogglePinConversation}
          onToggleArchiveConversation={handleToggleArchiveConversation}
          onOpenProjectAssign={(conv) => setProjectAssignConv(conv)}
          onRequestLockAction={handleRequestLockAction}
          onRequestDeleteConversation={handleRequestDeleteConversation}
          displayName={settings.general.displayName}
          organization={settings.general.organization}
        />
      </div>

      <main className="flex-1 flex flex-col min-w-0 h-full overflow-hidden">
        {activeNav === 'chat' && (
          <ChatView
            sidebarOpen={sidebarOpen}
            onOpenSidebar={() => setSidebarOpen(true)}
            conversation={activeConversation}
            activeFocusCategory={activeFocusCategory}
            focusWorkspaces={focusWorkspaces}
            privacySession={privacySession}
            sessionResetCounter={sessionResetCounter}
            agentMode={agentMode}
            onToggleAgentMode={() => setAgentMode((prev) => !prev)}
            sendOnEnter={settings.general.sendOnEnter}
            voiceInputEnabled={settings.voice.inputEnabled}
            voiceLanguage={settings.voice.language}
            voiceOutputEnabled={settings.voice.outputEnabled ?? true}
            voiceAutoRead={settings.voice.autoReadReplies}
            voiceId={settings.voice.voiceId}
            voiceSpeed={settings.voice.speechSpeed ?? 1.0}
            voiceVolume={settings.voice.volume ?? 1.0}
            voicePushToTalk={Boolean(settings.voice.pushToTalk)}
            fontScale={settings.appearance.fontScale}
            isSending={isSending}
            streamingText={streamingText}
            backendConnected={backendStatus === 'connected' || previewGeminiReady}
            showRoutingDetails={settings.routing.showRoutingDetails}
            messageRoutingMap={messageRoutingMap}
            onSendMessage={handleSendMessage}
            onStopGeneration={handleStopGeneration}
            onRetryLastMessage={handleRetryLastMessage}
            onFreshStart={handleFreshStart}
            onStartFocusMode={handleStartFocusMode}
            onResumeFocusWorkspace={handleResumeFocusWorkspace}
            onExitFocusMode={handleExitFocusMode}
            onStartPrivacySession={handleStartPrivacySession}
            onEndPrivacySession={handleEndPrivacySession}
            computerPanel={
              <ComputerInlinePanel
                status={computerStatus}
                task={computerTask}
                pendingApprovals={computerApprovals}
                busy={computerBusy}
                error={computerError}
                onResolveApproval={handleResolveComputerApproval}
                onEmergencyStop={handleComputerEmergencyStop}
                onResetEmergencyStop={handleComputerResetEmergencyStop}
                onOpenSettings={() => {
                  setActiveSettingsSection('security');
                  setActiveNav('settings');
                }}
                onDismiss={() => {
                  setComputerTask(null);
                  setComputerError(null);
                }}
              />
            }
            browserPanel={
              <BrowserInlinePanel
                session={browserSession}
                task={browserTask}
                pendingApprovals={browserApprovals}
                busy={browserBusy}
                error={browserError}
                onResolveApproval={handleResolveBrowserApproval}
                onEmergencyStop={handleBrowserEmergencyStop}
                onResetEmergencyStop={handleBrowserResetEmergencyStop}
                onOpenSettings={() => {
                  setActiveSettingsSection('security');
                  setActiveNav('settings');
                }}
                onDismiss={() => {
                  setBrowserTask(null);
                  setBrowserError(null);
                }}
              />
            }
            agentPanel={
              <AgentInlinePanel
                task={agentTask}
                plan={agentPlan}
                approvals={agentApprovals}
                emergencyStopped={agentEmergencyStopped}
                busy={agentBusy}
                error={agentError}
                backendConnected={backendStatus === 'connected'}
                agentModeActive={agentMode}
                onApprovePlan={() => {
                  if (!agentTask) return;
                  void runAgentAction(() =>
                    sayronApi.approveAgentPlan(agentTask.task_id, '', backendBaseUrl),
                  );
                }}
                onRejectPlan={() => {
                  if (!agentTask) return;
                  void runAgentAction(() =>
                    sayronApi.rejectAgentPlan(agentTask.task_id, '', backendBaseUrl),
                  );
                }}
                onStart={() => {
                  if (!agentTask) return;
                  void runAgentAction(() =>
                    sayronApi.startAgentTask(agentTask.task_id, backendBaseUrl).then((res) => {
                      refreshBrowserStatus();
                      return res;
                    }),
                  );
                }}
                onPause={() => {
                  if (!agentTask) return;
                  void runAgentAction(() =>
                    sayronApi.pauseAgentTask(agentTask.task_id, backendBaseUrl),
                  );
                }}
                onResume={() => {
                  if (!agentTask) return;
                  void runAgentAction(() =>
                    sayronApi.resumeAgentTask(agentTask.task_id, backendBaseUrl),
                  );
                }}
                onCancel={() => {
                  if (!agentTask) return;
                  void runAgentAction(() =>
                    sayronApi.cancelAgentTask(agentTask.task_id, backendBaseUrl),
                  );
                }}
                onReplan={() => {
                  if (!agentTask) return;
                  void runAgentAction(() =>
                    sayronApi.replanAgentTask(agentTask.task_id, {}, backendBaseUrl),
                  );
                }}
                onResolveApproval={(approvalId, approved) => {
                  if (!agentTask) return;
                  void runAgentAction(() =>
                    sayronApi.resolveAgentApproval(
                      agentTask.task_id,
                      approvalId,
                      approved,
                      '',
                      backendBaseUrl,
                    ),
                  );
                }}
                onEmergencyStop={handleAgentEmergencyStop}
                onResetEmergencyStop={handleAgentResetEmergencyStop}
                onOpenActivity={() => setActiveNav('activity')}
                onDismiss={() => {
                  setAgentTask(null);
                  setAgentPlan(null);
                  setAgentApprovals([]);
                  setAgentError(null);
                }}
              />
            }
          />
        )}

        {activeNav === 'projects' && (
          <ProjectsView
            sidebarOpen={sidebarOpen}
            onOpenSidebar={() => setSidebarOpen(true)}
            projects={projects}
            onCreateProject={handleCreateProject}
            onDeleteProject={handleDeleteProject}
          />
        )}

        {activeNav === 'media' && (
          <FilesCollectionView
            mode="media"
            sidebarOpen={sidebarOpen}
            onOpenSidebar={() => setSidebarOpen(true)}
            conversations={conversations}
            managedFiles={managedFiles}
            backendConnected={backendStatus === 'connected'}
            onOpenConversation={handleSelectConversation}
            onDeleteManagedFile={handleDeleteManagedFile}
          />
        )}

        {activeNav === 'files' && (
          <FilesCollectionView
            mode="files"
            sidebarOpen={sidebarOpen}
            onOpenSidebar={() => setSidebarOpen(true)}
            conversations={conversations}
            managedFiles={managedFiles}
            backendConnected={backendStatus === 'connected'}
            onOpenConversation={handleSelectConversation}
            onDeleteManagedFile={handleDeleteManagedFile}
          />
        )}

        {activeNav === 'automations' && (
          <AutomationsView
            sidebarOpen={sidebarOpen}
            onOpenSidebar={() => setSidebarOpen(true)}
            backendConnected={backendStatus === 'connected'}
            backendBaseUrl={backendBaseUrl}
            privacySessionActive={Boolean(privacySession)}
            activeFocusCategory={activeFocusCategory}
          />
        )}

        {activeNav === 'activity' && (
          <ActivityView
            sidebarOpen={sidebarOpen}
            onOpenSidebar={() => setSidebarOpen(true)}
            conversations={conversations}
            backendEvents={backendEvents}
            activityLogs={activityLogs}
            backendConnected={backendStatus === 'connected'}
            backendBaseUrl={backendBaseUrl}
            privacySessionActive={Boolean(privacySession)}
          />
        )}

        {activeNav === 'settings' && (
          <SettingsView
            sidebarOpen={sidebarOpen}
            onOpenSidebar={() => setSidebarOpen(true)}
            activeSection={activeSettingsSection}
            onSelectSection={setActiveSettingsSection}
            settings={settings}
            onUpdateSettings={handleUpdateSettings}
            projects={projects}
            conversationCount={conversations.length}
            onClearAllConversations={handleClearAllConversations}
            backendStatus={backendStatus}
            backendError={backendError}
            health={health}
            systemInfo={systemInfo}
            desktopInfo={desktopInfo}
            modules={modules}
            modulesFromBackend={modulesFromBackend}
            runningInTauri={runningInTauri}
            onRefreshSystemInfo={() => void refreshSystemStatus()}
            backups={backups}
            backupBusy={backupBusy}
            backupMessage={backupMessage}
            onCreateBackup={handleCreateBackup}
            onRestoreBackup={handleRestoreBackup}
            credentialStorage={credentialStorage}
            modelRegistry={modelRegistry}
            routingStatus={routingStatus}
            onRefreshRoutingStatus={() => {
              if (backendStatus === 'connected') {
                void sayronApi
                  .getRoutingStatus(backendBaseUrl)
                  .then((res) => setRoutingStatus(res))
                  .catch(() => {});
              }
            }}
            onSaveProviderConfig={handleSaveProviderConfig}
            onCreateCustomProvider={handleCreateCustomProvider}
            onDeleteCustomProvider={handleDeleteCustomProvider}
            onSaveProviderCredential={handleSaveProviderCredential}
            onDeleteProviderCredential={handleDeleteProviderCredential}
            onTestProvider={handleTestProvider}
            previewServerStatus={previewServerStatus}
            previewCredentialStorage={previewCredentialStorage}
            previewProviders={previewProviders}
            previewPaidApisEnabled={previewPaidApisEnabled}
            onRefreshPreviewProviders={refreshPreviewProviders}
            onTestPreviewProvider={handleTestPreviewProvider}
            browserSession={browserSession}
            browserPendingApprovalsCount={browserApprovals.length}
            browserHistoryCount={browserHistoryCount}
            browserBusy={browserBusy}
            browserError={browserError}
            onLaunchBrowser={handleLaunchBrowser}
            onCloseBrowser={handleCloseBrowser}
            onStopBrowser={handleBrowserEmergencyStop}
            onResetBrowserStop={handleBrowserResetEmergencyStop}
            onRefreshBrowserStatus={refreshBrowserStatus}
            computerStatus={computerStatus}
            computerBusy={computerBusy}
            computerError={computerError}
            onConnectComputer={handleComputerConnect}
            onDisconnectComputer={handleComputerDisconnect}
            onToggleComputerPermission={handleToggleComputerPermission}
            onEmergencyStopComputer={handleComputerEmergencyStop}
            onResetComputerEmergencyStop={handleComputerResetEmergencyStop}
            onRefreshComputerStatus={refreshComputerStatus}
          />
        )}
      </main>

      <ProjectAssignDialog
        open={projectAssignConv !== null}
        conversation={
          projectAssignConv
            ? conversations.find((c) => c.id === projectAssignConv.id) ?? projectAssignConv
            : null
        }
        projects={projects}
        onAssign={handleAssignConversationProject}
        onCreateAndAssign={handleCreateProjectAndAssign}
        onClose={() => setProjectAssignConv(null)}
      />

      <LockPasscodeDialog
        open={lockDialog.open}
        mode={lockDialog.mode}
        conversationTitle={lockDialog.conversation?.title ?? 'Conversation'}
        minLength={minPasscodeLength}
        error={lockDialog.error}
        busy={lockDialog.busy}
        onSubmit={handleLockDialogSubmit}
        onClose={() =>
          setLockDialog({ open: false, mode: 'unlock_open', conversation: null, error: null, busy: false })
        }
      />

      <ConfirmDialog
        open={deleteConfirmConv !== null}
        title="Delete Conversation?"
        description={
          deleteConfirmConv
            ? `Permanently delete "${deleteConfirmConv.title}" and all of its messages? This action cannot be undone. Unrelated conversations and project files will not be deleted.`
            : ''
        }
        confirmLabel="Delete Permanently"
        destructive
        onCancel={() => setDeleteConfirmConv(null)}
        onConfirm={() => {
          if (deleteConfirmConv) {
            handleDeleteConversation(deleteConfirmConv.id);
          }
          setDeleteConfirmConv(null);
        }}
      />
    </div>
  );
}
