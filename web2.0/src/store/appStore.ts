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

type LoadState = 'idle' | 'loading' | 'ready' | 'error';
export type StartupSection = 'projects' | 'projectWork' | 'projectAgents' | 'overview' | 'governance'
  | 'coordination' | 'agents' | 'inbox' | 'delivery' | 'notificationAudit' | 'preferences' | 'templates' | 'users' | 'tenants';
const projectSections: StartupSection[] = ['projectWork', 'projectAgents', 'overview', 'governance', 'coordination'];

function emptyStartup(): Record<StartupSection, LoadState> {
  return {
    projects: 'idle', projectWork: 'idle', projectAgents: 'idle', overview: 'idle', governance: 'idle',
    coordination: 'idle', agents: 'idle', inbox: 'idle', delivery: 'idle', notificationAudit: 'idle',
    preferences: 'idle', templates: 'idle',
    users: 'idle', tenants: 'idle',
  };
}

interface AppState {
  authSessionSeq: number;
  projectSelectionSeq: number;
  token: string;
  booting: boolean;
  authError: string;
  restoreError: string;
  startup: Record<StartupSection, LoadState>;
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
  artifactHandoff: {pid:string;tid:string;vid:string;number:number;run:string|null;actor:string;session:number}|null;
  taskFocus: 'overview' | 'results';
  activeTaskId: string | null;
  activeRequirementId: string | null;
  workViewTab:'kanban'|'requirements';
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
  restoreError: '',
  startup: emptyStartup(),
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
  artifactHandoff:null,
  taskFocus: 'overview',
  activeTaskId: null,
  activeRequirementId: null,
  workViewTab:'kanban',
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

let sessionRequests = new AbortController();
let projectRequests = new AbortController();
const sectionRequests = new Map<StartupSection, symbol>();

function advanceSession() {
  appState.authSessionSeq += 1;
  sessionRequests.abort();
  sessionRequests = new AbortController();
}
function cancelProjectRequests() {
  projectRequests.abort();
  projectRequests = new AbortController();
}
function ignoreLoad(p: Promise<unknown>) {
  void p.catch(() => {});
}

async function loadSection<T>(
  key: StartupSection, request: () => Promise<T>, apply: (value: T) => void, project = false,
) {
  const attempt = Symbol(key);
  const seq = appState.authSessionSeq;
  const selection = appState.projectSelectionSeq;
  sectionRequests.set(key, attempt);
  const current = () => appState.authSessionSeq === seq && sectionRequests.get(key) === attempt
    && (!project || appState.projectSelectionSeq === selection);
  // Keep previously loaded data available during background refreshes.
  if (appState.startup[key] !== 'ready') appState.startup[key] = 'loading';
  try {
    const value = await request();
    if (current()) {
      apply(value);
      appState.startup[key] = 'ready';
    }
  } catch (error) {
    if (!current()) return;
    appState.startup[key] = 'error';
    throw error;
  }
}

let toastTimer: ReturnType<typeof setTimeout> | null = null;
let wsConn: WebSocket | null = null;
let wsReconnectTimer: ReturnType<typeof setTimeout> | null = null;
let wsReconnectAttempt = 0;
let wsLastSeq = 0;
let inboxReads = 0;
let inboxRefreshPending = false;

export function showToast(message: string, tone: 'neutral' | 'error' | 'success' = 'neutral') {
  appState.toast = { visible: true, message, tone };
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(dismissToast, tone === 'error' || message.length > 100 ? 12000 : 3000);
}

export function dismissToast() {
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = null;
  appState.toast.visible = false;
}

export function closeAllModals() {
  appState.artifactHandoff=null;
  appState.activeTaskId = null;
  appState.activeRequirementId = null;
  appState.workViewTab='kanban';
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
export const canCreateWorkItems = computed(() => isManager.value);

export const roleDisplayLabel = computed(() => {
  if (isAdmin.value) return '系统管理员';
  if (['owner', 'manager'].includes(currentProjectRole.value)) return '项目管理员';
  if (currentProjectRole.value === 'reviewer') return '项目审核人员';
  if (currentWorkFunction.value) return `项目成员 · ${workFunctionLabel(currentWorkFunction.value)}（职责）`;
  return '项目成员';
});

export function canAccessPage(page: NavPageId): boolean {
  if (!appState.me) return false;
  if (page === 'users') return isAdmin.value;
  if (page === 'governance') return isReviewer.value;
  if (page === 'exceptions') return true; // Allows viewing Inbox tab for all members; Exception coordination shows manager notice if non-manager
  return true;
}

export async function api<T = unknown>(path: string, opts: RequestInit = {}, timeoutMs?: number): Promise<T> {
  const reqSeq = appState.authSessionSeq;
  const reqToken = appState.token;
  const headers = new Headers(opts.headers);
  if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
  if (reqToken) headers.set('Authorization', `Bearer ${reqToken}`);

  const controller = new AbortController();
  const sources = opts.signal ? [sessionRequests.signal, opts.signal] : [sessionRequests.signal];
  const budget = timeoutMs ?? ((!opts.method || opts.method.toUpperCase() === 'GET') ? 12000 : 0);
  const cancelled = () => new ApiError(499, '会话或项目已切换');
  const stillCurrent = () => reqSeq === appState.authSessionSeq && reqToken === appState.token
    && !sources.some(source => source.aborted);
  let stop!: (error: ApiError) => void;
  const stopped = new Promise<never>((_, reject) => { stop = reject; });
  const stopWith = (error: ApiError) => { stop(error); controller.abort(); };
  const cancel = () => stopWith(cancelled());
  for (const source of sources) {
    if (source.aborted) cancel();
    else source.addEventListener('abort', cancel, { once: true });
  }
  const timer = budget > 0
    ? setTimeout(() => stopWith(new ApiError(408, '请求超时，请重试')), budget)
    : undefined;
  const read = async () => {
    if (!stillCurrent()) throw cancelled();
    const res = await fetch(path, { ...opts, headers, signal: controller.signal });
    if (!stillCurrent() || controller.signal.aborted) throw cancelled();
    if (res.status === 401 && reqToken && path !== '/api/v1/auth/login') {
      const error = new ApiError(401, '登录凭证已失效，请重新登录');
      // Establish the real HTTP status before dropping the session; don't wait for a stalled body.
      stop(error);
      clearSession(error.message);
      throw error;
    }
    let data: Record<string, unknown>;
    try {
      data = (await res.json()) as Record<string, unknown>;
    } catch (error) {
      if (controller.signal.aborted || !stillCurrent()) throw error;
      if (res.ok && res.status !== 204 && res.status !== 205
          && (!opts.method || opts.method.toUpperCase() === 'GET')) {
        throw new ApiError(502, '服务器返回了无效数据，请重试');
      }
      data = {};
    }
    if (!stillCurrent() || controller.signal.aborted) throw cancelled();
    if (!res.ok) {
      if (path === '/api/v1/auth/login' || path === '/api/v1/me') {
        throw new ApiError(res.status, path === '/api/v1/auth/login' && [401, 403].includes(res.status)
          ? '账号或密码不正确，或账号不可用' : '服务器暂时无法验证登录，请重试');
      }
      const fallback = res.status === 403 ? '当前账号没有执行此操作的权限' : res.statusText || '请求失败';
      throw new ApiError(res.status, formatApiDetail(data?.detail ?? data?.message, fallback), data?.detail);
    }
    return data as T;
  };
  try {
    return await Promise.race([stopped, read()]);
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (!stillCurrent()) throw cancelled();
    throw new ApiError(0, '暂时无法连接 DAEP，请检查网络后重试');
  } finally {
    clearTimeout(timer);
    for (const source of sources) source.removeEventListener('abort', cancel);
  }
}

function expectArray<T>(value: T[]): T[] {
  if (!Array.isArray(value)) throw new ApiError(502, '服务器返回了无效列表，请重试');
  return value;
}

function projectApi<T>(path: string): Promise<T> {
  return api<T>(path, { signal: projectRequests.signal });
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
      if (wsConn !== ws) return;
      wsReconnectAttempt = 0;
    };
    ws.onmessage = (ev) => {
      if (wsConn !== ws) return;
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
          requestInboxRefresh();
          // The inbox remains the durable source of notifications; a background
          // notice must not erase an actionable failure from the user's last operation.
          if (!appState.toast.visible || appState.toast.tone !== 'error') {
            showToast(`新消息：${msg.message?.title || '协作通知'}`);
          }
        }
      } catch {
        // ignore malformed best-effort frames
      }
    };
    ws.onclose = () => {
      if (wsConn !== ws) return;
      wsConn = null;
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
  appState.artifactHandoff=null;
  for (const section of projectSections) appState.startup[section] = 'idle';
  appState.activeTaskId = null;
  appState.activeRequirementId = null;
  appState.workViewTab='kanban';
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
  advanceSession();
  appState.projectSelectionSeq += 1;
  cancelProjectRequests();
  sectionRequests.clear();
  appState.startup = emptyStartup();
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
  inboxReads = 0;
  inboxRefreshPending = false;
  appState.myTaskGrants = [];
  appState.myIssuedTaskGrants = [];
  appState.myCollaborationGrants = [];
  appState.notifications = [];
  appState.unreadCount = 0;
  appState.users = [];
  appState.tenants = [];
  appState.searchQuery = '';
  appState.authError = authErr;
  appState.restoreError = '';
  if (toastTimer) clearTimeout(toastTimer);
  appState.toast = { visible: false, message: '', tone: 'neutral' };
  appState.booting = false;
}

