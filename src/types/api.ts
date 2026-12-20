/**
 * Shared TypeScript contracts for SAYRON Stage 1–3 backend endpoints.
 * Aligned with backend/app/api/*.py.
 */

export interface DatabaseHealth {
  connected: boolean;
  engine: string;
  sqlite_version: string;
  schema_version: number | null;
  path: string;
  backups_dir?: string;
  tables: string[];
  table_counts?: Record<string, number>;
  event_count: number;
  error?: string;
}

export interface HealthResponse {
  status: 'ok' | 'degraded';
  service: string;
  version: string;
  stage: number;
  environment: string;
  uptime_seconds: number;
  timestamp: string;
  database: DatabaseHealth;
  paid_apis_enabled: boolean;
}

export interface SystemInfoResponse {
  os: string;
  os_release: string;
  architecture: string;
  python_version: string;
  host: string;
  port: number;
  log_file: string;
  data_dir: string;
}

export type ModuleStatus = 'active' | 'foundation_ready' | 'planned';

export interface ModuleDescriptor {
  id: string;
  order: number;
  name: string;
  package: string;
  target_stage: number;
  status: ModuleStatus;
  summary: string;
}

export interface ModulesResponse {
  count: number;
  modules: ModuleDescriptor[];
}

export interface SystemEvent {
  id: number;
  event_type: string;
  severity: string;
  message: string;
  created_at: string;
}

export interface EventsResponse {
  count: number;
  events: SystemEvent[];
}

export interface DesktopRuntimeInfo {
  app_name: string;
  version: string;
  stage: number;
  os: string;
  arch: string;
  shell: string;
  data_dir: string;
  backend_supervised: boolean;
  backend_note: string;
  session_token?: string | null;
}

export interface BackendFileAttachment {
  id: string;
  name: string;
  original_name?: string;
  mime_type: string;
  kind: 'image' | 'video' | 'audio' | 'document';
  size_bytes: number;
  sha256?: string;
  conversation_id?: string | null;
  conversation_title?: string | null;
  message_id?: string | null;
  created_at?: string;
  added_at?: string;
}

export interface BackendMessage {
  id: string;
  conversation_id: string;
  seq: number;
  role: 'user' | 'assistant' | 'system';
  content: string;
  agent_mode: boolean;
  status: 'sent' | 'pending' | 'unconfigured' | 'error';
  created_at: string;
  attachments?: BackendFileAttachment[];
}

export interface BackendConversation {
  id: string;
  title: string;
  project_id: string | null;
  agent_mode_used: boolean;
  workspace_type?: 'standard' | 'focus';
  focus_category?: 'coding' | 'research' | 'business' | 'writing' | 'general' | null;
  is_pinned?: boolean;
  pinned_at?: string | null;
  is_archived?: boolean;
  archived_at?: string | null;
  is_locked?: boolean;
  locked_at?: string | null;
  created_at: string;
  updated_at: string;
  message_count?: number;
  messages?: BackendMessage[];
}

export interface ChatLockStatusResponse {
  passcode_configured: boolean;
  min_passcode_length: number;
  mechanism: string;
  database_encrypted_at_rest: boolean;
}

export interface BackendProject {
  id: string;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
  conversation_count?: number;
}

export interface CredentialStorageInfo {
  backend: 'os_keyring' | 'env_only' | 'memory_test';
  can_write: boolean;
  detail: string;
}

export interface PreviewCredentialStorageInfo {
  backend: 'preview_env_only';
  can_write: false;
  persistent: false;
  separate_from_windows: true;
  detail: string;
}

export interface PreviewProviderRecord {
  id: 'gemini' | 'groq' | 'openrouter' | 'deepseek' | 'qwen' | 'ollama';
  name: string;
  provider_type: 'gemini' | 'openai_compat' | 'ollama';
  tier: 'free-local' | 'free-tier' | 'optional-paid';
  env_var: string;
  default_model: string;
  models: string[];
  base_url: string;
  requires_key: boolean;
  is_paid: boolean;
  note: string;
  is_configured: boolean;
  masked_key: string;
  credential_source: 'preview_env' | 'none';
  chat_supported_in_preview: boolean;
}

