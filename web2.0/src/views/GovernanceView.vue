<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  ApiError,
  evidenceTypeLabel,
  formatSlaDuration,
  formatTime,
  projectRoleLabel,
  workFunctionLabel,
  workflowCategoryLabel,
  workflowNodeTypeMeta,
} from '../api';
import StatusTag from '../components/StatusTag.vue';
// 指定项目成员
import WorkflowCanvasEditor from '../components/WorkflowCanvasEditor.vue';
import {
  api,
  appState,
  currentProject,
  isManager,
  isProjectClosed,
  isReviewer,
  loadGovernanceData,
  loadProjectApprovals,
  refreshCurrentProject,
  showToast,
} from '../store/appStore';

const customGateKey = ref('');
const gateRoles = ['owner','manager','reviewer','member'];
type GateEntry = {config:Record<string,unknown>;system_locked?:boolean};
const gateEdit = ref<{key:string;pid:string;session:number;selection:number;source:string;roles:string[]}|null>(null);
const savingGate = ref(false);
function invalidGateRoles(entry:GateEntry) {
  const roles=entry.config?.required_roles;
  return roles!==undefined && (!Array.isArray(roles) || roles.some(r=>typeof r!=='string' || !gateRoles.includes(r)));
}
function beginGateRepair(key:string,entry:GateEntry){
  if(!isManager.value||isProjectClosed.value||entry.system_locked||savingGate.value||!currentProject.value||!invalidGateRoles(entry))return;
  gateEdit.value={key,pid:currentProject.value.id,session:appState.authSessionSeq,selection:appState.projectSelectionSeq,
    source:JSON.stringify(entry.config),roles:[]};
}
watch([()=>appState.projectSelectionSeq,()=>appState.authSessionSeq,isManager,isProjectClosed],()=>{gateEdit.value=null;});
async function repairGate(){
  const edit=gateEdit.value;
  if(!edit||!edit.roles.length||savingGate.value)return;
  const current=()=>gateEdit.value===edit&&currentProject.value?.id===edit.pid&&appState.authSessionSeq===edit.session&&
    appState.projectSelectionSeq===edit.selection&&isManager.value&&!isProjectClosed.value;
  if(!current()||edit.roles.some(r=>!gateRoles.includes(r)))return;
  const roles=[...edit.roles];
  savingGate.value=true;
  try{
    const fresh=await api<{gates:Record<string,GateEntry>}>(`/api/v1/projects/${edit.pid}/gates`);
    if(!current())return;
    const entry=fresh.gates[edit.key];
    if(!entry||entry.system_locked||JSON.stringify(entry.config)!==edit.source||!invalidGateRoles(entry)){
      gateEdit.value=null;await loadGovernanceData();showToast('门禁配置已变化，请重新核对后修正','error');return;
    }
    await api(`/api/v1/projects/${edit.pid}/gates/${encodeURIComponent(edit.key)}`,{method:'PUT',
      body:JSON.stringify({...entry.config,required_roles:roles,repair_legacy_roles:true,expected_legacy_config:entry.config})});
    if(current()){gateEdit.value=null;await loadGovernanceData();showToast('门禁角色已修正，其他规则保留','success');}
  }catch(err){
    if(current()){
      if(err instanceof ApiError && err.status===409){
        gateEdit.value=null;
        try{await loadGovernanceData(edit.pid,edit.selection);}
        catch{/* User still needs to re-open the currently verified configuration. */}
        if(currentProject.value?.id===edit.pid&&appState.authSessionSeq===edit.session&&appState.projectSelectionSeq===edit.selection)
          showToast('门禁配置已变化，未覆盖原设置。请重新核对后修正。','error');
      }else showToast('保存门禁角色失败，请刷新核对配置','error');
    }
  }
  finally{savingGate.value=false;}
}
const workflowSectionTab = ref<'current' | 'templates'>('current');
const currentDisplayMode = ref<'cards' | 'canvas'>('cards');
const selectedPreviewKey = ref('');
const templateCategory = ref<'ALL' | 'DELIVERY' | 'QUALITY' | 'HOTFIX' | 'ARCHITECTURE'>('ALL');
const applyingTemplateId = ref<string | null>(null);
const decidingApproval = ref(false);

// Another project member may submit a request after this tab loaded its summary.
// Re-read at the governance entry and when the selected project changes.
watch(() => appState.selectedProjectId, () => { void loadProjectApprovals(); }, { immediate: true });

const sortedStages = computed(() =>
  [...(appState.workflow?.stages || [])].sort((a, b) => a.order - b.order)
);

const loopBackRules = computed(() =>
  sortedStages.value.filter((st) => Boolean(st.reject_target_key))
);

const filteredTemplates = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  return appState.workflowTemplates.filter((tpl) => {
    if (templateCategory.value !== 'ALL' && tpl.category !== templateCategory.value) return false;
    if (!q) return true;
    return (
      tpl.name.toLowerCase().includes(q) ||
      tpl.summary.toLowerCase().includes(q) ||
      tpl.recommended_for.toLowerCase().includes(q) ||
      tpl.stages.some((s) => s.name.toLowerCase().includes(q) || s.key.toLowerCase().includes(q))
    );
  });
});

