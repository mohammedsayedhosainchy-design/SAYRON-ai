import { useEffect, useRef, useState, type ReactNode } from 'react';
import {
  AlertCircle,
  ArrowUp,
  Bot,
  Briefcase,
  Code2,
  Compass,
  FileText,
  Film,
  Image as ImageIcon,
  Info,
  Loader2,
  Lock,
  Mic,
  MicOff,
  Music,
  PanelLeftOpen,
  Paperclip,
  PenTool,
  RotateCcw,
  Shield,
  Sparkles,
  Square,
  Target,
  Volume2,
  X,
} from 'lucide-react';
import { classifyAttachmentKind, formatFileSize } from '../services/storage';
import {
  createSpeechRecognition,
  detectSpokenLanguage,
  speakText,
  stopAllSpeech,
  type SpeechRecognitionLike,
} from '../services/voiceEngine';
import type { RoutingDecisionInfo } from '../types/api';
import {
  FOCUS_CATEGORIES,
  type AttachmentItem,
  type Conversation,
  type FocusCategory,
  type FontScale,
  type PrivacySessionState,
} from '../types/app';
import { ConfirmDialog } from './ConfirmDialog';

interface ChatViewProps {
  sidebarOpen: boolean;
  onOpenSidebar: () => void;
  conversation: Conversation | null;
  activeFocusCategory: FocusCategory | null;
  focusWorkspaces: Conversation[];
  privacySession: PrivacySessionState | null;
  sessionResetCounter: number;
  agentMode: boolean;
  onToggleAgentMode: () => void;
  sendOnEnter: boolean;
  voiceInputEnabled: boolean;
  voiceOutputEnabled?: boolean;
  voiceAutoRead?: boolean;
  voiceId?: string;
  voiceSpeed?: number;
  voiceVolume?: number;
  voicePushToTalk?: boolean;
  voiceLanguage: string;
  fontScale: FontScale;
  isSending: boolean;
  streamingText: string;
  backendConnected: boolean;
  showRoutingDetails?: boolean;
  messageRoutingMap?: Record<string, RoutingDecisionInfo>;
  onSendMessage: (text: string, attachments: AttachmentItem[], rawFiles: File[]) => void;
  onStopGeneration: () => void;
  onRetryLastMessage: () => void;
  onFreshStart: () => void;
  onStartFocusMode: (category: FocusCategory) => void;
  onResumeFocusWorkspace: (conversationId: string) => void;
  onExitFocusMode: () => void;
  onStartPrivacySession: () => void;
  onEndPrivacySession: () => void;
  computerPanel?: ReactNode;
  agentPanel?: ReactNode;
  browserPanel?: ReactNode;
}

interface PendingConfirmState {
  title: string;
  description: string;
  confirmLabel: string;
  destructive?: boolean;
  action: () => void;
}


function AttachmentIcon({ kind }: { kind: AttachmentItem['kind'] }) {
  if (kind === 'image') return <ImageIcon className="w-3.5 h-3.5 shrink-0" />;
  if (kind === 'video') return <Film className="w-3.5 h-3.5 shrink-0" />;
  if (kind === 'audio') return <Music className="w-3.5 h-3.5 shrink-0" />;
  return <FileText className="w-3.5 h-3.5 shrink-0" />;
}

function FocusCategoryIcon({ category, className = 'w-3.5 h-3.5 shrink-0' }: { category: FocusCategory; className?: string }) {
  switch (category) {
    case 'coding':
      return <Code2 className={className} />;
    case 'research':
      return <Compass className={className} />;
    case 'business':
      return <Briefcase className={className} />;
    case 'writing':
      return <PenTool className={className} />;
    case 'general':
    default:
      return <Target className={className} />;
  }
}

function getFocusLabel(category: FocusCategory | null | undefined): string {
  const found = FOCUS_CATEGORIES.find((item) => item.id === category);
  return found ? found.label : 'General';
}

