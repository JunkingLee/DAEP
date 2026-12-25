<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue';
import { ApiError, evidenceTypeLabel, formatSlaDuration, formatTime, taskStatusMeta, workflowNodeTypeMeta } from '../../api';
import {
  assigneeCollaborationNotice,
  collaborationErrorMessage,
  collaborationRestriction,
  isTerminalTaskStatus,
  projectCollaborationNotice,
  taskTimelineLabel,
  terminalCollaborationNotice,
  terminalGrantNotice,
  type CollaborationAction,
} from '../../taskUx';
import { openEvidence } from '../../deliveryEvidence';
import { artifactPath, readArtifactDecision, type ArtifactDecision } from '../../qaHandoff';
import ModalShell from '../ModalShell.vue';
import StatusTag from '../StatusTag.vue';
import ExecutionGrantRecords from '../ExecutionGrantRecords.vue';
import type { ManualArtifactRework } from '../../types';
import {
  api,
  appState,
  canAccessPage,
  isManager,
  isProjectClosed,
  isReviewer,
  loadMyAgents,
  myBoundProjectAgents,
  navigateTo,
  refreshCurrentProject,
  showToast,
} from '../../store/appStore';

import { resultLabel, type TaskWorkspace, type AgentResult } from '../../workspace';

const workspace = ref<TaskWorkspace>();
const resultError = ref('');
const reviewNote = ref('');
const reviewing = ref<AgentResult>();
const focusedResult = ref<string|null>(null);
const results = computed(() => {
  const list = workspace.value?.results || [];
  const selected = list.find(item => item.id === focusedResult.value);
  return selected ? [selected,...list.filter(item => item !== selected)] : list;
});
let detailSeq = 0;
const assignee = ref('');
async function assign() {
  const tid = appState.activeTaskId;
  if (!tid || !assignee.value || busy.value) return;
  busy.value = true;
  try {
    await api('/api/v1/tasks/'+tid+'/initial-assignee', {
      method:'POST', body:JSON.stringify({member_id:assignee.value}),
    });
    showToast('已分派任务','success');
    if (tid === appState.activeTaskId) await Promise.all([loadAll(tid),refreshCurrentProject()]);
  } catch (err) {
    showToast(err instanceof Error ? err.message : '分派失败','error');
  } finally {
    busy.value = false;
  }
}

function showRun(item: AgentResult) {
  appState.workflowExecutionTarget = {runId:item.workflow_run_id,executionId:item.execution_id};
  appState.activeTaskId = null;
  navigateTo('workflow-executions');
}
async function decide(decision: 'APPROVED' | 'REJECTED') {
  const item = reviewing.value;
  const pid = workspace.value?.project_id;
  if (busy.value || !pid || !item?.revision_id || item.task_id !== appState.activeTaskId) return;
  busy.value = true;
  try {
    await api('/api/v1/projects/'+pid+'/workflow-runs/'+item.workflow_run_id+'/artifacts/review', {
      method:'POST', body:JSON.stringify({
        artifact_id:item.id, artifact_revision_id:item.revision_id, decision,
        comment:reviewNote.value.trim(), idempotency_key:'workspace-'+(crypto.randomUUID?.() || crypto.getRandomValues(new Uint32Array(4)).join('-')),
      }),
    });
    reviewing.value = undefined;
    showToast(decision === 'APPROVED' ? '交付已通过' : '交付已退回', 'success');
    if (appState.activeTaskId === item.task_id) await loadAll(item.task_id);
    if (pid === appState.selectedProjectId) await refreshCurrentProject();
  } catch (err) {
    showToast(err instanceof Error ? err.message : '审核失败','error');
  } finally {
    busy.value = false;
  }
}

type DetailTab = 'results' | 'overview' | 'artifacts' | 'workpackages' | 'regressions' | 'collab';

const activeTab = ref<DetailTab>('overview');
const loading = ref(false);
const busy = ref(false);
type ArtifactRejection = { taskId: string; id: string; number: string; uri: string; reason: string };
const artifactRejection = ref<ArtifactRejection>();
const artifactRejectReason = ref<HTMLTextAreaElement>();
const manualReworks = ref<ManualArtifactRework[]>([]);
const manualReworkDraft = ref<{taskId: string; versionId: string; number: string; reason: string; memberId: string}>();
const availableManualReworks = computed(() => manualReworks.value.filter(item =>
  item.status === 'OPEN' && item.responsible_member_id === appState.me?.id,
));

type TaskWorkflowContext = { kind: 'legacy'; project_id: string } | {
  kind: 'published'; project_id: string; run_id: string; run_status: string;
  workflow_version_id: string; current_stage_key: string; current_stage_name: string;
};
const task = ref<Record<string, unknown> | null>(null);
const workflowContext = ref<TaskWorkflowContext>();
const publishedRun = computed(() =>
  workflowContext.value?.kind === 'published' && workflowContext.value.project_id === appState.selectedProjectId
    ? workflowContext.value : undefined,
);
const legacyWorkflow = computed(() =>
  workflowContext.value?.kind === 'legacy' && workflowContext.value.project_id === appState.selectedProjectId,
);

