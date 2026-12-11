<script setup lang="ts">
import { computed, ref } from 'vue';
import { formatTime, taskStatusMeta } from '../api';
import StatusTag from '../components/StatusTag.vue';
import {
  appState,
  currentProject,
  currentProjectRole,
  currentWorkFunction,
  isManager,
  isProjectClosed,
  navigateTo,
  roleDisplayLabel,
} from '../store/appStore';

type RoleLens = 'auto' | 'manager' | 'product' | 'developer' | 'tester' | 'reviewer';
const selectedRoleView = ref<RoleLens>('auto');

const effectiveRole = computed<Exclude<RoleLens, 'auto'>>(() => {
  if (selectedRoleView.value !== 'auto') return selectedRoleView.value;
  if (isManager.value) return 'manager';
  if (currentProjectRole.value === 'reviewer') return 'reviewer';
  if (currentWorkFunction.value === 'product') return 'product';
  if (currentWorkFunction.value === 'tester') return 'tester';
  return 'developer';
});

const roleLensLabel = computed(() => {
  const map: Record<Exclude<RoleLens, 'auto'>, string> = {
    manager: '项目管理视角 · 聚焦卡点、待审与未认领任务',
    product: '产品交付视角 · 聚焦需求拆解与验收标准达成',
    developer: '研发执行视角 · 聚焦指派给我的待办与在研任务',
    tester: '测试验证视角 · 聚焦待验证任务与未闭环质量风险',
    reviewer: '质量审核视角 · 聚焦待评审放行任务与 Work Package',
  };
  return map[effectiveRole.value];
});

const queryText = computed(() => appState.searchQuery.trim().toLowerCase());

const myAssignedTasks = computed(() =>
  appState.tasks.filter((t) => (t.assignees || []).some((a) => a.id === appState.me?.id))
);

const riskTaskIds = computed(() => {
  const set = new Set<string>();
  for (const r of appState.qualityRisks) {
    if (r.task_id && ['OPEN', 'IN_PROGRESS'].includes(r.status)) {
      set.add(r.task_id);
    }
  }
  return set;
});

const focusTasks = computed(() => {
  let list = appState.tasks;
  if (effectiveRole.value === 'manager') {
    list = appState.tasks.filter(
      (t) =>
        ['BLOCKED', 'REVIEW', 'IN_PROGRESS'].includes(t.status) ||
        !(t.assignees || []).length
    );
  } else if (effectiveRole.value === 'reviewer') {
    list = appState.tasks.filter((t) => t.status === 'REVIEW');
  } else if (effectiveRole.value === 'tester') {
    list = appState.tasks.filter(
      (t) => ['REVIEW', 'BLOCKED'].includes(t.status) || riskTaskIds.value.has(t.id)
    );
  } else if (effectiveRole.value === 'developer') {
    const mine = myAssignedTasks.value.filter((t) => t.status !== 'DONE');
    list = mine.length ? mine : myAssignedTasks.value;
  }

  if (!queryText.value) return list;
  return list.filter(
    (t) =>
      t.title.toLowerCase().includes(queryText.value) ||
      t.id.toLowerCase().includes(queryText.value)
  );
});

const focusRequirements = computed(() => {
  if (!queryText.value) return appState.requirements;
  return appState.requirements.filter(
    (r) =>
      r.title.toLowerCase().includes(queryText.value) ||
      r.id.toLowerCase().includes(queryText.value)
  );
});

const filteredMyAgents = computed(() => {
  if (!queryText.value) return appState.myAgents;
  return appState.myAgents.filter(
    (ag) =>
      ag.name.toLowerCase().includes(queryText.value) ||
      ag.id.toLowerCase().includes(queryText.value)
  );
});

function filterActiveGrants(grants: typeof appState.myTaskGrants) {
  const list = grants.filter((g) => ['AUTHORIZED', 'ACCEPTED'].includes(g.status));
  if (!queryText.value) return list;
  return list.filter(
    (g) =>
      (g.agent_name || g.agent_id).toLowerCase().includes(queryText.value) ||
      (g.task_title || g.task_id).toLowerCase().includes(queryText.value)
  );
}

const activeExecutionGrants = computed(() => filterActiveGrants(appState.myTaskGrants));
const issuedExecutionGrants = computed(() => filterActiveGrants(appState.myIssuedTaskGrants));

const reviewPackagesCount = computed(() =>
  appState.workHealthItems.filter((wp) => wp.task_status === 'REVIEW' || wp.risk_state === 'IN_REVIEW').length
);
</script>