export async function login(username: string, password: string) {
  appState.authError = '';
  advanceSession();
  const seq = appState.authSessionSeq;
  const data = await api<{ access_token: string }>('/api/v1/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username: username.trim(), password }),
  }, 12000);
  if (seq !== appState.authSessionSeq) return;
  if (!data?.access_token) throw new ApiError(502, '服务器未返回登录凭证，请重试');
  appState.token = data.access_token;
  advanceSession();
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
  if (appState.me || (appState.token && appState.booting)) return;
  const saved = localStorage.getItem(AUTH_STORAGE_KEY);
  if (!saved) {
    appState.booting = false;
    return;
  }
  appState.token = saved;
  await activateSession();
}

async function activateSession() {
  if (!appState.token) return;
  const seq = appState.authSessionSeq;
  appState.booting = true;
  appState.restoreError = '';
  try {
    const profile = await api<UserProfile>('/api/v1/me', {}, 8000);
    if (seq !== appState.authSessionSeq) return;
    if (typeof profile?.id !== 'string' || !profile.id || typeof profile.name !== 'string'
        || typeof profile.role !== 'string' || !profile.role) {
      throw new ApiError(502, '无法识别会话');
    }
    appState.me = profile;
    appState.booting = false;
    connectWebSocket();
    ignoreLoad(loadInitialProjects());
    ignoreLoad(loadMyAgents());
    ignoreLoad(loadInbox());
    ignoreLoad(loadNotificationHistory());
    ignoreLoad(loadNotificationPreferences());
    ignoreLoad(loadWorkflowTemplates());
    if (profile.role === 'admin') {
      ignoreLoad(loadUsers());
      ignoreLoad(loadTenants());
    }
  } catch (error) {
    if (seq !== appState.authSessionSeq) return;
    // Only a definitive HTTP 401 or an explicit switch/logout drops the saved credential.
    appState.restoreError = error instanceof ApiError && error.status === 408
      ? '验证会话超时。已保留登录凭证，可以重试。'
      : '暂时无法验证会话。已保留登录凭证，可以重试。';
    appState.booting = false;
  }
}