function openPublishedRun() {
  const run = publishedRun.value;
  if (!run || !canAccessPage('workflow-executions')) return;
  appState.workflowExecutionTarget = { runId: run.run_id };
  appState.activeTaskId = null;
  navigateTo('workflow-executions');
}
type TechnicalCheck = { criterion_id: string; outcome: 'PASS' | 'FAIL' | 'NOT_RUN'; note: string; evidence: Array<{ reference: string; sha256: string }> };
type TechnicalScope = {
  state: 'NO_CRITERIA' | 'LEGACY_UNSCOPED' | 'UNSCOPED_REQUIRED' | 'SCOPED' | 'NOT_APPLICABLE' | 'STALE';
  requirement_id: string;
  requirement_title?: string;
  requirement_description?: string;
  work_package?: boolean;
  can_mark_not_applicable?: boolean;
  baseline_source?: { kind: string; repository?: string; commit_sha?: string; path?: string };
  baseline_sha256: string | null;
  scope_sha256: string | null;
  run_id: string | null;
  criteria: Array<{ id: string; text: string; applicable: boolean }>;
  reason: string | null;
};
type TechnicalArtifact = { scope_sha256: string; baseline_sha256: string; run_id: string; artifact_version_id: string; checks: TechnicalCheck[] };
const technicalScope = ref<TechnicalScope>();
const technicalIds = ref<string[]>([]);
const technicalReason = ref('');
const technicalExplicitNA = ref(false);
const technicalNotes = ref<Record<string, { outcome: TechnicalCheck['outcome']; note: string; reference: string; sha256: string }>>({});
const openTechnicalVersion = ref('');
const technicalDetailsPanel = ref<HTMLElement>();
function revealTechnicalVersion(versionId: string, review = false) {
  openTechnicalVersion.value = versionId;
  if (review && technicalReview.value?.versionId !== versionId) {
    technicalReview.value = { versionId, comment: '', confirmed: false };
  }
  void nextTick(() => technicalDetailsPanel.value?.scrollIntoView({ block: 'start' }));
}
const selectedTechnicalVersion = computed(() => artifactVersions.value.find(item => String(item.id) === openTechnicalVersion.value));
function shortDigest(value: string) {
  return value.length > 20 ? value.slice(0, 8) + '…' + value.slice(-6) : value;
}
async function copyDigest(value: string) {
  try {
    await navigator.clipboard.writeText(value);
    showToast('摘要已复制', 'success');
  } catch {
    showToast('无法自动复制，请展开摘要后手动复制', 'error');
  }
}
function acParts(id: string, text: string) {
  const trimmed = text.trim();
  const suffix = trimmed.startsWith(id) ? trimmed.slice(id.length) : '';
  const cleaned = /^\s*[|｜：:·-]/.test(suffix) ? suffix.replace(/^\s*[|｜：:·-]\s*/, '') : trimmed;
  const match = /验证(?:方法)?[：:]/.exec(cleaned);
  return match ? [cleaned.slice(0, match.index).trim(), cleaned.slice(match.index + match[0].length).trim()] : [cleaned, ''];
}
const technicalReview = ref<{ versionId: string; comment: string; confirmed: boolean }>();
const applicableCriteria = computed(() => technicalScope.value?.criteria.filter(item => item.applicable) || []);
const scopeLabels: Record<TechnicalScope['state'], string> = {
  NO_CRITERIA: '需求暂无 AC', LEGACY_UNSCOPED: '历史任务，未分配 AC', UNSCOPED_REQUIRED: '未分配 AC，暂不能通过技术审核',
  SCOPED: '已分配', NOT_APPLICABLE: '明确不适用', STALE: '验收基线已变化，请重新分配',
};
watch(technicalScope, (scope, old) => {
  technicalIds.value = scope?.criteria.filter(item => item.applicable).map(item => item.id) || [];
  technicalReason.value = scope?.reason || '';
  technicalExplicitNA.value = scope?.state === 'NOT_APPLICABLE';
  if (!scope || scope.scope_sha256 !== old?.scope_sha256 || scope.run_id !== old?.run_id) {
    technicalReview.value = undefined;
    technicalNotes.value = Object.fromEntries(applicableCriteria.value.map(({ id }) => [id, { outcome: 'NOT_RUN', note: '', reference: '', sha256: '' }]));
  }
}, { flush: 'sync' });
async function saveTechnicalScope() {
  const tid = appState.activeTaskId;
  const scope = technicalScope.value;
  if (!tid || !scope?.baseline_sha256 || !isManager.value || isProjectClosed.value || busy.value
      || !technicalReason.value.trim() || (technicalExplicitNA.value && scope.can_mark_not_applicable === false)
      || (!technicalExplicitNA.value && (scope.work_package || !technicalIds.value.length))) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/technical-acceptance-scope`, {
      method: 'PUT', body: JSON.stringify({ baseline_sha256: scope.baseline_sha256,
        criterion_ids: technicalExplicitNA.value ? [] : technicalIds.value, reason: technicalReason.value.trim() }),
    });
    await loadAll(tid);
    showToast('任务 AC 分配已保存', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存 AC 分配失败', 'error');
  } finally { busy.value = false; }
}
function artifactTechnical(version: Record<string, unknown>) {
  return version.technical_acceptance as TechnicalArtifact | null | undefined;
}
function technicalEvidenceSummary(version: Record<string, unknown>): string {
  const manifest = artifactTechnical(version);
  if (!manifest) return '';
  const passed = manifest.checks.filter(check => check.outcome === 'PASS' && check.evidence.length > 0).length;
  const current = technicalScope.value;
  return current && current.scope_sha256 === manifest.scope_sha256 && current.run_id === manifest.run_id
    ? `${passed}/${applicableCriteria.value.length} PASS` : `${passed} PASS（历史记录）`;
}
function technicalBlockers(version: Record<string, unknown>): string[] {
  return Array.isArray(version.technical_acceptance_blockers) ? version.technical_acceptance_blockers.map(String) : [];
}
function technicallyBlocked(version: Record<string, unknown>) {
  const scope = technicalScope.value;
  const manifest = artifactTechnical(version);
  return technicalBlockers(version).length > 0 || scope?.state === 'STALE' || scope?.state === 'UNSCOPED_REQUIRED'
    || (scope?.state === 'SCOPED' && (!manifest || manifest.scope_sha256 !== scope.scope_sha256
      || manifest.run_id !== scope.run_id || manifest.artifact_version_id !== String(version.id)));
}
function technicalSubmission() {
  const scope = technicalScope.value;
  if (scope?.state !== 'SCOPED' || !scope.scope_sha256 || !scope.run_id) return undefined;
  return { scope_sha256: scope.scope_sha256, run_id: scope.run_id, checks: applicableCriteria.value.flatMap(({ id }) => {
    const entry = technicalNotes.value[id];
    return entry?.note.trim() ? [{ criterion_id: id, outcome: entry.outcome, note: entry.note.trim(),
      evidence: entry.reference.trim() ? [{ reference: entry.reference.trim(), sha256: entry.sha256.trim() }] : [] }] : [];
  }) };
}

const artifactVersions = ref<Array<Record<string, unknown>>>([]);
const artifactQuality = ref<Record<string, unknown> | null>(null);
const workPackages = ref<Array<Record<string, unknown>>>([]);
const workSummary = ref<Record<string, unknown> | null>(null);
const timelineItems = ref<Array<Record<string, unknown>>>([]);
const agentAssignments = ref<Array<Record<string, unknown>>>([]);
const regressions = ref<Array<Record<string, unknown>>>([]);
const collabSession = ref<Record<string, unknown> | null>(null);
function collaborationAuthor(item: Record<string, unknown>) {
  if (item.author_name) return String(item.author_name);
  if (item.author_type === 'AGENT') return item.author_agent_id ? `Agent · ${item.author_agent_id}` : 'Agent';
  const id = item.author_member_id || item.author_id;
  const match = appState.projectMembers.find(member => member.id === id);
  return match?.name || (id ? `成员 · ${id}` : '成员');
}
const collabMessages = ref<Array<Record<string, unknown>>>([]);
const collabProposals = ref<Array<Record<string, unknown>>>([]);
const collabGrants = ref<Array<Record<string, unknown>>>([]);
const workflowAgentExecutions = ref<Array<Record<string, unknown>>>([]);
const selectedExecutionId = ref('');
const executionEvents = ref<Array<Record<string, unknown>>>([]);
const executionLoading = ref(false);

function timelinePayload(item: Record<string, unknown>): Record<string, unknown> {
  const raw = item.payload;
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    return raw as Record<string, unknown>;
  }
  if (typeof raw === 'string') {
    try {
      const parsed: unknown = JSON.parse(raw);
      return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
        ? parsed as Record<string, unknown>
        : {};
    } catch {
      return {};
    }
  }
  return {};
}

function timelineActorLabel(item: Record<string, unknown>): string {
  const payload = timelinePayload(item);
  if (payload.actor_type === 'AGENT') return 'Agent 执行';
  if (payload.actor_type === 'SYSTEM') return '系统';
  return String(item.actor_name || '项目成员');
}

function timelineSummary(item: Record<string, unknown>): string {
  if (item.kind === 'event' && item.event_type === 'task.progress.updated') {
    const progress = Number(timelinePayload(item).progress);
    return Number.isFinite(progress) ? `进度更新至 ${progress}%` : '更新执行进度';
  }
  if (item.kind === 'message') return String(item.title || '协作消息');
  if (item.kind === 'artifact') return '提交了交付物';
  if (item.event_type === 'task.created') return '创建任务';
  if (item.event_type === 'task.assigned') return '分派任务';
  if (item.event_type === 'artifact.version.reviewed') {
    const decision = timelinePayload(item).decision;
    return decision === 'REJECT' ? '交付版本被驳回' : decision === 'APPROVE' ? '交付版本审核通过' : '审核交付版本';
  }
  if (item.event_type === 'artifact.submitted') return '提交交付版本';
  const code = typeof item.event_type === 'string' ? item.event_type : '';
  return taskTimelineLabel(code) ?? (code ? `任务事件 · ${code}` : '任务事件');
}

function timelineNote(item: Record<string, unknown>): string {
  if (item.kind !== 'event') return '';
  if (item.event_type === 'artifact.version.reviewed') {
    const data = timelinePayload(item);
    return String(data.comment || data.review_comment || data.reason || '').trim();
  }
  if (item.event_type !== 'task.progress.updated') return '';
  return String(timelinePayload(item).note || '').trim();
}

const showManualProgress = ref(false);
const showManualArtifact = ref(false);

// Forms
const progressForm = reactive({ progress: 0, note: '' });
const blockNote = ref('');
const reviewComment = ref('');
const selectedDeps = ref<string[]>([]);
const targetWorkflowStage = ref('');

const artifactForm = reactive({
  manual_rework_id: '',
  artifact_type: 'design_doc',
  uri: '',
  commit_sha: '',
  coverage_percent: '',
  failed_tests: '',
});

const assignAgentId = ref('');
const regTitle = ref('');
const regEvidenceId = ref('');

const msgContent = ref('');
const proposalForm = reactive({
  proposal_type: 'HELP_REQUEST',
  title: '',
  summary: '',
});
const collabGrantForm = reactive({
  agent_id: '',
  scopes: ['session.read', 'session.message.send', 'session.proposal.create'] as string[],
  days: 7,
});

const currentWorkflowStage = computed(() => {
  if (!legacyWorkflow.value) return null;
  const status = String(task.value?.status || '');
  return (appState.workflow?.stages || []).find((s) => s.key === status) || null;
});

const reviewRejectTarget = computed(() => {
  const reviewStage = (appState.workflow?.stages || []).find((s) => s.key === 'REVIEW');
  return reviewStage?.reject_target_key || 'IN_PROGRESS';
});

const availableStageOptions = computed(() => {
  if (!legacyWorkflow.value) return [];
  const stages = [...(appState.workflow?.stages || [])].sort((a, b) => a.order - b.order);
  const status = String(task.value?.status || '');
  const cur = currentWorkflowStage.value;
  const nextKeys = cur?.next_keys || [];
  const rejectKey = cur?.reject_target_key || '';

  return stages
    .filter((s) => s.key !== 'DONE' && s.key !== status)
    .map((s) => ({
      ...s,
      relationTag: nextKeys.includes(s.key)
        ? '推荐下一步'
        : rejectKey === s.key
          ? '退回节点'
          : '',
    }))
    .sort((a, b) => {
      const rank = (tag: string) => (tag === '推荐下一步' ? 0 : tag === '退回节点' ? 1 : 2);
      return rank(a.relationTag) - rank(b.relationTag) || a.order - b.order;
    });
});

const otherProjectTasks = computed(() =>
  appState.tasks.filter((t) => t.id !== appState.activeTaskId)
);

const boundProjectAgents = computed(() => {
  const pid = appState.selectedProjectId;
  return appState.projectAgents.filter((pa) => pa.project_id === pid);
});

const myOwnedAgents = myBoundProjectAgents;

const myOwnedAgentIds = computed(() => {
  const memberId = appState.me?.id;
  if (!memberId) return new Set<string>();
  return new Set(
    appState.myAgents
      .filter((agent) => agent.owner_member_id === memberId)
      .map((agent) => agent.id),
  );
});

// Backend remains the source of truth for authorization. These computed flags
// only keep the UI aligned with the backend's Agent Owner review authority.
const canReviewCurrentTask = computed(() => {
  if (isReviewer.value) return true;
  if (!myOwnedAgentIds.value.size) return false;

  const hasOwnedArtifact = artifactVersions.value.some((version) =>
    myOwnedAgentIds.value.has(String(version.agent_id || '')),
  );
  const hasOwnedAssignment = agentAssignments.value.some((assignment) =>
    myOwnedAgentIds.value.has(String(assignment.agent_id || '')) &&
    ['ASSIGNED', 'ACCEPTED', 'COMPLETED'].includes(String(assignment.status || '')),
  );
  return hasOwnedArtifact || hasOwnedAssignment;
});

function canReviewArtifact(version: Record<string, unknown>): boolean {
  if (isReviewer.value) return true;
  return myOwnedAgentIds.value.has(String(version.agent_id || ''));
}

let panelSeq = 0;
const panelPending = ref(false);
const panelError = ref('');
const panelRestriction = ref('');
const taskIsTerminal = computed(() => isTerminalTaskStatus(task.value?.status));
const grantRecordsOpen=ref(false);
watch(()=>[appState.activeTaskId,appState.projectSelectionSeq,appState.authSessionSeq],()=>{grantRecordsOpen.value=false;});
const isSoleTaskAssignee = computed(() => Boolean(appState.me?.id
  && Array.isArray(task.value?.assignees)
  && task.value.assignees.length === 1
  && task.value.assignees[0].id === appState.me.id));
type Rows = {items: Record<string,unknown>[]};
async function loadPanel(tid: string, tab: DetailTab) {
  const seq = ++panelSeq;
  const sessionSeq = appState.authSessionSeq;
  const projectId = appState.selectedProjectId;
  const live = () => seq === panelSeq && tid === appState.activeTaskId && activeTab.value === tab
    && sessionSeq === appState.authSessionSeq && projectId === appState.selectedProjectId;
  panelError.value = '';
  panelRestriction.value = '';
  panelPending.value = true;
  const base = '/api/v1/tasks/' + tid;
  try {
    if (tab === 'collab') {
      if (isProjectClosed.value) {
        panelRestriction.value = projectCollaborationNotice;
        return;
      }
      if (taskIsTerminal.value) {
        panelRestriction.value = terminalCollaborationNotice;
        return;
      }
      if (!Array.isArray(task.value?.assignees) || task.value.assignees.length !== 1) {
        panelRestriction.value = '协作前需要指定一名任务负责人。';
        return;
      }
      if (!isSoleTaskAssignee.value) {
        panelRestriction.value = assigneeCollaborationNotice;
        return;
      }
      // This existing endpoint can initialize the active assignee's session.
      // Do not call it on pages for ineligible viewers or try reading history first.
      const session = await api<Record<string,unknown>>(base+'/collaboration-session');
      if (!live()) return;
      if (typeof session?.id !== 'string' || !['OPEN', 'PAUSED', 'CLOSED'].includes(String(session.status))) {
        throw new Error('Invalid collaboration session response');
      }
      const [messages, proposals, grants] = await Promise.all([
        api<Rows>(base+'/collaboration-messages'),
        api<Rows>(base+'/collaboration-proposals'),
        api<Rows>(base+'/collaboration-grants'),
      ]);
      if (!live()) return;
      if (!Array.isArray(messages?.items) || !Array.isArray(proposals?.items) || !Array.isArray(grants?.items)) {
        throw new Error('Invalid collaboration panel response');
      }
      collabSession.value = session;
      collabMessages.value = messages.items;
      collabProposals.value = proposals.items;
      collabGrants.value = grants.items;
    } else if (tab === 'workpackages') {
      const [packages,summary] = await Promise.all([
        api<Record<string,unknown>[]>(base+'/work-packages'),
        api<Record<string,unknown>>(base+'/work-summary'),
      ]);
      if (!live()) return;
      workPackages.value = packages;
      workSummary.value = summary;
    } else if (tab === 'regressions') {
      const data = await api<Rows>(base+'/regressions');
      if (live()) regressions.value = data.items;
    } else if (tab === 'artifacts') {
      const data = await api<Record<string,unknown>>(base+'/artifact-quality').catch(() => null);
      if (live()) artifactQuality.value = data;
    }
  } catch (err) {
    if (live()) {
      const restriction = tab === 'collab' ? collaborationRestriction(err) : undefined;
      if (restriction) {
        panelRestriction.value = restriction;
      } else if (tab === 'collab') {
        panelError.value = collaborationErrorMessage('read', err);
      } else {
        panelError.value = err instanceof Error ? err.message : '加载失败';
      }
    }
  } finally {
    if (live()) panelPending.value = false;
  }
}
function showPanel(tab: DetailTab) {
  activeTab.value = tab;
  if (appState.activeTaskId) void loadPanel(appState.activeTaskId,tab);
}

async function loadAll(tid: string) {
  if (appState.activeTaskId !== tid) return;
  const seq = ++detailSeq;
  workflowContext.value = undefined;
  loading.value = true;
  resultError.value = '';
  try {
    const [context,tData,avRes,wtRes,aaRes,waeRes] = await Promise.all([
      api<TaskWorkspace>(`/api/v1/tasks/${tid}/workspace`).catch(() => undefined),
      api<Record<string, unknown> & { workflow_context?: TaskWorkflowContext; technical_acceptance?: TechnicalScope }>(`/api/v1/tasks/${tid}`),
      api<Rows & {manual_reworks?: ManualArtifactRework[]}>(`/api/v1/tasks/${tid}/artifact-versions`),
      api<Rows>(`/api/v1/tasks/${tid}/work-timeline`).catch(() => ({items:[]})),
      api<Rows>(`/api/v1/tasks/${tid}/agent-assignments`).catch(() => ({items:[]})),
      appState.selectedProjectId
        ? api<Rows>(
            `/api/v1/projects/${appState.selectedProjectId}/workflow-agent-executions?task_id=${encodeURIComponent(tid)}&limit=50&offset=0`,
          ).catch(() => ({ items: [] }))
        : Promise.resolve({ items: [] }),
    ]);
    if (seq !== detailSeq || tid !== appState.activeTaskId) return;
    workspace.value = context;
    if (!context) resultError.value = '暂时无法读取交付记录';
    task.value = tData;
    technicalScope.value = tData.technical_acceptance;
    workflowContext.value = tData.workflow_context;
    progressForm.progress = Number(tData.progress ?? 0);
    selectedDeps.value = Array.isArray(tData.dependencies) ? tData.dependencies.map(String) : [];
    artifactVersions.value = avRes.items || [];
    manualReworks.value = avRes.manual_reworks || [];
    if (!availableManualReworks.value.some(item => item.id === artifactForm.manual_rework_id)) artifactForm.manual_rework_id = '';
    timelineItems.value = wtRes.items || [];
    agentAssignments.value = aaRes.items || [];
    workflowAgentExecutions.value = waeRes.items || [];
    void loadPanel(tid,activeTab.value);
    selectedExecutionId.value = '';
    executionEvents.value = [];
  } catch (err) {
    if (seq === detailSeq) showToast(err instanceof Error ? err.message : '加载任务详情失败', 'error');
  } finally {
    if (seq === detailSeq) loading.value = false;
  }
}

watch(
  () => appState.activeTaskId,
  (tid) => {
    detailSeq++;
    assignee.value = '';
    workspace.value = undefined;
    workflowContext.value = undefined;
    targetWorkflowStage.value = '';
    reviewing.value = undefined;
    artifactRejection.value = undefined;
    technicalScope.value = undefined;
    openTechnicalVersion.value = '';
    technicalReview.value = undefined;
    manualReworkDraft.value = undefined;
    manualReworks.value = [];
    artifactForm.manual_rework_id = '';
    task.value = null;
    if (tid) {
      if(appState.artifactHandoff?.tid!==tid)appState.artifactHandoff=null;
      activeTab.value = appState.artifactHandoff?'artifacts':appState.taskFocus;
      focusedResult.value = appState.focusedResultId;
      appState.focusedResultId = null;
      appState.taskFocus = 'overview';
      showManualProgress.value = false;
      showManualArtifact.value = false;
      loadAll(tid);
    } else {
      appState.artifactHandoff=null;
      task.value = null;
    }
  },
  { immediate: true }
);

async function submitProgress() {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/progress`, {
      method: 'POST',
      body: JSON.stringify({ progress: Number(progressForm.progress), note: progressForm.note }),
    });
    progressForm.note = '';
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast('进度已更新', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '更新进度失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function reportBlocked() {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/blocked`, {
      method: 'POST',
      body: JSON.stringify({ reason: blockNote.value || '人工标记阻塞' }),
    });
    blockNote.value = '';
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast('任务已标记为阻塞', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '操作失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function transitionStage() {
  const tid = appState.activeTaskId;
  if (!tid || !legacyWorkflow.value || !targetWorkflowStage.value) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/workflow-transition`, {
      method: 'POST',
      body: JSON.stringify({ target_stage: targetWorkflowStage.value }),
    });
    targetWorkflowStage.value = '';
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast('工作流阶段已切换', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '切换失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function reviewTask(decision: 'APPROVE' | 'REJECT') {
  const tid = appState.activeTaskId;
  if (!tid || !legacyWorkflow.value) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/review`, {
      method: 'POST',
      body: JSON.stringify({ decision, comment: reviewComment.value }),
    });
    reviewComment.value = '';
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast(decision === 'APPROVE' ? '任务已审核完成' : '已退回修改', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '审核失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function saveDependencies() {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/dependencies`, {
      method: 'PUT',
      body: JSON.stringify({ dependencies: selectedDeps.value }),
    });
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast('前置依赖已保存', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存依赖失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function submitArtifact() {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    const metadata: Record<string, unknown> = {};
    if (artifactForm.coverage_percent !== '') {
      metadata.coverage_percent = Number(artifactForm.coverage_percent);
    }
    if (artifactForm.failed_tests !== '') {
      metadata.failed_tests = Number(artifactForm.failed_tests);
    }
    await api(`/api/v1/tasks/${tid}/artifacts`, {
      method: 'POST',
      body: JSON.stringify({
        artifact_type: artifactForm.artifact_type,
        uri: artifactForm.uri,
        commit_sha: artifactForm.commit_sha || null,
        metadata,
        technical_acceptance: technicalSubmission(),
        ...(artifactForm.manual_rework_id ? { manual_rework_id: artifactForm.manual_rework_id } : {}),
      }),
    });
    artifactForm.uri = '';
    artifactForm.commit_sha = '';
    artifactForm.manual_rework_id = '';
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast('交付物已提交并记录版本', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '提交交付物失败', 'error');
  } finally {
    busy.value = false;
  }
}

