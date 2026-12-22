<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import StartupStatus from '../components/StartupStatus.vue';
import { formatTime, taskStatusMeta } from '../api';
import { api, appState, canCreateWorkItems, currentWorkFunction, isProjectClosed, navigateTo } from '../store/appStore';
import { resultLabel, type Workbench } from '../workspace';

const today = new Intl.DateTimeFormat('zh-CN', { month:'long', day:'numeric', weekday:'long' }).format(new Date());
const feed = ref<Workbench>();
const pending = ref(false);
const error = ref('');
const filter = ref('all');
const queryText = computed(() => appState.searchQuery.trim().toLowerCase());
const productQueue = computed(() => {
  if (currentWorkFunction.value !== 'product') return [];
  const progress = new Map<string,{done:number,total:number}>();
  for (const task of appState.tasks) {
    const stats = progress.get(task.requirement_id) || {done:0,total:0};
    stats.total++;
    if (task.status === 'DONE') stats.done++;
    progress.set(task.requirement_id,stats);
  }
  return appState.requirements.filter(req => req.status !== 'ACCEPTED').map(req => {
    const stats = progress.get(req.id);
    return {req, stats, ready: Boolean(stats && stats.done === stats.total)};
  }).sort((a,b) => Number(b.ready) - Number(a.ready));
});
const reasons = {blocked:'需处理',review:'待审核',unassigned:'待分派',mine:'我负责'};
const counts = computed(() => feed.value?.counts || {all:0,mine:0,blocked:0,review:0,unassigned:0});
const filters = computed(() => [
  {id:'all', label:'全部', count:counts.value.all},
  ...Object.entries(reasons).map(([id,label]) => ({
    id,label,count:counts.value[id as keyof typeof reasons],
  })).filter(f => f.count && f.count < counts.value.all),
]);
const visible = computed(() => feed.value?.items || []);
const waiting = computed(() => counts.value.review + counts.value.blocked);
let sequence = 0;
async function reload(append = false) {
  const request = ++sequence;
  const pid = appState.selectedProjectId;
  error.value = '';
  if (feed.value?.project_id !== pid) {
    feed.value = undefined;
    filter.value = 'all';
  }
  pending.value = Boolean(pid);
  if (!pid) return;
  try {
    const params = new URLSearchParams({
      project_id:pid, scope:filter.value, q:queryText.value, offset:String(append ? visible.value.length : 0),
    });
    const data = await api<Workbench>('/api/v1/me/workbench?' + params);
    if (request !== sequence || pid !== appState.selectedProjectId) return;
    if (append) {
      const ids = new Set(visible.value.map(item => item.id));
      data.items = visible.value.concat(data.items.filter(item => !ids.has(item.id)));
    }
    feed.value = data;
    if (!filters.value.some(f => f.id === filter.value)) filter.value = 'all';
  } catch (err) {
    if (request === sequence) error.value = err instanceof Error ? err.message : '暂时无法读取待办';
  } finally {
    if (request === sequence) pending.value = false;
  }
}
watch([() => appState.projectSelectionSeq,() => appState.selectedProjectId,filter],() => reload(),{immediate:true});
watch(queryText,(_,__,cleanup) => {
  sequence++;
  pending.value = true;
  const timeout = window.setTimeout(() => reload(),200);
  cleanup(() => window.clearTimeout(timeout));
});
function create() {
  if (!appState.selectedProjectId) appState.modals.createProject = true;
  else if (!appState.requirements.length) appState.modals.createRequirement = true;
  else appState.modals.createTask = true;
}
function openResult(id: string, resultId: string) {
  appState.focusedResultId = resultId;
  appState.taskFocus = 'results';
  appState.activeTaskId = id;
}
function filterActiveGrants(grants: typeof appState.myTaskGrants) {
  return grants.filter((g) => ['AUTHORIZED', 'ACCEPTED'].includes(g.status));
}

const activeExecutionGrants = computed(() => filterActiveGrants(appState.myTaskGrants));
const issuedExecutionGrants = computed(() => filterActiveGrants(appState.myIssuedTaskGrants));