export interface PreviewProvidersResponse {
  mode: 'preview_server';
  paid_apis_enabled: boolean;
  credential_storage: PreviewCredentialStorageInfo;
  providers: PreviewProviderRecord[];
}

export interface BackendProviderConfig {
  id: string;
  name: string;
  provider_type?: string;
  tier: 'free-local' | 'free-tier' | 'optional-paid';
  enabled: boolean;
  base_url: string;
  default_model?: string;
  models?: string[];
  timeout_seconds?: number;
  credential_ref: string;
  is_configured: boolean;
  masked_key?: string;
  credential_source?: 'os_keyring' | 'env' | 'none' | string;
  is_custom?: boolean;
  note: string;
  last_checked_at?: string | null;
  last_connected_at?: string | null;
  last_status?: string;
  last_error?: string;
  updated_at?: string;
}

export interface ProviderHealthResult {
  provider_id: string;
  ok: boolean;
  status: string;
  message: string;
  checked_at: string;
  discovered_models: string[];
  model_found: boolean | null;
}

export interface ModelRegistryEntry {
  provider_id: string;
  provider_name: string;
  provider_type: string;
  model_id: string;
  display_name: string;
  context_window: number | null;
  streaming: boolean | null;
  tool_calling: boolean | null;
  deployment: 'local' | 'cloud';
  pricing_note: string;
  is_default: boolean;
  is_custom: boolean;
  enabled: boolean;
  configured: boolean;
  availability: string;
}

export interface BackendActivityEntry {
  id: number;
  event_type: string;
  entity_type: string | null;
  entity_id: string | null;
  severity: string;
  message: string;
  created_at: string;
}

export interface BackendBackupRecord {
  filename: string;
  size_bytes: number;
  created_at: string;
  reason?: string;
}

export interface ApiErrorDetail {
  code: string;
  message: string;
  request_id?: string;
  conflicting_memory?: MemoryRecord;
  reason?: string;
}

export interface ChatTaskInfo {
  intent: string;
  summary: string;
  needs_reasoning: boolean;
  needs_coding: boolean;
  needs_future_tools: boolean;
  privacy_sensitive: boolean;
  agent_mode: boolean;
  suggested_thinking_level?: string;
}

export interface ChatProviderStatus {
  id: string;
  name: string;
  tier: string;
  enabled: boolean;
  configured: boolean;
  selectable_now: boolean;
  reason: string;
  is_paid: boolean;
  capabilities: Record<string, unknown>;
}

export interface RoutingTaskInfo {
  category: string;
  label: string;
  confidence: number;
  complexity: 'simple' | 'moderate' | 'complex';
  rationale: string;
  estimated_tokens: number;
  privacy_sensitive: boolean;
  needs_coding: boolean;
  needs_reasoning: boolean;
  needs_vision_or_image: boolean;
  needs_document_context: boolean;
  needs_agent_planning: boolean;
}

export interface RoutingAttemptInfo {
  provider_id: string;
  model_id: string;
  outcome: 'success' | 'failed' | 'rate_limited' | 'timeout' | 'auth_error' | 'empty' | 'cancelled';
  error_code: string;
  error_message: string;
  latency_ms: number;
}

export interface RoutingExcludedInfo {
  provider_id: string;
  model_id: string;
  reason_code: string;
  reason: string;
}

export interface RoutingCollaborationInfo {
  enabled: boolean;
  used: boolean;
  generator_provider_id: string;
  generator_model: string;
  reviewer_provider_id: string;
  reviewer_model: string;
  note: string;
}

export interface RoutingDecisionInfo {
  task: RoutingTaskInfo;
  selected_provider_id: string;
  selected_provider_name: string;
  selected_model: string;
  selected_tier: string;
  selected_is_paid: boolean;
  selection_reason: string;
  auto_routing: boolean;
  free_first_applied: boolean;
  fallback_used: boolean;
  fallback_count: number;
  attempts: RoutingAttemptInfo[];
  excluded_candidates: RoutingExcludedInfo[];
  collaboration: RoutingCollaborationInfo;
  latency_ms: number;
}

