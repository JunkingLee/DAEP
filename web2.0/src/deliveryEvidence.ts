import { ref } from 'vue';
import { appState } from './store/appStore';

/** Read-only view state. Never use this projection to authorize a write. */
export type Preflight = {
  project_id: string;
  execution: {run_id:string; status:string; is_current:boolean};
  task: {id:string;status:string};
  requirement: {id:string; current_status:string};
  reviewer_authorized:boolean;
  assessment:'NOT_EVALUATED'|'BLOCKED'|'NO_KNOWN_BLOCKER';
  reason:string|null;
  related?:{kind:'REQUIREMENT_TASK'|'WORK_PACKAGE';task_id:string;work_package_id?:string;task_done?:boolean;has_artifact?:boolean};
  artifact?:{version_id:string;version_number:number;association:'TASK_VERSION_IN_RUN_WINDOW'};
};
export type EvidenceTarget = {projectId:string;taskId:string;requirementId:string;runId?:string};
export const evidenceTarget = ref<EvidenceTarget|null>(null);
let opener:HTMLElement|null=null;
export function openEvidence(taskId:string, requirementId:string, event:Event, runId?:string) {
  if (!taskId || !requirementId || !appState.me || !appState.selectedProjectId) return;
  opener=event.currentTarget instanceof HTMLElement ? event.currentTarget : null;
  evidenceTarget.value={projectId:appState.selectedProjectId,taskId,requirementId,runId};
}
export function closeEvidence(restore=true) {
  evidenceTarget.value=null;
  const target=opener;
  opener=null;
  if (restore) requestAnimationFrame(()=>{if(!evidenceTarget.value && target?.isConnected) target.focus({preventScroll:true})});
}
export const reasonText:Record<string,string> = {
  REVIEWER_REQUIRED:'当前身份不可核验交付门禁', HISTORICAL_RUN:'历史运行不代表当前交付', PROJECT_CLOSED:'项目已关闭',
  ALREADY_DELIVERED:'任务已完成交付', LATEST_COMPLETED_RUN_REQUIRED:'需要最新运行完成',
  PUBLISHED_RUN_INCOMPLETE:'发布版运行尚未完整结束', TASK_TERMINAL:'任务处于终态',
  MISSING_TASK_ARTIFACT:'缺少任务制品', ARTIFACT_BEFORE_RUN:'最新制品早于本次运行',
  LATEST_ARTIFACT_REJECTED:'最新制品已被退回', ARTIFACT_REVIEW_REQUIRED:'制品尚待审核',
  TECHNICAL_ACCEPTANCE_REQUIRED:'技术验收未满足', ARTIFACT_QUALITY_UNKNOWN:'制品质量尚未核实',
  ARTIFACT_QUALITY_FAILED:'制品质量未通过', REQUIRED_ARTIFACT_TYPES:'缺少规定类型的制品',
  DONE_QUALITY_GATE:'完成阶段的质量门禁未通过', OPEN_TASK_RISK:'任务仍有未关闭风险',
  PROJECT_GATE_ROLE:'项目门禁要求其他角色', PROJECT_GATE:'项目交付门禁未满足',
  OTHER_REQUIREMENT_TASKS_PENDING:'需求下仍有其他任务未完成', ACTIVE_WORK_PACKAGES_UNDELIVERED:'生效工作包尚未交付',
};
export const stateText=(value?:string)=>({
  OPEN:'开放',ACCEPTED:'已验收',REJECTED:'已退回',READY:'待开始',IN_PROGRESS:'进行中',REVIEW:'待审核',
  BLOCKED:'阻塞',DONE:'已完成',ACTIVE:'运行中',COMPLETED:'运行已结束',FAILED:'失败',CANCELLED:'已取消',
} as Record<string,string>)[value||''] || value || '未核实';
