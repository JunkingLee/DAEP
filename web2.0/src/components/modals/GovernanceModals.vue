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
import type { MemberCandidate, WorkflowNodeType, WorkflowStage, WorkflowNodeConfig, WorkflowVersion } from '../../types';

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
const wfTemplateId = ref<string | null>(null);
const wfTemplateName = ref<string | null>(null);
const wfStages = ref<WorkflowStage[]>([]);
const versions = ref<WorkflowVersion[]>([]);
const versionId = ref('');

async function loadVersions() {
  const project = appState.selectedProjectId;
  versions.value = [];
  versionId.value = '';
  if (!project) return;
  try {
    const result = await api<{items: WorkflowVersion[]}>(`/api/v1/projects/${project}/workflow-versions`);
    if (project === appState.selectedProjectId) versions.value = result.items;
  } catch (error) {
    showToast(error instanceof Error ? error.message : '版本列表加载失败', 'error');
  }
}

function editVersion() {
  const version = versions.value.find(item => item.id === versionId.value);
  if (!version) return;
  const stages: WorkflowStage[] = JSON.parse(JSON.stringify(version.stages));
  wfStages.value = ensureCanvasPositions(stages.map(stage => ({
    ...stage, node_type: stage.node_config?.node_type,
    approval_member_id: stage.approval_member_id?.trim() || null,
  })));
  selectedStageKey.value = stages[0]?.key || '';
}

function toggleGate(stage: WorkflowStage, enabled: boolean) {
  if (!stage.node_config) return;
  stage.node_config.gate = enabled ? {
    enabled: true, key: stage.key, approver_member_ids: [],
    approved_next_key: stage.next_keys[0] || '', rejected_next_key: '',
  } : null;
}

