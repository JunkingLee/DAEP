import { computed, reactive } from 'vue';
import { ApiError, formatApiDetail, workFunctionLabel } from '../api';
import type {
  AgentItem,
  AgentTaskGrantItem,
  ApprovalItem,
  CollaborationGrantItem,
  DecisionItem,
  DelegationItem,
  NavPageId,
  NotificationItem,
  NotificationPrefs,
  PlatformMember,
  ProjectAgentItem,
  ProjectItem,
  ProjectMemberItem,
  QualityPolicy,
  QualityRiskItem,
  RequirementItem,
  TaskItem,
  TenantItem,
  UserProfile,
  WorkflowConfig,
  WorkflowTemplate,
  WorkHealthItem,
} from '../types';

export const AUTH_STORAGE_KEY = 'daep.web.access_token';

interface AppState {
  authSessionSeq: number;
  projectSelectionSeq: number;
  token: string;
  booting: boolean;
  authError: string;
  me: UserProfile | null;
  activePage: NavPageId;
  searchQuery: string;
  workflowExecutionTarget: {runId:string;executionId?:string}|null;
  toast: { visible: boolean; message: string; tone: 'neutral' | 'error' | 'success' };

  projects: ProjectItem[];
  selectedProjectId: string;
  projectMembers: ProjectMemberItem[];
  requirements: RequirementItem[];
  tasks: TaskItem[];

  workHealthScore: number | null;
  workHealthItems: WorkHealthItem[];
  governanceSummary: Record<string, unknown> | null;
  coordinationData: {
    exception_packages: Array<Record<string, unknown>>;
    unclaimed_tasks: Array<Record<string, unknown>>;
    pending_reviews: Array<Record<string, unknown>>;
    pending_delegations: DelegationItem[];
  };

  workflow: WorkflowConfig | null;
  workflowTemplates: WorkflowTemplate[];
  gates: Record<string, { config: Record<string, unknown>; system_locked?: boolean }>;
  qualityPolicy: QualityPolicy;
  qualityDashboard: Record<string, unknown> | null;
  qualityRangeDays: 7 | 30 | 90;
  qualityRisks: QualityRiskItem[];
  decisions: DecisionItem[];
  approvals: ApprovalItem[];
  approvalsState: 'idle' | 'loading' | 'ready' | 'error';
  auditEvents: Array<Record<string, unknown>>;

  projectAgents: ProjectAgentItem[];
  delegations: DelegationItem[];

  myAgents: AgentItem[];
  projectBoundAgents: Array<Pick<AgentItem, 'id' | 'name' | 'description' | 'status' | 'owner_member_id' | 'tenant_id' | 'created_at' | 'updated_at' | 'last_seen_at'>>;
  myTaskGrants: AgentTaskGrantItem[];
  myIssuedTaskGrants: AgentTaskGrantItem[];
  myCollaborationGrants: CollaborationGrantItem[];

  notifications: NotificationItem[];
  unreadCount: number;
  inboxFilter: 'PENDING' | 'ACKNOWLEDGED' | 'ALL';
  notificationDelivery: NotificationItem[];
  notificationAudit: Array<Record<string, unknown>>;
  notificationPrefs: NotificationPrefs | null;

  users: PlatformMember[];
  tenants: TenantItem[];

  // Modals state
  focusedResultId: string | null;
  taskFocus: 'overview' | 'results';
  activeTaskId: string | null;
  activeRequirementId: string | null;
  modals: {
    createProject: boolean;
    createRequirement: boolean;
    createTask: boolean;
    projectMembers: boolean;
    qualityPolicy: boolean;
    workflowDesigner: boolean;
    workflowTemplateId: string | null;
    createDecision: boolean;
    executionGrant: boolean;
    executionGrantAgentId: string;
    createWorkPackage: boolean;
    createWorkPackageParentId: string;
    profile: boolean;
    createAgent: boolean;
    agentDetailId: string | null;
    agentTokenPayload: { title: string; token: string } | null;
    bindAgentProjectId: string | null;
    collabGrantInbox: boolean;
    collabGrantAudit: boolean;
    createUser: boolean;
    userDetailId: string | null;
    createTenant: boolean;
    sendMessage: boolean;
    riskDetailId: string | null;
  };
}

