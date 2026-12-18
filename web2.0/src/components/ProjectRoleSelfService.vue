<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { projectRoleLabel } from '../api';
import { api, appState, currentProjectRole, isProjectClosed, showToast } from '../store/appStore';
import ModalShell from './ModalShell.vue';

type RequestHistory = {
  id: string;
  status: 'PENDING' | 'APPROVED' | 'REJECTED' | 'CANCELLED';
  payload: { previous_role: string; new_role: string; reason: string };
  decision_reason?: string;
};

const open = ref(false);
const busy = ref(false);
const loading = ref(false);
const error = ref('');
const reason = ref('');
const history = ref<RequestHistory[]>([]);
const projectId = computed(() => appState.selectedProjectId);
const self = computed(() => appState.projectMembers.find((member) => member.id === appState.me?.id));
const ordinaryMember = computed(() => self.value && ['member', 'reviewer'].includes(self.value.project_role));
const nextRole = computed(() => currentProjectRole.value === 'reviewer' ? 'member' : 'reviewer');
const pending = computed(() => history.value.some((item) => item.status === 'PENDING'));
const route = (pid: string) => `/api/v1/projects/${pid}/role-change-requests/self`;
const statuses = { PENDING: '待审批', APPROVED: '已批准', REJECTED: '已拒绝', CANCELLED: '已取消' };

watch(projectId, () => { open.value = false; reason.value = ''; history.value = []; error.value = ''; busy.value = false; loading.value = false; });

async function loadHistory(pid: string) {
  loading.value = true;
  try {
    const reply = await api<{ items: RequestHistory[] }>(route(pid));
    if (pid === projectId.value && open.value) history.value = reply.items;
  } catch (err) {
    if (pid === projectId.value && open.value) error.value = err instanceof Error ? err.message : '无法加载本人申请';
  } finally {
    if (pid === projectId.value) loading.value = false;
  }
}

async function openSelfService() {
  const pid = projectId.value;
  if (!pid || !ordinaryMember.value) return;
  open.value = true;
  reason.value = '';
  error.value = '';
  history.value = [];
  await loadHistory(pid);
}

async function submit() {
  const pid = projectId.value;
  if (!pid || !ordinaryMember.value || isProjectClosed.value || pending.value || loading.value || busy.value || !reason.value.trim()) return;
  busy.value = true;
  error.value = '';
  try {
    await api(route(pid), { method: 'POST', body: JSON.stringify({ new_role: nextRole.value, reason: reason.value.trim() }) });
    if (pid !== projectId.value || !open.value) return;
    reason.value = '';
    showToast('本人角色变更申请已提交，批准前原角色不变', 'success');
    await loadHistory(pid);
  } catch (err) {
    if (pid === projectId.value && open.value) error.value = err instanceof Error ? err.message : '提交失败';
  } finally {
    if (pid === projectId.value) busy.value = false;
  }
}
</script>

<template>
  <button v-if="ordinaryMember" type="button" class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] font-medium whitespace-nowrap"
    @click="openSelfService">{{ isProjectClosed ? '查看本人角色申请' : '申请本人角色变更' }}</button>
  <ModalShell :open="open" title="申请本人角色变更" subtitle="批准前保留原角色。申请人不能审批自己的申请。"
    @close="open = false">
    <form v-if="!isProjectClosed && ordinaryMember" class="space-y-3" @submit.prevent="submit">
      <p class="text-sm">当前角色：{{ projectRoleLabel(currentProjectRole) }}</p>
      <label class="block text-sm">申请角色
        <select :value="nextRole" class="block border border-light-outline-variant rounded p-2" :disabled="busy">
          <option :value="nextRole">{{ projectRoleLabel(nextRole) }}</option>
        </select>
      </label>
      <label class="block text-sm">申请说明
        <textarea v-model="reason" maxlength="1000" rows="2" class="block border border-light-outline-variant rounded p-2 w-full"
          :disabled="busy || pending" required></textarea>
      </label>
      <button type="submit" :disabled="busy || loading || pending || !reason.trim()"
        class="border border-light-outline-variant rounded px-3 py-1.5 disabled:opacity-50">提交本人申请</button>
      <p v-if="pending" class="text-sm">请等待其他项目管理员、Owner 或平台管理员处理。</p>
    </form>
    <p v-if="error" role="alert" class="mt-3 text-sm text-light-error">{{ error }}</p>
    <h3 class="mt-4 font-semibold text-sm">本人申请记录</h3>
    <p v-if="loading" class="text-sm">正在加载…</p>
    <p v-else-if="!history.length && !error" class="text-sm">暂无本人申请</p>
    <ul class="space-y-2 mt-2">
      <li v-for="item in history" :key="item.id" class="border border-light-outline-variant rounded p-2 text-sm">
        {{ projectRoleLabel(item.payload.previous_role) }} → {{ projectRoleLabel(item.payload.new_role) }} · {{ statuses[item.status] }}
        <p>{{ item.payload.reason }}</p>
        <p v-if="item.decision_reason">审核说明：{{ item.decision_reason }}</p>
      </li>
    </ul>
  </ModalShell>
</template>