export async function loadProjects() {
  return loadSection('projects', () => api<ProjectItem[]>('/api/v1/projects'), projects => {
    appState.projects = expectArray(projects);
  });
}

async function loadInitialProjects() {
  const seq = appState.authSessionSeq;
  await loadProjects();
  if (seq === appState.authSessionSeq && !appState.selectedProjectId && appState.projects[0]) {
    ignoreLoad(selectProject(appState.projects[0].id));
  }
}

function loadProjectWork(pid: string) {
  return loadSection('projectWork', () => Promise.all([
    projectApi<ProjectMemberItem[]>(`/api/v1/projects/${pid}/members`),
    projectApi<RequirementItem[]>(`/api/v1/projects/${pid}/requirements`),
    projectApi<TaskItem[]>(`/api/v1/projects/${pid}/tasks`),
  ]), ([members, requirements, tasks]) => {
    // Validate the batch before applying any of it. Older same-project retry attempts
    // may still finish, but only the latest section attempt writes its data.
    const validated = [expectArray(members), expectArray(requirements), expectArray(tasks)] as const;
    [appState.projectMembers, appState.requirements, appState.tasks] = validated;
  }, true);
}

type DelegationResponse = DelegationItem & {requester_member_id?:string;recipient_member_id?:string;requester_name?:string;recipient_name?:string};
function normalizedDelegations(items:DelegationResponse[]):DelegationItem[] {
  return expectArray(items).map(d=>({...d,from_member_id:d.requester_member_id??d.from_member_id,from_name:d.requester_name??d.from_name,
    to_member_id:d.recipient_member_id??d.to_member_id,to_name:d.recipient_name??d.to_name}));
}
function loadProjectAgentContext(pid: string) {
  return loadSection('projectAgents', () => Promise.all([
    projectApi<{ items: AppState['projectBoundAgents'] }>(`/api/v1/projects/${pid}/bound-agent-identities`),
    projectApi<{ items: ProjectAgentItem[] }>(`/api/v1/projects/${pid}/agents`),
    projectApi<{ items: DelegationItem[] }>(`/api/v1/projects/${pid}/delegation-snapshots?limit=200`),
  ]), ([bound, agents, delegations]) => {
    const validated = [expectArray(bound.items), expectArray(agents.items), normalizedDelegations(delegations.items)] as const;
    [appState.projectBoundAgents, appState.projectAgents, appState.delegations] = validated;
  }, true);
}

