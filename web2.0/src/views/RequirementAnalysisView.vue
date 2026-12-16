<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { formatTime } from '../api';
import RequirementIntakePanel from './RequirementIntakePanel.vue';
import { api, appState, showToast } from '../store/appStore';
import type { RequirementItem } from '../types';

interface Analysis {
  id:string; project_id:string; title:string; description:string; acceptance_criteria:string[];
  business_context:string; scenarios:string[]; scope:string[]; risks:string[]; source_reference:string;
  author_type:string; author_member_id:string|null; author_agent_id:string|null;
  status:string; version:number; root_analysis_id?:string|null; supersedes_analysis_id?:string|null;
  created_at:string; updated_at:string; requirement_id?:string|null;
  reviews?:Array<{id:string;decision:string;comment:string;reviewer_member_id:string;created_at:string}>;
}
const items=ref<Analysis[]>([]);
const intakePanel=ref<{reload:()=>Promise<void>}|null>(null);
const selected=ref<Analysis|null>(null);
const loading=ref(false);
const busy=ref(false);
const filter=ref('');
const comment=ref('');
const decision=ref<'APPROVE'|'REJECT'|'CHANGES_REQUESTED'>('APPROVE');
const projectId=computed(()=>appState.selectedProjectId);
const filtered=computed(()=>filter.value?items.value.filter(x=>x.status===filter.value):items.value);
const canReview=computed(()=>['owner','manager','reviewer'].includes(appState.projects.find(p=>p.id===projectId.value)?.project_role||'')||appState.projects.find(p=>p.id===projectId.value)?.work_function==='product'||appState.me?.role==='admin');
async function load(){
  if(!projectId.value)return;loading.value=true;
  try{const r=await api<{items:Analysis[]}>(`/api/v1/projects/${projectId.value}/requirement-analyses?limit=100`);items.value=r.items||[];if(selected.value)selected.value=items.value.find(x=>x.id===selected.value?.id)||null;}
  catch(e){showToast(e instanceof Error?e.message:'需求分析加载失败','error');}
  finally{loading.value=false;}
}
async function review(){
  if(!selected.value||busy.value)return;busy.value=true;
  try{
    const result=await api<{status:string;requirement_id:string|null;decision:string}>(`/api/v1/projects/${projectId.value}/requirement-analyses/${selected.value.id}/review`,{method:'POST',body:JSON.stringify({decision:decision.value,comment:comment.value})});
    if(result.requirement_id)showToast(`审核通过，已自动创建正式需求 ${result.requirement_id}`,'success');
    else showToast(decision.value==='REJECT'?'已驳回需求分析':'已退回修改','success');
    comment.value='';await load();selected.value=items.value.find(x=>x.id===selected.value?.id)||null;
    await intakePanel.value?.reload();
    if(result.requirement_id) appState.requirements=await api<RequirementItem[]>(`/api/v1/projects/${projectId.value}/requirements`);
  }catch(e){showToast(e instanceof Error?e.message:'审核操作失败','error');}
  finally{busy.value=false;}
}
watch(projectId,()=>{selected.value=null;void load();});
onMounted(load);
</script>

