import { ApiError } from './api';

const terminalTaskStatuses = new Set(['DONE', 'CANCELLED', 'CLOSED', 'ARCHIVED']);
export const isTerminalTaskStatus = (status: unknown) => terminalTaskStatuses.has(String(status));

export const terminalGrantNotice = '任务已结束，不能再签发 Agent 执行授权。';
export const terminalCollaborationNotice = '任务已结束，协作空间不可用。仍可查看任务详情和已有交付物。';
export const projectCollaborationNotice = '项目已关闭或不处于活动状态，协作空间不可用。';
export const assigneeCollaborationNotice = '仅当前唯一、有效的人类任务负责人可查看协作消息和历史。项目 Owner 身份不授予这项权限。';

function serverDetail(error: ApiError): string {
  return typeof error.detail === 'string' ? error.detail.trim() : '';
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
