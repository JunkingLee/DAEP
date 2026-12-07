import { Router, type Request, type Response } from 'express';
import {
  actor,
  agentProjectBindings,
  agents,
  agentTaskAssignments,
  agentTaskGrants,
  agentTokens,
  assignments,
  collaborationGrants,
  HttpError,
  isAdmin,
  members,
  now,
  projectMembers,
  projects,
  recordEvent,
  requireMemberActor,
  requireProjectAccess,
  sha256,
  taskProject,
  tasks,
  uuidHex,
  type ActorContext,
  type AgentRecord,
} from '../store.js';

export const agentsRouter = Router();

function getOwnedAgent(agentId: string, a: ActorContext): AgentRecord {
  const ag = agents.get(agentId);
  if (!ag) throw new HttpError(404, 'Agent not found');
  if (ag.tenant_id !== a.tenant_id) throw new HttpError(403, 'Tenant isolation violation');
  if (!isAdmin(a) && ag.owner_member_id !== a.id) {
    throw new HttpError(403, 'Agent owner access required');
  }
  return ag;
}

function issueAgentToken(agentId: string, tenantId: string): { token: string; token_id: string } {
  const stamp = now();
  for (const t of agentTokens) {
    if (t.agent_id === agentId && t.status === 'ACTIVE') {
      t.status = 'REVOKED';
      t.revoked_at = stamp;
    }
  }
  const raw = `daep_ag_${uuidHex(48)}`;
  const tid = `agtok_${uuidHex(12)}`;
  agentTokens.push({
    id: tid,
    agent_id: agentId,
    tenant_id: tenantId,
    token_hash: sha256(raw),
    status: 'ACTIVE',
    created_at: stamp,
    revoked_at: null,
  });
  return { token: raw, token_id: tid };
}

function agentProjectsSummary(agentId: string) {
  return agentProjectBindings
    .filter((b) => b.agent_id === agentId && b.status === 'ACTIVE')
    .map((b) => {
      const p = projects.get(b.project_id);
      return {
        project_id: b.project_id,
        project_name: p?.name || b.project_id,
        role: b.role,
        work_function: b.work_function,
        status: b.status,
      };
    });
}

agentsRouter.get('/api/v1/agents', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const rows = [...agents.values()]
    .filter((ag) => ag.tenant_id === a.tenant_id && (isAdmin(a) || ag.owner_member_id === a.id))
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .map((ag) => ({
      ...ag,
      projects: agentProjectsSummary(ag.id),
    }));
  res.json(rows);
});

agentsRouter.post('/api/v1/agents', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const name = String(req.body?.name ?? '').trim();
  const description = String(req.body?.description ?? '').trim().slice(0, 2000);
  if (!name || name.length > 120) throw new HttpError(422, 'Agent name is required (1-120 chars)');
  const stamp = now();
  const id = `ag_${uuidHex(12)}`;
  const ag: AgentRecord = {
    id,
    name,
    description,
    status: 'ACTIVE',
    owner_member_id: a.id,
    tenant_id: a.tenant_id,
    created_at: stamp,
    updated_at: stamp,
    last_seen_at: null,
  };
  agents.set(id, ag);
  const { token, token_id } = issueAgentToken(id, a.tenant_id);
  recordEvent('agent.created', a.id, null, { agent_id: id, name });
  res.json({ ...ag, token, token_id, token_once: true, projects: [] });
});

agentsRouter.get('/api/v1/agents/:agent_id', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const ag = getOwnedAgent(String(req.params.agent_id), a);
  const tokens = agentTokens
    .filter((t) => t.agent_id === ag.id)
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .map(({ token_hash: _h, ...rest }) => rest);
  const taskGrantsList = [...agentTaskGrants.values()]
    .filter((g) => g.agent_id === ag.id)
    .sort((x, y) => y.created_at.localeCompare(x.created_at));
  const collabGrantsList = [...collaborationGrants.values()]
    .filter((g) => g.agent_id === ag.id)
    .sort((x, y) => y.created_at.localeCompare(x.created_at));
  res.json({
    ...ag,
    projects: agentProjectsSummary(ag.id),
    tokens,
    task_grants: taskGrantsList,
    collaboration_grants: collabGrantsList,
  });
});