async function applyTemplateQuick(templateId: string) {
  if (!currentProject.value || isProjectClosed.value || !isManager.value) return;
  applyingTemplateId.value = templateId;
  try {
    await api(`/api/v1/projects/${currentProject.value.id}/workflow/apply-template`, {
      method: 'POST',
      body: JSON.stringify({
        template_id: templateId,
        apply_recommended_quality_policy: true,
      }),
    });
    await refreshCurrentProject();
    workflowSectionTab.value = 'current';
    showToast('流程模板与推荐质量策略已应用到当前项目', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '应用模板失败', 'error');
  } finally {
    applyingTemplateId.value = null;
  }
}

const customAndLockedGates = computed(() =>
  Object.entries(appState.gates || {}).filter(([key]) => key !== 'ARTIFACT_QUALITY')
);

const qd = computed(() => (appState.qualityDashboard || {}) as {
  quality_totals?: { PASS?: number; FAIL?: number; NEEDS_REVIEW?: number };
  task_count?: number;
  pass_rate?: number | null;
  daily_trend?: Array<{ date: string; pass: number; fail: number; needs_review: number }>;
  breakdowns?: Record<string, Array<{ key: string; FAIL: number; total: number }>>;
  recent_failures?: Array<{ version_id: string; task_id: string; task_title: string; artifact_type: string; version_number: number; score: number }>;
});

const openRisksCount = computed(() => appState.qualityRisks.filter((r) => ['OPEN', 'IN_PROGRESS'].includes(r.status)).length);
const highRisksCount = computed(() => appState.qualityRisks.filter((r) => ['HIGH', 'CRITICAL'].includes(r.severity)).length);

const filteredRisks = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  if (!q) return appState.qualityRisks;
  return appState.qualityRisks.filter(
    (r) =>
      r.title.toLowerCase().includes(q) ||
      r.description.toLowerCase().includes(q) ||
      (r.task_id || '').toLowerCase().includes(q)
  );
});

const filteredRequirements = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  if (!q) return appState.requirements;
  return appState.requirements.filter(
    (req) =>
      req.title.toLowerCase().includes(q) ||
      req.id.toLowerCase().includes(q) ||
      req.description.toLowerCase().includes(q)
  );
});

const filteredAudit = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  return appState.auditEvents.filter((e) => {
    if (!q) return true;
    return (
      String(e.event_type || '').toLowerCase().includes(q) ||
      String(e.actor_name || '').toLowerCase().includes(q) ||
      String(e.task_id || '').toLowerCase().includes(q)
    );
  });
});

function resolveMemberName(memberId: unknown): string {
  const id = String(memberId || '').trim();
  if (!id) return '未知成员';
  const pm = appState.projectMembers.find((m) => m.id === id);
  if (pm) return pm.name;
  const u = appState.users.find((m) => m.id === id);
  if (u) return u.name;
  return id;
}

async function setQualityRange(days: 7 | 30 | 90) {
  appState.qualityRangeDays = days;
  await loadGovernanceData();
}

async function addCustomGate() {
  if (!currentProject.value || isProjectClosed.value || !isManager.value) return;
  const key = customGateKey.value.trim().toUpperCase();
  if (!key) {
    showToast('请输入门禁 Key（例如 SECURITY_REVIEW）', 'error');
    return;
  }
  if(appState.gates[key]){showToast('门禁已存在，请在原配置中修正，不能覆盖','error');return;}
  try {
    await api(`/api/v1/projects/${currentProject.value.id}/gates/${encodeURIComponent(key)}`, {
      method: 'PUT',
      body: JSON.stringify({
        enabled: true,
        required_roles: ['reviewer'],
        required_evidence: true,
        applies_to: 'REVIEW',
      }),
    });
    customGateKey.value = '';
    await loadGovernanceData();
    showToast('附加门禁已保存', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '保存门禁失败', 'error');
  }
}

async function decideApproval(approvalId: string, decision: 'APPROVE' | 'REJECT') {
  const pid = currentProject.value?.id;
  const approval = appState.approvals.find(item => item.id === approvalId);
  if (!pid || isProjectClosed.value || decidingApproval.value || appState.approvalsState !== 'ready'
      || !approval?.can_decide || approval.project_id !== pid) return;
  decidingApproval.value = true;
  try {
    await api(`/api/v1/projects/${pid}/approvals/${approvalId}/decision`, {
      method: 'POST',
      body: JSON.stringify({ decision, reason: decision === 'APPROVE' ? '同意角色变更' : '拒绝角色变更' }),
    });
    await loadGovernanceData(pid);
    if (pid === currentProject.value?.id) {
      showToast(decision === 'APPROVE' ? '角色变更已批准' : '角色变更已拒绝', 'success');
    }
  } catch (e) {
    if (pid === currentProject.value?.id) showToast(e instanceof Error ? e.message : '审批失败', 'error');
  } finally {
    decidingApproval.value = false;
  }
}

