import { Router, type Request, type Response } from 'express';
import { assessArtifactQuality } from '../artifactQuality.js';
import {
  actor,
  artifacts,
  artifactVersions,
  assignments,
  DEFAULT_PROJECT_WORKFLOW,
  DEFAULT_QUALITY_POLICY,
  delegations,
  dependencies,
  events,
  HttpError,
  isAdmin,
  members,
  normalizeWorkflowStages,
  now,
  projectApprovals,
  projectGates,
  projectMembers,
  projectQualityPolicies,
  projectWorkflows,
  qualityRisks,
  recordEvent,
  requireMemberActor,
  requireProjectAccess,
  requireTaskAccess,
  requirements,
  taskProject,
  taskRegressions,
  tasks,
  uuidHex,
  WORKFLOW_TEMPLATES,
  workPackages,
  type WorkflowConfig,
} from '../store.js';

export const governanceRouter = Router();

function projectTasksList(pid: string) {
  const reqIds = new Set([...requirements.values()].filter((r) => r.project_id === pid).map((r) => r.id));
  return [...tasks.values()].filter((t) => reqIds.has(t.requirement_id));
}

function getEffectiveWorkflow(pid: string): WorkflowConfig {
  const saved = projectWorkflows.get(pid);
  return saved ? saved.config : DEFAULT_PROJECT_WORKFLOW;
}

function getEffectiveQualityPolicy(pid: string): {
  policy: Record<string, unknown>;
  updated_by: string | null;
  updated_at: string | null;
  source: string;
} {
  const saved = projectQualityPolicies.get(pid);
  if (saved) {
    return { policy: saved.policy, updated_by: saved.updated_by, updated_at: saved.updated_at, source: 'project' };
  }
  return { policy: { ...DEFAULT_QUALITY_POLICY }, updated_by: null, updated_at: null, source: 'system-default' };
}

governanceRouter.get('/api/v1/projects/:pid/governance', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const pTasks = projectTasksList(pid);
  const total = pTasks.length;
  const statusCounts: Record<string, number> = {};
  const responsibilityMap = new Map<
    string,
    { member_id: string; member_name: string; assigned_task_ids: string[]; done: number; active: number; review: number; blocked: number }
  >();

  for (const t of pTasks) {
    statusCounts[t.status] = (statusCounts[t.status] || 0) + 1;
    const taskAssignees = assignments.filter((x) => x.task_id === t.id);
    for (const asgn of taskAssignees) {
      const m = members.get(asgn.member_id);
      if (!m) continue;
      let slot = responsibilityMap.get(m.id);
      if (!slot) {
        slot = { member_id: m.id, member_name: m.name, assigned_task_ids: [], done: 0, active: 0, review: 0, blocked: 0 };
        responsibilityMap.set(m.id, slot);
      }
      if (!slot.assigned_task_ids.includes(t.id)) {
        slot.assigned_task_ids.push(t.id);
        if (t.status === 'DONE') slot.done += 1;
        else if (t.status === 'REVIEW') slot.review += 1;
        else if (t.status === 'BLOCKED') slot.blocked += 1;
        else slot.active += 1;
      }
    }
  }

  const pkgRisks: Record<string, number> = {};
  for (const w of workPackages.values()) {
    if (w.project_id === pid && w.status === 'ACTIVE') {
      pkgRisks[w.risk_state] = (pkgRisks[w.risk_state] || 0) + 1;
    }
  }

  const doneCount = statusCounts.DONE || 0;
  res.json({
    project_id: pid,
    task_total: total,
    task_status_counts: statusCounts,
    completed_tasks: doneCount,
    completion_percent: total ? Math.round((doneCount * 100) / total) : 100,
    pending_reviews: statusCounts.REVIEW || 0,
    open_tasks: total - doneCount,
    active_work_package_risk_counts: pkgRisks,
    at_risk_work_packages: (pkgRisks.OVERDUE || 0) + (pkgRisks.BLOCKED_DEPENDENCY || 0) + (pkgRisks.STALLED || 0),
    responsibility: [...responsibilityMap.values()],
    completion_gate: total && doneCount === total ? 'SATISFIED' : !total ? 'EMPTY' : 'OPEN',
    message_delivery: {
      checked_messages: 0,
      dispatch_counts: {},
      ack_counts: {},
      incident_count: 0,
      open_incidents: 0,
      investigating_incidents: 0,
      resolved_incidents: 0,
      accepted_risk_incidents: 0,
      incidents: [],
      trend_since_utc_midnight: [],
      sla_policy: { pending_dispatch_seconds: 120, unacked_seconds: 300 },
      truncated: false,
    },
  });
});

