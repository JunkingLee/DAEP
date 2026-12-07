import crypto from 'node:crypto';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import cors from 'cors';
import express, { type NextFunction, type Request, type Response } from 'express';
import { WebSocketServer, type WebSocket } from 'ws';
import { assessArtifactQuality } from './src/artifactQuality.js';
import { agentsRouter } from './src/routes/agents.js';
import { collaborationRouter } from './src/routes/collaboration.js';
import { governanceRouter } from './src/routes/governance.js';
import { notificationsRouter } from './src/routes/notifications.js';
import {
  actor,
  agentProjectBindings,
  agents,
  agentTaskAssignments,
  agentTaskGrants,
  agentTokens,
  artifacts,
  artifactVersions,
  assignments,
  bootstrap,
  collaborationGrants,
  dependencies,
  events,
  hashPassword,
  HttpError,
  isAdmin,
  issueMemberToken,
  members,
  messages,
  now,
  outbox,
  projectMembers,
  projectQualityPolicies,
  projects,
  projectWorkflows,
  qualityRisks,
  recordEvent,
  requireMemberActor,
  requireProjectAccess,
  requireProjectPlanningAccess,
  requireTaskAccess,
  requireWorker,
  requirements,
  resolveActorFromToken,
  sha256,
  sha256Buf,
  taskProject,
  tasks,
  tenants,
  uuidHex,
  verifyPassword,
} from './src/store.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.DAEP_PORT || process.env.PORT || 3000);
const HOST = '0.0.0.0';

bootstrap();

const app = express();

const corsOrigins = (process.env.CORS_ORIGINS || 'http://localhost:3000')
  .split(',')
  .map((o) => o.trim())
  .filter(Boolean);

app.use(
  cors({
    origin: corsOrigins.length ? corsOrigins : true,
    credentials: false,
  })
);
app.use(express.json({ limit: '2mb' }));

// Security headers (preserving iframe preview compatibility)
app.use((_req: Request, res: Response, next: NextFunction) => {
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'no-referrer');
  next();
});

// Serve rc9 UI & static assets (/static/agents.js)
const webDir = path.join(__dirname, '..', 'web');
const web2Dir = __dirname;
const web2DistDir = path.join(web2Dir, 'dist');
app.get('/', (_req: Request, res: Response) => {
  res.sendFile(path.join(webDir, 'index.html'));
});
app.use('/static', express.static(webDir));
app.use('/web', express.static(webDir));
app.get('/v2', (req: Request, res: Response, next: NextFunction) => {
  const cleanPath = req.originalUrl.split('?')[0];
  if (cleanPath === '/v2') {
    const qs = req.originalUrl.includes('?') ? req.originalUrl.slice(req.originalUrl.indexOf('?')) : '';
    return res.redirect(302, `/v2/${qs}`);
  }
  return next();
});

// Health & Readiness
app.get('/health', (_req: Request, res: Response) => {
  const pending = outbox.filter((o) => o.status === 'PENDING' || o.status === 'IN_FLIGHT').length;
  res.json({
    status: 'ok',
    service: 'daep-api',
    version: '1.0.0-rc9',
    outbox_pending: pending,
  });
});

app.get('/readyz', (_req: Request, res: Response) => {
  res.json({ status: 'ready', service: 'daep-api', version: '1.0.0-rc9' });
});

// Auth: password login, logout, change-password
app.post('/api/v1/auth/login', (req: Request, res: Response) => {
  const username = String(req.body?.username ?? '').trim().toLowerCase();
  const password = String(req.body?.password ?? '');
  if (!username || username.length > 120 || !password) {
    throw new HttpError(422, 'Username and password are required');
  }
  const member = [...members.values()].find(
    (m) => m.username.toLowerCase() === username && m.password_status === 'ACTIVE'
  );
  if (!member || !member.password_hash || !verifyPassword(password, member.password_hash)) {
    throw new HttpError(401, 'Invalid username or password');
  }
  const raw = issueMemberToken(member.id);
  res.json({
    access_token: raw,
    token_type: 'bearer',
    member_id: member.id,
    name: member.name,
  });
});

app.post('/api/v1/auth/logout', (req: Request, res: Response) => {
  const auth = req.headers.authorization || '';
  if (auth.startsWith('Bearer ')) {
    const resolved = resolveActorFromToken(auth.slice(7));
    if (resolved && resolved.actor_type === 'MEMBER') {
      const m = members.get(resolved.id);
      if (m) {
        m.token_status = 'REVOKED';
        m.token_revoked_at = now();
      }
    }
  }
  res.json({ status: 'logged_out' });
});

app.post('/api/v1/auth/change-password', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const current = String(req.body?.current_password ?? '');
  const nextPw = String(req.body?.new_password ?? '');
  if (nextPw.length < 12 || nextPw.length > 256) {
    throw new HttpError(422, 'New password must be 12-256 characters');
  }
  const m = members.get(a.id);
  if (!m || !verifyPassword(current, m.password_hash)) {
    throw new HttpError(401, 'Current password is incorrect');
  }
  m.password_hash = hashPassword(nextPw);
  m.password_status = 'ACTIVE';
  const accessToken = issueMemberToken(m.id);
  res.json({ status: 'ok', access_token: accessToken, token_type: 'bearer' });
});