export const appState = reactive<AppState>({
  authSessionSeq: 0,
  projectSelectionSeq: 0,
  token: '',
  booting: true,
  authError: '',
  me: null,
  activePage: 'workbench',
  searchQuery: '',
  workflowExecutionTarget: null,
  toast: { visible: false, message: '', tone: 'neutral' },

  projects: [],
  selectedProjectId: '',
  projectMembers: [],
  requirements: [],
  tasks: [],

  workHealthScore: null,
  workHealthItems: [],
  governanceSummary: null,
  coordinationData: {
    exception_packages: [],
    unclaimed_tasks: [],
    pending_reviews: [],
    pending_delegations: [],
  },

  workflow: null,
  workflowTemplates: [],
  gates: {},
  qualityPolicy: {
    require_commit_sha: false,
    min_coverage_percent: null,
    max_failed_tests: null,
    require_test_report: false,
    required_artifact_types: [],
    stage_overrides: {},
  },
  qualityDashboard: null,
  qualityRangeDays: 30,
  qualityRisks: [],
  decisions: [],
  approvals: [],
  approvalsState: 'idle',
  auditEvents: [],

  projectAgents: [],
  delegations: [],

  myAgents: [],
  projectBoundAgents: [],
  myTaskGrants: [],
  myIssuedTaskGrants: [],
  myCollaborationGrants: [],

  notifications: [],
  unreadCount: 0,
  inboxFilter: 'PENDING',
  notificationDelivery: [],
  notificationAudit: [],
  notificationPrefs: null,

  users: [],
  tenants: [],

  focusedResultId: null,
  taskFocus: 'overview',
  activeTaskId: null,
  activeRequirementId: null,
  modals: {
    createProject: false,
    createRequirement: false,
    createTask: false,
    projectMembers: false,
    qualityPolicy: false,
    workflowDesigner: false,
    workflowTemplateId: null,
    createDecision: false,
    executionGrant: false,
    executionGrantAgentId: '',
    createWorkPackage: false,
    createWorkPackageParentId: '',
    profile: false,
    createAgent: false,
    agentDetailId: null,
    agentTokenPayload: null,
    bindAgentProjectId: null,
    collabGrantInbox: false,
    collabGrantAudit: false,
    createUser: false,
    userDetailId: null,
    createTenant: false,
    sendMessage: false,
    riskDetailId: null,
  },
});

let toastTimer: ReturnType<typeof setTimeout> | null = null;
let wsConn: WebSocket | null = null;
let wsReconnectTimer: ReturnType<typeof setTimeout> | null = null;
let wsReconnectAttempt = 0;
let wsLastSeq = 0;

export function showToast(message: string, tone: 'neutral' | 'error' | 'success' = 'neutral') {
  appState.toast = { visible: true, message, tone };
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    appState.toast.visible = false;
  }, 3000);
}

export function closeAllModals() {
  appState.activeTaskId = null;
  appState.activeRequirementId = null;
  Object.assign(appState.modals, {
    createProject: false,
    createRequirement: false,
    createTask: false,
    projectMembers: false,
    qualityPolicy: false,
    workflowDesigner: false,
    workflowTemplateId: null,
    createDecision: false,
    executionGrant: false,
    executionGrantAgentId: '',
    createWorkPackage: false,
    createWorkPackageParentId: '',
    profile: false,
    createAgent: false,
    agentDetailId: null,
    agentTokenPayload: null,
    bindAgentProjectId: null,
    collabGrantInbox: false,
    collabGrantAudit: false,
    createUser: false,
    userDetailId: null,
    createTenant: false,
    sendMessage: false,
    riskDetailId: null,
  });
}

export const currentProject = computed(() =>
  appState.projects.find((p) => p.id === appState.selectedProjectId) || null
);

export const isProjectClosed = computed(() => currentProject.value?.status === 'CLOSED');

