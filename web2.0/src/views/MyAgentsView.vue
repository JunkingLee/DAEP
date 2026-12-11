<script setup lang="ts">
import { computed } from 'vue';
import { formatTime, workFunctionLabel } from '../api';
import StatusTag from '../components/StatusTag.vue';
import { api, appState, loadMyAgents, showToast } from '../store/appStore';

const filteredMyAgents = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  if (!q) return appState.myAgents;
  return appState.myAgents.filter(
    (ag) =>
      ag.name.toLowerCase().includes(q) ||
      ag.id.toLowerCase().includes(q) ||
      (ag.description || '').toLowerCase().includes(q) ||
      ag.projects.some((p) => p.project_name.toLowerCase().includes(q))
  );
});

async function rotateToken(agentId: string) {
  try {
    const res = await api<{ token: string }>(`/api/v1/agents/${agentId}/tokens/rotate`, { method: 'POST' });
    appState.modals.agentTokenPayload = { title: 'MCP Token 已重新生成', token: res.token };
    await loadMyAgents();
    showToast('旧 Token 已失效，请更新本机 MCP Host 配置', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '重新生成失败', 'error');
  }
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <header class="flex flex-col md:flex-row md:items-end justify-between gap-4">
      <div class="flex flex-col gap-1">
        <h1 class="text-[24px] leading-[32px] font-semibold text-light-on-surface">我的 Agent 与 MCP 凭证</h1>
        <p class="text-[14px] text-light-on-surface-variant">
          管理你的 Agent 身份、一次性 MCP Token、项目接入申请与协作授权；Web 登录凭证与 Agent Token 完全隔离。
        </p>
      </div>
      <div class="flex flex-wrap items-center gap-2.5 shrink-0">
        <button
          type="button"
          class="px-3.5 py-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap"
          @click="appState.modals.collabGrantInbox = true"
        >
          协作授权收件箱 ({{ appState.myCollaborationGrants.length }})
        </button>
        <button
          type="button"
          class="px-3.5 py-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap"
          @click="appState.modals.collabGrantAudit = true"
        >
          授权审计日志
        </button>
        <button
          type="button"
          class="px-4 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
          @click="appState.modals.createAgent = true"
        >
          <span class="material-symbols-outlined text-[18px]" aria-hidden="true">add</span>
          <span>创建 Agent</span>
        </button>
      </div>
    </header>

    <!-- MCP Onboarding Guide -->
    <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-3">
      <div class="flex items-center justify-between gap-3">
        <div>
          <h2 class="text-[16px] font-semibold text-light-on-surface">本机 MCP 连接方式</h2>
          <p class="text-[13px] text-light-on-surface-variant">Token 仅在创建或重新生成时显示一次；服务端只保存 Token 摘要。</p>
        </div>
        <StatusTag label="MCP Protocol" tone="primary" icon="terminal" />
      </div>
      <ol class="list-decimal list-inside text-[13px] text-light-on-surface-variant space-y-1">
        <li>创建属于自己的 Agent，并安全保存一次性 <code class="font-mono text-[12px] bg-light-surface-container-low px-1.5 py-0.5 rounded-sm">DAEP_AGENT_TOKEN</code>。</li>
        <li>在弹窗中复制生成的 <code class="font-mono text-[12px] bg-light-surface-container-low px-1.5 py-0.5 rounded-sm">mcpServers</code> JSON 配置，将 Adapter 脚本路径替换为本机真实绝对路径。</li>
        <li>项目负责人审批绑定申请后，按需为具体 Task 签发 Execution Grant 或 Collaboration Grant；DAEP 不直接托管或唤醒本地 Agent Runtime。</li>
      </ol>
    </section>

    <!-- Empty State -->
    <div
      v-if="!filteredMyAgents.length"
      class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-12 text-center flex flex-col items-center gap-3"
    >
      <span class="material-symbols-outlined text-[32px] text-light-outline" aria-hidden="true">smart_toy</span>
      <p class="text-[15px] font-medium text-light-on-surface">
        {{ appState.searchQuery.trim() ? '没有匹配的 Agent 身份' : '还没有创建 Agent' }}
      </p>
      <p class="text-[13px] text-light-on-surface-variant max-w-md">
        {{
          appState.searchQuery.trim()
            ? '请尝试调整顶部全局搜索关键词。'
            : '创建你的第一个 Agent 后，这里会显示 MCP 连接信息、项目绑定和 Token 状态。'
        }}
      </p>
      <button
        v-if="!appState.searchQuery.trim()"
        type="button"
        class="mt-1 px-4 py-2 rounded bg-light-primary text-light-on-primary text-[13px] font-medium"
        @click="appState.modals.createAgent = true"
      >
        创建第一个 Agent
      </button>
    </div>

    <!-- Agent Cards Grid -->
    <div v-else class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-5">
      <article
        v-for="ag in filteredMyAgents"
        :key="ag.id"
        class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col justify-between gap-4"
      >
        <div class="flex flex-col gap-3">
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <h3 class="text-[16px] font-semibold text-light-on-surface truncate">{{ ag.name }}</h3>
              <p class="font-mono text-[12px] text-light-on-surface-variant truncate">{{ ag.id }}</p>
            </div>
            <StatusTag
              :label="ag.status === 'ACTIVE' ? 'ACTIVE' : 'DISABLED'"
              :tone="ag.status === 'ACTIVE' ? 'success' : 'neutral'"
              :icon="ag.status === 'ACTIVE' ? 'check_circle' : 'block'"
            />
          </div>

          <p class="text-[13px] text-light-on-surface-variant line-clamp-2">
            {{ ag.description || '未设置职责描述' }}
          </p>

          <div class="grid grid-cols-2 gap-2.5 text-[12px]">
            <div class="p-2.5 rounded bg-light-surface-container-low border border-light-outline-variant">
              <div class="text-light-on-surface-variant">所有者</div>
              <div class="font-medium text-light-on-surface mt-0.5 truncate">
                {{ ag.owner_member_id === appState.me?.id ? '当前用户' : ag.owner_member_id }}
              </div>
            </div>
            <div class="p-2.5 rounded bg-light-surface-container-low border border-light-outline-variant">
              <div class="text-light-on-surface-variant">最近连接</div>
              <div class="font-mono text-light-on-surface mt-0.5 truncate tabular-nums">
                {{ ag.last_seen_at ? formatTime(ag.last_seen_at) : '尚未连接' }}
              </div>
            </div>
          </div>

          <div class="flex flex-col gap-1">
            <span class="text-[12px] text-light-on-surface-variant">已绑定项目</span>
            <div v-if="ag.projects.length" class="text-[12px] text-light-on-surface space-y-1">
              <div v-for="p in ag.projects" :key="p.project_id" class="flex items-center justify-between">
                <span class="truncate">{{ p.project_name }}</span>
                <span class="text-light-on-surface-variant shrink-0">{{ workFunctionLabel(p.work_function) }}</span>
              </div>
            </div>
            <span v-else class="text-[12px] text-light-outline">尚未绑定任何项目</span>
          </div>
          <div v-if="ag.project_requests?.length" class="flex flex-col gap-1">
            <span class="text-[12px] text-light-on-surface-variant">项目绑定申请</span>
            <div v-for="request in ag.project_requests" :key="request.id" class="flex items-center justify-between gap-2 text-[12px]">
              <span class="truncate">{{ request.project_name }}</span>
              <StatusTag
                :label="request.status === 'PENDING' ? '待审核' : request.status === 'APPROVED' ? '已通过' : '已拒绝'"
                :tone="request.status === 'PENDING' ? 'warning' : request.status === 'APPROVED' ? 'success' : 'neutral'"
              />
            </div>
          </div>
        </div>

        <div class="pt-3 border-t border-light-outline-variant flex flex-wrap items-center gap-2">
          <button
            type="button"
            class="px-3 py-1.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap"
            @click="appState.modals.agentDetailId = ag.id"
          >
            管理与历史
          </button>
          <button
            type="button"
            class="px-3 py-1.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap"
            @click="rotateToken(ag.id)"
          >
            重新生成 Token
          </button>
          <button
            type="button"
            class="px-3 py-1.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium text-light-primary hover:bg-light-on-primary-container whitespace-nowrap"
            @click="appState.modals.bindAgentProjectId = ag.id"
          >
            申请接入项目
          </button>
          <button
            type="button"
            class="px-3 py-1.5 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[12px] font-medium whitespace-nowrap"
            @click="
              appState.modals.executionGrantAgentId = ag.id;
              appState.modals.executionGrant = true;
            "
          >
            配置执行授权
          </button>
        </div>
      </article>
    </div>
  </div>
</template>