export async function selectProject(projectId: string, waitForSupplemental = false) {
  if (!projectId) return;
  const previous = appState.selectedProjectId;
  const seq = ++appState.projectSelectionSeq;
  cancelProjectRequests();
  if (previous !== projectId) {
    clearProjectContext();
    appState.selectedProjectId = projectId;
    if (!canAccessPage(appState.activePage)) navigateTo('workbench');
  }
  const core = loadProjectWork(projectId);
  const supplemental = Promise.allSettled([
    loadProjectAgentContext(projectId),
    loadSection('overview', () => loadOverviewAndHealth(projectId, seq), () => {}, true),
    loadSection('governance', () => loadGovernanceData(projectId, seq), () => {}, true),
    loadSection('coordination', () => loadCoordination(projectId, seq), () => {}, true),
  ]);
  await core;
  if (!waitForSupplemental) return;
  const results = await supplemental;
  if (seq !== appState.projectSelectionSeq || appState.selectedProjectId !== projectId) return;
  const failure = results.find(result => result.status === 'rejected');
  if (failure?.status === 'rejected') throw failure.reason;
}

export function chooseProject(projectId: string) {
  ignoreLoad(selectProject(projectId));
}

async function loadOverviewAndHealth(pid: string, seq: number) {
  const [health, gov] = await Promise.all([
    projectApi<{ health_score: number | null; items: WorkHealthItem[] }>(`/api/v1/projects/${pid}/work-health`),
    projectApi<Record<string, unknown>>(`/api/v1/projects/${pid}/governance`),
  ]);
  if (seq !== appState.projectSelectionSeq || appState.selectedProjectId !== pid) return;
  appState.workHealthScore = health.health_score ?? null;
  appState.workHealthItems = health.items || [];
  appState.governanceSummary = gov;
}

export async function loadCollaborationData(pid = appState.selectedProjectId, seq = appState.projectSelectionSeq) {
  if (!pid) return;
  const [agentRes, delRes] = await Promise.all([
    projectApi<{ items: ProjectAgentItem[] }>(`/api/v1/projects/${pid}/agents`),
    projectApi<{ items: DelegationItem[] }>(`/api/v1/projects/${pid}/delegation-snapshots?limit=200`),
  ]);
  if (seq !== appState.projectSelectionSeq || appState.selectedProjectId !== pid) return;
  appState.projectAgents = agentRes.items || [];
  appState.delegations = normalizedDelegations(delRes.items);
}