governanceRouter.get('/api/v1/projects/:pid/work-health', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const counts: Record<string, number> = {};
  const items = [...workPackages.values()]
    .filter((w) => w.project_id === pid && w.status === 'ACTIVE')
    .map((w) => {
      const t = tasks.get(w.child_task_id);
      counts[w.risk_state] = (counts[w.risk_state] || 0) + 1;
      const blockers = dependencies
        .filter((d) => d.task_id === w.child_task_id)
        .map((d) => tasks.get(d.depends_on_task_id))
        .filter((dep): dep is NonNullable<typeof dep> => Boolean(dep && dep.status !== 'DONE'))
        .map((dep) => ({ depends_on_task_id: dep.id, title: dep.title, status: dep.status }));
      return {
        work_package_id: w.id,
        parent_task_id: w.parent_task_id,
        child_task_id: w.child_task_id,
        correlation_id: w.correlation_id,
        title: t?.title || w.child_task_id,
        task_status: t?.status || 'READY',
        progress: t?.progress || 0,
        assignee_member_id: w.assignee_member_id,
        agent_name: w.agent_name,
        sla_due_at: w.sla_due_at,
        risk_state: w.risk_state,
        needs_attention: w.needs_attention,
        blocking_dependencies: blockers,
        last_activity_at: t?.updated_at || w.updated_at,
      };
    });
  const total = items.length;
  const atRisk = (counts.OVERDUE || 0) + (counts.BLOCKED_DEPENDENCY || 0) + (counts.STALLED || 0);
  res.json({
    project_id: pid,
    work_package_count: total,
    at_risk_count: atRisk,
    health_score: total ? Math.round((100 * (total - atRisk)) / total) : 100,
    risk_counts: counts,
    items,
  });
});

governanceRouter.get('/api/v1/projects/:pid/coordination', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const pTasks = projectTasksList(pid);
  const exceptionPackages = [...workPackages.values()]
    .filter(
      (w) =>
        w.project_id === pid &&
        w.status === 'ACTIVE' &&
        (w.needs_attention || ['OVERDUE', 'BLOCKED_DEPENDENCY', 'STALLED', 'IN_REVIEW'].includes(w.risk_state))
    )
    .map((w) => {
      const t = tasks.get(w.child_task_id);
      return {
        work_package_id: w.id,
        parent_task_id: w.parent_task_id,
        child_task_id: w.child_task_id,
        assignee_member_id: w.assignee_member_id,
        assignee_name: members.get(w.assignee_member_id)?.name || w.assignee_member_id,
        agent_name: w.agent_name,
        risk_state: w.risk_state,
        needs_attention: w.needs_attention,
        stall_reason: w.stall_reason,
        title: t?.title || w.child_task_id,
        task_status: t?.status || 'READY',
        progress: t?.progress || 0,
      };
    });

  const unclaimedTasks = pTasks
    .filter(
      (t) =>
        t.status !== 'DONE' &&
        !assignments.some((as) => as.task_id === t.id) &&
        ![...workPackages.values()].some((w) => w.child_task_id === t.id && w.status === 'ACTIVE')
    )
    .map((t) => ({ task_id: t.id, title: t.title, status: t.status, progress: t.progress, updated_at: t.updated_at }));

  const pendingReviews = pTasks
    .filter((t) => t.status === 'REVIEW')
    .map((t) => ({ task_id: t.id, title: t.title, status: t.status, progress: t.progress, updated_at: t.updated_at }));

  const pendingDelegations = [...delegations.values()].filter((d) => d.project_id === pid && d.status === 'PENDING');

  res.json({
    project_id: pid,
    exception_packages: exceptionPackages,
    unclaimed_tasks: unclaimedTasks,
    pending_reviews: pendingReviews,
    pending_delegations: pendingDelegations,
  });
});

// Workflow Templates & Project Workflow & Gates
governanceRouter.get('/api/v1/workflow-templates', (req: Request, res: Response) => {
  actor(req);
  res.json({ items: WORKFLOW_TEMPLATES });
});

governanceRouter.get('/api/v1/projects/:pid/workflow', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const saved = projectWorkflows.get(pid);
  if (saved) return res.json({ project_id: pid, ...saved });
  return res.json({ project_id: pid, config: DEFAULT_PROJECT_WORKFLOW, source: 'system-default' });
});

governanceRouter.post('/api/v1/projects/:pid/workflow/apply-template', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a, true);
  const templateId = String(req.body?.template_id ?? '').trim();
  const tpl = WORKFLOW_TEMPLATES.find((t) => t.id === templateId);
  if (!tpl) {
    throw new HttpError(404, `Workflow template not found: ${templateId}`);
  }
  const stamp = now();
  const cfg: WorkflowConfig = {
    enabled: true,
    template_id: tpl.id,
    template_name: tpl.name,
    stages: normalizeWorkflowStages(tpl.stages),
  };
  projectWorkflows.set(pid, { config: cfg, updated_by: a.id, updated_at: stamp });
  recordEvent('project.workflow.template_applied', a.id, null, {
    project_id: pid,
    template_id: tpl.id,
    template_name: tpl.name,
  });

  let updatedPolicy: Record<string, unknown> | null = null;
  if (req.body?.apply_recommended_quality_policy) {
    updatedPolicy = { ...tpl.recommended_quality_policy };
    projectQualityPolicies.set(pid, {
      policy: updatedPolicy,
      updated_by: a.id,
      updated_at: stamp,
    });
    recordEvent('project.quality_policy.updated', a.id, null, {
      project_id: pid,
      policy: updatedPolicy,
      source_template: tpl.id,
    });
  }

  res.json({
    project_id: pid,
    config: cfg,
    quality_policy: updatedPolicy,
    updated_by: a.id,
    updated_at: stamp,
  });
});