export const myBoundProjectAgents = computed(() =>
  appState.myAgents.filter(
    (a) =>
      a.status === 'ACTIVE' &&
      (!appState.selectedProjectId ||
        a.projects.some((p) => p.project_id === appState.selectedProjectId))
  )
);

export const currentProjectRole = computed(() => {
  if (!appState.me) return '';
  const pm = appState.projectMembers.find((m) => m.id === appState.me?.id);
  return pm?.project_role || currentProject.value?.project_role || '';
});

export const currentWorkFunction = computed(() => {
  if (!appState.me) return '';
  const pm = appState.projectMembers.find((m) => m.id === appState.me?.id);
  return pm?.work_function || currentProject.value?.work_function || '';
});

export const isAdmin = computed(() => appState.me?.role === 'admin');
export const isManager = computed(() => isAdmin.value || ['owner', 'manager'].includes(currentProjectRole.value));
export const isReviewer = computed(() => isManager.value || currentProjectRole.value === 'reviewer');
export const canCreateWorkItems = computed(() => isManager.value || currentWorkFunction.value === 'product');

export const roleDisplayLabel = computed(() => {
  if (isAdmin.value) return '系统管理员';
  if (['owner', 'manager'].includes(currentProjectRole.value)) return '项目管理员';
  if (currentProjectRole.value === 'reviewer') return '项目审核人员';
  if (currentWorkFunction.value) return `${workFunctionLabel(currentWorkFunction.value)}人员`;
  return '项目成员';
});

export function canAccessPage(page: NavPageId): boolean {
  if (!appState.me) return false;
  if (page === 'users') return isAdmin.value;
  if (page === 'governance') return isReviewer.value;
  if (page === 'exceptions') return true; // Allows viewing Inbox tab for all members; Exception coordination shows manager notice if non-manager
  return true;
}

export async function api<T = unknown>(path: string, opts: RequestInit = {}): Promise<T> {
  const reqSeq = appState.authSessionSeq;
  const reqToken = appState.token;
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((opts.headers as Record<string, string>) || {}),
  };
  if (reqToken) {
    headers.Authorization = `Bearer ${reqToken}`;
  }

  const res = await fetch(path, { ...opts, headers });
  let data: Record<string, unknown> = {};
  try {
    data = (await res.json()) as Record<string, unknown>;
  } catch {
    // non-json
  }

  if (reqSeq !== appState.authSessionSeq || reqToken !== appState.token) {
    throw new ApiError(499, '会话已切换');
  }

  if (res.status === 401 && reqToken && !path.startsWith('/api/v1/auth/login')) {
    clearSession('登录凭证已失效，请重新登录');
    throw new ApiError(401, '登录凭证已失效，请重新登录');
  }

  if (!res.ok) {
    const fallback = res.status === 403 ? '当前账号没有执行此操作的权限' : res.statusText || '请求失败';
    throw new ApiError(res.status, formatApiDetail(data.detail ?? data.message, fallback), data.detail);
  }

  return data as T;
}

function stopWebSocket() {
  if (wsReconnectTimer) {
    clearTimeout(wsReconnectTimer);
    wsReconnectTimer = null;
  }
  wsReconnectAttempt = 0;
  wsLastSeq = 0;
  if (wsConn) {
    try {
      wsConn.onclose = null;
      wsConn.close();
    } catch {
      // ignore
    }
    wsConn = null;
  }
}

function scheduleWebSocketReconnect() {
  if (!appState.token || wsReconnectTimer) return;
  const delay = Math.min(30000, 1000 * Math.pow(2, wsReconnectAttempt));
  wsReconnectAttempt = Math.min(wsReconnectAttempt + 1, 5);
  wsReconnectTimer = setTimeout(() => {
    wsReconnectTimer = null;
    connectWebSocket();
  }, delay);
}