</script>

<template>
  <div class="agenda">
    <header class="daybreak">
      <p class="date">{{ today }}</p>
      <h1>我的工作台</h1>
      <p v-if="!appState.selectedProjectId && appState.startup.projects !== 'ready'">项目加载后可查看待办。</p>
      <p v-else-if="!appState.selectedProjectId">创建第一个项目，开始团队协作。</p>
      <p v-else-if="error">暂时无法更新项目动态</p>
      <p v-else-if="!feed">正在整理待办…</p>
      <p v-else-if="counts.all"><strong>{{counts.all}}</strong> 项待办 · {{ waiting ? waiting + ' 项需优先处理' : counts.mine + ' 项由我负责' }}</p>
      <p v-else>当前项目暂无待办，今天可以从容安排。</p>
      <button v-if="(appState.startup.projects === 'ready' && !appState.selectedProjectId) || (appState.startup.projectWork === 'ready' && canCreateWorkItems && !isProjectClosed)" class="primary-action" @click="create">
        <span class="material-symbols-outlined" aria-hidden="true">add</span>
        {{ !appState.selectedProjectId ? '新建项目' : !appState.requirements.length ? '新建需求' : '新建任务' }}
      </button>
      <button v-else-if="appState.selectedProjectId" class="primary-action" @click="navigateTo('work')">查看看板<span class="material-symbols-outlined" aria-hidden="true">arrow_forward</span></button>
      <button v-if="appState.selectedProjectId" type="button" class="mt-2 text-sm font-medium text-light-primary" @click="navigateTo('requirement-analysis')">原始需求录入与评审</button>
    </header>
    <StartupStatus section="projects" label="项目列表" />
    <StartupStatus v-if="appState.selectedProjectId" section="projectWork" label="项目成员、需求和任务" />
    <div v-if="appState.selectedProjectId || appState.startup.projects === 'ready'" class="agenda-grid">
      <section class="sheet queue" :aria-busy="pending">
        <header class="sheet-head">
          <h2>待办事项</h2>
          <label><span class="material-symbols-outlined" aria-hidden="true">search</span>
            <input type="search" maxlength="200" aria-label="筛选待办" v-model="appState.searchQuery" placeholder="搜索待办"/>
          </label>
        </header>
        <div v-if="filters.length>1" class="scope">
          <button v-for="f in filters" :key="f.id" :aria-pressed="filter === f.id" @click="filter=f.id">{{f.label}} <span>{{f.count}}</span></button>
        </div>
        <div v-if="error" role="alert" class="empty">{{error}}<button @click="reload()">重新加载</button></div>
        <div v-else-if="pending && !feed" class="empty" role="status">正在更新…</div>
        <div v-else-if="!visible.length" class="empty">
          <span class="material-symbols-outlined" aria-hidden="true">{{queryText ? 'search_off' : 'task_alt'}}</span>
          {{ queryText ? '没有匹配的待办' : '暂无待办事项' }}
          <button v-if="queryText" @click="appState.searchQuery=''">清除搜索</button>
          <button v-else @click="navigateTo(appState.selectedProjectId ? 'work' : 'portfolio')">{{appState.selectedProjectId ? '查看全部任务' : '浏览项目'}}</button>
        </div>
        <button v-for="item in visible" v-else :key="item.id" class="agenda-row" :data-reason="item.reason"
          @click="appState.activeTaskId = item.id">
          <span class="progress-ring" :style="{'--progress':item.progress+'%'}" :aria-label="'进度 '+item.progress+'%'"></span>
          <span class="row-copy"><strong>{{item.title}}</strong>
            <small>{{item.requirement}}<template v-if="item.profile_key"> · {{item.profile_key}}</template></small>
          </span>
          <span class="reason">{{item.reason === 'mine' ? taskStatusMeta(item.status,appState.workflow?.stages).label : reasons[item.reason]}}</span>
          <span class="material-symbols-outlined" aria-hidden="true">chevron_right</span>
        </button>
        <button v-if="!error && feed?.has_more" class="w-full text-light-primary text-sm py-4" :disabled="pending" @click="reload(true)">
          {{ pending ? '正在加载…' : '加载更多 · ' + visible.length + ' / ' + feed.total }}
        </button>
      </section>
      <aside class="rail">
        <section class="sheet">
          <header class="sheet-head"><h2>Agent 交付</h2><span class="material-symbols-outlined sparkle" aria-hidden="true">auto_awesome</span></header>
          <button v-for="result in feed?.results" :key="result.id" class="delivery" @click="openResult(result.task_id,result.id)">
            <span class="row-copy"><strong>{{result.title}}</strong><small>{{result.profile_key}} · {{formatTime(result.created_at).slice(5)}}</small></span>
            <small>{{resultLabel(result.review_status)}}</small>
          </button>
          <div v-if="!feed?.results.length" class="quiet">
            <p>{{ error ? '暂时无法更新交付记录' : pending ? '正在更新…' : '暂无交付记录' }}</p>
            <span>Agent 提交的最新成果会显示在这里。</span>
          </div>
          <button class="rail-link" @click="navigateTo('agents')"><span class="material-symbols-outlined" aria-hidden="true">smart_toy</span>我的本地 Agent <b v-if="appState.startup.agents === 'ready'">{{appState.myAgents.length}}</b><span class="material-symbols-outlined" aria-hidden="true">chevron_right</span></button>
          <StartupStatus section="agents" label="个人 Agent 与授权" />
        </section>
        <section v-if="currentWorkFunction === 'product' && appState.startup.projectWork === 'ready'" class="sheet">
          <header class="sheet-head">
            <h2>需求交付与验收队列</h2>
            <button v-if="!isProjectClosed && appState.requirements.length" class="text-light-primary text-sm" @click="appState.modals.createRequirement=true">新建需求</button>
          </header>
          <p v-if="!productQueue.length" class="quiet">没有待验收的需求</p>
          <div class="max-h-72 overflow-y-auto">
            <button v-for="{req,stats,ready} in productQueue" :key="req.id" class="delivery"
              @click="appState.activeRequirementId=req.id">
              <span class="row-copy"><strong>{{req.title}}</strong>
                <small>{{stats ? '已完成 ' + stats.done + ' / ' + stats.total + ' 项任务' : '尚未拆分任务'}}</small>
              </span>
              <small>{{ready ? '查看验收报告' : '查看进展'}}</small>
            </button>
          </div>
        </section>
        <section class="sheet shortcuts">
          <button class="rail-link" @click="navigateTo('work')"><span class="material-symbols-outlined" aria-hidden="true">view_kanban</span>项目看板<span class="material-symbols-outlined" aria-hidden="true">chevron_right</span></button>
          <button v-if="appState.startup.agents === 'ready'" class="rail-link" @click="appState.modals.collabGrantInbox = true"><span class="material-symbols-outlined" aria-hidden="true">group</span>协作授权 <b>{{appState.myCollaborationGrants.length}}</b><span class="material-symbols-outlined" aria-hidden="true">chevron_right</span></button>
          <button class="rail-link" @click="navigateTo('exceptions')"><span class="material-symbols-outlined" aria-hidden="true">inbox</span>未读消息 <b v-if="appState.startup.inbox === 'ready'">{{appState.unreadCount}}</b><span class="material-symbols-outlined" aria-hidden="true">chevron_right</span></button>
          <StartupStatus section="inbox" label="通知" />
        </section>
      </aside>
    </div>
    <details v-if="appState.startup.agents === 'ready'" class="grants">
      <summary>执行授权 · 收到 {{activeExecutionGrants.length}} 项，已签发 {{issuedExecutionGrants.length}} 项</summary>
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
              我的 Agent 暂无生效中的任务执行授权。
            </div>
            <div v-else class="flex flex-col gap-2.5">
              <div
                v-for="g in activeExecutionGrants"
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
              我尚未签发生效中的任务执行授权。
            </div>
            <div v-else class="flex flex-col gap-2.5">
              <div
                v-for="g in issuedExecutionGrants"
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
    </details>
  </div>
</template>