export function ChatView({
  sidebarOpen,
  onOpenSidebar,
  conversation,
  activeFocusCategory,
  focusWorkspaces,
  privacySession,
  sessionResetCounter,
  agentMode,
  onToggleAgentMode,
  sendOnEnter,
  voiceInputEnabled,
  voiceOutputEnabled = true,
  voiceAutoRead = false,
  voiceId,
  voiceSpeed = 1.0,
  voiceVolume = 1.0,
  voicePushToTalk = false,
  voiceLanguage,
  fontScale,
  isSending,
  streamingText,
  backendConnected,
  showRoutingDetails = false,
  messageRoutingMap,
  onSendMessage,
  onStopGeneration,
  onRetryLastMessage,
  onFreshStart,
  onStartFocusMode,
  onResumeFocusWorkspace,
  onExitFocusMode,
  onStartPrivacySession,
  onEndPrivacySession,
  computerPanel,
  agentPanel,
  browserPanel,
}: ChatViewProps) {
  const [draft, setDraft] = useState('');
  const [attachments, setAttachments] = useState<Array<{ meta: AttachmentItem; file: File }>>([]);
  const [isListening, setIsListening] = useState(false);
  const [interimTranscript, setInterimTranscript] = useState('');
  const [speakingMessageId, setSpeakingMessageId] = useState<string | null>(null);
  const [voiceNotice, setVoiceNotice] = useState<string | null>(null);
  const [focusMenuOpen, setFocusMenuOpen] = useState(false);
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirmState | null>(null);
  const [expandedRoutingIds, setExpandedRoutingIds] = useState<Record<string, boolean>>({});

  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const focusMenuRef = useRef<HTMLDivElement>(null);
  const lastAutoReadIdRef = useRef<string | null>(null);
  const voiceTranscriptRef = useRef<string>('');

  const isPrivacyActive = privacySession !== null;
  const activeMessages = isPrivacyActive
    ? privacySession.messages
    : conversation?.messages ?? [];

  const textSizeClass =
    fontScale === 'small' ? 'text-[13px]' : fontScale === 'large' ? 'text-base' : 'text-[15px]';

  // Clear local composer state when switching to a Fresh Start or ending Privacy Session.
  useEffect(() => {
    setDraft('');
    setAttachments([]);
    setVoiceNotice(null);
    setFocusMenuOpen(false);
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
    }
  }, [sessionResetCounter]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [activeMessages.length, isSending, streamingText]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [draft]);

  useEffect(() => {
    return () => {
      recognitionRef.current?.stop();
      stopAllSpeech();
    };
  }, []);

  // Auto-read latest assistant reply when enabled in Settings → Voice Assistant.
  useEffect(() => {
    if (!voiceOutputEnabled || !voiceAutoRead || isSending || activeMessages.length === 0) return;
    const latest = activeMessages[activeMessages.length - 1];
    if (
      latest.role === 'assistant' &&
      latest.content.trim() &&
      latest.status !== 'error' &&
      latest.status !== 'unconfigured' &&
      lastAutoReadIdRef.current !== latest.id
    ) {
      lastAutoReadIdRef.current = latest.id;
      speakText(latest.content, {
        language: detectSpokenLanguage(latest.content, voiceLanguage),
        voiceId,
        speed: voiceSpeed,
        volume: voiceVolume,
        onStart: () => setSpeakingMessageId(latest.id),
        onEnd: () => setSpeakingMessageId((cur) => (cur === latest.id ? null : cur)),
        onError: () => setSpeakingMessageId((cur) => (cur === latest.id ? null : cur)),
      });
    }
  }, [activeMessages, isSending, voiceAutoRead, voiceId, voiceLanguage, voiceOutputEnabled, voiceSpeed, voiceVolume]);

  useEffect(() => {
    if (!focusMenuOpen) return;
    const onPointerDown = (e: MouseEvent) => {
      if (focusMenuRef.current && !focusMenuRef.current.contains(e.target as Node)) {
        setFocusMenuOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setFocusMenuOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [focusMenuOpen]);

  const hasUnsavedDraft = draft.trim().length > 0 || attachments.length > 0;
  const hasPrivateMessages = isPrivacyActive && privacySession.messages.length > 0;

  const runWithConfirmation = (
    needsConfirm: boolean,
    config: Omit<PendingConfirmState, 'action'>,
    action: () => void,
  ) => {
    if (!needsConfirm) {
      action();
      return;
    }
    setPendingConfirm({ ...config, action });
  };

  const requestFreshStart = () => {
    setFocusMenuOpen(false);
    const needsConfirm = isSending || hasUnsavedDraft || hasPrivateMessages;
    const reasonParts: string[] = [];
    if (isSending) reasonParts.push('stop the current response');
    if (hasUnsavedDraft) reasonParts.push('discard your unsent message');
    if (hasPrivateMessages) reasonParts.push('permanently clear temporary Privacy Session messages');

    runWithConfirmation(
      needsConfirm,
      {
        title: 'Start a fresh workspace?',
        description: `This will ${reasonParts.join(' and ')}. Saved conversations, Focus workspaces, projects, and files will remain intact.`,
        confirmLabel: 'Fresh Start',
        destructive: hasPrivateMessages,
      },
      onFreshStart,
    );
  };

  const requestStartFocus = (category: FocusCategory) => {
    setFocusMenuOpen(false);
    const needsConfirm = isSending || hasUnsavedDraft || hasPrivateMessages;
    runWithConfirmation(
      needsConfirm,
      {
        title: `Open ${getFocusLabel(category)} Focus Mode?`,
        description: hasPrivateMessages
          ? 'Switching to Focus Mode will end and clear your temporary Privacy Session messages. Your saved chat history stays untouched.'
          : 'This will open an isolated task workspace with clean context. Any unsent draft or active response in the current view will be discarded.',
        confirmLabel: 'Start Focus Mode',
        destructive: hasPrivateMessages,
      },
      () => onStartFocusMode(category),
    );
  };

  const requestResumeFocus = (convId: string) => {
    setFocusMenuOpen(false);
    if (!isPrivacyActive && conversation?.id === convId) return;
    const needsConfirm = isSending || hasUnsavedDraft || hasPrivateMessages;
    runWithConfirmation(
      needsConfirm,
      {
        title: 'Resume Focus workspace?',
        description: hasPrivateMessages
          ? 'Resuming this Focus workspace will end and clear your temporary Privacy Session messages.'
          : 'Any unsent draft or active generation will be discarded before resuming this Focus workspace.',
        confirmLabel: 'Resume workspace',
        destructive: hasPrivateMessages,
      },
      () => onResumeFocusWorkspace(convId),
    );
  };

  const requestExitFocus = () => {
    setFocusMenuOpen(false);
    const needsConfirm = isSending || hasUnsavedDraft;
    runWithConfirmation(
      needsConfirm,
      {
        title: 'Exit Focus Mode?',
        description:
          'Your Focus workspace conversation history stays saved so you can resume it anytime. Unsent draft text will be cleared.',
        confirmLabel: 'Exit Focus Mode',
      },
      onExitFocusMode,
    );
  };

  const requestTogglePrivacy = () => {
    setFocusMenuOpen(false);
    if (isPrivacyActive) {
      const needsConfirm = isSending || hasUnsavedDraft || hasPrivateMessages;
      runWithConfirmation(
        needsConfirm,
        {
          title: 'End Privacy Session?',
          description:
            'Ending this Privacy Session will immediately clear all temporary messages from memory and return you to your normal workspace.',
          confirmLabel: 'End Privacy Session',
          destructive: true,
        },
        onEndPrivacySession,
      );
      return;
    }

    const needsConfirm = isSending || hasUnsavedDraft;
    runWithConfirmation(
      needsConfirm,
      {
        title: 'Start Privacy Session?',
        description:
          'Temporary messages stay in memory only and are not saved to SQLite, chat history, activity logs, or backups. External AI providers may still apply their own retention policies.',
        confirmLabel: 'Start Privacy Session',
      },
      onStartPrivacySession,
    );
  };

  const handleSubmit = () => {
    const trimmed = draft.trim();
    if ((!trimmed && (isPrivacyActive || attachments.length === 0)) || isSending) {
      return;
    }
    onSendMessage(
      trimmed,
      isPrivacyActive ? [] : attachments.map((item) => item.meta),
      isPrivacyActive ? [] : attachments.map((item) => item.file),
    );
    setDraft('');
    setAttachments([]);
    setVoiceNotice(null);
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && sendOnEnter && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  const handleFileClick = () => {
    if (isPrivacyActive) {
      setVoiceNotice(
        'File uploads are disabled during Privacy Session so nothing is written to disk or managed storage.',
      );
      return;
    }
    fileInputRef.current?.click();
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    if (files.length === 0) return;

    const added = files.map((file) => ({
      file,
      meta: {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        name: file.name,
        sizeBytes: file.size,
        mimeType: file.type || 'application/octet-stream',
        kind: classifyAttachmentKind(file.type, file.name),
        addedAt: new Date().toISOString(),
      },
    }));
    setAttachments((prev) => [...prev, ...added]);
    e.target.value = '';
  };

  const handleToggleSpeakMessage = (messageId: string, text: string) => {
    if (speakingMessageId === messageId) {
      stopAllSpeech();
      setSpeakingMessageId(null);
      return;
    }
    if (!voiceOutputEnabled) {
      setVoiceNotice('Voice output is disabled in Settings → Voice Assistant.');
      return;
    }
    setVoiceNotice(null);
    const started = speakText(text, {
      language: detectSpokenLanguage(text, voiceLanguage),
      voiceId,
      speed: voiceSpeed,
      volume: voiceVolume,
      onStart: () => setSpeakingMessageId(messageId),
      onEnd: () => setSpeakingMessageId((cur) => (cur === messageId ? null : cur)),
      onError: (msg) => {
        setSpeakingMessageId((cur) => (cur === messageId ? null : cur));
        setVoiceNotice(msg);
      },
    });
    if (!started) {
      setSpeakingMessageId(null);
    }
  };

  const stopVoiceListening = () => {
    recognitionRef.current?.stop();
    setIsListening(false);
    setInterimTranscript('');
  };

  const startVoiceListening = () => {
    setVoiceNotice(null);
    if (!voiceInputEnabled) {
      setVoiceNotice('Voice input is disabled in Settings → Voice Assistant.');
      return;
    }
    // Interrupt any active speech playback before listening.
    stopAllSpeech();
    setSpeakingMessageId(null);

    const recognition = createSpeechRecognition();
    if (!recognition) {
      setVoiceNotice(
        'Voice input is unavailable in this browser/runtime. You can still type normally.',
      );
      return;
    }

    const langHint = voiceLanguage && voiceLanguage !== 'auto' ? voiceLanguage : 'en-US';
    voiceTranscriptRef.current = '';
    setInterimTranscript('');

    try {
      recognition.lang = langHint;
      recognition.continuous = false;
      recognition.interimResults = true;
      recognition.onresult = (event) => {
        let interim = '';
        let finalChunk = '';
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const item = event.results[i];
          const text = item?.[0]?.transcript ?? '';
          if (item?.isFinal) {
            finalChunk += `${text} `;
          } else {
            interim += text;
          }
        }
        if (finalChunk.trim()) {
          voiceTranscriptRef.current = `${voiceTranscriptRef.current} ${finalChunk.trim()}`.trim();
        }
        setInterimTranscript(interim.trim());
      };
      recognition.onerror = (event) => {
        setIsListening(false);
        setInterimTranscript('');
        setVoiceNotice(
          event.error === 'not-allowed'
            ? 'Microphone permission was denied. Allow microphone access in browser/OS settings.'
            : 'Voice input stopped before capturing speech.',
        );
      };
      recognition.onend = () => {
        setIsListening(false);
        setInterimTranscript('');
        const captured = voiceTranscriptRef.current.trim();
        voiceTranscriptRef.current = '';
        if (captured && !isSending) {
          // Route voice transcript through the EXACT same unified Chat pipeline as typed messages.
          onSendMessage(captured, [], []);
        }
      };
      recognitionRef.current = recognition;
      setIsListening(true);
      recognition.start();
    } catch {
      setIsListening(false);
      setInterimTranscript('');
      setVoiceNotice('Unable to start microphone input on this system.');
    }
  };

  const handleToggleVoice = () => {
    if (isListening) {
      stopVoiceListening();
    } else {
      startVoiceListening();
    }
  };

  const hasMessages = activeMessages.length > 0;
  const canSend =
    (draft.trim().length > 0 || (!isPrivacyActive && attachments.length > 0)) && !isSending;

  const isFocusActive = !isPrivacyActive && activeFocusCategory !== null;
  const headerTitle = isPrivacyActive
    ? 'Privacy Session'
    : conversation
    ? conversation.title
    : isFocusActive
    ? `${getFocusLabel(activeFocusCategory)} Focus`
    : 'New Chat';

  return (
    <div className="flex-1 flex flex-col min-w-0 h-full bg-app text-ink">
      {/* Minimal single-row header with Fresh Start, Focus Mode, and Privacy Session */}
      <header className="h-14 px-3 sm:px-6 flex items-center justify-between gap-2 sm:gap-4 border-b border-line bg-surface shrink-0">
        <div className="flex items-center gap-2.5 min-w-0">
          {!sidebarOpen && (
            <button
              type="button"
              onClick={onOpenSidebar}
              title="Open sidebar (Ctrl+B)"
              aria-label="Open sidebar"
              className="p-1.5 rounded-lg text-ink-secondary hover:text-ink hover:bg-brand-soft transition-colors cursor-pointer shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)]"
            >
              <PanelLeftOpen className="w-4 h-4" />
            </button>
          )}
          <div className="flex items-center gap-2 min-w-0">
            {isPrivacyActive && (
              <Shield className="w-4 h-4 text-brand shrink-0" aria-hidden="true" />
            )}
            {isFocusActive && (
              <FocusCategoryIcon
                category={activeFocusCategory}
                className="w-4 h-4 text-brand shrink-0"
              />
            )}
            <h1 className="text-sm font-medium truncate text-ink">{headerTitle}</h1>
          </div>
          {isFocusActive && (
            <span className="hidden sm:inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-brand-soft text-brand-soft-text text-[11px] font-medium whitespace-nowrap shrink-0">
              Focus · {getFocusLabel(activeFocusCategory)}
            </span>
          )}
          {isPrivacyActive && (
            <span className="hidden sm:inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-brand-soft text-brand-soft-text text-[11px] font-medium whitespace-nowrap shrink-0">
              <Lock className="w-3 h-3" />
              Not saved locally
            </span>
          )}
        </div>

        <div className="flex items-center gap-1 sm:gap-1.5 shrink-0">
          {agentMode && (
            <span className="hidden lg:inline-block mr-1.5 text-xs font-medium text-brand-soft-text whitespace-nowrap">
              Agent Mode ready
            </span>
          )}

          {/* 1. Fresh Start */}
          <button
            type="button"
            onClick={requestFreshStart}
            title="Fresh Start — New clean workspace without prior context"
            aria-label="Fresh Start"
            className="inline-flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-medium text-ink-secondary border border-transparent hover:border-line hover:bg-brand-soft hover:text-brand-soft-text transition-colors cursor-pointer whitespace-nowrap shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)]"
          >
            <Sparkles className="w-4 h-4 shrink-0" />
            <span className="hidden md:inline">Fresh Start</span>
          </button>

          {/* 2. Focus Mode */}
          <div className="relative" ref={focusMenuRef}>
            <button
              type="button"
              onClick={() => setFocusMenuOpen((prev) => !prev)}
              title="Focus Mode — Isolated task-specific workspace"
              aria-label="Focus Mode"
              aria-expanded={focusMenuOpen}
              aria-haspopup="menu"
              aria-pressed={isFocusActive}
              className={`inline-flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer whitespace-nowrap shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                isFocusActive
                  ? 'bg-brand text-on-brand border-brand hover:bg-brand-hover'
                  : focusMenuOpen
                  ? 'bg-brand-soft text-brand-soft-text border-line'
                  : 'text-ink-secondary border-transparent hover:border-line hover:bg-brand-soft hover:text-brand-soft-text'
              }`}
            >
              <Target className="w-4 h-4 shrink-0" />
              <span className="hidden md:inline">Focus</span>
            </button>

            {focusMenuOpen && (
              <div
                role="menu"
                aria-label="Focus Mode options"
                className="absolute right-0 mt-2 w-72 rounded-xl border border-line bg-surface text-ink shadow-xl z-40 overflow-hidden"
              >
                <div className="px-3.5 py-2.5 border-b border-line bg-surface-muted flex items-center justify-between gap-2">
                  <div>
                    <div className="text-xs font-semibold text-ink">Focus Mode</div>
                    <div className="text-[11px] text-ink-muted">
                      Isolated context per workspace
                    </div>
                  </div>
                  {isFocusActive && (
                    <button
                      type="button"
                      onClick={requestExitFocus}
                      className="btn-outline px-2 py-1 text-[11px] cursor-pointer shrink-0"
                    >
                      Exit
                    </button>
                  )}
                </div>

                <div className="p-2 space-y-0.5">
                  <div className="px-2 py-1 text-[11px] font-medium text-ink-muted">
                    Start new focus workspace
                  </div>
                  {FOCUS_CATEGORIES.map((cat) => (
                    <button
                      key={cat.id}
                      type="button"
                      role="menuitem"
                      onClick={() => requestStartFocus(cat.id)}
                      className="w-full flex items-start gap-2.5 px-2.5 py-2 rounded-lg text-left hover:bg-brand-soft transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)]"
                    >
                      <span className="mt-0.5 text-brand-soft-text">
                        <FocusCategoryIcon category={cat.id} />
                      </span>
                      <span className="min-w-0">
                        <span className="block text-xs font-medium text-ink">{cat.label}</span>
                        <span className="block text-[11px] text-ink-muted leading-snug">
                          {cat.description}
                        </span>
                      </span>
                    </button>
                  ))}
                </div>

                {focusWorkspaces.length > 0 && (
                  <div className="border-t border-line p-2 space-y-1 max-h-44 overflow-y-auto">
                    <div className="px-2 py-0.5 text-[11px] font-medium text-ink-muted">
                      Resume saved ({focusWorkspaces.length})
                    </div>
                    {focusWorkspaces.slice(0, 8).map((ws) => {
                      const isCurrent = !isPrivacyActive && conversation?.id === ws.id;
                      const cat = ws.focusCategory ?? 'general';
                      return (
                        <button
                          key={ws.id}
                          type="button"
                          role="menuitem"
                          onClick={() => requestResumeFocus(ws.id)}
                          className={`w-full flex items-center gap-2 px-2.5 py-1.5 rounded-lg text-left text-xs transition-colors cursor-pointer ${
                            isCurrent
                              ? 'bg-brand-soft text-brand-soft-text font-medium'
                              : 'text-ink-secondary hover:bg-surface-hover hover:text-ink'
                          }`}
                        >
                          <FocusCategoryIcon
                            category={cat}
                            className={`w-3.5 h-3.5 shrink-0 ${
                              isCurrent ? 'text-brand-soft-text' : 'text-ink-muted'
                            }`}
                          />
                          <span className="truncate flex-1">{ws.title}</span>
                          <span className="text-[10px] font-mono text-ink-muted shrink-0 capitalize">
                            {cat}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </div>

          {/* 3. Privacy Session */}
          <button
            type="button"
            onClick={requestTogglePrivacy}
            title={
              isPrivacyActive
                ? 'End Privacy Session and clear temporary messages'
                : 'Privacy Session — Temporary chat not saved to local history or memory'
            }
            aria-label={isPrivacyActive ? 'End Privacy Session' : 'Start Privacy Session'}
            aria-pressed={isPrivacyActive}
            className={`inline-flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer whitespace-nowrap shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
              isPrivacyActive
                ? 'bg-brand text-on-brand border-brand hover:bg-brand-hover'
                : 'text-ink-secondary border-transparent hover:border-line hover:bg-brand-soft hover:text-brand-soft-text'
            }`}
          >
            <Shield className="w-4 h-4 shrink-0" />
            <span className="hidden md:inline">
              {isPrivacyActive ? 'End Privacy' : 'Privacy'}
            </span>
          </button>
        </div>
      </header>

      {/* Active mode strips */}
      {isPrivacyActive && (
        <div
          role="status"
          className="px-4 sm:px-6 py-2 border-b border-line bg-brand-soft flex flex-wrap items-center justify-between gap-2 text-xs shrink-0"
        >
          <div className="flex items-start sm:items-center gap-2 min-w-0 text-ink">
            <Lock className="w-3.5 h-3.5 text-brand-soft-text shrink-0 mt-0.5 sm:mt-0" />
            <span className="leading-snug">
              <strong className="font-semibold text-brand-soft-text">Privacy Session active.</strong>{' '}
              Not saved to SQLite, chat history, memory, activity logs, or backups. External AI
              providers may still apply their own retention policies.
            </span>
          </div>
          <button
            type="button"
            onClick={requestTogglePrivacy}
            className="btn-outline px-2.5 py-1 text-[11px] cursor-pointer shrink-0 whitespace-nowrap"
          >
            End Privacy Session
          </button>
        </div>
      )}

      {isFocusActive && (
        <div className="px-4 sm:px-6 py-1.5 border-b border-line bg-surface-muted flex items-center justify-between gap-2 text-xs shrink-0">
          <div className="flex items-center gap-2 text-ink-secondary min-w-0">
            <FocusCategoryIcon
              category={activeFocusCategory}
              className="w-3.5 h-3.5 text-brand-soft-text shrink-0"
            />
            <span className="truncate">
              Isolated <span className="font-medium text-ink">{getFocusLabel(activeFocusCategory)}</span>{' '}
              workspace · context stays separate from other chats · global model settings unchanged
            </span>
          </div>
          <button
            type="button"
            onClick={requestExitFocus}
            className="text-[11px] font-medium text-brand-soft-text hover:underline cursor-pointer shrink-0 whitespace-nowrap"
          >
            Exit Focus Mode
          </button>
        </div>
      )}

      {/* Central conversation area */}
      <div className="flex-1 overflow-y-auto px-4 sm:px-6">
        {!hasMessages ? (
          <div className="h-full max-w-2xl mx-auto flex flex-col items-center justify-center text-center py-12 space-y-3">
            <div
              aria-hidden="true"
              className="w-10 h-10 rounded-xl bg-brand text-on-brand flex items-center justify-center text-base font-semibold tracking-tight mb-1"
            >
              {isPrivacyActive ? (
                <Shield className="w-5 h-5" />
              ) : isFocusActive ? (
                <FocusCategoryIcon category={activeFocusCategory} className="w-5 h-5" />
              ) : (
                'S'
              )}
            </div>
            <h2 className="text-2xl font-semibold tracking-tight text-ink">
              {isPrivacyActive
                ? 'Private, temporary session'
                : isFocusActive
                ? `${getFocusLabel(activeFocusCategory)} Focus Mode`
                : 'How can I help today?'}
            </h2>
            <p className="text-sm text-ink-secondary max-w-md leading-relaxed">
              {isPrivacyActive
                ? 'Messages stay strictly in temporary memory and clear when you end this session. Nothing is written to SQLite, chat history, activity logs, or backups. Note: external cloud AI providers may still retain API requests per their policies.'
                : isFocusActive
                ? `This isolated ${getFocusLabel(activeFocusCategory).toLowerCase()} workspace keeps its own separate context and saved history. Exit anytime and resume later from Focus Mode or the sidebar.`
                : 'Ask questions, draft content, plan projects, or debug code. Conversations save locally in SQLite and use your configured free local or cloud AI provider.'}
            </p>
          </div>
        ) : (
          <div className="max-w-3xl mx-auto py-8 space-y-6">
            {activeMessages.map((message, index) => {
              const isUser = message.role === 'user';
              const isErrorState =
                !isUser && (message.status === 'error' || message.status === 'unconfigured');
              const isLastMessage = index === activeMessages.length - 1;
              return (
                <article
                  key={message.id}
                  className={`flex gap-3.5 ${isUser ? 'justify-end' : 'justify-start'}`}
                >
                  {!isUser && (
                    <div
                      aria-hidden="true"
                      className="w-7 h-7 rounded-lg bg-brand text-on-brand flex items-center justify-center text-xs font-semibold shrink-0 mt-0.5"
                    >
                      {isPrivacyActive ? <Shield className="w-3.5 h-3.5" /> : 'S'}
                    </div>
                  )}

                  <div className={`space-y-2 ${isUser ? 'max-w-[78%] items-end flex flex-col' : 'max-w-[85%]'}`}>
                    {message.attachments && message.attachments.length > 0 && (
                      <div className="flex flex-wrap gap-2">
                        {message.attachments.map((file) => (
                          <div
                            key={file.id}
                            className="inline-flex items-center gap-2 px-2.5 py-1.5 rounded-lg border border-line bg-surface text-xs text-ink-secondary"
                          >
                            <AttachmentIcon kind={file.kind} />
                            <span className="max-w-[180px] truncate text-ink">{file.name}</span>
                            <span className="text-ink-muted tabular-nums font-mono">
                              {formatFileSize(file.sizeBytes)}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}

                    {message.content && (
                      <div
                        className={`${textSizeClass} leading-relaxed whitespace-pre-wrap break-words ${
                          isUser
                            ? 'px-4 py-2.5 rounded-2xl bg-brand-soft border border-line text-ink'
                            : isErrorState
                            ? 'px-3.5 py-2.5 rounded-xl border border-rose-200 dark:border-rose-900/60 bg-rose-50/80 dark:bg-rose-950/35 text-rose-800 dark:text-rose-200 flex items-start gap-2.5'
                            : 'py-1 text-ink'
                        }`}
                      >
                        {isErrorState && (
                          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-rose-600 dark:text-rose-400" />
                        )}
                        <span>{message.content}</span>
                      </div>
                    )}

                    <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-muted tabular-nums">
                      <span>{isUser ? 'You' : 'SAYRON'}</span>
                      <span aria-hidden="true">·</span>
                      <span>
                        {new Date(message.createdAt).toLocaleTimeString([], {
                          hour: '2-digit',
                          minute: '2-digit',
                        })}
                      </span>
                      {isPrivacyActive && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span className="text-brand-soft-text">Temporary</span>
                        </>
                      )}
                      {message.agentMode && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span className="text-brand-soft-text">Agent Mode</span>
                        </>
                      )}
                      {message.status === 'unconfigured' && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span className="text-rose-600 dark:text-rose-400">Provider not configured</span>
                        </>
                      )}
                      {message.status === 'error' && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span className="text-rose-600 dark:text-rose-400">Incomplete</span>
                        </>
                      )}
                      {!isUser && message.content.trim() && (
                        <>
                          <span aria-hidden="true">·</span>
                          <button
                            type="button"
                            onClick={() => handleToggleSpeakMessage(message.id, message.content)}
                            title={speakingMessageId === message.id ? 'Stop speaking' : 'Listen'}
                            aria-label={speakingMessageId === message.id ? 'Stop speaking' : 'Play response audio'}
                            className="inline-flex items-center gap-1 text-ink-muted hover:text-brand-soft-text transition-colors cursor-pointer"
                          >
                            {speakingMessageId === message.id ? (
                              <>
                                <Square className="w-2.5 h-2.5 fill-current" />
                                Stop
                              </>
                            ) : (
                              <>
                                <Volume2 className="w-3 h-3" />
                                Listen
                              </>
                            )}
                          </button>
                        </>
                      )}
                      {isErrorState && isLastMessage && backendConnected && !isSending && (
                        <>
                          <span aria-hidden="true">·</span>
                          <button
                            type="button"
                            onClick={onRetryLastMessage}
                            className="inline-flex items-center gap-1 text-brand-soft-text hover:underline font-medium cursor-pointer"
                          >
                            <RotateCcw className="w-3 h-3" />
                            Retry
                          </button>
                        </>
                      )}
                      {(() => {
                        const routing = !isUser
                          ? message.routing ?? messageRoutingMap?.[message.id] ?? null
                          : null;
                        if (!showRoutingDetails || !routing) return null;
                        const isOpen = Boolean(expandedRoutingIds[message.id]);
                        return (
                          <>
                            <span aria-hidden="true">·</span>
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedRoutingIds((prev) => ({
                                  ...prev,
                                  [message.id]: !prev[message.id],
                                }))
                              }
                              aria-expanded={isOpen}
                              className="inline-flex items-center gap-1 text-ink-muted hover:text-brand-soft-text transition-colors cursor-pointer"
                            >
                              <Info className="w-3 h-3" />
                              {isOpen ? 'Hide routing' : 'Routing info'}
                            </button>
                          </>
                        );
                      })()}
                    </div>

                    {(() => {
                      const routing = !isUser
                        ? message.routing ?? messageRoutingMap?.[message.id] ?? null
                        : null;
                      if (!showRoutingDetails || !routing || !expandedRoutingIds[message.id]) {
                        return null;
                      }
                      return (
                        <div className="mt-2 p-3 rounded-xl border border-line bg-surface-muted text-[11px] text-ink-secondary space-y-1.5">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-medium text-ink">
                              {routing.task.label} · {routing.task.complexity}
                            </span>
                            <span className="font-mono text-ink-muted">
                              {routing.latency_ms} ms
                            </span>
                          </div>
                          <div className="font-mono text-ink break-all">
                            {routing.selected_provider_name} / {routing.selected_model} (
                            {routing.selected_is_paid ? 'paid' : 'free'})
                          </div>
                          <div className="text-ink-muted">{routing.selection_reason}</div>
                          {routing.fallback_used && (
                            <div className="text-amber-700 dark:text-amber-300">
                              Fallback used ({routing.fallback_count} failed attempt
                              {routing.fallback_count === 1 ? '' : 's'})
                            </div>
                          )}
                          {routing.collaboration?.used && (
                            <div className="text-brand-soft-text">
                              Reviewed by {routing.collaboration.reviewer_provider_id} /{' '}
                              {routing.collaboration.reviewer_model}
                            </div>
                          )}
                          {routing.collaboration?.enabled &&
                            !routing.collaboration.used &&
                            routing.collaboration.note && (
                              <div className="text-ink-muted">{routing.collaboration.note}</div>
                            )}
                          {routing.attempts.length > 1 && (
                            <div className="pt-1 border-t border-line space-y-0.5 font-mono text-[10px] text-ink-muted">
                              {routing.attempts.map((att, idx) => (
                                <div key={`${att.provider_id}-${idx}`}>
                                  #{idx + 1} {att.provider_id}/{att.model_id}: {att.outcome}
                                  {att.error_code ? ` (${att.error_code})` : ''} · {att.latency_ms}ms
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      );
                    })()}
                  </div>
                </article>
              );
            })}

            {isSending && (
              <div className="flex items-start gap-3.5" aria-live="polite">
                <div
                  aria-hidden="true"
                  className="w-7 h-7 rounded-lg bg-brand text-on-brand flex items-center justify-center text-xs font-semibold shrink-0 mt-0.5"
                >
                  {isPrivacyActive ? <Shield className="w-3.5 h-3.5" /> : 'S'}
                </div>
                {streamingText ? (
                  <div className="max-w-[85%] space-y-2">
                    <div
                      className={`${textSizeClass} leading-relaxed whitespace-pre-wrap break-words py-1 text-ink`}
                    >
                      {streamingText}
                      <span
                        aria-hidden="true"
                        className="inline-block w-1.5 h-4 align-middle ml-0.5 bg-brand-accent animate-pulse"
                      />
                    </div>
                    <div className="flex items-center gap-2 text-[11px] text-ink-muted">
                      <span>SAYRON</span>
                      <span aria-hidden="true">·</span>
                      <span>Generating…</span>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-center gap-2 py-1.5 text-sm text-ink-secondary">
                    <Loader2 className="w-4 h-4 animate-spin text-brand-accent" />
                    <span>Thinking…</span>
                  </div>
                )}
              </div>
            )}

            <div ref={endRef} />
          </div>
        )}
      </div>

      {/* Bottom message composer */}
      <div className="px-4 sm:px-6 pb-5 pt-2 shrink-0">
        <div className="max-w-3xl mx-auto space-y-2">
          {voiceNotice && (
            <div
              role="status"
              className="flex items-center justify-between gap-2 px-3 py-2 text-xs rounded-lg border border-line bg-surface text-ink-secondary"
            >
              <span>{voiceNotice}</span>
              <button
                type="button"
                onClick={() => setVoiceNotice(null)}
                aria-label="Dismiss notice"
                className="text-ink-muted hover:text-ink cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          )}

          {(isListening || interimTranscript) && (
            <div
              role="status"
              className="flex items-center justify-between gap-2 px-3 py-2 text-xs rounded-lg border border-brand/30 bg-brand-soft/60 text-ink"
            >
              <span className="truncate">
                {interimTranscript ? interimTranscript : 'Listening (English / বাংলা)…'}
              </span>
              <button
                type="button"
                onClick={stopVoiceListening}
                className="text-[11px] font-medium text-brand-soft-text hover:underline cursor-pointer shrink-0"
              >
                Done
              </button>
            </div>
          )}

          {computerPanel}
          {browserPanel}
          {agentPanel}

          <div className="rounded-2xl border border-line bg-surface focus-within:border-brand-accent focus-within:ring-2 focus-within:ring-brand/20 transition-colors">
            {attachments.length > 0 && !isPrivacyActive && (
              <div className="px-3.5 pt-3 flex flex-wrap gap-2">
                {attachments.map(({ meta }) => (
                  <div
                    key={meta.id}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-brand-soft border border-line text-xs text-ink"
                  >
                    <AttachmentIcon kind={meta.kind} />
                    <span className="max-w-[160px] truncate">{meta.name}</span>
                    <span className="text-ink-muted font-mono text-[11px] tabular-nums">
                      {formatFileSize(meta.sizeBytes)}
                    </span>
                    <button
                      type="button"
                      onClick={() => setAttachments((prev) => prev.filter((item) => item.meta.id !== meta.id))}
                      aria-label={`Remove ${meta.name}`}
                      className="text-ink-muted hover:text-ink cursor-pointer"
                    >
                      <X className="w-3 h-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <textarea
              ref={textareaRef}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={handleKeyDown}
              rows={1}
              placeholder={
                isPrivacyActive
                  ? 'Private message (not saved to local history)…'
                  : agentMode
                  ? 'Describe a multi-step task for Agent Mode…'
                  : isFocusActive
                  ? `Message in ${getFocusLabel(activeFocusCategory)} Focus Mode…`
                  : 'Message SAYRON…'
              }
              aria-label="Message input"
              className={`w-full resize-none bg-transparent px-4 pt-3.5 pb-2 ${textSizeClass} text-ink placeholder:text-ink-muted focus:outline-none max-h-[180px]`}
            />

            <div className="px-2.5 pb-2.5 flex items-center justify-between gap-2">
              <div className="flex items-center gap-1">
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  onChange={handleFileChange}
                  className="hidden"
                  aria-label="Select files to attach"
                />
                <button
                  type="button"
                  onClick={handleFileClick}
                  title={
                    isPrivacyActive
                      ? 'File uploads disabled in Privacy Session'
                      : 'Attach files'
                  }
                  aria-label="Attach files"
                  className={`p-2 rounded-lg transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                    isPrivacyActive
                      ? 'text-ink-muted opacity-60 hover:bg-surface-hover'
                      : 'text-ink-secondary hover:text-brand-soft-text hover:bg-brand-soft'
                  }`}
                >
                  <Paperclip className="w-4 h-4" />
                </button>

                <button
                  type="button"
                  onClick={voicePushToTalk ? undefined : handleToggleVoice}
                  onMouseDown={voicePushToTalk ? startVoiceListening : undefined}
                  onMouseUp={voicePushToTalk ? stopVoiceListening : undefined}
                  onTouchStart={voicePushToTalk ? startVoiceListening : undefined}
                  onTouchEnd={voicePushToTalk ? stopVoiceListening : undefined}
                  title={
                    isListening
                      ? 'Stop voice input'
                      : voicePushToTalk
                      ? 'Hold to speak (English / বাংলা)'
                      : 'Speak (English / বাংলা)'
                  }
                  aria-label={isListening ? 'Stop voice input' : 'Start voice input'}
                  className={`p-2 rounded-lg transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                    isListening
                      ? 'bg-rose-100 text-rose-700 dark:bg-rose-950/60 dark:text-rose-300'
                      : 'text-ink-secondary hover:text-brand-soft-text hover:bg-brand-soft'
                  }`}
                >
                  {isListening ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
                </button>

                <button
                  type="button"
                  onClick={onToggleAgentMode}
                  aria-pressed={agentMode}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer whitespace-nowrap shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                    agentMode
                      ? 'bg-brand text-on-brand'
                      : 'text-ink-secondary hover:bg-brand-soft hover:text-brand-soft-text'
                  }`}
                >
                  <Bot className="w-3.5 h-3.5" />
                  Agent Mode
                </button>
              </div>

              {isSending ? (
                <button
                  type="button"
                  onClick={onStopGeneration}
                  title="Stop generation"
                  aria-label="Stop generation"
                  className="btn-primary p-2 cursor-pointer"
                >
                  <Square className="w-4 h-4 fill-current" />
                </button>
              ) : (
                <button
                  type="button"
                  onClick={handleSubmit}
                  disabled={!canSend}
                  title="Send message"
                  aria-label="Send message"
                  className="btn-primary p-2 cursor-pointer"
                >
                  <ArrowUp className="w-4 h-4" />
                </button>
              )}
            </div>
          </div>

          <p className="text-[11px] text-center text-ink-muted">
            {isPrivacyActive
              ? 'Privacy Session: not saved locally · external AI providers may still apply retention policies'
              : 'Conversations are saved locally · API keys stay strictly on the backend'}
          </p>
        </div>
      </div>

      <ConfirmDialog
        open={pendingConfirm !== null}
        title={pendingConfirm?.title ?? ''}
        description={pendingConfirm?.description ?? ''}
        confirmLabel={pendingConfirm?.confirmLabel ?? 'Continue'}
        destructive={pendingConfirm?.destructive}
        onCancel={() => setPendingConfirm(null)}
        onConfirm={() => {
          const action = pendingConfirm?.action;
          setPendingConfirm(null);
          action?.();
        }}
      />
    </div>
  );
}
