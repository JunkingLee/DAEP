<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { projectRoleLabel, taskStatusMeta, workFunctionLabel } from '../api';
import StatusTag from '../components/StatusTag.vue';
import ProjectMembersPanel from '../components/ProjectMembersPanel.vue';
import ProjectRoleSelfService from '../components/ProjectRoleSelfService.vue';
import {
  api,
  appState,
  currentProject,
  currentProjectRole,
  isAdmin,
  isManager,
  isReviewer,
  loadProjects,
  navigateTo,
  selectProject,
  showToast,
} from '../store/appStore';


type ProjectExecution = {
  id:string; task_id:string; workflow_run_id:string; stage_key:string; profile_key:string;
  status:string; worker_outcome:string|null; created_at:string; worker_finished_at:string|null;
  retry_of_execution_id:string|null; superseded_by_execution_id:string|null;
  artifacts:Array<{id:string;title?:string;review_status?:string;review_comment?:string;reviewed_at?:string|null}>;
};
type ProjectIntervention = {
  execution_id:string; task_id:string; task_title:string; requirement_id:string; requirement_title:string;
  workflow_run_id:string; current_stage_key:string; stage_key:string; execution_status:string;
  categories:string[]; attempt_count:number; max_retries:number; failure_code:string|null;
  failure_message:string|null; worker_summary:string; retry_of_execution_id:string|null;
  intervention_status:'OPEN'|'IN_PROGRESS'|'RESOLVED'; processing_status:'ASSIGNED'|'UNASSIGNED';
  assignee_name:string|null; age_hours:number; intervention_since:string;
  intervention_resolution_note:string|null; intervention_verification_evidence:string|null; intervention_root_cause_category:string|null;
  intervention_root_cause_note:string|null; intervention_corrective_action:string|null;
  rejected_artifacts:Array<{id:string;title:string;review_comment:string|null;artifact_key:string}>;
};
const projectInterventions = ref<ProjectIntervention[]>([]);
const projectMembersOpen = ref(false);
const projectInterventionError = ref('');
const interventionByExecutionId = computed(()=>new Map(projectInterventions.value.map(item=>[item.execution_id,item])));
const issueWorkbenchFilter=ref<'ALL'|'UNASSIGNED'|'ASSIGNED'|'OPEN'|'IN_PROGRESS'>('ALL');
const issueWorkbenchMetrics=computed(()=>({
  total:projectInterventions.value.length,
  unassigned:projectInterventions.value.filter(item=>item.processing_status==='UNASSIGNED').length,
  open:projectInterventions.value.filter(item=>item.intervention_status==='OPEN').length,
  inProgress:projectInterventions.value.filter(item=>item.intervention_status==='IN_PROGRESS').length,
  aged:projectInterventions.value.filter(item=>item.age_hours>=24).length,
}));
const issueWorkbenchItems=computed(()=>{
  const rows=projectInterventions.value.filter(item=>{
    if(issueWorkbenchFilter.value==='ALL')return true;
    if(issueWorkbenchFilter.value==='UNASSIGNED'||issueWorkbenchFilter.value==='ASSIGNED')return item.processing_status===issueWorkbenchFilter.value;
    return item.intervention_status===issueWorkbenchFilter.value;
  });
  return [...rows].sort((a,b)=>b.age_hours-a.age_hours||a.task_title.localeCompare(b.task_title));
});
function openInterventionExecution(item:ProjectIntervention){
  const execution=projectExecutions.value.find(row=>row.id===item.execution_id);
  if(execution)openWorkflowExecution(execution);
  else{
    appState.workflowExecutionTarget={runId:item.workflow_run_id,executionId:item.execution_id};
    navigateTo('workflow-executions');
  }
}
const projectExecutions = ref<ProjectExecution[]>([]);
const projectQualityRange = ref<7|30|90>(30);
const loadingProjectExecutions = ref(false);
const projectExecutionError = ref('');
let projectExecutionRequest = 0;
const taskTitleById = computed(()=>new Map(appState.tasks.map(task=>[task.id,task.title])));
const requirementTitleById = computed(()=>new Map(appState.requirements.map(req=>[req.id,req.title])));
const projectExecutionMetrics = computed(()=>{
  const cutoff=Date.now()-projectQualityRange.value*86400000;
  const rows=projectExecutions.value.filter(row=>{const t=Date.parse(row.created_at);return Number.isFinite(t)&&t>=cutoff;});
  const current=rows.filter(row=>!row.superseded_by_execution_id);
  const artifacts=rows.flatMap(row=>row.artifacts||[]);
  const approved=artifacts.filter(a=>a.review_status==='APPROVED').length;
  const rejected=artifacts.filter(a=>a.review_status==='REJECTED').length;
  const pending=artifacts.filter(a=>a.review_status==='PENDING'||!a.review_status).length;
  const reviewed=approved+rejected;
  const completed=current.filter(row=>row.worker_outcome==='SUCCEEDED').length;
  const failed=current.filter(row=>row.worker_outcome==='FAILED'||row.status==='FAILED').length;
  const durations=rows.flatMap(row=>{
    if(!row.created_at||!row.worker_finished_at)return [];
    const start=Date.parse(row.created_at),end=Date.parse(row.worker_finished_at);
    return Number.isFinite(start)&&Number.isFinite(end)&&end>=start?[(end-start)/1000]:[];
  });
  const rejectionMap=new Map<string,number>();
  for(const artifact of artifacts) if(artifact.review_status==='REJECTED'){
    const reason=(artifact.review_comment||'').trim()||'未填写驳回原因';
    rejectionMap.set(reason,(rejectionMap.get(reason)||0)+1);
  }
  const aggregate=(keyOf:(row:ProjectExecution)=>string,labelOf:(key:string)=>string,sortByIssues=false)=>{
    const map=new Map<string,{key:string,label:string,count:number,rework:number,failed:number,approved:number,rejected:number,pending:number}>();
    for(const row of current){
      const key=keyOf(row)||'未归类';
      const value=map.get(key)||{key,label:labelOf(key),count:0,rework:0,failed:0,approved:0,rejected:0,pending:0};
      value.count++;
      if(row.retry_of_execution_id)value.rework++;
      if(row.worker_outcome==='FAILED'||row.status==='FAILED')value.failed++;
      for(const artifact of row.artifacts||[]){
        if(artifact.review_status==='APPROVED')value.approved++;
        else if(artifact.review_status==='REJECTED')value.rejected++;
        else value.pending++;
      }
      map.set(key,value);
    }
    return [...map.values()].sort((a,b)=>sortByIssues?(b.rework+b.failed-a.rework-a.failed)||b.count-a.count:b.count-a.count).slice(0,6);
  };
  return {
    total:current.length, rework:current.filter(row=>!!row.retry_of_execution_id).length,
    completed,failed,approved,rejected,pending,artifactCount:artifacts.length,
    approvalRate:reviewed?approved/reviewed*100:null,
    averageDuration:durations.length?durations.reduce((a,b)=>a+b,0)/durations.length:null,
    durationSamples:durations.length,
    byRequirement:aggregate(row=>appState.tasks.find(task=>task.id===row.task_id)?.requirement_id||'未关联需求',key=>requirementTitleById.value.get(key)||key),
    byTask:aggregate(row=>row.task_id,key=>taskTitleById.value.get(key)||key,true),
    byProfile:aggregate(row=>row.profile_key,key=>key,true),
    byWorkflow:aggregate(row=>row.workflow_run_id,key=>key),
    rejectionReasons:[...rejectionMap.entries()].map(([reason,count])=>({reason,count})).sort((a,b)=>b.count-a.count).slice(0,5),
    trend:(()=>{
      const count=projectQualityRange.value;
      const days=new Map<string,{date:string;executions:number;rework:number;failed:number;approved:number;rejected:number}>();
      for(let i=count-1;i>=0;i--){const date=new Date(Date.now()-i*86400000).toISOString().slice(0,10);days.set(date,{date,executions:0,rework:0,failed:0,approved:0,rejected:0});}
      for(const row of current){const item=days.get(row.created_at.slice(0,10));if(!item)continue;item.executions++;if(row.retry_of_execution_id)item.rework++;if(row.worker_outcome==='FAILED'||row.status==='FAILED')item.failed++;}
      for(const row of projectExecutions.value)for(const artifact of row.artifacts||[]){if(artifact.review_status!=='APPROVED'&&artifact.review_status!=='REJECTED')continue;const date=(artifact.reviewed_at||row.created_at).slice(0,10);const item=days.get(date);if(!item)continue;if(artifact.review_status==='APPROVED')item.approved++;else item.rejected++;}
      return [...days.values()];
    })(),
  };
});
type IssueTraceSelection={kind:'task'|'profile';key:string;label:string};
const selectedIssueTrace=ref<IssueTraceSelection|null>(null);
const selectedIssueExecutions=computed(()=>{
  const selection=selectedIssueTrace.value;
  if(!selection)return [];
  const cutoff=Date.now()-projectQualityRange.value*86400000;
  return projectExecutions.value.filter(row=>!row.superseded_by_execution_id&&Date.parse(row.created_at)>=cutoff)
    .filter(row=>selection.kind==='task'?row.task_id===selection.key:row.profile_key===selection.key)
    .sort((x,y)=>y.created_at.localeCompare(x.created_at));
});
function openIssueTrace(title:string,key:string,label:string){
  if(title.includes('Task'))selectedIssueTrace.value={kind:'task',key,label};
  else if(title.includes('Agent Profile'))selectedIssueTrace.value={kind:'profile',key,label};
}
function executionRetryLineage(execution:ProjectExecution){
  const byId=new Map(projectExecutions.value.map(item=>[item.id,item]));
  const ancestors:ProjectExecution[]=[];
  const seen=new Set<string>([execution.id]);
  let parentId=execution.retry_of_execution_id;
  while(parentId&&!seen.has(parentId)){
    seen.add(parentId);
    const parent=byId.get(parentId);
    if(!parent)break;
    ancestors.unshift(parent);
    parentId=parent.retry_of_execution_id;
  }
  const descendants:ProjectExecution[]=[];
  let frontier=[execution.id];
  while(frontier.length){
    const children=projectExecutions.value.filter(item=>item.retry_of_execution_id&&frontier.includes(item.retry_of_execution_id)&&!seen.has(item.id));
    if(!children.length)break;
    for(const child of children){seen.add(child.id);descendants.push(child);}
    frontier=children.map(item=>item.id);
  }
  return [...ancestors,execution,...descendants];
}
function issueResolutionEvidence(execution:ProjectExecution){
  const lineage=executionRetryLineage(execution);
  const latest=lineage[lineage.length-1];
  if(latest.id===execution.id){
    if(execution.artifacts?.some(item=>item.review_status==='REJECTED'))return '仍未解决：当前交付物存在人工驳回，尚未发现后续返工执行。';
    if(execution.worker_outcome==='FAILED'||execution.status==='FAILED')return '仍未解决：当前执行失败，尚未发现后续返工执行。';
    return '暂无后续返工记录；不能据此判定问题已解决。';
  }
  if(latest.worker_outcome==='FAILED'||latest.status==='FAILED')return '仍未解决：最新返工执行失败。';
  const artifacts=latest.artifacts||[];
  if(artifacts.length&&artifacts.every(item=>item.review_status==='APPROVED'))return '返工交付物已全部通过人工审核；Task 是否完成仍以任务状态和 Workflow 门禁为准。';
  if(artifacts.some(item=>item.review_status==='REJECTED'))return '仍未解决：最新返工交付物仍有驳回项。';
  if(artifacts.some(item=>item.review_status==='PENDING'||!item.review_status))return '处理中：最新返工交付物仍待人工审核。';
  return '已有后续返工执行，但尚无足够的人工验收证据确认解决。';
}
function openWorkflowExecution(execution:ProjectExecution){
  appState.workflowExecutionTarget={runId:execution.workflow_run_id,executionId:execution.id};
  navigateTo('workflow-executions');
}
function formatExecutionDuration(seconds:number|null){
  if(seconds===null||!Number.isFinite(seconds))return '暂无样本';
  const minutes=Math.round(seconds/60);
  if(minutes<1)return Math.round(seconds)+' 秒';
  if(minutes<60)return minutes+' 分钟';
  return Math.floor(minutes/60)+' 小时 '+(minutes%60)+' 分钟';
}
async function loadProjectExecutions(projectId:string){
  const request=++projectExecutionRequest;
  loadingProjectExecutions.value=true;
  projectExecutionError.value='';
  projectExecutions.value=[];
  try{
    const collected:ProjectExecution[]=[];
    let offset=0,total=0;
    do{
      const page=await api<{items:ProjectExecution[];total:number;has_more:boolean}>('/api/v1/projects/'+projectId+'/workflow-agent-executions?limit=100&offset='+offset);
      if(request!==projectExecutionRequest)return;
      collected.push(...(page.items||[]));
      total=Number(page.total)||0;
      offset+=page.items?.length||0;
      if(!page.has_more||!page.items?.length)break;
    }while(offset<total);
    if(request===projectExecutionRequest){
      projectExecutions.value=collected;
      try{
        const collectedInterventions:ProjectIntervention[]=[];
        let interventionOffset=0,interventionHasMore=true;
        while(interventionHasMore){
          const page=await api<{items:ProjectIntervention[];has_more:boolean}>('/api/v1/projects/'+projectId+'/workflow-agent-executions/interventions?limit=100&offset='+interventionOffset);
          if(request!==projectExecutionRequest)return;
          collectedInterventions.push(...(page.items||[]));
          interventionOffset+=page.items?.length||0;
          interventionHasMore=!!page.has_more&&!!page.items?.length;
        }
        if(request===projectExecutionRequest)projectInterventions.value=collectedInterventions;
        projectInterventionError.value='';
      }catch(error){
        if(request===projectExecutionRequest){
          projectInterventions.value=[];
          projectInterventionError.value=error instanceof Error?error.message:'加载人工干预状态失败';
        }
      }
    }
  }catch(error){
    if(request===projectExecutionRequest)projectExecutionError.value=error instanceof Error?error.message:'加载 Workflow 执行指标失败';
  }finally{
    if(request===projectExecutionRequest)loadingProjectExecutions.value=false;
  }
}
watch(()=>currentProject.value?.id,(projectId)=>{
  if(projectId)void loadProjectExecutions(projectId);
  else{projectExecutionRequest++;projectExecutions.value=[];projectInterventions.value=[];projectInterventionError.value='';loadingProjectExecutions.value=false;}
},{immediate:true});