// When opened from a version decision, never display another actionable version as a substitute.
const handoffVersion=computed(()=>appState.artifactHandoff);
type ArtifactPin=NonNullable<typeof appState.artifactHandoff>;
const unverifiedPin=ref<{pin:ArtifactPin;message:string}|null>(null);
function samePin(pin:ArtifactPin) {
  return handoffVersion.value===pin && pin.actor===appState.me?.id && pin.session===appState.authSessionSeq &&
    pin.pid===appState.selectedProjectId && pin.tid===appState.activeTaskId;
}
async function rereadPin(pin:ArtifactPin) {
  const x=readArtifactDecision(await api<ArtifactDecision>(artifactPath(pin.pid,pin.tid,pin.vid)),pin.pid,
    {task:pin.tid,version:pin.vid,run:pin.run||''});
  if(x.version_number!==pin.number)throw Error('版本序号不匹配');
  return x;
}
function handoffMatches(version:Record<string,unknown>) {
 const h=handoffVersion.value;
 return !h || (h.pid===appState.selectedProjectId && h.actor===appState.me?.id && h.session===appState.authSessionSeq &&
   h.tid===appState.activeTaskId && version.task_id===h.tid && version.id===h.vid && version.version_number===h.number &&
   task.value?.id===h.tid && workflowContext.value?.project_id===h.pid &&
   (workflowContext.value.kind==='legacy' || (workflowContext.value.kind==='published' && !!workflowContext.value.run_id && workflowContext.value.run_id===h.run)) &&
   (!artifactTechnical(version) || (artifactTechnical(version)?.artifact_version_id===h.vid && artifactTechnical(version)?.run_id===h.run)));
}
// Keep API/audit codes unchanged; display a reason rather than a code in the task drawer.
const technicalBlockerText: Record<string, string> = {
  TASK_SCOPE_REQUIRED: '尚未分配任务验收范围',
  BASELINE_CHANGED: '验收基线已变更，请重新确认任务范围',
  TECHNICAL_WORK_PACKAGE_SCOPE_UNSUPPORTED: '当前工作包范围暂不支持技术审核',
  TECHNICAL_RUN_MISSING: '当前任务未关联工作流运行',
  TECHNICAL_EVIDENCE_MISSING: '缺少适用验收项的技术证据',
  TECHNICAL_EVIDENCE_STALE: '证据与当前制品、运行或验收范围不一致',
  TECHNICAL_CHECK_FAILED: '存在未通过的技术检查项',
};
const artifactReviewLabels: Record<string, string> = { PENDING: '待审核', APPROVED: '已通过', REJECTED: '已驳回' };
function knownDisplayCode(labels: Record<string, string>, code: string): string {
  return Object.prototype.hasOwnProperty.call(labels, code) ? labels[code] : code;
}
function artifactReferenceName(uri: unknown): string {
  const path = String(uri || '').split(/[?#]/, 1)[0];
  return path.split('/').filter(Boolean).pop() || '';
}
const shownArtifacts=computed(()=>artifactVersions.value.filter(handoffMatches));
function isPendingArtifactReview(version: Record<string, unknown>): boolean {
  return !isProjectClosed.value && handoffMatches(version) && (!handoffVersion.value || (unverifiedPin.value?.pin!==handoffVersion.value && artifactVersions.value[0]?.id===handoffVersion.value.vid)) && version.review_status === 'PENDING' && canReviewArtifact(version);
}

function prepareArtifactRejection(version: Record<string, unknown>) {
  const taskId = appState.activeTaskId;
  if (!taskId || busy.value || artifactRejection.value || !isPendingArtifactReview(version)) return;
  artifactRejection.value = {
    taskId, id: String(version.id), number: String(version.version_number),
    uri: String(version.uri || ''), reason: '',
  };
  void nextTick(() => artifactRejectReason.value?.focus());
}

async function reviewArtifactVersion(vid: string, decision: 'APPROVE' | 'REJECT') {
  const tid = appState.activeTaskId;
  const version = artifactVersions.value.find(item => String(item.id) === vid);
  if (!tid || busy.value || !version || !isPendingArtifactReview(version)) return;
  const draft = artifactRejection.value;
  if (decision === 'APPROVE' && technicallyBlocked(version)) return;
  const scoped = decision === 'APPROVE' && technicalScope.value?.state === 'SCOPED';
  if (scoped && (technicalReview.value?.versionId !== vid || !technicalReview.value.confirmed)) return;
  const comment = decision === 'REJECT' ? draft?.reason.trim()
    : (scoped ? technicalReview.value?.comment.trim() : '质量检查通过');
  if (!comment || (decision === 'REJECT' && (draft?.id !== vid || draft.taskId !== tid))
      || (decision === 'APPROVE' && draft)) return;
  const pin=handoffVersion.value;
  busy.value = true;
  let sent=false;
  try {
    if(pin) {
      const x=await rereadPin(pin);
      if(!samePin(pin))return;
      if(!x.can_review || !isPendingArtifactReview(version))throw Error('原制品版本已不可办理');
    }
    sent=true;
    await api(`/api/v1/artifact-versions/${vid}/review`, {
      method: 'POST',
      body: JSON.stringify({ decision, comment, ...(pin?{review_context:{project_id:pin.pid,task_id:pin.tid,artifact_version_id:pin.vid,run_id:pin.run}}:{}), ...(scoped ? {
        technical_acceptance: { scope_sha256: artifactTechnical(version)?.scope_sha256,
          confirmed_criterion_ids: applicableCriteria.value.map(item => item.id) },
      } : {}) }),
    });
    if(pin && !samePin(pin))return;
    window.dispatchEvent(new CustomEvent('daep:artifact-decided',{detail:{project:appState.selectedProjectId,task:tid,version:vid}}));
    technicalReview.value = undefined;
    if (artifactRejection.value === draft) artifactRejection.value = undefined;
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast(decision === 'APPROVE' ? '交付版本已核准' : '交付版本已驳回', 'success');
  } catch (err) {
    if(pin) {
      if(!samePin(pin))return;
      let message='无法核实原版本、运行或办理权限，未提交审核。请关闭并重新打开原事项。';
      if(sent) {
        message='提交结果尚未核实；请关闭并重新查看原事项，系统不会重发。';
        if(err instanceof ApiError && err.status===409){
          message='审核未被受理。';
          try{
            const x=await rereadPin(pin);
            message+=x.review_status==='APPROVED'?'原版本当前已通过。':x.review_status==='REJECTED'?'原版本当前已驳回。':'原版本当前仍待审。';
          }catch{message+='原事项的当前状态未能核实。';}
          message+='请关闭并重新查看原事项，系统不会重发。';
        }
      }
      if(samePin(pin))unverifiedPin.value={pin,message};
    }else showToast(err instanceof Error ? err.message : '操作失败', 'error');
  } finally {
    busy.value = false;
  }
}

function canOpenManualRework(version: Record<string, unknown>): boolean {
  return !handoffVersion.value && !isProjectClosed.value && version.review_status === 'REJECTED' &&
    String(artifactVersions.value[0]?.id) === String(version.id) && canReviewArtifact(version) &&
    !manualReworks.value.some(item => item.source_version_id === String(version.id));
}

function prepareManualRework(version: Record<string, unknown>) {
  const taskId = appState.activeTaskId;
  if (!taskId || busy.value || artifactRejection.value || !canOpenManualRework(version)) return;
  manualReworkDraft.value = {
    taskId, versionId: String(version.id), number: String(version.version_number),
    reason: String(version.review_comment || ''), memberId: '',
  };
}

async function openManualRework() {
  const draft = manualReworkDraft.value;
  const version = draft && artifactVersions.value.find(item => String(item.id) === draft.versionId);
  if (!draft?.memberId || draft.taskId !== appState.activeTaskId || busy.value ||
      !version || !canOpenManualRework(version)) return;
  busy.value = true;
  try {
    await api(`/api/v1/artifact-versions/${draft.versionId}/manual-rework`, {
      method: 'POST', body: JSON.stringify({ responsible_member_id: draft.memberId }),
    });
    if (manualReworkDraft.value === draft) manualReworkDraft.value = undefined;
    await loadAll(draft.taskId);
    showToast('人工返工已登记；工作流阶段未改变', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '登记人工返工失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function assignAgentToTask() {
  const tid = appState.activeTaskId;
  if (!tid || !assignAgentId.value) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/agent-assignments`, {
      method: 'POST',
      body: JSON.stringify({ agent_id: assignAgentId.value }),
    });
    assignAgentId.value = '';
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast('已指派 Agent 执行此任务', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '指派 Agent 失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function recoverAgentAssignment(aid: string) {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    await api(`/api/v1/agent-assignments/${aid}/recover`, {
      method: 'POST',
      body: JSON.stringify({ reason: '管理员回收卡滞指派' }),
    });
    await loadAll(tid);
    showToast('已回收 Agent 指派', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '回收失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function reviewWorkPackage(wpId: string, decision: 'APPROVE' | 'REJECT') {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    await api(`/api/v1/work-packages/${wpId}/review`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
    });
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast(decision === 'APPROVE' ? 'Work Package 已验收' : 'Work Package 已退回', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '操作失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function createRegression() {
  const tid = appState.activeTaskId;
  if (!tid || !regTitle.value.trim()) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/regressions`, {
      method: 'POST',
      body: JSON.stringify({
        title: regTitle.value.trim(),
        evidence_version_id: regEvidenceId.value || null,
      }),
    });
    regTitle.value = '';
    regEvidenceId.value = '';
    await loadAll(tid);
    showToast('已创建回归验证项', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '创建回归项失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function submitRegressionResult(rid: string, status: 'PASS' | 'FAIL') {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/regressions/${rid}/result`, {
      method: 'POST',
      body: JSON.stringify({ status, result_summary: status === 'PASS' ? '人工/自动回归验证通过' : '回归验证发现失败用例' }),
    });
    await loadAll(tid);
    showToast(`回归结果已更新为 ${status}`, 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '更新回归结果失败', 'error');
  } finally {
    busy.value = false;
  }
}

// A write already sent to the server is never replayed or called canceled here.
const collaborationWrite = ref<symbol | null>(null);
const collaborationBusy = computed(() => busy.value || collaborationWrite.value !== null);
watch(
  [() => appState.activeTaskId, () => appState.selectedProjectId, () => appState.authSessionSeq],
  () => { collaborationWrite.value = null; },
  { flush: 'sync' },
);
function beginCollaborationAction(action: CollaborationAction) {
  if (collaborationBusy.value || activeTab.value !== 'collab'
      || taskIsTerminal.value || isProjectClosed.value || !isSoleTaskAssignee.value) return;
  const marker = Symbol(action);
  collaborationWrite.value = marker;
  const current = () => collaborationWrite.value === marker;
  return {
    current,
    failure(error: unknown) {
      if (current() && !(error instanceof ApiError && error.status === 499)) {
        showToast(collaborationErrorMessage(action, error), 'error');
      }
    },
    finish() {
      if (current()) collaborationWrite.value = null;
    },
  };
}

async function updateSessionStatus(status: 'OPEN' | 'PAUSED' | 'CLOSED') {
  const tid = appState.activeTaskId;
  if (!tid) return;
  const op = beginCollaborationAction('session');
  if (!op) return;
  try {
    const session = await api<Record<string, unknown>>(`/api/v1/tasks/${tid}/collaboration-session`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    });
    if (!op.current()) return;
    collabSession.value = session;
    showToast(`协作会话已切换为 ${status}`, 'success');
  } catch (err) {
    op.failure(err);
  } finally {
    op.finish();
  }
}

