// Run from web2.0: node --experimental-vm-modules tests/qa-handoff.contract.mjs
// Compiles and mounts the real SFCs. The transport is a fixture, not a real API or a browser.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import {stripTypeScriptTypes} from 'node:module';
import {parse,compileScript} from '@vue/compiler-sfc';
import * as vue from 'vue';

const read=p=>fs.readFileSync(p,'utf8');
let focusId='';const doc={getElementById(id){return {focus(){focusId=id;}}}};
globalThis.Document=class {};globalThis.ShadowRoot=class {};
const win=new EventTarget(), loc={hash:'',pathname:'/',search:''};
Object.assign(win,{setTimeout,clearTimeout,scrollTo(){}});
const context=vm.createContext({console,URLSearchParams,AbortController,Headers,document:doc,navigator:{platform:"Linux"},window:win,location:loc,history:{replaceState(){loc.hash=''}},setTimeout,clearTimeout,requestAnimationFrame:fn=>fn(),HTMLElement:class{}});
const mods=new Map();
function define(name,exports){const m=new vm.SyntheticModule(Object.keys(exports),function(){for(const [k,v] of Object.entries(exports))this.setExport(k,v)},{context,identifier:name});mods.set(name,m);return m;}
const {h,ref,reactive,nextTick,createRenderer}=vue;
define('vue',vue);
const uiStub={setup(_,ctx){return()=>h('section',ctx.slots.default?.())}};
const state=reactive({me:{id:'qa'},authSessionSeq:1,projectSelectionSeq:1,selectedProjectId:'p',projects:[{id:'p'}],searchQuery:'',tasks:[],requirements:[],myTaskGrants:[],myIssuedTaskGrants:[],activeRequirementId:null,myAgents:[],myCollaborationGrants:[],delegations:[], startup:{projects:'ready',projectWork:'ready',agents:'ready',projectAgents:'ready'}});
let backend, calls=[], toasts=[];
const api=(p,opts)=>{calls.push([p,opts?.method||'GET']);return backend(p,opts);};
class ApiError extends Error{constructor(status){super();this.status=status;}}
const rev=ref(true);define('store',{appState:state,api,isProjectClosed:ref(false),canCreateWorkItems:ref(false),currentWorkFunction:ref('tester'),currentProjectRole:ref('reviewer'),isReviewer:rev,navigateTo(id){state.activePage=id;},canAccessPage(){return true;},chooseProject(){},clearSession(){},isAdmin:ref(false),refreshCurrentProject(){},logout(){},refreshActiveView(){},restoreSession(){},roleDisplayLabel:ref('测试'),showToast(msg){toasts.push(msg);},dismissToast(){if(state.toast)state.toast.visible=false;},async selectProject(pid){state.selectedProjectId=pid;}});
define('api',{ApiError,formatTime:x=>x,taskStatusMeta:status=>({label:status}),workFunctionLabel:x=>x,formatApiDetail:(_,f)=>f});
define('webBuild',{webBuild:{revision:ref(null),backendRevision:ref(null),asset:ref(null),mismatch:ref(false),refreshNotice:ref(false)}});define('css',{});
define('workspace',{resultLabel:x=>x});define('stub',{default:uiStub});
async function load(p) {
 if(mods.has(p))return mods.get(p);
 let code=read(p);
 if(p.endsWith('.vue')){const result=parse(code,{filename:p});assert.equal(result.errors.length,0);code=compileScript(result.descriptor,{id:'fixture',inlineTemplate:true}).content;}
 const m=new vm.SourceTextModule(stripTypeScriptTypes(code,{mode:'transform'}),{context,identifier:p});mods.set(p,m);
 await m.link(async(id,parent)=>{
 if(id.endsWith('/webBuild'))return mods.get('webBuild');if(id.endsWith('.css'))return mods.get('css');if(id==='vue')return mods.get(id);if(id.endsWith('/store/appStore'))return mods.get('store');if(id.endsWith('/api'))return mods.get('api');if(id.endsWith('/workspace'))return mods.get('workspace');if(id.endsWith('.vue'))return mods.get('stub');
 return load(path.normalize(path.join(path.dirname(parent.identifier),id+'.ts')));
 });return m;
}
const vnode=(type,text='')=>({type,text,props:{},children:[],parent:null,getRootNode(){return doc;},addEventListener(){},removeEventListener(){}});
const renderer=createRenderer({createElement:vnode,createText:s=>vnode('#text',s),createComment:s=>vnode('#comment',s),setText:(n,s)=>n.text=s,setElementText(n,s){n.text=s;n.children=[]},patchProp:(n,k,_,v)=>n.props[k]=v,
 insert(n,p,a){if(n.parent){const j=n.parent.children.indexOf(n);if(j>=0)n.parent.children.splice(j,1);}n.parent=p;const i=p.children.indexOf(a);p.children.splice(i<0?p.children.length:i,0,n);},
 remove(n){if(n.parent){const i=n.parent.children.indexOf(n);if(i>=0)n.parent.children.splice(i,1);}},parentNode:n=>n.parent,nextSibling:n=>n.parent?.children[n.parent.children.indexOf(n)+1]||null,
 insertStaticContent(s,p,a){const n=vnode('static',s);n.parent=p;p.children.push(n);return[n,n];}});
