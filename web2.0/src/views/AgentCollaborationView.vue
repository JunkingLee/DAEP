<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { formatTime } from '../api';
import StatusTag from '../components/StatusTag.vue';
import {
  api,
  appState,
  currentProject,
  isProjectClosed,
  loadCollaborationData,
  isManager,
  showToast,
} from '../store/appStore';

interface AgentBindingRequest {
  id: string;
  project_id: string;
  agent_id: string;
  owner_member_id: string;
  owner_name: string;
  agent_name: string;
  agent_description: string;
  work_function: string;
  status: 'PENDING' | 'APPROVED' | 'REJECTED';
  created_at: string;
  reviewed_at: string | null;
  reviewer_name: string | null;
  review_note: string;
}

const bindingRequests = ref<AgentBindingRequest[]>([]);
const pendingBindingRequestCount = computed(() => bindingRequests.value.filter((request) => request.status === 'PENDING').length);
const bindingRequestBusy = ref('');
async function loadBindingRequests() {
  if (!currentProject.value || !isManager.value) {
    bindingRequests.value = [];
    return;
  }
  try {
    const res = await api<{ items: AgentBindingRequest[] }>(
      `/api/v1/projects/${currentProject.value.id}/agent-binding-requests?status=ALL`
    );
    bindingRequests.value = res.items || [];
  } catch (e) {
    bindingRequests.value = [];
    showToast(e instanceof Error ? e.message : '加载 Agent 绑定申请失败', 'error');
  }
}
watch(() => [currentProject.value?.id, isManager.value] as const, () => loadBindingRequests(), { immediate: true });

async function reviewBindingRequest(requestId: string, decision: 'approve' | 'reject') {
  if (!currentProject.value || isProjectClosed.value) return;
  bindingRequestBusy.value = requestId;
  try {
    await api(`/api/v1/agent-project-binding-requests/${requestId}/${decision}`, {
      method: 'POST',
      body: JSON.stringify({ review_note: decision === 'approve' ? '项目负责人审核通过' : '项目负责人暂不批准' }),
    });
    await Promise.all([loadBindingRequests(), loadCollaborationData()]);
    showToast(decision === 'approve' ? 'Agent 已正式绑定到项目' : '已拒绝 Agent 绑定申请', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '审核操作失败', 'error');
  } finally {
    bindingRequestBusy.value = '';
  }
}

const matchCapabilities = ref('');
const matchProtocol = ref('mcp');
const matchResults = ref<Array<{
  agent_id: string;
  agent_name: string;
  member_name: string;
  work_function: string;
  score: number;
  matched_capabilities: string[];
}>>([]);
const matchLoaded = ref(false);

const newDelTaskId = ref('');
const newDelMemberId = ref('');
const newDelAgentName = ref('');
const newDelNote = ref('');
const showCreateDelegation = ref(false);

const filteredProjectAgents = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  if (!q) return appState.projectAgents;
  return appState.projectAgents.filter(
    (ag) =>
      ag.agent_name.toLowerCase().includes(q) ||
      ag.member_name.toLowerCase().includes(q) ||
      ag.capabilities.some((c) => c.toLowerCase().includes(q))
  );
});

const filteredDelegations = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  if (!q) return appState.delegations;
  return appState.delegations.filter(
    (d) =>
      (d.task_title || d.task_id).toLowerCase().includes(q) ||
      (d.to_name || d.to_member_id).toLowerCase().includes(q) ||
      (d.from_name || d.from_member_id).toLowerCase().includes(q) ||
      (d.agent_name || '').toLowerCase().includes(q)
  );
});

const availableDelegationAgents = computed(() => {
  if (!newDelMemberId.value) return appState.projectAgents;
  const memberOwned = appState.projectAgents.filter((ag) => ag.member_id === newDelMemberId.value);
  return memberOwned.length ? memberOwned : appState.projectAgents;
});

watch(newDelMemberId, (mid) => {
  if (!mid) {
    newDelAgentName.value = '';
    return;
  }
  const owned = appState.projectAgents.filter((ag) => ag.member_id === mid);
  if (owned.length === 1) {
    newDelAgentName.value = owned[0].agent_name;
  } else if (!owned.some((ag) => ag.agent_name === newDelAgentName.value)) {
    newDelAgentName.value = '';
  }
});

