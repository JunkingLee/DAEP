<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { ApiError, taskStatusMeta } from '../../api';
import ModalShell from '../ModalShell.vue';
import StatusTag from '../StatusTag.vue';
import { api, appState, isProjectClosed, isReviewer, refreshCurrentProject, showToast } from '../../store/appStore';

interface AcceptanceCriterion {
  index: number;
  text: string;
}

interface VersionedAcceptance {
  baseline: {
    id: string;
    repository: string;
    commit_sha: string;
    path: string;
    blob_sha256: string;
    criteria: Array<{ id: string; text: string; evidence_kind: string }>;
  };
  candidate: {
    snapshot_sha256: string;
    task_id: string;
    run_id: string;
    workflow_version_id: string;
    artifact_version_id: string;
    artifact_uri: string;
    artifact_sha256: string;
    delivery_commit_sha: string;
    evidence: Array<{ criterion_id: string; kind: string; result: string; uri: string; sha256: string; environment: string }>;
  } | null;
  blockers: string[];
  receipt: { event_id: string; snapshot_sha256: string } | null;
  recent_decisions?: Array<{ event_id: string; snapshot_sha256: string; decision: string }>;
}

interface AcceptanceReport {
  versioned_acceptance?: VersionedAcceptance | null;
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

const loading = ref(false);
const submitting = ref(false);
const report = ref<AcceptanceReport | null>(null);
const checkedIndexes = ref<number[]>([]);
const comment = ref('');

const versioned = computed(() => report.value?.versioned_acceptance);
const candidate = computed(() => versioned.value?.candidate);
const historicalMode = computed(() => report.value?.status === "ACCEPTED" && !!versioned.value && !candidate.value);
const historicalApproval = computed(() => versioned.value?.recent_decisions?.find(row => row.decision === "APPROVE"));
const checkedIds = ref<string[]>([]);
const reload = ref(0);
const blockerLabels: Record<string, string> = {
  TASK_COUNT: '当前仅支持一个关联任务',
  TASK_NOT_DONE: '任务尚未交付',
  RUN_NOT_COMPLETED: '工作流尚未完成',
  ARTIFACT_NOT_APPROVED: '最新制品未获批准',
  ARTIFACT_COMMIT_MISSING: '制品缺少完整交付 Git 提交号',
  TECHNICAL_REVIEW_REQUIRED: '当前验收基线需要重新交付并完成技术审核',
  ARTIFACT_NOT_DELIVERED: '当前制品版本未出现在该运行的任务交付记录中',
  ARTIFACT_IDENTITY_MISSING: '制品版本信息不完整',
  EVIDENCE_MISSING: '缺少符合要求的验收证据',
  QUALITY_BLOCKED: '未通过质量检查',
  RISK_BLOCKED: '有未处置的风险',
};
function kindLabel(kind: string) {
  return kind === 'DEVICE' ? '真机' : kind === 'SIMULATION' ? '模拟' : kind;
}
const versionReady = computed(() => !!report.value?.ready_for_acceptance
  && !!candidate.value?.snapshot_sha256 && versioned.value?.blockers.length === 0);
const verifiedIds = computed(() => (versioned.value?.baseline.criteria ?? [])
  .map(item => item.id).filter(id => checkedIds.value.includes(id)));

watch([() => versioned.value?.baseline.id, () => candidate.value?.snapshot_sha256], () => {
  checkedIds.value = [];
}, { flush: 'sync' });

const canDecide = computed(() => {
  const current = report.value;
  return !!current && isReviewer.value && !isProjectClosed.value && current.status !== 'ACCEPTED'
    && current.requirement_id === appState.activeRequirementId && current.project_id === appState.selectedProjectId;
});
const verifiedCriteria = computed(() => [...new Set(checkedIndexes.value)].sort((a, b) => a - b));
const allCriteriaVerified = computed(() => {
  if (versioned.value) {
    const criteria = versioned.value.baseline.criteria;
    return criteria.length > 0 && new Set(verifiedIds.value).size === criteria.length;
  }
  const criteria = report.value?.acceptance_criteria ?? [];
  return criteria.length > 0
    && criteria.length === verifiedCriteria.value.length
    && criteria.every(({ index }) => verifiedCriteria.value.includes(index));
});

watch(
  [() => appState.activeRequirementId, reload],
  async ([rid], _previous, onCleanup) => {
    report.value = null;
    checkedIndexes.value = [];
    checkedIds.value = [];
    comment.value = '';
    loading.value = !!rid;
    if (!rid) return;

    let cancelled = false;
    onCleanup(() => { cancelled = true; });
    try {
      const data = await api<AcceptanceReport>(`/api/v1/requirements/${rid}/acceptance-report`);
      if (!cancelled) report.value = data;
    } catch (err) {
      if (!cancelled) showToast(err instanceof Error ? err.message : '加载验收报告失败', 'error');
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
  if (!rid || !canDecide.value || submitting.value) return;
  if (versioned.value && !candidate.value?.snapshot_sha256) return;
  if (decision === 'APPROVE' && (!allCriteriaVerified.value || (versioned.value && !versionReady.value))) return;
  const submittedReport = report.value;
  submitting.value = true;
  try {
    await api(`/api/v1/requirements/${rid}/acceptance`, {
      method: 'POST',
      body: JSON.stringify({
        decision,
        comment: comment.value,
        verified_criteria: verifiedCriteria.value,
        ...(versioned.value ? {
          snapshot_sha256: candidate.value?.snapshot_sha256,
          verified_criterion_ids: decision === 'APPROVE' ? verifiedIds.value : undefined,
        } : {}),
      }),
    });
    await refreshCurrentProject();
    if (report.value === submittedReport) appState.activeRequirementId = null;
    showToast(decision === 'APPROVE' ? '需求已验收通过' : '需求已标记为驳回', 'success');
  } catch (err) {
    if (report.value === submittedReport && versioned.value && err instanceof ApiError && err.status === 409) {
      reload.value++;
      showToast(`验收冲突，已请求最新报告，请重新核对：${err.message}`, 'error');
      return;
    }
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

    <div v-else-if="report" class="space-y-5">
      <div class="p-4 rounded-lg border border-light-outline-variant bg-light-surface-container-low/40 flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-2">
          <StatusTag
            :label="report.status"
            :tone="report.status === 'ACCEPTED' ? 'success' : report.status === 'REJECTED' ? 'error' : 'primary'"
          />
          <StatusTag
            v-if="versioned"
            :label="report.status === 'ACCEPTED' ? '已验收 · 只读' : versionReady ? '证据已登记，待人工核验' : '验收条件未满足'"
            :tone="versionReady ? 'success' : 'warning'"
          />
          <StatusTag
            v-else
            :label="report.ready_for_acceptance ? '满足验收条件' : '仍有未完结子任务或缺少交付物'"
            :tone="report.ready_for_acceptance ? 'success' : 'warning'"
          />
        </div>
        <span class="text-[12px] font-mono tabular-nums text-light-on-surface-variant">
          关联任务 {{ report.tasks.length }} 个 · 缺口 {{ report.missing_delivery_evidence_task_ids.length }} 个
        </span>
      </div>

      <section v-if="versioned" class="space-y-3 text-[13px] break-all">
        <div data-testid="acceptance-baseline" class="space-y-1">
          <h3 class="text-[14px] font-semibold">验收基线 · {{ versioned.baseline.id }}</h3>
          <p>{{ versioned.baseline.repository }} · {{ versioned.baseline.path }}</p>
          <p class="font-mono text-[12px]">规格提交 {{ versioned.baseline.commit_sha }}</p>
          <p class="font-mono text-[12px]">规格摘要 {{ versioned.baseline.blob_sha256 }}</p>
        </div>
        <div v-if="candidate" class="space-y-1 p-3 rounded bg-light-surface-container-low">
          <h3 class="font-semibold">交付快照</h3>
          <p>任务 {{ candidate.task_id }} · Run {{ candidate.run_id }} · 流程版本 {{ candidate.workflow_version_id }}</p>
          <p>制品版本 {{ candidate.artifact_version_id }} · {{ candidate.artifact_uri }}</p>
          <p class="font-mono text-[12px]">交付提交 {{ candidate.delivery_commit_sha }}</p>
          <p class="font-mono text-[12px]">制品摘要 {{ candidate.artifact_sha256 }}</p>
          <p class="font-mono text-[12px]">快照摘要 <span data-testid="acceptance-snapshot">{{ candidate.snapshot_sha256 }}</span></p>
        </div>
        <div v-else-if="historicalMode" data-testid="acceptance-historical-receipt" role="status" class="space-y-1">
          <p>已验收的历史记录，仅供查阅，不需要重新签收。</p>
          <p v-if="historicalApproval">原签收记录 {{ historicalApproval.event_id }} · 原签收快照 {{ historicalApproval.snapshot_sha256 }}</p>
        </div>
        <p v-else role="status" class="text-warning">尚无可核对的交付快照，暂不能提交验收决定。</p>
        <ul v-if="!historicalMode && versioned.blockers.length" data-testid="acceptance-blockers" role="status" class="text-warning">
          <li v-for="code in versioned.blockers" :key="code">{{ blockerLabels[code] || '验收受阻' }}（{{ code }}）</li>
        </ul>
        <p v-if="versioned.receipt" class="text-[12px] text-light-on-surface-variant">
          签收记录 {{ versioned.receipt.event_id }} · 签收快照 {{ versioned.receipt.snapshot_sha256 }}
          <strong v-if="versioned.receipt.snapshot_sha256 !== candidate?.snapshot_sha256">（历史记录，不适用于当前快照）</strong>
        </p>
      </section>

      <!-- Acceptance Criteria Checklist -->
      <section class="space-y-2">
        <h3 class="text-[14px] font-semibold text-light-on-surface">验收标准核对清单</h3>
        <div v-if="versioned" class="space-y-2">
          <p class="text-[12px] text-light-on-surface-variant">
            平台只记录证据及其摘要，不自动验证归档可达或内容真实性。通过前请打开可信归档，核对 SHA-256 与目标制品；打不开或不匹配时不要签收。
          </p>
          <div
            v-for="item in versioned.baseline.criteria"
            :key="item.id"
            class="p-3 rounded border border-light-outline-variant text-[13px] break-all"
          >
            <label class="flex gap-2.5 items-start">
              <input
                v-model="checkedIds"
                :value="item.id"
                :data-criterion-id="item.id"
                :disabled="!canDecide || submitting || !versionReady"
                type="checkbox"
                class="mt-0.5 accent-light-primary"
              />
              <span>{{ item.id }} · {{ item.text }}（要求：{{ kindLabel(item.evidence_kind) }}）</span>
            </label>
            <div class="ml-6 mt-2 space-y-1 text-[12px] text-light-on-surface-variant">
              <p v-if="!historicalMode && !candidate?.evidence.some(e => e.criterion_id === item.id)">未登记本条证据</p>
              <div v-for="e in candidate?.evidence.filter(row => row.criterion_id === item.id)" :key="e.sha256">
                <p>{{ kindLabel(e.kind) }} · {{ e.result }} · {{ e.environment }} · {{ e.uri }}</p>
                <p class="font-mono">证据摘要 {{ e.sha256 }}</p>
              </div>
            </div>
          </div>
        </div>
        <div v-else-if="!report.acceptance_criteria.length" class="text-[12px] text-light-on-surface-variant">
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

      <!-- Linked Tasks Table -->
      <section class="space-y-2">
        <h3 class="text-[14px] font-semibold text-light-on-surface">关联任务与交付证据</h3>
        <div v-if="!report.tasks.length" class="text-[12px] text-light-on-surface-variant">暂无关联任务。</div>
        <div v-else class="border border-light-outline-variant rounded-lg overflow-hidden">
          <table class="w-full text-left border-collapse text-[13px]">
            <thead>
              <tr class="border-b border-light-outline-variant bg-light-surface-container-low text-[12px] text-light-on-surface-variant">
                <th class="py-2 px-3 font-medium">任务</th>
                <th class="py-2 px-3 font-medium">状态</th>
                <th class="py-2 px-3 font-medium">交付物数</th>
                <th class="py-2 px-3 font-medium">最新审核</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-light-outline-variant">
              <tr v-for="t in report.tasks" :key="t.id">
                <td class="py-2 px-3">
                  <button
                    type="button"
                    class="font-medium text-light-primary hover:underline text-left"
                    @click="appState.activeRequirementId = null; appState.activeTaskId = t.id"
                  >
                    {{ t.title }}
                  </button>
                </td>
                <td class="py-2 px-3">
                  <StatusTag :label="taskStatusMeta(t.status).label" :tone="taskStatusMeta(t.status).tone" />
                </td>
                <td class="py-2 px-3 font-mono tabular-nums">{{ t.artifact_count }}</td>
                <td class="py-2 px-3 font-mono text-[12px]">{{ t.latest_artifact_review_status || '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- Decision Controls -->
      <section v-if="isReviewer" class="pt-4 border-t border-light-outline-variant space-y-3">
        <p v-if="isProjectClosed" class="text-[12px] text-warning">
          当前项目已收口（CLOSED），需求验收报告处于只读查看模式。
        </p>
        <template v-else-if="canDecide">
          <p v-if="versioned && !versionReady" class="text-[12px] text-warning">请先补齐验收条件，再重新打开报告核对交付快照。</p>
          <p v-else-if="!allCriteriaVerified" class="text-[12px] text-light-on-surface-variant">
            {{ (versioned?.baseline.criteria ?? report.acceptance_criteria).length ? '请逐条核对并勾选所有验收标准后再通过。' : '没有验收标准，无法通过验收。' }}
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
              :disabled="submitting || (!!versioned && !candidate?.snapshot_sha256)"
              class="h-9 px-4 rounded bg-light-error-container text-light-on-error-container border border-light-error/20 text-[13px] font-medium"
              @click="submitDecision('REJECT')"
            >
              驳回验收
            </button>
            <button
              type="button"
              :disabled="submitting || !allCriteriaVerified || (!!versioned && !versionReady)"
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
