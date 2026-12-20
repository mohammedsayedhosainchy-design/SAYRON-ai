import { useEffect, useState } from 'react';
import {
  Archive,
  Brain,
  Check,
  CheckCircle2,
  Copy,
  Cpu,
  Eye,
  EyeOff,
  Globe,
  Info,
  KeyRound,
  Loader2,
  Mic,
  Monitor,
  Palette,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  RotateCcw,
  Shield,
  SlidersHorizontal,
  Smartphone,
  Trash2,
  XCircle,
} from 'lucide-react';
import { sayronApi } from '../services/api';
import { buildOfflineModelReference, formatFileSize } from '../services/storage';
import {
  listAvailableVoices,
  requestMicrophonePermission,
  type AvailableVoice,
} from '../services/voiceEngine';
import { MemoryManagementPanel } from './MemoryManagementPanel';
import type {
  BackendBackupRecord,
  BrowserSessionInfo,
  ComputerPermissionKey,
  ComputerStatusResponse,
  CredentialStorageInfo,
  DesktopRuntimeInfo,
  FileIntelCapabilities,
  HealthResponse,
  MediaCapabilities,
  ModelRegistryEntry,
  ModuleDescriptor,
  PreviewCredentialStorageInfo,
  PreviewProviderRecord,
  ProviderHealthResult,
  RoutingStatusResponse,
  SystemInfoResponse,
  VoiceStatusResponse,
} from '../types/api';
import type {
  DensityMode,
  FontScale,
  ModelProviderPreference,
  ProjectItem,
  SettingsSection,
  ThemeMode,
  UserSettings,
} from '../types/app';

interface SettingsViewProps {
  sidebarOpen: boolean;
  onOpenSidebar: () => void;
  activeSection: SettingsSection;
  onSelectSection: (section: SettingsSection) => void;
  settings: UserSettings;
  onUpdateSettings: (next: UserSettings) => void;
  projects?: ProjectItem[];
  conversationCount: number;
  onClearAllConversations: () => void;
  // Stage 1 live diagnostics
  backendStatus: 'checking' | 'connected' | 'offline';
  backendError: string | null;
  health: HealthResponse | null;
  systemInfo: SystemInfoResponse | null;
  desktopInfo: DesktopRuntimeInfo | null;
  modules: ModuleDescriptor[];
  modulesFromBackend: boolean;
  runningInTauri: boolean;
  onRefreshSystemInfo: () => void;
  backups: BackendBackupRecord[];
  backupBusy: boolean;
  backupMessage: string | null;
  onCreateBackup: () => void;
  onRestoreBackup: (filename: string) => void;
  // Stage 5 multi-model & OS credential management
  credentialStorage: CredentialStorageInfo | null;
  modelRegistry: ModelRegistryEntry[];
  // Stage 6 intelligent model router status (passive, zero extra probes)
  routingStatus: RoutingStatusResponse | null;
  onRefreshRoutingStatus?: () => void;
  onSaveProviderConfig: (
    providerId: string,
    patch: {
      base_url?: string;
      default_model?: string;
      models?: string[];
      enabled?: boolean;
      timeout_seconds?: number;
    },
  ) => Promise<void>;
  onCreateCustomProvider: (payload: {
    name: string;
    base_url: string;
    default_model: string;
    models?: string[];
    tier?: 'free-local' | 'free-tier' | 'optional-paid';
    note?: string;
  }) => Promise<void>;
  onDeleteCustomProvider: (providerId: string) => Promise<void>;
  onSaveProviderCredential: (providerId: string, apiKey: string) => Promise<string>;
  onDeleteProviderCredential: (providerId: string) => Promise<void>;
  onTestProvider: (providerId: string) => Promise<ProviderHealthResult>;
  // Separate cloud Preview provider inspection & testing (never mixed with Windows CredentialStore)
  previewServerStatus: 'checking' | 'connected' | 'offline';
  previewCredentialStorage: PreviewCredentialStorageInfo | null;
  previewProviders: PreviewProviderRecord[];
  previewPaidApisEnabled: boolean;
  onRefreshPreviewProviders: () => Promise<void>;
  onTestPreviewProvider: (providerId: string) => Promise<ProviderHealthResult>;
  // Stage 10 Browser Automation controls (contextual advanced config inside Settings)
  browserSession?: BrowserSessionInfo | null;
  browserPendingApprovalsCount?: number;
  browserHistoryCount?: number;
  browserBusy?: boolean;
  browserError?: string | null;
  onLaunchBrowser?: (headless: boolean) => void;
  onCloseBrowser?: () => void;
  onStopBrowser?: () => void;
  onResetBrowserStop?: () => void;
  onRefreshBrowserStatus?: () => void;
  // Stage 8 Computer Operator controls (consolidated inside Permissions & Security)
  computerStatus?: ComputerStatusResponse | null;
  computerBusy?: boolean;
  computerError?: string | null;
  onConnectComputer?: () => void;
  onDisconnectComputer?: () => void;
  onToggleComputerPermission?: (key: ComputerPermissionKey, value: boolean) => void;
  onEmergencyStopComputer?: () => void;
  onResetComputerEmergencyStop?: () => void;
  onRefreshComputerStatus?: () => void;
}

const SECTIONS: Array<{
  id: SettingsSection;
  label: string;
  icon: typeof SlidersHorizontal;
}> = [
  { id: 'general', label: 'General', icon: SlidersHorizontal },
  { id: 'appearance', label: 'Appearance', icon: Palette },
  { id: 'voice', label: 'Voice Assistant', icon: Mic },
  { id: 'memory', label: 'Memory Management', icon: Brain },
  { id: 'models', label: 'AI Models', icon: Cpu },
  { id: 'api', label: 'API Configuration', icon: KeyRound },
  { id: 'security', label: 'Permissions & Security', icon: Shield },
  { id: 'system', label: 'System Information', icon: Info },
];

function SettingRow({
  label,
  description,
  children,
}: {
  label: string;
  description: string;
  children: React.ReactNode;
}) {
  return (
    <div className="py-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
      <div className="space-y-0.5 max-w-md">
        <div className="text-sm font-medium text-ink">{label}</div>
        <p className="text-xs text-ink-secondary leading-relaxed">{description}</p>
      </div>
      <div className="w-full sm:w-auto sm:shrink-0">{children}</div>
    </div>
  );
}

function Toggle({
  checked,
  onChange,
  label,
  disabled = false,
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
      className={`w-10 h-5.5 rounded-full p-0.5 transition-colors flex items-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
        disabled ? 'opacity-45 cursor-not-allowed' : 'cursor-pointer'
      } ${
        checked
          ? 'bg-brand justify-end'
          : 'bg-line-strong justify-start hover:bg-ink-muted/60'
      }`}
    >
      <span className="w-4.5 h-4.5 rounded-full bg-white shadow-xs transition-transform" />
    </button>
  );
}

const OFFLINE_MESSAGE = 'Backend Offline — Run SAYRON Desktop to use this feature';

function BackendStatusNotice({
  backendStatus,
  backendBaseUrl,
  onRetry,
}: {
  backendStatus: 'checking' | 'connected' | 'offline';
  backendBaseUrl: string;
  onRetry: () => void;
}) {
  if (backendStatus === 'connected') return null;

  return (
    <div
      role="status"
      className="px-3.5 py-2.5 rounded-xl border border-amber-300/80 dark:border-amber-700/60 bg-amber-50/80 dark:bg-amber-950/35 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5 text-xs"
    >
      <div className="space-y-0.5 min-w-0">
        <div className="font-medium text-amber-900 dark:text-amber-200">
          {backendStatus === 'checking' ? 'Checking local FastAPI backend…' : OFFLINE_MESSAGE}
        </div>
        <p className="text-amber-800/80 dark:text-amber-300/80 font-mono truncate">
          {backendBaseUrl}
        </p>
      </div>
      <button
        type="button"
        onClick={onRetry}
        disabled={backendStatus === 'checking'}
        className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-amber-300 dark:border-amber-700 text-amber-900 dark:text-amber-100 hover:bg-amber-100/80 dark:hover:bg-amber-900/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-500/40 disabled:opacity-50 cursor-pointer shrink-0 self-start sm:self-center transition-colors"
      >
        <RefreshCw className={`w-3 h-3 ${backendStatus === 'checking' ? 'animate-spin' : ''}`} />
        Retry Connection
      </button>
    </div>
  );
}

