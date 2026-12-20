"""Versioned SQLite schema migrations for SAYRON (Stage 1 -> Stage 3)."""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone

logger = logging.getLogger("sayron.db.migrations")

LATEST_SCHEMA_VERSION = 10

MIGRATION_V1_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info',
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

MIGRATION_V2_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
    project_id TEXT NULL REFERENCES projects(id) ON DELETE SET NULL,
    agent_mode_used INTEGER NOT NULL DEFAULT 0 CHECK(agent_mode_used IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL CHECK(seq >= 1),
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL DEFAULT '',
    agent_mode INTEGER NOT NULL DEFAULT 0 CHECK(agent_mode IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'sent' CHECK(status IN ('sent', 'pending', 'unconfigured', 'error')),
    created_at TEXT NOT NULL,
    UNIQUE(conversation_id, seq)
);

CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL UNIQUE,
    relative_path TEXT NOT NULL UNIQUE,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    kind TEXT NOT NULL CHECK(kind IN ('image', 'video', 'audio', 'document')),
    size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
    sha256 TEXT NOT NULL,
    conversation_id TEXT NULL REFERENCES conversations(id) ON DELETE SET NULL,
    message_id TEXT NULL REFERENCES messages(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_settings (
    namespace TEXT PRIMARY KEY,
    data_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_preferences (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Stores provider metadata only; NEVER stores raw API keys or secrets.
CREATE TABLE IF NOT EXISTS provider_configs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tier TEXT NOT NULL CHECK(tier IN ('free-local', 'free-tier', 'optional-paid')),
    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
    base_url TEXT NOT NULL DEFAULT '',
    credential_ref TEXT NOT NULL DEFAULT '',
    is_configured INTEGER NOT NULL DEFAULT 0 CHECK(is_configured IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
    task_type TEXT NOT NULL DEFAULT 'general',
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued', 'running', 'paused', 'completed', 'failed', 'cancelled')),
    detail TEXT NOT NULL DEFAULT '',
    conversation_id TEXT NULL REFERENCES conversations(id) ON DELETE SET NULL,
    project_id TEXT NULL REFERENCES projects(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    entity_type TEXT NULL,
    entity_id TEXT NULL,
    severity TEXT NOT NULL DEFAULT 'info' CHECK(severity IN ('debug', 'info', 'warning', 'error')),
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    description TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conversations_updated_at ON conversations(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_conversations_project_id ON conversations(project_id);
CREATE INDEX IF NOT EXISTS idx_messages_conversation_seq ON messages(conversation_id, seq);
CREATE INDEX IF NOT EXISTS idx_files_conversation_id ON files(conversation_id);
CREATE INDEX IF NOT EXISTS idx_files_message_id ON files(message_id);
CREATE INDEX IF NOT EXISTS idx_files_kind ON files(kind);
CREATE INDEX IF NOT EXISTS idx_tasks_status_updated ON tasks(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_activity_logs_created_at ON activity_logs(created_at DESC);
"""

# Stage 5 non-secret provider metadata columns (no raw secrets ever stored).
PROVIDER_V3_COLUMNS: tuple[tuple[str, str], ...] = (
    ("provider_type", "TEXT NOT NULL DEFAULT 'openai_compat'"),
    ("default_model", "TEXT NOT NULL DEFAULT ''"),
    ("models_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("timeout_seconds", "REAL NOT NULL DEFAULT 90.0"),
    ("is_custom", "INTEGER NOT NULL DEFAULT 0"),
    ("last_checked_at", "TEXT NULL"),
    ("last_connected_at", "TEXT NULL"),
    ("last_status", "TEXT NOT NULL DEFAULT 'untested'"),
    ("last_error", "TEXT NOT NULL DEFAULT ''"),
)

# Focus Mode workspace metadata (additive, non-destructive; existing rows stay 'standard').
CONVERSATIONS_V4_COLUMNS: tuple[tuple[str, str], ...] = (
    ("workspace_type", "TEXT NOT NULL DEFAULT 'standard'"),
    ("focus_category", "TEXT NULL"),
)

# Chat History Management metadata (additive, non-destructive; preserves all existing rows & timestamps).
CONVERSATIONS_V5_COLUMNS: tuple[tuple[str, str], ...] = (
    ("is_pinned", "INTEGER NOT NULL DEFAULT 0 CHECK(is_pinned IN (0, 1))"),
    ("pinned_at", "TEXT NULL"),
    ("is_archived", "INTEGER NOT NULL DEFAULT 0 CHECK(is_archived IN (0, 1))"),
    ("archived_at", "TEXT NULL"),
    ("is_locked", "INTEGER NOT NULL DEFAULT 0 CHECK(is_locked IN (0, 1))"),
    ("locked_at", "TEXT NULL"),
)

# Stage 7 Advanced Memory & Context Management (strictly additive; preserves all existing tables and rows).
MIGRATION_V6_SQL = """
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL CHECK(scope IN ('global', 'project', 'conversation', 'focus', 'preference')),
    memory_key TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL CHECK(length(trim(content)) > 0),
    category TEXT NOT NULL DEFAULT 'fact' CHECK(category IN (
        'fact', 'preference', 'instruction', 'project_goal',
        'architecture', 'decision', 'progress', 'pending_task', 'summary'
    )),
    project_id TEXT NULL REFERENCES projects(id) ON DELETE CASCADE,
    conversation_id TEXT NULL REFERENCES conversations(id) ON DELETE SET NULL,
    focus_category TEXT NULL,
    source_type TEXT NOT NULL DEFAULT 'manual' CHECK(source_type IN (
        'manual', 'conversation', 'approved_suggestion', 'project', 'voice', 'computer_operator'
    )),
    source_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'pending_approval', 'superseded', 'archived')),
    confidence REAL NOT NULL DEFAULT 1.0,
    is_pinned INTEGER NOT NULL DEFAULT 0 CHECK(is_pinned IN (0, 1)),
    tokens_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    previous_content TEXT NOT NULL,
    new_content TEXT NOT NULL,
    change_reason TEXT NOT NULL DEFAULT 'updated',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_summaries (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    summary TEXT NOT NULL,
    key_decisions_json TEXT NOT NULL DEFAULT '[]',
    unresolved_tasks_json TEXT NOT NULL DEFAULT '[]',
    message_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memories_scope_status ON memories(scope, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_project_id ON memories(project_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_focus ON memories(focus_category, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_memories_key ON memories(memory_key, scope, project_id);
CREATE INDEX IF NOT EXISTS idx_memory_history_memory_id ON memory_history(memory_id, created_at DESC);
"""

# Stage 9 Autonomous Agent Mode persistence (strictly additive; preserves all existing tables and rows).
MIGRATION_V7_SQL = """
CREATE TABLE IF NOT EXISTS agent_tasks (
    task_id TEXT PRIMARY KEY,
    goal TEXT NOT NULL CHECK(length(trim(goal)) > 0),
    status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN (
        'draft', 'planning', 'plan_preview', 'approved', 'running', 'paused',
        'awaiting_approval', 'completed', 'partial', 'failed', 'rejected',
        'cancelled', 'emergency_stopped'
    )),
    priority TEXT NOT NULL DEFAULT 'normal' CHECK(priority IN ('low', 'normal', 'high', 'critical')),
    complexity TEXT NOT NULL DEFAULT 'simple' CHECK(complexity IN ('simple', 'moderate', 'complex')),
    project_id TEXT NULL REFERENCES projects(id) ON DELETE SET NULL,
    focus_category TEXT NULL,
    fresh_start INTEGER NOT NULL DEFAULT 0 CHECK(fresh_start IN (0, 1)),
    allow_parallel INTEGER NOT NULL DEFAULT 1 CHECK(allow_parallel IN (0, 1)),
    allow_replan INTEGER NOT NULL DEFAULT 1 CHECK(allow_replan IN (0, 1)),
    notify_voice INTEGER NOT NULL DEFAULT 0 CHECK(notify_voice IN (0, 1)),
    allow_paid_once INTEGER NOT NULL DEFAULT 0 CHECK(allow_paid_once IN (0, 1)),
    current_plan_id TEXT NULL,
    current_step_id TEXT NULL,
    progress_pct INTEGER NOT NULL DEFAULT 0 CHECK(progress_pct >= 0 AND progress_pct <= 100),
    error_message TEXT NOT NULL DEFAULT '',
    replan_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_plans (
    plan_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES agent_tasks(task_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    summary TEXT NOT NULL DEFAULT '',
    goal_interpretation TEXT NOT NULL DEFAULT '',
    complexity TEXT NOT NULL DEFAULT 'simple',
    priority TEXT NOT NULL DEFAULT 'normal',
    planner_source TEXT NOT NULL DEFAULT 'deterministic_fallback',
    required_capabilities_json TEXT NOT NULL DEFAULT '[]',
    parent_plan_id TEXT NULL,
    replan_reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'preview' CHECK(status IN ('preview', 'approved', 'rejected', 'superseded')),
    created_at TEXT NOT NULL,
    approved_at TEXT NULL
);

CREATE TABLE IF NOT EXISTS agent_plan_steps (
    plan_id TEXT NOT NULL REFERENCES agent_plans(plan_id) ON DELETE CASCADE,
    step_id TEXT NOT NULL,
    order_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    capability TEXT NOT NULL,
    action_type TEXT NOT NULL,
    params_json TEXT NOT NULL DEFAULT '{}',
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    risk_level TEXT NOT NULL DEFAULT 'low' CHECK(risk_level IN ('low', 'moderate', 'high', 'critical')),
    requires_approval INTEGER NOT NULL DEFAULT 0 CHECK(requires_approval IN (0, 1)),
    approval_reason TEXT NOT NULL DEFAULT '',
    safe_parallel INTEGER NOT NULL DEFAULT 0 CHECK(safe_parallel IN (0, 1)),
    verification_rule TEXT NOT NULL DEFAULT '',
    max_retries INTEGER NOT NULL DEFAULT 1,
    retry_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN (
        'pending', 'awaiting_approval', 'approved', 'rejected', 'running',
        'completed', 'failed', 'skipped', 'cancelled'
    )),
    action_fingerprint TEXT NOT NULL DEFAULT '',
    approved_fingerprint TEXT NOT NULL DEFAULT '',
    result_summary TEXT NOT NULL DEFAULT '',
    verification_passed INTEGER NULL CHECK(verification_passed IS NULL OR verification_passed IN (0, 1)),
    verification_note TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    started_at TEXT NULL,
    completed_at TEXT NULL,
    PRIMARY KEY (plan_id, step_id)
);

CREATE TABLE IF NOT EXISTS agent_approvals (
    approval_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES agent_tasks(task_id) ON DELETE CASCADE,
    plan_id TEXT NOT NULL REFERENCES agent_plans(plan_id) ON DELETE CASCADE,
    step_id TEXT NULL,
    scope TEXT NOT NULL CHECK(scope IN ('plan', 'step')),
    action_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    risk_level TEXT NOT NULL DEFAULT 'moderate',
    reason TEXT NOT NULL DEFAULT '',
    action_fingerprint TEXT NOT NULL,
    params_preview_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'approved', 'rejected', 'invalidated')),
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT NULL
);

CREATE TABLE IF NOT EXISTS agent_execution_results (
    result_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES agent_tasks(task_id) ON DELETE CASCADE,
    plan_id TEXT NOT NULL REFERENCES agent_plans(plan_id) ON DELETE CASCADE,
    step_id TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL CHECK(status IN ('completed', 'failed', 'skipped', 'cancelled')),
    verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0, 1)),
    verification_note TEXT NOT NULL DEFAULT '',
    output_summary TEXT NOT NULL DEFAULT '',
    output_data_json TEXT NOT NULL DEFAULT '{}',
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    duration_ms REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_tasks_status ON agent_tasks(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_project ON agent_tasks(project_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_plans_task ON agent_plans(task_id, revision DESC);
CREATE INDEX IF NOT EXISTS idx_agent_steps_plan ON agent_plan_steps(plan_id, order_index ASC);
CREATE INDEX IF NOT EXISTS idx_agent_approvals_task ON agent_approvals(task_id, status);
CREATE INDEX IF NOT EXISTS idx_agent_results_task ON agent_execution_results(task_id, created_at ASC);
"""

# Stage 10 Browser Automation persistence (strictly additive; preserves all existing tables and rows).
MIGRATION_V8_SQL = """
CREATE TABLE IF NOT EXISTS browser_sessions (
    session_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'idle',
    headless INTEGER NOT NULL DEFAULT 1 CHECK(headless IN (0, 1)),
    driver_type TEXT NOT NULL DEFAULT 'mock',
    current_url TEXT NOT NULL DEFAULT '',
    current_title TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS browser_tasks (
    task_id TEXT PRIMARY KEY,
    instruction TEXT NOT NULL CHECK(length(trim(instruction)) > 0),
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN (
        'pending', 'running', 'awaiting_approval', 'completed', 'partial',
        'failed', 'cancelled', 'emergency_stopped'
    )),
    current_url TEXT NOT NULL DEFAULT '',
    current_step TEXT NOT NULL DEFAULT '',
    progress_pct INTEGER NOT NULL DEFAULT 0 CHECK(progress_pct >= 0 AND progress_pct <= 100),
    results_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS browser_history (
    history_id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    visited_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS browser_downloads (
    download_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    url TEXT NOT NULL,
    file_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    risk_level TEXT NOT NULL DEFAULT 'low',
    approved INTEGER NOT NULL DEFAULT 0 CHECK(approved IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'completed',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS browser_approvals (
    approval_id TEXT PRIMARY KEY,
    task_id TEXT NULL REFERENCES browser_tasks(task_id) ON DELETE CASCADE,
    action_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    risk_level TEXT NOT NULL DEFAULT 'moderate',
    reason TEXT NOT NULL DEFAULT '',
    action_fingerprint TEXT NOT NULL,
    params_preview_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'approved', 'rejected', 'invalidated')),
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT NULL
);

CREATE INDEX IF NOT EXISTS idx_browser_tasks_status ON browser_tasks(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_browser_history_time ON browser_history(visited_at DESC);
CREATE INDEX IF NOT EXISTS idx_browser_downloads_time ON browser_downloads(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_browser_approvals_status ON browser_approvals(status, created_at DESC);
"""

# Stage 11 File Intelligence + Stage 12 Media Studio (strictly additive; preserves all existing tables and rows).
MIGRATION_V9_SQL = """
CREATE TABLE IF NOT EXISTS file_intelligence_records (
    file_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    extension TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'document',
    status TEXT NOT NULL DEFAULT 'ready',
    chunk_count INTEGER NOT NULL DEFAULT 0,
    page_count INTEGER NOT NULL DEFAULT 0,
    sheet_count INTEGER NOT NULL DEFAULT 0,
    slide_count INTEGER NOT NULL DEFAULT 0,
    project_id TEXT NULL,
    focus_category TEXT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    prompt_injection_detected INTEGER NOT NULL DEFAULT 0 CHECK(prompt_injection_detected IN (0, 1)),
    has_macros INTEGER NOT NULL DEFAULT 0 CHECK(has_macros IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS file_intelligence_chunks (
    chunk_id TEXT PRIMARY KEY,
    file_id TEXT NOT NULL REFERENCES file_intelligence_records(file_id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '',
    text_preview TEXT NOT NULL DEFAULT '',
    keywords_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS file_intelligence_approvals (
    approval_id TEXT PRIMARY KEY,
    file_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    target_name TEXT NOT NULL,
    risk_level TEXT NOT NULL DEFAULT 'high',
    reason TEXT NOT NULL DEFAULT '',
    action_fingerprint TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'approved', 'rejected', 'invalidated')),
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT NULL
);

CREATE TABLE IF NOT EXISTS media_assets (
    asset_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    media_type TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    extension TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    project_id TEXT NULL,
    focus_category TEXT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_jobs (
    job_id TEXT PRIMARY KEY,
    operation TEXT NOT NULL,
    media_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    asset_id TEXT NULL,
    progress_pct INTEGER NOT NULL DEFAULT 0,
    engine TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}',
    output_ids_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_outputs (
    output_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    media_type TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    file_path TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_file_intel_scope ON file_intelligence_records(project_id, focus_category, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_file_chunks_file ON file_intelligence_chunks(file_id, chunk_index ASC);
CREATE INDEX IF NOT EXISTS idx_file_approvals_status ON file_intelligence_approvals(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_assets_type ON media_assets(media_type, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_jobs_status ON media_jobs(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_outputs_job ON media_outputs(job_id, created_at DESC);
"""

# Stage 13 Advanced Workflow Automation Engine (strictly additive; preserves all existing tables and rows).
MIGRATION_V10_SQL = """
CREATE TABLE IF NOT EXISTS workflows (
    workflow_id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    description TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
    status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft', 'active', 'paused', 'archived')),
    steps_json TEXT NOT NULL DEFAULT '[]',
    variables_json TEXT NOT NULL DEFAULT '{}',
    max_parallel INTEGER NOT NULL DEFAULT 3 CHECK(max_parallel >= 1 AND max_parallel <= 5),
    project_id TEXT NULL,
    focus_category TEXT NULL,
    fresh_start INTEGER NOT NULL DEFAULT 0 CHECK(fresh_start IN (0, 1)),
    source TEXT NOT NULL DEFAULT 'structured',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_versions (
    workflow_id TEXT NOT NULL REFERENCES workflows(workflow_id) ON DELETE CASCADE,
    version INTEGER NOT NULL CHECK(version >= 1),
    snapshot_json TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (workflow_id, version)
);

CREATE TABLE IF NOT EXISTS workflow_triggers (
    trigger_id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL REFERENCES workflows(workflow_id) ON DELETE CASCADE,
    trigger_type TEXT NOT NULL CHECK(trigger_type IN (
        'manual', 'scheduled', 'one_time', 'recurring',
        'file_change', 'workflow_complete', 'webhook', 'module_event'
    )),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
    config_json TEXT NOT NULL DEFAULT '{}',
    last_fired_at TEXT NULL,
    next_run_at TEXT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_runs (
    run_id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL REFERENCES workflows(workflow_id) ON DELETE CASCADE,
    workflow_name TEXT NOT NULL,
    workflow_version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN (
        'queued', 'running', 'paused', 'awaiting_approval',
        'completed', 'partial', 'failed', 'cancelled', 'emergency_stopped'
    )),
    trigger_type TEXT NOT NULL DEFAULT 'manual',
    progress_pct INTEGER NOT NULL DEFAULT 0 CHECK(progress_pct >= 0 AND progress_pct <= 100),
    current_step_id TEXT NULL,
    variables_json TEXT NOT NULL DEFAULT '{}',
    logs_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT NOT NULL DEFAULT '',
    project_id TEXT NULL,
    focus_category TEXT NULL,
    fresh_start INTEGER NOT NULL DEFAULT 0 CHECK(fresh_start IN (0, 1)),
    started_at TEXT NOT NULL,
    completed_at TEXT NULL
);

CREATE TABLE IF NOT EXISTS workflow_step_runs (
    run_id TEXT NOT NULL REFERENCES workflow_runs(run_id) ON DELETE CASCADE,
    step_id TEXT NOT NULL,
    node_type TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN (
        'pending', 'running', 'awaiting_approval', 'completed',
        'failed', 'skipped', 'cancelled', 'unavailable'
    )),
    attempt INTEGER NOT NULL DEFAULT 1,
    output_json TEXT NOT NULL DEFAULT '{}',
    summary TEXT NOT NULL DEFAULT '',
    verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0, 1)),
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    duration_ms REAL NOT NULL DEFAULT 0.0,
    started_at TEXT NULL,
    completed_at TEXT NULL,
    PRIMARY KEY (run_id, step_id)
);

CREATE TABLE IF NOT EXISTS workflow_approvals (
    approval_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES workflow_runs(run_id) ON DELETE CASCADE,
    workflow_id TEXT NOT NULL REFERENCES workflows(workflow_id) ON DELETE CASCADE,
    step_id TEXT NOT NULL,
    node_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    risk_level TEXT NOT NULL DEFAULT 'high',
    reason TEXT NOT NULL DEFAULT '',
    action_fingerprint TEXT NOT NULL,
    params_preview_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'approved', 'rejected', 'invalidated')),
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT NULL
);

CREATE INDEX IF NOT EXISTS idx_workflows_scope ON workflows(project_id, focus_category, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_workflow_triggers_wf ON workflow_triggers(workflow_id, enabled);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_wf ON workflow_runs(workflow_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_workflow_approvals_status ON workflow_approvals(status, workflow_id);
"""

MIGRATIONS: tuple[tuple[int, str, str], ...] = (
    (1, "Stage 1 foundation metadata and system events", MIGRATION_V1_SQL),
    (2, "Stage 3 full local desktop schema with relations and indexes", MIGRATION_V2_SQL),
    (3, "Stage 5 multi-model provider metadata and health tracking columns", ""),
    (4, "Focus Mode workspace isolation metadata on conversations", ""),
    (5, "Chat History Management pin, archive, and lock metadata on conversations", ""),
    (6, "Stage 7 advanced memory, memory history, and conversation summaries", MIGRATION_V6_SQL),
    (7, "Stage 9 autonomous agent tasks, plans, steps, approvals, and execution results", MIGRATION_V7_SQL),
    (8, "Stage 10 browser automation sessions, tasks, history, downloads, and approvals", MIGRATION_V8_SQL),
    (9, "Stage 11 file intelligence and Stage 12 media studio tables", MIGRATION_V9_SQL),
    (10, "Stage 13 advanced workflow automation engine tables", MIGRATION_V10_SQL),
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ensure_provider_v3_columns(conn: sqlite3.Connection) -> None:
    existing = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(provider_configs)").fetchall()
    }
    for col_name, col_def in PROVIDER_V3_COLUMNS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE provider_configs ADD COLUMN {col_name} {col_def}")


def _ensure_conversation_v4_columns(conn: sqlite3.Connection) -> None:
    existing = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(conversations)").fetchall()
    }
    for col_name, col_def in CONVERSATIONS_V4_COLUMNS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE conversations ADD COLUMN {col_name} {col_def}")
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_conversations_workspace_type
        ON conversations(workspace_type, focus_category, updated_at DESC)
        """
    )


def _ensure_conversation_v5_columns(conn: sqlite3.Connection) -> None:
    existing = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(conversations)").fetchall()
    }
    for col_name, col_def in CONVERSATIONS_V5_COLUMNS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE conversations ADD COLUMN {col_name} {col_def}")
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_conversations_org
        ON conversations(is_archived, is_pinned DESC, updated_at DESC)
        """
    )


def get_current_schema_version(conn: sqlite3.Connection) -> int:
    """Safely detect the highest applied schema version."""
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'"
    ).fetchone()
    if not has_meta:
        return 0
    row = conn.execute(
        "SELECT value FROM schema_meta WHERE key = ?",
        ("schema_version",),
    ).fetchone()
    if not row:
        return 0
    try:
        return int(row["value"])
    except (TypeError, ValueError):
        return 0


def run_migrations(conn: sqlite3.Connection) -> int:
    """Apply any pending migrations inside the caller's managed transaction."""
    current = get_current_schema_version(conn)
    now = utc_now_iso()

    for version, description, sql in MIGRATIONS:
        if version <= current:
            continue
        logger.info("Applying SQLite migration v%d: %s", version, description)
        if sql:
            # Note: executescript issues an implicit COMMIT in Python sqlite3,
            # so keep migration SQL idempotent with IF NOT EXISTS.
            conn.executescript(sql)
        if version == 3:
            _ensure_provider_v3_columns(conn)
        if version == 4:
            _ensure_conversation_v4_columns(conn)
        if version == 5:
            _ensure_conversation_v5_columns(conn)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(
            """
            INSERT INTO schema_meta (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            ("schema_version", str(version), now),
        )
        conn.execute(
            """
            INSERT INTO schema_meta (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO NOTHING
            """,
            ("initialized_at", now, now),
        )
        if version >= 2:
            conn.execute(
                """
                INSERT INTO schema_migrations (version, description, applied_at)
                VALUES (?, ?, ?)
                ON CONFLICT(version) DO NOTHING
                """,
                (version, description, now),
            )
            conn.execute(
                """
                INSERT INTO schema_migrations (version, description, applied_at)
                VALUES (?, ?, ?)
                ON CONFLICT(version) DO NOTHING
                """,
                (1, "Stage 1 foundation metadata and system events", now),
            )
        current = version

    return current
