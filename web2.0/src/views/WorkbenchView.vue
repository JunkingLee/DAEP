<script setup lang="ts">
import { computed, ref, watch, onMounted, onUnmounted, nextTick } from 'vue';
import { openEvidence } from '../deliveryEvidence';
import StartupStatus from '../components/StartupStatus.vue';
import { readArtifactDecision, artifactHash, artifactPath, type ArtifactDecision, checkDecision, qaHash, qaLabel, qaPath, type QaDecision, type QaPage } from '../qaHandoff';
import { ApiError, formatTime, taskStatusMeta } from '../api';
import { api, appState, canCreateWorkItems, currentWorkFunction, currentProjectRole, isReviewer, isProjectClosed, navigateTo, selectProject, showToast } from '../store/appStore';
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
const link=ref<{project:string;task:string;kind:string;request:string;rid:string;event:string;version?:string;run?:string}|null>(null);
const linkError=ref('');
const qaRows=ref<QaDecision[]>([]), qaNext=ref<number|null>(null), qaError=ref(''), qaBusy=ref(false), qaDenied=ref(false);
const linkedQa=ref<QaDecision>(), linkedTask=ref<{title:string;status:string;raw:string;created?:string}>(), directError=ref(''), directBusy=ref(false), revision=ref(0);
let qaSequence=0;
async function loadQa(append=false){
  const seq=++qaSequence,pid=appState.selectedProjectId,offset=append?qaNext.value:0;
  if(!append){qaRows.value=[];qaNext.value=null;qaDenied.value=false;}
  qaError.value='';qaBusy.value=false;
  if(offset===null || !pid || !appState.me || !isReviewer.value)return;
  qaBusy.value=true;
  try{
    const data=await api<QaPage>(qaPath(pid)+'?limit=40&offset='+offset);
    if(seq!==qaSequence)return;
    if(data.project_id!==pid || !Array.isArray(data.items) || typeof data.has_more!=='boolean'
       || (data.has_more && (typeof data.next_offset!=='number' || !Number.isSafeInteger(data.next_offset) || data.next_offset<=offset))) throw Error();
    const rows=data.items.map(q=>checkDecision(q,pid)), seen=new Set(qaRows.value.map(q=>q.requirement_id));
    qaRows.value=qaRows.value.concat(rows.filter(q=>!seen.has(q.requirement_id)));
    qaNext.value=data.has_more?data.next_offset:null;
  } catch(err){if(seq===qaSequence){
    if(err instanceof ApiError && err.status===403){qaDenied.value=true;qaRows.value=[];qaNext.value=null;}
    else qaError.value='未能核实验收队列。';
  }} finally{if(seq===qaSequence)qaBusy.value=false;}
}
watch([()=>appState.selectedProjectId,()=>appState.authSessionSeq,()=>appState.projectSelectionSeq,isReviewer,revision],()=>loadQa(),{immediate:true,flush:'sync'});
function qaUpdated(e:Event){if((e as CustomEvent).detail?.project===appState.selectedProjectId)revision.value++;}
const qaChosen=computed(()=> !link.value && chosen.value.startsWith('qa:'));
const selectedQa=computed(()=> link.value ? linkedQa.value : qaRows.value.find(q=>qaChosen.value && 'qa:'+q.requirement_id===chosen.value));
const qaVisible=computed(()=> (tab.value==='inbox' && filter.value==='all' ? qaRows.value.filter(q=>q.state==='PENDING')
  :tab.value==='waiting' ? qaRows.value.filter(q=>q.state==='DECIDED') :[])
   .filter(q=>!queryText.value || [q.requirement_id,q.title].some(v=>v.toLowerCase().includes(queryText.value))));

