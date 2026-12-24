from fastapi import HTTPException, Header
import uuid
from app.api.agents.delegation_settlement import scope_lock, pending_at_close


def register_project_lifecycle_routes(app, conn, actor, require_member_actor, require_project_access,
    require_project_planning_access, is_admin, begin_serialized_write, event, now, ProjectIn,
    lifecycle_action_ctx):
    @app.post('/api/v1/projects')
    def create_project(b:ProjectIn,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')=='AGENT':
            raise HTTPException(403,'Human member identity required')
        if a.get('actor_type') != 'MEMBER':
            raise HTTPException(403,'Human member identity required')
        # Platform administrators may create a project in an explicitly selected tenant;
        # ordinary members may only create projects inside their own tenant. The client
        # supplied tenant_id is never trusted for ordinary members.
        tenant_id=a.get('tenant_id','tenant-default')
        if is_admin(a):
            tenant_id=b.tenant_id or tenant_id
        pid='prj_'+uuid.uuid4().hex[:12]
        stamp=now()
        with conn() as c:
            if not c.execute('SELECT 1 FROM tenants WHERE id=?',(tenant_id,)).fetchone(): raise HTTPException(422,'Tenant not found')
            c.execute('INSERT INTO projects(id,name,description,created_by,created_at,tenant_id) VALUES(?,?,?,?,?,?)',(pid,b.name,b.description,a['id'],stamp,tenant_id))
            # The creator becomes the first project Owner. Project membership is the
            # project-level authorization boundary; platform role does not leak into it.
            c.execute('INSERT INTO project_members(project_id,member_id,role,work_function,joined_at) VALUES(?,?,?,?,?)',(pid,a['id'],'owner','other',stamp))
            event(c,'project.created',a['id'],None,{'project_id':pid,'name':b.name},tenant_override=tenant_id)
        return {'id':pid,'name':b.name,'description':b.description,'tenant_id':tenant_id,'project_role':'owner'}

    @app.get('/api/v1/projects')
    def projects(authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        with conn() as c:
            if is_admin(a): rows=c.execute('SELECT * FROM projects ORDER BY created_at DESC')
            else: rows=c.execute('SELECT p.*,pm.role AS project_role,pm.work_function FROM projects p JOIN project_members pm ON pm.project_id=p.id WHERE pm.member_id=? AND p.tenant_id=? ORDER BY p.created_at DESC',(a['id'],a.get('tenant_id','tenant-default')))
            return [dict(x) for x in rows]

    @app.post('/api/v1/projects/{pid}/close')
    def close_project(pid:str,b:dict,authorization:str=Header(None)):
        a=actor(authorization); reason=str(b.get('reason','')).strip()
        if len(reason)<10: raise HTTPException(422,'Closure reason must be at least 10 characters')
        with conn() as c:
            begin_serialized_write(c)
            require_project_access(c,pid,a,write=True)
            scope_lock(c,pid,closing=True)
            require_project_access(c,pid,a,write=True)
            project=c.execute('SELECT status,tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
            if project['status']=='CLOSED': raise HTTPException(409,'Project is already closed')
            blockers=[]
            reqs=c.execute("SELECT id,title,status FROM requirements WHERE project_id=? AND status!='ACCEPTED'",(pid,)).fetchall()
            if reqs: blockers.append({'type':'requirements','ids':[x['id'] for x in reqs]})
            tasks=c.execute("""SELECT t.id,t.status FROM tasks t JOIN requirements r ON r.id=t.requirement_id
                               WHERE r.project_id=? AND t.status!='DONE'""",(pid,)).fetchall()
            if tasks: blockers.append({'type':'tasks','ids':[x['id'] for x in tasks]})
            packages=c.execute("SELECT id FROM task_work_packages WHERE project_id=? AND status='ACTIVE'",(pid,)).fetchall()
            if packages: blockers.append({'type':'active_work_packages','ids':[x['id'] for x in packages]})
            attention=c.execute("SELECT id FROM task_work_packages WHERE project_id=? AND status='ACTIVE' AND needs_attention=1",(pid,)).fetchall()
            if attention: blockers.append({'type':'exceptions','ids':[x['id'] for x in attention]})
            delegation_blocker=pending_at_close(c,pid,project['tenant_id'],a['id'],now(),event)
            if delegation_blocker: blockers.append(delegation_blocker)
            approvals=c.execute("SELECT id FROM project_approvals WHERE project_id=? AND status='PENDING'",(pid,)).fetchall()
            if approvals: blockers.append({'type':'pending_approvals','ids':[x['id'] for x in approvals]})
            if blockers: raise HTTPException(409,detail={'message':'Project cannot be closed until all delivery obligations are complete','blockers':blockers})
            stamp=now()
            updated=c.execute("UPDATE projects SET status='CLOSED' WHERE id=? AND status='ACTIVE'",(pid,)).rowcount
            if updated != 1: raise HTTPException(409,'Project closure state changed concurrently')
            current=c.execute('SELECT status,tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
            if not current or current['status']!='CLOSED': raise HTTPException(409,'Project closure was not persisted')
            event(c,'project.closed',a['id'],None,{'project_id':pid,'reason':reason},tenant_override=current['tenant_id'])
        return {'project_id':pid,'status':'CLOSED','closed_at':stamp,'reason':reason}
    

    @app.post('/api/v1/projects/{pid}/reopen')
    def reopen_project(pid:str,b:dict,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        reason=str(b.get('reason','')).strip()
        if len(reason)<10: raise HTTPException(422,'Reopen reason must be at least 10 characters')
        action_reset=lifecycle_action_ctx.set('REOPEN')
        try:
            with conn() as c:
                begin_serialized_write(c)
                require_project_access(c,pid,a)
                role=c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',(pid,a['id'])).fetchone()
                if not is_admin(a) and (not role or role['role']!='owner'):
                    raise HTTPException(403,'Project owner approval required')
                project=c.execute('SELECT status,tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
                if project['status']!='CLOSED': raise HTTPException(409,'Project is not closed')
                stamp=now()
                c.execute("UPDATE projects SET status='ACTIVE' WHERE id=? AND status='CLOSED'",(pid,))
                event(c,'project.reopened',a['id'],None,{'project_id':pid,'reason':reason},tenant_override=project['tenant_id'])
                return {'project_id':pid,'status':'ACTIVE','reopened_at':stamp,'reason':reason}
        finally:
            lifecycle_action_ctx.reset(action_reset)
    
