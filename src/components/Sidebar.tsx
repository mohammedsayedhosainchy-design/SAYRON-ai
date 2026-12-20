import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  Archive,
  ArchiveRestore,
  Check,
  ChevronDown,
  ChevronRight,
  FolderKanban,
  FolderOpen,
  FolderPlus,
  Image as ImageIcon,
  Lock,
  LockOpen,
  MessageSquare,
  MoreVertical,
  PanelLeftClose,
  Pencil,
  Pin,
  PinOff,
  Plus,
  Search,
  Settings,
  Target,
  Trash2,
  Workflow,
  X,
} from 'lucide-react';
import type { Conversation, NavSection, ProjectItem } from '../types/app';

interface SidebarProps {
  open: boolean;
  activeNav: NavSection;
  activeConversationId: string | null;
  conversations: Conversation[];
  projects: ProjectItem[];
  unlockedConversationIds: ReadonlySet<string>;
  searchQuery: string;
  searchInputRef?: React.RefObject<HTMLInputElement | null>;
  onSearchChange: (value: string) => void;
  onToggleOpen: () => void;
  onNewChat: () => void;
  onSelectNav: (nav: NavSection) => void;
  onSelectConversation: (id: string) => void;
  onRenameConversation: (id: string, title: string) => void;
  onTogglePinConversation: (id: string, nextPinned: boolean) => void;
  onToggleArchiveConversation: (id: string, nextArchived: boolean) => void;
  onOpenProjectAssign: (conv: Conversation) => void;
  onRequestLockAction: (conv: Conversation, action: 'lock' | 'relock' | 'unlock_permanent') => void;
  onRequestDeleteConversation: (conv: Conversation) => void;
  displayName: string;
  organization: string;
}

const WORKSPACE_ITEMS: Array<{
  id: Exclude<NavSection, 'chat' | 'settings'>;
  label: string;
  icon: typeof FolderKanban;
}> = [
  { id: 'projects', label: 'Projects', icon: FolderKanban },
  { id: 'media', label: 'Media Library', icon: ImageIcon },
  { id: 'files', label: 'My Files', icon: FolderOpen },
  { id: 'automations', label: 'Automations', icon: Workflow },
  { id: 'activity', label: 'Tasks & Activity', icon: Activity },
];

const LONG_PRESS_MS = 500;