export interface RoutingProviderHealth {
  provider_id: string;
  display_name: string;
  tier: string;
  is_paid: boolean;
  is_local: boolean;
  enabled: boolean;
  is_configured: boolean;
  default_model: string;
  available: boolean;
  state: string;
  reason: string;
  consecutive_failures: number;
  total_successes: number;
  total_failures: number;
  rate_limit_hits: number;
  cooldown_seconds_remaining: number;
  avg_latency_ms: number | null;
  last_checked_at: string | null;
  last_status: string;
  last_success_at: string | null;
  last_failure_at: string | null;
}

export interface RoutingConfigInfo {
  autoRouting: boolean;
  preferredProviderId: string;
  freeOnlyMode: boolean;
  paidApiPermission: boolean;
  fallbackEnabled: boolean;
  maxFallbacks: number;
  multiModelCollaboration: boolean;
  showRoutingDetails: boolean;
}

export interface RoutingStatusResponse {
  router_stage: number;
  routing_config: RoutingConfigInfo;
  allow_paid_apis: boolean;
  local_only_privacy_mode: boolean;
  providers: RoutingProviderHealth[];
}

export interface RoutingPreviewCandidate {
  provider_id: string;
  provider_name: string;
  model_id: string;
  tier: string;
  is_paid: boolean;
  is_local: boolean;
  score: number;
  reason: string;
  context_tokens: number;
  health_state: string;
}

export interface RoutingPreviewResponse {
  task: RoutingTaskInfo;
  config: RoutingConfigInfo;
  free_first_applied: boolean;
  selected: RoutingPreviewCandidate | null;
  fallback_chain: RoutingPreviewCandidate[];
  reviewer: RoutingPreviewCandidate | null;
  excluded: RoutingExcludedInfo[];
}

export interface ChatStatusResponse {
  stage: number;
  router_stage?: number;
  ready: boolean;
  ready_provider_count: number;
  paid_apis_enabled: boolean;
  local_only_privacy_mode: boolean;
  routing_config?: RoutingConfigInfo;
  providers: ChatProviderStatus[];
}

export type ChatStreamEvent =
  | {
      type: 'meta';
      conversation_id: string;
      user_message: BackendMessage;
      provider_id: string;
      model: string;
      task: ChatTaskInfo;
      routing?: RoutingDecisionInfo;
      context_summary_used: boolean;
      summarized_count: number;
    }
  | {
      type: 'delta';
      conversation_id: string;
      text: string;
    }
  | {
      type: 'done';
      conversation_id: string;
      user_message: BackendMessage;
      assistant_message: BackendMessage;
      provider_id: string;
      model: string;
      task: ChatTaskInfo;
      routing?: RoutingDecisionInfo;
      context_summary_used: boolean;
      summarized_count: number;
    }
  | {
      type: 'error';
      conversation_id?: string;
      user_message?: BackendMessage;
      assistant_message?: BackendMessage;
      code: string;
      message: string;
      task?: ChatTaskInfo;
    };

export type PrivateChatStreamEvent =
  | {
      type: 'meta';
      private: true;
      provider_id: string;
      model: string;
      task: ChatTaskInfo;
      routing?: RoutingDecisionInfo;
      context_summary_used: boolean;
      summarized_count: number;
    }
  | {
      type: 'delta';
      private: true;
      text: string;
    }
  | {
      type: 'done';
      private: true;
      content: string;
      provider_id: string;
      model: string;
      task: ChatTaskInfo;
      routing?: RoutingDecisionInfo;
      context_summary_used: boolean;
      summarized_count: number;
    }
  | {
      type: 'error';
      private?: true;
      code: string;
      message: string;
      partial_text?: string;
      task?: ChatTaskInfo;
    };

// Stage 8 Computer Operator Engine contracts
export type ComputerOperatorState =
  | 'disconnected'
  | 'connected'
  | 'active'
  | 'emergency_stopped';

export type ComputerPermissionKey =
  | 'observe_screen'
  | 'mouse_control'
  | 'keyboard_control'
  | 'application_launch'
  | 'browser_automation'
  | 'file_access';

export interface ComputerCapabilities {
  platform: string;
  is_windows: boolean;
  screen_capture_available: boolean;
  gui_input_available: boolean;
  window_control_available: boolean;
  app_discovery_available: boolean;
  browser_automation_available: boolean;
  supported_browsers: string[];
  missing_dependencies: string[];
  notes: string;
}

