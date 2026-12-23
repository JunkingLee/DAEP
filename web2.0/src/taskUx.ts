import { ApiError } from './api';

const terminalTaskStatuses = new Set(['DONE', 'CANCELLED', 'CLOSED', 'ARCHIVED']);
export const isTerminalTaskStatus = (status: unknown) => terminalTaskStatuses.has(String(status));

export const terminalGrantNotice = '任务已结束，不能再签发 Agent 执行授权。';
export const terminalCollaborationNotice = '任务已结束，协作空间不可用。仍可查看任务详情和已有交付物。';
export const projectCollaborationNotice = '项目已关闭或不处于活动状态，协作空间不可用。';
export const assigneeCollaborationNotice = '仅当前唯一、有效的人类任务负责人可查看协作消息和历史。项目 Owner 身份不授予这项权限。';

function serverDetail(error: ApiError): string {
  if (typeof error.detail === 'string') return error.detail.trim();
  if (error.detail && typeof error.detail === 'object' && 'message' in error.detail
      && typeof error.detail.message === 'string') return error.detail.message.trim();
  return '';
}

export function executionGrantMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = serverDetail(error);
    if (error.status === 409 && detail === 'Task is not eligible for Agent authorization') {
      return terminalGrantNotice;
    }
    if (error.status === 409 && detail === 'Project is not active') {
      return '项目未处于活动状态，不能签发 Agent 执行授权。';
    }
    if (error.status === 403 && detail === 'Only the current human task assignee can authorize an Agent') {
      return '仅当前人类任务负责人可签发 Agent 执行授权。';
    }
  }
  const status = error instanceof ApiError && error.status >= 400 && error.status <= 599
    ? `（状态 ${error.status}）`
    : '';
  return `未能签发 Agent 执行授权${status}，请核对任务和 Agent 后重试。`;
}

export type CollaborationAction = 'read' | 'session' | 'message' | 'createProposal'
  | 'decideProposal' | 'grant' | 'revoke';

const actionLabels: Record<CollaborationAction, string> = {
  read: '加载协作空间', session: '更新会话状态', message: '发送协作消息',
  createProposal: '提交协作提案', decideProposal: '处理协作提案', grant: '授予协作权限', revoke: '撤销协作授权',
};

const actionReasons: Partial<Record<CollaborationAction, Record<string, string>>> = {
  session: {
    '409:A closed collaboration Session cannot be reopened': '协作会话已关闭，不能重新开启。',
  },
  message: {
    '409:Only an OPEN collaboration Session accepts new messages': '只有开启中的协作会话可以发送消息。',
  },
  createProposal: {
    '403:Agent authentication required to create collaboration proposals': '当前只允许具有对应授权的 Agent 提交协作提案，成员账号不能从这里提交。',
  },
  decideProposal: {
    '403:Only the Agent Owner who authorized the proposal can decide it': '只有授权该提案的 Agent 所有人可以处理。',
    '409:Collaboration proposal is no longer pending': '这条协作提案已不再待处理，请刷新后核对状态。',
    '409:The proposing Agent identity is no longer active for this proposal': '提出这条提案的 Agent 当前不可用，无法处理提案。',
    '409:A terminal Task cannot receive a proposal decision': '任务已结束，不能处理协作提案。',
  },
  grant: {
    '403:Only the Agent Owner can authorize their own Agent': '只能为自己拥有的 Agent 授予协作权限。',
    '409:Only an OPEN collaboration Session accepts new Agent grants': '只有开启中的协作会话可以新增授权。',
    '409:This Agent already has an active collaboration grant': '该 Agent 已有有效协作授权，无需重复授权。',
  },
  revoke: {
    '403:Only the Agent Owner who authorized this grant can revoke it': '只有签发该授权的 Agent 所有人可以撤销。',
    '409:Collaboration grant is no longer active': '这项协作授权已不再有效，请刷新后核对状态。',
    '409:Collaboration grant has expired': '这项协作授权已过期。',
  },
};

export function collaborationRestriction(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return;
  const detail = serverDetail(error);
  if (error.status === 403 && (
    detail === 'Only the active human Task assignee can read collaboration history'
    || detail === 'Only the current human task assignee can authorize an Agent'
  )) return assigneeCollaborationNotice;
  if (error.status === 409 && detail === 'Task is not eligible for Agent authorization') return terminalCollaborationNotice;
  if (error.status === 409 && detail === 'Task is not eligible for collaboration grant inspection') {
    return '任务已结束或项目未处于活动状态，暂不能查看协作空间。';
  }
  if (error.status === 409 && detail === 'Project is not active') return projectCollaborationNotice;
  if (error.status === 409 && detail === 'Agent authorization requires exactly one human task assignee') {
    return '协作前需要指定一名任务负责人。';
  }
}

export function collaborationErrorMessage(action: CollaborationAction, error: unknown): string {
  const label = actionLabels[action];
  const status = error instanceof ApiError ? error.status : undefined;
  const detail = error instanceof ApiError ? serverDetail(error) : '';
  const reason = actionReasons[action]?.[status + ':' + detail];
  if (reason) return reason;
  if (action !== 'read' && status === 409 && detail === 'Task is not eligible for Agent authorization') {
    return '任务已结束，不能' + label + '。';
  }
  if (status === 403 && detail === 'Only the current human task assignee can authorize an Agent' && action !== 'read') {
    return '只有当前任务负责人可以执行此协作操作。';
  }
  const restriction = collaborationRestriction(error);
  if (restriction) return restriction;
  if ((status === 403 && detail === 'Task Agent execution policy responsibility is required')
      || (status === 409 && detail === 'The current assignee must explicitly take over the Task Agent execution policy first')) {
    return '当前任务尚未确认由当前负责人承担 Agent 执行责任，协作暂不可用。';
  }
  if (status === 403) return action === 'read' ? '当前账号无权查看协作空间，消息未读取。' : '当前账号无权' + label + '。';
  if (status === 409 && action !== 'read') return label + '未完成，当前状态已变化，请刷新后核对。';
  if (status === 408 || status === 504 || status === 0) {
    const problem = status === 0 ? '网络中断' : '请求超时';
    return action === 'read'
      ? '暂时无法' + label + '（' + problem + '），消息未读取。'
      : label + problem + '，请先刷新确认结果，再决定是否重试。';
  }
  const code = typeof status === 'number' && status >= 400 && status <= 599 ? '（HTTP ' + status + '）' : '';
  return action === 'read' ? '暂时无法' + label + code + '，消息未读取。' : '暂时无法' + label + code + '，请先核对当前状态。';
}

const taskTimelineLabels = new Map([
  ['agent.task_grant.authorized', '授权 Agent 执行'],
  ['agent.task_grant.accepted', 'Agent 已接受执行授权'],
  ['agent.task_grant.completed', 'Agent 执行授权已完成'],
  ['agent.task_grant.revoked', 'Agent 执行授权已撤销'],
  ['agent.task_grant.expired', 'Agent 执行授权已过期'],
  ['agent.collaboration_message.created', '发送协作消息'],
  ['task.technical_acceptance.scoped', '设置任务技术验收范围'],
  ['task.workflow.transitioned', '任务状态已流转'],
]);
export const taskTimelineLabel = (eventCode: string) => taskTimelineLabels.get(eventCode);