export async function loadCoordination(pid = appState.selectedProjectId, seq = appState.projectSelectionSeq) {
  if (!pid) return;
  const data = await projectApi<Record<string, unknown>>(`/api/v1/projects/${pid}/coordination`);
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
    const response = await projectApi<{ items: ApprovalItem[] }>(`/api/v1/projects/${pid}/approvals?status=ALL`);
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
    projectApi<{ config: WorkflowConfig }>(`/api/v1/projects/${pid}/workflow`),
    projectApi<{ gates: Record<string, { config: Record<string, unknown>; system_locked?: boolean }> }>(`/api/v1/projects/${pid}/gates`),
    projectApi<{ items: DecisionItem[] }>(`/api/v1/projects/${pid}/decisions?limit=100`),
    projectApi<{ policy: QualityPolicy }>(`/api/v1/projects/${pid}/quality-policy`),
    projectApi<Record<string, unknown>>(`/api/v1/projects/${pid}/quality-dashboard?days=${appState.qualityRangeDays}`),
    projectApi<{ items: QualityRiskItem[] }>(`/api/v1/projects/${pid}/risks?limit=100`),
    projectApi<{ items: Array<Record<string, unknown>> }>(`/api/v1/projects/${pid}/audit?limit=100`),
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
  await selectProject(appState.selectedProjectId, true);
}