<template>
  <div class="flex flex-col gap-6">
    <!-- Header & Role Switcher Tabs -->
    <header class="flex flex-col lg:flex-row lg:items-end justify-between gap-4">
      <div class="flex flex-col gap-1">
        <h1 class="text-[24px] leading-[32px] font-semibold text-light-on-surface">
          我的工作台 · {{ appState.me?.name || '成员' }}
        </h1>
        <p class="text-[14px] text-light-on-surface-variant">
          当前身份：{{ roleDisplayLabel }} · 项目：{{ currentProject?.name || '未选择项目' }}
        </p>
      </div>

      <div class="inline-flex flex-wrap items-center gap-1 p-1 rounded bg-light-surface-container-low border border-light-outline-variant">
        <button
          v-for="tab in ([
            ['auto', '当前视角'],
            ['manager', '项目管理'],
            ['product', '产品'],
            ['developer', '开发'],
            ['tester', '测试'],
            ['reviewer', '审核'],
          ] as const)"
          :key="tab[0]"
          type="button"
          class="px-3 py-1.5 rounded-sm text-[12px] font-medium transition-colors duration-100 whitespace-nowrap"
          :class="selectedRoleView === tab[0] ? 'bg-light-surface-container-lowest text-light-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
          @click="selectedRoleView = tab[0]"
        >
          {{ tab[1] }}
        </button>
      </div>
    </header>

    <!-- Role KPI Strip -->
    <section class="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
      <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-1">
        <span class="text-[13px] text-light-on-surface-variant">指派给我的任务</span>
        <span class="text-[26px] font-semibold text-light-on-surface tabular-nums">{{ myAssignedTasks.length }}</span>
        <span class="text-[12px] text-light-on-surface-variant">当前项目任务总数 {{ appState.tasks.length }}</span>
      </div>
      <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-1">
        <span class="text-[13px] text-light-on-surface-variant">待审核 / 需协调</span>
        <span class="text-[26px] font-semibold text-light-on-surface tabular-nums">
          {{ appState.tasks.filter((t) => t.status === 'REVIEW' || t.status === 'BLOCKED').length }}
        </span>
        <span class="text-[12px] text-light-on-surface-variant">
          含待审工作包 {{ reviewPackagesCount }} 个 · 开放风险 {{ riskTaskIds.size }} 项
        </span>
      </div>
      <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-1">
        <span class="text-[13px] text-light-on-surface-variant">我的本地 Agent</span>
        <span class="text-[26px] font-semibold text-light-on-surface tabular-nums">{{ appState.myAgents.length }}</span>
        <span class="text-[12px] text-light-on-surface-variant">
          活跃身份 {{ appState.myAgents.filter((a) => a.status === 'ACTIVE').length }} 个
        </span>
      </div>
      <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-1">
        <span class="text-[13px] text-light-on-surface-variant">有效 Execution Grant</span>
        <span class="text-[26px] font-semibold text-light-on-surface tabular-nums">{{ activeExecutionGrants.length }}</span>
        <span class="text-[12px] text-light-on-surface-variant">含协作授权 {{ appState.myCollaborationGrants.length }} 条</span>
      </div>
    </section>

    <div class="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
      <!-- Left 7 Cols: Role-specific Focus Queue -->
      <section class="xl:col-span-7 bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
        <header class="px-5 py-4 border-b border-light-outline-variant flex items-center justify-between gap-3">
          <div>
            <h2 class="text-[18px] font-semibold text-light-on-surface">
              {{ effectiveRole === 'product' ? '需求交付与验收队列' : effectiveRole === 'reviewer' ? '待审核放行队列' : effectiveRole === 'tester' ? '验证与质量风险队列' : effectiveRole === 'manager' ? '项目异常与关键任务' : '我的开发执行队列' }}
            </h2>
            <p class="text-[13px] text-light-on-surface-variant">{{ roleLensLabel }}</p>
          </div>
          <button
            type="button"
            class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap"
            @click="navigateTo(effectiveRole === 'reviewer' ? 'packages' : 'work')"
          >
            {{ effectiveRole === 'reviewer' ? '查看 Work Package' : '打开看板' }}
          </button>
        </header>

        <!-- Product Lens: Requirements & Acceptance -->
        <template v-if="effectiveRole === 'product'">
          <div v-if="!focusRequirements.length" class="p-8 text-center text-[14px] text-light-on-surface-variant">
            {{ queryText ? '没有匹配的需求条目。' : '当前项目暂无需求；可在“工作与看板”中创建结构化需求。' }}
          </div>
          <div v-else class="divide-y divide-light-outline-variant">
            <div
              v-for="req in focusRequirements"
              :key="req.id"
              class="px-5 py-3.5 flex items-center justify-between gap-4 hover:bg-light-surface-container-low cursor-pointer transition-colors duration-100"
              @click="appState.activeRequirementId = req.id"
            >
              <div class="min-w-0 flex flex-col gap-1">
                <div class="text-[14px] font-medium text-light-on-surface truncate">{{ req.title }}</div>
                <div class="text-[12px] text-light-on-surface-variant flex items-center gap-2">
                  <span class="font-mono">{{ req.id }}</span>
                  <span aria-hidden="true">·</span>
                  <span class="tabular-nums">验收标准 {{ req.acceptance_criteria.length }} 条</span>
                  <span aria-hidden="true">·</span>
                  <span class="tabular-nums">关联任务 {{ appState.tasks.filter((t) => t.requirement_id === req.id).length }} 个</span>
                </div>
              </div>
              <StatusTag
                :label="req.status === 'ACCEPTED' ? '已验收' : req.status === 'REJECTED' ? '已退回' : '交付中'"
                :tone="req.status === 'ACCEPTED' ? 'success' : req.status === 'REJECTED' ? 'error' : 'primary'"
                :icon="req.status === 'ACCEPTED' ? 'verified' : req.status === 'REJECTED' ? 'cancel' : 'schedule'"
              />
            </div>
          </div>
        </template>

        <!-- Other Role Lenses: Tailored Task Queues -->
        <template v-else>
          <div v-if="!focusTasks.length" class="p-8 text-center text-[14px] text-light-on-surface-variant">
            {{
              effectiveRole === 'reviewer'
                ? '当前没有待审核（REVIEW）状态的任务。'
                : effectiveRole === 'tester'
                  ? '当前没有待验证或关联开放质量风险的任务。'
                  : '当前视角下暂无匹配任务。前往“工作与看板”查看项目全部任务。'
            }}
          </div>
          <div v-else class="divide-y divide-light-outline-variant">
            <div
              v-for="t in focusTasks"
              :key="t.id"
              class="px-5 py-3.5 flex items-center justify-between gap-4 hover:bg-light-surface-container-low cursor-pointer transition-colors duration-100"
              @click="appState.activeTaskId = t.id"
            >
              <div class="min-w-0 flex flex-col gap-1">
                <div class="flex items-center gap-2">
                  <span class="text-[14px] font-medium text-light-on-surface truncate">{{ t.title }}</span>
                  <StatusTag
                    v-if="effectiveRole === 'manager' && !(t.assignees || []).length"
                    label="未认领"
                    tone="warning"
                  />
                  <StatusTag
                    v-if="effectiveRole === 'tester' && riskTaskIds.has(t.id)"
                    label="存在质量风险"
                    tone="error"
                  />
                </div>
                <div class="text-[12px] text-light-on-surface-variant flex items-center gap-2">
                  <span class="font-mono">{{ t.id }}</span>
                  <span aria-hidden="true">·</span>
                  <span class="tabular-nums">进度 {{ t.progress }}%</span>
                  <span aria-hidden="true">·</span>
                  <span class="font-mono tabular-nums">{{ formatTime(t.updated_at) }}</span>
                </div>
              </div>
              <StatusTag
                :label="taskStatusMeta(t.status, appState.workflow?.stages).label"
                :tone="taskStatusMeta(t.status, appState.workflow?.stages).tone"
                :icon="taskStatusMeta(t.status, appState.workflow?.stages).icon"
              />
            </div>
          </div>
        </template>
      </section>

      <!-- Right 5 Cols: Local Agents & Grants -->
      <div class="xl:col-span-5 flex flex-col gap-6">
        <!-- My Local Agents & MCP Credentials -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
          <header class="flex items-center justify-between gap-2">
            <div>
              <h2 class="text-[18px] font-semibold text-light-on-surface">我的本地 Agent 与 MCP 凭证</h2>
              <p class="text-[12px] text-light-on-surface-variant">管理个人 Agent 身份、一次性 Token 与项目绑定</p>
            </div>
            <button
              type="button"
              class="px-3 py-1.5 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[12px] font-medium whitespace-nowrap shrink-0"
              @click="navigateTo('agents')"
            >
              管理全部 Agent
            </button>
          </header>

          <div v-if="!filteredMyAgents.length" class="p-4 rounded bg-light-surface-container-low border border-light-outline-variant flex flex-col gap-2">
            <p class="text-[13px] text-light-on-surface-variant">
              {{ queryText ? '没有匹配的本地 Agent。' : '你尚未创建本地 Agent 身份。' }}
            </p>
            <button
              v-if="!queryText"
              type="button"
              class="self-start px-3 py-1.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium text-light-primary hover:bg-light-on-primary-container"
              @click="appState.modals.createAgent = true"
            >
              创建 Agent 并获取 MCP Token
            </button>
          </div>
          <div v-else class="flex flex-col gap-2.5">
            <div
              v-for="ag in filteredMyAgents.slice(0, 4)"
              :key="ag.id"
              class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low flex items-center justify-between gap-3"
            >
              <div class="min-w-0">
                <div class="text-[14px] font-medium text-light-on-surface truncate">{{ ag.name }}</div>
                <div class="text-[12px] text-light-on-surface-variant font-mono truncate">
                  {{ ag.id }} · 绑定 {{ ag.projects.length }} 项目
                </div>
              </div>
              <div class="flex items-center gap-2 shrink-0">
                <StatusTag
                  :label="ag.status === 'ACTIVE' ? '可用' : '已停用'"
                  :tone="ag.status === 'ACTIVE' ? 'success' : 'neutral'"
                />
                <button
                  type="button"
                  class="px-2.5 py-1 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] text-light-on-surface hover:bg-light-surface-container"
                  @click="appState.modals.agentDetailId = ag.id"
                >
                  管理
                </button>
              </div>
            </div>
          </div>
        </section>

        <!-- Execution Grant: three identities are intentionally separated -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-5">
          <header class="flex items-center justify-between gap-2">
            <div>
              <h2 class="text-[18px] font-semibold text-light-on-surface">Execution Grant 授权关系</h2>
              <p class="text-[12px] text-light-on-surface-variant">Agent 所有人、任务负责人、Agent 三个身份分别承担管理、签发与执行职责</p>
            </div>
            <button
              v-if="!isProjectClosed"
              type="button"
              class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap shrink-0"
              @click="appState.modals.executionGrant = true"
            >
              签发授权
            </button>
          </header>

          <div class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low text-[12px] text-light-on-surface-variant">
            <span class="font-medium text-light-on-surface">关系模型：</span>
            Agent Owner 管理 Agent 身份与安全撤销；
            Task Assignee / Grant Issuer 为自己负责的任务签发执行权限；
            Agent 接受后，以自身 Agent Token 执行 Scope 内动作。
          </div>

          <div>
            <div class="flex items-center justify-between mb-2">
              <h3 class="text-[13px] font-semibold text-light-on-surface">我的 Agent 获得的授权</h3>
              <span class="text-[11px] text-light-on-surface-variant">Owner 视角 · {{ activeExecutionGrants.length }} 条</span>
            </div>
            <div v-if="!activeExecutionGrants.length" class="text-[13px] text-light-on-surface-variant py-2">
              {{ queryText ? '无匹配的生效授权。' : '我的 Agent 暂无生效中的任务执行授权。' }}
            </div>
            <div v-else class="flex flex-col gap-2.5">
              <div
                v-for="g in activeExecutionGrants.slice(0, 5)"
                :key="g.id"
                class="p-3 rounded border border-light-outline-variant flex items-center justify-between gap-3"
              >
                <div class="min-w-0">
                  <div class="text-[13px] font-medium text-light-on-surface truncate">
                    {{ g.agent_name || g.agent_id }} → {{ g.task_title || g.task_id }}
                  </div>
                  <div class="text-[12px] text-light-on-surface-variant font-mono truncate">
                    Scope：{{ g.scope.join(', ') || '未声明' }}
                  </div>
                </div>
                <StatusTag
                  :label="g.status === 'ACCEPTED' ? '已生效' : '待接受'"
                  :tone="g.status === 'ACCEPTED' ? 'success' : 'warning'"
                />
              </div>
            </div>
          </div>

          <div class="pt-4 border-t border-light-outline-variant">
            <div class="flex items-center justify-between mb-2">
              <h3 class="text-[13px] font-semibold text-light-on-surface">我签发的授权</h3>
              <span class="text-[11px] text-light-on-surface-variant">Issuer 视角 · {{ issuedExecutionGrants.length }} 条</span>
            </div>
            <div v-if="!issuedExecutionGrants.length" class="text-[13px] text-light-on-surface-variant py-2">
              {{ queryText ? '无匹配的生效授权。' : '我尚未签发生效中的任务执行授权。' }}
            </div>
            <div v-else class="flex flex-col gap-2.5">
              <div
                v-for="g in issuedExecutionGrants.slice(0, 5)"
                :key="g.id"
                class="p-3 rounded border border-light-outline-variant flex items-center justify-between gap-3"
              >
                <div class="min-w-0">
                  <div class="text-[13px] font-medium text-light-on-surface truncate">
                    {{ g.agent_name || g.agent_id }} → {{ g.task_title || g.task_id }}
                  </div>
                  <div class="text-[12px] text-light-on-surface-variant truncate">
                    Agent Owner：{{ g.owner_name || g.owner_member_id }}
                    · Scope：{{ g.scope.join(', ') || '未声明' }}
                  </div>
                </div>
                <StatusTag
                  :label="g.status === 'ACCEPTED' ? '已生效' : '待接受'"
                  :tone="g.status === 'ACCEPTED' ? 'success' : 'warning'"
                />
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>