agentsRouter.patch('/api/v1/agents/:agent_id', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const ag = getOwnedAgent(String(req.params.agent_id), a);
  const name = String(req.body?.name ?? ag.name).trim();
  const description = String(req.body?.description ?? ag.description).trim().slice(0, 2000);
  const status = String(req.body?.status ?? ag.status).toUpperCase();
  if (!name || name.length > 120) throw new HttpError(422, 'Invalid agent name');
  if (status !== 'ACTIVE' && status !== 'DISABLED') throw new HttpError(422, 'Invalid agent status');
  const stamp = now();
  ag.name = name;
  ag.description = description;
  ag.status = status as 'ACTIVE' | 'DISABLED';
  ag.updated_at = stamp;

  if (status === 'DISABLED') {
    for (const t of agentTokens) {
      if (t.agent_id === ag.id && t.status === 'ACTIVE') {
        t.status = 'REVOKED';
        t.revoked_at = stamp;
      }
    }
    for (const asgn of agentTaskAssignments.values()) {
      if (asgn.agent_id === ag.id && (asgn.status === 'ASSIGNED' || asgn.status === 'ACCEPTED')) {
        asgn.status = 'REVOKED';
        asgn.revoked_at = stamp;
        asgn.updated_at = stamp;
      }
    }
    for (const g of agentTaskGrants.values()) {
      if (g.agent_id === ag.id && (g.status === 'AUTHORIZED' || g.status === 'ACCEPTED')) {
        g.status = 'REVOKED';
        g.revoked_at = stamp;
        g.updated_at = stamp;
        g.revoked_by_member_id = a.id;
        g.revoke_reason = 'Agent identity disabled';
      }
    }
    for (const cg of collaborationGrants.values()) {
      if (cg.agent_id === ag.id && (cg.status === 'AUTHORIZED' || cg.status === 'ACCEPTED')) {
        cg.status = 'REVOKED';
        cg.revoked_at = stamp;
        cg.updated_at = stamp;
        cg.revoked_by_member_id = a.id;
        cg.revoke_reason = 'Agent identity disabled';
      }
    }
  }
  recordEvent('agent.updated', a.id, null, { agent_id: ag.id, status });
  res.json(ag);
});

agentsRouter.post('/api/v1/agents/:agent_id/tokens/rotate', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const ag = getOwnedAgent(String(req.params.agent_id), a);
  const { token, token_id } = issueAgentToken(ag.id, ag.tenant_id);
  recordEvent('agent.token.rotated', a.id, null, { agent_id: ag.id, token_id });
  res.json({ agent_id: ag.id, token, token_id, token_once: true });
});

agentsRouter.post('/api/v1/agents/:agent_id/tokens/revoke', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const ag = getOwnedAgent(String(req.params.agent_id), a);
  const stamp = now();
  for (const t of agentTokens) {
    if (t.agent_id === ag.id && t.status === 'ACTIVE') {
      t.status = 'REVOKED';
      t.revoked_at = stamp;
    }
  }
  let revokedGrants = 0;
  for (const g of agentTaskGrants.values()) {
    if (g.agent_id === ag.id && (g.status === 'AUTHORIZED' || g.status === 'ACCEPTED')) {
      g.status = 'REVOKED';
      g.revoked_at = stamp;
      g.updated_at = stamp;
      g.revoked_by_member_id = a.id;
      g.revoke_reason = 'Agent token revoked';
      revokedGrants += 1;
    }
  }
  let revokedAssignments = 0;
  for (const asgn of agentTaskAssignments.values()) {
    if (asgn.agent_id === ag.id && (asgn.status === 'ASSIGNED' || asgn.status === 'ACCEPTED')) {
      asgn.status = 'REVOKED';
      asgn.revoked_at = stamp;
      asgn.updated_at = stamp;
      revokedAssignments += 1;
    }
  }
  recordEvent('agent.token.revoked', a.id, null, { agent_id: ag.id });
  res.json({
    agent_id: ag.id,
    status: 'REVOKED',
    revoked_assignment_count: revokedAssignments,
    revoked_grant_count: revokedGrants,
  });
});