export interface ComputerWindowInfo {
  window_id: string;
  title: string;
  app_name: string;
  process_id: number | null;
  is_active: boolean;
  may_have_unsaved_work: boolean;
  bounds: Record<string, number> | null;
}

export interface ComputerAppInfo {
  app_id: string;
  name: string;
  executable_path: string;
  source: string;
}

export interface ComputerScreenElement {
  role: string;
  label: string;
  bounds: Record<string, number> | null;
  confidence: number | null;
}

export interface ComputerScreenSnapshot {
  snapshot_id: string;
  captured_at: string;
  width: number;
  height: number;
  mime_type: string;
  byte_size?: number;
  active_window: string;
  visible_windows: string[];
  elements: ComputerScreenElement[];
  analysis_summary: string;
  analyzed_by: string;
}

export interface ComputerActionResult {
  action_id: string;
  action_type: string;
  ok: boolean;
  message: string;
  data: Record<string, unknown>;
  verified: boolean | null;
  verification_note: string;
  error_code: string;
  executed_at: string;
}

export interface ComputerPlannedAction {
  action_id: string;
  action_type: string;
  params: Record<string, unknown>;
  description: string;
  verify_after: boolean;
  expected_window_title: string;
}

export interface ComputerApprovalRequest {
  approval_id: string;
  action_type: string;
  summary: string;
  risk_level: 'low' | 'moderate' | 'high' | 'critical';
  reason: string;
  params_preview: Record<string, unknown>;
  task_id: string | null;
  status: 'pending' | 'approved' | 'denied';
  created_at: string;
  resolved_at: string | null;
}

export interface ComputerTaskRecord {
  task_id: string;
  instruction: string;
  status:
    | 'pending'
    | 'running'
    | 'awaiting_approval'
    | 'completed'
    | 'partial'
    | 'failed'
    | 'cancelled';
  privacy_session: boolean;
  plan: ComputerPlannedAction[];
  completed_actions: ComputerActionResult[];
  incomplete_actions: ComputerPlannedAction[];
  pending_approval_id: string | null;
  error_message: string;
  created_at: string;
  updated_at: string;
}

export interface ComputerActivityRecord {
  record_id: string;
  event_type: string;
  severity: 'info' | 'warning' | 'error';
  message: string;
  action_type: string;
  task_id: string;
  created_at: string;
}

export interface ComputerStatusResponse {
  state: ComputerOperatorState;
  emergency_stopped: boolean;
  capabilities: ComputerCapabilities;
  permissions: Record<ComputerPermissionKey, boolean>;
  allowed_roots: string[];
  active_window: ComputerWindowInfo | null;
  active_task: ComputerTaskRecord | null;
  recent_tasks: ComputerTaskRecord[];
  latest_snapshot: ComputerScreenSnapshot | null;
  pending_approvals: ComputerApprovalRequest[];
  recent_activity: ComputerActivityRecord[];
}

// Stage 15 Advanced Voice Assistant contracts
export type VoiceState =
  | 'idle'
  | 'listening'
  | 'processing'
  | 'speaking'
  | 'paused'
  | 'stopped'
  | 'error';

export interface VoiceLanguageOption {
  code: string;
  label: string;
}

export interface VoiceProviderCapability {
  provider_id: string;
  name: string;
  tier: string;
  configured: boolean;
  enabled: boolean;
  supports_audio_input: boolean;
  supports_audio_output: boolean;
  classification: 'audio_capable' | 'text_only';
}

export interface VoiceCapabilities {
  platform: string;
  is_windows: boolean;
  local_stt_available: boolean;
  local_stt_engine: string;
  local_tts_available: boolean;
  local_tts_engine: string;
  local_wake_word_available: boolean;
  browser_audio_fallback_supported: boolean;
  raw_audio_stored_by_default: boolean;
  missing_dependencies: string[];
  notes: string;
}

export interface VoiceActivityEntry {
  id: string;
  event_type: string;
  severity: 'info' | 'warning' | 'error';
  message: string;
  created_at: string;
}

export interface VoiceStatusResponse {
  state: VoiceState;
  mic_active: boolean;
  active_utterance_id: string | null;
  last_error: string;
  supported_languages: VoiceLanguageOption[];
  capabilities: VoiceCapabilities;
  audio_providers: VoiceProviderCapability[];
  recent_activity: VoiceActivityEntry[];
}