// Me
app.get('/api/v1/me', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const m = members.get(a.id);
  res.json({
    id: a.id,
    name: a.name,
    role: a.role,
    username: m?.username ?? null,
  });
});

app.patch('/api/v1/me', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const m = members.get(a.id);
  if (!m) throw new HttpError(404, 'Member not found');
  const name = String(req.body?.name ?? m.name).trim();
  const username = String(req.body?.username ?? m.username).trim().toLowerCase();
  if (!name || !username) throw new HttpError(422, 'Name and username are required');
  const conflict = [...members.values()].find((x) => x.id !== m.id && x.username.toLowerCase() === username);
  if (conflict) throw new HttpError(409, 'Username already exists');
  m.name = name;
  m.username = username;
  res.json({ id: m.id, name: m.name, username: m.username, role: m.role });
});

// Tenants
app.post('/api/v1/tenants', (req: Request, res: Response) => {
  const a = actor(req);
  if (!isAdmin(a)) throw new HttpError(403, 'Platform administrator required');
  const name = String(req.body?.name ?? '').trim();
  if (!name || name.length > 160) throw new HttpError(422, 'Tenant name is required');
  const tid = `ten_${uuidHex(12)}`;
  tenants.set(tid, { id: tid, name, status: 'ACTIVE', created_at: now() });
  res.json({ id: tid, name, status: 'ACTIVE' });
});

app.get('/api/v1/tenants', (req: Request, res: Response) => {
  const a = actor(req);
  if (!isAdmin(a)) throw new HttpError(403, 'Platform administrator required');
  res.json([...tenants.values()].sort((x, y) => x.created_at.localeCompare(y.created_at)));
});

// Members management
app.post('/api/v1/members', (req: Request, res: Response) => {
  const a = actor(req);
  if (!isAdmin(a)) throw new HttpError(403, 'Platform administrator required');
  const name = String(req.body?.name ?? '').trim();
  const role = String(req.body?.role ?? 'member').trim();
  if (!name) throw new HttpError(422, 'Member name is required');
  if (role !== 'member' && role !== 'manager') {
    throw new HttpError(422, 'New platform users must use a supported human account role; project roles are assigned per project');
  }
  const explicitUsername = Boolean(req.body?.username);
  let username = String(
    req.body?.username ||
      name.toLowerCase().replace(/[^a-z0-9]+/g, '.').replace(/^\.+|\.+$/g, '') ||
      `user.${uuidHex(8)}`
  ).toLowerCase();
  const password = req.body?.password ? String(req.body.password) : crypto.randomBytes(18).toString('base64url');
  if (password.length < 12 || password.length > 256) {
    throw new HttpError(422, 'Password must be 12-256 characters');
  }
  const tenantId = String(req.body?.tenant_id || a.tenant_id || 'tenant-default');
  const tenant = tenants.get(tenantId);
  if (!tenant || tenant.status !== 'ACTIVE') throw new HttpError(404, 'Tenant not found or inactive');
  if ([...members.values()].some((m) => m.username.toLowerCase() === username)) {
    if (explicitUsername) throw new HttpError(409, 'Username already exists');
    username = `${username}.${uuidHex(6)}`;
  }

  const mid = `mem_${uuidHex(12)}`;
  const rawToken = uuidHex(32) + uuidHex(32);
  const created = now();
  members.set(mid, {
    id: mid,
    name,
    username,
    role,
    token: sha256(rawToken),
    created_at: created,
    tenant_id: tenantId,
    token_status: 'ACTIVE',
    token_created_at: created,
    token_revoked_at: null,
    token_expires_at: req.body?.token_expires_at ?? null,
    password_hash: hashPassword(password),
    password_status: 'ACTIVE',
  });
  res.json({ id: mid, name, username, role, tenant_id: tenantId, token: rawToken });
});

app.get('/api/v1/members', (req: Request, res: Response) => {
  const a = actor(req);
  if (!isAdmin(a)) throw new HttpError(403, 'Platform administrator required');
  const list = [...members.values()]
    .sort((x, y) => x.created_at.localeCompare(y.created_at))
    .map(({ token: _t, password_hash: _p, ...rest }) => rest);
  res.json(list);
});

app.get('/api/v1/members/:member_id', (req: Request, res: Response) => {
  const a = actor(req);
  if (!isAdmin(a)) throw new HttpError(403, 'Platform administrator required');
  const m = members.get(String(req.params.member_id));
  if (!m) throw new HttpError(404, 'Member not found');
  const { token: _t, password_hash: _p, ...rest } = m;
  const memberProjects = projectMembers
    .filter((pm) => pm.member_id === m.id)
    .map((pm) => {
      const p = projects.get(pm.project_id);
      return {
        id: pm.project_id,
        name: p?.name || pm.project_id,
        project_role: pm.role,
        work_function: pm.work_function,
        joined_at: pm.joined_at,
      };
    });
  res.json({ ...rest, projects: memberProjects });
});

