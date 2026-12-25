<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue';
import {
  ApiError,
  evidenceTypeLabel,
  formatSlaDuration,
  formatTime,
  projectRoleLabel,
  workFunctionLabel,
  workflowCategoryLabel,
  workflowNodeTypeMeta,
} from '../../api';
import ModalShell from '../ModalShell.vue';
import StatusTag from '../StatusTag.vue';
import WorkflowCanvasEditor from '../WorkflowCanvasEditor.vue';
import {
  api,
  appState,
  currentProjectRole,
  isAdmin,
  isManager,
  isProjectClosed,
  refreshCurrentProject,
  showToast,
} from '../../store/appStore';
import type { MemberCandidate, WorkflowNodeType, WorkflowStage, WorkflowNodeConfig, WorkflowVersion, WorkflowConfig } from '../../types';

const busy = ref(false);

// 1. Quality Policy Modal (daep_3)
const qpForm = reactive({
  require_commit_sha: false,
  min_coverage_percent: '' as string | number,
  max_failed_tests: '' as string | number,
  require_test_report: false,
  required_artifact_types_text: '',
});
watch(
  () => appState.modals.qualityPolicy,
  (open) => {
    if (open) {
      const p = appState.qualityPolicy;
      qpForm.require_commit_sha = Boolean(p.require_commit_sha);
      qpForm.min_coverage_percent = p.min_coverage_percent ?? '';
      qpForm.max_failed_tests = p.max_failed_tests ?? '';
      qpForm.require_test_report = Boolean(p.require_test_report);
      qpForm.required_artifact_types_text = (p.required_artifact_types || []).join(', ');
    }
  }
);
async function saveQualityPolicy() {
  if (!appState.selectedProjectId || isProjectClosed.value) return;
  busy.value = true;
  try {
    const reqTypes = qpForm.required_artifact_types_text
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    await api(`/api/v1/projects/${appState.selectedProjectId}/quality-policy`, {
      method: 'PUT',
      body: JSON.stringify({
        require_commit_sha: qpForm.require_commit_sha,
        min_coverage_percent: qpForm.min_coverage_percent === '' ? null : Number(qpForm.min_coverage_percent),
        max_failed_tests: qpForm.max_failed_tests === '' ? null : Number(qpForm.max_failed_tests),
        require_test_report: qpForm.require_test_report,
        required_artifact_types: reqTypes,
      }),
    });
    appState.modals.qualityPolicy = false;
    await refreshCurrentProject();
    showToast('项目质量策略已更新', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '保存质量策略失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 2. Workflow Designer Modal & Template Preview Modal
const EVIDENCE_OPTIONS = ['design_doc', 'git_commit', 'test_report', 'pull_request', 'build_package'] as const;

const wfEnabled = ref(true);
const wfViewMode = ref<'canvas' | 'list'>('canvas');
const inspectorTab = ref<'basic'|'flow'|'advanced'>('basic');
const legacyApprovalOpen=ref(false);
const workflowBusy=ref(false);
const editorScope=ref<{project:string;actor:string;session:number;generation:number}|null>(null);
let editorGeneration=0,versionReadSeq=0;
const versionState=ref<'loading'|'ready'|'error'>('loading');
function sameEditor(scope=editorScope.value){
  return !!scope && editorScope.value===scope && appState.modals.workflowDesigner &&
    appState.selectedProjectId===scope.project && appState.me?.id===scope.actor &&
    appState.authSessionSeq===scope.session && isManager.value;
}
const designerReadonly=computed(()=>!sameEditor()||isProjectClosed.value||workflowBusy.value);
function clearDesigner(){
  editorGeneration++;versionReadSeq++;editorScope.value=null;workflowBusy.value=false;
  versions.value=[];versionId.value='';wfStages.value=[];openedWorkflow.value='';
  selectedStageKey.value='';workflowError.value=null;
}
watch([()=>appState.selectedProjectId,()=>appState.authSessionSeq,()=>appState.me?.id,isManager],()=>{
  if(editorScope.value&&!sameEditor()){
    clearDesigner();appState.modals.workflowDesigner=false;
  }
},{flush:'sync'});
function appendOrdinary(stage:WorkflowStage,event:Event){
  const select=event.target as HTMLSelectElement;const key=select.value;select.value='';
  if(!designerReadonly.value&&key&&key!==stage.key&&wfStages.value.some(s=>s.key===key)&&!stage.next_keys.includes(key))toggleStageNextKey(stage,key);
}
const memberNames=computed(()=>Object.fromEntries(appState.projectMembers.map(m=>[m.id,m.name])));
const agentNames=computed(()=>Object.fromEntries(appState.projectBoundAgents.map(a=>[a.id,a.name+' · '+(memberNames.value[a.owner_member_id]||a.owner_member_id)])));
function inspectGate(key:string){selectedStageKey.value=key;void openFlowSection('gate');}
async function openFlowSection(section:'completion'|'outlets'|'gate'){
  const scope=editorScope.value,key=selectedStage.value?.key;
  inspectorTab.value='flow';await nextTick();
  if(!sameEditor(scope)||selectedStage.value?.key!==key||inspectorTab.value!=='flow')return;
  const target=inspector.value?.querySelector<HTMLElement>('[data-flow-section="'+section+'"]');
  target?.focus({preventScroll:true});
  target?.scrollIntoView({block:'nearest',inline:'nearest'});
}
function selectStage(key:string){selectedStageKey.value=key;inspectorTab.value='basic';legacyApprovalOpen.value=false;}
function stageName(key:string){return wfStages.value.find(s=>s.key===key)?.name||key;}
function completionLabel(stage:WorkflowStage){
  const kind=stage.node_config?.node_type||stage.node_type;
  return kind==='MANUAL'?'指定成员完成人工执行':kind==='AGENT'?'执行成功且正式产物人工审核通过':kind==='SYSTEM'?'明确执行系统节点': '当前发布版不支持该节点';
}
function outletLabel(stage:WorkflowStage){
  const gate=stage.node_config?.gate;
  if(gate?.enabled)return '审批通过：'+(gate.approved_next_key?stageName(gate.approved_next_key):'待配置');
  return stage.next_keys.length?stage.next_keys.map(stageName).join('、'):'无普通出口（发布版终点；传统流程可能按序补齐）';
}
function publishIssue(stage:WorkflowStage):{message:string;tab:'basic'|'flow'|'advanced'}|null{
  const cfg=normalizedStageNodeConfig(stage),kind=cfg.node_type;
  if(!stage.name.trim())return {message:'请填写节点名称',tab:'basic'};
  if(!['MANUAL','AGENT','SYSTEM'].includes(kind))return {message:'当前发布版仅支持人工、Agent 与系统节点',tab:'basic'};
  if(stage.run_status && stage.run_status!=='ACTIVE')return {message:'发布版 Run 只能在执行终点后结束；请检查传统生命周期状态',tab:'advanced'};
  const isMember=(id:string)=>appState.projectMembers.some(m=>m.id===id);
  const exists=(key:string)=>!!key&&wfStages.value.some(s=>s.key===key);
  if(kind==='MANUAL'&&(!cfg.actor_member_ids?.length||!cfg.actor_member_ids.every(isMember)))return {message:'请选择当前项目中的人工执行人（可多人）',tab:'basic'};
  if(kind==='AGENT'){
    if(!stage.agent_id||!appState.projectBoundAgents.some(a=>a.id===stage.agent_id))return {message:'请选择已获准接入项目的 Agent',tab:'basic'};
    if(!cfg.agent_profile_key||!/^[a-z][a-z0-9_.-]{0,63}$/.test(cfg.agent_profile_key))return {message:'请配置合法的 Agent Profile Key',tab:'basic'};
    if(!exists(stage.reject_target_key||''))return {message:'请选择 Agent 产物审核驳回后的返工目标',tab:'flow'};
  }
  if(cfg.gate?.enabled && (!cfg.gate.key||!cfg.gate.approver_member_ids.length||!cfg.gate.approver_member_ids.every(isMember)||!exists(cfg.gate.approved_next_key)||!exists(cfg.gate.rejected_next_key)))
    return {message:'请补齐执行后审批人以及通过与驳回目标',tab:'flow'};
  if(stage.next_keys.some(key=>!exists(key)))return {message:'流转目标不存在',tab:'flow'};
  if(stage.approval_member_id==='')return {message:'请选择指定审批人',tab:'flow'};
  return null;
}
function checkPublication(notify=true){
  if(!wfStages.value.length){void showWorkflowError('请先添加节点');return false;}
  for(const stage of wfStages.value){
    const issue=publishIssue(stage);
    if(issue){void showWorkflowError('节点「'+stage.name+'」：'+issue.message,stage.key,stage.approval_member_id==='',issue.tab);return false;}
  }
  workflowError.value=null;if(notify)showToast('已检查发布所需的基本配置，仍以服务端校验为准','success');return true;
}
const wfTemplateId = ref<string | null>(null);
const wfTemplateName = ref<string | null>(null);
const wfStages = ref<WorkflowStage[]>([]);
const versions = ref<WorkflowVersion[]>([]);
const versionId = ref('');

async function loadVersions(scope=editorScope.value) {
  if(!scope||!sameEditor(scope))return;
  const read=++versionReadSeq;
  versionState.value='loading';
  try{
    const result=await api<{items:WorkflowVersion[]}>(`/api/v1/projects/${scope.project}/workflow-versions`);
    if(sameEditor(scope)&&read===versionReadSeq){versions.value=result.items;versionState.value='ready';}
  }catch{
    if(sameEditor(scope)&&read===versionReadSeq)versionState.value='error';
  }
}

function editVersion() {
  if(workflowBusy.value||!sameEditor())return;
  const version = versions.value.find(item => item.id === versionId.value);
  if (!version) return;
  if(hasWorkflowDraft.value&&!window.confirm('当前草稿尚未保存，确认载入已发布版本并替换草稿？')){versionId.value='';return;}
  const stages: WorkflowStage[] = JSON.parse(JSON.stringify(version.stages));
  wfStages.value = ensureCanvasPositions(stages.map(stage => ({
    ...stage, node_type: stage.node_config?.node_type,
    approval_member_id: stage.approval_member_id?.trim() || null,
  })));
  workflowError.value = null;
  selectStage(stages[0]?.key || '');
}

function toggleGate(stage: WorkflowStage, enabled: boolean) {
  if (!stage.node_config) return;
  stage.node_config.gate = enabled ? {
    enabled: true, key: stage.key, approver_member_ids: [],
    approved_next_key: stage.next_keys[0] || '', rejected_next_key: '',
  } : null;
}

async function publishVersion() {
  const scope=editorScope.value;
  if(!scope||designerReadonly.value||!checkPublication(false))return;
  workflowBusy.value=true;
  try {
    const stages = wfStages.value.map((stage, index) => ({
      key: stage.key, name: stage.name, order: index + 1,
      agent_id: stage.node_type === 'AGENT' ? stage.agent_id : undefined,
      reject_target_key: stage.node_type === 'AGENT' ? stage.reject_target_key : undefined,
      next_keys: stage.next_keys, node_config: normalizedStageNodeConfig(stage),
      approval_role: stage.approval_role, approval_member_id: stage.approval_member_id || null,
      sla_seconds: stage.sla_seconds, run_status:stage.run_status,
    }));
    const version = await api<WorkflowVersion>(`/api/v1/projects/${scope.project}/workflow-versions`, {
      method: 'POST', body: JSON.stringify({stages}),
    });
    if(!sameEditor(scope))return;
    versions.value=[version,...versions.value.filter(v=>v.id!==version.id)];versionId.value=version.id;
    showToast(`工作流 v${version.version_number} 已发布，创建任务时可选用`, 'success');
    await loadVersions(scope);
  } catch (error) {
    if(!sameEditor(scope))return;
    const message=error instanceof Error?error.message:'版本发布失败';
    const key=wfStages.value.find(st=>message.startsWith(st.key+':'))?.key;
    void showWorkflowError(message,key,false,key&&/target|gate|transition/.test(message)?'flow':'basic');
  } finally {
    if(sameEditor(scope))workflowBusy.value=false;
  }
}
const selectedStageKey = ref<string>('');
const presetPickId = ref<string>('');
const newStage = reactive<{
  key: string;
  name: string;
  node_type: WorkflowNodeType;
  approval_role: string;
  approval_member_id: string;
}>({
  key: '',
  name: '',
  node_type: 'AGENT',
  approval_role: 'none',
  approval_member_id: '',
});

const selectedStage = computed(() =>
  wfStages.value.find((s) => s.key === selectedStageKey.value) || wfStages.value[0] || null
);

function defaultNodeConfig(nodeType: WorkflowNodeType, stageKey = ''): WorkflowNodeConfig {
  const system = nodeType === 'SYSTEM';
  return {
    config_version: 1,
    node_type: system ? 'SYSTEM' : nodeType,
    inputs: [],
    outputs: [],
    agent_profile_key: null,
    script_registry_key: null,
    condition_rules: nodeType === 'CONDITION' ? [{ field: 'task.status', operator: 'eq', value: 'REVIEW' }] : [],
    condition_match: 'ALL',
    subworkflow_template_id: null,
    subworkflow_max_depth: 3,
    timeout_seconds: 3600,
    max_retries: system || nodeType === 'MANUAL' ? 0 : 0,
    retry_delay_seconds: 30,
  };
}

function normalizedStageNodeConfig(stage: WorkflowStage): WorkflowNodeConfig {
  const base = defaultNodeConfig(stage.node_type || stage.node_config?.node_type || 'MANUAL', stage.key);
  const cfg = stage.node_config ? { ...base, ...JSON.parse(JSON.stringify(stage.node_config)) } : base;
  cfg.node_type = stage.node_type || cfg.node_type;
  cfg.actor_member_ids = cfg.node_type === 'MANUAL' ? [...(cfg.actor_member_ids || [])] : [];
  if (cfg.node_type !== 'AGENT') cfg.agent_profile_key = null;
  if (cfg.node_type !== 'SCRIPT') cfg.script_registry_key = null;
  if (cfg.node_type !== 'CONDITION') cfg.condition_rules = [];
  if (cfg.node_type !== 'SUBWORKFLOW') cfg.subworkflow_template_id = null;
  if (cfg.gate) cfg.gate = { ...cfg.gate, approver_member_ids: [...cfg.gate.approver_member_ids] };
  if (cfg.node_type === 'MANUAL' || cfg.node_type === 'SYSTEM') cfg.max_retries = 0;
  return cfg;
}

function syncSelectedNodeType() {
  const stage = selectedStage.value;
  if (!stage) return;
  stage.node_config = normalizedStageNodeConfig(stage);
  stage.node_config.node_type = stage.node_type;
}

function ensureCanvasPositions(stages: WorkflowStage[]): WorkflowStage[] {
  return stages.map((s, idx) => {
    if (s.position && Number.isFinite(s.position.x) && Number.isFinite(s.position.y)) {
      return s;
    }
    const col = idx % 3;
    const row = Math.floor(idx / 3);
    return { ...s, position: { x: 48 + col * 252, y: 56 + row * 184 } };
  });
}

const workflowSnapshot = computed(() => JSON.stringify([wfEnabled.value, wfTemplateId.value, wfTemplateName.value, wfStages.value]));
const openedWorkflow = ref('');
const hasWorkflowDraft = computed(() => !!openedWorkflow.value && workflowSnapshot.value !== openedWorkflow.value);
const workflowError = ref<{ message: string; stageKey?: string; approval?: boolean } | null>(null);
const inspector = ref<HTMLElement | null>(null);
const approvalRoles = [
  { key: 'reviewer', label: 'Reviewer' }, { key: 'manager', label: 'Manager' }, { key: 'owner', label: 'Owner' },
] as const;
function roleCount(role: string) {
  return appState.projectMembers.filter(member => member.project_role === role).length;
}
function closeWorkflowDesigner() {
  if (workflowBusy.value || (hasWorkflowDraft.value && !window.confirm('工作流还有未保存的修改，确定放弃吗？'))) return;
  appState.modals.workflowDesigner = false;
}
async function showWorkflowError(message: string, stageKey?: string, approval = false, tab:'basic'|'flow'|'advanced'=approval?'flow':'basic') {
  const nodeKey = stageKey && wfStages.value.some(stage => stage.key === stageKey) ? stageKey : undefined;
  workflowError.value = { message, stageKey: nodeKey, approval };
  if (nodeKey) {
    selectedStageKey.value = nodeKey;
    inspectorTab.value=tab;legacyApprovalOpen.value=approval;
    await nextTick();
    inspector.value?.scrollIntoView?.({ block: 'nearest' });
  }
  // The editor displays validation errors in its own inspector or inline banner,
  // so a second floating notification cannot conceal the controls needed to fix them.
}

watch(
  () => appState.modals.workflowDesigner,
  (open) => {
    if(!open){clearDesigner();return;}
    if (open) {
      if(!appState.selectedProjectId||!appState.me||!isManager.value||!appState.workflow){
        appState.modals.workflowDesigner=false;showToast('项目工作流尚未核实，请刷新项目后再打开编排器','error');return;
      }
      editorScope.value={project:appState.selectedProjectId,actor:appState.me.id,session:appState.authSessionSeq,generation:++editorGeneration};
      void loadVersions();
      wfEnabled.value = Boolean(appState.workflow.enabled);
      wfViewMode.value = 'canvas';inspectorTab.value='basic';legacyApprovalOpen.value=false;
      wfTemplateId.value = appState.workflow?.template_id ?? null;
      wfTemplateName.value = appState.workflow?.template_name ?? null;
      const cloned = (JSON.parse(JSON.stringify(appState.workflow.stages)) as WorkflowStage[])
        .sort((a, b) => a.order - b.order)
        .map((s) => ({
          ...s,
          node_type: s.node_type || s.node_config?.node_type || 'MANUAL',
          node_config: normalizedStageNodeConfig({ ...s, node_type: s.node_type || s.node_config?.node_type || 'MANUAL' }),
          owner_function: s.owner_function || '',
          approval_member_id: s.approval_member_id?.trim() || null,
          reject_target_key: s.reject_target_key ?? null,
          description: s.description || '',
          next_keys: [...(s.next_keys || [])],
          required_evidence: [...(s.required_evidence || [])],
          ...(s.position ? { position: { ...s.position } } : {}),
        }));
      wfStages.value = ensureCanvasPositions(cloned);
      selectedStageKey.value = wfStages.value[0]?.key || '';
      presetPickId.value = '';
      workflowError.value = null;
      openedWorkflow.value = workflowSnapshot.value;
    }
  },{flush:'sync'}
);

function loadPresetIntoDraft() {
  const tpl = appState.workflowTemplates.find((t) => t.id === presetPickId.value);
  if (!tpl||designerReadonly.value) return;
  if(hasWorkflowDraft.value&&!window.confirm('当前草稿尚未保存，确认载入模板并替换草稿？'))return;
  wfTemplateId.value = tpl.id;
  wfTemplateName.value = tpl.name;
  const cloned = (JSON.parse(JSON.stringify(tpl.stages)) as WorkflowStage[]).map((s) => ({
    ...s,
    node_type: s.node_type || s.node_config?.node_type || 'MANUAL',
    node_config: normalizedStageNodeConfig({ ...s, node_type: s.node_type || s.node_config?.node_type || 'MANUAL' }),
    owner_function: s.owner_function || '',
    approval_member_id: s.approval_member_id?.trim() || null,
    reject_target_key: s.reject_target_key ?? null,
    description: s.description || '',
    next_keys: [...(s.next_keys || [])],
    required_evidence: [...(s.required_evidence || [])],
  }));
  wfStages.value = ensureCanvasPositions(cloned);
  workflowError.value = null;
  selectedStageKey.value = wfStages.value[0]?.key || '';
  showToast(`已载入模板「${tpl.name}」到草稿，可在画布中拖拽微调`, 'success');
}

function addStage() {
  const key = newStage.key.trim().toUpperCase().replace(/[^A-Z0-9_]/g, '_');
  if (!key || wfStages.value.some((s) => s.key === key)) {
    showToast('请输入唯一且有效的阶段 Key（例如 SECURITY_GATE）', 'error');
    return;
  }
  const approvalRole = newStage.node_type === 'SYSTEM' ? 'none' : newStage.approval_role;
  const maxX = wfStages.value.reduce((m, s) => Math.max(m, s.position?.x ?? 48), 48);
  const stage: WorkflowStage = {
    key,
    name: newStage.name.trim() || key,
    order: wfStages.value.length + 1,
    node_type: newStage.node_type,
    approval_role: approvalRole,
    approval_member_id: null,
    owner_function: '',
    sla_seconds: 86400,
    next_keys: [],
    reject_target_key: ['CONDITION', 'AGENT', 'SCRIPT', 'SUBWORKFLOW'].includes(newStage.node_type) ? 'IN_PROGRESS' : null,
    description: '',
    required_evidence: [],
    position: { x: maxX + 180, y: 180 },
  };
  stage.node_config = normalizedStageNodeConfig(stage);
  const doneIdx = wfStages.value.findIndex((s) => s.key === 'DONE');
  if (doneIdx >= 0) {
    wfStages.value.splice(doneIdx, 0, stage);
  } else {
    wfStages.value.push(stage);
  }
  selectStage(key);
  newStage.key = '';
  newStage.name = '';
}

function onDropNewNode(nodeType: WorkflowNodeType, pos: { x: number; y: number }) {
  const prefixMap: Record<WorkflowNodeType, string> = {
    MANUAL: 'MANUAL_STEP',
    AGENT: 'AGENT_STEP',
    SCRIPT: 'SCRIPT_STEP',
    CONDITION: 'CONDITION',
    SUBWORKFLOW: 'SUBFLOW',
    SYSTEM: 'SYSTEM_STEP',
  };
  const nameMap: Record<WorkflowNodeType, string> = {
    MANUAL: '新增人工阶段',
    AGENT: '新增 Agent 阶段',
    SCRIPT: '新增受控脚本',
    CONDITION: '新增条件分支',
    SUBWORKFLOW: '新增子流程',
    SYSTEM: '新增系统节点',
  };
  const prefix = prefixMap[nodeType];
  let idx = 1;
  while (wfStages.value.some((s) => s.key === `${prefix}_${idx}`)) idx += 1;
  const key = `${prefix}_${idx}`;
  const stage: WorkflowStage = {
    key,
    name: `${nameMap[nodeType]} ${idx}`,
    order: wfStages.value.length + 1,
    node_type: nodeType,
    approval_role: nodeType === 'MANUAL' ? 'none' : 'none',
    approval_member_id: null,
    owner_function: nodeType === 'SCRIPT' ? 'developer' : nodeType === 'AGENT' ? 'developer' : nodeType === 'CONDITION' ? 'architect' : '',
    sla_seconds: 86400,
    next_keys: [],
    reject_target_key: ['CONDITION', 'AGENT', 'SCRIPT', 'SUBWORKFLOW'].includes(nodeType) ? 'IN_PROGRESS' : null,
    description: '',
    required_evidence: nodeType === 'SCRIPT' ? ['git_commit'] : [],
    position: pos,
  };
  stage.node_config = normalizedStageNodeConfig(stage);
  const doneIdx = wfStages.value.findIndex((s) => s.key === 'DONE');
  if (doneIdx >= 0) {
    wfStages.value.splice(doneIdx, 0, stage);
  } else {
    wfStages.value.push(stage);
  }
  selectStage(key);
  showToast(`已在画布新增节点 ${key}，可拖线连接并修改属性`, 'success');
}

function onMoveCanvasNode(key: string, pos: { x: number; y: number }) {
  const st = wfStages.value.find((s) => s.key === key);
  if (st) st.position = pos;
}

function onConnectNext(fromKey: string, toKey: string) {
  const st = wfStages.value.find((s) => s.key === fromKey);
  if (!st || fromKey === toKey) return;
  if (!st.next_keys.includes(toKey)) {
    st.next_keys.push(toKey);
    showToast(`已连接推进路径：${fromKey} → ${toKey}`, 'success');
  }
}

function onConnectReject(fromKey: string, toKey: string) {
  const st = wfStages.value.find((s) => s.key === fromKey);
  if (!st || (fromKey === toKey && st.node_type!=='AGENT') || toKey === 'DONE') return;
  st.reject_target_key = toKey;
  showToast(`已设置退回环路：${fromKey} ↩ ${toKey}`, 'success');
}

function onDisconnectNext(fromKey: string, toKey: string) {
  const st = wfStages.value.find((s) => s.key === fromKey);
  if (!st) return;
  st.next_keys = st.next_keys.filter((k) => k !== toKey);
}

function onDisconnectReject(fromKey: string) {
  const st = wfStages.value.find((s) => s.key === fromKey);
  if (!st) return;
  st.reject_target_key = null;
}

function onAutoLayoutCanvas() {
  wfStages.value.forEach((st, idx) => {
    const col = idx % 3;
    const row = Math.floor(idx / 3);
    st.position = { x: 48 + col * 252, y: 56 + row * 184 };
  });
  showToast('已自动对齐画布节点位置', 'success');
}

function onSyncOrderFromCanvas() {
  wfStages.value.sort((a, b) => (a.position?.y ?? 0) - (b.position?.y ?? 0) || (a.position?.x ?? 0) - (b.position?.x ?? 0));
  wfStages.value.forEach((s, idx) => {
    s.order = idx + 1;
  });
  showToast('已按画布从上到下、同一行从左到右同步阶段与看板列序', 'success');
}

function moveStage(idx: number, delta: -1 | 1) {
  const target = idx + delta;
  if (target < 0 || target >= wfStages.value.length) return;
  const [item] = wfStages.value.splice(idx, 1);
  wfStages.value.splice(target, 0, item);
}

function removeStage(idx: number) {
  const key = wfStages.value[idx]?.key;
  wfStages.value.splice(idx, 1);
  if (key && workflowError.value?.stageKey === key) workflowError.value = null;
  for (const st of wfStages.value) {
    st.next_keys = st.next_keys.filter((k) => k !== key);
    if (st.reject_target_key === key) st.reject_target_key = null;
    const gate=st.node_config?.gate;
    if(gate?.approved_next_key===key)gate.approved_next_key='';
    if(gate?.rejected_next_key===key)gate.rejected_next_key='';
  }
  if (selectedStageKey.value === key) {
    selectedStageKey.value = wfStages.value[0]?.key || '';
  }
}

function removeSelectedStage() {
  if (!selectedStage.value) return;
  const idx = wfStages.value.findIndex((s) => s.key === selectedStage.value?.key);
  if (idx >= 0) removeStage(idx);
}

function toggleStageNextKey(stage: WorkflowStage, targetKey: string) {
  const idx = stage.next_keys.indexOf(targetKey);
  if (idx >= 0) stage.next_keys.splice(idx, 1);
  else stage.next_keys.push(targetKey);
}

function toggleStageEvidence(stage: WorkflowStage, evType: string) {
  if (!stage.required_evidence) stage.required_evidence = [];
  const idx = stage.required_evidence.indexOf(evType);
  if (idx >= 0) stage.required_evidence.splice(idx, 1);
  else stage.required_evidence.push(evType);
}

function stageSlaHours(stage: WorkflowStage): string {
  if (stage.sla_seconds == null || stage.sla_seconds <= 0) return '';
  return String(Math.round((stage.sla_seconds / 3600) * 10) / 10);
}

function setStageSlaHours(stage: WorkflowStage, val: string) {
  const n = Number(val);
  stage.sla_seconds = val.trim() === '' || !Number.isFinite(n) || n <= 0 ? null : Math.round(n * 3600);
}

function setStageApprovalMode(stage: WorkflowStage, mode: string) {
  // Null means no named approval; an empty string is an unfinished named selection in the editor only.
  stage.approval_member_id = mode === 'member' ? stage.approval_member_id ?? '' : null;
  stage.approval_role = mode === 'member' ? 'none' : mode;
}

async function saveWorkflow() {
  const scope=editorScope.value;
  if(!scope||designerReadonly.value)return;

  workflowError.value = null;
  for (const stage of wfStages.value) {
    if (stage.key !== 'DONE' && !isAdmin.value && approvalRoles.some(role => role.key === stage.approval_role) && !roleCount(stage.approval_role)) {
      void showWorkflowError(`节点「${stage.name}」所选审批角色暂无成员，请先调整成员角色或改用其他审批方式。`, stage.key, true);
      return;
    }
    if (stage.approval_member_id === '') {
      void showWorkflowError(`节点「${stage.name}」请选择指定审批人`, stage.key, true);
      return;
    }
    stage.node_config = normalizedStageNodeConfig(stage);
    stage.node_config.node_type = stage.key === 'DONE' ? 'SYSTEM' : stage.node_type;
    const g=stage.node_config.gate;
    if(g?.enabled && (!g.key||!g.approver_member_ids.length||!g.rejected_next_key)){
      void showWorkflowError('节点「'+stage.name+'」的执行后门禁配置不完整',stage.key,false,'flow');return;
    }
    if (stage.node_config.node_type === 'AGENT' && !stage.node_config.agent_profile_key) {
      void showWorkflowError(`节点「${stage.name}」需要配置 Agent Profile Key`,stage.key,false,'basic');
      return;
    }
    if (stage.node_config.node_type === 'SCRIPT' && !stage.node_config.script_registry_key) {
      void showWorkflowError(`节点「${stage.name}」需要配置 Script Registry Key`,stage.key,false,'advanced');
      return;
    }
    if (stage.node_config.node_type === 'CONDITION' && !stage.node_config.condition_rules.length) {
      void showWorkflowError(`节点「${stage.name}」至少需要一条条件规则`,stage.key,false,'advanced');
      return;
    }
    if (stage.node_config.node_type === 'SUBWORKFLOW' && !stage.node_config.subworkflow_template_id) {
      void showWorkflowError(`节点「${stage.name}」需要配置子流程模板 ID`,stage.key,false,'advanced');
      return;
    }
  }

  workflowBusy.value=true;
  try {
    const receipt=await api<{project_id:string;config:WorkflowConfig}>(`/api/v1/projects/${scope.project}/workflow`, {
      method: 'PUT',
      body: JSON.stringify({
        enabled: wfEnabled.value,
        template_id: wfTemplateId.value,
        template_name: wfTemplateName.value,
        stages: wfStages.value.map((s, i) => ({
          ...s,
          order: i + 1,
          owner_function: s.owner_function || undefined,
          approval_member_id: s.approval_role === 'none' ? s.approval_member_id || null : null,
          reject_target_key: s.reject_target_key || null,
          node_config: { ...normalizedStageNodeConfig(s), node_type: s.key === 'DONE' ? 'SYSTEM' : s.node_type },
          ...(s.position ? { position: s.position } : {}),
        })),
      }),
    });
    if(!sameEditor(scope))return;
    // The successful PUT returns the actual persisted, normalized config. Commit that
    // same-project receipt synchronously before closing so immediate reopen cannot
    // inherit the pre-save cache while the supplemental refresh is in flight.
    const actual=receipt?.project_id===scope.project && typeof receipt.config?.enabled==='boolean' &&
      Array.isArray(receipt.config.stages) && receipt.config.stages.length &&
      receipt.config.stages.every(stage=>stage && typeof stage.key==='string' && typeof stage.name==='string'
        && Array.isArray(stage.next_keys) && stage.node_config) ? receipt.config : null;
    appState.workflow=actual;
    showToast(actual?'项目工作流节点与流转规则已更新':'工作流已保存，但回执配置尚未核实，请刷新后打开编排器', 'success');
    appState.modals.workflowDesigner=false;
    try{await refreshCurrentProject();}catch{
      if(appState.selectedProjectId===scope.project&&appState.authSessionSeq===scope.session)
        showToast(actual?'工作流已保存并采用正式回执，部分项目数据刷新失败。':'工作流已保存，配置尚未核实，请重新读取项目配置。','error');
    }
  } catch (err) {
    if(!sameEditor(scope))return;
    const detail = err instanceof ApiError && err.detail && typeof err.detail === 'object'
      ? err.detail as { message?: string; stage_key?: string; stage?: string }
      : {};
    const stage = wfStages.value.find(item => item.key === (detail.stage_key ?? detail.stage));
    const reason = detail.message ?? (err instanceof Error ? err.message : '');
    const approval = /approval role|approver/.test(reason);
    const guidance = /approval role/.test(reason) ? '所选审批角色暂无可用成员，请刷新成员列表或改用其他审批方式。'
      : /approver/.test(reason) ? '指定审批人已不在项目中，请重新选择。'
      : /transition target/.test(reason) ? '流转目标不存在，请检查节点的流转规则。'
      : /node configuration/.test(reason) ? '节点配置不完整或无效，请检查属性。'
      : /lifecycle status/.test(reason) ? '节点生命周期状态无效，请重新选择。'
      : '保存工作流失败，请检查配置后重试。';
    void showWorkflowError(stage ? `节点「${stage.name}」：${guidance}` : guidance, stage?.key, approval,/transition target/.test(reason)?'flow':approval?'flow':/lifecycle status/.test(reason)?'advanced':'basic');
  } finally {
    if(sameEditor(scope))workflowBusy.value=false;
  }
}

// 2b. Workflow Template Detail Preview Modal
const applyRecommendedPolicy = ref(true);
const activeTemplate = computed(() =>
  appState.workflowTemplates.find((t) => t.id === appState.modals.workflowTemplateId) || null
);

watch(
  () => appState.modals.workflowTemplateId,
  (id) => {
    if (id) applyRecommendedPolicy.value = true;
  }
);

async function applySelectedTemplate() {
  const tpl = activeTemplate.value;
  if (!tpl || !appState.selectedProjectId || isProjectClosed.value) return;
  busy.value = true;
  try {
    await api(`/api/v1/projects/${appState.selectedProjectId}/workflow/apply-template`, {
      method: 'POST',
      body: JSON.stringify({
        template_id: tpl.id,
        apply_recommended_quality_policy: applyRecommendedPolicy.value,
      }),
    });
    appState.modals.workflowTemplateId = null;
    await refreshCurrentProject();
    showToast(
      applyRecommendedPolicy.value ? '工作流模板与推荐质量策略已应用' : '工作流模板已应用到当前项目',
      'success'
    );
  } catch (err) {
    showToast(err instanceof Error ? err.message : '应用模板失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 3. Create Decision Modal
const decForm = reactive({ title: '', decision: '', accountable_member_id: '' });
watch(
  () => appState.modals.createDecision,
  (open) => {
    if (open) {
      decForm.title = '';
      decForm.decision = '';
      decForm.accountable_member_id = appState.me?.id || '';
    }
  }
);
async function submitDecision() {
  if (!appState.selectedProjectId || isProjectClosed.value || !decForm.title.trim() || !decForm.decision.trim()) return;
  busy.value = true;
  try {
    await api(`/api/v1/projects/${appState.selectedProjectId}/decisions`, {
      method: 'POST',
      body: JSON.stringify(decForm),
    });
    appState.modals.createDecision = false;
    await refreshCurrentProject();
    showToast('项目决策已记录归档', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '记录决策失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 4. Risk Detail & Remediation Modal
const riskForm = reactive({
  title: '',
  description: '',
  status: 'OPEN',
  severity: 'MEDIUM',
  owner_member_id: '',
  due_at: '',
  resolution_note: '',
  created_at: '',
});
watch(
  () => appState.modals.riskDetailId,
  async (rid) => {
    if (!rid || !appState.selectedProjectId) return;
    try {
      const res = await api<{ risk: Record<string, unknown> }>(
        `/api/v1/projects/${appState.selectedProjectId}/risks/${rid}`
      );
      const r = res.risk;
      riskForm.title = String(r.title || '');
      riskForm.description = String(r.description || '');
      riskForm.status = String(r.status || 'OPEN');
      riskForm.severity = String(r.severity || 'MEDIUM');
      riskForm.owner_member_id = String(r.owner_member_id || '');
      riskForm.due_at = r.due_at ? String(r.due_at).slice(0, 16) : '';
      riskForm.resolution_note = String(r.resolution_note || '');
      riskForm.created_at = String(r.created_at || '');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '加载风险详情失败', 'error');
    }
  }
);
async function saveRiskRemediation() {
  const rid = appState.modals.riskDetailId;
  if (!rid || !appState.selectedProjectId || isProjectClosed.value) return;
  busy.value = true;
  try {
    await api(`/api/v1/projects/${appState.selectedProjectId}/risks/${rid}`, {
      method: 'PATCH',
      body: JSON.stringify({
        status: riskForm.status,
        severity: riskForm.severity,
        owner_member_id: riskForm.owner_member_id || null,
        due_at: riskForm.due_at ? new Date(riskForm.due_at).toISOString() : null,
        resolution_note: riskForm.resolution_note,
      }),
    });
    appState.modals.riskDetailId = null;
    await refreshCurrentProject();
    showToast('质量风险处置状态已更新', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '更新风险失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 5. Project Members Modal (daep_4)
const candidates = ref<MemberCandidate[]>([]);
const addForm = reactive({ member_id: '', role: 'member', work_function: 'developer', reason: '' });
const roleReqForm = reactive({ member_id: '', new_role: 'reviewer', reason: '' });
const directRole = ref<{ id: string; name: string; previousRole: 'member' | 'reviewer'; newRole: 'member' | 'reviewer' | 'manager'; reason: string } | null>(null);
const directError = ref('');
const legacyTargetRole = computed(() => appState.projectMembers.find((member) => member.id === roleReqForm.member_id)?.project_role);
const legacyRoleRequired = computed(() => legacyTargetRole.value === 'manager' || roleReqForm.new_role === 'manager');

function openDirectRole(member: { id: string; name: string; project_role: string }) {
  if (!isManager.value || isProjectClosed.value || member.id === appState.me?.id ||
      (member.project_role !== 'member' && member.project_role !== 'reviewer')) return;
  directError.value = '';
  directRole.value = { id: member.id, name: member.name, previousRole: member.project_role,
    newRole: member.project_role === 'member' ? 'reviewer' : 'member', reason: '' };
}

watch(() => [appState.selectedProjectId, appState.modals.projectMembers], () => {
  directRole.value = null;
  directError.value = '';
});

async function submitDirectRole() {
  const pid = appState.selectedProjectId;
  const target = directRole.value;
  if (!pid || !target || !isManager.value || isProjectClosed.value || busy.value || !target.reason.trim()) return;
  const newRole = target.newRole;
  directError.value = '';
  busy.value = true;
  try {
    await api(`/api/v1/projects/${pid}/members/${target.id}/role`, {
      method: 'PATCH',
      body: JSON.stringify({ expected_role: target.previousRole, new_role: newRole, reason: target.reason.trim() }),
    });
    if (pid !== appState.selectedProjectId) return;
    directRole.value = null;
    await Promise.all([loadCandidates(), refreshCurrentProject()]);
    showToast('成员角色已生效', 'success');
  } catch (err) {
    if (pid === appState.selectedProjectId) directError.value = err instanceof Error ? err.message : '修改角色失败';
  } finally {
    busy.value = false;
  }
}

async function loadCandidates() {
  if (!appState.selectedProjectId) return;
  try {
    candidates.value = await api<MemberCandidate[]>(`/api/v1/projects/${appState.selectedProjectId}/member-candidates`);
  } catch {
    candidates.value = [];
  }
}
watch(
  () => appState.modals.projectMembers,
  (open) => {
    if (open) {
      addForm.member_id = '';
      addForm.role = 'member';
      addForm.reason = '';
      roleReqForm.member_id = '';
      roleReqForm.reason = '';
      loadCandidates();
    }
  }
);
async function addMemberToProject() {
  if (!appState.selectedProjectId || isProjectClosed.value || !addForm.member_id ||
      (addForm.role === 'manager' && !addForm.reason.trim())) return;
  busy.value = true;
  try {
    await api(`/api/v1/projects/${appState.selectedProjectId}/members`, {
      method: 'POST',
      body: JSON.stringify({ member_id: addForm.member_id, role: addForm.role, work_function: addForm.work_function,
        ...(addForm.role === 'manager' ? { reason: addForm.reason.trim() } : {}) }),
    });
    addForm.member_id = '';
    addForm.role = 'member';
    addForm.reason = '';
    await Promise.all([loadCandidates(), refreshCurrentProject()]);
    showToast('成员已加入项目', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '添加成员失败', 'error');
  } finally {
    busy.value = false;
  }
}
async function updateWorkFunction(mid: string, workFunction: string) {
  if (!appState.selectedProjectId || isProjectClosed.value) return;
  try {
    await api(`/api/v1/projects/${appState.selectedProjectId}/members/${mid}/function`, {
      method: 'PATCH',
      body: JSON.stringify({ work_function: workFunction }),
    });
    await refreshCurrentProject();
    showToast('成员职能已更新', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '更新职能失败', 'error');
  }
}
async function requestRoleChange() {
  if (!appState.selectedProjectId || isProjectClosed.value || !roleReqForm.member_id || !legacyRoleRequired.value) return;
  busy.value = true;
  try {
    await api(`/api/v1/projects/${appState.selectedProjectId}/role-change-requests`, {
      method: 'POST',
      body: JSON.stringify(roleReqForm),
    });
    roleReqForm.member_id = '';
    roleReqForm.reason = '';
    await refreshCurrentProject();
    showToast('角色变更审批申请已提交', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '提交申请失败', 'error');
  } finally {
    busy.value = false;
  }
}
async function removeProjectMember(mid: string) {
  if (!appState.selectedProjectId || isProjectClosed.value) return;
  busy.value = true;
  try {
    await api(`/api/v1/projects/${appState.selectedProjectId}/members/${mid}`, { method: 'DELETE' });
    await Promise.all([loadCandidates(), refreshCurrentProject()]);
    showToast('成员已移出项目', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '移除成员失败', 'error');
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <!-- 1. Quality Policy Modal -->
  <ModalShell
    :open="appState.modals.qualityPolicy"
    title="项目交付质量策略 (Quality Policy)"
    subtitle="配置交付物提交时的自动化质量校验阈值与强制证据规则"
    max-width-class="max-w-lg"
    @close="appState.modals.qualityPolicy = false"
  >
    <form class="space-y-4" @submit.prevent="saveQualityPolicy">
      <label class="flex items-center justify-between gap-3 p-3 rounded border border-light-outline-variant cursor-pointer">
        <div>
          <p class="text-[13px] font-medium">强制要求关联 Commit SHA</p>
          <p class="text-[12px] text-light-on-surface-variant">交付物必须携带有效的 Git Commit 摘要</p>
        </div>
        <input v-model="qpForm.require_commit_sha" type="checkbox" class="h-4 w-4 accent-light-primary" />
      </label>

      <label class="flex items-center justify-between gap-3 p-3 rounded border border-light-outline-variant cursor-pointer">
        <div>
          <p class="text-[13px] font-medium">要求提交测试报告元数据</p>
          <p class="text-[12px] text-light-on-surface-variant">需在提交交付物时汇报测试执行结果</p>
        </div>
        <input v-model="qpForm.require_test_report" type="checkbox" class="h-4 w-4 accent-light-primary" />
      </label>

      <div class="grid grid-cols-2 gap-3">
        <div>
          <label class="block text-[12px] font-medium mb-1">最低测试覆盖率 (%)</label>
          <input v-model="qpForm.min_coverage_percent" type="number" min="0" max="100" placeholder="留空不限制" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px] font-mono" />
        </div>
        <div>
          <label class="block text-[12px] font-medium mb-1">允许最大失败测试数</label>
          <input v-model="qpForm.max_failed_tests" type="number" min="0" placeholder="例如：0" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px] font-mono" />
        </div>
      </div>

      <div>
        <label class="block text-[12px] font-medium mb-1">必需交付物类型（逗号分隔）</label>
        <input
          v-model="qpForm.required_artifact_types_text"
          type="text"
          placeholder="例如：git_commit, test_report"
          class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px] font-mono"
        />
      </div>

      <div
        v-if="isProjectClosed"
        class="p-3 rounded border border-warning/30 bg-warning-container text-on-warning-container text-[12px]"
      >
        当前项目已收口（CLOSED），质量策略处于只读模式。
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.qualityPolicy = false">
          {{ isProjectClosed ? '关闭' : '取消' }}
        </button>
        <button v-if="!isProjectClosed" type="submit" :disabled="busy" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          {{ busy ? '保存中…' : '保存质量策略' }}
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 2. Workflow Designer Modal (LoopForge-Style Interactive Canvas & Node Editor) -->
  <ModalShell
    :open="appState.modals.workflowDesigner"
    title="项目工作流可视化编排器"
    subtitle="配置执行人和审批路径，发布版本后可在创建任务时选用"
    max-width-class="max-w-none" :wide="true"
    @close="closeWorkflowDesigner"
  >
    <div class="wf-designer">
      <div class="flex flex-wrap items-center justify-between gap-3 p-3 rounded border border-light-outline-variant bg-light-surface-container-low/50">
        <div class="flex flex-wrap items-center gap-4">
          <div class="inline-flex items-center gap-1 p-1 rounded bg-light-surface-container-lowest border border-light-outline-variant">
            <button
              type="button"
              class="px-2.5 py-1 rounded-sm text-[12px] font-medium transition-colors"
              :class="wfViewMode === 'canvas' ? 'bg-light-primary text-light-on-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
              @click="wfViewMode = 'canvas'"
            >
              画布拖拽视图
            </button>
            <button
              type="button"
              class="px-2.5 py-1 rounded-sm text-[12px] font-medium transition-colors"
              :class="wfViewMode === 'list' ? 'bg-light-primary text-light-on-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
              @click="wfViewMode = 'list'"
            >
              列表排序视图
            </button>
          </div>

          <label class="inline-flex items-center gap-2 text-[13px] font-medium cursor-pointer">
            <input :disabled="designerReadonly" v-model="wfEnabled" type="checkbox" class="accent-light-primary" />
            <span>启用项目自定义工作流约束</span>
          </label>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <select
            v-model="presetPickId" :disabled="designerReadonly"
            class="h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
          >
            <option value="">从流程模板库导入草稿…</option>
            <option v-for="tpl in appState.workflowTemplates" :key="tpl.id" :value="tpl.id">
              {{ tpl.name }}
            </option>
          </select>
          <button
            type="button"
            :disabled="designerReadonly || !presetPickId"
            class="h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low disabled:opacity-50"
            @click="loadPresetIntoDraft"
          >
            载入草稿
          </button>
        </div>
      </div>

      <p v-if="workflowError && (!workflowError.stageKey || !wfStages.some(stage => stage.key === workflowError?.stageKey))"
        role="alert" class="wf-error shrink-0 rounded border border-light-error/30 bg-light-error-container/30">
        {{ workflowError.message }}
      </p>
      <div class="wf-workspace">
        <!-- Left: Visual Drag Canvas OR Ordered Sequence List -->
        <div class="wf-main min-w-0">
          <WorkflowCanvasEditor
            v-if="wfViewMode === 'canvas'"
            :stages="wfStages"
            :selected-key="selectedStage?.key || ''"
            :readonly="designerReadonly" :member-names="memberNames" :agent-names="agentNames" @select-gate="inspectGate"
            @select="selectStage"
            @move-node="onMoveCanvasNode"
            @connect-next="onConnectNext"
            @connect-reject="onConnectReject"
            @disconnect-next="onDisconnectNext"
            @disconnect-reject="onDisconnectReject"
            @drop-new-node="onDropNewNode"
            @auto-layout="onAutoLayoutCanvas"
            @sync-order="onSyncOrderFromCanvas"
          />

          <template v-else>
            <div class="text-[12px] font-semibold text-light-on-surface">
              节点序列 ({{ wfStages.length }})
            </div>
            <div class="space-y-1.5 max-h-[340px] overflow-y-auto pr-1">
              <div
                v-for="(st, idx) in wfStages"
                :key="st.key"
                class="p-2.5 rounded border cursor-pointer transition-colors flex items-center justify-between gap-2"
                :class="
                  selectedStage?.key === st.key
                    ? 'border-light-primary bg-light-on-primary-container/35'
                    : 'border-light-outline-variant bg-light-surface-container-lowest hover:bg-light-surface-container-low/50'
                "
                @click="selectStage(st.key)"
              >
                <div class="min-w-0">
                  <div class="flex items-center gap-1.5">
                    <span class="material-symbols-outlined text-[15px] text-light-primary" aria-hidden="true">
                      {{ workflowNodeTypeMeta(st.node_type).icon }}
                    </span>
                    <span class="text-[13px] font-semibold text-light-on-surface truncate">{{ st.name }}</span>
                  </div>
                  <div class="text-[11px] font-mono text-light-on-surface-variant truncate mt-0.5">
                    {{ st.key }} · {{ workflowNodeTypeMeta(st.node_type).shortLabel }}
                    <span v-if="st.reject_target_key" class="text-light-error"> · ↩ {{ st.reject_target_key }}</span>
                  </div>
                </div>

                <div class="flex items-center gap-1 shrink-0" @click.stop>
                  <button
                    type="button"
                    :disabled="designerReadonly || idx === 0"
                    title="上移"
                    class="h-7 w-7 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] disabled:opacity-40"
                    @click="moveStage(idx, -1)"
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    :disabled="designerReadonly || idx === wfStages.length - 1"
                    title="下移"
                    class="h-7 w-7 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] disabled:opacity-40"
                    @click="moveStage(idx, 1)"
                  >
                    ↓
                  </button>
                  <button
                    v-if="!isProjectClosed"
                    type="button"
                    title="删除"
                    class="h-7 px-2 rounded text-[11px] text-light-error hover:bg-light-error-container"
                    @click="removeStage(idx)"
                  >
                    删
                  </button>
                  <span v-else class="text-[10px] font-mono text-light-outline px-1">锁定</span>
                </div>
              </div>
            </div>

            <div v-if="!designerReadonly" class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low/40 space-y-2">
              <div class="text-[12px] font-medium text-light-on-surface">新增流程节点</div>
              <div class="grid grid-cols-2 gap-2">
                <input
                  v-model="newStage.key"
                  type="text"
                  placeholder="Key (如 QA_VERIFY)"
                  class="h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-mono uppercase"
                />
                <input
                  v-model="newStage.name"
                  type="text"
                  placeholder="显示名称 (如 质量验证)"
                  class="h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
                />
              </div>
              <div class="flex items-center gap-2">
                <select
                  v-model="newStage.node_type"
                  class="flex-1 h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
                >
                  <option value="MANUAL">人工执行节点</option>
                  <option value="AGENT">Agent 执行节点</option>
                  <option value="SCRIPT">受控脚本（不可发布）</option>
                  <option value="CONDITION">条件分支（不可发布）</option>
                  <option value="SUBWORKFLOW">子流程（不可发布）</option>
                  <option value="SYSTEM">系统节点</option>
                </select>
                <button
                  type="button"
                  class="h-8 px-3 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low"
                  @click="addStage"
                >
                  + 添加节点
                </button>
              </div>
            </div>
          </template>
        </div>

        <!-- Right: progressive inspector -->
        <aside ref="inspector" class="wf-inspector" aria-label="节点属性">
          <template v-if="selectedStage">
            <div class="flex items-center justify-between gap-2 pb-2 border-b border-light-outline-variant">
              <div>
                <h3 class="text-[15px] font-semibold text-light-primary">正在编辑：{{ selectedStage.key }} · {{ selectedStage.name }}</h3>
                <p v-if="hasWorkflowDraft" class="text-[12px] text-light-on-surface-variant">有未保存修改</p>
              </div>
              <div class="flex items-center gap-2">
                <StatusTag
                  :label="workflowNodeTypeMeta(selectedStage.node_type).shortLabel"
                  :tone="workflowNodeTypeMeta(selectedStage.node_type).tone"
                  :icon="workflowNodeTypeMeta(selectedStage.node_type).icon"
                />

              </div>
            </div>


            <nav class="wf-tabs" aria-label="属性页签">
              <button v-for="[key,label] in ([['basic','基础'],['flow','流转与验收'],['advanced','高级']] as const)" :key="key" type="button"
                :aria-current="inspectorTab===key?'page':undefined" @click="inspectorTab=key">{{label}}</button>
            </nav>
            <p v-if="workflowError?.stageKey === selectedStage.key" role="alert" class="wf-error">{{ workflowError.message }}</p>
            <div class="wf-fields">
              <fieldset :disabled="designerReadonly" class="space-y-4">
                <template v-if="inspectorTab==='basic'">
                  <section class="wf-section"><h4>谁来做</h4><label v-if="selectedStage.node_type === 'MANUAL'" class="block text-xs">
                人工执行人（可多人）
                <select aria-label="人工执行人" multiple v-model="selectedStage.node_config!.actor_member_ids" class="w-full mt-1 border rounded p-2">
                  <option v-for="unknown in (selectedStage.node_config?.actor_member_ids||[]).filter(id=>!memberNames[id])" :key="unknown" :value="unknown">不可用成员（{{unknown}}）</option><option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{m.name}}</option>
                </select>
              </label>
              <div v-if="selectedStage.node_type === 'AGENT'">
                <label class="block text-xs mb-2">项目 Agent
                  <select aria-label="项目 Agent" v-model="selectedStage.agent_id" class="w-full border rounded p-2">
                    <option :value="undefined">请选择已接入项目的 Agent</option><option v-if="selectedStage.agent_id && !agentNames[selectedStage.agent_id]" :value="selectedStage.agent_id">当前引用不可用（{{selectedStage.agent_id}}）</option><option v-for="agent in appState.projectBoundAgents" :key="agent.id" :value="agent.id">
                      {{agent.name}} · {{appState.projectMembers.find(m=>m.id===agent.owner_member_id)?.name || agent.owner_member_id}}
                    </option>
                  </select>
                </label>

                <label class="block text-[12px] font-medium mb-1">Agent Profile Key *</label>
                <input
                  aria-label="Agent Profile Key" v-model="selectedStage.node_config!.agent_profile_key"
                  type="text"
                  placeholder="例如：delivery-agent"
                  class="w-full h-8 px-2.5 rounded border border-light-outline-variant text-[12px] font-mono"
                />
                <p class="text-[10px] text-light-on-surface-variant mt-1">仅填写服务端 Profile 引用，不证明已注册或已获任务 Grant，不保存 Token 或凭据。</p>
              </div>


                    <p v-if="selectedStage.node_type==='SYSTEM'">系统节点需实际执行，不自动签收任务。</p>
                    <p v-if="!['MANUAL','AGENT','SYSTEM'].includes(selectedStage.node_type||'')">此节点可保留在传统草稿，当前发布版不支持。</p>
                  </section>
                  <div class="wf-summary">
                    <button type="button" @click="openFlowSection('completion')"><span><small>怎样算完成</small><strong>{{completionLabel(selectedStage)}}</strong><small>{{selectedStage.node_config?.gate?.enabled?'执行完后还需门禁审批':'未配置执行后额外门禁'}}</small></span><span>配置 →</span></button>
                    <button type="button" @click="openFlowSection('outlets')"><span><small>完成后去哪</small><strong>{{outletLabel(selectedStage)}}</strong></span><span>调整 →</span></button>
                  </div>
                  <div>
              <label class="block text-[12px] font-medium mb-1">节点执行说明（仅当前草稿，不持久）</label>
              <textarea
                v-model="selectedStage.description"
                rows="2"
                placeholder="草稿备注，不作为实际准出条件…"
                class="w-full px-2.5 py-1.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
              />
            </div>

                  <details class="wf-fold" :open="workflowError?.stageKey===selectedStage.key && workflowError?.message.includes('节点名称') || undefined"><summary>节点名称与类型</summary><div class="grid grid-cols-1  gap-3">
              <div>
                <label class="block text-[12px] font-medium mb-1">节点名称</label>
                <input
                  aria-label="节点名称" v-model="selectedStage.name"
                  type="text"
                  class="w-full h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
                />
              </div>
              <div>
                <label class="block text-[12px] font-medium mb-1">节点类型</label>
                <select
                  aria-label="节点类型" v-model="selectedStage.node_type"
                  :disabled="isProjectClosed"
                  class="w-full h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
                  @change="syncSelectedNodeType"
                >
                  <option value="MANUAL">人工执行节点</option>
                  <option value="AGENT">Agent 执行节点</option>
                  <option value="SCRIPT">受控脚本（不可发布）</option>
                  <option value="CONDITION">条件分支（不可发布）</option>
                  <option value="SUBWORKFLOW">子流程（不可发布）</option>
                  <option value="SYSTEM">系统节点</option>
                </select>
              </div>
            </div>

            </details>
                </template>
                <template v-else-if="inspectorTab==='flow'">
                  <section class="wf-section" data-flow-section="outlets" tabindex="-1" aria-label="普通流转"><h4>普通流转</h4><p class="wf-hint">普通出口与执行后审批门禁分开保存。发布版启用门禁后，以门禁通过/驳回目标为准；传统流程可能自动补齐空出口。</p><div>
              <label class="block text-[12px] font-medium mb-1">普通推进目标（next_keys）</label>
              <div class="space-y-1" aria-label="已连接的普通出口">
                <p v-if="!selectedStage.next_keys.length" class="wf-hint">暂无普通出口。</p>
                <div v-for="key in selectedStage.next_keys" :key="key" class="wf-flow-row">
                  <span>{{stageName(key)}} ({{key}})</span>
                  <button type="button" :aria-label="'移除普通出口 '+key" @click="toggleStageNextKey(selectedStage,key)">移除</button>
                </div>
              </div>
              <select aria-label="添加普通出口" class="w-full border rounded p-2 mt-2" @change="appendOrdinary(selectedStage,$event)">
                <option value="">＋ 添加普通出口</option>
                <option v-for="cand in wfStages.filter(x=>x.key!==selectedStage?.key&&!selectedStage?.next_keys.includes(x.key))" :key="cand.key" :value="cand.key">{{cand.name}} ({{cand.key}})</option>
              </select>
            </div>

            <div>
              <label class="block text-[12px] font-medium mb-1">{{selectedStage.node_type==='AGENT'?'Agent 产物审核驳回后返工':'传统流程退回目标（不参与发布）'}}</label>
              <select
                v-model="selectedStage.reject_target_key"
                class="w-full h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
              >
                <option :value="null">无退回节点（单向推进）</option>
                <option
                  v-for="cand in wfStages.filter((x) => selectedStage?.node_type === 'AGENT' || (x.key !== selectedStage?.key && x.key !== 'DONE'))"
                  :key="cand.key"
                  :value="cand.key"
                >
                  退回至 {{ cand.name }} ({{ cand.key }})
                </option>
              </select>
            </div>

            </section>
                  <section class="wf-section" data-flow-section="completion" tabindex="-1" aria-label="实际完成依据"><h4>实际完成依据</h4><p>{{completionLabel(selectedStage)}}。流程结束不等于任务正式交付或独立 QA 验收。</p>
                    <p v-if="selectedStage.node_config?.outputs?.length" class="wf-hint">已声明 outputs：{{selectedStage.node_config.outputs.map(o=>o.name+' / '+o.artifact_type+(o.required?'（必需）':'')).join('、')}}（保留原声明，不表示证据已通过）。</p></section>
                  <section class="wf-section" data-flow-section="gate" tabindex="-1" aria-label="执行后审批"><h4>执行后审批</h4><label class="flex items-center gap-2 text-xs">
                <input type="checkbox" :checked="selectedStage.node_config?.gate?.enabled"
                  @change="toggleGate(selectedStage, ($event.target as HTMLInputElement).checked)" />
                发布版 · 执行后审批门禁
              </label>
              <div v-if="selectedStage.node_config?.gate?.enabled" class="space-y-2 text-xs">
                <label>门禁审批人（可多人）
                  <select aria-label="门禁审批人" multiple v-model="selectedStage.node_config.gate.approver_member_ids" class="w-full border rounded p-2">
                    <option v-for="unknown in selectedStage.node_config.gate.approver_member_ids.filter(id=>!memberNames[id])" :key="unknown" :value="unknown">不可用成员（{{unknown}}）</option><option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{m.name}}</option>
                  </select>
                </label>
                <label>通过后进入
                  <select aria-label="门禁通过后进入" v-model="selectedStage.node_config.gate.approved_next_key" class="w-full border rounded p-2">
                    <option value="">请选择目标</option><option v-for="s in wfStages" :key="s.key" :value="s.key">{{s.name}}</option>
                  </select>
                </label>
                <label>驳回后返工
                  <select aria-label="门禁驳回后返工" v-model="selectedStage.node_config.gate.rejected_next_key" class="w-full border rounded p-2">
                    <option value="">请选择目标</option><option v-for="s in wfStages" :key="s.key" :value="s.key">{{s.name}}</option>
                  </select>
                </label>
              </div>

              <p class="wf-hint">审批人必须为当前项目成员；与 Agent 的产物审核独立。</p></section>
                  <details class="wf-fold" :open="legacyApprovalOpen || undefined" @toggle="legacyApprovalOpen=($event.target as HTMLDetailsElement).open"><summary>兼容旧流程 · 传统阶段审批</summary><p class="wf-hint">旧流程阶段审批使用原配置，不替代发布版执行后门禁。</p><div class="grid grid-cols-1  gap-3">
              <div>
                <label class="block text-[12px] font-medium mb-1">审批方式</label>
                <select
                  aria-label="审批方式"
                  :aria-invalid="workflowError?.stageKey === selectedStage.key && workflowError?.approval === true"
                  :class="{ 'outline outline-2 outline-light-error': workflowError?.stageKey === selectedStage.key && workflowError?.approval }"
                  :value="selectedStage.approval_role === 'none' && selectedStage.approval_member_id != null ? 'member' : selectedStage.approval_role"
                  class="w-full h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
                  @change="setStageApprovalMode(selectedStage, ($event.target as HTMLSelectElement).value)"
                >
                  <option value="none">无需人工审批</option>
                  <option value="member">指定项目成员</option>
                  <option v-for="role in approvalRoles" :key="role.key" :value="role.key" :disabled="!isAdmin && !roleCount(role.key)">
                    {{ role.label }} 角色（{{ roleCount(role.key) }} 人）
                  </option>
                </select>
                <p v-if="approvalRoles.some(role => !roleCount(role.key))" class="mt-1 text-[11px] text-light-on-surface-variant">
                  项目暂无部分角色成员，请先调整成员角色或改用其他审批方式。
                </p>
              </div>
              <div>
                <label class="block text-[12px] font-medium mb-1">指定审批人</label>
                <select
                  aria-label="指定审批人"
                  :value="selectedStage.approval_member_id || ''"
                  :disabled="selectedStage.approval_role !== 'none' || selectedStage.approval_member_id == null"
                  class="w-full h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
                  @change="selectedStage.approval_member_id = ($event.target as HTMLSelectElement).value"
                >
                  <option value="">请选择项目成员</option>
                  <option v-if="selectedStage.approval_member_id && !memberNames[selectedStage.approval_member_id]" :value="selectedStage.approval_member_id">不可用成员（{{selectedStage.approval_member_id}}）</option><option v-for="member in appState.projectMembers" :key="member.id" :value="member.id">
                    {{ member.name }}（{{ member.username }}）
                  </option>
                </select>
              </div>
              </div></details>
                </template>
                <template v-else>
                  <section class="wf-section"><h4>运行设置</h4><div v-if="selectedStage.node_type === 'SCRIPT'">
                <label class="block text-[12px] font-medium mb-1">Script Registry Key *</label>
                <input
                  v-model="selectedStage.node_config!.script_registry_key"
                  type="text"
                  placeholder="例如：run-tests"
                  class="w-full h-8 px-2.5 rounded border border-light-outline-variant text-[12px] font-mono"
                />
                <p class="text-[10px] text-light-on-surface-variant mt-1">仅引用服务端登记脚本，禁止内联 Shell/代码。</p>
              </div>

              <div v-else-if="selectedStage.node_type === 'SUBWORKFLOW'">
                <div class="grid grid-cols-2 gap-2">
                  <div>
                    <label class="block text-[12px] font-medium mb-1">Workflow Template ID *</label>
                    <input v-model="selectedStage.node_config!.subworkflow_template_id" type="text" class="w-full h-8 px-2.5 rounded border border-light-outline-variant text-[12px] font-mono" />
                  </div>
                  <div>
                    <label class="block text-[12px] font-medium mb-1">最大嵌套深度</label>
                    <input v-model.number="selectedStage.node_config!.subworkflow_max_depth" type="number" min="1" max="5" class="w-full h-8 px-2.5 rounded border border-light-outline-variant text-[12px] font-mono" />
                  </div>
                </div>
              </div>

              <div v-else-if="selectedStage.node_type === 'CONDITION'">
                <div class="grid grid-cols-[1fr_90px_1fr] gap-2">
                  <input v-model="selectedStage.node_config!.condition_rules[0].field" type="text" placeholder="字段，如 task.status" class="h-8 px-2 rounded border border-light-outline-variant text-[12px] font-mono" />
                  <select v-model="selectedStage.node_config!.condition_rules[0].operator" class="h-8 px-2 rounded border border-light-outline-variant text-[12px]">
                    <option value="eq">eq</option><option value="ne">ne</option><option value="in">in</option><option value="not_in">not_in</option><option value="gt">gt</option><option value="gte">gte</option><option value="lt">lt</option><option value="lte">lte</option><option value="exists">exists</option>
                  </select>
                  <input v-model="selectedStage.node_config!.condition_rules[0].value" type="text" placeholder="值" class="h-8 px-2 rounded border border-light-outline-variant text-[12px] font-mono" />
                </div>
                <div class="mt-2 flex items-center gap-2">
                  <label class="text-[11px]">匹配方式</label>
                  <select v-model="selectedStage.node_config!.condition_match" class="h-8 px-2 rounded border border-light-outline-variant text-[12px]">
                    <option value="ALL">全部条件</option><option value="ANY">任一条件</option>
                  </select>
                </div>
              </div>

              <div class="grid grid-cols-3 gap-2">
                <div>
                  <label class="block text-[11px] font-medium mb-1">超时（秒）</label>
                  <input v-model.number="selectedStage.node_config!.timeout_seconds" type="number" min="30" max="86400" class="w-full h-8 px-2 rounded border border-light-outline-variant text-[11px] font-mono" />
                </div>
                <div>
                  <label class="block text-[11px] font-medium mb-1">最大重试</label>
                  <input v-model.number="selectedStage.node_config!.max_retries" type="number" min="0" max="5" :disabled="['MANUAL','SYSTEM'].includes(selectedStage.node_type)" class="w-full h-8 px-2 rounded border border-light-outline-variant text-[11px] font-mono" />
                </div>
                <div>
                  <label class="block text-[11px] font-medium mb-1">重试间隔（秒）</label>
                  <input v-model.number="selectedStage.node_config!.retry_delay_seconds" type="number" min="1" max="3600" class="w-full h-8 px-2 rounded border border-light-outline-variant text-[11px] font-mono" />
                </div>
              </div>
              </section>
                  <section class="wf-section"><h4>传统配置与草稿信息</h4>
                    <label class="block text-xs">传统 Run 状态<select aria-label="传统 Run 状态" v-model="selectedStage.run_status" class="w-full border rounded p-2">
                      <option :value="undefined">默认</option><option value="ACTIVE">ACTIVE</option><option value="COMPLETED">COMPLETED（不可发布）</option><option value="CANCELLED">CANCELLED（不可发布）</option>
                    </select></label>
                    <p class="wf-hint">责任职能、旧证据标签、备注和画布位置仅草稿；当前服务端保存/发布接口不持久化这些字段。</p><div class="grid grid-cols-1 gap-3"><div>
                <label class="block text-[12px] font-medium mb-1">责任职能（草稿标签，非权限）</label>
                <select
                  v-model="selectedStage.owner_function"
                  class="w-full h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
                >
                  <option value="">不限 / 通用</option>
                  <option value="product">产品 (product)</option>
                  <option value="architect">架构 (architect)</option>
                  <option value="developer">开发 (developer)</option>
                  <option value="tester">测试 (tester)</option>
                  <option value="reviewer">审核 (reviewer)</option>
                </select>
              </div>
              <div>
                <label class="block text-[12px] font-medium mb-1">阶段 SLA（小时）</label>
                <input
                  :value="stageSlaHours(selectedStage)"
                  type="number"
                  min="0"
                  step="0.5"
                  placeholder="留空不限"
                  class="w-full h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-mono"
                  @input="setStageSlaHours(selectedStage, ($event.target as HTMLInputElement).value)"
                />
              </div>
            </div>

            <div>
              <label class="block text-[12px] font-medium mb-1">旧证据标签（仅当前草稿，不持久）</label>
              <div class="flex flex-wrap gap-2">
                <label
                  v-for="ev in EVIDENCE_OPTIONS"
                  :key="ev"
                  class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] cursor-pointer"
                >
                  <input
                    type="checkbox"
                    :checked="(selectedStage.required_evidence || []).includes(ev)"
                    class="accent-light-primary"
                    @change="toggleStageEvidence(selectedStage, ev)"
                  />
                  <span>{{ evidenceTypeLabel(ev) }}</span>
                </label>
              </div>
            </div>

            </section>
                </template>
              </fieldset>
            </div>
            <footer class="wf-inspector-foot"><span :class="publishIssue(selectedStage)?'text-light-error':'text-light-primary'">{{publishIssue(selectedStage)?'待完善：'+publishIssue(selectedStage)?.message:'基本发布配置已填写（以服务端校验为准）'}}</span><button v-if="!designerReadonly" type="button" class="text-light-error" @click="removeSelectedStage">删除节点</button></footer>
          </template><p v-else class="p-4 text-sm">请从画布添加或选择节点。</p>
        </aside>
      </div>
      <div
        v-if="isProjectClosed"
        class="p-3 rounded border border-warning/30 bg-warning-container text-on-warning-container text-[12px]"
      >
        当前项目已收口（CLOSED），工作流配置处于只读模式。
      </div>
      <div class="wf-editor-foot">
        <select v-if="versions.length" :disabled="workflowBusy || versionState==='loading'" v-model="versionId" aria-label="已发布版本" class="mr-auto h-9 border rounded px-2 text-xs" @change="editVersion">
          <option value="" disabled>从已发布版本载入</option>
          <option v-for="v in versions" :key="v.id" :value="v.id">v{{v.version_number}} · {{v.stages.length}} 个节点</option>
        </select>
        <span v-if="versionState==='loading'" class="wf-hint">正在读取已发布版本…</span><button v-if="versionState==='error'" type="button" :disabled="workflowBusy" class="text-light-error text-xs" @click="loadVersions()">版本列表尚未核实 · 重试</button>
        <span class="wf-hint">保存应用：修改传统工作流 · 发布：新版本快照，不修改已有 Run。画布位置和草稿备注不持久。</span>
        <button v-if="!designerReadonly" type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="checkPublication()">检查配置</button>
        <button v-if="!isProjectClosed && isManager" type="button" class="h-9 px-4 rounded border border-light-primary text-light-primary text-[13px]" :disabled="workflowBusy || !wfStages.length" @click="publishVersion">发布版本</button>
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="closeWorkflowDesigner">
          {{ isProjectClosed ? '关闭' : '取消' }}
        </button>
        <button v-if="!isProjectClosed && isManager" type="button" :disabled="workflowBusy" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium" @click="saveWorkflow">
          {{ workflowBusy ? '保存中…' : '保存并应用工作流' }}
        </button>
      </div>
    </div>
  </ModalShell>

  <!-- 2b. Workflow Template Recipe Detail Modal -->
  <ModalShell
    :open="Boolean(activeTemplate)"
    :title="activeTemplate ? activeTemplate.name : '流程模板配方'"
    :subtitle="activeTemplate ? `${workflowCategoryLabel(activeTemplate.category)} · 适用场景：${activeTemplate.recommended_for}` : ''"
    max-width-class="max-w-3xl"
    @close="appState.modals.workflowTemplateId = null"
  >
    <div v-if="activeTemplate" class="space-y-4">
      <p class="text-[13px] text-light-on-surface-variant">{{ activeTemplate.summary }}</p>

      <div class="space-y-2">
        <h3 class="text-[13px] font-semibold text-light-on-surface">
          包含阶段节点与环路规则 ({{ activeTemplate.stages.length }})
        </h3>
        <div class="divide-y divide-light-outline-variant border border-light-outline-variant rounded-lg overflow-hidden">
          <div
            v-for="st in activeTemplate.stages"
            :key="st.key"
            class="p-3 bg-light-surface-container-lowest flex flex-col sm:flex-row sm:items-center justify-between gap-2"
          >
            <div class="space-y-0.5 min-w-0">
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-mono text-[11px] text-light-outline">#{{ st.order }}</span>
                <span class="text-[13px] font-semibold text-light-on-surface">{{ st.name }}</span>
                <span class="font-mono text-[11px] text-light-on-surface-variant">{{ st.key }}</span>
                <span class="text-[11px] text-light-primary font-medium">
                  · {{ workflowNodeTypeMeta(st.node_type).shortLabel }}
                </span>
              </div>
              <p v-if="st.description" class="text-[12px] text-light-on-surface-variant">{{ st.description }}</p>
            </div>
            <div class="text-[11px] font-mono text-light-on-surface-variant shrink-0 text-right space-y-0.5">
              <div>
                SLA: {{ formatSlaDuration(st.sla_seconds) }}
                <span v-if="st.required_evidence?.length">
                  · 证据: {{ st.required_evidence.map(evidenceTypeLabel).join('+') }}
                </span>
              </div>
              <div>
                → {{ st.next_keys.length ? st.next_keys.join(', ') : '完成' }}
                <span v-if="st.reject_target_key" class="text-light-error"> · ↩ {{ st.reject_target_key }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="p-3.5 rounded-lg border border-light-outline-variant bg-light-surface-container-low/40 space-y-2">
        <div class="text-[13px] font-semibold text-light-on-surface">推荐配套质量门禁策略</div>
        <div class="text-[12px] font-mono tabular-nums text-light-on-surface-variant">
          Commit SHA：{{ activeTemplate.recommended_quality_policy.require_commit_sha ? '必需' : '可选' }}
          · 测试报告：{{ activeTemplate.recommended_quality_policy.require_test_report ? '必需' : '可选' }}
          · 最低覆盖率：{{ activeTemplate.recommended_quality_policy.min_coverage_percent ?? '不限' }}{{ activeTemplate.recommended_quality_policy.min_coverage_percent != null ? '%' : '' }}
          · 最大失败用例：{{ activeTemplate.recommended_quality_policy.max_failed_tests ?? '不限' }}
        </div>
        <label v-if="isManager && !isProjectClosed" class="inline-flex items-center gap-2 text-[12px] font-medium cursor-pointer pt-1">
          <input v-model="applyRecommendedPolicy" type="checkbox" class="accent-light-primary" />
          <span>应用模板时同步更新当前项目的质量策略</span>
        </label>
      </div>

      <div class="flex justify-end gap-2 pt-2 border-t border-light-outline-variant">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.workflowTemplateId = null">
          关闭
        </button>
        <button
          v-if="isManager && !isProjectClosed"
          type="button"
          :disabled="busy"
          class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50"
          @click="applySelectedTemplate"
        >
          {{ busy ? '应用中…' : '应用此流程模板' }}
        </button>
      </div>
    </div>
  </ModalShell>

  <!-- 3. Create Decision Modal -->
  <ModalShell
    :open="appState.modals.createDecision"
    title="登记项目决策 (Project Decision)"
    subtitle="将架构决议或关键治理决定写入不可变项目审计日志"
    max-width-class="max-w-lg"
    @close="appState.modals.createDecision = false"
  >
    <form class="space-y-4" @submit.prevent="submitDecision">
      <div>
        <label class="block text-[12px] font-medium mb-1">决策主题 *</label>
        <input v-model="decForm.title" type="text" required placeholder="例如：采用 Vue 3 + Tailwind CSS 构建 v2 控制台" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div>
        <label class="block text-[12px] font-medium mb-1">决策结论与依据 *</label>
        <textarea v-model="decForm.decision" rows="3" required class="w-full px-3 py-2 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div>
        <label class="block text-[12px] font-medium mb-1">第一责任人</label>
        <select v-model="decForm.accountable_member_id" class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
          <option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{ m.name }}</option>
        </select>
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.createDecision = false">
          取消
        </button>
        <button type="submit" :disabled="busy || !decForm.title.trim() || !decForm.decision.trim()" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          提交归档
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 4. Risk Detail & Remediation Modal -->
  <ModalShell
    :open="Boolean(appState.modals.riskDetailId)"
    title="质量风险详情与整改"
    :subtitle="`创建于 ${formatTime(riskForm.created_at)}`"
    max-width-class="max-w-lg"
    @close="appState.modals.riskDetailId = null"
  >
    <form class="space-y-4" @submit.prevent="saveRiskRemediation">
      <div
        v-if="isProjectClosed"
        class="p-3 rounded border border-warning/30 bg-warning-container text-on-warning-container text-[12px]"
      >
        当前项目已收口（CLOSED），风险整改详情处于只读模式。
      </div>
      <div class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low/40">
        <p class="text-[14px] font-semibold text-light-on-surface">{{ riskForm.title }}</p>
        <p class="text-[12px] text-light-on-surface-variant mt-1">{{ riskForm.description }}</p>
      </div>
      <div class="grid grid-cols-2 gap-3">
        <div>
          <label class="block text-[12px] font-medium mb-1">处置状态</label>
          <select v-model="riskForm.status" class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="OPEN">OPEN (待处理)</option>
            <option value="IN_PROGRESS">IN_PROGRESS (整改中)</option>
            <option value="RESOLVED">RESOLVED (已解决)</option>
            <option value="DISMISSED">DISMISSED (已忽略)</option>
          </select>
        </div>
        <div>
          <label class="block text-[12px] font-medium mb-1">严重级别</label>
          <select v-model="riskForm.severity" class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="LOW">LOW</option>
            <option value="MEDIUM">MEDIUM</option>
            <option value="HIGH">HIGH</option>
            <option value="CRITICAL">CRITICAL</option>
          </select>
        </div>
      </div>
      <div class="grid grid-cols-2 gap-3">
        <div>
          <label class="block text-[12px] font-medium mb-1">整改负责人</label>
          <select v-model="riskForm.owner_member_id" class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="">未指派</option>
            <option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{ m.name }}</option>
          </select>
        </div>
        <div>
          <label class="block text-[12px] font-medium mb-1">整改期限</label>
          <input v-model="riskForm.due_at" type="datetime-local" class="w-full h-9 px-2.5 rounded border border-light-outline-variant text-[13px]" />
        </div>
      </div>
      <div>
        <label class="block text-[12px] font-medium mb-1">整改说明</label>
        <textarea v-model="riskForm.resolution_note" rows="3" placeholder="记录根因分析或修复 PR…" class="w-full px-3 py-2 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.riskDetailId = null">
          取消
        </button>
        <button v-if="!isProjectClosed" type="submit" :disabled="busy" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium">
          保存整改状态
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 5. Project Members Modal (daep_4) -->
  <ModalShell
    :open="appState.modals.projectMembers"
    title="项目成员与权限治理"
    subtitle="管理当前项目成员及角色；工作职责仅身份说明，不改变任务分派或审核权限"
    max-width-class="max-w-3xl"
    @close="appState.modals.projectMembers = false"
  >
    <div class="space-y-6">
      <div
        v-if="isProjectClosed"
        class="p-3 rounded border border-warning/30 bg-warning-container text-on-warning-container text-[12px]"
      >
        当前项目已收口（CLOSED），成员与角色配置处于只读模式。
      </div>

      <!-- Add Member -->
      <section v-if="!isProjectClosed" class="p-4 rounded-lg border border-light-outline-variant bg-light-surface-container-low/40 space-y-3">
        <h3 class="text-[14px] font-semibold">添加项目成员</h3>
        <div class="grid grid-cols-1 sm:grid-cols-4 gap-2">
          <select v-model="addForm.member_id" aria-label="待加入成员" class="sm:col-span-2 h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="">选择租户内活跃成员…</option>
            <option v-for="c in candidates.filter((x) => !x.already_member)" :key="c.id" :value="c.id">
              {{ c.name }} ({{ c.username }})
            </option>
          </select>
          <select v-model="addForm.role" aria-label="加入时项目角色" class="h-9 px-2.5 rounded border border-light-outline-variant text-[13px]">
            <option value="member">普通成员</option>
            <option value="reviewer">审核人员</option>
            <option value="manager">项目管理员 (Manager)</option>
          </select>
          <select v-model="addForm.work_function" class="h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="developer">开发 (developer)</option>
            <option value="tester">测试 (tester)</option>
            <option value="product">产品 (product)</option>
            <option value="architect">架构 (architect)</option>
            <option value="other">其他</option>
          </select>
          <button
            type="button"
            :disabled="busy || !addForm.member_id || (addForm.role === 'manager' && !addForm.reason.trim())"
            class="h-9 px-3 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50"
            @click="addMemberToProject"
          >
            + 加入项目
          </button>
        </div>
        <label v-if="addForm.role === 'manager'" class="block text-sm">任命原因
          <input v-model="addForm.reason" maxlength="1000" required class="border rounded p-2">
        </label>
      </section>

      <!-- Current Members List -->
      <ul aria-label="当前项目成员" class="member-list min-w-0 space-y-2">
        <li v-for="m in appState.projectMembers" :key="m.id"
          class="member-card grid min-w-0 items-start gap-3 rounded-lg border border-light-outline-variant p-3 text-[13px]">
          <div class="min-w-0 [overflow-wrap:anywhere]">
            <span class="font-medium text-light-on-surface">{{ m.name }}</span>
            <span class="block font-mono text-xs text-light-on-surface-variant">{{ m.username }}</span>
          </div>
          <dl class="flex min-w-0 flex-wrap items-start gap-x-4 gap-y-2">
            <div>
              <dt class="mb-1 text-xs text-light-on-surface-variant">项目角色</dt>
              <dd><StatusTag :label="projectRoleLabel(m.project_role)" :tone="m.project_role === 'owner' ? 'secondary' : 'primary'" /></dd>
            </div>
            <div>
              <dt class="mb-1 text-xs text-light-on-surface-variant">工作职能</dt>
              <dd>
                <select
                  :aria-label="`工作职能：${m.name}`"
                  :disabled="isProjectClosed"
                  :value="m.work_function"
                  class="h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] disabled:opacity-60"
                  @change="updateWorkFunction(m.id, ($event.target as HTMLSelectElement).value)"
                >
                  <option value="developer">{{ workFunctionLabel('developer') }}</option>
                  <option value="tester">{{ workFunctionLabel('tester') }}</option>
                  <option value="product">{{ workFunctionLabel('product') }}</option>
                  <option value="architect">{{ workFunctionLabel('architect') }}</option>
                  <option value="other">{{ workFunctionLabel('other') }}</option>
                </select>
              </dd>
            </div>
          </dl>
          <div v-if="!isProjectClosed" class="member-actions flex flex-wrap items-center gap-3 empty:hidden">
                <button v-if="isManager && m.id !== appState.me?.id && ['member', 'reviewer'].includes(m.project_role)"
                  type="button" class="whitespace-nowrap text-[12px] text-light-primary hover:underline"
                  :disabled="busy" @click="openDirectRole(m)">修改角色</button>
                <button
                  v-if="m.project_role !== 'owner' && (m.project_role !== 'manager' || isAdmin || currentProjectRole === 'owner')"
                  type="button"
                  class="whitespace-nowrap text-[12px] text-light-error hover:underline"
                  @click="removeProjectMember(m.id)"
                >
                  移出项目
                </button>
          </div>
        </li>
      </ul>

      <form v-if="directRole && !isProjectClosed" aria-label="直接修改成员角色" class="p-4 rounded-lg border border-light-outline-variant space-y-2"
        @submit.prevent="submitDirectRole">
        <h3 class="text-[14px] font-semibold">直接修改成员角色</h3>
        <p class="text-sm">{{ directRole.name }} 当前是 {{ projectRoleLabel(directRole.previousRole) }}。确认后立即生效并留审计，不生成你的审批单。</p>
        <label class="block text-sm">新角色
          <select v-model="directRole.newRole" class="border rounded p-2" :disabled="busy">
            <option v-if="directRole.previousRole === 'reviewer'" value="member">普通成员</option>
            <option v-if="directRole.previousRole === 'member'" value="reviewer">审核人员</option>
            <option value="manager">项目管理员 (Manager)</option>
          </select>
        </label>
        <p v-if="directRole.newRole === 'manager'" class="text-sm">项目管理员可管理本项目成员，也可任命其他项目管理员；不能授予 Owner 或撤销其他 Manager。</p>
        <label class="block text-sm">变更原因
          <input v-model="directRole.reason" :disabled="busy" maxlength="1000" required class="border rounded p-2">
        </label>
        <p v-if="directError" role="alert" class="text-sm text-light-error">{{ directError }}</p>
        <div class="flex gap-2">
          <button type="button" :disabled="busy" class="border rounded px-3 py-1.5" @click="directRole = null">取消修改</button>
          <button type="submit" :disabled="busy || !directRole.reason.trim()" class="border rounded px-3 py-1.5 disabled:opacity-50">确认修改角色</button>
        </div>
      </form>

      <!-- Privileged role changes retain independent approval. -->
      <section v-if="!isProjectClosed" class="p-4 rounded-lg border border-light-outline-variant space-y-3">
        <h3 class="text-[14px] font-semibold">发起角色变更审批申请</h3>
        <p class="text-[13px] text-light-on-surface-variant">
          普通成员/审核人员的直接授权或任命 Manager，请使用成员行的「修改角色」。
          如需调整现任 Manager 权限，可在此提交独立审批，由非申请人的 Owner 或平台管理员处理。
          申请人不能批准或拒绝自己的申请。提交前，请确认有其他项目 Owner 或平台管理员可审批。
          如果你是唯一的 Owner，请联系非申请人的平台管理员。
        </p>
        <div class="grid grid-cols-1 sm:grid-cols-4 gap-2">
          <select v-model="roleReqForm.member_id" class="h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="">选择成员…</option>
            <option v-for="m in appState.projectMembers.filter((x) => x.project_role !== 'owner')" :key="m.id" :value="m.id">
              {{ m.name }}
            </option>
          </select>
          <select v-model="roleReqForm.new_role" class="h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="reviewer">审核人员 (reviewer)</option>
            <option value="manager">项目管理员 (manager)</option>
            <option value="member">普通成员 (member)</option>
          </select>
          <input v-model="roleReqForm.reason" type="text" placeholder="申请说明…" class="h-9 px-2.5 rounded border border-light-outline-variant text-[13px]" />
          <button
            type="button"
            :disabled="busy || !roleReqForm.member_id || !roleReqForm.reason.trim() || !legacyRoleRequired"
            class="h-9 px-3 rounded border border-light-outline-variant text-[13px] font-medium hover:bg-light-surface-container-low disabled:opacity-50"
            @click="requestRoleChange"
          >
            提交审批
          </button>
        </div>
      </section>
    </div>
  </ModalShell>
</template>

<style scoped>
.wf-designer{display:flex;flex-direction:column;gap:10px;min-height:0;height:100%}
.wf-workspace{display:grid;grid-template-columns:minmax(0,1fr) minmax(310px,350px);gap:12px;align-items:start;flex:1;min-height:0;overflow:auto}
.wf-main{min-width:0}
.wf-inspector{border:1px solid var(--color-light-outline-variant,#ced8e6);border-radius:10px;background:var(--color-light-surface-container-lowest,#fff);min-width:0;overflow:hidden;display:flex;flex-direction:column}
.wf-inspector>div:first-child{padding:14px 16px}
.wf-tabs{display:flex;border-bottom:1px solid var(--color-light-outline-variant,#ced8e6);padding:0 12px;gap:3px}
.wf-tabs button{flex:1;padding:12px 4px;font-size:13px;border-bottom:3px solid transparent;white-space:nowrap}
.wf-tabs [aria-current=page]{color:var(--color-light-primary,#3158c9);font-weight:600;border-color:var(--color-light-primary,#3158c9)}
.wf-fields{padding:16px;max-height:calc(100dvh - 324px);overflow:auto;min-height:90px}
.wf-fields fieldset{min-width:0;border:0;padding:0;margin:0}
.wf-section{display:grid;gap:10px;font-size:13px}
.wf-section h4{font-size:13px;font-weight:650}
.wf-hint{font-size:12px;color:var(--color-light-on-surface-variant,#566780);line-height:1.55}
.wf-summary{border:1px solid var(--color-light-outline-variant,#ced8e6);border-radius:9px;overflow:hidden;background:var(--color-light-surface-container-low,#f5f7fa)}
.wf-summary button{display:flex;align-items:center;justify-content:space-between;text-align:left;width:100%;padding:12px;gap:8px;font-size:12px}
.wf-summary button+button{border-top:1px solid var(--color-light-outline-variant,#ced8e6)}
.wf-summary button>span:first-child{display:grid;gap:4px}.wf-summary button>span:last-child{color:var(--color-light-primary,#3158c9);flex-shrink:0}
.wf-summary small{color:var(--color-light-on-surface-variant,#566780);font-size:11px}
.wf-fold{border:1px solid var(--color-light-outline-variant,#ced8e6);border-radius:8px;padding:10px 12px;font-size:12px}
.wf-fold summary{font-weight:600;cursor:pointer;margin-bottom:5px}
.wf-fold[open]>summary{margin-bottom:12px}
.wf-error{padding:10px 16px;color:var(--color-light-error,#b42318);font-size:12px}
.wf-inspector-foot{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:12px 16px;border-top:1px solid var(--color-light-outline-variant,#ced8e6);font-size:12px;line-height:1.4}
.wf-inspector-foot button{flex-shrink:0}
.wf-editor-foot{display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-end;gap:8px;border-top:1px solid var(--color-light-outline-variant,#ced8e6);padding-top:8px;flex-shrink:0}.wf-flow-row{display:flex;justify-content:space-between;gap:8px;border:1px solid var(--color-light-outline-variant,#ced8e6);padding:7px;border-radius:6px;font-size:12px}.wf-flow-row button{color:var(--color-light-error,#b42318);flex-shrink:0}
@media(max-width:900px){.wf-designer{height:auto}.wf-workspace{grid-template-columns:minmax(0,1fr);overflow:visible}.wf-fields{max-height:none}.wf-editor-foot{justify-content:flex-start}}
.member-list { container-type: inline-size; }
@container (min-width: 38rem) {
  .member-card { grid-template-columns: minmax(0, 1fr) minmax(0, 14rem) 7.5rem; }
  .member-actions { justify-content: flex-end; }
}
</style>
