export interface AgendaTask {
  id: string;
  title: string;
  status: string;
  progress: number;
  requirement: string;
  updated_at: string;
  mine: boolean;
  unassigned: boolean;
  pending_review: boolean;
  profile_key: string | null;
  execution_status: string | null;
  stage_key: string | null;
}
export interface AgentResult {
  id: string;
  task_id: string;
  execution_id: string;
  task_title: string;
  profile_key: string;
  review_status: string;
  title: string;
  created_at: string;
  workflow_run_id: string;
  revision_id: string | null;
  uri?: string;
  review_comment?: string;
  commit_sha?: string;
  revision_number: number | null;
}
export interface Workbench {
  counts: Record<'all'|'mine'|'blocked'|'review'|'unassigned',number>;
  total: number;
  has_more: boolean;
  project_id: string;
  items: (AgendaTask & {reason:'blocked'|'review'|'mine'|'unassigned'})[];
  results: AgentResult[];
}
export interface TaskWorkspace {
  project_id: string;
  task: AgendaTask;
  results: AgentResult[];
}
export const resultLabel = (status: string) => ({
  APPROVED: '已通过', REJECTED: '已退回', PENDING: '待审核',
}[status] || status);