const lifecycleOpen = ref<'close' | 'reopen' | null>(null);
const lifecycleReason = ref('');
const lifecycleBusy = ref(false);

const closed = computed(() => currentProject.value?.status === 'CLOSED');
const totalTasks = computed(() => appState.tasks.length);
const doneTasks = computed(() => appState.tasks.filter((t) => t.status === 'DONE').length);
const reviewTasks = computed(() => appState.tasks.filter((t) => t.status === 'REVIEW').length);
const blockedTasks = computed(() => appState.tasks.filter((t) => t.status === 'BLOCKED').length);
const activeTasks = computed(() => appState.tasks.filter((t) => t.status === 'IN_PROGRESS').length);
const avgProgress = computed(() => {
  if (!totalTasks.value) return 0;
  return Math.round(appState.tasks.reduce((sum, t) => sum + (Number(t.progress) || 0), 0) / totalTasks.value);
});
const atRiskPackages = computed(() =>
  appState.workHealthItems.filter((w) => ['OVERDUE', 'BLOCKED_DEPENDENCY', 'STALLED'].includes(w.risk_state)).length
);

const statusDistribution = computed(() => {
  const wfStages = [...(appState.workflow?.stages || [])].sort((a, b) => a.order - b.order);
  const keys = wfStages.length ? wfStages.map((s) => s.key) : ['READY', 'IN_PROGRESS', 'BLOCKED', 'REVIEW', 'DONE'];
  if (!keys.includes('BLOCKED')) {
    const rIdx = keys.indexOf('REVIEW');
    keys.splice(rIdx >= 0 ? rIdx : keys.length, 0, 'BLOCKED');
  }
  return keys.map((k) => {
    const count = appState.tasks.filter((t) => t.status === k).length;
    const pct = totalTasks.value ? Math.round((count * 100) / totalTasks.value) : 0;
    return { key: k, count, pct, ...taskStatusMeta(k, wfStages) };
  });
});

