<script setup lang="ts">
import { computed, reactive, ref, watch, nextTick } from 'vue';
import { formatTime } from '../../api';
import { executionGrantMessage, isTerminalTaskStatus, terminalGrantNotice } from '../../taskUx';
import ModalShell from '../ModalShell.vue';
import StatusTag from '../StatusTag.vue';
import ExecutionGrantRecords from '../ExecutionGrantRecords.vue';
import { clearAgentGrantFocus,consumeAgentGrantFocus } from '../../executionGrantFocus';
import {
  api,
  appState,
  isProjectClosed,
  loadCollaborationData,
  loadMyAgents,
  loadProjectBoundAgents,
  showToast,
} from '../../store/appStore';
import type { AgentItem } from '../../types';

const busy = ref(false);

// 1. Create Agent
const createForm = reactive({ name: '', description: '' });
watch(
  () => appState.modals.createAgent,
  (open) => {
    if (open) {
      createForm.name = '';
      createForm.description = '';
    }
  }
);
async function submitCreateAgent() {
  if (!createForm.name.trim()) return;
  busy.value = true;
  try {
    const res = await api<{ id: string; name: string; token: string }>('/api/v1/agents', {
      method: 'POST',
      body: JSON.stringify(createForm),
    });
    appState.modals.createAgent = false;
    await loadMyAgents();
    appState.modals.agentTokenPayload = {
      title: `Agent "${res.name}" 创建成功 — 一次性 MCP 凭证`,
      token: res.token,
    };
    showToast('Agent 身份已注册', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '注册 Agent 失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 2. Agent One-Time Token & MCP Config Display
const mcpConfigJson = computed(() => {
  const tok = appState.modals.agentTokenPayload?.token || '';
  return JSON.stringify(
    {
      mcpServers: {
        daep: {
          command: 'node',
          args: ['mcp-server.js'],
          env: {
            DAEP_API_BASE: window.location.origin,
            DAEP_AGENT_TOKEN: tok,
          },
        },
      },
    },
    null,
    2
  );
});
async function copyText(text: string, label: string) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(`${label}已复制到剪贴板`, 'success');
  } catch {
    showToast('复制失败，请手动选中复制', 'error');
  }
}

// 3. Agent Detail & Manage Modal
const detailAgent = ref<AgentItem | null>(null);
const detailEdit = reactive({ name: '', description: '', status: 'ACTIVE' as 'ACTIVE' | 'DISABLED' });

let detailRequest=0;
const grantFocus=ref<HTMLElement|null>(null);
async function loadAgentDetail(aid: string) {
  const request=++detailRequest,session=appState.authSessionSeq,owner=appState.me?.id;
  const live=()=>request===detailRequest&&session===appState.authSessionSeq&&owner===appState.me?.id&&aid===appState.modals.agentDetailId;
  if(!owner || !appState.myAgents.some(ag=>ag.id===aid&&ag.owner_member_id===owner))return;
  try {
    const res = await api<AgentItem>(`/api/v1/agents/${aid}`);
    if(!live() || res.id!==aid || res.owner_member_id!==owner)return;
    detailAgent.value = res;
    detailEdit.name = res.name;
    detailEdit.description = res.description;
    detailEdit.status = res.status;
    if(consumeAgentGrantFocus(aid,session)){
      await nextTick();
      if(live()){
        grantFocus.value?.scrollIntoView({block:'start'});
        grantFocus.value?.focus({preventScroll:true});
      }
    }
  } catch (err) {
    if(live())showToast(err instanceof Error ? err.message : '加载 Agent 详情失败', 'error');
  }
}
watch(
  () => [appState.modals.agentDetailId,appState.authSessionSeq,appState.me?.id] as const,
  ([aid]) => {
    ++detailRequest;detailAgent.value=null;
    if (aid) void loadAgentDetail(aid);
    else clearAgentGrantFocus();
  },{flush:'sync'}
);
async function saveAgentProfile() {
  const aid = appState.modals.agentDetailId;
  if (!aid) return;
  busy.value = true;
  try {
    await api(`/api/v1/agents/${aid}`, {
      method: 'PATCH',
      body: JSON.stringify(detailEdit),
    });
    await Promise.all([loadAgentDetail(aid), loadMyAgents()]);
    showToast('Agent 配置已保存', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存失败', 'error');
  } finally {
    busy.value = false;
  }
}
async function revokeAllAgentTokens() {
  const aid = appState.modals.agentDetailId;
  if (!aid) return;
  busy.value = true;
  try {
    await api(`/api/v1/agents/${aid}/tokens/revoke`, { method: 'POST', body: '{}' });
    await Promise.all([loadAgentDetail(aid), loadMyAgents()]);
    showToast('已吊销该 Agent 的活跃凭证与关联授权', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '吊销失败', 'error');
  } finally {
    busy.value = false;
  }
}
async function unbindAgentProject(aid: string, pid: string) {
  busy.value = true;
  try {
    await api(`/api/v1/agents/${aid}/projects/${pid}`, { method: 'DELETE' });
    await Promise.all([loadAgentDetail(aid), loadMyAgents(), loadCollaborationData()]);
    showToast('已解除项目绑定', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '解绑失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 4. Bind Agent to Project Modal
const bindForm = reactive({ project_id: '', work_function: 'developer' });
watch(
  () => appState.modals.bindAgentProjectId,
  (aid) => {
    if (aid) {
      bindForm.project_id = appState.selectedProjectId || appState.projects[0]?.id || '';
      bindForm.work_function = 'developer';
    }
  }
);
async function submitBindProject() {
  const aid = appState.modals.bindAgentProjectId;
  if (!aid || !bindForm.project_id) return;
  busy.value = true;
  try {
    const res = await api<{ status: string }>(`/api/v1/agents/${aid}/projects`, {
      method: 'POST',
      body: JSON.stringify({
        project_id: bindForm.project_id,
        role: 'member',
        work_function: bindForm.work_function,
      }),
    });
    appState.modals.bindAgentProjectId = null;
    await Promise.all([loadMyAgents(), loadCollaborationData()]);
    showToast(res.status === 'ACTIVE' ? 'Agent 已绑定到项目' : res.status === 'PENDING' ? '绑定申请已提交，等待项目负责人审核' : '绑定申请已更新', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '绑定失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 5. Execution Grant Designer Modal (daep_agent)
const execForm = reactive({
  task_id: '',
  agent_id: '',
  allowed_actions: ['task.read', 'task.progress.report', 'task.blocked.report', 'task.artifact.submit'] as string[],
  duration_mode: '7' as '7' | '30' | '90' | 'permanent',
});
const grantableTasks = computed(() =>
  appState.tasks.filter((t) =>
    !isTerminalTaskStatus(t.status) &&
    t.assignees?.length === 1 &&
    t.assignees[0].id === appState.me?.id
  )
);
const grantContext=ref<{pid:string;session:number;selection:number;actor:string;tid:string|null;preferred:string}|null>(null);
let grantRequest=0;
const grantAgentsReady=ref(false);
const grantAgentError=ref('');
const currentGrantContext=()=>{const ctx=grantContext.value;return !!ctx&&appState.modals.executionGrant&&ctx.pid===appState.selectedProjectId&&ctx.session===appState.authSessionSeq&&ctx.selection===appState.projectSelectionSeq&&ctx.actor===appState.me?.id&&ctx.tid===appState.activeTaskId};
const focusedGrantTask = computed(() => appState.tasks.find((task) => task.id === appState.activeTaskId));
const focusedGrantHint = computed(() => {
  if (!appState.activeTaskId || grantableTasks.value.some((task) => task.id === appState.activeTaskId)) return '';
  return isTerminalTaskStatus(focusedGrantTask.value?.status)
    ? terminalGrantNotice
    : '当前任务不符合签发条件，未自动选择其他任务。请刷新后核对任务状态和负责人。';
});
const allExecActions = [
  { key: 'task.read', label: '读取任务上下文与依赖' },
  { key: 'task.progress.report', label: '汇报进度百分比与状态' },
  { key: 'task.blocked.report', label: '标记任务阻塞与异常' },
  { key: 'task.artifact.submit', label: '提交交付物与测试报告' },
];
watch(
  () => [appState.modals.executionGrant,appState.authSessionSeq,appState.projectSelectionSeq,appState.activeTaskId,appState.me?.id] as const,
  async ([open],previous) => {
    const request=++grantRequest;grantAgentsReady.value=false;grantAgentError.value='';
    if(!open){grantContext.value=null;appState.modals.executionGrantAgentId='';return;}
    if(previous?.[0]){appState.modals.executionGrant=false;return;}
    const requestedTask=appState.activeTaskId;
    grantContext.value={pid:appState.selectedProjectId,session:appState.authSessionSeq,selection:appState.projectSelectionSeq,actor:appState.me?.id||'',tid:requestedTask,preferred:appState.modals.executionGrantAgentId};
    execForm.task_id=requestedTask ? (grantableTasks.value.some(task=>task.id===requestedTask)?requestedTask:'') : grantableTasks.value[0]?.id||'';
    execForm.agent_id='';execForm.allowed_actions=['task.read','task.progress.report','task.blocked.report','task.artifact.submit'];execForm.duration_mode='7';
    try {await loadProjectBoundAgents();} catch{if(request===grantRequest&&currentGrantContext())grantAgentError.value='无法读取本项目 Agent，请关闭后重新打开授权。';return;}
    if(request!==grantRequest||!currentGrantContext())return;
    grantAgentsReady.value=true;
    const preferred=grantContext.value?.preferred;
    execForm.agent_id=preferred ? (appState.projectBoundAgents.some(a=>a.id===preferred&&a.status==='ACTIVE')?preferred:'') : appState.projectBoundAgents.find(a=>a.status==='ACTIVE')?.id||'';
  },{flush:'sync'}
);
function toggleAction(key: string) {
  const idx = execForm.allowed_actions.indexOf(key);
  if (idx >= 0) execForm.allowed_actions.splice(idx, 1);
  else execForm.allowed_actions.push(key);
}
async function submitExecutionGrant() {
  if (busy.value || !grantAgentsReady.value || !currentGrantContext() || (grantContext.value?.tid && grantContext.value.tid!==execForm.task_id)
    || !grantableTasks.value.some(t=>t.id===execForm.task_id) || !appState.projectBoundAgents.some(ag=>ag.id===execForm.agent_id&&ag.status==='ACTIVE') || (grantContext.value?.preferred && grantContext.value.preferred!==execForm.agent_id)
    || !execForm.allowed_actions.length || isProjectClosed.value) return;
  const request=grantRequest;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${execForm.task_id}/agent-grants`, {
      method: 'POST',
      body: JSON.stringify({
        agent_id: execForm.agent_id,
        requested_scope: execForm.allowed_actions,
        permanent: execForm.duration_mode === 'permanent',
        expires_in_days: execForm.duration_mode === 'permanent' ? undefined : Number(execForm.duration_mode),
      }),
    });
    if(request===grantRequest&&currentGrantContext()){
      appState.modals.executionGrant = false;
      showToast('Agent 任务执行授权已签发', 'success');
      await loadMyAgents().catch(()=>{});
    }
  } catch (err) {
    if(request===grantRequest&&currentGrantContext())showToast(executionGrantMessage(err), 'error');
  } finally {
    busy.value = false;
  }
}

// 6. Collaboration Grant Inbox & Audit Modals
const grantAuditItems = ref<Array<Record<string, unknown>>>([]);
watch(
  () => appState.modals.collabGrantAudit,
  async (open) => {
    if (open) {
      try {
        const res = await api<{ items: Array<Record<string, unknown>> }>('/api/v1/members/me/collaboration-grant-audit');
        grantAuditItems.value = res.items || [];
      } catch {
        grantAuditItems.value = [];
      }
    }
  }
);
async function renewCollabGrant(gid: string, days = 7) {
  busy.value = true;
  try {
    await api(`/api/v1/collaboration-grants/${gid}/renew`, {
      method: 'POST',
      body: JSON.stringify({ extend_days: days }),
    });
    await loadMyAgents();
    showToast(`授权已续期 ${days} 天`, 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '续期失败', 'error');
  } finally {
    busy.value = false;
  }
}
async function revokeCollabGrant(gid: string) {
  busy.value = true;
  try {
    await api(`/api/v1/collaboration-grants/${gid}`, {
      method: 'DELETE',
      body: JSON.stringify({ reason: '授权收件箱人工撤销' }),
    });
    await loadMyAgents();
    showToast('已撤销协作授权', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '撤销失败', 'error');
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <!-- 1. Create Agent -->
  <ModalShell
    :open="appState.modals.createAgent"
    title="注册个人 Local Agent"
    subtitle="系统将生成高权限 Agent Bearer Token（仅展示一次），用于接入本地 MCP 服务"
    max-width-class="max-w-lg"
    @close="appState.modals.createAgent = false"
  >
    <form class="space-y-4" @submit.prevent="submitCreateAgent">
      <div>
        <label class="block text-[12px] font-medium mb-1">Agent 名称 *</label>
        <input v-model="createForm.name" type="text" required placeholder="例如：claude-code-dev" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div>
        <label class="block text-[12px] font-medium mb-1">能力定位描述</label>
        <textarea v-model="createForm.description" rows="3" placeholder="例如：负责 TypeScript 前端开发与单元测试生成" class="w-full px-3 py-2 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.createAgent = false">
          取消
        </button>
        <button type="submit" :disabled="busy || !createForm.name.trim()" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          {{ busy ? '注册中…' : '创建并签发 Token' }}
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 2. Agent One-Time Token & MCP Config -->
  <ModalShell
    :open="Boolean(appState.modals.agentTokenPayload)"
    :title="appState.modals.agentTokenPayload?.title || '一次性访问凭证'"
    subtitle="请立即保存以下 Token 或 MCP 配置片段，关闭窗口后平台不再展示明文密钥"
    max-width-class="max-w-xl"
    @close="appState.modals.agentTokenPayload = null"
  >
    <div v-if="appState.modals.agentTokenPayload" class="space-y-4">
      <div class="p-3.5 rounded border border-warning/30 bg-warning-container text-on-warning-container text-[12px]">
        安全提示：此凭证与你的成员租户及授权任务权限绑定。若发现泄露，请在 Agent 详情中立即轮换或吊销。
      </div>
      <div>
        <div class="flex items-center justify-between mb-1">
          <span class="text-[12px] font-medium">Agent Bearer Token</span>
          <button type="button" class="text-[12px] text-light-primary hover:underline" @click="copyText(appState.modals.agentTokenPayload.token, 'Token')">
            复制 Token
          </button>
        </div>
        <pre class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low font-mono text-[12px] break-all whitespace-pre-wrap">{{ appState.modals.agentTokenPayload.token }}</pre>
      </div>
      <div>
        <div class="flex items-center justify-between mb-1">
          <span class="text-[12px] font-medium">MCP 客户端配置 (mcpServers JSON)</span>
          <button type="button" class="text-[12px] text-light-primary hover:underline" @click="copyText(mcpConfigJson, 'MCP 配置')">
            复制 JSON
          </button>
        </div>
        <pre class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low font-mono text-[12px] overflow-x-auto">{{ mcpConfigJson }}</pre>
      </div>
      <div class="flex justify-end">
        <button type="button" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium" @click="appState.modals.agentTokenPayload = null">
          我已妥善保存
        </button>
      </div>
    </div>
  </ModalShell>

  <!-- 3. Agent Detail & Manage -->
  <ModalShell
    :open="Boolean(appState.modals.agentDetailId)"
    :title="detailAgent?.name || 'Agent 详情与授权管理'"
    :subtitle="detailAgent ? `Agent ID: ${detailAgent.id} · 最近心跳 ${formatTime(detailAgent.last_seen_at)}` : '加载中…'"
    max-width-class="max-w-2xl"
    @close="appState.modals.agentDetailId = null"
  >
    <div v-if="detailAgent" class="space-y-5">
      <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div class="sm:col-span-2">
          <label class="block text-[12px] font-medium mb-1">名称</label>
          <input v-model="detailEdit.name" type="text" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
        </div>
        <div>
          <label class="block text-[12px] font-medium mb-1">身份状态</label>
          <select v-model="detailEdit.status" class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="ACTIVE">ACTIVE (启用)</option>
            <option value="DISABLED">DISABLED (停用并吊销所有授权)</option>
          </select>
        </div>
      </div>
      <div>
        <label class="block text-[12px] font-medium mb-1">描述</label>
        <input v-model="detailEdit.description" type="text" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div class="flex items-center justify-between gap-2 pb-4 border-b border-light-outline-variant">
        <button type="button" :disabled="busy" class="h-8 px-3 rounded bg-light-error-container text-light-on-error-container border border-light-error/20 text-[12px] font-medium" @click="revokeAllAgentTokens">
          吊销全部 Token
        </button>
        <button type="button" :disabled="busy" class="h-8 px-4 rounded bg-light-primary text-light-on-primary text-[12px] font-medium" @click="saveAgentProfile">
          保存修改
        </button>
      </div>

      <div ref="grantFocus" tabindex="-1" data-testid="agent-execution-grant-focus">
        <ExecutionGrantRecords mode="agent" :agent-id="detailAgent.id"/>
      </div>
      <section class="space-y-2">
        <h3 class="text-[14px] font-semibold">已绑定项目 ({{ detailAgent.projects.length }})</h3>
        <div v-if="!detailAgent.projects.length" class="text-[12px] text-light-on-surface-variant">尚未绑定至任何项目。</div>
        <ul v-else class="space-y-2">
          <li v-for="p in detailAgent.projects" :key="p.project_id" class="p-3 rounded border border-light-outline-variant flex items-center justify-between gap-2 text-[13px]">
            <div>
              <span class="font-medium">{{ p.project_name }}</span>
              <span class="text-[12px] text-light-on-surface-variant ml-2">职能: {{ p.work_function }}</span>
            </div>
            <button type="button" class="text-[12px] text-light-error hover:underline" @click="unbindAgentProject(detailAgent.id, p.project_id)">
              解除绑定
            </button>
          </li>
        </ul>
      </section>
    </div>
  </ModalShell>

  <!-- 4. Bind Agent to Project -->
  <ModalShell
    :open="Boolean(appState.modals.bindAgentProjectId)"
    title="申请将 Agent 接入项目"
    max-width-class="max-w-md"
    @close="appState.modals.bindAgentProjectId = null"
  >
    <form class="space-y-4" @submit.prevent="submitBindProject">
      <div>
        <label class="block text-[12px] font-medium mb-1">目标项目 *</label>
        <select v-model="bindForm.project_id" required class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
          <option v-for="p in appState.projects.filter((x) => x.status !== 'CLOSED')" :key="p.id" :value="p.id">
            {{ p.name }}
          </option>
        </select>
      </div>
      <div>
        <label class="block text-[12px] font-medium mb-1">工作职能</label>
        <select v-model="bindForm.work_function" class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
          <option value="developer">开发 (developer)</option>
          <option value="product">产品 (product)</option>
          <option value="tester">测试 (tester)</option>
          <option value="architect">架构 (architect)</option>
          <option value="other">其他</option>
        </select>
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.bindAgentProjectId = null">
          取消
        </button>
        <button type="submit" :disabled="busy || !bindForm.project_id" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium">
          提交申请
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 5. Execution Grant Designer (daep_agent) -->
  <ModalShell
    :open="appState.modals.executionGrant"
    title="签发 Agent 任务执行授权 (Execution Grant)"
    subtitle="任务负责人可为当前项目已激活绑定的 Agent 签发任务级权限；Agent 所有权与任务授权职责分离"
    max-width-class="max-w-xl"
    @close="!busy && (appState.modals.executionGrant = false)"
  >
    <form class="space-y-4" @submit.prevent="submitExecutionGrant">
      <div
        v-if="isProjectClosed"
        class="p-3 rounded border border-warning/30 bg-warning-container text-on-warning-container text-[12px]"
      >
        当前项目已收口（CLOSED），禁止签发新的任务执行授权。
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label class="block text-[12px] font-medium mb-1">目标任务 *</label>
          <select v-model="execForm.task_id" :disabled="!!grantContext?.tid" required class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="" disabled>选择待执行任务…</option>
            <option v-for="t in grantableTasks" :key="t.id" :value="t.id">
              {{ t.title }} ({{ t.status }})
            </option>
          </select>
          <p v-if="focusedGrantHint && !execForm.task_id" class="text-[11px] text-light-error mt-1">{{ focusedGrantHint }}</p>
          <p v-else-if="!grantableTasks.length" class="text-[11px] text-light-error mt-1">
            只有当前唯一人工指派人可以签发任务执行授权；请确认任务已指派给当前账号。
          </p>
        </div>
        <div>
          <label class="block text-[12px] font-medium mb-1">授权 Agent（已绑定本项目）*</label>
          <select v-model="execForm.agent_id" :disabled="!grantAgentsReady || !!grantContext?.preferred || busy" required class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="" disabled>选择已绑定本项目的 Agent…</option>
            <option v-for="ag in appState.projectBoundAgents.filter(a=>a.status==='ACTIVE')" :key="ag.id" :value="ag.id">
              {{ ag.name }}
            </option>
          </select>
          <p v-if="grantAgentError" role="alert" class="text-xs text-light-error">{{grantAgentError}}</p>
          <p v-else-if="!grantAgentsReady" role="status" class="text-xs">正在核对本项目 Agent…</p>
          <p v-else-if="grantContext?.preferred && !execForm.agent_id" class="text-xs text-light-error">指定 Agent 当前不可用，未替换成其他 Agent。</p>
          <p v-else-if="!appState.projectBoundAgents.some(a=>a.status==='ACTIVE')" class="text-[11px] text-light-error mt-1">
            当前项目暂无已激活绑定的 Agent，请先完成项目接入。
          </p>
        </div>
      </div>

      <div>
        <label class="block text-[12px] font-medium mb-1.5">允许执行的操作 Scope</label>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
          <label
            v-for="act in allExecActions"
            :key="act.key"
            class="flex items-start gap-2 p-2.5 rounded border border-light-outline-variant text-[12px] cursor-pointer"
          >
            <input type="checkbox" :checked="execForm.allowed_actions.includes(act.key)" class="mt-0.5 accent-light-primary" @change="toggleAction(act.key)" />
            <span>
              <strong class="block font-mono">{{ act.key }}</strong>
              <span class="text-light-on-surface-variant">{{ act.label }}</span>
            </span>
          </label>
        </div>
      </div>

      <div>
        <label class="block text-[12px] font-medium mb-1">授权有效期</label>
        <div class="grid grid-cols-4 gap-2">
          <button
            v-for="opt in [
              { k: '7', label: '7 天' },
              { k: '30', label: '30 天' },
              { k: '90', label: '90 天' },
              { k: 'permanent', label: '长期有效' },
            ] as const"
            :key="opt.k"
            type="button"
            class="h-8 rounded border text-[12px] font-medium"
            :class="execForm.duration_mode === opt.k ? 'border-light-primary bg-light-on-primary-container text-light-primary' : 'border-light-outline-variant'"
            :aria-pressed="execForm.duration_mode === opt.k"
            @click="execForm.duration_mode = opt.k"
          >
            {{ opt.label }}
          </button>
        </div>
        <p v-if="execForm.duration_mode === 'permanent'" role="status" class="mt-2 rounded border border-amber-400 bg-amber-50 p-2 text-[12px] text-amber-900">
          长期授权不会自动到期，建议按任务周期授权。
        </p>
      </div>

      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" :disabled="busy" @click="appState.modals.executionGrant = false">
          取消
        </button>
        <button type="submit" :disabled="busy || !grantAgentsReady || !currentGrantContext() || isProjectClosed || !grantableTasks.length || !execForm.task_id || !execForm.agent_id || !execForm.allowed_actions.length" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          签发授权
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 6. Collaboration Grant Inbox -->
  <ModalShell
    :open="appState.modals.collabGrantInbox"
    title="协作授权管理 (Collaboration Grants)"
    subtitle="集中管理你名下 Agent 的任务协作授权：一键续期或立即撤销"
    max-width-class="max-w-3xl"
    @close="appState.modals.collabGrantInbox = false"
  >
    <div v-if="!appState.myCollaborationGrants.length" class="py-8 text-center text-[13px] text-light-on-surface-variant">
      名下 Agent 暂无任务协作授权记录。可在“任务详情 -> 任务协作空间”中按需授予。
    </div>
    <div v-else class="space-y-2.5">
      <div
        v-for="cg in appState.myCollaborationGrants"
        :key="cg.id"
        class="p-4 rounded-lg border border-light-outline-variant flex flex-col sm:flex-row sm:items-center justify-between gap-3"
      >
        <div>
          <div class="flex items-center gap-2">
            <span class="font-semibold text-[14px]">{{ cg.agent_name || cg.agent_id }}</span>
            <StatusTag
              :label="(cg.effective_status ?? cg.status) || '未知'"
              :tone="(cg.effective_status ?? cg.status) === 'ACCEPTED' ? 'success' : (cg.effective_status ?? cg.status) === 'AUTHORIZED' ? 'warning' : 'neutral'"
            />
          </div>
          <p class="text-[12px] text-light-on-surface-variant mt-1">
            任务: {{ cg.task_title || cg.task_id }} · 到期: {{ formatTime(cg.expires_at) }}
          </p>
          <p class="text-[11px] font-mono text-light-on-surface-variant mt-0.5">Scopes: {{ cg.scopes.join(', ') }}</p>
        </div>
        <div v-if="cg.status !== 'REVOKED'" class="flex items-center gap-2 shrink-0">
          <button type="button" :disabled="busy" class="h-8 px-2.5 rounded border border-light-outline-variant text-[12px] hover:bg-light-surface-container-low" @click="renewCollabGrant(cg.id, 7)">
            续期 7 天
          </button>
          <button type="button" :disabled="busy" class="h-8 px-2.5 rounded bg-light-error-container text-light-on-error-container border border-light-error/20 text-[12px]" @click="revokeCollabGrant(cg.id)">
            撤销
          </button>
        </div>
      </div>
    </div>
  </ModalShell>

  <!-- 7. Collaboration Grant Audit -->
  <ModalShell
    :open="appState.modals.collabGrantAudit"
    title="协作授权审计历史"
    subtitle="记录所有名下 Agent 协作授权的创建、接受、到期与撤销状态轨迹"
    max-width-class="max-w-2xl"
    @close="appState.modals.collabGrantAudit = false"
  >
    <div v-if="!grantAuditItems.length" class="py-8 text-center text-[13px] text-light-on-surface-variant">
      暂无授权审计记录。
    </div>
    <ul v-else class="divide-y divide-light-outline-variant">
      <li v-for="item in grantAuditItems" :key="String(item.id)" class="py-3 flex items-center justify-between gap-3 text-[13px]">
        <div>
          <span class="font-medium">{{ item.agent_name }}</span>
          <span class="font-mono text-[12px] text-light-on-surface-variant ml-2">{{ item.event_type }} · 任务 {{ item.task_id }}</span>
        </div>
        <div class="flex items-center gap-2 shrink-0">
          <StatusTag :label="String(item.status)" :tone="item.status === 'REVOKED' ? 'neutral' : 'primary'" />
          <span class="text-[12px] font-mono tabular-nums text-light-on-surface-variant">{{ formatTime(String(item.created_at || '')) }}</span>
        </div>
      </li>
    </ul>
  </ModalShell>
</template>
