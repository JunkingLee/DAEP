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
// UI-only: the narrow-screen reader may explicitly jump to the already selected detail.
const detailPanel=ref<HTMLElement|null>(null);
function revealSelectedDetail(){
  detailPanel.value?.focus({preventScroll:true});
  detailPanel.value?.scrollIntoView({block:'nearest',inline:'nearest'});
}
</script>
<template>
 <ModalShell :open="!!target" title="交付证据地图" subtitle="同一对象的来源、执行与签收 · 只读" max-width-class="max-w-none" :wide="true" @close="closeEvidence()">
  <section v-if="target" class="evidence-paper" aria-label="三轨交付依据">
   <header class="evidence-head">
    <div><b>交付依据</b><small>来源、执行、签收独立核对</small></div>
    <div class="evidence-actions"><span class="evidence-readonly"><span class="material-symbols-outlined" aria-hidden="true">lock</span><span>只读事实</span></span><button type="button" class="e-action" @click="closeEvidence()">收起地图，返回原事项</button></div>
   </header>
   <p v-if="pending" class="evidence-notice" role="status">正在核对来源…</p>
   <p v-if="failure" class="evidence-notice is-error" role="alert">{{failure}} <button type="button" class="e-action" @click="refresh++">重新核验</button></p>
   <div class="map-layout">
    <div class="e-canvas">
     <div class="canvas-caption"><span>证据关系图</span><small>选择节点查看依据；同轨箭头仅表示阅读顺序。<span class="narrow-detail-hint">窄屏详情在图下方。</span></small><button type="button" class="e-action detail-jump" aria-controls="evidence-inspector" @click="revealSelectedDetail">查看所选节点详情</button></div>
     <div class="e-tracks">
      <div v-for="(lane,i) in lanes" :key="lane.label" class="e-track">
       <h3><span class="e-track-number" aria-hidden="true">0{{i+1}}</span>{{lane.label}}</h3>
       <ol :aria-label="lane.label+'证据轨道'">
        <li v-for="(n,j) in lane.nodes" :key="n.id">
         <button type="button" :data-node="n.id" :data-tone="n.tone" :aria-pressed="active===n.id" @click="active=n.id">
          <small><span class="node-indicator" aria-hidden="true">{{n.tone==='alert'?'!':n.tone==='verified'?'✓':'·'}}</span>{{n.label}}</small>
          <strong>{{n.value}}</strong>
         </button>
        </li>
       </ol>
      </div>
     </div>
     <div class="canvas-legend" aria-label="证据地图图例"><span><i class="legend-selected"></i>当前选中</span><span><i class="legend-alert"></i>已知阻塞</span><span><i class="legend-verified"></i>已核验签收</span><span><i class="legend-neutral"></i>其他记录 / 未核实</span></div>
    </div>
    <aside id="evidence-inspector" ref="detailPanel" tabindex="-1" aria-label="所选证据节点" class="e-inspector">
     <header><small>节点详情</small><h3 aria-live="polite">{{picked?.label}}</h3></header>
     <div class="e-detail" tabindex="0" aria-label="证据详情内容"><p class="e-picked-value" :data-tone="picked?.tone">{{picked?.value}}</p><p>{{picked?.detail}}</p></div>
     <p class="e-detail-note">节点反映已读取事实。运行结束、技术审核和需求 QA 是独立环节。</p>
    </aside>
   </div>
   <details class="history"><summary>历史返工依据 · 不作为本次签收</summary>
    <p v-if="!history">历史记录未核实</p><p v-else-if="!history.length">当前任务没有已记录的人工返工依据。</p>
    <p v-for="h in history" :key="h.id">旧制品 v{{h.source_version_number}} · {{h.source_version_id}} · {{h.run_id || '未关联 Run'}} · {{h.source_review_reason}}</p>
   </details>
  </section>
 </ModalShell>