agentsRouter.post('/api/v1/agents/:agent_id/projects', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const role = String(req.body?.role ?? 'member');
  if (role !== 'member') {
    throw new HttpError(422, 'Agent project role must be member; governance roles are reserved for human users');
  }
  const workFunction = String(req.body?.work_function ?? 'developer');
  const projectId = String(req.body?.project_id ?? '');
  const ag = getOwnedAgent(String(req.params.agent_id), a);
  const project = requireProjectAccess(projectId, a);
  if (project.status === 'CLOSED') throw new HttpError(409, 'Project is closed');
  const stamp = now();
  const existing = agentProjectBindings.find((b) => b.project_id === projectId && b.agent_id === ag.id);
  if (existing) {
    existing.role = role;
    existing.work_function = workFunction;
    existing.status = 'ACTIVE';
    existing.updated_at = stamp;
  } else {
    agentProjectBindings.push({
      project_id: projectId,
      agent_id: ag.id,
      tenant_id: project.tenant_id,
      role,
      work_function: workFunction,
      status: 'ACTIVE',
      created_at: stamp,
      updated_at: stamp,
    });
  }
  recordEvent('agent.project.bound', a.id, null, { agent_id: ag.id, project_id: projectId, role, work_function: workFunction });
  res.json({ project_id: projectId, agent_id: ag.id, role, work_function: workFunction, status: 'ACTIVE' });
});

agentsRouter.delete('/api/v1/agents/:agent_id/projects/:project_id', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const agentId = String(req.params.agent_id);
  const projectId = String(req.params.project_id);
  const project = requireProjectAccess(projectId, a, true);
  const ag = agents.get(agentId);
  if (!ag || ag.tenant_id !== project.tenant_id) throw new HttpError(404, 'Agent not found');
  const idx = agentProjectBindings.findIndex((b) => b.agent_id === agentId && b.project_id === projectId);
  if (idx >= 0) agentProjectBindings.splice(idx, 1);
  recordEvent('agent.project.unbound', a.id, null, { agent_id: agentId, project_id: projectId });
  res.json({ status: 'UNBOUND', revoked_assignment_count: 0, revoked_execution_grant_count: 0, revoked_collaboration_grant_count: 0 });
});

agentsRouter.get('/api/v1/mcp/context', (req: Request, res: Response) => {
  const a = actor(req);
  if (a.actor_type !== 'AGENT' || !a.agent_id) throw new HttpError(401, 'Agent token required');
  const bound = agentProjectBindings
    .filter((b) => b.agent_id === a.agent_id && b.status === 'ACTIVE')
    .map((b) => {
      const p = projects.get(b.project_id);
      return {
        project_id: b.project_id,
        name: p?.name || b.project_id,
        role: b.role,
        work_function: b.work_function,
        status: p?.status || 'ACTIVE',
      };
    });
  res.json({
    actor_type: 'AGENT',
    agent_id: a.agent_id,
    owner_member_id: a.id,
    tenant_id: a.tenant_id,
    projects: bound,
  });
});

// Agent task grants & task assignments
agentsRouter.get('/api/v1/agent-grants/me', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const rows = [...agentTaskGrants.values()]
    .filter((g) => g.owner_member_id === a.id && g.tenant_id === a.tenant_id)
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .map((g) => ({
      ...g,
      agent_name: agents.get(g.agent_id)?.name || g.agent_id,
      task_title: tasks.get(g.task_id)?.title || g.task_id,
    }));
  res.json({ items: rows });
});

agentsRouter.get('/api/v1/tasks/:task_id/agent-grants', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const taskId = String(req.params.task_id);
  const pid = taskProject(taskId);
  if (!pid) throw new HttpError(404, 'Task not found');
  requireProjectAccess(pid, a);
  const items = [...agentTaskGrants.values()]
    .filter((g) => g.task_id === taskId)
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .map((g) => ({
      ...g,
      agent_name: agents.get(g.agent_id)?.name || g.agent_id,
      owner_name: members.get(g.owner_member_id)?.name || g.owner_member_id,
    }));
  res.json({ items });
});

