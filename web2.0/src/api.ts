export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string, readonly detail?: unknown) {
    super(message);
    this.status = status;
  }
}

export function formatApiDetail(detail: unknown, fallback: string): string {
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail) && detail.length) {
    return detail
      .map((item) => (typeof item === 'object' && item && 'msg' in item ? String((item as { msg: unknown }).msg) : String(item)))
      .join('; ');
  }
  if (detail && typeof detail === 'object') {
    const gateCode = (detail as { code?: unknown }).code;
    if (gateCode === 'INVALID_GATE_REQUIRED_ROLES') return '门禁角色配置无效。请项目管理员在治理与门禁中选择真实项目角色后再办理。';
    if (gateCode === 'LEGACY_GATE_REPAIR_REQUIRED') return '请明确修正旧门禁角色，并保留其他门禁条件。';
    if ('message' in detail) return String((detail as { message: unknown }).message);
    return JSON.stringify(detail);
  }
  return fallback;
}

export function formatTime(iso?: string | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function workFunctionLabel(v?: string | null): string {
  const map: Record<string, string> = {
    developer: '开发',
    tester: '测试',
    product: '产品',
    architect: '架构',
    other: '其他',
  };
  return (v && map[v]) || '其他';
}

export function projectRoleLabel(v?: string | null): string {
  const map: Record<string, string> = {
    owner: 'Owner',
    manager: '项目管理员',
    reviewer: '审核人员',
    member: '项目成员',
  };
  return (v && map[v]) || '项目成员';
}

import type { WorkflowNodeType, WorkflowStage } from './types';

export function taskStatusMeta(
  status: string,
  stages?: WorkflowStage[]
): { label: string; tone: 'neutral' | 'primary' | 'secondary' | 'success' | 'warning' | 'error'; icon: string } {
  const map: Record<string, { label: string; tone: 'neutral' | 'primary' | 'secondary' | 'success' | 'warning' | 'error'; icon: string }> = {
    READY: { label: '待开始', tone: 'neutral', icon: 'radio_button_unchecked' },
    IN_PROGRESS: { label: '开发中', tone: 'primary', icon: 'pending' },
    BLOCKED: { label: '阻塞中', tone: 'error', icon: 'block' },
    REVIEW: { label: '待审核', tone: 'warning', icon: 'rate_review' },
    DONE: { label: '已完成', tone: 'success', icon: 'check_circle' },
  };
  const customStage = stages?.find((s) => s.key === status);
  if (customStage) {
    if (map[status]) {
      return { ...map[status], label: customStage.name || map[status].label };
    }
    const nt = workflowNodeTypeMeta(customStage.node_type);
    return { label: customStage.name || status, tone: nt.tone, icon: nt.icon };
  }
  return map[status] || { label: status, tone: 'neutral', icon: 'label' };
}

export function workflowNodeTypeMeta(nodeType?: WorkflowNodeType): {
  label: string;
  shortLabel: string;
  tone: 'neutral' | 'primary' | 'secondary' | 'success' | 'warning' | 'error';
  icon: string;
  hint: string;
} {
  switch (nodeType) {
    case 'AGENT':
      return { label: 'Agent 执行节点', shortLabel: 'Agent 执行', tone: 'primary', icon: 'smart_toy', hint: '引用服务端注册的 Agent Profile；当前仅保存受控配置' };
    case 'SCRIPT':
      return { label: '受控脚本节点', shortLabel: '受控脚本', tone: 'secondary', icon: 'terminal', hint: '引用服务端登记的 Script Registry Key，不允许内联代码' };
    case 'CONDITION':
      return { label: '条件分支节点', shortLabel: '条件分支', tone: 'warning', icon: 'account_tree', hint: '使用声明式规则进行条件判断，不执行动态表达式' };
    case 'SUBWORKFLOW':
      return { label: '子流程节点', shortLabel: '子流程', tone: 'secondary', icon: 'account_tree', hint: '引用受控 Workflow 模板，嵌套深度最多 5 层' };
    case 'SYSTEM':
      return { label: '系统节点', shortLabel: '系统', tone: 'success', icon: 'settings', hint: '由系统治理；DONE 固定为系统终态节点' };
    case 'MANUAL':
    default:
      return { label: '人工执行节点', shortLabel: '人工执行', tone: 'neutral', icon: 'person', hint: '由人工执行并推进流程' };
  }
}

export function formatSlaDuration(seconds?: number | null): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds <= 0) return '不限';
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.round((seconds / 3600) * 10) / 10}h`;
  return `${Math.round((seconds / 86400) * 10) / 10}d`;
}

export function evidenceTypeLabel(evidenceType: string): string {
  const map: Record<string, string> = {
    design_doc: '设计文档',
    git_commit: 'Git Commit',
    test_report: '测试报告',
    pull_request: 'PR 链接',
    build_package: '构建产物',
  };
  return map[evidenceType] || evidenceType;
}

export function workflowCategoryLabel(category?: string): string {
  const map: Record<string, string> = {
    DELIVERY: '标准交付',
    QUALITY: '严苛质量',
    HOTFIX: '快速修复',
    ARCHITECTURE: '契约架构',
  };
  return (category && map[category]) || '自定义';
}