const recentTasks = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  const list = q
    ? appState.tasks.filter((t) => t.title.toLowerCase().includes(q) || t.id.toLowerCase().includes(q))
    : appState.tasks;
  return list.slice(0, 6);
});

function openLifecycle(mode: 'close' | 'reopen') {
  lifecycleOpen.value = mode;
  lifecycleReason.value =
    mode === 'close' ? '全部需求已验收，交付证据与审核已完成' : 'Owner 批准继续处理新的交付事项';
}

async function submitLifecycle() {
  if (!currentProject.value) return;
  const reason = lifecycleReason.value.trim();
  if (reason.length < 10) {
    showToast('原因至少需要 10 个字符', 'error');
    return;
  }
  lifecycleBusy.value = true;
  try {
    const pid = currentProject.value.id;
    await api(`/api/v1/projects/${pid}/${lifecycleOpen.value}`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    });
    const mode = lifecycleOpen.value;
    lifecycleOpen.value = null;
    await loadProjects();
    await selectProject(pid);
    showToast(mode === 'close' ? '项目已收口，写入操作已冻结' : '项目已重新开放', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '操作失败', 'error');
  } finally {
    lifecycleBusy.value = false;
  }
}
const overviewTab = ref('项目进展');
watch(() => appState.selectedProjectId, () => { overviewTab.value = '项目进展'; });
</script>

