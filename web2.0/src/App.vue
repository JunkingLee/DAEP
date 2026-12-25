<script setup lang="ts">
import { webBuild } from './webBuild';
import { computed, defineAsyncComponent, ref, onMounted, onUnmounted, nextTick, watch } from 'vue';
import StartupStatus from './components/StartupStatus.vue';
import AdminAndProfileModals from './components/modals/AdminAndProfileModals.vue';
import AgentAndGrantModals from './components/modals/AgentAndGrantModals.vue';
import GovernanceModals from './components/modals/GovernanceModals.vue';
import ProjectAndWorkModals from './components/modals/ProjectAndWorkModals.vue';
import RequirementAcceptanceModal from './components/modals/RequirementAcceptanceModal.vue';
import DeliveryEvidenceMap from './components/DeliveryEvidenceMap.vue';
import TaskDetailModal from './components/modals/TaskDetailModal.vue';
import {
  appState,
  canAccessPage,
  chooseProject,
  clearSession,
  isAdmin,
  logout,
  navigateTo,
  refreshActiveView,
  restoreSession,
  roleDisplayLabel,
  showToast,
  dismissToast,
  type StartupSection,
} from './store/appStore';
import './studio.css';
import type { NavPageId } from './types';
const AgentCollaborationView = defineAsyncComponent(() => import('./views/AgentCollaborationView.vue'));
const DependenciesView = defineAsyncComponent(() => import('./views/DependenciesView.vue'));
const ExceptionsInboxView = defineAsyncComponent(() => import('./views/ExceptionsInboxView.vue'));
const GovernanceView = defineAsyncComponent(() => import('./views/GovernanceView.vue'));
const MyAgentsView = defineAsyncComponent(() => import('./views/MyAgentsView.vue'));
import OverviewView from './views/OverviewView.vue';
const PortfolioView = defineAsyncComponent(() => import('./views/PortfolioView.vue'));
import SignInView from './views/SignInView.vue';
const UsersAdminView = defineAsyncComponent(() => import('./views/UsersAdminView.vue'));
const WorkKanbanView = defineAsyncComponent(() => import('./views/WorkKanbanView.vue'));
const WorkPackagesView = defineAsyncComponent(() => import('./views/WorkPackagesView.vue'));
const WorkbenchView = defineAsyncComponent(() => import('./views/WorkbenchView.vue'));
const RequirementAnalysisView = defineAsyncComponent(() => import('./views/RequirementAnalysisView.vue'));
const WorkflowExecutionView = defineAsyncComponent(() => import('./views/WorkflowExecutionView.vue'));

const shortcutLabel = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘ K' : 'Ctrl K';
const launcher = ref<HTMLDialogElement>();
const query = ref('');
const cursor = ref(0);
const matches = computed(() => {
  const pages = navGroups.value.flatMap(group => group.items.map(item => ({
    label: item.label, icon: item.icon, group: group.label, go: () => handleNav(item.id),
  })));
  const projects = appState.projects.map(project => ({
    label: project.name, icon: 'folder', group: '项目', go: () => chooseProject(project.id),
  }));
  const term = query.value.trim().toLowerCase();
  const tasks = appState.tasks.map(task => ({
    label: task.title, icon: 'task_alt', group: '任务', go: () => { appState.activeTaskId = task.id; },
  }));
  return [...pages, ...projects, ...tasks].filter(item => item.label.toLowerCase().includes(term));
});
function openLauncher() {
  if (!appState.me || document.querySelector('[aria-modal="true"]')) return;
  query.value = '';
  cursor.value = 0;
  profileMenuOpen.value = false;
  launcher.value?.showModal();
  nextTick(() => launcher.value?.querySelector('input')?.focus());
}
function moveCursor(delta: number) {
  const count = matches.value.length;
  if (!count) return;
  cursor.value = (cursor.value + delta + count) % count;
  nextTick(() => launcher.value?.querySelector('[aria-selected="true"]')?.scrollIntoView({block:'nearest'}));
}
function choose(index: number) {
  const item = matches.value[index];
  if (!item) return;
  launcher.value?.close();
  item.go();
}
function shortcut(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    profileMenuOpen.value = false;
    moreOpen.value = false;
  }
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k' && appState.me) {
    event.preventDefault();
    if (launcher.value?.open) launcher.value.close();
    else openLauncher();
  }
}
// Only route to the shell here; Workbench verifies identity and the linked object.
function routeHandoff() {
  if (location.hash.startsWith('#handoff?') && appState.me && appState.activePage !== 'workbench') navigateTo('workbench');
}
onMounted(() => { window.addEventListener('keydown', shortcut); window.addEventListener('hashchange', routeHandoff); routeHandoff(); });
onUnmounted(() => { window.removeEventListener('keydown', shortcut); window.removeEventListener('hashchange', routeHandoff); });
watch(() => appState.me?.id, routeHandoff);
watch(() => appState.activePage, () => window.scrollTo(0,0));