governanceRouter.put('/api/v1/projects/:pid/workflow', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a, true);
  const stagesRaw = Array.isArray(req.body?.stages) ? req.body.stages : [];
  const normalized = normalizeWorkflowStages(stagesRaw);
  if (!normalized.some((s) => s.key === 'REVIEW')) {
    throw new HttpError(422, 'System governance requires a REVIEW stage');
  }
  const cfg: WorkflowConfig = {
    enabled: Boolean(req.body?.enabled ?? true),
    template_id: req.body?.template_id ? String(req.body.template_id) : null,
    template_name: req.body?.template_name ? String(req.body.template_name) : null,
    stages: normalized,
  };
  const stamp = now();
  projectWorkflows.set(pid, { config: cfg, updated_by: a.id, updated_at: stamp });
  recordEvent('project.workflow.updated', a.id, null, { project_id: pid, config: cfg });
  res.json({ project_id: pid, config: cfg, updated_by: a.id, updated_at: stamp });
});

governanceRouter.get('/api/v1/projects/:pid/gates', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const gatesObj: Record<string, unknown> = {};
  const custom = projectGates.get(pid);
  if (custom) {
    for (const [k, v] of custom.entries()) {
      gatesObj[k] = v;
    }
  }
  gatesObj.REVIEW_REQUIRED = {
    config: { enabled: true, required_roles: ['reviewer'], required_evidence: true, required_all_tasks_done: false },
    system_locked: true,
  };
  gatesObj.DELIVERY_EVIDENCE = {
    config: { enabled: true, required_roles: ['owner', 'manager', 'reviewer'], required_evidence: true, required_all_tasks_done: true },
    system_locked: true,
  };
  res.json({ project_id: pid, gates: gatesObj });
});

governanceRouter.put('/api/v1/projects/:pid/gates/:gate_key', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  const gateKey = String(req.params.gate_key);
  if (gateKey === 'REVIEW_REQUIRED' || gateKey === 'DELIVERY_EVIDENCE') {
    throw new HttpError(409, 'System governance gate cannot be disabled or weakened');
  }
  if (gateKey === 'ARTIFACT_QUALITY') {
    throw new HttpError(409, 'Use the project quality-policy endpoint to change artifact quality rules');
  }
  requireProjectAccess(pid, a, true);
  let map = projectGates.get(pid);
  if (!map) {
    map = new Map();
    projectGates.set(pid, map);
  }
  const stamp = now();
  const entry = { config: req.body || {}, updated_by: a.id, updated_at: stamp };
  map.set(gateKey, entry);
  res.json({ project_id: pid, gate_key: gateKey, ...entry });
});

// Decisions, Approvals, Role Change Requests, Audit
governanceRouter.post('/api/v1/projects/:pid/decisions', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a, true);
  const title = String(req.body?.title ?? '').trim();
  const decision = String(req.body?.decision ?? '').trim();
  if (!title || !decision) throw new HttpError(422, 'title and decision are required');
  const did = `dec_${uuidHex(12)}`;
  const eid = recordEvent('project.decision.created', a.id, null, {
    project_id: pid,
    decision_id: did,
    title,
    decision,
    accountable_member_id: req.body?.accountable_member_id || a.id,
    related_task_ids: req.body?.related_task_ids || [],
  });
  res.json({ id: did, event_id: eid, project_id: pid, title, decision });
});

governanceRouter.get('/api/v1/projects/:pid/decisions', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const items = events
    .filter((e) => e.event_type === 'project.decision.created')
    .map((e) => ({ e, p: JSON.parse(e.payload || '{}') }))
    .filter(({ p }) => p.project_id === pid)
    .sort((x, y) => y.e.created_at.localeCompare(x.e.created_at))
    .map(({ e, p }) => ({
      id: p.decision_id,
      title: p.title,
      decision: p.decision,
      accountable_member_id: p.accountable_member_id,
      accountable_name: members.get(p.accountable_member_id)?.name || p.accountable_member_id,
      actor_member_id: e.actor_member_id,
      actor_name: members.get(e.actor_member_id || '')?.name || e.actor_member_id,
      created_at: e.created_at,
    }));
  res.json({ project_id: pid, items });
});

governanceRouter.post('/api/v1/projects/:pid/role-change-requests', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  const project = requireProjectAccess(pid, a, true);
  const memberId = String(req.body?.member_id ?? '');
  const newRole = String(req.body?.new_role ?? req.body?.role ?? 'member');
  const pm = projectMembers.find((x) => x.project_id === pid && x.member_id === memberId);
  if (!pm) throw new HttpError(404, 'Project member not found');
  const id = `apr_${uuidHex(12)}`;
  const item = {
    id,
    project_id: pid,
    action: 'project.member.role_change',
    payload: { member_id: memberId, previous_role: pm.role, new_role: newRole, reason: String(req.body?.reason ?? '') },
    status: 'PENDING' as const,
    requester_member_id: a.id,
    decided_by: null,
    decision_reason: null,
    created_at: now(),
    decided_at: null,
  };
  projectApprovals.set(id, item);
  recordEvent('project.approval.requested', a.id, null, { project_id: pid, approval_id: id }, null, project.tenant_id);
  res.json(item);
});

governanceRouter.get('/api/v1/projects/:pid/approvals', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const status = String(req.query.status || 'PENDING').toUpperCase();
  const items = [...projectApprovals.values()]
    .filter((x) => x.project_id === pid && (status === 'ALL' || x.status === status))
    .sort((x, y) => y.created_at.localeCompare(x.created_at));
  res.json({ items });
});

