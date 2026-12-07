import { Router, type Request, type Response } from 'express';
import {
  actor,
  agentProjectBindings,
  agents,
  assignments,
  collaborationGrants,
  collaborationMessages,
  collaborationProposals,
  collaborationSessions,
  delegations,
  HttpError,
  isAdmin,
  members,
  now,
  projectAgents,
  projectMembers,
  recordEvent,
  requireMemberActor,
  requireProjectAccess,
  requireTaskAccess,
  taskProject,
  tasks,
  uuidHex,
  type ActorContext,
  type CollaborationSession,
} from '../store.js';

export const collaborationRouter = Router();

function ensureSession(taskId: string, a: ActorContext): CollaborationSession {
  const pid = taskProject(taskId);
  if (!pid) throw new HttpError(404, 'Task not found');
  const project = requireProjectAccess(pid, a);
  let session = [...collaborationSessions.values()].find((s) => s.task_id === taskId);
  if (!session) {
    const firstAssignee = assignments.find((x) => x.task_id === taskId)?.member_id;
    const stamp = now();
    session = {
      id: `cs_${uuidHex(12)}`,
      task_id: taskId,
      project_id: pid,
      tenant_id: project.tenant_id,
      responsible_member_id: firstAssignee || project.created_by || a.id,
      status: 'OPEN',
      created_at: stamp,
      updated_at: stamp,
    };
    collaborationSessions.set(session.id, session);
  }
  return session;
}

collaborationRouter.get('/api/v1/tasks/:task_id/collaboration-session', (req: Request, res: Response) => {
  const a = actor(req);
  const taskId = String(req.params.task_id);
  const session = ensureSession(taskId, a);
  res.json(session);
});

collaborationRouter.patch('/api/v1/tasks/:task_id/collaboration-session', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const session = ensureSession(String(req.params.task_id), a);
  if (!isAdmin(a) && session.responsible_member_id !== a.id) {
    throw new HttpError(403, 'Only task responsible member can update collaboration session');
  }
  const status = String(req.body?.status ?? '').toUpperCase();
  if (!['OPEN', 'PAUSED', 'CLOSED'].includes(status)) {
    throw new HttpError(422, 'Invalid session status');
  }
  session.status = status as 'OPEN' | 'PAUSED' | 'CLOSED';
  session.updated_at = now();
  res.json(session);
});

collaborationRouter.get('/api/v1/tasks/:task_id/collaboration-grants', (req: Request, res: Response) => {
  const a = actor(req);
  const taskId = String(req.params.task_id);
  const pid = taskProject(taskId);
  if (!pid) throw new HttpError(404, 'Task not found');
  requireProjectAccess(pid, a);
  const items = [...collaborationGrants.values()]
    .filter((g) => g.task_id === taskId)
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .map((g) => ({
      ...g,
      effective_status: g.expires_at && g.expires_at <= now() && g.status !== 'REVOKED' ? 'EXPIRED' : g.status,
      agent_name: agents.get(g.agent_id)?.name || g.agent_id,
      owner_name: members.get(g.owner_member_id)?.name || g.owner_member_id,
    }));
  res.json({ items });
});

collaborationRouter.post('/api/v1/tasks/:task_id/collaboration-grants', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const taskId = String(req.params.task_id);
  const session = ensureSession(taskId, a);
  const agentId = String(req.body?.agent_id ?? '').trim();
  const ag = agents.get(agentId);
  if (!ag || ag.tenant_id !== session.tenant_id) throw new HttpError(404, 'Agent not found');
  if (!isAdmin(a) && ag.owner_member_id !== a.id) {
    throw new HttpError(403, 'Only the Agent owner can grant collaboration access');
  }
  const scopes = Array.isArray(req.body?.scopes)
    ? req.body.scopes.map(String)
    : ['session.read', 'session.message.send', 'session.proposal.create'];
  const stamp = now();
  const id = `cg_${uuidHex(12)}`;
  const grant = {
    id,
    session_id: session.id,
    task_id: taskId,
    project_id: session.project_id,
    tenant_id: session.tenant_id,
    agent_id: ag.id,
    owner_member_id: ag.owner_member_id,
    granted_by_member_id: a.id,
    status: 'AUTHORIZED' as const,
    scopes,
    resource_scope: {
      resource_ids: Array.isArray(req.body?.resource_ids) ? req.body.resource_ids.map(String) : [taskId],
    },
    expires_at: req.body?.expires_at ?? null,
    accepted_at: null,
    revoked_at: null,
    revoked_by_member_id: null,
    revoke_reason: null,
    created_at: stamp,
    updated_at: stamp,
  };
  collaborationGrants.set(id, grant);
  recordEvent('agent.collaboration_grant.created', a.id, taskId, { grant_id: id, agent_id: ag.id });
  res.json(grant);
});