function presenceMeta(status: string) {
  if (status === 'AVAILABLE') return { label: '在线 · 空闲', tone: 'success' as const, icon: 'check_circle' };
  if (status === 'BUSY') return { label: '执行中', tone: 'warning' as const, icon: 'pending' };
  return { label: '离线', tone: 'neutral' as const, icon: 'wifi_off' };
}

async function runCapabilityMatch() {
  if (!currentProject.value) return;
  try {
    const q = new URLSearchParams();
    if (matchCapabilities.value.trim()) q.set('capabilities', matchCapabilities.value.trim());
    if (matchProtocol.value.trim()) q.set('protocol', matchProtocol.value.trim());
    const res = await api<{ items: typeof matchResults.value }>(
      `/api/v1/projects/${currentProject.value.id}/agent-matches?${q.toString()}`
    );
    matchResults.value = res.items || [];
    matchLoaded.value = true;
  } catch (e) {
    showToast(e instanceof Error ? e.message : '匹配失败', 'error');
  }
}

async function createDelegation() {
  if (isProjectClosed.value) return;
  if (!newDelTaskId.value || !newDelMemberId.value) {
    showToast('请选择任务与目标成员', 'error');
    return;
  }
  try {
    await api(`/api/v1/tasks/${newDelTaskId.value}/delegations`, {
      method: 'POST',
      body: JSON.stringify({
        to_member_id: newDelMemberId.value,
        agent_name: newDelAgentName.value.trim(),
        note: newDelNote.value.trim(),
      }),
    });
    showCreateDelegation.value = false;
    newDelTaskId.value = '';
    newDelMemberId.value = '';
    newDelAgentName.value = '';
    newDelNote.value = '';
    await loadCollaborationData();
    showToast('跨成员委派已发起', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '委派发起失败', 'error');
  }
}