</template>
<style scoped>
.evidence-paper {
 --e-page:var(--color-light-surface,#f6f6f8);
 --e-card:var(--color-light-surface-container-lowest,#fff);
 --e-line:var(--color-light-outline-variant,#e5e5ea);
 --e-ink:var(--color-light-on-surface,#1d1d1f);
 --e-muted:var(--color-light-on-surface-variant,#585860);
 --e-blue:var(--color-light-primary,#006bd6);
 --e-blue-bg:var(--color-light-on-primary-container,#e3efff);
 --e-red:var(--color-light-error,#dc2626);
 --e-red-bg:var(--color-light-error-container,#ffe4e6);
 --e-green:var(--color-success,#157b48);
 --e-green-bg:var(--color-success-container,#dcfce7);
 display:flex; flex-direction:column; gap:12px; min-width:0; color:var(--e-ink);
 overflow-wrap:anywhere; background:var(--e-page); border-radius:10px; padding:12px;
}
.evidence-head{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.evidence-head b{font-size:18px;display:block;font-weight:650}
.evidence-head small,.canvas-caption small{display:block;color:var(--e-muted);font-size:12px}
.evidence-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.evidence-readonly{display:inline-flex;align-items:center;gap:4px;font-size:12px;color:var(--e-muted)}
.evidence-readonly .material-symbols-outlined{font-size:15px}
.e-action{border:1px solid var(--e-line);border-radius:7px;padding:7px 10px;background:var(--e-card);font-size:12px;font-weight:600;color:var(--e-blue);white-space:normal}
.e-action:hover{background:var(--e-blue-bg)}
.evidence-notice{font-size:13px;background:var(--e-card);padding:9px 12px;border:1px solid var(--e-line);border-radius:8px}
.evidence-notice.is-error{border-color:var(--e-red);color:var(--color-light-on-error-container,#be123c);background:var(--e-red-bg)}
.map-layout{display:grid;grid-template-columns:minmax(0,1fr) minmax(230px,278px);gap:12px;align-items:start;min-width:0}
.e-canvas,.e-inspector{min-width:0;background:var(--e-card);border:1px solid var(--e-line);border-radius:10px;overflow:hidden}
.canvas-caption{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:11px 14px;border-bottom:1px solid var(--e-line);font-size:13px;font-weight:650;flex-wrap:wrap}
.canvas-caption small{font-weight:400}.narrow-detail-hint{display:none}
.e-tracks{padding:18px;display:grid;gap:18px;min-width:0;background-color:color-mix(in srgb,var(--e-card) 60%,var(--e-page));background-image:radial-gradient(var(--color-light-surface-container-highest,#cbd5e1) 1px,transparent 1px);background-size:20px 20px}
.e-track{min-width:0;display:grid;gap:10px}
.e-track h3{display:flex;align-items:center;gap:7px;font-size:13px;font-weight:700;color:var(--e-ink)}
.e-track-number{display:inline-flex;align-items:center;justify-content:center;min-width:24px;min-height:24px;font-size:11px;color:var(--e-blue);background:var(--e-blue-bg);border-radius:5px;font-weight:600}
.e-track ol{display:flex;gap:18px;min-width:0;margin:0;padding:0;list-style:none}
.e-track li{position:relative;flex:1;min-width:0;list-style:none}
.e-track li+li:before{position:absolute;left:-17px;top:50%;transform:translateY(-50%);font-size:15px;font-weight:600;line-height:1;content:'→';color:var(--e-blue)}
.e-track button{display:flex;flex-direction:column;gap:7px;text-align:left;width:100%;height:100%;min-height:89px;border:1px solid var(--e-line);border-radius:9px;background:var(--e-card);padding:11px;box-shadow:0 1px 3px #0f172a0d}
.e-track button:hover{border-color:var(--e-blue)}
.e-track small{font-size:12px;font-weight:600;line-height:1.4;color:var(--e-muted);display:flex;align-items:flex-start;gap:5px}
.node-indicator{display:inline-flex;flex-shrink:0;width:16px;height:16px;align-items:center;justify-content:center;background:var(--e-page);color:var(--e-muted);border-radius:4px;font-size:12px;font-weight:700}
.e-track strong{font-size:14px;font-weight:650;line-height:1.4;overflow-wrap:anywhere;color:var(--e-ink)}
.e-track [data-tone=alert]{border-color:var(--e-red);background:color-mix(in srgb,var(--e-red-bg) 50%,var(--e-card))}
.e-track [data-tone=alert] .node-indicator{background:var(--e-red-bg);color:var(--e-red)}
.e-track [data-tone=alert] strong,.e-picked-value[data-tone=alert]{color:var(--color-light-on-error-container,#be123c)}
.e-track [data-tone=verified] .node-indicator{background:var(--e-green-bg);color:var(--e-green)}
.e-track [data-tone=verified] strong,.e-picked-value[data-tone=verified]{color:var(--e-green)}
.e-track [aria-pressed=true]{outline:2px solid var(--e-blue);outline-offset:1px;border-color:var(--e-blue);background:color-mix(in srgb,var(--e-blue-bg) 35%,var(--e-card))}
.e-track [aria-pressed=true][data-tone=alert]{background:color-mix(in srgb,var(--e-red-bg) 50%,var(--e-card))}
.canvas-legend{display:flex;align-items:center;gap:14px;flex-wrap:wrap;padding:10px 14px;border-top:1px solid var(--e-line);font-size:11px;color:var(--e-muted)}
.canvas-legend span{display:flex;align-items:center;gap:5px}
.canvas-legend i{display:inline-block;height:10px;width:10px;border-radius:2px;border:1px solid var(--e-line);background:var(--e-card)}
.canvas-legend .legend-selected{border:2px solid var(--e-blue)}
.canvas-legend .legend-alert{border-color:var(--e-red);background:var(--e-red-bg)}
.canvas-legend .legend-verified{border-color:var(--e-green);background:var(--e-green-bg)}
.e-inspector{display:flex;flex-direction:column}
.e-inspector:focus-visible,.e-detail:focus-visible{outline:2px solid var(--e-blue);outline-offset:-3px}
.detail-jump{display:none}
.e-inspector header{padding:13px 15px;border-bottom:1px solid var(--e-line);flex-shrink:0}
.e-inspector header small{color:var(--e-muted);font-size:12px}
.e-inspector h3{font-size:16px;font-weight:650;margin-top:4px}
.e-detail{padding:14px 15px;font-size:13px;line-height:1.65;display:flex;flex-direction:column;gap:10px;color:var(--e-muted);min-height:0;overflow-y:auto;overscroll-behavior:contain}
.e-picked-value{font-weight:650;color:var(--e-ink);font-size:15px}
.e-detail-note{border-top:1px solid var(--e-line);padding:11px 15px;font-size:12px;color:var(--e-muted);flex-shrink:0}
.history{background:var(--e-card);border:1px solid var(--e-line);border-radius:9px;padding:10px 13px;font-size:12px;line-height:1.65}
.history summary{cursor:pointer;font-weight:600;color:var(--e-ink)}
.history p{margin-top:8px;color:var(--e-muted)}
.evidence-paper button:focus-visible,.history summary:focus-visible{outline:3px solid var(--e-blue);outline-offset:3px}
@media(min-width:1001px){.e-inspector{contain:size;align-self:stretch;min-height:230px;max-height:calc(100dvh - 180px)}.e-detail{flex:1}}
@media(max-width:1000px){.map-layout{grid-template-columns:minmax(0,1fr)}.narrow-detail-hint{display:inline}.detail-jump{display:inline-flex}.e-detail{overflow-y:visible}}
@media(max-width:600px){
 .evidence-paper{padding:6px;gap:8px}
 .evidence-head b{font-size:15px}.evidence-head small{display:none}
 .evidence-actions{gap:5px}.e-action{padding:5px 7px}
 .canvas-caption{padding:7px 9px;font-size:12px}.canvas-caption small{font-size:10px}
 .e-tracks{padding:9px;gap:10px}.e-track{gap:5px}.e-track h3{font-size:12px}.e-track-number{min-height:19px;min-width:20px}
 .e-track ol{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
 .e-track li+li:before{display:none}
 .e-track button{gap:3px;min-height:65px;padding:6px;border-radius:7px}
 .e-track small{font-size:10px;gap:3px}.node-indicator{width:13px;height:13px}
 .e-track strong{font-size:12px;line-height:1.35;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden}
 .canvas-legend{padding:6px 8px;gap:7px;font-size:10px}
 .e-inspector header,.e-detail,.e-detail-note{padding:9px 12px}
}
</style>
