<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { evidenceTypeLabel, formatSlaDuration, formatTime, taskStatusMeta, workflowNodeTypeMeta } from '../../api';
import ModalShell from '../ModalShell.vue';
import StatusTag from '../StatusTag.vue';
import {
  api,
  appState,
  isManager,
  isProjectClosed,
  isReviewer,
  loadMyAgents,
  myBoundProjectAgents,
  refreshCurrentProject,
  showToast,
} from '../../store/appStore';

type DetailTab = 'overview' | 'artifacts' | 'workpackages' | 'regressions' | 'collab';

const activeTab = ref<DetailTab>('overview');
const loading = ref(false);
const busy = ref(false);

const task = ref<Record<string, unknown> | null>(null);
const artifactVersions = ref<Array<Record<string, unknown>>>([]);
const artifactQuality = ref<Record<string, unknown> | null>(null);
const workPackages = ref<Array<Record<string, unknown>>>([]);
const workSummary = ref<Record<string, unknown> | null>(null);
const timelineItems = ref<Array<Record<string, unknown>>>([]);
const agentAssignments = ref<Array<Record<string, unknown>>>([]);
const regressions = ref<Array<Record<string, unknown>>>([]);
const collabSession = ref<Record<string, unknown> | null>(null);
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
  return String(item.event_type || '任务事件');
}

function timelineNote(item: Record<string, unknown>): string {
  if (item.kind !== 'event' || item.event_type !== 'task.progress.updated') return '';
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
  const status = String(task.value?.status || '');
  return (appState.workflow?.stages || []).find((s) => s.key === status) || null;
});

const reviewRejectTarget = computed(() => {
  const reviewStage = (appState.workflow?.stages || []).find((s) => s.key === 'REVIEW');
  return reviewStage?.reject_target_key || 'IN_PROGRESS';
});

const availableStageOptions = computed(() => {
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

async function loadAll(tid: string) {
  loading.value = true;
  try {
    const [
      tData,
      avRes,
      aqRes,
      wpRes,
      wsRes,
      wtRes,
      aaRes,
      regRes,
      csRes,
      cmRes,
      cpRes,
      cgRes,
      waeRes,
    ] = await Promise.all([
      api<Record<string, unknown>>(`/api/v1/tasks/${tid}`),
      api<{ items: Array<Record<string, unknown>> }>(`/api/v1/tasks/${tid}/artifact-versions`),
      api<Record<string, unknown>>(`/api/v1/tasks/${tid}/artifact-quality`).catch(() => null),
      api<Array<Record<string, unknown>>>(`/api/v1/tasks/${tid}/work-packages`).catch(() => []),
      api<Record<string, unknown>>(`/api/v1/tasks/${tid}/work-summary`).catch(() => null),
      api<{ items: Array<Record<string, unknown>> }>(`/api/v1/tasks/${tid}/work-timeline`).catch(() => ({ items: [] })),
      api<{ items: Array<Record<string, unknown>> }>(`/api/v1/tasks/${tid}/agent-assignments`).catch(() => ({ items: [] })),
      api<{ items: Array<Record<string, unknown>> }>(`/api/v1/tasks/${tid}/regressions`).catch(() => ({ items: [] })),
      api<Record<string, unknown>>(`/api/v1/tasks/${tid}/collaboration-session`).catch(() => null),
      api<{ items: Array<Record<string, unknown>> }>(`/api/v1/tasks/${tid}/collaboration-messages`).catch(() => ({ items: [] })),
      api<{ items: Array<Record<string, unknown>> }>(`/api/v1/tasks/${tid}/collaboration-proposals`).catch(() => ({ items: [] })),
      api<{ items: Array<Record<string, unknown>> }>(`/api/v1/tasks/${tid}/collaboration-grants`).catch(() => ({ items: [] })),
      appState.selectedProjectId
        ? api<{ items: Array<Record<string, unknown>> }>(
            `/api/v1/projects/${appState.selectedProjectId}/workflow-agent-executions?task_id=${encodeURIComponent(tid)}&limit=50&offset=0`,
          ).catch(() => ({ items: [] }))
        : Promise.resolve({ items: [] }),
    ]);

    task.value = tData;
    progressForm.progress = Number(tData.progress ?? 0);
    selectedDeps.value = Array.isArray(tData.dependencies) ? tData.dependencies.map(String) : [];
    artifactVersions.value = avRes.items || [];
    artifactQuality.value = aqRes;
    workPackages.value = Array.isArray(wpRes) ? wpRes : [];
    workSummary.value = wsRes;
    timelineItems.value = wtRes.items || [];
    agentAssignments.value = aaRes.items || [];
    regressions.value = regRes.items || [];
    collabSession.value = csRes;
    collabMessages.value = cmRes.items || [];
    collabProposals.value = cpRes.items || [];
    collabGrants.value = cgRes.items || [];
    workflowAgentExecutions.value = waeRes.items || [];
    selectedExecutionId.value = '';
    executionEvents.value = [];
  } catch (err) {
    showToast(err instanceof Error ? err.message : '加载任务详情失败', 'error');
  } finally {
    loading.value = false;
  }
}

watch(
  () => appState.activeTaskId,
  (tid) => {
    if (tid) {
      activeTab.value = 'overview';
      showManualProgress.value = false;
      showManualArtifact.value = false;
      loadAll(tid);
    } else {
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
  if (!tid || !targetWorkflowStage.value) return;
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
  if (!tid) return;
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
      }),
    });
    artifactForm.uri = '';
    artifactForm.commit_sha = '';
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast('交付物已提交并记录版本', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '提交交付物失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function reviewArtifactVersion(vid: string, decision: 'APPROVE' | 'REJECT') {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    await api(`/api/v1/artifact-versions/${vid}/review`, {
      method: 'POST',
      body: JSON.stringify({ decision, comment: decision === 'APPROVE' ? '质量检查通过' : '需补充或修复交付物' }),
    });
    await Promise.all([loadAll(tid), refreshCurrentProject()]);
    showToast(decision === 'APPROVE' ? '交付版本已核准' : '交付版本已驳回', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '操作失败', 'error');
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

