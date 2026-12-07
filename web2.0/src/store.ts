import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import type { Request } from 'express';

export class HttpError extends Error {
  status: number;
  detailObj?: unknown;
  constructor(status: number, message: string | Record<string, unknown>) {
    super(typeof message === 'string' ? message : JSON.stringify(message));
    this.status = status;
    if (typeof message !== 'string') this.detailObj = message;
  }
}

export const now = (): string => new Date().toISOString();
export const sha256 = (value: string): string => crypto.createHash('sha256').update(value).digest('hex');
export const sha256Buf = (value: string): Buffer => crypto.createHash('sha256').update(value).digest();
export const uuidHex = (len = 32): string =>
  crypto.randomBytes(Math.ceil(len / 2)).toString('hex').slice(0, len);

export interface Tenant {
  id: string;
  name: string;
  status: string;
  created_at: string;
}

export interface Member {
  id: string;
  name: string;
  username: string;
  role: string;
  token: string;
  created_at: string;
  tenant_id: string;
  token_status: string;
  token_created_at: string | null;
  token_revoked_at: string | null;
  token_expires_at: string | null;
  password_hash: string;
  password_status: string;
}

export interface ActorContext {
  id: string;
  name: string;
  username?: string;
  role: string;
  tenant_id: string;
  actor_type: 'MEMBER' | 'AGENT';
  agent_id?: string;
  agent_status?: string;
}

export interface Project {
  id: string;
  name: string;
  description: string;
  created_by: string;
  created_at: string;
  tenant_id: string;
  status: string;
}

export interface ProjectMember {
  project_id: string;
  member_id: string;
  role: string;
  work_function: string;
  joined_at: string;
}

export interface Requirement {
  id: string;
  project_id: string;
  title: string;
  description: string;
  acceptance_criteria: string[];
  status: string;
  created_at: string;
}

export interface Task {
  id: string;
  requirement_id: string;
  title: string;
  description: string;
  status: string;
  progress: number;
  created_at: string;
  updated_at: string;
}

export interface EventRecord {
  id: string;
  event_type: string;
  actor_member_id: string | null;
  task_id: string | null;
  payload: string;
  created_at: string;
  idempotency_key: string | null;
  tenant_id: string;
}

export interface Message {
  seq: number;
  id: string;
  recipient_member_id: string;
  tenant_id: string;
  task_id: string | null;
  message_type: string;
  title: string;
  content: string;
  priority: string;
  status: string;
  created_at: string;
  acked_at: string | null;
  attempts: number;
  last_attempt_at: string | null;
}

export interface Artifact {
  id: string;
  task_id: string;
  artifact_type: string;
  uri: string;
  commit_sha: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  tenant_id: string;
}

export interface ArtifactVersion {
  id: string;
  artifact_id: string;
  task_id: string;
  version_number: number;
  actor_type: 'MEMBER' | 'AGENT';
  actor_member_id: string | null;
  agent_id: string | null;
  review_status: 'PENDING' | 'APPROVED' | 'REJECTED';
  review_comment: string;
  reviewed_by_member_id: string | null;
  reviewed_at: string | null;
  quality_policy_snapshot: Record<string, unknown> | null;
  created_at: string;
}

export interface OutboxItem {
  id: string;
  event_type: string;
  payload: Record<string, unknown>;
  status: string;
  attempts: number;
  available_at: string;
  lease_until: string | null;
  lease_owner: string | null;
  last_error: string | null;
  created_at: string;
  sent_at: string | null;
  tenant_id: string;
}

export interface AgentRecord {
  id: string;
  name: string;
  description: string;
  status: 'ACTIVE' | 'DISABLED';
  owner_member_id: string;
  tenant_id: string;
  created_at: string;
  updated_at: string;
  last_seen_at: string | null;
}

export interface AgentToken {
  id: string;
  agent_id: string;
  tenant_id: string;
  token_hash: string;
  status: 'ACTIVE' | 'REVOKED';
  created_at: string;
  revoked_at: string | null;
}

export interface AgentProjectBinding {
  project_id: string;
  agent_id: string;
  tenant_id: string;
  role: string;
  work_function: string;
  status: 'ACTIVE' | 'INACTIVE';
  created_at: string;
  updated_at: string;
}