governanceRouter.post('/api/v1/projects/:pid/approvals/:approval_id/decision', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a, true);
  const item = projectApprovals.get(String(req.params.approval_id));
  if (!item || item.project_id !== pid) throw new HttpError(404, 'Approval not found');
  const decision = String(req.body?.decision ?? '').toUpperCase();
  if (decision !== 'APPROVE' && decision !== 'REJECT') {
    throw new HttpError(422, 'decision must be APPROVE or REJECT');
  }
  item.status = decision === 'APPROVE' ? 'APPROVED' : 'REJECTED';
  item.decided_by = a.id;
  item.decision_reason = String(req.body?.reason ?? '');
  item.decided_at = now();
  const targetMemberId = String(item.payload.member_id || '');
  const newRole = String(item.payload.new_role || 'member');
  if (decision === 'APPROVE' && targetMemberId) {
    const pm = projectMembers.find((x) => x.project_id === pid && x.member_id === targetMemberId);
    if (pm) pm.role = newRole;
  }
  res.json({
    approval_id: item.id,
    status: item.status,
    member_id: targetMemberId,
    role: decision === 'APPROVE' ? newRole : item.payload.previous_role,
  });
});

governanceRouter.get('/api/v1/projects/:pid/audit', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const limit = Math.max(1, Math.min(Number(req.query.limit || 100), 500));
  const pTaskIds = new Set(projectTasksList(pid).map((t) => t.id));
  const items = events
    .filter((e) => {
      if (e.task_id && pTaskIds.has(e.task_id)) return true;
      try {
        const p = JSON.parse(e.payload || '{}');
        return p.project_id === pid;
      } catch {
        return false;
      }
    })
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .slice(0, limit)
    .map((e) => ({
      id: e.id,
      event_type: e.event_type,
      actor_member_id: e.actor_member_id,
      actor_name: members.get(e.actor_member_id || '')?.name || e.actor_member_id,
      task_id: e.task_id,
      payload: JSON.parse(e.payload || '{}'),
      created_at: e.created_at,
    }));
  res.json({ project_id: pid, items });
});

governanceRouter.get('/api/v1/projects/:pid/audit.csv', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const pTaskIds = new Set(projectTasksList(pid).map((t) => t.id));
  const csvEsc = (v: unknown) => `"${String(v ?? '').replace(/"/g, '""')}"`;
  const rows = events
    .filter((e) => {
      if (e.task_id && pTaskIds.has(e.task_id)) return true;
      try {
        return JSON.parse(e.payload || '{}').project_id === pid;
      } catch {
        return false;
      }
    })
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .map((e) => [e.id, e.event_type, e.actor_member_id || '', e.task_id || '', e.created_at].map(csvEsc).join(','));
  res.setHeader('Content-Type', 'text/csv; charset=utf-8');
  res.setHeader('Content-Disposition', `attachment; filename="daep-audit-${pid}.csv"`);
  res.send(['id,event_type,actor_member_id,task_id,created_at', ...rows].join('\n') + '\n');
});

// Requirement Acceptance
governanceRouter.get('/api/v1/requirements/:rid/acceptance-report', (req: Request, res: Response) => {
  const a = actor(req);
  const r = requirements.get(String(req.params.rid));
  if (!r) throw new HttpError(404, 'Requirement not found');
  requireProjectAccess(r.project_id, a);
  const reqTasks = [...tasks.values()]
    .filter((t) => t.requirement_id === r.id)
    .sort((x, y) => x.created_at.localeCompare(y.created_at))
    .map((t) => {
      const taskArts = artifacts.filter((ar) => ar.task_id === t.id);
      const latestVer = artifactVersions
        .filter((v) => v.task_id === t.id)
        .sort((x, y) => y.version_number - x.version_number)[0];
      const latestArt = latestVer ? artifacts.find((ar) => ar.id === latestVer.artifact_id) : undefined;
      return {
        id: t.id,
        title: t.title,
        status: t.status,
        progress: t.progress,
        updated_at: t.updated_at,
        artifact_count: taskArts.length,
        latest_artifact_version: latestVer
          ? {
              ...latestVer,
              artifact_type: latestArt?.artifact_type,
              uri: latestArt?.uri,
              commit_sha: latestArt?.commit_sha,
            }
          : null,
        latest_artifact_review_status: latestVer?.review_status || null,
      };
    });
  const missing = reqTasks.filter((t) => t.status !== 'DONE' || t.artifact_count === 0).map((t) => t.id);
  res.json({
    requirement: r,
    acceptance_criteria: r.acceptance_criteria,
    tasks: reqTasks,
    missing_task_ids: missing,
    ready_for_acceptance: reqTasks.length > 0 && missing.length === 0,
  });
});

governanceRouter.post('/api/v1/requirements/:rid/acceptance', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const r = requirements.get(String(req.params.rid));
  if (!r) throw new HttpError(404, 'Requirement not found');
  requireProjectAccess(r.project_id, a, true);
  const decision = String(req.body?.decision ?? '').toUpperCase();
  if (decision !== 'APPROVE' && decision !== 'REJECT') {
    throw new HttpError(422, 'decision must be APPROVE or REJECT');
  }
  r.status = decision === 'APPROVE' ? 'ACCEPTED' : 'REJECTED';
  recordEvent('requirement.acceptance', a.id, null, {
    project_id: r.project_id,
    requirement_id: r.id,
    decision,
    comment: String(req.body?.comment ?? ''),
    verified_criteria_indexes: req.body?.verified_criteria_indexes || [],
  });
  res.json({ id: r.id, status: r.status });
});

// Quality Policy, Quality Dashboard, Risks, Regressions, Artifact Quality & Versions
governanceRouter.get('/api/v1/projects/:pid/quality-policy', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const rec = getEffectiveQualityPolicy(pid);
  res.json({ project_id: pid, ...rec });
});

