<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { formatTime, taskStatusMeta } from '../api';
import StatusTag from '../components/StatusTag.vue';
import {
  api,
  appState,
  currentProject,
  isManager,
  isProjectClosed,
  isReviewer,
  refreshCurrentProject,
  showToast,
} from '../store/appStore';

const reassignPkgId = ref<string | null>(null);
const reassignMemberId = ref('');
const reassignAgentName = ref('');

const filteredWorkHealthItems = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  if (!q) return appState.workHealthItems;
  return appState.workHealthItems.filter(
    (wp) =>
      wp.title.toLowerCase().includes(q) ||
      wp.work_package_id.toLowerCase().includes(q) ||
      wp.correlation_id.toLowerCase().includes(q) ||
      (wp.agent_name || '').toLowerCase().includes(q)
  );
});

const availableReassignAgents = computed(() => {
  if (!reassignMemberId.value) return appState.projectAgents;
  const owned = appState.projectAgents.filter((ag) => ag.member_id === reassignMemberId.value);
  return owned.length ? owned : appState.projectAgents;
});

watch(reassignMemberId, (mid) => {
  if (!reassignPkgId.value || !mid) return;
  const owned = appState.projectAgents.filter((ag) => ag.member_id === mid);
  if (owned.length === 1) {
    reassignAgentName.value = owned[0].agent_name;
  } else if (owned.length > 0 && !owned.some((ag) => ag.agent_name === reassignAgentName.value)) {
    reassignAgentName.value = '';
  }
});

function riskMeta(state: string) {
  if (state === 'ON_TRACK' || state === 'DONE') return { label: state === 'DONE' ? '已完成' : '正常推进', tone: 'success' as const, icon: 'check_circle' };
  if (state === 'IN_REVIEW') return { label: '待评审', tone: 'warning' as const, icon: 'rate_review' };
  return { label: state, tone: 'error' as const, icon: 'warning' };
}

async function scanHealth() {
  if (!currentProject.value || isProjectClosed.value) return;
  try {
    await api(`/api/v1/projects/${currentProject.value.id}/work-packages/scan-health`, { method: 'POST' });
    await refreshCurrentProject();
    showToast('Work Package 健康扫描完成', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '扫描失败', 'error');
  }
}

async function reviewPackage(wpId: string, decision: 'APPROVE' | 'REJECT') {
  if (isProjectClosed.value) return;
  try {
    await api(`/api/v1/work-packages/${wpId}/review`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
    });
    await refreshCurrentProject();
    showToast(decision === 'APPROVE' ? '工作包已审核通过' : '工作包已退回修改', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '审核失败', 'error');
  }
}