export function SettingsView({
  sidebarOpen,
  onOpenSidebar,
  activeSection,
  onSelectSection,
  settings,
  onUpdateSettings,
  projects = [],
  conversationCount,
  onClearAllConversations,
  backendStatus,
  backendError,
  health,
  systemInfo,
  desktopInfo,
  modules,
  modulesFromBackend,
  runningInTauri,
  onRefreshSystemInfo,
  backups,
  backupBusy,
  backupMessage,
  onCreateBackup,
  onRestoreBackup,
  credentialStorage,
  modelRegistry,
  routingStatus,
  onRefreshRoutingStatus,
  onSaveProviderConfig,
  onCreateCustomProvider,
  onDeleteCustomProvider,
  onSaveProviderCredential,
  onDeleteProviderCredential,
  onTestProvider,
  previewServerStatus,
  previewCredentialStorage,
  previewProviders,
  previewPaidApisEnabled,
  onRefreshPreviewProviders,
  onTestPreviewProvider,
  browserSession = null,
  browserPendingApprovalsCount = 0,
  browserHistoryCount = 0,
  browserBusy = false,
  browserError = null,
  onLaunchBrowser,
  onCloseBrowser,
  onStopBrowser,
  onResetBrowserStop,
  onRefreshBrowserStatus,
  computerStatus = null,
  computerBusy = false,
  computerError = null,
  onConnectComputer,
  onDisconnectComputer,
  onToggleComputerPermission,
  onEmergencyStopComputer,
  onResetComputerEmergencyStop,
  onRefreshComputerStatus,
}: SettingsViewProps) {
  const [confirmClear, setConfirmClear] = useState(false);
  const [confirmRestoreName, setConfirmRestoreName] = useState<string | null>(null);

  // Ephemeral Stage 5 UI state (raw key drafts are cleared immediately on submit/unmount).
  const [expandedProviderId, setExpandedProviderId] = useState<string | null>(null);
  const [editBaseUrl, setEditBaseUrl] = useState('');
  const [editDefaultModel, setEditDefaultModel] = useState('');
  const [editExtraModels, setEditExtraModels] = useState('');
  const [editTimeout, setEditTimeout] = useState('90');
  const [savingProviderId, setSavingProviderId] = useState<string | null>(null);
  const [testingProviderId, setTestingProviderId] = useState<string | null>(null);
  const [providerFeedback, setProviderFeedback] = useState<
    Record<string, { ok: boolean; message: string; discovered?: string[]; checkedAt?: string }>
  >({});
  const [keyDrafts, setKeyDrafts] = useState<Record<string, string>>({});
  const [visibleKeyIds, setVisibleKeyIds] = useState<Record<string, boolean>>({});
  const [copiedEnvId, setCopiedEnvId] = useState<string | null>(null);
  const [keyBusyId, setKeyBusyId] = useState<string | null>(null);
  const [keyFeedback, setKeyFeedback] = useState<
    Record<string, { ok: boolean; message: string; discovered?: string[]; checkedAt?: string }>
  >({});
  const [refreshingPreview, setRefreshingPreview] = useState(false);
  const [showAddCustom, setShowAddCustom] = useState(false);
  const [customName, setCustomName] = useState('');
  const [customUrl, setCustomUrl] = useState('');
  const [customModel, setCustomModel] = useState('');
  const [customModels, setCustomModels] = useState('');
  const [customTier, setCustomTier] = useState<'free-local' | 'free-tier' | 'optional-paid'>('optional-paid');
  const [customNote, setCustomNote] = useState('');
  const [customBusy, setCustomBusy] = useState(false);
  const [customError, setCustomError] = useState<string | null>(null);

  // Always wipe in-memory key drafts when leaving Settings.
  useEffect(() => {
    return () => {
      setKeyDrafts({});
      setVisibleKeyIds({});
    };
  }, []);

  const backendOnline = backendStatus === 'connected';
  const previewAvailable = !backendOnline && previewServerStatus === 'connected';
  const previewProviderMap = new Map<string, PreviewProviderRecord>(
    previewProviders.map((p) => [p.id, p]),
  );
  const displayedModels = backendOnline
    ? modelRegistry
    : buildOfflineModelReference(settings.models.providers);

  const formatProviderStatus = (p: ModelProviderPreference): string => {
    if (!backendOnline) return p.enabled ? 'Backend offline' : 'Disabled (offline)';
    if (!p.enabled) return 'Disabled';
    if (!p.isConfigured) return 'Not configured';
    const st = p.lastStatus || 'untested';
    const labels: Record<string, string> = {
      connected: 'Connected',
      auth_error: 'Auth error',
      rate_limited: 'Rate limited',
      timeout: 'Timeout',
      unreachable: 'Unreachable',
      blocked_paid: 'Blocked (paid)',
      blocked_privacy: 'Blocked (local-only)',
      error: 'Error',
      not_configured: 'Not configured',
      untested: 'Configured (untested)',
    };
    return labels[st] ?? 'Configured (untested)';
  };

  const openProviderEditor = (p: ModelProviderPreference) => {
    if (expandedProviderId === p.id) {
      setExpandedProviderId(null);
      return;
    }
    setExpandedProviderId(p.id);
    setEditBaseUrl(p.baseUrl || '');
    setEditDefaultModel(p.defaultModel || '');
    const extras = (p.models ?? []).filter((m) => m !== p.defaultModel);
    setEditExtraModels(extras.join(', '));
    setEditTimeout(String(p.timeoutSeconds ?? 90));
  };

  const submitProviderConfig = (providerId: string) => {
    if (!backendOnline) {
      setProviderFeedback((prev) => ({
        ...prev,
        [providerId]: { ok: false, message: OFFLINE_MESSAGE },
      }));
      return;
    }
    setSavingProviderId(providerId);
    const parsedModels = [
      editDefaultModel.trim(),
      ...editExtraModels
        .split(',')
        .map((m) => m.trim())
        .filter(Boolean),
    ].filter((m, idx, arr) => m.length > 0 && arr.indexOf(m) === idx);
    const parsedTimeout = Number(editTimeout);
    void onSaveProviderConfig(providerId, {
      base_url: editBaseUrl.trim(),
      default_model: editDefaultModel.trim(),
      models: parsedModels,
      timeout_seconds: Number.isFinite(parsedTimeout) ? parsedTimeout : 90,
    })
      .then(() => {
        setProviderFeedback((prev) => ({
          ...prev,
          [providerId]: { ok: true, message: 'Configuration saved to SQLite.' },
        }));
      })
      .catch((err) => {
        setProviderFeedback((prev) => ({
          ...prev,
          [providerId]: {
            ok: false,
            message: err instanceof Error ? err.message : 'Failed to save provider settings.',
          },
        }));
      })
      .finally(() => setSavingProviderId(null));
  };

  const runProviderTest = (providerId: string, surface: 'models' | 'api' = 'models') => {
    const writeFeedback = (entry: {
      ok: boolean;
      message: string;
      discovered?: string[];
      checkedAt?: string;
    }) => {
      if (surface === 'api') {
        setKeyFeedback((prev) => ({
          ...prev,
          [providerId]: entry,
        }));
      } else {
        setProviderFeedback((prev) => ({
          ...prev,
          [providerId]: entry,
        }));
      }
    };

    const usePreviewTest = !backendOnline && previewAvailable && previewProviderMap.has(providerId);
    if (!backendOnline && !usePreviewTest) {
      writeFeedback({ ok: false, message: OFFLINE_MESSAGE });
      return;
    }

    setTestingProviderId(providerId);
    const runner = usePreviewTest ? onTestPreviewProvider(providerId) : onTestProvider(providerId);
    void runner
      .then((res) => {
        writeFeedback({
          ok: res.ok,
          message: res.message,
          discovered: res.discovered_models,
          checkedAt: res.checked_at,
        });
      })
      .catch((err) => {
        writeFeedback({
          ok: false,
          message: err instanceof Error ? err.message : 'Connection test failed.',
        });
      })
      .finally(() => setTestingProviderId(null));
  };

  const handleCopyEnvVar = (providerId: string, envVar: string) => {
    if (!envVar || !navigator.clipboard) return;
    void navigator.clipboard
      .writeText(envVar)
      .then(() => {
        setCopiedEnvId(providerId);
        window.setTimeout(() => {
          setCopiedEnvId((curr) => (curr === providerId ? null : curr));
        }, 1600);
      })
      .catch(() => {});
  };

  const handleRefreshPreview = () => {
    setRefreshingPreview(true);
    void onRefreshPreviewProviders().finally(() => setRefreshingPreview(false));
  };

  const submitCredential = (providerId: string, isUpdate: boolean) => {
    if (!backendOnline) {
      setKeyDrafts((prev) => ({ ...prev, [providerId]: '' }));
      setKeyFeedback((prev) => ({
        ...prev,
        [providerId]: { ok: false, message: OFFLINE_MESSAGE },
      }));
      return;
    }
    const rawKey = (keyDrafts[providerId] ?? '').trim();
    if (!rawKey) return;
    // Clear draft from memory immediately before async network request settles.
    setKeyDrafts((prev) => ({ ...prev, [providerId]: '' }));
    setKeyBusyId(providerId);
    void onSaveProviderCredential(providerId, rawKey)
      .then((masked) => {
        setKeyFeedback((prev) => ({
          ...prev,
          [providerId]: {
            ok: true,
            message: `${isUpdate ? 'Updated' : 'Saved'} securely (${masked}). Test connection to verify.`,
          },
        }));
      })
      .catch((err) => {
        setKeyFeedback((prev) => ({
          ...prev,
          [providerId]: {
            ok: false,
            message: err instanceof Error ? err.message : 'Could not store API key.',
          },
        }));
      })
      .finally(() => setKeyBusyId(null));
  };

  const removeCredential = (providerId: string) => {
    if (!backendOnline) {
      setKeyFeedback((prev) => ({
        ...prev,
        [providerId]: { ok: false, message: OFFLINE_MESSAGE },
      }));
      return;
    }
    setKeyBusyId(providerId);
    void onDeleteProviderCredential(providerId)
      .then(() => {
        setKeyFeedback((prev) => ({
          ...prev,
          [providerId]: { ok: true, message: 'Removed stored API key.' },
        }));
      })
      .catch((err) => {
        setKeyFeedback((prev) => ({
          ...prev,
          [providerId]: {
            ok: false,
            message: err instanceof Error ? err.message : 'Could not remove API key.',
          },
        }));
      })
      .finally(() => setKeyBusyId(null));
  };

  const submitCustomProvider = (e: React.FormEvent) => {
    e.preventDefault();
    setCustomError(null);
    if (!backendOnline) {
      setCustomError(OFFLINE_MESSAGE);
      return;
    }
    if (!customName.trim() || !customUrl.trim() || !customModel.trim()) {
      setCustomError('Name, base URL, and default model are required.');
      return;
    }
    setCustomBusy(true);
    const extras = customModels
      .split(',')
      .map((m) => m.trim())
      .filter(Boolean);
    void onCreateCustomProvider({
      name: customName.trim(),
      base_url: customUrl.trim(),
      default_model: customModel.trim(),
      models: [customModel.trim(), ...extras],
      tier: customTier,
      note: customNote.trim(),
    })
      .then(() => {
        setCustomName('');
        setCustomUrl('');
        setCustomModel('');
        setCustomModels('');
        setCustomNote('');
        setCustomTier('optional-paid');
        setShowAddCustom(false);
      })
      .catch((err) => {
        setCustomError(err instanceof Error ? err.message : 'Could not add custom endpoint.');
      })
      .finally(() => setCustomBusy(false));
  };

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full bg-app text-ink">
      <header className="h-14 px-4 sm:px-6 flex items-center justify-between gap-4 bg-surface border-b border-line shrink-0">
        <div className="flex items-center gap-3 min-w-0">
          {!sidebarOpen && (
            <button
              type="button"
              onClick={onOpenSidebar}
              title="Open sidebar (Ctrl+B)"
              aria-label="Open sidebar"
              className="p-1.5 rounded-lg text-ink-muted hover:text-ink hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] transition-colors cursor-pointer shrink-0"
            >
              <PanelLeftOpen className="w-4 h-4" />
            </button>
          )}
          <h1 className="text-sm font-semibold tracking-tight text-ink">Settings</h1>
        </div>

        <span className="hidden sm:inline text-xs text-ink-muted whitespace-nowrap">
          {previewAvailable ? 'Preview mode · separate from Windows PC' : 'Saved automatically on this PC'}
        </span>
      </header>

      <div className="flex-1 flex flex-col md:flex-row min-h-0 overflow-hidden">
        {/* Settings section nav */}
        <nav
          aria-label="Settings sections"
          className="md:w-56 shrink-0 border-b md:border-b-0 md:border-r border-line p-3 flex md:flex-col gap-1 overflow-x-auto md:overflow-y-auto bg-sidebar"
        >
          {SECTIONS.map((section) => {
            const Icon = section.icon;
            const active = activeSection === section.id;
            return (
              <button
                key={section.id}
                type="button"
                onClick={() => onSelectSection(section.id)}
                className={`flex items-center gap-2.5 px-3 py-2.5 md:py-2 min-h-[40px] md:min-h-0 text-xs rounded-lg transition-colors cursor-pointer whitespace-nowrap shrink-0 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                  active
                    ? 'bg-brand-soft text-brand-soft-text font-medium'
                    : 'text-ink-secondary hover:bg-surface-hover hover:text-ink'
                }`}
              >
                <Icon
                  className={`w-3.5 h-3.5 shrink-0 ${
                    active ? 'text-brand-soft-text' : 'text-ink-muted'
                  }`}
                />
                <span>{section.label}</span>
              </button>
            );
          })}
        </nav>

        {/* Active settings panel */}
        <div className="flex-1 overflow-y-auto px-4 sm:px-8 py-5 sm:py-6">
          <div className="max-w-2xl space-y-6">
            {activeSection === 'general' && (
              <div>
                <h2 className="text-lg font-semibold tracking-tight text-ink mb-1">General</h2>
                <p className="text-xs text-ink-secondary mb-4">
                  Identity and default desktop behavior.
                </p>

                <div className="divide-y divide-line border-t border-b border-line">
                  <SettingRow
                    label="Display name"
                    description="Shown at the bottom of your sidebar."
                  >
                    <input
                      type="text"
                      value={settings.general.displayName}
                      onChange={(e) =>
                        onUpdateSettings({
                          ...settings,
                          general: { ...settings.general, displayName: e.target.value },
                        })
                      }
                      className="sayron-input w-56 px-3 py-1.5 text-xs"
                    />
                  </SettingRow>

                  <SettingRow
                    label="Workspace / Agency"
                    description="Default label for your SAYRON desktop."
                  >
                    <input
                      type="text"
                      value={settings.general.organization}
                      onChange={(e) =>
                        onUpdateSettings({
                          ...settings,
                          general: { ...settings.general, organization: e.target.value },
                        })
                      }
                      className="sayron-input w-56 px-3 py-1.5 text-xs"
                    />
                  </SettingRow>

                  <SettingRow
                    label="Send message on Enter"
                    description="Use Shift + Enter to add a new line."
                  >
                    <Toggle
                      checked={settings.general.sendOnEnter}
                      onChange={(sendOnEnter) =>
                        onUpdateSettings({
                          ...settings,
                          general: { ...settings.general, sendOnEnter },
                        })
                      }
                      label="Send message on Enter"
                    />
                  </SettingRow>

                  <SettingRow
                    label="Clear local conversation history"
                    description={`Currently storing ${conversationCount} saved conversation${conversationCount === 1 ? '' : 's'} on this PC.`}
                  >
                    {!confirmClear ? (
                      <button
                        type="button"
                        disabled={conversationCount === 0}
                        onClick={() => setConfirmClear(true)}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-line bg-surface text-ink-secondary hover:border-rose-400/70 hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-50/70 dark:hover:bg-rose-950/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500/35 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer transition-colors"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                        Clear history
                      </button>
                    ) : (
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => setConfirmClear(false)}
                          className="btn-outline px-2.5 py-1.5 text-xs cursor-pointer"
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            onClearAllConversations();
                            setConfirmClear(false);
                          }}
                          className="px-2.5 py-1.5 text-xs font-medium rounded-lg bg-rose-600 text-white hover:bg-rose-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500/40 cursor-pointer transition-colors"
                        >
                          Confirm delete
                        </button>
                      </div>
                    )}
                  </SettingRow>
                </div>
              </div>
            )}

            {activeSection === 'appearance' && (
              <div>
                <h2 className="text-lg font-semibold tracking-tight text-ink mb-1">Appearance</h2>
                <p className="text-xs text-ink-secondary mb-4">
                  Theme and readability preferences saved locally.
                </p>

                <div className="divide-y divide-line border-t border-b border-line">
                  <SettingRow
                    label="Theme"
                    description="Choose Light, Dark, or follow Windows system appearance."
                  >
                    <div className="inline-flex p-1 rounded-lg bg-surface-muted border border-line">
                      {(['light', 'dark', 'system'] as ThemeMode[]).map((mode) => (
                        <button
                          key={mode}
                          type="button"
                          onClick={() =>
                            onUpdateSettings({
                              ...settings,
                              appearance: { ...settings.appearance, theme: mode },
                            })
                          }
                          className={`px-3 py-1 text-xs font-medium rounded-md capitalize transition-colors cursor-pointer whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                            settings.appearance.theme === mode
                              ? 'bg-brand-soft text-brand-soft-text shadow-xs'
                              : 'text-ink-secondary hover:text-ink'
                          }`}
                        >
                          {mode}
                        </button>
                      ))}
                    </div>
                  </SettingRow>

                  <SettingRow
                    label="Message text size"
                    description="Adjust conversation font size for desktop monitors."
                  >
                    <div className="inline-flex p-1 rounded-lg bg-surface-muted border border-line">
                      {(['small', 'default', 'large'] as FontScale[]).map((scale) => (
                        <button
                          key={scale}
                          type="button"
                          onClick={() =>
                            onUpdateSettings({
                              ...settings,
                              appearance: { ...settings.appearance, fontScale: scale },
                            })
                          }
                          className={`px-3 py-1 text-xs font-medium rounded-md capitalize transition-colors cursor-pointer whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                            settings.appearance.fontScale === scale
                              ? 'bg-brand-soft text-brand-soft-text shadow-xs'
                              : 'text-ink-secondary hover:text-ink'
                          }`}
                        >
                          {scale}
                        </button>
                      ))}
                    </div>
                  </SettingRow>

                  <SettingRow
                    label="Layout density"
                    description="Switch between comfortable and compact spacing."
                  >
                    <div className="inline-flex p-1 rounded-lg bg-surface-muted border border-line">
                      {(['comfortable', 'compact'] as DensityMode[]).map((density) => (
                        <button
                          key={density}
                          type="button"
                          onClick={() =>
                            onUpdateSettings({
                              ...settings,
                              appearance: { ...settings.appearance, density },
                            })
                          }
                          className={`px-3 py-1 text-xs font-medium rounded-md capitalize transition-colors cursor-pointer whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                            settings.appearance.density === density
                              ? 'bg-brand-soft text-brand-soft-text shadow-xs'
                              : 'text-ink-secondary hover:text-ink'
                          }`}
                        >
                          {density}
                        </button>
                      ))}
                    </div>
                  </SettingRow>
                </div>
              </div>
            )}

            {activeSection === 'voice' && (
              <VoiceSettingsPanel
                settings={settings}
                onUpdateSettings={onUpdateSettings}
                backendStatus={backendStatus}
                backendBaseUrl={settings.api.backendBaseUrl}
              />
            )}

            {activeSection === 'memory' && (
              <MemoryManagementPanel
                settings={settings}
                onUpdateSettings={onUpdateSettings}
                projects={projects}
                backendStatus={backendStatus}
                backendBaseUrl={settings.api.backendBaseUrl}
              />
            )}

            {activeSection === 'models' && (
              <div className="space-y-6">
                <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
                  <div>
                    <h2 className="text-lg font-semibold tracking-tight text-ink mb-1">AI Models</h2>
                    <p className="text-xs text-ink-secondary">
                      Configure providers, models, and intelligent free-first routing. Normal chat
                      keeps model names hidden unless technical routing details are enabled below.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setShowAddCustom((prev) => !prev)}
                    className="btn-secondary inline-flex items-center justify-center gap-1.5 px-3 py-2 sm:py-1.5 min-h-[40px] sm:min-h-0 text-xs cursor-pointer shrink-0 w-full sm:w-auto"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    Add endpoint
                  </button>
                </div>

                <BackendStatusNotice
                  backendStatus={backendStatus}
                  backendBaseUrl={settings.api.backendBaseUrl}
                  onRetry={onRefreshSystemInfo}
                />

                {showAddCustom && (
                  <form
                    onSubmit={submitCustomProvider}
                    className="p-4 rounded-xl border border-line bg-surface space-y-3 text-xs"
                  >
                    <div className="font-medium text-ink">
                      Add Custom OpenAI-Compatible Endpoint
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <label className="space-y-1">
                        <span className="text-ink-secondary">Display name</span>
                        <input
                          type="text"
                          value={customName}
                          onChange={(e) => setCustomName(e.target.value)}
                          placeholder="e.g. LM Studio (Llama)"
                          className="sayron-input w-full px-3 py-1.5"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-ink-secondary">Base URL</span>
                        <input
                          type="text"
                          value={customUrl}
                          onChange={(e) => setCustomUrl(e.target.value)}
                          placeholder="http://127.0.0.1:1234/v1"
                          className="sayron-input w-full px-3 py-1.5 font-mono"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-ink-secondary">Default model ID</span>
                        <input
                          type="text"
                          value={customModel}
                          onChange={(e) => setCustomModel(e.target.value)}
                          placeholder="e.g. llama-3.2-3b-instruct"
                          className="sayron-input w-full px-3 py-1.5 font-mono"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-ink-secondary">Tier / billing gate</span>
                        <select
                          value={customTier}
                          onChange={(e) =>
                            setCustomTier(
                              e.target.value as 'free-local' | 'free-tier' | 'optional-paid',
                            )
                          }
                          className="sayron-input w-full px-3 py-1.5"
                        >
                          <option value="optional-paid">Optional paid (blocked by default)</option>
                          <option value="free-tier">Free tier (quota limits apply)</option>
                          <option value="free-local">Free local (no API billing)</option>
                        </select>
                      </label>
                    </div>
                    <label className="block space-y-1">
                      <span className="text-ink-secondary">
                        Additional model IDs (comma-separated, optional)
                      </span>
                      <input
                        type="text"
                        value={customModels}
                        onChange={(e) => setCustomModels(e.target.value)}
                        placeholder="model-a, model-b"
                        className="sayron-input w-full px-3 py-1.5 font-mono"
                      />
                    </label>
                    <label className="block space-y-1">
                      <span className="text-ink-secondary">Note (optional)</span>
                      <input
                        type="text"
                        value={customNote}
                        onChange={(e) => setCustomNote(e.target.value)}
                        placeholder="Local inference server or third-party OpenAI-compatible gateway"
                        className="sayron-input w-full px-3 py-1.5"
                      />
                    </label>
                    {customError && (
                      <p className="text-rose-600 dark:text-rose-400">{customError}</p>
                    )}
                    <div className="flex items-center justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setShowAddCustom(false);
                          setCustomError(null);
                        }}
                        className="btn-outline px-3 py-1.5 cursor-pointer"
                      >
                        Cancel
                      </button>
                      <button
                        type="submit"
                        disabled={!backendOnline || customBusy}
                        title={!backendOnline ? OFFLINE_MESSAGE : undefined}
                        className="btn-primary px-3 py-1.5 cursor-pointer"
                      >
                        {customBusy ? 'Saving…' : 'Add endpoint'}
                      </button>
                    </div>
                  </form>
                )}

                {/* Stage 6 — Intelligent Model Router Controls */}
                <section
                  aria-labelledby="routing-settings-heading"
                  className="p-4 sm:p-5 rounded-xl border border-line bg-surface space-y-1"
                >
                  <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 pb-2 border-b border-line">
                    <div>
                      <h3 id="routing-settings-heading" className="text-sm font-semibold text-ink">
                        Intelligent Model Routing
                      </h3>
                      <p className="text-xs text-ink-secondary">
                        Free-first task classification, automatic fallback, and optional multi-model review.
                      </p>
                    </div>
                    {backendOnline && onRefreshRoutingStatus && (
                      <button
                        type="button"
                        onClick={onRefreshRoutingStatus}
                        className="btn-outline inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs cursor-pointer self-start sm:self-center shrink-0"
                      >
                        <RefreshCw className="w-3 h-3" />
                        Refresh health
                      </button>
                    )}
                  </div>

                  <div className="divide-y divide-line">
                    <SettingRow
                      label="Automatic routing"
                      description="Classify each prompt and pick the best available model automatically."
                    >
                      <Toggle
                        checked={settings.routing.autoRouting}
                        onChange={(autoRouting) =>
                          onUpdateSettings({
                            ...settings,
                            routing: { ...settings.routing, autoRouting },
                          })
                        }
                        label="Automatic routing"
                      />
                    </SettingRow>

                    <SettingRow
                      label="Preferred provider"
                      description="Optional tie-breaker when multiple eligible free models are ready."
                    >
                      <select
                        value={settings.routing.preferredProviderId}
                        onChange={(e) =>
                          onUpdateSettings({
                            ...settings,
                            routing: {
                              ...settings.routing,
                              preferredProviderId: e.target.value,
                            },
                          })
                        }
                        className="sayron-input w-full sm:w-52 px-3 py-1.5 text-xs"
                      >
                        <option value="">Auto (no preference)</option>
                        {settings.models.providers.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.name}
                          </option>
                        ))}
                      </select>
                    </SettingRow>

                    <SettingRow
                      label="Free-only mode"
                      description="Never route to paid APIs. Recommended default for zero surprise billing."
                    >
                      <Toggle
                        checked={settings.routing.freeOnlyMode}
                        onChange={(freeOnlyMode) =>
                          onUpdateSettings({
                            ...settings,
                            routing: {
                              ...settings.routing,
                              freeOnlyMode,
                              paidApiPermission: freeOnlyMode
                                ? false
                                : settings.routing.paidApiPermission,
                            },
                          })
                        }
                        label="Free-only mode"
                      />
                    </SettingRow>

                    <SettingRow
                      label="Allow paid APIs (explicit permission)"
                      description={
                        routingStatus && !routingStatus.allow_paid_apis
                          ? 'Locked by backend (SAYRON_ALLOW_PAID_APIS=false). Paid APIs remain blocked even if toggled.'
                          : 'Allow paid providers only when Free-only mode is off and no free model is preferred.'
                      }
                    >
                      <Toggle
                        checked={settings.routing.paidApiPermission}
                        disabled={settings.routing.freeOnlyMode}
                        onChange={(paidApiPermission) =>
                          onUpdateSettings({
                            ...settings,
                            routing: { ...settings.routing, paidApiPermission },
                          })
                        }
                        label="Allow paid APIs with explicit permission"
                      />
                    </SettingRow>

                    <SettingRow
                      label="Automatic fallback"
                      description="If a provider fails, times out, or hits a rate limit, safely try the next eligible model."
                    >
                      <div className="flex items-center gap-3">
                        <select
                          aria-label="Maximum fallback attempts"
                          value={settings.routing.maxFallbacks}
                          disabled={!settings.routing.fallbackEnabled}
                          onChange={(e) =>
                            onUpdateSettings({
                              ...settings,
                              routing: {
                                ...settings.routing,
                                maxFallbacks: Math.max(0, Math.min(5, Number(e.target.value) || 0)),
                              },
                            })
                          }
                          className="sayron-input w-24 px-2 py-1 text-xs disabled:opacity-45"
                        >
                          {[0, 1, 2, 3, 4, 5].map((n) => (
                            <option key={n} value={n}>
                              Max {n}
                            </option>
                          ))}
                        </select>
                        <Toggle
                          checked={settings.routing.fallbackEnabled}
                          onChange={(fallbackEnabled) =>
                            onUpdateSettings({
                              ...settings,
                              routing: { ...settings.routing, fallbackEnabled },
                            })
                          }
                          label="Automatic fallback"
                        />
                      </div>
                    </SettingRow>

                    <SettingRow
                      label="Multi-model collaboration"
                      description="On complex or Agent Mode tasks, have a second distinct free model review the draft before replying."
                    >
                      <Toggle
                        checked={settings.routing.multiModelCollaboration}
                        onChange={(multiModelCollaboration) =>
                          onUpdateSettings({
                            ...settings,
                            routing: { ...settings.routing, multiModelCollaboration },
                          })
                        }
                        label="Multi-model collaboration"
                      />
                    </SettingRow>

                    <SettingRow
                      label="Show technical routing details in chat"
                      description="Keep model names hidden in normal chat by default. Enable to inspect routing decisions per message."
                    >
                      <Toggle
                        checked={settings.routing.showRoutingDetails}
                        onChange={(showRoutingDetails) =>
                          onUpdateSettings({
                            ...settings,
                            routing: { ...settings.routing, showRoutingDetails },
                          })
                        }
                        label="Show technical routing details in chat"
                      />
                    </SettingRow>
                  </div>

                  {backendOnline && routingStatus && routingStatus.providers.length > 0 && (
                    <div className="pt-3 border-t border-line space-y-2">
                      <div className="text-xs font-medium text-ink">
                        Passive Provider Health Monitor
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                        {routingStatus.providers.map((hp) => {
                          const stateColor = !hp.available
                            ? 'text-rose-600 dark:text-rose-400'
                            : hp.state === 'healthy'
                            ? 'text-[#087F5B] dark:text-[#66D1A8]'
                            : hp.state.startsWith('degraded_')
                            ? 'text-amber-700 dark:text-amber-300'
                            : 'text-ink-muted';
                          return (
                            <div
                              key={hp.provider_id}
                              className="p-2.5 rounded-lg border border-line bg-surface-muted text-xs space-y-1"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-medium text-ink truncate">
                                  {hp.display_name}
                                </span>
                                <span className={`font-mono text-[10px] shrink-0 ${stateColor}`}>
                                  {hp.state}
                                </span>
                              </div>
                              <div className="flex items-center justify-between gap-2 text-[11px] text-ink-muted font-mono">
                                <span>
                                  {hp.total_successes} ok · {hp.total_failures} fail
                                  {hp.rate_limit_hits > 0 ? ` · ${hp.rate_limit_hits} 429` : ''}
                                </span>
                                <span>
                                  {hp.avg_latency_ms !== null
                                    ? `${Math.round(hp.avg_latency_ms)} ms`
                                    : hp.cooldown_seconds_remaining > 0
                                    ? `${hp.cooldown_seconds_remaining}s wait`
                                    : '—'}
                                </span>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </section>

                <div className="divide-y divide-line border-t border-b border-line">
                  <SettingRow
                    label="Prefer free & local models first"
                    description="Prioritize local Ollama and free-tier APIs before any paid fallback."
                  >
                    <Toggle
                      checked={settings.models.preferLocalFirst}
                      onChange={(preferLocalFirst) =>
                        onUpdateSettings({
                          ...settings,
                          models: { ...settings.models, preferLocalFirst },
                        })
                      }
                      label="Prefer free and local models first"
                    />
                  </SettingRow>

                  {settings.models.providers.map((provider) => {
                    const expanded = expandedProviderId === provider.id;
                    const fb = providerFeedback[provider.id];
                    const statusLabel = formatProviderStatus(provider);
                    const isConnected = provider.enabled && provider.isConfigured && provider.lastStatus === 'connected';
                    return (
                      <div key={provider.id} className="py-4 space-y-3">
                        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                          <div className="space-y-0.5 max-w-md min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-sm font-medium text-ink">
                                {provider.name}
                              </span>
                              <span
                                className={`font-mono text-[11px] ${
                                  isConnected
                                    ? 'text-[#087F5B] dark:text-[#66D1A8]'
                                    : 'text-ink-muted'
                                }`}
                              >
                                {statusLabel}
                              </span>
                            </div>
                            <p className="text-xs text-ink-secondary leading-relaxed">
                              {provider.note}
                              {provider.defaultModel ? ` · Default: ${provider.defaultModel}` : ''}
                            </p>
                            {backendOnline && provider.lastConnectedAt && (
                              <p className="text-[11px] text-ink-muted font-mono tabular-nums">
                                Last connected: {new Date(provider.lastConnectedAt).toLocaleString()}
                              </p>
                            )}
                          </div>

                          <div className="flex items-center gap-2 shrink-0">
                            <button
                              type="button"
                              disabled={testingProviderId === provider.id}
                              onClick={() => runProviderTest(provider.id, 'models')}
                              title={!backendOnline ? OFFLINE_MESSAGE : 'Test connection'}
                              className={`btn-outline inline-flex items-center gap-1 px-2.5 py-1.5 text-xs cursor-pointer ${
                                !backendOnline ? 'opacity-65' : ''
                              }`}
                            >
                              {testingProviderId === provider.id && (
                                <Loader2 className="w-3 h-3 animate-spin" />
                              )}
                              Test Connection
                            </button>
                            <button
                              type="button"
                              onClick={() => openProviderEditor(provider)}
                              className={`${
                                expanded ? 'btn-secondary' : 'btn-outline'
                              } px-2.5 py-1.5 text-xs cursor-pointer`}
                            >
                              {expanded ? 'Close' : 'Configure'}
                            </button>
                            <Toggle
                              checked={provider.enabled}
                              disabled={!backendOnline}
                              onChange={(enabled) =>
                                onUpdateSettings({
                                  ...settings,
                                  models: {
                                    ...settings.models,
                                    providers: settings.models.providers.map((p) =>
                                      p.id === provider.id ? { ...p, enabled } : p,
                                    ),
                                  },
                                })
                              }
                              label={`Enable ${provider.name}`}
                            />
                          </div>
                        </div>

                        {fb && (backendOnline || !fb.ok) && (
                          <div
                            className={`text-xs ${
                              fb.ok
                                ? 'text-[#087F5B] dark:text-[#66D1A8]'
                                : 'text-rose-600 dark:text-rose-400'
                            }`}
                          >
                            {fb.message}
                            {fb.discovered && fb.discovered.length > 0 && (
                              <span className="block text-ink-secondary font-mono text-[11px] mt-0.5 truncate">
                                Found: {fb.discovered.slice(0, 6).join(', ')}
                                {fb.discovered.length > 6 ? ` (+${fb.discovered.length - 6} more)` : ''}
                              </span>
                            )}
                          </div>
                        )}

                        {!fb && provider.lastError && provider.enabled && (
                          <p className="text-xs text-rose-600 dark:text-rose-400">
                            {provider.lastError}
                          </p>
                        )}

                        {expanded && (
                          <div className="p-3.5 rounded-xl bg-surface border border-line space-y-3 text-xs">
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                              <label className="space-y-1">
                                <span className="text-ink-secondary">
                                  Base URL {provider.id === 'gemini' ? '(blank = official default)' : ''}
                                </span>
                                <input
                                  type="text"
                                  value={editBaseUrl}
                                  disabled={!backendOnline}
                                  onChange={(e) => setEditBaseUrl(e.target.value)}
                                  className="sayron-input w-full px-3 py-1.5 font-mono"
                                />
                              </label>
                              <label className="space-y-1">
                                <span className="text-ink-secondary">Default model ID</span>
                                <input
                                  type="text"
                                  value={editDefaultModel}
                                  disabled={!backendOnline}
                                  onChange={(e) => setEditDefaultModel(e.target.value)}
                                  className="sayron-input w-full px-3 py-1.5 font-mono"
                                />
                              </label>
                              <label className="space-y-1">
                                <span className="text-ink-secondary">
                                  Additional models (comma-separated)
                                </span>
                                <input
                                  type="text"
                                  value={editExtraModels}
                                  disabled={!backendOnline}
                                  onChange={(e) => setEditExtraModels(e.target.value)}
                                  className="sayron-input w-full px-3 py-1.5 font-mono"
                                />
                              </label>
                              <label className="space-y-1">
                                <span className="text-ink-secondary">
                                  Request timeout (seconds)
                                </span>
                                <input
                                  type="number"
                                  min={5}
                                  max={300}
                                  value={editTimeout}
                                  disabled={!backendOnline}
                                  onChange={(e) => setEditTimeout(e.target.value)}
                                  className="sayron-input w-full px-3 py-1.5 font-mono tabular-nums"
                                />
                              </label>
                            </div>
                            {!backendOnline && (
                              <p className="text-amber-800 dark:text-amber-300">
                                {OFFLINE_MESSAGE} — viewing saved defaults in read-only mode.
                              </p>
                            )}
                            <div className="flex items-center justify-between gap-2">
                              <div>
                                {provider.isCustom && (
                                  <button
                                    type="button"
                                    disabled={!backendOnline}
                                    title={!backendOnline ? OFFLINE_MESSAGE : undefined}
                                    onClick={() => {
                                      void onDeleteCustomProvider(provider.id).then(() =>
                                        setExpandedProviderId(null),
                                      );
                                    }}
                                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500/35 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer transition-colors"
                                  >
                                    <Trash2 className="w-3.5 h-3.5" />
                                    Remove endpoint
                                  </button>
                                )}
                              </div>
                              <button
                                type="button"
                                disabled={!backendOnline || savingProviderId === provider.id}
                                title={!backendOnline ? OFFLINE_MESSAGE : undefined}
                                onClick={() => submitProviderConfig(provider.id)}
                                className="btn-primary px-3 py-1.5 cursor-pointer"
                              >
                                {savingProviderId === provider.id ? 'Saving…' : 'Save changes'}
                              </button>
                            </div>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>

                <div className="space-y-2.5">
                  <div className="flex items-baseline justify-between gap-2">
                    <h3 className="text-xs font-medium text-ink-secondary">
                      Model Registry ({displayedModels.length})
                    </h3>
                    <span className="text-xs text-ink-muted">
                      {backendOnline
                        ? 'Unknown capabilities stay marked unknown'
                        : 'Offline reference catalog — unknown capabilities stay unknown'}
                    </span>
                  </div>
                  <div className="border border-line rounded-xl overflow-x-auto bg-surface">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-line bg-surface-muted text-ink-secondary">
                        <tr>
                          <th className="py-2 px-3 font-medium">Model</th>
                          <th className="py-2 px-3 font-medium">Provider</th>
                          <th className="py-2 px-3 font-medium">Type</th>
                          <th className="py-2 px-3 font-medium">Context</th>
                          <th className="py-2 px-3 font-medium">Stream / Tools</th>
                          <th className="py-2 px-3 font-medium text-right">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-line">
                        {displayedModels.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="py-3 px-3 text-ink-secondary">
                              No models registered yet.
                            </td>
                          </tr>
                        ) : (
                          displayedModels.map((entry) => (
                            <tr
                              key={`${entry.provider_id}:${entry.model_id}`}
                              className="hover:bg-surface-hover/60 transition-colors"
                            >
                              <td className="py-2 px-3 font-mono text-ink">
                                {entry.model_id}
                                {entry.is_default ? ' *' : ''}
                              </td>
                              <td className="py-2 px-3 text-ink-secondary">
                                {entry.provider_name}
                              </td>
                              <td className="py-2 px-3 font-mono text-ink-muted">
                                {entry.deployment}
                              </td>
                              <td className="py-2 px-3 font-mono tabular-nums text-ink-muted">
                                {entry.context_window ? entry.context_window.toLocaleString() : 'unknown'}
                              </td>
                              <td className="py-2 px-3 font-mono text-ink-muted">
                                {entry.streaming === null ? 'unknown' : entry.streaming ? 'yes' : 'no'} /{' '}
                                {entry.tool_calling === null ? 'unknown' : entry.tool_calling ? 'yes' : 'no'}
                              </td>
                              <td className="py-2 px-3 font-mono text-right text-ink-secondary">
                                {entry.availability.replaceAll('_', ' ')}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            )}

            {activeSection === 'api' && (
              <div className="space-y-5">
                <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-3">
                  <div className="space-y-1">
                    <h2 className="text-lg font-semibold tracking-tight text-ink">
                      API Configuration
                    </h2>
                    <p className="text-xs text-ink-secondary leading-relaxed">
                      Manage endpoints and backend-only provider credentials. Raw API keys are never
                      saved in browser storage, SQLite, or logs, and are never returned in full.
                    </p>
                  </div>
                  {previewAvailable && (
                    <button
                      type="button"
                      onClick={handleRefreshPreview}
                      disabled={refreshingPreview}
                      className="btn-outline inline-flex items-center justify-center gap-1.5 px-3 py-2 sm:py-1.5 min-h-[40px] sm:min-h-0 text-xs cursor-pointer shrink-0 w-full sm:w-auto"
                    >
                      <RefreshCw className={`w-3.5 h-3.5 ${refreshingPreview ? 'animate-spin' : ''}`} />
                      Refresh Status
                    </button>
                  )}
                </div>

                {!backendOnline && previewAvailable ? (
                  <div
                    role="status"
                    className="p-3.5 sm:p-4 rounded-xl border border-line bg-surface space-y-2 text-xs"
                  >
                    <div className="flex items-start gap-2.5">
                      <Smartphone className="w-4 h-4 text-[#087F5B] dark:text-[#66D1A8] shrink-0 mt-0.5" />
                      <div className="space-y-1 min-w-0">
                        <div className="font-semibold text-ink">
                          Mobile / Web Preview — Read-Only Server Secrets
                        </div>
                        <p className="text-ink-secondary leading-relaxed">
                          {previewCredentialStorage?.detail ??
                            'OS secure keyring (Windows Credential Manager) is unavailable in Mobile/Web Preview. Preview reads server-side environment variables from Settings > Secrets and never saves API keys to browser storage, SQLite, or plaintext files.'}
                        </p>
                        <p className="text-ink-muted leading-relaxed">
                          Separate from Windows Credential Manager. To add or update keys in Preview,
                          open <span className="font-medium text-ink">Settings &gt; Secrets</span>,
                          add the variable name shown on each card below, then tap{' '}
                          <span className="font-medium text-ink">Refresh Status</span> and{' '}
                          <span className="font-medium text-ink">Test Connection</span>.
                          {previewPaidApisEnabled
                            ? ' Paid provider tests are enabled via SAYRON_ALLOW_PAID_APIS.'
                            : ' Optional paid providers (DeepSeek, Qwen) stay blocked by default.'}
                        </p>
                      </div>
                    </div>
                  </div>
                ) : (
                  <BackendStatusNotice
                    backendStatus={backendStatus}
                    backendBaseUrl={settings.api.backendBaseUrl}
                    onRetry={onRefreshSystemInfo}
                  />
                )}

                {backendOnline && credentialStorage && (
                  <div className="px-3.5 py-3 rounded-xl border border-line bg-surface text-xs text-ink-secondary">
                    <span className="font-medium text-ink">
                      Credential storage:{' '}
                      {credentialStorage.backend === 'os_keyring'
                        ? 'OS Secure Keyring (Windows Credential Manager / Keychain)'
                        : 'Read-only environment fallback'}
                    </span>
                    <span className="block text-ink-muted mt-0.5">{credentialStorage.detail}</span>
                  </div>
                )}

                <div className="space-y-3">
                  {settings.models.providers.map((provider) => {
                    const previewRec = previewProviderMap.get(provider.id);
                    const isLocalNoKey =
                      provider.providerType === 'ollama' ||
                      (!provider.credentialRef && !provider.isCustom);
                    const draft = keyDrafts[provider.id] ?? '';
                    const isKeyVisible = Boolean(visibleKeyIds[provider.id]);
                    const busy = keyBusyId === provider.id;
                    const fb = keyFeedback[provider.id];

                    const envVar =
                      previewRec?.env_var ||
                      (provider.credentialRef?.startsWith('env:')
                        ? provider.credentialRef.slice(4)
                        : '');
                    const canWriteKey = backendOnline && Boolean(credentialStorage?.can_write);
                    const isConfiguredDesktop = backendOnline && Boolean(provider.isConfigured);
                    const isConfiguredPreview =
                      previewAvailable && Boolean(previewRec?.is_configured);
                    const isConfigured = isConfiguredDesktop || isConfiguredPreview;
                    const canRemoveKey =
                      canWriteKey &&
                      isConfiguredDesktop &&
                      provider.credentialSource === 'os_keyring';
                    const canTestHere = backendOnline || (previewAvailable && Boolean(previewRec));
                    const isPaid =
                      provider.tier === 'optional-paid' || Boolean(previewRec?.is_paid);

                    const statusText = backendOnline
                      ? isLocalNoKey
                        ? 'No API key required'
                        : isConfiguredDesktop
                        ? provider.maskedKey || 'Configured'
                        : 'Not set'
                      : previewAvailable && previewRec
                      ? isLocalNoKey
                        ? 'Windows Desktop required'
                        : isConfiguredPreview
                        ? previewRec.masked_key || 'Set in Secrets'
                        : 'Not set in Secrets'
                      : 'Backend offline';

                    const statusHighlight =
                      isConfiguredDesktop || isConfiguredPreview || (backendOnline && isLocalNoKey);

                    const placeholderText = !backendOnline
                      ? previewAvailable
                        ? envVar
                          ? `Read-only — add ${envVar} in Settings > Secrets`
                          : 'Read-only in Preview'
                        : OFFLINE_MESSAGE
                      : canWriteKey
                      ? isConfiguredDesktop
                        ? 'Paste new key to update…'
                        : 'Paste API key…'
                      : 'OS keyring unavailable — set in backend/.env';

                    return (
                      <section
                        key={provider.id}
                        className="p-4 rounded-xl border border-line bg-surface space-y-3"
                      >
                        <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-2">
                          <div className="space-y-1 min-w-0">
                            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                              <h3 className="text-sm font-semibold text-ink">{provider.name}</h3>
                              <span className="text-[11px] font-mono text-ink-muted">
                                {isLocalNoKey
                                  ? 'local'
                                  : isPaid
                                  ? 'optional paid'
                                  : 'cloud'}
                              </span>
                            </div>
                            <p className="text-xs text-ink-secondary leading-relaxed">
                              {previewAvailable && previewRec ? previewRec.note : provider.note}
                              {provider.defaultModel ? ` · Model: ${provider.defaultModel}` : ''}
                            </p>
                            <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono text-ink-muted pt-0.5">
                              <span className="break-all">
                                {isLocalNoKey
                                  ? provider.baseUrl || settings.api.ollamaBaseUrl
                                  : envVar
                                  ? envVar
                                  : provider.credentialRef || 'Optional bearer key'}
                              </span>
                              {!isLocalNoKey && envVar && (
                                <button
                                  type="button"
                                  onClick={() => handleCopyEnvVar(provider.id, envVar)}
                                  aria-label={`Copy ${envVar}`}
                                  title={`Copy ${envVar}`}
                                  className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded border border-line text-ink-secondary hover:text-ink hover:bg-surface-hover cursor-pointer transition-colors"
                                >
                                  {copiedEnvId === provider.id ? (
                                    <>
                                      <Check className="w-3 h-3 text-[#087F5B] dark:text-[#66D1A8]" />
                                      <span>Copied</span>
                                    </>
                                  ) : (
                                    <>
                                      <Copy className="w-3 h-3" />
                                      <span>Copy</span>
                                    </>
                                  )}
                                </button>
                              )}
                              {!isLocalNoKey && isConfiguredDesktop && provider.credentialSource && (
                                <span>· {provider.credentialSource}</span>
                              )}
                              {!isLocalNoKey && isConfiguredPreview && (
                                <span>· preview_env</span>
                              )}
                            </div>
                          </div>

                          <div
                            className={`font-mono text-xs shrink-0 self-start ${
                              statusHighlight
                                ? 'text-[#087F5B] dark:text-[#66D1A8] font-medium'
                                : 'text-ink-muted'
                            }`}
                          >
                            {statusText}
                          </div>
                        </div>

                        {isLocalNoKey ? (
                          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5 pt-1">
                            <span className="text-xs text-ink-secondary leading-relaxed">
                              {previewAvailable
                                ? 'Local Ollama runs on your Windows PC (127.0.0.1:11434). Run SAYRON Desktop to use offline models.'
                                : 'Runs locally via Ollama — no API key is stored or sent.'}
                            </span>
                            <button
                              type="button"
                              disabled={testingProviderId === provider.id}
                              onClick={() => runProviderTest(provider.id, 'api')}
                              title={!canTestHere ? OFFLINE_MESSAGE : 'Test Ollama connection'}
                              className={`btn-outline inline-flex items-center justify-center gap-1.5 px-3 py-2 sm:py-1.5 min-h-[44px] sm:min-h-0 text-xs cursor-pointer w-full sm:w-auto shrink-0 ${
                                !canTestHere ? 'opacity-65' : ''
                              }`}
                            >
                              {testingProviderId === provider.id && (
                                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                              )}
                              Test Connection
                            </button>
                          </div>
                        ) : (
                          <div className="space-y-2.5 pt-1">
                            <div className="relative flex items-center">
                              <input
                                type={isKeyVisible ? 'text' : 'password'}
                                autoComplete="new-password"
                                autoCapitalize="none"
                                autoCorrect="off"
                                spellCheck={false}
                                value={draft}
                                disabled={!canWriteKey || busy}
                                onChange={(e) =>
                                  setKeyDrafts((prev) => ({
                                    ...prev,
                                    [provider.id]: e.target.value,
                                  }))
                                }
                                placeholder={placeholderText}
                                aria-label={`${provider.name} API key`}
                                className="sayron-input w-full min-h-[44px] sm:min-h-[36px] pl-3 pr-11 py-2 sm:py-1.5 text-base sm:text-xs font-mono"
                              />
                              <button
                                type="button"
                                disabled={!canWriteKey}
                                onClick={() =>
                                  setVisibleKeyIds((prev) => ({
                                    ...prev,
                                    [provider.id]: !prev[provider.id],
                                  }))
                                }
                                aria-label={isKeyVisible ? 'Hide API key' : 'Show API key'}
                                title={isKeyVisible ? 'Hide key' : 'Show key'}
                                className="absolute right-0 top-0 bottom-0 w-11 sm:w-9 inline-flex items-center justify-center text-ink-muted hover:text-ink disabled:opacity-35 disabled:cursor-not-allowed cursor-pointer"
                              >
                                {isKeyVisible ? (
                                  <EyeOff className="w-4 h-4 sm:w-3.5 sm:h-3.5" />
                                ) : (
                                  <Eye className="w-4 h-4 sm:w-3.5 sm:h-3.5" />
                                )}
                              </button>
                            </div>

                            <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
                              <button
                                type="button"
                                disabled={!canWriteKey || !draft.trim() || busy}
                                title={
                                  !backendOnline
                                    ? previewAvailable
                                      ? `Read-only in Preview — add ${envVar} in Settings > Secrets`
                                      : OFFLINE_MESSAGE
                                    : !canWriteKey
                                    ? 'OS keyring unavailable — set in backend/.env'
                                    : undefined
                                }
                                onClick={() => submitCredential(provider.id, isConfiguredDesktop)}
                                className="btn-primary inline-flex items-center justify-center px-3 py-2 sm:py-1.5 min-h-[44px] sm:min-h-0 text-xs cursor-pointer"
                              >
                                {busy ? (
                                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                ) : isConfigured ? (
                                  'Update Key'
                                ) : (
                                  'Save Key'
                                )}
                              </button>
                              <button
                                type="button"
                                disabled={!canRemoveKey || busy}
                                title={
                                  !backendOnline
                                    ? previewAvailable
                                      ? `Managed in Settings > Secrets (separate from Windows Credential Manager)`
                                      : OFFLINE_MESSAGE
                                    : !isConfiguredDesktop
                                    ? 'No stored key to remove'
                                    : provider.credentialSource !== 'os_keyring'
                                    ? 'Managed by backend/.env (read-only)'
                                    : 'Remove stored key from OS keyring'
                                }
                                onClick={() => removeCredential(provider.id)}
                                className="inline-flex items-center justify-center px-2.5 py-2 sm:py-1.5 min-h-[44px] sm:min-h-0 text-xs font-medium rounded-lg border border-line bg-surface text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/40 hover:border-rose-400/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500/35 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer transition-colors"
                              >
                                Remove Key
                              </button>
                              <button
                                type="button"
                                disabled={testingProviderId === provider.id}
                                onClick={() => runProviderTest(provider.id, 'api')}
                                title={!canTestHere ? OFFLINE_MESSAGE : 'Test connection'}
                                className={`btn-outline col-span-2 sm:col-span-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 sm:py-1.5 min-h-[44px] sm:min-h-0 text-xs cursor-pointer ${
                                  !canTestHere ? 'opacity-65' : ''
                                }`}
                              >
                                {testingProviderId === provider.id && (
                                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                                )}
                                Test Connection
                              </button>
                            </div>

                            {previewAvailable && (
                              <p className="text-[11px] text-ink-muted leading-relaxed">
                                Write controls are disabled in Preview because no persistent encrypted
                                credential vault is available here.{' '}
                                {isConfiguredPreview
                                  ? `${envVar} is active from server secrets.`
                                  : `Add ${envVar} in Settings > Secrets, then refresh.`}
                              </p>
                            )}
                          </div>
                        )}

                        {fb && (canTestHere || !fb.ok) && (
                          <div
                            role="status"
                            className={`text-xs leading-relaxed rounded-lg px-3 py-2 border ${
                              fb.ok
                                ? 'border-[#087F5B]/30 bg-brand-soft/60 text-[#087F5B] dark:text-[#7be0b8]'
                                : 'border-rose-300/70 dark:border-rose-800/60 bg-rose-50/70 dark:bg-rose-950/30 text-rose-700 dark:text-rose-300'
                            }`}
                          >
                            <div>{fb.message}</div>
                            {fb.discovered && fb.discovered.length > 0 && (
                              <div className="font-mono text-[11px] text-ink-secondary mt-1 break-words">
                                Models: {fb.discovered.slice(0, 6).join(', ')}
                                {fb.discovered.length > 6 ? ` (+${fb.discovered.length - 6} more)` : ''}
                              </div>
                            )}
                            {fb.checkedAt && (
                              <div className="font-mono text-[10px] text-ink-muted mt-1 tabular-nums">
                                Checked: {new Date(fb.checkedAt).toLocaleTimeString()}
                              </div>
                            )}
                          </div>
                        )}
                      </section>
                    );
                  })}
                </div>

                <div className="divide-y divide-line border-t border-b border-line pt-1">
                  <SettingRow
                    label="Local FastAPI backend URL"
                    description="Default localhost bridge supervised by Tauri 2 on Windows Desktop."
                  >
                    <input
                      type="url"
                      autoCapitalize="none"
                      autoCorrect="off"
                      spellCheck={false}
                      value={settings.api.backendBaseUrl}
                      onChange={(e) =>
                        onUpdateSettings({
                          ...settings,
                          api: { ...settings.api, backendBaseUrl: e.target.value },
                        })
                      }
                      className="sayron-input w-full sm:w-60 min-h-[44px] sm:min-h-[36px] px-3 py-2 sm:py-1.5 text-base sm:text-xs font-mono"
                    />
                  </SettingRow>

                  <SettingRow
                    label="Local Ollama URL"
                    description="Local offline model server endpoint (Windows Desktop only)."
                  >
                    <input
                      type="url"
                      autoCapitalize="none"
                      autoCorrect="off"
                      spellCheck={false}
                      value={settings.api.ollamaBaseUrl}
                      onChange={(e) =>
                        onUpdateSettings({
                          ...settings,
                          api: { ...settings.api, ollamaBaseUrl: e.target.value },
                        })
                      }
                      className="sayron-input w-full sm:w-60 min-h-[44px] sm:min-h-[36px] px-3 py-2 sm:py-1.5 text-base sm:text-xs font-mono"
                    />
                  </SettingRow>
                </div>
              </div>
            )}

            {activeSection === 'security' && (
              <div>
                <h2 className="text-lg font-semibold tracking-tight text-ink mb-1">
                  Permissions & Security
                </h2>
                <p className="text-xs text-ink-secondary mb-4">
                  Default-safe guardrails enforced across Chat, voice commands, browser automation, and computer control.
                </p>

                <div className="divide-y divide-line border-t border-b border-line">
                  <SettingRow
                    label="Ask before using paid APIs"
                    description="Blocks unapproved paid provider calls automatically."
                  >
                    <Toggle
                      checked={settings.security.requireApprovalForPaidApis}
                      onChange={(requireApprovalForPaidApis) =>
                        onUpdateSettings({
                          ...settings,
                          security: { ...settings.security, requireApprovalForPaidApis },
                        })
                      }
                      label="Ask before using paid APIs"
                    />
                  </SettingRow>

                  <SettingRow
                    label="Ask before writing or deleting files"
                    description="Require explicit confirmation for local disk edits."
                  >
                    <Toggle
                      checked={settings.security.requireApprovalForFileWrites}
                      onChange={(requireApprovalForFileWrites) =>
                        onUpdateSettings({
                          ...settings,
                          security: { ...settings.security, requireApprovalForFileWrites },
                        })
                      }
                      label="Ask before writing or deleting files"
                    />
                  </SettingRow>

                  <SettingRow
                    label="Allow computer control"
                    description="Disabled by default. Cloud models never get unrestricted PC access."
                  >
                    <Toggle
                      checked={settings.security.computerControlEnabled}
                      onChange={(computerControlEnabled) =>
                        onUpdateSettings({
                          ...settings,
                          security: { ...settings.security, computerControlEnabled },
                        })
                      }
                      label="Allow computer control"
                    />
                  </SettingRow>

                  <SettingRow
                    label="Local-only privacy mode"
                    description="Restrict sensitive work strictly to local Ollama models once connected."
                  >
                    <Toggle
                      checked={settings.security.localOnlyPrivacyMode}
                      onChange={(localOnlyPrivacyMode) =>
                        onUpdateSettings({
                          ...settings,
                          security: { ...settings.security, localOnlyPrivacyMode },
                        })
                      }
                      label="Local-only privacy mode"
                    />
                  </SettingRow>
                </div>

                {/* Stage 8 Computer Operator Configuration */}
                <section
                  aria-labelledby="computer-settings-heading"
                  className="mt-6 p-4 sm:p-5 rounded-xl border border-line bg-surface space-y-3"
                >
                  <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 pb-2 border-b border-line">
                    <div className="flex items-start gap-2">
                      <Monitor className="w-4 h-4 text-brand mt-0.5 shrink-0" />
                      <div>
                        <h3 id="computer-settings-heading" className="text-sm font-semibold text-ink">
                          Computer Operator
                        </h3>
                        <p className="text-xs text-ink-secondary">
                          Granular OS permissions, allowed workspace folders, and Emergency Stop for natural-language Chat commands.
                        </p>
                      </div>
                    </div>
                    {backendOnline && onRefreshComputerStatus && (
                      <button
                        type="button"
                        disabled={computerBusy}
                        onClick={onRefreshComputerStatus}
                        className="btn-outline inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs cursor-pointer self-start sm:self-center shrink-0"
                      >
                        <RefreshCw className={`w-3 h-3 ${computerBusy ? 'animate-spin' : ''}`} />
                        Refresh
                      </button>
                    )}
                  </div>

                  {!backendOnline ? (
                    <p className="text-xs text-ink-muted">
                      {OFFLINE_MESSAGE} Real OS-level computer control runs exclusively on the local Windows backend.
                    </p>
                  ) : (
                    <>
                      {computerError && (
                        <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
                          {computerError}
                        </div>
                      )}
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                        <div className="rounded-lg border border-line bg-surface-muted/40 px-3 py-2">
                          <div className="text-[11px] text-ink-muted">Operator Status</div>
                          <div className="font-medium text-ink mt-0.5 capitalize">
                            {computerStatus?.emergency_stopped
                              ? 'Emergency Stopped'
                              : computerStatus?.state || 'disconnected'}
                          </div>
                        </div>
                        <div className="rounded-lg border border-line bg-surface-muted/40 px-3 py-2">
                          <div className="text-[11px] text-ink-muted">Host Capability</div>
                          <div className="font-mono text-ink mt-0.5">
                            {computerStatus?.capabilities.is_windows
                              ? 'Windows Desktop'
                              : `Non-Windows (${computerStatus?.capabilities.platform || 'unknown'})`}
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2 pt-0.5">
                        {computerStatus?.emergency_stopped ? (
                          <button
                            type="button"
                            disabled={computerBusy || !onResetComputerEmergencyStop}
                            onClick={onResetComputerEmergencyStop}
                            className="btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer"
                          >
                            <RotateCcw className="w-3.5 h-3.5" />
                            Reset Emergency Stop
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              disabled={computerBusy || !onConnectComputer}
                              onClick={onConnectComputer}
                              className="btn-primary px-3 py-1.5 text-xs cursor-pointer"
                            >
                              Connect
                            </button>
                            <button
                              type="button"
                              disabled={computerBusy || !onDisconnectComputer}
                              onClick={onDisconnectComputer}
                              className="btn-outline px-3 py-1.5 text-xs cursor-pointer"
                            >
                              Disconnect
                            </button>
                            <button
                              type="button"
                              disabled={computerBusy || !onEmergencyStopComputer}
                              onClick={onEmergencyStopComputer}
                              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-rose-500/35 bg-rose-500/10 text-rose-700 hover:bg-rose-500/20 dark:text-rose-300 cursor-pointer"
                            >
                              Emergency Stop
                            </button>
                          </>
                        )}
                      </div>

                      <div className="divide-y divide-line border-t border-b border-line">
                        {(
                          [
                            ['observe_screen', 'Screen observation', 'Allow capturing screen snapshots for visual understanding.'],
                            ['mouse_control', 'Mouse control', 'Allow moving and clicking the mouse pointer.'],
                            ['keyboard_control', 'Keyboard control', 'Allow typing text and pressing safe shortcuts.'],
                            ['application_launch', 'Application launch', 'Allow opening and closing allowlisted desktop apps.'],
                            ['browser_automation', 'Browser automation', 'Allow launching and guiding browser tasks.'],
                            ['file_access', 'Allowed folder file access', 'Restrict file actions strictly to approved roots below.'],
                          ] as Array<[ComputerPermissionKey, string, string]>
                        ).map(([key, label, desc]) => (
                          <SettingRow key={key} label={label} description={desc}>
                            <Toggle
                              checked={Boolean(computerStatus?.permissions?.[key])}
                              onChange={(val) => onToggleComputerPermission?.(key, val)}
                              label={label}
                              disabled={computerBusy || !onToggleComputerPermission}
                            />
                          </SettingRow>
                        ))}
                      </div>

                      <div className="space-y-1.5 text-xs">
                        <div className="text-[11px] font-medium text-ink-secondary">
                          Allowed workspace folders
                        </div>
                        {computerStatus?.allowed_roots && computerStatus.allowed_roots.length > 0 ? (
                          <ul className="space-y-1 font-mono text-[11px] text-ink bg-surface-muted/40 border border-line rounded-lg px-3 py-2">
                            {computerStatus.allowed_roots.map((root) => (
                              <li key={root} className="truncate">{root}</li>
                            ))}
                          </ul>
                        ) : (
                          <p className="text-[11px] text-ink-muted">
                            No custom allowed roots configured yet (backend default sandbox applies).
                          </p>
                        )}
                      </div>
                    </>
                  )}
                </section>

                {/* Stage 10 Browser Automation Configuration */}
                <section
                  aria-labelledby="browser-settings-heading"
                  className="mt-6 p-4 sm:p-5 rounded-xl border border-line bg-surface space-y-3"
                >
                  <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 pb-2 border-b border-line">
                    <div className="flex items-start gap-2">
                      <Globe className="w-4 h-4 text-brand mt-0.5 shrink-0" />
                      <div>
                        <h3 id="browser-settings-heading" className="text-sm font-semibold text-ink">
                          Browser Automation
                        </h3>
                        <p className="text-xs text-ink-secondary">
                          Sandboxed session controls with human approval for sensitive actions and risky downloads.
                        </p>
                      </div>
                    </div>
                    {backendOnline && onRefreshBrowserStatus && (
                      <button
                        type="button"
                        disabled={browserBusy}
                        onClick={onRefreshBrowserStatus}
                        className="btn-outline inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs cursor-pointer self-start sm:self-center shrink-0"
                      >
                        <RefreshCw className={`w-3 h-3 ${browserBusy ? 'animate-spin' : ''}`} />
                        Refresh
                      </button>
                    )}
                  </div>

                  {!backendOnline ? (
                    <p className="text-xs text-ink-muted">
                      {OFFLINE_MESSAGE} Real Playwright Chromium automation runs on the local Windows backend.
                    </p>
                  ) : (
                    <>
                      {browserError && (
                        <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
                          {browserError}
                        </div>
                      )}
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                        <div className="rounded-lg border border-line bg-surface-muted/40 px-3 py-2">
                          <div className="text-[11px] text-ink-muted">Driver</div>
                          <div className="font-mono text-ink mt-0.5">
                            {browserSession?.driver_type === 'playwright'
                              ? 'Playwright Chromium'
                              : browserSession?.driver_type === 'mock'
                              ? 'Simulated (Playwright not installed)'
                              : 'Not initialized'}
                          </div>
                        </div>
                        <div className="rounded-lg border border-line bg-surface-muted/40 px-3 py-2">
                          <div className="text-[11px] text-ink-muted">Session Status</div>
                          <div className="font-medium text-ink mt-0.5 capitalize">
                            {browserSession?.emergency_stopped
                              ? 'Emergency Stopped'
                              : browserSession?.status || 'idle'}
                          </div>
                        </div>
                        <div className="rounded-lg border border-line bg-surface-muted/40 px-3 py-2">
                          <div className="text-[11px] text-ink-muted">Pending Approvals</div>
                          <div className="font-mono text-ink mt-0.5">{browserPendingApprovalsCount}</div>
                        </div>
                        <div className="rounded-lg border border-line bg-surface-muted/40 px-3 py-2">
                          <div className="text-[11px] text-ink-muted">Saved History Entries</div>
                          <div className="font-mono text-ink mt-0.5">{browserHistoryCount}</div>
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        {browserSession?.emergency_stopped ? (
                          <button
                            type="button"
                            disabled={browserBusy || !onResetBrowserStop}
                            onClick={onResetBrowserStop}
                            className="btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer"
                          >
                            <RotateCcw className="w-3.5 h-3.5" />
                            Reset Emergency Stop
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              disabled={browserBusy || !onLaunchBrowser}
                              onClick={() => onLaunchBrowser?.(true)}
                              className="btn-primary px-3 py-1.5 text-xs cursor-pointer"
                            >
                              Launch Headless
                            </button>
                            <button
                              type="button"
                              disabled={browserBusy || !onCloseBrowser}
                              onClick={onCloseBrowser}
                              className="btn-outline px-3 py-1.5 text-xs cursor-pointer"
                            >
                              Close Browser
                            </button>
                            <button
                              type="button"
                              disabled={browserBusy || !onStopBrowser}
                              onClick={onStopBrowser}
                              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border border-rose-500/35 bg-rose-500/10 text-rose-700 hover:bg-rose-500/20 dark:text-rose-300 cursor-pointer"
                            >
                              Emergency Stop
                            </button>
                          </>
                        )}
                      </div>
                    </>
                  )}
                </section>
              </div>
            )}

            {activeSection === 'system' && (
              <div className="space-y-6">
                <div className="flex items-start justify-between gap-4">
                  <div>
                    <h2 className="text-lg font-semibold tracking-tight text-ink mb-1">
                      System Information
                    </h2>
                    <p className="text-xs text-ink-secondary">
                      Live Stage 1 diagnostics from Tauri 2, FastAPI, and local SQLite.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={onRefreshSystemInfo}
                    disabled={backendStatus === 'checking'}
                    className="btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer shrink-0"
                  >
                    <RefreshCw
                      className={`w-3.5 h-3.5 ${backendStatus === 'checking' ? 'animate-spin' : ''}`}
                    />
                    Refresh
                  </button>
                </div>

                <div className="border border-line rounded-xl divide-y divide-line bg-surface text-xs">
                  <div className="px-4 py-3 flex items-center justify-between gap-4">
                    <span className="font-medium text-ink">
                      Desktop Shell
                    </span>
                    <span className="font-mono text-ink-secondary text-right">
                      {runningInTauri && desktopInfo
                        ? `Tauri 2 (${desktopInfo.os} ${desktopInfo.arch})${
                            desktopInfo.backend_supervised ? ' · supervising backend' : ''
                          }`
                        : 'UI dev preview (native installer is Tauri 2 Windows)'}
                    </span>
                  </div>

                  <div className="px-4 py-3 flex items-center justify-between gap-4">
                    <span className="font-medium text-ink">
                      FastAPI Backend
                    </span>
                    <span className="font-mono flex items-center gap-1.5">
                      {backendStatus === 'connected' && health ? (
                        <>
                          <CheckCircle2 className="w-3.5 h-3.5 text-[#087F5B] dark:text-[#66D1A8]" />
                          <span className="text-ink">v{health.version} connected</span>
                        </>
                      ) : backendStatus === 'checking' ? (
                        <span className="text-ink-muted">Checking…</span>
                      ) : (
                        <>
                          <XCircle className="w-3.5 h-3.5 text-rose-600 dark:text-rose-400" />
                          <span className="text-ink-secondary">Offline</span>
                        </>
                      )}
                    </span>
                  </div>

                  <div className="px-4 py-3 flex items-center justify-between gap-4">
                    <span className="font-medium text-ink">
                      SQLite Database
                    </span>
                    <span className="font-mono text-ink-secondary">
                      {health?.database.connected
                        ? `SQLite ${health.database.sqlite_version} · schema v${health.database.schema_version}`
                        : 'Unavailable until backend runs'}
                    </span>
                  </div>

                  {systemInfo && (
                    <div className="px-4 py-3 flex items-center justify-between gap-4">
                      <span className="font-medium text-ink">
                        Host Runtime
                      </span>
                      <span className="font-mono text-ink-secondary">
                        Python {systemInfo.python_version} · {systemInfo.os} {systemInfo.os_release}
                      </span>
                    </div>
                  )}

                  {desktopInfo?.data_dir && (
                    <div className="px-4 py-3 flex items-center justify-between gap-4">
                      <span className="font-medium text-ink">
                        App Data Folder
                      </span>
                      <span className="font-mono text-ink-secondary truncate max-w-[300px]">
                        {desktopInfo.data_dir}
                      </span>
                    </div>
                  )}
                </div>

                {backendStatus === 'offline' && backendError && (
                  <p className="text-xs text-ink-secondary leading-relaxed">
                    {backendError} Start it on Windows with <code className="font-mono text-ink">.\scripts\start-desktop.ps1</code> or{' '}
                    <code className="font-mono text-ink">.\scripts\start-backend.ps1</code>.
                  </p>
                )}

                <div className="space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-xs font-medium text-ink-secondary">
                      SQLite Backups & Recovery
                    </h3>
                    <button
                      type="button"
                      disabled={backendStatus !== 'connected' || backupBusy}
                      onClick={onCreateBackup}
                      className="btn-outline inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer"
                    >
                      <Archive className="w-3.5 h-3.5" />
                      Create backup
                    </button>
                  </div>

                  {backupMessage && (
                    <p className="text-xs text-ink-secondary">{backupMessage}</p>
                  )}

                  {backups.length === 0 ? (
                    <p className="border border-line bg-surface rounded-xl px-4 py-3 text-xs text-ink-secondary">
                      {backendStatus === 'connected'
                        ? 'No backups created yet.'
                        : 'Connect the local FastAPI backend to create or restore SQLite backups.'}
                    </p>
                  ) : (
                    <ul className="border border-line bg-surface rounded-xl divide-y divide-line text-xs">
                      {backups.map((bkp) => (
                        <li
                          key={bkp.filename}
                          className="px-4 py-2.5 flex flex-wrap items-center justify-between gap-2"
                        >
                          <div className="min-w-0">
                            <div className="font-mono text-ink truncate">
                              {bkp.filename}
                            </div>
                            <div className="text-ink-muted tabular-nums font-mono text-[11px]">
                              {formatFileSize(bkp.size_bytes)} · {new Date(bkp.created_at).toLocaleString()}
                            </div>
                          </div>
                          {confirmRestoreName === bkp.filename ? (
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() => setConfirmRestoreName(null)}
                                className="btn-outline px-2 py-1 cursor-pointer"
                              >
                                Cancel
                              </button>
                              <button
                                type="button"
                                disabled={backupBusy}
                                onClick={() => {
                                  onRestoreBackup(bkp.filename);
                                  setConfirmRestoreName(null);
                                }}
                                className="btn-primary px-2 py-1 cursor-pointer"
                              >
                                Confirm restore
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              disabled={backupBusy}
                              onClick={() => setConfirmRestoreName(bkp.filename)}
                              className="btn-outline inline-flex items-center gap-1 px-2.5 py-1 cursor-pointer"
                            >
                              <RotateCcw className="w-3 h-3" />
                              Restore
                            </button>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <div className="space-y-2.5">
                  <div className="flex items-baseline justify-between gap-2">
                    <h3 className="text-xs font-medium text-ink-secondary">
                      Module Registry ({modules.length})
                    </h3>
                    <span className="text-xs text-ink-muted">
                      {modulesFromBackend ? 'Live from backend' : 'Offline architecture reference'}
                    </span>
                  </div>

                  <div className="border border-line rounded-xl overflow-x-auto bg-surface">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-line bg-surface-muted text-ink-secondary">
                        <tr>
                          <th className="py-2 px-3 font-medium w-9">#</th>
                          <th className="py-2 px-3 font-medium">Module</th>
                          <th className="py-2 px-3 font-medium w-20">Target</th>
                          <th className="py-2 px-3 font-medium w-24 text-right">Status</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-line">
                        {modules.map((mod) => (
                          <tr key={mod.id} className="hover:bg-surface-hover/60 transition-colors">
                            <td className="py-2 px-3 font-mono tabular-nums text-ink-muted">
                              {mod.order}
                            </td>
                            <td className="py-2 px-3 text-ink">
                              {mod.name}
                            </td>
                            <td className="py-2 px-3 font-mono tabular-nums text-ink-secondary">
                              Stage {mod.target_stage}
                            </td>
                            <td
                              className={`py-2 px-3 text-right font-mono ${
                                mod.status === 'active'
                                  ? 'text-[#087F5B] dark:text-[#66D1A8]'
                                  : 'text-ink-muted'
                              }`}
                            >
                              {mod.status === 'active'
                                ? 'active'
                                : mod.status === 'foundation_ready'
                                ? 'foundation'
                                : 'planned'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                {backendStatus === 'connected' && <FileMediaEnginesCard />}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function VoiceSettingsPanel({
  settings,
  onUpdateSettings,
  backendStatus,
  backendBaseUrl,
}: {
  settings: UserSettings;
  onUpdateSettings: (next: UserSettings) => void;
  backendStatus: 'checking' | 'connected' | 'offline';
  backendBaseUrl: string;
}) {
  const [voices, setVoices] = useState<AvailableVoice[]>([]);
  const [voiceStatus, setVoiceStatus] = useState<VoiceStatusResponse | null>(null);
  const [micPermissionState, setMicPermissionState] = useState<'idle' | 'checking' | 'granted' | 'denied'>('idle');
  const [micPermissionMessage, setMicPermissionMessage] = useState<string | null>(null);

  const handleTestMicrophonePermission = async () => {
    setMicPermissionState('checking');
    setMicPermissionMessage(null);
    const result = await requestMicrophonePermission();
    setMicPermissionState(result.granted ? 'granted' : 'denied');
    setMicPermissionMessage(
      result.granted
        ? 'Microphone access granted and ready for Chat voice input.'
        : result.error || 'Microphone permission was denied or unavailable.',
    );
  };

  useEffect(() => {
    const refresh = () => setVoices(listAvailableVoices());
    refresh();
    if (typeof window !== 'undefined' && window.speechSynthesis) {
      window.speechSynthesis.addEventListener?.('voiceschanged', refresh);
      return () => window.speechSynthesis.removeEventListener?.('voiceschanged', refresh);
    }
    return undefined;
  }, []);

  useEffect(() => {
    if (backendStatus !== 'connected') {
      setVoiceStatus(null);
      return;
    }
    let active = true;
    void sayronApi
      .getVoiceStatus(backendBaseUrl)
      .then((res) => {
        if (active) setVoiceStatus(res);
      })
      .catch(() => {
        if (active) setVoiceStatus(null);
      });
    return () => {
      active = false;
    };
  }, [backendBaseUrl, backendStatus]);

  const voice = settings.voice;
  const updateVoice = (patch: Partial<UserSettings['voice']>) => {
    onUpdateSettings({
      ...settings,
      voice: { ...settings.voice, ...patch },
    });
  };

  const speed = voice.speechSpeed ?? 1.0;
  const volume = voice.volume ?? 1.0;

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold tracking-tight text-ink mb-1">Voice Assistant</h2>
        <p className="text-xs text-ink-secondary">
          Configure bidirectional English and বাংলা voice input, spoken playback, local wake word,
          and authorized Computer Operator commands. Raw audio is never stored by default.
        </p>
      </div>

      <div className="divide-y divide-line border-t border-b border-line">
        <SettingRow
          label="Enable voice input"
          description="Allow microphone dictation directly inside the unified Chat composer."
        >
          <Toggle
            checked={voice.inputEnabled}
            onChange={(inputEnabled) => updateVoice({ inputEnabled })}
            label="Enable voice input"
          />
        </SettingRow>

        <SettingRow
          label="Microphone permission"
          description="Verify browser or OS microphone access before speaking in Chat."
        >
          <div className="flex flex-col items-start sm:items-end gap-1">
            <button
              type="button"
              disabled={micPermissionState === 'checking'}
              onClick={() => void handleTestMicrophonePermission()}
              className="btn-outline inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer"
            >
              <Mic className="w-3.5 h-3.5" />
              {micPermissionState === 'checking' ? 'Checking…' : 'Check Permission'}
            </button>
            {micPermissionMessage && (
              <span
                className={`text-[11px] max-w-xs sm:text-right ${
                  micPermissionState === 'granted'
                    ? 'text-brand'
                    : 'text-rose-600 dark:text-rose-400'
                }`}
              >
                {micPermissionMessage}
              </span>
            )}
          </div>
        </SettingRow>

        <SettingRow
          label="Enable voice output"
          description="Allow SAYRON to speak responses aloud using available voices."
        >
          <Toggle
            checked={voice.outputEnabled ?? true}
            onChange={(outputEnabled) => updateVoice({ outputEnabled })}
            label="Enable voice output"
          />
        </SettingRow>

        <SettingRow
          label="Language"
          description="Select English, বাংলা, or automatic script/language detection."
        >
          <select
            value={voice.language}
            onChange={(e) =>
              updateVoice({
                language: e.target.value,
                autoDetectLanguage: e.target.value === 'auto',
              })
            }
            className="sayron-input w-48 px-3 py-1.5 text-xs"
          >
            <option value="auto">Auto-detect (English / বাংলা)</option>
            <option value="en-US">English (US)</option>
            <option value="en-GB">English (UK)</option>
            <option value="bn-BD">বাংলা (Bangladesh)</option>
            <option value="bn-IN">বাংলা (India)</option>
          </select>
        </SettingRow>

        <SettingRow
          label="Spoken voice"
          description="Voices reported live by your browser or operating system."
        >
          <select
            value={voice.voiceId ?? ''}
            onChange={(e) => updateVoice({ voiceId: e.target.value })}
            className="sayron-input w-56 px-3 py-1.5 text-xs"
          >
            <option value="">Default matching voice</option>
            {voices.map((v) => (
              <option key={v.voiceURI} value={v.voiceURI}>
                {v.name} ({v.lang})
              </option>
            ))}
          </select>
        </SettingRow>

        <SettingRow
          label={`Speech speed (${speed.toFixed(1)}×)`}
          description="Playback rate between 0.5× and 2.0×."
        >
          <input
            type="range"
            min="0.5"
            max="2"
            step="0.1"
            value={speed}
            onChange={(e) => updateVoice({ speechSpeed: Number(e.target.value) })}
            className="w-40 accent-brand"
          />
        </SettingRow>

        <SettingRow
          label={`Volume (${Math.round(volume * 100)}%)`}
          description="Output level for spoken replies."
        >
          <input
            type="range"
            min="0"
            max="1"
            step="0.05"
            value={volume}
            onChange={(e) => updateVoice({ volume: Number(e.target.value) })}
            className="w-40 accent-brand"
          />
        </SettingRow>

        <SettingRow
          label="Auto-read AI replies"
          description="Automatically speak new assistant replies aloud inside Chat."
        >
          <Toggle
            checked={voice.autoReadReplies}
            onChange={(autoReadReplies) => updateVoice({ autoReadReplies })}
            label="Auto-read AI replies"
          />
        </SettingRow>

        <SettingRow
          label="Push-to-talk mode"
          description="Hold the microphone button to speak and release to send."
        >
          <Toggle
            checked={Boolean(voice.pushToTalk)}
            onChange={(pushToTalk) => updateVoice({ pushToTalk })}
            label="Push-to-talk mode"
          />
        </SettingRow>

        <SettingRow
          label="Continuous conversation mode"
          description="Keep listening after utterances so you can converse naturally."
        >
          <Toggle
            checked={Boolean(voice.continuousMode)}
            onChange={(continuousMode) => updateVoice({ continuousMode })}
            label="Continuous conversation mode"
          />
        </SettingRow>

        <SettingRow
          label="Local wake word (optional)"
          description="Matches phrase locally only after you start listening; never uploads background audio continuously."
        >
          <Toggle
            checked={Boolean(voice.wakeWordEnabled)}
            onChange={(wakeWordEnabled) => updateVoice({ wakeWordEnabled })}
            label="Local wake word"
          />
        </SettingRow>

        <SettingRow
          label="Wake-word phrase"
          description="Phrase used when local wake word mode is turned on."
        >
          <input
            type="text"
            value={voice.wakeWord ?? 'hey sayron'}
            onChange={(e) => updateVoice({ wakeWord: e.target.value })}
            placeholder="hey sayron"
            className="sayron-input w-48 px-3 py-1.5 text-xs"
          />
        </SettingRow>

        <SettingRow
          label="Computer Control voice commands"
          description="Allow deliberately activated voice commands to call the Computer Operator Engine (still enforces permissions and confirmations)."
        >
          <Toggle
            checked={Boolean(voice.computerCommandsEnabled)}
            onChange={(computerCommandsEnabled) => updateVoice({ computerCommandsEnabled })}
            label="Computer Control voice commands"
          />
        </SettingRow>
      </div>

      {/* Honest Audio Engine & Provider Capability Status */}
      <div className="rounded-lg border border-line bg-surface p-4 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-secondary">
            Provider &amp; Local Engine Status
          </h3>
          <span className="text-[11px] text-ink-secondary">
            {backendStatus === 'connected' ? 'Local backend connected' : 'Browser Preview only'}
          </span>
        </div>

        {voiceStatus ? (
          <div className="space-y-3 text-xs">
            <p className="text-ink-secondary">
              Local STT:{' '}
              <span className="text-ink font-medium">
                {voiceStatus.capabilities.local_stt_available
                  ? voiceStatus.capabilities.local_stt_engine
                  : 'Not installed (uses browser Web Speech API when available)'}
              </span>
              {' • '}Local TTS:{' '}
              <span className="text-ink font-medium">
                {voiceStatus.capabilities.local_tts_available
                  ? voiceStatus.capabilities.local_tts_engine
                  : 'Not installed (uses browser SpeechSynthesis when available)'}
              </span>
            </p>
            <div className="divide-y divide-line border-t border-b border-line">
              {voiceStatus.audio_providers.map((p) => (
                <div
                  key={p.provider_id}
                  className="py-2 flex flex-wrap items-center justify-between gap-2"
                >
                  <div>
                    <p className="font-medium text-ink">{p.name}</p>
                    <p className="text-[11px] text-ink-secondary">
                      {p.configured ? 'Configured' : 'Not configured'} •{' '}
                      {p.classification === 'audio_capable'
                        ? 'Audio capable'
                        : 'Text only (used after transcription)'}
                    </p>
                  </div>
                  <span
                    className={`text-[11px] font-medium ${
                      p.classification === 'audio_capable' ? 'text-brand' : 'text-ink-secondary'
                    }`}
                  >
                    {p.classification === 'audio_capable' ? 'Audio' : 'Text-only'}
                  </span>
                </div>
              ))}
            </div>
          </div>
        ) : (
          <p className="text-xs text-ink-secondary">
            Local Windows backend is offline. Voice Assistant uses browser Web Speech API and
            SpeechSynthesis where permitted by this device. Available voices detected now:{' '}
            <span className="text-ink font-medium">{voices.length}</span>.
          </p>
        )}
      </div>
    </div>
  );
}

function FileMediaEnginesCard() {
  const [fileCaps, setFileCaps] = useState<FileIntelCapabilities | null>(null);
  const [mediaCaps, setMediaCaps] = useState<MediaCapabilities | null>(null);

  useEffect(() => {
    let active = true;
    void sayronApi.getFileIntelligenceCapabilities().then((d) => {
      if (active) setFileCaps(d);
    }).catch(() => {});
    void sayronApi.getMediaCapabilities().then((d) => {
      if (active) setMediaCaps(d);
    }).catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  if (!fileCaps && !mediaCaps) return null;

  return (
    <div className="border border-line rounded-xl bg-surface p-4 space-y-2.5 text-xs">
      <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-secondary">
        File &amp; Media Engines (Stage 11 &amp; 12)
      </h3>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-ink-secondary">
        <div>
          PDF Engine:{' '}
          <span className="font-mono text-ink">{fileCaps?.pdf_parser || 'unavailable'}</span>
        </div>
        <div>
          OCR:{' '}
          <span className="font-mono text-ink">{fileCaps?.ocr_available ? 'ready' : 'unavailable'}</span>
        </div>
        <div>
          FFmpeg / FFprobe:{' '}
          <span className="font-mono text-ink">
            {mediaCaps?.ffmpeg && mediaCaps?.ffprobe ? 'ready' : 'unavailable'}
          </span>
        </div>
        <div>
          Local Whisper STT (BN/EN):{' '}
          <span className="font-mono text-ink">
            {mediaCaps?.stt_whisper_local ? mediaCaps.stt_engine : 'unavailable'}
          </span>
        </div>
        <div>
          Local TTS:{' '}
          <span className="font-mono text-ink">
            {mediaCaps?.tts_available ? mediaCaps.tts_engine : 'unavailable'}
          </span>
        </div>
        <div>
          Background Removal (rembg):{' '}
          <span className="font-mono text-ink">
            {mediaCaps?.background_removal_available ? 'ready' : 'unavailable'}
          </span>
        </div>
      </div>
    </div>
  );
}