agentsRouter.post('/api/v1/tasks/:task_id/agent-grants', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const taskId = String(req.params.task_id);
  const pid = taskProject(taskId);
  if (!pid) throw new HttpError(404, 'Task not found');
  const project = requireProjectAccess(pid, a);
  const agentId = String(req.body?.agent_id ?? '').trim();
  const ag = getOwnedAgent(agentId, a);
  const allowedActions = Array.isArray(req.body?.allowed_actions)
    ? req.body.allowed_actions.map(String)
    : Array.isArray(req.body?.requested_scope)
      ? req.body.requested_scope.map(String)
      : ['task.read', 'task.progress.report', 'task.blocked.report', 'task.artifact.submit'];
  let expiresAt: string | null = req.body?.expires_at ?? null;
  if (!expiresAt && !req.body?.permanent && req.body?.expires_in_days) {
    const days = Math.max(1, Math.min(Number(req.body.expires_in_days), 90));
    expiresAt = new Date(Date.now() + days * 86400 * 1000).toISOString();
  }
  const stamp = now();
  const id = `atg_${uuidHex(12)}`;
  const grant = {
    id,
    tenant_id: project.tenant_id,
    project_id: pid,
    task_id: taskId,
    agent_id: ag.id,
    owner_member_id: ag.owner_member_id,
    status: 'AUTHORIZED' as const,
    allowed_actions: allowedActions,
    expires_at: expiresAt,
    accepted_at: null,
    revoked_at: null,
    revoked_by_member_id: null,
    revoke_reason: null,
    created_at: stamp,
    updated_at: stamp,
  };
  agentTaskGrants.set(id, grant);
  recordEvent('agent.task_grant.created', a.id, taskId, { grant_id: id, agent_id: ag.id });
  res.json(grant);
});

agentsRouter.delete('/api/v1/agent-grants/:grant_id', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const g = agentTaskGrants.get(String(req.params.grant_id));
  if (!g) throw new HttpError(404, 'Grant not found');
  if (g.tenant_id !== a.tenant_id) throw new HttpError(403, 'Tenant isolation violation');
  if (!isAdmin(a) && g.owner_member_id !== a.id) throw new HttpError(403, 'Grant owner required');
  g.status = 'REVOKED';
  g.revoked_at = now();
  g.updated_at = now();
  g.revoked_by_member_id = a.id;
  g.revoke_reason = String(req.body?.reason ?? 'Revoked by owner');
  recordEvent('agent.task_grant.revoked', a.id, g.task_id, { grant_id: g.id, agent_id: g.agent_id });
  res.json(g);
});

agentsRouter.get('/api/v1/agents/me/grants', (req: Request, res: Response) => {
  const a = actor(req);
  if (a.actor_type !== 'AGENT' || !a.agent_id) throw new HttpError(403, 'Agent Token required');
  const items = [...agentTaskGrants.values()].filter((g) => g.agent_id === a.agent_id);
  res.json({ items });
});

agentsRouter.post('/api/v1/agent-grants/:grant_id/accept', (req: Request, res: Response) => {
  const a = actor(req);
  if (a.actor_type !== 'AGENT' || !a.agent_id) throw new HttpError(403, 'Agent Token required');
  const g = agentTaskGrants.get(String(req.params.grant_id));
  if (!g || g.agent_id !== a.agent_id) throw new HttpError(404, 'Grant not found');
  if (g.status !== 'AUTHORIZED') throw new HttpError(409, 'Grant is not awaiting acceptance');
  g.status = 'ACCEPTED';
  g.accepted_at = now();
  g.updated_at = now();
  res.json(g);
});

agentsRouter.get('/api/v1/tasks/:task_id/agent-assignments', (req: Request, res: Response) => {
  const a = actor(req);
  const taskId = String(req.params.task_id);
  const pid = taskProject(taskId);
  if (!pid) throw new HttpError(404, 'Task not found');
  requireProjectAccess(pid, a);
  const items = [...agentTaskAssignments.values()]
    .filter((x) => x.task_id === taskId)
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .map((x) => ({
      ...x,
      agent_name: agents.get(x.agent_id)?.name || x.agent_id,
      owner_name: members.get(x.owner_member_id)?.name || x.owner_member_id,
      stale: false,
    }));
  res.json({ items });
});