function connectWebSocket() {
  if (!appState.token) return;
  if (wsConn && (wsConn.readyState === WebSocket.OPEN || wsConn.readyState === WebSocket.CONNECTING)) return;

  try {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const query = new URLSearchParams({
      token: appState.token,
      ...(wsLastSeq > 0 ? { after: String(wsLastSeq) } : {}),
    });
    const ws = new WebSocket(`${proto}//${location.host}/ws/v1?${query.toString()}`);
    ws.onopen = () => {
      wsReconnectAttempt = 0;
    };
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'connected') {
          const cursor = Number(msg.cursor);
          if (Number.isFinite(cursor)) wsLastSeq = Math.max(wsLastSeq, cursor);
          return;
        }
        if (msg.type === 'notification') {
          const seq = Number(msg.message?.seq);
          if (Number.isFinite(seq)) wsLastSeq = Math.max(wsLastSeq, seq);
          loadInbox().catch(() => {});
          showToast(`新消息：${msg.message?.title || '协作通知'}`);
        }
      } catch {
        // ignore malformed best-effort frames
      }
    };
    ws.onclose = () => {
      if (wsConn === ws) wsConn = null;
      scheduleWebSocketReconnect();
    };
    ws.onerror = () => {
      // onclose performs the reconnect; keep the channel best-effort.
    };
    wsConn = ws;
  } catch {
    scheduleWebSocketReconnect();
  }
}

function clearProjectContext() {
  appState.activeTaskId = null;
  appState.activeRequirementId = null;
  appState.focusedResultId = null;
  appState.taskFocus = 'overview';
  appState.workflowExecutionTarget = null;
  appState.projectMembers = [];
  appState.requirements = [];
  appState.tasks = [];
  appState.projectAgents = [];
  appState.projectBoundAgents = [];
  appState.delegations = [];
  appState.workHealthScore = null;
  appState.workHealthItems = [];
  appState.governanceSummary = null;
  appState.coordinationData = {
    exception_packages: [], unclaimed_tasks: [], pending_reviews: [], pending_delegations: [],
  };
  appState.workflow = null;
  appState.gates = {};
  appState.qualityPolicy = {
    require_commit_sha:false, min_coverage_percent:null, max_failed_tests:null,
    require_test_report:false, required_artifact_types:[], stage_overrides:{},
  };
  appState.qualityDashboard = null;
  appState.qualityRisks = [];
  appState.decisions = [];
  appState.approvals = [];
  appState.approvalsState = 'idle';
  appState.auditEvents = [];
  appState.searchQuery = '';
}

export function clearSession(authErr = '') {
  appState.authSessionSeq += 1;
  appState.projectSelectionSeq += 1;
  appState.token = '';
  localStorage.removeItem(AUTH_STORAGE_KEY);
  stopWebSocket();
  closeAllModals();
  appState.me = null;
  appState.activePage = 'workbench';
  clearProjectContext();
  appState.projects = [];
  appState.selectedProjectId = '';
  appState.myAgents = [];
  appState.workflowTemplates = [];
  appState.notificationDelivery = [];
  appState.notificationAudit = [];
  appState.notificationPrefs = null;
  appState.inboxFilter = 'PENDING';
  appState.myTaskGrants = [];
  appState.myIssuedTaskGrants = [];
  appState.myCollaborationGrants = [];
  appState.notifications = [];
  appState.unreadCount = 0;
  appState.users = [];
  appState.tenants = [];
  appState.searchQuery = '';
  appState.authError = authErr;
  appState.booting = false;
}

export async function login(username: string, password: string) {
  appState.authError = '';
  const seq = ++appState.authSessionSeq;
  const data = await api<{ access_token: string }>('/api/v1/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username: username.trim(), password }),
  });
  if (seq !== appState.authSessionSeq) return;
  appState.token = data.access_token;
  appState.authSessionSeq += 1;
  localStorage.setItem(AUTH_STORAGE_KEY, appState.token);
  await activateSession();
}

export async function logout() {
  const activeToken = appState.token;
  clearSession('');
  if (activeToken) {
    fetch('/api/v1/auth/logout', {
      method: 'POST',
      headers: { Authorization: `Bearer ${activeToken}`, 'Content-Type': 'application/json' },
    }).catch(() => {});
  }
  showToast('已安全退出登录');
}

export async function restoreSession() {
  const saved = localStorage.getItem(AUTH_STORAGE_KEY);
  if (!saved) {
    appState.booting = false;
    return;
  }
  appState.token = saved;
  appState.booting = true;
  try {
    await activateSession();
  } catch {
    clearSession('登录状态已失效，请重新登录');
  }
}