governanceRouter.put('/api/v1/projects/:pid/quality-policy', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a, true);
  const policy = {
    require_commit_sha: Boolean(req.body?.require_commit_sha ?? false),
    min_coverage_percent: req.body?.min_coverage_percent ?? null,
    max_failed_tests: req.body?.max_failed_tests ?? null,
    require_test_report: Boolean(req.body?.require_test_report ?? false),
    required_artifact_types: Array.isArray(req.body?.required_artifact_types)
      ? req.body.required_artifact_types.map(String)
      : [],
  };
  const stamp = now();
  projectQualityPolicies.set(pid, { policy, updated_by: a.id, updated_at: stamp });
  recordEvent('project.quality_policy.updated', a.id, null, { project_id: pid, policy });
  res.json({ project_id: pid, policy, updated_by: a.id, updated_at: stamp, source: 'project' });
});

governanceRouter.get('/api/v1/projects/:pid/quality-dashboard', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  const days = Number(req.query.days || 30);
  if (![7, 30, 90].includes(days)) throw new HttpError(422, 'days must be one of 7, 30, or 90');
  requireProjectAccess(pid, a);
  const cutoff = new Date(Date.now() - days * 86400 * 1000).toISOString();
  const pTaskIds = new Set(projectTasksList(pid).map((t) => t.id));
  const versions = artifactVersions.filter((v) => pTaskIds.has(v.task_id) && v.created_at >= cutoff);

  const totals: Record<string, number> = { PASS: 0, FAIL: 0, NEEDS_REVIEW: 0 };
  const taskSet = new Set<string>();
  const failures: Array<Record<string, unknown>> = [];
  const dailyMap = new Map<string, { date: string; pass: number; fail: number; needs_review: number }>();
  const dimTask = new Map<string, { key: string; PASS: number; FAIL: number; NEEDS_REVIEW: number; total: number }>();
  const dimType = new Map<string, { key: string; PASS: number; FAIL: number; NEEDS_REVIEW: number; total: number }>();
  const dimAgent = new Map<string, { key: string; PASS: number; FAIL: number; NEEDS_REVIEW: number; total: number }>();
  const dimMember = new Map<string, { key: string; PASS: number; FAIL: number; NEEDS_REVIEW: number; total: number }>();

  const bumpDim = (map: Map<string, { key: string; PASS: number; FAIL: number; NEEDS_REVIEW: number; total: number }>, key: string, status: string) => {
    let slot = map.get(key);
    if (!slot) {
      slot = { key, PASS: 0, FAIL: 0, NEEDS_REVIEW: 0, total: 0 };
      map.set(key, slot);
    }
    slot.total += 1;
    if (status === 'PASS') slot.PASS += 1;
    else if (status === 'FAIL') slot.FAIL += 1;
    else slot.NEEDS_REVIEW += 1;
  };

  for (const v of versions) {
    taskSet.add(v.task_id);
    const art = artifacts.find((ar) => ar.id === v.artifact_id);
    const report = assessArtifactQuality(
      art?.artifact_type,
      art?.uri,
      art?.commit_sha,
      art?.metadata,
      (v.quality_policy_snapshot?.policy as Record<string, unknown>) || null
    );
    totals[report.status] = (totals[report.status] || 0) + 1;
    const dateKey = v.created_at.slice(0, 10);
    const dSlot = dailyMap.get(dateKey) || { date: dateKey, pass: 0, fail: 0, needs_review: 0 };
    if (report.status === 'PASS') dSlot.pass += 1;
    else if (report.status === 'FAIL') dSlot.fail += 1;
    else dSlot.needs_review += 1;
    dailyMap.set(dateKey, dSlot);

    const taskLabel = tasks.get(v.task_id)?.title || v.task_id;
    bumpDim(dimTask, taskLabel, report.status);
    bumpDim(dimType, art?.artifact_type || 'unknown', report.status);
    if (v.agent_id) bumpDim(dimAgent, v.agent_id, report.status);
    if (v.actor_member_id) bumpDim(dimMember, members.get(v.actor_member_id)?.name || v.actor_member_id, report.status);

    if (report.status === 'FAIL') {
      failures.push({
        version_id: v.id,
        version_number: v.version_number,
        task_id: v.task_id,
        task_title: taskLabel,
        artifact_type: art?.artifact_type,
        actor_type: v.actor_type,
        member_name: v.actor_member_id ? members.get(v.actor_member_id)?.name : null,
        agent_name: v.agent_id,
        score: report.score,
        created_at: v.created_at,
      });
    }
  }

  const totalVersions = versions.length;
  const passRate = totalVersions ? Math.round((totals.PASS * 100) / totalVersions) : null;
  const dailyTrend = [...dailyMap.values()].sort((x, y) => x.date.localeCompare(y.date));

  res.json({
    project_id: pid,
    days,
    quality_totals: totals,
    task_count: taskSet.size,
    pass_rate: passRate,
    trend: dailyTrend,
    daily_trend: dailyTrend,
    failures,
    recent_failures: failures.slice().reverse(),
    dimensions: {
      task: [...dimTask.values()],
      artifact_type: [...dimType.values()],
      agent: [...dimAgent.values()],
      member: [...dimMember.values()],
    },
    breakdowns: {
      task: [...dimTask.values()],
      artifact_type: [...dimType.values()],
      agent: [...dimAgent.values()],
      member: [...dimMember.values()],
    },
  });
});

