import type {
  AgentPlanResponse,
  AgentStatusResponse,
  AgentTask,
  AgentTaskDetailResponse,
  AgentTaskPriority,
  AgentTimelineResponse,
  ApiErrorDetail,
  BackendActivityEntry,
  BackendBackupRecord,
  BackendConversation,
  BackendFileAttachment,
  BackendMessage,
  BackendProject,
  BackendProviderConfig,
  BrowserApprovalRecord,
  BrowserDownloadEntry,
  BrowserHistoryEntry,
  BrowserSessionInfo,
  BrowserStatusResponse,
  BrowserTabInfo,
  BrowserTaskRecord,
  ChatLockStatusResponse,
  ChatStatusResponse,
  ChatStreamEvent,
  ComputerActionResult,
  ComputerActivityRecord,
  ComputerAppInfo,
  ComputerApprovalRequest,
  ComputerPermissionKey,
  ComputerStatusResponse,
  ComputerTaskRecord,
  ComputerWindowInfo,
  ConversationSummaryRecord,
  CredentialStorageInfo,
  EventsResponse,
  FileIntelCapabilities,
  FileIntelDocument,
  FileIntelSearchResult,
  HealthResponse,
  MediaCapabilities,
  MediaJob,
  MediaOutput,
  MediaProviderInfo,
  MediaStudioStatus,
  MemoryCategory,
  MemoryHistoryEntry,
  MemoryRecord,
  MemoryScope,
  MemorySearchResult,
  MemoryStatusResponse,
  ModelRegistryEntry,
  ModulesResponse,
  PreviewProviderRecord,
  PreviewProvidersResponse,
  PrivateChatStreamEvent,
  ProviderHealthResult,
  RoutingPreviewResponse,
  RoutingStatusResponse,
  SystemInfoResponse,
  VoiceProviderCapability,
  VoiceStatusResponse,
  VoiceTurnResponse,
  WorkflowApproval,
  WorkflowDefinition,
  WorkflowNodeDef,
  WorkflowRun,
  WorkflowStatusResponse,
  WorkflowTemplate,
  WorkflowTrigger,
} from '../types/api';

const DEFAULT_API_BASE_URL = 'http://127.0.0.1:8000';
const REQUEST_TIMEOUT_MS = 6000;

// Held strictly in JS memory (never written to localStorage/sessionStorage).
let inMemorySessionToken: string | null = null;

export function setApiSessionToken(token: string | null | undefined): void {
  inMemorySessionToken = token && token.trim().length > 0 ? token.trim() : null;
}

export function getApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL as string | undefined;
  const trimmed = configured?.trim();
  return (trimmed && trimmed.length > 0 ? trimmed : DEFAULT_API_BASE_URL).replace(/\/+$/, '');
}

export class ApiClientError extends Error {
  public readonly code: string;
  public readonly status: number | null;
  public readonly requestId?: string;
  public readonly detail?: ApiErrorDetail | null;

  constructor(
    message: string,
    code = 'network_error',
    status: number | null = null,
    requestId?: string,
    detail?: ApiErrorDetail | null,
  ) {
    super(message);
    this.name = 'ApiClientError';
    this.code = code;
    this.status = status;
    this.requestId = requestId;
    this.detail = detail;
  }
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  formData?: FormData;
  baseUrl?: string;
  extraHeaders?: Record<string, string>;
}

async function requestJson<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  const baseUrl = (options.baseUrl?.trim() || getApiBaseUrl()).replace(/\/+$/, '');
  const url = `${baseUrl}${path}`;

  const headers: Record<string, string> = {
    Accept: 'application/json',
    ...(options.extraHeaders ?? {}),
  };
  if (inMemorySessionToken) {
    headers['X-SAYRON-Token'] = inMemorySessionToken;
  }
  if (options.body !== undefined && !options.formData) {
    headers['Content-Type'] = 'application/json';
  }

  try {
    const response = await fetch(url, {
      method: options.method ?? 'GET',
      headers,
      body: options.formData ?? (options.body !== undefined ? JSON.stringify(options.body) : undefined),
      signal: controller.signal,
    });

    if (!response.ok) {
      let detail: ApiErrorDetail | null = null;
      try {
        const body = (await response.json()) as { error?: ApiErrorDetail };
        detail = body.error ?? null;
      } catch {
        detail = null;
      }
      throw new ApiClientError(
        detail?.message || `Backend returned HTTP ${response.status}`,
        detail?.code || `http_${response.status}`,
        response.status,
        detail?.request_id,
        detail,
      );
    }

    return (await response.json()) as T;
  } catch (error) {
    if (error instanceof ApiClientError) {
      throw error;
    }
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new ApiClientError(
        `Timed out after ${REQUEST_TIMEOUT_MS / 1000}s connecting to ${baseUrl}.`,
        'timeout',
      );
    }
    throw new ApiClientError(
      `Could not reach local FastAPI backend at ${baseUrl}.`,
      'unreachable',
    );
  } finally {
    window.clearTimeout(timeout);
  }
}