export async function activateSession() {
  const seq = appState.authSessionSeq;
  appState.booting = true;
  const profile = await api<UserProfile>('/api/v1/me');
  if (seq !== appState.authSessionSeq) return;
  appState.me = profile;
  await Promise.all([loadProjects(), loadMyAgents(), loadInbox(), loadNotificationPreferences(), loadWorkflowTemplates()]);
  if (seq !== appState.authSessionSeq) return;
  if (profile.role === 'admin') {
    await Promise.all([loadUsers(), loadTenants()]);
  }
  if (!appState.selectedProjectId && appState.projects[0]) {
    await selectProject(appState.projects[0].id);
  }
  connectWebSocket();
  appState.booting = false;
}

export async function loadProjects() {
  appState.projects = await api<ProjectItem[]>('/api/v1/projects');
}

export async function selectProject(projectId: string) {
  if (!projectId) return;
  const seq = ++appState.projectSelectionSeq;
  if (appState.selectedProjectId !== projectId) {
    clearProjectContext();
    appState.selectedProjectId = projectId;
    if (!canAccessPage(appState.activePage)) navigateTo('workbench');
  }
  await Promise.all([
    loadProjectMembers(projectId, seq),
    loadRequirements(projectId, seq),
    loadTasks(projectId, seq),
    loadProjectBoundAgents(projectId),
  ]);
  if (seq !== appState.projectSelectionSeq || appState.selectedProjectId !== projectId) return;
  await Promise.all([
    loadOverviewAndHealth(projectId, seq),
    loadCollaborationData(projectId, seq),
    loadGovernanceData(projectId, seq),
    loadCoordination(projectId, seq),
  ]);
}

async function loadProjectMembers(pid: string, seq: number) {
  const rows = await api<ProjectMemberItem[]>(`/api/v1/projects/${pid}/members`);
  if (seq === appState.projectSelectionSeq && appState.selectedProjectId === pid) {
    appState.projectMembers = rows;
  }
}

async function loadRequirements(pid: string, seq: number) {
  const rows = await api<RequirementItem[]>(`/api/v1/projects/${pid}/requirements`);
  if (seq === appState.projectSelectionSeq && appState.selectedProjectId === pid) {
    appState.requirements = rows;
  }
}

async function loadTasks(pid: string, seq: number) {
  const rows = await api<TaskItem[]>(`/api/v1/projects/${pid}/tasks`);
  if (seq === appState.projectSelectionSeq && appState.selectedProjectId === pid) {
    appState.tasks = rows;
  }
}

async function loadOverviewAndHealth(pid: string, seq: number) {
  const [health, gov] = await Promise.all([
    api<{ health_score: number | null; items: WorkHealthItem[] }>(`/api/v1/projects/${pid}/work-health`),
    api<Record<string, unknown>>(`/api/v1/projects/${pid}/governance`),
  ]);
  if (seq !== appState.projectSelectionSeq || appState.selectedProjectId !== pid) return;
  appState.workHealthScore = health.health_score ?? null;
  appState.workHealthItems = health.items || [];
  appState.governanceSummary = gov;
}

export async function loadCollaborationData(pid = appState.selectedProjectId, seq = appState.projectSelectionSeq) {
  if (!pid) return;
  const [agentRes, delRes] = await Promise.all([
    api<{ items: ProjectAgentItem[] }>(`/api/v1/projects/${pid}/agents`),
    api<{ items: DelegationItem[] }>(`/api/v1/projects/${pid}/delegations?limit=200`),
  ]);
  if (seq !== appState.projectSelectionSeq || appState.selectedProjectId !== pid) return;
  appState.projectAgents = agentRes.items || [];
  appState.delegations = delRes.items || [];
}