async function respondDelegation(did: string, decision: 'ACCEPTED' | 'REJECTED') {
  if (isProjectClosed.value) return;
  try {
    await api(`/api/v1/delegations/${did}/respond`, {
      method: 'POST',
      body: JSON.stringify({ decision, comment: decision === 'ACCEPTED' ? '已接受委派' : '暂无法承接' }),
    });
    await loadCollaborationData();
    showToast(decision === 'ACCEPTED' ? '已接受委派' : '已拒绝委派', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '操作失败', 'error');
  }
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <header class="flex flex-col md:flex-row md:items-end justify-between gap-4">
      <div class="flex flex-col gap-1">
        <h1 class="text-[24px] leading-[32px] font-semibold text-light-on-surface">Agent 协作与在线拓扑</h1>
        <p class="text-[14px] text-light-on-surface-variant">
          实时感知已绑定并通过 MCP 连接的本地 Agent 在线状态、能力匹配与跨成员委派协同
        </p>
      </div>
      <div v-if="!isProjectClosed" class="flex flex-wrap items-center gap-2.5 shrink-0">
        <button
          type="button"
          class="px-4 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium whitespace-nowrap"
          @click="appState.modals.executionGrant = true"
        >
          授权本地 Agent
        </button>
      </div>
    </header>

    <div
      v-if="isProjectClosed"
      class="p-3.5 rounded-lg border border-warning/30 bg-warning-container text-on-warning-container text-[13px] flex items-center gap-2"
    >
      <span class="material-symbols-outlined text-[18px]" aria-hidden="true">lock</span>
      <span>当前项目已收口（CLOSED），无法新签发执行授权或发起/响应跨成员委派。</span>
    </div>

    <section
      v-if="isManager"
      class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4"
    >
      <header class="flex items-center justify-between gap-3">
        <div>
          <h2 class="text-[18px] font-semibold text-light-on-surface">Agent 项目绑定审核</h2>
          <p class="text-[13px] text-light-on-surface-variant">由 Agent 所有者发起申请；审批通过后系统才会正式建立项目绑定，之后才可用于项目级 Agent 授权与任务分配。</p>
        </div>
        <StatusTag :label="`${pendingBindingRequestCount} 项待审核`" :tone="pendingBindingRequestCount ? 'warning' : 'neutral'" />
      </header>
      <div v-if="bindingRequests.length" class="divide-y divide-light-outline-variant">
        <article v-for="request in bindingRequests" :key="request.id" class="py-3 flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div class="min-w-0">
            <div class="flex items-center gap-2">
              <div class="text-[14px] font-semibold text-light-on-surface">{{ request.agent_name }}</div>
              <StatusTag
                :label="request.status === 'PENDING' ? '待审核' : request.status === 'APPROVED' ? '已批准' : '已拒绝'"
                :tone="request.status === 'PENDING' ? 'warning' : request.status === 'APPROVED' ? 'success' : 'neutral'"
              />
            </div>
            <div class="text-[12px] text-light-on-surface-variant">
              所有者：{{ request.owner_name }} · 申请职能：{{ request.work_function }} · {{ formatTime(request.created_at) }}
            </div>
            <p v-if="request.agent_description" class="text-[12px] text-light-on-surface-variant mt-1">{{ request.agent_description }}</p>
          </div>
          <div v-if="request.status === 'PENDING'" class="flex items-center gap-2 shrink-0">
            <button type="button" :disabled="!!bindingRequestBusy || isProjectClosed" class="px-3 py-1.5 rounded bg-light-primary text-light-on-primary text-[12px] font-medium disabled:opacity-50" @click="reviewBindingRequest(request.id, 'approve')">
              {{ bindingRequestBusy === request.id ? '处理中…' : '批准绑定' }}
            </button>
            <button type="button" :disabled="!!bindingRequestBusy || isProjectClosed" class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] font-medium disabled:opacity-50" @click="reviewBindingRequest(request.id, 'reject')">
              拒绝
            </button>
          </div>
        </article>
      </div>
      <div v-else class="py-5 text-center text-[13px] text-light-on-surface-variant">
        当前没有 Agent 项目绑定申请记录。
      </div>
    </section>

    <div class="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
      <!-- Left 8 Cols: Topology + Registered Agents + Delegations -->
      <div class="xl:col-span-8 flex flex-col gap-6">
        <!-- Hub & Spoke Topology Map -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
          <header class="flex items-center justify-between">
            <div>
              <h2 class="text-[18px] font-semibold text-light-on-surface">项目协同拓扑</h2>
              <p class="text-[13px] text-light-on-surface-variant">所有本地 Agent 通过独立 Bearer Token 与 MCP 接入 DAEP 控制平面</p>
            </div>
            <span class="font-mono text-[12px] text-light-on-surface-variant tabular-nums">
              心跳阈值 ≤ 120s
            </span>
          </header>

          <!-- Hub Node -->
          <div class="p-4 rounded-lg border border-light-outline-variant bg-light-surface-container-low/50 flex flex-col items-center gap-4">
            <div class="flex flex-col items-center gap-1.5">
              <div class="w-20 h-20 rounded-full bg-light-primary text-light-on-primary flex flex-col items-center justify-center border-4 border-light-on-primary-container">
                <span class="font-semibold text-[14px]">DAEP</span>
                <span class="font-mono text-[9px]">CONTROL HUB</span>
              </div>
              <span class="text-[11px] text-light-on-surface-variant font-mono tabular-nums">
                已绑定 {{ appState.projectAgents.length }} 个 Agent · 当前展示 {{ filteredProjectAgents.length }} 个
              </span>
            </div>

            <div v-if="!filteredProjectAgents.length" class="py-4 text-center text-[13px] text-light-on-surface-variant">
              {{ appState.searchQuery.trim() ? '无匹配的绑定 Agent 节点。' : '当前项目尚未绑定任何本地 Agent；成员可在“我的 Agent”中创建并绑定至此项目。' }}
            </div>

            <!-- Dynamic Spokes Grid rendering ALL bound project Agents -->
            <div v-else class="w-full grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
              <div
                v-for="ag in filteredProjectAgents"
                :key="ag.id"
                class="p-3.5 rounded border border-light-outline-variant bg-light-surface-container-lowest flex flex-col items-center text-center gap-1.5"
              >
                <div
                  class="w-9 h-9 rounded-full flex items-center justify-center font-semibold text-[13px]"
                  :class="
                    ag.status === 'AVAILABLE'
                      ? 'bg-success-container text-on-success-container'
                      : ag.status === 'BUSY'
                        ? 'bg-warning-container text-on-warning-container'
                        : 'bg-light-surface-container-low text-light-on-surface-variant'
                  "
                >
                  {{ ag.member_name?.slice(0, 1).toUpperCase() || 'A' }}
                </div>
                <div class="text-[13px] font-semibold text-light-on-surface truncate max-w-full">
                  {{ ag.agent_name }}
                </div>
                <div class="text-[11px] text-light-on-surface-variant truncate max-w-full">
                  归属成员：{{ ag.member_name }}
                </div>
                <StatusTag
                  :label="presenceMeta(ag.status).label"
                  :tone="presenceMeta(ag.status).tone"
                />
              </div>
            </div>
          </div>

          <div v-if="filteredProjectAgents.length" class="divide-y divide-light-outline-variant border-t border-light-outline-variant pt-2">
            <div v-for="ag in filteredProjectAgents" :key="ag.id" class="py-3 flex items-center justify-between gap-4">
              <div class="min-w-0">
                <div class="text-[14px] font-medium text-light-on-surface truncate">{{ ag.agent_name }}</div>
                <div class="text-[12px] text-light-on-surface-variant">
                  成员：{{ ag.member_name }} · 能力：{{ ag.capabilities.join(', ') || '未声明' }} · 协议：{{ ag.protocols.join(', ') }}
                </div>
              </div>
              <div class="flex items-center gap-3 shrink-0">
                <span class="font-mono text-[11px] text-light-on-surface-variant tabular-nums">{{ formatTime(ag.last_seen) }}</span>
                <StatusTag :label="presenceMeta(ag.status).label" :tone="presenceMeta(ag.status).tone" />
              </div>
            </div>
          </div>
        </section>

        <!-- Cross-member Delegations -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
          <header class="flex items-center justify-between gap-3">
            <div>
              <h2 class="text-[18px] font-semibold text-light-on-surface">跨成员委派 (Delegations)</h2>
              <p class="text-[13px] text-light-on-surface-variant">向其他项目成员发起协作任务委派并跟踪响应状态</p>
            </div>
            <button
              v-if="!isProjectClosed"
              type="button"
              class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap"
              @click="showCreateDelegation = !showCreateDelegation"
            >
              发起跨成员委派
            </button>
          </header>

          <div v-if="showCreateDelegation && !isProjectClosed" class="p-4 rounded bg-light-surface-container-low border border-light-outline-variant grid grid-cols-1 sm:grid-cols-2 gap-3">
            <select v-model="newDelTaskId" class="rounded border border-light-outline-variant px-3 py-2 text-[13px] bg-light-surface-container-lowest">
              <option value="">选择关联任务…</option>
              <option v-for="t in appState.tasks" :key="t.id" :value="t.id">{{ t.title }}</option>
            </select>
            <select v-model="newDelMemberId" class="rounded border border-light-outline-variant px-3 py-2 text-[13px] bg-light-surface-container-lowest">
              <option value="">选择目标成员…</option>
              <option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{ m.name }} ({{ m.username }})</option>
            </select>
            <select v-model="newDelAgentName" class="rounded border border-light-outline-variant px-3 py-2 text-[13px] bg-light-surface-container-lowest">
              <option value="">暂不指定建议 Agent（由接收成员决定）</option>
              <option v-for="ag in availableDelegationAgents" :key="ag.id" :value="ag.agent_name">
                {{ ag.agent_name }} ({{ ag.member_name }})
              </option>
            </select>
            <input v-model="newDelNote" type="text" placeholder="委派说明…" class="rounded border border-light-outline-variant px-3 py-2 text-[13px] bg-light-surface-container-lowest" />
            <div class="sm:col-span-2 flex justify-end gap-2">
              <button type="button" class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px]" @click="showCreateDelegation = false">取消</button>
              <button type="button" class="px-3 py-1.5 rounded bg-light-primary text-light-on-primary text-[12px] font-medium" @click="createDelegation">提交委派</button>
            </div>
          </div>

          <div v-if="!filteredDelegations.length" class="py-6 text-center text-[13px] text-light-on-surface-variant">
            {{ appState.searchQuery.trim() ? '无匹配的跨成员委派记录' : '暂无跨成员委派记录' }}
          </div>
          <div v-else class="divide-y divide-light-outline-variant">
            <div v-for="d in filteredDelegations" :key="d.id" class="py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div class="min-w-0">
                <div class="text-[14px] font-medium text-light-on-surface">{{ d.task_title || d.task_id }}</div>
                <div class="text-[12px] text-light-on-surface-variant">
                  {{ d.from_name || d.from_member_id }} → {{ d.to_name || d.to_member_id }}
                  <span v-if="d.agent_name"> · Agent: {{ d.agent_name }}</span>
                  <span v-if="d.note"> · {{ d.note }}</span>
                </div>
              </div>
              <div class="flex items-center gap-2 shrink-0">
                <StatusTag
                  :label="d.status === 'ACCEPTED' ? '已接受' : d.status === 'REJECTED' ? '已拒绝' : '待响应'"
                  :tone="d.status === 'ACCEPTED' ? 'success' : d.status === 'REJECTED' ? 'error' : 'warning'"
                />
                <template v-if="!isProjectClosed && d.status === 'PENDING' && d.to_member_id === appState.me?.id">
                  <button type="button" class="px-2.5 py-1 rounded bg-light-primary text-light-on-primary text-[12px]" @click="respondDelegation(d.id, 'ACCEPTED')">接受</button>
                  <button type="button" class="px-2.5 py-1 rounded border border-light-error text-light-error text-[12px]" @click="respondDelegation(d.id, 'REJECTED')">拒绝</button>
                </template>
              </div>
            </div>
          </div>
        </section>
      </div>

      <!-- Right 4 Cols: Capability Matching -->
      <section class="xl:col-span-4 bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
        <div>
          <h2 class="text-[18px] font-semibold text-light-on-surface">Agent 能力匹配</h2>
          <p class="text-[13px] text-light-on-surface-variant">按工程职能或能力标签检索当前项目的候选 Agent</p>
        </div>

        <div class="flex flex-col gap-3">
          <div class="flex flex-col gap-1">
            <label class="text-[12px] font-medium text-light-on-surface">所需能力（逗号分隔）</label>
            <input
              v-model="matchCapabilities"
              type="text"
              placeholder="developer, tester, architect"
              class="rounded border border-light-outline-variant px-3 py-2 text-[13px]"
            />
          </div>
          <div class="flex flex-col gap-1">
            <label class="text-[12px] font-medium text-light-on-surface">协议</label>
            <input
              v-model="matchProtocol"
              type="text"
              class="rounded border border-light-outline-variant px-3 py-2 text-[13px] font-mono"
            />
          </div>
          <button
            type="button"
            class="w-full py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium"
            @click="runCapabilityMatch"
          >
            查找候选 Agent
          </button>
        </div>

        <div class="p-3 rounded bg-light-surface-container-low border border-light-outline-variant text-[12px] text-light-on-surface-variant">
          能力匹配仅提供解释性候选推荐，不会自动分配任务或唤醒本地 Agent Runtime。
        </div>

        <div v-if="matchLoaded" class="flex flex-col gap-2 pt-2 border-t border-light-outline-variant">
          <div v-if="!matchResults.length" class="text-[13px] text-light-on-surface-variant text-center py-4">
            当前项目没有匹配的绑定 Agent
          </div>
          <div
            v-for="item in matchResults"
            :key="item.agent_id"
            class="p-3 rounded border border-light-outline-variant flex items-center justify-between gap-2"
          >
            <div class="min-w-0">
              <div class="text-[13px] font-medium text-light-on-surface truncate">{{ item.agent_name }}</div>
              <div class="text-[12px] text-light-on-surface-variant truncate">
                {{ item.member_name }} · {{ item.work_function }}
              </div>
            </div>
            <StatusTag :label="`匹配 ${item.score}%`" :tone="item.score >= 50 ? 'success' : 'warning'" />
          </div>
        </div>
      </section>
    </div>
  </div>
</template>
