export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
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

import type { WorkflowStage } from './types';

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

export function workflowNodeTypeMeta(nodeType?: string): {
  label: string;
  shortLabel: string;
  tone: 'neutral' | 'primary' | 'secondary' | 'success' | 'warning' | 'error';
  icon: string;
  hint: string;
} {
  switch (nodeType) {
    case 'AGENT':
      return {
        label: 'Agent 执行节点',
        shortLabel: 'Agent 执行',
        tone: 'primary',
        icon: 'smart_toy',
        hint: '由本地 Agent 认领并上报代码或设计交付物',
      };
    case 'QUALITY_GATE':
      return {
        label: '自动化质量门禁',
        shortLabel: '质量门禁',
        tone: 'secondary',
        icon: 'verified_user',
        hint: '校验测试覆盖率、失败用例数与证据完整性',
      };
    case 'HUMAN_GATE':
      return {
        label: '人工审批关口',
        shortLabel: '人工关口',
        tone: 'warning',
        icon: 'gavel',
        hint: '需指定角色人工确认放行，未通过可退回指定节点',
      };
    case 'MILESTONE':
    default:
      return {
        label: '流程里程碑',
        shortLabel: '里程碑',
        tone: 'neutral',
        icon: 'flag',
        hint: '流程准入或交付闭环检查点',
      };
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
