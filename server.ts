import 'dotenv/config';
import express, { type Request, type Response } from 'express';
import fs from 'node:fs';
import path from 'node:path';
import { GoogleGenAI } from '@google/genai';
import { createServer as createViteServer } from 'vite';

const PORT = Number(process.env.PORT || 3000);
const HOST = '0.0.0.0';
const DEFAULT_GEMINI_MODEL = 'gemini-helium';

const MAX_MESSAGES = 60;
const MAX_CONTENT_LENGTH = 50_000;

const FOCUS_GUIDANCE: Record<string, string> = {
  coding:
    'Focus Mode (Coding): Operate inside an isolated engineering workspace. Prioritize clean, minimal, well-typed code, debugging clarity, edge cases, and concrete test steps.',
  research:
    'Focus Mode (Research): Operate inside an isolated research workspace. Structure findings carefully, separate verified facts from assumptions, note uncertainty clearly, and list actionable follow-ups.',
  business:
    'Focus Mode (Business): Operate inside an isolated business operations workspace. Focus on clarity, ROI, execution steps, client-ready drafts, agency workflows, and practical trade-offs.',
  writing:
    'Focus Mode (Writing): Operate inside an isolated writing workspace. Focus on tone, structure, readability, audience fit, and crisp editorial polish.',
  general:
    'Focus Mode (General): Operate inside an isolated task-focused workspace. Keep responses concentrated strictly on this session topic.',
};

interface HistoryMessage {
  role: 'user' | 'assistant';
  content: string;
}

function getGeminiApiKey(): string {
  return (process.env.GEMINI_API_KEY || '').trim();
}

function createGeminiClient(apiKey: string): GoogleGenAI {
  return new GoogleGenAI({
    apiKey,
    httpOptions: {
      headers: {
        'User-Agent': 'aistudio-build',
      },
    },
  });
}

function redactKey(text: string, apiKey: string): string {
  if (!apiKey || apiKey.length < 6 || !text) {
    return text;
  }
  return text.split(apiKey).join('[REDACTED]');
}

function formatFriendlyError(err: unknown, apiKey: string): { code: string; message: string } {
  const raw = err instanceof Error ? err.message : String(err || 'Unexpected Gemini API error.');
  const safe = redactKey(raw, apiKey);
  const lower = safe.toLowerCase();

  if (
    lower.includes('api_key_invalid') ||
    lower.includes('permission_denied') ||
    lower.includes('401') ||
    lower.includes('403') ||
    lower.includes('invalid api key')
  ) {
    return {
      code: 'auth_error',
      message:
        'Your Gemini API key could not be verified. Please check GEMINI_API_KEY in Settings > Secrets and try again.',
    };
  }
  if (lower.includes('resource_exhausted') || lower.includes('429') || lower.includes('quota')) {
    return {
      code: 'rate_limited',
      message:
        'Gemini API quota or rate limit was reached. Please wait a moment or select a billing-enabled API key in Settings > Secrets.',
    };
  }
  if (lower.includes('not_found') || lower.includes('404')) {
    return {
      code: 'model_not_found',
      message: `The configured Gemini model (${DEFAULT_GEMINI_MODEL}) was not found: ${safe}`,
    };
  }
  return {
    code: 'provider_error',
    message: safe || 'Gemini request failed. Please try again.',
  };
}