async function sendCollabMessage() {
  const tid = appState.activeTaskId;
  const draft = msgContent.value;
  if (!tid || !draft.trim() || collabSession.value?.status !== 'OPEN') return;
  const op = beginCollaborationAction('message');
  if (!op) return;
  try {
    await api(`/api/v1/tasks/${tid}/collaboration-messages`, {
      method: 'POST',
      body: JSON.stringify({ content: draft.trim() }),
    });
    if (!op.current()) return;
    if (msgContent.value === draft) msgContent.value = '';
    await loadAll(tid);
  } catch (err) {
    op.failure(err);
  } finally {
    op.finish();
  }
}

async function createProposal() {
  const tid = appState.activeTaskId;
  if (!tid || !proposalForm.title.trim()) return;
  const draft = { ...proposalForm };
  const op = beginCollaborationAction('createProposal');
  if (!op) return;
  try {
    await api(`/api/v1/tasks/${tid}/collaboration-proposals`, {
      method: 'POST',
      body: JSON.stringify(draft),
    });
    if (!op.current()) return;
    if (proposalForm.title === draft.title) proposalForm.title = '';
    if (proposalForm.summary === draft.summary) proposalForm.summary = '';
    await loadAll(tid);
    if (!op.current()) return;
    showToast('协作建议已发布', 'success');
  } catch (err) {
    op.failure(err);
  } finally {
    op.finish();
  }
}

async function decideProposal(pid: string, decision: 'ACCEPTED' | 'REJECTED') {
  const tid = appState.activeTaskId;
  if (!tid) return;
  const op = beginCollaborationAction('decideProposal');
  if (!op) return;
  try {
    await api(`/api/v1/collaboration-proposals/${pid}/decision`, {
      method: 'POST',
      body: JSON.stringify({ decision, comment: decision === 'ACCEPTED' ? '采纳协作建议' : '暂不采纳' }),
    });
    if (!op.current()) return;
    await loadAll(tid);
    if (!op.current()) return;
    showToast(decision === 'ACCEPTED' ? '已采纳建议' : '已拒绝建议', 'success');
  } catch (err) {
    op.failure(err);
  } finally {
    op.finish();
  }
}

async function grantTaskCollab() {
  const tid = appState.activeTaskId;
  if (!tid || !collabGrantForm.agent_id) return;
  const agentId = collabGrantForm.agent_id;
  const op = beginCollaborationAction('grant');
  if (!op) return;
  try {
    const expiresAt = new Date(Date.now() + collabGrantForm.days * 86400 * 1000).toISOString();
    await api(`/api/v1/tasks/${tid}/collaboration-grants`, {
      method: 'POST',
      body: JSON.stringify({
        agent_id: agentId,
        scopes: collabGrantForm.scopes,
        resource_ids: [tid],
        expires_at: expiresAt,
      }),
    });
    if (!op.current()) return;
    if (collabGrantForm.agent_id === agentId) collabGrantForm.agent_id = '';
    await Promise.allSettled([loadAll(tid), loadMyAgents()]);
    if (!op.current()) return;
    showToast('已授予任务协作权限', 'success');
  } catch (err) {
    op.failure(err);
  } finally {
    op.finish();
  }
}

async function revokeCollabGrant(gid: string) {
  const tid = appState.activeTaskId;
  if (!tid) return;
  const op = beginCollaborationAction('revoke');
  if (!op) return;
  try {
    await api(`/api/v1/collaboration-grants/${gid}`, {
      method: 'DELETE',
      body: JSON.stringify({ reason: '任务空间内撤销协作授权' }),
    });
    if (!op.current()) return;
    await Promise.allSettled([loadAll(tid), loadMyAgents()]);
    if (!op.current()) return;
    showToast('已撤销协作授权', 'success');
  } catch (err) {
    op.failure(err);
  } finally {
    op.finish();
  }
}

async function loadExecutionEvents(executionId: string) {
  const pid = appState.selectedProjectId;
  if (!pid || !executionId) return;
  selectedExecutionId.value = executionId;
  executionLoading.value = true;
  try {
    const res = await api<{ items: Array<Record<string, unknown>> }>(
      `/api/v1/projects/${pid}/workflow-agent-executions/${executionId}/events?limit=100&offset=0`,
    );
    executionEvents.value = res.items || [];
  } catch (err) {
    executionEvents.value = [];
    showToast(err instanceof Error ? err.message : '加载 Agent 执行审计失败', 'error');
  } finally {
    executionLoading.value = false;
  }
}

function executionStatusTone(status: string): 'neutral' | 'primary' | 'secondary' | 'success' | 'warning' | 'error' {
  if (status === 'DRY_RUN') return 'success';
  if (status === 'PLANNED') return 'primary';
  if (status === 'FAILED') return 'error';
  if (status === 'CANCELLED') return 'warning';
  return 'neutral';
}

function toggleDep(depId: string) {
  const idx = selectedDeps.value.indexOf(depId);
  if (idx >= 0) selectedDeps.value.splice(idx, 1);
  else selectedDeps.value.push(depId);
}
</script>