app.post('/api/v1/members/:member_id/disable', (req: Request, res: Response) => {
  const a = actor(req);
  if (!isAdmin(a)) throw new HttpError(403, 'Platform administrator required');
  const mid = String(req.params.member_id);
  if (mid === a.id) throw new HttpError(409, 'The active platform administrator cannot disable their own account');
  const target = members.get(mid);
  if (!target) throw new HttpError(404, 'Member not found');
  const stamp = now();
  target.password_status = 'DISABLED';
  target.token_status = 'REVOKED';
  target.token_revoked_at = stamp;

  let disabledAgents = 0;
  for (const ag of agents.values()) {
    if (ag.owner_member_id === mid && ag.tenant_id === target.tenant_id) {
      ag.status = 'DISABLED';
      ag.updated_at = stamp;
      disabledAgents += 1;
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
          g.revoke_reason = 'Agent owner account disabled';
        }
      }
      for (const cg of collaborationGrants.values()) {
        if (cg.agent_id === ag.id && (cg.status === 'AUTHORIZED' || cg.status === 'ACCEPTED')) {
          cg.status = 'REVOKED';
          cg.revoked_at = stamp;
          cg.updated_at = stamp;
          cg.revoked_by_member_id = a.id;
          cg.revoke_reason = 'Agent owner account disabled';
        }
      }
    }
  }
  recordEvent('member.account.disabled', a.id, null, { member_id: mid, disabled_agent_count: disabledAgents }, null, target.tenant_id);
  res.json({ member_id: mid, password_status: 'DISABLED', token_status: 'REVOKED', disabled_agent_count: disabledAgents });
});

app.post('/api/v1/members/:member_id/enable', (req: Request, res: Response) => {
  const a = actor(req);
  if (!isAdmin(a)) throw new HttpError(403, 'Platform administrator required');
  const target = members.get(String(req.params.member_id));
  if (!target) throw new HttpError(404, 'Member not found');
  if (!target.password_hash) throw new HttpError(409, 'Member has no password; reset password first');
  target.password_status = 'ACTIVE';
  target.token_status = 'REVOKED';
  target.token_revoked_at = target.token_revoked_at || now();
  res.json({ member_id: target.id, password_status: 'ACTIVE', token_status: 'REVOKED' });
});

app.post('/api/v1/members/:member_id/reset-password', (req: Request, res: Response) => {
  const a = actor(req);
  if (!isAdmin(a)) throw new HttpError(403, 'Platform administrator required');
  const password = String(req.body?.password ?? '');
  if (password.length < 12 || password.length > 256) throw new HttpError(422, 'Password must be 12-256 characters');
  const target = members.get(String(req.params.member_id));
  if (!target) throw new HttpError(404, 'Member not found');
  target.password_hash = hashPassword(password);
  target.password_status = 'ACTIVE';
  target.token_status = 'REVOKED';
  target.token_revoked_at = now();
  res.json({ member_id: target.id, password_status: 'ACTIVE', token_status: 'REVOKED' });
});

app.post('/api/v1/members/:member_id/revoke-token', (req: Request, res: Response) => {
  const a = actor(req);
  if (!isAdmin(a)) throw new HttpError(403, 'Platform administrator required');
  const target = members.get(String(req.params.member_id));
  if (!target) throw new HttpError(404, 'Member not found');
  target.token_status = 'REVOKED';
  target.token_revoked_at = now();
  recordEvent('member.token.revoked', a.id, null, { member_id: target.id }, null, target.tenant_id);
  res.json({ member_id: target.id, token_status: 'REVOKED' });
});

app.post('/api/v1/members/:member_id/rotate-token', (req: Request, res: Response) => {
  const a = actor(req);
  if (!isAdmin(a)) throw new HttpError(403, 'Platform administrator required');
  const target = members.get(String(req.params.member_id));
  if (!target) throw new HttpError(404, 'Member not found');
  const raw = uuidHex(32) + uuidHex(32);
  const created = now();
  target.token = sha256(raw);
  target.token_status = 'ACTIVE';
  target.token_created_at = created;
  target.token_revoked_at = null;
  recordEvent('member.token.rotated', a.id, null, { member_id: target.id }, null, target.tenant_id);
  res.json({ member_id: target.id, token: raw, token_status: 'ACTIVE', token_created_at: created });
});

// Projects
app.post('/api/v1/projects', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const name = String(req.body?.name ?? '').trim();
  const description = String(req.body?.description ?? '').slice(0, 5000);
  if (!name || name.length > 160) throw new HttpError(422, 'Project name is required (1-160 chars)');
  const pid = `prj_${uuidHex(12)}`;
  const created = now();
  projects.set(pid, {
    id: pid,
    name,
    description,
    created_by: a.id,
    created_at: created,
    tenant_id: a.tenant_id || 'tenant-default',
    status: 'ACTIVE',
  });
  projectMembers.push({
    project_id: pid,
    member_id: a.id,
    role: 'owner',
    work_function: 'other',
    joined_at: created,
  });
  res.json({ id: pid, name, description, status: 'ACTIVE' });
});

app.get('/api/v1/projects', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const result = isAdmin(a)
    ? [...projects.values()].map((p) => ({
        ...p,
        project_role: projectMembers.find((pm) => pm.project_id === p.id && pm.member_id === a.id)?.role || 'owner',
        work_function: projectMembers.find((pm) => pm.project_id === p.id && pm.member_id === a.id)?.work_function || 'other',
      }))
    : [...projects.values()]
        .filter((p) => p.tenant_id === a.tenant_id)
        .map((p) => {
          const pm = projectMembers.find((x) => x.project_id === p.id && x.member_id === a.id);
          return pm ? { ...p, project_role: pm.role, work_function: pm.work_function } : null;
        })
        .filter((x): x is NonNullable<typeof x> => Boolean(x));

  res.json(result.sort((x, y) => y.created_at.localeCompare(x.created_at)));
});