collaborationRouter.delete('/api/v1/collaboration-grants/:grant_id', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const g = collaborationGrants.get(String(req.params.grant_id));
  if (!g) throw new HttpError(404, 'Collaboration grant not found');
  if (g.tenant_id !== a.tenant_id) throw new HttpError(403, 'Tenant isolation violation');
  if (!isAdmin(a) && g.owner_member_id !== a.id) {
    throw new HttpError(403, 'Grant owner required');
  }
  g.status = 'REVOKED';
  g.revoked_at = now();
  g.updated_at = now();
  g.revoked_by_member_id = a.id;
  g.revoke_reason = String(req.body?.reason ?? 'Revoked by owner');
  recordEvent('agent.collaboration_grant.revoked', a.id, g.task_id, { grant_id: g.id, agent_id: g.agent_id });
  res.json(g);
});

collaborationRouter.post('/api/v1/collaboration-grants/:grant_id/renew', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const g = collaborationGrants.get(String(req.params.grant_id));
  if (!g) throw new HttpError(404, 'Collaboration grant not found');
  if (!isAdmin(a) && g.owner_member_id !== a.id) throw new HttpError(403, 'Grant owner required');
  const days = Math.max(1, Math.min(Number(req.body?.extend_days || req.body?.expires_in_days || 7), 90));
  g.expires_at = new Date(Date.now() + days * 86400 * 1000).toISOString();
  g.updated_at = now();
  res.json(g);
});

collaborationRouter.get('/api/v1/members/me/collaboration-grants', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const items = [...collaborationGrants.values()]
    .filter((g) => g.owner_member_id === a.id && g.tenant_id === a.tenant_id)
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .map((g) => ({
      ...g,
      effective_status: g.expires_at && g.expires_at <= now() && g.status !== 'REVOKED' ? 'EXPIRED' : g.status,
      agent_name: agents.get(g.agent_id)?.name || g.agent_id,
      task_title: tasks.get(g.task_id)?.title || g.task_id,
    }));
  res.json({ items });
});

collaborationRouter.get('/api/v1/members/me/collaboration-grant-audit', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const items = [...collaborationGrants.values()]
    .filter((g) => g.owner_member_id === a.id && g.tenant_id === a.tenant_id)
    .map((g) => ({
      id: g.id,
      event_type: `grant.${g.status.toLowerCase()}`,
      task_id: g.task_id,
      agent_id: g.agent_id,
      agent_name: agents.get(g.agent_id)?.name || g.agent_id,
      status: g.status,
      created_at: g.updated_at,
    }));
  res.json({ items });
});

collaborationRouter.get('/api/v1/agents/me/collaboration-grants', (req: Request, res: Response) => {
  const a = actor(req);
  if (a.actor_type !== 'AGENT' || !a.agent_id) throw new HttpError(403, 'Agent Token required');
  const items = [...collaborationGrants.values()].filter((g) => g.agent_id === a.agent_id);
  res.json({ items });
});