async function exportAuditCsv() {
  if (!currentProject.value) return;
  try {
    const res = await fetch(`/api/v1/projects/${currentProject.value.id}/audit.csv`, {
      headers: { Authorization: `Bearer ${appState.token}` },
    });
    if (!res.ok) throw new Error('导出失败');
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `daep-audit-${currentProject.value.id}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    showToast('审计日志 CSV 已导出', 'success');
  } catch (e) {
    showToast(e instanceof Error ? e.message : '导出失败', 'error');
  }
}
</script>

<template>
  <div v-if="!isReviewer" class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-10 text-center">
    <p class="text-[15px] font-medium text-light-on-surface">仅项目管理员或审核人员可查看项目治理与质量门禁</p>
  </div>

  <div v-else class="flex flex-col gap-6">
    <header class="flex flex-col md:flex-row md:items-end justify-between gap-4">
      <div class="flex flex-col gap-1">
        <h1 class="text-[24px] leading-[32px] font-semibold text-light-on-surface">治理与交付质量门禁</h1>
        <p class="text-[14px] text-light-on-surface-variant">Workflow 流程模板与节点编排 · 系统强制门禁 · 决策台账 · 质量风险闭环</p>
      </div>
      <div v-if="isManager && !isProjectClosed" class="flex flex-wrap items-center gap-2.5 shrink-0">
        <button
          type="button"
          class="px-3.5 py-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap inline-flex items-center gap-1.5"
          @click="appState.modals.workflowDesigner = true"
        >
          <span class="material-symbols-outlined text-[16px]" aria-hidden="true">account_tree</span>
          <span>画布拖拽编排</span>
        </button>
        <button
          type="button"
          class="px-4 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium whitespace-nowrap"
          @click="appState.modals.qualityPolicy = true"
        >
          配置质量策略
        </button>
      </div>
    </header>

    <div
      v-if="isProjectClosed"
      class="p-3.5 rounded-lg border border-warning/30 bg-warning-container text-on-warning-container text-[13px] flex items-center gap-2"
    >
      <span class="material-symbols-outlined text-[18px]" aria-hidden="true">lock</span>
      <span>当前项目已收口（CLOSED），治理配置、门禁、决策归档与角色审批均处于只读查看模式。</span>
    </div>

    <!-- Workflow Pipeline & Templates Library -->
    <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
      <header class="flex flex-col lg:flex-row lg:items-center justify-between gap-3 pb-3 border-b border-light-outline-variant">
        <div class="flex flex-col gap-0.5">
          <div class="flex flex-wrap items-center gap-2">
            <h2 class="text-[18px] font-semibold text-light-on-surface">交付工作流 (Workflow)</h2>
            <StatusTag
              :label="appState.workflow?.enabled ? '约束已启用' : '约束已关闭'"
              :tone="appState.workflow?.enabled ? 'success' : 'neutral'"
            />
          </div>
          <p class="text-[13px] text-light-on-surface-variant">
            当前流程：{{ appState.workflow?.template_name || '自定义/默认精简流程' }}
            <span aria-hidden="true">·</span>
            <span class="tabular-nums">{{ sortedStages.length }} 个阶段节点</span>
            <span aria-hidden="true">·</span>
            系统强制保留 REVIEW 人工关口
          </p>
        </div>

        <div class="flex flex-wrap items-center gap-2.5">
          <div class="inline-flex items-center gap-1 p-1 rounded bg-light-surface-container-low border border-light-outline-variant">
            <button
              type="button"
              class="px-3 py-1.5 rounded-sm text-[12px] font-medium transition-colors whitespace-nowrap"
              :class="workflowSectionTab === 'current' ? 'bg-light-surface-container-lowest text-light-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
              @click="workflowSectionTab = 'current'"
            >
              当前项目流程 ({{ sortedStages.length }})
            </button>
            <button
              type="button"
              class="px-3 py-1.5 rounded-sm text-[12px] font-medium transition-colors whitespace-nowrap"
              :class="workflowSectionTab === 'templates' ? 'bg-light-surface-container-lowest text-light-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
              @click="workflowSectionTab = 'templates'"
            >
              流程模板库 ({{ appState.workflowTemplates.length }})
            </button>
          </div>
        </div>
      </header>

      <!-- Tab 1: Current Project Pipeline Canvas -->
      <div v-if="workflowSectionTab === 'current'" class="flex flex-col gap-4">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="inline-flex items-center gap-1 p-1 rounded bg-light-surface-container-low border border-light-outline-variant">
            <button
              type="button"
              class="px-2.5 py-1 rounded-sm text-[11px] font-medium transition-colors"
              :class="currentDisplayMode === 'cards' ? 'bg-light-surface-container-lowest text-light-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
              @click="currentDisplayMode = 'cards'"
            >
              阶段卡片视图
            </button>
            <button
              type="button"
              class="px-2.5 py-1 rounded-sm text-[11px] font-medium transition-colors"
              :class="currentDisplayMode === 'canvas' ? 'bg-light-surface-container-lowest text-light-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
              @click="currentDisplayMode = 'canvas'"
            >
              拓扑连线视图
            </button>
          </div>
          <button
            v-if="isManager"
            type="button"
            class="h-8 px-3 rounded border border-light-primary/40 bg-light-on-primary-container/25 text-[12px] font-medium text-light-primary hover:bg-light-on-primary-container/50 inline-flex items-center gap-1.5"
            @click="appState.modals.workflowDesigner = true"
          >
            <span class="material-symbols-outlined text-[15px]" aria-hidden="true">drag_indicator</span>
            <span>{{isProjectClosed ? '查看工作流配置（只读）' : '打开画布拖拽编排器'}}</span>
          </button>
        </div>

        <WorkflowCanvasEditor
          v-if="currentDisplayMode === 'canvas'"
          :stages="sortedStages"
          :selected-key="selectedPreviewKey"
          :readonly="true"
          @select="selectedPreviewKey = $event"
        />

        <div v-else class="flex items-stretch gap-2.5 overflow-x-auto pb-2">
          <template v-for="(st, idx) in sortedStages" :key="st.key">
            <div v-if="idx > 0" class="flex items-center shrink-0">
              <span class="material-symbols-outlined text-[18px] text-light-outline" aria-hidden="true">arrow_forward</span>
            </div>
            <article
              class="min-w-[215px] max-w-[240px] p-3.5 rounded border flex flex-col justify-between gap-2.5 shrink-0"
              :class="
                st.key === 'DONE'
                  ? 'bg-success-container/50 border-success/30'
                  : st.key === 'REVIEW' || st.node_type === 'HUMAN_GATE'
                    ? 'bg-warning-container/50 border-warning/30'
                    : st.node_type === 'QUALITY_GATE'
                      ? 'bg-light-on-primary-container/40 border-light-primary/30'
                      : 'bg-light-surface-container-low/70 border-light-outline-variant'
              "
            >
              <div class="space-y-1.5">
                <div class="flex items-center justify-between gap-2 text-[11px] text-light-on-surface-variant">
                  <span class="inline-flex items-center gap-1 font-medium text-light-on-surface">
                    <span class="material-symbols-outlined text-[14px]" aria-hidden="true">{{ workflowNodeTypeMeta(st.node_type).icon }}</span>
                    <span>{{ workflowNodeTypeMeta(st.node_type).shortLabel }}</span>
                  </span>
                  <span class="font-mono tabular-nums text-light-outline">#{{ st.order }} · {{ st.key }}</span>
                </div>

                <h3 class="text-[14px] font-semibold text-light-on-surface leading-snug">{{ st.name }}</h3>
                <p v-if="st.description" class="text-[12px] text-light-on-surface-variant line-clamp-2">
                  {{ st.description }}
                </p>
              </div>

              <div class="pt-2 border-t border-light-outline-variant/60 space-y-1 text-[11px] text-light-on-surface-variant">
                <div class="font-mono tabular-nums truncate">
                  审批: {{ st.approval_role === 'none' ? '自动' : st.approval_role }}
                  · 职能: {{ st.owner_function ? workFunctionLabel(st.owner_function) : '通用' }}
                  · SLA: {{ formatSlaDuration(st.sla_seconds) }}
                </div>
                <div v-if="st.required_evidence?.length" class="truncate text-light-on-surface">
                  证据门禁：{{ st.required_evidence.map(evidenceTypeLabel).join('、') }}
                </div>
                <div class="font-mono truncate">
                  流转 → {{ st.next_keys.length ? st.next_keys.join(', ') : '流程闭环' }}
                </div>
                <div v-if="st.reject_target_key" class="font-mono text-light-error truncate">
                  退回 ↩ {{ st.reject_target_key }}
                </div>
              </div>
            </article>
          </template>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-light-outline-variant/60 text-[12px] text-light-on-surface-variant">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-medium text-light-on-surface">回退环路规则：</span>
            <span v-if="!loopBackRules.length">当前阶段未配置自动退回节点（REVIEW 默认退回至 IN_PROGRESS）。</span>
            <span v-else class="font-mono">
              {{ loopBackRules.map((st) => `${st.key} 不通过 ↩ ${st.reject_target_key}`).join(' · ') }}
            </span>
          </div>
          <div class="flex items-center gap-3 shrink-0">
            <button
              type="button"
              class="text-light-primary hover:underline font-medium"
              @click="workflowSectionTab = 'templates'"
            >
              浏览流程模板库
            </button>
            <button
              v-if="isManager && !isProjectClosed"
              type="button"
              class="text-light-on-surface hover:underline font-medium"
              @click="appState.modals.workflowDesigner = true"
            >
              进入节点编排器 →
            </button>
          </div>
        </div>
      </div>

      <!-- Tab 2: LoopForge-Style Workflow Templates Library -->
      <div v-else class="flex flex-col gap-4">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="inline-flex flex-wrap items-center gap-1 p-1 rounded bg-light-surface-container-low border border-light-outline-variant">
            <button
              v-for="[catKey, catLabel] in ([
                ['ALL', '全部场景'],
                ['DELIVERY', '标准交付'],
                ['QUALITY', '严苛质量'],
                ['HOTFIX', '快速修复'],
                ['ARCHITECTURE', '契约架构'],
              ] as const)"
              :key="catKey"
              type="button"
              class="px-2.5 py-1 rounded-sm text-[12px] font-medium transition-colors whitespace-nowrap"
              :class="templateCategory === catKey ? 'bg-light-surface-container-lowest text-light-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
              @click="templateCategory = catKey"
            >
              {{ catLabel }}
            </button>
          </div>
          <span class="text-[12px] text-light-on-surface-variant">
            选择一个 SOP 蓝图一键装配当前项目的阶段流转与推荐质量门禁
          </span>
        </div>

        <div
          v-if="!filteredTemplates.length"
          class="p-8 rounded border border-light-outline-variant bg-light-surface-container-low/40 text-center space-y-2"
        >
          <p class="text-[13px] text-light-on-surface-variant">没有符合当前筛选条件的工作流模板。</p>
          <button
            type="button"
            class="px-3 py-1.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low"
            @click="templateCategory = 'ALL'; appState.searchQuery = ''"
          >
            重置筛选
          </button>
        </div>

        <div v-else class="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <article
            v-for="tpl in filteredTemplates"
            :key="tpl.id"
            class="p-4 rounded-lg border flex flex-col justify-between gap-3.5 transition-colors"
            :class="
              appState.workflow?.template_id === tpl.id
                ? 'border-light-primary bg-light-on-primary-container/25'
                : 'border-light-outline-variant bg-light-surface-container-low/30 hover:border-light-outline'
            "
          >
            <div class="space-y-2.5">
              <div class="flex items-center justify-between gap-2 text-[11px] text-light-on-surface-variant">
                <span class="font-medium text-light-primary">
                  {{ workflowCategoryLabel(tpl.category) }}
                  <span aria-hidden="true">·</span>
                  <span class="font-mono tabular-nums">{{ tpl.stages.length }} 节点</span>
                </span>
                <span v-if="appState.workflow?.template_id === tpl.id" class="font-medium text-light-primary">
                  当前已应用
                </span>
                <span v-else class="font-mono">{{ tpl.id }}</span>
              </div>

              <div>
                <h3 class="text-[15px] font-semibold text-light-on-surface">{{ tpl.name }}</h3>
                <p class="text-[13px] text-light-on-surface-variant mt-1">{{ tpl.summary }}</p>
              </div>

              <div class="text-[12px] text-light-on-surface-variant">
                <span class="font-medium text-light-on-surface">适用场景：</span>{{ tpl.recommended_for }}
              </div>

              <div class="p-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[11px] font-mono text-light-on-surface flex flex-wrap items-center gap-1.5">
                <template v-for="(st, i) in tpl.stages" :key="st.key">
                  <span v-if="i > 0" class="text-light-outline">→</span>
                  <span
                    :class="
                      st.node_type === 'HUMAN_GATE'
                        ? 'text-warning font-semibold'
                        : st.node_type === 'QUALITY_GATE'
                          ? 'text-light-primary font-semibold'
                          : 'text-light-on-surface'
                    "
                  >
                    {{ st.name }}
                  </span>
                </template>
              </div>

              <div class="text-[11px] font-mono tabular-nums text-light-on-surface-variant">
                推荐质量门禁：覆盖率 ≥ {{ tpl.recommended_quality_policy.min_coverage_percent ?? '不限' }}{{ tpl.recommended_quality_policy.min_coverage_percent != null ? '%' : '' }}
                · 失败用例 ≤ {{ tpl.recommended_quality_policy.max_failed_tests ?? '不限' }}
                · Commit {{ tpl.recommended_quality_policy.require_commit_sha ? '必需' : '可选' }}
              </div>
            </div>

            <div class="pt-3 border-t border-light-outline-variant/60 flex flex-wrap items-center justify-between gap-2">
              <button
                type="button"
                class="h-8 px-3 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium text-light-on-surface hover:bg-light-surface-container-low"
                @click="appState.modals.workflowTemplateId = tpl.id"
              >
                查看配方详情
              </button>
              <button
                v-if="isManager && !isProjectClosed"
                type="button"
                :disabled="applyingTemplateId === tpl.id"
                class="h-8 px-3.5 rounded bg-light-primary text-light-on-primary text-[12px] font-medium hover:bg-light-primary-container disabled:opacity-50"
                @click="applyTemplateQuick(tpl.id)"
              >
                {{ applyingTemplateId === tpl.id ? '应用中…' : appState.workflow?.template_id === tpl.id ? '重新同步此模板' : '一键应用模板' }}
              </button>
            </div>
          </article>
        </div>
      </div>
    </section>

    <!-- Gates & Decisions & Approvals -->
    <div class="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
      <!-- Gates (4 cols) -->
      <section class="xl:col-span-4 bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-3">
        <h2 class="text-[16px] font-semibold text-light-on-surface">门禁配置 (Gates)</h2>
        <p class="text-xs text-light-on-surface-variant">门禁按项目角色判断，不使用人员工作职责。</p>
        <div class="flex flex-col gap-2">
          <div
            v-for="[key, val] in customAndLockedGates"
            :key="key"
            class="p-3 rounded border border-light-outline-variant flex flex-wrap items-center justify-between gap-2"
            :class="val.system_locked ? 'bg-light-surface-container-low' : 'bg-light-surface-container-lowest'"
          >
            <div class="min-w-0">
              <div class="font-mono text-[12px] font-semibold text-light-on-surface truncate">{{ key }}</div>
              <div class="text-[11px] text-light-on-surface-variant">
                {{ val.system_locked ? '系统强制锁定 · 不可关闭' : '项目附加门禁' }}
              </div>
            </div>
            <StatusTag :label="val.config?.enabled ? '已启用' : '已关闭'" :tone="val.config?.enabled ? 'success' : 'neutral'" />
            <div v-if="invalidGateRoles(val)" class="basis-full min-w-0 space-y-2">
              <p role="alert" class="text-xs text-light-error break-all">历史角色值无效：{{ JSON.stringify(val.config.required_roles) }}。{{val.config.enabled?'适用时将阻止执行，必须修正配置。':'再次启用前必须修正。'}}</p>
              <button v-if="isManager && !isProjectClosed && !val.system_locked" type="button" class="text-sm text-light-primary" :disabled="savingGate" @click="beginGateRepair(key,val)">修正门禁角色</button>
              <form v-if="gateEdit?.key===key" class="space-y-2" @submit.prevent="repairGate">
                <p class="text-xs">明确选择替代项目角色。现有其他门禁规则保持不变，不自动迁移旧值。</p>
                <label v-for="role in gateRoles" :key="role" class="flex items-center gap-2 text-sm">
                  <input v-model="gateEdit.roles" type="checkbox" :value="role" :disabled="savingGate" />
                  {{projectRoleLabel(role)}} ({{role}})
                </label>
                <button type="submit" :disabled="savingGate || !gateEdit.roles.length" class="button-primary text-sm">保存门禁角色</button>
                <button type="button" :disabled="savingGate" class="ml-2 text-sm" @click="gateEdit=null">取消</button>
              </form>
            </div>
          </div>
        </div>
        <div v-if="isManager && !isProjectClosed" class="pt-2 border-t border-light-outline-variant flex gap-2">
          <input
            v-model="customGateKey"
            type="text"
            placeholder="附加门禁 Key（如 SECURITY_GATE）"
            class="flex-1 rounded border border-light-outline-variant px-2.5 py-1.5 text-[12px] font-mono"
          />
          <button type="button" class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] font-medium hover:bg-light-surface-container-low" @click="addCustomGate">
            添加
          </button>
        </div>
      </section>

      <!-- Decisions (4 cols) -->
      <section class="xl:col-span-4 bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-3">
        <header class="flex items-center justify-between">
          <h2 class="text-[16px] font-semibold text-light-on-surface">项目决策台账</h2>
          <button
            v-if="isManager && !isProjectClosed"
            type="button"
            class="px-2.5 py-1 rounded bg-light-primary text-light-on-primary text-[12px] font-medium"
            @click="appState.modals.createDecision = true"
          >
            记录决策
          </button>
        </header>
        <div v-if="!appState.decisions.length" class="py-6 text-center text-[13px] text-light-on-surface-variant">
          暂无项目决策记录
        </div>
        <div v-else class="divide-y divide-light-outline-variant max-h-72 overflow-y-auto">
          <div v-for="d in appState.decisions" :key="d.id" class="py-2.5 flex flex-col gap-0.5">
            <div class="text-[13px] font-semibold text-light-on-surface">{{ d.title }}</div>
            <div class="text-[12px] text-light-on-surface-variant">{{ d.decision }}</div>
            <div class="text-[11px] font-mono text-light-outline">
              {{ d.accountable_name }} · {{ formatTime(d.created_at) }}
            </div>
          </div>
        </div>
      </section>

      <!-- Approvals (4 cols) -->
      <section class="xl:col-span-4 bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-3">
        <div class="flex items-center justify-between gap-2">
          <h2 class="text-[16px] font-semibold text-light-on-surface">角色变更审批</h2>
          <button type="button" class="text-[12px] text-light-primary disabled:opacity-50"
            :disabled="appState.approvalsState === 'loading'" @click="loadProjectApprovals()">刷新审批列表</button>
        </div>
        <div v-if="appState.approvalsState === 'idle' || appState.approvalsState === 'loading'"
          role="status" class="py-6 text-center text-[13px] text-light-on-surface-variant">
          正在加载角色变更审批…
        </div>
        <div v-else-if="appState.approvalsState === 'error'" role="alert" class="py-6 text-center text-[13px]">
          角色变更审批加载失败
          <button type="button" class="ml-2 text-light-primary" @click="loadProjectApprovals()">重新加载</button>
        </div>
        <div v-else-if="!appState.approvals.length" class="py-6 text-center text-[13px] text-light-on-surface-variant">
          暂无角色变更审批请求
        </div>
        <div v-else class="divide-y divide-light-outline-variant max-h-72 overflow-y-auto">
          <div v-for="ap in appState.approvals" :key="ap.id" class="py-2.5 flex flex-col gap-1.5">
            <div class="flex items-center justify-between gap-2">
              <div class="min-w-0">
                <div class="text-[13px] font-semibold text-light-on-surface truncate">
                  {{ resolveMemberName(ap.payload?.member_id) }}
                </div>
                <div class="text-[12px] text-light-on-surface-variant">
                  {{ projectRoleLabel(String(ap.payload?.previous_role || '')) }}
                  →
                  {{ projectRoleLabel(String(ap.payload?.new_role || '')) }}
                </div>
              </div>
              <StatusTag
                :label="ap.status === 'APPROVED' ? '已批准' : ap.status === 'REJECTED' ? '已拒绝' : ap.status === 'CANCELLED' ? '已取消' : '待审批'"
                :tone="ap.status === 'APPROVED' ? 'success' : ap.status === 'REJECTED' ? 'error' : ap.status === 'CANCELLED' ? 'neutral' : 'warning'"
              />
            </div>
            <p class="text-[12px] text-light-on-surface-variant">{{ ap.payload?.reason || '无说明' }}</p>
            <div v-if="ap.can_decide && !isProjectClosed" class="flex gap-2">
              <button type="button" class="px-2.5 py-1 rounded bg-light-primary text-light-on-primary text-[11px]" :disabled="decidingApproval" @click="decideApproval(ap.id, 'APPROVE')">批准</button>
              <button type="button" class="px-2.5 py-1 rounded border border-light-error text-light-error text-[11px]" :disabled="decidingApproval" @click="decideApproval(ap.id, 'REJECT')">拒绝</button>
            </div>
            <p v-else-if="ap.status === 'PENDING' && !isProjectClosed" class="text-[12px] text-light-on-surface-variant">
              <span v-if="ap.requester_member_id === appState.me?.id">你是申请人，不能批准或拒绝自己的申请。</span>
              <span v-else>当前账号无权审批此申请。</span>
              <template v-if="ap.payload?.request_kind === 'SELF'">请联系申请人以外的项目管理员、Owner 或平台管理员处理。</template>
              <template v-else>请联系申请人以外的项目 Owner 或平台管理员，在「治理与门禁 → 角色变更审批」中处理。</template>
            </p>
          </div>
        </div>
      </section>
    </div>

    <!-- Quality Policy & Quality Dashboard -->
    <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-5">
      <header class="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 class="text-[18px] font-semibold text-light-on-surface">交付质量策略与看板分析</h2>
          <p class="text-[13px] text-light-on-surface-variant">
            当前策略：最低覆盖率 {{ appState.qualityPolicy.min_coverage_percent ?? '不限' }}{{ appState.qualityPolicy.min_coverage_percent != null ? '%' : '' }}
            · 最大失败用例 {{ appState.qualityPolicy.max_failed_tests ?? '不限' }}
            · Commit SHA {{ appState.qualityPolicy.require_commit_sha ? '必需' : '可选' }}
            · 测试报告 {{ appState.qualityPolicy.require_test_report ? '必需' : '可选' }}
          </p>
        </div>
        <div class="inline-flex items-center gap-1 p-1 rounded bg-light-surface-container-low border border-light-outline-variant self-start">
          <button
            v-for="days in ([7, 30, 90] as const)"
            :key="days"
            type="button"
            class="px-3 py-1 rounded-sm text-[12px] font-medium tabular-nums"
            :class="appState.qualityRangeDays === days ? 'bg-light-surface-container-lowest text-light-primary' : 'text-light-on-surface-variant'"
            @click="setQualityRange(days)"
          >
            {{ days }} 天
          </button>
        </div>
      </header>

      <div class="grid grid-cols-2 lg:grid-cols-5 gap-3">
        <div class="p-3.5 rounded bg-light-surface-container-low border border-light-outline-variant">
          <div class="text-[12px] text-light-on-surface-variant">质量通过</div>
          <div class="text-[22px] font-semibold text-success tabular-nums mt-0.5">{{ qd.quality_totals?.PASS ?? 0 }}</div>
        </div>
        <div class="p-3.5 rounded bg-light-surface-container-low border border-light-outline-variant">
          <div class="text-[12px] text-light-on-surface-variant">质量失败</div>
          <div class="text-[22px] font-semibold text-light-error tabular-nums mt-0.5">{{ qd.quality_totals?.FAIL ?? 0 }}</div>
        </div>
        <div class="p-3.5 rounded bg-light-surface-container-low border border-light-outline-variant">
          <div class="text-[12px] text-light-on-surface-variant">待人工确认</div>
          <div class="text-[22px] font-semibold text-warning tabular-nums mt-0.5">{{ qd.quality_totals?.NEEDS_REVIEW ?? 0 }}</div>
        </div>
        <div class="p-3.5 rounded bg-light-surface-container-low border border-light-outline-variant">
          <div class="text-[12px] text-light-on-surface-variant">涉及任务数</div>
          <div class="text-[22px] font-semibold text-light-on-surface tabular-nums mt-0.5">{{ qd.task_count ?? 0 }}</div>
        </div>
        <div class="p-3.5 rounded bg-light-surface-container-low border border-light-outline-variant">
          <div class="text-[12px] text-light-on-surface-variant">交付通过率</div>
          <div class="text-[22px] font-semibold text-light-on-surface tabular-nums mt-0.5">{{ qd.pass_rate != null ? `${qd.pass_rate}%` : '—' }}</div>
        </div>
      </div>

      <!-- Daily Trend & 4 Dimension Breakdowns -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div class="p-4 rounded border border-light-outline-variant">
          <h3 class="text-[14px] font-semibold text-light-on-surface mb-3">每日质量趋势</h3>
          <div v-if="!qd.daily_trend?.length" class="text-[13px] text-light-on-surface-variant py-4 text-center">
            时间范围内暂无交付快照数据
          </div>
          <div v-else class="flex flex-col gap-2.5">
            <div v-for="day in qd.daily_trend" :key="day.date" class="flex flex-col gap-1">
              <div class="flex justify-between text-[12px] font-mono tabular-nums">
                <span class="text-light-on-surface-variant">{{ day.date }}</span>
                <span>通过 {{ day.pass }} · 失败 {{ day.fail }} · 待确认 {{ day.needs_review }}</span>
              </div>
              <div class="h-2 rounded-full bg-light-surface-container-low overflow-hidden flex">
                <div class="bg-success h-full" :style="{ width: `${(100 * day.pass) / Math.max(1, day.pass + day.fail + day.needs_review)}%` }" />
                <div class="bg-light-error h-full" :style="{ width: `${(100 * day.fail) / Math.max(1, day.pass + day.fail + day.needs_review)}%` }" />
                <div class="bg-warning h-full" :style="{ width: `${(100 * day.needs_review) / Math.max(1, day.pass + day.fail + day.needs_review)}%` }" />
              </div>
            </div>
          </div>
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div
            v-for="[dimKey, dimLabel] in ([
              ['task', '按任务统计'],
              ['artifact_type', '按交付类型'],
              ['agent', '按 Agent 统计'],
              ['member', '按成员统计'],
            ] as const)"
            :key="dimKey"
            class="p-3.5 rounded border border-light-outline-variant"
          >
            <h4 class="text-[13px] font-semibold text-light-on-surface mb-2">{{ dimLabel }}</h4>
            <div v-if="!qd.breakdowns?.[dimKey]?.length" class="text-[12px] text-light-on-surface-variant">暂无数据</div>
            <div v-else class="space-y-1.5">
              <div v-for="row in qd.breakdowns[dimKey].slice(0, 5)" :key="row.key" class="flex justify-between text-[12px] gap-2">
                <span class="truncate text-light-on-surface">{{ row.key }}</span>
                <span class="font-mono tabular-nums text-light-on-surface-variant shrink-0">失败 {{ row.FAIL }} / {{ row.total }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- Quality Risks -->
    <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
      <header class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 class="text-[18px] font-semibold text-light-on-surface">质量风险台账 (Quality Risks)</h2>
          <p class="text-[13px] text-light-on-surface-variant">交付门禁失败时自动生成风险记录，支持指派责任人与整改闭环</p>
        </div>
        <div class="text-[12px] font-mono tabular-nums text-light-on-surface-variant">
          未关闭 {{ openRisksCount }} · 高/严重 {{ highRisksCount }} · 总计 {{ filteredRisks.length }}
        </div>
      </header>

      <div v-if="!filteredRisks.length" class="py-6 text-center text-[13px] text-light-on-surface-variant">
        {{ appState.searchQuery.trim() ? '无匹配的质量风险记录。' : '当前项目暂无质量风险记录。当任务提交未满足质量策略的交付物时，系统会自动创建风险。' }}
      </div>
      <div v-else class="divide-y divide-light-outline-variant">
        <div v-for="r in filteredRisks" :key="r.id" class="py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <span class="text-[14px] font-medium text-light-on-surface">{{ r.title }}</span>
              <StatusTag
                :label="r.severity"
                :tone="r.severity === 'HIGH' || r.severity === 'CRITICAL' ? 'error' : r.severity === 'MEDIUM' ? 'warning' : 'neutral'"
              />
              <StatusTag :label="r.status" :tone="r.status === 'RESOLVED' ? 'success' : 'primary'" />
            </div>
            <p class="text-[12px] text-light-on-surface-variant mt-0.5">{{ r.description }}</p>
          </div>
          <button
            type="button"
            class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] font-medium text-light-on-surface hover:bg-light-surface-container-low shrink-0"
            @click="appState.modals.riskDetailId = r.id"
          >
            {{ isProjectClosed ? '查看详情' : '详情 / 整改' }}
          </button>
        </div>
      </div>
    </section>

    <!-- Requirement Acceptance & Audit Log -->
    <div class="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
      <section class="xl:col-span-5 bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-3">
        <h2 class="text-[16px] font-semibold text-light-on-surface">需求验收门禁</h2>
        <div v-if="!filteredRequirements.length" class="py-6 text-center text-[13px] text-light-on-surface-variant">
          {{ appState.searchQuery.trim() ? '无匹配需求' : '暂无需求' }}
        </div>
        <div v-else class="divide-y divide-light-outline-variant">
          <div v-for="req in filteredRequirements" :key="req.id" class="py-2.5 flex items-center justify-between gap-3">
            <div class="min-w-0">
              <div class="text-[13px] font-medium text-light-on-surface truncate">{{ req.title }}</div>
              <div class="text-[11px] font-mono text-light-on-surface-variant">{{ req.id }}</div>
            </div>
            <button
              type="button"
              class="px-2.5 py-1 rounded border border-light-outline-variant text-[12px] text-light-primary hover:bg-light-on-primary-container shrink-0"
              @click="appState.activeRequirementId = req.id"
            >
              验收报告
            </button>
          </div>
        </div>
      </section>

      <section class="xl:col-span-7 bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-3">
        <header class="flex flex-wrap items-center justify-between gap-2">
          <h2 class="text-[16px] font-semibold text-light-on-surface">项目审计日志 ({{ filteredAudit.length }})</h2>
          <button
            type="button"
            class="px-3 py-1.5 rounded border border-light-outline-variant text-[12px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap"
            @click="exportAuditCsv"
          >
            导出 CSV
          </button>
        </header>
        <div v-if="!filteredAudit.length" class="py-6 text-center text-[13px] text-light-on-surface-variant">暂无匹配审计事件</div>
        <div v-else class="divide-y divide-light-outline-variant max-h-72 overflow-y-auto">
          <div v-for="ev in filteredAudit" :key="String(ev.id)" class="py-2 flex items-center justify-between gap-3 text-[12px]">
            <div class="min-w-0">
              <span class="font-mono text-light-primary">{{ ev.event_type }}</span>
              <span class="text-light-on-surface-variant ml-2">{{ ev.actor_name || '系统' }}</span>
              <span v-if="ev.task_id" class="font-mono text-light-outline ml-2">{{ ev.task_id }}</span>
            </div>
            <span class="font-mono text-[11px] text-light-on-surface-variant tabular-nums shrink-0">{{ formatTime(String(ev.created_at)) }}</span>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>
