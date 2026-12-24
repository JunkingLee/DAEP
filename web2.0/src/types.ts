export type NavPageId =
  | 'overview'
  | 'portfolio'
  | 'workbench'
  | 'agents'
  | 'work'
  | 'requirement-analysis'
  | 'workflow-executions'
  | 'collaboration'
  | 'packages'
  | 'dependencies'
  | 'governance'
  | 'exceptions'
  | 'users';

export interface UserProfile {
  id: string;
  name: string;
  role: string;
  username: string | null;
}

export interface TenantItem {
  id: string;
  name: string;
  status: string;
  created_at: string;
}

export interface PlatformMember {
  id: string;
  name: string;
  username: string;
  role: string;
  tenant_id: string;
  token_status: string;
  token_created_at: string | null;
  token_revoked_at: string | null;
  token_expires_at: string | null;
  password_status: string;
  created_at: string;
  projects?: Array<{
    id: string;
    name: string;
    project_role: string;
    work_function: string;
    joined_at: string;
  }>;
}

export interface ProjectItem {
  id: string;
  name: string;
  description: string;
  created_by: string;
  created_at: string;
  tenant_id: string;
  status: 'ACTIVE' | 'CLOSED' | string;
  project_role?: string;
  work_function?: string;
}

export interface ProjectMemberItem {
  id: string;
  name: string;
  username: string;
  account_role: string;
  project_role: string;
  work_function: string;
  joined_at: string;
}

export interface MemberCandidate {
  id: string;
  name: string;
  username: string;
  account_role: string;
  already_member: number;
  project_role: string | null;
  work_function: string | null;
}

export interface RequirementItem {
  id: string;
  project_id: string;
  title: string;
  description: string;
  acceptance_criteria: string[];
  status: string;
  created_at: string;
}

export interface TaskItem {
  id: string;
  requirement_id: string;
  title: string;
  description: string;
  status: string;
  progress: number;
  created_at: string;
  updated_at: string;
  assignees?: Array<{ id: string; name: string }>;
  dependencies?: string[];
  kanban_attention?: {reason:string|null;waiting_since:string|null;completed_at:string|null};
}

export type WorkflowNodeType = 'MANUAL' | 'AGENT' | 'SCRIPT' | 'CONDITION' | 'SUBWORKFLOW' | 'SYSTEM';

export interface WorkflowStage {
  run_status?: 'ACTIVE' | 'COMPLETED' | 'CANCELLED' | null;
  agent_id?: string;
  key: string;
  name: string;
  order: number;
  approval_role: string;
  approval_member_id?: string | null;
  sla_seconds: number | null;
  next_keys: string[];
  node_type?: WorkflowNodeType;
  node_config?: WorkflowNodeConfig;
  owner_function?: string;
  reject_target_key?: string | null;
  description?: string;
  required_evidence?: string[];
  position?: { x: number; y: number };
}

export interface WorkflowArtifactDeclaration {
  name: string;
  artifact_type: string;
  required: boolean;
  description: string;
}

export interface WorkflowConditionRule {
  field: string;
  operator: 'eq' | 'ne' | 'in' | 'not_in' | 'gt' | 'gte' | 'lt' | 'lte' | 'exists';
  value: string | number | boolean | null | Array<string | number | boolean>;
}

export interface WorkflowVersion {
  id: string;
  version_number: number;
  published_at: string;
  snapshot_sha256: string;
  stages: WorkflowStage[];
}

export interface WorkflowNodeConfig {
  actor_member_ids?: string[];
  gate?: {
    enabled: boolean;
    key: string;
    approver_member_ids: string[];
    approved_next_key: string;
    rejected_next_key: string;
  } | null;
  config_version: 1;
  node_type: WorkflowNodeType;
  inputs: WorkflowArtifactDeclaration[];
  outputs: WorkflowArtifactDeclaration[];
  agent_profile_key: string | null;
  script_registry_key: string | null;
  condition_rules: WorkflowConditionRule[];
  condition_match: 'ALL' | 'ANY';
  subworkflow_template_id: string | null;
  subworkflow_max_depth: number;
  timeout_seconds: number;
  max_retries: number;
  retry_delay_seconds: number;
}

export interface WorkflowAgentExecution {
  id: string;
  tenant_id: string;
  project_id: string;
  task_id: string;
  workflow_run_id: string;
  stage_key: string;
  profile_key: string;
  initiated_by_member_id: string;
  idempotency_key: string;
  status: 'PLANNED' | 'DRY_RUN' | 'FAILED' | 'CANCELLED';
  timeout_seconds: number;
  max_retries: number;
  retry_delay_seconds: number;
  result: {
    message?: string;
    timeout_seconds?: number;
    max_retries?: number;
    retry_delay_seconds?: number;
  };
  created_at: string;
  updated_at: string;
}

