<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { formatTime, taskStatusMeta } from '../api';
import StartupStatus from '../components/StartupStatus.vue';
import StatusTag from '../components/StatusTag.vue';
import {
  api,
  appState,
  isManager,
  isProjectClosed,
  isReviewer,
  loadCollaborationData,
  loadCoordination,
  loadInbox,
  loadNotificationHistory,
  loadNotificationPreferences,
  refreshCurrentProject,
  selectProject,
  showToast,
} from '../store/appStore';

type TabKey = 'exceptions' | 'inbox' | 'delivery' | 'preferences';
const activeTab = ref<TabKey>('inbox');
const scanning = ref(false);
const savingPrefs = ref(false);
const busyId = ref('');

async function openMessageTask(id: string) {
  try {
    if (!appState.tasks.some(task => task.id === id)) {
      const seq = appState.projectSelectionSeq;
      const { project_id } = await api<{project_id:string}>('/api/v1/tasks/'+id+'/workspace');
      if (seq !== appState.projectSelectionSeq || appState.activePage !== 'exceptions') return;
      if (project_id !== appState.selectedProjectId) await selectProject(project_id);
      if (appState.selectedProjectId !== project_id || appState.activePage !== 'exceptions') return;
    }
    appState.activeTaskId = id;
  } catch (err) {
    showToast(err instanceof Error ? err.message : '无法打开关联任务','error');
  }
}

const prefForm = reactive({
  collaboration_grant_events: true,
  collaboration_expiry_reminders: true,
  reminder_days: [7, 3, 1] as number[],
});

watch(
  () => appState.notificationPrefs,
  (prefs) => {
    if (!prefs) return;
    prefForm.collaboration_grant_events = Boolean(prefs.collaboration_grant_events);
    prefForm.collaboration_expiry_reminders = Boolean(prefs.collaboration_expiry_reminders);
    prefForm.reminder_days = Array.isArray(prefs.reminder_days) ? [...prefs.reminder_days] : [7, 3, 1];
  },
  { immediate: true, deep: true }
);

const qText = computed(() => appState.searchQuery.trim().toLowerCase());

const filteredExceptions = computed(() => {
  const list = appState.coordinationData.exception_packages;
  if (!qText.value) return list;
  return list.filter(
    (pkg) =>
      String(pkg.title || '').toLowerCase().includes(qText.value) ||
      String(pkg.agent_name || '').toLowerCase().includes(qText.value) ||
      String(pkg.assignee_name || '').toLowerCase().includes(qText.value)
  );
});

const myOwnedAgentIds = computed(() => {
  const memberId = appState.me?.id;
  if (!memberId) return new Set<string>();
  return new Set(appState.myAgents
    .filter((agent) => agent.owner_member_id === memberId)
    .map((agent) => String(agent.id)));
});

function reviewAgentIds(task: Record<string, unknown>): string[] {
  const raw = task.agent_ids;
  if (Array.isArray(raw)) return raw.map(String);
  if (typeof raw === 'string') {
    try {
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed.map(String) : [];
    } catch {
      return [];
    }
  }
  return [];
}

const canQuickReviewTask = (task: Record<string, unknown>) =>
  isReviewer.value || reviewAgentIds(task).some((id) => myOwnedAgentIds.value.has(id));

const filteredReviews = computed(() => {
  const list = appState.coordinationData.pending_reviews;
  if (!qText.value) return list;
  return list.filter(
    (t) =>
      String(t.title || '').toLowerCase().includes(qText.value) ||
      String(t.task_id || '').toLowerCase().includes(qText.value)
  );
});

const filteredUnclaimed = computed(() => {
  const list = appState.coordinationData.unclaimed_tasks;
  if (!qText.value) return list;
  return list.filter(
    (t) =>
      String(t.title || '').toLowerCase().includes(qText.value) ||
      String(t.task_id || '').toLowerCase().includes(qText.value)
  );
});

const filteredPendingDelegations = computed(() => {
  const list = appState.coordinationData.pending_delegations;
  if (!qText.value) return list;
  return list.filter(
    (d) =>
      String(d.task_title || d.task_id || '').toLowerCase().includes(qText.value) ||
      String(d.to_name || d.to_member_id || '').toLowerCase().includes(qText.value) ||
      (d.agent_name || '').toLowerCase().includes(qText.value)
  );
});

