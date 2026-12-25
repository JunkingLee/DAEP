<script setup lang="ts">
import { openRunEvidence, runEvidenceIssue, reasonText, signedReceipt, type Preflight } from "../deliveryEvidence";
import type { ManualArtifactRework } from '../types';
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { ApiError, formatTime, taskStatusMeta } from '../api';
import { api, appState, isManager, isReviewer, refreshCurrentProject, showToast } from '../store/appStore';
import StatusTag from '../components/StatusTag.vue';

interface RunItem {
  id:string; task_id:string; task_title:string; requirement_id:string; requirement_title:string;
  status:'ACTIVE'|'COMPLETED'|'CANCELLED'; current_stage_key:string;
  started_at:string; updated_at:string; completed_at:string|null;
}
interface StageAcceptanceAudit {
  stage_key:string; stage_decision:string; actor_member_id:string; advanced_at:string;
  from_stage_key:string; to_stage_key:string;
  stage_acceptance:{execution_count?:number;accepted_execution_count?:number;all_accepted?:boolean;artifact_counts?:Record<string,number>};
  executions:Array<{execution_id:string;profile_key?:string|null;worker_outcome?:string|null;status?:string;
    artifacts:Array<{artifact_id:string;title?:string;review_status:string;reviewer_member_id?:string|null;reviewed_at?:string|null;review_comment?:string}>}>;
}
interface RunEvent {
  id:string; event_type:string; from_stage_key:string|null; to_stage_key:string; sequence_no?:number;
  actor_member_id:string|null; actor_type:string; comment:string;
  stage_snapshot:Record<string,unknown>; created_at:string;
}
interface AgentExecution {
  id:string; workflow_run_id:string; task_id:string; stage_key:string; profile_key:string;
  status:'PLANNED'|'DRY_RUN'|'FAILED'|'CANCELLED'; created_at:string; updated_at:string;
  worker_id?:string|null; lease_expires_at?:string|null; heartbeat_at?:string|null; attempt_count?:number; max_retries?:number; available_at?:string|null;
  dispatch_priority?:number; dispatch_paused_at?:string|null; dispatch_paused_by?:string|null; dispatch_pause_reason?:string|null;
  result:Record<string,unknown>; worker_outcome?:'SUCCEEDED'|'FAILED'|null; worker_result?:Record<string,unknown>; worker_finished_at?:string|null; retry_of_execution_id?:string|null; superseded_by_execution_id?:string|null; artifacts?:Array<Record<string,unknown>>;
}
interface ExecutionQueue {
  as_of:string;
  worker_max_concurrency:number;
  alert_summary:{LEASE_EXPIRED:number;EXECUTION_TIMEOUT:number;HEARTBEAT_STALE:number;QUEUE_WAIT_LONG:number;total:number};
  alerts:Array<{execution_id:string;task_id:string;workflow_run_id:string;worker_id:string|null;type:'LEASE_EXPIRED'|'EXECUTION_TIMEOUT'|'HEARTBEAT_STALE'|'QUEUE_WAIT_LONG';severity:'HIGH'|'MEDIUM';detected_at:string;deadline_at:string;message:string}>;
  summary:{queued:number;leased:number;delayed:number;expired:number;paused:number;failed:number;cancelled:number;total:number;active_workers:number};
  workers:Array<{worker_id:string;active_executions:number;last_heartbeat:string|null;nearest_lease_expiry:string|null}>;
  queued_items:Array<{id:string;task_id:string;task_title:string|null;workflow_run_id:string;stage_key:string;profile_key:string;created_at:string;available_at:string|null;attempt_count:number;max_retries:number;dispatch_priority:number}>;
  paused_items:Array<{id:string;task_id:string;task_title:string|null;workflow_run_id:string;stage_key:string;profile_key:string;created_at:string;dispatch_priority:number;dispatch_paused_at:string;dispatch_paused_by:string;dispatch_pause_reason:string}>;
}
interface LeaseRecoveryItem {id:string;task_id:string;workflow_run_id:string;stage_key:string;profile_key:string;worker_id:string;lease_expires_at:string;heartbeat_at:string|null;attempt_count:number;max_retries:number;lease_recovery_state:'REQUIRED';lease_recovery_detected_at:string|null;}
interface WorkerInstance {
  id:string; project_id:string; name:string; status:'ACTIVE'|'DRAINING'|'OFFLINE'|'MAINTENANCE'|'REVOKED'; health?:'HEALTHY'|'STALE'|'UNKNOWN'|'ACTIVE'|'DRAINING'|'OFFLINE'|'MAINTENANCE'|'REVOKED';
  capabilities:string[]; max_concurrency:number; created_at:string; updated_at:string; last_seen_at:string|null;
}
interface WorkflowAlert {
  id:string; type:string; severity:'HIGH'|'MEDIUM'|'LOW'; source:string; message:string;
  detected_at:string; deadline_at:string|null; worker_id:string|null; execution_id:string|null;
  workflow_run_id:string|null; task_id:string|null; requires_human_review:boolean;
}
interface AuditEvent {
  id:string; event_type:string; actor_type:'MEMBER'|'WORKER'|'SYSTEM'; actor_member_id:string|null;
  worker_id:string|null; execution_id:string|null; workflow_run_id:string|null; task_id:string|null;
  payload:Record<string,unknown>; created_at:string;
}
interface WorkerMetrics {
  days:number; generated_at:string; metric_scope:string;
  totals:{total:number;succeeded:number;failed:number;success_rate:number;failure_rate:number;average_duration_seconds:number|null};
  workers:Array<{worker_id:string;total:number;succeeded:number;failed:number;success_rate:number;failure_rate:number;average_duration_seconds:number|null;first_finished_at:string|null;last_finished_at:string|null}>;
}

interface WorkflowObservability {
  days:number; generated_at:string;
  summary:{total_runs:number;active_runs:number;completed_runs:number;cancelled_runs:number;completion_rate:number;average_completed_run_duration_seconds:number|null;configured_sla_breaches:number};
  stage_metrics:Array<{stage_key:string;stage_name:string;entries:number;closed:number;active:number;run_count:number;average_duration_seconds:number|null;max_duration_seconds:number|null;sla_timeout_seconds:number|null;sla_configured:boolean;sla_breaches:number;sla_overdue_active:number}>;
  execution_metrics:{reported:number;succeeded:number;failed:number;rework_attempts:number;artifacts:number;approved_artifacts:number;rejected_artifacts:number;pending_artifacts:number;success_rate:number;failure_rate:number;rework_rate:number};
  runs:Array<{workflow_run_id:string;task_id:string;task_title:string;status:string;current_stage_key:string;duration_seconds:number|null;stage_occurrences:Array<{stage_key:string;stage_name:string;entered_at:string;exited_at:string|null;duration_seconds:number|null;sla_timeout_seconds:number|null;sla_breached:boolean;active:boolean}>}>;
  runs_truncated:boolean; read_only:boolean; metric_notes:string[];
}

interface WorkflowQuality {
  days:number; generated_at:string; read_only:boolean;
  summary:{total_runs:number;completed_runs:number;active_runs:number;cancelled_runs:number;reported_executions:number;failed_executions:number;rework_executions:number;execution_failure_rate:number;artifact_reviews:number;artifact_rejection_rate:number};
  workflow_structures:Array<{template_key:string;template_label:string;stage_keys:string[];runs:number;completed:number;active:number;cancelled:number;completion_rate:number;average_completed_duration_seconds:number|null;duration_sample_count:number}>;
  stage_quality:Array<{key:string;label:string;reported:number;succeeded:number;failed:number;rework_attempts:number;success_rate:number;failure_rate:number;rework_rate:number;average_duration_seconds:number|null;duration_sample_count:number}>;
  agent_profiles:Array<{key:string;label:string;reported:number;succeeded:number;failed:number;rework_attempts:number;success_rate:number;failure_rate:number;rework_rate:number;average_duration_seconds:number|null;duration_sample_count:number}>;
  workers:Array<{key:string;label:string;reported:number;succeeded:number;failed:number;rework_attempts:number;success_rate:number;failure_rate:number;rework_rate:number;average_duration_seconds:number|null;duration_sample_count:number}>;
  artifact_reviews:{total:number;approved:number;rejected:number;pending:number;reviewed:number;rejection_rate:number;top_rejection_reasons:Array<{reason:string;count:number;stage_key:string}>};
  daily_trends:Array<{date:string;runs_started:number;runs_completed:number;actual_executions:number;failed_executions:number;rework_executions:number;artifact_reviews:number;artifacts_approved:number;artifacts_rejected:number;execution_failure_rate:number|null;artifact_rejection_rate:number|null}>;
  traceability:{
    execution_records:Array<{execution_id:string;workflow_run_id:string;task_id:string;task_title:string;stage_key:string;agent_profile:string;worker_id:string|null;status:string;worker_outcome:string|null;worker_started_at:string|null;worker_finished_at:string|null;retry_of_execution_id:string|null;is_actual_report:boolean}>;
    execution_records_total:number;execution_records_offset:number;execution_records_limit:number;execution_records_has_more:boolean;execution_records_truncated:boolean;
    artifact_review_records:Array<{artifact_id:string;artifact_key:string;title:string;execution_id:string;workflow_run_id:string;task_id:string;task_title:string;stage_key:string;agent_profile:string;review_status:string;review_comment:string|null;reviewed_at:string|null}>;
    artifact_review_records_total:number;artifact_review_records_offset:number;artifact_review_records_limit:number;artifact_review_records_has_more:boolean;artifact_review_records_truncated:boolean;
  };
  metric_notes:string[];
}
interface SdlcTrace {
  requirement:{id:string;title:string;description:string};
  task:{id:string;title:string;status:string;progress:number};
  tasks:Array<{id:string;title:string;status:string;progress:number;requirement_id:string}>;
  workflow_run:{id:string;status:string;current_stage_key:string;parent_run_id:string|null};
  lineage_runs:Array<{id:string;task_id:string;status:string;current_stage_key:string;parent_run_id:string|null;started_at:string;completed_at:string|null;restart_reason:string|null}>;
  work_packages:Array<{id:string;parent_task_id:string;child_task_id:string;status:string;agent_name:string;correlation_id:string;child_task_title:string;child_task_status:string;parent_task_title:string}>;
  executions:Array<{id:string;task_id:string;workflow_run_id:string;stage_key:string;profile_key:string|null;status:string;worker_outcome:string|null;retry_of_execution_id:string|null;superseded_by_execution_id:string|null;artifacts:Array<{id:string;title:string;review_status:string;reviewed_by_member_id:string|null;reviewed_at:string|null;review_comment:string|null}>}>;
  artifacts:Array<{artifact_id:string;task_id:string;artifact_type:string;artifact_version_id:string|null;version_number:number|null;review_status:string|null;reviewed_by_member_id:string|null;reviewed_at:string|null;work_package_id:string|null;uri:string;commit_sha:string|null;engineering_evidence:{commit_sha:string|null;source:string;submitted_evidence:Record<string,unknown>}}>;
}
interface GitLabIntegrationState {
  configured:boolean; enabled:boolean; token_configured:boolean;
  base_url:string; gitlab_project_id:string; token_secret_ref:string; updated_at?:string;
}
interface EngineeringEvidenceSnapshot {
  id:string; provider:string; source_url:string|null; commit_sha:string|null;
  sync_status:'SUCCEEDED'|'FAILED'; error_code:string|null; fetched_at:string;
  evidence:Record<string,any>;
}
interface EngineeringEvidenceHistory {
  artifact_id:string; items:EngineeringEvidenceSnapshot[]; latest:EngineeringEvidenceSnapshot|null;
}
interface ExecutionCenterModel {
  manual_artifact_reworks?: ManualArtifactRework[];
  delivery?: {status:'PENDING'|'DONE'|'UNAVAILABLE'; can_finalize:boolean};
  workflow_run:{id:string;status:string;current_stage_key:string;current_step_instance_id:string|null;task_title:string;task_status?:string;task_progress?:number;version_number:number|null;snapshot_integrity:string};
  steps:Array<{id:string;step_key:string;status:string;attempt_no:number;started_at:string|null;updated_at:string;completed_at:string|null;rework:{is_rework:boolean;of_step_instance_id:string|null};definition:Record<string,any>}>;
  agent_executions:Array<{id:string;step_instance_id:string|null;stage_key:string;profile_key:string;status:string;worker_outcome:string|null;retry_of_execution_id:string|null;attempt_count?:number;created_at:string}>;
  human_executions:Array<{id:string;step_instance_id:string;actor_member_id:string;actor_name?:string|null;status:string;outcome:string|null;started_at:string;completed_at?:string|null}>;
  artifacts:Array<{id:string;step_instance_id:string|null;title:string;artifact_type:string;review_status:string;uri:string;created_at:string}>;
  artifact_revisions:Array<{id:string;artifact_id:string;step_instance_id:string|null;revision_number:number;uri:string;created_at:string}>;
  agent_reviews:Array<{id:string;artifact_id:string;decision:string;reviewer_member_id:string;reviewer_name?:string|null;comment:string;created_at:string}>;
  gates:Array<{id:string;step_instance_id:string|null;gate_key:string;approvers:Array<{member_id:string}>;status:string;opened_at:string;resolved_at:string|null}>;
  gate_decisions:Array<{id:string;gate_instance_id:string;decision:string;decided_by_member_id:string;decided_by_name?:string|null;comment:string;created_at:string}>;
  interventions:Array<{id:string;step_instance_id:string;status:string;reason:string;created_by_member_id:string;created_by_name?:string|null;resolution_note?:string|null;resolved_by_member_id?:string|null;resolved_by_name?:string|null;created_at:string;resolved_at?:string|null}>;
  branch_selections:Array<{id:string;step_instance_id?:string;selected_next_key:string;actor_member_id:string|null;created_at:string|null;sequence_no?:number;comment:string}>;
  rework_links:Array<{from_step_instance_id:string;to_step_instance_id:string;from_step_key:string;to_step_key:string;kind:string;attempt_no:number}>;
  rework_chains:Array<string[]>;
  timeline:Array<{kind:string;id:string;at:string|null;title:string;status:string|null;step_instance_id:string|null;payload:Record<string,any>}>;
}
interface RunDetail extends RunItem {
  project_id?:string;
  parent_run_id?:string|null; restart_reason?:string|null;
  child_runs?:Array<{id:string;status:'ACTIVE'|'COMPLETED'|'CANCELLED';current_stage_key:string;started_at:string;updated_at:string;completed_at:string|null;restart_reason:string|null}>;
  workflow_snapshot:Array<Record<string,unknown>>;
  events:RunEvent[]; events_total:number; events_has_more:boolean; events_before_sequence:number|null;
}
interface AgentExecutionEvent {
  event_type:string; actor_member_id:string|null; actor_type:'MEMBER'|'WORKER';
  worker_id?:string|null; payload:Record<string,unknown>; created_at:string;
}
interface FeedbackItem {
  id:string; requirement_id:string; requirement_title:string; task_id:string; task_title:string;
  workflow_run_id:string; execution_id:string; feedback_stage_key:string;
  root_cause_category:string; root_cause_note:string; corrective_action:string;
  status:'OPEN'|'IN_PROGRESS'|'DONE'; assigned_to_member_id:string|null; assignee_name:string|null;
  created_at:string; updated_at:string;
  tapd_sync_status:'NOT_CONFIGURED'|'PENDING'|'IN_PROGRESS'|'RETRY'|'SYNCED'|'DEAD';
  tapd_bug_id:string|null; tapd_bug_url:string|null; tapd_attempts:number;
  tapd_last_error:string|null; tapd_synced_at:string|null;
}
interface InterventionItem {
  execution_id:string; task_id:string; task_title:string; requirement_id:string; requirement_title:string;
  workflow_run_id:string; current_stage_key:string; stage_key:string; execution_status:string;
  categories:string[]; attempt_count:number; max_retries:number; failure_code:string|null;
  failure_message:string|null; worker_summary:string; retry_of_execution_id:string|null;
  available_at:string|null; created_at:string; updated_at:string; run_updated_at:string;
  rejected_artifacts:Array<{id:string;title:string;review_comment:string|null;artifact_key:string}>;
  assigned_to_member_id:string|null; assigned_by_member_id:string|null; assigned_at:string|null;
  assignee_name:string|null; processing_status:'ASSIGNED'|'UNASSIGNED'; intervention_since:string; age_hours:number;
  intervention_status:'OPEN'|'IN_PROGRESS'|'RESOLVED'; intervention_acknowledged_at:string|null;
  intervention_resolved_at:string|null; intervention_resolution_note:string|null;
  intervention_verification_evidence:string|null;
  intervention_root_cause_category:string|null; intervention_root_cause_note:string|null;
  intervention_corrective_action:string|null; intervention_feedback_stage_key:string|null;
}
const loading=ref(false);
const summary=ref({active:0,completed:0,cancelled:0,total:0,untracked_tasks:0,stage_distribution:[] as Array<{stage_key:string;count:number}>});
const runs=ref<RunItem[]>([]);
const executionQueue=ref<ExecutionQueue>({as_of:'',worker_max_concurrency:5,alert_summary:{LEASE_EXPIRED:0,EXECUTION_TIMEOUT:0,HEARTBEAT_STALE:0,QUEUE_WAIT_LONG:0,total:0},alerts:[],summary:{queued:0,leased:0,delayed:0,expired:0,paused:0,failed:0,cancelled:0,total:0,active_workers:0},workers:[],queued_items:[],paused_items:[]});
const workerInstances=ref<WorkerInstance[]>([]);
const workflowAlerts=ref<WorkflowAlert[]>([]);
const workflowAlertsTotal=ref(0);
const workflowAlertType=ref('');
const workflowAlertSeverity=ref('');
const workflowAlertsLoading=ref(false);
const auditEvents=ref<AuditEvent[]>([]);
const auditTotal=ref(0);
const auditWorkerFilter=ref('');
const auditEventFilter=ref('');
const auditLoading=ref(false);
const workerMetricsDays=ref(30);
const workerMetrics=ref<WorkerMetrics>({days:30,generated_at:'',metric_scope:'',totals:{total:0,succeeded:0,failed:0,success_rate:0,failure_rate:0,average_duration_seconds:null},workers:[]});
const workflowQuality=ref<WorkflowQuality>({
  days:30,generated_at:'',read_only:true,
  summary:{total_runs:0,completed_runs:0,active_runs:0,cancelled_runs:0,reported_executions:0,failed_executions:0,rework_executions:0,execution_failure_rate:0,artifact_reviews:0,artifact_rejection_rate:0},
  workflow_structures:[],stage_quality:[],agent_profiles:[],workers:[],
  artifact_reviews:{total:0,approved:0,rejected:0,pending:0,reviewed:0,rejection_rate:0,top_rejection_reasons:[]},
  metric_notes:[],daily_trends:[],
  traceability:{execution_records:[],execution_records_total:0,execution_records_offset:0,execution_records_limit:100,execution_records_has_more:false,execution_records_truncated:false,artifact_review_records:[],artifact_review_records_total:0,artifact_review_records_offset:0,artifact_review_records_limit:100,artifact_review_records_has_more:false,artifact_review_records_truncated:false}
});