function buildSystemInstruction(opts: {
  agentMode: boolean;
  focusCategory: string | null;
  privacySession: boolean;
}): string {
  const sections: string[] = [
    [
      'You are SAYRON, a capable personal and team AI assistant for OSBD Digital Agency. Give clear, practical, concise answers in the same language the user writes in (including Bengali when asked in Bengali). Never ask the user to paste API keys or secrets into chat.',
      'Built-in SAYRON modules (implemented in the app):',
      '- Stage 6 Intelligent Model Router: automatic task-based free-first routing, fallback, and paid API approval gates.',
      '- Stage 8 Computer Operator Engine (sidebar → Computer Control): permission-gated Windows 10/11 desktop automation for app/window control, screen observation (vision-capable models only), mouse/keyboard control, Chrome/Edge browser automation, authorized-folder file management, task verification, and Emergency Stop. All 6 permissions default to OFF.',
      '- Stage 9 Autonomous Agent Mode (built into Chat when Agent Mode is enabled, with detailed history in Tasks & Activity): controlled goal decomposition, dependency-ordered planning, inline plan review/approve/edit/reject, action-bound human approval for sensitive operations, safe parallel waves, bounded retries, verification, replanning, Privacy Session isolation, and Emergency Stop integrated with Stages 6, 7, 8, and 15.',
      '- Stage 15 Voice Assistant (sidebar → Voice Assistant & Settings → Voice Assistant): bidirectional Bengali and English voice interface with playback controls, optional local wake word, Privacy Session isolation, and deliberate Computer Control voice command authorization.',
      '- Stage 7 Advanced Memory & Context Management (Settings → Memory Management): built into the local Windows backend with SQLite-backed long-term, project, preference, and conversation memory, hybrid keyword + offline semantic search, conflict confirmation, secret blocking, and Privacy Session / Fresh Start / Focus Mode isolation. In web/mobile Preview without the local backend connected, persistent memory is not active.',
      'Runtime honesty rules:',
      '- You are currently answering through the web/mobile Preview server chat endpoint, where the local Windows FastAPI backend is NOT connected. So you cannot directly move the mouse, type, open Windows apps, capture the screen, or modify local files from this Preview chat.',
      '- Do NOT say that SAYRON lacks a Computer Operator Engine or Voice Assistant — explain honestly that both modules are built into SAYRON, and that live desktop computer control requires running SAYRON on Windows 10/11 with the local backend connected, starting Control in Computer Control, and enabling the needed permissions.',
      '- Never claim you executed a local computer action, browsed the live web, or edited files on disk unless a tool explicitly returned that result.',
    ].join('\n'),
  ];

  if (opts.focusCategory && FOCUS_GUIDANCE[opts.focusCategory]) {
    sections.push(FOCUS_GUIDANCE[opts.focusCategory]);
  }
  if (opts.privacySession) {
    sections.push(
      'Privacy Session active: This conversation is temporary and not saved in local SAYRON history, logs, or backups. Do not reference prior saved conversations.',
    );
  }
  if (opts.agentMode) {
    sections.push(
      'Agent Mode enabled: Structure your response as a clear numbered execution plan with checkpoints and approvals needed.',
    );
  }

  return sections.join('\n\n');
}

function writeSseEvent(res: Response, event: string, data: Record<string, unknown>): void {
  res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
}

function sanitizeHistory(raw: unknown): HistoryMessage[] {
  if (!Array.isArray(raw)) return [];
  const cleaned: HistoryMessage[] = [];
  for (const item of raw.slice(-MAX_MESSAGES)) {
    if (!item || typeof item !== 'object') continue;
    const rec = item as { role?: unknown; content?: unknown };
    const role = rec.role === 'assistant' ? 'assistant' : rec.role === 'user' ? 'user' : null;
    const content = typeof rec.content === 'string' ? rec.content.trim() : '';
    if (!role || !content) continue;
    cleaned.push({
      role,
      content: content.slice(0, MAX_CONTENT_LENGTH),
    });
  }
  return cleaned;
}