async function submitReassign(wpId: string) {
  if (isProjectClosed.value) return;
  try {
    await api(`/api/v1/work-packages/${wpId}/reassign`, {
      method: 'POST',
      body: JSON.stringify({
        assignee_member_id: reassignMemberId.value || undefined,
        agent_name: reassignAgentName.value,
      }),
    });
    reassignPkgId.value = null;
    await refreshCurrentProject();
    showToast('工作包已重新指派', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '指派失败', 'error');
  }
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <header class="flex flex-col md:flex-row md:items-end justify-between gap-4">
      <div class="flex flex-col gap-1">
        <h1 class="text-[24px] leading-[32px] font-semibold text-light-on-surface">Work Package 生命周期与证据</h1>
        <p class="text-[14px] text-light-on-surface-variant">监控工作包 SLA、依赖阻塞、Agent 执行进度与版本验收</p>
      </div>
      <div v-if="!isProjectClosed" class="flex flex-wrap items-center gap-2.5 shrink-0">
        <button
          type="button"
          class="px-3.5 py-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap"
          @click="scanHealth"
        >
          扫描健康度
        </button>
        <button
          v-if="isManager && appState.tasks.length"
          type="button"
          class="px-4 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
          @click="
            appState.modals.createWorkPackageParentId = appState.tasks[0].id;
            appState.modals.createWorkPackage = true;
          "
        >
          <span class="material-symbols-outlined text-[18px]" aria-hidden="true">add</span>
          <span>新建 Work Package</span>
        </button>
      </div>
    </header>

    <div
      v-if="isProjectClosed"
      class="p-3.5 rounded-lg border border-warning/30 bg-warning-container text-on-warning-container text-[13px] flex items-center gap-2"
    >
      <span class="material-symbols-outlined text-[18px]" aria-hidden="true">lock</span>
      <span>当前项目已收口（CLOSED），Work Package 处于只读查看模式，不能新建、改派或审核。</span>
    </div>

    <div
      v-if="!filteredWorkHealthItems.length"
      class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-12 text-center flex flex-col items-center gap-3"
    >
      <span class="material-symbols-outlined text-[32px] text-light-outline" aria-hidden="true">inventory_2</span>
      <p class="text-[15px] font-medium text-light-on-surface">
        {{ appState.searchQuery.trim() ? '无匹配的 Work Package' : '暂无活跃 Work Package' }}
      </p>
      <p class="text-[13px] text-light-on-surface-variant">
        {{
          appState.searchQuery.trim()
            ? '请尝试调整顶部全局搜索关键词。'
            : '在父任务下拆分 Work Package 并分配给成员与本地 Agent 后，可在此跟踪 SLA 与交付物。'
        }}
      </p>
    </div>

    <div v-else class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-5">
      <article
        v-for="wp in filteredWorkHealthItems"
        :key="wp.work_package_id"
        class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col justify-between gap-4"
      >
        <div class="flex flex-col gap-3">
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0">
              <h2 class="text-[15px] font-semibold text-light-on-surface truncate">{{ wp.title }}</h2>
              <p class="font-mono text-[11px] text-light-on-surface-variant truncate">
                {{ wp.work_package_id }} · {{ wp.correlation_id }}
              </p>
            </div>
            <StatusTag :label="riskMeta(wp.risk_state).label" :tone="riskMeta(wp.risk_state).tone" :icon="riskMeta(wp.risk_state).icon" />
          </div>

          <div class="text-[12px] text-light-on-surface-variant flex flex-wrap items-center gap-2">
            <span>Agent：{{ wp.agent_name || '未绑定' }}</span>
            <span aria-hidden="true">·</span>
            <span>子任务状态：{{ taskStatusMeta(wp.task_status).label }}</span>
          </div>

          <div class="flex flex-col gap-1.5">
            <div class="flex justify-between text-[12px]">
              <span class="text-light-on-surface-variant">进度</span>
              <span class="font-mono tabular-nums text-light-on-surface">{{ wp.progress }}%</span>
            </div>
            <div class="h-2 rounded-full bg-light-surface-container-low overflow-hidden">
              <div class="h-full bg-light-primary rounded-full" :style="{ width: `${wp.progress}%` }" />
            </div>
          </div>

          <div v-if="wp.blocking_dependencies.length" class="p-2.5 rounded bg-light-error-container text-light-on-error-container text-[12px]">
            前置阻塞：{{ wp.blocking_dependencies.map((b) => b.title).join('、') }}
          </div>
        </div>

        <div class="pt-3 border-t border-light-outline-variant flex flex-col gap-2.5">
          <div class="flex items-center justify-between text-[11px] text-light-on-surface-variant font-mono">
            <span>SLA: {{ wp.sla_due_at ? formatTime(wp.sla_due_at) : '未设置' }}</span>
            <span>{{ formatTime(wp.last_activity_at) }}</span>
          </div>

          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] font-medium text-light-on-surface hover:bg-light-surface-container-low"
              @click="appState.activeTaskId = wp.child_task_id"
            >
              查看交付详情
            </button>
            <button
              v-if="!isProjectClosed && isReviewer && wp.task_status === 'REVIEW'"
              type="button"
              class="px-3 py-1.5 rounded bg-light-primary text-light-on-primary text-[12px] font-medium"
              @click="reviewPackage(wp.work_package_id, 'APPROVE')"
            >
              审核通过
            </button>
            <button
              v-if="!isProjectClosed && isReviewer && wp.task_status === 'REVIEW'"
              type="button"
              class="px-3 py-1.5 rounded border border-light-error text-light-error text-[12px] font-medium"
              @click="reviewPackage(wp.work_package_id, 'REJECT')"
            >
              退回
            </button>
            <button
              v-if="!isProjectClosed && isManager"
              type="button"
              class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] text-light-on-surface-variant hover:text-light-on-surface"
              @click="
                reassignPkgId = wp.work_package_id;
                reassignMemberId = wp.assignee_member_id;
                reassignAgentName = wp.agent_name;
              "
            >
              改派
            </button>
          </div>

          <div v-if="!isProjectClosed && reassignPkgId === wp.work_package_id" class="p-3 rounded bg-light-surface-container-low border border-light-outline-variant flex flex-col gap-2">
            <select v-model="reassignMemberId" class="rounded border border-light-outline-variant px-2.5 py-1.5 text-[12px] bg-light-surface-container-lowest">
              <option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{ m.name }}</option>
            </select>
            <select v-model="reassignAgentName" class="rounded border border-light-outline-variant px-2.5 py-1.5 text-[12px] bg-light-surface-container-lowest">
              <option value="">不指定 Agent</option>
              <option v-for="ag in availableReassignAgents" :key="ag.id" :value="ag.agent_name">
                {{ ag.agent_name }} ({{ ag.member_name }})
              </option>
            </select>
            <div class="flex justify-end gap-2">
              <button type="button" class="text-[12px] text-light-on-surface-variant" @click="reassignPkgId = null">取消</button>
              <button type="button" class="px-2.5 py-1 rounded bg-light-primary text-light-on-primary text-[12px]" @click="submitReassign(wp.work_package_id)">保存改派</button>
            </div>
          </div>
        </div>
      </article>
    </div>
  </div>
</template>