export async function refreshActiveView() {
  const tasks: Array<Promise<unknown>> = [
    loadInitialProjects(),
    loadMyAgents(),
    loadInbox(),
    loadNotificationHistory(),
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
  const seq = appState.projectSelectionSeq;
  const res = await projectApi<{ items: Array<Pick<AgentItem, 'id' | 'name' | 'description' | 'status' | 'owner_member_id' | 'tenant_id' | 'created_at' | 'updated_at' | 'last_seen_at'>> }>(`/api/v1/projects/${pid}/bound-agent-identities`);
  const items=expectArray(res.items);
  if(items.some(item=>!item || typeof item.id!=='string' || !item.id || !['ACTIVE','DISABLED'].includes(item.status)))
    throw new ApiError(502,'服务器返回了无效的项目 Agent 列表，请重试');
  if (seq === appState.projectSelectionSeq && appState.selectedProjectId === pid) appState.projectBoundAgents = items;
}

export async function loadMyAgents() {
  const owner = appState.me?.id;
  if (!owner) return;
  return loadSection('agents', () => Promise.all([
    api<AgentItem[]>('/api/v1/agents?owned_only=true'),
    api<{ items: AgentTaskGrantItem[] }>('/api/v1/agent-grants/me'),
    api<{ items: AgentTaskGrantItem[] }>('/api/v1/agent-grants/me/issued'),
    api<{ items: CollaborationGrantItem[] }>('/api/v1/members/me/collaboration-grants'),
  ]), ([agentsList, taskGrantsRes, issuedTaskGrantsRes, collabGrantsRes]) => {
    if (appState.me?.id !== owner) return;
    // The personal surface remains owner-only even against an older API.
    appState.myAgents = expectArray(agentsList).filter(agent => agent.owner_member_id === owner);
    appState.myTaskGrants = taskGrantsRes.items || [];
    appState.myIssuedTaskGrants = issuedTaskGrantsRes.items || [];
    appState.myCollaborationGrants = collabGrantsRes.items || [];
  });
}

function requestInboxRefresh() {
  // Push updates cannot keep replacing a slow read and hiding its timeout.
  // An unsuccessful read is explicitly retryable from the UI.
  if (appState.startup.inbox === 'error') return;
  if (inboxReads > 0 || appState.startup.inbox !== 'ready') {
    inboxRefreshPending = true;
    return;
  }
  ignoreLoad(loadInbox());
}

export async function loadInbox(status?: 'PENDING' | 'ACKNOWLEDGED' | 'ALL') {
  if (status && status !== appState.inboxFilter) {
    appState.inboxFilter = status;
    appState.startup.inbox = 'loading';
  }
  const filter = appState.inboxFilter;
  const session = appState.authSessionSeq;
  inboxReads += 1;
  try {
    await loadSection('inbox', () =>
      api<{ items: NotificationItem[]; unread_count: number }>(`/api/v1/me/notifications?status=${filter}&limit=100`),
      res => {
        if (typeof res?.unread_count !== 'number') throw new ApiError(502, '服务器返回了无效通知，请重试');
        appState.notifications = expectArray(res.items);
        appState.unreadCount = res.unread_count;
      },
    );
  } finally {
    if (session === appState.authSessionSeq) {
      inboxReads -= 1;
      if (inboxReads === 0 && inboxRefreshPending) {
        inboxRefreshPending = false;
        if (appState.startup.inbox === 'ready') ignoreLoad(loadInbox());
      }
    }
  }
}

function loadNotificationDelivery() {
  return loadSection('delivery', () =>
    api<{ items: NotificationItem[] }>('/api/v1/me/notification-delivery?status=ALL&limit=100'),
    res => { appState.notificationDelivery = res.items || []; },
  );
}
function loadNotificationAudit() {
  return loadSection('notificationAudit', () =>
    api<{ items: Array<Record<string, unknown>> }>('/api/v1/me/notification-audit?limit=100'),
    res => { appState.notificationAudit = res.items || []; },
  );
}
export function loadNotificationHistory() {
  return Promise.all([loadNotificationDelivery(), loadNotificationAudit()]);
}

export async function loadNotificationPreferences() {
  return loadSection('preferences', () => api<NotificationPrefs>('/api/v1/me/notification-preferences'),
    prefs => { appState.notificationPrefs = prefs; });
}

export async function loadWorkflowTemplates() {
  return loadSection('templates', () => api<{ items: WorkflowTemplate[] }>('/api/v1/workflow-templates'),
    res => { appState.workflowTemplates = res.items || []; });
}

export async function loadUsers() {
  if (!isAdmin.value) return;
  return loadSection('users', () => api<PlatformMember[]>('/api/v1/members'),
    users => { appState.users = expectArray(users); });
}

export async function loadTenants() {
  if (!isAdmin.value) return;
  return loadSection('tenants', () => api<TenantItem[]>('/api/v1/tenants'),
    tenants => { appState.tenants = expectArray(tenants); });
}

export function retryStartup(section: StartupSection) {
  const pid = appState.selectedProjectId;
  const seq = appState.projectSelectionSeq;
  const loaders: Record<StartupSection, () => Promise<unknown>> = {
    projects: loadInitialProjects, agents: loadMyAgents, inbox: loadInbox, delivery: loadNotificationDelivery,
    notificationAudit: loadNotificationAudit, preferences: loadNotificationPreferences,
    templates: loadWorkflowTemplates, users: loadUsers, tenants: loadTenants,
    projectWork: () => loadProjectWork(pid),
    projectAgents: () => loadProjectAgentContext(pid),
    overview: () => loadSection('overview', () => loadOverviewAndHealth(pid, seq), () => {}, true),
    governance: () => loadSection('governance', () => loadGovernanceData(pid, seq), () => {}, true),
    coordination: () => loadSection('coordination', () => loadCoordination(pid, seq), () => {}, true),
  };
  if (!appState.me || (projectSections.includes(section) && !pid)) return;
  ignoreLoad(loaders[section]());
}

export function navigateTo(page: NavPageId) {
  if (!canAccessPage(page)) {
    showToast('当前角色无权访问该页面', 'error');
    return;
  }
  if (appState.activePage !== page) appState.searchQuery = '';
  appState.activePage = page;
  if (page === 'agents' && appState.startup.agents !== 'loading') ignoreLoad(loadMyAgents());
  if (page === 'exceptions') {
    if (appState.startup.inbox !== 'loading') ignoreLoad(loadInbox());
    if (appState.startup.delivery !== 'loading') ignoreLoad(loadNotificationDelivery());
    if (appState.startup.notificationAudit !== 'loading') ignoreLoad(loadNotificationAudit());
    if (appState.startup.preferences !== 'loading') ignoreLoad(loadNotificationPreferences());
    if (appState.selectedProjectId && appState.startup.coordination !== 'loading') retryStartup('coordination');
  }
  if (page === 'users' && isAdmin.value) {
    if (appState.startup.users !== 'loading') ignoreLoad(loadUsers());
    if (appState.startup.tenants !== 'loading') ignoreLoad(loadTenants());
  }
}