export interface VoiceTurnResponse {
  kind: 'chat' | 'computer_command';
  transcript?: string;
  reply: string;
  language: string;
  provider_id?: string;
  model?: string;
  routing?: RoutingDecisionInfo | null;
  privacy_session: boolean;
  conversation_id?: string | null;
  command?: {
    intent: string;
    action_type: string;
    description: string;
    is_emergency_stop: boolean;
  };
  status?: 'completed' | 'confirmation_required';
  approval?: ComputerApprovalRequest;
}

// Stage 7 Advanced Memory & Context Management contracts
export type MemoryScope = 'global' | 'preference' | 'project' | 'focus' | 'conversation';
export type MemoryCategory =
  | 'fact'
  | 'preference'
  | 'instruction'
  | 'project_goal'
  | 'architecture'
  | 'decision'
  | 'progress'
  | 'pending_task'
  | 'summary';
export type MemoryStatus = 'active' | 'pending_approval' | 'archived' | 'superseded';

export interface MemoryRecord {
  id: string;
  scope: MemoryScope;
  memory_key: string;
  content: string;
  category: MemoryCategory;
  project_id: string | null;
  conversation_id: string | null;
  focus_category: string | null;
  source_type: string;
  source_ref: string;
  status: MemoryStatus;
  confidence: number;
  is_pinned: boolean;
  created_at: string;
  updated_at: string;
}

export interface MemorySearchResult extends MemoryRecord {
  score: number;
  keyword_score: number;
  semantic_score: number;
  match_mode: string;
  reasons: string[];
}

export interface MemoryHistoryEntry {
  id: number;
  memory_id: string;
  previous_content: string;
  new_content: string;
  change_reason: string;
  created_at: string;
}

export interface ConversationSummaryRecord {
  conversation_id: string;
  summary: string;
  key_decisions: string[];
  unresolved_tasks: string[];
  message_count: number;
  updated_at: string;
}

export interface MemoryStatusResponse {
  enabled: boolean;
  config: {
    enabled: boolean;
    autoSuggest: boolean;
    allowProjectMemory: boolean;
    allowConversationContinuity: boolean;
    allowInPrivacySession: boolean;
    maxRetrievedItems: number;
    maxContextTokens: number;
    semanticSearchEnabled: boolean;
  };
  active_count: number;
  pending_approval_count: number;
  summary_count: number;
  search_mode: string;
}

// Stage 9 Autonomous Agent Mode contracts
export type AgentTaskStatus =
  | 'draft'
  | 'planning'
  | 'plan_preview'
  | 'approved'
  | 'running'
  | 'paused'
  | 'awaiting_approval'
  | 'completed'
  | 'partial'
  | 'failed'
  | 'rejected'
  | 'cancelled'
  | 'emergency_stopped';

export type AgentStepStatus =
  | 'pending'
  | 'awaiting_approval'
  | 'approved'
  | 'rejected'
  | 'running'
  | 'completed'
  | 'failed'
  | 'skipped'
  | 'cancelled';

export type AgentRiskLevel = 'low' | 'moderate' | 'high' | 'critical';
export type AgentTaskPriority = 'low' | 'normal' | 'high' | 'critical';
export type AgentComplexity = 'simple' | 'moderate' | 'complex';