async function publishVersion() {
  if (busy.value || !appState.selectedProjectId || isProjectClosed.value) return;
  busy.value = true;
  try {
    const stages = wfStages.value.map((stage, index) => ({
      key: stage.key, name: stage.name, order: index + 1,
      agent_id: stage.node_type === 'AGENT' ? stage.agent_id : undefined,
      reject_target_key: stage.node_type === 'AGENT' ? stage.reject_target_key : undefined,
      next_keys: stage.next_keys, node_config: normalizedStageNodeConfig(stage),
      approval_role: stage.approval_role, approval_member_id: stage.approval_member_id || null,
      sla_seconds: stage.sla_seconds,
    }));
    const version = await api<WorkflowVersion>(`/api/v1/projects/${appState.selectedProjectId}/workflow-versions`, {
      method: 'POST', body: JSON.stringify({stages}),
    });
    await loadVersions();
    versionId.value = version.id;
    showToast(`工作流 v${version.version_number} 已发布，创建任务时可选用`, 'success');
  } catch (error) {
    showToast(error instanceof Error ? error.message : '版本发布失败', 'error');
  } finally {
    busy.value = false;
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
  const cfg = stage.node_config ? { ...base, ...stage.node_config } : base;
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
    const col = idx % 5;
    const row = Math.floor(idx / 5);
    return {
      ...s,
      position: {
        x: 48 + col * 248,
        y: 56 + row * 184 + (col % 2 === 1 ? 28 : 0),
      },
    };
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
  if (busy.value || (hasWorkflowDraft.value && !window.confirm('工作流还有未保存的修改，确定放弃吗？'))) return;
  appState.modals.workflowDesigner = false;
}
async function showWorkflowError(message: string, stageKey?: string, approval = false) {
  workflowError.value = { message, stageKey, approval };
  if (stageKey && wfStages.value.some(stage => stage.key === stageKey)) {
    selectedStageKey.value = stageKey;
    await nextTick();
    inspector.value?.scrollIntoView?.({ block: 'nearest' });
  }
  showToast(message, 'error');
}

watch(
  () => appState.modals.workflowDesigner,
  (open) => {
    if (open) {
      void loadVersions();
      wfEnabled.value = Boolean(appState.workflow?.enabled ?? true);
      wfViewMode.value = 'canvas';
      wfTemplateId.value = appState.workflow?.template_id ?? null;
      wfTemplateName.value = appState.workflow?.template_name ?? null;
      const cloned = [...(appState.workflow?.stages || [])]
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
  }
);

function loadPresetIntoDraft() {
  const tpl = appState.workflowTemplates.find((t) => t.id === presetPickId.value);
  if (!tpl) return;
  wfTemplateId.value = tpl.id;
  wfTemplateName.value = tpl.name;
  const cloned = tpl.stages.map((s) => ({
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
  selectedStageKey.value = key;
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
  selectedStageKey.value = key;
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
  if (!st || fromKey === toKey || toKey === 'DONE') return;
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
    const col = idx % 5;
    const row = Math.floor(idx / 5);
    st.position = {
      x: 48 + col * 248,
      y: 56 + row * 184 + (col % 2 === 1 ? 28 : 0),
    };
  });
  showToast('已自动对齐画布节点位置', 'success');
}

function onSyncOrderFromCanvas() {
  wfStages.value.sort((a, b) => (a.position?.x ?? 0) - (b.position?.x ?? 0) || (a.position?.y ?? 0) - (b.position?.y ?? 0));
  wfStages.value.forEach((s, idx) => {
    s.order = idx + 1;
  });
  showToast('已按画布左右顺序同步阶段与看板列序', 'success');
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
  for (const st of wfStages.value) {
    st.next_keys = st.next_keys.filter((k) => k !== key);
    if (st.reject_target_key === key) st.reject_target_key = null;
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
  if (!appState.selectedProjectId || isProjectClosed.value) return;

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
    if (stage.node_config.node_type === 'AGENT' && !stage.node_config.agent_profile_key) {
      selectedStageKey.value = stage.key;
      showToast(`节点「${stage.name}」需要配置 Agent Profile Key`, 'error');
      return;
    }
    if (stage.node_config.node_type === 'SCRIPT' && !stage.node_config.script_registry_key) {
      selectedStageKey.value = stage.key;
      showToast(`节点「${stage.name}」需要配置 Script Registry Key`, 'error');
      return;
    }
    if (stage.node_config.node_type === 'CONDITION' && !stage.node_config.condition_rules.length) {
      selectedStageKey.value = stage.key;
      showToast(`节点「${stage.name}」至少需要一条条件规则`, 'error');
      return;
    }
    if (stage.node_config.node_type === 'SUBWORKFLOW' && !stage.node_config.subworkflow_template_id) {
      selectedStageKey.value = stage.key;
      showToast(`节点「${stage.name}」需要配置子流程模板 ID`, 'error');
      return;
    }
  }

  busy.value = true;
  try {
    await api(`/api/v1/projects/${appState.selectedProjectId}/workflow`, {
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
    appState.modals.workflowDesigner = false;
    await refreshCurrentProject();
    showToast('项目工作流节点与流转规则已更新', 'success');
  } catch (err) {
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
    void showWorkflowError(stage ? `节点「${stage.name}」：${guidance}` : guidance, stage?.key, approval);
  } finally {
    busy.value = false;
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
    max-width-class="max-w-6xl"
    @close="closeWorkflowDesigner"
  >
    <div class="space-y-4">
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
            <input v-model="wfEnabled" type="checkbox" class="accent-light-primary" />
            <span>启用项目自定义工作流约束</span>
          </label>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <select
            v-model="presetPickId"
            class="h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
          >
            <option value="">从流程模板库导入草稿…</option>
            <option v-for="tpl in appState.workflowTemplates" :key="tpl.id" :value="tpl.id">
              {{ tpl.name }}
            </option>
          </select>
          <button
            type="button"
            :disabled="!presetPickId"
            class="h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low disabled:opacity-50"
            @click="loadPresetIntoDraft"
          >
            载入草稿
          </button>
        </div>
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        <!-- Left: Visual Drag Canvas OR Ordered Sequence List -->
        <div :class="wfViewMode === 'canvas' ? 'lg:col-span-8' : 'lg:col-span-5 space-y-2.5'">
          <WorkflowCanvasEditor
            v-if="wfViewMode === 'canvas'"
            :stages="wfStages"
            :selected-key="selectedStage?.key || ''"
            :readonly="isProjectClosed"
            @select="selectedStageKey = $event"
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
                @click="selectedStageKey = st.key"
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
                    :disabled="idx === 0"
                    title="上移"
                    class="h-7 w-7 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] disabled:opacity-40"
                    @click="moveStage(idx, -1)"
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    :disabled="idx === wfStages.length - 1"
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

            <div class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low/40 space-y-2">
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
                  <option value="SCRIPT">受控脚本节点</option>
                  <option value="CONDITION">条件分支节点</option>
                  <option value="SUBWORKFLOW">子流程节点</option>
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

        <!-- Right: Node Inspector -->
        <div
          ref="inspector"
          :class="wfViewMode === 'canvas' ? 'lg:col-span-4' : 'lg:col-span-7'"
          class="p-4 rounded-lg border border-light-outline-variant bg-light-surface-container-low/25 space-y-3.5"
        >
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
                <button
                  v-if="!isProjectClosed"
                  type="button"
                  class="h-7 px-2 rounded border border-light-error/30 text-[11px] text-light-error hover:bg-light-error-container"
                  @click="removeSelectedStage"
                >
                  删除节点
                </button>
              </div>
            </div>

            <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label class="block text-[12px] font-medium mb-1">节点名称</label>
                <input
                  v-model="selectedStage.name"
                  type="text"
                  class="w-full h-8 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
                />
              </div>
              <div>
                <label class="block text-[12px] font-medium mb-1">节点类型</label>
                <select
                  v-model="selectedStage.node_type"
                  :disabled="isProjectClosed"
                  class="w-full h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
                  @change="syncSelectedNodeType"
                >
                  <option value="MANUAL">人工执行节点</option>
                  <option value="AGENT">Agent 执行节点</option>
                  <option value="SCRIPT">受控脚本节点</option>
                  <option value="CONDITION">条件分支节点</option>
                  <option value="SUBWORKFLOW">子流程节点</option>
                  <option value="SYSTEM">系统节点</option>
                </select>
              </div>
            </div>

            <p v-if="workflowError?.stageKey === selectedStage.key" role="alert" class="text-[12px] text-light-error">{{ workflowError.message }}</p>
            <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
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
                  <option v-for="member in appState.projectMembers" :key="member.id" :value="member.id">
                    {{ member.name }}（{{ member.username }}）
                  </option>
                </select>
              </div>
              <div>
                <label class="block text-[12px] font-medium mb-1">责任职能</label>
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
              <label class="block text-[12px] font-medium mb-1">节点不通过 / 退回目标 (Loop-back)</label>
              <select
                v-model="selectedStage.reject_target_key"
                class="w-full h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
              >
                <option :value="null">无退回节点（单向推进）</option>
                <option
                  v-for="cand in wfStages.filter((x) => x.key !== selectedStage?.key && x.key !== 'DONE')"
                  :key="cand.key"
                  :value="cand.key"
                >
                  退回至 {{ cand.name }} ({{ cand.key }})
                </option>
              </select>
            </div>

            <div>
              <label class="block text-[12px] font-medium mb-1">允许流转至下一节点 (next_keys)</label>
              <div class="flex flex-wrap gap-2">
                <label
                  v-for="cand in wfStages.filter((x) => x.key !== selectedStage?.key)"
                  :key="cand.key"
                  class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] cursor-pointer"
                >
                  <input
                    type="checkbox"
                    :checked="selectedStage.next_keys.includes(cand.key)"
                    class="accent-light-primary"
                    @change="toggleStageNextKey(selectedStage, cand.key)"
                  />
                  <span>{{ cand.name }}</span>
                  <span class="font-mono text-[10px] text-light-on-surface-variant">({{ cand.key }})</span>
                </label>
              </div>
            </div>

            <div>
              <label class="block text-[12px] font-medium mb-1">要求交付证据 (required_evidence)</label>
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

            <div class="p-3 rounded border border-light-outline-variant bg-light-surface-container-lowest space-y-3">
              <div class="text-[12px] font-semibold text-light-on-surface">执行器与运行策略</div>
              <label v-if="selectedStage.node_type === 'MANUAL'" class="block text-xs">
                人工执行人
                <select multiple v-model="selectedStage.node_config!.actor_member_ids" class="w-full mt-1 border rounded p-2">
                  <option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{m.name}}</option>
                </select>
              </label>
              <label class="flex items-center gap-2 text-xs">
                <input type="checkbox" :checked="selectedStage.node_config?.gate?.enabled"
                  @change="toggleGate(selectedStage, ($event.target as HTMLInputElement).checked)" />
                完成后等待审批
              </label>
              <div v-if="selectedStage.node_config?.gate?.enabled" class="space-y-2 text-xs">
                <label>审批人
                  <select multiple v-model="selectedStage.node_config.gate.approver_member_ids" class="w-full border rounded p-2">
                    <option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{m.name}}</option>
                  </select>
                </label>
                <label>通过后进入
                  <select v-model="selectedStage.node_config.gate.approved_next_key" class="w-full border rounded p-2">
                    <option v-for="s in wfStages" :key="s.key" :value="s.key">{{s.name}}</option>
                  </select>
                </label>
                <label>驳回后返工
                  <select v-model="selectedStage.node_config.gate.rejected_next_key" class="w-full border rounded p-2">
                    <option v-for="s in wfStages" :key="s.key" :value="s.key">{{s.name}}</option>
                  </select>
                </label>
              </div>

              <div v-if="selectedStage.node_type === 'AGENT'">
                <label class="block text-xs mb-2">项目 Agent
                  <select v-model="selectedStage.agent_id" class="w-full border rounded p-2">
                    <option v-for="agent in appState.projectBoundAgents" :key="agent.id" :value="agent.id">
                      {{agent.name}} · {{appState.projectMembers.find(m=>m.id===agent.owner_member_id)?.name || agent.owner_member_id}}
                    </option>
                  </select>
                </label>
                <label class="block text-xs mb-2">产物驳回后进入
                  <select v-model="selectedStage.reject_target_key" class="w-full border rounded p-2">
                    <option v-for="s in wfStages" :key="s.key" :value="s.key">{{s.name}}</option>
                  </select>
                </label>
                <label class="block text-[12px] font-medium mb-1">Agent Profile Key *</label>
                <input
                  v-model="selectedStage.node_config!.agent_profile_key"
                  type="text"
                  placeholder="例如：delivery-agent"
                  class="w-full h-8 px-2.5 rounded border border-light-outline-variant text-[12px] font-mono"
                />
                <p class="text-[10px] text-light-on-surface-variant mt-1">仅引用服务端已注册 Profile，不保存 Token、Prompt 或凭据。</p>
              </div>

              <div v-else-if="selectedStage.node_type === 'SCRIPT'">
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
              <div class="text-[10px] text-light-on-surface-variant">发布版本支持人工、Agent 和系统节点。多条出口由运行时显式选路。</div>
            </div>

            <div>
              <label class="block text-[12px] font-medium mb-1">节点执行说明</label>
              <textarea
                v-model="selectedStage.description"
                rows="2"
                placeholder="描述本阶段的准出标准与 Agent/人工职责…"
                class="w-full px-2.5 py-1.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px]"
              />
            </div>
          </template>
        </div>
      </div>

      <div
        v-if="isProjectClosed"
        class="p-3 rounded border border-warning/30 bg-warning-container text-on-warning-container text-[12px]"
      >
        当前项目已收口（CLOSED），工作流配置处于只读模式。
      </div>
      <div class="flex justify-end gap-2 pt-2 border-t border-light-outline-variant">
        <select v-if="versions.length" v-model="versionId" aria-label="已发布版本" class="mr-auto h-9 border rounded px-2 text-xs" @change="editVersion">
          <option value="" disabled>从已发布版本载入</option>
          <option v-for="v in versions" :key="v.id" :value="v.id">v{{v.version_number}} · {{v.stages.length}} 个节点</option>
        </select>
        <button v-if="!isProjectClosed" type="button" class="h-9 px-4 rounded border border-light-primary text-light-primary text-[13px]" :disabled="busy || !wfStages.length" @click="publishVersion">发布版本</button>
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="closeWorkflowDesigner">
          {{ isProjectClosed ? '关闭' : '取消' }}
        </button>
        <button v-if="!isProjectClosed" type="button" :disabled="busy" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium" @click="saveWorkflow">
          {{ busy ? '保存中…' : '保存并应用工作流' }}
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
      <section class="border border-light-outline-variant rounded-lg overflow-hidden">
        <table class="w-full text-left border-collapse text-[13px]">
          <thead>
            <tr class="border-b border-light-outline-variant bg-light-surface-container-low text-[12px] text-light-on-surface-variant">
              <th class="py-2.5 px-4 font-medium">成员</th>
              <th class="py-2.5 px-4 font-medium">项目角色</th>
              <th class="py-2.5 px-4 font-medium">工作职能</th>
              <th v-if="!isProjectClosed" class="py-2.5 px-4 font-medium text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-light-outline-variant">
            <tr v-for="m in appState.projectMembers" :key="m.id">
              <td class="py-2.5 px-4">
                <span class="font-medium text-light-on-surface">{{ m.name }}</span>
                <span class="text-[12px] font-mono text-light-on-surface-variant block">{{ m.username }}</span>
              </td>
              <td class="py-2.5 px-4">
                <StatusTag :label="projectRoleLabel(m.project_role)" :tone="m.project_role === 'owner' ? 'secondary' : 'primary'" />
              </td>
              <td class="py-2.5 px-4">
                <select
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
              </td>
              <td v-if="!isProjectClosed" class="py-2.5 px-4 text-right space-x-2">
                <button v-if="isManager && m.id !== appState.me?.id && ['member', 'reviewer'].includes(m.project_role)"
                  type="button" class="text-[12px] text-light-primary hover:underline"
                  :disabled="busy" @click="openDirectRole(m)">修改角色</button>
                <button
                  v-if="m.project_role !== 'owner' && (m.project_role !== 'manager' || isAdmin || currentProjectRole === 'owner')"
                  type="button"
                  class="text-[12px] text-light-error hover:underline"
                  @click="removeProjectMember(m.id)"
                >
                  移出项目
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </section>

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
