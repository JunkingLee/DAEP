<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import ModalShell from './ModalShell.vue';
import { api, appState } from '../store/appStore';
import { closeEvidence, evidenceTarget, reasonText, signedReceipt, stateText, type Preflight } from '../deliveryEvidence';
import type { ManualArtifactRework } from '../types';

type Source = {id:string;title:string;status:string;requirement_id:string;workflow_context?:{kind:string;project_id:string;run_id?:string;run_status?:string}};
type Lineage={state:string;intake?:{id:string;title:string;created_at:string};analysis?:{id:string;title:string;version:number;author_type:string};review?:{id:string;decision:string;reviewer_member_id:string;decided_at:string}};
type Report = {source_lineage?:Lineage;project_id:string;requirement_id:string;title:string;status:string;acceptance_criteria:{index:number;text:string}[];tasks:{id:string}[]; ready_for_acceptance:boolean};
const source=ref<Source>(),report=ref<Report>(),pre=ref<Preflight>(), history=ref<ManualArtifactRework[]>();
const pending=ref(false), failure=ref(''), refresh=ref(0), active=ref('gate');
const target=evidenceTarget;
watch([() => appState.authSessionSeq, () => appState.projectSelectionSeq, () => appState.me?.id],()=>closeEvidence(false),{flush:'sync'});
watch([target,refresh],async ([t],_,cleanup)=>{
  let live=true;cleanup(()=>{live=false});
  source.value=undefined;report.value=undefined;pre.value=undefined;history.value=undefined;failure.value='';active.value='gate';pending.value=!!t;
  if (!t) return;
  try {
    const path='/api/v1/tasks/'+encodeURIComponent(t.taskId);
    const data=await api<Source>(path);
    if(!live)return;
    if(data.id!==t.taskId || data.requirement_id!==t.requirementId || data.workflow_context?.project_id!==t.projectId) throw Error();
    source.value=data;
    const run=t.runId || data.workflow_context.run_id;
    const checks:Promise<void>[]=[];
    if(run)checks.push(api<Preflight>('/api/v1/projects/'+encodeURIComponent(t.projectId)+'/workflow-runs/'+encodeURIComponent(run)+'/delivery-preflight').then(r=>{
      if(!live)return;
      if(r.project_id!==t.projectId||r.task?.id!==t.taskId||r.requirement?.id!==t.requirementId||r.execution?.run_id!==run
        ||typeof r.execution.is_current!=='boolean'||typeof r.reviewer_authorized!=='boolean'
        ||!['BLOCKED','NOT_EVALUATED','NO_KNOWN_BLOCKER'].includes(r.assessment)
        || (r.assessment!=='NOT_EVALUATED' && (!r.reviewer_authorized || !r.execution.is_current)))throw Error();
      pre.value=r;
      if(r.assessment==='BLOCKED' && r.related?.task_id)active.value='related';
    }));
    checks.push(api<Report>('/api/v1/requirements/'+encodeURIComponent(t.requirementId)+'/acceptance-report').then(r=>{
      if(!live)return;
      if(r.project_id!==t.projectId||r.requirement_id!==t.requirementId||!r.tasks?.some(x=>x.id===t.taskId)||!Array.isArray(r.acceptance_criteria))throw Error();
      report.value=r;
    }));
    checks.push(api<{manual_reworks?:ManualArtifactRework[]}>(path+'/artifact-versions').then(r=>{
      if(!live)return;
      if(!Array.isArray(r.manual_reworks))throw Error();
      history.value=r.manual_reworks.filter(x=>x.task_id===t.taskId && x.source_version_id);
    }));
    const results=await Promise.allSettled(checks);
    if(live && results.some(r=>r.status==='rejected'))failure.value='部分依据未能核实。已读取的事实仍可查看，不能据此判定放行。';
  }catch{if(live)failure.value='无法核实此项目、任务和需求的关联。内容可能已变更，或当前账号无权读取。'}
  finally{if(live)pending.value=false}
},{immediate:true,flush:'sync'});
type Node={id:string;label:string;value:string;detail:string;tone?:'alert'|'verified'};
const textId=(x:unknown):x is string=>typeof x==='string' && !!x.trim();
function provenanceNodes(l:Lineage|undefined):Node[]{
 const unknown={id:'origin',label:'需求来源',value:'未核实',detail:'当前报告没有可验证的来源链；不推断为人工直建或 Agent 分析。'};
 if(!l)return [unknown];
 if(l.state==='UNLINKED')return [{id:'origin',label:'需求来源',value:'未关联分析',detail:'未找到关联分析。可能是直接创建或历史未记录，不能据此确认创建方式。'}];
 const a=l.analysis,h=l.review,i=l.intake;
 if(!['INTAKE_REVIEWED','ANALYSIS_REVIEWED'].includes(l.state) || !a || !h || !textId(a.id) || !textId(a.title)
    || !Number.isSafeInteger(a.version) || a.version<1 || !textId(h.id) || h.decision!=='APPROVE'
    || !textId(h.reviewer_member_id) || !textId(h.decided_at))return [unknown];
 if(l.state==='INTAKE_REVIEWED' && (!i || !textId(i.id) || !textId(i.title) || !textId(i.created_at)))return [unknown];
 return [
   ...(l.state==='INTAKE_REVIEWED' && i?[{id:'origin',label:'原始需求录入',value:i.title,detail:i.id+' · 录入于 '+i.created_at}]:[]),
   {id:'analysis',label:'分析与人工审定',value:'分析 v'+a.version+' 已通过',detail:a.title+' · '+a.id+' · '+(a.author_type==='AGENT'?'Agent 分析':a.author_type==='MEMBER'?'成员分析':'分析作者类型未核实')+'；审定 '+h.id+' · 审核人 '+h.reviewer_member_id+' · '+h.decided_at+(l.state==='ANALYSIS_REVIEWED'?'；未关联原始需求录入。':'')},
 ];
}
const lanes=computed(()=>{
 const r=report.value,p=pre.value,s=source.value;
 const run=target.value?.runId || s?.workflow_context?.run_id;
 const same=!!p && p.execution.is_current;
 const receipt=signedReceipt(p);
 const historicalSigned=!!receipt && !same;
 const gate=same && p?.reviewer_authorized && p.assessment==='NOT_EVALUATED' && p.reason==='NO_PUBLISHED_RUN'?'不适用（传统工作流）':historicalSigned?'历史签收已记录（非当前门禁）':receipt && same && p?.reason==='ALREADY_DELIVERED'?'已正式交付':p?.assessment==='BLOCKED'?'已阻塞':p?.assessment==='NO_KNOWN_BLOCKER'?'本次未发现阻塞':'未核验';
 const artifact=same && p?.assessment==='NO_KNOWN_BLOCKER' && p?.artifact?.association==='TASK_VERSION_IN_RUN_WINDOW' ? p.artifact : undefined;
 const version=receipt?.artifact_version_id || artifact?.version_id, number=receipt?.artifact_version_number ?? artifact?.version_number;
 const tv=p?.technical_verification;
 // Later delivery gates may block after a real technical signature but before the API emits a delivery candidate.
 const standalone=!!p && same && p.assessment==='BLOCKED' && !p.artifact && !p.delivery_receipt;
 const matchesVersion=standalone ? !!tv && textId(tv.artifact_version_id) && Number.isSafeInteger(tv.artifact_version_number) && tv.artifact_version_number>0 :
   textId(version) && Number.isSafeInteger(number) && Number(number)>0 && tv?.artifact_version_id===version && tv.artifact_version_number===number;
 const tech=p?.reviewer_authorized && tv && tv.decision==='APPROVE' && textId(tv.event_id) && textId(tv.reviewer_member_id) && textId(tv.reviewed_at)
   && matchesVersion
   && textId(run) && tv.run_id===run && Array.isArray(tv.confirmed_criterion_ids) && tv.confirmed_criterion_ids.every(textId) ? tv : undefined;
 return [
 {label:'来源',nodes:[...provenanceNodes(r?.source_lineage),
  {id:'requirement',label:'正式需求',value:r?.title || '未核实',detail:r?r.requirement_id:'尚无可核验的需求报告。'},
  {id:'criteria',label:'验收标准',value:r?(r.acceptance_criteria.length+' 项标准'):'未核实',detail:r?r.acceptance_criteria.map(c=>c.text).join('；')||'该报告没有标准。':'未取得当前需求标准。'},
 ]},
 {label:'执行',nodes:[
  {id:'task',label:'当前任务',value:s?.title||'未核实',detail:s?s.id+' · '+stateText(s.status):'尚未验证任务归属。'},
  {id:'run',label:p&&!same?'历史运行':'工作流运行',value:stateText(p?.execution.status || (!target.value?.runId?s?.workflow_context?.run_status:undefined)),detail:run?'Run '+run+(same?' · 当前运行':' · 不能推断已交付'):'没有可核验的发布版 Run。'},
  ...(p?.assessment==='BLOCKED' && p.related?.task_id?[{id:'related',label:p.related.kind==='WORK_PACKAGE'?'阻塞工作包':'阻塞任务',value:p.related.work_package_id || p.related.task_id,tone:'alert',detail:'服务端首个已知阻塞 · 任务 '+p.related.task_id+(p.related.kind==='WORK_PACKAGE'?' · '+(p.related.task_done?'任务已完成':'任务未完成')+' · '+(p.related.has_artifact?'已提交制品':'缺制品'):'')}]:[]),
  {id:'artifact',label:p&&!same?'此历史运行依据':'本次交付依据',value:receipt?(same?'已签收制品 v':'历史签收制品 v')+receipt.artifact_version_number:artifact?'制品 v'+artifact.version_number:'未核实',detail:receipt?receipt.artifact_version_id+' · 正式交付回执 '+receipt.event_id+' · Run '+receipt.run_id:artifact?artifact.version_id+' · 按任务和运行时间窗核对，不等于显式绑定。':'没有本次预检确认的制品版本；不以旧版补齐。'},
 ]},
 {label:'签收',nodes:[
  {id:'tech',label:'制品技术核验',value:tech?(same?'技术审核已通过':'历史技术审核已通过'):'未核实',detail:tech?'技术审定 '+tech.event_id+' · 审核人 '+tech.reviewer_member_id+' · '+tech.reviewed_at+' · 制品 '+tech.artifact_version_id+'（v'+tech.artifact_version_number+'） · Run '+tech.run_id+' · 核对标准 '+tech.confirmed_criterion_ids.length+' 项。不是需求 QA 签收。':'未取得与此运行、制品版本相符的技术审定记录。不据此认定技术未通过。'},
  {id:'gate',label:'任务交付核验',value:gate,tone:receipt && same && p?.reason==='ALREADY_DELIVERED'?'verified':p?.assessment==='BLOCKED'?'alert':undefined,detail:(historicalSigned?'此回执只记录所选历史 Run 的交付，不代表当前 Run 已放行。':p?.reason?reasonText[p.reason]||'服务端返回尚未识别的核验原因。':p?.assessment==='NO_KNOWN_BLOCKER'?'最终以提交时服务端复核为准。':'未取得可验证的交付结论。')+(p?' · '+(p.reviewer_authorized?'有交付审核资格':'无交付审核资格'):'')},
  {id:'qa',label:'当前需求 QA 验收',value:stateText(r?.status || p?.requirement.current_status),tone:r?.status==='ACCEPTED'?'verified':undefined,detail:'仅展示当前需求状态；运行结束、任务完成或具备办理资格，都不等于 QA 已签收。'},
 ]},
 ] as {label:string;nodes:Node[]}[];
});
const picked=computed(()=>lanes.value.flatMap(l=>l.nodes).find(n=>n.id===active.value));
</script>
<template>
 <ModalShell :open="!!target" title="交付证据地图" subtitle="同一对象的来源、执行与签收 · 只读" max-width-class="max-w-[1400px]" @close="closeEvidence()">
  <section v-if="target" class="evidence-paper" aria-label="三轨交付依据">
   <header><b>交付依据</b><button class="e-action" @click="closeEvidence()">收起地图，返回原事项</button></header>
   <p v-if="pending" role="status">正在核对来源…</p>
   <p v-if="failure" role="alert">{{failure}} <button class="e-action" @click="refresh++">重新核验</button></p>
   <div class="map-layout"><div class="e-tracks">
    <div v-for="(lane,i) in lanes" :key="lane.label" class="e-track"><h3>{{lane.label}}</h3>
     <ol><li v-for="(n,j) in lane.nodes" :key="n.id"><button :data-node="n.id" :data-tone="n.tone" :aria-pressed="active===n.id" @click="active=n.id">
      <small>0{{i+1}}.{{j+1}} · {{n.label}}</small><strong>{{n.value}}</strong>
     </button></li></ol>
    </div>
   </div><aside aria-label="所选证据节点"><small>节点说明</small><h3>{{picked?.label}}</h3><p>{{picked?.detail}}</p></aside></div>
   <details class="history"><summary>历史返工依据 · 不作为本次签收</summary>
    <p v-if="!history">历史记录未核实</p><p v-else-if="!history.length">当前任务没有已记录的人工返工依据。</p>
    <p v-for="h in history" :key="h.id">旧制品 v{{h.source_version_number}} · {{h.source_version_id}} · {{h.run_id || '未关联 Run'}} · {{h.source_review_reason}}</p>
   </details>
  </section>
 </ModalShell>