// Local navigation memory only. Never reconstruct a previous queue from another user's URL.
const queueOwner=computed(()=>JSON.stringify([appState.authSessionSeq,appState.me?.id,appState.me?.role,appState.selectedProjectId,currentProjectRole.value,currentWorkFunction.value]));
const origin=ref<{owner:string;target:string;hash:string;tab:typeof tab.value;filter:string;query:string;chosen:string;focus:string}|null>(null);
const focusQueue=ref('');
watch(queueOwner,()=>{origin.value=null;focusQueue.value='';},{flush:'sync'});
const rowId=(key:string)=>'handoff-row-'+key;
function rememberQueue(ev:MouseEvent, focus:string) {
  if(!appState.me || !appState.selectedProjectId || location.hash.startsWith('#handoff?') || ev.defaultPrevented || ev.button!==0 || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey)return;
  const target=(ev.currentTarget as HTMLAnchorElement|null)?.getAttribute('href');
  if(!target?.startsWith('#handoff?'))return;
  origin.value={owner:queueOwner.value,target,hash:location.hash,tab:tab.value,filter:filter.value,query:appState.searchQuery,chosen:chosen.value||focus,focus};
}
function restoreQueue(){
  const o=origin.value;origin.value=null;
  if(!o || o.owner!==queueOwner.value)return false;
  tab.value=o.tab;filter.value=o.filter;chosen.value=o.chosen;appState.searchQuery=o.query;focusQueue.value=o.focus;return true;
}
function backToQueue(){
  const o=origin.value, same=!!o && o.owner===queueOwner.value && o.target===location.hash;
  link.value=null;linkError.value='';
  history.replaceState(null,'',location.pathname+location.search+(same?o!.hash:''));
  if(same && restoreQueue())return;
  origin.value=null;tab.value='inbox';filter.value='all';chosen.value='';appState.searchQuery='';
}
const artRows=ref<ArtifactDecision[]>([]),artNext=ref<number|null>(null),artBusy=ref(false),artError=ref(''),artDenied=ref(false),linkedArt=ref<ArtifactDecision>(), openingArt=ref(false);
let artSeq=0;
async function loadArtifacts(append=false){
 const pid=appState.selectedProjectId, off=append?artNext.value:0, seq=++artSeq;
 if(!append){artRows.value=[];artNext.value=null;artDenied.value=false;}artError.value='';artBusy.value=false;
 if(!pid || !appState.me || off===null)return;
 artBusy.value=true;
 try{
  const data=await api<{items:ArtifactDecision[];has_more:boolean;next_offset:number|null}>('/api/v1/projects/'+encodeURIComponent(pid)+'/artifact-decisions?limit=40&offset='+off);
  if(seq!==artSeq)return;
  if(!Array.isArray(data.items) || typeof data.has_more!=='boolean' || (data.has_more&&(typeof data.next_offset!=='number'||!Number.isSafeInteger(data.next_offset)||data.next_offset<=off)))throw Error();
  const seen=new Set(artRows.value.map(x=>x.artifact_version_id));
  artRows.value=artRows.value.concat(data.items.map(x=>readArtifactDecision(x,pid)).filter(x=>x.can_review&&!seen.has(x.artifact_version_id)));
  artNext.value=data.has_more?data.next_offset:null;
 }catch(err){if(seq===artSeq){if(err instanceof ApiError && err.status===403){artDenied.value=true;artRows.value=[];artNext.value=null;}else artError.value='制品审核事项未能核实。';}}
 finally{if(seq===artSeq)artBusy.value=false;}
}
watch([queueOwner,()=>appState.projectSelectionSeq,revision],()=>loadArtifacts(),{immediate:true,flush:'sync'});
const artVisible=computed(()=>tab.value==='inbox' && filter.value==='all'?artRows.value.filter(x=>!queryText.value||[x.task_title,x.artifact_version_id,x.task_id].some(v=>v.toLowerCase().includes(queryText.value))):[]);
const selectedArt=computed(()=>link.value?linkedArt.value:artVisible.value.find(x=>chosen.value==='artifact:'+x.artifact_version_id));
async function openArtifact(a:ArtifactDecision){
 if(openingArt.value)return;
 const owner=queueOwner.value,selection=appState.projectSelectionSeq,vid=a.artifact_version_id,capturedLink=link.value;
 const current=()=>owner===queueOwner.value&&selection===appState.projectSelectionSeq&&selectedArt.value?.artifact_version_id===vid&&link.value===capturedLink;
 openingArt.value=true;
 try{
  const x=readArtifactDecision(await api<ArtifactDecision>(artifactPath(a.project_id,a.task_id,vid)),a.project_id,{task:a.task_id,version:vid,run:a.run_id||''});
  if(!current())return;
  if(x.version_number!==a.version_number || !x.can_review){showToast('该版本已不可办理，请查看最新状态。','error');revision.value++;return;}
  appState.artifactHandoff={pid:x.project_id,tid:x.task_id,vid,number:x.version_number,run:x.run_id,actor:appState.me!.id,session:appState.authSessionSeq};
  appState.activeTaskId=x.task_id;
 }catch{if(current())showToast('无法核实该版本的审核权限，未打开办理。','error');}
 finally{openingArt.value=false;}
}
function readLink(){
 linkError.value='';link.value=null;
 if(!location.hash.startsWith('#handoff?')){if(origin.value?.hash===location.hash)restoreQueue();else origin.value=null;return;}
 if(origin.value && origin.value.target!==location.hash)origin.value=null;
 const q=new URLSearchParams(location.hash.slice(9)),project=q.get('project')||'',task=q.get('task')||'',kind=q.get('decision')||'',request=q.get('request')||'';
 const valid=(v:string)=>/^[A-Za-z0-9_.-]{1,140}$/.test(v);
 const rid=q.get('requirement')||'',evt=q.get('event')||'';
 if(kind==='artifact'){const v=q.get('version')||'',run=q.get('run')||'';
  if(valid(project)&&valid(task)&&valid(v)&&(!run||valid(run)))link.value={project,task,kind,request:'',rid:'',event:'',version:v,run};
  else linkError.value='制品事项链接无效。';return;}
 if(kind==='qa'){if(valid(project)&&valid(rid)&&(!evt||valid(evt)))link.value={project,task:'',kind,request:'',rid,event:evt};
 else linkError.value='验收事项链接无效。';return;}
 if(!valid(project)||!valid(task)||!['blocked','review','mine','unassigned','delegation'].includes(kind)||(kind==='delegation'&&!valid(request))){linkError.value='事项链接无效。';return;}
 link.value={project,task,kind,request,rid:'',event:''};
}
function dropLink(){origin.value=null;focusQueue.value='';link.value=null;linkError.value='';if(location.hash.startsWith('#handoff?'))history.replaceState(null,'',location.pathname+location.search)}
onMounted(()=>{readLink();window.addEventListener('hashchange',readLink);window.addEventListener('daep:artifact-decided',qaUpdated);window.addEventListener('daep:qa-decided',qaUpdated)});
onUnmounted(()=>{window.removeEventListener('hashchange',readLink);window.removeEventListener('daep:artifact-decided',qaUpdated);window.removeEventListener('daep:qa-decided',qaUpdated)});
watch([link,()=>appState.startup.projects,()=>appState.me?.id],async([l],_,cleanup)=>{
 if(!l || !appState.me || appState.startup.projects!=='ready')return;
 if(!appState.projects.some(p=>p.id===l.project)){linkError.value='当前账号不可打开该项目事项。';return}
 let live=true;cleanup(()=>{live=false});
 try{if(appState.selectedProjectId!==l.project)await selectProject(l.project)}catch{if(live)linkError.value='项目未能加载，请稍后重试。';return;}
 if(!live || appState.selectedProjectId!==l.project)return;
 tab.value=l.kind==='delegation' || (l.kind==='qa' && l.event)?'waiting':l.kind==='blocked'?'blocked':'inbox';
 filter.value=tab.value==='blocked'?'blocked':'all';appState.searchQuery='';chosen.value=l.kind==='delegation'?l.request:l.kind+':'+l.task;
},{immediate:true});
// Resolve the original authorized object independently of the current agenda.
watch([link,()=>appState.selectedProjectId,()=>appState.projectSelectionSeq,()=>appState.authSessionSeq, ()=>appState.me?.id,revision,isReviewer],async([l,pid,_p,_a,me],_,cleanup)=>{
  const ctrl=new AbortController();cleanup(()=>ctrl.abort());
  linkedArt.value=undefined;linkedQa.value=undefined;linkedTask.value=undefined;directError.value='';directBusy.value=false;
  if(!l || l.project!==pid || !me)return;
  directBusy.value=true;
  try{
    if(l.kind==='artifact'){
      const v=l.version||'',x=await api<ArtifactDecision>(artifactPath(pid,l.task,v),{signal:ctrl.signal});
      if(!ctrl.signal.aborted)linkedArt.value=readArtifactDecision(x,pid,{task:l.task,version:v,run:l.run||''});
    }else if(l.kind==='qa'){
      const q=await api<QaDecision>(qaPath(pid,l.rid,l.event),{signal:ctrl.signal});
      if(!ctrl.signal.aborted)linkedQa.value=checkDecision(q,pid,l.rid,l.event);
    }else if(l.kind==='delegation'){
      const key=[pid,l.task,l.request].map(encodeURIComponent);
      const path='/api/v1/projects/'+key[0]+'/tasks/'+key[1]+'/outgoing-delegations/'+key[2];
      const d=await api<{id:string;task_id:string;project_id:string;requester_member_id:string;task_title:string;status:string;created_at?:string}>(path,{signal:ctrl.signal});
      if(!d || d.id!==l.request || d.task_id!==l.task || d.project_id!==pid || d.requester_member_id!==me || typeof d.task_title!=='string')throw Error();
      const status=({'PENDING':'待回应','EXPIRED':'已过期','ACCEPTED':'已接受','REJECTED':'已拒绝','CANCELLED':'已取消'} as Record<string,string>)[d.status]||'状态未核实';
      if(!ctrl.signal.aborted)linkedTask.value={title:d.task_title,status,raw:d.status,created:d.created_at};
    }else{
      const path='/api/v1/tasks/'+encodeURIComponent(l.task);
      const t=await api<{id:string;title:string;status:string;workflow_context:{project_id:string}}>(path,{signal:ctrl.signal});
      if(t.id!==l.task || t.workflow_context?.project_id!==pid)throw Error();
      if(!ctrl.signal.aborted)linkedTask.value={title:t.title,status:taskStatusMeta(t.status,appState.workflow?.stages).label,raw:t.status};
    }
  }catch{if(!ctrl.signal.aborted)directError.value='当前账号无法核实原事项，可能无权访问或记录不存在。';}
  finally{if(!ctrl.signal.aborted)directBusy.value=false;}
},{immediate:true,flush:'sync'});
function handoffLink(){
 const item=selectedItem.value, req=selectedRequest.value;
 if(!selectedTaskId.value || (!item && !req))return;
 const q=new URLSearchParams({project:appState.selectedProjectId,task:selectedTaskId.value,decision:req?'delegation':item!.reason});
 if(req)q.set('request',req.id);return '#handoff?'+q;
}
const selectedItem=computed(()=>!error.value && !pending.value && !chosen.value.startsWith('artifact:') && !qaChosen.value && tab.value!=='waiting'
  ?(link.value?visible.value.find(i=>link.value?.project===appState.selectedProjectId && i.id===link.value.task && i.reason===link.value.kind):(visible.value.find(i=>keyOf(i)===chosen.value)||visible.value[0])):undefined);
