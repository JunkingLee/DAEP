from fastapi import Header, HTTPException

def register_bound_agent_identity_route(app, conn, actor, require_project_access):
    @app.get('/api/v1/projects/{pid}/bound-agent-identities')
    def list_project_bound_agent_identities(pid:str,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='MEMBER':
            raise HTTPException(403,'Member authentication required')
        with conn() as c:
            require_project_access(c,pid,a)
            project=c.execute("SELECT tenant_id,status FROM projects WHERE id=?",(pid,)).fetchone()
            if not project:
                raise HTTPException(404,'Project not found')
            rows=c.execute("""SELECT ag.id,ag.name,ag.description,ag.status,ag.owner_member_id,
                ag.tenant_id,ag.created_at,ag.updated_at,ag.last_seen_at
                FROM agents ag JOIN agent_project_bindings b
                  ON b.agent_id=ag.id AND b.project_id=? AND b.tenant_id=ag.tenant_id
                WHERE ag.tenant_id=? AND ag.status='ACTIVE' AND b.status='ACTIVE'
                ORDER BY ag.name,ag.id""",(pid,project['tenant_id'])).fetchall()
            return {'items':[dict(row) for row in rows]}
    