const flatten=n=>[n,...n.children.flatMap(flatten)], words=n=>[(n.type==='#comment'?'':n.text),...n.children.map(words)].join('');
const ticks=async()=>{for(let j=0;j<3;j++){await new Promise(r=>setTimeout(r,0));await nextTick();}};
const templ=p=>load(p).then(async m=>{await m.evaluate();return m.namespace});
const Work=(await templ('src/views/WorkbenchView.vue')).default;
const MapView=(await templ('src/components/DeliveryEvidenceMap.vue')).default;
const evidence=(await templ('src/deliveryEvidence.ts'));
const qa=(await templ('src/qaHandoff.ts'));
const row={project_id:'p',requirement_id:'r',title:'QA 回归',state:'PENDING',ready_for_acceptance:true,decision:null};
const old={...row,state:'DECIDED',ready_for_acceptance:false,decision:{event_id:'ev1',decision:'REJECT',decided_at:'2026-12-01'}};
const pages=(items,more=false)=>({project_id:'p',items,has_more:more,next_offset:more?40:null});
const feed={project_id:'p',counts:{all:0,mine:0,review:0,unassigned:0,blocked:0},items:[],results:[]};
const versionRow={project_id:'p',task_id:'t',task_title:'精确制品',artifact_version_id:'vid1',version_number:1,run_id:'run1',can_review:true,review_status:'PENDING',created_at:'2026-12-20T01:00:00Z',reviewed_at:null,reviewed_by_member_id:null};
let exposeArtifact=false,submittedVersion=false, denyArtifact=false;
let denied=false, noFirst=true, fail=false, releaseQueue; const queuePending=new Promise(r=>{releaseQueue=r}); let stall=true;backend=async p=>{
 if(p.includes('/artifact-decisions?limit='))return {items:!exposeArtifact||submittedVersion||denyArtifact?[]:[versionRow],has_more:false,next_offset:null};
 if(p.endsWith('/tasks/t/artifact-decisions/vid1')){if(denyArtifact)throw new ApiError(403);return submittedVersion?{...versionRow,can_review:false,review_status:'APPROVED',reviewed_at:'2026-12-21T01:00:00Z'}:versionRow;}
 if(p.startsWith('/api/v1/me/workbench?'))return feed;
 if(p.includes('/qa-decisions?limit=')){if(stall)await queuePending;if(denied)throw new ApiError(403);if(fail)throw new ApiError(503);if(p.endsWith('offset=0')&&noFirst)return pages([],true);return pages([row]);}
 if(p.endsWith('/qa-decisions/r?event_id=ev1'))return old;
 if(p.endsWith('/qa-decisions/r?event_id=wrong'))return old;
 if(p.endsWith('/qa-decisions/r'))return row;
 if(p.includes('/outgoing-delegations/')){const id=p.split('/').pop();
   if(id==='missing')throw new ApiError(404);
   return {project_id:'p',task_id:'t',id,requester_member_id:id==='other'?'another':'qa',status:'EXPIRED',task_title:'过期委派'};
 }
 if(p.endsWith('/tasks/t'))return {id:'t',title:'已办任务',status:'DONE',workflow_context:{project_id:'p'}};
 throw Error('Unexpected '+p);
};
function mount(c){const parent=vnode('root'),app=renderer.createApp(c);app.config.warnHandler=(msg)=>{if(!msg.includes('resolve component: StatusTag'))throw Error(msg);};app.mount(parent);return {parent,app};}
const work=mount(Work);
const button=(root,name)=>flatten(root).find(n=>n.type==='button' && words(n).includes(name));
const click=n=>{assert.ok(n);n.props.onClick({currentTarget:{}});};
const hash=async s=>{loc.hash=s;win.dispatchEvent(new Event('hashchange'));await ticks();};
await ticks();
assert.match(words(work.parent),/正在核对独立 QA 待办/);assert.doesNotMatch(words(work.parent),/当前查询范围内没有待办/);
stall=false;releaseQueue();await ticks();
assert.match(words(work.parent),/还有验收记录可继续加载/);
fail=true;state.authSessionSeq++;await ticks();assert.match(words(work.parent),/独立 QA 待办尚未核实/);
fail=false;state.authSessionSeq++;await ticks();click(button(work.parent,'加载更多验收记录'));await ticks();
assert.ok(flatten(work.parent).some(n=>n.props.class==='queue-foot' && words(n).includes('没有其他任务待办')));
assert.ok(button(work.parent,'原始需求录入与评审'));
click(button(work.parent,'QA 回归'));await ticks();assert.match(words(work.parent),/等待起点未记录/);click(button(work.parent,'核对需求验收报告'));
assert.equal(state.activeRequirementId,'r');state.activeRequirementId=null;
state.searchQuery='QA';await new Promise(r=>setTimeout(r,250));await ticks();
const liveHash=qa.qaHash('p',row,false);
function clickLocalLink(){const a=flatten(work.parent).find(n=>n.type==='a' && n.props.href===liveHash);assert.ok(a);a.props.onClick({button:0,currentTarget:{getAttribute:()=>liveHash}});}
clickLocalLink();await hash(liveHash);assert.equal(state.searchQuery,'');assert.ok(button(work.parent,'返回原队列'));
await hash('');await new Promise(r=>setTimeout(r,250));await ticks();assert.equal(state.searchQuery,'QA');assert.equal(focusId,'handoff-row-qa:r');
clickLocalLink();await hash(liveHash);click(button(work.parent,'返回原队列'));await new Promise(r=>setTimeout(r,250));assert.equal(state.searchQuery,'QA');
clickLocalLink();await hash(liveHash);state.authSessionSeq++;await ticks();assert.ok(!button(work.parent,'返回原队列'));
await hash('');state.searchQuery='';await ticks();
await hash(qa.qaHash('p',row,false));assert.ok(!button(work.parent,'返回原队列'));assert.match(words(work.parent),/不固定某次办理轮次/);
await hash(qa.qaHash('p',old,true));assert.match(words(work.parent),/此链接固定到本次决定/);assert.match(words(work.parent),/原验收决定：驳回/);assert.ok(!button(work.parent,'核对需求验收报告'));
await hash('#handoff?project=p&requirement=r&decision=qa&event=wrong');assert.match(words(work.parent),/无法核实原事项/);assert.doesNotMatch(words(work.parent),/原验收决定：驳回/);
await hash('#handoff?project=p&task=t&decision=review');assert.match(words(work.parent),/原事项当前状态：DONE/);
const before=calls.length;
await hash('#handoff?project=p&task=t&decision=delegation&request=expired');assert.match(words(work.parent),/原事项当前状态：已过期/);
await hash('#handoff?project=p&task=t&decision=delegation&request=other');assert.match(words(work.parent),/无法核实原事项/);
await hash('#handoff?project=p&task=t&decision=delegation&request=missing');assert.match(words(work.parent),/无法核实原事项/);
assert.deepEqual(calls.slice(before).map(([p])=>p),['expired','other','missing'].map(id=>'/api/v1/projects/p/tasks/t/outgoing-delegations/'+id));
exposeArtifact=true;await hash('');state.authSessionSeq++;await ticks();click(button(work.parent,'精确制品'));await ticks();assert.match(words(work.parent),/制品提交于/);
const ah=qa.artifactHash(versionRow);await hash(ah);click(button(work.parent,'核对并办理此制品版本'));await ticks();
assert.equal(state.activeTaskId,'t');assert.equal(state.artifactHandoff.vid,'vid1');assert.equal(state.artifactHandoff.run,'run1');
state.activeTaskId=null;state.artifactHandoff=null;
submittedVersion=true;await hash('');await hash(ah);assert.match(words(work.parent),/原版本审核结果：已通过/);assert.ok(!button(work.parent,'核对并办理此制品版本'));
await hash(ah.replace('run1','run2'));assert.match(words(work.parent),/无法核实原事项/);denyArtifact=true;await hash(ah);assert.match(words(work.parent),/无法核实原事项/);
await hash('');denied=true;state.authSessionSeq++;await ticks();assert.ok(!flatten(work.parent).some(n=>n.props['aria-label']==='独立 QA 验收队列'));assert.match(words(work.parent),/我的工作台/);
work.app.unmount();
// Exercise the actual app shell's initial link and same-document hash navigation.
// Boot content is intentionally still displayed: this tests routing, not restored API data.
state.booting=true;state.activePage='overview';loc.hash='#handoff?project=p&task=t&decision=review';
const Shell=(await templ('src/App.vue')).default, shell=mount(Shell);
assert.equal(state.activePage,'workbench');state.activePage='overview';await hash('#ordinary');assert.equal(state.activePage,'overview');
await hash('#handoff?project=p&requirement=r&decision=qa');assert.equal(state.activePage,'workbench');
state.activePage='overview';state.me=null;await hash('#handoff?project=p&task=t&decision=review');assert.equal(state.activePage,'overview');
state.me={id:'qa'};await ticks();assert.equal(state.activePage,'workbench');shell.app.unmount();
const requests=[];let missingSnapshots=false;
context.fetch=async url=>{
  const p=String(url);requests.push(p);
  if(p.endsWith('/delegation-snapshots?limit=200'))return Response.json(missingSnapshots?{}:{project_id:'p',count:1,items:[{project_id:'p',task_id:'t',id:'expired',requester_member_id:'qa',status:'EXPIRED'}]},{status:missingSnapshots?404:200});
  if(/\/(members|requirements|tasks)$/.test(p))return Response.json([]);
  return Response.json({items:[],gates:{},config:{},policy:{}});
};
const actualStore=await templ('src/store/appStore.ts');
await actualStore.selectProject('p');await ticks();assert.equal(actualStore.appState.delegations[0].status,'EXPIRED');
await actualStore.loadCollaborationData();missingSnapshots=true;
await assert.rejects(actualStore.loadCollaborationData());
assert.equal(requests.filter(p=>p.endsWith('/delegation-snapshots?limit=200')).length,3);
assert.ok(requests.every(p=>!p.includes('/delegations?')));
// Application rejects missing or foreign Run identity instead of selecting the task's latest Run.
const exactRun={id:'old-run',project_id:'p',task_id:'t',requirement_id:'r'};
for(const invalid of [{...exactRun,id:''},{...exactRun,project_id:'another'},{...exactRun,requirement_id:undefined}]){
 assert.ok(evidence.runEvidenceIssue(invalid));evidence.openRunEvidence(invalid,{currentTarget:null});assert.equal(evidence.evidenceTarget.value,null);
}
evidence.openRunEvidence(exactRun,{currentTarget:null});assert.equal(evidence.evidenceTarget.value.runId,'old-run');evidence.closeEvidence(false);
evidence.openEvidence('t','',{currentTarget:null});assert.equal(evidence.evidenceTarget.value,null);assert.match(toasts.at(-1),/无法打开交付依据/);
const Report=(await templ('src/components/modals/RequirementAcceptanceModal.vue')).default;
let wrongProject=true;
backend=async url=>{assert.equal(url,'/api/v1/requirements/r/acceptance-report');return {project_id:wrongProject?'p2':'p',requirement_id:'r',title:'验收报告',status:'OPEN',tasks:[],acceptance_criteria:[],missing_delivery_evidence_task_ids:[],missing_artifact_version_task_ids:[]};};
state.activeRequirementId='r';const reportView=mount(Report);await ticks();
assert.match(words(reportView.parent),/未能核实此项目/);assert.ok(!button(reportView.parent,'验收通过'));
wrongProject=false;click(button(reportView.parent,'重新读取报告'));await ticks();assert.match(words(reportView.parent),/验收标准核对清单/);
reportView.app.unmount();state.activeRequirementId=null;
const pre={project_id:'p',task:{id:'t',status:'DONE'},requirement:{id:'r',current_status:'OPEN'},execution:{run_id:'run',status:'COMPLETED',is_current:true},assessment:'NOT_EVALUATED',reason:'ALREADY_DELIVERED',reviewer_authorized:true,
 delivery_receipt:{event_id:'signed',task_id:'t',run_id:'run',artifact_version_id:'artifact1',artifact_version_number:1},
 artifact:{association:'TASK_VERSION_IN_RUN_WINDOW',version_id:'not-signed',version_number:99}};
