<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { taskStatusMeta } from '../../api';
import { openEvidence } from '../../deliveryEvidence';
import ModalShell from '../ModalShell.vue';
import StatusTag from '../StatusTag.vue';
import { api, appState, isProjectClosed, isReviewer, refreshCurrentProject, showToast } from '../../store/appStore';

interface AcceptanceCriterion {
  index: number;
  text: string;
}

interface AcceptanceReport {
  requirement_id: string;
  project_id: string;
  title: string;
  status: string;
  acceptance_criteria: AcceptanceCriterion[];
  task_count: number;
  tasks: Array<{
    id: string;
    title: string;
    status: string;
    progress: number;
    artifact_count: number;
    latest_artifact_review_status: string | null;
  }>;
  all_tasks_done: boolean;
  missing_delivery_evidence_task_ids: string[];
  missing_artifact_version_task_ids: string[];
  quality_blockers: unknown[];
  risk_blockers: unknown[];
  ready_for_acceptance: boolean;
}

function artifactReviewMeta(raw: string) {
  switch (raw) {
    case 'PENDING': return { label: '待审核', tone: 'warning' } as const;
    case 'APPROVED': return { label: '已通过', tone: 'success' } as const;
    case 'REJECTED': return { label: '已驳回', tone: 'error' } as const;
    default: return { label: raw, tone: 'neutral' } as const;
  }
}

const loading = ref(false);
const reportError=ref(''), reportRetry=ref(0);
const submitting = ref(false);
const report = ref<AcceptanceReport | null>(null);
const checkedIndexes = ref<number[]>([]);
const comment = ref('');

const canDecide = computed(() => {
  const current = report.value;
  return !!current && isReviewer.value && !isProjectClosed.value && current.status !== 'ACCEPTED'
    && current.requirement_id === appState.activeRequirementId && current.project_id === appState.selectedProjectId;
});
const verifiedCriteria = computed(() => [...new Set(checkedIndexes.value)].sort((a, b) => a - b));
const allCriteriaVerified = computed(() => {
  const criteria = report.value?.acceptance_criteria ?? [];
  return criteria.length > 0
    && criteria.length === verifiedCriteria.value.length
    && criteria.every(({ index }) => verifiedCriteria.value.includes(index));
});

watch(
  [() => appState.activeRequirementId, () => appState.selectedProjectId, () => appState.authSessionSeq,reportRetry],
  async ([rid,pid], _previous, onCleanup) => {
    report.value = null;
    reportError.value='';
    checkedIndexes.value = [];
    comment.value = '';
    loading.value = !!rid;
    if (!rid) return;

    let cancelled = false;
    onCleanup(() => { cancelled = true; });
    try {
      const data = await api<AcceptanceReport>(`/api/v1/requirements/${rid}/acceptance-report`);
      if(cancelled)return;
      if(data.requirement_id!==rid || data.project_id!==pid || !Array.isArray(data.tasks) || !Array.isArray(data.acceptance_criteria)
         || !Array.isArray(data.missing_delivery_evidence_task_ids) || !Array.isArray(data.missing_artifact_version_task_ids)
         || !data.tasks.every(t=>t && typeof t.id==='string' && t.id.trim())) throw Error();
      report.value=data;
    } catch {
      if(!cancelled)reportError.value='未能核实此项目的需求验收报告。请检查访问权限或重试。';
    } finally {
      if (!cancelled) loading.value = false;
    }
  },
  { immediate: true, flush: 'sync' }
);

function toggleCriterion(idx: number) {
  if (!canDecide.value || submitting.value) return;
  const pos = checkedIndexes.value.indexOf(idx);
  if (pos >= 0) checkedIndexes.value.splice(pos, 1);
  else checkedIndexes.value.push(idx);
}