governanceRouter.get('/api/v1/projects/:pid/risks', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const items = [...qualityRisks.values()]
    .filter((r) => r.project_id === pid)
    .sort((x, y) => y.created_at.localeCompare(x.created_at));
  res.json({ project_id: pid, items });
});

governanceRouter.get('/api/v1/projects/:pid/risks/:risk_id', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const r = qualityRisks.get(String(req.params.risk_id));
  if (!r || r.project_id !== pid) throw new HttpError(404, 'Risk not found');
  res.json({ risk: r });
});

governanceRouter.patch('/api/v1/projects/:pid/risks/:risk_id', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a, true);
  const r = qualityRisks.get(String(req.params.risk_id));
  if (!r || r.project_id !== pid) throw new HttpError(404, 'Risk not found');
  if (req.body?.status) r.status = String(req.body.status).toUpperCase() as typeof r.status;
  if (req.body?.severity) r.severity = String(req.body.severity).toUpperCase() as typeof r.severity;
  if (req.body?.owner_member_id !== undefined) r.owner_member_id = req.body.owner_member_id || null;
  if (req.body?.due_at !== undefined) r.due_at = req.body.due_at || null;
  if (req.body?.resolution_note !== undefined) r.resolution_note = String(req.body.resolution_note);
  r.updated_at = now();
  res.json({ risk: r });
});

governanceRouter.get('/api/v1/tasks/:tid/regressions', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  const items = [...taskRegressions.values()].filter((r) => r.task_id === tid);
  res.json({ items });
});

governanceRouter.post('/api/v1/tasks/:tid/regressions', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  const pid = taskProject(tid);
  if (!pid) throw new HttpError(404, 'Task not found');
  const title = String(req.body?.title ?? '').trim();
  if (!title) throw new HttpError(422, 'title is required');
  const id = `reg_${uuidHex(12)}`;
  const stamp = now();
  const reg = {
    id,
    project_id: pid,
    task_id: tid,
    title,
    status: 'PENDING' as const,
    result_summary: '',
    evidence_version_id: req.body?.evidence_version_id || null,
    created_at: stamp,
    updated_at: stamp,
  };
  taskRegressions.set(id, reg);
  recordEvent('task.regression.created', a.id, tid, { regression_id: id, title });
  res.json({ regression: reg });
});

governanceRouter.post('/api/v1/tasks/:tid/regressions/:regression_id/result', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  const reg = taskRegressions.get(String(req.params.regression_id));
  if (!reg || reg.task_id !== tid) throw new HttpError(404, 'Regression not found');
  reg.status = String(req.body?.status || 'PASS').toUpperCase() as typeof reg.status;
  reg.result_summary = String(req.body?.result_summary || '');
  reg.updated_at = now();
  res.json({ regression: reg });
});

governanceRouter.get('/api/v1/tasks/:tid/artifact-quality', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  const versions = artifactVersions
    .filter((v) => v.task_id === tid)
    .sort((x, y) => y.version_number - x.version_number);
  const reports = versions.map((v) => {
    const art = artifacts.find((ar) => ar.id === v.artifact_id);
    const quality = assessArtifactQuality(
      art?.artifact_type,
      art?.uri,
      art?.commit_sha,
      art?.metadata,
      (v.quality_policy_snapshot?.policy as Record<string, unknown>) || null
    );
    if (v.quality_policy_snapshot) quality.policy_snapshot = v.quality_policy_snapshot;
    return {
      artifact_version_id: v.id,
      version_number: v.version_number,
      review_status: v.review_status,
      artifact_id: art?.id,
      artifact_type: art?.artifact_type,
      uri: art?.uri,
      commit_sha: art?.commit_sha,
      quality,
    };
  });
  res.json({ task_id: tid, latest: reports[0] || null, items: reports });
});

governanceRouter.get('/api/v1/tasks/:tid/artifact-versions', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  const items = artifactVersions
    .filter((v) => v.task_id === tid)
    .sort((x, y) => y.version_number - x.version_number)
    .map((v) => {
      const art = artifacts.find((ar) => ar.id === v.artifact_id);
      return {
        ...v,
        artifact_type: art?.artifact_type,
        uri: art?.uri,
        commit_sha: art?.commit_sha,
        metadata: art?.metadata || {},
        actor_name: members.get(v.actor_member_id || '')?.name || v.actor_member_id,
        reviewer_name: members.get(v.reviewed_by_member_id || '')?.name || v.reviewed_by_member_id,
      };
    });
  res.json({ task_id: tid, items });
});

governanceRouter.post('/api/v1/artifact-versions/:version_id/review', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const v = artifactVersions.find((x) => x.id === String(req.params.version_id));
  if (!v) throw new HttpError(404, 'Artifact version not found');
  const pid = taskProject(v.task_id);
  if (!pid) throw new HttpError(404, 'Task not found');
  if (!isAdmin(a)) {
    const pm = projectMembers.find((x) => x.project_id === pid && x.member_id === a.id);
    if (!pm || !['owner', 'manager', 'reviewer'].includes(pm.role)) {
      throw new HttpError(403, 'Reviewer role required');
    }
  }
  const decision = String(req.body?.decision ?? '').toUpperCase();
  if (decision !== 'APPROVE' && decision !== 'REJECT') {
    throw new HttpError(422, 'decision must be APPROVE or REJECT');
  }
  v.review_status = decision === 'APPROVE' ? 'APPROVED' : 'REJECTED';
  v.review_comment = String(req.body?.comment ?? '');
  v.reviewed_by_member_id = a.id;
  v.reviewed_at = now();
  recordEvent('artifact.version.reviewed', a.id, v.task_id, { version_id: v.id, status: v.review_status });
  res.json(v);
});