const filteredNotifications = computed(() => {
  if (!qText.value) return appState.notifications;
  return appState.notifications.filter(
    (m) =>
      String(m.title || '').toLowerCase().includes(qText.value) ||
      String(m.content || '').toLowerCase().includes(qText.value) ||
      String(m.message_type || '').toLowerCase().includes(qText.value)
  );
});

const filteredDelivery = computed(() => {
  if (!qText.value) return appState.notificationDelivery;
  return appState.notificationDelivery.filter(
    (row) =>
      String(row.title || '').toLowerCase().includes(qText.value) ||
      (row.delivery_status || row.delivery?.status || '').toLowerCase().includes(qText.value)
  );
});

const filteredNotificationAudit = computed(() => {
  if (!qText.value) return appState.notificationAudit;
  return appState.notificationAudit.filter(
    (ev) =>
      String(ev.event_type || '').toLowerCase().includes(qText.value) ||
      formatPayload(ev.payload).toLowerCase().includes(qText.value)
  );
});

const slaPolicy = computed(() => {
  const md = appState.governanceSummary?.message_delivery as Record<string, unknown> | undefined;
  const sla = md?.sla_policy as Record<string, unknown> | undefined;
  return {
    pending_dispatch_seconds: Number(sla?.pending_dispatch_seconds ?? 120),
    unacked_seconds: Number(sla?.unacked_seconds ?? 300),
  };
});

async function scanStalled() {
  if (!appState.selectedProjectId || isProjectClosed.value) return;
  scanning.value = true;
  try {
    const res = await api<{ stalled_count: number }>(
      `/api/v1/projects/${appState.selectedProjectId}/work-packages/scan-stalled`,
      { method: 'POST', body: '{}' }
    );
    await loadCoordination();
    showToast(`停滞扫描完成，发现 ${res.stalled_count} 个异常项`, 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '扫描失败', 'error');
  } finally {
    scanning.value = false;
  }
}

async function quickReviewTask(taskId: string, decision: 'APPROVE' | 'REJECT') {
  if (isProjectClosed.value) return;
  busyId.value = taskId;
  try {
    await api(`/api/v1/tasks/${taskId}/review`, {
      method: 'POST',
      body: JSON.stringify({
        decision,
        comment: decision === 'APPROVE' ? '异常协调中心快速审核通过' : '退回继续完善',
      }),
    });
    await refreshCurrentProject();
    showToast(decision === 'APPROVE' ? '已审核通过' : '已退回处理', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '审核操作失败', 'error');
  } finally {
    busyId.value = '';
  }
}

async function respondDelegation(did: string, decision: 'ACCEPTED' | 'REJECTED') {
  if (isProjectClosed.value) return;
  busyId.value = did;
  try {
    await api(`/api/v1/delegations/${did}/respond`, {
      method: 'POST',
      body: JSON.stringify({ decision, comment: decision === 'ACCEPTED' ? '接受协作委派' : '暂无法承接' }),
    });
    await Promise.all([loadCoordination(), loadCollaborationData()]);
    showToast(decision === 'ACCEPTED' ? '已接受委派' : '已拒绝委派', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '操作失败', 'error');
  } finally {
    busyId.value = '';
  }
}

async function ackMessage(mid: string, status: 'ACKNOWLEDGED' | 'REJECTED') {
  busyId.value = mid;
  try {
    await api(`/api/v1/messages/${mid}/ack`, {
      method: 'POST',
      body: JSON.stringify({ status }),
    });
    await loadInbox();
    void loadNotificationHistory().catch(() => {});
    showToast(status === 'ACKNOWLEDGED' ? '已确认收到消息' : '已拒绝该消息', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '处理失败', 'error');
  } finally {
    busyId.value = '';
  }
}

function toggleReminderDay(day: number) {
  const idx = prefForm.reminder_days.indexOf(day);
  if (idx >= 0) {
    prefForm.reminder_days.splice(idx, 1);
  } else {
    prefForm.reminder_days.push(day);
    prefForm.reminder_days.sort((a, b) => b - a);
  }
}