export interface WorkflowAgentExecutionEvent {
  event_type: string;
  actor_member_id: string | null;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface WorkflowConfig {
  enabled: boolean;
  template_id?: string | null;
  template_name?: string | null;
  stages: WorkflowStage[];
}

export interface WorkflowTemplate {
  id: string;
  name: string;
  category: 'DELIVERY' | 'QUALITY' | 'HOTFIX' | 'ARCHITECTURE';
  summary: string;
  recommended_for: string;
  recommended_quality_policy: {
    require_commit_sha: boolean;
    min_coverage_percent: number | null;
    max_failed_tests: number | null;
    require_test_report: boolean;
    required_artifact_types: string[];
  };
  stages: WorkflowStage[];
}

export interface QualityPolicy {
  require_commit_sha: boolean;
  min_coverage_percent: number | null;
  max_failed_tests: number | null;
  require_test_report: boolean;
  required_artifact_types: string[];
  stage_overrides?: Record<string, Record<string, unknown>>;
}

export interface QualityRiskItem {
  id: string;
  project_id: string;
  task_id: string | null;
  artifact_version_id: string | null;
  title: string;
  description: string;
  severity: 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL';
  status: 'OPEN' | 'IN_PROGRESS' | 'RESOLVED' | 'DISMISSED';
  owner_member_id: string | null;
  due_at: string | null;
  resolution_note: string;
  created_at: string;
  updated_at: string;
}

export interface DecisionItem {
  id: string;
  title: string;
  decision: string;
  accountable_member_id: string;
  accountable_name: string;
  actor_member_id: string;
  actor_name: string;
  created_at: string;
}

export interface ApprovalItem {
  id: string;
  project_id: string;
  action: string;
  payload: Record<string, unknown>;
  status: 'PENDING' | 'APPROVED' | 'REJECTED' | 'CANCELLED';
  can_decide: boolean;
  requester_member_id: string;
  decided_by: string | null;
  decision_reason: string | null;
  created_at: string;
  decided_at: string | null;
}

export interface AgentProjectBindingItem {
  project_id: string;
  project_name: string;
  role: string;
  work_function: string;
  status: string;
}

export interface AgentProjectBindingRequestItem {
  id: string;
  project_id: string;
  project_name?: string;
  agent_id: string;
  agent_name?: string;
  owner_member_id: string;
  owner_name?: string;
  requested_by_member_id: string;
  role: 'member';
  work_function: string;
  status: 'PENDING' | 'APPROVED' | 'REJECTED';
  created_at: string;
  updated_at: string;
  reviewed_by_member_id?: string | null;
  reviewed_at?: string | null;
  reviewer_name?: string | null;
  review_note?: string;
}

export interface AgentItem {
  id: string;
  name: string;
  description: string;
  status: 'ACTIVE' | 'DISABLED';
  owner_member_id: string;
  tenant_id: string;
  created_at: string;
  updated_at: string;
  last_seen_at: string | null;
  projects: AgentProjectBindingItem[];
  project_requests?: AgentProjectBindingRequestItem[];
  tokens?: Array<{
    id: string;
    status: string;
    created_at: string;
    revoked_at: string | null;
  }>;
  task_grants?: AgentTaskGrantItem[];
  collaboration_grants?: CollaborationGrantItem[];
}

export interface AgentTaskGrantItem {
  id: string;
  tenant_id: string;
  project_id: string;
  task_id: string;
  task_title?: string;
  agent_id: string;
  agent_name?: string;
  owner_member_id: string;
  owner_name?: string;
  human_assignee_member_id: string;
  authorized_by_member_id: string;
  status: 'AUTHORIZED' | 'ACCEPTED' | 'REVOKED' | 'COMPLETED' | 'EXPIRED';
  effective_status?: string;
  scope: string[];
  expires_at: string | null;
  accepted_at: string | null;
  revoked_at: string | null;
  revoke_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface CollaborationGrantItem {
  id: string;
  session_id: string;
  task_id: string;
  task_title?: string;
  project_id: string;
  agent_id: string;
  agent_name?: string;
  owner_member_id: string;
  owner_name?: string;
  status: string;
  effective_status?: string;
  scopes: string[];
  resource_scope?: { resource_ids: string[] };
  expires_at: string | null;
  revoked_at: string | null;
  revoke_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkHealthItem {
  work_package_id: string;
  parent_task_id: string;
  child_task_id: string;
  correlation_id: string;
  title: string;
  task_status: string;
  progress: number;
  assignee_member_id: string;
  agent_name: string;
  sla_due_at: string | null;
  risk_state: string;
  needs_attention: boolean;
  blocking_dependencies: Array<{ depends_on_task_id: string; title: string; status: string }>;
  last_activity_at: string;
}

export interface ProjectAgentItem {
  id: string;
  agent_id?: string;
  project_id: string;
  member_id: string;
  member_name: string;
  agent_name: string;
  capabilities: string[];
  protocols: string[];
  status: 'AVAILABLE' | 'BUSY' | 'OFFLINE';
  live: boolean;
  last_seen: string;
}

export interface DelegationItem {
  id: string;
  project_id: string;
  task_id: string;
  task_title?: string;
  from_member_id: string;
  from_name?: string;
  to_member_id: string;
  to_name?: string;
  agent_name: string;
  note: string;
  status: 'PENDING' | 'ACCEPTED' | 'REJECTED';
  response_comment: string;
  created_at: string;
  updated_at: string;
}

export interface NotificationItem {
  seq: number;
  id: string;
  recipient_member_id: string;
  task_id: string | null;
  message_type: string;
  title: string;
  content: string;
  priority: string;
  status: string;
  created_at: string;
  acked_at: string | null;
  delivery_status?: string;
  delivery?: {
    id: string;
    status: string;
    attempts: number;
    last_error: string | null;
  } | null;
}

export interface NotificationPrefs {
  member_id: string;
  collaboration_grant_events: boolean;
  collaboration_expiry_reminders: boolean;
  reminder_days: number[];
  updated_at?: string;
}

export interface ManualArtifactRework {
  id: string;
  task_id: string;
  run_id: string | null;
  source_version_id: string;
  source_version_number: number;
  source_review_event_id: string;
  source_review_reason: string;
  responsible_member_id: string;
  responsible_name: string;
  status: 'OPEN' | 'RESUBMITTED';
  replacement_version_id: string | null;
  replacement_version_number: number | null;
}