<template>
  <section class="space-y-5">
    <header class="flex flex-wrap items-start justify-between gap-3"><div><p class="text-[11px] uppercase tracking-[.16em] text-light-on-surface-variant">Product / Intake</p><h1 class="text-2xl font-semibold mt-1">需求分析与评审</h1><p class="text-sm text-light-on-surface-variant mt-1">录入原始需求，由明确指派的项目 Agent 提交分析，再由有权限的成员评审。通过后系统创建正式需求。</p></div>
      <select v-model="filter" class="h-9 rounded border border-light-outline-variant bg-transparent px-3 text-sm"><option value="">全部状态</option><option value="SUBMITTED">待审核</option><option value="CONVERTED">已转正式需求</option><option value="REJECTED">已驳回</option><option value="CHANGES_REQUESTED">待修改</option></select></header>
    <RequirementIntakePanel ref="intakePanel" />
    <div class="grid sm:grid-cols-3 gap-3"><div class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-4"><p class="text-xs text-light-on-surface-variant">待审核</p><p class="text-2xl font-semibold mt-1">{{items.filter(x=>x.status==='SUBMITTED').length}}</p></div><div class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-4"><p class="text-xs text-light-on-surface-variant">已创建正式需求</p><p class="text-2xl font-semibold mt-1">{{items.filter(x=>x.requirement_id).length}}</p></div><div class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-4"><p class="text-xs text-light-on-surface-variant">全部分析记录</p><p class="text-2xl font-semibold mt-1">{{items.length}}</p></div></div>
    <div class="grid xl:grid-cols-[minmax(280px,.8fr)_minmax(0,1.4fr)] gap-4 items-start">
      <section class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest overflow-hidden"><div class="p-4 border-b border-light-outline-variant flex justify-between"><h2 class="font-semibold text-sm">分析记录</h2><button class="text-xs text-light-primary" @click="load">刷新</button></div>
        <div v-if="loading" class="p-8 text-center text-sm text-light-on-surface-variant">加载中…</div><div v-else-if="!filtered.length" class="p-8 text-center text-sm text-light-on-surface-variant">暂无需求分析记录。Agent 可通过项目需求分析 API 提交分析结果。</div>
        <button v-for="item in filtered" :key="item.id" class="w-full text-left p-4 border-b border-light-outline-variant/70 hover:bg-light-surface-container-low" :class="selected?.id===item.id?'bg-light-primary/5':''" @click="selected=item">
          <div class="flex justify-between gap-2"><span class="font-medium text-sm">{{item.title}}</span><span class="text-[10px] px-2 py-1 rounded-full bg-light-surface-container">{{item.status==='SUBMITTED'?'待审核':item.status==='CONVERTED'?'已创建':item.status==='REJECTED'?'已驳回':'待修改'}}</span></div>
          <p class="text-xs text-light-on-surface-variant mt-2">{{item.author_type==='AGENT'?'Agent':'Human'}} · v{{item.version}} · {{formatTime(item.created_at)}}</p>
          <p v-if="item.supersedes_analysis_id" class="text-[11px] text-light-primary mt-1">修订自：{{item.supersedes_analysis_id}}</p>
          <p v-if="item.requirement_id" class="text-xs text-light-primary mt-2">正式需求：{{item.requirement_id}}</p>
        </button>
      </section>
      <section class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-5 min-h-72">
        <template v-if="selected"><div class="flex flex-wrap items-start justify-between gap-3"><div><p class="text-xs text-light-on-surface-variant">分析详情 · {{selected.id}}</p><h2 class="text-lg font-semibold mt-1">{{selected.title}}</h2></div><span class="text-xs text-light-on-surface-variant">分析版本 v{{selected.version}}</span></div>
          <div v-if="selected.supersedes_analysis_id" class="mt-3 rounded-lg border border-light-outline-variant bg-light-surface-container-low p-3 text-xs text-light-on-surface-variant">这是第 {{selected.version}} 版分析，修订自 {{selected.supersedes_analysis_id}}。审核历史按每个版本独立记录。</div>
          <div class="mt-4 space-y-4 text-sm"><div><h3 class="text-xs font-semibold text-light-on-surface-variant mb-1">需求描述</h3><p class="whitespace-pre-wrap">{{selected.description}}</p></div><div v-if="selected.business_context"><h3 class="text-xs font-semibold text-light-on-surface-variant mb-1">业务背景</h3><p class="whitespace-pre-wrap">{{selected.business_context}}</p></div>
            <div v-if="selected.scenarios.length"><h3 class="text-xs font-semibold text-light-on-surface-variant mb-1">业务场景</h3><ul class="list-disc pl-5"><li v-for="x in selected.scenarios" :key="x">{{x}}</li></ul></div>
            <div v-if="selected.acceptance_criteria.length"><h3 class="text-xs font-semibold text-light-on-surface-variant mb-1">验收标准</h3><ul class="list-disc pl-5"><li v-for="x in selected.acceptance_criteria" :key="x">{{x}}</li></ul></div>
            <div v-if="selected.scope.length"><h3 class="text-xs font-semibold text-light-on-surface-variant mb-1">范围</h3><ul class="list-disc pl-5"><li v-for="x in selected.scope" :key="x">{{x}}</li></ul></div>
            <div v-if="selected.risks.length"><h3 class="text-xs font-semibold text-light-on-surface-variant mb-1">风险</h3><ul class="list-disc pl-5"><li v-for="x in selected.risks" :key="x">{{x}}</li></ul></div>
          </div>
          <div v-if="selected.status==='SUBMITTED'&&canReview" class="mt-6 pt-4 border-t border-light-outline-variant space-y-3"><h3 class="font-semibold text-sm">人工审核决策</h3><select v-model="decision" class="h-10 w-full rounded border border-light-outline-variant bg-transparent px-3 text-sm"><option value="APPROVE">审核通过并自动创建正式需求</option><option value="CHANGES_REQUESTED">退回修改</option><option value="REJECT">驳回</option></select><textarea v-model="comment" rows="3" maxlength="4000" placeholder="填写审核意见（可选）" class="w-full rounded border border-light-outline-variant bg-transparent p-3 text-sm"></textarea><button class="h-10 px-4 rounded bg-light-primary text-white text-sm disabled:opacity-50" :disabled="busy" @click="review">{{busy?'处理中…':decision==='APPROVE'?'审核通过并创建正式需求':decision==='REJECT'?'确认驳回':'退回修改'}}</button></div>
          <div v-else-if="selected.requirement_id" class="mt-5 p-3 rounded-lg bg-light-tertiary-container/40 text-sm">已生成正式 Requirement：<strong>{{selected.requirement_id}}</strong>。该记录与审核版本保持关联。</div>
          <div v-if="selected.reviews?.length" class="mt-5 border-t border-light-outline-variant pt-4"><h3 class="font-semibold text-sm mb-2">审核记录</h3><div v-for="r in selected.reviews" :key="r.id" class="text-xs py-2"><strong>{{r.decision}}</strong> · {{r.reviewer_member_id}} · {{formatTime(r.created_at)}}<p>{{r.comment}}</p></div></div>
        </template><div v-else class="min-h-60 flex items-center justify-center text-sm text-light-on-surface-variant">选择一条需求分析记录查看详情并审核。</div>
      </section>
    </div>
  </section>
</template>
