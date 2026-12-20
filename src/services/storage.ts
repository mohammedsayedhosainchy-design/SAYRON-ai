import type { ModelRegistryEntry } from '../types/api';
import type {
  Conversation,
  ModelProviderPreference,
  ProjectItem,
  ThemeMode,
  UserSettings,
} from '../types/app';
import { getApiBaseUrl } from './api';

const STORAGE_KEYS = {
  settings: 'sayron.settings.v1',
  conversations: 'sayron.conversations.v1',
  projects: 'sayron.projects.v1',
} as const;

const KNOWN_CAPABILITIES: Record<
  string,
  Record<
    string,
    {
      display_name: string;
      context_window: number | null;
      streaming: boolean | null;
      tool_calling: boolean | null;
      pricing_note: string;
    }
  >
> = {
  ollama: {
    'llama3.2': {
      display_name: 'Llama 3.2 (Local Ollama)',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Runs locally on your PC (no API billing).',
    },
    'qwen2.5-coder': {
      display_name: 'Qwen 2.5 Coder (Local Ollama)',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Runs locally on your PC (no API billing).',
    },
    'deepseek-r1': {
      display_name: 'DeepSeek R1 (Local Ollama)',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Runs locally on your PC (no API billing).',
    },
  },
  gemini: {
    'gemini-helium': {
      display_name: 'Gemini Helium',
      context_window: null,
      streaming: true,
      tool_calling: true,
      pricing_note: 'Check current Google AI Studio quota/pricing for your key.',
    },
    'gemini-3.5-flash-lite': {
      display_name: 'Gemini 3.5 Flash-Lite',
      context_window: null,
      streaming: true,
      tool_calling: true,
      pricing_note: 'Check current Google AI Studio quota/pricing for your key.',
    },
  },
  groq: {
    'llama-3.3-70b-versatile': {
      display_name: 'Llama 3.3 70B Versatile (Groq)',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Subject to Groq free/paid quota limits; verify current pricing.',
    },
    'llama-3.1-8b-instant': {
      display_name: 'Llama 3.1 8B Instant (Groq)',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Subject to Groq free/paid quota limits; verify current pricing.',
    },
  },
  openrouter: {
    'meta-llama/llama-3.3-70b-instruct:free': {
      display_name: 'Llama 3.3 70B Instruct (:free)',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Community :free route; verify OpenRouter availability & limits.',
    },
    'qwen/qwen3-coder:free': {
      display_name: 'Qwen 3 Coder (:free)',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Community :free route; verify OpenRouter availability & limits.',
    },
  },
  deepseek: {
    'deepseek-chat': {
      display_name: 'DeepSeek Chat',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Optional paid API — blocked unless explicitly approved.',
    },
    'deepseek-reasoner': {
      display_name: 'DeepSeek Reasoner',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Optional paid API — blocked unless explicitly approved.',
    },
  },
  qwen: {
    'qwen-plus': {
      display_name: 'Qwen Plus (Cloud)',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Optional paid API — blocked unless explicitly approved.',
    },
    'qwen-turbo': {
      display_name: 'Qwen Turbo (Cloud)',
      context_window: null,
      streaming: true,
      tool_calling: null,
      pricing_note: 'Optional paid API — blocked unless explicitly approved.',
    },
  },
};

