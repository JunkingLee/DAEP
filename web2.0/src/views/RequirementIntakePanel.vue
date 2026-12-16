<script setup lang="ts">
import { ref, watch } from 'vue';
import { api, appState, isManager, isProjectClosed, showToast } from '../store/appStore';

type IntakeStatus = 'WAITING' | 'ASSIGNED' | 'IN_ANALYSIS' | 'ANALYZED';
interface Intake {
  id: string;
  title: string;
  description: string;
  source_reference: string;
  status: IntakeStatus;
  assigned_agent_id: string | null;
  assigned_agent_name: string | null;
  analysis_id: string | null;
  requirement_id: string | null;
  claim_expires_at: string | null;
  last_error: string | null;
  analysis_status: string | null;
}
const labels: Record<IntakeStatus, string> = {
  WAITING: '待分析', ASSIGNED: '待 Agent 接取', IN_ANALYSIS: '分析中', ANALYZED: '已提交分析',
};
const items = ref<Intake[]>([]);
const agents = ref<Array<{ id: string; name: string }>>([]);
const choices = ref<Record<string, string>>({});
const title = ref('');
const description = ref('');
const source = ref('');
const loading = ref(false);
const saving = ref(false);
const error = ref('');
let sequence = 0;
let pendingSubmission: { pid: string; data: string; key: string } | null = null;
const route = (pid: string) => `/api/v1/projects/${encodeURIComponent(pid)}/requirement-intakes`;

async function reload() {
  const pid = appState.selectedProjectId;
  const seq = ++sequence;
  if (!pid) return;
  loading.value = true;
  error.value = '';
  agents.value = [];
  try {
    const result = await api<{ items: Intake[] }>(route(pid));
    if (seq !== sequence || pid !== appState.selectedProjectId) return;
    items.value = result.items;
    if (isManager.value && !isProjectClosed.value) {
      const result = await api<{ items: Array<{ id: string; name: string }> }>(route(pid) + '/eligible-agents');
      if (seq === sequence && pid === appState.selectedProjectId) agents.value = result.items;
    }
  } catch (failure) {
    if (seq === sequence) error.value = failure instanceof Error ? failure.message : '原始需求加载失败';
  } finally {
    if (seq === sequence) loading.value = false;
  }
}
watch(() => appState.selectedProjectId, () => {
  items.value = [];
  agents.value = [];
  choices.value = {};
  title.value = description.value = source.value = '';
  pendingSubmission = null;
  loading.value = false;
  void reload();
}, { immediate: true });
watch([isManager, isProjectClosed], () => void reload());

async function submit() {
  const pid = appState.selectedProjectId;
  if (!pid || isProjectClosed.value || saving.value || !title.value.trim() || !description.value.trim()) return;
  saving.value = true;
  try {
    const data = JSON.stringify({
      title: title.value.trim(), description: description.value.trim(), source_reference: source.value.trim(),
    });
    if (pendingSubmission?.pid !== pid || pendingSubmission?.data !== data) {
      pendingSubmission = { pid, data, key: globalThis.crypto?.randomUUID?.() ?? (Date.now() + '-' + Math.random()) };
    }
    const result = await api<{ id: string }>(route(pid), {
      method: 'POST', headers: { 'Idempotency-Key': pendingSubmission.key }, body: data,
    });
    if (appState.selectedProjectId !== pid) return;
    title.value = description.value = source.value = '';
    pendingSubmission = null;
    showToast(`原始需求已录入，仍待分析：${result.id}`, 'success');
    await reload();
  } catch (failure) {
    if (appState.selectedProjectId === pid) showToast(failure instanceof Error ? failure.message : '录入失败', 'error');
  } finally { saving.value = false; }
}
async function assign(item: Intake) {
  const pid = appState.selectedProjectId;
  const agent = choices.value[item.id];
  if (!pid || !agent || saving.value || !isManager.value || isProjectClosed.value) return;
  saving.value = true;
  try {
    await api(`${route(pid)}/${encodeURIComponent(item.id)}/assign`, {
      method: 'POST', body: JSON.stringify({ agent_id: agent }),
    });
    if (appState.selectedProjectId !== pid) return;
    delete choices.value[item.id];
    showToast('已指派，等待该 Agent 接取', 'success');
    await reload();
  } catch (failure) {
    if (appState.selectedProjectId === pid) {
      showToast(failure instanceof Error ? failure.message : '指派失败', 'error');
      await reload();
    }
  } finally { saving.value = false; }
}
defineExpose({ reload });
</script>