async function updateSessionStatus(status: 'OPEN' | 'PAUSED' | 'CLOSED') {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    collabSession.value = await api(`/api/v1/tasks/${tid}/collaboration-session`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    });
    showToast(`协作会话已切换为 ${status}`, 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '更新会话状态失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function sendCollabMessage() {
  const tid = appState.activeTaskId;
  if (!tid || !msgContent.value.trim()) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/collaboration-messages`, {
      method: 'POST',
      body: JSON.stringify({ content: msgContent.value.trim() }),
    });
    msgContent.value = '';
    await loadAll(tid);
  } catch (err) {
    showToast(err instanceof Error ? err.message : '发送协作消息失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function createProposal() {
  const tid = appState.activeTaskId;
  if (!tid || !proposalForm.title.trim()) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${tid}/collaboration-proposals`, {
      method: 'POST',
      body: JSON.stringify(proposalForm),
    });
    proposalForm.title = '';
    proposalForm.summary = '';
    await loadAll(tid);
    showToast('协作建议已发布', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '发布失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function decideProposal(pid: string, decision: 'ACCEPTED' | 'REJECTED') {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    await api(`/api/v1/collaboration-proposals/${pid}/decision`, {
      method: 'POST',
      body: JSON.stringify({ decision, comment: decision === 'ACCEPTED' ? '采纳协作建议' : '暂不采纳' }),
    });
    await loadAll(tid);
    showToast(decision === 'ACCEPTED' ? '已采纳建议' : '已拒绝建议', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '决策失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function grantTaskCollab() {
  const tid = appState.activeTaskId;
  if (!tid || !collabGrantForm.agent_id) return;
  busy.value = true;
  try {
    const expiresAt = new Date(Date.now() + collabGrantForm.days * 86400 * 1000).toISOString();
    await api(`/api/v1/tasks/${tid}/collaboration-grants`, {
      method: 'POST',
      body: JSON.stringify({
        agent_id: collabGrantForm.agent_id,
        scopes: collabGrantForm.scopes,
        resource_ids: [tid],
        expires_at: expiresAt,
      }),
    });
    collabGrantForm.agent_id = '';
    await Promise.all([loadAll(tid), loadMyAgents()]);
    showToast('已授予任务协作权限', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '授权失败', 'error');
  } finally {
    busy.value = false;
  }
}

