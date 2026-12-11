<script setup lang="ts">
import { computed, ref } from 'vue';
import AdminAndProfileModals from './components/modals/AdminAndProfileModals.vue';
import AgentAndGrantModals from './components/modals/AgentAndGrantModals.vue';
import GovernanceModals from './components/modals/GovernanceModals.vue';
import ProjectAndWorkModals from './components/modals/ProjectAndWorkModals.vue';
import RequirementAcceptanceModal from './components/modals/RequirementAcceptanceModal.vue';
import TaskDetailModal from './components/modals/TaskDetailModal.vue';
import {
  appState,
  canAccessPage,
  isAdmin,
  logout,
  navigateTo,
  refreshActiveView,
  roleDisplayLabel,
  selectProject,
  showToast,
} from './store/appStore';
import type { NavPageId } from './types';
import AgentCollaborationView from './views/AgentCollaborationView.vue';
import DependenciesView from './views/DependenciesView.vue';
import ExceptionsInboxView from './views/ExceptionsInboxView.vue';
import GovernanceView from './views/GovernanceView.vue';
import MyAgentsView from './views/MyAgentsView.vue';
import OverviewView from './views/OverviewView.vue';
import PortfolioView from './views/PortfolioView.vue';
import SignInView from './views/SignInView.vue';
import UsersAdminView from './views/UsersAdminView.vue';
import WorkKanbanView from './views/WorkKanbanView.vue';
import WorkPackagesView from './views/WorkPackagesView.vue';
import WorkbenchView from './views/WorkbenchView.vue';
import RequirementAnalysisView from './views/RequirementAnalysisView.vue';
import WorkflowExecutionView from './views/WorkflowExecutionView.vue';

const mobileNavOpen = ref(false);
const profileMenuOpen = ref(false);
const refreshing = ref(false);

interface NavGroup {
  label: string;
  items: Array<{ id: NavPageId; label: string; icon: string; badge?: number }>;
}

const navGroups = computed<NavGroup[]>(() => {
  const groups: NavGroup[] = [
    {
      label: '工作空间',
      items: [
        { id: 'overview', label: '项目总览', icon: 'dashboard' },
        { id: 'portfolio', label: '我的项目', icon: 'folder_open' },
        { id: 'workbench', label: '我的工作台', icon: 'terminal' },
        { id: 'agents', label: '我的 Agent', icon: 'smart_toy' },
      ],
    },
    {
      label: '协作与编排',
      items: [
        { id: 'work', label: '工作与看板', icon: 'view_kanban' },
        { id: 'requirement-analysis', label: '需求分析与评审', icon: 'fact_check' },
        { id: 'workflow-executions', label: 'Workflow 执行中心', icon: 'account_tree' },
        { id: 'collaboration', label: 'Agent 协作', icon: 'hub' },
        { id: 'packages', label: 'Work Package', icon: 'inventory_2' },
        { id: 'dependencies', label: '依赖关系', icon: 'account_tree' },
      ],
    },
    {
      label: '治理与质量',
      items: [
        ...(canAccessPage('governance') ? [{ id: 'governance' as NavPageId, label: '治理与门禁', icon: 'gavel' }] : []),
        {
          id: 'exceptions',
          label: '异常与收件箱',
          icon: 'notifications',
          badge: appState.unreadCount > 0 ? appState.unreadCount : undefined,
        },
      ],
    },
  ];
  if (isAdmin.value) {
    groups.push({
      label: '平台与系统',
      items: [{ id: 'users', label: '用户与租户', icon: 'manage_accounts' }],
    });
  }
  return groups;
});

const activePageLabel = computed(() => {
  for (const g of navGroups.value) {
    const found = g.items.find((x) => x.id === appState.activePage);
    if (found) return found.label;
  }
  return '控制台';
});