app.post('/api/v1/projects/:pid/close', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const pid = String(req.params.pid);
  const reason = String(req.body?.reason ?? '').trim();
  if (reason.length < 10) throw new HttpError(422, 'Closure reason must be at least 10 characters');
  const p = requireProjectAccess(pid, a, true);
  p.status = 'CLOSED';
  const stamp = now();
  recordEvent('project.closed', a.id, null, { project_id: pid, reason }, null, p.tenant_id);
  res.json({ project_id: pid, status: 'CLOSED', closed_at: stamp, reason });
});

app.post('/api/v1/projects/:pid/reopen', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const pid = String(req.params.pid);
  const reason = String(req.body?.reason ?? '').trim();
  if (reason.length < 10) throw new HttpError(422, 'Reopen reason must be at least 10 characters');
  const p = requireProjectAccess(pid, a);
  const pm = projectMembers.find((x) => x.project_id === pid && x.member_id === a.id);
  if (!isAdmin(a) && (!pm || pm.role !== 'owner')) {
    throw new HttpError(403, 'Project owner approval required');
  }
  if (p.status !== 'CLOSED') throw new HttpError(409, 'Project is not closed');
  p.status = 'ACTIVE';
  const stamp = now();
  recordEvent('project.reopened', a.id, null, { project_id: pid, reason }, null, p.tenant_id);
  res.json({ project_id: pid, status: 'ACTIVE', reopened_at: stamp, reason });
});

app.get('/api/v1/projects/:pid/members', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const list = projectMembers
    .filter((pm) => pm.project_id === pid)
    .sort((x, y) => x.joined_at.localeCompare(y.joined_at))
    .map((pm) => {
      const m = members.get(pm.member_id);
      return m
        ? {
            id: m.id,
            name: m.name,
            username: m.username,
            account_role: m.role,
            project_role: pm.role,
            work_function: pm.work_function,
            joined_at: pm.joined_at,
          }
        : null;
    })
    .filter(Boolean);
  res.json(list);
});

app.get('/api/v1/projects/:pid/member-candidates', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  const project = requireProjectAccess(pid, a, true);
  const list = [...members.values()]
    .filter((m) => m.tenant_id === project.tenant_id && m.password_status === 'ACTIVE')
    .sort((x, y) => x.name.localeCompare(y.name))
    .map((m) => {
      const pm = projectMembers.find((x) => x.project_id === pid && x.member_id === m.id);
      return {
        id: m.id,
        name: m.name,
        username: m.username,
        account_role: m.role,
        already_member: pm ? 1 : 0,
        project_role: pm?.role ?? null,
        work_function: pm?.work_function ?? null,
      };
    });
  res.json(list);
});

app.post('/api/v1/projects/:pid/members', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  const mid = String(req.body?.member_id ?? '');
  const role = String(req.body?.role ?? 'member');
  const workFunction = String(req.body?.work_function ?? 'developer');
  if (!['member', 'manager', 'reviewer'].includes(role)) {
    throw new HttpError(422, 'Invalid project role');
  }
  const project = requireProjectAccess(pid, a, true);
  const member = members.get(mid);
  if (!member) throw new HttpError(404, 'Member not found');
  if (project.tenant_id !== member.tenant_id) throw new HttpError(400, 'Member belongs to a different tenant');
  const existing = projectMembers.find((pm) => pm.project_id === pid && pm.member_id === mid);
  if (existing) {
    existing.role = role;
    existing.work_function = workFunction;
  } else {
    projectMembers.push({ project_id: pid, member_id: mid, role, work_function: workFunction, joined_at: now() });
  }
  res.json({ project_id: pid, member_id: mid, role, work_function: workFunction });
});

app.patch('/api/v1/projects/:pid/members/:member_id/function', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  const mid = String(req.params.member_id);
  const workFunction = String(req.body?.work_function ?? 'other');
  const project = requireProjectAccess(pid, a, true);
  const pm = projectMembers.find((x) => x.project_id === pid && x.member_id === mid);
  if (!pm) throw new HttpError(404, 'Target is not a project member');
  pm.work_function = workFunction;
  recordEvent('project.member.work_function_set', a.id, null, { project_id: pid, member_id: mid, work_function: workFunction }, null, project.tenant_id);
  res.json({ project_id: pid, member_id: mid, role: pm.role, work_function: workFunction });
});

app.delete('/api/v1/projects/:pid/members/:member_id', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  const mid = String(req.params.member_id);
  requireProjectAccess(pid, a, true);
  const idx = projectMembers.findIndex((x) => x.project_id === pid && x.member_id === mid);
  if (idx < 0) throw new HttpError(404, 'Project member not found');
  if (projectMembers[idx].role === 'owner') throw new HttpError(409, 'Project owner cannot be removed');
  projectMembers.splice(idx, 1);
  // Clean up assignments in this project
  const reqIds = new Set([...requirements.values()].filter((r) => r.project_id === pid).map((r) => r.id));
  const taskIds = new Set([...tasks.values()].filter((t) => reqIds.has(t.requirement_id)).map((t) => t.id));
  for (let i = assignments.length - 1; i >= 0; i -= 1) {
    if (assignments[i].member_id === mid && taskIds.has(assignments[i].task_id)) {
      assignments.splice(i, 1);
    }
  }
  res.json({ removed: true, project_id: pid, member_id: mid });
});