export async function loadCoordination(pid = appState.selectedProjectId, seq = appState.projectSelectionSeq) {
  if (!pid) return;
  const data = await api<Record<string, unknown>>(`/api/v1/projects/${pid}/coordination`);
  if (seq !== appState.projectSelectionSeq || appState.selectedProjectId !== pid) return;
  // The API's public field is exception_work_packages; normalize it to the
  // stable view-model name consumed by ExceptionsInboxView.
  const exceptionPackages = data.exception_packages ?? data.exception_work_packages ?? [];
  const pendingDelegations = Array.isArray(data.pending_delegations)
    ? data.pending_delegations.map((item) => {
        const delegation = item as Record<string, unknown>;
        return {
          ...delegation,
          to_name: delegation.to_name ?? delegation.recipient_name ?? '',
          to_member_id: delegation.to_member_id ?? delegation.recipient_member_id ?? '',
        };
      })
    : [];
  appState.coordinationData = {
    exception_packages: Array.isArray(exceptionPackages) ? exceptionPackages as Array<Record<string, unknown>> : [],
    unclaimed_tasks: Array.isArray(data.unclaimed_tasks) ? data.unclaimed_tasks as Array<Record<string, unknown>> : [],
    pending_reviews: Array.isArray(data.pending_reviews) ? data.pending_reviews as Array<Record<string, unknown>> : [],
    pending_delegations: pendingDelegations as AppState['coordinationData']['pending_delegations'],
  };
}

let approvalsRequest = 0;

export async function loadProjectApprovals(pid = appState.selectedProjectId, seq = appState.projectSelectionSeq) {
  if (!pid || seq !== appState.projectSelectionSeq || appState.selectedProjectId !== pid) return;
  const request = ++approvalsRequest;
  const stillCurrent = () => request === approvalsRequest && seq === appState.projectSelectionSeq
    && appState.selectedProjectId === pid;
  appState.approvalsState = 'loading';
  try {
    const response = await api<{ items: ApprovalItem[] }>(`/api/v1/projects/${pid}/approvals?status=ALL`);
    if (!stillCurrent()) return;
    appState.approvals = response.items || [];
    appState.approvalsState = 'ready';
  } catch {
    if (!stillCurrent()) return;
    appState.approvals = [];
    appState.approvalsState = 'error';
  }
}

export async function loadGovernanceData(pid = appState.selectedProjectId, seq = appState.projectSelectionSeq) {
  if (!pid) return;
  const [wf, gates, decs, qp, qd, risks, audit] = await Promise.all([
    api<{ config: WorkflowConfig }>(`/api/v1/projects/${pid}/workflow`),
    api<{ gates: Record<string, { config: Record<string, unknown>; system_locked?: boolean }> }>(`/api/v1/projects/${pid}/gates`),
    api<{ items: DecisionItem[] }>(`/api/v1/projects/${pid}/decisions?limit=100`),
    api<{ policy: QualityPolicy }>(`/api/v1/projects/${pid}/quality-policy`),
    api<Record<string, unknown>>(`/api/v1/projects/${pid}/quality-dashboard?days=${appState.qualityRangeDays}`),
    api<{ items: QualityRiskItem[] }>(`/api/v1/projects/${pid}/risks?limit=100`),
    api<{ items: Array<Record<string, unknown>> }>(`/api/v1/projects/${pid}/audit?limit=100`),
    loadProjectApprovals(pid, seq),
  ]);
  if (seq !== appState.projectSelectionSeq || appState.selectedProjectId !== pid) return;
  appState.workflow = wf.config || (wf as unknown as WorkflowConfig);
  appState.gates = gates.gates || {};
  appState.decisions = decs.items || [];
  appState.qualityPolicy = qp.policy || appState.qualityPolicy;
  appState.qualityDashboard = qd;
  appState.qualityRisks = risks.items || [];
  appState.auditEvents = audit.items || [];
}

export async function refreshCurrentProject() {
  if (!appState.selectedProjectId) return;
  await selectProject(appState.selectedProjectId);
}

export async function refreshActiveView() {
  const tasks: Array<Promise<unknown>> = [
    loadProjects(),
    loadMyAgents(),
    loadInbox(),
    loadNotificationPreferences(),
    loadWorkflowTemplates(),
  ];
  if (appState.selectedProjectId) {
    tasks.push(refreshCurrentProject());
  }
  if (isAdmin.value) {
    tasks.push(loadUsers(), loadTenants());
  }
  await Promise.all(tasks);
}

