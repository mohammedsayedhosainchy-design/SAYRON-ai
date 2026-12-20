import type { RoutingDecisionInfo } from './api';

export type NavSection =
  | 'chat'
  | 'projects'
  | 'media'
  | 'files'
  | 'automations'
  | 'activity'
  | 'settings';

export type SettingsSection =
  | 'general'
  | 'appearance'
  | 'voice'
  | 'memory'
  | 'models'
  | 'api'
  | 'security'
  | 'system';

export type ThemeMode = 'light' | 'dark' | 'system';
export type FontScale = 'small' | 'default' | 'large';
export type DensityMode = 'comfortable' | 'compact';

export interface AttachmentItem {
  id: string;
  name: string;
  sizeBytes: number;
  mimeType: string;
  kind: 'image' | 'video' | 'audio' | 'document';
  addedAt: string;
  conversationId?: string | null;
  conversationTitle?: string | null;
  managedInBackend?: boolean;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  createdAt: string;
  agentMode: boolean;
  attachments?: AttachmentItem[];
  status?: 'sent' | 'pending' | 'unconfigured' | 'error';
  routing?: RoutingDecisionInfo | null;
}

export type WorkspaceType = 'standard' | 'focus';
export type FocusCategory = 'coding' | 'research' | 'business' | 'writing' | 'general';

export const FOCUS_CATEGORIES: Array<{
  id: FocusCategory;
  label: string;
  description: string;
}> = [
  { id: 'coding', label: 'Coding', description: 'Isolated engineering & debugging workspace.' },
  { id: 'research', label: 'Research', description: 'Structured analysis & fact-checking workspace.' },
  { id: 'business', label: 'Business', description: 'Agency ops, planning & client strategy workspace.' },
  { id: 'writing', label: 'Writing', description: 'Drafting, editing & tone-focused workspace.' },
  { id: 'general', label: 'General', description: 'Clean single-topic task workspace.' },
];

export interface Conversation {
  id: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  projectId: string | null;
  agentModeUsed: boolean;
  workspaceType?: WorkspaceType;
  focusCategory?: FocusCategory | null;
  isPinned?: boolean;
  pinnedAt?: string | null;
  isArchived?: boolean;
  archivedAt?: string | null;
  isLocked?: boolean;
  lockedAt?: string | null;
  messageCount?: number;
  messages: ChatMessage[];
}

export interface PrivacySessionState {
  id: string;
  startedAt: string;
  messages: ChatMessage[];
}

export interface ProjectItem {
  id: string;
  name: string;
  description: string;
  createdAt: string;
  conversationCount?: number;
}

export interface ModelProviderPreference {
  id: string;
  name: string;
  providerType?: string;
  tier: 'free-local' | 'free-tier' | 'optional-paid';
  enabled: boolean;
  note: string;
  baseUrl?: string;
  defaultModel?: string;
  models?: string[];
  timeoutSeconds?: number;
  credentialRef?: string;
  isConfigured?: boolean;
  maskedKey?: string;
  credentialSource?: string;
  isCustom?: boolean;
  lastCheckedAt?: string | null;
  lastConnectedAt?: string | null;
  lastStatus?: string;
  lastError?: string;
}

export interface UserSettings {
  general: {
    displayName: string;
    organization: string;
    startupView: Exclude<NavSection, 'settings'>;
    sendOnEnter: boolean;
  };
  appearance: {
    theme: ThemeMode;
    fontScale: FontScale;
    density: DensityMode;
  };
  voice: {
    inputEnabled: boolean;
    outputEnabled?: boolean;
    language: string;
    autoDetectLanguage?: boolean;
    voiceId?: string;
    speechSpeed?: number;
    volume?: number;
    autoReadReplies: boolean;
    pushToTalk?: boolean;
    continuousMode?: boolean;
    wakeWordEnabled?: boolean;
    wakeWord?: string;
    computerCommandsEnabled?: boolean;
  };
  models: {
    preferLocalFirst: boolean;
    allowPaidWithoutPrompt: false;
    providers: ModelProviderPreference[];
  };
  api: {
    backendBaseUrl: string;
    ollamaBaseUrl: string;
  };
  security: {
    requireApprovalForPaidApis: boolean;
    requireApprovalForFileWrites: boolean;
    computerControlEnabled: boolean;
    localOnlyPrivacyMode: boolean;
  };
  routing: {
    autoRouting: boolean;
    preferredProviderId: string;
    freeOnlyMode: boolean;
    paidApiPermission: boolean;
    fallbackEnabled: boolean;
    maxFallbacks: number;
    multiModelCollaboration: boolean;
    showRoutingDetails: boolean;
  };
  memory?: {
    enabled: boolean;
    autoSuggest: boolean;
    allowProjectMemory: boolean;
    allowConversationContinuity: boolean;
    allowInPrivacySession: boolean;
    maxRetrievedItems: number;
    maxContextTokens: number;
    semanticSearchEnabled: boolean;
  };
}