collaborationRouter.post('/api/v1/collaboration-grants/:grant_id/accept', (req: Request, res: Response) => {
  const a = actor(req);
  if (a.actor_type !== 'AGENT' || !a.agent_id) throw new HttpError(403, 'Agent Token required');
  const g = collaborationGrants.get(String(req.params.grant_id));
  if (!g || g.agent_id !== a.agent_id) throw new HttpError(404, 'Collaboration grant not found');
  if (g.status !== 'AUTHORIZED') throw new HttpError(409, 'Grant is not awaiting acceptance');
  g.status = 'ACCEPTED';
  g.accepted_at = now();
  g.updated_at = now();
  res.json(g);
});

collaborationRouter.get('/api/v1/tasks/:task_id/collaboration-proposals', (req: Request, res: Response) => {
  const a = actor(req);
  const taskId = String(req.params.task_id);
  requireTaskAccess(taskId, a);
  const items = [...collaborationProposals.values()]
    .filter((p) => p.task_id === taskId)
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .map((p) => ({
      ...p,
      author_name:
        p.author_type === 'AGENT'
          ? agents.get(p.author_agent_id || '')?.name || p.author_agent_id
          : members.get(p.author_member_id)?.name || p.author_member_id,
    }));
  res.json({ items });
});

collaborationRouter.post('/api/v1/tasks/:task_id/collaboration-proposals', (req: Request, res: Response) => {
  const a = actor(req);
  const taskId = String(req.params.task_id);
  const session = ensureSession(taskId, a);
  const proposalType = String(req.body?.proposal_type ?? 'HELP_REQUEST');
  const title = String(req.body?.title ?? '').trim() || proposalType;
  const summary = String(req.body?.summary ?? '').trim();
  const stamp = now();
  const id = `cp_${uuidHex(12)}`;
  const item = {
    id,
    session_id: session.id,
    task_id: taskId,
    project_id: session.project_id,
    tenant_id: session.tenant_id,
    proposal_type: proposalType,
    title,
    summary,
    payload: req.body?.payload || {},
    author_type: a.actor_type,
    author_member_id: a.id,
    author_agent_id: a.agent_id || null,
    owner_member_id: session.responsible_member_id,
    status: 'PENDING' as const,
    decision_comment: null,
    decided_by_member_id: null,
    decided_at: null,
    created_at: stamp,
    updated_at: stamp,
  };
  collaborationProposals.set(id, item);
  res.json(item);
});

collaborationRouter.post('/api/v1/collaboration-proposals/:proposal_id/decision', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const p = collaborationProposals.get(String(req.params.proposal_id));
  if (!p) throw new HttpError(404, 'Proposal not found');
  if (!isAdmin(a) && p.owner_member_id !== a.id) throw new HttpError(403, 'Task owner required');
  const decision = String(req.body?.decision ?? '').toUpperCase();
  if (decision !== 'ACCEPTED' && decision !== 'REJECTED') {
    throw new HttpError(422, 'decision must be ACCEPTED or REJECTED');
  }
  p.status = decision as 'ACCEPTED' | 'REJECTED';
  p.decision_comment = String(req.body?.comment ?? '');
  p.decided_by_member_id = a.id;
  p.decided_at = now();
  p.updated_at = now();
  res.json(p);
});

collaborationRouter.post('/api/v1/collaboration-proposals/:proposal_id/withdraw', (req: Request, res: Response) => {
  const a = actor(req);
  const p = collaborationProposals.get(String(req.params.proposal_id));
  if (!p) throw new HttpError(404, 'Proposal not found');
  p.status = 'WITHDRAWN';
  p.updated_at = now();
  res.json(p);
});

collaborationRouter.get('/api/v1/tasks/:task_id/collaboration-messages', (req: Request, res: Response) => {
  const a = actor(req);
  const taskId = String(req.params.task_id);
  requireTaskAccess(taskId, a);
  const items = collaborationMessages
    .filter((m) => m.task_id === taskId)
    .sort((x, y) => x.created_at.localeCompare(y.created_at))
    .map((m) => ({
      ...m,
      author_name:
        m.author_type === 'AGENT'
          ? agents.get(m.author_agent_id || '')?.name || m.author_agent_id
          : members.get(m.author_member_id)?.name || m.author_member_id,
    }));
  res.json({ items });
});