app.get('/api/v1/projects/:pid/requirements', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const list = [...requirements.values()]
    .filter((r) => r.project_id === pid)
    .sort((x, y) => y.created_at.localeCompare(x.created_at));
  res.json(list);
});

app.get('/api/v1/projects/:pid/tasks', (req: Request, res: Response) => {
  const a = actor(req);
  const pid = String(req.params.pid);
  requireProjectAccess(pid, a);
  const reqIds = new Set([...requirements.values()].filter((r) => r.project_id === pid).map((r) => r.id));
  const list = [...tasks.values()]
    .filter((t) => reqIds.has(t.requirement_id))
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .map((t) => ({
      ...t,
      assignees: assignments
        .filter((as) => as.task_id === t.id)
        .map((as) => members.get(as.member_id))
        .filter((m): m is NonNullable<typeof m> => Boolean(m))
        .map((m) => ({ id: m.id, name: m.name })),
      dependencies: dependencies.filter((d) => d.task_id === t.id).map((d) => d.depends_on_task_id),
    }));
  res.json(list);
});

// Requirements
app.post('/api/v1/requirements', (req: Request, res: Response) => {
  const a = actor(req);
  const projectId = String(req.body?.project_id ?? '');
  const title = String(req.body?.title ?? '').trim();
  const description = String(req.body?.description ?? '').slice(0, 10000);
  const acceptanceCriteria = Array.isArray(req.body?.acceptance_criteria)
    ? req.body.acceptance_criteria.map(String)
    : [];
  if (!title || title.length > 200) throw new HttpError(422, 'Requirement title is required');
  if (!projects.has(projectId)) throw new HttpError(404, 'Project not found');
  requireProjectPlanningAccess(projectId, a);
  const rid = `req_${uuidHex(12)}`;
  requirements.set(rid, {
    id: rid,
    project_id: projectId,
    title,
    description,
    acceptance_criteria: acceptanceCriteria,
    status: 'OPEN',
    created_at: now(),
  });
  res.json({ id: rid, project_id: projectId, title, status: 'OPEN' });
});

app.get('/api/v1/requirements/:rid', (req: Request, res: Response) => {
  const a = actor(req);
  const r = requirements.get(String(req.params.rid));
  if (!r) throw new HttpError(404, 'Requirement not found');
  requireProjectAccess(r.project_id, a);
  res.json(r);
});

function buildTaskDetail(tid: string) {
  const t = tasks.get(tid)!;
  const pid = taskProject(tid);
  const project = pid ? projects.get(pid) : undefined;
  const taskAssignees = assignments
    .filter((as) => as.task_id === tid)
    .map((as) => members.get(as.member_id))
    .filter((m): m is NonNullable<typeof m> => Boolean(m && project && m.tenant_id === project.tenant_id))
    .map((m) => ({ id: m.id, name: m.name }));
  const taskDeps = dependencies.filter((d) => d.task_id === tid).map((d) => d.depends_on_task_id);
  return { ...t, assignees: taskAssignees, dependencies: taskDeps };
}

// Tasks
app.post('/api/v1/tasks', (req: Request, res: Response) => {
  const a = actor(req);
  const requirementId = String(req.body?.requirement_id ?? '');
  const title = String(req.body?.title ?? '').trim();
  const description = String(req.body?.description ?? '').slice(0, 10000);
  const assigneeIds: string[] = Array.isArray(req.body?.assignee_member_ids)
    ? req.body.assignee_member_ids.map(String)
    : [];
  const deps: string[] = Array.isArray(req.body?.dependencies) ? req.body.dependencies.map(String) : [];

  if (!title || title.length > 200) throw new HttpError(422, 'Task title is required');
  const reqObj = requirements.get(requirementId);
  if (!reqObj) throw new HttpError(404, 'Requirement not found');
  const project = requireProjectPlanningAccess(reqObj.project_id, a);

  const tid = `tsk_${uuidHex(12)}`;
  for (const dep of deps) {
    if (dep === tid) throw new HttpError(400, 'A task cannot depend on itself');
    if (!tasks.has(dep)) throw new HttpError(400, `Unknown dependency ${dep}`);
    requireTaskAccess(dep, a);
    if (taskProject(dep) !== reqObj.project_id) {
      throw new HttpError(400, 'Dependencies must belong to the same project');
    }
  }
  for (const mid of assigneeIds) {
    const member = members.get(mid);
    if (!member) throw new HttpError(400, `Unknown member ${mid}`);
    if (member.tenant_id !== project.tenant_id) throw new HttpError(400, 'Assignee belongs to a different tenant');
  }

  const timestamp = now();
  tasks.set(tid, {
    id: tid,
    requirement_id: requirementId,
    title,
    description,
    status: 'READY',
    progress: 0,
    created_at: timestamp,
    updated_at: timestamp,
  });
  for (const mid of assigneeIds) {
    if (!assignments.some((x) => x.task_id === tid && x.member_id === mid)) {
      assignments.push({ task_id: tid, member_id: mid });
    }
    if (!projectMembers.some((x) => x.project_id === reqObj.project_id && x.member_id === mid)) {
      projectMembers.push({
        project_id: reqObj.project_id,
        member_id: mid,
        role: 'member',
        work_function: 'developer',
        joined_at: timestamp,
      });
    }
  }
  for (const dep of deps) dependencies.push({ task_id: tid, depends_on_task_id: dep });
  recordEvent('task.created', a.id, tid, { title });
  res.json(buildTaskDetail(tid));
});