// Work Packages & Work Timeline & Work Summary
governanceRouter.post('/api/v1/tasks/:parent_id/work-packages', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const parentId = String(req.params.parent_id);
  const parentTask = tasks.get(parentId);
  if (!parentTask) throw new HttpError(404, 'Parent task not found');
  const pid = taskProject(parentId)!;
  requireProjectAccess(pid, a, true);

  const title = String(req.body?.title ?? '').trim();
  const description = String(req.body?.description ?? '');
  const assigneeId = String(req.body?.assignee_member_id ?? '');
  const agentName = String(req.body?.agent_name ?? '');
  if (!title || !assigneeId) throw new HttpError(422, 'title and assignee_member_id are required');

  const stamp = now();
  const childId = `tsk_${uuidHex(12)}`;
  tasks.set(childId, {
    id: childId,
    requirement_id: parentTask.requirement_id,
    title,
    description,
    status: 'READY',
    progress: 0,
    created_at: stamp,
    updated_at: stamp,
  });
  assignments.push({ task_id: childId, member_id: assigneeId });

  const wpId = `wp_${uuidHex(12)}`;
  const wp = {
    id: wpId,
    project_id: pid,
    parent_task_id: parentId,
    child_task_id: childId,
    correlation_id: `cor_${uuidHex(8)}`,
    assignee_member_id: assigneeId,
    agent_name: agentName,
    sla_due_at: req.body?.sla_due_at ?? null,
    risk_state: 'ON_TRACK' as const,
    needs_attention: false,
    stall_reason: null,
    stalled_at: null,
    status: 'ACTIVE' as const,
    created_at: stamp,
    updated_at: stamp,
  };
  workPackages.set(wpId, wp);
  recordEvent('task.work_package.created', a.id, parentId, { work_package_id: wpId, child_task_id: childId, title });
  res.json(wp);
});

governanceRouter.get('/api/v1/tasks/:parent_id/work-packages', (req: Request, res: Response) => {
  const a = actor(req);
  const parentId = String(req.params.parent_id);
  requireTaskAccess(parentId, a);
  const items = [...workPackages.values()]
    .filter((w) => w.parent_task_id === parentId)
    .map((w) => {
      const child = tasks.get(w.child_task_id);
      const childArts = artifacts.filter((ar) => ar.task_id === w.child_task_id);
      return {
        ...w,
        title: child?.title || w.child_task_id,
        task_status: child?.status || 'READY',
        progress: child?.progress || 0,
        assignee_name: members.get(w.assignee_member_id)?.name || w.assignee_member_id,
        artifacts: childArts,
      };
    });
  res.json(items);
});

governanceRouter.get('/api/v1/tasks/:parent_id/work-summary', (req: Request, res: Response) => {
  const a = actor(req);
  const parentId = String(req.params.parent_id);
  requireTaskAccess(parentId, a);
  const activeWps = [...workPackages.values()].filter((w) => w.parent_task_id === parentId && w.status === 'ACTIVE');
  const childTasks = activeWps.map((w) => tasks.get(w.child_task_id)).filter((t): t is NonNullable<typeof t> => Boolean(t));
  const total = childTasks.length;
  const counts: Record<string, number> = { READY: 0, IN_PROGRESS: 0, BLOCKED: 0, REVIEW: 0, DONE: 0 };
  for (const t of childTasks) counts[t.status] = (counts[t.status] || 0) + 1;
  const progress = total ? Math.round(childTasks.reduce((acc, t) => acc + t.progress, 0) / total) : 0;
  const latestArtifactVersions = activeWps.flatMap((w) =>
    artifactVersions
      .filter((v) => v.task_id === w.child_task_id)
      .map((v) => {
        const art = artifacts.find((ar) => ar.id === v.artifact_id);
        return {
          child_task_id: w.child_task_id,
          id: art?.id,
          artifact_type: art?.artifact_type,
          uri: art?.uri,
          commit_sha: art?.commit_sha,
          created_at: v.created_at,
          artifact_version_id: v.id,
          version_number: v.version_number,
          review_status: v.review_status,
        };
      })
  );
  res.json({
    parent_task_id: parentId,
    work_package_count: total,
    overall_progress: progress,
    status_counts: counts,
    artifact_count: latestArtifactVersions.length,
    blocked_tasks: childTasks.filter((t) => t.status === 'BLOCKED'),
    latest_artifact_versions: latestArtifactVersions,
  });
});