collaborationRouter.post('/api/v1/tasks/:task_id/collaboration-messages', (req: Request, res: Response) => {
  const a = actor(req);
  const taskId = String(req.params.task_id);
  const session = ensureSession(taskId, a);
  if (session.status !== 'OPEN') throw new HttpError(409, 'Collaboration session is not open');
  const content = String(req.body?.content ?? '').trim();
  if (!content || content.length > 8000) throw new HttpError(422, 'content is required (1-8000 chars)');
  const item = {
    id: `cm_${uuidHex(12)}`,
    session_id: session.id,
    task_id: taskId,
    project_id: session.project_id,
    tenant_id: session.tenant_id,
    author_type: a.actor_type,
    author_member_id: a.id,
    author_agent_id: a.agent_id || null,
    content,
    created_at: now(),
  };
  collaborationMessages.push(item);
  recordEvent('task.collaboration.message', a.id, taskId, { message_id: item.id, content });
  res.json(item);
});

// Project Agents Discovery & Presence & Delegations
collaborationRouter.post('/api/v1/projects/:pid/agents/register', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  const project = requireProjectAccess(pid, a);
  const agentName = String(req.body?.agent_name ?? '').trim();
  if (!agentName) throw new HttpError(422, 'agent_name is required');
  const key = `${pid}:${a.id}:${agentName}`;
  const stamp = now();
  const existing = projectAgents.get(key);
  const record = {
    id: existing?.id || `pa_${uuidHex(12)}`,
    project_id: pid,
    member_id: a.id,
    tenant_id: project.tenant_id,
    agent_name: agentName,
    capabilities: Array.isArray(req.body?.capabilities) ? req.body.capabilities.map(String) : [],
    protocols: Array.isArray(req.body?.protocols) ? req.body.protocols.map(String) : ['mcp'],
    status: (String(req.body?.status || 'AVAILABLE').toUpperCase() as 'AVAILABLE' | 'BUSY' | 'OFFLINE'),
    metadata: req.body?.metadata || {},
    last_seen: stamp,
    created_at: existing?.created_at || stamp,
    updated_at: stamp,
  };
  projectAgents.set(key, record);
  res.json(record);
});

collaborationRouter.post('/api/v1/projects/:pid/agents/heartbeat', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const agentName = String(req.body?.agent_name ?? '').trim();
  const key = `${pid}:${a.id}:${agentName}`;
  const existing = projectAgents.get(key);
  if (!existing) throw new HttpError(404, 'Agent presence not registered');
  existing.last_seen = now();
  if (req.body?.status) existing.status = String(req.body.status).toUpperCase() as 'AVAILABLE' | 'BUSY' | 'OFFLINE';
  existing.updated_at = now();
  res.json(existing);
});

collaborationRouter.get('/api/v1/projects/:pid/agents', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const capability = String(req.query.capability || '').toLowerCase();
  const protocol = String(req.query.protocol || '').toLowerCase();
  const cutoff = new Date(Date.now() - 120000).toISOString();

  const items: Array<Record<string, unknown>> = [];
  for (const row of projectAgents.values()) {
    if (row.project_id !== pid) continue;
    if (capability && !row.capabilities.some((c) => c.toLowerCase() === capability)) continue;
    if (protocol && !row.protocols.some((p) => p.toLowerCase() === protocol)) continue;
    const live = row.status !== 'OFFLINE' && row.last_seen >= cutoff;
    items.push({
      ...row,
      member_name: members.get(row.member_id)?.name || row.member_id,
      live,
    });
  }

  // Also surface bound rc9 agents in the project
  for (const b of agentProjectBindings) {
    if (b.project_id !== pid || b.status !== 'ACTIVE') continue;
    const ag = agents.get(b.agent_id);
    if (!ag || ag.status !== 'ACTIVE') continue;
    if (!items.some((x) => x.agent_id === ag.id)) {
      items.push({
        id: ag.id,
        agent_id: ag.id,
        project_id: pid,
        member_id: ag.owner_member_id,
        member_name: members.get(ag.owner_member_id)?.name || ag.owner_member_id,
        agent_name: ag.name,
        capabilities: [b.work_function],
        protocols: ['mcp'],
        status: ag.last_seen_at && ag.last_seen_at >= cutoff ? 'AVAILABLE' : 'OFFLINE',
        live: Boolean(ag.last_seen_at && ag.last_seen_at >= cutoff),
        last_seen: ag.last_seen_at || ag.updated_at,
      });
    }
  }
  res.json({ project_id: pid, items });
});