async function savePreferences() {
  savingPrefs.value = true;
  try {
    await api('/api/v1/me/notification-preferences', {
      method: 'PUT',
      body: JSON.stringify({
        collaboration_grant_events: prefForm.collaboration_grant_events,
        collaboration_expiry_reminders: prefForm.collaboration_expiry_reminders,
        reminder_days: prefForm.reminder_days,
      }),
    });
    await loadNotificationPreferences();
    showToast('通知偏好设置已保存', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存偏好失败', 'error');
  } finally {
    savingPrefs.value = false;
  }
}

function priorityTone(p: string) {
  if (p === 'URGENT' || p === 'HIGH') return 'error' as const;
  if (p === 'LOW') return 'neutral' as const;
  return 'primary' as const;
}

function riskTone(state: string) {
  if (state === 'OVERDUE' || state === 'STALLED' || state === 'BLOCKED_DEPENDENCY') return 'error' as const;
  if (state === 'IN_REVIEW') return 'warning' as const;
  return 'neutral' as const;
}

function formatPayload(payload: unknown): string {
  if (!payload || typeof payload !== 'object') return '—';
  return Object.entries(payload as Record<string, unknown>)
    .map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : String(v)}`)
    .join(' · ') || '—';
}
</script>

<template>
  <div class="space-y-6">
    <!-- Top Header + Actions -->
    <div class="flex items-center justify-between gap-4">
      <div>
        <h1 class="text-[20px] leading-[28px] font-semibold tracking-tight text-light-on-surface">
          收件箱
        </h1>

      </div>
      <div class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          class="inline-flex items-center gap-1.5 h-9 px-3.5 rounded bg-light-primary text-light-on-primary text-[13px] font-medium hover:bg-light-primary-container transition-colors"
          @click="appState.modals.sendMessage = true"
        >
          <span class="material-symbols-outlined text-[16px]" aria-hidden="true">send</span>
          <span>写消息</span>
        </button>
      </div>
    </div>

    <!-- Tab Bar -->
    <div class="mail-tabs">
      <button
        type="button"
        class="inline-flex items-center gap-1.5 px-4 py-2.5 text-[13px] font-medium border-b-2 transition-colors"
        :class="
          activeTab === 'inbox'
            ? 'border-light-primary text-light-primary'
            : 'border-transparent text-light-on-surface-variant hover:text-light-on-surface'
        "
        @click="activeTab = 'inbox'"
      >
        <span class="material-symbols-outlined text-[16px]" aria-hidden="true">inbox</span>
        <span>消息</span>
        <span
          v-if="appState.unreadCount > 0"
          class="px-1.5 py-0.5 rounded-sm bg-light-error-container text-light-on-error-container text-[11px] font-mono tabular-nums"
        >
          {{ appState.unreadCount }}
        </span>
      </button>
      <button
        type="button"
        class="inline-flex items-center gap-1.5 px-4 py-2.5 text-[13px] font-medium border-b-2 transition-colors"
        :class="
          activeTab === 'exceptions'
            ? 'border-light-primary text-light-primary'
            : 'border-transparent text-light-on-surface-variant hover:text-light-on-surface'
        "
        @click="activeTab = 'exceptions'"
      >
        <span class="material-symbols-outlined text-[16px]" aria-hidden="true">warning</span>
        <span>异常</span>
      </button>
      <button
        type="button"
        class="inline-flex items-center gap-1.5 px-4 py-2.5 text-[13px] font-medium border-b-2 transition-colors"
        :class="
          activeTab === 'delivery'
            ? 'border-light-primary text-light-primary'
            : 'border-transparent text-light-on-surface-variant hover:text-light-on-surface'
        "
        @click="activeTab = 'delivery'"
      >
        <span class="material-symbols-outlined text-[16px]" aria-hidden="true">outbox</span>
        <span>投递</span>
      </button>
      <button
        type="button"
        class="inline-flex items-center gap-1.5 px-4 py-2.5 text-[13px] font-medium border-b-2 transition-colors"
        :class="
          activeTab === 'preferences'
            ? 'border-light-primary text-light-primary'
            : 'border-transparent text-light-on-surface-variant hover:text-light-on-surface'
        "
        @click="activeTab = 'preferences'"
      >
        <span class="material-symbols-outlined text-[16px]" aria-hidden="true">tune</span>
        <span>偏好</span>
      </button>
    </div>

    <!-- Tab 1: Exceptions & Coordination -->
    <div v-if="activeTab === 'exceptions'" class="space-y-6">
      <StartupStatus v-if="appState.selectedProjectId" section="coordination" label="异常协调数据" />
      <template v-if="!appState.selectedProjectId || appState.startup.coordination === 'ready'">
      <div
        v-if="isProjectClosed"
        class="p-3.5 rounded-lg border border-warning/30 bg-warning-container text-on-warning-container text-[13px] flex items-center gap-2"
      >
        <span class="material-symbols-outlined text-[18px]" aria-hidden="true">lock</span>
        <span>当前项目已收口（CLOSED），项目级停滞扫描、审核放行与委派响应操作已冻结；个人消息收件箱仍可正常确认。</span>
      </div>

      <!-- KPI Row -->
      <div class="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-4">
          <p class="text-[12px] text-light-on-surface-variant">异常 Work Package</p>
          <p class="text-[24px] font-semibold text-light-on-surface font-mono tabular-nums mt-1">
            {{ filteredExceptions.length }}
          </p>
        </div>
        <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-4">
          <p class="text-[12px] text-light-on-surface-variant">未认领任务</p>
          <p class="text-[24px] font-semibold text-light-on-surface font-mono tabular-nums mt-1">
            {{ filteredUnclaimed.length }}
          </p>
        </div>
        <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-4">
          <p class="text-[12px] text-light-on-surface-variant">待审核任务</p>
          <p class="text-[24px] font-semibold text-light-on-surface font-mono tabular-nums mt-1">
            {{ filteredReviews.length }}
          </p>
        </div>
        <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-4">
          <p class="text-[12px] text-light-on-surface-variant">待响应跨成员委派</p>
          <p class="text-[24px] font-semibold text-light-on-surface font-mono tabular-nums mt-1">
            {{ filteredPendingDelegations.length }}
          </p>
        </div>
      </div>

      <div class="flex items-center justify-between gap-4">
        <p class="text-[12px] text-light-on-surface-variant">
          <template v-if="!isManager && !isReviewer">
            提示：当前为普通成员视角，可查看异常与处理指派给你的委派；扫描与强审核操作需项目管理员或审核员权限。
          </template>
          <template v-else>
            可主动执行停滞扫描，或直接点击任务进入详情重新分配执行人与 Agent。
          </template>
        </p>
        <button
          v-if="isManager && !isProjectClosed"
          type="button"
          :disabled="scanning || !appState.selectedProjectId"
          class="inline-flex items-center gap-1.5 h-9 px-3.5 rounded bg-light-surface-container-lowest border border-light-outline-variant text-[13px] font-medium text-light-on-surface hover:bg-light-surface-container-low disabled:opacity-50"
          @click="scanStalled"
        >
          <span class="material-symbols-outlined text-[16px]" aria-hidden="true">radar</span>
          <span>{{ scanning ? '扫描中…' : '扫描停滞任务 (Scan Stalled)' }}</span>
        </button>
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <!-- Exception Work Packages -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
          <header class="px-5 py-3.5 border-b border-light-outline-variant flex items-center justify-between">
            <h2 class="text-[15px] font-semibold text-light-on-surface">异常 Work Package</h2>
            <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">
              {{ filteredExceptions.length }} 项
            </span>
          </header>
          <div v-if="!filteredExceptions.length" class="p-6 text-[13px] text-light-on-surface-variant">
            {{ qText ? '无匹配的异常 Work Package。' : '当前项目暂无停滞、逾期或阻塞中的异常 Work Package。' }}
          </div>
          <ul v-else class="divide-y divide-light-outline-variant">
            <li
              v-for="pkg in filteredExceptions"
              :key="String(pkg.work_package_id)"
              class="p-4 flex items-start justify-between gap-3 hover:bg-light-surface-container-low/50"
            >
              <div class="min-w-0">
                <div class="flex items-center gap-2">
                  <button
                    type="button"
                    class="text-[14px] font-medium text-light-primary hover:underline text-left truncate"
                    @click="appState.activeTaskId = String(pkg.child_task_id)"
                  >
                    {{ pkg.title }}
                  </button>
                  <StatusTag :label="String(pkg.risk_state)" :tone="riskTone(String(pkg.risk_state))" />
                </div>
                <p class="text-[12px] text-light-on-surface-variant mt-1">
                  负责人: {{ pkg.assignee_name || '—' }} · Agent: {{ pkg.agent_name || '未指定' }} · 进度: {{ pkg.progress }}%
                </p>
                <p v-if="pkg.stall_reason" class="text-[12px] text-light-error mt-1">
                  {{ pkg.stall_reason }}
                </p>
              </div>
              <button
                type="button"
                class="shrink-0 h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low"
                @click="appState.activeTaskId = String(pkg.parent_task_id || pkg.child_task_id)"
              >
                {{ isProjectClosed ? '查看详情' : '协调处置' }}
              </button>
            </li>
          </ul>
        </section>

        <!-- Pending Reviews -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
          <header class="px-5 py-3.5 border-b border-light-outline-variant flex items-center justify-between">
            <h2 class="text-[15px] font-semibold text-light-on-surface">待审核任务 (REVIEW)</h2>
            <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">
              {{ filteredReviews.length }} 项
            </span>
          </header>
          <div v-if="!filteredReviews.length" class="p-6 text-[13px] text-light-on-surface-variant">
            {{ qText ? '无匹配的待审核任务。' : '当前没有等待审核放行的任务。' }}
          </div>
          <ul v-else class="divide-y divide-light-outline-variant">
            <li
              v-for="t in filteredReviews"
              :key="String(t.task_id)"
              class="p-4 flex items-center justify-between gap-3"
            >
              <div class="min-w-0">
                <button
                  type="button"
                  class="text-[14px] font-medium text-light-primary hover:underline truncate block text-left"
                  @click="appState.activeTaskId = String(t.task_id)"
                >
                  {{ t.title }}
                </button>
                <p class="text-[12px] text-light-on-surface-variant font-mono tabular-nums mt-0.5">
                  更新于 {{ formatTime(String(t.updated_at || '')) }}
                </p>
              </div>
              <div v-if="canQuickReviewTask(t) && !isProjectClosed" class="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  :disabled="busyId === String(t.task_id)"
                  class="h-8 px-2.5 rounded bg-success text-on-success text-[12px] font-medium hover:opacity-90 disabled:opacity-50"
                  @click="quickReviewTask(String(t.task_id), 'APPROVE')"
                >
                  通过
                </button>
                <button
                  type="button"
                  :disabled="busyId === String(t.task_id)"
                  class="h-8 px-2.5 rounded bg-light-error-container text-light-on-error-container border border-light-error/20 text-[12px] font-medium hover:opacity-90 disabled:opacity-50"
                  @click="quickReviewTask(String(t.task_id), 'REJECT')"
                >
                  退回
                </button>
              </div>
            </li>
          </ul>
        </section>

        <!-- Unclaimed Tasks -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
          <header class="px-5 py-3.5 border-b border-light-outline-variant flex items-center justify-between">
            <h2 class="text-[15px] font-semibold text-light-on-surface">未认领任务 (Unclaimed)</h2>
            <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">
              {{ filteredUnclaimed.length }} 项
            </span>
          </header>
          <div v-if="!filteredUnclaimed.length" class="p-6 text-[13px] text-light-on-surface-variant">
            {{ qText ? '无匹配的未认领任务。' : '所有活跃任务均已明确负责人或已拆解为 Work Package。' }}
          </div>
          <ul v-else class="divide-y divide-light-outline-variant">
            <li
              v-for="t in filteredUnclaimed"
              :key="String(t.task_id)"
              class="p-4 flex items-center justify-between gap-3"
            >
              <div class="min-w-0">
                <button
                  type="button"
                  class="text-[14px] font-medium text-light-primary hover:underline truncate block text-left"
                  @click="appState.activeTaskId = String(t.task_id)"
                >
                  {{ t.title }}
                </button>
                <div class="flex items-center gap-2 mt-1">
                  <StatusTag
                    :label="taskStatusMeta(String(t.status)).label"
                    :tone="taskStatusMeta(String(t.status)).tone"
                    :icon="taskStatusMeta(String(t.status)).icon"
                  />
                  <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">{{ t.progress }}%</span>
                </div>
              </div>
              <button
                type="button"
                class="h-8 px-2.5 rounded border border-light-outline-variant text-[12px] font-medium hover:bg-light-surface-container-low"
                @click="appState.activeTaskId = String(t.task_id)"
              >
                {{ isProjectClosed ? '查看详情' : '指派执行人' }}
              </button>
            </li>
          </ul>
        </section>

        <!-- Pending Delegations -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
          <header class="px-5 py-3.5 border-b border-light-outline-variant flex items-center justify-between">
            <h2 class="text-[15px] font-semibold text-light-on-surface">待处理跨成员委派</h2>
            <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">
              {{ filteredPendingDelegations.length }} 项
            </span>
          </header>
          <div v-if="!filteredPendingDelegations.length" class="p-6 text-[13px] text-light-on-surface-variant">
            {{ qText ? '无匹配的待响应委派请求。' : '暂无待响应的跨成员 Agent 委派请求。' }}
          </div>
          <ul v-else class="divide-y divide-light-outline-variant">
            <li
              v-for="d in filteredPendingDelegations"
              :key="d.id"
              class="p-4 flex items-start justify-between gap-3"
            >
              <div class="min-w-0">
                <p class="text-[14px] font-medium text-light-on-surface">
                  任务 {{ d.task_title || d.task_id }}
                </p>
                <p class="text-[12px] text-light-on-surface-variant mt-0.5">
                  委派给: {{ d.to_name || d.to_member_id }} · Agent: {{ d.agent_name || '未指定' }}
                </p>
                <p v-if="d.note" class="text-[12px] text-light-on-surface mt-1">{{ d.note }}</p>
              </div>
              <div
                v-if="!isProjectClosed && (d.to_member_id === appState.me?.id || isManager)"
                class="flex items-center gap-1.5 shrink-0"
              >
                <button
                  type="button"
                  :disabled="busyId === d.id"
                  class="h-8 px-2.5 rounded bg-light-primary text-light-on-primary text-[12px] font-medium hover:bg-light-primary-container"
                  @click="respondDelegation(d.id, 'ACCEPTED')"
                >
                  接受
                </button>
                <button
                  type="button"
                  :disabled="busyId === d.id"
                  class="h-8 px-2.5 rounded border border-light-outline-variant text-[12px] font-medium hover:bg-light-surface-container-low"
                  @click="respondDelegation(d.id, 'REJECTED')"
                >
                  拒绝
                </button>
              </div>
            </li>
          </ul>
        </section>
      </div>
      </template>
    </div>

    <!-- Tab 2: Member Inbox -->
    <div v-if="activeTab === 'inbox'" class="space-y-4">
      <StartupStatus section="inbox" label="通知" />
      <template v-if="appState.startup.inbox === 'ready'">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="inline-flex items-center rounded border border-light-outline-variant bg-light-surface-container-lowest p-0.5">
          <button
            v-for="st in (['PENDING', 'ACKNOWLEDGED', 'ALL'] as const)"
            :key="st"
            type="button"
            class="px-3 py-1.5 rounded-sm text-[12px] font-medium transition-colors"
            :class="
              appState.inboxFilter === st
                ? 'bg-light-primary text-light-on-primary'
                : 'text-light-on-surface-variant hover:text-light-on-surface'
            "
            @click="loadInbox(st).catch(() => {})"
          >
            {{ st === 'PENDING' ? '未读待确认' : st === 'ACKNOWLEDGED' ? '已确认' : '全部消息' }}
          </button>
        </div>
        <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">
          共 {{ filteredNotifications.length }} 条 · 未读 {{ appState.unreadCount }} 条
        </span>
      </div>

      <div
        v-if="!filteredNotifications.length"
        class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-8 text-center text-[13px] text-light-on-surface-variant"
      >
        <span class="material-symbols-outlined block text-light-primary mb-3" style="font-size:36px" aria-hidden="true">drafts</span>
        <p>{{ qText ? '没有匹配的消息' : appState.inboxFilter === 'PENDING' ? '所有消息都已读完' : '这里暂时没有消息' }}</p>
      </div>

      <div v-else class="space-y-3">
        <article
          v-for="msg in filteredNotifications"
          :key="msg.id"
          class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col sm:flex-row sm:items-start justify-between gap-4"
        >
          <div class="min-w-0 space-y-1.5">
            <div class="flex flex-wrap items-center gap-2">
              <StatusTag :label="msg.priority" :tone="priorityTone(msg.priority)" />
              <StatusTag
                :label="msg.status === 'PENDING' ? '待确认' : msg.status === 'ACKNOWLEDGED' ? '已确认' : msg.status"
                :tone="msg.status === 'PENDING' ? 'warning' : msg.status === 'ACKNOWLEDGED' ? 'success' : 'neutral'"
              />
              <span class="text-[11px] font-mono text-light-on-surface-variant">{{ msg.message_type }}</span>
              <span class="text-[11px] font-mono tabular-nums text-light-on-surface-variant">
                {{ formatTime(msg.created_at) }}
              </span>
            </div>
            <h3 class="text-[15px] font-semibold text-light-on-surface">{{ msg.title }}</h3>
            <p class="text-[13px] text-light-on-surface-variant whitespace-pre-line">{{ msg.content }}</p>
            <div v-if="msg.task_id" class="pt-1">
              <button
                type="button"
                class="inline-flex items-center gap-1 text-[12px] text-light-primary hover:underline font-mono"
                @click="openMessageTask(msg.task_id)"
              >
                <span class="material-symbols-outlined text-[14px]" aria-hidden="true">open_in_new</span>
                <span>查看关联任务</span>
              </button>
            </div>
          </div>

          <div v-if="msg.status === 'PENDING'" class="flex items-center gap-2 shrink-0">
            <button
              type="button"
              :disabled="busyId === msg.id"
              class="h-8 px-3 rounded bg-light-primary text-light-on-primary text-[12px] font-medium hover:bg-light-primary-container disabled:opacity-50"
              @click="ackMessage(msg.id, 'ACKNOWLEDGED')"
            >
              确认已读
            </button>
            <button
              type="button"
              :disabled="busyId === msg.id"
              class="h-8 px-3 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low disabled:opacity-50"
              @click="ackMessage(msg.id, 'REJECTED')"
            >
              拒绝
            </button>
          </div>
        </article>
      </div>
      </template>
    </div>

    <!-- Tab 3: Delivery & Audit -->
    <div v-if="activeTab === 'delivery'" class="space-y-6">
      <StartupStatus section="delivery" label="通知投递记录" />
      <section v-if="appState.startup.delivery === 'ready'" class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
        <header class="px-5 py-3.5 border-b border-light-outline-variant flex items-center justify-between">
          <h2 class="text-[15px] font-semibold text-light-on-surface">通知投递状态 (Outbox Delivery)</h2>
          <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">
            {{ filteredDelivery.length }} 条记录
          </span>
        </header>
        <div v-if="!filteredDelivery.length" class="p-6 text-[13px] text-light-on-surface-variant">
          {{ qText ? '无匹配的投递记录。' : '暂无投递追踪记录。' }}
        </div>
        <div v-else class="overflow-x-auto">
          <table class="w-full text-left border-collapse text-[13px]">
            <thead>
              <tr class="border-b border-light-outline-variant bg-light-surface-container-low text-[12px] text-light-on-surface-variant">
                <th class="py-2.5 px-4 font-medium">消息标题</th>
                <th class="py-2.5 px-4 font-medium">确认状态</th>
                <th class="py-2.5 px-4 font-medium">Outbox 投递状态</th>
                <th class="py-2.5 px-4 font-medium">尝试次数</th>
                <th class="py-2.5 px-4 font-medium">创建时间</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-light-outline-variant">
              <tr v-for="row in filteredDelivery" :key="row.id">
                <td class="py-2.5 px-4 font-medium text-light-on-surface">{{ row.title }}</td>
                <td class="py-2.5 px-4">
                  <StatusTag :label="row.status" :tone="row.status === 'ACKNOWLEDGED' ? 'success' : 'warning'" />
                </td>
                <td class="py-2.5 px-4 font-mono text-[12px]">
                  {{ row.delivery_status || row.delivery?.status || '—' }}
                  <span v-if="row.delivery?.last_error" class="text-light-error block">{{ row.delivery.last_error }}</span>
                </td>
                <td class="py-2.5 px-4 font-mono tabular-nums">{{ row.delivery?.attempts ?? 0 }}</td>
                <td class="py-2.5 px-4 font-mono tabular-nums text-light-on-surface-variant">{{ formatTime(row.created_at) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <StartupStatus section="notificationAudit" label="通知审计" />
      <section v-if="appState.startup.notificationAudit === 'ready'" class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
        <header class="px-5 py-3.5 border-b border-light-outline-variant flex items-center justify-between">
          <h2 class="text-[15px] font-semibold text-light-on-surface">个人通知审计日志</h2>
          <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">
            {{ filteredNotificationAudit.length }} 条事件
          </span>
        </header>
        <div v-if="!filteredNotificationAudit.length" class="p-6 text-[13px] text-light-on-surface-variant">
          {{ qText ? '无匹配的个人通知审计记录。' : '暂无个人通知或授权提醒审计记录。' }}
        </div>
        <ul v-else class="divide-y divide-light-outline-variant">
          <li v-for="ev in filteredNotificationAudit" :key="String(ev.id)" class="px-5 py-3 flex items-start justify-between gap-4 text-[13px]">
            <div>
              <span class="font-mono text-[12px] font-medium text-light-on-surface">{{ ev.event_type }}</span>
              <p class="text-[12px] text-light-on-surface-variant mt-0.5">{{ formatPayload(ev.payload) }}</p>
            </div>
            <span class="font-mono tabular-nums text-[12px] text-light-on-surface-variant shrink-0">
              {{ formatTime(String(ev.created_at || '')) }}
            </span>
          </li>
        </ul>
      </section>
    </div>

    <!-- Tab 4: Notification Preferences & SLA -->
    <div v-if="activeTab === 'preferences'" class="grid grid-cols-1 lg:grid-cols-3 gap-6">
      <StartupStatus section="preferences" label="通知偏好" />
      <section v-if="appState.startup.preferences === 'ready'" class="lg:col-span-2 bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-6 space-y-5">
        <div>
          <h2 class="text-[16px] font-semibold text-light-on-surface">协作授权与到期提醒偏好</h2>
          <p class="text-[13px] text-light-on-surface-variant mt-0.5">
            自定义你名下 Agent 协作授权变更事件与到期预警通知策略
          </p>
        </div>

        <div class="space-y-4">
          <label class="flex items-start justify-between gap-4 p-4 rounded border border-light-outline-variant bg-light-surface-container-low/40 cursor-pointer">
            <div>
              <p class="text-[14px] font-medium text-light-on-surface">协作授权事件通知</p>
              <p class="text-[12px] text-light-on-surface-variant mt-0.5">
                当授权被创建、Agent 接受、续期或撤销时写入收件箱通知
              </p>
            </div>
            <input
              v-model="prefForm.collaboration_grant_events"
              type="checkbox"
              class="mt-1 h-4 w-4 accent-light-primary"
            />
          </label>

          <label class="flex items-start justify-between gap-4 p-4 rounded border border-light-outline-variant bg-light-surface-container-low/40 cursor-pointer">
            <div>
              <p class="text-[14px] font-medium text-light-on-surface">授权到期前提醒</p>
              <p class="text-[12px] text-light-on-surface-variant mt-0.5">
                在临时协作授权接近过期时间前自动触发站内到期预警
              </p>
            </div>
            <input
              v-model="prefForm.collaboration_expiry_reminders"
              type="checkbox"
              class="mt-1 h-4 w-4 accent-light-primary"
            />
          </label>

          <div class="p-4 rounded border border-light-outline-variant">
            <p class="text-[14px] font-medium text-light-on-surface">到期预警提前天数</p>
            <p class="text-[12px] text-light-on-surface-variant mt-0.5 mb-3">
              选择授权过期前多少天向你发送提醒（可多选或清空）
            </p>
            <div class="flex flex-wrap items-center gap-3">
              <label
                v-for="day in [7, 3, 1]"
                :key="day"
                class="inline-flex items-center gap-2 px-3 py-1.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px] cursor-pointer"
              >
                <input
                  type="checkbox"
                  :checked="prefForm.reminder_days.includes(day)"
                  class="accent-light-primary"
                  @change="toggleReminderDay(day)"
                />
                <span>提前 {{ day }} 天</span>
              </label>
            </div>
          </div>
        </div>

        <div class="flex items-center justify-between pt-2 border-t border-light-outline-variant">
          <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">
            最近更新: {{ formatTime(appState.notificationPrefs?.updated_at) }}
          </span>
          <button
            type="button"
            :disabled="savingPrefs"
            class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium hover:bg-light-primary-container disabled:opacity-50"
            @click="savePreferences"
          >
            {{ savingPrefs ? '保存中…' : '保存通知偏好' }}
          </button>
        </div>
      </section>

      <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-6 space-y-4">
        <h2 class="text-[16px] font-semibold text-light-on-surface">平台消息 SLA 策略</h2>
        <p class="text-[13px] text-light-on-surface-variant">
          Outbox 投递与人工确认超时检测阈值（只读基线）
        </p>
        <div class="space-y-3 pt-2">
          <div class="p-3.5 rounded border border-light-outline-variant bg-light-surface-container-low/50">
            <p class="text-[12px] text-light-on-surface-variant">待投递超时告警阈值</p>
            <p class="text-[20px] font-semibold font-mono tabular-nums text-light-on-surface mt-1">
              {{ slaPolicy.pending_dispatch_seconds }}s
            </p>
          </div>
          <div class="p-3.5 rounded border border-light-outline-variant bg-light-surface-container-low/50">
            <p class="text-[12px] text-light-on-surface-variant">未确认消息超时阈值</p>
            <p class="text-[20px] font-semibold font-mono tabular-nums text-light-on-surface mt-1">
              {{ slaPolicy.unacked_seconds }}s
            </p>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>