</template>
<style scoped>
.evidence-paper{background-color:#faf8ef;background-image:radial-gradient(#ded9c8 1px,transparent 1px);background-size:14px 14px;padding:clamp(10px,2vw,25px);border:1px solid #d3cbb6;border-radius:9px;color:#202d2a;overflow-wrap:anywhere}
.evidence-paper header,.e-track,.map-layout{display:flex;gap:12px}.evidence-paper header{justify-content:space-between;align-items:center;margin-bottom:14px}.evidence-paper header b{font-size:1.3rem}.e-action{color:#005a55;text-decoration:underline}.map-layout{align-items:stretch}.e-tracks{flex:1;min-width:0}.e-track{align-items:center;border-top:1px dashed #aca58d;padding:13px 0}.e-track h3{font-weight:700;color:#495953;font-size:.84rem}.e-track ol{flex:1;display:flex;gap:16px;min-width:0}.e-track li{position:relative;flex:1;min-width:0;list-style:none}.e-track li+li:before{position:absolute;left:-15px;top:38%;content:'→';color:#6f7864}.e-track button{width:100%;height:100%;text-align:left;border:1px solid #aca58d;background:#fffef8;border-radius:5px;padding:8px;display:flex;flex-direction:column}.e-track small,aside small{font-size:.72rem;color:#526358}.e-track strong{font-size:.95rem}.e-track [data-tone=alert]{border-color:#a24728;color:#882f19;background:#fff1e6}.e-track [data-tone=verified]{color:#17634a}.e-track [aria-pressed=true]{outline:2px solid #35594b;outline-offset:1px}.map-layout aside{width:22%;border-left:1px solid #c5bda8;padding:10px}.map-layout aside h3{font-weight:700}.map-layout aside p,.history{font-size:.82rem}.history{border-top:1px dashed #aca58d;padding-top:8px}.history summary{cursor:pointer}.evidence-paper button:focus-visible{outline:3px solid #027e87}
@media(max-width:760px){.map-layout{display:block}.map-layout aside{width:100%;border-left:0;border-top:1px solid #c5bda8;padding:6px 0}.e-track{gap:5px;padding:9px 0}.e-track h3{writing-mode:vertical-rl}.e-track ol{gap:9px}.e-track li+li:before{left:-9px;font-size:8px}.e-track button{padding:4px}.e-track small{font-size:10px}.e-track strong{font-size:12px}}
</style>