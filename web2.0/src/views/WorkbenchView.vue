<script setup lang="ts">
import { computed, ref, watch, onMounted, onUnmounted } from 'vue';
import { openEvidence } from '../deliveryEvidence';
import StartupStatus from '../components/StartupStatus.vue';
import { formatTime, taskStatusMeta } from '../api';
import { api, appState, canCreateWorkItems, currentWorkFunction, isProjectClosed, navigateTo, selectProject } from '../store/appStore';
import { resultLabel, type Workbench } from '../workspace';

const today = new Intl.DateTimeFormat('zh-CN', { month:'long', day:'numeric', weekday:'long' }).format(new Date());
const feed = ref<Workbench>();
const pending = ref(false);
const error = ref('');
const filter = ref('all');
const tab=ref<'inbox'|'waiting'|'blocked'>('inbox');
const chosen=ref('');
const keyOf=(item:{id:string;reason:string})=>item.reason+':'+item.id;
const outgoing=computed(()=>appState.startup.projectAgents==='ready'?appState.delegations.filter(d=>
  d.project_id===appState.selectedProjectId && d.from_member_id===appState.me?.id && d.status==='PENDING'
  && (!queryText.value || [d.task_title,d.task_id,d.to_name].some(x=>x?.toLowerCase().includes(queryText.value)))):[]);
const link=ref<{project:string;task:string;kind:string;request:string}|null>(null);
const linkError=ref('');
function readLink(){
 linkError.value='';link.value=null;
 if(!location.hash.startsWith('#handoff?'))return;
 const q=new URLSearchParams(location.hash.slice(9)),project=q.get('project')||'',task=q.get('task')||'',kind=q.get('decision')||'',request=q.get('request')||'';
 const valid=(v:string)=>/^[A-Za-z0-9_.-]{1,140}$/.test(v);
 if(!valid(project)||!valid(task)||!['blocked','review','mine','unassigned','delegation'].includes(kind)||(kind==='delegation'&&!valid(request))){linkError.value='事项链接无效。';return;}
 link.value={project,task,kind,request};
}
function dropLink(){link.value=null;linkError.value='';if(location.hash.startsWith('#handoff?'))history.replaceState(null,'',location.pathname+location.search)}
onMounted(()=>{readLink();window.addEventListener('hashchange',readLink)});
onUnmounted(()=>window.removeEventListener('hashchange',readLink));
watch([link,()=>appState.startup.projects,()=>appState.me?.id],async([l],_,cleanup)=>{
 if(!l || !appState.me || appState.startup.projects!=='ready')return;
 if(!appState.projects.some(p=>p.id===l.project)){linkError.value='当前账号不可打开该项目事项。';return}
 let live=true;cleanup(()=>{live=false});
 try{if(appState.selectedProjectId!==l.project)await selectProject(l.project)}catch{if(live)linkError.value='项目未能加载，请稍后重试。';return;}
 if(!live || appState.selectedProjectId!==l.project)return;
 tab.value=l.kind==='delegation'?'waiting':l.kind==='blocked'?'blocked':'inbox';
 filter.value=tab.value==='blocked'?'blocked':'all';appState.searchQuery=l.task;chosen.value=l.kind==='delegation'?l.request:l.kind+':'+l.task;
},{immediate:true});
function handoffLink(){
 const item=selectedItem.value, req=selectedRequest.value;
 if(!selectedTaskId.value || (!item && !req))return;
 const q=new URLSearchParams({project:appState.selectedProjectId,task:selectedTaskId.value,decision:req?'delegation':item!.reason});
 if(req)q.set('request',req.id);return '#handoff?'+q;
}
const selectedItem=computed(()=>!error.value && !pending.value && tab.value!=='waiting'
  ?(link.value?visible.value.find(i=>link.value?.project===appState.selectedProjectId && i.id===link.value.task && i.reason===link.value.kind):(visible.value.find(i=>keyOf(i)===chosen.value)||visible.value[0])):undefined);