const selectedRequest=computed(()=>!qaChosen.value && tab.value==='waiting'?(link.value?outgoing.value.find(d=>link.value?.project===appState.selectedProjectId && d.task_id===link.value.task && d.id===link.value.request):(outgoing.value.find(i=>i.id===chosen.value)||outgoing.value[0])):undefined);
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
watch([focusQueue,pending,qaBusy,artBusy,()=>appState.startup.projectAgents],async([key,busy,qaLoading,artLoading])=>{
  if(!key || busy || qaLoading || artLoading)return;
  await nextTick();
  if(focusQueue.value!==key || link.value || pending.value || qaBusy.value)return;
  const row=document.getElementById(rowId(key)), fallback=document.getElementById('handoff-search');
  (row||fallback)?.focus();focusQueue.value='';
},{flush:'post'});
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
      <div class="day-summary"><p class="date">{{ today }}</p>
      <h1>我的工作台 · 今天轮到谁</h1>
      <p v-if="!appState.selectedProjectId && appState.startup.projects !== 'ready'">项目加载后可查看待办。</p>
      <p v-else-if="!appState.selectedProjectId">创建第一个项目，开始团队协作。</p>
      <p v-else-if="error">暂时无法更新项目动态</p>
      <p v-else-if="!feed">正在整理待办…</p>
      <p v-else-if="qaRows.some(q=>q.state==='PENDING')">有需求等待独立 QA 验收，见「轮到我」。</p>
      <p v-else-if="artRows.length">有制品版本等待审核，见「轮到我」。</p>
      <p v-else-if="counts.all"><strong>{{counts.all}}</strong> 项待办 · {{ waiting ? waiting + ' 项需优先处理' : counts.mine + ' 项由我负责' }}</p>
      <p v-else-if="isReviewer && !qaDenied && qaBusy" role="status">任务队列已读取，正在核对独立 QA 待办…</p>
      <p v-else-if="isReviewer && !qaDenied && qaError" role="status">当前任务队列为空；独立 QA 待办尚未核实。</p>
      <p v-else-if="isReviewer && !qaDenied && qaNext!==null">本页未见待处理事项，还有验收记录可继续加载。</p>
      <p v-else-if="!artDenied && (artBusy || artError || artNext!==null)">当前任务列表已读取，制品审核队列尚未全部核实。</p>
      <p v-else>当前查询范围内没有待办事项。</p></div>
      <div class="day-actions"><button v-if="(appState.startup.projects === 'ready' && !appState.selectedProjectId) || (appState.startup.projectWork === 'ready' && canCreateWorkItems && !isProjectClosed)" class="primary-action" @click="create">
        <span class="material-symbols-outlined" aria-hidden="true">add</span>
        {{ !appState.selectedProjectId ? '新建项目' : !appState.requirements.length ? '新建需求' : '新建任务' }}
      </button>
      <button v-else-if="appState.selectedProjectId" class="primary-action" @click="navigateTo('work')">查看看板<span class="material-symbols-outlined" aria-hidden="true">arrow_forward</span></button>
      <button v-if="appState.selectedProjectId" type="button" class="intake-link" @click="navigateTo('requirement-analysis')">原始需求录入与评审</button></div>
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
            <input id="handoff-search" type="search" maxlength="200" aria-label="筛选待办" v-model="appState.searchQuery" placeholder="搜索待办"/>
          </label>
        </header>
        <div v-if="tab==='inbox' && filters.length>1 && !error && !pending" class="scope">
          <button v-for="f in filters" :key="f.id" :aria-pressed="filter === f.id" @click="filter=f.id">{{f.label}} <span>{{f.count}}</span></button>
        </div>
        <div v-if="!artDenied && tab==='inbox' && filter==='all'" aria-label="制品版本审核队列">
          <button v-for="x in artVisible" :key="x.artifact_version_id" class="agenda-row qa-row" :id="rowId('artifact:'+x.artifact_version_id)" :aria-pressed="selectedArt?.artifact_version_id===x.artifact_version_id" @click="dropLink();chosen='artifact:'+x.artifact_version_id">
            <span class="row-copy"><strong>{{x.task_title}}</strong><small>制品审核 · v{{x.version_number}}</small></span><span class="material-symbols-outlined" aria-hidden="true">chevron_right</span>
          </button>
          <p v-if="artError" role="alert" class="quiet">{{artError}} <button @click="loadArtifacts()">重试</button></p>
          <button v-if="artNext!==null && !artBusy" @click="loadArtifacts(true)">加载更多制品审核</button>
        </div>
        <div v-if="isReviewer && !qaDenied && tab!=='blocked'" aria-label="独立 QA 验收队列">
          <button v-for="q in qaVisible" :key="q.requirement_id" :id="rowId('qa:'+q.requirement_id)" class="agenda-row qa-row" :aria-pressed="selectedQa?.requirement_id===q.requirement_id" @click="dropLink();chosen='qa:'+q.requirement_id">
            <span class="row-copy"><strong>{{q.title}}</strong><small>{{qaLabel(q)}}</small></span>
            <span class="material-symbols-outlined" aria-hidden="true">chevron_right</span>
          </button>
          <p v-if="qaBusy" role="status" class="quiet">正在核实验收事项…</p>
          <p v-if="qaError" role="alert" class="quiet">{{qaError}} <button @click="loadQa()">重试</button></p>
          <button v-if="qaNext!==null && !qaBusy" @click="loadQa(true)">加载更多验收记录</button>
        </div>
        <template v-if="tab==='waiting'">
          <StartupStatus section="projectAgents" label="已发起的协作委派" />
          <p v-if="appState.startup.projectAgents==='ready' && !outgoing.length" class="quiet">已读取的协作委派中，没有匹配的本人待回应请求。</p>
          <button v-for="d in outgoing" :key="d.id" :id="rowId(d.id)" class="agenda-row" :aria-pressed="d.id===selectedRequest?.id" @click="dropLink();chosen=d.id">
            <span class="row-copy"><strong>{{d.task_title||d.task_id}}</strong><small>我发起的协作委派 · 等待 {{d.to_name||'接收人'}} 回应</small></span>
          </button>
        </template>
        <div v-else-if="error" role="alert" class="empty">{{error}}<button @click="reload()">重新加载</button></div>
        <div v-else-if="pending && !visible.length" class="empty" role="status">正在更新…</div>
        <p v-else-if="!visible.length && (qaVisible.length || artVisible.length)" class="queue-foot">没有其他任务待办 <button @click="queryText ? appState.searchQuery='' : navigateTo('work')">{{queryText?'清除搜索':'查看全部任务'}}</button></p>
        <div v-else-if="!visible.length" class="empty">
          <span class="material-symbols-outlined" aria-hidden="true">{{queryText ? 'search_off' : 'task_alt'}}</span>
          {{ queryText ? '没有匹配的待办' : '暂无任务待办' }}
          <button v-if="queryText" @click="appState.searchQuery=''">清除搜索</button>
          <button v-else @click="navigateTo(appState.selectedProjectId ? 'work' : 'portfolio')">{{appState.selectedProjectId ? '查看全部任务' : '浏览项目'}}</button>
        </div>
        <button v-for="item in visible" v-else :key="item.id" :id="rowId(keyOf(item))" class="agenda-row" :data-reason="item.reason"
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
        <p v-if="linkError || directError" role="status" class="quiet">{{linkError || directError}}</p>
        <p v-else-if="directBusy" role="status" class="quiet">正在核实原事项…</p>
        <button v-if="link || linkError" type="button" class="text-light-primary text-sm underline" @click="backToQueue">{{origin?'返回原队列':'返回我的队列'}}</button>
        <section class="sheet handoff-detail">
          <header class="sheet-head"><h2>当前事项</h2><small>{{tab==='waiting'?'已发出的委派':tab==='blocked'?'我可见的阻塞':'当前身份待办'}}</small></header>
          <div v-if="selectedArt && !linkError && !directError" class="handoff-body">
            <h3>{{selectedArt.task_title}} · v{{selectedArt.version_number}}</h3>
            <p>制品版本：{{selectedArt.artifact_version_id}} · {{selectedArt.run_id?'Run '+selectedArt.run_id:'未记录 Run 关联'}}</p>
            <p v-if="selectedArt.review_status==='PENDING'">等待起点：{{selectedArt.created_at && Number.isFinite(Date.parse(selectedArt.created_at))?'制品提交于 '+formatTime(selectedArt.created_at):'未记录'}}</p>
            <p v-if="selectedArt.review_status!=='PENDING'">原版本审核结果：{{selectedArt.review_status==='APPROVED'?'已通过':'已驳回'}} · {{selectedArt.reviewed_at?formatTime(selectedArt.reviewed_at):'审核时间未记录'}} · 审核人：{{selectedArt.reviewed_by_member_id||'未记录'}}</p>
            <button v-if="selectedArt.can_review" class="primary-action" :disabled="openingArt" @click="openArtifact(selectedArt)">核对并办理此制品版本</button>
            <p v-else>只读结果，不再发起审核。</p>
            <a @click="rememberQueue($event,'artifact:'+selectedArt.artifact_version_id)" :href="artifactHash(selectedArt)" class="text-light-primary underline">此制品版本的事项链接</a>
          </div>
          <div v-else-if="selectedQa && !linkError && !directError" class="handoff-body">
            <h3>{{selectedQa.title}}</h3><p>{{qaLabel(selectedQa)}} · {{selectedQa.requirement_id}}</p>
            <p v-if="selectedQa.state==='PENDING'">等待起点未记录</p>
            <p v-if="selectedQa.decision">原验收决定：{{selectedQa.decision.decision==='APPROVE'?'通过':'驳回'}} · {{formatTime(selectedQa.decision.decided_at)}}</p>
            <button v-if="isReviewer && selectedQa.state==='PENDING' && !selectedQa.decision && !link?.event" class="primary-action" @click="appState.activeRequirementId=selectedQa.requirement_id">核对需求验收报告</button>
            <p v-else>此处仅查看结果，不重复发起审批。</p>
            <a @click="rememberQueue($event,'qa:'+selectedQa.requirement_id)" :href="qaHash(selectedQa.project_id,selectedQa,!!selectedQa.decision)" class="text-light-primary underline">{{selectedQa.decision?'本次验收回执链接':'当前需求验收链接'}}</a>
            <small>{{selectedQa.decision?'此链接固定到本次决定；后续重审不改变这张回执。':'此链接打开需求当前的验收状态，不固定某次办理轮次。'}}</small>
          </div>
          <div v-else-if="selectedTaskId && !linkError && !directError && (!link || (linkedTask && (selectedRequest ? linkedTask.raw==='PENDING' : linkedTask.raw===selectedItem?.status)))" class="handoff-body">
            <h3>{{selectedItem?.title || selectedRequest?.task_title || selectedTaskId}}</h3>
            <p>{{selectedItem ? reasons[selectedItem.reason] : '等待对方回应'}} · {{selectedItem?.requirement || selectedTaskId}}</p>
            <p>任务负责人：{{detail?.assignees?.map(a=>a.name).join('、') || (selectedItem?.unassigned ? '待分派':'未核实')}}</p>
            <p v-if="selectedRequest">接收人：{{selectedRequest.to_name || selectedRequest.to_member_id}}</p>
            <p>{{selectedRequest?.created_at && Number.isFinite(Date.parse(selectedRequest.created_at)) ? '等待起点（委派发起）：'+formatTime(selectedRequest.created_at) : '等待起点未记录'}}</p>
            <div class="flex flex-wrap gap-3"><button class="primary-action" data-testid="open-handoff-task" @click="openTask({id:selectedTaskId})">{{selectedItem ? actionLabel[selectedItem.reason] : '查看关联任务'}}</button>
              <a @click="rememberQueue($event,selectedRequest?.id || (selectedItem?keyOf(selectedItem):''))" :href="handoffLink()" class="text-light-primary underline">事项链接</a>
              <button v-if="detail" class="text-light-primary underline" @click="openEvidence(detail.id,detail.requirement_id,$event)">直接看交付依据</button>
            </div>
          </div>
          <div v-else-if="link && linkedTask && !directError && !linkError" class="handoff-body"><h3>{{linkedTask.title}}</h3><p>原事项当前状态：{{linkedTask.status}}</p><p v-if="link.kind==='delegation' && linkedTask.raw==='PENDING'">{{linkedTask.created && Number.isFinite(Date.parse(linkedTask.created))?'等待起点（委派发起）：'+formatTime(linkedTask.created):'等待起点未记录'}}</p><p>此视图仅供查阅，不重新发起办理。</p></div>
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
/* Keep the daily summary subordinate to the handoff queue, as in the compact prototype. */
.agenda .daybreak{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:17px 26px;border-radius:22px}
.agenda .daybreak h1{font-size:clamp(24px,2.4vw,32px);line-height:1.2;letter-spacing:-.035em;margin:3px 0}
.day-summary p{font-size:14px;line-height:1.45}.day-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.day-actions .primary-action,.day-actions .intake-link{margin:0;min-height:40px;padding:7px 14px;font-size:14px}
.day-actions .intake-link{background:#fff;color:#164782;border:1px solid #afc2d7;border-radius:20px;font-weight:600}
.qa-row .row-copy strong{color:#173b34;font-size:16px;font-weight:650}.qa-row .row-copy small{color:#36554a}
.qa-row:focus-visible,.day-actions button:focus-visible{outline:2px solid #206144;outline-offset:2px}
.queue-foot{display:flex;justify-content:space-between;gap:8px;align-items:center;flex-wrap:wrap;border-top:1px solid #e1e8e4;padding:9px 0;font-size:13px;color:#52625c}
.queue-foot button{color:#164782;text-decoration:underline}
@media(max-width:760px){.agenda .daybreak{align-items:flex-start;flex-direction:column;padding:14px 16px;gap:8px}.day-summary p{max-width:none}}
.handoff-tabs{display:flex;gap:8px;flex-wrap:wrap;margin:20px 0 8px}.handoff-tabs button{border:1px solid #bdc9c2;padding:6px 14px;border-radius:16px}.handoff-tabs [aria-pressed=true],.agenda-row[aria-pressed=true]{background:#e8f1ea;color:#163f30}.agenda-grid{grid-template-columns:minmax(260px,.88fr) minmax(0,1.35fr)}.handoff-body{padding:18px;display:grid;gap:12px}.handoff-body h3{font-weight:700;font-size:1.2rem}.handoff-body p,.handoff-detail small{color:#52625c;font-size:.88rem}.handoff-body .primary-action{position:static}
@media(max-width:780px){.agenda-grid{grid-template-columns:minmax(0,1fr)}.queue{max-height:42vh;overflow:auto}}
</style>