async function revokeCollabGrant(gid: string) {
  const tid = appState.activeTaskId;
  if (!tid) return;
  busy.value = true;
  try {
    await api(`/api/v1/collaboration-grants/${gid}`, {
      method: 'DELETE',
      body: JSON.stringify({ reason: '任务空间内撤销协作授权' }),
    });
    await Promise.all([loadAll(tid), loadMyAgents()]);
    showToast('已撤销协作授权', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '撤销失败', 'error');
  } finally {
    busy.value = false;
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
    :subtitle="task ? `任务 ID: ${task.id} · 更新于 ${formatTime(String(task.updated_at || ''))}` : '正在加载…'"
    max-width-class="max-w-5xl"
    @close="appState.activeTaskId = null"
  >
    <div v-if="loading && !task" class="py-12 text-center text-[13px] text-light-on-surface-variant">
      正在加载任务执行上下文与协作记录…
    </div>

    <div v-else-if="task" class="space-y-5">
      <div
        v-if="isProjectClosed"
        class="p-3 rounded-lg border border-warning/30 bg-warning-container text-on-warning-container text-[12px] flex items-center gap-2"
      >
        <span class="material-symbols-outlined text-[16px]" aria-hidden="true">lock</span>
        <span>当前项目已收口（CLOSED），任务详情与协作空间处于只读查看模式。</span>
      </div>

      <!-- Status & Quick Actions Bar -->
      <div class="flex flex-wrap items-center justify-between gap-3 p-3.5 rounded-lg bg-light-surface-container-low border border-light-outline-variant">
        <div class="flex flex-wrap items-center gap-2.5">
          <StatusTag
            :label="taskStatusMeta(String(task.status), appState.workflow?.stages).label"
            :tone="taskStatusMeta(String(task.status), appState.workflow?.stages).tone"
            :icon="taskStatusMeta(String(task.status), appState.workflow?.stages).icon"
          />
          <span class="text-[13px] font-mono tabular-nums font-semibold text-light-on-surface">
            进度 {{ task.progress }}%
          </span>
          <span v-if="Array.isArray(task.assignees) && task.assignees.length" class="text-[12px] text-light-on-surface-variant">
            负责人: {{ (task.assignees as Array<{ name: string }>).map((a) => a.name).join('、') }}
          </span>
        </div>

        <div v-if="!isProjectClosed" class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            class="h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low"
            @click="appState.modals.executionGrant = true"
          >
            授权 Agent 执行
          </button>
          <button
            v-if="isManager"
            type="button"
            class="h-8 px-2.5 rounded bg-light-primary text-light-on-primary text-[12px] font-medium hover:bg-light-primary-container"
            @click="
              appState.modals.createWorkPackageParentId = String(task.id);
              appState.modals.createWorkPackage = true;
            "
          >
            + 拆解 Work Package
          </button>
        </div>
      </div>

      <!-- Inner Tabs -->
      <div class="flex flex-wrap gap-1 border-b border-light-outline-variant">
        <button
          v-for="t in [
            { id: 'overview', label: '概览与进度' },
            { id: 'artifacts', label: `交付物与质量 (${artifactVersions.length})` },
            { id: 'workpackages', label: `Work Packages (${workPackages.length})` },
            { id: 'regressions', label: `回归测试 (${regressions.length})` },
            { id: 'collab', label: `任务协作空间 (${collabMessages.length})` },
          ] as const"
          :key="t.id"
          type="button"
          class="px-3.5 py-2 text-[13px] font-medium border-b-2 transition-colors"
          :class="
            activeTab === t.id
              ? 'border-light-primary text-light-primary'
              : 'border-transparent text-light-on-surface-variant hover:text-light-on-surface'
          "
          @click="activeTab = t.id"
        >
          {{ t.label }}
        </button>
      </div>

      <!-- Tab 1: Overview & Progress & Review & Dependencies -->
      <div v-if="activeTab === 'overview'" class="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div class="space-y-4">
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-2">
            <h3 class="text-[14px] font-semibold text-light-on-surface">任务描述</h3>
            <p class="text-[13px] text-light-on-surface-variant whitespace-pre-line">
              {{ task.description || '暂无详细描述。' }}
            </p>
          </section>

          <!-- Execution Monitoring & Human Intervention -->
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-3">
            <div class="flex items-center justify-between gap-2">
              <h3 class="text-[14px] font-semibold text-light-on-surface">执行监督与人工干预</h3>
              <button
                v-if="!isProjectClosed"
                type="button"
                class="text-[12px] text-light-primary hover:underline"
                @click="showManualProgress = !showManualProgress"
              >
                {{ showManualProgress ? '收起人工进度调整' : '人工兜底调整进度' }}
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
                class="flex-1 h-8 px-2.5 rounded border border-light-outline-variant text-[12px]"
              />
              <button
                type="button"
                :disabled="busy"
                class="h-8 px-2.5 rounded bg-light-error-container text-light-on-error-container border border-light-error/20 text-[12px] font-medium"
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

          <!-- Workflow Agent Execution Observability -->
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
          </section>

          <!-- Review & Workflow Transition -->
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-3">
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
              <select v-model="targetWorkflowStage" class="flex-1 h-8 px-2.5 rounded border border-light-outline-variant text-[12px] bg-light-surface-container-lowest">
                <option value="">选择目标阶段…</option>
                <option v-for="st in availableStageOptions" :key="st.key" :value="st.key">
                  {{ st.relationTag ? `[${st.relationTag}] ` : '' }}{{ st.name }} ({{ st.key }})
                </option>
              </select>
              <button
                type="button"
                :disabled="busy || !targetWorkflowStage"
                class="h-8 px-3 rounded border border-light-outline-variant text-[12px] font-medium hover:bg-light-surface-container-low disabled:opacity-50"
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
          <!-- Agent Task Assignment -->
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-3">
            <div class="flex items-center justify-between">
              <h3 class="text-[14px] font-semibold text-light-on-surface">Agent 任务指派</h3>
              <span class="text-[12px] text-light-on-surface-variant font-mono">{{ agentAssignments.length }} 条记录</span>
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
            <div v-if="!agentAssignments.length" class="text-[12px] text-light-on-surface-variant">暂无 Agent 指派记录。</div>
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
          </section>

          <!-- Dependencies Editor -->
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
          </section>

          <!-- Task Event Timeline -->
          <section class="p-4 rounded-lg border border-light-outline-variant space-y-3">
            <h3 class="text-[14px] font-semibold text-light-on-surface">任务执行与进度记录</h3>
            <div v-if="!timelineItems.length" class="text-[12px] text-light-on-surface-variant">暂无执行或进度记录。</div>
            <ul v-else class="max-h-72 overflow-y-auto space-y-2 text-[12px]">
              <li v-for="(ev, i) in timelineItems" :key="String(ev.event_id || ev.message_id || i)" class="py-2 border-b border-light-outline-variant/60 last:border-0 space-y-1">
                <div class="flex items-start justify-between gap-3">
                  <div class="min-w-0 flex-1">
                    <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span class="font-medium text-light-on-surface">{{ timelineSummary(ev) }}</span>
                      <span class="text-light-on-surface-variant">{{ timelineActorLabel(ev) }}</span>
                    </div>
                    <p v-if="timelineNote(ev)" class="mt-1 whitespace-pre-wrap break-words text-light-on-surface-variant leading-5">
                      进度备注：{{ timelineNote(ev) }}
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
          <div v-if="!artifactVersions.length" class="p-6 text-[13px] text-light-on-surface-variant">暂无交付物版本记录。</div>
          <table v-else class="w-full text-left border-collapse text-[13px]">
            <thead>
              <tr class="border-b border-light-outline-variant bg-light-surface-container-low text-[12px] text-light-on-surface-variant">
                <th class="py-2.5 px-4 font-medium">版本</th>
                <th class="py-2.5 px-4 font-medium">类型 / URI</th>
                <th class="py-2.5 px-4 font-medium">Commit</th>
                <th class="py-2.5 px-4 font-medium">提交来源</th>
                <th class="py-2.5 px-4 font-medium">审核状态</th>
                <th v-if="!isProjectClosed && artifactVersions.some(canReviewArtifact)" class="py-2.5 px-4 font-medium text-right">核准</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-light-outline-variant">
              <tr v-for="av in artifactVersions" :key="String(av.id)">
                <td class="py-2.5 px-4 font-mono font-semibold">v{{ av.version_number }}</td>
                <td class="py-2.5 px-4">
                  <span class="font-mono text-[12px] text-light-primary">{{ av.artifact_type }}</span>
                  <p class="text-[12px] text-light-on-surface-variant font-mono truncate max-w-xs">{{ av.uri }}</p>
                </td>
                <td class="py-2.5 px-4 font-mono text-[12px]">{{ av.commit_sha ? String(av.commit_sha).slice(0, 8) : '—' }}</td>
                <td class="py-2.5 px-4 text-[12px]">
                  <span class="font-medium">{{ av.actor_name || av.actor_type }}</span>
                  <span class="text-light-on-surface-variant ml-1">({{ av.actor_type === 'AGENT' ? 'Agent' : '人工' }})</span>
                </td>
                <td class="py-2.5 px-4">
                  <StatusTag
                    :label="String(av.review_status)"
                    :tone="av.review_status === 'APPROVED' ? 'success' : av.review_status === 'REJECTED' ? 'error' : 'warning'"
                  />
                </td>
                <td v-if="!isProjectClosed && canReviewArtifact(av)" class="py-2.5 px-4 text-right space-x-1.5">
                  <button
                    type="button"
                    class="h-7 px-2 rounded bg-success text-on-success text-[11px] font-medium"
                    @click="reviewArtifactVersion(String(av.id), 'APPROVE')"
                  >
                    通过
                  </button>
                  <button
                    type="button"
                    class="h-7 px-2 rounded border border-light-outline-variant text-[11px] font-medium"
                    @click="reviewArtifactVersion(String(av.id), 'REJECT')"
                  >
                    驳回
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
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
        <div class="p-4 rounded-lg border border-light-outline-variant bg-light-surface-container-low/40 flex flex-wrap items-center justify-between gap-3">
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
              :disabled="busy || collabSession?.status === st"
              class="h-7 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low disabled:opacity-50"
              @click="updateSessionStatus(st)"
            >
              设为 {{ st }}
            </button>
          </div>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-2 gap-5">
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
                  <span class="font-medium text-light-on-surface">{{ cm.author_name }} ({{ cm.author_type }})</span>
                  <span class="font-mono tabular-nums">{{ formatTime(String(cm.created_at || '')) }}</span>
                </div>
                <p class="text-light-on-surface whitespace-pre-line">{{ cm.content }}</p>
              </div>
            </div>
            <div v-if="!isProjectClosed" class="flex items-center gap-2 pt-2 border-t border-light-outline-variant">
              <input
                v-model="msgContent"
                type="text"
                placeholder="输入协作指令或回复…"
                class="flex-1 h-9 px-3 rounded border border-light-outline-variant text-[13px]"
                @keyup.enter="sendCollabMessage"
              />
              <button
                type="button"
                :disabled="busy || !msgContent.trim() || collabSession?.status !== 'OPEN'"
                class="h-9 px-3.5 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50"
                @click="sendCollabMessage"
              >
                发送
              </button>
            </div>
          </section>

          <!-- Proposals & Session Grants -->
          <div class="space-y-4">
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
                    :disabled="busy || !proposalForm.title.trim()"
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
                      {{ cp.author_name }} ({{ cp.author_type === 'AGENT' ? 'Agent' : '成员' }}) · {{ cp.summary }}
                    </p>
                  </div>
                  <div v-if="cp.status === 'PENDING' && !isProjectClosed" class="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      class="h-7 px-2 rounded bg-success text-on-success text-[11px]"
                      @click="decideProposal(String(cp.id), 'ACCEPTED')"
                    >
                      采纳
                    </button>
                    <button
                      type="button"
                      class="h-7 px-2 rounded border border-light-outline-variant text-[11px]"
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
                    :disabled="busy || !collabGrantForm.agent_id"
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
                    @click="revokeCollabGrant(String(cg.id))"
                  >
                    撤销
                  </button>
                </li>
              </ul>
            </section>
          </div>
        </div>
      </div>
    </div>
  </ModalShell>
</template>