export interface AgentStep {
  step_id: string;
  order_index: number;
  title: string;
  description: string;
  capability: string;
  action_type: string;
  params: Record<string, unknown>;
  depends_on: string[];
  risk_level: AgentRiskLevel;
  requires_approval: boolean;
  approval_reason: string;
  safe_parallel: boolean;
  verification_rule: string;
  max_retries: number;
  retry_count: number;
  status: AgentStepStatus;
  action_fingerprint: string;
  approved_fingerprint: string;
  result_summary: string;
  verification_passed: boolean | null;
  verification_note: string;
  error_message: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface AgentPlan {
  plan_id: string;
  task_id: string;
  revision: number;
  summary: string;
  goal_interpretation: string;
  complexity: AgentComplexity;
  priority: AgentTaskPriority;
  planner_source: string;
  required_capabilities: string[];
  steps: AgentStep[];
  parent_plan_id: string | null;
  replan_reason: string;
  status: 'preview' | 'approved' | 'rejected' | 'superseded';
  created_at: string;
  approved_at: string | null;
}

export interface AgentApprovalRecord {
  approval_id: string;
  task_id: string;
  plan_id: string;
  step_id: string | null;
  scope: 'plan' | 'step';
  action_type: string;
  summary: string;
  risk_level: AgentRiskLevel;
  reason: string;
  action_fingerprint: string;
  params_preview: Record<string, unknown>;
  status: 'pending' | 'approved' | 'rejected' | 'invalidated';
  decision_note: string;
  created_at: string;
  resolved_at: string | null;
}

export interface AgentStepResult {
  result_id: string;
  task_id: string;
  plan_id: string;
  step_id: string;
  attempt: number;
  status: 'completed' | 'failed' | 'skipped' | 'cancelled';
  verified: boolean;
  verification_note: string;
  output_summary: string;
  output_data: Record<string, unknown>;
  error_code: string;
  error_message: string;
  duration_ms: number;
  created_at: string;
}

export interface AgentTask {
  task_id: string;
  goal: string;
  status: AgentTaskStatus;
  priority: AgentTaskPriority;
  complexity: AgentComplexity;
  project_id: string | null;
  focus_category: string | null;
  fresh_start: boolean;
  privacy_session: boolean;
  allow_parallel: boolean;
  allow_replan: boolean;
  notify_voice: boolean;
  allow_paid_once?: boolean;
  current_plan_id: string | null;
  current_step_id: string | null;
  progress_pct: number;
  error_message: string;
  replan_count: number;
  created_at: string;
  updated_at: string;
}

export interface AgentStatusResponse {
  stage: number;
  ready: boolean;
  emergency_stopped: boolean;
  integrations: {
    core_brain_ready: boolean;
    model_router_available: boolean;
    memory_available: boolean;
    computer_operator_state: string;
    voice_assistant_state: string;
    browser_automation_available?: boolean;
    file_intelligence_available?: boolean;
    media_studio_available?: boolean;
  };
  persisted_task_count: number;
  pending_approval_count: number;
  privacy_session_isolation: boolean;
}

export interface AgentTaskDetailResponse {
  task: AgentTask;
  plan: AgentPlan | null;
  approvals: AgentApprovalRecord[];
  pending_approvals: AgentApprovalRecord[];
  recovery_plan?: AgentPlan;
}

export interface AgentPlanResponse {
  task: AgentTask;
  plan: AgentPlan;
  waves?: string[][];
  approvals: AgentApprovalRecord[];
  material_change?: boolean;
  fresh_approval_required?: boolean;
}

export interface AgentTimelineEvent {
  kind: 'task_created' | 'plan_created' | 'approval' | 'step_result';
  timestamp: string;
  title: string;
  detail: string;
  status: string;
  verified?: boolean;
  verification_note?: string;
  duration_ms?: number;
  step_id?: string | null;
  approval_id?: string;
  error_code?: string;
}

export interface AgentTimelineResponse {
  task: AgentTask;
  plan: AgentPlan | null;
  timeline: AgentTimelineEvent[];
  results: AgentStepResult[];
  approvals: AgentApprovalRecord[];
}

// Stage 10 Browser Automation Engine contracts
export type BrowserSessionStatus =
  | 'idle'
  | 'launching'
  | 'running'
  | 'navigating'
  | 'extracting'
  | 'inspecting'
  | 'waiting_approval'
  | 'error'
  | 'closed';

export type BrowserTaskStatus =
  | 'pending'
  | 'running'
  | 'awaiting_approval'
  | 'completed'
  | 'partial'
  | 'failed'
  | 'cancelled'
  | 'emergency_stopped';

export type BrowserRiskLevel = 'low' | 'moderate' | 'high' | 'critical';

export interface BrowserTabInfo {
  tab_id: string;
  url: string;
  title: string;
  is_active: boolean;
  created_at?: string;
}

export interface BrowserSessionInfo {
  session_id: string;
  status: BrowserSessionStatus;
  headless: boolean;
  current_url: string;
  current_title: string;
  tabs: BrowserTabInfo[];
  active_tab_id: string;
  driver_type: 'playwright' | 'mock' | string;
  playwright_available: boolean;
  emergency_stopped: boolean;
}

export interface BrowserApprovalRecord {
  approval_id: string;
  task_id: string | null;
  action_type: string;
  summary: string;
  risk_level: BrowserRiskLevel;
  reason: string;
  action_fingerprint: string;
  params_preview: Record<string, unknown>;
  status: 'pending' | 'approved' | 'rejected' | 'invalidated';
  decision_note: string;
  created_at: string;
  resolved_at: string | null;
}

export interface BrowserTaskRecord {
  task_id: string;
  instruction: string;
  status: BrowserTaskStatus;
  current_url: string;
  current_step: string;
  progress_pct: number;
  results: Array<Record<string, unknown>>;
  error_message: string;
  privacy_session: boolean;
  pending_approval?: BrowserApprovalRecord | null;
  created_at: string;
  updated_at: string;
}

export interface BrowserHistoryEntry {
  history_id?: string;
  url: string;
  title: string;
  visited_at: string;
}

export interface BrowserDownloadEntry {
  download_id: string;
  filename: string;
  url: string;
  file_path: string;
  size_bytes: number;
  mime_type: string;
  risk_level: BrowserRiskLevel;
  approved: boolean;
  status: string;
  created_at: string;
}

export interface BrowserStatusResponse {
  ok: boolean;
  session: BrowserSessionInfo;
  pending_approvals: BrowserApprovalRecord[];
}

// Stage 11 File & Document Intelligence contracts
export interface FileIntelCapabilities {
  stage: number;
  optional_engines: Record<string, boolean>;
  supported_read_formats: string[];
  legacy_guidance_formats: string[];
  supported_create_formats: string[];
  ocr_available: boolean;
  pdf_parser: string;
  pdf_creator: string;
}

export interface FileIntelDocument {
  file_id: string;
  filename: string;
  extension: string;
  category: string;
  status: string;
  engine: string;
  raw_text?: string;
  sanitized_text?: string;
  metadata: Record<string, unknown>;
  warnings: string[];
  error_message?: string;
  chunk_count?: number;
  page_count?: number;
  sheet_count?: number;
  slide_count?: number;
  prompt_injection_detected?: boolean;
  has_macros_or_scripts?: boolean;
}

export interface FileIntelSearchResult {
  file_id: string;
  filename: string;
  source_ref: string;
  score: number;
  snippet: string;
}

// Stage 12 Advanced Media Studio contracts
export interface MediaCapabilities {
  ffmpeg: boolean;
  ffmpeg_path: string | null;
  ffprobe: boolean;
  ffprobe_path: string | null;
  pillow: boolean;
  pytesseract: boolean;
  ocr_available: boolean;
  background_removal_available: boolean;
  stt_whisper_local: boolean;
  stt_engine: string | null;
  tts_available: boolean;
  tts_engine: string | null;
  opencv: boolean;
  real_image_processing: boolean;
  real_audio_processing: boolean;
  real_video_processing: boolean;
}

export interface MediaProviderInfo {
  provider_id: string;
  name: string;
  capabilities: string[];
  tier: string;
  status: 'available' | 'unavailable' | 'not_configured' | 'unsupported';
  configured: boolean;
  note: string;
}

export interface MediaStudioStatus {
  stage: number;
  ready: boolean;
  capabilities: MediaCapabilities;
  providers: MediaProviderInfo[];
  raw_audio_retained_by_default: boolean;
  privacy_session_isolation: boolean;
  active_jobs: number;
  output_count: number;
}

export interface MediaJob {
  job_id: string;
  operation: string;
  media_type: 'image' | 'audio' | 'video' | 'unknown';
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'unavailable';
  asset_id: string | null;
  progress_pct: number;
  engine: string;
  result: Record<string, unknown>;
  output_ids: string[];
  error_message: string;
  privacy_session: boolean;
  created_at: string;
  updated_at: string;
}

export interface MediaOutput {
  output_id: string;
  job_id: string;
  filename: string;
  media_type: 'image' | 'audio' | 'video' | 'unknown';
  mime_type: string;
  size_bytes: number;
  privacy_session: boolean;
  created_at: string;
}

// Stage 13 Advanced Workflow Automation Engine contracts
export type WorkflowStatus = 'draft' | 'active' | 'paused' | 'archived';
export type WorkflowRunStatus =
  | 'queued'
  | 'running'
  | 'paused'
  | 'awaiting_approval'
  | 'completed'
  | 'partial'
  | 'failed'
  | 'cancelled'
  | 'emergency_stopped';
export type WorkflowStepRunStatus =
  | 'pending'
  | 'running'
  | 'awaiting_approval'
  | 'completed'
  | 'failed'
  | 'skipped'
  | 'cancelled'
  | 'unavailable';
export type WorkflowRiskLevel = 'low' | 'moderate' | 'high' | 'critical';

export interface WorkflowNodeDef {
  node_type: string;
  category: string;
  label: string;
  description: string;
  risk_level: WorkflowRiskLevel;
  requires_approval: boolean;
  approval_reason: string;
  safe_parallel: boolean;
  required_params: string[];
  integration_stage: number | null;
  available_note: string;
}

export interface WorkflowStep {
  step_id: string;
  node_type: string;
  title: string;
  params: Record<string, unknown>;
  depends_on: string[];
  output_key: string;
  input_mapping: Record<string, string>;
  condition: Record<string, unknown> | null;
  true_branch: string[];
  false_branch: string[];
  max_iterations: number;
  max_retries: number;
  timeout_seconds: number;
  parallel_group: string | null;
  risk_level: WorkflowRiskLevel;
  requires_approval: boolean;
  approval_reason: string;
  action_fingerprint: string;
}

export interface WorkflowDefinition {
  workflow_id: string;
  name: string;
  description: string;
  version: number;
  status: WorkflowStatus;
  steps: WorkflowStep[];
  variables: Record<string, unknown>;
  max_parallel: number;
  project_id: string | null;
  focus_category: string | null;
  fresh_start: boolean;
  privacy_session: boolean;
  source: string;
  created_at: string;
  updated_at: string;
}

export interface WorkflowTemplate {
  template_id: string;
  name: string;
  description: string;
  category: string;
  steps: Array<Record<string, unknown>>;
  variables: Record<string, unknown>;
  suggested_trigger: string;
}

export interface WorkflowTrigger {
  trigger_id: string;
  workflow_id: string;
  trigger_type: string;
  enabled: boolean;
  config: Record<string, unknown>;
  last_fired_at: string | null;
  next_run_at: string | null;
  background_note: string;
  privacy_session: boolean;
  created_at: string;
}

export interface WorkflowStepRunRecord {
  step_id: string;
  node_type: string;
  title: string;
  status: WorkflowStepRunStatus;
  attempt: number;
  output: Record<string, unknown>;
  summary: string;
  verified: boolean;
  error_code: string;
  error_message: string;
  duration_ms: number;
  started_at: string | null;
  completed_at: string | null;
}

export interface WorkflowRun {
  run_id: string;
  workflow_id: string;
  workflow_name: string;
  workflow_version: number;
  status: WorkflowRunStatus;
  trigger_type: string;
  progress_pct: number;
  current_step_id: string | null;
  variables: Record<string, unknown>;
  step_results: WorkflowStepRunRecord[];
  logs: Array<{ timestamp: string; level: string; step_id: string | null; message: string }>;
  error_message: string;
  project_id: string | null;
  focus_category: string | null;
  fresh_start: boolean;
  privacy_session: boolean;
  started_at: string;
  completed_at: string | null;
}

export interface WorkflowApproval {
  approval_id: string;
  run_id: string;
  workflow_id: string;
  step_id: string;
  node_type: string;
  summary: string;
  risk_level: WorkflowRiskLevel;
  reason: string;
  action_fingerprint: string;
  params_preview: Record<string, unknown>;
  status: 'pending' | 'approved' | 'rejected' | 'invalidated';
  decision_note: string;
  privacy_session: boolean;
  created_at: string;
  resolved_at: string | null;
}

export interface WorkflowStatusResponse {
  active: boolean;
  stage: number;
  emergency_stopped: boolean;
  node_count: number;
  template_count: number;
  scheduler: {
    mode: string;
    background_daemon_active: boolean;
    note: string;
    last_tick_at: string | null;
  };
  integrations: Record<string, boolean>;
}