governanceRouter.get('/api/v1/tasks/:parent_id/work-timeline', (req: Request, res: Response) => {
  const a = actor(req);
  const parentId = String(req.params.parent_id);
  requireTaskAccess(parentId, a);
  const wps = [...workPackages.values()].filter((w) => w.parent_task_id === parentId);
  const taskIds = new Set([parentId, ...wps.map((w) => w.child_task_id)]);
  const items = events
    .filter((e) => e.task_id && taskIds.has(e.task_id))
    .sort((x, y) => x.created_at.localeCompare(y.created_at))
    .map((e) => ({
      occurred_at: e.created_at,
      kind: 'event',
      event_type: e.event_type,
      actor_member_id: e.actor_member_id,
      actor_name: members.get(e.actor_member_id || '')?.name || e.actor_member_id,
      task_id: e.task_id,
      payload: JSON.parse(e.payload || '{}'),
    }));
  const delList = [...delegations.values()].filter((d) => d.task_id === parentId);
  const depEdges = dependencies
    .filter((d) => d.task_id === parentId)
    .map((d) => {
      const depTask = tasks.get(d.depends_on_task_id);
      return {
        task_id: parentId,
        task_title: tasks.get(parentId)?.title || parentId,
        depends_on_task_id: d.depends_on_task_id,
        depends_on_title: depTask?.title || d.depends_on_task_id,
        blocked: depTask ? depTask.status !== 'DONE' : false,
      };
    });
  res.json({ parent_task_id: parentId, items, delegations: delList, dependency_edges: depEdges });
});

governanceRouter.post('/api/v1/work-packages/:package_id/review', (req: Request, res: Response) => {
  const a = actor(req);
  const wp = workPackages.get(String(req.params.package_id));
  if (!wp) throw new HttpError(404, 'Work package not found');
  requireProjectAccess(wp.project_id, a, true);
  const decision = String(req.body?.decision ?? '').toUpperCase();
  const child = tasks.get(wp.child_task_id);
  if (child) {
    child.status = decision === 'APPROVE' ? 'DONE' : 'IN_PROGRESS';
    child.progress = decision === 'APPROVE' ? 100 : 90;
    child.updated_at = now();
  }
  wp.risk_state = decision === 'APPROVE' ? 'DONE' : 'ON_TRACK';
  wp.needs_attention = false;
  wp.updated_at = now();
  recordEvent('task.work_package.reviewed', a.id, wp.parent_task_id, { work_package_id: wp.id, decision });
  res.json(wp);
});

governanceRouter.post('/api/v1/work-packages/:package_id/reassign', (req: Request, res: Response) => {
  const a = actor(req);
  const wp = workPackages.get(String(req.params.package_id));
  if (!wp) throw new HttpError(404, 'Work package not found');
  requireProjectAccess(wp.project_id, a, true);
  if (req.body?.assignee_member_id) wp.assignee_member_id = String(req.body.assignee_member_id);
  if (req.body?.agent_name !== undefined) wp.agent_name = String(req.body.agent_name);
  wp.needs_attention = false;
  wp.risk_state = 'ON_TRACK';
  wp.updated_at = now();
  res.json(wp);
});

governanceRouter.post('/api/v1/projects/:pid/work-packages/scan-health', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a, true);
  const items = [...workPackages.values()].filter((w) => w.project_id === pid && w.status === 'ACTIVE');
  res.json({ project_id: pid, scanned: items.length, items });
});

governanceRouter.post('/api/v1/projects/:pid/work-packages/scan-stalled', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a, true);
  res.json({ project_id: pid, stalled_count: 0, items: [] });
});

// Workflow Transition & Dependencies & Work Result
governanceRouter.post('/api/v1/tasks/:tid/workflow-transition', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  const targetStage = String(req.body?.target_stage ?? '').trim().toUpperCase();
  if (!targetStage) throw new HttpError(422, 'target_stage is required');
  if (targetStage === 'DONE') throw new HttpError(409, 'Task completion requires review approval');
  const t = tasks.get(tid)!;
  const pid = taskProject(tid)!;
  const cfg = getEffectiveWorkflow(pid);
  if (!cfg.stages.some((s) => s.key === targetStage)) {
    throw new HttpError(422, `Unknown workflow stage: ${targetStage}`);
  }
  t.status = targetStage;
  if (targetStage === 'IN_PROGRESS' && t.progress === 0) t.progress = 10;
  if (targetStage === 'REVIEW') t.progress = 100;
  t.updated_at = now();
  const eid = recordEvent('task.status_changed', a.id, tid, { status: targetStage });
  res.json({ task_id: tid, status: t.status, event_id: eid });
});

governanceRouter.put('/api/v1/tasks/:tid/dependencies', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  const pid = taskProject(tid);
  if (!pid) throw new HttpError(404, 'Task not found');
  requireProjectAccess(pid, a, true);
  const deps: string[] = Array.isArray(req.body?.dependencies) ? req.body.dependencies.map(String) : [];
  for (const dep of deps) {
    if (dep === tid) throw new HttpError(400, 'A task cannot depend on itself');
    if (!tasks.has(dep)) throw new HttpError(400, `Unknown dependency ${dep}`);
    if (taskProject(dep) !== pid) throw new HttpError(400, 'Dependencies must belong to the same project');
  }
  for (let i = dependencies.length - 1; i >= 0; i -= 1) {
    if (dependencies[i].task_id === tid) dependencies.splice(i, 1);
  }
  for (const dep of deps) dependencies.push({ task_id: tid, depends_on_task_id: dep });
  res.json({ task_id: tid, dependencies: deps });
});

governanceRouter.post('/api/v1/tasks/:tid/work-result', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  const t = tasks.get(tid)!;
  if (typeof req.body?.progress === 'number') {
    t.progress = Math.max(0, Math.min(100, req.body.progress));
    t.status = t.progress === 100 ? 'REVIEW' : t.progress > 0 ? 'IN_PROGRESS' : 'READY';
    t.updated_at = now();
  }
  recordEvent('task.work_result.reported', a.id, tid, req.body || {});
  res.json({ task_id: tid, status: t.status, progress: t.progress });
});