const recentQualityTrends=computed(()=>workflowQuality.value.daily_trends.slice(-14));
const maxQualityDailyExecutions=computed(()=>Math.max(1,...recentQualityTrends.value.map(item=>item.actual_executions)));
const selectedObservabilityStage=ref('');
const qualityTraceabilityLoading=ref(false);
async function loadMoreQualityTraceability(kind:'executions'|'artifacts'){
  if(!projectId.value||qualityTraceabilityLoading.value)return;
  qualityTraceabilityLoading.value=true;
  try{
    const current=workflowQuality.value.traceability;
    const executionOffset=kind==='executions'?current.execution_records.length:current.execution_records_total;
    const artifactOffset=kind==='artifacts'?current.artifact_review_records.length:current.artifact_review_records_total;
    const next=await api<WorkflowQuality>(`/api/v1/projects/${projectId.value}/workflow-runs/quality?days=${workerMetricsDays.value}&execution_offset=${executionOffset}&artifact_review_offset=${artifactOffset}&detail_limit=100`);
    workflowQuality.value={
      ...workflowQuality.value,
      traceability:{
        ...next.traceability,
        execution_records:[...current.execution_records,...next.traceability.execution_records],
        artifact_review_records:[...current.artifact_review_records,...next.traceability.artifact_review_records]
      }
    };
  }catch(e){
    showToast(e instanceof Error?e.message:'加载质量追溯明细失败','error');
  }finally{
    qualityTraceabilityLoading.value=false;
  }
}
function exportQualityTraceability(kind:'executions'|'artifacts'){
  const trace=workflowQuality.value.traceability;
  const rows=kind==='executions'
    ? trace.execution_records.map(item=>[
        item.execution_id,item.workflow_run_id,item.task_id,item.task_title,item.stage_key,
        item.agent_profile,item.worker_id,item.status,item.worker_outcome,
        item.worker_started_at,item.worker_finished_at,item.retry_of_execution_id,
        item.is_actual_report?'是':'否'
      ])
    : trace.artifact_review_records.map(item=>[
        item.artifact_id,item.artifact_key,item.title,item.execution_id,item.workflow_run_id,
        item.task_id,item.task_title,item.stage_key,item.agent_profile,item.review_status,
        item.review_comment,item.reviewed_at
      ]);
  const headers=kind==='executions'
    ? ['Execution ID','Workflow Run ID','Task ID','任务','阶段','Agent Profile','Worker ID','执行状态','Worker 回报','开始时间','完成时间','返工来源 Execution ID','真实终态回报']
    : ['Artifact ID','Artifact Key','交付物','Execution ID','Workflow Run ID','Task ID','任务','阶段','Agent Profile','审核状态','审核意见','审核时间'];
  const cell=(value:unknown)=>'"'+String(value??'').replace(/"/g,'""')+'"';
  const csv='\uFEFF'+[headers,...rows].map(row=>row.map(cell).join(',')).join('\r\n');
  const blob=new Blob([csv],{type:'text/csv;charset=utf-8;'});
  const url=URL.createObjectURL(blob);
  const link=document.createElement('a');
  link.href=url;
  link.download='workflow-quality-'+kind+'-'+new Date().toISOString().slice(0,10)+'.csv';
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(()=>URL.revokeObjectURL(url),1000);
  showToast('已导出当前已加载的 '+rows.length+' 条记录','success');
}
const selectedRunAuditEvents=ref<AuditEvent[]>([]);
const selectedRunAuditMeta=ref({total:0,has_more:false,offset:0});
const loadingMoreRunAudit=ref(false);
const observabilityRunsForStage=computed(()=>workflowObservability.value.runs.filter(run=>run.stage_occurrences?.some(stage=>stage.stage_key===selectedObservabilityStage.value)));
const workflowObservability=ref<WorkflowObservability>({days:30,generated_at:'',summary:{total_runs:0,active_runs:0,completed_runs:0,cancelled_runs:0,completion_rate:0,average_completed_run_duration_seconds:null,configured_sla_breaches:0},stage_metrics:[],execution_metrics:{reported:0,succeeded:0,failed:0,rework_attempts:0,artifacts:0,approved_artifacts:0,rejected_artifacts:0,pending_artifacts:0,success_rate:0,failure_rate:0,rework_rate:0},runs:[],runs_truncated:false,read_only:true,metric_notes:[]});
const leaseRecoveries=ref<LeaseRecoveryItem[]>([]);
const workerName=ref('');
const workerConcurrency=ref(5);
const registeringWorker=ref(false);
const workerActionId=ref('');
const newlyIssuedWorkerToken=ref('');
const interventions=ref<InterventionItem[]>([]);
const feedbackItems=ref<FeedbackItem[]>([]);
const updatingFeedbackId=ref('');
const tapdSyncingId=ref('');
const interventionsTotal=ref(0);
const slaMetrics=ref({
  open_count:0,assigned_count:0,unassigned_count:0,
  first_response_overdue_count:0,overdue_72h_count:0,
  first_response_overdue_rate:0,overdue_72h_rate:0,
  average_first_response_hours:null as number|null,
  assignees:[] as Array<{member_id:string;member_name:string;open_count:number;overdue_72h_count:number}>
});
const interventionAssignees=ref<Array<{id:string;name:string;role:string}>>([]);
const assigningExecutionId=ref('');
const interventionCategoryFilter=ref('');
const runsTotal=ref(0);
const runsHasMore=ref(false);
const loadingMoreRuns=ref(false);
const loadingOlderEvents=ref(false);
const terminationReason=ref('');
const terminating=ref(false);
const restartReason=ref('');
const restarting=ref(false);
const restartIdempotencyKey=ref('');
const artifactReviewComment=ref('');
const reviewingArtifactId=ref('');
const retryingExecutionId=ref('');
const cancellingExecutionId=ref('');
const executionCancellationReason=ref('');
const dispatchingExecutionId=ref('');
const interventionReason=ref('');
const advancingWorkflow=ref(false);
const selected=ref<RunDetail|null>(null);
const mapIssue=computed(()=>runEvidenceIssue(selected.value));
const sdlcTrace=ref<SdlcTrace|null>(null);
const sdlcTraceLoading=ref(false);
const executionCenter=ref<ExecutionCenterModel|null>(null);
const executionCenterLoading=ref(false);
const gitlabIntegration=ref<GitLabIntegrationState>({configured:false,enabled:false,token_configured:false,base_url:'https://gitlab.com/api/v4',gitlab_project_id:'',token_secret_ref:'DAEP_GITLAB_ACCESS_TOKEN'});
const gitlabIntegrationLoading=ref(false);
const savingGitlabIntegration=ref(false);
const syncingGitlabArtifactId=ref('');
const engineeringEvidenceByArtifact=ref<Record<string,EngineeringEvidenceHistory>>({});
const selectedExecutions=ref<AgentExecution[]>([]);
const highlightedExecutionId=ref('');
const selectedStageFilter=ref('');
const taskHistoryExecutions=ref<AgentExecution[]>([]);
const loadingTaskHistory=ref(false);
const executionEvents=ref<Record<string,AgentExecutionEvent[]>>({});
const executionEventMeta=ref<Record<string,{total:number;has_more:boolean;offset:number}>>({});
const loadingExecutionEvents=ref<Record<string,boolean>>({});
const orchestrationDecision=ref<Record<string,any>|null>(null);
const loadingExecutions=ref(false);
const statusFilter=ref('');
const runSearch=ref('');
const stageFilter=ref('');
const error=ref('');
const projectId=computed(()=>appState.selectedProjectId);
const stages=computed(()=>appState.workflow?.stages||[]);
const canReviewInterventions=computed(()=>isManager.value||isReviewer.value);

const stageName=(key:string)=>stages.value.find(s=>s.key===key)?.name||key;
const retryStateLabel=(execution:AgentExecution)=>{
  if(execution.worker_outcome==='FAILED'&&(execution.attempt_count||0)>(execution.max_retries||0))return '重试次数已耗尽 · 需要人工介入';
  if(execution.status==='PLANNED'&&execution.available_at&&new Date(execution.available_at).getTime()>Date.now())return '等待重试时间窗口';
  if(execution.retry_of_execution_id)return '返工执行已创建 · 等待 Worker 领取';
  return '';
};
const artifactReviewSummary=(execution:AgentExecution)=>{
  const artifacts=execution.artifacts||[];
  return {
    total:artifacts.length,
    approved:artifacts.filter(item=>item.review_status==='APPROVED').length,
    rejected:artifacts.filter(item=>item.review_status==='REJECTED').length,
    pending:artifacts.filter(item=>item.review_status==='PENDING'||!item.review_status).length,
  };
};
const executionIssueIndex=computed(()=>{
  const byId=new Map<string,AgentExecution>();
  for(const item of taskHistoryExecutions.value)byId.set(item.id,item);
  for(const item of selectedExecutions.value)byId.set(item.id,item);
  const childrenByParent=new Map<string,AgentExecution[]>();
  for(const item of byId.values()){
    const parentId=item.retry_of_execution_id;
    if(!parentId)continue;
    const children=childrenByParent.get(parentId)||[];
    children.push(item);
    childrenByParent.set(parentId,children);
  }
  for(const children of childrenByParent.values())children.sort((a,b)=>a.created_at.localeCompare(b.created_at));
  return {byId,childrenByParent};
});
const retryParentExecution=(execution:AgentExecution)=>executionIssueIndex.value.byId.get(execution.retry_of_execution_id||'');
const executionIssueLineage=(execution:AgentExecution)=>{
  const {byId,childrenByParent}=executionIssueIndex.value;
  const ancestors:AgentExecution[]=[];
  const seen=new Set<string>([execution.id]);
  let parentId=execution.retry_of_execution_id||null;
  while(parentId&&!seen.has(parentId)&&ancestors.length<50){
    seen.add(parentId);
    const parent=byId.get(parentId);
    if(!parent)break;
    ancestors.unshift(parent);
    parentId=parent.retry_of_execution_id||null;
  }
  const descendants:AgentExecution[]=[];
  let frontier=[execution.id];
  while(frontier.length&&descendants.length<100){
    const children=frontier.flatMap(id=>childrenByParent.get(id)||[]).filter(item=>!seen.has(item.id));
    if(!children.length)break;
    for(const child of children){seen.add(child.id);descendants.push(child);}
    frontier=children.map(item=>item.id);
  }
  return [...ancestors,execution,...descendants];
};
async function openRelatedExecution(execution:AgentExecution){
  if(selected.value?.id!==execution.workflow_run_id)await openQueueRun(execution.workflow_run_id);
  highlightedExecutionId.value=execution.id;
  await nextTick();
  document.getElementById('workflow-execution-'+execution.id)?.scrollIntoView({behavior:'smooth',block:'center'});
}
const retryLineageExecutions=(execution:AgentExecution)=>{
  const chain:AgentExecution[]=[];
  const byId=executionIssueIndex.value.byId;
  const seen=new Set<string>([execution.id]);
  let parentId=execution.retry_of_execution_id||null;
  while(parentId&&!seen.has(parentId)&&chain.length<50){
    seen.add(parentId);
    const parent=byId.get(parentId);
    if(!parent)break;
    chain.push(parent);
    parentId=parent.retry_of_execution_id||null;
  }
  return chain.reverse();
};
const taskHistorySummary=computed(()=>{
  const executions=taskHistoryExecutions.value;
  const artifacts=executions.flatMap(item=>item.artifacts||[]);
  const approved=artifacts.filter(item=>item.review_status==='APPROVED').length;
  const rejected=artifacts.filter(item=>item.review_status==='REJECTED').length;
  const pending=artifacts.filter(item=>item.review_status==='PENDING'||!item.review_status).length;
  const reviewed=approved+rejected;
  const elapsedSeconds=executions.reduce((sum,item)=>{
    if(!item.worker_finished_at||!item.created_at)return sum;
    const start=Date.parse(item.created_at),finish=Date.parse(item.worker_finished_at);
    return Number.isFinite(start)&&Number.isFinite(finish)&&finish>=start?sum+(finish-start)/1000:sum;
  },0);
  const reasons=new Map<string,number>();
  for(const artifact of artifacts){
    if(artifact.review_status!=='REJECTED')continue;
    const reason=String(artifact.review_comment||'').trim()||'未填写驳回原因';
    reasons.set(reason,(reasons.get(reason)||0)+1);
  }
  return {
    executions:executions.length,
    reworkExecutions:executions.filter(item=>!!item.retry_of_execution_id).length,
    artifactCount:artifacts.length,
    approved,rejected,pending,
    approvalRate:reviewed?approved/reviewed*100:null,
    elapsedSeconds,
    reportedDurations:executions.filter(item=>!!item.worker_finished_at&&!!item.created_at).length,
    rejectionReasons:[...reasons.entries()].map(([reason,count])=>({reason,count})).sort((a,b)=>b.count-a.count).slice(0,5),
  };
});
const formatElapsed=(seconds:number)=>{
  if(!Number.isFinite(seconds)||seconds<0)return '—';
  const total=Math.round(seconds),hours=Math.floor(total/3600),minutes=Math.floor((total%3600)/60),remaining=total%60;
  if(hours)return minutes?hours+'小时'+minutes+'分钟':hours+'小时';
  if(minutes)return remaining?minutes+'分'+remaining+'秒':minutes+'分钟';
  return remaining+'秒';
};
const retryCreationReason=(execution:AgentExecution)=>{
  const parent=retryParentExecution(execution);
  if(!parent)return '';
  const event=(executionEvents.value[parent.id]||[]).find(item=>item.event_type==='workflow.agent_execution.retry_created');
  return typeof event?.payload?.reason==='string'?event.payload.reason:'';
};
const selectedExecutionStageFlow=computed(()=> {
  const byStage=new Map<string,AgentExecution[]>();
  for(const execution of selectedExecutions.value){
    const items=byStage.get(execution.stage_key)||[];
    items.push(execution);
    byStage.set(execution.stage_key,items);
  }
  const snapshot=selected.value?.workflow_snapshot||[];
  const keys=[...snapshot.map(stage=>String(stage.key||'')).filter(Boolean)];
  for(const key of byStage.keys())if(!keys.includes(key))keys.push(key);
  const events=selected.value?.events||[];
  return keys.map((stage_key,index)=>{
    const executions=[...(byStage.get(stage_key)||[])].sort((a,b)=>a.created_at.localeCompare(b.created_at));
    const review=executions.reduce((summary,execution)=>{
      const item=artifactReviewSummary(execution);
      summary.total+=item.total; summary.approved+=item.approved; summary.rejected+=item.rejected; summary.pending+=item.pending;
      return summary;
    },{total:0,approved:0,rejected:0,pending:0});
    const definition=snapshot.find(stage=>stage.key===stage_key)||{};
    const transitionOut=events.some(event=>event.from_stage_key===stage_key&&event.to_stage_key!==stage_key);
    const isCurrent=selected.value?.current_stage_key===stage_key;
    const rawNodeType=String(definition.node_type||definition.type||(stage_key==='DONE'?'SYSTEM':'MANUAL')).toUpperCase();
    const nodeTypeLabels:Record<string,string>={
      MANUAL:'人工节点',HUMAN:'人工节点',AGENT:'Agent 节点',SCRIPT:'脚本节点',
      CONDITION:'条件判断节点',SUBWORKFLOW:'子流程节点',SYSTEM:'系统节点',
    };
    const isManual=['MANUAL','HUMAN'].includes(rawNodeType);
    const state=review.rejected>0?'REWORK':isCurrent?(isManual?'WAITING_HUMAN':'CURRENT'):transitionOut?'COMPLETED':'PENDING';
    return {
      stage_key,name:typeof definition.name==='string'?definition.name:stageName(stage_key),
      nodeType:nodeTypeLabels[rawNodeType]||'未识别节点类型',
      index,executions,review,state,
      index,executions,review,state,
      reworkCount:executions.filter(item=>!!item.retry_of_execution_id).length,
    };
  });
});
const executionFlowState=(item:{state:string;review:{total:number;approved:number;rejected:number;pending:number}})=>{
  if(item.state==='REWORK')return '人工驳回 · 返工分支';
  if(item.state==='WAITING_HUMAN')return '当前节点 · 等待人工确认';
  if(item.state==='CURRENT')return '当前执行阶段';
  if(item.state==='COMPLETED')return '已完成阶段';
  return '尚未进入';
};
const visibleSelectedExecutions=computed(()=>selectedStageFilter.value
  ?selectedExecutions.value.filter(item=>item.stage_key===selectedStageFilter.value)
  :selectedExecutions.value);
async function focusStageExecutions(stageKey:string){
  selectedStageFilter.value=selectedStageFilter.value===stageKey?'':stageKey;
  await nextTick();
  const target=selectedExecutions.value.find(item=>item.stage_key===stageKey);
  if(target){
    highlightedExecutionId.value=target.id;
    document.getElementById('workflow-execution-'+target.id)?.scrollIntoView({behavior:'smooth',block:'center'});
  }else{
    document.getElementById('workflow-execution-list')?.scrollIntoView({behavior:'smooth',block:'start'});
  }
};
const executionDiagnosis=(execution:AgentExecution)=>{
  const review=artifactReviewSummary(execution);
  if(execution.worker_outcome==='FAILED')return 'Worker 已明确回报失败；请结合回报摘要、事件记录和重试额度判断处理方式。';
  if(execution.status==='FAILED')return '执行记录处于失败终态；若没有 Worker 失败回报，不能据此推断外部 Runtime 的具体退出原因。';
  if(review.rejected>0)return '存在被人工驳回的交付物；需要根据审核意见决定是否返工。';
  if(review.pending>0)return '仍有交付物等待人工审核；Worker 成功回报不等于 Task 验收完成。';
  if(review.total>0&&review.approved===review.total)return '当前交付物均已人工批准；后续状态仍以 Workflow/Task 实际状态为准。';
  if(execution.status==='PLANNED'&&!execution.worker_id)return '执行仍处于计划/排队阶段；尚无证据表明 Worker 已领取。';
  return '请结合 Worker 租约、执行事件和交付物审核记录判断当前状态。';
};
// Display the authoritative stage ledger without interpreting an incomplete
// execution as a failed or approved Task. No effect on acceptance or progression.
type StageAcceptanceDisplay = {
  accepted?: boolean;
  status?: string | null;
  worker_outcome?: string | null;
  artifact_counts?: { total?: number; approved?: number; pending?: number; rejected?: number; unknown?: number };
};
function stageAcceptanceMeta(item: StageAcceptanceDisplay): {
  label: string; tone: 'success' | 'error' | 'warning' | 'neutral';
} {
  const counts = item.artifact_counts;
  if (item.accepted === true) {
    const consistent = item.worker_outcome === 'SUCCEEDED' && item.status === 'PLANNED'
      && (counts?.total ?? 0) > 0 && counts?.approved === counts?.total
      && counts?.pending === 0 && counts?.rejected === 0 && counts?.unknown === 0;
    return consistent ? { label: '验收通过', tone: 'success' } : { label: '验收状态待核实', tone: 'neutral' };
  }
  if ((counts?.rejected ?? 0) > 0) return { label: '交付物已驳回', tone: 'error' };
  if (item.worker_outcome === 'FAILED' || item.status === 'FAILED') return { label: '执行失败', tone: 'error' };
  if (item.status === 'CANCELLED') return { label: '已取消', tone: 'neutral' };
  if ((counts?.unknown ?? 0) > 0) return { label: '审核状态未知', tone: 'neutral' };
  if ((counts?.pending ?? 0) > 0) return { label: '待人工验收', tone: 'warning' };
  if (item.worker_outcome === 'SUCCEEDED' && counts?.total === 0) return { label: '待提交交付物', tone: 'warning' };
  if (item.worker_outcome === 'SUCCEEDED') return { label: '尚未通过（待核对）', tone: 'neutral' };
  if (item.status === 'PLANNED') return { label: '待执行/回报', tone: 'warning' };
  if (item.status === 'DRY_RUN') return { label: '演练（非正式验收）', tone: 'neutral' };
  return { label: '尚未通过（待核对）', tone: 'neutral' };
}
const executionDisplayMeta=(execution:AgentExecution): {
  label: string; tone: 'error' | 'warning' | 'neutral';
}=>{
  if(execution.worker_outcome==='FAILED'||execution.status==='FAILED')return {label:'执行失败',tone:'error'};
  if(execution.status==='CANCELLED')return {label:'已取消',tone:'neutral'};
  if(execution.worker_outcome==='SUCCEEDED')return {label:'Worker 已完成（待验收）',tone:'warning'};
  if(execution.status==='PLANNED')return {label:'待执行（计划）',tone:'warning'};
  if(execution.status==='DRY_RUN')return {label:'Dry Run（演练）',tone:'neutral'};
  return {label:execution.status||'未知',tone:'neutral'};
};
function blockerDisplayClass(reason:string,execution?:StageAcceptanceDisplay):string {
  if(reason==='ARTIFACTS_REJECTED'||reason==='AGENT_RETRY_BUDGET_EXHAUSTED'||
    (reason==='WORKER_NOT_SUCCEEDED'&&(execution?.worker_outcome==='FAILED'||execution?.status==='FAILED')))return 'text-light-on-error-container';
  if(reason==='ARTIFACT_REVIEW_STATUS_UNKNOWN')return 'text-light-on-surface-variant';
  if(['WORKER_NOT_SUCCEEDED','NO_ARTIFACTS','ARTIFACTS_PENDING_REVIEW','NO_ACTIVE_AGENT_EXECUTION',
      'RETRY_DELAY_NOT_ELAPSED'].includes(reason))return 'text-on-warning-container';
  return 'text-light-on-surface-variant';
}
const workerLeaseLabel=(execution:AgentExecution)=>{
  if(execution.status==='CANCELLED')return '已由成员取消 · Worker 租约已撤销';
  if(execution.worker_outcome==='SUCCEEDED')return 'Worker 已回报成功 · 待业务验收';
  if(execution.worker_outcome==='FAILED')return 'Worker 已回报失败';
  if(!execution.worker_id||!execution.lease_expires_at)return '等待 Worker 领取';
  return new Date(execution.lease_expires_at).getTime()>Date.now()?'Worker 租约有效':'Worker 租约已过期';
};
// Prefer the immutable stage definition recorded with this Run over today's Workflow config.
function eventAcceptanceAudit(ev:RunEvent):StageAcceptanceAudit|null{
  const value=ev.stage_snapshot?.acceptance_audit;
  if(!value||typeof value!=='object')return null;
  return value as StageAcceptanceAudit;
}
function eventStageName(index:number,key:string){
  if(!selected.value)return stageName(key);
  const prior=selected.value.events.slice(0,index+1).reverse().find(ev=>ev.to_stage_key===key&&typeof ev.stage_snapshot?.name==='string');
  if(prior)return String(prior.stage_snapshot.name);
  const original=selected.value.workflow_snapshot.find(stage=>stage.key===key);
  return typeof original?.name==='string'?original.name:stageName(key);
}
function selectedStageName(){
  if(!selected.value)return '';
  for(let i=selected.value.events.length-1;i>=0;i--){
    const ev=selected.value.events[i];
    if(ev.to_stage_key===selected.value.current_stage_key&&typeof ev.stage_snapshot?.name==='string')
      return String(ev.stage_snapshot.name);
  }
  const original=selected.value.workflow_snapshot.find(stage=>stage.key===selected.value.current_stage_key);
  return typeof original?.name==='string'?original.name:stageName(selected.value.current_stage_key);
}
function eventTargetNodeType(ev:RunEvent){
  const stage=selected.value?.workflow_snapshot.find(item=>item.key===ev.to_stage_key);
  const config=stage?.node_config;
  if(!config||typeof config!=='object')return '节点类型未记录';
  const type=(config as Record<string,unknown>).node_type;
  const labels:Record<string,string>={AGENT:'Agent',MANUAL:'人工验收',SYSTEM:'系统',SCRIPT:'脚本',SUBWORKFLOW:'子流程'};
  return typeof type==='string'?(labels[type.toUpperCase()]||type):'节点类型未记录';
}
function eventDecisionLabel(ev:RunEvent){
  const audit=eventAcceptanceAudit(ev);
  const decision=audit?.stage_decision;
  const labels:Record<string,string>={
    READY_FOR_NEXT_STAGE:'验收通过 · 允许推进',
    REWORK_REQUIRED:'验收驳回 · 进入返工',
    WAITING_FOR_HUMAN:'等待人工确认',
    WAITING_FOR_HUMAN_ACCEPTANCE:'等待交付物审核',
    MANUAL_INTERVENTION_REQUIRED:'需要人工介入',
  };
  return typeof decision==='string'?(labels[decision]||decision):'历史事件未记录决策快照';
}
let listRequest = 0;
async function load(){
  const sequence = ++listRequest;
  if(!projectId.value)return;
  loading.value=true;error.value='';
  try{
    const qs=new URLSearchParams({limit:'50',offset:'0'});
    if(statusFilter.value)qs.set('status',statusFilter.value);
    if(stageFilter.value)qs.set('stage_key',stageFilter.value);
    if(runSearch.value.trim())qs.set('search',runSearch.value.trim());
    const interventionQs=new URLSearchParams({limit:'100',offset:'0'});
    if(interventionCategoryFilter.value)interventionQs.set('category',interventionCategoryFilter.value);
    if(stageFilter.value)interventionQs.set('stage_key',stageFilter.value);
    const [queue,recovery,s,l,q,assignees,metrics,feedback,workers,workerPerf,workflowObs,workflowQualityData]=await Promise.all([
      api<ExecutionQueue>(`/api/v1/projects/${projectId.value}/workflow-agent-executions/queue?limit=10`),
      api<{items:LeaseRecoveryItem[]}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions/recovery?limit=50`).catch(()=>({items:[]})),
      api<typeof summary.value & {project_id:string}>(`/api/v1/projects/${projectId.value}/workflow-runs/summary`),
      api<{items:RunItem[];total:number;has_more:boolean}>(`/api/v1/projects/${projectId.value}/workflow-runs?${qs.toString()}`),
      canReviewInterventions.value
        ? api<{items:InterventionItem[];total:number}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions/interventions?${interventionQs.toString()}`)
        : Promise.resolve({items:[],total:0}),
      canReviewInterventions.value
        ? api<{items:Array<{id:string;name:string;role:string}>}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions/intervention-assignees`)
        : Promise.resolve({items:[]}),
      canReviewInterventions.value
        ? api<typeof slaMetrics.value>(`/api/v1/projects/${projectId.value}/workflow-agent-executions/intervention-metrics`)
        : Promise.resolve(slaMetrics.value),
      canReviewInterventions.value
        ? api<{items:FeedbackItem[]}>(`/api/v1/projects/${projectId.value}/workflow-feedback-items`)
        : Promise.resolve({items:[]}),
      api<{items:WorkerInstance[]}>(`/api/v1/projects/${projectId.value}/workflow-workers/list`).catch(()=>({items:[]})),
      api<WorkerMetrics>(`/api/v1/projects/${projectId.value}/workflow-workers/metrics?days=${workerMetricsDays.value}`).catch(()=>workerMetrics.value),
      api<WorkflowObservability>(`/api/v1/projects/${projectId.value}/workflow-runs/observability?days=${workerMetricsDays.value}`).catch(()=>workflowObservability.value),
      api<WorkflowQuality>(`/api/v1/projects/${projectId.value}/workflow-runs/quality?days=${workerMetricsDays.value}`).catch(()=>workflowQuality.value)
    ]);
    if (sequence !== listRequest) return;
    summary.value=s;
    executionQueue.value=queue;
    await Promise.all([loadAudit(),loadWorkflowAlerts()]);
    if (sequence !== listRequest) return;
    leaseRecoveries.value=recovery.items||[];runs.value=l.items||[];runsTotal.value=l.total||0;runsHasMore.value=l.has_more||false;
    interventions.value=q.items||[];interventionsTotal.value=q.total||0;interventionAssignees.value=assignees.items||[];slaMetrics.value=metrics;feedbackItems.value=feedback.items||[];workerInstances.value=workers.items||[];workerMetrics.value=workerPerf;workflowObservability.value=workflowObs;workflowQuality.value=workflowQualityData;
    if(selected.value&&!runs.value.some(x=>x.id===selected.value?.id)){selected.value=null;selectedExecutions.value=[];selectedRunAuditEvents.value=[];selectedRunAuditMeta.value={total:0,has_more:false,offset:0};loadingMoreRunAudit.value=false;executionEvents.value={};executionEventMeta.value={};loadingExecutionEvents.value={};orchestrationDecision.value=null;}
    if (!appState.workflowExecutionTarget && !executionCenterLoading.value && !selected.value && runs.value.length && workspace.value === 'runs') void openRun(runs.value[0]);
  }catch(e){error.value=e instanceof Error?e.message:'加载 Workflow 执行数据失败';}
  finally{if(sequence===listRequest) loading.value=false;}
}
async function loadWorkflowAlerts(){
  if(!projectId.value||workflowAlertsLoading.value)return;
  workflowAlertsLoading.value=true;
  try{
    const qs=new URLSearchParams({limit:'100',offset:'0'});
    if(workflowAlertType.value)qs.set('alert_type',workflowAlertType.value);
    if(workflowAlertSeverity.value)qs.set('severity',workflowAlertSeverity.value);
    const result=await api<{items:WorkflowAlert[];total:number}>(`/api/v1/projects/${projectId.value}/workflow-alerts?${qs.toString()}`);
    workflowAlerts.value=result.items||[];workflowAlertsTotal.value=result.total||0;
  }catch(e){showToast(e instanceof Error?e.message:'加载运行告警失败','error');}
  finally{workflowAlertsLoading.value=false;}
}
function workflowAlertLabel(type:string){
  const labels:Record<string,string>={
    LEASE_EXPIRED:'执行租约过期',EXECUTION_TIMEOUT:'执行超时',
    HEARTBEAT_STALE:'执行租约心跳滞后',QUEUE_WAIT_LONG:'执行排队过久',
    LEASE_RECOVERY_REQUIRED:'等待确认旧 Runtime 已停止',
    WORKER_HEARTBEAT_STALE:'Worker 实例心跳滞后'
  };
  return labels[type]||type;
}
async function openWorkflowAlert(alert:WorkflowAlert){
  if(alert.workflow_run_id)await openQueueRun(alert.workflow_run_id);
}
async function loadAudit(){
  if(!projectId.value||auditLoading.value)return;
  auditLoading.value=true;
  try{
    const qs=new URLSearchParams({limit:'50',offset:'0'});
    if(auditWorkerFilter.value.trim())qs.set('worker_id',auditWorkerFilter.value.trim());
    if(auditEventFilter.value.trim())qs.set('event_type',auditEventFilter.value.trim());
    const result=await api<{items:AuditEvent[];total:number}>(`/api/v1/projects/${projectId.value}/workflow-audit-events?${qs.toString()}`);
    auditEvents.value=result.items||[];auditTotal.value=result.total||0;
  }catch(e){showToast(e instanceof Error?e.message:'加载审计记录失败','error');}
  finally{auditLoading.value=false;}
}
function auditEventLabel(event:AuditEvent){
  const labels:Record<string,string>={
    RUN_STARTED:'Workflow Run 已启动',RUN_BASELINED:'历史 Run 已纳入追踪',RUN_RESTARTED:'Workflow Run 已重新启动',STAGE_TRANSITIONED:'Workflow 阶段迁移',RUN_TERMINATED:'Workflow Run 已人工终止',
    TOKEN_ROTATED:'Worker Token 已轮换',REVOKED:'Worker 凭证已撤销',
    MAINTENANCE_ENABLED:'进入维护模式',MAINTENANCE_DISABLED:'退出维护模式',
    DRAINED:'Worker 已进入排空',RESUMED:'Worker 已恢复',
    'workflow.agent_execution.planned':'执行计划已创建',
    'workflow.agent_execution.orchestrator_planned':'Orchestrator 创建执行计划',
    'workflow.agent_execution.claimed':'Worker 领取执行',
    'workflow.agent_execution.heartbeat':'执行租约心跳',
    'workflow.agent_execution.succeeded':'Worker 回报成功',
    'workflow.agent_execution.failed':'Worker 回报失败',
    'workflow.agent_execution.retry_scheduled':'系统安排自动重试',
    'workflow.agent_execution.retry_created':'人工创建返工执行',
    'workflow.agent_execution.intervention_assigned':'指派异常处理责任人',
    'workflow.agent_execution.intervention_unassigned':'取消异常处理责任人指派',
    'workflow.agent_execution.context_accessed':'Worker 获取执行上下文',
    'workflow.agent_execution.cancelled':'执行已取消',
    'workflow.agent_execution.artifact_submitted':'Worker 提交交付物',
    'workflow.agent_execution.artifact_reviewed':'人工审核交付物'
  };
  return labels[event.event_type]||event.event_type;
}
function auditEventSummary(event:AuditEvent){
  const payload=event.payload||{};
  const parts:string[]=[];
  if(typeof payload.decision==='string')parts.push(payload.decision==='APPROVE'?'审核通过':payload.decision==='REJECT'?'审核驳回':payload.decision);
  if(typeof payload.from_stage_key==='string'||typeof payload.to_stage_key==='string')parts.push('阶段：'+String(payload.from_stage_key||'—')+' → '+String(payload.to_stage_key||'—'));
  if(typeof payload.sequence_no==='number')parts.push('阶段事件序号：'+payload.sequence_no);
  for(const key of ['reason','comment','summary'] as const){
    if(typeof payload[key]==='string'&&payload[key])parts.push(payload[key] as string);
  }
  if(typeof payload.assigned_to_member_id==='string'&&payload.assigned_to_member_id)parts.push('责任人：'+payload.assigned_to_member_id);
  if(typeof payload.outcome==='string'&&payload.outcome)parts.push('结果：'+payload.outcome);
  return parts.join(' · ');
}
async function registerWorker(){
  if(!projectId.value||!workerName.value.trim()||registeringWorker.value)return;
  registeringWorker.value=true;newlyIssuedWorkerToken.value='';
  try{
    const created=await api<WorkerInstance&{token:string}>(`/api/v1/projects/${projectId.value}/workflow-workers`,{
      method:'POST',body:JSON.stringify({name:workerName.value.trim(),max_concurrency:workerConcurrency.value})
    });
    workerName.value='';
    newlyIssuedWorkerToken.value=created.token;
    showToast('Worker 实例已注册。请立即复制并安全保存 Token；关闭后不会再次显示。','success');
    await load();
  }catch(e){showToast(e instanceof Error?e.message:'注册 Worker 失败','error');}
  finally{registeringWorker.value=false;}
}
async function workerLifecycleAction(worker:WorkerInstance,action:'drain'|'resume'|'rotate-token'|'revoke'|'maintenance'){
  if(workerActionId.value)return;
  const reason=action==='revoke'?'管理员在执行中心撤销凭证':action==='maintenance'?'管理员发起维护窗口':'';
  if(action==='revoke'&&!window.confirm('撤销后该 Worker Token 将立即失效；不会自动停止外部 Runtime。确定继续？'))return;
  if(action==='rotate-token'&&!window.confirm('轮换前必须完成排空并等待所有活动租约结束。旧 Token 将立即失效。确定继续？'))return;
  workerActionId.value=worker.id;
  try{
    const path=action==='maintenance'?'maintenance':action;
    const body=action==='drain'?{reason:'项目负责人在 Workflow 执行中心发起优雅排空'}:
      action==='revoke'?{reason}:action==='maintenance'?{enabled:true,reason}: {};
    const result=await api<any>(`/api/v1/workflow-workers/${worker.id}/${path}`,{method:'POST',body:JSON.stringify(body)});
    if(action==='rotate-token'){
      newlyIssuedWorkerToken.value=result.token||'';
      showToast('Token 已轮换。请更新 Worker 安全配置后再重新上线。','success');
    }else showToast(action==='drain'?'已请求 Worker 优雅排空':action==='resume'?'Worker 已恢复接收新任务':action==='revoke'?'Worker 凭证已撤销':'Worker 已进入维护状态','success');
    await load();
  }catch(e){showToast(e instanceof Error?e.message:'更新 Worker 状态失败','error');}
  finally{workerActionId.value='';}
}
async function confirmLeaseRecovery(item:LeaseRecoveryItem){
  if(!isManager.value||workerActionId.value)return;
  const reason=window.prompt('请确认已通过运维手段确认旧 Agent Runtime 已停止，并填写依据（至少 8 个字符）：');
  if(!reason||reason.trim().length<8)return;
  workerActionId.value=item.id;
  try{
    const result=await api<{status:string}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions/${item.id}/lease-recovery`,{
      method:'POST',body:JSON.stringify({action:'CONFIRM_RUNTIME_STOPPED',reason:reason.trim()})
    });
    showToast(result.status==='QUEUED'?'已确认旧 Runtime 停止，执行重新进入队列':'重试预算已耗尽，执行已转为失败待人工处理','success');
    await load();
  }catch(e){showToast(e instanceof Error?e.message:'租约恢复失败','error');}
  finally{workerActionId.value='';}
}
async function loadMoreRuns(){
  if(!projectId.value||!runsHasMore.value||loadingMoreRuns.value)return;
  loadingMoreRuns.value=true;
  try{
    const offset=runs.value.length;
    const qs=new URLSearchParams({limit:'50',offset:String(offset)});
    if(statusFilter.value)qs.set('status',statusFilter.value);
    if(stageFilter.value)qs.set('stage_key',stageFilter.value);
    if(runSearch.value.trim())qs.set('search',runSearch.value.trim());
    const page=await api<{items:RunItem[];has_more:boolean}>(`/api/v1/projects/${projectId.value}/workflow-runs?${qs.toString()}`);
    runs.value=[...runs.value,...(page.items||[])];runsHasMore.value=page.has_more;
  }catch(e){showToast(e instanceof Error?e.message:'加载更多执行实例失败','error');}
  finally{loadingMoreRuns.value=false;}
}
async function loadOlderEvents(){
  if(!selected.value||!selected.value.events_has_more||selected.value.events_before_sequence===null||loadingOlderEvents.value)return;
  loadingOlderEvents.value=true;
  try{
    const page=await api<{items:RunEvent[];has_more:boolean;before_sequence:number|null}>(`/api/v1/projects/${projectId.value}/workflow-runs/${selected.value.id}/events?before_sequence=${selected.value.events_before_sequence}&limit=50`);
    selected.value={...selected.value,events:[...page.items,...selected.value.events],
      events_has_more:page.has_more,events_before_sequence:page.before_sequence};
  }catch(e){showToast(e instanceof Error?e.message:'加载更早的执行事件失败','error');}
  finally{loadingOlderEvents.value=false;}
}
async function terminateRun(){
  if(!selected.value||selected.value.status!=='ACTIVE'||!isManager.value||terminating.value)return;
  if(!terminationReason.value.trim()){
    showToast('请填写终止原因','error');
    return;
  }
  terminating.value=true;
  try{
    await api<{id:string;status:'CANCELLED'}>(`/api/v1/projects/${projectId.value}/workflow-runs/${selected.value.id}/terminate`,{
      method:'POST',body:JSON.stringify({reason:terminationReason.value.trim()})
    });
    const runId=selected.value.id;
    terminationReason.value='';
    showToast('Workflow Run 已人工终止，审计事件已记录','success');
    await load();
    const item=runs.value.find(run=>run.id===runId);
    if(item)await openRun(item);
  }catch(e){showToast(e instanceof Error?e.message:'终止 Workflow Run 失败','error');}
  finally{terminating.value=false;}
}
async function restartRun(){
  if(!projectId.value||!selected.value||selected.value.status==='ACTIVE'||!isManager.value||restarting.value)return;
  const reason=restartReason.value.trim();
  if(!reason){showToast('请填写重新执行原因','error');return;}
  if(!restartIdempotencyKey.value){
    restartIdempotencyKey.value=globalThis.crypto?.randomUUID?.()||('restart-'+selected.value.id+'-'+Date.now());
  }
  restarting.value=true;
  try{
    const result=await api<{id:string;status:string;created:boolean;idempotent_replay:boolean}>(
      `/api/v1/projects/${projectId.value}/workflow-runs/${selected.value.id}/restart`,
      {method:'POST',body:JSON.stringify({reason,idempotency_key:restartIdempotencyKey.value})}
    );
    restartReason.value='';
    restartIdempotencyKey.value='';
    showToast(result.created?'已创建新的 Workflow Run，原执行轨迹完整保留':'已恢复此前创建的重启 Run','success');
    await load();
    const item=runs.value.find(run=>run.id===result.id);
    if(item)await openRun(item);
  }catch(e){showToast(e instanceof Error?e.message:'重新启动 Workflow Run 失败，请检查执行实例状态后重试','error');}
  finally{restarting.value=false;}
}
async function reviewAgentArtifact(execution:AgentExecution,artifact:Record<string,unknown>,decision:'APPROVE'|'REJECT'){
  if(!projectId.value||reviewingArtifactId.value)return;
  const comment=artifactReviewComment.value.trim();
  if(decision==='REJECT'&&!comment){
    showToast('驳回交付物必须填写原因','error');
    return;
  }
  reviewingArtifactId.value=String(artifact.id||'');
  try{
    await api('/api/v1/projects/'+projectId.value+'/workflow-agent-executions/'+execution.id+'/artifacts/'+artifact.id+'/review',{
      method:'POST',body:JSON.stringify({decision,comment})
    });
    artifactReviewComment.value='';
    showToast(decision==='APPROVE'?'交付物已验收':'交付物已驳回','success');
    const run=runs.value.find(item=>item.id===selected.value?.id);
    if(run)await openRun(run);
  }catch(e){showToast(e instanceof Error?e.message:'审核 Agent 交付物失败','error');}
  finally{reviewingArtifactId.value='';}
}
async function advanceWorkflowRun(){
  if(!projectId.value||!selected.value||!orchestrationDecision.value||advancingWorkflow.value)return;
  const decision=orchestrationDecision.value;
  const humanManualAction=decision.decision==='WAITING_FOR_HUMAN'&&decision.current_node_type==='MANUAL';
  if((decision.decision!=='READY_FOR_NEXT_STAGE'&&!humanManualAction)||!decision.next_stage_key)return;
  if(!humanManualAction&&!['MANUAL','SYSTEM'].includes(decision.next_node_type))return;
  advancingWorkflow.value=true;
  try{
    await api(`/api/v1/projects/${projectId.value}/workflow-runs/${selected.value.id}/advance`,{
      method:'POST',body:JSON.stringify({expected_current_stage_key:selected.value.current_stage_key})
    });
    showToast('Workflow 已通过治理检查并推进到下一阶段','success');
    const currentRun=runs.value.find(item=>item.id===selected.value?.id);
    if(currentRun)await openRun(currentRun);
    await load();
  }catch(e){showToast(e instanceof Error?e.message:'Workflow 自动推进失败，请刷新后重试','error');}
  finally{advancingWorkflow.value=false;}
}
async function cancelAgentExecution(execution:AgentExecution){
  if(!projectId.value||cancellingExecutionId.value||execution.status!=='PLANNED'||execution.worker_outcome)return;
  const reason=executionCancellationReason.value.trim();
  if(!reason){showToast('请填写取消原因','error');return;}
  cancellingExecutionId.value=execution.id;
  try{
    await api(`/api/v1/projects/${projectId.value}/workflow-agent-executions/${execution.id}/cancel`,{
      method:'POST',body:JSON.stringify({reason})
    });
    executionCancellationReason.value='';
    showToast('已取消该 Agent 执行并撤销 Worker 租约','success');
    const run=runs.value.find(item=>item.id===selected.value?.id);
    if(run)await openRun(run);
  }catch(e){showToast(e instanceof Error?e.message:'取消 Agent 执行失败','error');}
  finally{cancellingExecutionId.value='';}
}
async function controlExecutionDispatch(item:{id:string},action:'PAUSE'|'RESUME'|'SET_PRIORITY'){
  if(!projectId.value||dispatchingExecutionId.value)return;
  const payload:Record<string,unknown>={action};
  if(action==='PAUSE'){
    const reason=(window.prompt('暂停原因（必填）')||'').trim();
    if(!reason)return;
    if(reason.length>500){showToast('暂停原因不能超过 500 个字符','error');return;}
    payload.reason=reason;
  }
  if(action==='SET_PRIORITY'){
    const value=window.prompt('设置派发优先级（-100 到 100，数值越大越优先）','0');
    if(value===null)return;
    const priority=Number(value);
    if(!Number.isInteger(priority)||priority < -100||priority > 100){
      showToast('优先级必须是 -100 到 100 的整数','error');return;
    }
    payload.priority=priority;
  }
  dispatchingExecutionId.value=item.id;
  try{
    await api(`/api/v1/projects/${projectId.value}/workflow-agent-executions/${item.id}/dispatch-control`,{
      method:'POST',body:JSON.stringify(payload)
    });
    showToast(action==='PAUSE'?'执行已暂停派发':action==='RESUME'?'执行已恢复派发':'执行优先级已更新','success');
    await load();
    if(selected.value){
      const current=runs.value.find(run=>run.id===selected.value?.id);
      if(current)await openRun(current);
    }
  }catch(e){showToast(e instanceof Error?e.message:'更新执行调度状态失败','error');}
  finally{dispatchingExecutionId.value='';}
}
async function retryAgentExecution(execution:AgentExecution){
  if(!projectId.value||retryingExecutionId.value||!execution.id||execution.superseded_by_execution_id)return;
  const reason=interventionReason.value.trim();
  if(!reason){showToast('请填写人工重新执行的原因','error');return;}
  retryingExecutionId.value=execution.id;
  try{
    await api<{execution:AgentExecution}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions/${execution.id}/retry`,{
      method:'POST',body:JSON.stringify({reason})
    });
    interventionReason.value='';
    const isRework=!!execution.artifacts?.some(item=>item.review_status==='REJECTED');
    showToast(isRework?'已创建 Agent 返工执行，历史驳回意见和交付物已保留':'已创建 Worker 失败重试执行，旧执行记录已保留','success');
    const run=runs.value.find(item=>item.id===selected.value?.id);
    if(run)await openRun(run);
  }catch(e){showToast(e instanceof Error?e.message:'创建 Agent 返工执行失败','error');}
  finally{retryingExecutionId.value='';}
}
function executionEventLabel(event:AgentExecutionEvent){
  const labels:Record<string,string>={
    'workflow.agent_execution.planned':'执行计划已创建',
    'workflow.agent_execution.orchestrator_planned':'Orchestrator 创建执行计划',
    'workflow.agent_execution.claimed':'Worker 已领取',
    'workflow.agent_execution.heartbeat':'Worker 心跳',
    'workflow.agent_execution.succeeded':'Worker 回报成功',
    'workflow.agent_execution.failed':'Worker 回报失败',
    'workflow.agent_execution.retry_scheduled':'系统安排自动重试',
    'workflow.agent_execution.retry_created':'负责人创建人工返工',
    'workflow.agent_execution.artifact_submitted':'Worker 提交交付物',
    'workflow.agent_execution.artifact_reviewed':'人工审核交付物',
    'workflow.agent_execution.intervention_assigned':'指派异常处理责任人',
    'workflow.agent_execution.intervention_unassigned':'取消异常处理责任人指派',
    'workflow.agent_execution.context_accessed':'Worker 获取执行上下文',
    'workflow.agent_execution.cancelled':'执行已取消'
  };
  return labels[event.event_type]||event.event_type;
}
function executionEventSignature(event:{event_type:string;actor_type:string;actor_member_id?:string|null;worker_id?:string|null;created_at:string;payload?:Record<string,unknown>}){
  return [event.event_type,event.created_at,event.actor_type,event.actor_member_id||'',event.worker_id||'',JSON.stringify(event.payload||{})].join('|');
}
function executionEventDescription(event:AgentExecutionEvent){
  const p=event.payload||{};
  const parts:string[]=[];
  if(typeof p.decision==='string')parts.push(p.decision==='APPROVE'?'审核通过':p.decision==='REJECT'?'审核驳回':p.decision);
  if(typeof p.reason==='string'&&p.reason)parts.push(p.reason);
  if(typeof p.comment==='string'&&p.comment)parts.push(p.comment);
  if(typeof p.assigned_to_member_id==='string'&&p.assigned_to_member_id)parts.push('责任人：'+p.assigned_to_member_id);
  if(typeof p.summary==='string'&&p.summary)parts.push(p.summary);
  if(typeof p.outcome==='string')parts.push('结果：'+p.outcome);
  return parts.join(' · ');
}
function executionTimeline(execution:AgentExecution){
  type TimelineItem={key:string;time:string;title:string;actor:string;description:string;kind:'execution'|'event'|'artifact'};
  const items:TimelineItem[]=[{
    key:'execution-created:'+execution.id,
    time:execution.created_at,
    title:'执行记录已创建（PLANNED 不代表 Agent 已运行）',
    actor:'系统 / Orchestrator',
    description:'执行计划进入队列；是否实际执行须以 Worker 领取及后续事件为准。',
    kind:'execution'
  }];
  (executionEvents.value[execution.id]||[]).forEach(event=>{
    items.push({
      key:'event:'+execution.id+':'+executionEventSignature(event),
      time:event.created_at,
      title:executionEventLabel(event),
      actor:event.actor_type==='WORKER'?'Worker '+(event.worker_id||'未知'):(event.actor_member_id?'成员 '+event.actor_member_id:'成员 / 系统'),
      description:executionEventDescription(event),
      kind:'event'
    });
  });
  const executionEventKeys=new Set((executionEvents.value[execution.id]||[]).map(executionEventSignature));
  selectedRunAuditEvents.value.filter(event=>event.execution_id===execution.id&&!executionEventKeys.has(executionEventSignature(event))).forEach(event=>{
    items.push({
      key:'audit:'+execution.id+':'+executionEventSignature(event),
      time:event.created_at,
      title:auditEventLabel(event),
      actor:event.actor_type==='WORKER'?'Worker '+(event.worker_id||'未知'):(event.actor_member_id?'成员 '+event.actor_member_id:'成员 / 系统'),
      description:auditEventSummary(event),
      kind:'event'
    });
  });
  (execution.artifacts||[]).forEach((artifact,index)=>{
    const title=typeof artifact.title==='string'?artifact.title:'未命名交付物';
    const artifactId=String(artifact.id||index);
    if(typeof artifact.created_at==='string'){
      items.push({
        key:'artifact-created:'+artifactId,
        time:artifact.created_at,
        title:'Artifact 已提交：'+title,
        actor:'Artifact 记录（来源主体未单独记录）',
        description:typeof artifact.artifact_type==='string'?'类型：'+artifact.artifact_type:'',
        kind:'artifact'
      });
    }
    if(typeof artifact.reviewed_at==='string'){
      const status=artifact.review_status==='APPROVED'?'人工审核通过':artifact.review_status==='REJECTED'?'人工审核驳回':'审核状态：'+String(artifact.review_status||'未知');
      items.push({
        key:'artifact-reviewed:'+artifactId,
        time:artifact.reviewed_at,
        title:status+'：'+title,
        actor:typeof artifact.reviewed_by_member_id==='string'?'成员 '+artifact.reviewed_by_member_id:'审核成员未记录',
        description:typeof artifact.review_comment==='string'?artifact.review_comment:'',
        kind:'artifact'
      });
    }
  });
  return items.sort((a,b)=>{const delta=new Date(a.time).getTime()-new Date(b.time).getTime();return Number.isNaN(delta)||delta===0?a.key.localeCompare(b.key):delta;});
}

async function assignIntervention(item:InterventionItem){
  if(!projectId.value||assigningExecutionId.value)return;
  assigningExecutionId.value=item.execution_id;
  try{
    const result=await api<{assignee_name:string|null;assigned_to_member_id:string|null}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions/${item.execution_id}/assignment`,{
      method:'POST',body:JSON.stringify({assigned_to_member_id:item.assigned_to_member_id||null})
    });
    showToast(result.assigned_to_member_id?'异常处理责任人已更新':'已取消异常责任人指派','success');
    await load();
  }catch(e){showToast(e instanceof Error?e.message:'指派异常处理责任人失败','error');}
  finally{assigningExecutionId.value='';}
}
async function updateInterventionLifecycle(item:InterventionItem,status:'IN_PROGRESS'|'RESOLVED'){
  if(!projectId.value||assigningExecutionId.value)return;
  const note=status==='RESOLVED'?(window.prompt('异常解决说明（必填）')||'').trim():'';
  const rootCauseCategory=status==='RESOLVED'?(window.prompt('根因类别：REQUIREMENT / DESIGN / DEVELOPMENT / TESTING / DEPLOYMENT / ENVIRONMENT / AGENT_RUNTIME / PROCESS / OTHER')||'').trim().toUpperCase():'';
  const rootCauseNote=status==='RESOLVED'?(window.prompt('根因分析（必填）')||'').trim():'';
  const correctiveAction=status==='RESOLVED'?(window.prompt('纠正措施（必填）')||'').trim():'';
  const verificationEvidence=status==='RESOLVED'?(window.prompt('验证证据（必填）：测试报告、CI 链接、Commit 或人工复核记录')||'').trim():'';
  const feedbackStageKey=status==='RESOLVED'?(window.prompt('需要回溯的 SDLC 阶段 Key（可留空）')||'').trim():'';
  if(status==='RESOLVED'&&(!note||!rootCauseCategory||!rootCauseNote||!correctiveAction||!verificationEvidence))return;
  assigningExecutionId.value=item.execution_id;
  try{
    await api('/api/v1/projects/'+projectId.value+'/workflow-agent-executions/'+item.execution_id+'/intervention-lifecycle',{
      method:'POST',body:JSON.stringify({status,note,root_cause_category:rootCauseCategory,root_cause_note:rootCauseNote,corrective_action:correctiveAction,verification_evidence:verificationEvidence,feedback_stage_key:feedbackStageKey})
    });
    showToast(status==='RESOLVED'?'异常已标记为解决':'已确认接单，异常进入处理中','success');
    await load();
  }catch(e){showToast(e instanceof Error?e.message:'更新异常处理状态失败','error');}
  finally{assigningExecutionId.value='';}
}
async function updateFeedbackItem(item:FeedbackItem,event:Event){
  if(!projectId.value||updatingFeedbackId.value)return;
  const target=event.target as HTMLSelectElement;
  const [status,assigned]=target.value.split('|');
  updatingFeedbackId.value=item.id;
  try{
    await api(`/api/v1/projects/${projectId.value}/workflow-feedback-items/${item.id}`,{
      method:'PATCH',body:JSON.stringify({status,assigned_to_member_id:assigned||null})
    });
    showToast('SDLC 回溯事项已更新','success');
    await load();
  }catch(e){showToast(e instanceof Error?e.message:'更新回溯事项失败','error');}
  finally{updatingFeedbackId.value='';}
}
function tapdStatusLabel(status:string){
  return ({NOT_CONFIGURED:'未配置',PENDING:'待同步',IN_PROGRESS:'同步中',RETRY:'等待重试',SYNCED:'已同步',DEAD:'同步失败'} as Record<string,string>)[status]||status;
}
async function syncFeedbackToTapd(item:FeedbackItem){
  if(!projectId.value||tapdSyncingId.value)return;
  tapdSyncingId.value=item.id;
  try{
    const result=await api<{tapd_sync_status:string;queued?:boolean;tapd_bug_id?:string}>(
      `/api/v1/projects/${projectId.value}/workflow-feedback-items/${item.id}/tapd-sync`,
      {method:'POST'}
    );
    showToast(result.tapd_sync_status==='SYNCED'?'该回溯事项已同步到 TAPD':'已加入 TAPD 同步队列，后台 Worker 将处理','success');
    await load();
  }catch(e){showToast(e instanceof Error?e.message:'加入 TAPD 同步队列失败','error');}
  finally{tapdSyncingId.value='';}
}
async function openIntervention(item:InterventionItem){
  const run:RunItem={
    id:item.workflow_run_id,task_id:item.task_id,task_title:item.task_title,
    requirement_id:item.requirement_id,requirement_title:item.requirement_title,
    status:'ACTIVE',current_stage_key:item.current_stage_key,
    started_at:item.created_at,updated_at:item.run_updated_at,completed_at:null
  };
  await openRun(run);
}
async function openQueueRun(runId:string){
  const existing=runs.value.find(run=>run.id===runId);
  if(existing){await openRun(existing);return;}
  try{
    const detail=await api<RunDetail>(`/api/v1/projects/${projectId.value}/workflow-runs/${runId}`);
    await openRun(detail);
  }catch(e){showToast(e instanceof Error?e.message:'无法打开队列关联的 Workflow Run','error');}
}
async function loadGitLabIntegration(){
  if(!projectId.value)return;
  gitlabIntegrationLoading.value=true;
  try{
    const result=await api<Partial<GitLabIntegrationState>>('/api/v1/projects/'+projectId.value+'/gitlab-integration');
    gitlabIntegration.value={...gitlabIntegration.value,...result};
  }catch(e){showToast(e instanceof Error?e.message:'读取 GitLab 配置失败','error');}
  finally{gitlabIntegrationLoading.value=false;}
}
async function saveGitLabIntegration(){
  if(!projectId.value)return;
  savingGitlabIntegration.value=true;
  try{
    await api('/api/v1/projects/'+projectId.value+'/gitlab-integration',{method:'PUT',body:JSON.stringify({
      base_url:gitlabIntegration.value.base_url,gitlab_project_id:gitlabIntegration.value.gitlab_project_id,
      token_secret_ref:gitlabIntegration.value.token_secret_ref,enabled:gitlabIntegration.value.enabled
    })});
    showToast('GitLab 项目连接配置已保存','success');
    await loadGitLabIntegration();
  }catch(e){showToast(e instanceof Error?e.message:'保存 GitLab 配置失败','error');}
  finally{savingGitlabIntegration.value=false;}
}
async function loadArtifactEngineeringEvidence(artifactId:string){
  if(!projectId.value||!artifactId)return;
  try{
    const result=await api<EngineeringEvidenceHistory>('/api/v1/projects/'+projectId.value+'/artifacts/'+artifactId+'/engineering-evidence');
    engineeringEvidenceByArtifact.value={...engineeringEvidenceByArtifact.value,[artifactId]:result};
  }catch{/* Legacy Artifacts may not have synchronized evidence. */}
}
async function syncGitLabEvidence(artifactId:string){
  if(!projectId.value||!artifactId||syncingGitlabArtifactId.value)return;
  syncingGitlabArtifactId.value=artifactId;
  try{
    const result=await api<{sync_status:'SUCCEEDED'|'FAILED';error_code?:string}>('/api/v1/projects/'+projectId.value+'/artifacts/'+artifactId+'/engineering-evidence/sync',{method:'POST'});
    await loadArtifactEngineeringEvidence(artifactId);
    if(result.sync_status==='SUCCEEDED')showToast('已从 GitLab 同步研发证据快照','success');
    else showToast('GitLab 同步失败：'+(result.error_code||'未知错误'),'error');
  }catch(e){showToast(e instanceof Error?e.message:'GitLab 证据同步失败','error');}
  finally{syncingGitlabArtifactId.value='';}
}
let requestIndex = 0;
async function openRun(run:RunItem){
  const request = ++requestIndex;
  const project = projectId.value;
  workspace.value = 'runs';
  const runId=run.id;
  loadingExecutions.value=true;
  executionCenterLoading.value=true;
  try{
    sdlcTraceLoading.value=true;
    const [detail,firstExecutions,decision,runAudit,trace,center]=await Promise.all([
      api<RunDetail>(`/api/v1/projects/${projectId.value}/workflow-runs/${runId}`),
      api<{items:AgentExecution[];total:number;has_more:boolean}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions?workflow_run_id=${encodeURIComponent(runId)}&limit=100&offset=0`),
      api<Record<string,any>>(`/api/v1/projects/${projectId.value}/workflow-runs/${runId}/orchestration`),
      api<{items:AuditEvent[];total?:number}>(`/api/v1/projects/${projectId.value}/workflow-audit-events?workflow_run_id=${encodeURIComponent(runId)}&limit=100&offset=0`).catch(()=>({items:[],total:0})),
      api<SdlcTrace>(`/api/v1/projects/${projectId.value}/workflow-runs/${runId}/trace`).catch(()=>null),
      api<ExecutionCenterModel>(`/api/v1/projects/${projectId.value}/workflow-runs/${runId}/execution-center`).catch(()=>null)
    ]);
    const allExecutions=[...(firstExecutions.items||[])];
    let executionOffset=allExecutions.length;
    while(firstExecutions.has_more){
      const page=await api<{items:AgentExecution[];has_more:boolean}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions?workflow_run_id=${encodeURIComponent(runId)}&limit=100&offset=${executionOffset}`);
      allExecutions.push(...(page.items||[]));
      executionOffset+=page.items?.length||0;
      if(!page.has_more||!page.items?.length)break;
    }
    if (request !== requestIndex || project !== projectId.value) return;
    focusedStep.value = '';
    const entry = runs.value.find(item => item.id === runId);
    if (entry) {
      entry.status = detail.status;
      entry.current_stage_key = detail.current_stage_key;
      entry.updated_at = detail.updated_at;
    }
    selected.value=detail;
    executionCenter.value=center;
    executionCenterLoading.value=false;
    sdlcTrace.value=trace;
    sdlcTraceLoading.value=false;
    engineeringEvidenceByArtifact.value={};
    if(trace){
      void loadGitLabIntegration();
      for(const artifactId of [...new Set(trace.artifacts.map(item=>item.artifact_id))])void loadArtifactEngineeringEvidence(artifactId);
    }
    selectedExecutions.value=allExecutions;
    taskHistoryExecutions.value=[];
    loadingTaskHistory.value=true;
    try{
      const firstTaskPage=await api<{items:AgentExecution[];has_more:boolean;total:number}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions?task_id=${encodeURIComponent(run.task_id)}&limit=100&offset=0`);
      const taskExecutions=[...(firstTaskPage.items||[])];
      let taskOffset=taskExecutions.length;
      let taskHasMore=firstTaskPage.has_more;
      while(taskHasMore){
        const page=await api<{items:AgentExecution[];has_more:boolean}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions?task_id=${encodeURIComponent(run.task_id)}&limit=100&offset=${taskOffset}`);
        taskExecutions.push(...(page.items||[]));
        taskOffset+=page.items?.length||0;
        taskHasMore=!!page.has_more&&!!page.items?.length;
      }
      taskHistoryExecutions.value=taskExecutions;
    }catch(e){
      taskHistoryExecutions.value=allExecutions;
      showToast(e instanceof Error?e.message:'加载 Task 全部执行历史失败','error');
    }finally{loadingTaskHistory.value=false;}
    selectedRunAuditEvents.value=runAudit.items||[];
    selectedRunAuditMeta.value={total:runAudit.total??(runAudit.items||[]).length,has_more:(runAudit.total??(runAudit.items||[]).length)>(runAudit.items||[]).length,offset:(runAudit.items||[]).length};
    executionEvents.value={};
    const eventResults=await Promise.all(allExecutions.map(async execution=>{
      const response=await api<{items:AgentExecutionEvent[];total:number;has_more:boolean;offset:number}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions/${execution.id}/events?limit=30&offset=0`).catch(()=>({items:[],total:0,has_more:false,offset:0}));
      return {id:execution.id,response};
    }));
    executionEvents.value=Object.fromEntries(eventResults.map(({id,response})=>[id,response.items||[]]));
    executionEventMeta.value=Object.fromEntries(eventResults.map(({id,response})=>[id,{total:response.total||0,has_more:!!response.has_more,offset:(response.offset||0)+(response.items||[]).length}]));
    loadingExecutionEvents.value={};
    orchestrationDecision.value=decision;
  }catch(e){showToast(e instanceof Error?e.message:'加载执行轨迹失败','error');}
  finally{if(request === requestIndex){loadingExecutions.value=false;executionCenterLoading.value=false;}}
}
async function reviewRuntimeArtifact(artifact:any, decision:'APPROVED'|'REJECTED'){
  if(!projectId.value||!selected.value||!artifact?.id)return;
  const revision=executionCenter.value?.artifact_revisions.find(item=>item.artifact_id===artifact.id);
  if(!revision){showToast('该 Artifact 尚无 Runtime Revision，暂不能在执行中心审核。','error');return;}
  const comment=decision==='REJECTED'?window.prompt('请输入驳回原因','')||'':'';
  if(decision==='REJECTED'&&!comment.trim())return;
  try{await api('/api/v1/projects/'+projectId.value+'/workflow-runs/'+selected.value.id+'/artifacts/review',{method:'POST',body:JSON.stringify({artifact_id:artifact.id,artifact_revision_id:revision.id,decision,comment,idempotency_key:'web2-review-'+artifact.id+'-'+revision.id+'-'+decision+'-'+Date.now()})});
    showToast(decision==='APPROVED'?'Artifact 已审核通过':'Artifact 已驳回','success'); await openRun(runs.value.find(item=>item.id===selected.value?.id)||selected.value as any);
  }catch(e){showToast(e instanceof Error?e.message:'Artifact 审核失败','error');}
}
async function decideRuntimeGate(gate:any, decision:'APPROVED'|'REJECTED'){
  if(!projectId.value||!selected.value)return;
  const comment=decision==='REJECTED'?window.prompt('请输入 Gate 驳回原因','')||'':''; if(decision==='REJECTED'&&!comment.trim())return;
  try{await api('/api/v1/projects/'+projectId.value+'/workflow-runs/'+selected.value.id+'/gates/'+gate.id+'/decision',{method:'POST',body:JSON.stringify({decision,comment,idempotency_key:'web2-gate-'+gate.id+'-'+decision+'-'+Date.now()})});
    showToast(decision==='APPROVED'?'Gate 已批准':'Gate 已驳回并进入配置的返工路径','success'); await openRun(runs.value.find(item=>item.id===selected.value?.id)||selected.value as any);
  }catch(e){showToast(e instanceof Error?e.message:'Gate 决策失败','error');}
}
async function executeRuntimeStep(stepId: string, kind: 'system'|'agent') {
  const run = runs.value.find(item => item.id === selected.value?.id);
  if (!run) return;
  try {
    await api(`/api/v1/projects/${projectId.value}/workflow-runs/${run.id}/steps/${stepId}/${kind}-execution`, {method:'POST'});
    await openRun(run);
    await load();
  } catch (error) {
    showToast(error instanceof Error ? error.message : '系统步骤执行失败', 'error');
  }
}

const confirmingHumanStage = ref(false);
async function confirmHumanStage(kind: 'start'|'complete', id:string) {
  const project = projectId.value;
  const run = selected.value;
  if (!project || !run || confirmingHumanStage.value) return;
  const stage = executionCenter.value?.workflow_run.current_stage_key;
  confirmingHumanStage.value = true;
  try {
    const url = `/api/v1/projects/${project}/workflow-runs/${run.id}`;
    if (kind === 'start') {
      await api(`${url}/steps/${id}/human-execution`, {method:'POST',
        body: JSON.stringify({actor_member_id:appState.me?.id||'',idempotency_key:'web2-human-'+id})});
    } else {
      await api(`${url}/human-executions/${id}/complete`, {method:'POST'});
    }
    if (projectId.value !== project || selected.value?.id !== run.id) return;
    await openRun(runs.value.find(item=>item.id===run.id)||run);
    const center = executionCenter.value;
    if (projectId.value !== project || center?.workflow_run.id !== run.id) return;
    const step = center.steps.find(item => item.id === center.workflow_run.current_step_instance_id);
    if (step) focusedStep.value = step.id;
    const moved = kind === 'complete' && step && step.step_key !== stage;
    const message = moved ? `人工阶段已确认完成，当前步骤：${step.definition.name || step.step_key}`
      : kind==='start' ? '人工阶段开始已记录（未启动 Agent）' : '人工阶段完成已记录';
    showToast(message,'success');
  } catch(e) {
    showToast(e instanceof Error ? e.message : '人工阶段确认失败','error');
  } finally {
    confirmingHumanStage.value = false;
  }
}
const currentRuntimeStep = computed(() => executionCenter.value?.steps.find(
  step => step.id === executionCenter.value?.workflow_run.current_step_instance_id));
const awaitingTerminalCheckpoint = computed(() => {
  const run = executionCenter.value?.workflow_run;
  const step = currentRuntimeStep.value;
  return run?.version_number != null && run.status === 'ACTIVE' && step?.status === 'READY' &&
    step.definition.node_type === 'SYSTEM' && !step.definition.next_keys?.length && !step.definition.node_config?.gate?.enabled;
});
const hasRecordedTaskArtifact = computed(() => executionCenter.value?.timeline.some(
  item => item.kind === 'TASK_ARTIFACT_SUBMITTED' || item.kind === 'TASK_ARTIFACT_REVIEWED'));
const integrityLabels:Record<string,string>={TRUSTED:'可信 TRUSTED',MISMATCH:'快照不匹配 MISMATCH',UNVERIFIED:'未校验 UNVERIFIED'};
const finalizingDelivery = ref(false);
// Bind both the last write and each read to the exact identity and resource.
const recoveryKey = computed(()=>JSON.stringify([appState.authSessionSeq,appState.projectSelectionSeq,
  appState.me?.id,projectId.value,selected.value?.project_id,selected.value?.task_id,selected.value?.id]));
const deliveryError = ref<{last:string;current:string;canSubmit:boolean}|null>(null);
const recheckingDelivery = ref(false);
let deliveryEpoch=0;
watch(recoveryKey,()=>{
  deliveryEpoch++;deliveryError.value=null;recheckingDelivery.value=false;finalizingDelivery.value=false;
},{flush:'sync'});
async function recheckRunDelivery(){
  const previous=deliveryError.value, run=selected.value, project=projectId.value;
  if(!previous||recheckingDelivery.value||!run||!project||runEvidenceIssue(run)) return;
  const epoch=deliveryEpoch, request=requestIndex;
  const current=()=>epoch===deliveryEpoch && request===requestIndex && deliveryError.value===previous;
  recheckingDelivery.value=true;previous.canSubmit=false;
  try {
    const p=await api<Preflight>(`/api/v1/projects/${encodeURIComponent(project)}/workflow-runs/${encodeURIComponent(run.id)}/delivery-preflight`,{method:'GET',cache:'no-store'});
    if(!current()) return;
    if(p?.project_id!==project || p?.task?.id!==run.task_id || p?.execution?.run_id!==run.id || p?.requirement?.id!==run.requirement_id) {
      previous.current='响应与此任务或 Run 不符，当前结果仍未核实。';return;
    }
    if(typeof p.reviewer_authorized!=='boolean' || typeof p.execution.is_current!=='boolean'){
      previous.current='预检响应缺少有效的权限或运行状态，当前结果仍未核实。';return;
    }
    const receipt=signedReceipt(p);
    previous.current=receipt ? `已核实本 Run 的正式交付记录（制品 v${receipt.artifact_version_number}）。`
      : !p.reviewer_authorized ? '当前账号不能核验交付门禁。'
      : p.assessment==='NO_KNOWN_BLOCKER' ? '当前预检未发现阻塞；未查到本 Run 的正式交付记录。'
      : (reasonText[p.reason||'']||'暂不能核实此 Run 的交付条件')+'；未确认本 Run 正式交付。';
    previous.canSubmit=!receipt&&p.reviewer_authorized&&p.execution.is_current&&p.assessment==='NO_KNOWN_BLOCKER'&&p.task.status!=='DONE';
  } catch {
    if(current()) previous.current='本次只读核对失败，当前交付结果仍未核实。';
  } finally {if(epoch===deliveryEpoch) recheckingDelivery.value=false;}
}
// The command exposes its legacy HTTP detail, not DeliveryBlock.code. Never infer its
// historical cause from a subsequent GET, nor display arbitrary server-provided text.
function lastDeliveryRejection(error:ApiError):string {
  let cause='具体原因未核实';
  if(error.status===409) {
    const d=error.detail;
    const obj=d && typeof d==='object' && !Array.isArray(d) ? d as Record<string,unknown> : undefined;
    const message=typeof d==='string'?d:obj?.message;
    if(typeof message==='string'){
      const exact=new Map([
        ['The latest Task artifact version must be submitted for this Run and human-approved','当时未满足本 Run 最新制品的提交及人工审核条件'],
        ['Artifact quality gate failed; task delivery is blocked','当时制品未满足质量门禁'],
        ['Required artifact types are missing or failed quality checks; approval is blocked','当时规定类型的制品缺失或未满足质量要求'],
        ['Project artifact quality gate blocks workflow stage transition','当时未满足完成阶段的制品质量门禁'],
        ['Task cannot reach DONE/acceptance while quality risks remain open','当时仍有未关闭的质量风险'],
        ['Active work packages must be completed and carry delivery evidence','当时至少一个生效工作包未完成或缺少交付证据'],
        ['Only the latest completed Run can finalize this task','当时不满足最新已完成运行的要求'],
        ['Project is closed','当时项目已关闭'],
      ]);
      cause=exact.get(message)||cause;
      if(obj?.code==='INVALID_GATE_REQUIRED_ROLES')cause='当时历史门禁角色配置无效，请项目管理员修正';
      if(typeof obj?.gate_key==='string' && Array.isArray(obj.pending_task_ids) && obj.pending_task_ids.length
          && message===`Gate ${obj.gate_key} requires all other requirement tasks to be DONE before this task closes`)
        cause='当时同一需求下仍有其他任务未完成';
    }
  }
  return `已拒绝（HTTP ${error.status}）：${cause}。`;
}
async function finalizeRunDelivery(){
  const project=projectId.value, run=selected.value, center=executionCenter.value;
  if(!project||!run||runEvidenceIssue(run)||finalizingDelivery.value||recheckingDelivery.value
      ||(deliveryError.value&&!deliveryError.value.canSubmit)||center?.workflow_run.id!==run.id
      ||center.delivery?.status!=='PENDING'||!center.delivery.can_finalize)return;
  const request=requestIndex, epoch=deliveryEpoch;
  const sameSelection=()=>epoch===deliveryEpoch&&requestIndex===request;
  finalizingDelivery.value=true;deliveryError.value=null;
  try{
    try{
      await api(`/api/v1/projects/${encodeURIComponent(project)}/workflow-runs/${encodeURIComponent(run.id)}/finalize-delivery`,{
        method:'POST',body:JSON.stringify({comment:''})
      },15000);
    }catch(e){
      if(sameSelection()){
        const rejected=e instanceof ApiError && e.status>=400 && e.status<500 && ![408,499].includes(e.status);
        deliveryError.value={last:rejected?lastDeliveryRejection(e):'结果未知：未收到确定答复，不代表提交失败。',
          current:'待核对。请重新读取本 Run 的交付事实，不会再次提交。',canSubmit:false};
      }
      return;
    }
    if(!sameSelection())return;
    showToast('任务已交付','success');
    await openRun(run);
    if(epoch===deliveryEpoch){
      await refreshCurrentProject().catch(()=>{if(epoch===deliveryEpoch)showToast('任务已交付，请刷新页面查看最新状态','error');});
    }
  }finally{if(epoch===deliveryEpoch)finalizingDelivery.value=false;}
}

async function interveneRuntimeStep(step:any, action:'pause'|'resume'){
  if(!projectId.value||!selected.value)return;
  const reason=action==='pause'?window.prompt('请输入暂停原因：','人工介入')||'':'';
  if(action==='pause'&&!reason)return;
  const note=action==='resume'?window.prompt('请输入恢复说明：','处理完成，恢复执行')||'':'';
  try{
    await api('/api/v1/projects/'+projectId.value+'/workflow-runs/'+selected.value.id+'/steps/'+step.id+'/'+action,{method:'POST',body:JSON.stringify(action==='pause'?{reason,idempotency_key:'web2-intervention-pause-'+step.id+'-'+Date.now()}:{resolution_note:note,idempotency_key:'web2-intervention-resume-'+step.id+'-'+Date.now()})});
    showToast(action==='pause'?'Step 已暂停':'Step 已恢复','success');
    await openRun(selected.value as any);
  }catch(e){showToast(e instanceof Error?e.message:'操作失败','error');}
}
async function selectRuntimeBranch(step:any,target:string){
  if(!projectId.value||!selected.value)return;
  try{await api('/api/v1/projects/'+projectId.value+'/workflow-runs/'+selected.value.id+'/steps/'+step.id+'/branch-selection',{method:'POST',body:JSON.stringify({selected_next_key:target,comment:'Web2.0 Execution Center branch selection',idempotency_key:'web2-branch-'+step.id+'-'+target})});
    showToast('已选择分支 '+target,'success'); await openRun(runs.value.find(item=>item.id===selected.value?.id)||selected.value as any);
  }catch(e){showToast(e instanceof Error?e.message:'分支选择失败','error');}
}
async function loadMoreRunAuditEvents(){
  if(!selected.value||loadingMoreRunAudit.value||!selectedRunAuditMeta.value.has_more)return;
  const runId=selected.value.id;
  const meta=selectedRunAuditMeta.value;
  loadingMoreRunAudit.value=true;
  try{
    const page=await api<{items:AuditEvent[];total:number}>(`/api/v1/projects/${projectId.value}/workflow-audit-events?workflow_run_id=${encodeURIComponent(runId)}&limit=100&offset=${meta.offset}`);
    if(selected.value?.id!==runId)return;
    const existing=new Set(selectedRunAuditEvents.value.map(event=>event.id));
    const incoming=(page.items||[]).filter(event=>!existing.has(event.id));
    selectedRunAuditEvents.value=[...selectedRunAuditEvents.value,...incoming];
    const total=page.total??meta.total;
    const offset=meta.offset+(page.items||[]).length;
    selectedRunAuditMeta.value={total,offset,has_more:offset<total&&(page.items||[]).length>0};
  }catch(e){showToast(e instanceof Error?e.message:'加载更多 Run 审计事件失败','error');}
  finally{loadingMoreRunAudit.value=false;}
}
async function loadMoreExecutionEvents(executionId:string){
  const meta=executionEventMeta.value[executionId];
  if(!meta?.has_more||loadingExecutionEvents.value[executionId]||!projectId.value)return;
  loadingExecutionEvents.value={...loadingExecutionEvents.value,[executionId]:true};
  try{
    const page=await api<{items:AgentExecutionEvent[];total:number;has_more:boolean;offset:number}>(`/api/v1/projects/${projectId.value}/workflow-agent-executions/${executionId}/events?limit=30&offset=${meta.offset}`);
    if(!selectedExecutions.value.some(item=>item.id===executionId))return;
    const existing=executionEvents.value[executionId]||[];
    const signatures=new Set(existing.map(executionEventSignature));
    const incoming=(page.items||[]).filter(event=>{const signature=executionEventSignature(event);if(signatures.has(signature))return false;signatures.add(signature);return true;});
    executionEvents.value={...executionEvents.value,[executionId]:[...existing,...incoming]};
    const total=page.total??meta.total;
    const offset=(page.offset??meta.offset)+(page.items||[]).length;
    executionEventMeta.value={...executionEventMeta.value,[executionId]:{total,has_more:offset<total&&(page.items||[]).length>0,offset}};
  }catch(e){showToast(e instanceof Error?e.message:'加载后续执行事件失败','error');}
  finally{loadingExecutionEvents.value={...loadingExecutionEvents.value,[executionId]:false};}
}
watch([projectId,statusFilter,stageFilter,runSearch,interventionCategoryFilter],()=>{requestIndex++;restartReason.value='';restartIdempotencyKey.value='';selected.value=null;executionCenter.value=null;executionCenterLoading.value=false;sdlcTrace.value=null;sdlcTraceLoading.value=false;selectedExecutions.value=[];taskHistoryExecutions.value=[];selectedRunAuditEvents.value=[];selectedRunAuditMeta.value={total:0,has_more:false,offset:0};loadingMoreRunAudit.value=false;executionEvents.value={};executionEventMeta.value={};loadingExecutionEvents.value={};orchestrationDecision.value=null;terminationReason.value='';void load();});
let viewReady=false;
let consumingExecutionTarget=false;
async function consumeExecutionTarget(target:{runId:string;executionId?:string}|null){
  if(!target||consumingExecutionTarget)return;
  consumingExecutionTarget=true;
  try{
    await openQueueRun(target.runId);
    if (target.executionId && selected.value?.id === target.runId) {
      await nextTick();
      const exists=selectedExecutions.value.some(item=>item.id===target.executionId)||taskHistoryExecutions.value.some(item=>item.id===target.executionId);
      if(exists){
        highlightedExecutionId.value=target.executionId;
        await nextTick();
        document.getElementById('workflow-execution-'+target.executionId)?.scrollIntoView({behavior:'smooth',block:'center'});
      }else{
        showToast('已打开对应 Workflow Run，但未找到目标 Execution；请检查执行记录是否已归档或被过滤。','error');
      }
    }
    if(appState.workflowExecutionTarget===target)appState.workflowExecutionTarget=null;
  }finally{
    consumingExecutionTarget=false;
    const pending=appState.workflowExecutionTarget;
    if(viewReady&&pending&&pending!==target)void consumeExecutionTarget(pending);
  }
}
watch(()=>appState.workflowExecutionTarget,target=>{
  if(viewReady&&target)void consumeExecutionTarget(target);
});
onMounted(async()=>{
  await load();
  viewReady=true;
  await consumeExecutionTarget(appState.workflowExecutionTarget);
});

const workspace = ref<'runs'|'operations'>('runs');
const focusedStep = ref('');
const inspected = computed(() => {
  const model = executionCenter.value;
  if (!model) return;
  const pending = model.gates.find(g => g.status === 'WAITING');
  const target = focusedStep.value || pending?.step_instance_id || model.workflow_run.current_step_instance_id;
  return model.steps.find(step => step.id === target) || model.steps.at(-1);
});
const labels: Record<string,string> = {
  READY:'待执行', RUNNING:'执行中', ACTIVE:'运行中', COMPLETED:'已完成', REJECTED:'已驳回',
  FAILED:'失败', PAUSED:'已暂停', CANCELLED:'已终止', PENDING:'待处理',
  SYSTEM:'系统', MANUAL:'人工', AGENT:'Agent', HUMAN:'人工'
};
const rail = ref<HTMLElement>();
watch(inspected, async () => {
  await nextTick();
  const track = rail.value;
  const node = track?.querySelector<HTMLElement>('[aria-pressed=true]');
  if (track && node) track.scrollLeft = node.offsetLeft - (track.clientWidth - node.clientWidth) / 2;
});
async function refreshWorkspace() {
  await load();
  const run = runs.value.find(r => r.id === selected.value?.id);
  if (run) await openRun(run);
}
</script>


<template>
  <section class="station">
    <header class="station-head">
      <h1>执行中心</h1>
      <nav aria-label="执行中心视图">
        <button :aria-pressed="workspace==='runs'" @click="workspace='runs'">运行轨迹</button>
        <button :aria-pressed="workspace==='operations'" @click="workspace='operations'">队列与监控</button>
      </nav>
      <button class="reload" :disabled="loading" @click="refreshWorkspace">{{loading?'同步中…':'↻  刷新'}}</button>
    </header>
    <div v-if="error" role="alert" class="rounded-lg border border-light-error/30 bg-light-error-container/30 p-3 text-sm text-light-error">{{error}}</div>
    <div v-show="workspace==='operations'" class="space-y-5">
    <section class="rounded-xl border border-light-outline-variant overflow-hidden">
      <div class="p-4 border-b border-light-outline-variant flex flex-wrap items-center justify-between gap-2">
        <div><h2 class="text-sm font-semibold">Agent 执行队列</h2><p class="text-xs text-light-on-surface-variant mt-1">项目级实时快照 · {{executionQueue.as_of?formatTime(executionQueue.as_of):'尚未获取'}}</p></div>
        <span class="text-xs text-light-on-surface-variant">{{executionQueue.summary.total}} 条执行记录</span>
      </div>
      <div class="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-8 gap-2 p-4">
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">待领取</p><p class="text-xl font-semibold tabular-nums mt-1">{{executionQueue.summary.queued}}</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">有效租约</p><p class="text-xl font-semibold tabular-nums mt-1">{{executionQueue.summary.leased}}</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">延迟重试</p><p class="text-xl font-semibold tabular-nums mt-1">{{executionQueue.summary.delayed}}</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">租约过期</p><p class="text-xl font-semibold tabular-nums mt-1">{{executionQueue.summary.expired}}</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">暂停派发</p><p class="text-xl font-semibold tabular-nums mt-1">{{executionQueue.summary.paused}}</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">执行失败</p><p class="text-xl font-semibold tabular-nums mt-1">{{executionQueue.summary.failed}}</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">已取消</p><p class="text-xl font-semibold tabular-nums mt-1">{{executionQueue.summary.cancelled}}</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">持有有效租约的 Worker</p><p class="text-xl font-semibold tabular-nums mt-1">{{executionQueue.summary.active_workers}}</p></div>
      </div>
      <div class="border-t border-light-outline-variant p-4">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div><p class="text-xs font-medium">运行异常告警中心</p><p class="text-[11px] text-light-on-surface-variant mt-1">汇总执行队列、租约恢复和 Worker 实例心跳异常；告警实时推导，不是持久化工单。</p></div>
          <span class="text-xs text-light-on-surface-variant">{{workflowAlertsTotal}} 项 · 只读跟踪</span>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-[1fr_1fr_auto] gap-2 mb-3">
          <select v-model="workflowAlertType" class="h-8 min-w-0 rounded border border-light-outline-variant bg-light-surface px-2 text-[11px]">
            <option value="">全部告警类型</option>
            <option value="LEASE_EXPIRED">执行租约过期</option>
            <option value="EXECUTION_TIMEOUT">执行超时</option>
            <option value="HEARTBEAT_STALE">执行租约心跳滞后</option>
            <option value="QUEUE_WAIT_LONG">执行排队过久</option>
            <option value="LEASE_RECOVERY_REQUIRED">等待确认 Runtime 停止</option>
            <option value="WORKER_HEARTBEAT_STALE">Worker 实例心跳滞后</option>
          </select>
          <select v-model="workflowAlertSeverity" class="h-8 min-w-0 rounded border border-light-outline-variant bg-light-surface px-2 text-[11px]">
            <option value="">全部优先级</option><option value="HIGH">高优先级</option><option value="MEDIUM">提醒</option><option value="LOW">低优先级</option>
          </select>
          <button class="h-8 rounded border border-light-outline-variant px-3 text-[11px] disabled:opacity-50" :disabled="workflowAlertsLoading" @click="loadWorkflowAlerts">{{workflowAlertsLoading?'查询中…':'刷新告警'}}</button>
        </div>
        <div v-if="!workflowAlerts.length" class="rounded-lg bg-light-surface-container-low p-3 text-xs text-light-on-surface-variant">当前没有匹配的运行告警。</div>
        <div v-else class="space-y-2">
          <article v-for="alert in workflowAlerts" :key="alert.id" class="rounded-lg border border-light-outline-variant p-3">
            <button v-if="alert.workflow_run_id" class="w-full text-left hover:text-light-primary" @click="openWorkflowAlert(alert)">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span class="text-xs font-medium">{{alert.message}}</span>
                <span class="text-[10px] text-light-on-surface-variant">{{alert.severity==='HIGH'?'高优先级':alert.severity==='MEDIUM'?'提醒':'低优先级'}}</span>
              </div>
              <p class="mt-1 text-[10px] text-light-on-surface-variant">{{workflowAlertLabel(alert.type)}} · {{formatTime(alert.detected_at)}}</p>
              <p class="mt-1 break-all text-[10px] text-light-on-surface-variant">Worker {{alert.worker_id||'未分配'}} · Task {{alert.task_id||'—'}} · Execution {{alert.execution_id||'—'}} · Run {{alert.workflow_run_id}}</p>
            </button>
            <div v-else>
              <div class="flex flex-wrap items-center justify-between gap-2"><span class="text-xs font-medium">{{alert.message}}</span><span class="text-[10px] text-light-on-surface-variant">{{alert.severity==='HIGH'?'高优先级':'提醒'}}</span></div>
              <p class="mt-1 text-[10px] text-light-on-surface-variant">{{workflowAlertLabel(alert.type)}} · {{formatTime(alert.detected_at)}}</p>
              <p class="mt-1 break-all text-[10px] text-light-on-surface-variant">Worker {{alert.worker_id||'—'}} · 尚无关联 Execution</p>
            </div>
            <p v-if="alert.type==='LEASE_RECOVERY_REQUIRED'||alert.type==='WORKER_HEARTBEAT_STALE'" class="mt-2 text-[10px] text-light-on-surface-variant">需要人工检查外部 Runtime；心跳或租约状态不能证明进程已停止。</p>
          </article>
        </div>
      </div>
      <div v-if="leaseRecoveries.length" class="border-t border-light-outline-variant p-4">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
          <p class="text-xs font-medium">过期租约安全恢复</p>
          <span class="text-[11px] text-light-on-surface-variant">{{leaseRecoveries.length}} 条等待人工确认</span>
        </div>
        <p class="text-[11px] text-light-on-surface-variant mb-3">租约过期不代表旧 Agent Runtime 已停止。系统已隔离这些执行，不会自动交给其他 Worker；只有确认旧 Runtime 已停止后，项目负责人才能重新入队。</p>
        <div class="space-y-2">
          <article v-for="item in leaseRecoveries" :key="item.id" class="rounded-lg border border-light-outline-variant p-3">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <button class="min-w-0 flex-1 text-left" @click="openQueueRun(item.workflow_run_id)">
                <p class="text-xs font-medium">{{item.task_id}} · {{stageName(item.stage_key)}}</p>
                <p class="text-[11px] text-light-on-surface-variant mt-1">Execution {{item.id}} · Worker {{item.worker_id}} · 租约到期 {{formatTime(item.lease_expires_at)}}</p>
                <p class="text-[11px] text-light-on-surface-variant">尝试次数 {{item.attempt_count}} / {{item.max_retries+1}} · 最近心跳 {{item.heartbeat_at?formatTime(item.heartbeat_at):'未知'}}</p>
              </button>
              <button v-if="isManager" class="h-8 rounded border border-light-outline-variant px-2 text-[11px] disabled:opacity-50" :disabled="workerActionId===item.id" @click="confirmLeaseRecovery(item)">确认 Runtime 已停止并恢复</button>
            </div>
          </article>
        </div>
      </div>
      <div class="px-4 pb-4">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
          <p class="text-xs font-medium">Worker 租约分布</p>
          <p class="text-[11px] text-light-on-surface-variant">仅表示当前存在有效执行租约，不等同于进程健康探测</p>
        </div>
        <div v-if="!executionQueue.workers.length" class="rounded-lg bg-light-surface-container-low p-3 text-xs text-light-on-surface-variant">当前没有 Worker 持有有效租约。</div>
        <div v-else class="flex flex-wrap gap-2">
          <div v-for="worker in executionQueue.workers" :key="worker.worker_id" class="rounded-lg border border-light-outline-variant px-3 py-2 text-xs">
            <p class="font-medium">{{worker.worker_id}}</p>
            <p class="text-light-on-surface-variant mt-1">{{worker.active_executions}} / {{executionQueue.worker_max_concurrency}} 个执行（并发上限） · 最近心跳 {{worker.last_heartbeat?formatTime(worker.last_heartbeat):'未知'}}</p>
            <p class="text-light-on-surface-variant">最近租约到期 {{worker.nearest_lease_expiry?formatTime(worker.nearest_lease_expiry):'未知'}}</p>
          </div>
        </div>
      </div>
      <div class="border-t border-light-outline-variant p-4">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div><p class="text-xs font-medium">Worker 实例管理</p><p class="text-[11px] text-light-on-surface-variant mt-1">实例心跳独立于执行租约；心跳超时不代表 Runtime 已退出。轮换 Token 前须先排空并清空活动租约；撤销凭证不会自动终止外部进程。</p></div>
          <span class="text-[11px] text-light-on-surface-variant">{{workerInstances.length}} 个已注册实例</span>
        </div>
        <div v-if="isManager" class="grid grid-cols-1 sm:grid-cols-[1fr_110px_auto] gap-2 mb-3">
          <input v-model="workerName" class="h-9 min-w-0 rounded-md border border-light-outline-variant bg-light-surface px-3 text-xs" maxlength="120" placeholder="Worker 实例名称，例如 worker-prod-01" />
          <select v-model.number="workerConcurrency" class="h-9 rounded-md border border-light-outline-variant bg-light-surface px-2 text-xs">
            <option :value="1">并发上限 1</option><option :value="2">并发上限 2</option><option :value="5">并发上限 5</option><option :value="10">并发上限 10</option><option :value="20">并发上限 20</option><option :value="50">并发上限 50</option><option :value="100">并发上限 100</option>
          </select>
          <button class="h-9 rounded-md bg-light-primary px-3 text-xs text-white disabled:opacity-50" :disabled="registeringWorker||!workerName.trim()" @click="registerWorker">{{registeringWorker?'注册中…':'注册 Worker'}}</button>
        </div>
        <div v-if="newlyIssuedWorkerToken" class="mb-3 rounded-lg border border-light-outline-variant p-3">
          <p class="text-xs font-medium">新 Worker Token（仅本次显示）</p>
          <p class="mt-1 break-all font-mono text-[11px] select-all">{{newlyIssuedWorkerToken}}</p>
          <p class="mt-1 text-[10px] text-light-on-surface-variant">请复制到 Worker 的安全密钥管理系统。不要提交到代码仓库或日志。</p>
          <button class="mt-2 h-7 rounded border border-light-outline-variant px-2 text-[11px]" @click="newlyIssuedWorkerToken=''">已安全保存，关闭</button>
        </div>
        <div class="mb-3 rounded-lg bg-light-surface-container-low p-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div><p class="text-xs font-medium">Worker 执行效能</p><p class="text-[10px] text-light-on-surface-variant mt-1">仅统计 Worker 实际回报的成功/失败结果；每次重试作为独立执行尝试。</p></div>
            <select v-model.number="workerMetricsDays" class="h-8 rounded border border-light-outline-variant bg-light-surface px-2 text-[11px]" @change="load">
              <option :value="7">近 7 天</option><option :value="30">近 30 天</option><option :value="90">近 90 天</option>
            </select>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-5 gap-2 mt-3">
            <div><p class="text-[10px] text-light-on-surface-variant">实际执行次数</p><p class="text-lg font-semibold tabular-nums">{{workerMetrics.totals.total}}</p></div>
            <div><p class="text-[10px] text-light-on-surface-variant">成功</p><p class="text-lg font-semibold tabular-nums">{{workerMetrics.totals.succeeded}}</p></div>
            <div><p class="text-[10px] text-light-on-surface-variant">失败</p><p class="text-lg font-semibold tabular-nums">{{workerMetrics.totals.failed}}</p></div>
            <div><p class="text-[10px] text-light-on-surface-variant">成功率</p><p class="text-lg font-semibold tabular-nums">{{workerMetrics.totals.success_rate}}%</p></div>
            <div><p class="text-[10px] text-light-on-surface-variant">平均耗时</p><p class="text-lg font-semibold tabular-nums">{{workerMetrics.totals.average_duration_seconds===null?'—':Math.round(workerMetrics.totals.average_duration_seconds)+'s'}}</p></div>
          </div>
          <div v-if="workerMetrics.workers.length" class="mt-3 space-y-2">
            <div v-for="metric in workerMetrics.workers" :key="metric.worker_id" class="flex flex-wrap items-center justify-between gap-2 border-t border-light-outline-variant pt-2 text-[11px]">
              <span class="font-medium">{{workerInstances.find(w=>w.id===metric.worker_id)?.name||metric.worker_id}}</span>
              <span class="text-light-on-surface-variant">{{metric.total}} 次 · 成功率 {{metric.success_rate}}% · 失败 {{metric.failed}} · 平均 {{metric.average_duration_seconds===null?'—':Math.round(metric.average_duration_seconds)+'s'}}</span>
            </div>
          </div>
          <p v-else class="mt-2 text-[11px] text-light-on-surface-variant">所选时间范围内暂无已完成的 Worker 执行结果。</p>
          <p class="mt-2 text-[10px] text-light-on-surface-variant">平均耗时只使用 Worker 开始执行至回报结束的时间戳；未接入实际 Runtime 的计划记录不计入统计。</p>
        </div>

        <div class="mt-3 rounded-lg border border-light-outline-variant p-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div><p class="text-xs font-medium">Workflow 可观测性与运行 SLA</p><p class="text-[10px] text-light-on-surface-variant mt-1">基于不可变阶段事件、Run 快照和 Worker 终态回报；只读统计，不触发审批或流程推进。</p></div>
            <span class="text-[10px] text-light-on-surface-variant">近 {{workflowObservability.days}} 天</span>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-3">
            <div><p class="text-[10px] text-light-on-surface-variant">Workflow Runs</p><p class="text-lg font-semibold tabular-nums">{{workflowObservability.summary.total_runs}}</p><p class="text-[10px] text-light-on-surface-variant">活动 {{workflowObservability.summary.active_runs}} · 完成 {{workflowObservability.summary.completed_runs}}</p></div>
            <div><p class="text-[10px] text-light-on-surface-variant">完成率</p><p class="text-lg font-semibold tabular-nums">{{workflowObservability.summary.completion_rate}}%</p><p class="text-[10px] text-light-on-surface-variant">取消 {{workflowObservability.summary.cancelled_runs}}</p></div>
            <div><p class="text-[10px] text-light-on-surface-variant">平均 Run 耗时</p><p class="text-lg font-semibold tabular-nums">{{workflowObservability.summary.average_completed_run_duration_seconds===null?'—':Math.round(workflowObservability.summary.average_completed_run_duration_seconds/60)+' 分钟'}}</p><p class="text-[10px] text-light-on-surface-variant">仅完成的 Run</p></div>
            <div><p class="text-[10px] text-light-on-surface-variant">阶段 SLA 超时</p><p class="text-lg font-semibold tabular-nums">{{workflowObservability.summary.configured_sla_breaches}}</p><p class="text-[10px] text-light-on-surface-variant">仅统计已配置 timeout 的阶段</p></div>
          </div>
          <div class="mt-3 grid grid-cols-2 sm:grid-cols-4 gap-2 border-t border-light-outline-variant pt-3">
            <div><p class="text-[10px] text-light-on-surface-variant">实际执行</p><p class="text-base font-semibold">{{workflowObservability.execution_metrics.reported}}</p></div>
            <div><p class="text-[10px] text-light-on-surface-variant">成功 / 失败</p><p class="text-base font-semibold">{{workflowObservability.execution_metrics.succeeded}} / {{workflowObservability.execution_metrics.failed}}</p></div>
            <div><p class="text-[10px] text-light-on-surface-variant">执行成功率</p><p class="text-base font-semibold">{{workflowObservability.execution_metrics.success_rate}}%</p></div>
            <div><p class="text-[10px] text-light-on-surface-variant">返工执行</p><p class="text-base font-semibold">{{workflowObservability.execution_metrics.rework_attempts}} <span class="text-[10px] font-normal text-light-on-surface-variant">({{workflowObservability.execution_metrics.rework_rate}}%)</span></p></div>
          </div>
          <div v-if="workflowObservability.stage_metrics.length" class="mt-3">
            <p class="text-[11px] font-medium mb-2">阶段耗时与 SLA</p>
            <div class="space-y-2">
              <article v-for="stage in workflowObservability.stage_metrics" :key="stage.stage_key" class="rounded-md bg-light-surface-container-low p-2"
                :class="selectedObservabilityStage===stage.stage_key?'ring-1 ring-light-primary':''">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <span class="text-xs font-medium">{{stage.stage_name}} <span class="text-[10px] text-light-on-surface-variant">({{stage.stage_key}})</span></span>
                  <span class="text-[10px] text-light-on-surface-variant">{{stage.entries}} 次进入 · 平均 {{stage.average_duration_seconds===null?'—':Math.round(stage.average_duration_seconds/60)+' 分钟'}}</span>
                </div>
                <div class="mt-2 flex justify-end">
                  <button class="text-[10px] text-light-primary underline" @click="selectedObservabilityStage=selectedObservabilityStage===stage.stage_key?'':stage.stage_key">
                    {{selectedObservabilityStage===stage.stage_key?'收起相关 Run':'查看相关 Run'}}
                  </button>
                </div>
                <div class="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-light-on-surface-variant">
                  <span>已结束 {{stage.closed}}</span><span>当前进行 {{stage.active}}</span>
                  <span v-if="stage.sla_configured">时限 {{Math.round((stage.sla_timeout_seconds||0)/60)}} 分钟 · 超时 {{stage.sla_breaches+stage.sla_overdue_active}}</span>
                  <span v-else>未配置阶段 SLA</span>
                  <span v-if="stage.sla_overdue_active" class="text-light-error">当前阶段超时 {{stage.sla_overdue_active}}</span>
                </div>
              </article>
            </div>
          </div>
          <div v-if="selectedObservabilityStage" class="mt-3 rounded-md border border-light-outline-variant p-3">
            <div class="flex items-center justify-between gap-2">
              <p class="text-xs font-medium">{{stageName(selectedObservabilityStage)}} · 关联 Workflow Runs</p>
              <span class="text-[10px] text-light-on-surface-variant">{{observabilityRunsForStage.length}} 条（当前窗口最多展示 100 条）</span>
            </div>
            <div v-if="observabilityRunsForStage.length" class="mt-2 space-y-2">
              <button v-for="run in observabilityRunsForStage" :key="run.workflow_run_id" class="w-full rounded-md bg-light-surface-container-low p-2 text-left hover:bg-light-surface-container" @click="openQueueRun(run.workflow_run_id)">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <span class="text-xs font-medium">{{run.task_title}}</span>
                  <span class="text-[10px]" :class="run.stage_occurrences.find(item=>item.stage_key===selectedObservabilityStage)?.sla_breached?'text-light-error':'text-light-on-surface-variant'">
                    {{run.stage_occurrences.find(item=>item.stage_key===selectedObservabilityStage)?.sla_breached?'SLA 超时':'未超时'}} · {{run.status==='ACTIVE'?'未结束':run.status==='COMPLETED'?'已完成':'已取消'}}
                  </span>
                </div>
                <p class="mt-1 text-[10px] text-light-on-surface-variant">Run {{run.workflow_run_id}} · Task {{run.task_id}} · 阶段耗时 {{Math.round((run.stage_occurrences.find(item=>item.stage_key===selectedObservabilityStage)?.duration_seconds||0)/60)}} 分钟</p>
              </button>
            </div>
            <p v-else class="mt-2 text-[11px] text-light-on-surface-variant">当前返回的 Run 中没有该阶段记录。</p>
          </div>
          <p v-else class="mt-3 text-[11px] text-light-on-surface-variant">所选时间范围内暂无阶段流转记录。</p>
          <div class="mt-3 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-light-on-surface-variant">
            <span>交付物 {{workflowObservability.execution_metrics.artifacts}}</span>
            <span>已批准 {{workflowObservability.execution_metrics.approved_artifacts}}</span>
            <span>已驳回 {{workflowObservability.execution_metrics.rejected_artifacts}}</span>
            <span>待审核 {{workflowObservability.execution_metrics.pending_artifacts}}</span>
          </div>
          <p v-for="note in workflowObservability.metric_notes.slice(0,4)" :key="note" class="mt-1 text-[10px] text-light-on-surface-variant">· {{note}}</p>
        </div>


        <div class="mt-3 rounded-lg border border-light-outline-variant p-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div><p class="text-xs font-medium">Workflow 运行质量分析</p><p class="text-[10px] text-light-on-surface-variant mt-1">从流程结构、阶段、Agent Profile、Worker 和人工验收五个维度定位质量问题；仅分析所选时间窗口。</p></div>
            <span class="text-[10px] text-light-on-surface-variant">近 {{workflowQuality.days}} 天 · 只读</span>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 mt-3">
            <div class="rounded-md bg-light-surface-container-low p-2"><p class="text-[10px] text-light-on-surface-variant">实际执行失败率</p><p class="text-lg font-semibold tabular-nums">{{workflowQuality.summary.execution_failure_rate}}%</p><p class="text-[10px] text-light-on-surface-variant">{{workflowQuality.summary.failed_executions}} / {{workflowQuality.summary.reported_executions}} 次</p></div>
            <div class="rounded-md bg-light-surface-container-low p-2"><p class="text-[10px] text-light-on-surface-variant">返工执行</p><p class="text-lg font-semibold tabular-nums">{{workflowQuality.summary.rework_executions}}</p><p class="text-[10px] text-light-on-surface-variant">按 retry lineage 计数</p></div>
            <div class="rounded-md bg-light-surface-container-low p-2"><p class="text-[10px] text-light-on-surface-variant">人工审核驳回率</p><p class="text-lg font-semibold tabular-nums">{{workflowQuality.summary.artifact_rejection_rate}}%</p><p class="text-[10px] text-light-on-surface-variant">{{workflowQuality.artifact_reviews.rejected}} / {{workflowQuality.summary.artifact_reviews}} 已审核</p></div>
            <div class="rounded-md bg-light-surface-container-low p-2"><p class="text-[10px] text-light-on-surface-variant">样本 Workflow Runs</p><p class="text-lg font-semibold tabular-nums">{{workflowQuality.summary.total_runs}}</p><p class="text-[10px] text-light-on-surface-variant">完成 {{workflowQuality.summary.completed_runs}} · 活动 {{workflowQuality.summary.active_runs}}</p></div>
          </div>
          <div class="mt-4 border-t border-light-outline-variant pt-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <p class="text-[11px] font-medium">质量趋势（最近 14 天）</p>
              <span class="text-[10px] text-light-on-surface-variant">柱长表示当日真实终态执行量</span>
            </div>
            <div v-if="recentQualityTrends.length" class="mt-2 space-y-2">
              <div v-for="item in recentQualityTrends" :key="item.date" class="grid grid-cols-[76px_minmax(0,1fr)_auto] items-center gap-2">
                <span class="text-[10px] tabular-nums text-light-on-surface-variant">{{item.date.slice(5)}}</span>
                <div class="min-w-0">
                  <div class="h-2 rounded-full bg-light-surface-container-high overflow-hidden">
                    <div class="h-full rounded-full bg-light-primary" :style="{width:(item.actual_executions/maxQualityDailyExecutions*100)+'%'}"></div>
                  </div>
                  <p class="mt-1 text-[10px] text-light-on-surface-variant">Run {{item.runs_started}} · 实际执行 {{item.actual_executions}} · 返工 {{item.rework_executions}} · 驳回 {{item.artifacts_rejected}}/{{item.artifact_reviews}}</p>
                </div>
                <div class="text-right text-[10px] tabular-nums text-light-on-surface-variant">
                  <p>失败 {{item.execution_failure_rate===null?'—':item.execution_failure_rate+'%'}}</p>
                  <p>驳回 {{item.artifact_rejection_rate===null?'—':item.artifact_rejection_rate+'%'}}</p>
                </div>
              </div>
            </div>
            <p v-else class="mt-2 text-[11px] text-light-on-surface-variant">当前窗口暂无趋势数据。</p>
            <p class="mt-2 text-[10px] text-light-on-surface-variant">Run 按开始日期、执行按 Worker 终态回报日期、交付物按人工审核日期分别统计；无样本日显示“—”，不按 0% 误判。</p>
          </div>
          <div class="mt-4">
            <p class="text-[11px] font-medium mb-2">流程结构对比</p>
            <div v-if="workflowQuality.workflow_structures.length" class="space-y-2">
              <article v-for="item in workflowQuality.workflow_structures.slice(0,5)" :key="item.template_key" class="rounded-md bg-light-surface-container-low p-2">
                <p class="text-xs font-medium break-words">{{item.template_label}}</p>
                <div class="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[10px] text-light-on-surface-variant"><span>{{item.runs}} 个 Run</span><span>完成率 {{item.completion_rate}}%</span><span>完成 {{item.completed}}</span><span>平均耗时 {{item.average_completed_duration_seconds===null?'—':Math.round(item.average_completed_duration_seconds/60)+' 分钟'}}</span></div>
              </article>
            </div>
            <p v-else class="text-[11px] text-light-on-surface-variant">当前窗口暂无 Workflow Run 样本。</p>
          </div>
          <div class="mt-4 grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div>
              <p class="text-[11px] font-medium mb-2">阶段质量（按失败 / 返工排序）</p>
              <div v-if="workflowQuality.stage_quality.length" class="space-y-2">
                <article v-for="item in workflowQuality.stage_quality.slice(0,5)" :key="item.key" class="rounded-md border border-light-outline-variant p-2">
                  <div class="flex justify-between gap-2"><span class="text-xs font-medium">{{item.label}}</span><span class="text-[10px] text-light-on-surface-variant">{{item.reported}} 次实际回报</span></div>
                  <div class="mt-1 flex flex-wrap gap-x-3 text-[10px] text-light-on-surface-variant"><span>失败 {{item.failed}}</span><span>返工 {{item.rework_attempts}}</span><span>失败率 {{item.failure_rate}}%</span><span>平均 {{item.average_duration_seconds===null?'—':Math.round(item.average_duration_seconds/60)+' 分钟'}}</span></div>
                </article>
              </div>
              <p v-else class="text-[11px] text-light-on-surface-variant">暂无 Worker 终态回报样本。</p>
            </div>
            <div>
              <p class="text-[11px] font-medium mb-2">Agent Profile 执行质量</p>
              <div v-if="workflowQuality.agent_profiles.length" class="space-y-2">
                <article v-for="item in workflowQuality.agent_profiles.slice(0,5)" :key="item.key" class="rounded-md border border-light-outline-variant p-2">
                  <div class="flex justify-between gap-2"><span class="text-xs font-medium break-all">{{item.label}}</span><span class="text-[10px] text-light-on-surface-variant">{{item.reported}} 次</span></div>
                  <div class="mt-1 text-[10px] text-light-on-surface-variant">成功率 {{item.success_rate}}% · 失败 {{item.failed}} · 返工 {{item.rework_attempts}} · 平均 {{item.average_duration_seconds===null?'—':Math.round(item.average_duration_seconds/60)+' 分钟'}}</div>
                </article>
              </div>
              <p v-else class="text-[11px] text-light-on-surface-variant">暂无 Agent Profile 实际执行样本。</p>
            </div>
          </div>
          <div class="mt-4">
            <p class="text-[11px] font-medium mb-2">Worker 执行质量</p>
            <div v-if="workflowQuality.workers.length" class="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <article v-for="item in workflowQuality.workers.slice(0,6)" :key="item.key" class="rounded-md bg-light-surface-container-low p-2">
                <p class="text-xs font-medium break-all">{{workerInstances.find(w=>w.id===item.key)?.name||item.label}}</p>
                <p class="mt-1 text-[10px] text-light-on-surface-variant">{{item.reported}} 次 · 成功率 {{item.success_rate}}% · 失败 {{item.failed}} · 返工 {{item.rework_attempts}}</p>
              </article>
            </div>
            <p v-else class="text-[11px] text-light-on-surface-variant">暂无关联 Worker 的终态回报。</p>
          </div>
          <div class="mt-4 border-t border-light-outline-variant pt-3">
            <div class="flex flex-wrap items-center justify-between gap-2"><p class="text-[11px] font-medium">人工审核与驳回原因</p><span class="text-[10px] text-light-on-surface-variant">已批准 {{workflowQuality.artifact_reviews.approved}} · 已驳回 {{workflowQuality.artifact_reviews.rejected}} · 待审核 {{workflowQuality.artifact_reviews.pending}}</span></div>
            <div v-if="workflowQuality.artifact_reviews.top_rejection_reasons.length" class="mt-2 space-y-1">
              <div v-for="reason in workflowQuality.artifact_reviews.top_rejection_reasons" :key="reason.reason" class="flex items-start justify-between gap-3 rounded-md bg-light-surface-container-low p-2">
                <div class="min-w-0"><p class="text-xs break-words">{{reason.reason}}</p><p class="text-[10px] text-light-on-surface-variant mt-1">阶段 {{reason.stage_key}}</p></div>
                <span class="shrink-0 text-xs font-semibold tabular-nums">{{reason.count}} 次</span>
              </div>
            </div>
            <p v-else class="mt-2 text-[11px] text-light-on-surface-variant">当前窗口没有已记录的驳回意见。</p>
          </div>
          <div class="mt-4 border-t border-light-outline-variant pt-3">
            <p class="text-[11px] font-medium">质量指标明细追溯</p>
            <p class="mt-1 text-[10px] text-light-on-surface-variant">以下记录来自当前统计窗口内的 Workflow Run，可核对具体执行、返工链路及人工审核意见。</p>
            <details class="mt-2 rounded-md border border-light-outline-variant p-2">
              <summary class="cursor-pointer text-[11px] font-medium">实际执行记录（{{workflowQuality.traceability.execution_records_total}}）</summary>
              <div class="mt-2 max-h-72 space-y-2 overflow-auto">
                <article v-for="item in workflowQuality.traceability.execution_records" :key="item.execution_id" class="rounded bg-light-surface-container-low p-2">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <span class="text-[11px] font-medium">{{item.task_title}} · {{item.stage_key}}</span>
                    <span class="text-[10px] text-light-on-surface-variant">{{item.is_actual_report?'真实终态回报':'尚无真实终态回报'}}</span>
                  </div>
                  <p class="mt-1 break-all text-[10px] text-light-on-surface-variant">Execution {{item.execution_id}} · Run {{item.workflow_run_id}}</p>
                  <p class="text-[10px] text-light-on-surface-variant">状态 {{item.status}} · Worker 回报 {{item.worker_outcome||'—'}} · Worker {{item.worker_id||'未分配'}}</p>
                  <p class="text-[10px] text-light-on-surface-variant">Profile {{item.agent_profile||'—'}} · 完成 {{item.worker_finished_at?formatTime(item.worker_finished_at):'—'}}</p>
                  <p v-if="item.retry_of_execution_id" class="text-[10px] text-light-on-surface-variant">返工来源 Execution：{{item.retry_of_execution_id}}</p>
                </article>
                <p v-if="!workflowQuality.traceability.execution_records.length" class="text-[10px] text-light-on-surface-variant">当前窗口暂无执行记录。</p>
              </div>
              <div class="mt-2 flex flex-wrap items-center justify-between gap-2">
                <p class="text-[10px] text-light-on-surface-variant">已加载 {{workflowQuality.traceability.execution_records.length}} / {{workflowQuality.traceability.execution_records_total}} 条</p>
                <div class="flex gap-2">
                  <button v-if="workflowQuality.traceability.execution_records.length" class="rounded border border-light-outline-variant px-3 py-1 text-[10px]" @click="exportQualityTraceability('executions')">导出已加载 CSV</button>
                  <button v-if="workflowQuality.traceability.execution_records_has_more" class="rounded border border-light-outline-variant px-3 py-1 text-[10px] disabled:opacity-50" :disabled="qualityTraceabilityLoading" @click="loadMoreQualityTraceability('executions')">{{qualityTraceabilityLoading?'加载中…':'加载更多执行记录'}}</button>
                </div>
              </div>
            </details>
            <details class="mt-2 rounded-md border border-light-outline-variant p-2">
              <summary class="cursor-pointer text-[11px] font-medium">Artifact 人工审核记录（{{workflowQuality.traceability.artifact_review_records_total}}）</summary>
              <div class="mt-2 max-h-72 space-y-2 overflow-auto">
                <article v-for="item in workflowQuality.traceability.artifact_review_records" :key="item.artifact_id" class="rounded bg-light-surface-container-low p-2">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <span class="text-[11px] font-medium">{{item.title||item.artifact_key}}</span>
                    <span class="text-[10px] text-light-on-surface-variant">{{item.review_status}}</span>
                  </div>
                  <p class="mt-1 break-all text-[10px] text-light-on-surface-variant">Artifact {{item.artifact_id}} · Execution {{item.execution_id}}</p>
                  <p class="text-[10px] text-light-on-surface-variant">{{item.task_title}} · {{item.stage_key}} · {{item.reviewed_at?formatTime(item.reviewed_at):'尚未审核'}}</p>
                  <p v-if="item.review_comment" class="mt-1 whitespace-pre-wrap text-[10px] text-light-on-surface-variant">审核意见：{{item.review_comment}}</p>
                </article>
                <p v-if="!workflowQuality.traceability.artifact_review_records.length" class="text-[10px] text-light-on-surface-variant">当前窗口暂无 Artifact 记录。</p>
              </div>
              <div class="mt-2 flex flex-wrap items-center justify-between gap-2">
                <p class="text-[10px] text-light-on-surface-variant">已加载 {{workflowQuality.traceability.artifact_review_records.length}} / {{workflowQuality.traceability.artifact_review_records_total}} 条</p>
                <div class="flex gap-2">
                  <button v-if="workflowQuality.traceability.artifact_review_records.length" class="rounded border border-light-outline-variant px-3 py-1 text-[10px]" @click="exportQualityTraceability('artifacts')">导出已加载 CSV</button>
                  <button v-if="workflowQuality.traceability.artifact_review_records_has_more" class="rounded border border-light-outline-variant px-3 py-1 text-[10px] disabled:opacity-50" :disabled="qualityTraceabilityLoading" @click="loadMoreQualityTraceability('artifacts')">{{qualityTraceabilityLoading?'加载中…':'加载更多审核记录'}}</button>
                </div>
              </div>
            </details>
          </div>
          <p v-for="note in workflowQuality.metric_notes" :key="note" class="mt-2 text-[10px] text-light-on-surface-variant">· {{note}}</p>
        </div>

        <div v-if="!workerInstances.length" class="rounded-lg bg-light-surface-container-low p-3 text-xs text-light-on-surface-variant">当前项目尚未注册 Worker 实例。</div>
        <div v-else class="space-y-2">
          <article v-for="worker in workerInstances" :key="worker.id" class="rounded-lg border border-light-outline-variant p-3">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0">
                <p class="text-xs font-medium">{{worker.name}} <span class="ml-1 text-[10px] text-light-on-surface-variant">{{worker.id}}</span></p>
                <p class="mt-1 text-[11px] text-light-on-surface-variant">状态：{{worker.status==='ACTIVE'?'在线/可领取':worker.status==='DRAINING'?'排空中':worker.status==='OFFLINE'?'已下线':worker.status==='MAINTENANCE'?'维护中':'已撤销'}} · 并发上限 {{worker.max_concurrency}}</p>
                <p class="text-[11px] text-light-on-surface-variant">健康状态：{{worker.health==='HEALTHY'?'健康':worker.health==='STALE'?'心跳超时':worker.health==='UNKNOWN'?'未知':worker.health==='REVOKED'?'已撤销':worker.health==='MAINTENANCE'?'维护中':worker.health==='DRAINING'?'排空中':'已下线'}} · 最近实例心跳：{{worker.last_seen_at?formatTime(worker.last_seen_at):'尚未上报'}} · 注册时间：{{formatTime(worker.created_at)}}</p>
              </div>
              <div v-if="isManager" class="flex flex-wrap gap-2">
                <button v-if="worker.status==='ACTIVE'" class="h-8 rounded border border-light-outline-variant px-2 text-[11px] disabled:opacity-50" :disabled="workerActionId===worker.id" @click="workerLifecycleAction(worker,'drain')">优雅排空</button>
                <button v-if="worker.status==='DRAINING'||worker.status==='OFFLINE'" class="h-8 rounded border border-light-outline-variant px-2 text-[11px] disabled:opacity-50" :disabled="workerActionId===worker.id" @click="workerLifecycleAction(worker,'resume')">{{worker.status==='DRAINING'?'取消排空':'重新上线'}}</button>
                <button v-if="worker.status==='ACTIVE'" class="h-8 rounded border border-light-outline-variant px-2 text-[11px] disabled:opacity-50" :disabled="workerActionId===worker.id" @click="workerLifecycleAction(worker,'maintenance')">进入维护</button>
                <button v-if="worker.status==='MAINTENANCE'" class="h-8 rounded border border-light-outline-variant px-2 text-[11px] disabled:opacity-50" :disabled="workerActionId===worker.id" @click="workerLifecycleAction(worker,'resume')">结束维护并上线</button>
                <button v-if="worker.status!=='REVOKED'" class="h-8 rounded border border-light-outline-variant px-2 text-[11px] disabled:opacity-50" :disabled="workerActionId===worker.id||worker.status==='ACTIVE'||worker.status==='DRAINING'" @click="workerLifecycleAction(worker,'rotate-token')">轮换 Token</button>
                <button v-if="worker.status!=='REVOKED'" class="h-8 rounded border border-red-300 px-2 text-[11px] text-red-700 disabled:opacity-50" :disabled="workerActionId===worker.id" @click="workerLifecycleAction(worker,'revoke')">撤销凭证</button>
              </div>
            </div>
          </article>
        </div>
      </div>
      <div class="border-t border-light-outline-variant p-4">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div><p class="text-xs font-medium">Worker 审计记录</p><p class="text-[11px] text-light-on-surface-variant mt-1">统一查询 Worker 生命周期、执行回报与人工操作事件；仅供追溯，不会改变执行状态。</p></div>
          <span class="text-[10px] text-light-on-surface-variant">共 {{auditTotal}} 条 · 最近 50 条</span>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-[1fr_1fr_auto] gap-2 mb-3">
          <input v-model="auditWorkerFilter" class="h-8 min-w-0 rounded border border-light-outline-variant bg-light-surface px-2 text-[11px]" placeholder="按 Worker ID 筛选" />
          <input v-model="auditEventFilter" class="h-8 min-w-0 rounded border border-light-outline-variant bg-light-surface px-2 text-[11px]" placeholder="按事件类型筛选" />
          <button class="h-8 rounded border border-light-outline-variant px-3 text-[11px] disabled:opacity-50" :disabled="auditLoading" @click="loadAudit">{{auditLoading?'查询中…':'查询审计'}}</button>
        </div>
        <div v-if="!auditEvents.length" class="rounded-lg bg-light-surface-container-low p-3 text-xs text-light-on-surface-variant">暂无匹配的审计事件。</div>
        <div v-else class="space-y-2">
          <article v-for="event in auditEvents" :key="event.id" class="rounded-lg border border-light-outline-variant p-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <p class="text-xs font-medium">{{auditEventLabel(event)}}</p>
              <span class="text-[10px] text-light-on-surface-variant">{{formatTime(event.created_at)}}</span>
            </div>
            <p class="mt-1 text-[10px] text-light-on-surface-variant">{{event.actor_type==='WORKER'?'Worker':'成员'}} {{event.actor_member_id||event.worker_id||'系统'}} · {{event.event_type}}</p>
            <p v-if="event.workflow_run_id||event.task_id||event.execution_id" class="mt-1 break-all text-[10px] text-light-on-surface-variant">Run {{event.workflow_run_id||'—'}} · Task {{event.task_id||'—'}} · Execution {{event.execution_id||'—'}}</p>
            <p v-if="auditEventSummary(event)" class="mt-1 text-[11px]">{{auditEventSummary(event)}}</p>
            <p v-if="event.worker_id" class="mt-1 break-all text-[10px] text-light-on-surface-variant">Worker {{event.worker_id}}</p>
          </article>
        </div>
      </div>
      <div class="border-t border-light-outline-variant p-4">
        <p class="text-xs font-medium mb-2">当前可领取队列（优先级从高到低，同优先级按创建时间排序）</p>
        <div v-if="!executionQueue.queued_items.length" class="text-xs text-light-on-surface-variant">当前没有到期且可领取的执行。</div>
        <div v-else class="space-y-2">
          <article v-for="item in executionQueue.queued_items" :key="item.id" class="rounded-lg border border-light-outline-variant p-3">
            <button class="w-full text-left hover:text-light-primary" @click="openQueueRun(item.workflow_run_id)">
              <div class="flex flex-wrap items-center justify-between gap-2"><span class="text-xs font-medium">{{item.task_title||item.task_id}} · {{stageName(item.stage_key)}}</span><span class="text-[10px] text-light-on-surface-variant">优先级 {{item.dispatch_priority}} · 尝试 {{item.attempt_count}} / {{item.max_retries+1}}</span></div>
              <p class="text-[11px] text-light-on-surface-variant mt-1">{{item.profile_key}} · Run {{item.workflow_run_id}} · 创建 {{formatTime(item.created_at)}}</p>
            </button>
            <div v-if="canReviewInterventions" class="flex flex-wrap gap-2 mt-2">
              <button class="h-8 px-2 rounded border border-light-outline-variant text-xs" :disabled="dispatchingExecutionId===item.id" @click="controlExecutionDispatch(item,'SET_PRIORITY')">调整优先级</button>
              <button class="h-8 px-2 rounded border border-light-outline-variant text-xs" :disabled="dispatchingExecutionId===item.id" @click="controlExecutionDispatch(item,'PAUSE')">暂停派发</button>
            </div>
          </article>
        </div>
      </div>
      <div v-if="canReviewInterventions" class="border-t border-light-outline-variant p-4">
        <p class="text-xs font-medium mb-2">人工暂停的执行</p>
        <div v-if="!executionQueue.paused_items.length" class="text-xs text-light-on-surface-variant">当前没有人工暂停的执行。</div>
        <div v-else class="space-y-2">
          <article v-for="item in executionQueue.paused_items" :key="item.id" class="rounded-lg border border-light-outline-variant p-3">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <button class="min-w-0 flex-1 text-left" @click="openQueueRun(item.workflow_run_id)">
                <p class="text-xs font-medium">{{item.task_title||item.task_id}} · {{stageName(item.stage_key)}}</p>
                <p class="text-[11px] text-light-on-surface-variant mt-1">优先级 {{item.dispatch_priority}} · 暂停于 {{formatTime(item.dispatch_paused_at)}}</p>
                <p class="text-[11px] text-light-on-surface-variant mt-1">原因：{{item.dispatch_pause_reason}}</p>
              </button>
              <button v-if="canReviewInterventions" class="h-8 px-3 rounded border border-light-outline-variant text-xs" :disabled="dispatchingExecutionId===item.id" @click="controlExecutionDispatch(item,'RESUME')">恢复派发</button>
            </div>
          </article>
        </div>
      </div>
    </section>
    <section v-if="canReviewInterventions" class="rounded-xl border border-light-error/30 bg-light-surface-container-lowest overflow-hidden">
      <div class="p-4 border-b border-light-outline-variant flex flex-wrap items-center justify-between gap-3">
        <div><h2 class="font-semibold text-sm">异常处理工作台</h2><p class="text-xs text-light-on-surface-variant mt-1">只汇总当前有效 Run 中尚未被新执行替代的异常，需要负责人逐项检查和决定。</p></div>
        <div class="flex items-center gap-2"><span class="text-xs text-light-error font-medium tabular-nums">{{interventionsTotal}} 项待介入</span>
          <select v-model="interventionCategoryFilter" class="h-9 rounded border border-light-outline-variant bg-transparent px-2 text-xs">
            <option value="">全部异常</option><option value="RETRY_BUDGET_EXHAUSTED">自动重试耗尽</option><option value="REJECTED_ARTIFACTS">交付物被驳回</option>
          </select>
        </div>
      </div>
      <div class="grid grid-cols-2 xl:grid-cols-5 gap-2 p-4">
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">当前待处理</p><p class="text-xl font-semibold tabular-nums mt-1">{{slaMetrics.open_count}}</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">未指派</p><p class="text-xl font-semibold tabular-nums mt-1">{{slaMetrics.unassigned_count}}</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">首次响应超时（24h）</p><p class="text-xl font-semibold tabular-nums mt-1">{{slaMetrics.first_response_overdue_count}}</p><p class="text-[10px] text-light-on-surface-variant">{{slaMetrics.first_response_overdue_rate}}% 当前异常</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">处理超时（72h）</p><p class="text-xl font-semibold tabular-nums mt-1">{{slaMetrics.overdue_72h_count}}</p><p class="text-[10px] text-light-on-surface-variant">{{slaMetrics.overdue_72h_rate}}% 当前异常</p></div>
        <div class="rounded-lg bg-light-surface-container-low p-3"><p class="text-[11px] text-light-on-surface-variant">平均首次响应</p><p class="text-xl font-semibold tabular-nums mt-1">{{slaMetrics.average_first_response_hours===null?'—':slaMetrics.average_first_response_hours+'h'}}</p></div>
      </div>
      <div v-if="slaMetrics.assignees.length" class="px-4 pb-4">
        <p class="text-xs font-medium mb-2">责任人负载</p>
        <div class="flex flex-wrap gap-2">
          <div v-for="owner in slaMetrics.assignees" :key="owner.member_id" class="rounded-lg border border-light-outline-variant px-3 py-2 text-xs">
            <span class="font-medium">{{owner.member_name}}</span>
            <span class="text-light-on-surface-variant ml-2">{{owner.open_count}} 项处理中</span>
            <span v-if="owner.overdue_72h_count" class="text-light-error ml-2">{{owner.overdue_72h_count}} 项超 72h</span>
          </div>
        </div>
      </div>
      <div v-if="!interventions.length" class="p-5 text-sm text-light-on-surface-variant">当前没有需要人工介入的 Agent 执行。</div>
      <div v-else class="divide-y divide-light-outline-variant/70">
        <article v-for="item in interventions" :key="item.execution_id" class="p-4 flex flex-col gap-3">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0">
              <p class="font-medium text-sm">{{item.task_title}}</p>
              <p class="text-xs text-light-on-surface-variant mt-1">{{item.requirement_title}} · {{stageName(item.stage_key)}} · Run {{item.workflow_run_id}}</p>
              <p class="text-[11px] text-light-on-surface-variant mt-1">Execution {{item.execution_id}} · 尝试 {{item.attempt_count}} / {{item.max_retries}} 次重试额度</p>
            </div>
            <div class="flex flex-wrap gap-1">
              <span v-for="category in item.categories" :key="category" class="text-[10px] px-2 py-1 rounded-full bg-light-error-container/70 text-light-error">{{category==='RETRY_BUDGET_EXHAUSTED'?'自动重试耗尽':'交付物被驳回'}}</span>
            </div>
          </div>
          <div v-if="item.failure_code||item.failure_message||item.worker_summary" class="rounded-lg bg-light-surface-container-low p-3 text-xs">
            <p v-if="item.failure_code" class="font-medium">{{item.failure_code}}</p>
            <p v-if="item.failure_message" class="mt-1">{{item.failure_message}}</p>
            <p v-if="item.worker_summary" class="mt-1 text-light-on-surface-variant">{{item.worker_summary}}</p>
          </div>
          <div v-if="item.rejected_artifacts.length" class="space-y-1">
            <p class="text-xs font-medium">被驳回交付物</p>
            <p v-for="artifact in item.rejected_artifacts" :key="artifact.id" class="text-xs text-light-on-surface-variant">{{artifact.title}}：{{artifact.review_comment||'未填写审核意见'}}</p>
          </div>
          <div class="rounded-lg border border-light-outline-variant p-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="text-xs">
                <p class="font-medium">处理责任人：{{item.assignee_name||'尚未指派'}}</p>
                <p class="mt-1 text-light-on-surface-variant">异常持续 {{Math.floor(item.age_hours/24)}} 天 {{item.age_hours%24}} 小时 · {{item.intervention_status==='IN_PROGRESS'?'处理中':item.intervention_status==='RESOLVED'?'已解决':item.processing_status==='ASSIGNED'?'已指派 · 待接单':'待指派'}}</p>
                <p v-if="item.intervention_acknowledged_at" class="mt-1 text-[11px] text-light-on-surface-variant">接单时间 {{formatTime(item.intervention_acknowledged_at)}}</p>
                <p v-if="item.intervention_resolution_note" class="mt-1 text-xs text-light-on-surface-variant">解决说明：{{item.intervention_resolution_note}}</p>
                <p v-if="item.intervention_root_cause_category" class="mt-1 text-xs text-light-on-surface-variant">根因：{{item.intervention_root_cause_category}} · {{item.intervention_root_cause_note}}</p>
                <p v-if="item.intervention_corrective_action" class="mt-1 text-xs text-light-on-surface-variant">纠正措施：{{item.intervention_corrective_action}}</p>
                <p v-if="item.intervention_verification_evidence" class="mt-1 text-xs text-light-on-surface-variant">验证证据：{{item.intervention_verification_evidence}}</p>
                <p v-if="item.intervention_feedback_stage_key" class="mt-1 text-xs text-light-on-surface-variant">SDLC 回溯阶段：{{stageName(item.intervention_feedback_stage_key)}}</p>
              </div>
              <span class="text-[11px] text-light-on-surface-variant">开始 {{formatTime(item.intervention_since)}}</span>
            </div>
            <div v-if="canReviewInterventions" class="mt-2 flex flex-wrap gap-2">
              <select v-model="item.assigned_to_member_id" class="h-9 min-w-48 flex-1 rounded border border-light-outline-variant bg-transparent px-2 text-xs">
                <option value="">选择异常处理责任人</option>
                <option v-for="member in interventionAssignees" :key="member.id" :value="member.id">{{member.name}} · {{member.role}}</option>
              </select>
              <button class="h-9 px-3 rounded border border-light-outline-variant text-xs disabled:opacity-50" :disabled="assigningExecutionId===item.execution_id" @click="assignIntervention(item)">{{assigningExecutionId===item.execution_id?'保存中…':'保存指派'}}</button>
              <div v-if="item.intervention_status!=='RESOLVED'" class="mt-3 flex flex-wrap gap-2">
                <button v-if="item.intervention_status==='OPEN'" class="h-9 px-3 rounded border border-light-outline-variant text-xs disabled:opacity-50" :disabled="assigningExecutionId===item.execution_id||!item.assigned_to_member_id" @click="updateInterventionLifecycle(item,'IN_PROGRESS')">确认接单</button>
                <button class="h-9 px-3 rounded border border-light-outline-variant text-xs disabled:opacity-50" :disabled="assigningExecutionId===item.execution_id" @click="updateInterventionLifecycle(item,'RESOLVED')">标记已解决</button>
              </div>
            </div>
          </div>
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="text-[11px] text-light-on-surface-variant">最近更新 {{formatTime(item.updated_at)}}</span>
            <button class="h-8 px-3 rounded border border-light-outline-variant text-xs hover:bg-light-surface-container-low" @click="openIntervention(item)">查看执行详情并处理</button>
          </div>
        </article>
      </div>
    </section>
    <section v-if="canReviewInterventions" class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest overflow-hidden">
      <div class="p-4 border-b border-light-outline-variant flex items-center justify-between gap-3">
        <div><h2 class="font-semibold text-sm">SDLC 回溯事项</h2><p class="text-xs text-light-on-surface-variant mt-1">由异常根因和反馈阶段生成，关联原需求、Task、Workflow Run 与原始执行记录；需要人工分派和关闭。</p></div>
        <span class="text-xs text-light-on-surface-variant tabular-nums">{{feedbackItems.filter(x=>x.status!=='DONE').length}} 项待处理</span>
      </div>
      <div v-if="!feedbackItems.length" class="p-5 text-sm text-light-on-surface-variant">暂无回溯事项。解决异常时填写反馈阶段后，系统会自动建立一条人工跟进事项。</div>
      <div v-else class="divide-y divide-light-outline-variant">
        <article v-for="item in feedbackItems" :key="item.id" class="p-4">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0">
              <p class="text-sm font-semibold">{{stageName(item.feedback_stage_key)}} · {{item.root_cause_category}}</p>
              <p class="text-xs text-light-on-surface-variant mt-1">{{item.requirement_title}} / {{item.task_title}}</p>
              <p class="text-xs mt-2">{{item.root_cause_note}}</p>
              <p class="text-xs text-light-on-surface-variant mt-1">纠正措施：{{item.corrective_action}}</p>
              <p class="text-[11px] text-light-on-surface-variant mt-2">Run {{item.workflow_run_id}} · 原执行 {{item.execution_id}} · 创建 {{formatTime(item.created_at)}}</p>
              <div class="mt-3 flex flex-wrap items-center gap-2 text-xs">
                <span class="rounded bg-light-surface-container px-2 py-1">TAPD：{{tapdStatusLabel(item.tapd_sync_status)}}</span>
                <a v-if="item.tapd_bug_url" :href="item.tapd_bug_url" target="_blank" rel="noopener noreferrer" class="text-light-primary underline">打开 TAPD 缺陷 {{item.tapd_bug_id}}</a>
                <span v-if="item.tapd_attempts" class="text-light-on-surface-variant">尝试 {{item.tapd_attempts}} 次</span>
                <span v-if="item.tapd_last_error" class="text-light-error">{{item.tapd_last_error}}</span>
                <button v-if="item.tapd_sync_status!=='SYNCED'" class="h-8 px-3 rounded border border-light-outline-variant text-xs hover:bg-light-surface-container disabled:opacity-50"
                  :disabled="!!tapdSyncingId" @click="syncFeedbackToTapd(item)">{{tapdSyncingId===item.id?'加入队列中…':item.tapd_sync_status==='DEAD'?'重新同步 TAPD':'同步到 TAPD'}}</button>
              </div>
            </div>
            <select class="h-9 max-w-full rounded border border-light-outline-variant bg-transparent px-2 text-xs"
              :disabled="!!updatingFeedbackId" :value="item.status+'|'+(item.assigned_to_member_id||'')"
              @change="updateFeedbackItem(item,$event)">
              <option v-for="status in [{value:'OPEN',label:'待处理'},{value:'IN_PROGRESS',label:'处理中'},{value:'DONE',label:'已完成'}]"
                :key="status.value" :value="status.value+'|'+(item.assigned_to_member_id||'')">{{status.label}} · {{item.assignee_name||'未指派'}}</option>
              <option v-for="person in interventionAssignees" :key="person.id" :value="item.status+'|'+person.id">指派给 {{person.name}}</option>
              <option :value="item.status+'|'">取消指派</option>
            </select>
          </div>
        </article>
      </div>
    </section>
    <div class="grid grid-cols-2 xl:grid-cols-5 gap-3">
      <article class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-4"><p class="text-xs text-light-on-surface-variant">执行中</p><p class="text-2xl font-semibold mt-2 tabular-nums">{{summary.active}}</p></article>
      <article class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-4"><p class="text-xs text-light-on-surface-variant">已完成</p><p class="text-2xl font-semibold mt-2 tabular-nums">{{summary.completed}}</p></article>
      <article class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-4"><p class="text-xs text-light-on-surface-variant">已取消</p><p class="text-2xl font-semibold mt-2 tabular-nums">{{summary.cancelled}}</p></article>
      <article class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-4"><p class="text-xs text-light-on-surface-variant">累计执行实例</p><p class="text-2xl font-semibold mt-2 tabular-nums">{{summary.total}}</p></article>
      <article class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-4"><p class="text-xs text-light-on-surface-variant">尚未建立 Run</p><p class="text-2xl font-semibold mt-2 tabular-nums">{{summary.untracked_tasks}}</p></article>
    </div>
    <div class="rounded-xl border border-light-outline-variant bg-light-surface-container-lowest p-4">
      <div class="flex flex-wrap items-center justify-between gap-3 mb-3"><h2 class="font-semibold text-sm">当前阶段分布</h2><span class="text-xs text-light-on-surface-variant">仅统计有真实 Run 记录的任务</span></div>
      <div v-if="summary.stage_distribution.length" class="flex flex-wrap gap-2">
        <button v-for="s in summary.stage_distribution" :key="s.stage_key" class="px-3 py-2 rounded-lg border text-sm"
          :class="stageFilter===s.stage_key?'border-light-primary bg-light-primary/10 text-light-primary':'border-light-outline-variant'"
          @click="stageFilter=stageFilter===s.stage_key?'':s.stage_key"><span class="font-medium">{{stageName(s.stage_key)}}</span><span class="ml-2 tabular-nums">{{s.count}}</span></button>
      </div><p v-else class="text-sm text-light-on-surface-variant">当前项目还没有可展示的 Workflow Run。新任务会在创建时建立执行实例；存量任务会在首次阶段流转时建立追踪基线。</p>
    </div>
    </div>
    <div v-show="workspace==='runs'" class="desk">
      <aside class="ledger">
        <div class="tools">
          <div><strong>运行实例</strong><span>{{runsTotal}}</span></div>
          <input v-model="runSearch" type="search" placeholder="搜索任务、需求或 Run ID" aria-label="搜索运行实例" maxlength="200"/>
          <div class="filters">
            <button v-for="(title,key) in {'':'全部',ACTIVE:'运行中',COMPLETED:'已完成',CANCELLED:'已终止'}" :key="key" :aria-pressed="statusFilter===key" @click="statusFilter=key">{{title}}</button>
          </div>
          <button v-if="stageFilter" @click="stageFilter=''">{{stageFilter}} ×</button>
        </div>
        <div class="entries">
          <p v-if="!runs.length" class="p-5 text-sm">{{loading?'正在读取实例…':'暂无匹配的运行实例'}}</p>
          <button v-for="run in runs" :key="run.id" class="entry" :aria-pressed="selected?.id===run.id" @click="openRun(run)">
            <span><i :data-state="run.status"></i>{{labels[run.status]}} <time>{{formatTime(run.updated_at)}}</time></span>
            <strong>{{run.task_title}}</strong>
            <small>{{run.requirement_title}} · {{run.current_stage_key}}</small>
          </button>
        <div v-if="runsHasMore" class="p-3 border-t border-light-outline-variant text-center">
          <button class="h-9 px-4 rounded border border-light-outline-variant text-sm" :disabled="loadingMoreRuns" @click="loadMoreRuns">{{loadingMoreRuns?'正在加载…':'加载更多执行实例'}}</button>
          <p class="text-[11px] text-light-on-surface-variant mt-1">已显示 {{runs.length}} / {{runsTotal}} 条</p>
        </div>

        </div>
      </aside>
      <main class="inspector">
        <p v-if="executionCenterLoading" class="empty">正在读取执行轨迹…</p>
        <template v-else-if="selected">
          <div class="chart">
            <div class="eyeline"><span>{{labels[selected.status]}}　 /　 {{selected.requirement_title}}</span><code>{{selected.id}}</code></div>
            <h2>{{selected.task_title}}</h2>
            <button type="button" class="text-sm text-light-primary underline disabled:opacity-50" :disabled="!!mapIssue" :aria-describedby="mapIssue?'run-map-unavailable':undefined" @click="openRunEvidence(selected,$event)">查看本 Run 交付依据</button>
            <p v-if="mapIssue" id="run-map-unavailable" role="status" class="text-xs">{{mapIssue}}</p>
            <template v-if="executionCenter">
              <p class="stamp">{{ executionCenter.workflow_run.version_number ? '工作流 v'+executionCenter.workflow_run.version_number : '项目快照' }} · {{integrityLabels[executionCenter.workflow_run.snapshot_integrity] || executionCenter.workflow_run.snapshot_integrity}}</p>
              <p v-if="executionCenter.workflow_run.task_status" class="text-xs">
                当前 Run：{{labels[executionCenter.workflow_run.status] || executionCenter.workflow_run.status}} /
                {{executionCenter.workflow_run.current_stage_key}} · 任务状态：
                {{taskStatusMeta(executionCenter.workflow_run.task_status).label}} /
                {{executionCenter.workflow_run.task_progress ?? 0}}%
              </p>
              <section v-if="awaitingTerminalCheckpoint" aria-label="系统检查点待办" class="p-3 border border-light-outline-variant rounded-md space-y-1">
                <p role="status">已进入末尾的系统步骤，Run 尚未完成；任务状态和进度不会自动改变。</p>
                <p class="text-xs">{{isManager ? '请办理当前「执行系统步骤」。' : '请联系项目 Owner、Manager 或平台管理员办理系统步骤。'}}</p>
                <p class="text-xs">Run 完成后，有权审核人可在本 Run 的「确认任务交付」办理；交付证据、质量和门禁通过后，任务才会完成。</p>
              </section>

              <section v-if="executionCenter.manual_artifact_reworks?.length" aria-label="本 Run 人工返工记录"
                class="p-3 border border-light-outline-variant rounded-md space-y-2">
                <h3 class="font-semibold">本 Run 人工返工记录</h3>
                <p class="text-[12px]">这些记录不代表 Agent 执行，也不会推进或退回工作流。</p>
                <article v-for="item in executionCenter.manual_artifact_reworks" :key="item.id" class="text-[12px] break-all">
                  <p>{{ item.status === 'OPEN' ? '待重交' : '已重交' }} · 责任人 {{ item.responsible_name }} · {{ item.id }}</p>
                  <p>原版本 v{{ item.source_version_number }}（{{ item.source_version_id }}） · 审核 {{ item.source_review_event_id }}</p>
                  <p class="whitespace-pre-wrap">原驳回原因：{{ item.source_review_reason }}</p>
                  <p v-if="item.replacement_version_id">重交版本 v{{ item.replacement_version_number }}（{{ item.replacement_version_id }}）</p>
                </article>
              </section>
              <section v-if="executionCenter.workflow_run.version_number !== null && executionCenter.workflow_run.status === 'COMPLETED' && executionCenter.delivery"
                aria-label="任务交付状态" class="p-3 border border-light-outline-variant rounded-md">
                <p role="status">{{ executionCenter.delivery.status === 'DONE' ? '任务已交付' : executionCenter.delivery.status === 'PENDING' ? '运行已完成，任务待交付' : '此运行不能用于任务收尾' }}</p>
                <template v-if="executionCenter.delivery.status === 'PENDING'">
                  <p class="text-xs">任务交付仍需审核交付物，并满足质量和风险要求。</p>
                  <button v-if="executionCenter.delivery.can_finalize" type="button" :disabled="finalizingDelivery || recheckingDelivery || !!(deliveryError && !deliveryError.canSubmit)"
                    class="mt-2 px-3 py-1 rounded bg-light-primary text-white text-xs" @click="finalizeRunDelivery">确认任务交付</button>
                  <p v-else class="text-xs">当前账号不能确认此任务交付。请联系具有该任务审核权限的成员；不需要补走旧任务流转。</p>
                  <div v-if="deliveryError" class="mt-2 space-y-1 text-xs">
                    <p role="alert">上次提交结果：{{ deliveryError.last }}</p>
                    <p role="status">当前核对：{{ deliveryError.current }}</p>
                    <button type="button" class="text-light-primary underline" :disabled="recheckingDelivery"
                      @click="recheckRunDelivery">重新核对此 Run（只读）</button>
                  </div>
                </template>
              </section>

              <div ref="rail" class="rail" aria-label="实际运行路径">
                <button v-for="(step,index) in executionCenter.steps" :key="step.id" :data-state="step.status" :aria-pressed="inspected?.id===step.id" @click="focusedStep=step.id">
                  <small>{{step.rework.is_rework?'↶ 返工':labels[step.definition.node_type] || '步骤'}} · {{String(index+1).padStart(2,'0')}}</small>
                  <b>{{step.status==='COMPLETED'?'✓':step.status==='REJECTED'?'×':step.status==='PAUSED'?'Ⅱ':'●'}}</b>
                  <strong>{{step.definition.name||step.step_key}}</strong>
                  <span>{{labels[step.status]||step.status}}</span>
                </button>
              </div>
            </template>
            <p v-else>执行轨迹读取失败，请刷新重试。</p>
          </div>
          <div v-if="executionCenter" class="facts">
            <div class="focus" v-if="inspected">
              <h3>步骤详情</h3>
                  <div v-for="step in [inspected]" :key="'step-detail-'+step.id" class="rounded border border-light-outline-variant p-2">
                    <div class="flex flex-wrap items-center justify-between gap-2">
                      <div><p class="text-[11px] font-semibold">{{step.definition.name||step.step_key}}</p><p class="text-[10px] text-light-on-surface-variant">{{labels[step.definition.node_type] || step.definition.node_type}} · {{labels[step.status] || step.status}} · 第 {{step.attempt_no}} 次执行</p>
                        <p v-if="step.definition.agent_id" class="text-xs">{{step.definition.agent_name}} · 负责人 {{step.definition.owner_name || step.definition.owner_member_id}}</p>
                      </div>
                      <div v-if="step.status==='READY'||step.status==='RUNNING'||step.status==='PAUSED'" class="flex flex-wrap gap-1">
                        <button v-if="isManager && step.status!=='PAUSED'" class="h-7 px-2 rounded border border-light-outline-variant text-[10px]" @click="interveneRuntimeStep(step,'pause')">暂停介入</button>
                        <button v-else-if="isManager" class="h-7 px-2 rounded border border-light-outline-variant text-[10px]" @click="interveneRuntimeStep(step,'resume')">恢复执行</button>
                      </div>
                      <div v-if="step.status==='COMPLETED' && Array.isArray(step.definition.next_keys) && step.definition.next_keys.length>1 && !step.definition.node_config?.gate?.enabled && !executionCenter.branch_selections.some(b=>b.step_instance_id===step.id) && executionCenter.workflow_run.status==='ACTIVE'" class="flex flex-wrap gap-1">
                        <span class="text-[10px] text-light-on-surface-variant self-center">选择分支：</span>
                        <template v-for="target in step.definition.next_keys" :key="'branch-'+step.id+'-'+target"><button v-if="isManager" class="h-7 px-2 rounded border border-light-outline-variant text-[10px]" @click="selectRuntimeBranch(step,target)">{{target}}</button></template>
                      </div>
                      <button v-if="isManager && step.status==='READY' && step.definition.node_type==='SYSTEM' && step.id===executionCenter.workflow_run.current_step_instance_id" class="h-7 px-2 rounded bg-light-primary text-white text-xs" @click="executeRuntimeStep(step.id,'system')">执行系统步骤</button>
                      <button v-if="isManager && step.status==='READY' && step.definition.node_type==='AGENT' && step.id===executionCenter.workflow_run.current_step_instance_id && !executionCenter.agent_executions.some(e => e.step_instance_id===step.id)" class="h-7 px-2 rounded bg-light-primary text-white text-xs" @click="executeRuntimeStep(step.id,'agent')">提交 Agent 执行</button>
                      <button v-if="step.status==='READY' && (step.definition.node_type==='MANUAL'||step.definition.node_type==='HUMAN') && Array.isArray(step.definition.actor_member_ids) && step.definition.actor_member_ids.includes(appState.me?.id)" class="h-7 px-2 rounded bg-light-primary text-white text-[10px]" :disabled="confirmingHumanStage" @click="confirmHumanStage('start',step.id)">确认开始人工阶段 · {{step.definition.name || step.step_key}}</button>
                    </div>
                    <p v-if="step.definition.node_type==='MANUAL' || step.definition.node_type==='HUMAN'" class="mt-2 text-xs">
                      这是负责人对阶段的人工确认。记录的是点击时刻，不会启动 Agent，也不是上传制品的前置许可。
                    </p>
                    <p v-if="step.id===executionCenter.workflow_run.current_step_instance_id && step.status==='READY' &&
                      (step.definition.node_type==='MANUAL' || step.definition.node_type==='HUMAN') && hasRecordedTaskArtifact" class="mt-1 text-xs">
                      本 Run 已有任务制品记录，但当前人工阶段尚未确认。时间线分别保留制品和人工确认的真实时间。
                    </p>
                    <div v-for="human in executionCenter.human_executions.filter(item=>item.step_instance_id===step.id)" :key="human.id" class="mt-2 flex items-center justify-between gap-2 text-[10px]">
                      <span>人工记录 · {{human.actor_name||human.actor_member_id}} · {{labels[human.status] || human.status}}</span>
                      <button v-if="human.status==='RUNNING' && human.actor_member_id===appState.me?.id" class="h-7 px-2 rounded border border-light-outline-variant" :disabled="confirmingHumanStage" @click="confirmHumanStage('complete',human.id)">确认完成人工阶段 · {{step.definition.name || step.step_key}}</button>
                    </div>
                  </div>

              <p v-for="job in executionCenter.agent_executions.filter(j=>j.step_instance_id===inspected?.id)" :key="job.id">{{job.profile_key}} · {{job.worker_outcome || job.status}} · {{job.id}}</p>
            </div>
              <div v-if="executionCenter.gates.some(g=>g.step_instance_id===inspected?.id)" class="rounded-md bg-light-surface-container-low p-3">
                <p class="text-[11px] font-semibold mb-2">审批决策</p>
                <div v-if="executionCenter.gates.length" class="space-y-2">
                  <div v-for="gate in executionCenter.gates.filter(g=>g.step_instance_id===inspected?.id)" :key="'gate-action-'+gate.id" class="rounded border border-light-outline-variant p-2 flex flex-wrap items-center justify-between gap-2">
                    <div><p class="text-[11px] font-medium">{{gate.gate_key}}</p><p class="text-[10px] text-light-on-surface-variant">{{gate.status}}</p>
                      <p v-for="decision in executionCenter.gate_decisions.filter(d=>d.gate_instance_id===gate.id)" :key="decision.id" class="text-[10px]">{{decision.decided_by_name || decision.decided_by_member_id}} · {{decision.comment}}</p>
                    </div>
                    <div v-if="gate.status==='WAITING' && gate.approvers.some(a => a.member_id===appState.me?.id)" class="flex gap-1">
                      <button class="h-7 px-2 rounded bg-light-primary text-white text-[10px]" @click="decideRuntimeGate(gate,'APPROVED')">批准</button>
                      <button class="h-7 px-2 rounded border border-light-outline-variant text-[10px]" @click="decideRuntimeGate(gate,'REJECTED')">驳回返工</button>
                    </div>
                  </div>
                </div>
                <p v-else class="text-[10px] text-light-on-surface-variant">暂无 Gate。</p>
              </div>
              <div v-if="executionCenter.artifacts.some(a=>a.step_instance_id===inspected?.id)" class="rounded-md bg-light-surface-container-low p-3">
                <p class="text-[11px] font-semibold mb-2">产物与审核</p>
                <div v-if="executionCenter.artifacts.length" class="space-y-2">
                  <div v-for="artifact in executionCenter.artifacts.filter(a=>a.step_instance_id===inspected?.id)" :key="'artifact-action-'+artifact.id" class="rounded border border-light-outline-variant p-2 flex flex-wrap items-center justify-between gap-2">
                    <div class="min-w-0"><p class="text-[11px] font-medium truncate">{{artifact.title}}</p><p class="text-[10px] text-light-on-surface-variant">{{artifact.review_status||'PENDING'}} · {{artifact.artifact_type}}</p>
                      <p v-for="rev in executionCenter.artifact_revisions.filter(r=>r.artifact_id===artifact.id)" :key="rev.id" class="text-[10px] break-all">Revision {{rev.revision_number}} · {{rev.uri}}</p>
                      <p v-for="review in executionCenter.agent_reviews.filter(r=>r.artifact_id===artifact.id)" :key="review.id" class="text-[10px]">{{review.reviewer_name || review.reviewer_member_id}} · {{review.decision}} {{review.comment}}</p>
                    </div>
                    <div v-if="(isManager||isReviewer) && (!artifact.review_status || artifact.review_status==='PENDING')" class="flex gap-1">
                      <button class="h-7 px-2 rounded bg-light-primary text-white text-[10px]" @click="reviewRuntimeArtifact(artifact,'APPROVED')">通过</button>
                      <button class="h-7 px-2 rounded border border-light-outline-variant text-[10px]" @click="reviewRuntimeArtifact(artifact,'REJECTED')">驳回</button>
                    </div>
                  </div>
                </div>
                <p v-else class="text-[10px] text-light-on-surface-variant">暂无 Artifact。</p>
              </div>
              <div class="rounded-md bg-light-surface-container-low p-3">
                <p class="text-[11px] font-semibold mb-2">执行时间线</p>
                <div v-if="executionCenter.timeline.length" class="space-y-2 max-h-80 overflow-auto">
                  <div v-for="item in executionCenter.timeline" :key="item.kind+'-'+item.id" class="flex gap-2 text-[10px] border-l-2 border-light-outline-variant pl-3">
                    <div class="min-w-0">
                      <p class="font-medium">{{item.kind==='HUMAN_EXECUTION' ? '人工阶段开始确认' : item.title}}<span v-if="item.payload.stage_name"> · {{item.payload.stage_name}}</span><span v-if="item.payload.version_number"> · v{{item.payload.version_number}}</span> <span v-if="item.status && item.kind!=='HUMAN_EXECUTION'" class="text-light-primary">· {{labels[item.status] || item.status}}</span></p>
                      <p class="text-light-on-surface-variant">{{item.at?formatTime(item.at):'—'}} · {{item.kind}}</p>
                      <details v-if="item.payload.execution_id && (item.kind==='HUMAN_EXECUTION'||item.kind==='HUMAN_EXECUTION_COMPLETED')">
                        <summary>人工记录 ID</summary><code class="break-all">{{item.payload.execution_id}}</code>
                      </details>
                      <p v-if="item.payload.rework_of_step_instance_id" class="text-light-on-surface-variant">返工来源：{{item.payload.rework_of_step_instance_id}}</p>
                      <p v-if="item.payload.reviewer_name||item.payload.decided_by_name||item.payload.actor_name" class="text-light-on-surface-variant">{{item.payload.reviewer_name||item.payload.decided_by_name||item.payload.actor_name}}</p>
                    </div>
                  </div>
                </div>
                <p v-else class="text-[10px] text-light-on-surface-variant">暂无 执行时间线记录。</p>
              </div>

            <details v-if="executionCenter.rework_links.length || executionCenter.branch_selections.length">
              <summary>返工和分支记录</summary>
              <div class="rounded-md border border-light-outline-variant p-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p class="text-[11px] font-semibold">Workflow Loop / Rework 运行链</p>
                    <p class="mt-1 text-[10px] text-light-on-surface-variant">每次返工创建新的 Step Instance；历史 Step、Artifact、Review 不被覆盖。</p>
                  </div>
                  <span class="text-[10px] text-light-on-surface-variant">{{executionCenter.rework_links.length}} 条返工边 · {{executionCenter.rework_chains.length}} 条链路</span>
                </div>
                <div v-if="executionCenter.rework_links.length" class="mt-3 space-y-2">
                  <div v-for="link in executionCenter.rework_links" :key="'rework-link-'+link.to_step_instance_id" class="flex flex-wrap items-center gap-2 rounded-md bg-light-surface-container-low p-2 text-[10px]">
                    <span class="rounded bg-light-surface px-2 py-1">{{link.from_step_key}} · {{link.from_step_instance_id}}</span>
                    <span class="font-semibold text-light-primary">↩ 返工</span>
                    <span class="rounded bg-light-primary/10 px-2 py-1 text-light-primary">{{link.to_step_key}} · {{link.to_step_instance_id}}</span>
                    <span class="text-light-on-surface-variant">第 {{link.attempt_no}} 次实例</span>
                  </div>
                </div>
                <p v-else class="mt-2 text-[10px] text-light-on-surface-variant">当前 Run 尚未产生 Rework Step Instance。</p>
              </div>
              <div class="rounded-md border border-light-outline-variant p-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p class="text-[11px] font-semibold">Branch / Loop 决策轨迹</p>
                    <p class="mt-1 text-[10px] text-light-on-surface-variant">只展示 Runtime 已实际选择的配置路径，不根据节点名称推断业务阶段。</p>
                  </div>
                  <span class="text-[10px] text-light-on-surface-variant">{{executionCenter.branch_selections.length}} 次显式分支选择</span>
                </div>
                <div v-if="executionCenter.branch_selections.length" class="mt-3 space-y-2">
                  <div v-for="item in executionCenter.branch_selections" :key="'branch-selection-'+item.id" class="rounded-md bg-light-surface-container-low p-2">
                    <div class="flex flex-wrap items-center justify-between gap-2">
                      <span class="text-[11px] font-medium">→ {{item.selected_next_key}}</span>
                      <span class="text-[10px] text-light-on-surface-variant">{{item.created_at?formatTime(item.created_at):'—'}} · {{item.actor_member_id||'系统'}}</span>
                    </div>
                    <p class="mt-1 break-words text-[10px] text-light-on-surface-variant">{{item.comment}}</p>
                  </div>
                </div>
                <p v-else class="mt-2 text-[10px] text-light-on-surface-variant">当前 Run 尚未记录显式分支选择。</p>
              </div>

            </details>
          </div>
          <details class="archive"><summary>运行控制与重启历史</summary>
          <div v-if="selected.status!=='ACTIVE'&&isManager" class="mt-4 rounded-lg border border-light-outline-variant p-3">
            <p class="text-sm font-medium">重新执行 Workflow</p>
            <p class="text-xs text-light-on-surface-variant mt-1">创建全新的 Run，从原始快照首阶段开始；旧 Run 和审计事件不会被重置。需要填写原因。</p>
            <p v-if="selected.parent_run_id" class="mt-2 text-[11px] text-light-on-surface-variant">父级 Run：{{selected.parent_run_id}}</p>
            <div v-if="selected.child_runs?.length" class="mt-2 rounded-md bg-light-surface-container-low p-2">
              <p class="text-[11px] font-medium">后续重启 Run（{{selected.child_runs.length}}）</p>
              <div v-for="child in selected.child_runs" :key="child.id" class="mt-1 flex flex-wrap items-center justify-between gap-2 text-[10px]">
                <span class="font-mono break-all">{{child.id}} · {{child.current_stage_key}} · {{child.status}}</span>
                <button type="button" class="rounded border border-light-outline-variant px-2 py-1 text-[10px]" @click="openQueueRun(child.id)">打开</button>
              </div>
            </div>
            <p v-if="selected.restart_reason" class="mt-2 text-[11px] text-light-on-surface-variant">本 Run 重启原因：{{selected.restart_reason}}</p>
            <textarea v-model="restartReason" rows="2" maxlength="1000" placeholder="填写重新执行原因（必填）" class="mt-3 w-full rounded-lg border border-light-outline-variant bg-transparent p-2 text-sm"></textarea>
            <div class="mt-2 flex justify-end"><button class="h-9 px-3 rounded bg-light-primary text-white text-sm disabled:opacity-50" :disabled="restarting||!restartReason.trim()" @click="restartRun">{{restarting?'正在创建新 Run…':'创建新的 Workflow Run'}}</button></div>
          </div>
          <div v-if="selected.status==='ACTIVE'&&isManager" class="mt-4 rounded-lg border border-light-outline-variant p-3">
            <p class="text-sm font-medium">人工终止执行</p>
            <p class="text-xs text-light-on-surface-variant mt-1">仅结束当前 Workflow Run，不会修改 Task 状态。终止原因将写入不可变执行轨迹。</p>
            <textarea v-model="terminationReason" rows="2" maxlength="1000" placeholder="填写终止原因（必填）" class="mt-3 w-full rounded-lg border border-light-outline-variant bg-transparent p-2 text-sm"></textarea>
            <div class="mt-2 flex justify-end"><button class="h-9 px-3 rounded bg-light-error text-white text-sm disabled:opacity-50" :disabled="terminating||!terminationReason.trim()" @click="terminateRun">{{terminating?'正在终止…':'确认终止 Run'}}</button></div>
          </div>

          </details>
          <details class="archive"><summary>执行证据、审计与编排详情</summary>
          <div class="mt-5 rounded-lg border border-light-outline-variant p-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div><h3 class="text-sm font-semibold">SDLC 全链路追溯</h3><p class="mt-1 text-[10px] text-light-on-surface-variant">需求 → Task → Work Package → Agent Execution → Artifact → 人工审核</p></div>
              <span class="text-[10px] text-light-on-surface-variant">{{sdlcTraceLoading?'加载中…':sdlcTrace?'已关联':'暂无追溯数据'}}</span>
            </div>
            <div v-if="sdlcTrace" class="mt-3 space-y-2">
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <div class="rounded-md bg-light-surface-container-low p-2"><p class="text-[10px] text-light-on-surface-variant">正式需求</p><p class="text-xs font-medium">{{sdlcTrace.requirement.title}}</p><p class="text-[10px] text-light-on-surface-variant break-all">{{sdlcTrace.requirement.id}}</p></div>
                <div class="rounded-md bg-light-surface-container-low p-2"><p class="text-[10px] text-light-on-surface-variant">Task</p><p class="text-xs font-medium">{{sdlcTrace.task.title}} · {{sdlcTrace.task.status}} · {{sdlcTrace.task.progress}}%</p><p class="text-[10px] text-light-on-surface-variant break-all">{{sdlcTrace.task.id}}</p></div>
              </div>
              <div v-if="sdlcTrace.lineage_runs.length" class="rounded-md bg-light-surface-container-low p-2">
                <p class="text-[11px] font-medium">Workflow Run 重启 / 返工链（{{sdlcTrace.lineage_runs.length}}）</p>
                <div v-for="(lineage,index) in sdlcTrace.lineage_runs" :key="lineage.id" class="mt-2 border-t border-light-outline-variant pt-2">
                  <p class="text-[11px] font-medium">{{index===0?'原始执行':lineage.parent_run_id?'后续重启':'关联执行'}} · {{lineage.current_stage_key}} · {{lineage.status}}</p>
                  <p class="text-[10px] text-light-on-surface-variant break-all">Run {{lineage.id}} · Task {{lineage.task_id}} · {{lineage.started_at?formatTime(lineage.started_at):'—'}}</p>
                  <p v-if="lineage.restart_reason" class="text-[10px] text-light-on-surface-variant">重启原因：{{lineage.restart_reason}}</p>
                </div>
              </div>
              <div v-if="sdlcTrace.tasks.length>1" class="rounded-md bg-light-surface-container-low p-2">
                <p class="text-[11px] font-medium">关联 Task（{{sdlcTrace.tasks.length}}）</p>
                <div v-for="task in sdlcTrace.tasks" :key="task.id" class="mt-2 border-t border-light-outline-variant pt-2">
                  <p class="text-[11px]">{{task.title}} · {{task.status}} · {{task.progress}}%</p>
                  <p class="text-[10px] text-light-on-surface-variant break-all">{{task.id}}</p>
                </div>
              </div>
              <div v-if="sdlcTrace.work_packages.length" class="rounded-md bg-light-surface-container-low p-2">
                <p class="text-[11px] font-medium">Work Package（{{sdlcTrace.work_packages.length}}）</p>
                <div v-for="wp in sdlcTrace.work_packages" :key="wp.id" class="mt-2 border-t border-light-outline-variant pt-2">
                  <p class="text-[11px]">{{wp.child_task_title}} · {{wp.status}} · {{wp.child_task_status}}</p>
                  <p class="text-[10px] text-light-on-surface-variant break-all">WP {{wp.id}} · Correlation {{wp.correlation_id||'—'}} · Child Task {{wp.child_task_id}}</p>
                </div>
              </div>
              <div class="rounded-md bg-light-surface-container-low p-2">
                <p class="text-[11px] font-medium">Agent Execution（{{sdlcTrace.executions.length}}）</p>
                <div v-for="execution in sdlcTrace.executions" :key="execution.id" class="mt-2 border-t border-light-outline-variant pt-2">
                  <p class="text-[11px] font-medium">{{execution.profile_key||'Agent'}} · {{execution.stage_key}} · {{execution.worker_outcome||execution.status}}</p>
                  <p class="text-[10px] text-light-on-surface-variant break-all">Run {{execution.workflow_run_id}} · Task {{execution.task_id}} · Execution {{execution.id}} · 返工来源 {{execution.retry_of_execution_id||'—'}}{{execution.superseded_by_execution_id?' · 已被后续执行替代':''}}</p>
                  <div v-for="artifact in execution.artifacts" :key="artifact.id" class="mt-1 pl-2 text-[10px] text-light-on-surface-variant">
                    <p>{{artifact.title||artifact.id}} · {{artifact.review_status}} · 审核人 {{artifact.reviewed_by_member_id||'—'}} · {{artifact.reviewed_at?formatTime(artifact.reviewed_at):'未审核'}}</p>
                    <p v-if="artifact.review_comment">审核意见：{{artifact.review_comment}}</p>
                  </div>
                </div>
              </div>
              <div v-if="isManager" class="rounded-md border border-light-outline-variant p-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-xs font-semibold">GitLab 研发证据连接</p>
                  <span class="text-[10px] text-light-on-surface-variant">{{gitlabIntegration.configured?(gitlabIntegration.enabled?'已启用':'已停用'):'尚未配置'}}</span>
                </div>
                <div class="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <label class="text-[10px] text-light-on-surface-variant">GitLab API 地址
                    <input v-model="gitlabIntegration.base_url" class="mt-1 w-full rounded border border-light-outline-variant bg-transparent px-2 py-1.5 text-xs" placeholder="https://gitlab.com/api/v4">
                  </label>
                  <label class="text-[10px] text-light-on-surface-variant">GitLab Project ID / 路径
                    <input v-model="gitlabIntegration.gitlab_project_id" class="mt-1 w-full rounded border border-light-outline-variant bg-transparent px-2 py-1.5 text-xs" placeholder="group/project">
                  </label>
                  <label class="text-[10px] text-light-on-surface-variant">Token 环境变量名（不填写 Token 本身）
                    <input v-model="gitlabIntegration.token_secret_ref" class="mt-1 w-full rounded border border-light-outline-variant bg-transparent px-2 py-1.5 text-xs" placeholder="DAEP_GITLAB_ACCESS_TOKEN">
                  </label>
                  <label class="flex items-center gap-2 self-end pb-1 text-xs">
                    <input v-model="gitlabIntegration.enabled" type="checkbox"> 启用 GitLab 同步
                  </label>
                </div>
                <div class="mt-2 flex flex-wrap items-center justify-between gap-2">
                  <p class="text-[10px] text-light-on-surface-variant">{{gitlabIntegration.token_configured?'服务端 Token 已配置':'服务端尚未找到对应 Token 环境变量'}} · 主机需加入 DAEP_GITLAB_ALLOWED_HOSTS 白名单</p>
                  <button class="h-8 rounded bg-light-primary px-3 text-xs text-white disabled:opacity-50" :disabled="savingGitlabIntegration||gitlabIntegrationLoading||!gitlabIntegration.gitlab_project_id.trim()||!gitlabIntegration.token_secret_ref.trim()" @click="saveGitLabIntegration">{{savingGitlabIntegration?'正在保存…':'保存 GitLab 配置'}}</button>
                </div>
              </div>
              <div v-if="sdlcTrace.artifacts.length" class="rounded-md bg-light-surface-container-low p-2">
                <p class="text-[11px] font-medium">正式交付物与研发验证证据（{{sdlcTrace.artifacts.length}} 个版本记录）</p>
                <div v-for="artifact in sdlcTrace.artifacts" :key="artifact.artifact_version_id||artifact.artifact_id" class="mt-2 border-t border-light-outline-variant pt-2">
                  <p class="text-[11px] font-medium">{{artifact.artifact_type}} · V{{artifact.version_number??'—'}} · {{artifact.review_status||'未审核'}}</p>
                  <p class="text-[10px] text-light-on-surface-variant break-all">Artifact {{artifact.artifact_id}} · Task {{artifact.task_id}} · 审核人 {{artifact.reviewed_by_member_id||'—'}}</p>
                  <div class="mt-2 flex flex-wrap items-center gap-2">
                    <button class="h-7 rounded border border-light-outline-variant px-2 text-[10px] disabled:opacity-50" :disabled="!!syncingGitlabArtifactId||!gitlabIntegration.configured||!gitlabIntegration.enabled" @click="syncGitLabEvidence(artifact.artifact_id)">{{syncingGitlabArtifactId===artifact.artifact_id?'正在同步…':'同步 GitLab 研发证据'}}</button>
                    <span v-if="engineeringEvidenceByArtifact[artifact.artifact_id]?.latest" class="text-[10px] text-light-on-surface-variant">最近同步：{{formatTime(engineeringEvidenceByArtifact[artifact.artifact_id].latest.fetched_at)}}</span>
                  </div>
                  <div v-if="engineeringEvidenceByArtifact[artifact.artifact_id]?.latest?.sync_status==='SUCCEEDED'" class="mt-2 rounded border border-light-outline-variant p-2">
                    <p class="text-[10px] font-semibold">GitLab 实时证据快照 · {{engineeringEvidenceByArtifact[artifact.artifact_id].latest?.evidence?.commit_sha}}</p>
                    <div class="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[10px]">
                      <a v-if="engineeringEvidenceByArtifact[artifact.artifact_id].latest?.evidence?.commit?.web_url" :href="engineeringEvidenceByArtifact[artifact.artifact_id].latest?.evidence?.commit?.web_url" target="_blank" rel="noopener noreferrer" class="text-light-primary underline">Commit</a>
                      <a v-if="engineeringEvidenceByArtifact[artifact.artifact_id].latest?.evidence?.pipeline?.web_url" :href="engineeringEvidenceByArtifact[artifact.artifact_id].latest?.evidence?.pipeline?.web_url" target="_blank" rel="noopener noreferrer" class="text-light-primary underline">Pipeline · {{engineeringEvidenceByArtifact[artifact.artifact_id].latest?.evidence?.pipeline?.status}}</a>
                      <a v-for="mr in (engineeringEvidenceByArtifact[artifact.artifact_id].latest?.evidence?.merge_requests||[])" :key="mr.id" :href="mr.web_url" target="_blank" rel="noopener noreferrer" class="text-light-primary underline">MR !{{mr.iid}} · {{mr.state}}</a>
                    </div>
                    <p v-if="engineeringEvidenceByArtifact[artifact.artifact_id].latest?.evidence?.test_report?.total" class="mt-1 text-[10px] text-light-on-surface-variant">测试：{{engineeringEvidenceByArtifact[artifact.artifact_id].latest?.evidence?.test_report?.total?.success||0}} 通过 · {{engineeringEvidenceByArtifact[artifact.artifact_id].latest?.evidence?.test_report?.total?.failed||0}} 失败</p>
                    <p class="mt-1 text-[10px] text-light-on-surface-variant">快照历史 {{engineeringEvidenceByArtifact[artifact.artifact_id].items.length}} 条；仅作研发证据，不替代人工 Artifact 审批。</p>
                  </div>
                  <p v-else-if="engineeringEvidenceByArtifact[artifact.artifact_id]?.latest?.sync_status==='FAILED'" class="mt-1 text-[10px] text-light-error">最近一次 GitLab 同步失败：{{engineeringEvidenceByArtifact[artifact.artifact_id].latest?.error_code}}</p>
                  <p v-if="artifact.commit_sha" class="text-[10px] text-light-on-surface-variant break-all">Git Commit：{{artifact.commit_sha}}</p>
                  <div class="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-[10px]">
                    <a v-if="artifact.engineering_evidence.submitted_evidence.merge_request_url" :href="String(artifact.engineering_evidence.submitted_evidence.merge_request_url)" target="_blank" rel="noopener noreferrer" class="text-light-primary underline">查看 Merge Request</a>
                    <a v-if="artifact.engineering_evidence.submitted_evidence.pipeline_url" :href="String(artifact.engineering_evidence.submitted_evidence.pipeline_url)" target="_blank" rel="noopener noreferrer" class="text-light-primary underline">查看 CI Pipeline</a>
                    <a v-if="artifact.engineering_evidence.submitted_evidence.test_report_url" :href="String(artifact.engineering_evidence.submitted_evidence.test_report_url)" target="_blank" rel="noopener noreferrer" class="text-light-primary underline">查看测试报告</a>
                  </div>
                  <p v-if="artifact.engineering_evidence.submitted_evidence.pipeline_status||artifact.engineering_evidence.submitted_evidence.test_status||artifact.engineering_evidence.submitted_evidence.coverage_percent!==undefined" class="mt-1 text-[10px] text-light-on-surface-variant">
                    提交的验证信息：Pipeline {{artifact.engineering_evidence.submitted_evidence.pipeline_status||'—'}} · 测试 {{artifact.engineering_evidence.submitted_evidence.test_status||'—'}} · 覆盖率 {{artifact.engineering_evidence.submitted_evidence.coverage_percent??'—'}}%
                  </p>
                  <p v-if="artifact.engineering_evidence.source==='not_provided'" class="mt-1 text-[10px] text-light-on-surface-variant">尚未提交 MR / Pipeline / 测试报告关联信息。</p>
                </div>
              </div>
              <p class="text-[10px] text-light-on-surface-variant">研发证据区分提交时声明的数据与 GitLab API 实际同步的历史快照；外部 Pipeline 成功不会自动审批 Artifact 或推进 Workflow。</p>
            </div>
            <p v-else-if="!sdlcTraceLoading" class="mt-2 text-[11px] text-light-on-surface-variant">无法读取链路详情；原有阶段时间线和执行列表仍可独立使用。</p>
          </div>
          <div class="mt-5 space-y-0">
            <div v-if="selected.events_has_more" class="pb-4">
              <button class="h-8 px-3 rounded border border-light-outline-variant text-xs" :disabled="loadingOlderEvents" @click="loadOlderEvents">{{loadingOlderEvents?'正在加载…':'加载更早的事件'}}</button>
              <span class="ml-2 text-[11px] text-light-on-surface-variant">已加载 {{selected.events.length}} / {{selected.events_total}} 条</span>
            </div>
            <div v-for="(ev,index) in selected.events" :key="ev.id" class="relative pl-6 pb-5 last:pb-0">
              <span class="absolute left-[5px] top-1 w-2.5 h-2.5 rounded-full bg-light-primary"></span><span v-if="index!==selected.events.length-1" class="absolute left-[9px] top-4 bottom-0 border-l border-light-outline-variant"></span>
              <p class="text-sm font-medium">{{ev.event_type==='RUN_STARTED'?'任务创建 · Workflow 启动':ev.event_type==='RUN_BASELINED'?'首次纳入执行追踪':ev.event_type==='RUN_RESTARTED'?'Workflow Run 重新启动':ev.event_type==='RUN_TERMINATED'?'人工终止执行':(ev.from_stage_key||'起点')+' → '+ev.to_stage_key}}</p>
              <p class="text-xs text-light-on-surface-variant mt-1">{{formatTime(ev.created_at)}} · {{ev.actor_type==='AGENT'?'Agent':ev.actor_type==='MEMBER'?'人工成员':'系统'}} · {{ev.actor_member_id||'系统事件'}} · 序号 {{ev.sequence_no??'—'}}</p>
              <div v-if="ev.from_stage_key&&ev.event_type==='STAGE_TRANSITIONED'" class="mt-2 flex flex-wrap items-center gap-2 text-[10px]">
                <span class="rounded bg-light-surface-container px-2 py-1">目标节点：{{eventTargetNodeType(ev)}}</span>
                <span class="rounded bg-light-surface-container px-2 py-1">{{eventDecisionLabel(ev)}}</span>
              </div>
              <p v-if="ev.comment" class="text-xs mt-1 text-light-on-surface-variant">{{ev.comment}}</p>
              <div v-if="eventAcceptanceAudit(ev)" class="mt-2 rounded-lg border border-light-outline-variant bg-light-surface-container-low p-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-xs font-semibold">阶段验收快照 · {{eventAcceptanceAudit(ev)?.stage_key}}</p>
                  <span class="text-[10px] text-light-on-surface-variant">{{eventAcceptanceAudit(ev)?.stage_acceptance.accepted_execution_count||0}} / {{eventAcceptanceAudit(ev)?.stage_acceptance.execution_count||0}} 个 Agent 通过</span>
                </div>
                <p class="mt-1 text-[10px] text-light-on-surface-variant">决策：{{eventAcceptanceAudit(ev)?.stage_decision}} · 操作人：{{eventAcceptanceAudit(ev)?.actor_member_id}} · {{formatTime(eventAcceptanceAudit(ev)?.advanced_at||'')}}</p>
                <div v-for="execution in (eventAcceptanceAudit(ev)?.executions||[])" :key="execution.execution_id" class="mt-2 border-t border-light-outline-variant pt-2">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <p class="text-[11px] font-medium break-all">{{execution.profile_key||'Agent'}} · {{execution.execution_id}} · {{execution.worker_outcome||execution.status||'未知'}}</p>
                    <button type="button" class="shrink-0 text-[10px] text-light-primary" @click="openRelatedExecution({id:execution.execution_id,workflow_run_id:selected.id} as AgentExecution)">定位 Execution</button>
                  </div>
                  <div v-for="artifact in execution.artifacts" :key="artifact.artifact_id" class="mt-1 pl-2 text-[10px] text-light-on-surface-variant">
                    <p>{{artifact.title||artifact.artifact_id}} · {{artifact.review_status}} · 审核人 {{artifact.reviewer_member_id||'—'}} · {{artifact.reviewed_at?formatTime(artifact.reviewed_at):'未审核'}}</p>
                    <p v-if="artifact.review_comment" class="mt-0.5">审核意见：{{artifact.review_comment}}</p>
                  </div>
                </div>
              </div>
            </div>
          </div>
          <div class="mt-5 border-t border-light-outline-variant pt-4">
            <div class="flex items-center justify-between gap-2"><h3 class="text-sm font-semibold">该 Run 的统一审计事件</h3><span class="text-xs text-light-on-surface-variant">已加载 {{selectedRunAuditEvents.length}} / {{selectedRunAuditMeta.total}} 条</span></div>
            <p class="mt-1 text-[11px] text-light-on-surface-variant">合并 Worker 回报、成员干预、交付物审核和 Worker 执行事件；敏感凭证字段已脱敏。</p>
            <div v-if="selectedRunAuditEvents.length" class="mt-2 space-y-2">
              <article v-for="event in selectedRunAuditEvents" :key="event.id" class="rounded-md bg-light-surface-container-low p-2">
                <div class="flex flex-wrap items-center justify-between gap-2"><span class="text-xs font-medium">{{auditEventLabel(event)}}</span><span class="text-[10px] text-light-on-surface-variant">{{event.actor_type==='WORKER'?'Worker':'Human / System'}} · {{formatTime(event.created_at)}}</span></div>
                <p class="mt-1 text-[10px] text-light-on-surface-variant">Execution {{event.execution_id||'—'}} · Worker {{event.worker_id||'—'}} · Actor {{event.actor_member_id||'—'}}</p>
                <p v-if="auditEventSummary(event)" class="mt-1 text-[10px] text-light-on-surface-variant">{{auditEventSummary(event)}}</p>
              </article>
            </div>
            <p v-else class="mt-2 text-[11px] text-light-on-surface-variant">该 Run 暂无统一审计事件。</p>
            <div v-if="selectedRunAuditMeta.has_more" class="mt-3 flex justify-center">
              <button class="h-8 px-3 rounded border border-light-outline-variant text-xs" :disabled="loadingMoreRunAudit" @click="loadMoreRunAuditEvents">{{loadingMoreRunAudit?'正在加载…':'加载更多审计事件'}}</button>
            </div>
          </div>          <div v-if="selectedExecutionStageFlow.length" class="mt-5 border-t border-light-outline-variant pt-4">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 class="text-sm font-semibold">当前 Run 阶段执行轨迹</h3>
                <p class="mt-1 text-[10px] text-light-on-surface-variant">按 Run 的不可变 Workflow 快照展示全部阶段；区分已完成、当前、待进入和人工驳回返工节点。阶段节点可定位下方执行记录。</p>
              </div>
              <span class="text-[10px] text-light-on-surface-variant">{{selectedExecutionStageFlow.length}} 个流程阶段 · {{selectedExecutions.length}} 条 Execution</span>
            </div>
            <div class="mt-4 overflow-x-auto pb-1">
              <div class="flex min-w-max items-stretch gap-2">
                <template v-for="(item,index) in selectedExecutionStageFlow" :key="item.stage_key">
                  <div class="w-56 rounded-lg border border-light-outline-variant bg-light-surface-container-low p-3" :class="item.state==='CURRENT'?'border-light-primary ring-1 ring-light-primary/30':item.state==='REWORK'?'border-light-error/50':''">
                    <div class="flex items-center justify-between gap-2">
                      <span class="text-[10px] text-light-on-surface-variant">阶段 {{index+1}}</span>
                      <span class="rounded-full bg-light-surface-container px-2 py-1 text-[9px]">{{item.executions.length}} 次执行</span>
                    </div>
                    <button type="button" class="mt-2 w-full text-left" @click="focusStageExecutions(item.stage_key)">
                      <span class="block text-sm font-semibold">{{item.name}}</span>
                      <span class="mt-1 block break-all font-mono text-[9px] text-light-on-surface-variant">{{item.stage_key}}</span>
                      <span class="mt-2 block text-[10px] font-medium" :class="item.state==='REWORK'?'text-light-error':item.state==='CURRENT'?'text-light-primary':'text-light-on-surface-variant'">{{executionFlowState(item)}}</span>
                      <span class="mt-1 block text-[9px] text-light-on-surface-variant">{{item.nodeType}} · 点击定位执行</span>
                       <span v-if="item.nodeType==='Agent 节点'&&!item.executions.length&&item.state==='CURRENT'" class="mt-1 block text-[9px] text-light-on-surface-variant">等待 Orchestrator 生成执行计划；未代表外部 Runtime 已启动</span>
                       <span v-else-if="item.nodeType==='系统节点'" class="mt-1 block text-[9px] text-light-on-surface-variant">由 DAEP 系统规则处理，不调用外部 Agent</span>
                       <span v-else-if="item.nodeType==='脚本节点'" class="mt-1 block text-[9px] text-light-on-surface-variant">脚本节点状态以受控执行器配置与执行回报为准</span>
                    </button>
                    <div class="mt-2 space-y-1">
                      <button v-for="execution in item.executions" :key="execution.id" type="button" class="w-full rounded border border-light-outline-variant bg-light-surface p-2 text-left hover:border-light-primary/50" @click="openRelatedExecution(execution)">
                        <p class="break-all font-mono text-[9px]">{{execution.id}}</p>
                        <p class="mt-1 text-[9px] text-light-on-surface-variant">{{execution.worker_outcome||execution.status}}</p>
                        <p v-if="execution.retry_of_execution_id" class="mt-1 text-[9px] text-light-primary">↳ 返工来源：{{execution.retry_of_execution_id}}</p>
                      </button>
                    </div>
                    <div class="mt-2 flex flex-wrap gap-1 text-[9px]">
                      <span v-if="item.review.approved" class="rounded bg-success-container text-on-success-container px-1.5 py-1">通过 {{item.review.approved}}</span>
                      <span v-if="item.review.rejected" class="rounded bg-light-error-container px-1.5 py-1 text-light-on-error-container">驳回 {{item.review.rejected}}</span>
                      <span v-if="item.review.pending" class="rounded bg-warning-container text-on-warning-container px-1.5 py-1">待审 {{item.review.pending}}</span>
                    </div>
                  </div>
                  <div v-if="index<selectedExecutionStageFlow.length-1" class="flex items-center px-1 text-light-primary text-lg">→</div>
                </template>
              </div>
            </div>
          </div>

          <div class="mt-5 border-t border-light-outline-variant pt-4">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3 class="text-sm font-semibold">Task 全生命周期执行追溯</h3>
              <span class="text-xs text-light-on-surface-variant">{{taskHistoryExecutions.length}} 条历史执行</span>
            </div>
            <p class="mt-1 text-xs text-light-on-surface-variant">跨越该 Task 的全部 Workflow Run 汇总执行记录与交付物审核结果。这里用于查看完整历史，不会把旧执行的失败或驳回状态折算成当前执行状态。</p>
            <div v-if="!loadingTaskHistory&&taskHistoryExecutions.length" class="mt-3 grid grid-cols-2 gap-2 xl:grid-cols-4">
              <div class="rounded-md bg-light-surface-container-low p-3"><p class="text-[10px] text-light-on-surface-variant">累计执行次数</p><p class="mt-1 text-lg font-semibold">{{taskHistorySummary.executions}}</p><p class="text-[10px] text-light-on-surface-variant">其中返工 {{taskHistorySummary.reworkExecutions}} 次</p></div>
              <div class="rounded-md bg-light-surface-container-low p-3"><p class="text-[10px] text-light-on-surface-variant">交付物审核通过率</p><p class="mt-1 text-lg font-semibold">{{taskHistorySummary.approvalRate===null?'暂无数据':taskHistorySummary.approvalRate.toFixed(1)+'%'}}</p><p class="text-[10px] text-light-on-surface-variant">{{taskHistorySummary.approved}} 通过 / {{taskHistorySummary.rejected}} 驳回 / {{taskHistorySummary.pending}} 待审</p></div>
              <div class="rounded-md bg-light-surface-container-low p-3"><p class="text-[10px] text-light-on-surface-variant">累计交付物</p><p class="mt-1 text-lg font-semibold">{{taskHistorySummary.artifactCount}}</p><p class="text-[10px] text-light-on-surface-variant">按历史执行记录汇总</p></div>
              <div class="rounded-md bg-light-surface-container-low p-3"><p class="text-[10px] text-light-on-surface-variant">累计执行周期</p><p class="mt-1 text-lg font-semibold">{{formatElapsed(taskHistorySummary.elapsedSeconds)}}</p><p class="text-[10px] text-light-on-surface-variant">{{taskHistorySummary.reportedDurations}} 条有 Worker 完成时间；按创建至回报计算</p></div>
            </div>
            <div v-if="!loadingTaskHistory&&taskHistorySummary.rejectionReasons.length" class="mt-3 rounded-md border border-light-outline-variant p-3">
              <p class="text-xs font-medium">高频驳回原因（最多 5 项）</p>
              <div class="mt-2 space-y-2">
                <div v-for="reason in taskHistorySummary.rejectionReasons" :key="reason.reason" class="flex items-start justify-between gap-3 text-[11px]">
                  <span class="min-w-0 break-words text-light-on-surface-variant">{{reason.reason}}</span>
                  <span class="shrink-0 font-medium">{{reason.count}} 次</span>
                </div>
              </div>
            </div>
            <p v-if="loadingTaskHistory" class="py-3 text-xs text-light-on-surface-variant">正在汇总该 Task 的全部历史…</p>
            <div v-else-if="taskHistoryExecutions.length" class="mt-3 space-y-2">
              <article v-for="(item,index) in taskHistoryExecutions" :key="item.id" class="rounded-lg border border-light-outline-variant p-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-xs font-semibold">第 {{taskHistoryExecutions.length-index}} 条 · {{stageName(item.stage_key)}} · {{item.profile_key}}</p>
                  <span class="rounded-full bg-light-surface-container px-2 py-1 text-[10px]">{{item.worker_outcome==='SUCCEEDED'?'Worker 成功':item.worker_outcome==='FAILED'?'Worker 失败':item.status}}</span>
                </div>
                <p class="mt-1 break-all text-[10px] text-light-on-surface-variant">Run：{{item.workflow_run_id}} · Execution：{{item.id}}</p>
                <p class="mt-1 text-[10px] text-light-on-surface-variant">创建：{{formatTime(item.created_at)}}<span v-if="item.retry_of_execution_id"> · 返工来源：{{item.retry_of_execution_id}}</span></p>
                <div class="mt-2 flex flex-wrap gap-1">
                  <span v-for="artifact in (item.artifacts||[])" :key="String(artifact.id)" class="rounded border border-light-outline-variant px-2 py-1 text-[10px]">
                    {{artifact.title||artifact.artifact_key||artifact.id}} · {{artifact.review_status==='APPROVED'?'已批准':artifact.review_status==='REJECTED'?'已驳回':'待审核'}}
                  </span>
                  <span v-if="!(item.artifacts||[]).length" class="text-[10px] text-light-on-surface-variant">暂无 Artifact</span>
                </div>
              </article>
            </div>
            <p v-else class="py-3 text-xs text-light-on-surface-variant">该 Task 尚无 Agent 执行历史。</p>
          </div>
          <div id="workflow-execution-list" class="mt-5 border-t border-light-outline-variant pt-4">
            <div class="flex flex-wrap items-center justify-between gap-2"><h3 class="text-sm font-semibold">关联 Agent 执行记录</h3>
              <div class="flex items-center gap-2"><span class="text-xs text-light-on-surface-variant">{{visibleSelectedExecutions.length}} / {{selectedExecutions.length}} 条</span><button v-if="selectedStageFilter" type="button" class="text-[11px] text-light-primary" @click="selectedStageFilter=''">清除阶段筛选</button></div><span class="text-xs text-light-on-surface-variant">{{selectedExecutions.length}} 条</span></div>
            <p class="text-xs text-light-on-surface-variant mt-1">按 Workflow Run ID 关联。Worker 回报成功仅代表 Worker 报告完成，不代表产物已通过业务验收；真实 Agent 执行取决于外部 Runtime 是否已配置并成功连接。</p>
            <p v-if="loadingExecutions" class="text-xs text-light-on-surface-variant py-4">正在加载 Agent 执行记录…</p>
            <p v-else-if="!visibleSelectedExecutions.length" class="text-xs text-light-on-surface-variant py-4">{{selectedStageFilter?'该阶段暂无 Execution。':'该 Run 暂无关联的 Agent 执行记录。'}}</p>
            <div v-else class="mt-3 space-y-2">
              <article v-for="execution in visibleSelectedExecutions" :key="execution.id" :id="'workflow-execution-'+execution.id" class="rounded-lg border border-light-outline-variant p-3" :class="highlightedExecutionId===execution.id?'border-light-primary ring-2 ring-light-primary/30':''">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-sm font-medium">{{stageName(execution.stage_key)}} · {{execution.profile_key}}</p>
                  <StatusTag :label="executionDisplayMeta(execution).label" :tone="executionDisplayMeta(execution).tone" />
                </div>
                <p class="text-[11px] text-light-on-surface-variant mt-2">Execution {{execution.id}} · 创建 {{formatTime(execution.created_at)}} · 更新 {{formatTime(execution.updated_at)}}</p>
                <p class="text-[11px] text-light-on-surface-variant mt-1">{{workerLeaseLabel(execution)}}<span v-if="execution.worker_id"> · {{execution.worker_id}}</span><span v-if="execution.attempt_count!==undefined"> · 尝试 {{execution.attempt_count}} / {{execution.max_retries||0}} 次重试额度</span><span v-if="execution.heartbeat_at"> · 心跳 {{formatTime(execution.heartbeat_at)}}</span></p>
                <div class="mt-3 rounded-md border border-light-outline-variant bg-light-surface-container-low p-3">
                  <p class="text-xs font-medium">执行诊断摘要</p>
                  <p class="mt-1 text-[11px] text-light-on-surface-variant">{{executionDiagnosis(execution)}}</p>
                  <div class="mt-2 grid grid-cols-2 gap-2 text-[11px]">
                    <div><span class="text-light-on-surface-variant">执行记录</span><p class="font-medium">{{execution.status}}</p></div>
                    <div><span class="text-light-on-surface-variant">Worker 回报</span><p class="font-medium">{{execution.worker_outcome||'暂无回报'}}</p></div>
                    <div><span class="text-light-on-surface-variant">Runtime 进程健康</span><p class="font-medium">UNKNOWN · 未接入进程级健康证明</p></div>
                    <div><span class="text-light-on-surface-variant">交付物审核</span><p class="font-medium">{{artifactReviewSummary(execution).approved}} 通过 / {{artifactReviewSummary(execution).rejected}} 驳回 / {{artifactReviewSummary(execution).pending}} 待审（共 {{artifactReviewSummary(execution).total}}）</p></div>
                  </div>
                </div>
                <div v-if="execution.status==='PLANNED'&&!execution.worker_outcome&&(isManager||isReviewer)" class="mt-3 rounded-md border border-light-outline-variant p-3">
                  <p class="text-xs font-medium">单独取消此 Agent 执行</p>
                  <p class="text-[11px] text-light-on-surface-variant mt-1">只取消当前 Execution，不终止整个 Workflow Run。取消后会撤销 Worker 租约，旧执行记录仍保留。</p>
                  <textarea v-model="executionCancellationReason" rows="2" maxlength="1000" placeholder="填写取消原因（必填）" class="mt-2 w-full rounded border border-light-outline-variant bg-transparent p-2 text-xs"></textarea>
                  <div class="mt-2 flex justify-end">
                    <button class="h-8 px-3 rounded border border-light-error text-light-error text-xs disabled:opacity-50" :disabled="!!cancellingExecutionId||!executionCancellationReason.trim()" @click="cancelAgentExecution(execution)">
                      {{cancellingExecutionId===execution.id?'正在取消…':'取消此执行'}}
                    </button>
                  </div>
                </div>
                <div v-if="retryStateLabel(execution)" class="mt-2 rounded-md border px-2 py-2 text-xs"
                  :class="execution.worker_outcome==='FAILED'&&(execution.attempt_count||0)>(execution.max_retries||0)?'border-light-error/40 bg-light-error-container/30 text-light-error':'border-light-outline-variant bg-light-surface-container-low text-light-on-surface-variant'">
                  <p class="font-medium">{{retryStateLabel(execution)}}</p>
                  <p v-if="execution.available_at" class="mt-1">计划可领取时间：{{formatTime(execution.available_at)}}</p>
                  <p v-if="execution.worker_outcome==='FAILED'&&(execution.attempt_count||0)>(execution.max_retries||0)" class="mt-1">系统不会继续自动创建重试。请由负责人检查失败原因，再决定是否人工发起新的执行。</p>
                </div>
                <p v-if="typeof execution.worker_result?.summary==='string'" class="text-xs text-light-on-surface-variant mt-1">{{execution.worker_result.summary}}</p>
                <p v-else-if="typeof execution.result?.message==='string'" class="text-xs text-light-on-surface-variant mt-1">{{execution.result.message}}</p>
                <div v-if="executionIssueLineage(execution).length>1||((execution.artifacts||[]).some(item=>item.review_status==='REJECTED'))" class="mt-3 rounded-md border border-light-outline-variant p-3">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <p class="text-xs font-semibold">问题来源与返工闭环追溯</p>
                    <span class="text-[10px] text-light-on-surface-variant">跨 Workflow Run · 同一 Task</span>
                  </div>
                  <p class="mt-1 text-[10px] text-light-on-surface-variant">沿 retry_of_execution_id 关联原始执行及后续返工。历史驳回意见只读保留，不会被新一轮审核覆盖。</p>
                  <div class="mt-3 space-y-2">
                    <div v-for="(linked,index) in executionIssueLineage(execution)" :key="linked.id" class="rounded-md border border-light-outline-variant p-2">
                      <div class="flex flex-wrap items-center justify-between gap-2">
                        <div class="min-w-0">
                          <p class="text-[11px] font-medium">{{index===0?'原始执行':index===executionIssueLineage(execution).length-1?'最新返工':'第 '+(index+1)+' 轮执行'}}</p>
                          <p class="mt-1 break-all font-mono text-[10px] text-light-on-surface-variant">{{linked.id}}</p>
                        </div>
                        <button type="button" class="shrink-0 rounded border border-light-primary/40 px-2 py-1 text-[10px] font-medium text-light-primary hover:bg-light-primary/5" @click="openRelatedExecution(linked)">定位此执行</button>
                      </div>
                      <p class="mt-1 break-all text-[10px] text-light-on-surface-variant">Run：{{linked.workflow_run_id}} · {{formatTime(linked.created_at)}} · {{linked.worker_outcome||linked.status}}</p>
                      <div v-for="artifact in (linked.artifacts||[]).filter(item=>item.review_status==='REJECTED')" :key="String(artifact.id)" class="mt-2 rounded border border-light-error/30 bg-light-error-container/20 p-2">
                        <p class="text-[10px] font-semibold text-light-error">历史驳回交付物：{{artifact.title||artifact.artifact_key||artifact.id}}</p>
                        <p class="mt-1 break-all text-[10px] text-light-on-surface-variant">Artifact：{{artifact.id}} · 审核人：{{artifact.reviewed_by_member_id||'未记录'}} · 审核时间：{{artifact.reviewed_at?formatTime(String(artifact.reviewed_at)):'未记录'}}</p>
                        <p class="mt-1 whitespace-pre-wrap break-words text-[11px]">驳回意见：{{artifact.review_comment||'未记录具体驳回意见'}}</p>
                      </div>
                      <p v-if="!(linked.artifacts||[]).some(item=>item.review_status==='REJECTED')" class="mt-1 text-[10px] text-light-on-surface-variant">本轮没有已记录的驳回交付物。</p>
                    </div>
                  </div>
                </div>
                <div v-if="execution.retry_of_execution_id||execution.superseded_by_execution_id||selectedExecutions.some(item=>item.retry_of_execution_id===execution.id)" class="mt-3 rounded-md border border-light-outline-variant p-2">
                  <p class="text-[11px] font-medium">Retry / Rework 执行链路</p>
                  <div class="mt-1 flex flex-wrap items-center gap-1 text-[11px]">
                    <span v-if="execution.retry_of_execution_id" class="rounded bg-light-surface-container px-2 py-1">上游：{{execution.retry_of_execution_id}}</span>
                    <span v-else class="rounded bg-light-surface-container px-2 py-1">链路起点</span>
                    <span class="text-light-primary font-medium">→ 当前 {{execution.id}}</span>
                    <template v-for="child in selectedExecutions.filter(item=>item.retry_of_execution_id===execution.id)" :key="child.id">
                      <span class="text-light-on-surface-variant">→</span>
                      <span class="rounded bg-light-surface-container px-2 py-1">后续：{{child.id}}</span>
                    </template>
                  </div>
                  <p class="mt-1 text-[10px] text-light-on-surface-variant">旧执行及其审核记录保留；新执行不会覆盖历史失败或驳回结论。</p>
                </div>
                <div v-if="execution.retry_of_execution_id&&retryParentExecution(execution)" class="mt-3 rounded-md border border-light-outline-variant bg-light-surface-container-low p-3">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <p class="text-xs font-semibold">跨阶段返工记录</p>
                    <span class="text-[10px] text-light-on-surface-variant">来源与审核历史只读保留</span>
                  </div>
                  <p v-if="retryCreationReason(execution)" class="mt-2 text-[11px]">本轮返工要求：{{retryCreationReason(execution)}}</p>
                  <p v-if="typeof retryParentExecution(execution)?.worker_result?.summary==='string'" class="mt-1 text-[11px] text-light-on-surface-variant">上游 Worker 回报：{{retryParentExecution(execution)?.worker_result?.summary}}</p>
                  <div v-if="retryLineageExecutions(execution).length" class="mt-3 space-y-2">
                    <div v-for="(ancestor,index) in retryLineageExecutions(execution)" :key="ancestor.id" class="rounded-md border border-light-outline-variant bg-light-surface p-2">
                      <div class="flex flex-wrap items-center justify-between gap-2">
                        <div class="min-w-0">
                          <p class="text-[11px] font-semibold">{{index===0?'最初来源执行':'第 '+(index+1)+' 轮来源执行'}}</p>
                          <p class="mt-1 break-all font-mono text-[10px] text-light-on-surface-variant">{{ancestor.id}}</p>
                        </div>
                        <button type="button" class="shrink-0 rounded border border-light-primary/40 px-2 py-1 text-[10px] font-medium text-light-primary hover:bg-light-primary/5" @click="openRelatedExecution(ancestor)">定位来源执行</button>
                      </div>
                      <p class="mt-1 break-all text-[10px] text-light-on-surface-variant">来源阶段：{{stageName(ancestor.stage_key)}}（{{ancestor.stage_key}}） · Run：{{ancestor.workflow_run_id}}</p>
                      <div class="mt-2 flex flex-wrap items-center gap-2 text-[10px]">
                        <span class="rounded bg-light-surface-container px-2 py-1">{{stageName(ancestor.stage_key)}}</span>
                        <span class="font-semibold text-light-primary">→</span>
                        <span class="rounded bg-light-primary/10 px-2 py-1 text-light-primary">{{stageName(index+1<retryLineageExecutions(execution).length?retryLineageExecutions(execution)[index+1].stage_key:execution.stage_key)}}</span>
                        <span v-if="ancestor.stage_key!== (index+1<retryLineageExecutions(execution).length?retryLineageExecutions(execution)[index+1].stage_key:execution.stage_key)" class="text-light-on-surface-variant">跨阶段返工</span>
                        <span v-else class="text-light-on-surface-variant">同阶段重试</span>
                      </div>
                      <div v-for="artifact in (ancestor.artifacts||[]).filter(item=>item.review_status==='REJECTED')" :key="String(artifact.id)" class="mt-2 rounded border border-light-error/30 bg-light-error-container/20 p-2">
                        <p class="text-[11px] font-semibold text-light-error">被驳回交付物：{{artifact.title||artifact.artifact_key||artifact.id}}</p>
                        <p class="mt-1 break-all text-[10px] text-light-on-surface-variant">Artifact：{{artifact.id}} · 审核人：{{artifact.reviewed_by_member_id||'未记录'}} · 审核时间：{{artifact.reviewed_at?formatTime(String(artifact.reviewed_at)):'未记录'}}</p>
                        <p class="mt-1 whitespace-pre-wrap break-words text-[11px]">审核意见：{{artifact.review_comment||'未记录具体驳回意见'}}</p>
                      </div>
                      <p v-if="!(ancestor.artifacts||[]).some(item=>item.review_status==='REJECTED')" class="mt-2 text-[10px] text-light-on-surface-variant">该轮没有已记录的驳回 Artifact。</p>
                    </div>
                  </div>
                  <p class="mt-2 text-[10px] text-light-on-surface-variant">返工链按 retry_of_execution_id 追溯；每轮保留独立 Execution、阶段、交付物和人工审核结论，不覆盖历史记录。</p>
                </div>
                <div v-if="((execution.artifacts?.some(a=>a.review_status==='REJECTED'))||(execution.worker_outcome==='FAILED'&&!(execution.artifacts?.length)&&((execution.attempt_count||0)>(execution.max_retries||0))))&&!execution.superseded_by_execution_id&&(isManager||isReviewer)" class="mt-3 rounded-md border border-light-error/30 p-3">
                  <p class="text-xs font-medium text-light-error">{{execution.artifacts?.some(a=>a.review_status==='REJECTED')?'Artifact 已被人工驳回，可按审核意见发起 Agent 返工':'Worker 自动重试额度已耗尽，可由负责人决定是否创建人工重试'}}</p>
                  <p class="mt-1 text-[10px] text-light-on-surface-variant">{{execution.artifacts?.some(a=>a.review_status==='REJECTED')?'新执行会继承被驳回 Artifact 的来源信息和审核意见；原始交付物保持只读。':'仅对未提交 Artifact 的 Worker 失败开放人工重试；存在待审核交付物时，应先完成审核。'}}</p>
                  <textarea v-model="interventionReason" rows="2" maxlength="2000" :placeholder="execution.artifacts?.some(a=>a.review_status==='REJECTED')?'填写返工要求（必填）':'填写人工重试原因（必填）'" class="mt-2 w-full rounded border border-light-outline-variant bg-transparent p-2 text-xs"></textarea>
                  <div class="mt-2 flex justify-end">
                    <button class="h-8 px-3 rounded bg-light-primary text-white text-xs disabled:opacity-50" :disabled="!!retryingExecutionId||!interventionReason.trim()" @click="retryAgentExecution(execution)">
                      {{retryingExecutionId===execution.id?'正在创建…':execution.artifacts?.some(a=>a.review_status==='REJECTED')?'确认并创建返工执行':'确认并创建重试执行'}}
                    </button>
                  </div>
                </div>
                <div class="mt-3 border-t border-light-outline-variant pt-3">
                  <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
                    <p class="text-xs font-medium">执行全链路时间线</p>
                    <span class="text-[10px] text-light-on-surface-variant">事件已加载 {{executionEvents[execution.id]?.length||0}} / {{executionEventMeta[execution.id]?.total||0}} 条 · Artifact 时间取自交付物记录</span>
                  </div>
                  <div class="relative ml-1 space-y-3 border-l border-light-outline-variant pl-4">
                    <div v-for="item in executionTimeline(execution)" :key="item.key" class="relative min-w-0">
                      <span class="absolute -left-[21px] top-1 h-2.5 w-2.5 rounded-full border-2 border-light-surface" :class="item.kind==='artifact'?'bg-light-tertiary':item.kind==='execution'?'bg-light-secondary':'bg-light-primary'"></span>
                      <p class="text-[11px] font-medium">{{item.title}}</p>
                      <p class="text-[10px] text-light-on-surface-variant">{{formatTime(item.time)}} · {{item.actor}}</p>
                      <p v-if="item.description" class="mt-0.5 break-words text-[10px] text-light-on-surface-variant">{{item.description}}</p>
                    </div>
                  </div>
                  <div v-if="executionEventMeta[execution.id]?.has_more" class="mt-3">
                    <button class="h-7 px-2 rounded border border-light-outline-variant text-[11px]" :disabled="!!loadingExecutionEvents[execution.id]" @click="loadMoreExecutionEvents(execution.id)">{{loadingExecutionEvents[execution.id]?'正在加载…':'加载后续执行事件'}}</button>
                  </div>
                  <p v-if="executionEventMeta[execution.id]?.has_more" class="mt-1 text-[10px] text-light-on-surface-variant">当前时间线包含已加载事件和当前 Execution 的 Artifact 记录；加载更多后，事件节点会补充到时间线并重新排序。</p>
                </div>
                <div v-if="execution.artifacts?.length" class="mt-3 border-t border-light-outline-variant pt-3">
                  <p class="text-xs font-medium mb-2">Agent 提交的交付物（{{execution.artifacts.length}}）</p>
                  <textarea v-if="(isManager||isReviewer)&&execution.artifacts.some(a=>a.review_status==='PENDING')" v-model="artifactReviewComment" rows="2" maxlength="4000" placeholder="填写审核意见；驳回时必填" class="mb-2 w-full rounded border border-light-outline-variant bg-transparent p-2 text-xs"></textarea>
                  <div class="space-y-2">
                    <div v-for="artifact in execution.artifacts" :key="String(artifact.id)" class="rounded-md bg-light-surface-container-low p-2">
                      <div class="flex flex-wrap items-center justify-between gap-2">
                        <span class="text-xs font-medium">{{artifact.title}}</span>
                        <span class="text-[10px] text-light-on-surface-variant">{{artifact.artifact_type}}</span>
                      </div>
                      <a :href="String(artifact.uri)" target="_blank" rel="noopener noreferrer" class="block mt-1 text-xs text-light-primary underline break-all">{{artifact.uri}}</a>
                      <p v-if="artifact.commit_sha" class="mt-1 text-[11px] text-light-on-surface-variant font-mono">Commit {{artifact.commit_sha}}</p>
                      <div class="mt-2 flex flex-wrap items-center justify-between gap-2">
                        <span class="text-[11px]" :class="artifact.review_status==='APPROVED'?'text-on-success-container':artifact.review_status==='REJECTED'?'text-light-on-error-container':artifact.review_status==='PENDING'?'text-on-warning-container':'text-light-on-surface-variant'">
                          {{artifact.review_status==='APPROVED'?'人工验收通过':artifact.review_status==='REJECTED'?'人工已驳回':artifact.review_status==='PENDING'?'等待人工验收':'审核状态未知'}}
                          <span v-if="artifact.reviewed_at"> · {{formatTime(String(artifact.reviewed_at))}}</span>
                        </span>
                        <div v-if="artifact.review_status==='PENDING'&&(isManager||isReviewer)" class="flex gap-2">
                          <button class="h-7 px-2 rounded bg-light-primary text-white text-[11px] disabled:opacity-50" :disabled="!!reviewingArtifactId" @click="reviewAgentArtifact(execution,artifact,'APPROVE')">验收通过</button>
                          <button class="h-7 px-2 rounded border border-light-error text-light-error text-[11px] disabled:opacity-50" :disabled="!!reviewingArtifactId||!artifactReviewComment.trim()" @click="reviewAgentArtifact(execution,artifact,'REJECT')">驳回</button>
                        </div>
                      </div>
                      <p v-if="artifact.review_comment" class="mt-1 text-[11px] text-light-on-surface-variant">审核意见：{{artifact.review_comment}}</p>
                    </div>
                  </div>
                  <p class="text-[11px] text-light-on-surface-variant mt-2">交付物已登记，尚未代表业务验收通过。</p>
                </div>
              </article>
            </div>
          </div>
          <div v-if="orchestrationDecision" class="mt-5 rounded-lg border border-light-outline-variant p-3">
            <div v-if="orchestrationDecision.stage_acceptance" class="mb-3 rounded-md bg-light-surface-container-low p-3">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <p class="text-xs font-semibold">当前阶段验收汇总</p>
                <span class="text-[10px] text-light-on-surface-variant">{{orchestrationDecision.stage_acceptance.accepted_execution_count}} / {{orchestrationDecision.stage_acceptance.execution_count}} 个执行已通过</span>
              </div>
              <div class="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-5">
                <div v-for="item in [{key:'total',label:'交付物'}, {key:'approved',label:'已批准'}, {key:'pending',label:'待审核'}, {key:'rejected',label:'已驳回'}, {key:'unknown',label:'状态异常'}]" :key="item.key" class="rounded bg-light-surface p-2">
                  <p class="text-[10px] text-light-on-surface-variant">{{item.label}}</p>
                  <p class="text-sm font-semibold tabular-nums">{{orchestrationDecision.stage_acceptance.artifact_counts[item.key]}}</p>
                </div>
              </div>
              <div v-if="orchestrationDecision.stage_acceptance.executions?.length" class="mt-3 space-y-2">
                <div v-for="item in orchestrationDecision.stage_acceptance.executions" :key="item.execution_id" class="flex flex-wrap items-center justify-between gap-2 border-t border-light-outline-variant/60 pt-2">
                  <div class="min-w-0">
                    <p class="text-[11px] font-medium break-all">{{item.profile_key||'Agent'}} · {{item.execution_id}}</p>
                    <p class="text-[10px] text-light-on-surface-variant">Worker：{{item.worker_outcome||'尚无回报'}} · 交付物 {{item.artifact_counts.approved}}/{{item.artifact_counts.total}} 已批准</p>
                  </div>
                  <StatusTag :label="stageAcceptanceMeta(item).label" :tone="stageAcceptanceMeta(item).tone" />
                </div>
              </div>
            </div>
            <div class="flex flex-wrap items-center justify-between gap-2">
              <p class="text-xs font-semibold">Orchestrator 决策</p>
              <span class="text-[10px] rounded-full px-2 py-1 bg-light-surface-container-high">{{orchestrationDecision.decision}}</span>
            </div>
            <p class="mt-2 text-sm">{{orchestrationDecision.action}}</p>
            <p v-if="orchestrationDecision.next_stage_key" class="mt-1 text-xs text-light-on-surface-variant">
              下一阶段：{{orchestrationDecision.next_stage_name}}（{{orchestrationDecision.next_stage_key}} · {{orchestrationDecision.next_node_type}}）
            </p>
            <ul v-if="orchestrationDecision.blockers?.length" class="mt-2 space-y-1 text-xs">
              <li v-for="(blocker,index) in orchestrationDecision.blockers" :key="index">
                <template v-for="(reason,reasonIndex) in (blocker.reason?[blocker.reason]:blocker.reasons||[])" :key="reasonIndex">
                  <span v-if="reasonIndex">、</span><span :class="blockerDisplayClass(reason,orchestrationDecision.stage_acceptance?.executions?.find((item:any)=>item.execution_id===blocker.execution_id))">{{reason}}</span>
                </template>
              </li>
            </ul>
            <div v-if="isManager&&orchestrationDecision.next_stage_key&&((orchestrationDecision.decision==='READY_FOR_NEXT_STAGE'&&['MANUAL','SYSTEM'].includes(orchestrationDecision.next_node_type))||(orchestrationDecision.decision==='WAITING_FOR_HUMAN'&&orchestrationDecision.current_node_type==='MANUAL'))" class="mt-3 flex justify-end">
              <button class="h-8 px-3 rounded bg-light-primary text-white text-xs disabled:opacity-50" :disabled="advancingWorkflow" @click="advanceWorkflowRun">
                {{advancingWorkflow?'正在推进…':orchestrationDecision.decision==='WAITING_FOR_HUMAN'?'人工确认并推进到下一阶段':'确认推进到下一阶段'}}
              </button>
            </div>
            <p class="mt-2 text-[10px] text-light-on-surface-variant">人工阶段由项目管理者明确确认后推进；其他阶段由 Orchestrator 重新计算决策。所有推进均经过 Task 阶段门禁、权限检查和同事务审计，不会自动启动未接入的 Agent 或脚本运行时。</p>
          </div>
          <div class="mt-5 p-3 rounded-lg bg-light-surface-container-low"><p class="text-xs font-semibold mb-2">Workflow 阶段快照</p><div class="flex flex-wrap gap-2"><span v-for="stage in selected.workflow_snapshot" :key="String(stage.key)" class="text-[11px] px-2 py-1 rounded border border-light-outline-variant">{{stage.name}} <span class="text-light-on-surface-variant">({{stage.key}})</span></span></div></div>
          <p class="text-[11px] text-light-on-surface-variant mt-3">Agent 节点执行记录独立展示于任务详情；只有配置并成功连接外部 Agent Runtime 后才会执行，Worker 回报成功仍须经过交付物人工审核，不代表业务验收完成。</p>

          </details>
        </template>
        <div v-else class="empty"><h2>{{runs.length?'选择一个运行实例':'暂无执行轨迹'}}</h2><p>{{runs.length?'点击任务查看步骤和审批记录。':'创建任务后，工作流将在这里记录每一步。'}}</p></div>
      </main>
    </div>
  </section>
</template>
<style scoped src="./workflow-station.css"></style>