const profileMenuOpen = ref(false);
const moreOpen = ref(false);
const shortNames: Partial<Record<NavPageId,string>> = {
  overview:'总览', work:'交付', 'requirement-analysis':'需求', governance:'治理', packages:'工作包',
};
const refreshing = ref(false);
watch(() => appState.authSessionSeq, () => {
  profileMenuOpen.value = false;
  moreOpen.value = false;
  refreshing.value = false;
  launcher.value?.close();
});

const sectionLabels: Record<StartupSection, string> = {
  projects: '项目列表', projectWork: '项目成员、需求和任务', projectAgents: '项目协作数据',
  overview: '项目概览', governance: '项目治理数据', coordination: '异常协调数据',
  agents: '个人 Agent 与授权', inbox: '通知', delivery: '通知投递记录', notificationAudit: '通知审计',
  preferences: '通知偏好', templates: '工作流模板', users: '平台成员', tenants: '租户',
};
const pageRequirements = computed<StartupSection[]>(() => {
  const page = appState.activePage;
  if (page === 'users') return ['users', 'tenants'];
  if (page === 'agents') return ['agents'];
  if (page === 'portfolio') return ['projects'];
  if (page === 'workbench' || page === 'exceptions') return [];
  if (!appState.selectedProjectId) return ['projects'];
  if (page === 'overview') return ['projectWork', 'overview'];
  if (page === 'governance') return ['projectWork', 'governance'];
  if (page === 'collaboration') return ['projectWork', 'projectAgents'];
  return ['projectWork'];
});
const pageBlocked = computed(() => pageRequirements.value.some(key => appState.startup[key] !== 'ready'));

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

const destinations = [
  {id:'workbench', label:'工作台', icon:'space_dashboard'},
  {id:'overview', label:'项目', icon:'folder_open'},
  {id:'agents', label:'Agent', icon:'auto_awesome'},
  {id:'exceptions', label:'收件箱', icon:'inbox'},
] as const;
const sections: Partial<Record<NavPageId, NavPageId[]>> = {
  overview: ['overview','work','requirement-analysis','packages','dependencies','workflow-executions','governance','portfolio'],
  agents: ['agents','collaboration'],
};
const section = computed(() => destinations.find(d =>
  d.id === appState.activePage || sections[d.id]?.includes(appState.activePage))?.id);
const subnav = computed(() => {
  const pages = navGroups.value.flatMap(g => g.items);
  return (section.value && sections[section.value] || []).flatMap(id => pages.filter(item => item.id === id));
});

const projectMain = computed(()=>['overview','requirement-analysis','work','governance'].flatMap(id=>subnav.value.filter(x=>x.id===id)));
const deliveryPages:NavPageId[]=['work','packages','dependencies','workflow-executions'];
function requirementsList() {
  appState.workViewTab='requirements';
  handleNav('work');
}
const projectGroup=computed(()=>appState.activePage==='work' && appState.workViewTab==='requirements'?'requirement-analysis':
  deliveryPages.includes(appState.activePage)?'work':appState.activePage);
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
  moreOpen.value = false;
  navigateTo(id);
  profileMenuOpen.value = false;
}