export function createDefaultProviders(): ModelProviderPreference[] {
  return [
    {
      id: 'ollama',
      name: 'Ollama (Local Offline)',
      providerType: 'ollama',
      tier: 'free-local',
      enabled: true,
      note: 'Runs Llama, Qwen, or DeepSeek locally on your PC.',
      baseUrl: 'http://127.0.0.1:11434',
      defaultModel: 'llama3.2',
      models: ['llama3.2', 'qwen2.5-coder', 'deepseek-r1'],
      timeoutSeconds: 120,
      credentialRef: '',
      isConfigured: false,
      isCustom: false,
    },
    {
      id: 'gemini',
      name: 'Google Gemini',
      providerType: 'gemini',
      tier: 'free-tier',
      enabled: true,
      note: 'Cloud reasoning, coding, and general chat via Gemini Interactions API.',
      baseUrl: '',
      defaultModel: 'gemini-helium',
      models: ['gemini-helium', 'gemini-3.5-flash-lite'],
      timeoutSeconds: 90,
      credentialRef: 'env:GEMINI_API_KEY',
      isConfigured: false,
      isCustom: false,
    },
    {
      id: 'groq',
      name: 'Groq',
      providerType: 'openai_compat',
      tier: 'free-tier',
      enabled: true,
      note: 'Fast inference for supported open models (verify current quota/pricing).',
      baseUrl: 'https://api.groq.com/openai/v1',
      defaultModel: 'llama-3.3-70b-versatile',
      models: ['llama-3.3-70b-versatile', 'llama-3.1-8b-instant'],
      timeoutSeconds: 90,
      credentialRef: 'env:GROQ_API_KEY',
      isConfigured: false,
      isCustom: false,
    },
    {
      id: 'openrouter',
      name: 'OpenRouter (:free models)',
      providerType: 'openai_compat',
      tier: 'free-tier',
      enabled: true,
      note: 'Access to community models including :free routes (quota limits apply).',
      baseUrl: 'https://openrouter.ai/api/v1',
      defaultModel: 'meta-llama/llama-3.3-70b-instruct:free',
      models: ['meta-llama/llama-3.3-70b-instruct:free', 'qwen/qwen3-coder:free'],
      timeoutSeconds: 90,
      credentialRef: 'env:OPENROUTER_API_KEY',
      isConfigured: false,
      isCustom: false,
    },
    {
      id: 'deepseek',
      name: 'DeepSeek',
      providerType: 'openai_compat',
      tier: 'optional-paid',
      enabled: false,
      note: 'Optional paid API — always blocked unless explicitly approved.',
      baseUrl: 'https://api.deepseek.com/v1',
      defaultModel: 'deepseek-chat',
      models: ['deepseek-chat', 'deepseek-reasoner'],
      timeoutSeconds: 90,
      credentialRef: 'env:DEEPSEEK_API_KEY',
      isConfigured: false,
      isCustom: false,
    },
    {
      id: 'qwen',
      name: 'Qwen Cloud API',
      providerType: 'openai_compat',
      tier: 'optional-paid',
      enabled: false,
      note: 'Optional paid API — local Qwen via Ollama stays free.',
      baseUrl: 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1',
      defaultModel: 'qwen-plus',
      models: ['qwen-plus', 'qwen-turbo'],
      timeoutSeconds: 90,
      credentialRef: 'env:QWEN_API_KEY',
      isConfigured: false,
      isCustom: false,
    },
  ];
}

export function buildOfflineModelReference(
  providers: ModelProviderPreference[],
): ModelRegistryEntry[] {
  const entries: ModelRegistryEntry[] = [];
  for (const p of providers) {
    const ptype = p.providerType || (p.id === 'ollama' ? 'ollama' : p.id === 'gemini' ? 'gemini' : 'openai_compat');
    const deployment: 'local' | 'cloud' =
      ptype === 'ollama' || p.tier === 'free-local' ? 'local' : 'cloud';
    const defaultModel = (p.defaultModel || '').trim();
    const modelIds: string[] = [];
    for (const candidate of [defaultModel, ...(p.models ?? [])]) {
      const cleaned = candidate.trim();
      if (cleaned && !modelIds.includes(cleaned)) modelIds.push(cleaned);
    }
    const knownForProvider = KNOWN_CAPABILITIES[p.id] ?? {};
    for (const mid of modelIds) {
      const meta = knownForProvider[mid];
      entries.push({
        provider_id: p.id,
        provider_name: p.name,
        provider_type: ptype,
        model_id: mid,
        display_name: meta?.display_name ?? mid,
        context_window: meta?.context_window ?? null,
        streaming: meta?.streaming ?? null,
        tool_calling: meta?.tool_calling ?? null,
        deployment,
        pricing_note:
          meta?.pricing_note ??
          (deployment === 'local'
            ? 'Runs locally on your PC (no API billing).'
            : p.tier === 'optional-paid'
            ? 'Optional paid API — blocked unless explicitly approved.'
            : 'Verify current provider pricing and free-tier quotas.'),
        is_default: mid === defaultModel,
        is_custom: Boolean(p.isCustom) || !meta,
        enabled: p.enabled,
        configured: false,
        availability: p.enabled ? 'backend_offline' : 'disabled',
      });
    }
  }
  return entries;
}

function sanitizeProviderForStorage(provider: ModelProviderPreference): ModelProviderPreference {
  // Never store API keys, masked hints, credential sources, or live connection status in browser storage.
  return {
    id: provider.id,
    name: provider.name,
    providerType: provider.providerType,
    tier: provider.tier,
    enabled: Boolean(provider.enabled),
    note: provider.note,
    baseUrl: provider.baseUrl,
    defaultModel: provider.defaultModel,
    models: Array.isArray(provider.models) ? provider.models.filter((m) => typeof m === 'string') : undefined,
    timeoutSeconds: typeof provider.timeoutSeconds === 'number' ? provider.timeoutSeconds : undefined,
    credentialRef: provider.credentialRef,
    isCustom: Boolean(provider.isCustom),
  };
}