function formatShortDate(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return '';
  return dt.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export function Sidebar({
  open,
  activeNav,
  activeConversationId,
  conversations,
  projects,
  unlockedConversationIds,
  searchQuery,
  searchInputRef,
  onSearchChange,
  onToggleOpen,
  onNewChat,
  onSelectNav,
  onSelectConversation,
  onRenameConversation,
  onTogglePinConversation,
  onToggleArchiveConversation,
  onOpenProjectAssign,
  onRequestLockAction,
  onRequestDeleteConversation,
  displayName,
  organization,
}: SidebarProps) {
  const fallbackSearchRef = useRef<HTMLInputElement>(null);
  const resolvedSearchRef = searchInputRef ?? fallbackSearchRef;
  const menuContainerRef = useRef<HTMLDivElement>(null);
  const longPressTimerRef = useRef<number | null>(null);
  const longPressTriggeredRef = useRef(false);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState('');
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [menuOpenUp, setMenuOpenUp] = useState(false);
  const [archivedExpanded, setArchivedExpanded] = useState(false);

  const projectNameById = useMemo(() => {
    const map = new Map<string, string>();
    for (const p of projects) {
      map.set(p.id, p.name);
    }
    return map;
  }, [projects]);

  useEffect(() => {
    if (!openMenuId) return;
    const handleOutsideClick = (event: MouseEvent) => {
      if (
        menuContainerRef.current &&
        !menuContainerRef.current.contains(event.target as Node)
      ) {
        setOpenMenuId(null);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpenMenuId(null);
      }
    };
    document.addEventListener('mousedown', handleOutsideClick);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [openMenuId]);

  useEffect(() => {
    return () => {
      if (longPressTimerRef.current !== null) {
        window.clearTimeout(longPressTimerRef.current);
      }
    };
  }, []);

  const startRename = (conv: Conversation) => {
    setOpenMenuId(null);
    setEditingId(conv.id);
    setEditingTitle(conv.title);
  };

  const commitRename = (id: string) => {
    const trimmed = editingTitle.trim();
    if (trimmed) {
      onRenameConversation(id, trimmed);
    }
    setEditingId(null);
    setEditingTitle('');
  };

  const clearLongPress = () => {
    if (longPressTimerRef.current !== null) {
      window.clearTimeout(longPressTimerRef.current);
      longPressTimerRef.current = null;
    }
  };

  const toggleMenuForConversation = (id: string, triggerEl?: HTMLElement | null) => {
    if (openMenuId === id) {
      setOpenMenuId(null);
      return;
    }
    if (triggerEl && typeof window !== 'undefined') {
      const rect = triggerEl.getBoundingClientRect();
      setMenuOpenUp(window.innerHeight - rect.bottom < 250);
    } else {
      setMenuOpenUp(false);
    }
    setOpenMenuId(id);
  };

  const trimmedQuery = searchQuery.trim().toLowerCase();
  const filteredConversations = useMemo(() => {
    const matches = conversations.filter((conv) => {
      if (!trimmedQuery) return true;
      if (conv.title.toLowerCase().includes(trimmedQuery)) return true;
      if (conv.focusCategory && conv.focusCategory.toLowerCase().includes(trimmedQuery)) return true;
      if (conv.projectId) {
        const projName = projectNameById.get(conv.projectId);
        if (projName && projName.toLowerCase().includes(trimmedQuery)) return true;
      }
      // Never search message content of locked conversations unless unlocked in RAM.
      const isLockedHidden = Boolean(conv.isLocked) && !unlockedConversationIds.has(conv.id);
      if (isLockedHidden) return false;
      return conv.messages.some((msg) => msg.content.toLowerCase().includes(trimmedQuery));
    });
    return matches.sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  }, [conversations, projectNameById, trimmedQuery, unlockedConversationIds]);

  const pinnedConversations = filteredConversations.filter(
    (conv) => !conv.isArchived && conv.isPinned,
  );
  const recentConversations = filteredConversations.filter(
    (conv) => !conv.isArchived && !conv.isPinned,
  );
  const archivedConversations = filteredConversations.filter((conv) => conv.isArchived);

  const showArchivedItems =
    archivedExpanded || (trimmedQuery.length > 0 && archivedConversations.length > 0);

  if (!open) {
    return null;
  }

  const renderConversationRow = (conv: Conversation) => {
    const isActive = activeNav === 'chat' && activeConversationId === conv.id;
    const isEditing = editingId === conv.id;
    const isMenuOpen = openMenuId === conv.id;
    const isUnlockedInSession = Boolean(conv.isLocked) && unlockedConversationIds.has(conv.id);
    const projectName = conv.projectId ? projectNameById.get(conv.projectId) : undefined;
    const timestampLabel = formatShortDate(conv.updatedAt);

    return (
      <li
        key={conv.id}
        className={`group relative ${isMenuOpen ? 'z-40' : ''}`}
        ref={isMenuOpen ? (el) => {
          menuContainerRef.current = el as unknown as HTMLDivElement;
        } : undefined}
      >
        {isEditing ? (
          <div className="flex items-center gap-1 px-1.5 py-1">
            <input
              type="text"
              value={editingTitle}
              onChange={(e) => setEditingTitle(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') commitRename(conv.id);
                if (e.key === 'Escape') {
                  setEditingId(null);
                  setEditingTitle('');
                }
              }}
              autoFocus
              aria-label="New conversation title"
              className="sayron-input flex-1 min-w-0 px-2 py-1 text-xs"
            />
            <button
              type="button"
              onClick={() => commitRename(conv.id)}
              aria-label="Save title"
              className="p-1 text-brand-soft-text hover:text-brand cursor-pointer"
            >
              <Check className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={() => {
                setEditingId(null);
                setEditingTitle('');
              }}
              aria-label="Cancel rename"
              className="p-1 text-ink-muted hover:text-ink cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        ) : (
          <>
            <button
              type="button"
              title={`${conv.title}${timestampLabel ? ` • ${timestampLabel}` : ''}${projectName ? ` • ${projectName}` : ''}`}
              onClick={() => {
                if (longPressTriggeredRef.current) {
                  longPressTriggeredRef.current = false;
                  return;
                }
                onSelectConversation(conv.id);
              }}
              onTouchStart={(e) => {
                const target = e.currentTarget;
                longPressTriggeredRef.current = false;
                clearLongPress();
                longPressTimerRef.current = window.setTimeout(() => {
                  longPressTriggeredRef.current = true;
                  toggleMenuForConversation(conv.id, target);
                }, LONG_PRESS_MS);
              }}
              onTouchEnd={clearLongPress}
              onTouchMove={clearLongPress}
              onTouchCancel={clearLongPress}
              className={`w-full flex items-center gap-2 pl-2.5 pr-8 py-2 text-left text-xs rounded-lg transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                isActive
                  ? 'bg-brand-soft text-brand-soft-text font-medium'
                  : 'text-ink-secondary hover:bg-surface-hover hover:text-ink'
              }`}
            >
              {conv.isLocked ? (
                isUnlockedInSession ? (
                  <LockOpen
                    aria-label="Locked conversation (unlocked for this session)"
                    className="w-3.5 h-3.5 shrink-0 text-brand"
                  />
                ) : (
                  <Lock
                    aria-label="Locked conversation"
                    className="w-3.5 h-3.5 shrink-0 text-brand"
                  />
                )
              ) : conv.workspaceType === 'focus' ? (
                <Target
                  aria-label={`Focus workspace (${conv.focusCategory ?? 'general'})`}
                  className={`w-3.5 h-3.5 shrink-0 ${
                    isActive ? 'text-brand-soft-text' : 'text-brand'
                  }`}
                />
              ) : conv.isArchived ? (
                <Archive
                  aria-label="Archived conversation"
                  className="w-3.5 h-3.5 shrink-0 text-ink-muted"
                />
              ) : (
                <MessageSquare
                  className={`w-3.5 h-3.5 shrink-0 ${
                    isActive ? 'text-brand-soft-text' : 'text-ink-muted'
                  }`}
                />
              )}

              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5 min-w-0">
                  <span className="truncate flex-1">{conv.title}</span>
                  {conv.isPinned && !conv.isArchived && (
                    <Pin
                      aria-label="Pinned"
                      className="w-2.5 h-2.5 shrink-0 text-brand"
                    />
                  )}
                </div>
                {(projectName || (conv.workspaceType === 'focus' && conv.focusCategory)) && (
                  <div className="flex items-center gap-1.5 mt-0.5 text-[10px] text-ink-muted truncate">
                    {conv.workspaceType === 'focus' && conv.focusCategory && (
                      <span className="font-mono capitalize">{conv.focusCategory}</span>
                    )}
                    {projectName && (
                      <span className="truncate inline-flex items-center gap-0.5">
                        <FolderKanban className="w-2.5 h-2.5 shrink-0" />
                        <span className="truncate">{projectName}</span>
                      </span>
                    )}
                  </div>
                )}
              </div>
            </button>

            <div
              className={`absolute right-1 top-1/2 -translate-y-1/2 flex items-center transition-opacity ${
                isMenuOpen || isActive
                  ? 'opacity-100'
                  : 'opacity-100 md:opacity-0 md:group-hover:opacity-100 md:focus-within:opacity-100'
              }`}
            >
              <button
                type="button"
                aria-label={`Conversation options for ${conv.title}`}
                aria-haspopup="menu"
                aria-expanded={isMenuOpen}
                onClick={(e) => {
                  e.stopPropagation();
                  toggleMenuForConversation(conv.id, e.currentTarget);
                }}
                className={`p-1 rounded-md transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--brand-focus)] ${
                  isMenuOpen
                    ? 'bg-brand-soft text-brand-soft-text'
                    : 'text-ink-muted hover:text-ink hover:bg-surface-hover'
                }`}
              >
                <MoreVertical className="w-3.5 h-3.5" />
              </button>
            </div>

            {isMenuOpen && (
              <div
                role="menu"
                aria-label={`Actions for ${conv.title}`}
                onClick={(e) => e.stopPropagation()}
                className={`absolute right-1 w-48 rounded-xl border border-line bg-surface text-ink shadow-xl py-1.5 z-50 ${
                  menuOpenUp ? 'bottom-full mb-1' : 'top-full mt-1'
                }`}
              >
                {!conv.isArchived && (
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setOpenMenuId(null);
                      onTogglePinConversation(conv.id, !conv.isPinned);
                    }}
                    className="w-full flex items-center gap-2.5 px-3 py-1.5 text-left text-xs text-ink hover:bg-brand-soft hover:text-brand-soft-text transition-colors cursor-pointer"
                  >
                    {conv.isPinned ? (
                      <>
                        <PinOff className="w-3.5 h-3.5 shrink-0" />
                        <span>Unpin Chat</span>
                      </>
                    ) : (
                      <>
                        <Pin className="w-3.5 h-3.5 shrink-0" />
                        <span>Pin Chat</span>
                      </>
                    )}
                  </button>
                )}

                <button
                  type="button"
                  role="menuitem"
                  onClick={() => startRename(conv)}
                  className="w-full flex items-center gap-2.5 px-3 py-1.5 text-left text-xs text-ink hover:bg-brand-soft hover:text-brand-soft-text transition-colors cursor-pointer"
                >
                  <Pencil className="w-3.5 h-3.5 shrink-0" />
                  <span>Rename</span>
                </button>

                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setOpenMenuId(null);
                    onOpenProjectAssign(conv);
                  }}
                  className="w-full flex items-center gap-2.5 px-3 py-1.5 text-left text-xs text-ink hover:bg-brand-soft hover:text-brand-soft-text transition-colors cursor-pointer"
                >
                  <FolderPlus className="w-3.5 h-3.5 shrink-0" />
                  <span>{conv.projectId ? 'Manage Project' : 'Add to Project'}</span>
                </button>

                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setOpenMenuId(null);
                    onToggleArchiveConversation(conv.id, !conv.isArchived);
                  }}
                  className="w-full flex items-center gap-2.5 px-3 py-1.5 text-left text-xs text-ink hover:bg-brand-soft hover:text-brand-soft-text transition-colors cursor-pointer"
                >
                  {conv.isArchived ? (
                    <>
                      <ArchiveRestore className="w-3.5 h-3.5 shrink-0" />
                      <span>Restore Chat</span>
                    </>
                  ) : (
                    <>
                      <Archive className="w-3.5 h-3.5 shrink-0" />
                      <span>Archive Chat</span>
                    </>
                  )}
                </button>

                {!conv.isLocked ? (
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setOpenMenuId(null);
                      onRequestLockAction(conv, 'lock');
                    }}
                    className="w-full flex items-center gap-2.5 px-3 py-1.5 text-left text-xs text-ink hover:bg-brand-soft hover:text-brand-soft-text transition-colors cursor-pointer"
                  >
                    <Lock className="w-3.5 h-3.5 shrink-0" />
                    <span>Lock Chat</span>
                  </button>
                ) : (
                  <>
                    {isUnlockedInSession && (
                      <button
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          setOpenMenuId(null);
                          onRequestLockAction(conv, 'relock');
                        }}
                        className="w-full flex items-center gap-2.5 px-3 py-1.5 text-left text-xs text-ink hover:bg-brand-soft hover:text-brand-soft-text transition-colors cursor-pointer"
                      >
                        <Lock className="w-3.5 h-3.5 shrink-0" />
                        <span>Re-lock Now</span>
                      </button>
                    )}
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setOpenMenuId(null);
                        onRequestLockAction(conv, 'unlock_permanent');
                      }}
                      className="w-full flex items-center gap-2.5 px-3 py-1.5 text-left text-xs text-ink hover:bg-brand-soft hover:text-brand-soft-text transition-colors cursor-pointer"
                    >
                      <LockOpen className="w-3.5 h-3.5 shrink-0" />
                      <span>Remove Lock</span>
                    </button>
                  </>
                )}

                <div className="my-1 border-t border-line" />

                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setOpenMenuId(null);
                    onRequestDeleteConversation(conv);
                  }}
                  className="w-full flex items-center gap-2.5 px-3 py-1.5 text-left text-xs text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 transition-colors cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5 shrink-0" />
                  <span>Delete Chat</span>
                </button>
              </div>
            )}
          </>
        )}
      </li>
    );
  };

  return (
    <aside
      aria-label="Primary sidebar"
      className="w-[264px] shrink-0 h-full flex flex-col border-r border-line bg-sidebar text-ink select-none z-30"
    >
      {/* Top brand row */}
      <div className="h-14 px-4 flex items-center justify-between gap-2 border-b border-line shrink-0">
        <button
          type="button"
          onClick={onNewChat}
          className="flex items-center gap-2.5 text-left cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/40 rounded-md px-1 py-0.5 whitespace-nowrap shrink-0"
        >
          <span
            aria-hidden="true"
            className="w-6 h-6 rounded-md bg-brand text-on-brand flex items-center justify-center font-semibold text-xs tracking-tight"
          >
            S
          </span>
          <span className="font-semibold text-sm tracking-tight text-ink">
            SAYRON
          </span>
        </button>

        <button
          type="button"
          onClick={onToggleOpen}
          title="Collapse sidebar (Ctrl+B)"
          aria-label="Collapse sidebar"
          className="p-1.5 rounded-md text-ink-secondary hover:text-ink hover:bg-brand-soft transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/40"
        >
          <PanelLeftClose className="w-4 h-4" />
        </button>
      </div>

      {/* New Chat & Search */}
      <div className="p-3 space-y-2.5 shrink-0">
        <button
          type="button"
          onClick={onNewChat}
          className="btn-primary w-full flex items-center justify-center gap-2 px-3 py-2 text-sm cursor-pointer whitespace-nowrap shrink-0"
        >
          <Plus className="w-4 h-4" />
          New Chat
        </button>

        <div className="relative">
          <Search
            aria-hidden="true"
            className="w-3.5 h-3.5 text-ink-muted absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none"
          />
          <input
            ref={resolvedSearchRef}
            type="text"
            value={searchQuery}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Search conversations"
            aria-label="Search conversations"
            className="sayron-input w-full pl-8 pr-7 py-1.5 text-xs"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => onSearchChange('')}
              aria-label="Clear search"
              className="absolute right-2 top-1/2 -translate-y-1/2 text-ink-muted hover:text-ink cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Scrollable workspace nav + saved conversation history */}
      <div className="flex-1 overflow-y-auto px-3 pb-3 space-y-5">
        <nav aria-label="Workspace sections" className="space-y-0.5">
          {WORKSPACE_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeNav === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => onSelectNav(item.id)}
                className={`w-full flex items-center gap-2.5 px-2.5 py-2 text-sm rounded-lg transition-colors cursor-pointer whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/40 ${
                  active
                    ? 'bg-brand-soft text-brand-soft-text font-medium'
                    : 'text-ink-secondary hover:bg-surface-hover hover:text-ink'
                }`}
              >
                <Icon className={`w-4 h-4 shrink-0 ${active ? 'text-brand-soft-text' : 'text-ink-muted'}`} />
                <span className="truncate">{item.label}</span>
              </button>
            );
          })}
        </nav>

        <section aria-label="Conversation history" className="space-y-4">
          {filteredConversations.length === 0 ? (
            <div className="space-y-1.5">
              <div className="px-2.5 flex items-center justify-between text-xs text-ink-muted">
                <span className="font-medium">History</span>
                <span className="tabular-nums font-mono text-[11px]">0</span>
              </div>
              <p className="px-2.5 py-1 text-xs text-ink-muted leading-relaxed">
                {conversations.length === 0
                  ? 'No saved conversations yet. Start a chat to save it automatically.'
                  : 'No conversations match your search.'}
              </p>
            </div>
          ) : (
            <>
              {/* Pinned */}
              {pinnedConversations.length > 0 && (
                <div className="space-y-1">
                  <div className="px-2.5 flex items-center justify-between text-[11px] text-ink-muted">
                    <span className="font-medium inline-flex items-center gap-1.5">
                      <Pin className="w-3 h-3 text-brand" />
                      Pinned
                    </span>
                    <span className="tabular-nums font-mono">{pinnedConversations.length}</span>
                  </div>
                  <ul className="space-y-0.5">
                    {pinnedConversations.map(renderConversationRow)}
                  </ul>
                </div>
              )}

              {/* Recent */}
              <div className="space-y-1">
                <div className="px-2.5 flex items-center justify-between text-[11px] text-ink-muted">
                  <span className="font-medium">Recent</span>
                  <span className="tabular-nums font-mono">{recentConversations.length}</span>
                </div>
                {recentConversations.length === 0 ? (
                  <p className="px-2.5 py-1 text-[11px] text-ink-muted">
                    No active recent chats.
                  </p>
                ) : (
                  <ul className="space-y-0.5">
                    {recentConversations.map(renderConversationRow)}
                  </ul>
                )}
              </div>

              {/* Archived */}
              {archivedConversations.length > 0 && (
                <div className="space-y-1 pt-1 border-t border-line">
                  <button
                    type="button"
                    onClick={() => setArchivedExpanded((prev) => !prev)}
                    aria-expanded={showArchivedItems}
                    className="w-full px-2.5 py-1 flex items-center justify-between text-[11px] text-ink-muted hover:text-ink rounded-md transition-colors cursor-pointer"
                  >
                    <span className="font-medium inline-flex items-center gap-1.5">
                      {showArchivedItems ? (
                        <ChevronDown className="w-3 h-3" />
                      ) : (
                        <ChevronRight className="w-3 h-3" />
                      )}
                      <Archive className="w-3 h-3" />
                      Archived
                    </span>
                    <span className="tabular-nums font-mono">{archivedConversations.length}</span>
                  </button>
                  {showArchivedItems && (
                    <ul className="space-y-0.5">
                      {archivedConversations.map(renderConversationRow)}
                    </ul>
                  )}
                </div>
              )}
            </>
          )}
        </section>
      </div>

      {/* Bottom Settings & Profile */}
      <div className="p-3 border-t border-line space-y-1 shrink-0">
        <button
          type="button"
          onClick={() => onSelectNav('settings')}
          className={`w-full flex items-center gap-2.5 px-2.5 py-2 text-sm rounded-lg transition-colors cursor-pointer whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/40 ${
            activeNav === 'settings'
              ? 'bg-brand-soft text-brand-soft-text font-medium'
              : 'text-ink-secondary hover:bg-surface-hover hover:text-ink'
          }`}
        >
          <Settings
            className={`w-4 h-4 shrink-0 ${
              activeNav === 'settings' ? 'text-brand-soft-text' : 'text-ink-muted'
            }`}
          />
          <span>Settings</span>
        </button>

        <div className="px-2.5 pt-1.5 flex items-center justify-between text-xs text-ink-muted">
          <span className="truncate font-medium text-ink">{displayName}</span>
          <span className="truncate ml-2">{organization}</span>
        </div>
      </div>
    </aside>
  );
}