app.get('/api/v1/tasks/:tid', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  res.json(buildTaskDetail(tid));
});

app.get('/api/v1/me/tasks', (req: Request, res: Response) => {
  const a = actor(req);
  const assignedTaskIds = new Set(assignments.filter((x) => x.member_id === a.id).map((x) => x.task_id));
  const list = [...tasks.values()]
    .filter((t) => {
      if (!assignedTaskIds.has(t.id)) return false;
      const pid = taskProject(t.id);
      const proj = pid ? projects.get(pid) : undefined;
      return proj && proj.tenant_id === a.tenant_id;
    })
    .sort((x, y) => y.created_at.localeCompare(x.created_at));
  res.json(list);
});

app.post('/api/v1/tasks/:tid/progress', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a, true);
  const progressVal = Number(req.body?.progress);
  if (!Number.isInteger(progressVal) || progressVal < 0 || progressVal > 100) {
    throw new HttpError(422, 'progress must be an integer between 0 and 100');
  }
  const note = String(req.body?.note ?? '').slice(0, 2000);
  const payloadObj = { progress: progressVal, note };
  const idempotencyKey = req.headers['idempotency-key'] ? String(req.headers['idempotency-key']) : null;
  const scopedKey = idempotencyKey ? `${a.id}:${tid}:${idempotencyKey}` : null;

  if (scopedKey) {
    const prior = events.find((e) => e.idempotency_key === scopedKey);
    if (prior) {
      if (prior.payload !== JSON.stringify(payloadObj)) {
        throw new HttpError(409, 'Idempotency-Key was already used with a different payload');
      }
      return res.json({ event_id: prior.id, task_id: tid, progress: progressVal, idempotent_replay: true });
    }
  }

  const task = tasks.get(tid)!;
  task.progress = progressVal;
  task.status = progressVal === 100 ? 'REVIEW' : progressVal > 0 ? 'IN_PROGRESS' : 'READY';
  task.updated_at = now();
  const eid = recordEvent('task.progress.updated', a.id, tid, payloadObj, scopedKey);
  res.json({ event_id: eid, task_id: tid, progress: progressVal });
});

app.post('/api/v1/tasks/:tid/blocked', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a, true);
  const task = tasks.get(tid)!;
  task.status = 'BLOCKED';
  task.updated_at = now();
  const eid = recordEvent('task.blocked', a.id, tid, req.body || {});
  res.json({ event_id: eid, status: 'BLOCKED' });
});

app.post('/api/v1/tasks/:tid/artifacts', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  const artifactType = String(req.body?.artifact_type ?? '').trim();
  const uri = String(req.body?.uri ?? '').trim();
  if (!artifactType || artifactType.length > 80 || !uri || uri.length > 2048) {
    throw new HttpError(422, 'artifact_type and uri are required');
  }
  const aid = `art_${uuidHex(12)}`;
  const pid = taskProject(tid);
  const project = pid ? projects.get(pid) : undefined;
  const stamp = now();
  artifacts.push({
    id: aid,
    task_id: tid,
    artifact_type: artifactType,
    uri,
    commit_sha: req.body?.commit_sha ?? null,
    metadata: req.body?.metadata ?? {},
    created_at: stamp,
    tenant_id: project?.tenant_id || 'tenant-default',
  });
  const nextVer = artifactVersions.filter((v) => v.task_id === tid).length + 1;
  const policySnap = pid && projectQualityPolicies.get(pid) ? { policy: projectQualityPolicies.get(pid)!.policy } : null;
  const vid = `av_${uuidHex(12)}`;
  artifactVersions.push({
    id: vid,
    artifact_id: aid,
    task_id: tid,
    version_number: nextVer,
    actor_type: a.actor_type,
    actor_member_id: a.id,
    agent_id: a.agent_id || null,
    review_status: 'PENDING',
    review_comment: '',
    reviewed_by_member_id: null,
    reviewed_at: null,
    quality_policy_snapshot: policySnap,
    created_at: stamp,
  });
  recordEvent('artifact.submitted', a.id, tid, { artifact_id: aid, version_id: vid, version_number: nextVer, uri });
  if (pid) {
    const assessment = assessArtifactQuality(
      artifactType,
      uri,
      req.body?.commit_sha ?? null,
      req.body?.metadata ?? {},
      (policySnap?.policy as Record<string, unknown>) || null
    );
    if (assessment.status === 'FAIL') {
      const riskId = `rsk_${uuidHex(12)}`;
      const firstFail = assessment.checks.find((c) => c.status === 'FAIL');
      qualityRisks.set(riskId, {
        id: riskId,
        project_id: pid,
        task_id: tid,
        artifact_version_id: vid,
        title: `${tasks.get(tid)?.title || tid} · 交付质量门禁未通过`,
        description: firstFail?.message || '交付物未通过质量策略校验',
        severity: assessment.failed_checks >= 2 ? 'HIGH' : 'MEDIUM',
        status: 'OPEN',
        owner_member_id: null,
        due_at: null,
        resolution_note: '',
        created_at: stamp,
        updated_at: stamp,
      });
    }
  }
  res.json({ id: aid, artifact_version_id: vid, version_number: nextVer, task_id: tid });
});