<template>
  <ModalShell
    :open="Boolean(appState.activeTaskId)"
    :title="String(task?.title || '任务详情与协作空间')"
    :subtitle="task ? `任务 ID: ${task.id} · 任务进度更新于 ${formatTime(String(task.updated_at || ''))}` : '正在加载…'"
    drawer
    max-width-class="max-w-5xl"
    @close="appState.activeTaskId = null"
  >
    <div v-if="loading && !task" class="py-12 text-center text-[13px] text-light-on-surface-variant">
      正在加载任务执行上下文与协作记录…
    </div>

    <div v-else-if="!task" class="empty">任务加载失败<button v-if="appState.activeTaskId" @click="loadAll(appState.activeTaskId)">重试</button></div>
    <div v-else-if="task" class="space-y-5">
      <div
        v-if="isProjectClosed"
        class="p-3 rounded-lg border border-warning/30 bg-warning-container text-on-warning-container text-[12px] flex items-center gap-2"
      >
        <span class="material-symbols-outlined text-[16px]" aria-hidden="true">lock</span>
        <span>当前项目已收口（CLOSED），可以查看任务详情；协作空间不可用。</span>
      </div>

      <button v-if="task.id && task.requirement_id" class="text-sm text-light-primary underline" @click="openEvidence(String(task.id),String(task.requirement_id),$event)">查看交付依据</button>
      <!-- Status & Quick Actions Bar -->
      <div class="flex flex-wrap items-center justify-between gap-3 p-3.5 rounded-lg bg-light-surface-container-low border border-light-outline-variant">
        <div class="flex flex-wrap items-center gap-2.5">
          <StatusTag
            :label="taskStatusMeta(String(task.status), legacyWorkflow ? appState.workflow?.stages : undefined).label"
            :tone="taskStatusMeta(String(task.status), legacyWorkflow ? appState.workflow?.stages : undefined).tone"
            :icon="taskStatusMeta(String(task.status), legacyWorkflow ? appState.workflow?.stages : undefined).icon"
          />
          <span class="text-[13px] font-mono tabular-nums font-semibold text-light-on-surface">
            {{ legacyWorkflow ? '进度' : '任务汇报进度' }} {{ task.progress }}%
          </span>
          <span v-if="Array.isArray(task.assignees) && task.assignees.length" class="text-[12px] text-light-on-surface-variant">
            负责人: {{ (task.assignees as Array<{ name: string }>).map((a) => a.name).join('、') }}
          </span>
        </div>

        <div v-if="!isProjectClosed" class="flex flex-wrap items-center gap-2">
          <button
            v-if="isSoleTaskAssignee && !taskIsTerminal"
            type="button"
            class="h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low"
            @click="appState.modals.executionGrantAgentId='';appState.modals.executionGrant = true"
          >
            授权 Agent 执行
          </button>
          <p v-else-if="isSoleTaskAssignee && taskIsTerminal" class="text-[12px] text-light-on-surface-variant">
            {{ terminalGrantNotice }}
          </p>
          <button
            v-if="isManager"
            type="button"
            class="h-8 px-2.5 rounded bg-light-primary text-light-on-primary text-[12px] font-medium hover:bg-light-primary-container"
            @click="
              appState.modals.createWorkPackageParentId = String(task.id);
              appState.modals.createWorkPackage = true;
            "
          >
            拆分工作包
          </button>
        </div>
      </div>

      <form v-if="(activeTab === 'overview' || activeTab === 'collab') && isManager && !isProjectClosed && workspace?.task.unassigned && task.status !== 'DONE'"
        class="result-banner flex-wrap" @submit.prevent="assign">
        <label for="first-assignee">分派任务</label>
        <select id="first-assignee" v-model="assignee" class="bg-white rounded-lg p-2 flex-1 min-w-0">
          <option disabled value="">选择项目成员</option>
          <option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{m.name}}</option>
        </select>
        <button :disabled="busy || !assignee" class="text-light-primary px-2">确认分派</button>
      </form>
      <div class="detail-tabs">
        <button
          v-for="t in [
            { id: 'overview', label: '概览与进度' },
            { id: 'results', label: `Agent 交付证据 (${workspace?.results.length || 0})` },
            { id: 'artifacts', label: `交付物与质量 (${artifactVersions.length})` },
            { id: 'workpackages', label: '工作包' },
            { id: 'regressions', label: '回归测试' },
            { id: 'collab', label: '任务协作空间' },
          ] as const"
          :key="t.id"
          type="button"
          class="px-3.5 py-2 text-[13px] font-medium border-b-2 transition-colors"
          :class="
            activeTab === t.id
              ? 'border-light-primary text-light-primary'
              : 'border-transparent text-light-on-surface-variant hover:text-light-on-surface'
          "
          @click="showPanel(t.id)"
        >
          {{ t.label }}
        </button>
      </div>

      <p v-if="activeTab === 'collab'" data-testid="task-collaboration-explainer" class="text-[12px] text-light-on-surface-variant">
        协作消息用于记录与沟通，不会启动 Agent 或推进工作流。
      </p>
      <p v-if="panelPending" role="status" class="py-6 text-center">正在加载…</p>
      <p v-else-if="activeTab === 'collab' && panelRestriction" role="status" data-testid="task-collaboration-restriction">{{ panelRestriction }}</p>
      <p v-else-if="panelError" role="alert">{{panelError}} <button class="text-light-primary" @click="showPanel(activeTab)">重试</button></p>
      <template v-else>
      <section v-if="activeTab === 'results'" class="space-y-3">
        <p v-if="resultError">{{resultError}} <button class="text-light-primary" @click="loadAll(String(task.id))">重试</button></p>
        <p v-else-if="!workspace?.results.length" class="empty">这项任务暂时没有 Agent 交付。文件或测试报告可到「交付物与质量」查看。</p>
        <article v-for="item in results" :key="item.id" class="review-card p-4 border border-light-outline-variant rounded-xl space-y-3">
          <div class="flex justify-between gap-3">
            <h3 class="font-semibold break-all">{{item.title}}</h3>
            <span class="text-sm shrink-0">{{resultLabel(item.review_status)}}</span>
          </div>
          <p class="text-sm text-light-on-surface-variant">{{item.profile_key}} · {{formatTime(item.created_at)}} <span v-if="item.revision_number">· 版本 {{item.revision_number}}</span></p>
          <div v-if="item.uri" class="break-all text-sm">
            <a v-if="/^https?:\/\//i.test(item.uri)" :href="item.uri" target="_blank" rel="noopener noreferrer" class="text-light-primary underline">{{item.uri}}</a>
            <code v-else>{{item.uri}}</code>
          </div>
          <p v-if="item.commit_sha" class="font-mono text-xs break-all">{{item.commit_sha}}</p>
          <button class="text-sm text-light-primary" @click="showRun(item)">查看执行轨迹</button>
          <p v-if="item.review_comment" class="text-sm">{{item.review_comment}}</p>
          <template v-if="isReviewer && !isProjectClosed && item.review_status === 'PENDING' && item.revision_id">
            <button v-if="reviewing?.id !== item.id" class="text-light-primary" @click="reviewing=item;reviewNote=''">审核此版本</button>
            <div v-else class="space-y-3">
              <textarea v-model="reviewNote" aria-label="审核意见" placeholder="填写审核意见" class="border rounded-lg w-full p-3"></textarea>
              <div class="flex gap-4">
                <button :disabled="busy || !reviewNote.trim()" class="bg-light-primary text-white px-4 py-2" @click="decide('APPROVED')">确认通过</button>
                <button :disabled="busy || !reviewNote.trim()" class="text-light-error" @click="decide('REJECTED')">退回修改</button>
                <button :disabled="busy" @click="reviewing=undefined">取消</button>
              </div>
            </div>
          </template>
        </article>
      </section>
      <button v-if="activeTab === 'overview' && workspace?.results.length" class="result-banner" @click="showPanel('results')">
        <span class="material-symbols-outlined" aria-hidden="true">auto_awesome</span>
        {{workspace.results.length}} 份 Agent 交付 · {{workspace.results[0].title}}
        <span class="material-symbols-outlined" aria-hidden="true">chevron_right</span>
      </button>

      <section v-if="activeTab==='overview' && task.id===appState.activeTaskId && appState.tasks.some(t=>t.id===task?.id)">
        <button v-if="(isSoleTaskAssignee && !taskIsTerminal && !isProjectClosed) || appState.myIssuedTaskGrants.some(g=>g.task_id===task?.id && g.project_id===appState.selectedProjectId && g.authorized_by_member_id===appState.me?.id)"
          type="button" :aria-expanded="grantRecordsOpen" class="text-sm text-light-primary underline"
          @click="grantRecordsOpen=!grantRecordsOpen">{{grantRecordsOpen?'收起执行授权记录':'查看执行授权记录'}}</button>
        <button v-else type="button" :aria-expanded="grantRecordsOpen" class="text-xs text-light-on-surface-variant underline"
          @click="grantRecordsOpen=!grantRecordsOpen">{{grantRecordsOpen?'收起个人签发记录':'核对我的签发记录'}}</button>
        <ExecutionGrantRecords v-if="grantRecordsOpen" mode="task" :task-id="String(task.id)" :project-id="appState.selectedProjectId"
          :live-task="isSoleTaskAssignee && !taskIsTerminal && !isProjectClosed"/>
      </section>
      <!-- Tab 1: Overview & Progress & Review & Dependencies -->
      <div v-if="activeTab === 'overview'" class="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div class="space-y-4">
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-2">
            <h3 class="text-[14px] font-semibold text-light-on-surface">任务描述</h3>
            <p class="text-[13px] text-light-on-surface-variant whitespace-pre-line">
              {{ task.description || '暂无详细描述。' }}
            </p>
          </section>

          <section v-if="technicalScope" data-testid="task-technical-scope" class="p-4 rounded-lg border border-light-outline-variant space-y-2 text-[13px]">
            <h3 class="font-semibold">任务承担的验收标准（AC）</h3>
            <StatusTag :label="scopeLabels[technicalScope.state]" :tone="technicalScope.state === 'SCOPED' ? 'success' : technicalScope.state === 'STALE' || technicalScope.state === 'UNSCOPED_REQUIRED' ? 'warning' : 'neutral'" />
            <details v-if="technicalScope.baseline_sha256" class="text-[12px]">
              <summary class="cursor-pointer">验收基线 <code>{{ shortDigest(technicalScope.baseline_sha256) }}</code></summary>
              <code class="block break-all">{{ technicalScope.baseline_sha256 }}</code>
              <button type="button" class="text-light-primary underline" @click="copyDigest(technicalScope.baseline_sha256!)">复制验收基线 SHA</button>
            </details>
            <p v-if="technicalScope.baseline_source?.kind === 'VERSIONED'" class="break-all text-[12px]">
              规格来源 {{ technicalScope.baseline_source.repository }} · {{ technicalScope.baseline_source.path }} · {{ technicalScope.baseline_source.commit_sha }}
            </p>
            <details v-if="technicalScope.requirement_description" class="text-[12px]">
              <summary class="cursor-pointer">原始需求说明{{ technicalScope.baseline_source?.kind === 'VERSIONED' ? '（参考，以锁定规格为准）' : '（属于当前基准）' }}</summary>
              <p class="font-medium mt-1">{{ technicalScope.requirement_title }}</p>
              <p class="whitespace-pre-wrap break-words">{{ technicalScope.requirement_description }}</p>
            </details>
            <p v-if="technicalScope.work_package" class="text-[12px]">子工作包只做支持工作。请明确标为不适用并填写理由；需承担 AC 时建立有独立 Run 的任务。</p>
            <p v-if="technicalScope.reason">分配依据：{{ technicalScope.reason }}</p>
            <form v-if="isManager && !isProjectClosed && technicalScope.baseline_sha256 && technicalScope.criteria.length" class="space-y-2" @submit.prevent="saveTechnicalScope">
              <div class="max-h-72 overflow-y-auto space-y-2 pr-1"><label v-for="criterion in technicalScope.criteria" :key="criterion.id" class="flex items-start gap-2 rounded border border-light-outline-variant p-2">
                <input v-model="technicalIds" :value="criterion.id" type="checkbox" :disabled="busy || technicalExplicitNA || technicalScope.work_package" />
                <span class="min-w-0 break-words"><strong class="block">{{ criterion.id }}</strong>{{ acParts(criterion.id, criterion.text)[0] }}<span v-if="acParts(criterion.id, criterion.text)[1]" class="block mt-1 text-[12px] text-light-on-surface-variant">验证方法：{{ acParts(criterion.id, criterion.text)[1] }}</span></span>
              </label></div>
              <label class="flex gap-2"><input v-model="technicalExplicitNA" type="checkbox" :disabled="busy || technicalScope.can_mark_not_applicable === false" />此任务明确不适用任何 AC</label>
              <p v-if="technicalScope.can_mark_not_applicable === false" class="text-[12px]">已登记技术证据，不能改成不适用；如需调整，须重新分配并提交新制品证据。</p>
              <textarea v-model="technicalReason" aria-label="AC 分配理由" placeholder="说明分配或不适用的依据" class="w-full border rounded p-2" :disabled="busy"></textarea>
              <button type="submit" class="rounded bg-light-primary text-light-on-primary px-4 py-2 font-semibold disabled:opacity-50" :disabled="busy || !technicalReason.trim() || (!technicalExplicitNA && (technicalScope.work_package || !technicalIds.length))">保存 AC 分配</button>
            </form>
            <ul v-else class="space-y-1">
              <li v-for="criterion in technicalScope.criteria" :key="criterion.id">
                <strong>{{ criterion.id }}</strong> · {{ acParts(criterion.id, criterion.text)[0] }}（{{ criterion.applicable ? '本任务适用' : '仅需求参考' }}）<span v-if="acParts(criterion.id, criterion.text)[1]" class="block text-[12px] text-light-on-surface-variant">验证方法：{{ acParts(criterion.id, criterion.text)[1] }}</span>
              </li>
            </ul>
            <p class="text-[12px] text-light-on-surface-variant">这里只审任务技术证据，不代替需求 QA 签收。</p>
          </section>

          <!-- Execution Monitoring & Human Intervention -->
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-3">
            <div class="flex items-center justify-between gap-2">
              <h3 class="text-[14px] font-semibold text-light-on-surface">执行进度</h3>
              <button
                v-if="!isProjectClosed"
                type="button"
                class="text-[12px] text-light-primary hover:underline"
                @click="showManualProgress = !showManualProgress"
              >
                {{ showManualProgress ? '收起人工进度调整' : '调整进度' }}
              </button>
            </div>
            <p class="text-[12px] text-light-on-surface-variant">
              执行进度与交付证据默认由已授权本地 Agent 通过 MCP 自动上报；当需要协调异常时，可在此人工标记阻塞。
            </p>
            <div v-if="!isProjectClosed" class="flex items-center gap-1.5">
              <input
                v-model="blockNote"
                type="text"
                placeholder="输入阻塞原因（人工挂起任务）…"
                class="flex-1 min-w-0 h-8 px-2.5 rounded border border-light-outline-variant text-[12px]"
              />
              <button
                type="button"
                :disabled="busy"
                class="h-8 shrink-0 whitespace-nowrap px-2.5 rounded bg-light-error-container text-light-on-error-container border border-light-error/20 text-[12px] font-medium"
                @click="reportBlocked"
              >
                标记阻塞
              </button>
            </div>
            <div v-if="showManualProgress && !isProjectClosed" class="pt-3 border-t border-light-outline-variant space-y-2.5">
              <div class="flex items-center gap-3">
                <input v-model.number="progressForm.progress" type="range" min="0" max="100" step="5" class="flex-1 accent-light-primary" />
                <span class="text-[13px] font-mono tabular-nums w-12 text-right font-semibold">{{ progressForm.progress }}%</span>
              </div>
              <div class="flex items-center gap-2">
                <input
                  v-model="progressForm.note"
                  type="text"
                  placeholder="人工调整原因说明（可选）…"
                  class="flex-1 h-8 px-2.5 rounded border border-light-outline-variant text-[12px]"
                />
                <button
                  type="button"
                  :disabled="busy"
                  class="h-8 px-3 rounded bg-light-primary text-light-on-primary text-[12px] font-medium hover:bg-light-primary-container"
                  @click="submitProgress"
                >
                  确认覆写进度
                </button>
              </div>
            </div>
          </section>

          <details class="fold"><summary>执行记录</summary><!-- Workflow Agent Execution Observability -->
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-3 lg:col-span-2">
            <div class="flex items-center justify-between gap-2">
              <div>
                <h3 class="text-[14px] font-semibold text-light-on-surface">Workflow Agent 执行记录</h3>
                <p class="text-[11px] text-light-on-surface-variant mt-0.5">只读审计视图；不展示 Token、Prompt 或凭据。</p>
              </div>
              <span class="text-[11px] font-mono text-light-on-surface-variant">{{ workflowAgentExecutions.length }} 条</span>
            </div>

            <div v-if="!workflowAgentExecutions.length" class="p-3 rounded border border-dashed border-light-outline-variant text-[12px] text-light-on-surface-variant">
              当前任务暂无 Workflow Agent 执行记录。配置 AGENT 节点后，服务端产生执行计划/ Dry Run 记录时会显示在这里。
            </div>

            <div v-else class="space-y-2">
              <button
                v-for="ex in workflowAgentExecutions"
                :key="String(ex.id)"
                type="button"
                class="w-full text-left p-3 rounded border border-light-outline-variant bg-light-surface-container-low/30 hover:bg-light-surface-container-low"
                :class="selectedExecutionId === String(ex.id) ? 'ring-1 ring-light-primary' : ''"
                @click="loadExecutionEvents(String(ex.id))"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div class="flex items-center gap-2">
                    <StatusTag :label="String(ex.status)" :tone="executionStatusTone(String(ex.status))" />
                    <span class="font-medium text-[12px]">{{ ex.profile_key }}</span>
                    <span class="text-[11px] text-light-on-surface-variant">Stage {{ ex.stage_key }}</span>
                  </div>
                  <span class="text-[10px] font-mono text-light-on-surface-variant">{{ formatTime(String(ex.created_at || '')) }}</span>
                </div>
                <div class="mt-2 grid grid-cols-2 sm:grid-cols-4 gap-2 text-[10px] text-light-on-surface-variant">
                  <span>Workflow Run: <b class="font-mono text-light-on-surface">{{ ex.workflow_run_id }}</b></span>
                  <span>Timeout: <b class="font-mono text-light-on-surface">{{ ex.timeout_seconds }}s</b></span>
                  <span>Retries: <b class="font-mono text-light-on-surface">{{ ex.max_retries }}</b></span>
                  <span v-if="ex.status === 'DRY_RUN'" class="text-success">未调用 Agent</span>
                </div>
              </button>
            </div>

            <div v-if="selectedExecutionId" class="pt-3 border-t border-light-outline-variant">
              <div class="flex items-center justify-between mb-2">
                <h4 class="text-[12px] font-semibold">审计时间线</h4>
                <span v-if="executionLoading" class="text-[10px] text-light-on-surface-variant">加载中…</span>
              </div>
              <div v-if="!executionEvents.length && !executionLoading" class="text-[11px] text-light-on-surface-variant">
                暂无审计事件。
              </div>
              <ol v-else class="space-y-2 max-h-52 overflow-y-auto">
                <li v-for="(ev, i) in executionEvents" :key="`${String(ev.created_at)}-${i}`" class="flex gap-2.5 text-[11px]">
                  <span class="mt-1 w-1.5 h-1.5 rounded-full bg-light-primary shrink-0"></span>
                  <div class="min-w-0">
                    <div class="flex flex-wrap gap-x-2 gap-y-0.5">
                      <span class="font-medium">{{ ev.event_type }}</span>
                      <span class="font-mono text-light-on-surface-variant">{{ formatTime(String(ev.created_at || '')) }}</span>
                    </div>
                    <pre v-if="ev.payload && Object.keys(ev.payload || {}).length" class="mt-1 whitespace-pre-wrap break-all text-[10px] text-light-on-surface-variant">{{ JSON.stringify(ev.payload, null, 2) }}</pre>
                  </div>
                </li>
              </ol>
            </div>
          </section></details>

          <!-- Published Run stages and Task lifecycle are distinct. -->
          <section v-if="publishedRun" aria-label="发布版工作流运行" class="p-4 rounded-lg border border-light-outline-variant space-y-2">
            <h3 class="text-[14px] font-semibold text-light-on-surface">发布版工作流运行</h3>
            <p>当前运行阶段：{{ publishedRun.current_stage_name }}（{{ publishedRun.current_stage_key }}）</p>
            <p class="text-[12px] text-light-on-surface-variant">
              Run {{ publishedRun.run_id }} · {{ publishedRun.run_status }}
            </p>
            <p class="text-[12px] text-light-on-surface-variant">任务汇报进度由成员或 Agent 更新，不代表 Run 推进。办理步骤、门禁或确认任务交付，请前往此 Run 的执行中心。</p>
            <button
              v-if="canAccessPage('workflow-executions')"
              type="button"
              class="h-8 px-3 rounded border border-light-outline-variant text-[12px] font-medium"
              @click="openPublishedRun"
            >前往此 Run 的执行中心</button>
          </section>
          <section v-else-if="!legacyWorkflow" role="status" class="p-4 rounded-lg border border-light-outline-variant text-[12px]">
            {{ loading ? '正在加载工作流运行信息…' : '暂无法确认此任务的工作流类型，阶段操作暂不可用。' }}
            <button v-if="!loading" type="button" class="text-light-primary" @click="loadAll(String(task.id))">重新加载</button>
          </section>
          <!-- Legacy workflow transition and review. -->
          <section v-else class="p-4 rounded-lg border border-light-outline-variant space-y-3">
            <div class="flex items-center justify-between gap-2">
              <h3 class="text-[14px] font-semibold text-light-on-surface">阶段流转与审核</h3>
              <span v-if="currentWorkflowStage" class="text-[11px] font-mono text-light-on-surface-variant">
                {{ workflowNodeTypeMeta(currentWorkflowStage.node_type).shortLabel }} · SLA {{ formatSlaDuration(currentWorkflowStage.sla_seconds) }}
              </span>
            </div>

            <div
              v-if="currentWorkflowStage && (currentWorkflowStage.description || currentWorkflowStage.required_evidence?.length)"
              class="p-2.5 rounded border border-light-outline-variant bg-light-surface-container-low/50 text-[12px] text-light-on-surface-variant space-y-1"
            >
              <div v-if="currentWorkflowStage.description">{{ currentWorkflowStage.description }}</div>
              <div v-if="currentWorkflowStage.required_evidence?.length" class="font-medium text-light-on-surface">
                本阶段要求交付证据：{{ currentWorkflowStage.required_evidence.map(evidenceTypeLabel).join('、') }}
              </div>
            </div>

            <div v-if="availableStageOptions.length && !isProjectClosed" class="flex items-center gap-2">
              <select v-model="targetWorkflowStage" class="flex-1 min-w-0 h-8 px-2.5 rounded border border-light-outline-variant text-[12px] bg-light-surface-container-lowest">
                <option value="">选择目标阶段…</option>
                <option v-for="st in availableStageOptions" :key="st.key" :value="st.key">
                  {{ st.relationTag ? `[${st.relationTag}] ` : '' }}{{ st.name }} ({{ st.key }})
                </option>
              </select>
              <button
                type="button"
                :disabled="busy || !targetWorkflowStage"
                class="h-8 shrink-0 whitespace-nowrap px-3 rounded border border-light-outline-variant text-[12px] font-medium hover:bg-light-surface-container-low disabled:opacity-50"
                @click="transitionStage"
              >
                流转阶段
              </button>
            </div>

            <div v-if="task.status === 'REVIEW' && canReviewCurrentTask && !isProjectClosed" class="pt-2 border-t border-light-outline-variant space-y-2">
              <p class="text-[12px] font-medium text-warning">当前任务正等待审核放行</p>
              <input
                v-model="reviewComment"
                type="text"
                placeholder="审核意见（可选）..."
                class="w-full h-8 px-2.5 rounded border border-light-outline-variant text-[12px]"
              />
              <div class="flex items-center gap-2">
                <button
                  type="button"
                  :disabled="busy"
                  class="h-8 px-3 rounded bg-success text-on-success text-[12px] font-medium"
                  @click="reviewTask('APPROVE')"
                >
                  审核通过 (DONE)
                </button>
                <button
                  type="button"
                  :disabled="busy"
                  class="h-8 px-3 rounded bg-light-error-container text-light-on-error-container border border-light-error/20 text-[12px] font-medium"
                  @click="reviewTask('REJECT')"
                >
                  退回修改 (→ {{ reviewRejectTarget }})
                </button>
              </div>
            </div>
            <p v-else-if="!isProjectClosed && task.status !== 'REVIEW'" class="text-[12px] text-light-on-surface-variant">
              任务流转至 REVIEW 后，审核员可在此执行最终放行或退回（退回目标：{{ reviewRejectTarget }}）。
            </p>
          </section>
        </div>

        <div class="space-y-4">
          <details class="fold"><summary>指派 Agent</summary><!-- Agent Task Assignment -->
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-3">
            <div class="flex items-center justify-between">
              <h3 class="text-[14px] font-semibold text-light-on-surface">Agent 任务指派</h3>
              <span class="text-[12px] text-light-on-surface-variant font-mono">{{ agentAssignments.length ? `${agentAssignments.length} 条记录` : '' }}</span>
            </div>
            <div v-if="isManager && !isProjectClosed" class="flex items-center gap-2">
              <select v-model="assignAgentId" class="flex-1 h-8 px-2.5 rounded border border-light-outline-variant text-[12px] bg-light-surface-container-lowest">
                <option value="">选择项目内已绑定 Agent…</option>
                <option
                  v-for="pa in boundProjectAgents"
                  :key="pa.agent_id || pa.id"
                  :value="pa.agent_id || pa.id"
                >
                  {{ pa.agent_name }} ({{ pa.member_name }})
                </option>
              </select>
              <button
                type="button"
                :disabled="busy || !assignAgentId"
                class="h-8 px-3 rounded bg-light-primary text-light-on-primary text-[12px] font-medium disabled:opacity-50"
                @click="assignAgentToTask"
              >
                指派执行
              </button>
            </div>
            <div v-if="!agentAssignments.length" class="text-[12px] text-light-on-surface-variant">暂无 Agent 指派记录。{{ isManager ? '' : '此处只读；指派由项目 Owner 或 Manager 操作，Agent 执行授权由当前人工负责人发起。' }}</div>
            <ul v-else class="space-y-2">
              <li
                v-for="aa in agentAssignments"
                :key="String(aa.id)"
                class="p-2.5 rounded border border-light-outline-variant bg-light-surface-container-low/40 flex items-center justify-between gap-2 text-[12px]"
              >
                <div>
                  <span class="font-medium text-light-on-surface">{{ aa.agent_name }}</span>
                  <span class="text-light-on-surface-variant ml-2">({{ aa.owner_name }})</span>
                </div>
                <div class="flex items-center gap-2">
                  <StatusTag :label="String(aa.status)" :tone="aa.status === 'REVOKED' ? 'neutral' : 'primary'" />
                  <button
                    v-if="isManager && !isProjectClosed && (aa.status === 'ASSIGNED' || aa.status === 'ACCEPTED')"
                    type="button"
                    class="text-[11px] text-light-error hover:underline"
                    @click="recoverAgentAssignment(String(aa.id))"
                  >
                    回收
                  </button>
                </div>
              </li>
            </ul>
          </section></details>

          <details class="fold"><summary>前置依赖</summary><!-- Dependencies Editor -->
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-2.5">
            <div class="flex items-center justify-between">
              <h3 class="text-[14px] font-semibold text-light-on-surface">前置依赖任务</h3>
              <button
                v-if="isManager && !isProjectClosed"
                type="button"
                :disabled="busy"
                class="h-7 px-2.5 rounded border border-light-outline-variant text-[12px] font-medium hover:bg-light-surface-container-low"
                @click="saveDependencies"
              >
                保存依赖
              </button>
            </div>
            <div v-if="!otherProjectTasks.length" class="text-[12px] text-light-on-surface-variant">项目内暂无其他可关联任务。</div>
            <div v-else class="max-h-36 overflow-y-auto space-y-1.5 pr-1">
              <label
                v-for="ot in otherProjectTasks"
                :key="ot.id"
                class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded border border-light-outline-variant text-[12px] cursor-pointer hover:bg-light-surface-container-low/40"
              >
                <span class="flex items-center gap-2 min-w-0">
                  <input
                    type="checkbox"
                    :disabled="!isManager || isProjectClosed"
                    :checked="selectedDeps.includes(ot.id)"
                    class="accent-light-primary"
                    @change="toggleDep(ot.id)"
                  />
                  <span class="truncate">{{ ot.title }}</span>
                </span>
                <span class="font-mono text-[11px] text-light-on-surface-variant shrink-0">{{ ot.status }}</span>
              </label>
            </div>
          </section></details>

          <!-- Task Event Timeline -->
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-3">
            <h3 class="text-[14px] font-semibold text-light-on-surface">任务执行与进度记录</h3>
            <div v-if="!timelineItems.length" class="text-[12px] text-light-on-surface-variant">暂无执行或进度记录。</div>
            <ul v-else class="max-h-72 overflow-y-auto space-y-2 text-[12px]">
              <li v-for="(ev, i) in timelineItems" :key="String(ev.event_id || ev.message_id || i)" class="py-2 border-b border-light-outline-variant/60 last:border-0 space-y-1">
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span class="font-medium text-light-on-surface" :data-event-code="ev.event_type" :title="ev.kind === 'event' ? String(ev.event_type || '') : undefined">{{ timelineSummary(ev) }}</span>
                      <span class="text-light-on-surface-variant">{{ timelineActorLabel(ev) }}</span>
                    </div>
                    <p v-if="timelineNote(ev)" class="mt-1 whitespace-pre-wrap break-words text-light-on-surface-variant leading-5">
                      {{ ev.event_type === 'artifact.version.reviewed' ? '审核说明：' : '进度备注：' }}{{ timelineNote(ev) }}
                    </p>
                  </div>
                  <span class="font-mono tabular-nums text-light-on-surface-variant shrink-0">{{ formatTime(String(ev.occurred_at || '')) }}</span>
                </div>
              </li>
            </ul>
          </section>
        </div>
      </div>

      <!-- Tab 2: Artifacts & Quality -->
      <div v-if="activeTab === 'artifacts'" class="space-y-5">
        <section class="p-4 rounded-lg border border-light-outline-variant bg-light-surface-container-low/30 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 class="text-[14px] font-semibold text-light-on-surface">交付证据与自动化质检</h3>
              <p class="text-[12px] text-light-on-surface-variant mt-0.5">
                代码提交、测试报告与质量指标默认由已授权 Agent / CI 通过 MCP 自动上报。
              </p>
            </div>
            <div class="flex items-center gap-3">
              <span v-if="artifactQuality && artifactQuality.latest" class="font-mono text-[12px] text-light-on-surface-variant">
                最新质检评分: {{ (artifactQuality.latest as any).quality?.score ?? '—' }} ({{ (artifactQuality.latest as any).quality?.status ?? '—' }})
              </span>
              <button
                v-if="!isProjectClosed"
                type="button"
                class="h-8 px-3 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low"
                @click="showManualArtifact = !showManualArtifact"
              >
                {{ showManualArtifact ? '收起人工补充' : '+ 人工补充交付物' }}
              </button>
            </div>
          </div>

          <div v-if="showManualArtifact && !isProjectClosed" class="pt-3 border-t border-light-outline-variant space-y-3">
            <fieldset v-if="technicalScope?.state === 'SCOPED'" class="space-y-2 text-[13px]" :disabled="busy">
              <legend class="font-medium">技术证据（可留待补测）</legend>
              <div v-for="(entry, id) in technicalNotes" :key="id" class="flex flex-wrap gap-2">
                <label>{{ id }}
                  <select v-model="entry.outcome" :aria-label="id + ' 检查结果'" class="border rounded p-1">
                    <option value="NOT_RUN">未测试</option><option value="PASS">通过</option><option value="FAIL">失败</option>
                  </select>
                </label>
                <input v-model="entry.note" :aria-label="id + ' 技术说明'" placeholder="技术说明" class="border rounded p-1" />
                <input v-model="entry.reference" :aria-label="id + ' 证据引用'" placeholder="证据 URI / 引用" class="border rounded p-1" />
                <input v-model="entry.sha256" :aria-label="id + ' 证据 SHA256'" placeholder="证据 SHA256" class="border rounded p-1" />
              </div>
            </fieldset>

            <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5">
              <select v-model="artifactForm.artifact_type" class="h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
                <option value="design_doc">design_doc（设计文档）</option>
                <option value="test_report">test_report（测试报告）</option>
                <option value="pull_request">pull_request（PR 链接）</option>
                <option value="build_package">build_package（构建包）</option>
                <option value="git_commit">git_commit（提交记录）</option>
              </select>
              <input
                v-model="artifactForm.uri"
                type="text"
                placeholder="交付物链接 URI (必填)…"
                class="lg:col-span-2 h-9 px-3 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]"
              />
              <input
                v-model="artifactForm.commit_sha"
                type="text"
                placeholder="Commit SHA (可选)"
                class="h-9 px-3 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px] font-mono"
              />
              <button
                type="button"
                :disabled="busy || !artifactForm.uri.trim()"
                class="h-9 px-3 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50"
                @click="submitArtifact"
              >
                补充提交
              </button>
            </div>
            <div class="flex flex-wrap items-center gap-3 text-[12px]">
              <label v-if="availableManualReworks.length" class="flex items-center gap-1.5">
                <span>关联人工返工（可选）</span>
                <select v-model="artifactForm.manual_rework_id" :disabled="busy" class="border rounded px-2 py-1">
                  <option value="">普通新版本，不关联返工</option>
                  <option v-for="item in availableManualReworks" :key="item.id" :value="item.id">
                    v{{ item.source_version_number }} · {{ item.id }}
                  </option>
                </select>
              </label>
              <span class="text-light-on-surface-variant">可选 CI 元数据：</span>
              <label class="flex items-center gap-1.5">
                <span class="text-light-on-surface-variant">测试覆盖率 (%):</span>
                <input v-model="artifactForm.coverage_percent" type="number" min="0" max="100" placeholder="可选" class="w-20 h-7 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest font-mono" />
              </label>
              <label class="flex items-center gap-1.5">
                <span class="text-light-on-surface-variant">失败测试数:</span>
                <input v-model="artifactForm.failed_tests" type="number" min="0" placeholder="可选" class="w-20 h-7 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest font-mono" />
              </label>
            </div>
          </div>
        </section>

        <section class="border border-light-outline-variant rounded-lg overflow-hidden">
          <form
            v-if="artifactRejection"
            aria-label="确认驳回交付版本"
            class="p-4 border-b border-light-outline-variant space-y-3"
            @submit.prevent="reviewArtifactVersion(artifactRejection.id, 'REJECT')"
          >
            <h3 class="text-[14px] font-semibold">确认驳回交付版本 v{{ artifactRejection.number }}</h3>
            <p class="text-[12px] break-all">版本 ID：{{ artifactRejection.id }}</p>
            <p v-if="artifactRejection.uri" class="text-[12px] break-all">交付物：{{ artifactRejection.uri }}</p>
            <label class="block space-y-1 text-[13px]">
              <span>驳回原因（必填）</span>
              <textarea
                ref="artifactRejectReason"
                v-model="artifactRejection.reason"
                required
                maxlength="4000"
                rows="3"
                :disabled="busy"
                class="block w-full rounded border border-light-outline-variant bg-light-surface-container-lowest p-2"
              ></textarea>
            </label>
            <div class="flex gap-2">
              <button type="button" :disabled="busy" class="h-8 px-3 rounded border border-light-outline-variant"
                @click="artifactRejection = undefined">取消驳回</button>
              <button type="submit" :disabled="busy || !artifactRejection.reason.trim() || isProjectClosed"
                class="h-8 px-3 rounded bg-light-error-container text-on-error-container disabled:opacity-50">确认驳回</button>
            </div>
          </form>
          <form v-if="manualReworkDraft" aria-label="登记人工返工" @submit.prevent="openManualRework"
            class="p-4 border-b border-light-outline-variant space-y-2">
            <h3 class="font-semibold">登记 v{{ manualReworkDraft.number }} 的人工返工</h3>
            <p class="text-[12px] break-all">原版本：{{ manualReworkDraft.versionId }}</p>
            <p class="text-[12px] whitespace-pre-wrap">原驳回原因：{{ manualReworkDraft.reason }}</p>
            <p class="text-[12px]">此操作不会推进或退回 Workflow，也不会创建 Agent 执行。</p>
            <label class="block text-[13px]">
              返工责任人
              <select v-model="manualReworkDraft.memberId" :disabled="busy" required class="border rounded px-2 py-1">
                <option value="">选择当前任务成员</option>
                <option v-for="member in (task.assignees as Array<{id: string; name: string}>)" :key="member.id" :value="member.id">{{ member.name }}</option>
              </select>
            </label>
            <div class="flex gap-2">
              <button type="button" :disabled="busy" class="border rounded px-2 py-1" @click="manualReworkDraft = undefined">取消登记</button>
              <button type="submit" :disabled="busy || !manualReworkDraft.memberId || isProjectClosed"
                class="bg-light-primary text-white rounded px-2 py-1 disabled:opacity-50">确认登记返工</button>
            </div>
          </form>
          <p v-if="handoffVersion" role="status" class="p-2 text-sm">原事项：制品 v{{handoffVersion.number}} · {{handoffVersion.vid}} · {{handoffVersion.run?'Run '+handoffVersion.run:'未记录 Run 关联'}}。仅展示该版本。</p>
          <p v-if="handoffVersion && unverifiedPin?.pin===handoffVersion" role="alert" class="p-2 text-sm">{{unverifiedPin.message}}</p>
          <div v-if="!shownArtifacts.length" class="p-6 text-[13px] text-light-on-surface-variant">{{handoffVersion?'未能核实此事项对应的制品版本，无可用审核操作。':'暂无交付物版本记录。'}}</div>
          <div v-else aria-label="交付版本列表" class="min-w-0 divide-y divide-light-outline-variant">
            <article v-for="av in shownArtifacts" :key="String(av.id)" :aria-label="'交付物版本 v' + av.version_number"
              class="min-w-0 px-3 py-3 sm:px-4 space-y-2 text-[13px] [overflow-wrap:anywhere]">
              <div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <div class="min-w-0 flex flex-wrap items-baseline gap-x-2">
                  <h4 class="font-mono font-semibold whitespace-nowrap">v{{ av.version_number }}</h4>
                  <span class="min-w-0 font-mono text-[12px] text-light-on-surface-variant">{{ av.artifact_type }}</span>
                </div>
                <StatusTag
                  :label="knownDisplayCode(artifactReviewLabels, String(av.review_status))"
                  :title="String(av.review_status)"
                  :tone="av.review_status === 'APPROVED' ? 'success' : av.review_status === 'REJECTED' ? 'error' : av.review_status === 'PENDING' ? 'warning' : 'neutral'"
                />
              </div>
              <div class="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-[12px]">
                <p class="min-w-0 text-light-on-surface-variant">提交来源：{{ av.actor_name || av.actor_type }} ({{ av.actor_type === 'AGENT' ? 'Agent' : '人工' }})</p>
                <button v-if="artifactTechnical(av)" type="button" class="max-w-full text-left text-light-primary underline" @click="revealTechnicalVersion(String(av.id))">
                  查看技术证据 · {{ technicalEvidenceSummary(av) }}
                </button>
              </div>
              <p v-if="technicalBlockers(av).length" data-testid="artifact-technical-blockers" role="status" :title="technicalBlockers(av).join('、')" class="text-warning text-[12px]">
                技术审核受阻：{{ technicalBlockers(av).map(code => knownDisplayCode(technicalBlockerText, code)).join('、') }}
              </p>
              <p v-if="av.review_comment" class="whitespace-pre-wrap text-[12px]">
                {{ av.review_status === 'REJECTED' ? '驳回原因：' : '审核意见：' }}{{ av.review_comment }}
              </p>
              <p v-if="av.reviewer_name || av.reviewed_by_member_id || av.reviewed_at" class="text-[12px] text-light-on-surface-variant">
                审核人：{{ av.reviewer_name || av.reviewed_by_member_id || '—' }} · 审核时间：{{ av.reviewed_at ? formatTime(String(av.reviewed_at)) : '—' }}
              </p>
              <details class="min-w-0 text-[12px]">
                <summary class="cursor-pointer text-light-primary">交付地址与提交信息
                  <span aria-hidden="true" class="ml-1 inline-block max-w-[45%] truncate align-bottom font-mono text-light-on-surface-variant">{{ artifactReferenceName(av.uri) }}</span>
                </summary>
                <dl class="mt-2 space-y-1 rounded bg-light-surface-container-low p-2">
                  <div><dt class="text-light-on-surface-variant">交付地址（URI）</dt><dd class="font-mono select-text">{{ av.uri || '—' }}</dd></div>
                  <div><dt class="text-light-on-surface-variant">Commit</dt><dd class="font-mono select-text">{{ av.commit_sha || '—' }}</dd></div>
                </dl>
              </details>
              <div v-if="isPendingArtifactReview(av) || canOpenManualRework(av)" class="flex flex-wrap items-center gap-2">
                <template v-if="isPendingArtifactReview(av)">
                  <button type="button"
                    class="min-h-8 shrink-0 whitespace-nowrap rounded border border-light-outline-variant px-3 text-[12px] font-medium disabled:opacity-50"
                    :disabled="busy || !!artifactRejection || technicallyBlocked(av)"
                    @click="technicalScope?.state === 'SCOPED'
                      ? revealTechnicalVersion(String(av.id), true)
                      : reviewArtifactVersion(String(av.id), 'APPROVE')">
                    {{ technicalScope?.state === 'SCOPED' ? '审核技术证据' : '通过' }}
                  </button>
                  <button type="button"
                    class="min-h-8 shrink-0 whitespace-nowrap rounded border border-light-outline-variant px-3 text-[12px] font-medium disabled:opacity-50"
                    :disabled="busy || !!artifactRejection" @click="prepareArtifactRejection(av)">驳回</button>
                </template>
                <button v-if="canOpenManualRework(av)" type="button" :disabled="busy || !!manualReworkDraft"
                  class="min-h-8 shrink-0 whitespace-nowrap rounded border border-light-outline-variant px-3 text-[12px] disabled:opacity-50"
                  @click="prepareManualRework(av)">登记人工返工</button>
              </div>
            </article>
          </div>
          <section v-if="selectedTechnicalVersion" ref="technicalDetailsPanel" aria-label="制品技术证据详情" class="min-w-0 [overflow-wrap:anywhere] p-3 sm:p-5 border-t border-light-outline-variant space-y-3">
            <div class="flex items-center justify-between gap-3"><h3 class="font-semibold">v{{ selectedTechnicalVersion.version_number }} 技术证据</h3>
              <button type="button" class="underline shrink-0" @click="openTechnicalVersion = ''">收起技术证据</button></div>
                  <div v-if="artifactTechnical(selectedTechnicalVersion)" data-testid="artifact-technical-evidence" class="space-y-3 break-words text-[13px]">
                    <p>技术证据 · Run {{ artifactTechnical(selectedTechnicalVersion)?.run_id }} · 制品 {{ artifactTechnical(selectedTechnicalVersion)?.artifact_version_id }}</p>
                    <p>验收基线 {{ artifactTechnical(selectedTechnicalVersion)?.baseline_sha256 }}</p>
                    <p>任务范围 {{ artifactTechnical(selectedTechnicalVersion)?.scope_sha256 }}</p>
                    <div class="p-3 border rounded space-y-2" v-for="check in artifactTechnical(selectedTechnicalVersion)?.checks" :key="check.criterion_id">
                      <p>{{ check.criterion_id }} · {{ check.outcome }} · {{ check.note }}</p>
                      <div v-for="item in check.evidence" :key="item.reference" class="break-all whitespace-normal">
                        <p>{{ item.reference }}</p><details><summary><code>{{ shortDigest(item.sha256) }}</code></summary><code class="block">{{ item.sha256 }}</code><button type="button" class="underline" @click="copyDigest(item.sha256)">复制证据 SHA</button></details>
                      </div>
                    </div>
                  </div>

                  <form v-if="technicalReview?.versionId === String(selectedTechnicalVersion.id)" class="text-left space-y-3 border-t pt-3" @submit.prevent="reviewArtifactVersion(String(selectedTechnicalVersion.id), 'APPROVE')">
                    <label class="flex gap-1"><input v-model="technicalReview.confirmed" type="checkbox" :disabled="busy" />已核对当前制品、Run 和全部适用 AC 的技术证据</label>
                    <textarea v-model="technicalReview.comment" aria-label="技术审核结论" class="w-full border p-1" :disabled="busy"></textarea>
                    <button type="submit" class="rounded bg-light-primary text-light-on-primary px-4 py-2 font-semibold disabled:opacity-50" :disabled="busy || technicallyBlocked(selectedTechnicalVersion) || !technicalReview.confirmed || !technicalReview.comment.trim()">确认技术审核通过</button>
                    <button type="button" :disabled="busy" @click="technicalReview = undefined">取消技术审核</button>
                  </form>
          </section>
        </section>
        <section v-if="manualReworks.length" aria-label="任务人工返工记录" class="border rounded p-4 space-y-3">
          <h3 class="font-semibold">任务人工返工记录</h3>
          <article v-for="item in manualReworks" :key="item.id" class="text-[13px] break-all">
            <p>{{ item.status === 'OPEN' ? '待重交' : '已重交（不等于已审核）' }} · 责任人 {{ item.responsible_name }} · {{ item.id }}</p>
            <p>原版本 v{{ item.source_version_number }}（{{ item.source_version_id }}） · 原审核 {{ item.source_review_event_id }}</p>
            <p>Run：{{ item.run_id || '未关联 Run' }}</p>
            <p class="whitespace-pre-wrap">原驳回原因：{{ item.source_review_reason }}</p>
            <p v-if="item.replacement_version_id">重交版本 v{{ item.replacement_version_number }}（{{ item.replacement_version_id }}）</p>
          </article>
        </section>
      </div>

      <!-- Tab 3: Work Packages -->
      <div v-if="activeTab === 'workpackages'" class="space-y-4">
        <div v-if="workSummary" class="grid grid-cols-3 gap-3">
          <div class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low/40">
            <p class="text-[12px] text-light-on-surface-variant">子 Work Package 数</p>
            <p class="text-[18px] font-semibold font-mono tabular-nums">{{ workSummary.work_package_count }}</p>
          </div>
          <div class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low/40">
            <p class="text-[12px] text-light-on-surface-variant">子包平均进度</p>
            <p class="text-[18px] font-semibold font-mono tabular-nums">{{ workSummary.overall_progress }}%</p>
          </div>
          <div class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low/40">
            <p class="text-[12px] text-light-on-surface-variant">累计交付版本数</p>
            <p class="text-[18px] font-semibold font-mono tabular-nums">{{ workSummary.artifact_count }}</p>
          </div>
        </div>

        <div v-if="!workPackages.length" class="p-6 text-[13px] text-light-on-surface-variant border border-light-outline-variant rounded-lg">
          当前任务尚未拆解子 Work Package。
        </div>
        <div v-else class="space-y-2.5">
          <div
            v-for="wp in workPackages"
            :key="String(wp.id)"
            class="p-4 rounded-lg border border-light-outline-variant flex items-center justify-between gap-4"
          >
            <div>
              <div class="flex items-center gap-2">
                <span class="text-[14px] font-medium text-light-on-surface">{{ wp.title }}</span>
                <StatusTag :label="String(wp.task_status)" :tone="taskStatusMeta(String(wp.task_status)).tone" />
              </div>
              <p class="text-[12px] text-light-on-surface-variant mt-1">
                负责人: {{ wp.assignee_name }} · Agent: {{ wp.agent_name || '未指定' }} · 进度 {{ wp.progress }}%
              </p>
            </div>
            <div v-if="isManager && !isProjectClosed" class="flex items-center gap-1.5">
              <button
                type="button"
                class="h-8 px-2.5 rounded bg-success text-on-success text-[12px] font-medium"
                @click="reviewWorkPackage(String(wp.id), 'APPROVE')"
              >
                验收
              </button>
              <button
                type="button"
                class="h-8 px-2.5 rounded border border-light-outline-variant text-[12px] font-medium"
                @click="reviewWorkPackage(String(wp.id), 'REJECT')"
              >
                退回
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- Tab 4: Regressions -->
      <div v-if="activeTab === 'regressions'" class="space-y-4">
        <div
          v-if="!isProjectClosed"
          class="p-4 rounded-lg border border-light-outline-variant bg-light-surface-container-low/40 space-y-2.5"
        >
          <p class="text-[12px] text-light-on-surface-variant">
            登记需要追踪的回归验证检查项；结果可由 QA 审核人员确认或由 CI / Agent 回填。
          </p>
          <div class="flex flex-wrap items-center gap-2.5">
            <input
              v-model="regTitle"
              type="text"
              placeholder="新增回归测试检查项名称（如：API 权限边界回归测试）…"
              class="flex-1 min-w-[220px] h-9 px-3 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]"
            />
            <select v-model="regEvidenceId" class="h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
              <option value="">关联交付物版本（可选）</option>
              <option v-for="av in artifactVersions" :key="String(av.id)" :value="String(av.id)">
                v{{ av.version_number }} · {{ av.artifact_type }}
              </option>
            </select>
            <button
              type="button"
              :disabled="busy || !regTitle.trim()"
              class="h-9 px-3.5 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50"
              @click="createRegression"
            >
              + 新建回归项
            </button>
          </div>
        </div>

        <div v-if="!regressions.length" class="p-6 text-[13px] text-light-on-surface-variant border border-light-outline-variant rounded-lg">
          暂无回归验证记录。
        </div>
        <div v-else class="space-y-2.5">
          <div
            v-for="reg in regressions"
            :key="String(reg.id)"
            class="p-4 rounded-lg border border-light-outline-variant flex items-center justify-between gap-3"
          >
            <div>
              <div class="flex items-center gap-2">
                <span class="text-[14px] font-medium text-light-on-surface">{{ reg.title }}</span>
                <StatusTag
                  :label="String(reg.status)"
                  :tone="reg.status === 'PASS' ? 'success' : reg.status === 'FAIL' ? 'error' : 'warning'"
                />
              </div>
              <p v-if="reg.result_summary" class="text-[12px] text-light-on-surface-variant mt-1">{{ reg.result_summary }}</p>
            </div>
            <div v-if="!isProjectClosed" class="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                class="h-8 px-2.5 rounded bg-success text-on-success text-[12px] font-medium"
                @click="submitRegressionResult(String(reg.id), 'PASS')"
              >
                标记 PASS
              </button>
              <button
                type="button"
                class="h-8 px-2.5 rounded bg-light-error-container text-light-on-error-container border border-light-error/20 text-[12px] font-medium"
                @click="submitRegressionResult(String(reg.id), 'FAIL')"
              >
                标记 FAIL
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- Tab 5: Task Collaboration Space (Gap #3) -->
      <div v-if="activeTab === 'collab'" class="space-y-5">
        <details class="fold"><summary>高级治理 · 协作会话状态</summary><div class="p-4 rounded-lg border border-light-outline-variant bg-light-surface-container-low/40 flex flex-wrap items-center justify-between gap-3">
          <div class="flex items-center gap-2.5">
            <span class="text-[13px] font-semibold text-light-on-surface">协作会话状态:</span>
            <StatusTag
              :label="String(collabSession?.status || 'OPEN')"
              :tone="collabSession?.status === 'OPEN' ? 'success' : collabSession?.status === 'PAUSED' ? 'warning' : 'neutral'"
            />
          </div>
          <div v-if="!isProjectClosed" class="flex items-center gap-1.5">
            <button
              v-for="st in (['OPEN', 'PAUSED', 'CLOSED'] as const)"
              :key="st"
              type="button"
              :disabled="collaborationBusy || collabSession?.status === st"
              class="h-7 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low disabled:opacity-50"
              @click="updateSessionStatus(st)"
            >
              设为 {{ st }}
            </button>
          </div>
        </div></details>

        <div class="space-y-4">
          <!-- Messages -->
          <section class="p-4 rounded-lg border border-light-outline-variant flex flex-col gap-3">
            <h3 class="text-[14px] font-semibold text-light-on-surface">实时协作消息</h3>
            <div class="max-h-56 overflow-y-auto space-y-2 pr-1">
              <div v-if="!collabMessages.length" class="text-[12px] text-light-on-surface-variant py-4 text-center">
                暂无会话消息，发送第一条人机协同消息。
              </div>
              <div
                v-for="cm in collabMessages"
                :key="String(cm.id)"
                class="p-2.5 rounded border border-light-outline-variant bg-light-surface-container-low/30 text-[12px]"
              >
                <div class="flex items-center justify-between text-light-on-surface-variant mb-1">
                  <span class="font-medium text-light-on-surface">{{ collaborationAuthor(cm) }}</span>
                  <span class="font-mono tabular-nums">{{ formatTime(String(cm.created_at || '')) }}</span>
                </div>
                <p class="text-light-on-surface whitespace-pre-line">{{ cm.content }}</p>
              </div>
            </div>
            <div v-if="!isProjectClosed" class="flex items-center gap-2 pt-2 border-t border-light-outline-variant">
              <input
                v-model="msgContent"
                type="text"
                placeholder="输入协作消息或回复…"
                class="flex-1 h-9 px-3 rounded border border-light-outline-variant text-[13px]"
                @keyup.enter="sendCollabMessage"
              />
              <button
                type="button"
                :disabled="collaborationBusy || !msgContent.trim() || collabSession?.status !== 'OPEN'"
                class="h-9 px-3.5 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50"
                @click="sendCollabMessage"
              >
                发送
              </button>
            </div>
          </section>

          <!-- Proposals & Session Grants -->
          <details class="fold"><summary>高级治理 · 协作提案与授权</summary><div class="space-y-4">
            <section class="p-4 rounded-lg border border-light-outline-variant space-y-3">
              <h3 class="text-[14px] font-semibold text-light-on-surface">协作提案 (Proposals)</h3>
              <template v-if="!isProjectClosed">
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <select v-model="proposalForm.proposal_type" class="h-8 px-2 rounded border border-light-outline-variant text-[12px] bg-light-surface-container-lowest">
                    <option value="HELP_REQUEST">协助请求</option>
                    <option value="DESIGN_CHANGE">方案变更建议</option>
                    <option value="SUBTASK_SPLIT">任务拆解建议</option>
                  </select>
                  <input
                    v-model="proposalForm.title"
                    type="text"
                    placeholder="提案标题…"
                    class="h-8 px-2.5 rounded border border-light-outline-variant text-[12px]"
                  />
                </div>
                <div class="flex items-center gap-2">
                  <input
                    v-model="proposalForm.summary"
                    type="text"
                    placeholder="提案说明…"
                    class="flex-1 h-8 px-2.5 rounded border border-light-outline-variant text-[12px]"
                  />
                  <button
                    type="button"
                    :disabled="collaborationBusy || !proposalForm.title.trim()"
                    class="h-8 px-3 rounded border border-light-outline-variant text-[12px] font-medium hover:bg-light-surface-container-low disabled:opacity-50"
                    @click="createProposal"
                  >
                    提交提案
                  </button>
                </div>
              </template>
              <ul v-if="collabProposals.length" class="space-y-2 max-h-40 overflow-y-auto">
                <li
                  v-for="cp in collabProposals"
                  :key="String(cp.id)"
                  class="p-2.5 rounded border border-light-outline-variant text-[12px] flex items-start justify-between gap-2"
                >
                  <div>
                    <div class="flex items-center gap-1.5">
                      <span class="font-medium">{{ cp.title }}</span>
                      <StatusTag
                        :label="String(cp.status)"
                        :tone="cp.status === 'ACCEPTED' ? 'success' : cp.status === 'REJECTED' ? 'error' : 'warning'"
                      />
                    </div>
                    <p class="text-light-on-surface-variant mt-0.5">
                      {{ collaborationAuthor(cp) }} · {{ cp.summary }}
                    </p>
                  </div>
                  <div v-if="cp.status === 'PENDING' && !isProjectClosed" class="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      class="h-7 px-2 rounded bg-success text-on-success text-[11px]"
                      :disabled="collaborationBusy"
                      @click="decideProposal(String(cp.id), 'ACCEPTED')"
                    >
                      采纳
                    </button>
                    <button
                      type="button"
                      class="h-7 px-2 rounded border border-light-outline-variant text-[11px]"
                      :disabled="collaborationBusy"
                      @click="decideProposal(String(cp.id), 'REJECTED')"
                    >
                      拒绝
                    </button>
                  </div>
                </li>
              </ul>
            </section>

            <section class="p-4 rounded-lg border border-light-outline-variant space-y-2.5">
              <h3 class="text-[14px] font-semibold text-light-on-surface">任务协作授权 (Collaboration Grants)</h3>
              <template v-if="!isProjectClosed">
                <div class="flex flex-wrap items-center gap-2">
                  <select v-model="collabGrantForm.agent_id" class="flex-1 h-8 px-2 rounded border border-light-outline-variant text-[12px] bg-light-surface-container-lowest">
                    <option value="">选择已绑定本项目的名下 Agent…</option>
                    <option v-for="ag in myOwnedAgents" :key="ag.id" :value="ag.id">{{ ag.name }}</option>
                  </select>
                  <select v-model.number="collabGrantForm.days" class="h-8 px-2 rounded border border-light-outline-variant text-[12px] bg-light-surface-container-lowest">
                    <option :value="1">1 天</option>
                    <option :value="7">7 天</option>
                    <option :value="30">30 天</option>
                  </select>
                  <button
                    type="button"
                    :disabled="collaborationBusy || !collabGrantForm.agent_id"
                    class="h-8 px-3 rounded bg-light-primary text-light-on-primary text-[12px] font-medium disabled:opacity-50"
                    @click="grantTaskCollab"
                  >
                    授权协作
                  </button>
                </div>
                <p v-if="!myOwnedAgents.length" class="text-[11px] text-light-on-surface-variant">
                  你名下暂无已绑定到当前项目的可用 Agent。
                </p>
              </template>
              <ul v-if="collabGrants.length" class="space-y-1.5 text-[12px]">
                <li
                  v-for="cg in collabGrants"
                  :key="String(cg.id)"
                  class="p-2 rounded border border-light-outline-variant flex items-center justify-between gap-2"
                >
                  <span>{{ cg.agent_name }} · {{ cg.effective_status || cg.status }}</span>
                  <button
                    v-if="cg.status !== 'REVOKED' && !isProjectClosed"
                    type="button"
                    class="text-[11px] text-light-error hover:underline"
                    :disabled="collaborationBusy"
                    @click="revokeCollabGrant(String(cg.id))"
                  >
                    撤销
                  </button>
                </li>
              </ul>
            </section>
          </div></details>
        </div>
      </div>
      </template>
    </div>
  </ModalShell>
</template>