async function submitDecision(decision: 'APPROVE' | 'REJECT') {
  const rid = appState.activeRequirementId;
  if (!rid || !canDecide.value || submitting.value || (decision === 'APPROVE' && !allCriteriaVerified.value)) return;
  const submittedReport = report.value;
  submitting.value = true;
  try {
    await api(`/api/v1/requirements/${rid}/acceptance`, {
      method: 'POST',
      body: JSON.stringify({
        decision,
        comment: comment.value,
        verified_criteria: verifiedCriteria.value,
      }),
    });
    window.dispatchEvent(new CustomEvent('daep:qa-decided',{detail:{project:submittedReport?.project_id,requirement:rid}}));
    await refreshCurrentProject();
    if (report.value === submittedReport) appState.activeRequirementId = null;
    showToast(decision === 'APPROVE' ? '需求已验收通过' : '需求已标记为驳回', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '提交验收失败', 'error');
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <ModalShell
    :open="Boolean(appState.activeRequirementId)"
    :title="report?.title || '需求交付验收报告'"
    :subtitle="report ? `需求 ID: ${report.requirement_id}` : '正在生成验收报告…'"
    max-width-class="max-w-3xl"
    @close="appState.activeRequirementId = null"
  >
    <div v-if="loading && !report" class="py-10 text-center text-[13px] text-light-on-surface-variant">
      正在汇总子任务完成状态与交付物证据…
    </div>

    <p v-else-if="reportError" role="alert" class="text-sm py-4">{{reportError}} <button type="button" class="text-light-primary underline" @click="reportRetry++">重新读取报告</button></p>
    <div v-else-if="report" class="space-y-5">
      <div class="p-4 rounded-lg border border-light-outline-variant bg-light-surface-container-low/40 flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-2">
          <StatusTag
            :label="report.status"
            :tone="report.status === 'ACCEPTED' ? 'success' : report.status === 'REJECTED' ? 'error' : 'primary'"
          />
          <StatusTag
            :label="report.ready_for_acceptance ? '满足验收条件' : '仍有未完结子任务或缺少交付物'"
            :tone="report.ready_for_acceptance ? 'success' : 'warning'"
          />
        </div>
        <span class="text-[12px] font-mono tabular-nums text-light-on-surface-variant">
          关联任务 {{ report.tasks.length }} 个 · 缺口 {{ report.missing_delivery_evidence_task_ids.length }} 个
        </span>
      </div>

      <!-- Acceptance Criteria Checklist -->
      <section class="space-y-2">
        <h3 class="text-[14px] font-semibold text-light-on-surface">验收标准核对清单</h3>
        <div v-if="!report.acceptance_criteria.length" class="text-[12px] text-light-on-surface-variant">
          该需求未定义结构化验收标准条目。
        </div>
        <div v-else class="space-y-1.5">
          <label
            v-for="item in report.acceptance_criteria"
            :key="item.index"
            class="flex items-start gap-2.5 p-3 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px] cursor-pointer"
          >
            <input
              type="checkbox"
              :disabled="!canDecide || submitting"
              :checked="checkedIndexes.includes(item.index)"
              class="mt-0.5 accent-light-primary"
              @change="toggleCriterion(item.index)"
            />
            <span>{{ item.text }}</span>
          </label>
        </div>
      </section>

      <!-- Linked tasks and their delivery evidence -->
      <section class="space-y-2">
        <h3 class="text-[14px] font-semibold text-light-on-surface">关联任务与交付证据</h3>
        <div v-if="!report.tasks.length" class="text-[12px] text-light-on-surface-variant">暂无关联任务。</div>
        <ul v-else aria-label="关联任务与交付证据" class="linked-tasks min-w-0 space-y-2">
          <li v-for="t in report.tasks" :key="t.id"
            class="linked-task grid min-w-0 gap-3 rounded-lg border border-light-outline-variant p-3 text-[13px]">
            <div class="min-w-0">
              <button type="button" class="max-w-full text-left font-medium text-light-primary hover:underline [overflow-wrap:anywhere]"
                @click="appState.activeRequirementId = null; appState.activeTaskId = t.id">{{ t.title }}</button>
              <button type="button" class="mt-1 block text-xs text-light-primary underline"
                @click="openEvidence(t.id,report.requirement_id,$event)">查看交付依据</button>
            </div>
            <dl class="flex min-w-0 flex-wrap items-start gap-x-5 gap-y-2">
              <div>
                <dt class="mb-1 text-xs text-light-on-surface-variant">状态</dt>
                <dd><StatusTag :label="taskStatusMeta(t.status).label" :tone="taskStatusMeta(t.status).tone" /></dd>
              </div>
              <div>
                <dt class="mb-1 text-xs text-light-on-surface-variant">交付物数</dt>
                <dd class="font-mono tabular-nums">{{ t.artifact_count }}</dd>
              </div>
              <div class="min-w-0">
                <dt class="mb-1 text-xs text-light-on-surface-variant">最新审核</dt>
                <dd>
                  <StatusTag v-if="t.latest_artifact_review_status" v-bind="artifactReviewMeta(t.latest_artifact_review_status)"
                    :title="t.latest_artifact_review_status" class="max-w-full !whitespace-normal [overflow-wrap:anywhere]" />
                  <span v-else>—</span>
                </dd>
              </div>
            </dl>
          </li>
        </ul>
      </section>

      <!-- Decision Controls -->
      <section v-if="isReviewer" class="pt-4 border-t border-light-outline-variant space-y-3">
        <p v-if="isProjectClosed" class="text-[12px] text-warning">
          当前项目已收口（CLOSED），需求验收报告处于只读查看模式。
        </p>
        <template v-else-if="canDecide">
          <p v-if="!allCriteriaVerified" class="text-[12px] text-light-on-surface-variant">
            {{ report.acceptance_criteria.length ? '请逐条核对并勾选所有验收标准后再通过。' : '没有验收标准，无法通过验收。' }}
          </p>
          <textarea
            v-model="comment"
            :disabled="submitting"
            rows="2"
            placeholder="填写需求验收意见或驳回原因…"
            class="w-full px-3 py-2 rounded border border-light-outline-variant text-[13px]"
          />
          <div class="flex items-center justify-end gap-2">
            <button
              type="button"
              :disabled="submitting"
              class="h-9 px-4 rounded bg-light-error-container text-light-on-error-container border border-light-error/20 text-[13px] font-medium"
              @click="submitDecision('REJECT')"
            >
              驳回验收
            </button>
            <button
              type="button"
              :disabled="submitting || !allCriteriaVerified"
              class="h-9 px-4 rounded bg-success text-on-success text-[13px] font-medium"
              @click="submitDecision('APPROVE')"
            >
              {{ submitting ? '提交中…' : '验收通过 (ACCEPT)' }}
            </button>
          </div>
        </template>
      </section>
    </div>
  </ModalShell>
</template>

<style scoped>
.linked-tasks { container-type: inline-size; }
@container (min-width: 36rem) {
  .linked-task { grid-template-columns: minmax(0, 1fr) minmax(0, 17rem); }
}
</style>