app.get('/api/v1/tasks/:tid/artifacts', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  res.json(
    artifacts
      .filter((art) => art.task_id === tid)
      .sort((x, y) => x.created_at.localeCompare(y.created_at))
  );
});

app.post('/api/v1/tasks/:tid/review', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const tid = String(req.params.tid);
  const decision = String(req.body?.decision ?? '');
  if (decision !== 'APPROVE' && decision !== 'REJECT') {
    throw new HttpError(422, 'decision must be APPROVE or REJECT');
  }
  const pid = taskProject(tid);
  if (!pid) throw new HttpError(404, 'Task not found');
  if (!isAdmin(a)) {
    const pm = projectMembers.find((x) => x.project_id === pid && x.member_id === a.id);
    if (!pm || !['owner', 'manager', 'reviewer'].includes(pm.role)) {
      throw new HttpError(403, 'Reviewer role required');
    }
  }
  const task = tasks.get(tid)!;
  if (task.status !== 'REVIEW') throw new HttpError(409, 'Task is not awaiting review');
  const wf = projectWorkflows.get(pid)?.config;
  const reviewStage = wf?.stages?.find((s) => s.key === 'REVIEW');
  const configuredRejectTarget =
    reviewStage?.reject_target_key &&
    reviewStage.reject_target_key !== 'DONE' &&
    wf?.stages?.some((s) => s.key === reviewStage.reject_target_key)
      ? reviewStage.reject_target_key
      : 'IN_PROGRESS';
  const nextStatus = decision === 'APPROVE' ? 'DONE' : configuredRejectTarget;
  task.status = nextStatus;
  task.progress = decision === 'APPROVE' ? 100 : 90;
  task.updated_at = now();
  const eid = recordEvent('task.reviewed', a.id, tid, { decision, comment: String(req.body?.comment ?? ''), next_status: nextStatus });
  res.json({ task_id: tid, status: nextStatus, event_id: eid });
});

app.get('/api/v1/tasks/:tid/events', (req: Request, res: Response) => {
  const a = actor(req);
  const tid = String(req.params.tid);
  requireTaskAccess(tid, a);
  res.json(events.filter((e) => e.task_id === tid).sort((x, y) => x.created_at.localeCompare(y.created_at)));
});

// Mount rc9 sub-routers
app.use(agentsRouter);
app.use(collaborationRouter);
app.use(notificationsRouter);
app.use(governanceRouter);

// Internal outbox endpoints
app.post('/internal/v1/outbox/claim', (req: Request, res: Response) => {
  requireWorker(req);
  const workerId = String(req.body?.worker_id ?? '').trim();
  if (!workerId || workerId.length > 120) throw new HttpError(422, 'worker_id is required (max 120 chars)');
  const limit = Math.max(1, Math.min(Number(req.body?.limit ?? 20), 100));
  const leaseSeconds = Math.max(10, Math.min(Number(req.body?.lease_seconds ?? 60), 900));
  const currentTs = Date.now();
  const stamp = new Date(currentTs).toISOString();
  const leaseUntil = new Date(currentTs + leaseSeconds * 1000).toISOString();

  const eligible = outbox
    .filter(
      (o) =>
        (o.status === 'PENDING' && o.available_at <= stamp) ||
        (o.status === 'IN_FLIGHT' && o.lease_until !== null && o.lease_until <= stamp)
    )
    .sort((x, y) => x.created_at.localeCompare(y.created_at))
    .slice(0, limit);

  for (const item of eligible) {
    item.status = 'IN_FLIGHT';
    item.attempts += 1;
    item.lease_until = leaseUntil;
    item.lease_owner = workerId;
  }

  res.json({ items: eligible, count: eligible.length });
});

app.post('/internal/v1/outbox/:outbox_id/complete', (req: Request, res: Response) => {
  requireWorker(req);
  const workerId = String(req.body?.worker_id ?? '').trim();
  const item = outbox.find(
    (o) => o.id === String(req.params.outbox_id) && o.status === 'IN_FLIGHT' && o.lease_owner === workerId
  );
  if (!item) throw new HttpError(409, 'Outbox lease not owned by worker or item is not in flight');
  item.status = 'SENT';
  item.sent_at = now();
  item.lease_until = null;
  item.lease_owner = null;
  item.last_error = null;
  res.json({ id: item.id, status: 'SENT' });
});

app.post('/internal/v1/outbox/:outbox_id/fail', (req: Request, res: Response) => {
  requireWorker(req);
  const workerId = String(req.body?.worker_id ?? '').trim();
  const error = String(req.body?.error ?? 'Delivery failed').slice(0, 2000);
  const item = outbox.find(
    (o) => o.id === String(req.params.outbox_id) && o.status === 'IN_FLIGHT' && o.lease_owner === workerId
  );
  if (!item) throw new HttpError(409, 'Outbox lease not owned by worker or item is not in flight');
  const terminal = item.attempts >= 8;
  const delay = Math.min(3600, 5 * 2 ** Math.min(item.attempts - 1, 10));
  item.status = terminal ? 'DEAD' : 'PENDING';
  item.available_at = new Date(Date.now() + delay * 1000).toISOString();
  item.lease_until = null;
  item.lease_owner = null;
  item.last_error = error;
  res.json({ id: item.id, status: item.status, retry_after_seconds: terminal ? null : delay });
});