<template>
  <div v-if="!currentProject" class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-8 sm:p-10 text-center flex flex-col items-center gap-3">
    <span class="material-symbols-outlined text-[32px] text-light-outline" aria-hidden="true">{{ appState.projects.length ? 'folder_open' : 'create_new_folder' }}</span>
    <h2 class="text-[18px] font-semibold text-light-on-surface">{{ appState.projects.length ? '尚未选择项目' : '欢迎使用 DAEP，先创建你的第一个项目' }}</h2>
    <p class="text-[14px] text-light-on-surface-variant max-w-lg">
      {{ appState.projects.length ? '选择一个已有项目进入工作空间。' : '项目是需求、Task、Workflow 和 Agent 协作的边界。创建后你将自动成为该项目的 Owner。' }}
    </p>
    <div class="flex flex-wrap justify-center gap-2 pt-1">
      <button
        v-if="!appState.projects.length"
        type="button"
        class="px-4 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium"
        @click="appState.modals.createProject = true"
      >
        创建第一个项目
      </button>
      <button
        type="button"
        class="px-4 py-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-light-on-surface hover:bg-light-surface-container-low text-[13px] font-medium"
        @click="navigateTo('portfolio')"
      >
        {{ appState.projects.length ? '选择已有项目' : '打开项目组合' }}
      </button>
    </div>
  </div>

  <div v-else class="flex flex-col gap-6">
    <!-- Project Hero Header -->
    <section class="project-hero flex flex-col xl:flex-row lg:items-center justify-between gap-4">
      <div class="flex items-start gap-4 min-w-0">
        <div class="w-12 h-12 rounded-lg bg-light-primary text-light-on-primary flex items-center justify-center text-[18px] font-semibold shrink-0">
          {{ currentProject.name.slice(0, 1).toUpperCase() }}
        </div>
        <div class="min-w-0 flex flex-col gap-1">
          <div class="flex flex-wrap items-center gap-2.5">
            <h1 class="text-[24px] leading-[32px] font-semibold text-light-on-surface truncate">
              {{ currentProject.name }}
            </h1>
            <StatusTag
              :label="closed ? '已收口' : '进行中'"
              :tone="closed ? 'warning' : 'success'"
              :icon="closed ? 'lock' : 'check_circle'"
            />
          </div>
          <p class="text-[13px] text-light-on-surface-variant flex flex-wrap items-center gap-2">
            <span>{{ currentProject.description || '项目总览' }}</span>
            <span aria-hidden="true">·</span>
            <span class="tabular-nums">健康度 {{ appState.workHealthScore ?? '—' }}</span>
          </p>
        </div>
      </div>

      <div class="flex flex-wrap items-center gap-2.5 shrink-0">
        <button
          v-if="isManager"
          type="button"
          class="px-3.5 py-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-light-on-surface hover:bg-light-surface-container-low text-[13px] font-medium whitespace-nowrap shrink-0"
          @click="projectMembersOpen = !projectMembersOpen"
        >
          {{ projectMembersOpen ? '收起成员管理' : '项目成员与角色' }}
        </button>
        <button
          v-if="!closed && isManager"
          type="button"
          class="px-3.5 py-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-light-on-surface hover:bg-light-surface-container-low text-[13px] font-medium whitespace-nowrap shrink-0"
          @click="openLifecycle('close')"
        >
          项目收口
        </button>
        <button
          v-if="closed && (currentProjectRole === 'owner' || isAdmin)"
          type="button"
          class="px-3.5 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium whitespace-nowrap shrink-0"
          @click="openLifecycle('reopen')"
        >
          重新开放项目
        </button>
        <button
          type="button"
          class="px-3.5 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap shrink-0"
          @click="navigateTo('work')"
        >
          <span class="material-symbols-outlined text-[18px]" aria-hidden="true">view_kanban</span>
          <span>进入任务看板</span>
        </button>
      </div>
    </section>

    <ProjectMembersPanel
      v-if="projectMembersOpen && isManager"
      :project-id="currentProject.id"
      :can-grant-manager="isAdmin || currentProjectRole === 'owner'"
      :can-grant-owner="isAdmin"
    />

    <div
      v-if="closed"
      class="p-3.5 rounded-lg border border-warning/30 bg-warning-container text-on-warning-container text-[13px] flex items-center gap-2"
    >
      <span class="material-symbols-outlined text-[18px]" aria-hidden="true">lock</span>
      <span>当前项目已收口（CLOSED），所有写入与状态变更操作均已冻结，仅项目 Owner 或系统管理员可重新开放。</span>
    </div>

    <!-- Project Close / Reopen Inline Confirmation Panel -->
    <section
      v-if="lifecycleOpen"
      class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-3"
    >
      <div class="flex items-center justify-between">
        <h2 class="text-[15px] font-semibold text-light-on-surface">
          {{ lifecycleOpen === 'close' ? '确认项目收口（冻结写入）' : '确认重新开放项目' }}
        </h2>
        <button type="button" class="text-[13px] text-light-on-surface-variant hover:text-light-on-surface" @click="lifecycleOpen = null">
          取消
        </button>
      </div>
      <div class="flex flex-col sm:flex-row gap-3">
        <input
          v-model="lifecycleReason"
          type="text"
          placeholder="请输入原因（至少 10 个字符）"
          class="flex-1 rounded border border-light-outline-variant px-3.5 py-2 text-[14px] focus:border-light-primary focus:outline-none"
        />
        <button
          type="button"
          :disabled="lifecycleBusy"
          class="px-4 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium whitespace-nowrap shrink-0"
          @click="submitLifecycle"
        >
          {{ lifecycleBusy ? '提交中…' : lifecycleOpen === 'close' ? '执行项目收口' : '确认重新开放' }}
        </button>
      </div>
    </section>

    <!-- 4-Column KPI Row -->
    <section class="metrics grid grid-cols-2 xl:grid-cols-4 gap-4">
      <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-1.5">
        <span class="text-[13px] text-light-on-surface-variant">需求总数</span>
        <span class="text-[28px] leading-[34px] font-semibold text-light-on-surface tabular-nums">{{ appState.requirements.length }}</span>
        <span class="text-[12px] text-light-on-surface-variant tabular-nums">
          已验收 {{ appState.requirements.filter((r) => r.status === 'ACCEPTED').length }} 项
        </span>
      </div>
      <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-1.5">
        <span class="text-[13px] text-light-on-surface-variant">任务完成度</span>
        <span class="text-[28px] leading-[34px] font-semibold text-light-on-surface tabular-nums">{{ totalTasks ? `${avgProgress}%` : '—' }}</span>
        <span class="text-[12px] text-light-on-surface-variant tabular-nums">{{ doneTasks }} / {{ totalTasks }} 个任务已完成</span>
      </div>
      <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-1.5">
        <span class="text-[13px] text-light-on-surface-variant">待审核 / 阻塞</span>
        <span class="text-[28px] leading-[34px] font-semibold text-light-on-surface tabular-nums">{{ reviewTasks + blockedTasks }}</span>
        <span class="text-[12px] text-light-on-surface-variant tabular-nums">待审 {{ reviewTasks }} · 阻塞 {{ blockedTasks }}</span>
      </div>
      <div class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-1.5">
        <span class="text-[13px] text-light-on-surface-variant">风险工作包</span>
        <span class="text-[28px] leading-[34px] font-semibold text-light-on-surface tabular-nums">{{ atRiskPackages }}</span>
        <span class="text-[12px] text-light-on-surface-variant tabular-nums">共 {{ appState.workHealthItems.length }} 个活跃工作包</span>
      </div>
    </section>


    <nav class="switcher" aria-label="项目总览分区">
      <button v-for="tab in isReviewer ? ['项目进展','问题闭环','交付质量'] : ['项目进展','问题闭环']" :key="tab" :aria-pressed="overviewTab===tab" @click="overviewTab=tab">{{tab}}</button>
    </nav>
    <!-- Project Issue Closure Workbench -->
    <section v-show="overviewTab === '问题闭环'"  class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
      <header class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 class="text-[18px] font-semibold text-light-on-surface">问题闭环工作台</h2>
          <p class="mt-1 text-[12px] text-light-on-surface-variant">聚合当前活跃 Workflow Run 中尚未解决的失败与 Artifact 驳回事项。这里展示责任与处理证据，不自动关闭问题或判定交付完成。</p>
        </div>
        <span class="text-[11px] text-light-on-surface-variant">{{loadingProjectExecutions?'正在加载…':issueWorkbenchMetrics.total+' 项待处理问题'}}</span>
      </header>
      <div v-if="projectInterventionError" class="rounded border border-light-error/30 bg-light-error-container/30 p-3 text-xs text-light-error">
        无法读取问题干预事项：{{projectInterventionError}}。该接口需要项目 Owner、Manager 或 Reviewer 权限。
      </div>
      <template v-else>
        <div class="grid grid-cols-2 gap-2 xl:grid-cols-4">
          <div class="rounded bg-light-surface-container-low p-3"><p class="text-[10px] text-light-on-surface-variant">待处理总数</p><p class="mt-1 text-2xl font-semibold tabular-nums">{{issueWorkbenchMetrics.total}}</p></div>
          <div class="rounded bg-light-surface-container-low p-3"><p class="text-[10px] text-light-on-surface-variant">尚未指派</p><p class="mt-1 text-2xl font-semibold tabular-nums">{{issueWorkbenchMetrics.unassigned}}</p></div>
          <div class="rounded bg-light-surface-container-low p-3"><p class="text-[10px] text-light-on-surface-variant">待开始处理</p><p class="mt-1 text-2xl font-semibold tabular-nums">{{issueWorkbenchMetrics.open}}</p></div>
          <div class="rounded bg-light-surface-container-low p-3"><p class="text-[10px] text-light-on-surface-variant">持续超过 24 小时</p><p class="mt-1 text-2xl font-semibold tabular-nums">{{issueWorkbenchMetrics.aged}}</p></div>
        </div>
        <div class="flex flex-wrap items-center justify-between gap-2">
          <p class="text-xs font-medium">问题清单 · 按持续时间倒序</p>
          <div class="flex flex-wrap gap-1">
            <button v-for="filter in [{value:'ALL',label:'全部'},{value:'UNASSIGNED',label:'未指派'},{value:'ASSIGNED',label:'已指派'},{value:'OPEN',label:'待处理'},{value:'IN_PROGRESS',label:'处理中'}] as const" :key="filter.value" type="button" class="rounded border px-2.5 py-1.5 text-[10px]" :class="issueWorkbenchFilter===filter.value?'border-light-primary bg-light-primary/10 text-light-primary':'border-light-outline-variant text-light-on-surface-variant'" @click="issueWorkbenchFilter=filter.value">{{filter.label}}</button>
          </div>
        </div>
        <div v-if="!loadingProjectExecutions&&!issueWorkbenchItems.length" class="rounded bg-light-surface-container-low p-4 text-sm text-light-on-surface-variant">当前没有符合筛选条件的待处理问题。注意：此清单只包含当前活跃 Run 中、尚未关闭的可操作问题，不代表历史问题总数。</div>
        <div v-else class="space-y-3">
          <article v-for="item in issueWorkbenchItems" :key="item.execution_id" class="rounded border border-light-outline-variant p-3">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="text-sm font-semibold">{{item.task_title}}</span>
                  <span class="rounded bg-light-surface-container px-2 py-0.5 text-[10px]">{{item.intervention_status==='IN_PROGRESS'?'处理中':'待处理'}}</span>
                  <span class="rounded bg-light-surface-container px-2 py-0.5 text-[10px]">{{item.processing_status==='ASSIGNED'?'已指派':'未指派'}}</span>
                  <span v-if="item.age_hours>=24" class="rounded bg-light-error-container/40 px-2 py-0.5 text-[10px] text-light-error">超 24 小时</span>
                </div>
                <p class="mt-1 text-[10px] text-light-on-surface-variant">需求：{{item.requirement_title}} · 阶段：{{item.stage_key}} · 当前 Run 阶段：{{item.current_stage_key}}</p>
                <p class="mt-1 text-[10px] text-light-on-surface-variant">责任人：{{item.assignee_name||'尚未指派'}} · 持续：{{Math.floor(item.age_hours/24)}} 天 {{item.age_hours%24}} 小时 · 尝试 {{item.attempt_count}} / {{item.max_retries}} 次</p>
              </div>
              <button type="button" class="shrink-0 rounded border border-light-primary/40 px-3 py-1.5 text-xs font-medium text-light-primary hover:bg-light-primary/5" @click="openInterventionExecution(item)">打开执行详情 →</button>
            </div>
            <div class="mt-3 grid grid-cols-1 gap-2 xl:grid-cols-2">
              <div class="rounded bg-light-surface-container-low p-2">
                <p class="text-[10px] font-semibold">问题来源</p>
                <p class="mt-1 text-[11px]">{{item.categories.includes('REJECTED_ARTIFACTS')?'Artifact 人工驳回':''}}{{item.categories.includes('RETRY_BUDGET_EXHAUSTED')?(item.categories.includes('REJECTED_ARTIFACTS')?' · ':'')+'自动重试额度耗尽':''}}</p>
                <p v-if="item.failure_message||item.worker_summary" class="mt-1 whitespace-pre-wrap break-words text-[10px] text-light-on-surface-variant">{{item.failure_message||item.worker_summary}}</p>
                <div v-for="artifact in item.rejected_artifacts" :key="artifact.id" class="mt-2 rounded border border-light-error/20 p-2">
                  <p class="text-[10px] font-medium">驳回交付物：{{artifact.title||artifact.artifact_key}}</p>
                  <p class="mt-1 whitespace-pre-wrap break-words text-[10px] text-light-on-surface-variant">审核意见：{{artifact.review_comment||'未记录具体驳回意见'}}</p>
                </div>
              </div>
              <div class="rounded bg-light-surface-container-low p-2">
                <p class="text-[10px] font-semibold">处理记录</p>
                <p class="mt-1 text-[10px] text-light-on-surface-variant">根因：{{item.intervention_root_cause_category||'尚未记录'}}</p>
                <p v-if="item.intervention_root_cause_note" class="mt-1 whitespace-pre-wrap break-words text-[10px]">根因说明：{{item.intervention_root_cause_note}}</p>
                <p v-if="item.intervention_corrective_action" class="mt-1 whitespace-pre-wrap break-words text-[10px]">纠正措施：{{item.intervention_corrective_action}}</p>
                <p v-if="item.intervention_resolution_note" class="mt-1 whitespace-pre-wrap break-words text-[10px]">关闭说明：{{item.intervention_resolution_note}}</p>
                 <p v-if="item.intervention_verification_evidence" class="mt-1 whitespace-pre-wrap break-words text-[10px]">验证证据：{{item.intervention_verification_evidence}}</p>
                <p v-if="!item.intervention_root_cause_note&&!item.intervention_corrective_action&&!item.intervention_resolution_note" class="mt-1 text-[10px] text-light-on-surface-variant">尚无根因分析或纠正措施记录。</p>
              </div>
            </div>
            <p class="mt-2 break-all text-[10px] text-light-on-surface-variant">Execution：{{item.execution_id}} · Run：{{item.workflow_run_id}}</p>
          </article>
        </div>
      </template>
    </section>

    <!-- Project Workflow Delivery Quality -->
    <section v-if="isReviewer && overviewTab === '交付质量'"  class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
      <header class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 class="text-[18px] font-semibold text-light-on-surface">项目级 Agent 交付质量</h2>
          <p class="text-[12px] text-light-on-surface-variant mt-1">跨项目全部 Workflow Run 汇总；Worker 回报成功不等同于 Artifact 人工验收通过。</p>
        </div>
        <span class="text-[11px] text-light-on-surface-variant">{{loadingProjectExecutions?'正在汇总执行记录…':projectExecutions.length+' 条执行记录'}}</span>
      </header>
      <div v-if="projectExecutionError" class="rounded border border-light-error/30 bg-light-error-container/30 p-3 text-xs text-light-error">{{projectExecutionError}}</div>
      <div v-else-if="!loadingProjectExecutions&&!projectExecutions.length" class="rounded bg-light-surface-container-low p-4 text-sm text-light-on-surface-variant">当前项目暂无 Agent Execution 记录。配置并运行 Workflow 后，这里会展示跨 Run 的交付质量与返工数据。</div>
      <template v-else-if="projectExecutions.length">
        <div class="flex flex-wrap items-center justify-between gap-3 rounded bg-light-surface-container-low p-3"><div><p class="text-xs font-medium text-light-on-surface">统计时间范围</p><p class="text-[10px] text-light-on-surface-variant mt-1">执行指标按创建日期归档；Artifact 审核趋势按审核日期归档（缺失时回退执行创建日期）。</p></div><div class="flex gap-1 rounded border border-light-outline-variant bg-light-surface-container-lowest p-1"><button v-for="days in [7,30,90] as const" :key="days" type="button" class="px-3 py-1.5 rounded text-xs" :class="projectQualityRange===days?'bg-light-primary text-light-on-primary':'text-light-on-surface-variant'" @click="projectQualityRange=days">{{days}} 天</button></div></div><div class="grid grid-cols-2 xl:grid-cols-4 gap-3">
          <div class="rounded bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">有效执行次数</p><p class="mt-1 text-[23px] font-semibold tabular-nums">{{projectExecutionMetrics.total}}</p><p class="text-[10px] text-light-on-surface-variant">Worker 成功回报 {{projectExecutionMetrics.completed}} · 失败 {{projectExecutionMetrics.failed}}</p></div>
          <div class="rounded bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">返工执行次数</p><p class="mt-1 text-[23px] font-semibold tabular-nums">{{projectExecutionMetrics.rework}}</p><p class="text-[10px] text-light-on-surface-variant">按 retry parent 关联统计</p></div>
          <div class="rounded bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">Artifact 人工审核通过率</p><p class="mt-1 text-[23px] font-semibold tabular-nums">{{projectExecutionMetrics.approvalRate===null?'—':projectExecutionMetrics.approvalRate.toFixed(1)+'%'}}</p><p class="text-[10px] text-light-on-surface-variant">{{projectExecutionMetrics.approved}} 通过 · {{projectExecutionMetrics.rejected}} 驳回 · {{projectExecutionMetrics.pending}} 待审</p></div>
          <div class="rounded bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">平均执行周期</p><p class="mt-1 text-[23px] font-semibold tabular-nums">{{formatExecutionDuration(projectExecutionMetrics.averageDuration)}}</p><p class="text-[10px] text-light-on-surface-variant">{{projectExecutionMetrics.durationSamples}} 条有创建与完成时间的记录</p></div>
        </div>
        <div class="rounded border border-light-outline-variant p-3"><h3 class="text-xs font-semibold text-light-on-surface">交付质量趋势 · 按日</h3><div class="mt-3 space-y-2"><div v-for="item in projectExecutionMetrics.trend" :key="item.date" class="grid grid-cols-[56px_1fr_115px] items-center gap-2 text-[10px]"><span class="text-light-on-surface-variant tabular-nums">{{item.date.slice(5)}}</span><div class="h-2 rounded bg-light-surface-container-low overflow-hidden flex"><div class="bg-light-primary" :style="{width:(item.executions/Math.max(1,...projectExecutionMetrics.trend.map(x=>x.executions))*100)+'%'}"></div><div class="bg-amber-500" :style="{width:(item.rework/Math.max(1,...projectExecutionMetrics.trend.map(x=>x.executions))*100)+'%'}"></div><div class="bg-light-error" :style="{width:(item.failed/Math.max(1,...projectExecutionMetrics.trend.map(x=>x.executions))*100)+'%'}"></div></div><span class="text-right text-light-on-surface-variant tabular-nums">{{item.executions}} / {{item.rework}} / {{item.failed}}</span></div></div><div class="mt-3 flex flex-wrap gap-4 text-[10px] text-light-on-surface-variant"><span>Artifact 审核通过率：{{projectExecutionMetrics.trend.map(x=>x.approved+x.rejected).reduce((a,b)=>a+b,0)?(projectExecutionMetrics.approved/(projectExecutionMetrics.approved+projectExecutionMetrics.rejected)*100).toFixed(1)+'%':'—'}}</span><span>审核通过 / 驳回按 reviewed_at 归日（缺失时回退执行创建日期）</span></div><div class="mt-3 space-y-2"><div v-for="item in projectExecutionMetrics.trend" :key="item.date+'-review'" class="grid grid-cols-[56px_1fr_100px] items-center gap-2 text-[10px]"><span class="text-light-on-surface-variant tabular-nums">{{item.date.slice(5)}}</span><div class="h-2 rounded bg-light-surface-container-low overflow-hidden flex"><div class="bg-emerald-500" :style="{width:(item.approved/Math.max(1,...projectExecutionMetrics.trend.map(x=>x.approved+x.rejected))*100)+'%'}"></div><div class="bg-light-error" :style="{width:(item.rejected/Math.max(1,...projectExecutionMetrics.trend.map(x=>x.approved+x.rejected))*100)+'%'}"></div></div><span class="text-right text-light-on-surface-variant tabular-nums">{{item.approved}} 通过 / {{item.rejected}} 驳回</span></div></div></div><div class="grid grid-cols-1 xl:grid-cols-2 gap-4">
          <div v-for="group in [{title:'按需求',items:projectExecutionMetrics.byRequirement},{title:'返工 / 失败较多的 Task',items:projectExecutionMetrics.byTask},{title:'问题较多的 Agent Profile',items:projectExecutionMetrics.byProfile},{title:'按 Workflow Run',items:projectExecutionMetrics.byWorkflow}]" :key="group.title" class="rounded border border-light-outline-variant p-3">
            <h3 class="text-xs font-semibold text-light-on-surface">{{group.title}} · Top 6</h3>
            <div v-if="!group.items.length" class="mt-2 text-xs text-light-on-surface-variant">暂无数据</div>
            <div v-else class="mt-2 space-y-2">
              <div v-for="item in group.items" :key="item.key" class="flex items-center justify-between gap-3 text-[11px]">
                <button v-if="group.title.includes('Task')||group.title.includes('Agent Profile')" type="button" class="min-w-0 truncate text-left text-light-primary hover:underline" :title="'查看 '+item.label+' 的执行追溯'" @click="openIssueTrace(group.title,item.key,item.label)">{{item.label}} <span class="text-[10px] text-light-on-surface-variant">查看追溯</span></button>
                <span v-else class="min-w-0 truncate text-light-on-surface-variant" :title="item.label">{{item.label}}</span>
                <span class="shrink-0 tabular-nums">{{item.rework+item.failed}} 次问题 · {{item.count}} 次执行 · 返工 {{item.rework}} · 失败 {{item.failed}}</span>
              </div>
            </div>
          </div>
        </div>
        <div v-if="selectedIssueTrace" class="rounded border border-light-primary/30 bg-light-surface-container-low p-4">
          <div class="flex items-center justify-between gap-2"><div><h3 class="text-sm font-semibold">问题追溯 · {{selectedIssueTrace.label}}</h3><p class="text-[10px] text-light-on-surface-variant">{{selectedIssueTrace.kind==='task'?'Task':'Agent Profile'}} · {{selectedIssueExecutions.length}} 条有效执行</p></div><button type="button" class="text-xs text-light-primary" @click="selectedIssueTrace=null">收起</button></div>
          <div v-if="!selectedIssueExecutions.length" class="mt-3 text-xs text-light-on-surface-variant">当前时间范围内没有可追溯记录。</div>
          <div v-else class="mt-3 space-y-3"><article v-for="execution in selectedIssueExecutions" :key="execution.id" class="rounded border border-light-outline-variant bg-light-surface-container-lowest p-3">
            <div class="flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <span class="font-mono break-all">{{execution.id}}</span>
              <div class="flex items-center gap-2"><span class="text-light-on-surface-variant">{{execution.created_at}}</span><button type="button" class="rounded border border-light-primary/40 px-2 py-1 font-medium text-light-primary hover:bg-light-primary/5" @click.stop="openWorkflowExecution(execution)">打开执行详情 <span aria-hidden="true">→</span></button></div>
            </div>
            <div class="mt-2 flex flex-wrap gap-3 text-[11px] text-light-on-surface-variant"><span>阶段：{{execution.stage_key}}</span><span>Worker：{{execution.worker_outcome||'暂无回报'}}</span><span>状态：{{execution.status}}</span><span v-if="execution.retry_of_execution_id">返工来源：{{execution.retry_of_execution_id}}</span></div>
            <div v-if="execution.artifacts?.length" class="mt-2 space-y-1"><div v-for="artifact in execution.artifacts" :key="artifact.id" class="rounded bg-light-surface-container-low p-2 text-[11px]"><div class="flex justify-between gap-2"><span>{{artifact.title||artifact.id}}</span><span>{{artifact.review_status||'PENDING'}}</span></div><p v-if="artifact.review_comment" class="mt-1 text-light-on-surface-variant break-words">审核意见：{{artifact.review_comment}}</p></div></div>
            <p v-else class="mt-2 text-[10px] text-light-on-surface-variant">该执行尚无 Artifact 记录。</p>
            <div class="mt-3 rounded border border-light-outline-variant p-3 text-[11px]">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <strong>问题解决证据</strong>
                <span class="text-light-on-surface-variant">{{executionRetryLineage(execution).length}} 轮执行记录</span>
              </div>
              <p class="mt-1 text-light-on-surface-variant">{{issueResolutionEvidence(execution)}}</p>
              <div v-if="executionRetryLineage(execution).length>1" class="mt-2 space-y-1">
                <div v-for="(step,index) in executionRetryLineage(execution)" :key="step.id" class="flex flex-wrap items-center gap-2 rounded bg-light-surface-container-low px-2 py-1.5">
                  <span class="font-medium">{{index===0?'原始执行':index===executionRetryLineage(execution).length-1?'最新返工':'第 '+index+' 轮返工'}}</span>
                  <span class="font-mono break-all">{{step.id}}</span>
                  <span>{{step.worker_outcome||step.status}}</span>
                  <span v-if="step.artifacts?.length">Artifact：{{step.artifacts.map(a=>a.review_status||'PENDING').join(' / ')}}</span>
                </div>
              </div>
            </div>
            <div v-if="interventionByExecutionId.get(execution.id)" class="mt-3 rounded border border-light-warning/30 bg-light-surface-container-low p-3 text-[11px]">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <strong>人工干预 · {{interventionByExecutionId.get(execution.id)?.intervention_status==='IN_PROGRESS'?'处理中':'待处理'}}</strong>
                <span>{{interventionByExecutionId.get(execution.id)?.assignee_name||'尚未指派'}}</span>
              </div>
              <p class="mt-1 text-light-on-surface-variant">异常持续 {{interventionByExecutionId.get(execution.id)?.age_hours??0}} 小时 · {{interventionByExecutionId.get(execution.id)?.processing_status==='ASSIGNED'?'已指派':'待指派'}}</p>
              <p v-if="interventionByExecutionId.get(execution.id)?.rejected_artifacts?.length" class="mt-1">关联驳回 Artifact：{{interventionByExecutionId.get(execution.id)?.rejected_artifacts.map(a=>a.title||a.id).join('、')}}</p>
              <p class="mt-2 text-light-on-surface-variant">请在 Workflow 执行中心完成责任人指派、接单和根因分析；此处仅展示追溯信息，不直接改变执行状态。</p>
            </div>
            <div v-else-if="execution.worker_outcome==='FAILED'||execution.artifacts?.some(a=>a.review_status==='REJECTED')" class="mt-3 rounded border border-light-outline-variant p-3 text-[11px] text-light-on-surface-variant">
              尚未匹配到当前活动 Workflow Run 中的待处理人工干预事项。可能尚未进入干预队列，或已不属于当前活动 Run。
            </div>
          </article></div>
          <p v-if="projectInterventionError" class="mt-2 text-[10px] text-light-error">人工干预状态加载失败：{{projectInterventionError}}</p>
        </div>
        <div v-if="projectExecutionMetrics.rejectionReasons.length" class="rounded border border-light-outline-variant p-3">
          <h3 class="text-xs font-semibold text-light-on-surface">高频 Artifact 驳回意见 · Top 5</h3>
          <div class="mt-2 space-y-2">
            <div v-for="item in projectExecutionMetrics.rejectionReasons" :key="item.reason" class="flex items-start justify-between gap-3 text-[11px]">
              <span class="min-w-0 break-words text-light-on-surface-variant">{{item.reason}}</span><span class="shrink-0 font-medium">{{item.count}} 次</span>
            </div>
          </div>
        </div>
        <p class="text-[10px] text-light-on-surface-variant">统计说明：执行指标按所选时间范围内的创建日期过滤，并排除被后续执行取代的记录；Task / Agent Profile 排名按返工数 + 失败数排序。通过率仅以已审核 Artifact（通过 + 驳回）为分母，待审核单独展示。平均执行周期按记录创建至 Worker 完成回报计算，包含排队时间，不代表纯 Runtime 运行时长。</p>
      </template>
    </section>

    <!-- 2-Column Split -->
    <div v-show="overviewTab === '项目进展'"  class="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
      <!-- Left 8 Cols -->
      <div class="xl:col-span-8 flex flex-col gap-6">
        <!-- Delivery Progress & Stage Breakdown -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
          <header class="flex items-center justify-between gap-3">
            <div>
              <h2 class="text-[18px] font-semibold text-light-on-surface">交付阶段分布与完成门禁</h2>
              <p class="text-[13px] text-light-on-surface-variant">实时聚合当前项目全部任务阶段占比</p>
            </div>
            <StatusTag
              :label="String((appState.governanceSummary as { completion_gate?: string })?.completion_gate || 'OPEN')"
              :tone="(appState.governanceSummary as { completion_gate?: string })?.completion_gate === 'SATISFIED' ? 'success' : 'primary'"
              icon="verified"
            />
          </header>

          <div class="flex flex-col gap-2">
            <div class="flex items-center justify-between text-[13px]">
              <span class="text-light-on-surface-variant">整体进度</span>
              <span class="font-mono font-medium text-light-on-surface tabular-nums">{{ avgProgress }}%</span>
            </div>
            <div class="h-2 rounded-full bg-light-surface-container-low overflow-hidden">
              <div class="h-full bg-light-primary rounded-full transition-all duration-200" :style="{ width: `${avgProgress}%` }" />
            </div>
          </div>

          <div class="distribution">
            <div class="distribution-bar" aria-hidden="true">
              <span v-for="stage in statusDistribution" :key="stage.key" :style="{flexGrow:stage.count}" />
            </div>
            <div class="grid grid-cols-2 sm:grid-cols-5 gap-3 pt-2">
              <div
                v-for="stage in statusDistribution"
                :key="stage.key"
                class="p-3 rounded bg-light-surface-container-low border border-light-outline-variant flex flex-col gap-1"
              >
                <span class="text-[12px] text-light-on-surface-variant">{{ stage.label }}</span>
                <span class="text-[20px] font-semibold text-light-on-surface tabular-nums">{{ stage.count }}</span>
                <span class="font-mono text-[11px] text-light-on-surface-variant tabular-nums">{{ stage.pct }}%</span>
              </div>
            </div>
          </div>
        </section>

        <!-- Recent Tasks -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
          <header class="px-5 py-4 border-b border-light-outline-variant flex items-center justify-between">
            <h2 class="text-[18px] font-semibold text-light-on-surface">最近任务与交付状态</h2>
            <button type="button" class="text-[13px] font-medium text-light-primary hover:underline" @click="navigateTo('work')">
              全部任务
            </button>
          </header>
          <div v-if="!recentTasks.length" class="p-8 text-center text-[14px] text-light-on-surface-variant">
            {{ appState.searchQuery.trim() ? '无匹配的任务记录。' : '当前项目暂无任务，可在“工作与看板”中创建需求与任务。' }}
          </div>
          <div v-else class="divide-y divide-light-outline-variant">
            <div
              v-for="t in recentTasks"
              :key="t.id"
              class="px-5 py-3.5 flex items-center justify-between gap-4 hover:bg-light-surface-container-low cursor-pointer transition-colors duration-100"
              @click="appState.activeTaskId = t.id"
            >
              <div class="min-w-0 flex flex-col gap-0.5">
                <div class="text-[14px] font-medium text-light-on-surface truncate">{{ t.title }}</div>
                <div class="text-[12px] text-light-on-surface-variant flex items-center gap-2">
                  <span class="font-mono">{{ t.id }}</span>
                  <span aria-hidden="true">·</span>
                  <span class="tabular-nums">{{ t.progress }}%</span>
                  <span aria-hidden="true">·</span>
                  <span>{{ (t.assignees || []).map((a) => a.name).join('、') || '待分配' }}</span>
                </div>
              </div>
              <StatusTag
                :label="taskStatusMeta(t.status, appState.workflow?.stages).label"
                :tone="taskStatusMeta(t.status, appState.workflow?.stages).tone"
                :icon="taskStatusMeta(t.status, appState.workflow?.stages).icon"
              />
            </div>
          </div>
        </section>
      </div>

      <!-- Right 4 Cols -->
      <div class="xl:col-span-4 flex flex-col gap-6">
        <!-- Attention Matters -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-3">
          <h2 class="text-[18px] font-semibold text-light-on-surface">待处理事项</h2>
          <div class="flex flex-col gap-2.5">
            <div v-if="reviewTasks" class="p-3 rounded bg-light-surface-container-low border border-light-outline-variant flex items-center justify-between">
              <span class="text-[13px] text-light-on-surface">待审核任务</span>
              <StatusTag :label="`${reviewTasks} 项待审`" tone="warning" icon="rate_review" />
            </div>
            <div v-if="blockedTasks" class="p-3 rounded bg-light-surface-container-low border border-light-outline-variant flex items-center justify-between">
              <span class="text-[13px] text-light-on-surface">阻塞任务</span>
              <StatusTag :label="`${blockedTasks} 项阻塞`" tone="error" icon="block" />
            </div>
            <div v-if="activeTasks" class="p-3 rounded bg-light-surface-container-low border border-light-outline-variant flex items-center justify-between">
              <span class="text-[13px] text-light-on-surface">进行中任务</span>
              <StatusTag :label="`${activeTasks} 项推进中`" tone="primary" icon="pending" />
            </div>
            <div v-if="!reviewTasks && !blockedTasks && !activeTasks" class="py-4 text-center text-[13px] text-light-on-surface-variant">
              暂无需要立即介入的事项
            </div>
          </div>
        </section>

        <!-- Members & Local Agent Ownership -->
        <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
          <header class="flex items-center justify-between gap-2">
            <h2 class="text-[18px] font-semibold text-light-on-surface">项目成员 ({{ appState.projectMembers.length }})</h2>
            <ProjectRoleSelfService />
            <button
              v-if="isManager"
              type="button"
              class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap shrink-0"
              @click="appState.modals.projectMembers = true"
            >
              管理成员
            </button>
          </header>

          <div v-if="!appState.projectMembers.length" class="text-[13px] text-light-on-surface-variant">
            暂无成员数据
          </div>
          <div v-else class="divide-y divide-light-outline-variant">
            <div v-for="m in appState.projectMembers" :key="m.id" class="py-2.5 flex items-center justify-between gap-3">
              <div class="flex items-center gap-2.5 min-w-0">
                <div class="w-8 h-8 rounded-full bg-light-on-primary-container text-light-primary flex items-center justify-center text-[13px] font-semibold shrink-0">
                  {{ m.name.slice(0, 1).toUpperCase() }}
                </div>
                <div class="min-w-0">
                  <div class="text-[13px] font-medium text-light-on-surface truncate">{{ m.name }}</div>
                  <div class="text-[12px] text-light-on-surface-variant truncate">
                    {{ projectRoleLabel(m.project_role) }} · {{ workFunctionLabel(m.work_function) }}
                  </div>
                </div>
              </div>
              <span class="font-mono text-[11px] text-light-on-surface-variant shrink-0">{{ m.username }}</span>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>
