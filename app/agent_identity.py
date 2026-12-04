import hashlib, secrets, uuid, json
from datetime import datetime, timezone
from fastapi import Header, HTTPException

def now(): return datetime.now(timezone.utc).isoformat()
from pydantic import BaseModel, Field

class AgentCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default='', max_length=2000)

class AgentUpdateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default='', max_length=2000)
    status: str = Field(default='ACTIVE', pattern='^(ACTIVE|DISABLED)$')

class AgentProjectBindingIn(BaseModel):
    project_id: str = Field(min_length=1, max_length=120)
    role: str = Field(default='member', pattern='^member$')
    work_function: str = Field(default='other', pattern='^(developer|tester|product|architect|other)$')

def ensure_agent_schema(conn):
    with conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS agents(
            id TEXT PRIMARY KEY,
            owner_member_id TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_seen_at TEXT,
            FOREIGN KEY(owner_member_id) REFERENCES members(id)
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_agents_owner ON agents(owner_member_id,status)""")
        c.execute("""CREATE TABLE IF NOT EXISTS agent_tokens(
            id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            token_hash TEXT UNIQUE NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            created_at TEXT NOT NULL,
            last_used_at TEXT,
            expires_at TEXT,
            revoked_at TEXT,
            FOREIGN KEY(agent_id) REFERENCES agents(id)
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_agent_tokens_agent ON agent_tokens(agent_id,status)""")
        c.execute("""CREATE TABLE IF NOT EXISTS agent_project_bindings(
            project_id TEXT NOT NULL,
            agent_id TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'member',
            work_function TEXT NOT NULL DEFAULT 'other',
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(project_id,agent_id),
            FOREIGN KEY(project_id) REFERENCES projects(id),
            FOREIGN KEY(agent_id) REFERENCES agents(id)
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS idx_agent_project_bindings_agent ON agent_project_bindings(agent_id,status)""")
        c.execute("""CREATE TABLE IF NOT EXISTS agent_task_assignments(
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            agent_id TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            assigned_by_member_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ASSIGNED',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            accepted_at TEXT,
            completed_at TEXT,
            revoked_at TEXT,
            FOREIGN KEY(task_id) REFERENCES tasks(id),
            FOREIGN KEY(project_id) REFERENCES projects(id),
            FOREIGN KEY(agent_id) REFERENCES agents(id),
            FOREIGN KEY(assigned_by_member_id) REFERENCES members(id)
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_agent_task_assignments_agent ON agent_task_assignments(agent_id,status,created_at)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_agent_task_assignments_task ON agent_task_assignments(task_id,status)")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_agent_task_assignments_active ON agent_task_assignments(task_id,agent_id) WHERE status IN ('ASSIGNED','ACCEPTED')")
    from app.agent_collaboration_schema import ensure_agent_collaboration_schema
    ensure_agent_collaboration_schema(conn)

def _token():
    return 'daep_at_' + secrets.token_urlsafe(36)

def _hash(raw):
    return hashlib.sha256(raw.encode()).hexdigest()

def _require_member_actor(a):
    if a.get('actor_type') != 'MEMBER':
        raise HTTPException(403,'Human Member authentication required for Agent management')

def _agent_owner(c, agent_id, a, is_admin):
    _require_member_actor(a)
    row=c.execute("SELECT * FROM agents WHERE id=? AND tenant_id=?",(agent_id,a.get('tenant_id','tenant-default'))).fetchone()
    if not row: raise HTTPException(404,'Agent not found')
    if not is_admin(a) and row['owner_member_id'] != a['id']:
        raise HTTPException(403,'Agent owner permission required')
    return row

def _issue(c, agent_id, timestamp, tenant_id):
    raw=_token()
    c.execute("UPDATE agent_tokens SET status='REVOKED',revoked_at=? WHERE agent_id=? AND status='ACTIVE'",(timestamp,agent_id))
    tid='agtok_'+uuid.uuid4().hex
    c.execute("INSERT INTO agent_tokens(id,agent_id,tenant_id,token_hash,status,created_at) VALUES(?,?,?,?,?,?)",(tid,agent_id,tenant_id,_hash(raw),'ACTIVE',timestamp))
    return raw,tid

def authenticate_agent_token(conn, raw_token):
    if not raw_token or not raw_token.startswith('daep_at_'):
        raise HTTPException(401,'Invalid Agent token')

    # Agent credentials live behind tenant RLS in PostgreSQL. Resolve the
    # credential through a narrowly scoped SECURITY DEFINER function, just as
    # member credentials do; never rely on an empty-tenant RLS bypass.
    try:
        from app.main import (
            DATABASE_URL, _auth_lookup_ctx, _tenant_ctx, _member_ctx,
            _agent_ctx, _admin_ctx,
        )
        is_postgres=DATABASE_URL.startswith(('postgresql://','postgres://'))
        lookup_reset=_auth_lookup_ctx.set(True)
    except Exception:
        is_postgres=False
        lookup_reset=None

    try:
        with conn() as c:
            if is_postgres:
                row=c.execute(
                    "SELECT * FROM daep_authenticate_agent_token(?,?)",
                    (_hash(raw_token),now())
                ).fetchone()
            else:
                row=c.execute("""SELECT t.id token_id,t.agent_id,a.owner_member_id,a.tenant_id,
                                        a.status agent_status,t.status token_status,t.expires_at
                                 FROM agent_tokens t JOIN agents a ON a.id=t.agent_id
                                 WHERE t.token_hash=?""",(_hash(raw_token),)).fetchone()
    finally:
        if lookup_reset is not None:
            _auth_lookup_ctx.reset(lookup_reset)

    if not row or row['token_status']!='ACTIVE' or row['agent_status']!='ACTIVE':
        raise HTTPException(401,'Invalid or revoked Agent token')
    if row['expires_at'] and row['expires_at'] <= now():
        raise HTTPException(401,'Agent token expired')

    # Subsequent reads/writes must run under the resolved Agent tenant. This
    # is also required by the direct MCP context endpoint, which does not call
    # the general member/Agent actor resolver first.
    resets=[]
    if '_tenant_ctx' in locals():
        resets=[
            (_tenant_ctx,_tenant_ctx.set(row['tenant_id'])),
            (_member_ctx,_member_ctx.set(row['owner_member_id'])),
            (_agent_ctx,_agent_ctx.set(row['agent_id'])),
            (_admin_ctx,_admin_ctx.set(False)),
        ]
    try:
        stamp=now()
        with conn() as c:
            c.execute("UPDATE agent_tokens SET last_used_at=? WHERE id=?",(stamp,row['token_id']))
            c.execute("UPDATE agents SET last_seen_at=?,updated_at=? WHERE id=?",
                      (stamp,stamp,row['agent_id']))
    finally:
        for variable,token in reversed(resets):
            variable.reset(token)
    return dict(row)

def register_agent_routes(app, conn, actor, is_admin, require_project_access, event, now):

    @app.get('/api/v1/agents')
    def list_agents(authorization: str = Header(default='')):
        a=actor(authorization)
        _require_member_actor(a)
        with conn() as c:
            if is_admin(a):
                rows=c.execute("SELECT id,name,description,status,owner_member_id,created_at,updated_at,last_seen_at FROM agents WHERE tenant_id=? ORDER BY created_at DESC",(a.get('tenant_id','tenant-default'),)).fetchall()
            else:
                rows=c.execute("SELECT id,name,description,status,owner_member_id,created_at,updated_at,last_seen_at FROM agents WHERE tenant_id=? AND owner_member_id=? ORDER BY created_at DESC",(a.get('tenant_id','tenant-default'),a['id'])).fetchall()
            out=[]
            for r in rows:
                b=c.execute("""SELECT b.project_id,p.name project_name,b.role,b.work_function,b.status
                               FROM agent_project_bindings b JOIN projects p ON p.id=b.project_id
                               WHERE b.agent_id=? ORDER BY p.name""",(r['id'],)).fetchall()
                out.append({**dict(r),'projects':[dict(x) for x in b]})
            return out

    @app.post('/api/v1/agents')
    def create_agent(body: AgentCreateIn, authorization: str = Header(default='')):
        a=actor(authorization)
        _require_member_actor(a)
        aid='agt_'+uuid.uuid4().hex[:16]
        ts=now()
        with conn() as c:
            c.execute("INSERT INTO agents(id,owner_member_id,tenant_id,name,description,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                      (aid,a['id'],a.get('tenant_id','tenant-default'),body.name,body.description,'ACTIVE',ts,ts))
            raw,token_id=_issue(c,aid,ts,a.get('tenant_id','tenant-default'))
            event(c,'agent.created',a['id'],None,{'agent_id':aid,'name':body.name})
            event(c,'agent.token.issued',a['id'],None,{'agent_id':aid,'token_id':token_id})
            return {'agent':dict(c.execute("SELECT id,name,description,status,owner_member_id,created_at,updated_at,last_seen_at FROM agents WHERE id=?",(aid,)).fetchone()),'token':raw,'token_id':token_id,'token_once':True}

    @app.get('/api/v1/agents/{agent_id}')
    def get_agent(agent_id: str, authorization: str = Header(default='')):
        a=actor(authorization)
        with conn() as c:
            r=_agent_owner(c,agent_id,a,is_admin)
            b=c.execute("""SELECT b.project_id,p.name project_name,b.role,b.work_function,b.status
                           FROM agent_project_bindings b JOIN projects p ON p.id=b.project_id
                           WHERE b.agent_id=? ORDER BY p.name""",(agent_id,)).fetchall()
            t=c.execute("SELECT id,status,created_at,last_used_at,expires_at,revoked_at FROM agent_tokens WHERE agent_id=? ORDER BY created_at DESC",(agent_id,)).fetchall()
            task_grants=c.execute("""SELECT id,task_id,human_assignee_member_id,authorized_by_member_id,scope_json,status,
                                            created_at,updated_at,expires_at,accepted_at,revoked_at,completed_at,
                                            revoked_by_member_id,revoke_reason,last_activity_at
                                     FROM agent_task_grants
                                     WHERE agent_id=?
                                     ORDER BY created_at DESC""",(agent_id,)).fetchall()
            collaboration_grants=c.execute("""SELECT id,task_id,session_id,owner_member_id,authorized_by_member_id,
                                                     scopes_json,resource_scope_json,status,created_at,updated_at,
                                                     expires_at,accepted_at,revoked_at,revoked_by_member_id,revoke_reason
                                              FROM agent_collaboration_grants
                                              WHERE agent_id=?
                                              ORDER BY created_at DESC""",(agent_id,)).fetchall()
            return {**dict(r),'projects':[dict(x) for x in b],'tokens':[dict(x) for x in t],
                    'task_grants':[dict(x) for x in task_grants],
                    'collaboration_grants':[dict(x) for x in collaboration_grants]}

    @app.patch('/api/v1/agents/{agent_id}')
    def update_agent(agent_id: str, body: AgentUpdateIn, authorization: str = Header(default='')):
        a=actor(authorization)
        from app.main import begin_serialized_write, _lock_agent_policy_task, DATABASE_URL
        with conn() as c:
            begin_serialized_write(c)
            r=_agent_owner(c,agent_id,a,is_admin)
            stamp=now()
            if body.status=='DISABLED':
                task_ids=[x['task_id'] for x in c.execute("""SELECT task_id FROM agent_task_grants
                    WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')
                    UNION SELECT task_id FROM agent_collaboration_grants
                    WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')
                    ORDER BY task_id""",(agent_id,agent_id)).fetchall()]
                for task_id in task_ids:
                    _lock_agent_policy_task(c,task_id)
            c.execute("UPDATE agents SET name=?,description=?,status=?,updated_at=? WHERE id=?",(body.name,body.description,body.status,stamp,agent_id))
            revoked_assignment_count=0
            if body.status=='DISABLED':
                c.execute("UPDATE agent_tokens SET status='REVOKED',revoked_at=? WHERE agent_id=? AND status='ACTIVE'",(stamp,agent_id))
                assignments=c.execute("""SELECT id,task_id FROM agent_task_assignments
                    WHERE agent_id=? AND status IN ('ASSIGNED','ACCEPTED')""",(agent_id,)).fetchall()
                for assignment in assignments:
                    c.execute("""UPDATE agent_task_assignments SET status='REVOKED',revoked_at=?,updated_at=?
                        WHERE id=? AND status IN ('ASSIGNED','ACCEPTED')""",(stamp,stamp,assignment['id']))
                    event(c,'task.agent_assignment_revoked',a['id'],assignment['task_id'],{
                        'assignment_id':assignment['id'],'agent_id':agent_id,
                        'reason':'Agent identity disabled'})
                revoked_assignment_count=len(assignments)
                grants=c.execute("""SELECT id,task_id FROM agent_task_grants
                    WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')""",(agent_id,)).fetchall()
                for grant in grants:
                    c.execute("""UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=?,
                        revoked_by_member_id=?,revoke_reason='Agent identity disabled'
                        WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                        (stamp,stamp,a['id'],grant['id']))
                    event(c,'agent.task_grant.revoked',a['id'],grant['task_id'],{
                        'grant_id':grant['id'],'agent_id':agent_id,'reason':'Agent identity disabled'})
                revoked_grant_count=len(grants)
                collaboration_grants=c.execute("""SELECT id,task_id,session_id FROM agent_collaboration_grants
                    WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')""",(agent_id,)).fetchall()
                for grant in collaboration_grants:
                    c.execute("""UPDATE agent_collaboration_grants SET status='REVOKED',revoked_at=?,
                        updated_at=?,revoked_by_member_id=?,revoke_reason='Agent identity disabled'
                        WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                        (stamp,stamp,a['id'],grant['id']))
                    event(c,'agent.collaboration_grant.revoked',a['id'],grant['task_id'],{
                        'grant_id':grant['id'],'session_id':grant['session_id'],'agent_id':agent_id,
                        'reason':'Agent identity disabled'})
                revoked_collaboration_grant_count=len(collaboration_grants)
            else:
                revoked_grant_count=0
                revoked_collaboration_grant_count=0
            event(c,'agent.updated',a['id'],None,{'agent_id':agent_id,'status':body.status,
                'revoked_assignment_count':revoked_assignment_count,
                'revoked_grant_count':revoked_grant_count,
                'revoked_collaboration_grant_count':revoked_collaboration_grant_count})
            return dict(c.execute("SELECT id,name,description,status,owner_member_id,created_at,updated_at,last_seen_at FROM agents WHERE id=?",(agent_id,)).fetchone())

    @app.post('/api/v1/agents/{agent_id}/tokens/rotate')
    def rotate_agent_token(agent_id: str, authorization: str = Header(default='')):
        a=actor(authorization)
        with conn() as c:
            r=_agent_owner(c,agent_id,a,is_admin)
            raw,token_id=_issue(c,agent_id,now(),r['tenant_id'])
            event(c,'agent.token.rotated',a['id'],None,{'agent_id':agent_id,'token_id':token_id})
            return {'agent_id':agent_id,'token':raw,'token_id':token_id,'token_once':True}

    @app.post('/api/v1/agents/{agent_id}/tokens/revoke')
    def revoke_agent_token(agent_id: str, authorization: str = Header(default='')):
        a=actor(authorization)
        from app.main import begin_serialized_write, _lock_agent_policy_task
        with conn() as c:
            begin_serialized_write(c)
            _agent_owner(c,agent_id,a,is_admin)
            task_ids=[x['task_id'] for x in c.execute("""SELECT DISTINCT task_id FROM agent_task_grants
                WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED') ORDER BY task_id""",(agent_id,)).fetchall()]
            for task_id in task_ids:
                _lock_agent_policy_task(c,task_id)
            ts=now()
            c.execute("UPDATE agent_tokens SET status='REVOKED',revoked_at=? WHERE agent_id=? AND status='ACTIVE'",(ts,agent_id))
            grants=c.execute("""SELECT id,task_id FROM agent_task_grants
                WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')""",(agent_id,)).fetchall()
            for grant in grants:
                c.execute("""UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=?,
                    revoked_by_member_id=?,revoke_reason='Agent token revoked'
                    WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                    (ts,ts,a['id'],grant['id']))
                event(c,'agent.task_grant.revoked',a['id'],grant['task_id'],{
                    'grant_id':grant['id'],'agent_id':agent_id,'reason':'Agent token revoked'})

            assignments=c.execute("""SELECT id,task_id,project_id FROM agent_task_assignments
                WHERE agent_id=? AND status IN ('ASSIGNED','ACCEPTED')""",(agent_id,)).fetchall()
            for assignment in assignments:
                c.execute("""UPDATE agent_task_assignments SET status='REVOKED',revoked_at=?,updated_at=?
                    WHERE id=? AND status IN ('ASSIGNED','ACCEPTED')""",(ts,ts,assignment['id']))
                event(c,'task.agent_assignment_revoked',a['id'],assignment['task_id'],{
                    'assignment_id':assignment['id'],'agent_id':agent_id,
                    'reason':'Agent token explicitly revoked'})
            event(c,'agent.token.revoked',a['id'],None,{'agent_id':agent_id,
                'revoked_assignment_count':len(assignments),'revoked_grant_count':len(grants)})
            return {'agent_id':agent_id,'status':'REVOKED',
                'revoked_assignment_count':len(assignments),'revoked_grant_count':len(grants)}

    @app.post('/api/v1/agents/{agent_id}/projects')
    def bind_agent(agent_id: str, body: AgentProjectBindingIn, authorization: str = Header(default='')):
        a=actor(authorization)
        if body.role!='member':
            raise HTTPException(422,'Agent project role must be member; governance roles are reserved for human users')
        with conn() as c:
            project=c.execute("SELECT tenant_id,status FROM projects WHERE id=?",(body.project_id,)).fetchone()
            if not project: raise HTTPException(404,'Project not found')
            if project['tenant_id'] != a.get('tenant_id','tenant-default'): raise HTTPException(403,'Tenant isolation violation')
            if project['status']=='CLOSED': raise HTTPException(409,'Project is closed')
            if not is_admin(a):
                prow=c.execute("SELECT role FROM project_members WHERE project_id=? AND member_id=?",(body.project_id,a['id'])).fetchone()
                if not prow or prow['role'] not in ('owner','manager'):
                    raise HTTPException(403,'Project manager role required')
            # Binding is the Agent owner's explicit consent to expose that
            # identity to a project. A project manager may assign an already
            # authorized Agent, but cannot bind another member's private Agent.
            r=_agent_owner(c,agent_id,a,is_admin)
            if r['tenant_id']!=project['tenant_id'] or r['status']!='ACTIVE':
                raise HTTPException(404,'Agent not found or inactive')
            ts=now()
            c.execute("""INSERT INTO agent_project_bindings(project_id,agent_id,tenant_id,role,work_function,status,created_at,updated_at)
                         VALUES(?,?,?,?,?,?,?,?)
                         ON CONFLICT(project_id,agent_id) DO UPDATE SET role=excluded.role,work_function=excluded.work_function,status='ACTIVE',updated_at=excluded.updated_at""",
                      (body.project_id,agent_id,project['tenant_id'],body.role,body.work_function,'ACTIVE',ts,ts))
            event(c,'agent.project.bound',a['id'],None,{'agent_id':agent_id,'project_id':body.project_id,'role':body.role,'work_function':body.work_function})
            return {'project_id':body.project_id,'agent_id':agent_id,'role':body.role,'work_function':body.work_function,'status':'ACTIVE'}

    @app.delete('/api/v1/agents/{agent_id}/projects/{project_id}')
    def unbind_agent(agent_id: str, project_id: str, authorization: str = Header(default='')):
        a=actor(authorization)
        _require_member_actor(a)
        from app.main import begin_serialized_write, _lock_agent_policy_task, DATABASE_URL
        with conn() as c:
            begin_serialized_write(c)
            project=c.execute("SELECT tenant_id,status FROM projects WHERE id=?",(project_id,)).fetchone()
            if not project: raise HTTPException(404,'Project not found')
            if project['tenant_id'] != a.get('tenant_id','tenant-default'): raise HTTPException(403,'Tenant isolation violation')
            if not is_admin(a):
                prow=c.execute("SELECT role FROM project_members WHERE project_id=? AND member_id=?",(project_id,a['id'])).fetchone()
                if not prow or prow['role'] not in ('owner','manager'): raise HTTPException(403,'Project manager role required')
            # Resolve the Agent inside the caller's tenant before touching
            # assignments. A project manager may unbind an Agent from their
            # project, but must never mutate grants for another tenant's Agent.
            agent=c.execute("SELECT id,tenant_id FROM agents WHERE id=? AND tenant_id=?",
                (agent_id,project['tenant_id'])).fetchone()
            if not agent:
                raise HTTPException(404,'Agent not found')
            # Serialize unbinding with new assignments by locking the binding
            # row first. Assignment creation takes this same lock before its
            # Task lock, so either it commits first and is revoked below, or
            # it observes the deleted binding and is rejected.
            binding_lock_sql="""SELECT agent_id FROM agent_project_bindings
                WHERE agent_id=? AND project_id=? AND tenant_id=?"""
            if DATABASE_URL.startswith(('postgresql://','postgres://')):
                binding_lock_sql += " FOR UPDATE"
            c.execute(binding_lock_sql,(agent_id,project_id,project['tenant_id'])).fetchone()
            affected_task_ids=[row['task_id'] for row in c.execute("""SELECT task_id FROM agent_task_assignments
                    WHERE agent_id=? AND project_id=? AND tenant_id=? AND status IN ('ASSIGNED','ACCEPTED')
                UNION SELECT task_id FROM agent_task_grants
                    WHERE agent_id=? AND project_id=? AND tenant_id=? AND status IN ('AUTHORIZED','ACCEPTED')
                UNION SELECT task_id FROM agent_collaboration_grants
                    WHERE agent_id=? AND project_id=? AND tenant_id=? AND status IN ('AUTHORIZED','ACCEPTED')
                ORDER BY task_id""",
                (agent_id,project_id,project['tenant_id'],agent_id,project_id,project['tenant_id'],
                 agent_id,project_id,project['tenant_id'])).fetchall()]
            for affected_task_id in affected_task_ids:
                _lock_agent_policy_task(c,affected_task_id)
            # Re-read after acquiring locks; grant acceptance/revocation may
            # have completed while this transaction was waiting.
            active_assignments=c.execute("""SELECT id,task_id FROM agent_task_assignments
                WHERE agent_id=? AND project_id=? AND tenant_id=? AND status IN ('ASSIGNED','ACCEPTED')""",
                (agent_id,project_id,project['tenant_id'])).fetchall()
            active_grants=c.execute("""SELECT id,task_id FROM agent_task_grants
                WHERE agent_id=? AND project_id=? AND tenant_id=?
                  AND status IN ('AUTHORIZED','ACCEPTED')""",
                (agent_id,project_id,project['tenant_id'])).fetchall()
            active_collaboration_grants=c.execute("""SELECT id,task_id,session_id FROM agent_collaboration_grants
                WHERE agent_id=? AND project_id=? AND tenant_id=?
                  AND status IN ('AUTHORIZED','ACCEPTED')""",
                (agent_id,project_id,project['tenant_id'])).fetchall()
            ts=now()
            for assignment in active_assignments:
                c.execute("""UPDATE agent_task_assignments
                    SET status='REVOKED',revoked_at=?,updated_at=?
                    WHERE id=? AND status IN ('ASSIGNED','ACCEPTED')""",
                    (ts,ts,assignment['id']))
                event(c,'task.agent_assignment_revoked',a['id'],assignment['task_id'],{
                    'assignment_id':assignment['id'],'agent_id':agent_id,
                    'reason':'Agent unbound from project'})
            for grant in active_grants:
                changed=c.execute("""UPDATE agent_task_grants
                    SET status='REVOKED',revoked_at=?,updated_at=?,revoked_by_member_id=?,
                        revoke_reason='Agent unbound from project'
                    WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                    (ts,ts,a['id'],grant['id'])).rowcount
                if changed:
                    event(c,'agent.task_grant.revoked',a['id'],grant['task_id'],{
                        'grant_id':grant['id'],'agent_id':agent_id,
                        'reason':'Agent unbound from project'})
            for grant in active_collaboration_grants:
                changed=c.execute("""UPDATE agent_collaboration_grants
                    SET status='REVOKED',revoked_at=?,updated_at=?,revoked_by_member_id=?,
                        revoke_reason='Agent unbound from project'
                    WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                    (ts,ts,a['id'],grant['id'])).rowcount
                if changed:
                    event(c,'agent.collaboration_grant.revoked',a['id'],grant['task_id'],{
                        'grant_id':grant['id'],'session_id':grant['session_id'],
                        'agent_id':agent_id,'reason':'Agent unbound from project'})
            c.execute("DELETE FROM agent_project_bindings WHERE agent_id=? AND project_id=? AND tenant_id=?",(agent_id,project_id,project['tenant_id']))
            event(c,'agent.project.unbound',a['id'],None,{'agent_id':agent_id,'project_id':project_id,
                'revoked_assignment_count':len(active_assignments),
                'revoked_execution_grant_count':len(active_grants),
                'revoked_collaboration_grant_count':len(active_collaboration_grants)})
            return {'status':'UNBOUND','revoked_assignment_count':len(active_assignments),
                'revoked_execution_grant_count':len(active_grants),
                'revoked_collaboration_grant_count':len(active_collaboration_grants)}

    @app.get('/api/v1/mcp/context')
    def mcp_context(authorization: str = Header(default='')):
        # Route through the common actor resolver so PostgreSQL tenant/member
        # context is established after the definer-based credential lookup.
        a=actor(authorization)
        if a.get('actor_type')!='AGENT':
            raise HTTPException(401,'Agent token required')
        with conn() as c:
            projects=c.execute("""SELECT b.project_id,p.name,b.role,b.work_function,p.status
                                  FROM agent_project_bindings b JOIN projects p ON p.id=b.project_id
                                  WHERE b.agent_id=? AND b.status='ACTIVE'""",(a['agent_id'],)).fetchall()
            return {'actor_type':'AGENT','agent_id':a['agent_id'],'owner_member_id':a['id'],'tenant_id':a['tenant_id'],'projects':[dict(x) for x in projects]}

    return ensure_agent_schema