export interface AgentTaskGrant {
  id: string;
  tenant_id: string;
  project_id: string;
  task_id: string;
  agent_id: string;
  owner_member_id: string;
  status: 'AUTHORIZED' | 'ACCEPTED' | 'REVOKED' | 'EXPIRED';
  allowed_actions: string[];
  expires_at: string | null;
  accepted_at: string | null;
  revoked_at: string | null;
  revoked_by_member_id: string | null;
  revoke_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface AgentTaskAssignment {
  id: string;
  tenant_id: string;
  project_id: string;
  task_id: string;
  agent_id: string;
  owner_member_id: string;
  assigned_by_member_id: string;
  status: 'ASSIGNED' | 'ACCEPTED' | 'REVOKED' | 'COMPLETED';
  heartbeat_at: string | null;
  accepted_at: string | null;
  revoked_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CollaborationSession {
  id: string;
  task_id: string;
  project_id: string;
  tenant_id: string;
  responsible_member_id: string;
  status: 'OPEN' | 'PAUSED' | 'CLOSED';
  created_at: string;
  updated_at: string;
}

export interface CollaborationGrant {
  id: string;
  session_id: string;
  task_id: string;
  project_id: string;
  tenant_id: string;
  agent_id: string;
  owner_member_id: string;
  granted_by_member_id: string;
  status: 'AUTHORIZED' | 'ACCEPTED' | 'REVOKED' | 'EXPIRED';
  scopes: string[];
  resource_scope: { resource_ids: string[] };
  expires_at: string | null;
  accepted_at: string | null;
  revoked_at: string | null;
  revoked_by_member_id: string | null;
  revoke_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface CollaborationProposal {
  id: string;
  session_id: string;
  task_id: string;
  project_id: string;
  tenant_id: string;
  proposal_type: string;
  title: string;
  summary: string;
  payload: Record<string, unknown>;
  author_type: 'MEMBER' | 'AGENT';
  author_member_id: string;
  author_agent_id: string | null;
  owner_member_id: string;
  status: 'PENDING' | 'ACCEPTED' | 'REJECTED' | 'WITHDRAWN';
  decision_comment: string | null;
  decided_by_member_id: string | null;
  decided_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CollaborationMessage {
  id: string;
  session_id: string;
  task_id: string;
  project_id: string;
  tenant_id: string;
  author_type: 'MEMBER' | 'AGENT';
  author_member_id: string;
  author_agent_id: string | null;
  content: string;
  created_at: string;
}

export interface WorkPackage {
  id: string;
  project_id: string;
  parent_task_id: string;
  child_task_id: string;
  correlation_id: string;
  assignee_member_id: string;
  agent_name: string;
  sla_due_at: string | null;
  risk_state: 'ON_TRACK' | 'OVERDUE' | 'BLOCKED_DEPENDENCY' | 'STALLED' | 'IN_REVIEW' | 'DONE';
  needs_attention: boolean;
  stall_reason: string | null;
  stalled_at: string | null;
  status: 'ACTIVE' | 'CLOSED';
  created_at: string;
  updated_at: string;
}

export interface ProjectAgentPresence {
  id: string;
  project_id: string;
  member_id: string;
  tenant_id: string;
  agent_name: string;
  capabilities: string[];
  protocols: string[];
  status: 'AVAILABLE' | 'BUSY' | 'OFFLINE';
  metadata: Record<string, unknown>;
  last_seen: string;
  created_at: string;
  updated_at: string;
}

export interface Delegation {
  id: string;
  project_id: string;
  task_id: string;
  from_member_id: string;
  to_member_id: string;
  agent_name: string;
  note: string;
  status: 'PENDING' | 'ACCEPTED' | 'REJECTED';
  response_comment: string;
  created_at: string;
  updated_at: string;
}

export interface QualityRisk {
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

export interface TaskRegression {
  id: string;
  project_id: string;
  task_id: string;
  title: string;
  status: 'PENDING' | 'PASS' | 'FAIL';
  result_summary: string;
  evidence_version_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectApproval {
  id: string;
  project_id: string;
  action: string;
  payload: Record<string, unknown>;
  status: 'PENDING' | 'APPROVED' | 'REJECTED';
  requester_member_id: string;
  decided_by: string | null;
  decision_reason: string | null;
  created_at: string;
  decided_at: string | null;
}

export interface NotificationPreferences {
  member_id: string;
  tenant_id: string;
  collaboration_grant_events: boolean;
  collaboration_expiry_reminders: boolean;
  reminder_days: number[];
  updated_at: string;
}

export type WorkflowStageKind = 'AGENT' | 'QUALITY_GATE' | 'HUMAN_GATE' | 'MILESTONE';

export interface WorkflowStage {
  key: string;
  name: string;
  order: number;
  approval_role: string;
  sla_seconds: number | null;
  next_keys: string[];
  node_type?: WorkflowStageKind;
  owner_function?: string;
  reject_target_key?: string | null;
  description?: string;
  required_evidence?: string[];
  position?: { x: number; y: number };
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

export function inferStageNodeType(key: string, approvalRole: string): WorkflowStageKind {
  const k = key.trim().toUpperCase();
  if (k === 'READY' || k === 'DONE') return 'MILESTONE';
  if (k === 'REVIEW' || (approvalRole && approvalRole !== 'none')) return 'HUMAN_GATE';
  if (k.includes('QA') || k.includes('TEST') || k.includes('VERIFY') || k.includes('GATE') || k.includes('AUDIT')) {
    return 'QUALITY_GATE';
  }
  return 'AGENT';
}

export function normalizeWorkflowStages(stagesRaw: Array<Partial<WorkflowStage>>): WorkflowStage[] {
  const sorted = [...stagesRaw].sort((x, y) => Number(x.order ?? 0) - Number(y.order ?? 0));
  return sorted.map((s, idx) => {
    const key = String(s.key || '').trim().toUpperCase();
    const approvalRole = String(s.approval_role || (key === 'REVIEW' ? 'reviewer' : 'none'));
    const nodeType: WorkflowStageKind =
      s.node_type && ['AGENT', 'QUALITY_GATE', 'HUMAN_GATE', 'MILESTONE'].includes(s.node_type)
        ? s.node_type
        : inferStageNodeType(key, approvalRole);
    const nextKeys = Array.isArray(s.next_keys)
      ? [...new Set(s.next_keys.map((k) => String(k).trim().toUpperCase()).filter(Boolean))]
      : [];
    const reqEvidence = Array.isArray(s.required_evidence)
      ? [...new Set(s.required_evidence.map((x) => String(x).trim()).filter(Boolean))]
      : [];
    const rejectTarget =
      s.reject_target_key && String(s.reject_target_key).trim()
        ? String(s.reject_target_key).trim().toUpperCase()
        : nodeType === 'HUMAN_GATE' || nodeType === 'QUALITY_GATE'
          ? key === 'DESIGN' || key === 'SPEC_REVIEW'
            ? 'READY'
            : 'IN_PROGRESS'
          : null;
    const pos =
      s.position &&
      typeof s.position === 'object' &&
      Number.isFinite(Number(s.position.x)) &&
      Number.isFinite(Number(s.position.y))
        ? { x: Math.round(Number(s.position.x)), y: Math.round(Number(s.position.y)) }
        : undefined;
    return {
      key,
      name: String(s.name || key),
      order: idx + 1,
      approval_role: approvalRole,
      sla_seconds: s.sla_seconds != null && Number.isFinite(Number(s.sla_seconds)) ? Number(s.sla_seconds) : null,
      next_keys: nextKeys,
      node_type: nodeType,
      owner_function: s.owner_function ? String(s.owner_function) : undefined,
      reject_target_key: rejectTarget,
      description: s.description ? String(s.description) : undefined,
      required_evidence: reqEvidence,
      ...(pos ? { position: pos } : {}),
    };
  });
}

export const WORKFLOW_TEMPLATES: WorkflowTemplate[] = [
  {
    id: 'standard_delivery',
    name: '标准功能协同交付 (Standard Delivery)',
    category: 'DELIVERY',
    summary: '覆盖方案设计、本地 Agent 实现、质量证据核验与 Reviewer 终审的标准研发流水线。',
    recommended_for: '日常迭代需求、前后端联调任务与多 Agent 分工交付',
    recommended_quality_policy: {
      require_commit_sha: true,
      min_coverage_percent: null,
      max_failed_tests: 0,
      require_test_report: false,
      required_artifact_types: ['git_commit'],
    },
    stages: [
      {
        key: 'READY',
        name: '需求准入',
        order: 1,
        node_type: 'MILESTONE',
        approval_role: 'none',
        owner_function: 'product',
        sla_seconds: null,
        next_keys: ['DESIGN', 'IN_PROGRESS'],
        reject_target_key: null,
        description: '明确验收标准与前置依赖后，开放给成员或本地 Agent 认领。',
        required_evidence: [],
      },
      {
        key: 'DESIGN',
        name: '方案设计',
        order: 2,
        node_type: 'AGENT',
        approval_role: 'none',
        owner_function: 'architect',
        sla_seconds: 86400,
        next_keys: ['IN_PROGRESS'],
        reject_target_key: null,
        description: '由架构/研发 Agent 输出接口契约与技术拆解文档。',
        required_evidence: ['design_doc'],
      },
      {
        key: 'IN_PROGRESS',
        name: '编码实现',
        order: 3,
        node_type: 'AGENT',
        approval_role: 'none',
        owner_function: 'developer',
        sla_seconds: 172800,
        next_keys: ['QA_VERIFY', 'REVIEW'],
        reject_target_key: null,
        description: '本地 Agent 基于 Execution Grant 执行编码并提交 Commit SHA。',
        required_evidence: ['git_commit'],
      },
      {
        key: 'QA_VERIFY',
        name: '质量门禁校验',
        order: 4,
        node_type: 'QUALITY_GATE',
        approval_role: 'none',
        owner_function: 'tester',
        sla_seconds: 43200,
        next_keys: ['REVIEW'],
        reject_target_key: 'IN_PROGRESS',
        description: '校验测试报告、失败用例数与交付物证据是否满足质量策略。',
        required_evidence: ['test_report'],
      },
      {
        key: 'REVIEW',
        name: '人工验收关口',
        order: 5,
        node_type: 'HUMAN_GATE',
        approval_role: 'reviewer',
        owner_function: 'reviewer',
        sla_seconds: 86400,
        next_keys: ['DONE'],
        reject_target_key: 'IN_PROGRESS',
        description: '由审核人员核对交付物与质量结果，决定放行或打回返工。',
        required_evidence: [],
      },
      {
        key: 'DONE',
        name: '完成交付',
        order: 6,
        node_type: 'MILESTONE',
        approval_role: 'none',
        sla_seconds: null,
        next_keys: [],
        reject_target_key: null,
        description: '任务交付闭环，计入需求整体验收证据链。',
        required_evidence: [],
      },
    ],
  },
  {
    id: 'strict_qa_gate',
    name: '严格质量与双关口审批 (Strict QA Gate)',
    category: 'QUALITY',
    summary: '在设计阶段与终审阶段设置双人工审批关口，并强制校验测试覆盖率 ≥ 80% 与零失败用例。',
    recommended_for: '核心基础设施、生产变更与强合规审计项目',
    recommended_quality_policy: {
      require_commit_sha: true,
      min_coverage_percent: 80,
      max_failed_tests: 0,
      require_test_report: true,
      required_artifact_types: ['git_commit', 'test_report'],
    },
    stages: [
      {
        key: 'READY',
        name: '需求准入',
        order: 1,
        node_type: 'MILESTONE',
        approval_role: 'none',
        owner_function: 'product',
        sla_seconds: null,
        next_keys: ['DESIGN'],
        reject_target_key: null,
        description: '冻结需求范围并建立基准依赖关系。',
        required_evidence: [],
      },
      {
        key: 'DESIGN',
        name: '方案审批关口',
        order: 2,
        node_type: 'HUMAN_GATE',
        approval_role: 'manager',
        owner_function: 'architect',
        sla_seconds: 86400,
        next_keys: ['IN_PROGRESS'],
        reject_target_key: 'READY',
        description: '必须经过技术方案与安全风险人工确认后才允许进入编码。',
        required_evidence: ['design_doc'],
      },
      {
        key: 'IN_PROGRESS',
        name: '编码与自测',
        order: 3,
        node_type: 'AGENT',
        approval_role: 'none',
        owner_function: 'developer',
        sla_seconds: 172800,
        next_keys: ['QA_VERIFY'],
        reject_target_key: null,
        description: '本地 Agent 完成代码变更、单元测试并提交 Commit 摘要。',
        required_evidence: ['git_commit'],
      },
      {
        key: 'QA_VERIFY',
        name: '自动化测试门禁',
        order: 4,
        node_type: 'QUALITY_GATE',
        approval_role: 'none',
        owner_function: 'tester',
        sla_seconds: 43200,
        next_keys: ['REVIEW'],
        reject_target_key: 'IN_PROGRESS',
        description: '强制检查测试报告、80% 覆盖率阈值与 0 失败用例，未达标生成质量风险。',
        required_evidence: ['test_report'],
      },
      {
        key: 'REVIEW',
        name: '终审放行关口',
        order: 5,
        node_type: 'HUMAN_GATE',
        approval_role: 'reviewer',
        owner_function: 'reviewer',
        sla_seconds: 86400,
        next_keys: ['DONE'],
        reject_target_key: 'IN_PROGRESS',
        description: '审核人员复核全部质量快照与回归证据，放行或打回至编码阶段。',
        required_evidence: [],
      },
      {
        key: 'DONE',
        name: '完成交付',
        order: 6,
        node_type: 'MILESTONE',
        approval_role: 'none',
        sla_seconds: null,
        next_keys: [],
        reject_target_key: null,
        description: '满足全套交付证据门禁后完成闭环。',
        required_evidence: [],
      },
    ],
  },
  {
    id: 'fast_hotfix',
    name: '快速缺陷修复流 (Fast Hotfix Loop)',
    category: 'HOTFIX',
    summary: '精简中间环节，聚焦快速定位修复、回归验证证据提交与紧急人工放行。',
    recommended_for: '线上紧急缺陷修复、小规模配置与样式补丁',
    recommended_quality_policy: {
      require_commit_sha: true,
      min_coverage_percent: null,
      max_failed_tests: 0,
      require_test_report: true,
      required_artifact_types: ['git_commit'],
    },
    stages: [
      {
        key: 'READY',
        name: '问题确认',
        order: 1,
        node_type: 'MILESTONE',
        approval_role: 'none',
        sla_seconds: 7200,
        next_keys: ['IN_PROGRESS'],
        reject_target_key: null,
        description: '确认复现步骤与影响范围，立即进入修复。',
        required_evidence: [],
      },
      {
        key: 'IN_PROGRESS',
        name: '修复与回归验证',
        order: 2,
        node_type: 'AGENT',
        approval_role: 'none',
        owner_function: 'developer',
        sla_seconds: 28800,
        next_keys: ['REVIEW'],
        reject_target_key: null,
        description: 'Agent 完成修复补丁提交，并附带回归测试报告证据。',
        required_evidence: ['git_commit', 'test_report'],
      },
      {
        key: 'REVIEW',
        name: '紧急发布关口',
        order: 3,
        node_type: 'HUMAN_GATE',
        approval_role: 'reviewer',
        owner_function: 'reviewer',
        sla_seconds: 14400,
        next_keys: ['DONE'],
        reject_target_key: 'IN_PROGRESS',
        description: '审核人员快速核对补丁与回归结果，决定放行或退回重修。',
        required_evidence: [],
      },
      {
        key: 'DONE',
        name: '修复闭环',
        order: 4,
        node_type: 'MILESTONE',
        approval_role: 'none',
        sla_seconds: null,
        next_keys: [],
        reject_target_key: null,
        description: '修复已验证合并并归档审计。',
        required_evidence: [],
      },
    ],
  },
  {
    id: 'spec_and_review_first',
    name: '契约与验收前置流 (Spec-First)',
    category: 'ARCHITECTURE',
    summary: '先由产品/架构师锁定契约与验收边界，再交由多名本地 Agent 并行研发。',
    recommended_for: '多端协同 API 设计、复杂架构重构与跨团队外包交付',
    recommended_quality_policy: {
      require_commit_sha: true,
      min_coverage_percent: 70,
      max_failed_tests: 0,
      require_test_report: true,
      required_artifact_types: ['design_doc', 'git_commit'],
    },
    stages: [
      {
        key: 'READY',
        name: '需求录入',
        order: 1,
        node_type: 'MILESTONE',
        approval_role: 'none',
        owner_function: 'product',
        sla_seconds: null,
        next_keys: ['SPEC_REVIEW'],
        reject_target_key: null,
        description: '整理业务需求与结构化验收条目。',
        required_evidence: [],
      },
      {
        key: 'SPEC_REVIEW',
        name: '契约确认关口',
        order: 2,
        node_type: 'HUMAN_GATE',
        approval_role: 'manager',
        owner_function: 'product',
        sla_seconds: 86400,
        next_keys: ['IN_PROGRESS'],
        reject_target_key: 'READY',
        description: '确认接口契约、数据模型与验收标准一致后放行开发。',
        required_evidence: ['design_doc'],
      },
      {
        key: 'IN_PROGRESS',
        name: '按契约并发研发',
        order: 3,
        node_type: 'AGENT',
        approval_role: 'none',
        owner_function: 'developer',
        sla_seconds: 172800,
        next_keys: ['REVIEW'],
        reject_target_key: null,
        description: '研发与测试 Agent 依据确认契约推进实现并提交交付物。',
        required_evidence: ['git_commit', 'test_report'],
      },
      {
        key: 'REVIEW',
        name: '契约验收关口',
        order: 4,
        node_type: 'HUMAN_GATE',
        approval_role: 'reviewer',
        owner_function: 'reviewer',
        sla_seconds: 86400,
        next_keys: ['DONE'],
        reject_target_key: 'IN_PROGRESS',
        description: '对照前置契约逐条核验交付证据，不通过则打回重新实现。',
        required_evidence: [],
      },
      {
        key: 'DONE',
        name: '完成交付',
        order: 5,
        node_type: 'MILESTONE',
        approval_role: 'none',
        sla_seconds: null,
        next_keys: [],
        reject_target_key: null,
        description: '契约交付完成并解锁后续依赖任务。',
        required_evidence: [],
      },
    ],
  },
];

export const DEFAULT_PROJECT_WORKFLOW: WorkflowConfig = {
  enabled: true,
  template_id: 'default',
  template_name: '默认精简流程 (Default)',
  stages: [
    {
      key: 'READY',
      name: '需求进入',
      order: 1,
      approval_role: 'none',
      sla_seconds: null,
      next_keys: ['IN_PROGRESS', 'REVIEW'],
      node_type: 'MILESTONE',
      owner_function: 'product',
      reject_target_key: null,
      description: '需求与任务就绪，等待成员或授权 Agent 认领开始。',
      required_evidence: [],
    },
    {
      key: 'IN_PROGRESS',
      name: '执行',
      order: 2,
      approval_role: 'none',
      sla_seconds: 172800,
      next_keys: ['REVIEW'],
      node_type: 'AGENT',
      owner_function: 'developer',
      reject_target_key: null,
      description: '由指派成员及其授权本地 Agent 执行实现并提交交付证据。',
      required_evidence: [],
    },
    {
      key: 'REVIEW',
      name: '评审验收',
      order: 3,
      approval_role: 'reviewer',
      sla_seconds: 86400,
      next_keys: ['DONE'],
      node_type: 'HUMAN_GATE',
      owner_function: 'reviewer',
      reject_target_key: 'IN_PROGRESS',
      description: '系统强制人工审核关口，确认质量证据后放行或退回。',
      required_evidence: [],
    },
    {
      key: 'DONE',
      name: '完成交付',
      order: 4,
      approval_role: 'none',
      sla_seconds: null,
      next_keys: [],
      node_type: 'MILESTONE',
      reject_target_key: null,
      description: '交付完成。',
      required_evidence: [],
    },
  ],
};

export const DEFAULT_QUALITY_POLICY: Record<string, unknown> = {
  require_commit_sha: false,
  min_coverage_percent: null,
  max_failed_tests: null,
  require_test_report: false,
  required_artifact_types: [],
};

// In-memory data stores
export const tenants = new Map<string, Tenant>();
export const members = new Map<string, Member>();
export const projects = new Map<string, Project>();
export const projectMembers: ProjectMember[] = [];
export const requirements = new Map<string, Requirement>();
export const tasks = new Map<string, Task>();
export const assignments: Array<{ task_id: string; member_id: string }> = [];
export const dependencies: Array<{ task_id: string; depends_on_task_id: string }> = [];
export const events: EventRecord[] = [];
export const messages: Message[] = [];
export const artifacts: Artifact[] = [];
export const artifactVersions: ArtifactVersion[] = [];
export const outbox: OutboxItem[] = [];
export const agents = new Map<string, AgentRecord>();
export const agentTokens: AgentToken[] = [];
export const agentProjectBindings: AgentProjectBinding[] = [];
export const agentTaskGrants = new Map<string, AgentTaskGrant>();
export const agentTaskAssignments = new Map<string, AgentTaskAssignment>();
export const collaborationSessions = new Map<string, CollaborationSession>();
export const collaborationGrants = new Map<string, CollaborationGrant>();
export const collaborationProposals = new Map<string, CollaborationProposal>();
export const collaborationMessages: CollaborationMessage[] = [];
export const workPackages = new Map<string, WorkPackage>();
export const projectAgents = new Map<string, ProjectAgentPresence>();
export const delegations = new Map<string, Delegation>();
export const qualityRisks = new Map<string, QualityRisk>();
export const taskRegressions = new Map<string, TaskRegression>();
export const projectWorkflows = new Map<string, { config: WorkflowConfig; updated_by: string; updated_at: string }>();
export const projectGates = new Map<string, Map<string, { config: Record<string, unknown>; updated_by: string; updated_at: string }>>();
export const projectQualityPolicies = new Map<string, { policy: Record<string, unknown>; updated_by: string; updated_at: string }>();
export const projectApprovals = new Map<string, ProjectApproval>();
export const notificationPreferences = new Map<string, NotificationPreferences>();
export const deliveryIncidentReviews = new Map<string, { disposition: string; comment: string; reviewed_at: string }>();

let messageSeqCounter = 0;
export const nextMessageSeq = (): number => {
  messageSeqCounter += 1;
  return messageSeqCounter;
};

export function hashPassword(password: string): string {
  const salt = crypto.randomBytes(16);
  const digest = crypto.pbkdf2Sync(password, salt, 310000, 32, 'sha256');
  return `pbkdf2_sha256$310000$${salt.toString('base64url')}$${digest.toString('base64url')}`;
}

export function verifyPassword(password: string, encoded: string): boolean {
  try {
    const [scheme, itersStr, saltB64, digestB64] = encoded.split('$', 4);
    if (scheme !== 'pbkdf2_sha256') return false;
    const salt = Buffer.from(saltB64, 'base64url');
    const expected = Buffer.from(digestB64, 'base64url');
    const actual = crypto.pbkdf2Sync(password, salt, Number(itersStr), expected.length, 'sha256');
    return actual.length === expected.length && crypto.timingSafeEqual(actual, expected);
  } catch {
    return false;
  }
}

function loadDotEnvIfPresent(): void {
  try {
    const envPath = path.resolve(process.cwd(), '.env');
    if (!fs.existsSync(envPath)) return;
    const raw = fs.readFileSync(envPath, 'utf8');
    for (const line of raw.split(/\r?\n/)) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith('#')) continue;
      const eq = trimmed.indexOf('=');
      if (eq <= 0) continue;
      const key = trimmed.slice(0, eq).trim();
      let val = trimmed.slice(eq + 1).trim();
      if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
        val = val.slice(1, -1);
      }
      if (key && process.env[key] === undefined) {
        process.env[key] = val;
      }
    }
  } catch {
    // ignore missing or unreadable .env
  }
}

loadDotEnvIfPresent();

const ENV_ADMIN_TOKEN = process.env.DAEP_ADMIN_TOKEN || '';
export const ADMIN_TOKEN =
  ENV_ADMIN_TOKEN && ENV_ADMIN_TOKEN !== 'change-me-before-use' && ENV_ADMIN_TOKEN.length >= 32
    ? ENV_ADMIN_TOKEN
    : crypto.randomBytes(24).toString('hex');

const ENV_ADMIN_PASSWORD = process.env.DAEP_BOOTSTRAP_ADMIN_PASSWORD || '';
export const BOOTSTRAP_ADMIN_PASSWORD =
  ENV_ADMIN_PASSWORD.length >= 12 ? ENV_ADMIN_PASSWORD : crypto.randomBytes(12).toString('base64url');

export function bootstrap(): void {
  const created = now();
  tenants.set('tenant-default', {
    id: 'tenant-default',
    name: 'Default Tenant',
    status: 'ACTIVE',
    created_at: created,
  });
  members.set('member-admin', {
    id: 'member-admin',
    name: 'DAEP Administrator',
    username: 'admin',
    role: 'admin',
    token: sha256(ADMIN_TOKEN),
    created_at: created,
    tenant_id: 'tenant-default',
    token_status: 'ACTIVE',
    token_created_at: created,
    token_revoked_at: null,
    token_expires_at: null,
    password_hash: hashPassword(BOOTSTRAP_ADMIN_PASSWORD),
    password_status: 'ACTIVE',
  });
  if (!ENV_ADMIN_PASSWORD) {
    console.log(`[DAEP] Bootstrap admin account ready -> username: admin | password: ${BOOTSTRAP_ADMIN_PASSWORD}`);
  }
}

export function issueMemberToken(memberId: string): string {
  const raw = crypto.randomBytes(48).toString('base64url');
  const m = members.get(memberId);
  if (m) {
    m.token = sha256(raw);
    m.token_status = 'ACTIVE';
    m.token_created_at = now();
    m.token_revoked_at = null;
  }
  return raw;
}

export function isAdmin(a: Pick<ActorContext, 'role' | 'tenant_id'> | Member): boolean {
  return a.role === 'admin' && a.tenant_id === 'tenant-default';
}

export function resolveActorFromToken(rawToken: string): ActorContext | null {
  if (!rawToken) return null;
  const digest = sha256(rawToken);
  const currentTime = now();
  for (const m of members.values()) {
    if (
      m.token === digest &&
      m.token_status === 'ACTIVE' &&
      m.password_status === 'ACTIVE' &&
      (m.token_expires_at === null || m.token_expires_at > currentTime)
    ) {
      return {
        id: m.id,
        name: m.name,
        username: m.username,
        role: m.role,
        tenant_id: m.tenant_id,
        actor_type: 'MEMBER',
      };
    }
  }
  // Fallback: agent token
  const tok = agentTokens.find((t) => t.token_hash === digest && t.status === 'ACTIVE');
  if (tok) {
    const ag = agents.get(tok.agent_id);
    if (ag && ag.status === 'ACTIVE') {
      const owner = members.get(ag.owner_member_id);
      if (owner && owner.password_status === 'ACTIVE') {
        ag.last_seen_at = currentTime;
        return {
          id: ag.owner_member_id,
          name: ag.name,
          role: 'developer',
          tenant_id: ag.tenant_id,
          actor_type: 'AGENT',
          agent_id: ag.id,
          agent_status: ag.status,
        };
      }
    }
  }
  return null;
}

export function actor(req: Request): ActorContext {
  const auth = req.headers.authorization || '';
  if (!auth.startsWith('Bearer ')) {
    throw new HttpError(401, 'Bearer token required');
  }
  const resolved = resolveActorFromToken(auth.slice(7));
  if (!resolved) throw new HttpError(401, 'Invalid token');
  return resolved;
}

export function requireMemberActor(a: ActorContext): void {
  if (a.actor_type !== 'MEMBER') {
    throw new HttpError(403, 'Human Member authentication required');
  }
}

export function requireWorker(req: Request): void {
  const expected = process.env.DAEP_WORKER_TOKEN || '';
  if (expected.length < 32) {
    throw new HttpError(503, 'Dedicated DAEP_WORKER_TOKEN is not configured');
  }
  if (crypto.timingSafeEqual(sha256Buf(expected), sha256Buf(ADMIN_TOKEN))) {
    throw new HttpError(503, 'Worker credential must be different from DAEP_ADMIN_TOKEN');
  }
  const auth = req.headers.authorization || '';
  if (!auth.startsWith('Bearer ')) {
    throw new HttpError(401, 'Worker bearer token required');
  }
  const supplied = auth.slice(7);
  if (!crypto.timingSafeEqual(sha256Buf(supplied), sha256Buf(expected))) {
    throw new HttpError(401, 'Invalid worker credential');
  }
}

export function requireProjectAccess(projectId: string, a: ActorContext, write = false): Project {
  const project = projects.get(projectId);
  if (!project) throw new HttpError(404, 'Project not found');
  if (project.tenant_id !== (a.tenant_id || 'tenant-default') && !isAdmin(a)) {
    throw new HttpError(403, 'Tenant isolation violation');
  }
  if (isAdmin(a)) return project;
  const pm = projectMembers.find((x) => x.project_id === projectId && x.member_id === a.id);
  if (!pm) throw new HttpError(403, 'Project membership required');
  if (write && pm.role !== 'owner' && pm.role !== 'manager') {
    throw new HttpError(403, 'Project manager role required');
  }
  return project;
}

export function requireProjectPlanningAccess(projectId: string, a: ActorContext): Project {
  const project = requireProjectAccess(projectId, a, false);
  if (project.status === 'CLOSED') throw new HttpError(409, 'Project is closed');
  if (isAdmin(a)) return project;
  if (a.actor_type === 'AGENT') throw new HttpError(403, 'Agent cannot create project requirements or tasks');
  const pm = projectMembers.find((x) => x.project_id === projectId && x.member_id === a.id);
  if (!pm || (!['owner', 'manager'].includes(pm.role) && pm.work_function !== 'product')) {
    throw new HttpError(403, 'Project manager or product work function required');
  }
  return project;
}

export function taskProject(tid: string): string | null {
  const t = tasks.get(tid);
  if (!t) return null;
  const r = requirements.get(t.requirement_id);
  return r ? r.project_id : null;
}

export function requireTaskAccess(tid: string, a: ActorContext, assignedOnly = false): void {
  const pid = taskProject(tid);
  if (!pid) throw new HttpError(404, 'Task not found');
  if (isAdmin(a)) return;
  if (assignedOnly) {
    const ok = assignments.some((x) => x.task_id === tid && x.member_id === a.id);
    if (!ok) throw new HttpError(403, 'Task assignment required');
  } else {
    requireProjectAccess(pid, a);
  }
}

export function recordEvent(
  eventType: string,
  memberId: string | null,
  taskId: string | null,
  payload: unknown,
  key: string | null = null,
  tenantOverride: string | null = null
): string {
  if (key) {
    const existing = events.find((e) => e.idempotency_key === key);
    if (existing) return existing.id;
  }
  let tenant = tenantOverride || 'tenant-default';
  if (!tenantOverride) {
    if (taskId) {
      const pid = taskProject(taskId);
      const proj = pid ? projects.get(pid) : undefined;
      if (proj) tenant = proj.tenant_id;
    } else if (memberId) {
      const m = members.get(memberId);
      if (m) tenant = m.tenant_id;
    }
  }
  const eid = `evt_${uuidHex(32)}`;
  events.push({
    id: eid,
    event_type: eventType,
    actor_member_id: memberId,
    task_id: taskId,
    payload: JSON.stringify(payload),
    created_at: now(),
    idempotency_key: key,
    tenant_id: tenant,
  });
  return eid;
}