const lineage={state:'INTAKE_REVIEWED',intake:{id:'i1',title:'原始诉求',created_at:'2026-12-20'},analysis:{id:'a2',title:'已改进分析',version:2,author_type:'AGENT'},review:{id:'review2',decision:'APPROVE',reviewer_member_id:'reviewer2',decided_at:'2026-12-21'}};
let sourceVariant=lineage;
let tech={event_id:'te1',decision:'APPROVE',reviewer_member_id:'reviewer1',reviewed_at:'2026-12-22',artifact_version_id:'artifact1',artifact_version_number:1,run_id:'run',confirmed_criterion_ids:['c1']};
let standaloneBlocked=false,wrong=false,historical=false;backend=async p=>{
 if(p.endsWith('/tasks/t'))return {id:'t',title:'对象',status:'DONE',requirement_id:'r',workflow_context:{project_id:'p',run_id:'run'}};
 if(p.endsWith('/delivery-preflight') && standaloneBlocked)return {...pre,assessment:'BLOCKED',reason:'ACTIVE_WORK_PACKAGES_UNDELIVERED',technical_verification:tech,delivery_receipt:null,artifact:undefined};
 if(p.endsWith('/delivery-preflight'))return {...pre,technical_verification:tech,reason:historical?'HISTORICAL_RUN':pre.reason,execution:{...pre.execution,is_current:!historical},delivery_receipt:{...pre.delivery_receipt,run_id:wrong?'wrong':'run'}};
 if(p.endsWith('/acceptance-report'))return {source_lineage:sourceVariant,project_id:'p',requirement_id:'r',title:'需求',status:'OPEN',tasks:[{id:'t'}],acceptance_criteria:[]};
 if(p.endsWith('/artifact-versions'))return {manual_reworks:[]};throw Error('Unexpected '+p);
};
const map=mount(MapView),target=()=>({projectId:'p',taskId:'t',requirementId:'r',runId:'run'});
evidence.evidenceTarget.value=target();await ticks();
const byNode=id=>flatten(map.parent).find(n=>n.props['data-node']===id);
assert.match(words(byNode('origin')),/原始诉求/);click(byNode('analysis'));await ticks();assert.match(words(map.parent),/review2/);
assert.match(words(byNode('tech')),/技术审核已通过/);click(byNode('tech'));await ticks();assert.match(words(map.parent),/技术审定 te1/);
const node=()=>flatten(map.parent).find(n=>n.props['data-node']==='artifact');assert.match(words(node()),/已签收制品 v1/);click(node());await ticks();assert.match(words(map.parent),/正式交付回执 signed/);assert.doesNotMatch(words(map.parent),/not-signed|制品 v99/);
wrong=true;evidence.evidenceTarget.value=target();await ticks();assert.match(words(node()),/未核实/);assert.doesNotMatch(words(map.parent),/正式交付回执 signed/);
wrong=false;historical=true;evidence.evidenceTarget.value=target();await ticks();
assert.match(words(node()),/历史签收制品 v1/);assert.doesNotMatch(words(map.parent),/已正式交付/);
const gateNode=()=>flatten(map.parent).find(n=>n.props['data-node']==='gate');
assert.match(words(gateNode()),/历史签收已记录（非当前门禁）/);
assert.match(words(flatten(map.parent).find(n=>n.props['data-node']==='qa')),/当前需求 QA 验收/);
wrong=true;evidence.evidenceTarget.value=target();await ticks();assert.match(words(gateNode()),/未核验/);assert.doesNotMatch(words(gateNode()),/历史签收已记录/);
wrong=false;sourceVariant={state:'UNLINKED'};tech.artifact_version_id='new-unrelated';evidence.evidenceTarget.value=target();await ticks();assert.match(words(byNode('origin')),/未关联分析/);assert.match(words(byNode('tech')),/未核实/);
sourceVariant={...lineage,state:'ANALYSIS_REVIEWED',intake:undefined};tech.artifact_version_id='artifact1';tech.run_id='other';evidence.evidenceTarget.value=target();await ticks();assert.ok(!byNode('origin'));click(byNode('analysis'));await ticks();assert.match(words(map.parent),/未关联原始需求录入/);assert.match(words(byNode('tech')),/未核实/);
sourceVariant=undefined;tech.run_id='run';evidence.evidenceTarget.value=target();await ticks();assert.match(words(byNode('origin')),/未核实/);assert.match(words(byNode('tech')),/历史技术审核已通过/);
wrong=false;historical=false;standaloneBlocked=true;evidence.evidenceTarget.value=target();await ticks();
assert.match(words(byNode('tech')),/技术审核已通过/);assert.match(words(byNode('gate')),/已阻塞/);assert.match(words(node()),/未核实/);
standaloneBlocked=false;backend=async url=>{
 if(url.endsWith('/tasks/t'))return {id:'t',title:'对象',status:'DONE',requirement_id:'r',workflow_context:{project_id:'p',run_id:'run'}};
 if(url.endsWith('/delivery-preflight'))return {...pre,reason:'NO_PUBLISHED_RUN',delivery_receipt:null,artifact:undefined};
 if(url.endsWith('/acceptance-report'))return {project_id:'p',requirement_id:'r',title:'当前需求',tasks:[{id:'t'}],acceptance_criteria:[]};
 return {manual_reworks:[]};
};evidence.evidenceTarget.value=target();await ticks();assert.match(words(gateNode()),/不适用（传统工作流）/);
evidence.closeEvidence(false);map.app.unmount();
assert.equal(calls.filter(([,verb])=>verb!=='GET').length,0);
console.log('PASS: QA page continuation, pending handoff, immutable decision, mismatched decision denied, completed task direct read, unauthorized queue hidden, signed receipt, wrong-run receipt rejected; new requester-scoped outgoing delegation snapshot only; both store batch paths use pure-read snapshots without legacy fallback; QA unknown vs empty, stable history vs live state links, and initial/hashchange/session handoff routing.');