export async function loadProjectBoundAgents(pid = appState.selectedProjectId) {
  if (!pid) {
    appState.projectBoundAgents = [];
    return;
  }
  appState.projectBoundAgents = [];
  const res = await api<{ items: Array<Pick<AgentItem, 'id' | 'name' | 'description' | 'status' | 'owner_member_id' | 'tenant_id' | 'created_at' | 'updated_at' | 'last_seen_at'>> }>(`/api/v1/projects/${pid}/bound-agent-identities`);
  if (appState.selectedProjectId === pid) appState.projectBoundAgents = res.items || [];
}

export async function loadMyAgents() {
  const owner = appState.me?.id;
  const session = appState.authSessionSeq;
  if (!owner) return;
  const [agentsList, taskGrantsRes, issuedTaskGrantsRes, collabGrantsRes] = await Promise.all([
    api<AgentItem[]>('/api/v1/agents?owned_only=true'),
    api<{ items: AgentTaskGrantItem[] }>('/api/v1/agent-grants/me'),
    api<{ items: AgentTaskGrantItem[] }>('/api/v1/agent-grants/me/issued'),
    api<{ items: CollaborationGrantItem[] }>('/api/v1/members/me/collaboration-grants'),
  ]);
  if (owner !== appState.me?.id || session !== appState.authSessionSeq) return;
  // Defend the personal surface even if a deployed API predates the filter.
  appState.myAgents = agentsList.filter(agent => agent.owner_member_id === owner);
  appState.myTaskGrants = taskGrantsRes.items || [];
  appState.myIssuedTaskGrants = issuedTaskGrantsRes.items || [];
  appState.myCollaborationGrants = collabGrantsRes.items || [];
}

export async function loadInbox(status?: 'PENDING' | 'ACKNOWLEDGED' | 'ALL') {
  if (status) appState.inboxFilter = status;
  const [inboxRes, delRes, auditRes] = await Promise.all([
    api<{ items: NotificationItem[]; unread_count: number }>(`/api/v1/me/notifications?status=${appState.inboxFilter}&limit=100`),
    api<{ items: NotificationItem[] }>('/api/v1/me/notification-delivery?status=ALL&limit=100').catch(() => ({ items: [] })),
    api<{ items: Array<Record<string, unknown>> }>('/api/v1/me/notification-audit?limit=100').catch(() => ({ items: [] })),
  ]);
  appState.notifications = inboxRes.items || [];
  appState.unreadCount = inboxRes.unread_count || 0;
  appState.notificationDelivery = delRes.items || [];
  appState.notificationAudit = auditRes.items || [];
}

export async function loadNotificationPreferences() {
  appState.notificationPrefs = await api<NotificationPrefs>('/api/v1/me/notification-preferences');
}

export async function loadWorkflowTemplates() {
  const res = await api<{ items: WorkflowTemplate[] }>('/api/v1/workflow-templates').catch(() => ({ items: [] }));
  appState.workflowTemplates = res.items || [];
}

export async function loadUsers() {
  if (!isAdmin.value) return;
  appState.users = await api<PlatformMember[]>('/api/v1/members');
}

export async function loadTenants() {
  if (!isAdmin.value) return;
  appState.tenants = await api<TenantItem[]>('/api/v1/tenants');
}

export function navigateTo(page: NavPageId) {
  if (!canAccessPage(page)) {
    showToast('当前角色无权访问该页面', 'error');
    return;
  }
  if (appState.activePage !== page) appState.searchQuery = '';
  appState.activePage = page;
  if (page === 'agents') loadMyAgents().catch(() => {});
  if (page === 'exceptions') {
    loadInbox().catch(() => {});
    loadNotificationPreferences().catch(() => {});
    if (appState.selectedProjectId) loadCoordination().catch(() => {});
  }
  if (page === 'users' && isAdmin.value) {
    loadUsers().catch(() => {});
    loadTenants().catch(() => {});
  }
}