async function handleRefresh() {
  if (refreshing.value) return;
  refreshing.value = true;
  const session = appState.authSessionSeq;
  try {
    await refreshActiveView();
    if (session === appState.authSessionSeq) showToast('当前视图数据已刷新', 'success');
  } catch {
    if (session === appState.authSessionSeq) showToast('部分数据暂时未更新，可在对应区域重试', 'error');
  } finally {
    if (session === appState.authSessionSeq) refreshing.value = false;
  }
}
const { revision: frontendBuildRevision, backendRevision, asset: frontendBuildEntry,
  mismatch: webBuildMismatch, refreshNotice: webAssetRefreshNotice } = webBuild;
</script>

<template>
  <aside v-if="webAssetRefreshNotice" role="status" data-testid="web-asset-refresh-notice"
    class="mx-auto max-w-[1440px] px-4 py-2 text-sm bg-warning-container text-on-warning-container">
    部分页面资源未能加载。请先保存正在编辑的内容，再手动刷新页面；平台不会自动刷新或清除草稿。
  </aside>
  <!-- Boot State -->
  <main v-if="appState.booting || appState.restoreError" class="welcome">
    <section>
      <img src="/logo/daep-mark.svg" alt="" width="56" height="56" />
      <h1>验证 DAEP 会话</h1>
      <p v-if="appState.booting" role="status">正在验证登录状态…</p>
      <p v-else role="alert">{{ appState.restoreError }}</p>
      <div class="flex flex-wrap gap-4">
        <button v-if="appState.restoreError" class="primary-action" type="button" @click="restoreSession">重新验证会话</button>
        <button v-if="appState.token" class="text-light-primary underline" type="button" @click="clearSession()">改用其他账号</button>
      </div>
    </section>
  </main>

  <!-- Unauthenticated State -->
  <SignInView v-else-if="!appState.me" />

  <!-- Authenticated Control Plane Shell -->
  <div v-else class="shell min-h-screen text-light-on-surface">
    <div class="workspace">
      <header class="mast">
        <div class="mast-inner">
          <button class="brand" aria-label="DAEP 主页" @click="handleNav('workbench')">
            <img src="/logo/daep-mark.svg" alt="" width="31" height="31" />DAEP
          </button>
          <nav class="primary-nav" aria-label="主导航">
            <button v-for="dest in destinations" :key="dest.id" :aria-label="dest.label"
              :aria-current="section === dest.id ? 'page' : undefined"
              @click="handleNav(dest.id === 'overview' && !appState.selectedProjectId ? 'portfolio' : dest.id)">
              <span class="material-symbols-outlined" aria-hidden="true">{{dest.icon}}</span>{{dest.label}}
              <b v-if="dest.id === 'exceptions' && appState.unreadCount">{{appState.unreadCount}}</b>
            </button>
          </nav>
          <div class="mast-tools">
            <label class="project-picker">
            <select
              :value="appState.selectedProjectId"
              aria-label="切换当前项目"
              :disabled="appState.startup.projects !== 'ready' || !appState.projects.length"
              @change="chooseProject(($event.target as HTMLSelectElement).value)"
            >
              <option v-if="!appState.projects.length" value="">{{ appState.startup.projects === 'error' ? '项目列表加载失败' : appState.startup.projects === 'ready' ? '暂无项目' : '正在加载项目…' }}</option>
              <option v-for="p in appState.projects" :key="p.id" :value="p.id">
                {{ p.name }}{{ p.status === 'CLOSED' ? ' (已关闭)' : '' }}
              </option>
            </select>
              <span class="material-symbols-outlined" aria-hidden="true">unfold_more</span>
            </label>
            <button v-if="appState.startup.projects === 'ready'" class="text-xs shrink-0 whitespace-nowrap" @click="handleNav('portfolio')">全部项目</button>
            <button aria-label="快速前往" class="jump" @click="openLauncher">
              <span class="material-symbols-outlined" aria-hidden="true">search</span><kbd>{{shortcutLabel}}</kbd>
            </button>
            <button aria-label="刷新当前视图数据" class="sync" :disabled="refreshing" @click="handleRefresh">
              <span class="material-symbols-outlined" :class="{'animate-spin': refreshing}">refresh</span>
            </button>
            <div v-if="profileMenuOpen" class="fixed inset-0 z-30" @click="profileMenuOpen = false" />
            <div class="relative shrink-0">
              <button class="portrait" :aria-expanded="profileMenuOpen" :aria-label="appState.me.name" @click="profileMenuOpen = !profileMenuOpen">
                {{ appState.me.name.slice(0, 1).toUpperCase() }}
              </button>
            <div
              v-if="profileMenuOpen"
              class="absolute right-0 mt-1.5 w-52 rounded-lg border border-light-outline-variant bg-light-surface-container-lowest py-1 z-40"
            >
              <div class="px-3 py-2 border-b border-light-outline-variant">
                <p class="text-[13px] font-semibold text-light-on-surface truncate">{{ appState.me.name }}</p>
                <p class="text-[11px] text-light-on-surface-variant truncate mt-0.5">
                  {{ roleDisplayLabel }}<span v-if="appState.me.username" class="font-mono"> · @{{ appState.me.username }}</span>
                </p>
              </div>
              <button v-if="isAdmin" class="w-full text-left px-3 py-2 text-[13px] hover:bg-light-surface-container-low flex items-center gap-2" @click="handleNav('users')">
                <span class="material-symbols-outlined" aria-hidden="true">manage_accounts</span>用户与租户
              </button>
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

        </div>
      </header>
      <div v-if="appState.activePage !== 'workbench'" class="subbar">
        <nav v-if="section==='overview'" aria-label="项目资料">
          <button v-for="item in projectMain" :key="item.id" :aria-label="item.label" :title="item.label"
            :aria-current="projectGroup===item.id?'page':undefined"
            @click="item.id==='work' && (appState.workViewTab='kanban');handleNav(item.id)">{{shortNames[item.id]}}</button>
        </nav>
        <nav v-else aria-label="当前区域">
          <button v-for="item in subnav.slice(0,4)" :key="item.id" :title="item.label" :aria-label="item.label"
            :aria-current="appState.activePage === item.id ? 'page' : undefined"
            @click="handleNav(item.id)">{{shortNames[item.id] || item.label}}</button>
          <template v-if="subnav.length>4">
            <button :aria-expanded="moreOpen" class="more-link" @click="moreOpen=!moreOpen">
              {{subnav.slice(4).find(item=>item.id === appState.activePage)?.label || '更多'}}
              <span class="material-symbols-outlined" aria-hidden="true">expand_more</span>
            </button>
            <div v-if="moreOpen" class="fixed inset-0 z-30" @click="moreOpen=false" />
            <div v-if="moreOpen" class="more-list">
              <button v-for="item in subnav.slice(4)" :key="item.id" :aria-label="item.label"
                :aria-current="appState.activePage === item.id ? 'page' : undefined" @click="handleNav(item.id)">
                <span class="material-symbols-outlined" aria-hidden="true">{{item.icon}}</span>{{item.label}}
              </button>
            </div>
          </template>
        </nav>
        <input type="search" aria-label="全局搜索过滤" v-model="appState.searchQuery" :placeholder="searchPlaceholder" />
      </div>
      <div v-if="section==='overview' && appState.selectedProjectId && (projectGroup==='work'||projectGroup==='requirement-analysis')" class="subbar">
        <nav v-if="projectGroup==='work'" aria-label="交付工具">
          <button v-for="item in subnav.filter(x=>deliveryPages.includes(x.id))" :key="item.id" :aria-current="appState.activePage===item.id?'page':undefined" @click="handleNav(item.id)">{{item.id==='work'?'任务看板':item.label}}</button>
        </nav>
        <nav v-else aria-label="需求工具">
          <button @click="handleNav('requirement-analysis')">原始需求与分析</button>
          <button @click="requirementsList">正式需求与验收</button>
        </nav>
      </div>
      <!-- Workspace Canvas -->
      <main class="canvas flex-1 p-4 sm:p-6 max-w-[1440px] w-full mx-auto">
        <StartupStatus v-for="key in pageRequirements" :key="key" :section="key" :label="sectionLabels[key]" />
        <template v-if="!pageBlocked">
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
        <UsersAdminView v-else-if="appState.activePage === 'users' && isAdmin" />
        </template>
      </main>
    </div>

    <dialog ref="launcher" class="finder" aria-label="快速前往" @click.self="launcher?.close()">
      <div @keydown.down.prevent="moveCursor(1)" @keydown.up.prevent="moveCursor(-1)">
        <div class="find-line">
          <span class="material-symbols-outlined">search</span>
          <input v-model="query" autofocus role="combobox" aria-controls="locations" aria-expanded="true"
            :aria-activedescendant="matches.length ? 'location-'+cursor : undefined" aria-label="搜索任务、页面或项目"
            placeholder="搜索任务、页面或项目" @input="cursor=0" @keydown.enter.prevent="!$event.isComposing && choose(cursor)" />
          <button @click="launcher?.close()">取消</button>
        </div>
        <div id="locations" role="listbox">
          <button v-for="(item,i) in matches" :id="'location-'+i" :key="i" role="option"
            :aria-selected="cursor===i" tabindex="-1" @click="choose(i)">
            <span class="material-symbols-outlined">{{item.icon}}</span>{{item.label}}<small>{{item.group}}</small>
          </button>
          <p v-if="!matches.length" class="p-6 text-center">没有匹配的任务、页面或项目</p>
        </div>
      </div>
    </dialog>
    <!-- All Modals -->
    <TaskDetailModal />
    <RequirementAcceptanceModal />
    <ProjectAndWorkModals />
    <GovernanceModals />
    <AgentAndGrantModals />
    <AdminAndProfileModals />
    <DeliveryEvidenceMap />

    <!-- Toast Banner -->
    <div
      v-if="appState.toast.visible"
      role="status"
      class="app-toast fixed z-50 flex items-start gap-2 px-4 py-2.5 rounded-lg border text-[13px] font-medium"
      :class="
        appState.toast.tone === 'error'
          ? 'bg-light-error-container text-light-on-error-container border-light-error/30'
          : appState.toast.tone === 'success'
            ? 'bg-success-container text-on-success-container border-success/30'
            : 'bg-light-inverse-surface text-light-inverse-on-surface border-light-outline'
      "
    >
      <p class="app-toast-message min-w-0 flex-1">{{ appState.toast.message }}</p>
      <button type="button" aria-label="关闭消息提示" class="app-toast-close shrink-0" @mousedown.prevent @click="dismissToast">
        <span class="material-symbols-outlined" aria-hidden="true">close</span>
      </button>
    </div>
  </div>

  <footer data-testid="web-build-status"
    :data-web-revision="frontendBuildRevision ?? 'unknown'"
    :data-backend-revision="backendRevision ?? 'unknown'"
    :data-web-asset="frontendBuildEntry ?? 'unknown'"
    class="mx-auto max-w-[1440px] px-4 py-3 text-[12px] text-light-on-surface-variant space-y-1">
    <div class="flex flex-wrap gap-x-4 gap-y-1 break-all">
      <span>Web 入口：<code>{{ frontendBuildEntry || '未知' }}</code></span>
      <span>Web 源码版本：<code>{{ frontendBuildRevision || '未知' }}</code></span>
      <span>服务端版本：<code>{{ backendRevision || '未知' }}</code></span>
    </div>
    <p v-if="webBuildMismatch" data-testid="web-build-mismatch" role="status" class="text-warning">
      Web 与服务端构建版本不同。若刚升级，请先保存草稿，再手动刷新页面。
    </p>
  </footer>
</template>