function mergeProvidersWithDefaults(savedProviders: unknown): ModelProviderPreference[] {
  const defaults = createDefaultProviders();
  if (!Array.isArray(savedProviders) || savedProviders.length === 0) {
    return defaults;
  }
  const savedById = new Map<string, Partial<ModelProviderPreference>>();
  for (const item of savedProviders) {
    if (item && typeof item === 'object' && typeof (item as { id?: unknown }).id === 'string') {
      savedById.set((item as ModelProviderPreference).id, item as Partial<ModelProviderPreference>);
    }
  }

  const merged: ModelProviderPreference[] = defaults.map((def) => {
    const saved = savedById.get(def.id);
    if (!saved) return def;
    return {
      ...def,
      enabled: typeof saved.enabled === 'boolean' ? saved.enabled : def.enabled,
      baseUrl: typeof saved.baseUrl === 'string' && saved.baseUrl.trim() ? saved.baseUrl : def.baseUrl,
      defaultModel:
        typeof saved.defaultModel === 'string' && saved.defaultModel.trim()
          ? saved.defaultModel
          : def.defaultModel,
      models:
        Array.isArray(saved.models) && saved.models.length > 0
          ? saved.models.filter((m): m is string => typeof m === 'string' && m.trim().length > 0)
          : def.models,
      timeoutSeconds:
        typeof saved.timeoutSeconds === 'number' && Number.isFinite(saved.timeoutSeconds)
          ? saved.timeoutSeconds
          : def.timeoutSeconds,
      isConfigured: false,
      maskedKey: undefined,
      credentialSource: undefined,
      lastCheckedAt: undefined,
      lastConnectedAt: undefined,
      lastStatus: undefined,
      lastError: undefined,
    };
  });

  const builtInIds = new Set(defaults.map((d) => d.id));
  for (const [id, saved] of savedById.entries()) {
    if (builtInIds.has(id) || !saved.name) continue;
    merged.push({
      id,
      name: String(saved.name),
      providerType: typeof saved.providerType === 'string' ? saved.providerType : 'custom_openai_compat',
      tier:
        saved.tier === 'free-local' || saved.tier === 'free-tier' || saved.tier === 'optional-paid'
          ? saved.tier
          : 'optional-paid',
      enabled: Boolean(saved.enabled),
      note: typeof saved.note === 'string' ? saved.note : 'Custom OpenAI-compatible endpoint.',
      baseUrl: typeof saved.baseUrl === 'string' ? saved.baseUrl : '',
      defaultModel: typeof saved.defaultModel === 'string' ? saved.defaultModel : '',
      models: Array.isArray(saved.models)
        ? saved.models.filter((m): m is string => typeof m === 'string' && m.trim().length > 0)
        : undefined,
      timeoutSeconds:
        typeof saved.timeoutSeconds === 'number' && Number.isFinite(saved.timeoutSeconds)
          ? saved.timeoutSeconds
          : 90,
      credentialRef: typeof saved.credentialRef === 'string' ? saved.credentialRef : '',
      isConfigured: false,
      isCustom: true,
    });
  }

  return merged;
}

export function createDefaultSettings(): UserSettings {
  return {
    general: {
      displayName: 'Owner',
      organization: 'OSBD Digital Agency',
      startupView: 'chat',
      sendOnEnter: true,
    },
    appearance: {
      theme: 'dark',
      fontScale: 'default',
      density: 'comfortable',
    },
    voice: {
      inputEnabled: true,
      outputEnabled: true,
      language: 'auto',
      autoDetectLanguage: true,
      voiceId: '',
      speechSpeed: 1.0,
      volume: 1.0,
      autoReadReplies: false,
      pushToTalk: false,
      continuousMode: false,
      wakeWordEnabled: false,
      wakeWord: 'hey sayron',
      computerCommandsEnabled: false,
    },
    models: {
      preferLocalFirst: true,
      allowPaidWithoutPrompt: false,
      providers: createDefaultProviders(),
    },
    api: {
      backendBaseUrl: getApiBaseUrl(),
      ollamaBaseUrl: 'http://127.0.0.1:11434',
    },
    security: {
      requireApprovalForPaidApis: true,
      requireApprovalForFileWrites: true,
      computerControlEnabled: false,
      localOnlyPrivacyMode: false,
    },
    routing: {
      autoRouting: true,
      preferredProviderId: '',
      freeOnlyMode: true,
      paidApiPermission: false,
      fallbackEnabled: true,
      maxFallbacks: 3,
      multiModelCollaboration: false,
      showRoutingDetails: false,
    },
    memory: {
      enabled: true,
      autoSuggest: true,
      allowProjectMemory: true,
      allowConversationContinuity: true,
      allowInPrivacySession: false,
      maxRetrievedItems: 6,
      maxContextTokens: 800,
      semanticSearchEnabled: true,
    },
  };
}

