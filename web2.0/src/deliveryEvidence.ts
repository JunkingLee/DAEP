import { ref } from 'vue';
import { appState, showToast } from './store/appStore';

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
  technical_verification?:{event_id:string;decision:'APPROVE';reviewer_member_id:string;reviewed_at:string;artifact_version_id:string;artifact_version_number:number;run_id:string;confirmed_criterion_ids:string[]}|null;
  delivery_receipt?:{event_id:string;task_id:string;run_id:string;artifact_version_id:string;artifact_version_number:number}|null;
  artifact?:{version_id:string;version_number:number;association:'TASK_VERSION_IN_RUN_WINDOW'};
};
// The delivery receipt, unlike a current artifact list, identifies what was actually signed.
export function signedReceipt(p:Preflight|undefined) {
  const v=p?.delivery_receipt;
  if(!p || !v || !p.reviewer_authorized
    || !v.event_id || !v.artifact_version_id || v.task_id!==p.task.id || v.run_id!==p.execution.run_id
    || !Number.isSafeInteger(v.artifact_version_number) || v.artifact_version_number<1) return;
  return v;
}
export type EvidenceTarget = {projectId:string;taskId:string;requirementId:string;runId?:string};
export const evidenceTarget = ref<EvidenceTarget|null>(null);
let opener:HTMLElement|null=null;
type RunEvidenceRef={id?:unknown;project_id?:unknown;task_id?:unknown;requirement_id?:unknown};
const present=(id:unknown):id is string=>typeof id==='string' && !!id.trim();
export function runEvidenceIssue(run:RunEvidenceRef|null) {
  if(!appState.me || !appState.selectedProjectId) return '当前会话或项目未就绪。';
  if(!run || !present(run.id) || !present(run.task_id) || !present(run.requirement_id) || !present(run.project_id)) return '运行详情缺少关联标识，无法核对此 Run 的交付依据。';
  if(run.project_id!==appState.selectedProjectId) return '项目已切换，请重新选择运行。';
  return '';
}
function setEvidence(taskId:string,requirementId:string,event:Event,runId?:string) {
  opener=event.currentTarget instanceof HTMLElement ? event.currentTarget : null;
  evidenceTarget.value={projectId:appState.selectedProjectId,taskId,requirementId,runId};
}
export function openEvidence(taskId:string,requirementId:string,event:Event) {
  if(!appState.me || !appState.selectedProjectId || !present(taskId) || !present(requirementId)){
    showToast('当前身份或任务与需求的关联尚未核实，无法打开交付依据。','error');return;
  }
  setEvidence(taskId,requirementId,event);
}
// An explicit Run entry never degrades to a task-level “latest Run” lookup.
export function openRunEvidence(run:{id:string;project_id?:string;task_id:string;requirement_id:string},event:Event) {
  const issue=runEvidenceIssue(run);
  if(issue){showToast(issue,'error');return;}
  setEvidence(run.task_id,run.requirement_id,event,run.id);
}
export function closeEvidence(restore=true) {
  evidenceTarget.value=null;
  const target=opener;
  opener=null;
  if (restore) requestAnimationFrame(()=>{if(!evidenceTarget.value && target?.isConnected) target.focus({preventScroll:true})});
}
export const reasonText:Record<string,string> = {
  REVIEWER_REQUIRED:'当前身份不可核验交付门禁', HISTORICAL_RUN:'历史运行不代表当前交付', PROJECT_CLOSED:'项目已关闭',
  NO_PUBLISHED_RUN:'传统流程未绑定已发布 Run，此发布版交付门禁不适用', ALREADY_DELIVERED:'任务已完成交付', LATEST_COMPLETED_RUN_REQUIRED:'需要最新运行完成',
  PUBLISHED_RUN_INCOMPLETE:'发布版运行尚未完整结束', TASK_TERMINAL:'任务处于终态',
  MISSING_TASK_ARTIFACT:'缺少任务制品', ARTIFACT_BEFORE_RUN:'最新制品早于本次运行',
  LATEST_ARTIFACT_REJECTED:'最新制品已被退回', ARTIFACT_REVIEW_REQUIRED:'制品尚待审核',
  TECHNICAL_ACCEPTANCE_REQUIRED:'技术验收未满足', ARTIFACT_QUALITY_UNKNOWN:'制品质量尚未核实',
  ARTIFACT_QUALITY_FAILED:'制品质量未通过', REQUIRED_ARTIFACT_TYPES:'缺少规定类型的制品',
  DONE_QUALITY_GATE:'完成阶段的质量门禁未通过', OPEN_TASK_RISK:'任务仍有未关闭风险',
  PROJECT_GATE_ROLE:'项目门禁要求其他角色', GATE_CONFIGURATION_REQUIRED:'历史门禁角色配置无效，请项目管理员在治理与门禁中修正为项目角色', PROJECT_GATE:'项目交付门禁未满足',
  OTHER_REQUIREMENT_TASKS_PENDING:'需求下仍有其他任务未完成', ACTIVE_WORK_PACKAGES_UNDELIVERED:'生效工作包尚未交付',
};
export const stateText=(value?:string)=>({
  OPEN:'开放',ACCEPTED:'已验收',REJECTED:'已退回',READY:'待开始',IN_PROGRESS:'进行中',REVIEW:'待审核',
  BLOCKED:'阻塞',DONE:'已完成',ACTIVE:'运行中',COMPLETED:'运行已结束',FAILED:'失败',CANCELLED:'已取消',
} as Record<string,string>)[value||''] || value || '未核实';
