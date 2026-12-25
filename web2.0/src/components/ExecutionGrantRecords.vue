<script setup lang="ts">
import { computed,ref,watch,onUnmounted } from 'vue';
import { api,appState,loadMyAgents } from '../store/appStore';
import { formatTime } from '../api';
import type { AgentTaskGrantItem } from '../types';
const props=defineProps<{mode:'agent'|'task';agentId?:string;taskId?:string;projectId?:string;liveTask?:boolean}>();
const records=ref<AgentTaskGrantItem[]>([]),pending=ref(false),error=ref(''),revoking=ref('');
let serial=0,epoch=0;
const key=computed(()=>JSON.stringify([appState.authSessionSeq,appState.projectSelectionSeq,appState.me?.id,props.mode,props.agentId,props.taskId,props.projectId,props.liveTask]));
const owner=()=>appState.me?.id;
const validContext=()=>!!owner()&&(props.mode==='agent'
  ? props.agentId===appState.modals.agentDetailId&&appState.myAgents.some(a=>a.id===props.agentId&&a.owner_member_id===owner())
  : !!props.taskId&&props.taskId===appState.activeTaskId&&props.projectId===appState.selectedProjectId&&appState.tasks.some(t=>t.id===props.taskId));
function matches(g:AgentTaskGrantItem) {
  return props.mode==='agent'?g.agent_id===props.agentId&&g.owner_member_id===owner():
    g.task_id===props.taskId&&g.project_id===props.projectId&&(props.liveTask||g.authorized_by_member_id===owner());
}
async function refresh() {
  const request=++serial,context=key.value;
  records.value=[];error.value='';pending.value=false;
  if(!validContext())return;
  pending.value=true;
  const live=()=>request===serial&&context===key.value&&validContext();
  try {
    const path=props.mode==='agent'?'/api/v1/agent-grants/me':props.liveTask?
      '/api/v1/tasks/'+encodeURIComponent(props.taskId||'')+'/agent-grants':'/api/v1/agent-grants/me/issued';
    const data=await api<{items:AgentTaskGrantItem[];task_id?:string}>(path);
    if(!live())return;
    if(!Array.isArray(data?.items)||(props.mode==='task'&&props.liveTask&&(data.task_id!==props.taskId||data.items.some(g=>!g||!matches(g)))))throw Error();
    if(data.items.some(g=>!g||typeof g.id!=='string'||!Array.isArray(g.scope)))throw Error();
    records.value=data.items.filter(matches);
  }catch{if(live())error.value='执行授权暂时无法读取，请重新核对。';}
  finally{if(live())pending.value=false;}
}
watch(key,()=>{epoch++;revoking.value='';void refresh();},{immediate:true,flush:'sync'});
watch(()=>appState.modals.executionGrant,(open,previous)=>{if(previous&&!open)void refresh();});
onUnmounted(()=>{serial++;epoch++;});
function effective(g:AgentTaskGrantItem) {
  const status=g.effective_status;
  if((status==='AUTHORIZED'||status==='ACCEPTED')&&g.expires_at&&Number.isFinite(Date.parse(g.expires_at))&&Date.parse(g.expires_at)<=Date.now())return 'EXPIRED';
  return status||'UNKNOWN';
}
const labels:Record<string,string>={AUTHORIZED:'待接受',ACCEPTED:'已接受',REVOKED:'已撤销',EXPIRED:'已过期',COMPLETED:'已完成'};
function issuerName(g:AgentTaskGrantItem) {
  const id=g.authorized_by_member_id;
  const name=id===appState.me?.id ? appState.me?.name : g.project_id===appState.selectedProjectId ?
    appState.projectMembers.find(m=>m.id===id)?.name : undefined;
  return name ? name+'（'+id+'）' : id;
}
function statusLabel(g:AgentTaskGrantItem){return labels[effective(g)]||'状态未核实'}
function expiry(g:AgentTaskGrantItem){return g.expires_at?.startsWith('9999-12-31')?'长期有效':g.expires_at&&Number.isFinite(Date.parse(g.expires_at))?formatTime(g.expires_at):'未核实'}
function canRevoke(g:AgentTaskGrantItem){return validContext()&&matches(g)&&(g.authorized_by_member_id===owner()||g.owner_member_id===owner())&&['ACCEPTED','AUTHORIZED'].includes(effective(g))}
async function revoke(g:AgentTaskGrantItem) {
  if(revoking.value||!canRevoke(g)||!window.confirm('确定撤销此项执行授权？'))return;
  const context=key.value,attempt=epoch;const live=()=>attempt===epoch&&context===key.value&&validContext();revoking.value=g.id;
  try {
    await api('/api/v1/agent-grants/'+encodeURIComponent(g.id),{method:'DELETE',body:JSON.stringify({reason:'在执行授权记录中撤销'})});
    if(!live())return;
    await Promise.all([refresh(),loadMyAgents().catch(()=>{})]);
  }catch{if(live()){await refresh();if(live())error.value='未能确认撤销结果，请重新核对授权状态。';}}
  finally{if(live())revoking.value='';}
}
</script>
<template>
  <section v-if="validContext()" :aria-label="mode==='agent'?'此 Agent 获得的执行授权':'当前任务执行授权'" class="rounded border min-w-0 border-light-outline-variant p-3 space-y-2 text-[12px] [overflow-wrap:anywhere]">
    <header class="flex items-center justify-between gap-2">
      <h3 class="font-semibold text-sm">{{mode==='agent'?'此 Agent 获得的执行授权':liveTask?'当前任务执行授权':'我签发的当前任务授权'}}</h3>
      <button type="button" :disabled="pending||!!revoking" class="text-light-primary underline shrink-0 whitespace-nowrap" @click="refresh">重新核对</button>
    </header>
    <p class="text-light-on-surface-variant">{{mode==='agent'?'Agent 所有人可管理收到的授权，不代表你可以为他人的任务签发。仅显示个人接口最近 200 条内本 Agent 的记录。':liveTask?'当前任务负责人签发，Agent 接受后按 Scope 执行；已接受不保证仍可执行，也不是任务状态。':'当前任务不可读取完整授权清单；仅显示你签发的最近 200 条个人记录中本任务的历史，不代表全部授权。'}}</p>
    <p v-if="pending" role="status">正在读取执行授权…</p>
    <p v-else-if="error" role="alert">{{error}}</p>
    <p v-else-if="!records.length">在当前可读取范围内未发现执行授权。</p>
    <div v-for="g in records" :key="g.id" :data-testid="'execution-grant-'+g.id" class="rounded p-2 border border-light-outline-variant space-y-1">
      <p class="flex flex-wrap justify-between gap-2"><strong>{{mode==='agent'?g.task_title||g.task_id:g.agent_name||g.agent_id}}</strong><span>{{statusLabel(g)}}</span></p>
      <p>项目：{{appState.projects.find(p=>p.id===g.project_id)?.name||g.project_id}} · 任务：{{g.task_id}}</p>
      <p>签发人：{{issuerName(g)}}<span v-if="mode==='task'"> · Agent 所有人：{{g.owner_name||g.owner_member_id}}</span></p>
      <p class="break-all">权限范围：{{g.scope.join('、')||'未核实'}}</p>
      <p>有效期：{{expiry(g)}}<span v-if="g.revoke_reason"> · 撤销原因：{{g.revoke_reason}}</span></p>
      <button v-if="canRevoke(g)" type="button" :disabled="!!revoking" class="text-light-error underline" @click="revoke(g)">撤销此授权</button>
    </div>
  </section>
</template>