agentsRouter.post('/api/v1/tasks/:task_id/agent-assignments', (req: Request, res: Response) => {
  const a = actor(req);
  if (a.actor_type === 'AGENT') throw new HttpError(403, 'Only a project manager can assign an Agent');
  const taskId = String(req.params.task_id);
  const pid = taskProject(taskId);
  if (!pid) throw new HttpError(404, 'Task not found');
  const project = requireProjectAccess(pid, a, true);
  const agentId = String(req.body?.agent_id ?? '').trim();
  const ag = agents.get(agentId);
  if (!ag || ag.tenant_id !== project.tenant_id || ag.status !== 'ACTIVE') {
    throw new HttpError(404, 'Active Agent not found in tenant');
  }
  const bound = agentProjectBindings.some(
    (b) => b.agent_id === agentId && b.project_id === pid && b.status === 'ACTIVE'
  );
  if (!bound) throw new HttpError(400, 'Agent is not bound to this project');
  const stamp = now();
  for (const prev of agentTaskAssignments.values()) {
    if (prev.task_id === taskId && (prev.status === 'ASSIGNED' || prev.status === 'ACCEPTED')) {
      prev.status = 'REVOKED';
      prev.revoked_at = stamp;
      prev.updated_at = stamp;
    }
  }
  const id = `ata_${uuidHex(12)}`;
  const item = {
    id,
    tenant_id: project.tenant_id,
    project_id: pid,
    task_id: taskId,
    agent_id: agentId,
    owner_member_id: ag.owner_member_id,
    assigned_by_member_id: a.id,
    status: 'ASSIGNED' as const,
    heartbeat_at: null,
    accepted_at: null,
    revoked_at: null,
    created_at: stamp,
    updated_at: stamp,
  };
  agentTaskAssignments.set(id, item);
  if (!assignments.some((x) => x.task_id === taskId && x.member_id === ag.owner_member_id)) {
    assignments.push({ task_id: taskId, member_id: ag.owner_member_id });
  }
  if (!projectMembers.some((x) => x.project_id === pid && x.member_id === ag.owner_member_id)) {
    projectMembers.push({
      project_id: pid,
      member_id: ag.owner_member_id,
      role: 'member',
      work_function: 'developer',
      joined_at: stamp,
    });
  }
  recordEvent('task.agent_assigned', a.id, taskId, { assignment_id: id, agent_id: agentId });
  res.json(item);
});

agentsRouter.post('/api/v1/agent-assignments/:assignment_id/revoke', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const item = agentTaskAssignments.get(String(req.params.assignment_id));
  if (!item) throw new HttpError(404, 'Assignment not found');
  requireProjectAccess(item.project_id, a, true);
  item.status = 'REVOKED';
  item.revoked_at = now();
  item.updated_at = now();
  res.json(item);
});

agentsRouter.post('/api/v1/agent-assignments/:assignment_id/recover', (req: Request, res: Response) => {
  const a = actor(req);
  if (a.actor_type === 'AGENT') throw new HttpError(403, 'Only a project manager can recover an Agent assignment');
  const item = agentTaskAssignments.get(String(req.params.assignment_id));
  if (!item) throw new HttpError(404, 'Assignment not found');
  requireProjectAccess(item.project_id, a, true);
  item.status = 'REVOKED';
  item.revoked_at = now();
  item.updated_at = now();
  recordEvent('task.agent_assignment_recovered', a.id, item.task_id, {
    assignment_id: item.id,
    reason: String(req.body?.reason ?? ''),
  });
  res.json(item);
});

agentsRouter.get('/api/v1/agents/me/tasks', (req: Request, res: Response) => {
  const a = actor(req);
  if (a.actor_type !== 'AGENT' || !a.agent_id) throw new HttpError(403, 'Agent Token required');
  const items = [...agentTaskAssignments.values()]
    .filter((x) => x.agent_id === a.agent_id && (x.status === 'ASSIGNED' || x.status === 'ACCEPTED'))
    .map((x) => ({ ...x, task: tasks.get(x.task_id) }));
  res.json({ items });
});

agentsRouter.post('/api/v1/agent-assignments/:assignment_id/accept', (req: Request, res: Response) => {
  const a = actor(req);
  if (a.actor_type !== 'AGENT' || !a.agent_id) throw new HttpError(403, 'Agent Token required');
  const item = agentTaskAssignments.get(String(req.params.assignment_id));
  if (!item || item.agent_id !== a.agent_id) throw new HttpError(404, 'Assignment not found');
  item.status = 'ACCEPTED';
  item.accepted_at = now();
  item.heartbeat_at = now();
  item.updated_at = now();
  res.json(item);
});

agentsRouter.post('/api/v1/agent-assignments/:assignment_id/heartbeat', (req: Request, res: Response) => {
  const a = actor(req);
  if (a.actor_type !== 'AGENT' || !a.agent_id) throw new HttpError(403, 'Agent Token required');
  const item = agentTaskAssignments.get(String(req.params.assignment_id));
  if (!item || item.agent_id !== a.agent_id) throw new HttpError(404, 'Assignment not found');
  item.heartbeat_at = now();
  item.updated_at = now();
  res.json(item);
});