function safeReadJson<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) {
      return fallback;
    }
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

function safeWriteJson<T>(key: string, value: T): boolean {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

export function loadSettings(): UserSettings {
  const defaults = createDefaultSettings();
  const saved = safeReadJson<Partial<UserSettings>>(STORAGE_KEYS.settings, {});
  // Strip any legacy Stage 2 secret slots immediately.
  const sanitizedApi = {
    backendBaseUrl: saved.api?.backendBaseUrl || defaults.api.backendBaseUrl,
    ollamaBaseUrl: saved.api?.ollamaBaseUrl || defaults.api.ollamaBaseUrl,
  };
  const rawStartupView = saved.general?.startupView as string | undefined;
  const safeStartupView: UserSettings['general']['startupView'] =
    rawStartupView === 'voice' || rawStartupView === 'computer' || !rawStartupView
      ? 'chat'
      : (rawStartupView as UserSettings['general']['startupView']);
  return {
    general: { ...defaults.general, ...(saved.general ?? {}), startupView: safeStartupView },
    appearance: { ...defaults.appearance, ...(saved.appearance ?? {}) },
    voice: { ...defaults.voice, ...(saved.voice ?? {}) },
    models: {
      ...defaults.models,
      ...(saved.models ?? {}),
      allowPaidWithoutPrompt: false,
      providers: mergeProvidersWithDefaults(saved.models?.providers),
    },
    api: sanitizedApi,
    security: { ...defaults.security, ...(saved.security ?? {}) },
    routing: {
      ...defaults.routing,
      ...(saved.routing ?? {}),
      maxFallbacks:
        typeof saved.routing?.maxFallbacks === 'number' && Number.isFinite(saved.routing.maxFallbacks)
          ? Math.max(0, Math.min(5, Math.round(saved.routing.maxFallbacks)))
          : defaults.routing.maxFallbacks,
    },
    memory: {
      ...defaults.memory!,
      ...(saved.memory ?? {}),
    },
  };
}

export function saveSettings(settings: UserSettings): boolean {
  return safeWriteJson(STORAGE_KEYS.settings, {
    general: settings.general,
    appearance: settings.appearance,
    voice: settings.voice,
    models: {
      preferLocalFirst: settings.models.preferLocalFirst,
      allowPaidWithoutPrompt: false,
      providers: settings.models.providers.map(sanitizeProviderForStorage),
    },
    api: {
      backendBaseUrl: settings.api.backendBaseUrl,
      ollamaBaseUrl: settings.api.ollamaBaseUrl,
    },
    security: settings.security,
    routing: settings.routing,
    memory: settings.memory,
  });
}

export function loadConversations(): Conversation[] {
  const data = safeReadJson<unknown>(STORAGE_KEYS.conversations, []);
  return Array.isArray(data) ? (data as Conversation[]) : [];
}

export function saveConversations(conversations: Conversation[]): boolean {
  return safeWriteJson(STORAGE_KEYS.conversations, conversations);
}

export function loadProjects(): ProjectItem[] {
  const data = safeReadJson<unknown>(STORAGE_KEYS.projects, []);
  return Array.isArray(data) ? (data as ProjectItem[]) : [];
}

export function saveProjects(projects: ProjectItem[]): boolean {
  return safeWriteJson(STORAGE_KEYS.projects, projects);
}

export function resolveEffectiveDark(theme: ThemeMode): boolean {
  if (theme === 'dark') return true;
  if (theme === 'light') return false;
  return typeof window !== 'undefined' && window.matchMedia('(prefers-color-scheme: dark)').matches;
}

export function applyThemeToDocument(theme: ThemeMode): void {
  if (typeof document === 'undefined') return;
  const isDark = resolveEffectiveDark(theme);
  document.documentElement.classList.toggle('dark', isDark);
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function classifyAttachmentKind(mimeType: string, name: string): 'image' | 'video' | 'audio' | 'document' {
  if (mimeType.startsWith('image/')) return 'image';
  if (mimeType.startsWith('video/')) return 'video';
  if (mimeType.startsWith('audio/')) return 'audio';
  const ext = name.split('.').pop()?.toLowerCase() ?? '';
  if (['png', 'jpg', 'jpeg', 'webp', 'gif', 'svg'].includes(ext)) return 'image';
  if (['mp4', 'mov', 'mkv', 'webm', 'avi'].includes(ext)) return 'video';
  if (['mp3', 'wav', 'ogg', 'm4a', 'flac'].includes(ext)) return 'audio';
  return 'document';
}