<template>
  <section v-if="appState.selectedProjectId" class="space-y-4 rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-4">
    <div class="flex justify-between gap-3">
      <h2 class="font-semibold">原始需求</h2>
      <button type="button" class="text-sm text-light-primary" :disabled="loading" @click="reload">刷新原始需求</button>
    </div>
    <p v-if="isProjectClosed" class="text-sm">项目已关闭，仅可查看。</p>
    <details v-else class="rounded border border-light-outline-variant p-3">
      <summary class="cursor-pointer font-medium text-light-primary">录入原始需求</summary>
      <form class="mt-3 space-y-3" @submit.prevent="submit">
        <p class="text-sm">录入后进入待分析队列，不直接创建正式需求。</p>
        <label class="block text-sm">原始需求标题
          <input v-model="title" required maxlength="200" class="mt-1 block w-full rounded border border-light-outline-variant bg-transparent p-2">
        </label>
        <label class="block text-sm">问题和期望结果
          <textarea v-model="description" required maxlength="10000" rows="4" class="mt-1 block w-full rounded border border-light-outline-variant bg-transparent p-2"></textarea>
        </label>
        <label class="block text-sm">来源链接（选填）
          <input v-model="source" maxlength="2048" class="mt-1 block w-full rounded border border-light-outline-variant bg-transparent p-2">
        </label>
        <button type="submit" :disabled="saving || !title.trim() || !description.trim()" class="rounded bg-light-primary px-4 py-2 text-white disabled:opacity-50">提交原始需求</button>
      </form>
    </details>
    <p v-if="error" role="alert" class="text-sm">{{ error }}</p>
    <p v-else-if="loading" role="status" class="text-sm">正在刷新原始需求…</p>
    <p v-else-if="!items.length" class="text-sm">暂无原始需求。</p>
    <p v-if="isManager && !isProjectClosed && !loading && !error && !agents.length" class="text-sm">暂无符合条件的项目 Agent，未指派的需求仍为待分析。</p>
    <article v-for="item in items" :key="item.id" class="space-y-2 rounded border border-light-outline-variant p-3">
      <div class="flex flex-wrap justify-between gap-2">
        <h3 class="font-medium">{{ item.title }}</h3><span class="text-sm">{{ item.status === 'IN_ANALYSIS' && item.claim_expires_at && Date.parse(item.claim_expires_at) <= Date.now() ? '分析超时，待重新指派' : labels[item.status] }}</span>
      </div>
      <p class="whitespace-pre-wrap break-words text-sm">{{ item.description }}</p>
      <p v-if="item.source_reference" class="break-all text-xs">来源：{{ item.source_reference }}</p>
      <p v-if="item.last_error" class="text-xs">上次分析未完成：{{ item.last_error }}</p>
      <p v-if="item.assigned_agent_id && item.status !== 'WAITING'" class="text-xs">指派给：{{ item.assigned_agent_name || item.assigned_agent_id }}</p>
      <p v-if="item.analysis_id" class="text-xs">分析记录：{{ item.analysis_id }}{{ item.analysis_status === 'CHANGES_REQUESTED' ? '（待提交修订）' : item.analysis_status === 'REJECTED' ? '（已驳回）' : '' }}</p>
      <p v-if="item.requirement_id" class="text-xs">正式需求：{{ item.requirement_id }}</p>
      <form v-if="isManager && !isProjectClosed && item.status !== 'ANALYZED' && agents.length" class="flex flex-wrap items-end gap-2" @submit.prevent="assign(item)">
        <label class="block text-sm">选择项目 Agent
          <select v-model="choices[item.id]" class="mt-1 block rounded border border-light-outline-variant bg-transparent p-2">
            <option value="">请选择 Agent</option>
            <option v-for="agent in agents" :key="agent.id" :value="agent.id">{{ agent.name }}</option>
          </select>
        </label>
        <button type="submit" :disabled="saving || !choices[item.id]" class="rounded border border-light-outline-variant px-3 py-2 text-sm disabled:opacity-50">{{ item.status === 'WAITING' ? '指派分析' : '重新指派' }}</button>
      </form>
      <p v-if="item.status === 'IN_ANALYSIS' && isManager && !isProjectClosed" class="text-xs">已接取的分析须等当前处理期限结束后方可重新指派。</p>
    </article>
  </section>
</template>