collaborationRouter.get('/api/v1/projects/:pid/agent-matches', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const reqCaps = String(req.query.capabilities || '')
    .split(',')
    .map((x) => x.trim().toLowerCase())
    .filter(Boolean);
  const pmList = projectMembers.filter((pm) => pm.project_id === pid);
  const items = agentProjectBindings
    .filter((b) => b.project_id === pid && b.status === 'ACTIVE')
    .map((b) => {
      const ag = agents.get(b.agent_id);
      if (!ag) return null;
      const matched = reqCaps.filter((c) => c === b.work_function.toLowerCase());
      const score = reqCaps.length ? Math.round((matched.length / reqCaps.length) * 100) : 100;
      const pm = pmList.find((x) => x.member_id === ag.owner_member_id);
      return {
        agent_id: ag.id,
        agent_name: ag.name,
        member_id: ag.owner_member_id,
        member_name: members.get(ag.owner_member_id)?.name || ag.owner_member_id,
        work_function: pm?.work_function || b.work_function,
        score,
        matched_capabilities: matched,
      };
    })
    .filter(Boolean);
  res.json({ project_id: pid, items });
});

collaborationRouter.post('/api/v1/tasks/:tid/delegations', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  const pid = taskProject(tid);
  if (!pid) throw new HttpError(404, 'Task not found');
  requireProjectAccess(pid, a);
  const toMemberId = String(req.body?.to_member_id ?? '');
  if (!members.has(toMemberId)) throw new HttpError(404, 'Target member not found');
  const stamp = now();
  const id = `del_${uuidHex(12)}`;
  const item = {
    id,
    project_id: pid,
    task_id: tid,
    from_member_id: a.id,
    to_member_id: toMemberId,
    agent_name: String(req.body?.agent_name ?? ''),
    note: String(req.body?.note ?? ''),
    status: 'PENDING' as const,
    response_comment: '',
    created_at: stamp,
    updated_at: stamp,
  };
  delegations.set(id, item);
  recordEvent('task.delegation.created', a.id, tid, { delegation_id: id, to_member_id: toMemberId });
  res.json(item);
});

collaborationRouter.post('/api/v1/delegations/:did/respond', (req: Request, res: Response) => {
  const a = actor(req);
  const d = delegations.get(String(req.params.did));
  if (!d) throw new HttpError(404, 'Delegation not found');
  if (!isAdmin(a) && d.to_member_id !== a.id) throw new HttpError(403, 'Target member required');
  const decision = String(req.body?.decision ?? '').toUpperCase();
  if (decision !== 'ACCEPTED' && decision !== 'REJECTED') {
    throw new HttpError(422, 'decision must be ACCEPTED or REJECTED');
  }
  d.status = decision as 'ACCEPTED' | 'REJECTED';
  d.response_comment = String(req.body?.comment ?? '');
  d.updated_at = now();
  res.json(d);
});

collaborationRouter.get('/api/v1/tasks/:tid/delegations', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  const items = [...delegations.values()].filter((d) => d.task_id === tid);
  res.json({ items });
});

collaborationRouter.get('/api/v1/projects/:pid/delegations', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const limit = Math.max(1, Math.min(Number(req.query.limit || 100), 200));
  const items = [...delegations.values()]
    .filter((d) => d.project_id === pid)
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .slice(0, limit)
    .map((d) => ({
      ...d,
      from_name: members.get(d.from_member_id)?.name || d.from_member_id,
      to_name: members.get(d.to_member_id)?.name || d.to_member_id,
      task_title: tasks.get(d.task_id)?.title || d.task_id,
    }));
  res.json({ project_id: pid, items });
});