// Git webhook
app.post('/api/v1/integrations/git/webhook', (req: Request, res: Response) => {
  const expected = process.env.DAEP_GIT_WEBHOOK_SECRET || '';
  const supplied = String(req.headers['x-daep-webhook-secret'] || '');
  if (!expected || !supplied || !crypto.timingSafeEqual(sha256Buf(supplied), sha256Buf(expected))) {
    throw new HttpError(401, 'Invalid webhook secret');
  }
  const body = req.body || {};
  const eventType = String(body.event_type || body.action || 'push').slice(0, 80);
  const taskId: string | null = body.task_id ? String(body.task_id) : null;
  const commit = body.after || body.commit_sha || null;
  let tenantId = '';
  if (taskId) {
    const pid = taskProject(taskId);
    const project = pid ? projects.get(pid) : undefined;
    if (!project) throw new HttpError(404, 'Task not found');
    tenantId = project.tenant_id;
  } else {
    tenantId = String(req.headers['x-daep-tenant-id'] || body.tenant_id || '').trim();
    if (!tenantId) throw new HttpError(422, 'X-DAEP-Tenant-ID is required when task_id is absent');
    const tenant = tenants.get(tenantId);
    if (!tenant || tenant.status !== 'ACTIVE') throw new HttpError(404, 'Tenant not found or inactive');
  }
  const eid = recordEvent(
    'git.webhook.received',
    null,
    taskId,
    { event_type: eventType, commit_sha: commit, payload: body },
    null,
    tenantId
  );
  res.json({ accepted: true, event_id: eid, event_type: eventType, commit_sha: commit, tenant_id: tenantId });
});

// OIDC config & stubbed auth endpoints
app.get('/api/v1/auth/oidc/config', (_req: Request, res: Response) => {
  const enabled = Boolean(
    process.env.DAEP_OIDC_ISSUER && process.env.DAEP_OIDC_CLIENT_ID && process.env.DAEP_OIDC_REDIRECT_URI
  );
  res.json({
    enabled,
    issuer: process.env.DAEP_OIDC_ISSUER || '',
    client_id: process.env.DAEP_OIDC_CLIENT_ID || '',
    redirect_uri: process.env.DAEP_OIDC_REDIRECT_URI || '',
    scopes: process.env.DAEP_OIDC_SCOPES || 'openid profile email',
  });
});

app.get('/api/v1/auth/oidc/login', (_req: Request, res: Response) => {
  res.status(501).json({ error: 'Not yet migrated', detail: 'OIDC login is not yet migrated' });
});

app.get('/api/v1/auth/oidc/callback', (_req: Request, res: Response) => {
  res.status(501).json({ error: 'Not yet migrated', detail: 'OIDC callback is not yet migrated' });
});

async function startServer() {
  if (process.env.NODE_ENV !== 'production') {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      configFile: path.join(web2Dir, 'vite.config.ts'),
      server: { middlewareMode: true, hmr: false },
      appType: 'spa',
    });
    app.use('/v2', (req: Request, res: Response, next: NextFunction) => {
      req.url = '/v2' + (req.url === '/' ? '/' : req.url);
      vite.middlewares(req, res, next);
    });
  } else {
    app.use('/v2', express.static(web2DistDir));
    app.get(/^\/v2\/.*$/, (_req: Request, res: Response) => {
      res.sendFile(path.join(web2DistDir, 'index.html'));
    });
  }

  // Global error handler returning FastAPI-compatible { detail } JSON
  app.use((err: unknown, _req: Request, res: Response, _next: NextFunction) => {
    if (err instanceof HttpError) {
      return res.status(err.status).json({ detail: err.detailObj ?? err.message });
    }
    const message = err instanceof Error ? err.message : 'Internal server error';
    return res.status(500).json({ detail: message });
  });

  // HTTP + WebSocket server multiplexed on port 3000
  const server = http.createServer(app);
  const wss = new WebSocketServer({ server, path: '/ws/v1' });

  wss.on('connection', (ws: WebSocket, req: http.IncomingMessage) => {
    const url = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`);
    const token = url.searchParams.get('token') || '';
    const member = resolveActorFromToken(token);
    if (!member) {
      ws.close(1008);
      return;
    }

    let cursor = 0;
    ws.send(
      JSON.stringify({
        type: 'connected',
        at: now(),
        delivery: 'best-effort; use inbox cursor for recovery',
      })
    );

    const timer = setInterval(() => {
      if (ws.readyState !== ws.OPEN) return;
      const pending = messages
        .filter((m) => m.recipient_member_id === member.id && m.status === 'PENDING' && m.seq > cursor)
        .sort((x, y) => x.seq - y.seq)
        .slice(0, 100);
      const stamp = now();
      for (const r of pending) {
        ws.send(JSON.stringify({ type: 'notification', message: r }));
        cursor = Math.max(cursor, r.seq);
        r.attempts += 1;
        r.last_attempt_at = stamp;
      }
    }, 3000);

    ws.on('close', () => clearInterval(timer));
  });

  server.listen(PORT, HOST, () => {
    console.log(`DAEP RC9 API server listening on http://${HOST}:${PORT}`);
  });
}

startServer().catch((err) => {
  console.error('Failed to start server:', err);
  process.exit(1);
});