const selectedRequest=computed(()=>tab.value==='waiting'?(link.value?outgoing.value.find(d=>link.value?.project===appState.selectedProjectId && d.task_id===link.value.task && d.id===link.value.request):(outgoing.value.find(i=>i.id===chosen.value)||outgoing.value[0])):undefined);
const selectedTaskId=computed(()=>selectedItem.value?.id || selectedRequest.value?.task_id);
const detail=computed(()=>appState.startup.projectWork==='ready'?appState.tasks.find(t=>t.id===selectedTaskId.value):undefined);
const actionLabel={blocked:'查看阻塞并跟进',mine:'继续办理任务',review:'核对待审核事项',unassigned:'查看任务分派'};
function openTask(item:{id:string}) {appState.activeTaskId = item.id}
function changeTab(value:typeof tab.value){
 dropLink();tab.value=value;chosen.value='';filter.value=value==='blocked'?'blocked':'all';
}
watch([()=>appState.projectSelectionSeq,()=>appState.authSessionSeq],()=>{
 tab.value='inbox';filter.value='all';chosen.value='';feed.value=undefined;sequence++;
},{flush:'sync'});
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
  if (feed.value && feed.value.project_id !== pid) {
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
    if (data.project_id!==pid) {feed.value=undefined;error.value='无法核实待办的项目归属';}
  } catch (err) {
    if (request === sequence) error.value = err instanceof Error ? err.message : '暂时无法读取待办';
  } finally {
    if (request === sequence) pending.value = false;
  }
}
watch([() => appState.projectSelectionSeq,() => appState.selectedProjectId,() => appState.authSessionSeq,filter],() => reload(),{immediate:true});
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
      <h1>我的工作台 · 今天轮到谁</h1>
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
    <nav v-if="appState.selectedProjectId" aria-label="交接队列" class="handoff-tabs">
      <button :aria-pressed="tab==='inbox'" @click="changeTab('inbox')">轮到我</button>
      <button :aria-pressed="tab==='waiting'" @click="changeTab('waiting')">等回应</button>
      <button :aria-pressed="tab==='blocked'" @click="changeTab('blocked')">项目阻塞</button>
    </nav>
    <div v-if="appState.selectedProjectId || appState.startup.projects === 'ready'" class="agenda-grid">
      <section class="sheet queue" :aria-busy="pending">
        <header class="sheet-head">
          <h2>待办事项</h2>
          <label><span class="material-symbols-outlined" aria-hidden="true">search</span>
            <input type="search" maxlength="200" aria-label="筛选待办" v-model="appState.searchQuery" placeholder="搜索待办"/>
          </label>
        </header>
        <div v-if="tab==='inbox' && filters.length>1 && !error && !pending" class="scope">
          <button v-for="f in filters" :key="f.id" :aria-pressed="filter === f.id" @click="filter=f.id">{{f.label}} <span>{{f.count}}</span></button>
        </div>
        <template v-if="tab==='waiting'">
          <StartupStatus section="projectAgents" label="已发起的协作委派" />
          <p v-if="appState.startup.projectAgents==='ready' && !outgoing.length" class="quiet">已读取的协作委派中，没有匹配的本人待回应请求。</p>
          <button v-for="d in outgoing" :key="d.id" class="agenda-row" :aria-pressed="d.id===selectedRequest?.id" @click="dropLink();chosen=d.id">
            <span class="row-copy"><strong>{{d.task_title||d.task_id}}</strong><small>我发起的协作委派 · 等待 {{d.to_name||'接收人'}} 回应</small></span>
          </button>
        </template>
        <div v-else-if="error" role="alert" class="empty">{{error}}<button @click="reload()">重新加载</button></div>
        <div v-else-if="pending && !visible.length" class="empty" role="status">正在更新…</div>
        <div v-else-if="!visible.length" class="empty">
          <span class="material-symbols-outlined" aria-hidden="true">{{queryText ? 'search_off' : 'task_alt'}}</span>
          {{ queryText ? '没有匹配的待办' : '暂无待办事项' }}
          <button v-if="queryText" @click="appState.searchQuery=''">清除搜索</button>
          <button v-else @click="navigateTo(appState.selectedProjectId ? 'work' : 'portfolio')">{{appState.selectedProjectId ? '查看全部任务' : '浏览项目'}}</button>
        </div>
        <button v-for="item in visible" v-else :key="item.id" class="agenda-row" :data-reason="item.reason"
          :aria-pressed="!!selectedItem && keyOf(item)===keyOf(selectedItem)" @click="dropLink();chosen=keyOf(item)">
          <span class="progress-ring" :style="{'--progress':item.progress+'%'}" :aria-label="'进度 '+item.progress+'%'"></span>
          <span class="row-copy"><strong>{{item.title}}</strong>
            <small>{{item.requirement}}<template v-if="item.profile_key"> · {{item.profile_key}}</template></small>
          </span>
          <span class="reason">{{item.reason === 'mine' ? taskStatusMeta(item.status,appState.workflow?.stages).label : reasons[item.reason]}}</span>
          <span class="material-symbols-outlined" aria-hidden="true">chevron_right</span>
        </button>
        <button v-if="tab!=='waiting' && !error && feed?.has_more" class="w-full text-light-primary text-sm py-4" :disabled="pending" @click="reload(true)">
          {{ pending ? '正在加载…' : '加载更多 · ' + visible.length + ' / ' + feed.total }}
        </button>
      </section>
      <aside class="rail" aria-label="交接办理">
        <p v-if="linkError || (link && !pending && !selectedTaskId && appState.selectedProjectId===link.project && appState.searchQuery===link.task)" role="status" class="quiet">{{linkError || '原事项已变更、超出当前查询范围或当前账号不可办理。'}} <button @click="dropLink();appState.searchQuery=''">返回我的队列</button></p>
        <section class="sheet handoff-detail">
          <header class="sheet-head"><h2>当前事项</h2><small>{{tab==='waiting'?'已发出的委派':tab==='blocked'?'我可见的阻塞':'当前身份待办'}}</small></header>
          <div v-if="selectedTaskId && !linkError" class="handoff-body">
            <h3>{{selectedItem?.title || selectedRequest?.task_title || selectedTaskId}}</h3>
            <p>{{selectedItem ? reasons[selectedItem.reason] : '等待对方回应'}} · {{selectedItem?.requirement || selectedTaskId}}</p>
            <p>任务负责人：{{detail?.assignees?.map(a=>a.name).join('、') || (selectedItem?.unassigned ? '待分派':'未核实')}}</p>
            <p v-if="selectedRequest">接收人：{{selectedRequest.to_name || selectedRequest.to_member_id}} · 发起于 {{formatTime(selectedRequest.created_at)}}</p>
            <div class="flex flex-wrap gap-3"><button class="primary-action" data-testid="open-handoff-task" @click="openTask({id:selectedTaskId})">{{selectedItem ? actionLabel[selectedItem.reason] : '查看关联任务'}}</button>
              <a :href="handoffLink()" class="text-light-primary underline">事项链接</a>
              <button v-if="detail" class="text-light-primary underline" @click="openEvidence(detail.id,detail.requirement_id,$event)">直接看交付依据</button>
            </div>
          </div>
          <div v-else class="quiet">从左侧队列选择一项。</div>
        </section>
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

<style scoped>
.handoff-tabs{display:flex;gap:8px;flex-wrap:wrap;margin:20px 0 8px}.handoff-tabs button{border:1px solid #bdc9c2;padding:6px 14px;border-radius:16px}.handoff-tabs [aria-pressed=true],.agenda-row[aria-pressed=true]{background:#e8f1ea;color:#163f30}.agenda-grid{grid-template-columns:minmax(260px,.88fr) minmax(0,1.35fr)}.handoff-body{padding:18px;display:grid;gap:12px}.handoff-body h3{font-weight:700;font-size:1.2rem}.handoff-body p,.handoff-detail small{color:#52625c;font-size:.88rem}.handoff-body .primary-action{position:static}
@media(max-width:780px){.agenda-grid{grid-template-columns:minmax(0,1fr)}.queue{max-height:42vh;overflow:auto}}
</style>