async function streamSse<TEvent = ChatStreamEvent>(
  path: string,
  body: Record<string, unknown>,
  onEvent: (event: TEvent) => void,
  opts?: { baseUrl?: string; signal?: AbortSignal },
): Promise<void> {
  const baseUrl = (opts?.baseUrl?.trim() || getApiBaseUrl()).replace(/\/+$/, '');
  const url = `${baseUrl}${path}`;
  const headers: Record<string, string> = {
    Accept: 'text/event-stream',
    'Content-Type': 'application/json',
  };
  if (inMemorySessionToken) {
    headers['X-SAYRON-Token'] = inMemorySessionToken;
  }

  let response: Response;
  try {
    response = await fetch(url, {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
      signal: opts?.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error;
    }
    throw new ApiClientError(
      `Could not reach local FastAPI backend at ${baseUrl}.`,
      'unreachable',
    );
  }

  if (!response.ok) {
    let detail: ApiErrorDetail | null = null;
    try {
      const parsed = (await response.json()) as { error?: ApiErrorDetail };
      detail = parsed.error ?? null;
    } catch {
      detail = null;
    }
    throw new ApiClientError(
      detail?.message || `Backend returned HTTP ${response.status}`,
      detail?.code || `http_${response.status}`,
      response.status,
      detail?.request_id,
    );
  }

  if (!response.body) {
    throw new ApiClientError('Backend did not return a readable stream.', 'stream_unavailable');
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const flushBlock = (block: string) => {
    const lines = block.split('\n');
    const dataLines: string[] = [];
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (dataLines.length === 0) return;
    const rawJson = dataLines.join('\n');
    try {
      const parsed = JSON.parse(rawJson) as TEvent;
      onEvent(parsed);
    } catch {
      // Ignore malformed chunk framing cleanly.
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let separatorIndex = buffer.indexOf('\n\n');
    while (separatorIndex !== -1) {
      const block = buffer.slice(0, separatorIndex);
      buffer = buffer.slice(separatorIndex + 2);
      flushBlock(block);
      separatorIndex = buffer.indexOf('\n\n');
    }
  }

  if (buffer.trim()) {
    flushBlock(buffer);
  }
}

export const sayronApi = {
  // Stage 1 foundation diagnostics
  getHealth: (baseUrl?: string) => requestJson<HealthResponse>('/api/v1/health', { baseUrl }),
  getSystemInfo: (baseUrl?: string) =>
    requestJson<SystemInfoResponse>('/api/v1/system', { baseUrl }),
  getModules: (baseUrl?: string) => requestJson<ModulesResponse>('/api/v1/modules', { baseUrl }),
  getEvents: (limit = 15, baseUrl?: string) =>
    requestJson<EventsResponse>(`/api/v1/events?limit=${limit}`, { baseUrl }),

  // Stage 3 conversations & messages
  listConversations: (opts?: {
    search?: string;
    workspaceType?: 'standard' | 'focus';
    focusCategory?: 'coding' | 'research' | 'business' | 'writing' | 'general';
    archived?: boolean;
    pinned?: boolean;
    includeMessages?: boolean;
    baseUrl?: string;
  }) => {
    const params = new URLSearchParams();
    if (opts?.search) params.set('search', opts.search);
    if (opts?.workspaceType) params.set('workspace_type', opts.workspaceType);
    if (opts?.focusCategory) params.set('focus_category', opts.focusCategory);
    if (opts?.archived !== undefined) params.set('archived', opts.archived ? 'true' : 'false');
    if (opts?.pinned !== undefined) params.set('pinned', opts.pinned ? 'true' : 'false');
    if (opts?.includeMessages) params.set('include_messages', 'true');
    const qs = params.toString();
    return requestJson<{ count: number; conversations: BackendConversation[] }>(
      `/api/v1/conversations${qs ? `?${qs}` : ''}`,
      { baseUrl: opts?.baseUrl },
    );
  },
  getConversation: (id: string, opts?: { unlockToken?: string; baseUrl?: string }) =>
    requestJson<{ conversation: BackendConversation }>(`/api/v1/conversations/${id}`, {
      baseUrl: opts?.baseUrl,
      extraHeaders: opts?.unlockToken ? { 'X-SAYRON-Unlock-Token': opts.unlockToken } : undefined,
    }),
  createConversation: (
    payload: {
      title: string;
      project_id?: string | null;
      agent_mode_used?: boolean;
      workspace_type?: 'standard' | 'focus';
      focus_category?: 'coding' | 'research' | 'business' | 'writing' | 'general' | null;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ conversation: BackendConversation }>('/api/v1/conversations', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  updateConversation: (
    id: string,
    payload: {
      title?: string;
      project_id?: string | null;
      is_pinned?: boolean;
      is_archived?: boolean;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ conversation: BackendConversation }>(`/api/v1/conversations/${id}`, {
      method: 'PATCH',
      body: payload,
      baseUrl,
    }),
  getChatLockStatus: (baseUrl?: string) =>
    requestJson<ChatLockStatusResponse>('/api/v1/conversations/lock/status', { baseUrl }),
  setupChatLockPasscode: (passcode: string, baseUrl?: string) =>
    requestJson<ChatLockStatusResponse>('/api/v1/conversations/lock/setup', {
      method: 'POST',
      body: { passcode },
      baseUrl,
    }),
  setConversationLock: (
    id: string,
    payload: { locked: boolean; passcode?: string },
    baseUrl?: string,
  ) =>
    requestJson<{ conversation: BackendConversation; passcode_configured: boolean }>(
      `/api/v1/conversations/${id}/lock`,
      {
        method: 'POST',
        body: payload,
        baseUrl,
      },
    ),
  unlockConversation: (id: string, passcode: string, baseUrl?: string) =>
    requestJson<{ conversation: BackendConversation; unlock_token: string }>(
      `/api/v1/conversations/${id}/unlock`,
      {
        method: 'POST',
        body: { passcode },
        baseUrl,
      },
    ),
  relockConversation: (id: string, baseUrl?: string) =>
    requestJson<{ ok: boolean; id: string }>(`/api/v1/conversations/${id}/relock`, {
      method: 'POST',
      baseUrl,
    }),
  deleteConversation: (
    id: string,
    baseUrl?: string,
    opts?: { unlockToken?: string; passcode?: string },
  ) => {
    const extraHeaders: Record<string, string> = {};
    if (opts?.unlockToken) extraHeaders['X-SAYRON-Unlock-Token'] = opts.unlockToken;
    if (opts?.passcode) extraHeaders['X-SAYRON-Lock-Passcode'] = opts.passcode;
    return requestJson<{ ok: boolean }>(`/api/v1/conversations/${id}`, {
      method: 'DELETE',
      baseUrl,
      extraHeaders: Object.keys(extraHeaders).length > 0 ? extraHeaders : undefined,
    });
  },
  clearConversations: (baseUrl?: string) =>
    requestJson<{ ok: boolean; deleted_count: number }>('/api/v1/conversations', {
      method: 'DELETE',
      baseUrl,
    }),
  addMessage: (
    conversationId: string,
    payload: {
      role: 'user' | 'assistant' | 'system';
      content: string;
      agent_mode?: boolean;
      status?: 'sent' | 'pending' | 'unconfigured' | 'error';
      file_ids?: string[];
    },
    baseUrl?: string,
  ) =>
    requestJson<{ message: BackendMessage }>(`/api/v1/conversations/${conversationId}/messages`, {
      method: 'POST',
      body: payload,
      baseUrl,
    }),

  // Stage 3 projects
  listProjects: (baseUrl?: string) =>
    requestJson<{ count: number; projects: BackendProject[] }>('/api/v1/projects', { baseUrl }),
  createProject: (payload: { name: string; description?: string }, baseUrl?: string) =>
    requestJson<{ project: BackendProject }>('/api/v1/projects', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  deleteProject: (id: string, baseUrl?: string) =>
    requestJson<{ ok: boolean }>(`/api/v1/projects/${id}`, { method: 'DELETE', baseUrl }),

  // Stage 3 settings & secret-free providers
  getSettings: (baseUrl?: string) =>
    requestJson<{ settings: Record<string, Record<string, unknown>> }>('/api/v1/settings', {
      baseUrl,
    }),
  updateSettings: (settings: Record<string, Record<string, unknown>>, baseUrl?: string) =>
    requestJson<{ settings: Record<string, Record<string, unknown>> }>('/api/v1/settings', {
      method: 'PUT',
      body: { settings },
      baseUrl,
    }),
  listProviders: (baseUrl?: string) =>
    requestJson<{
      count: number;
      providers: BackendProviderConfig[];
      credential_storage?: CredentialStorageInfo;
    }>('/api/v1/providers', {
      baseUrl,
    }),
  createCustomProvider: (
    payload: {
      name: string;
      base_url: string;
      default_model: string;
      models?: string[];
      tier?: 'free-local' | 'free-tier' | 'optional-paid';
      timeout_seconds?: number;
      note?: string;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ provider: BackendProviderConfig }>('/api/v1/providers', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  updateProvider: (
    providerId: string,
    payload: {
      name?: string;
      enabled?: boolean;
      base_url?: string;
      default_model?: string;
      models?: string[];
      timeout_seconds?: number;
      note?: string;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ provider: BackendProviderConfig }>(`/api/v1/providers/${providerId}`, {
      method: 'PATCH',
      body: payload,
      baseUrl,
    }),
  deleteCustomProvider: (providerId: string, baseUrl?: string) =>
    requestJson<{ ok: boolean; deleted_id: string }>(`/api/v1/providers/${providerId}`, {
      method: 'DELETE',
      baseUrl,
    }),
  setProviderCredential: (providerId: string, apiKey: string, baseUrl?: string) =>
    requestJson<{ ok: boolean; provider: BackendProviderConfig; masked_key: string }>(
      `/api/v1/providers/${providerId}/credential`,
      {
        method: 'PUT',
        body: { api_key: apiKey },
        baseUrl,
      },
    ),
  deleteProviderCredential: (providerId: string, baseUrl?: string) =>
    requestJson<{ ok: boolean; removed: boolean; provider: BackendProviderConfig }>(
      `/api/v1/providers/${providerId}/credential`,
      {
        method: 'DELETE',
        baseUrl,
      },
    ),
  testProvider: (providerId: string, baseUrl?: string) =>
    requestJson<{ result: ProviderHealthResult; provider: BackendProviderConfig }>(
      `/api/v1/providers/${providerId}/test`,
      {
        method: 'POST',
        baseUrl,
      },
    ),
  listModels: (baseUrl?: string) =>
    requestJson<{ count: number; models: ModelRegistryEntry[] }>('/api/v1/models', { baseUrl }),
  getCredentialStorageStatus: (baseUrl?: string) =>
    requestJson<{ storage: CredentialStorageInfo }>('/api/v1/credentials/status', { baseUrl }),

  // Stage 3 managed files
  listFiles: (kind?: 'image' | 'video' | 'audio' | 'document', baseUrl?: string) => {
    const qs = kind ? `?kind=${kind}` : '';
    return requestJson<{ count: number; files: BackendFileAttachment[] }>(`/api/v1/files${qs}`, {
      baseUrl,
    });
  },
  uploadFile: (
    file: File,
    opts?: { conversationId?: string; messageId?: string; baseUrl?: string },
  ) => {
    const formData = new FormData();
    formData.append('file', file);
    if (opts?.conversationId) formData.append('conversation_id', opts.conversationId);
    if (opts?.messageId) formData.append('message_id', opts.messageId);
    return requestJson<{ file: BackendFileAttachment }>('/api/v1/files', {
      method: 'POST',
      formData,
      baseUrl: opts?.baseUrl,
    });
  },
  deleteFile: (fileId: string, baseUrl?: string) =>
    requestJson<{ ok: boolean }>(`/api/v1/files/${fileId}`, { method: 'DELETE', baseUrl }),

  // Stage 3 activity logs & backups
  listActivity: (limit = 50, baseUrl?: string) =>
    requestJson<{ count: number; activity: BackendActivityEntry[] }>(
      `/api/v1/activity?limit=${limit}`,
      { baseUrl },
    ),
  listBackups: (baseUrl?: string) =>
    requestJson<{ count: number; backups: BackendBackupRecord[] }>('/api/v1/backups', { baseUrl }),
  createBackup: (baseUrl?: string) =>
    requestJson<{ backup: BackendBackupRecord }>('/api/v1/backups', {
      method: 'POST',
      baseUrl,
    }),
  restoreBackup: (filename: string, baseUrl?: string) =>
    requestJson<{ ok: boolean; restored_from: string; safety_backup: string | null }>(
      `/api/v1/backups/${encodeURIComponent(filename)}/restore`,
      { method: 'POST', baseUrl },
    ),

  // Stage 4 Core AI Brain chat & streaming
  getChatStatus: (probeLocal = false, baseUrl?: string) =>
    requestJson<ChatStatusResponse>(`/api/v1/chat/status?probe_local=${probeLocal ? 'true' : 'false'}`, {
      baseUrl,
    }),
  // Stage 6 Intelligent Model Router status & dry-run preview
  getRoutingStatus: (baseUrl?: string) =>
    requestJson<RoutingStatusResponse>('/api/v1/routing/status', { baseUrl }),
  previewRouting: (
    payload: {
      content: string;
      agent_mode?: boolean;
      attachment_kinds?: string[];
      attachment_names?: string[];
      focus_category?: 'coding' | 'research' | 'business' | 'writing' | 'general' | null;
      preferred_provider_id?: string | null;
      allow_paid_once?: boolean;
      probe_local?: boolean;
    },
    baseUrl?: string,
  ) =>
    requestJson<RoutingPreviewResponse>('/api/v1/routing/preview', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  streamChat: (
    payload: {
      conversation_id?: string | null;
      content: string;
      agent_mode?: boolean;
      file_ids?: string[];
      project_id?: string | null;
      workspace_type?: 'standard' | 'focus';
      focus_category?: 'coding' | 'research' | 'business' | 'writing' | 'general' | null;
      preferred_provider_id?: string | null;
      allow_paid_once?: boolean;
    },
    onEvent: (event: ChatStreamEvent) => void,
    opts?: { baseUrl?: string; signal?: AbortSignal },
  ) => streamSse<ChatStreamEvent>('/api/v1/chat/stream', payload, onEvent, opts),
  streamPrivateChat: (
    payload: {
      messages: Array<{ role: 'user' | 'assistant'; content: string }>;
      content: string;
      agent_mode?: boolean;
      preferred_provider_id?: string | null;
      allow_paid_once?: boolean;
    },
    onEvent: (event: PrivateChatStreamEvent) => void,
    opts?: { baseUrl?: string; signal?: AbortSignal },
  ) => streamSse<PrivateChatStreamEvent>('/api/v1/chat/private/stream', payload, onEvent, opts),
  retryChat: (
    conversationId: string,
    onEvent: (event: ChatStreamEvent) => void,
    opts?: { baseUrl?: string; signal?: AbortSignal },
  ) => streamSse<ChatStreamEvent>('/api/v1/chat/retry', { conversation_id: conversationId }, onEvent, opts),

  // Stage 8 Computer Operator Engine
  getComputerStatus: (baseUrl?: string) =>
    requestJson<ComputerStatusResponse>('/api/v1/computer/status', { baseUrl }),
  connectComputer: (baseUrl?: string) =>
    requestJson<ComputerStatusResponse>('/api/v1/computer/connect', { method: 'POST', baseUrl }),
  disconnectComputer: (baseUrl?: string) =>
    requestJson<ComputerStatusResponse>('/api/v1/computer/disconnect', { method: 'POST', baseUrl }),
  startComputerControl: (baseUrl?: string) =>
    requestJson<ComputerStatusResponse>('/api/v1/computer/start', { method: 'POST', baseUrl }),
  stopComputerControl: (baseUrl?: string) =>
    requestJson<ComputerStatusResponse>('/api/v1/computer/stop', { method: 'POST', baseUrl }),
  emergencyStopComputer: (baseUrl?: string) =>
    requestJson<ComputerStatusResponse>('/api/v1/computer/emergency-stop', { method: 'POST', baseUrl }),
  resetEmergencyStopComputer: (baseUrl?: string) =>
    requestJson<ComputerStatusResponse>('/api/v1/computer/emergency-stop/reset', {
      method: 'POST',
      baseUrl,
    }),
  updateComputerPermissions: (
    permissions: Partial<Record<ComputerPermissionKey, boolean>>,
    opts?: { privacySession?: boolean; baseUrl?: string },
  ) =>
    requestJson<{ permissions: Record<ComputerPermissionKey, boolean> }>(
      '/api/v1/computer/permissions',
      {
        method: 'PUT',
        body: { permissions, privacy_session: Boolean(opts?.privacySession) },
        baseUrl: opts?.baseUrl,
      },
    ),
  setComputerAllowedRoots: (
    roots: string[],
    opts?: { privacySession?: boolean; baseUrl?: string },
  ) =>
    requestJson<{ allowed_roots: string[] }>('/api/v1/computer/allowed-roots', {
      method: 'PUT',
      body: { roots, privacy_session: Boolean(opts?.privacySession) },
      baseUrl: opts?.baseUrl,
    }),
  listComputerApps: (baseUrl?: string) =>
    requestJson<{ apps: ComputerAppInfo[]; count: number }>('/api/v1/computer/apps', { baseUrl }),
  listComputerWindows: (baseUrl?: string) =>
    requestJson<{ windows: ComputerWindowInfo[]; count: number }>('/api/v1/computer/windows', {
      baseUrl,
    }),
  executeComputerAction: (
    payload: {
      action_type: string;
      params?: Record<string, unknown>;
      description?: string;
      confirmed?: boolean;
      approval_id?: string | null;
      expected_window_title?: string;
      privacy_session?: boolean;
      allow_paid_once?: boolean;
      verify_after?: boolean;
    },
    baseUrl?: string,
  ) =>
    requestJson<ComputerActionResult>('/api/v1/computer/action', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  runComputerTask: (
    payload: {
      instruction: string;
      use_ai_planner?: boolean;
      privacy_session?: boolean;
      allow_paid_once?: boolean;
      confirmed_approval_id?: string | null;
    },
    baseUrl?: string,
  ) =>
    requestJson<ComputerTaskRecord>('/api/v1/computer/tasks', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  cancelComputerTask: (taskId: string, opts?: { privacySession?: boolean; baseUrl?: string }) =>
    requestJson<ComputerTaskRecord>(`/api/v1/computer/tasks/${encodeURIComponent(taskId)}/cancel`, {
      method: 'POST',
      body: { privacy_session: Boolean(opts?.privacySession) },
      baseUrl: opts?.baseUrl,
    }),
  resolveComputerApproval: (
    approvalId: string,
    approved: boolean,
    opts?: { privacySession?: boolean; baseUrl?: string },
  ) =>
    requestJson<ComputerApprovalRequest>(
      `/api/v1/computer/approvals/${encodeURIComponent(approvalId)}`,
      {
        method: 'POST',
        body: { approved, privacy_session: Boolean(opts?.privacySession) },
        baseUrl: opts?.baseUrl,
      },
    ),
  getComputerActivity: (limit = 50, baseUrl?: string) =>
    requestJson<{ activity: ComputerActivityRecord[]; count: number }>(
      `/api/v1/computer/activity?limit=${limit}`,
      { baseUrl },
    ),

  // Stage 15 Advanced Voice Assistant
  getVoiceStatus: (baseUrl?: string) =>
    requestJson<VoiceStatusResponse>('/api/v1/voice/status', { baseUrl }),
  getVoiceProviders: (baseUrl?: string) =>
    requestJson<{ count: number; providers: VoiceProviderCapability[] }>('/api/v1/voice/providers', {
      baseUrl,
    }),
  sendVoiceTurn: (
    payload: {
      transcript: string;
      language?: string;
      conversation_id?: string | null;
      history?: Array<{ role: 'user' | 'assistant'; content: string }>;
      deliberate_activation?: boolean;
      computer_commands_enabled?: boolean;
      privacy_session?: boolean;
      preferred_provider_id?: string | null;
      allow_paid_once?: boolean;
      agent_mode?: boolean;
    },
    baseUrl?: string,
  ) =>
    requestJson<VoiceTurnResponse>('/api/v1/voice/turn', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  interruptVoice: (opts?: { privacySession?: boolean; baseUrl?: string }) =>
    requestJson<VoiceStatusResponse>('/api/v1/voice/interrupt', {
      method: 'POST',
      body: { privacy_session: Boolean(opts?.privacySession) },
      baseUrl: opts?.baseUrl,
    }),
  setVoicePlaybackState: (
    state: 'idle' | 'listening' | 'processing' | 'speaking' | 'paused' | 'stopped',
    opts?: { utteranceId?: string; baseUrl?: string },
  ) =>
    requestJson<VoiceStatusResponse>('/api/v1/voice/state', {
      method: 'POST',
      body: { state, utterance_id: opts?.utteranceId },
      baseUrl: opts?.baseUrl,
    }),

  // Stage 7 Advanced Memory & Context Management
  getMemoryStatus: (baseUrl?: string) =>
    requestJson<MemoryStatusResponse>('/api/v1/memory/status', { baseUrl }),
  listMemories: (
    params?: { scope?: string; projectId?: string; focusCategory?: string; status?: string; limit?: number },
    baseUrl?: string,
  ) => {
    const qs = new URLSearchParams();
    if (params?.scope) qs.set('scope', params.scope);
    if (params?.projectId) qs.set('project_id', params.projectId);
    if (params?.focusCategory) qs.set('focus_category', params.focusCategory);
    if (params?.status) qs.set('status', params.status);
    if (params?.limit) qs.set('limit', String(params.limit));
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return requestJson<{ count: number; memories: MemoryRecord[] }>(`/api/v1/memory/memories${suffix}`, {
      baseUrl,
    });
  },
  createMemory: (
    payload: {
      content: string;
      scope?: MemoryScope;
      category?: MemoryCategory;
      memory_key?: string;
      project_id?: string | null;
      focus_category?: string | null;
      is_pinned?: boolean;
      confirm_replace?: boolean;
      replace_conflicting_id?: string | null;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ memory: MemoryRecord }>('/api/v1/memory/memories', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  updateMemory: (
    memoryId: string,
    payload: {
      content?: string;
      memory_key?: string;
      category?: MemoryCategory;
      status?: string;
      is_pinned?: boolean;
      change_reason?: string;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ memory: MemoryRecord }>(`/api/v1/memory/memories/${encodeURIComponent(memoryId)}`, {
      method: 'PATCH',
      body: payload,
      baseUrl,
    }),
  approveMemorySuggestion: (memoryId: string, confirmReplace = false, baseUrl?: string) =>
    requestJson<{ memory: MemoryRecord }>(
      `/api/v1/memory/memories/${encodeURIComponent(memoryId)}/approve`,
      { method: 'POST', body: { confirm_replace: confirmReplace }, baseUrl },
    ),
  getMemoryHistory: (memoryId: string, baseUrl?: string) =>
    requestJson<{ memory_id: string; count: number; history: MemoryHistoryEntry[] }>(
      `/api/v1/memory/memories/${encodeURIComponent(memoryId)}/history`,
      { baseUrl },
    ),
  deleteMemory: (memoryId: string, baseUrl?: string) =>
    requestJson<{ deleted: boolean; id: string }>(
      `/api/v1/memory/memories/${encodeURIComponent(memoryId)}`,
      { method: 'DELETE', baseUrl },
    ),
  clearMemories: (projectId?: string, baseUrl?: string) => {
    const suffix = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
    return requestJson<{ deleted_count: number; project_id: string | null }>(
      `/api/v1/memory/memories${suffix}`,
      { method: 'DELETE', baseUrl },
    );
  },
  searchMemories: (
    payload: {
      query: string;
      project_id?: string | null;
      focus_category?: string | null;
      include_global?: boolean;
      semantic_enabled?: boolean;
      limit?: number;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ query: string; count: number; results: MemorySearchResult[] }>(
      '/api/v1/memory/search',
      { method: 'POST', body: payload, baseUrl },
    ),
  listMemorySummaries: (projectId?: string, baseUrl?: string) => {
    const suffix = projectId ? `?project_id=${encodeURIComponent(projectId)}` : '';
    return requestJson<{ count: number; summaries: ConversationSummaryRecord[] }>(
      `/api/v1/memory/summaries${suffix}`,
      { baseUrl },
    );
  },

  // Stage 9 Autonomous Agent Mode API (authenticated via X-SAYRON-Token)
  getAgentStatus: (baseUrl?: string) =>
    requestJson<AgentStatusResponse>('/api/v1/agent/status', { baseUrl }),
  listAgentTasks: (
    params?: { project_id?: string; focus_category?: string; status?: string; limit?: number },
    baseUrl?: string,
  ) => {
    const qs = new URLSearchParams();
    if (params?.project_id) qs.set('project_id', params.project_id);
    if (params?.focus_category) qs.set('focus_category', params.focus_category);
    if (params?.status) qs.set('status', params.status);
    if (params?.limit) qs.set('limit', String(params.limit));
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return requestJson<{ tasks: AgentTask[]; count: number }>(`/api/v1/agent/tasks${suffix}`, { baseUrl });
  },
  createAgentTask: (
    payload: {
      goal: string;
      priority?: AgentTaskPriority;
      project_id?: string | null;
      focus_category?: string | null;
      fresh_start?: boolean;
      privacy_session?: boolean;
      allow_parallel?: boolean;
      allow_replan?: boolean;
      notify_voice?: boolean;
      allow_paid_once?: boolean;
    },
    baseUrl?: string,
  ) => requestJson<{ task: AgentTask }>('/api/v1/agent/tasks', { method: 'POST', body: payload, baseUrl }),
  getAgentTask: (taskId: string, baseUrl?: string) =>
    requestJson<AgentTaskDetailResponse>(`/api/v1/agent/tasks/${encodeURIComponent(taskId)}`, { baseUrl }),
  generateAgentPlan: (
    taskId: string,
    payload?: { use_ai_planner?: boolean; custom_steps?: Array<Record<string, unknown>> },
    baseUrl?: string,
  ) =>
    requestJson<AgentPlanResponse>(`/api/v1/agent/tasks/${encodeURIComponent(taskId)}/plan`, {
      method: 'POST',
      body: payload ?? {},
      baseUrl,
    }),
  previewAgentPlan: (taskId: string, baseUrl?: string) =>
    requestJson<AgentPlanResponse>(`/api/v1/agent/tasks/${encodeURIComponent(taskId)}/plan`, { baseUrl }),
  editAgentPlan: (
    taskId: string,
    payload: { steps: Array<Record<string, unknown>>; summary_note?: string },
    baseUrl?: string,
  ) =>
    requestJson<AgentPlanResponse>(`/api/v1/agent/tasks/${encodeURIComponent(taskId)}/plan`, {
      method: 'PUT',
      body: payload,
      baseUrl,
    }),
  approveAgentPlan: (taskId: string, note = '', baseUrl?: string) =>
    requestJson<AgentTaskDetailResponse>(
      `/api/v1/agent/tasks/${encodeURIComponent(taskId)}/plan/approve`,
      { method: 'POST', body: { note }, baseUrl },
    ),
  rejectAgentPlan: (taskId: string, note = '', baseUrl?: string) =>
    requestJson<AgentTaskDetailResponse>(
      `/api/v1/agent/tasks/${encodeURIComponent(taskId)}/plan/reject`,
      { method: 'POST', body: { note }, baseUrl },
    ),
  replanAgentTask: (
    taskId: string,
    payload?: { reason?: string; failed_step_id?: string },
    baseUrl?: string,
  ) =>
    requestJson<AgentTaskDetailResponse>(
      `/api/v1/agent/tasks/${encodeURIComponent(taskId)}/replan`,
      { method: 'POST', body: payload ?? {}, baseUrl },
    ),
  startAgentTask: (taskId: string, baseUrl?: string) =>
    requestJson<AgentTaskDetailResponse>(
      `/api/v1/agent/tasks/${encodeURIComponent(taskId)}/start`,
      { method: 'POST', baseUrl },
    ),
  pauseAgentTask: (taskId: string, baseUrl?: string) =>
    requestJson<AgentTaskDetailResponse>(
      `/api/v1/agent/tasks/${encodeURIComponent(taskId)}/pause`,
      { method: 'POST', baseUrl },
    ),
  resumeAgentTask: (taskId: string, baseUrl?: string) =>
    requestJson<AgentTaskDetailResponse>(
      `/api/v1/agent/tasks/${encodeURIComponent(taskId)}/resume`,
      { method: 'POST', baseUrl },
    ),
  cancelAgentTask: (taskId: string, baseUrl?: string) =>
    requestJson<AgentTaskDetailResponse>(
      `/api/v1/agent/tasks/${encodeURIComponent(taskId)}/cancel`,
      { method: 'POST', baseUrl },
    ),
  resolveAgentApproval: (
    taskId: string,
    approvalId: string,
    approved: boolean,
    note = '',
    baseUrl?: string,
  ) =>
    requestJson<AgentTaskDetailResponse>(
      `/api/v1/agent/tasks/${encodeURIComponent(taskId)}/approvals/${encodeURIComponent(approvalId)}`,
      { method: 'POST', body: { approved, note }, baseUrl },
    ),
  getAgentTimeline: (taskId: string, baseUrl?: string) =>
    requestJson<AgentTimelineResponse>(
      `/api/v1/agent/tasks/${encodeURIComponent(taskId)}/timeline`,
      { baseUrl },
    ),
  agentEmergencyStop: (baseUrl?: string) =>
    requestJson<AgentStatusResponse>('/api/v1/agent/emergency-stop', { method: 'POST', baseUrl }),
  agentResetEmergencyStop: (baseUrl?: string) =>
    requestJson<AgentStatusResponse>('/api/v1/agent/emergency-stop/reset', { method: 'POST', baseUrl }),

  // Stage 10 Browser Automation Engine API (authenticated via X-SAYRON-Token)
  getBrowserStatus: (baseUrl?: string) =>
    requestJson<BrowserStatusResponse>('/api/v1/browser/status', { baseUrl }),
  launchBrowser: (payload?: { headless?: boolean; user_data_dir?: string | null }, baseUrl?: string) =>
    requestJson<{ ok: boolean; session: BrowserSessionInfo }>('/api/v1/browser/launch', {
      method: 'POST',
      body: payload ?? { headless: true },
      baseUrl,
    }),
  closeBrowser: (baseUrl?: string) =>
    requestJson<{ ok: boolean; closed: boolean }>('/api/v1/browser/close', {
      method: 'POST',
      baseUrl,
    }),
  navigateBrowser: (
    payload: { url: string; timeout_ms?: number; privacy_session?: boolean },
    baseUrl?: string,
  ) =>
    requestJson<{ ok: boolean; tab: BrowserTabInfo }>('/api/v1/browser/navigate', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  runBrowserTask: (
    payload: {
      instruction: string;
      url?: string | null;
      privacy_session?: boolean;
      project_id?: string | null;
      focus_category?: string | null;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ ok: boolean; task: BrowserTaskRecord }>('/api/v1/browser/tasks', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  listBrowserTasks: (opts?: { limit?: number; privacySession?: boolean }, baseUrl?: string) => {
    const qs = new URLSearchParams();
    if (opts?.limit) qs.set('limit', String(opts.limit));
    if (opts?.privacySession) qs.set('privacy_session', 'true');
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return requestJson<{ ok: boolean; tasks: BrowserTaskRecord[]; count: number }>(
      `/api/v1/browser/tasks${suffix}`,
      { baseUrl },
    );
  },
  resolveBrowserApproval: (
    approvalId: string,
    approved: boolean,
    decisionNote = '',
    baseUrl?: string,
  ) =>
    requestJson<{ ok: boolean; approval: BrowserApprovalRecord }>(
      `/api/v1/browser/approvals/${encodeURIComponent(approvalId)}`,
      { method: 'POST', body: { approved, decision_note: decisionNote }, baseUrl },
    ),
  stopBrowser: (baseUrl?: string) =>
    requestJson<{ ok: boolean; emergency_stopped: boolean }>('/api/v1/browser/stop', {
      method: 'POST',
      baseUrl,
    }),
  resetBrowserStop: (baseUrl?: string) =>
    requestJson<{ ok: boolean; emergency_stopped: boolean }>('/api/v1/browser/stop/reset', {
      method: 'POST',
      baseUrl,
    }),
  listBrowserHistory: (opts?: { limit?: number; privacySession?: boolean }, baseUrl?: string) => {
    const qs = new URLSearchParams();
    if (opts?.limit) qs.set('limit', String(opts.limit));
    if (opts?.privacySession) qs.set('privacy_session', 'true');
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return requestJson<{ ok: boolean; history: BrowserHistoryEntry[]; count: number }>(
      `/api/v1/browser/history${suffix}`,
      { baseUrl },
    );
  },
  listBrowserDownloads: (opts?: { limit?: number; privacySession?: boolean }, baseUrl?: string) => {
    const qs = new URLSearchParams();
    if (opts?.limit) qs.set('limit', String(opts.limit));
    if (opts?.privacySession) qs.set('privacy_session', 'true');
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return requestJson<{ ok: boolean; downloads: BrowserDownloadEntry[]; count: number }>(
      `/api/v1/browser/downloads${suffix}`,
      { baseUrl },
    );
  },

  // Stage 11 File & Document Intelligence API
  getFileIntelligenceCapabilities: (baseUrl?: string) =>
    requestJson<FileIntelCapabilities>('/api/v1/files/capabilities', { baseUrl }),
  inspectManagedFile: (fileId: string, opts?: { privacySession?: boolean; baseUrl?: string }) =>
    requestJson<{ document: FileIntelDocument }>(
      `/api/v1/files/${encodeURIComponent(fileId)}/inspect${opts?.privacySession ? '?privacy_session=true' : ''}`,
      { baseUrl: opts?.baseUrl },
    ),
  summarizeManagedFile: (
    fileId: string,
    payload?: { question?: string; privacy_session?: boolean },
    baseUrl?: string,
  ) =>
    requestJson<{
      file_id: string;
      filename: string;
      status: string;
      summary?: string;
      answer?: string;
      sources: Array<{ source_ref: string; excerpt?: string }>;
      warnings: string[];
    }>(`/api/v1/files/${encodeURIComponent(fileId)}/summarize`, {
      method: 'POST',
      body: payload ?? {},
      baseUrl,
    }),
  searchDocuments: (
    payload: { query: string; file_ids?: string[]; privacy_session?: boolean; limit?: number },
    baseUrl?: string,
  ) =>
    requestJson<{ count: number; results: FileIntelSearchResult[] }>('/api/v1/files/search', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  compareDocuments: (fileIdA: string, fileIdB: string, baseUrl?: string) =>
    requestJson<{
      similarity_ratio: number;
      added_lines: number;
      removed_lines: number;
      diff_lines: string[];
      truncated: boolean;
    }>('/api/v1/files/compare', {
      method: 'POST',
      body: { file_id_a: fileIdA, file_id_b: fileIdB },
      baseUrl,
    }),

  // Stage 12 Advanced Media Studio API
  getMediaStatus: (baseUrl?: string) =>
    requestJson<MediaStudioStatus>('/api/v1/media/status', { baseUrl }),
  getMediaCapabilities: (baseUrl?: string) =>
    requestJson<MediaCapabilities>('/api/v1/media/capabilities', { baseUrl }),
  listMediaProviders: (baseUrl?: string) =>
    requestJson<{ count: number; providers: MediaProviderInfo[] }>('/api/v1/media/providers', { baseUrl }),
  listMediaJobs: (baseUrl?: string) =>
    requestJson<{ count: number; jobs: MediaJob[] }>('/api/v1/media/jobs', { baseUrl }),
  cancelMediaJob: (jobId: string, baseUrl?: string) =>
    requestJson<{ job: MediaJob }>(`/api/v1/media/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: 'POST',
      baseUrl,
    }),
  listMediaOutputs: (baseUrl?: string) =>
    requestJson<{ count: number; outputs: MediaOutput[] }>('/api/v1/media/outputs', { baseUrl }),
  deleteMediaOutput: (outputId: string, baseUrl?: string) =>
    requestJson<{ ok: boolean }>(`/api/v1/media/outputs/${encodeURIComponent(outputId)}`, {
      method: 'DELETE',
      baseUrl,
    }),

  // Stage 13 Advanced Workflow Automation Engine API
  getWorkflowStatus: (baseUrl?: string) =>
    requestJson<{ ok: boolean; status: WorkflowStatusResponse }>('/api/v1/workflows/status', { baseUrl }),
  listWorkflowNodes: (baseUrl?: string) =>
    requestJson<{ ok: boolean; nodes: WorkflowNodeDef[]; count: number }>('/api/v1/workflows/nodes', { baseUrl }),
  listWorkflowTemplates: (baseUrl?: string) =>
    requestJson<{ ok: boolean; templates: WorkflowTemplate[]; count: number }>('/api/v1/workflows/templates', { baseUrl }),
  listWorkflows: (
    params?: { project_id?: string; focus_category?: string; privacy_session?: boolean },
    baseUrl?: string,
  ) => {
    const qs = new URLSearchParams();
    if (params?.project_id) qs.set('project_id', params.project_id);
    if (params?.focus_category) qs.set('focus_category', params.focus_category);
    if (params?.privacy_session) qs.set('privacy_session', 'true');
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return requestJson<{ ok: boolean; workflows: WorkflowDefinition[]; count: number }>(
      `/api/v1/workflows${suffix}`,
      { baseUrl },
    );
  },
  createWorkflow: (
    payload: {
      name: string;
      description?: string;
      steps: Array<Record<string, unknown>>;
      variables?: Record<string, unknown>;
      status?: string;
      max_parallel?: number;
      project_id?: string | null;
      focus_category?: string | null;
      fresh_start?: boolean;
      privacy_session?: boolean;
      source?: string;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ ok: boolean; workflow: WorkflowDefinition }>('/api/v1/workflows', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  createWorkflowFromPrompt: (
    payload: {
      prompt: string;
      name?: string;
      project_id?: string | null;
      focus_category?: string | null;
      fresh_start?: boolean;
      privacy_session?: boolean;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ ok: boolean; workflow: WorkflowDefinition }>('/api/v1/workflows/from-prompt', {
      method: 'POST',
      body: payload,
      baseUrl,
    }),
  updateWorkflow: (
    wfId: string,
    payload: {
      name?: string;
      description?: string;
      status?: string;
      steps?: Array<Record<string, unknown>>;
      variables?: Record<string, unknown>;
      privacy_session?: boolean;
    },
    baseUrl?: string,
  ) =>
    requestJson<{ ok: boolean; workflow: WorkflowDefinition }>(
      `/api/v1/workflows/${encodeURIComponent(wfId)}`,
      { method: 'PATCH', body: payload, baseUrl },
    ),
  deleteWorkflow: (wfId: string, privacySession = false, baseUrl?: string) =>
    requestJson<{ ok: boolean; deleted: boolean }>(
      `/api/v1/workflows/${encodeURIComponent(wfId)}?privacy_session=${privacySession ? 'true' : 'false'}`,
      { method: 'DELETE', baseUrl },
    ),
  duplicateWorkflow: (wfId: string, privacySession = false, baseUrl?: string) =>
    requestJson<{ ok: boolean; workflow: WorkflowDefinition }>(
      `/api/v1/workflows/${encodeURIComponent(wfId)}/duplicate`,
      { method: 'POST', body: { privacy_session: privacySession }, baseUrl },
    ),
  runWorkflow: (
    wfId: string,
    payload?: { trigger_type?: string; variables?: Record<string, unknown>; privacy_session?: boolean },
    baseUrl?: string,
  ) =>
    requestJson<{ ok: boolean; run: WorkflowRun }>(
      `/api/v1/workflows/${encodeURIComponent(wfId)}/run`,
      { method: 'POST', body: payload ?? {}, baseUrl },
    ),
  listWorkflowRuns: (wfId?: string, privacySession = false, baseUrl?: string) => {
    const path = wfId
      ? `/api/v1/workflows/${encodeURIComponent(wfId)}/runs?privacy_session=${privacySession ? 'true' : 'false'}`
      : `/api/v1/workflows/runs?privacy_session=${privacySession ? 'true' : 'false'}`;
    return requestJson<{ ok: boolean; runs: WorkflowRun[]; count: number }>(path, { baseUrl });
  },
  listWorkflowApprovals: (pendingOnly = false, privacySession = false, baseUrl?: string) =>
    requestJson<{ ok: boolean; approvals: WorkflowApproval[]; count: number }>(
      `/api/v1/workflows/approvals?pending_only=${pendingOnly ? 'true' : 'false'}&privacy_session=${privacySession ? 'true' : 'false'}`,
      { baseUrl },
    ),
  resolveWorkflowApproval: (
    approvalId: string,
    approved: boolean,
    decisionNote = '',
    privacySession = false,
    baseUrl?: string,
  ) =>
    requestJson<{ ok: boolean; approval: WorkflowApproval }>(
      `/api/v1/workflows/approvals/${encodeURIComponent(approvalId)}`,
      {
        method: 'POST',
        body: { approved, decision_note: decisionNote, privacy_session: privacySession },
        baseUrl,
      },
    ),
  listWorkflowTriggers: (wfId: string, privacySession = false, baseUrl?: string) =>
    requestJson<{ ok: boolean; triggers: WorkflowTrigger[]; count: number }>(
      `/api/v1/workflows/${encodeURIComponent(wfId)}/triggers?privacy_session=${privacySession ? 'true' : 'false'}`,
      { baseUrl },
    ),
  emergencyStopWorkflows: (baseUrl?: string) =>
    requestJson<{ ok: boolean; emergency_stopped: boolean; invalidated_approvals: number }>(
      '/api/v1/workflows/emergency-stop',
      { method: 'POST', baseUrl },
    ),
  resetWorkflowEmergencyStop: (baseUrl?: string) =>
    requestJson<{ ok: boolean; emergency_stopped: boolean }>(
      '/api/v1/workflows/emergency-stop/reset',
      { method: 'POST', baseUrl },
    ),
};

export interface PreviewGeminiStatus {
  configured: boolean;
  model: string;
  source: 'server_env' | 'none';
}

export type PreviewGeminiStreamEvent =
  | { type: 'delta'; text: string }
  | { type: 'done'; content: string; model: string }
  | { type: 'error'; code: string; message: string; partial_text?: string };

async function streamSameOriginSse<TEvent>(
  path: string,
  body: Record<string, unknown>,
  onEvent: (event: TEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: {
        Accept: 'text/event-stream',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body),
      signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error;
    }
    throw new ApiClientError('Could not reach the SAYRON preview server.', 'unreachable');
  }

  if (!response.ok) {
    let detail: ApiErrorDetail | null = null;
    try {
      const parsed = (await response.json()) as { error?: ApiErrorDetail };
      detail = parsed.error ?? null;
    } catch {
      detail = null;
    }
    throw new ApiClientError(
      detail?.message || `Server returned HTTP ${response.status}`,
      detail?.code || `http_${response.status}`,
      response.status,
    );
  }

  if (!response.body) {
    throw new ApiClientError('Server did not return a readable stream.', 'stream_unavailable');
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const flushBlock = (block: string) => {
    const lines = block.split('\n');
    const dataLines: string[] = [];
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (line.startsWith('data:')) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (dataLines.length === 0) return;
    try {
      onEvent(JSON.parse(dataLines.join('\n')) as TEvent);
    } catch {
      // Ignore malformed chunk framing cleanly.
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep = buffer.indexOf('\n\n');
    while (sep !== -1) {
      const block = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      flushBlock(block);
      sep = buffer.indexOf('\n\n');
    }
  }
  if (buffer.trim()) {
    flushBlock(buffer);
  }
}

export const previewGeminiApi = {
  getStatus: async (): Promise<PreviewGeminiStatus> => {
    const res = await fetch('/api/gemini/status', {
      headers: { Accept: 'application/json' },
      cache: 'no-store',
    });
    if (!res.ok) {
      throw new ApiClientError(`Server returned HTTP ${res.status}`, `http_${res.status}`, res.status);
    }
    return (await res.json()) as PreviewGeminiStatus;
  },
  streamChat: (
    payload: {
      messages: Array<{ role: 'user' | 'assistant'; content: string }>;
      content: string;
      agent_mode?: boolean;
      focus_category?: string | null;
      privacy_session?: boolean;
    },
    onEvent: (event: PreviewGeminiStreamEvent) => void,
    signal?: AbortSignal,
  ) => streamSameOriginSse<PreviewGeminiStreamEvent>('/api/gemini/stream', payload, onEvent, signal),
};

export const previewProvidersApi = {
  listProviders: async (): Promise<PreviewProvidersResponse> => {
    const res = await fetch('/api/preview/providers', {
      headers: { Accept: 'application/json' },
      cache: 'no-store',
    });
    if (!res.ok) {
      throw new ApiClientError(`Preview server returned HTTP ${res.status}`, `http_${res.status}`, res.status);
    }
    return (await res.json()) as PreviewProvidersResponse;
  },
  testProvider: async (
    providerId: string,
  ): Promise<{ result: ProviderHealthResult; provider: PreviewProviderRecord }> => {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 12_000);
    try {
      const res = await fetch(`/api/preview/providers/${encodeURIComponent(providerId)}/test`, {
        method: 'POST',
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        signal: controller.signal,
      });
      if (!res.ok) {
        let detail: ApiErrorDetail | null = null;
        try {
          const parsed = (await res.json()) as { error?: ApiErrorDetail };
          detail = parsed.error ?? null;
        } catch {
          detail = null;
        }
        throw new ApiClientError(
          detail?.message || `Preview server returned HTTP ${res.status}`,
          detail?.code || `http_${res.status}`,
          res.status,
        );
      }
      return (await res.json()) as { result: ProviderHealthResult; provider: PreviewProviderRecord };
    } catch (err) {
      if (err instanceof ApiClientError) throw err;
      if (err instanceof DOMException && err.name === 'AbortError') {
        throw new ApiClientError('Connection test timed out. Please try again.', 'timeout');
      }
      throw new ApiClientError('Could not reach the SAYRON preview server.', 'unreachable');
    } finally {
      window.clearTimeout(timeout);
    }
  },
};