const searchPlaceholder = computed(() => {
  const map: Record<NavPageId, string> = {
    overview: '过滤最近任务…',
    portfolio: '搜索项目名称或 ID…',
    workbench: '过滤工作台任务、需求或 Agent…',
    agents: '搜索本地 Agent 或绑定项目…',
    work: '过滤任务或需求…',
    'requirement-analysis': '搜索需求分析记录…',
    'workflow-executions': '搜索 Workflow 执行实例…',
    collaboration: '搜索项目 Agent 或委派…',
    packages: '搜索 Work Package 或 Agent…',
    dependencies: '过滤依赖任务或前置 ID…',
    governance: '过滤风险、需求或审计日志…',
    exceptions: '过滤异常、委派或站内消息…',
    users: '搜索平台成员、角色或租户…',
  };
  return map[appState.activePage] || '全局筛选…';
});

function handleNav(id: NavPageId) {
  navigateTo(id);
  mobileNavOpen.value = false;
}

async function handleRefresh() {
  if (refreshing.value) return;
  refreshing.value = true;
  try {
    await refreshActiveView();
    showToast('当前视图数据已刷新', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '刷新失败', 'error');
  } finally {
    refreshing.value = false;
  }
}
</script>

<template>
  <!-- Boot State -->
  <div v-if="appState.booting" class="min-h-screen flex items-center justify-center bg-light-surface text-light-on-surface-variant text-[13px]">
    正在恢复 DAEP Control Plane 会话…
  </div>

  <!-- Unauthenticated State -->
  <SignInView v-else-if="!appState.me" />

  <!-- Authenticated Control Plane Shell -->
  <div v-else class="min-h-screen flex bg-light-surface text-light-on-surface">
    <!-- Desktop Sidebar (232px) -->
    <aside class="hidden lg:flex lg:w-[232px] lg:flex-col lg:fixed lg:inset-y-0 bg-light-surface-container-lowest border-r border-light-outline-variant z-30">
      <div class="h-14 px-4 border-b border-light-outline-variant flex items-center justify-between shrink-0">
        <div class="flex items-center gap-2.5">
          <img src="/logo/daep-mark.svg" alt="DAEP" class="w-7 h-7 object-contain shrink-0" />
          <div>
            <div class="text-[14px] font-semibold tracking-tight leading-none">DAEP</div>
            <div class="text-[11px] text-light-on-surface-variant font-mono mt-0.5">Control Plane v2</div>
          </div>
        </div>
      </div>

      <nav class="flex-1 overflow-y-auto px-3 py-4 space-y-5" aria-label="主导航">
        <div v-for="group in navGroups" :key="group.label" class="space-y-1">
          <p class="px-2.5 text-[11px] font-semibold uppercase tracking-wider text-light-outline">
            {{ group.label }}
          </p>
          <button
            v-for="item in group.items"
            :key="item.id"
            type="button"
            class="w-full flex items-center justify-between gap-2 px-2.5 h-9 rounded text-[13px] font-medium transition-colors"
            :class="
              appState.activePage === item.id
                ? 'bg-light-on-primary-container text-light-primary font-semibold'
                : 'text-light-on-surface-variant hover:bg-light-surface-container-low hover:text-light-on-surface'
            "
            @click="handleNav(item.id)"
          >
            <span class="flex items-center gap-2.5 min-w-0">
              <span class="material-symbols-outlined text-[18px] shrink-0" aria-hidden="true">{{ item.icon }}</span>
              <span class="truncate">{{ item.label }}</span>
            </span>
            <span
              v-if="item.badge"
              class="px-1.5 py-0.5 rounded-sm bg-light-error-container text-light-on-error-container text-[10px] font-mono tabular-nums"
            >
              {{ item.badge }}
            </span>
          </button>
        </div>
      </nav>

      <!-- Bottom Agent Ownership Summary Card -->
      <div class="p-3 border-t border-light-outline-variant bg-light-surface-container-low/40 shrink-0">
        <button
          type="button"
          class="w-full text-left p-2.5 rounded-lg border border-light-outline-variant bg-light-surface-container-lowest hover:bg-light-surface-container-low transition-colors space-y-2"
          @click="handleNav('agents')"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="inline-flex items-center gap-1.5 text-[12px] font-semibold text-light-on-surface">
              <span class="material-symbols-outlined text-[15px] text-light-primary" aria-hidden="true">smart_toy</span>
              <span>Agent 资产</span>
            </span>
            <span class="text-[11px] text-light-on-surface-variant truncate max-w-[100px]">{{ roleDisplayLabel }}</span>
          </div>
          <div class="flex items-center justify-between text-[11px] text-light-on-surface-variant font-mono tabular-nums">
            <span>名下: {{ appState.myAgents.length }}</span>
            <span>授权: {{ appState.myTaskGrants.filter((g) => g.status === 'AUTHORIZED' || g.status === 'ACCEPTED').length }}</span>
          </div>
        </button>
      </div>
    </aside>

    <!-- Mobile Drawer -->
    <div v-if="mobileNavOpen" class="fixed inset-0 z-40 lg:hidden flex">
      <div class="fixed inset-0 bg-light-on-surface/45" @click="mobileNavOpen = false" />
      <aside class="relative w-[240px] max-w-[80vw] bg-light-surface-container-lowest border-r border-light-outline-variant flex flex-col z-10">
        <div class="h-14 px-4 border-b border-light-outline-variant flex items-center justify-between">
          <div class="flex items-center gap-2.5">
            <img src="/logo/daep-mark.svg" alt="DAEP" class="w-7 h-7 object-contain shrink-0" />
            <span class="font-semibold text-[14px]">DAEP Control Plane</span>
          </div>
          <button type="button" aria-label="关闭菜单" class="p-1" @click="mobileNavOpen = false">
            <span class="material-symbols-outlined text-[20px]">close</span>
          </button>
        </div>
        <nav class="flex-1 overflow-y-auto px-3 py-4 space-y-5">
          <div v-for="group in navGroups" :key="group.label" class="space-y-1">
            <p class="px-2.5 text-[11px] font-semibold uppercase tracking-wider text-light-outline">
              {{ group.label }}
            </p>
            <button
              v-for="item in group.items"
              :key="item.id"
              type="button"
              class="w-full flex items-center justify-between gap-2 px-2.5 h-9 rounded text-[13px] font-medium"
              :class="appState.activePage === item.id ? 'bg-light-on-primary-container text-light-primary' : 'text-light-on-surface-variant'"
              @click="handleNav(item.id)"
            >
              <span class="flex items-center gap-2.5">
                <span class="material-symbols-outlined text-[18px]">{{ item.icon }}</span>
                <span>{{ item.label }}</span>
              </span>
              <span v-if="item.badge" class="px-1.5 py-0.5 rounded-sm bg-light-error-container text-light-on-error-container text-[10px] font-mono">
                {{ item.badge }}
              </span>
            </button>
          </div>
        </nav>

        <!-- Bottom Agent Ownership Summary Card (Mobile) -->
        <div class="p-3 border-t border-light-outline-variant bg-light-surface-container-low/40 shrink-0">
          <button
            type="button"
            class="w-full text-left p-2.5 rounded-lg border border-light-outline-variant bg-light-surface-container-lowest hover:bg-light-surface-container-low transition-colors space-y-2"
            @click="handleNav('agents')"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="inline-flex items-center gap-1.5 text-[12px] font-semibold text-light-on-surface">
                <span class="material-symbols-outlined text-[15px] text-light-primary" aria-hidden="true">smart_toy</span>
                <span>Agent 资产</span>
              </span>
              <span class="text-[11px] text-light-on-surface-variant truncate max-w-[100px]">{{ roleDisplayLabel }}</span>
            </div>
            <div class="flex items-center justify-between text-[11px] text-light-on-surface-variant font-mono tabular-nums">
              <span>名下: {{ appState.myAgents.length }}</span>
              <span>授权: {{ appState.myTaskGrants.filter((g) => g.status === 'AUTHORIZED' || g.status === 'ACCEPTED').length }}</span>
            </div>
          </button>
        </div>
      </aside>
    </div>

    <!-- Main Content Area -->
    <div class="flex-1 lg:pl-[232px] flex flex-col min-w-0">
      <!-- Top Bar (56px) -->
      <header class="sticky top-0 z-20 h-14 bg-light-surface-container-lowest border-b border-light-outline-variant px-3 sm:px-4 lg:px-6 flex items-center justify-between gap-2 sm:gap-3">
        <div class="flex items-center gap-2 sm:gap-3 min-w-0">
          <button
            type="button"
            aria-label="打开导航菜单"
            class="lg:hidden inline-flex items-center justify-center w-9 h-9 rounded border border-light-outline-variant shrink-0"
            @click="mobileNavOpen = true"
          >
            <span class="material-symbols-outlined text-[20px]">menu</span>
          </button>

          <!-- Project Switcher -->
          <div class="flex items-center gap-2 min-w-0">
            <select
              :value="appState.selectedProjectId"
              aria-label="切换当前项目"
              class="h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-low/60 text-[13px] font-medium max-w-[120px] sm:max-w-[200px] md:max-w-[260px] truncate"
              @change="selectProject(($event.target as HTMLSelectElement).value)"
            >
              <option v-if="!appState.projects.length" value="">暂无项目</option>
              <option v-for="p in appState.projects" :key="p.id" :value="p.id">
                {{ p.name }}{{ p.status === 'CLOSED' ? ' (已关闭)' : '' }}
              </option>
            </select>
            <span class="hidden md:inline text-light-outline-variant">/</span>
            <span class="hidden md:inline text-[13px] text-light-on-surface-variant truncate">{{ activePageLabel }}</span>
          </div>
        </div>

        <div class="flex items-center gap-1.5 sm:gap-2 min-w-0">
          <div class="relative flex-1 min-w-[110px] max-w-[170px] sm:max-w-none sm:flex-initial">
            <span class="material-symbols-outlined text-[16px] text-light-outline absolute left-2.5 top-2 pointer-events-none" aria-hidden="true">search</span>
            <input
              v-model="appState.searchQuery"
              type="text"
              :placeholder="searchPlaceholder"
              aria-label="全局搜索过滤"
              class="h-8 pl-8 pr-7 rounded border border-light-outline-variant bg-light-surface-container-low/50 text-[12px] w-full sm:w-48 md:w-52 md:focus:w-64 transition-all focus:outline-none focus:border-light-primary"
            />
            <button
              v-if="appState.searchQuery"
              type="button"
              aria-label="清空搜索"
              class="absolute right-1.5 top-1.5 w-5 h-5 rounded flex items-center justify-center text-light-outline hover:text-light-on-surface"
              @click="appState.searchQuery = ''"
            >
              <span class="material-symbols-outlined text-[14px]">close</span>
            </button>
          </div>

          <button
            type="button"
            aria-label="刷新当前视图数据"
            :disabled="refreshing"
            class="inline-flex items-center justify-center w-8 h-8 rounded border border-light-outline-variant bg-light-surface-container-lowest text-light-on-surface-variant hover:text-light-on-surface hover:bg-light-surface-container-low disabled:opacity-60 shrink-0"
            @click="handleRefresh"
          >
            <span class="material-symbols-outlined text-[17px]" :class="refreshing ? 'animate-spin' : ''">refresh</span>
          </button>

          <button
            type="button"
            aria-label="打开消息收件箱"
            class="relative inline-flex items-center justify-center w-8 h-8 rounded border border-light-outline-variant bg-light-surface-container-lowest text-light-on-surface-variant hover:text-light-on-surface hover:bg-light-surface-container-low shrink-0"
            @click="navigateTo('exceptions')"
          >
            <span class="material-symbols-outlined text-[17px]">mail</span>
            <span
              v-if="appState.unreadCount > 0"
              class="absolute -top-1 -right-1 min-w-[16px] h-4 px-1 rounded-sm bg-light-error text-light-on-error text-[10px] font-mono leading-4 text-center"
            >
              {{ appState.unreadCount }}
            </span>
          </button>

          <div class="relative shrink-0">
            <button
              type="button"
              class="h-8 pl-1.5 pr-2 sm:pr-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium flex items-center gap-1.5 sm:gap-2 hover:bg-light-surface-container-low"
              @click="profileMenuOpen = !profileMenuOpen"
            >
              <span class="w-5 h-5 rounded bg-light-secondary-container text-light-on-secondary-container flex items-center justify-center text-[11px] font-semibold shrink-0">
                {{ appState.me.name.slice(0, 1).toUpperCase() }}
              </span>
              <span class="hidden sm:inline max-w-[96px] truncate">{{ appState.me.name }}</span>
              <span class="material-symbols-outlined text-[15px] text-light-on-surface-variant">expand_more</span>
            </button>
            <div
              v-if="profileMenuOpen"
              class="absolute right-0 mt-1.5 w-52 rounded-lg border border-light-outline-variant bg-light-surface-container-lowest py-1 z-40"
              @mouseleave="profileMenuOpen = false"
            >
              <div class="px-3 py-2 border-b border-light-outline-variant">
                <p class="text-[13px] font-semibold text-light-on-surface truncate">{{ appState.me.name }}</p>
                <p class="text-[11px] text-light-on-surface-variant truncate mt-0.5">
                  {{ roleDisplayLabel }}<span v-if="appState.me.username" class="font-mono"> · @{{ appState.me.username }}</span>
                </p>
              </div>
              <button
                type="button"
                class="w-full text-left px-3 py-2 text-[12px] hover:bg-light-surface-container-low flex items-center gap-2"
                @click="profileMenuOpen = false; appState.modals.profile = true"
              >
                <span class="material-symbols-outlined text-[15px] text-light-on-surface-variant" aria-hidden="true">person</span>
                <span>个人资料与密码</span>
              </button>
              <button
                type="button"
                class="w-full text-left px-3 py-2 text-[12px] text-light-error hover:bg-light-error-container/40 flex items-center gap-2"
                @click="profileMenuOpen = false; logout()"
              >
                <span class="material-symbols-outlined text-[15px]" aria-hidden="true">logout</span>
                <span>退出登录</span>
              </button>
            </div>
          </div>
        </div>
      </header>

      <!-- Workspace Canvas -->
      <main class="flex-1 p-4 sm:p-6 max-w-[1440px] w-full mx-auto">
        <OverviewView v-if="appState.activePage === 'overview'" />
        <PortfolioView v-else-if="appState.activePage === 'portfolio'" />
        <WorkbenchView v-else-if="appState.activePage === 'workbench'" />
        <MyAgentsView v-else-if="appState.activePage === 'agents'" />
        <WorkKanbanView v-else-if="appState.activePage === 'work'" />
        <RequirementAnalysisView v-else-if="appState.activePage === 'requirement-analysis'" />
        <WorkflowExecutionView v-else-if="appState.activePage === 'workflow-executions'" />
        <AgentCollaborationView v-else-if="appState.activePage === 'collaboration'" />
        <WorkPackagesView v-else-if="appState.activePage === 'packages'" />
        <DependenciesView v-else-if="appState.activePage === 'dependencies'" />
        <GovernanceView v-else-if="appState.activePage === 'governance'" />
        <ExceptionsInboxView v-else-if="appState.activePage === 'exceptions'" />
        <UsersAdminView v-else-if="appState.activePage === 'users'" />
      </main>
    </div>

    <!-- All Modals -->
    <TaskDetailModal />
    <RequirementAcceptanceModal />
    <ProjectAndWorkModals />
    <GovernanceModals />
    <AgentAndGrantModals />
    <AdminAndProfileModals />

    <!-- Toast Banner -->
    <div
      v-if="appState.toast.visible"
      role="status"
      class="fixed bottom-5 right-5 z-50 px-4 py-2.5 rounded-lg border text-[13px] font-medium"
      :class="
        appState.toast.tone === 'error'
          ? 'bg-light-error-container text-light-on-error-container border-light-error/30'
          : appState.toast.tone === 'success'
            ? 'bg-success-container text-on-success-container border-success/30'
            : 'bg-light-inverse-surface text-light-inverse-on-surface border-light-outline'
      "
    >
      {{ appState.toast.message }}
    </div>
  </div>
</template>