async function startServer() {
  const app = express();
  app.use(express.json({ limit: '1mb' }));

  // Secret-free status check: only reports whether GEMINI_API_KEY is configured on the server.
  app.get('/api/gemini/status', (_req: Request, res: Response) => {
    const configured = getGeminiApiKey().length > 0;
    res.setHeader('Cache-Control', 'no-store');
    res.json({
      configured,
      model: DEFAULT_GEMINI_MODEL,
      source: configured ? 'server_env' : 'none',
    });
  });

  // Server-side SSE streaming endpoint using @google/genai Interactions API (stateless, store: false).
  app.post('/api/gemini/stream', async (req: Request, res: Response) => {
    const body = (req.body ?? {}) as {
      content?: unknown;
      messages?: unknown;
      agent_mode?: unknown;
      focus_category?: unknown;
      privacy_session?: unknown;
    };

    const content = typeof body.content === 'string' ? body.content.trim() : '';
    if (!content) {
      res.status(400).json({
        ok: false,
        error: { code: 'invalid_request', message: 'Message content cannot be empty.' },
      });
      return;
    }
    if (content.length > MAX_CONTENT_LENGTH) {
      res.status(400).json({
        ok: false,
        error: { code: 'invalid_request', message: 'Message exceeds maximum allowed length.' },
      });
      return;
    }

    const privacySession = Boolean(body.privacy_session);
    const agentMode = Boolean(body.agent_mode);
    const rawFocus = typeof body.focus_category === 'string' ? body.focus_category.trim().toLowerCase() : '';
    const focusCategory = rawFocus && rawFocus in FOCUS_GUIDANCE ? rawFocus : null;
    const history = sanitizeHistory(body.messages);

    res.setHeader('Content-Type', 'text/event-stream; charset=utf-8');
    res.setHeader(
      'Cache-Control',
      privacySession ? 'no-store, no-cache, no-transform' : 'no-cache, no-transform',
    );
    res.setHeader('Connection', 'keep-alive');
    res.setHeader('X-Accel-Buffering', 'no');
    res.flushHeaders?.();

    const apiKey = getGeminiApiKey();
    if (!apiKey) {
      writeSseEvent(res, 'error', {
        type: 'error',
        code: 'missing_config',
        message:
          'GEMINI_API_KEY is not configured yet. Add GEMINI_API_KEY in Settings > Secrets, then retry your message.',
      });
      res.end();
      return;
    }

    let clientClosed = false;
    res.on('close', () => {
      if (!res.writableEnded) {
        clientClosed = true;
      }
    });

    const ai = createGeminiClient(apiKey);
    const systemInstruction = buildSystemInstruction({
      agentMode,
      focusCategory,
      privacySession,
    });

    const inputPayload =
      history.length > 0
        ? [
            ...history.map((m) => ({
              type: m.role === 'user' ? ('user_input' as const) : ('model_output' as const),
              content: [{ type: 'text' as const, text: m.content }],
            })),
            {
              type: 'user_input' as const,
              content: [{ type: 'text' as const, text: content }],
            },
          ]
        : content;

    let collected = '';
    try {
      const stream = await ai.interactions.create({
        model: DEFAULT_GEMINI_MODEL,
        input: inputPayload,
        system_instruction: systemInstruction,
        generation_config: {
          thinking_level: agentMode ? 'medium' : 'low',
        },
        stream: true,
        store: false,
      });

      for await (const event of stream) {
        if (clientClosed || res.writableEnded) {
          break;
        }
        if (event.event_type === 'step.delta' && event.delta.type === 'text' && event.delta.text) {
          collected += event.delta.text;
          writeSseEvent(res, 'delta', {
            type: 'delta',
            text: event.delta.text,
          });
        }
      }

      if (clientClosed || res.writableEnded) {
        return;
      }

      if (!collected.trim()) {
        writeSseEvent(res, 'error', {
          type: 'error',
          code: 'empty_response',
          message: 'Gemini returned an empty response. Please try again.',
        });
      } else {
        writeSseEvent(res, 'done', {
          type: 'done',
          content: collected,
          model: DEFAULT_GEMINI_MODEL,
        });
      }
      res.end();
    } catch (err) {
      if (clientClosed || res.writableEnded) {
        return;
      }
      const friendly = formatFriendlyError(err, apiKey);
      writeSseEvent(res, 'error', {
        type: 'error',
        code: friendly.code,
        message: friendly.message,
        partial_text: collected || undefined,
      });
      res.end();
    }
  });

interface PreviewProviderDefinition {
  id: 'gemini' | 'groq' | 'openrouter' | 'deepseek' | 'qwen' | 'ollama';
  name: string;
  provider_type: 'gemini' | 'openai_compat' | 'ollama';
  tier: 'free-local' | 'free-tier' | 'optional-paid';
  env_var: string;
  default_model: string;
  models: string[];
  base_url: string;
  test_url: string | null;
  requires_key: boolean;
  is_paid: boolean;
  note: string;
}

// Strict server-side allowlist of official provider endpoints (prevents arbitrary URL fetching).
const PREVIEW_PROVIDERS: PreviewProviderDefinition[] = [
  {
    id: 'gemini',
    name: 'Google Gemini',
    provider_type: 'gemini',
    tier: 'free-tier',
    env_var: 'GEMINI_API_KEY',
    default_model: DEFAULT_GEMINI_MODEL,
    models: [DEFAULT_GEMINI_MODEL, 'gemini-3.5-flash-lite'],
    base_url: '',
    test_url: 'https://generativelanguage.googleapis.com/v1beta/models?pageSize=20',
    requires_key: true,
    is_paid: false,
    note: 'Cloud reasoning, coding, and general chat via Gemini Interactions API.',
  },
  {
    id: 'groq',
    name: 'Groq',
    provider_type: 'openai_compat',
    tier: 'free-tier',
    env_var: 'GROQ_API_KEY',
    default_model: 'llama-3.3-70b-versatile',
    models: ['llama-3.3-70b-versatile', 'llama-3.1-8b-instant'],
    base_url: 'https://api.groq.com/openai/v1',
    test_url: 'https://api.groq.com/openai/v1/models',
    requires_key: true,
    is_paid: false,
    note: 'Fast inference for supported open models (verify current quota/pricing).',
  },
  {
    id: 'openrouter',
    name: 'OpenRouter (:free models)',
    provider_type: 'openai_compat',
    tier: 'free-tier',
    env_var: 'OPENROUTER_API_KEY',
    default_model: 'meta-llama/llama-3.3-70b-instruct:free',
    models: ['meta-llama/llama-3.3-70b-instruct:free', 'qwen/qwen3-coder:free'],
    base_url: 'https://openrouter.ai/api/v1',
    test_url: 'https://openrouter.ai/api/v1/models',
    requires_key: true,
    is_paid: false,
    note: 'Access to community models including :free routes (quota limits apply).',
  },
  {
    id: 'deepseek',
    name: 'DeepSeek',
    provider_type: 'openai_compat',
    tier: 'optional-paid',
    env_var: 'DEEPSEEK_API_KEY',
    default_model: 'deepseek-chat',
    models: ['deepseek-chat', 'deepseek-reasoner'],
    base_url: 'https://api.deepseek.com/v1',
    test_url: 'https://api.deepseek.com/v1/models',
    requires_key: true,
    is_paid: true,
    note: 'Optional paid API — blocked unless SAYRON_ALLOW_PAID_APIS=true in Settings > Secrets.',
  },
  {
    id: 'qwen',
    name: 'Qwen Cloud API',
    provider_type: 'openai_compat',
    tier: 'optional-paid',
    env_var: 'QWEN_API_KEY',
    default_model: 'qwen-plus',
    models: ['qwen-plus', 'qwen-turbo'],
    base_url: 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1',
    test_url: 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1/models',
    requires_key: true,
    is_paid: true,
    note: 'Optional paid API — blocked unless SAYRON_ALLOW_PAID_APIS=true in Settings > Secrets.',
  },
  {
    id: 'ollama',
    name: 'Ollama (Local Offline)',
    provider_type: 'ollama',
    tier: 'free-local',
    env_var: '',
    default_model: 'llama3.2',
    models: ['llama3.2', 'qwen2.5-coder', 'deepseek-r1'],
    base_url: 'http://127.0.0.1:11434',
    test_url: null,
    requires_key: false,
    is_paid: false,
    note: 'Runs locally on your Windows PC — unavailable from cloud Preview or mobile browsers.',
  },
];

const PREVIEW_PROVIDER_MAP = new Map<string, PreviewProviderDefinition>(
  PREVIEW_PROVIDERS.map((p) => [p.id, p]),
);

const PROVIDER_TEST_TIMEOUT_MS = 8000;

function isPaidApisAllowed(): boolean {
  const raw = (process.env.SAYRON_ALLOW_PAID_APIS || '').trim().toLowerCase();
  return raw === 'true' || raw === '1' || raw === 'yes';
}

function getPreviewProviderKey(def: PreviewProviderDefinition): string {
  if (!def.env_var) return '';
  return (process.env[def.env_var] || '').trim();
}

function maskPreviewSecret(secret: string): string {
  const cleaned = secret.trim();
  if (!cleaned) return '';
  if (cleaned.length <= 8) return '•'.repeat(Math.max(6, cleaned.length));
  return `${'•'.repeat(8)}${cleaned.slice(-4)}`;
}

function getPreviewCredentialStorageStatus() {
  return {
    backend: 'preview_env_only' as const,
    can_write: false,
    persistent: false,
    separate_from_windows: true,
    detail:
      'OS secure keyring (Windows Credential Manager) is unavailable in Mobile/Web Preview. Preview reads server-side environment variables from Settings > Secrets (read-only) and never saves API keys to browser storage, SQLite, or plaintext files.',
  };
}

function serializePreviewProvider(def: PreviewProviderDefinition) {
  const key = getPreviewProviderKey(def);
  const configured = def.requires_key ? key.length > 0 : false;
  return {
    id: def.id,
    name: def.name,
    provider_type: def.provider_type,
    tier: def.tier,
    env_var: def.env_var,
    default_model: def.default_model,
    models: def.models,
    base_url: def.base_url,
    requires_key: def.requires_key,
    is_paid: def.is_paid,
    note: def.note,
    is_configured: configured,
    masked_key: configured ? maskPreviewSecret(key) : '',
    credential_source: configured ? ('preview_env' as const) : ('none' as const),
    chat_supported_in_preview: def.id === 'gemini',
  };
}

function extractDiscoveredModels(providerId: string, payload: unknown): string[] {
  if (!payload || typeof payload !== 'object') return [];
  const obj = payload as { models?: unknown; data?: unknown };
  if (providerId === 'gemini' && Array.isArray(obj.models)) {
    return obj.models
      .map((item) => {
        if (!item || typeof item !== 'object') return '';
        const name = (item as { name?: unknown }).name;
        return typeof name === 'string' ? name.replace(/^models\//, '').trim() : '';
      })
      .filter(Boolean)
      .slice(0, 12);
  }
  if (Array.isArray(obj.data)) {
    return obj.data
      .map((item) => {
        if (!item || typeof item !== 'object') return '';
        const id = (item as { id?: unknown }).id;
        return typeof id === 'string' ? id.trim() : '';
      })
      .filter(Boolean)
      .slice(0, 12);
  }
  return [];
}

async function testPreviewProviderConnection(def: PreviewProviderDefinition) {
  const checked_at = new Date().toISOString();

  if (def.provider_type === 'ollama') {
    return {
      provider_id: def.id,
      ok: false,
      status: 'desktop_required',
      message:
        'Ollama runs locally on your Windows PC (127.0.0.1:11434) and cannot be reached from the cloud Preview server or an Android browser. Run SAYRON Desktop on Windows to test and use Ollama.',
      checked_at,
      discovered_models: [],
      model_found: null,
    };
  }

  if (def.is_paid && !isPaidApisAllowed()) {
    return {
      provider_id: def.id,
      ok: false,
      status: 'blocked_paid',
      message: `${def.name} is marked as optional paid and is blocked by default. Set SAYRON_ALLOW_PAID_APIS=true in Settings > Secrets only if you explicitly approve paid API calls.`,
      checked_at,
      discovered_models: [],
      model_found: null,
    };
  }

  const apiKey = getPreviewProviderKey(def);
  if (!apiKey) {
    return {
      provider_id: def.id,
      ok: false,
      status: 'not_configured',
      message: `${def.env_var} is not configured in Settings > Secrets yet. Preview cannot save keys directly because no persistent encrypted credential service is available here.`,
      checked_at,
      discovered_models: [],
      model_found: null,
    };
  }

  if (!def.test_url) {
    return {
      provider_id: def.id,
      ok: false,
      status: 'error',
      message: `No connection test endpoint is configured for ${def.name}.`,
      checked_at,
      discovered_models: [],
      model_found: null,
    };
  }

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), PROVIDER_TEST_TIMEOUT_MS);

  try {
    const headers: Record<string, string> = {
      Accept: 'application/json',
      'User-Agent': 'aistudio-build',
    };
    if (def.provider_type === 'gemini') {
      headers['x-goog-api-key'] = apiKey;
    } else {
      headers.Authorization = `Bearer ${apiKey}`;
    }

    const upstream = await fetch(def.test_url, {
      method: 'GET',
      headers,
      signal: controller.signal,
    });

    if (upstream.status === 401 || upstream.status === 403) {
      return {
        provider_id: def.id,
        ok: false,
        status: 'auth_error',
        message: `${def.name} rejected the key in ${def.env_var} (HTTP ${upstream.status}). Check the value in Settings > Secrets and try again.`,
        checked_at,
        discovered_models: [],
        model_found: null,
      };
    }

    if (upstream.status === 429) {
      return {
        provider_id: def.id,
        ok: false,
        status: 'rate_limited',
        message: `${def.name} quota or rate limit was reached (HTTP 429). Please wait and retry.`,
        checked_at,
        discovered_models: [],
        model_found: null,
      };
    }

    if (!upstream.ok) {
      let detail = '';
      try {
        const text = await upstream.text();
        detail = redactKey(text.slice(0, 180), apiKey);
      } catch {
        detail = '';
      }
      return {
        provider_id: def.id,
        ok: false,
        status: 'error',
        message: `${def.name} returned HTTP ${upstream.status}${detail ? `: ${detail}` : '.'}`,
        checked_at,
        discovered_models: [],
        model_found: null,
      };
    }

    let discovered_models: string[] = [];
    try {
      const json = (await upstream.json()) as unknown;
      discovered_models = extractDiscoveredModels(def.id, json);
    } catch {
      discovered_models = [];
    }

    const model_found =
      discovered_models.length > 0 ? discovered_models.includes(def.default_model) : null;
    const suffix =
      def.id === 'gemini'
        ? ' Verified and ready for Preview chat.'
        : ' Key verified — note that Preview chat currently routes through Gemini only; use SAYRON Desktop on Windows for full multi-model chat.';

    return {
      provider_id: def.id,
      ok: true,
      status: 'connected',
      message: `Connected to ${def.name} via ${def.env_var}.${
        discovered_models.length > 0 ? ` Found ${discovered_models.length} model(s).` : ''
      }${suffix}`,
      checked_at,
      discovered_models,
      model_found,
    };
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      return {
        provider_id: def.id,
        ok: false,
        status: 'timeout',
        message: `Timed out after ${PROVIDER_TEST_TIMEOUT_MS / 1000}s waiting for ${def.name}.`,
        checked_at,
        discovered_models: [],
        model_found: null,
      };
    }
    const raw = err instanceof Error ? err.message : String(err || 'Network error');
    return {
      provider_id: def.id,
      ok: false,
      status: 'unreachable',
      message: `Could not reach ${def.name}: ${redactKey(raw, apiKey)}`,
      checked_at,
      discovered_models: [],
      model_found: null,
    };
  } finally {
    clearTimeout(timeout);
  }
}

  // Secret-free Preview provider status (separate from Windows FastAPI CredentialStore).
  app.get('/api/preview/providers', (_req: Request, res: Response) => {
    res.setHeader('Cache-Control', 'no-store');
    res.json({
      mode: 'preview_server',
      paid_apis_enabled: isPaidApisAllowed(),
      credential_storage: getPreviewCredentialStorageStatus(),
      providers: PREVIEW_PROVIDERS.map(serializePreviewProvider),
    });
  });

  // Never simulate saving or write plaintext keys to disk/SQLite in Preview.
  app.put('/api/preview/providers/:providerId/credential', (req: Request, res: Response) => {
    res.setHeader('Cache-Control', 'no-store');
    const providerId = String(req.params.providerId || '').trim().toLowerCase();
    const def = PREVIEW_PROVIDER_MAP.get(providerId);
    if (!def) {
      res.status(404).json({
        ok: false,
        error: { code: 'provider_not_found', message: 'Unknown provider ID.' },
      });
      return;
    }
    if (!def.requires_key) {
      res.status(400).json({
        ok: false,
        error: {
          code: 'no_key_required',
          message: `${def.name} runs locally and does not use an API key.`,
        },
      });
      return;
    }
    res.status(501).json({
      ok: false,
      error: {
        code: 'preview_credential_storage_unavailable',
        message: `Secure persistent credential storage is unavailable in Mobile/Web Preview. Set ${def.env_var} in Settings > Secrets, or run SAYRON Desktop on Windows to store keys in Windows Credential Manager.`,
      },
      credential_storage: getPreviewCredentialStorageStatus(),
    });
  });

  app.delete('/api/preview/providers/:providerId/credential', (req: Request, res: Response) => {
    res.setHeader('Cache-Control', 'no-store');
    const providerId = String(req.params.providerId || '').trim().toLowerCase();
    const def = PREVIEW_PROVIDER_MAP.get(providerId);
    if (!def) {
      res.status(404).json({
        ok: false,
        error: { code: 'provider_not_found', message: 'Unknown provider ID.' },
      });
      return;
    }
    res.status(501).json({
      ok: false,
      error: {
        code: 'preview_credential_storage_unavailable',
        message: `Preview cannot remove ${def.env_var || 'secrets'} directly because environment secrets are managed in Settings > Secrets (or in Windows Credential Manager on SAYRON Desktop).`,
      },
      credential_storage: getPreviewCredentialStorageStatus(),
    });
  });

  // Token-free connection test using strict hardcoded provider endpoints and server-side env keys.
  app.post('/api/preview/providers/:providerId/test', async (req: Request, res: Response) => {
    res.setHeader('Cache-Control', 'no-store');
    const providerId = String(req.params.providerId || '').trim().toLowerCase();
    const def = PREVIEW_PROVIDER_MAP.get(providerId);
    if (!def) {
      res.status(404).json({
        ok: false,
        error: { code: 'provider_not_found', message: 'Unknown provider ID.' },
      });
      return;
    }
    const result = await testPreviewProviderConnection(def);
    res.json({
      result,
      provider: serializePreviewProvider(def),
    });
  });

  // In dev mode, mount Vite as middleware; in production, serve dist/ static build.
  const isProduction = process.env.NODE_ENV === 'production';
  if (!isProduction) {
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.resolve(process.cwd(), 'dist');
    if (fs.existsSync(distDir)) {
      app.use(express.static(distDir));
      app.get('*', (req: Request, res: Response) => {
        if (req.path.startsWith('/api/')) {
          res.status(404).json({ ok: false, error: { code: 'not_found', message: 'API route not found.' } });
          return;
        }
        res.sendFile(path.join(distDir, 'index.html'));
      });
    }
  }

  app.listen(PORT, HOST, () => {
    console.log(`SAYRON server listening on http://${HOST}:${PORT}`);
  });
}

void startServer();
