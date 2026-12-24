from datetime import datetime, timezone
import json, time, uuid
from fastapi import HTTPException, Header
from fastapi.responses import JSONResponse
from app.core.schemas import DelegationIn
from app.api.agents.delegation_reads import register_delegation_read_routes
from app.api.agents.delegation_settlement import scope_lock


def register_agent_assignment_routes(app, conn, actor, begin_serialized_write, task_project,
    require_project_access, is_admin, event, now, DATABASE_URL):
    @app.post('/api/v1/tasks/{task_id}/agent-assignments')
    def assign_task_to_agent(task_id:str, body:dict, authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')=='AGENT': raise HTTPException(403,'Only a project manager can assign an Agent')
        agent_id=str(body.get('agent_id','')).strip()
        if not agent_id: raise HTTPException(422,'agent_id is required')
        with conn() as c:
            begin_serialized_write(c)
            pid=task_project(c,task_id)
            if not pid: raise HTTPException(404,'Task not found')
            require_project_access(c,pid,a,write=True)
            if not is_admin(a):
                role=c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',(pid,a['id'])).fetchone()
                if not role or role['role'] not in ('owner','manager'): raise HTTPException(403,'Project manager role required')
            project=c.execute('SELECT tenant_id,status FROM projects WHERE id=?',(pid,)).fetchone()
            if project['status']=='CLOSED': raise HTTPException(409,'Project is closed')
            agent=c.execute("SELECT id,status FROM agents WHERE id=? AND tenant_id=?",(agent_id,project['tenant_id'])).fetchone()
            if not agent or agent['status']!='ACTIVE': raise HTTPException(404,'Active Agent not found in this tenant')
            # Lock the project binding before the Task row. Agent unbinding
            # takes the same lock order, preventing an assignment from being
            # committed after the binding has been removed.
            binding_lock_sql="""SELECT agent_id FROM agent_project_bindings
                WHERE project_id=? AND agent_id=? AND status='ACTIVE'"""
            if DATABASE_URL.startswith(('postgresql://','postgres://')):
                binding_lock_sql += " FOR UPDATE"
            binding=c.execute(binding_lock_sql,(pid,agent_id)).fetchone()
            if not binding: raise HTTPException(409,'Agent must be actively bound to this project before assignment')
            task_lock_sql='SELECT id FROM tasks WHERE id=?'
            if DATABASE_URL.startswith(('postgresql://','postgres://')):
                task_lock_sql += ' FOR UPDATE'
            c.execute(task_lock_sql,(task_id,))
            existing=c.execute("""SELECT id,agent_id,status FROM agent_task_assignments
                WHERE task_id=? AND status IN ('ASSIGNED','ACCEPTED')""",(task_id,)).fetchone()
            if existing:
                if existing['agent_id']==agent_id:
                    raise HTTPException(409,'Agent already has an active assignment for this task')
                raise HTTPException(409,detail={'message':'Task already has an active Agent assignment',
                    'assignment_id':existing['id'],'agent_id':existing['agent_id'],
                    'status':existing['status']})
            assignment_id='agta_'+uuid.uuid4().hex[:16]; stamp=now()
            c.execute("""INSERT INTO agent_task_assignments
                (id,task_id,project_id,agent_id,tenant_id,assigned_by_member_id,status,created_at,updated_at)
                VALUES(?,?,?,?,?,?,'ASSIGNED',?,?)""",
                (assignment_id,task_id,pid,agent_id,project['tenant_id'],a['id'],stamp,stamp))
            event(c,'task.agent_assigned',a['id'],task_id,{'assignment_id':assignment_id,'agent_id':agent_id,'project_id':pid},tenant_override=project['tenant_id'])
            return {'id':assignment_id,'task_id':task_id,'project_id':pid,'agent_id':agent_id,'status':'ASSIGNED','created_at':stamp}
    

    @app.get('/api/v1/tasks/{task_id}/agent-assignments')
    def list_task_agent_assignments(task_id:str, authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            pid=task_project(c,task_id)
            if not pid: raise HTTPException(404,'Task not found')
            require_project_access(c,pid,a)
            rows=c.execute("""SELECT x.id,x.task_id,x.project_id,x.agent_id,g.name agent_name,x.status,
                x.assigned_by_member_id,x.created_at,x.updated_at,x.accepted_at,x.revoked_at
                FROM agent_task_assignments x JOIN agents g ON g.id=x.agent_id
                WHERE x.task_id=? ORDER BY x.created_at DESC""",(task_id,)).fetchall()
            return {'task_id':task_id,'items':[dict(x) for x in rows]}
    

    @app.post('/api/v1/agent-assignments/{assignment_id}/revoke')
    def revoke_agent_task_assignment(assignment_id:str, body:dict=None, authorization:str=Header(None)):
        a=actor(authorization); reason=str((body or {}).get('reason','')).strip()
        with conn() as c:
            begin_serialized_write(c)
            row=c.execute('SELECT * FROM agent_task_assignments WHERE id=?',(assignment_id,)).fetchone()
            if not row: raise HTTPException(404,'Agent task assignment not found')
            require_project_access(c,row['project_id'],a,write=True)
            if a.get('actor_type')=='AGENT': raise HTTPException(403,'Agent cannot revoke its own assignment')
            if not is_admin(a):
                role=c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',(row['project_id'],a['id'])).fetchone()
                if not role or role['role'] not in ('owner','manager'): raise HTTPException(403,'Project manager role required')
            if row['status'] not in ('ASSIGNED','ACCEPTED'): raise HTTPException(409,'Assignment is not active')
            stamp=now()
            c.execute("UPDATE agent_task_assignments SET status='REVOKED',revoked_at=?,updated_at=? WHERE id=?",(stamp,stamp,assignment_id))
            event(c,'task.agent_assignment_revoked',a['id'],row['task_id'],{'assignment_id':assignment_id,'agent_id':row['agent_id'],'reason':reason})
            return {'id':assignment_id,'status':'REVOKED','revoked_at':stamp}
    

    @app.post('/api/v1/agent-assignments/{assignment_id}/accept')
    def accept_agent_task_assignment(assignment_id:str, authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='AGENT': raise HTTPException(403,'Agent Token required')
        with conn() as c:
            begin_serialized_write(c)
            row=c.execute('SELECT * FROM agent_task_assignments WHERE id=? AND agent_id=?',(assignment_id,a['agent_id'])).fetchone()
            if not row: raise HTTPException(404,'Assignment not found for this Agent')
            require_project_access(c,row['project_id'],a)
            project=c.execute('SELECT status FROM projects WHERE id=?',(row['project_id'],)).fetchone()
            if not project or project['status']=='CLOSED': raise HTTPException(409,'Project is closed or unavailable')
            if row['status']=='ACCEPTED': return {'id':assignment_id,'status':'ACCEPTED'}
            if row['status']!='ASSIGNED': raise HTTPException(409,'Assignment is no longer available')
            binding=c.execute("SELECT 1 FROM agent_project_bindings WHERE project_id=? AND agent_id=? AND status='ACTIVE'",(row['project_id'],a['agent_id'])).fetchone()
            if not binding: raise HTTPException(403,'Active project binding required')
            stamp=now()
            c.execute("UPDATE agent_task_assignments SET status='ACCEPTED',accepted_at=?,updated_at=? WHERE id=? AND status='ASSIGNED'",(stamp,stamp,assignment_id))
            event(c,'task.agent_assignment_accepted',a['id'],row['task_id'],{'assignment_id':assignment_id,'agent_id':a['agent_id']})
            return {'id':assignment_id,'status':'ACCEPTED','accepted_at':stamp}
    

    @app.post('/api/v1/agent-assignments/{assignment_id}/heartbeat')
    def heartbeat_agent_task_assignment(assignment_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='AGENT': raise HTTPException(403,'Agent Token required')
        with conn() as c:
            begin_serialized_write(c)
            row=c.execute("""SELECT * FROM agent_task_assignments
                WHERE id=? AND agent_id=?""",(assignment_id,a['agent_id'])).fetchone()
            if not row: raise HTTPException(404,'Assignment not found for this Agent')
            if row['status']!='ACCEPTED': raise HTTPException(409,'Only an accepted assignment can send a heartbeat')
            require_project_access(c,row['project_id'],a)
            project=c.execute("SELECT status FROM projects WHERE id=?",(row['project_id'],)).fetchone()
            if not project or project['status']!='ACTIVE':
                raise HTTPException(409,'Project is closed or unavailable')
            binding=c.execute("""SELECT 1 FROM agent_project_bindings
                WHERE project_id=? AND agent_id=? AND status='ACTIVE'""",
                (row['project_id'],a['agent_id'])).fetchone()
            if not binding: raise HTTPException(403,'Active project binding required')
            stamp=now()
            c.execute("""UPDATE agent_task_assignments SET updated_at=?
                WHERE id=? AND agent_id=? AND status='ACCEPTED'""",(stamp,assignment_id,a['agent_id']))
            return {'id':assignment_id,'status':'ACCEPTED','last_heartbeat_at':stamp}

    

    @app.post('/api/v1/agent-assignments/{assignment_id}/recover')
    def recover_stale_agent_task_assignment(assignment_id:str,body:dict,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')=='AGENT': raise HTTPException(403,'Only a project manager can recover an Agent assignment')
        reason=str(body.get('reason','')).strip()
        if not reason or len(reason)>1000:
            raise HTTPException(422,'A recovery reason (1-1000 chars) is required')
        try:
            stale_after=int(body.get('stale_after_minutes',30))
        except (TypeError,ValueError):
            raise HTTPException(422,'stale_after_minutes must be an integer')
        if stale_after<5 or stale_after>10080:
            raise HTTPException(422,'stale_after_minutes must be between 5 and 10080')
        with conn() as c:
            begin_serialized_write(c)
            row=c.execute('SELECT * FROM agent_task_assignments WHERE id=?',(assignment_id,)).fetchone()
            if not row: raise HTTPException(404,'Agent task assignment not found')
            require_project_access(c,row['project_id'],a,write=True)
            if not is_admin(a):
                role=c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',
                    (row['project_id'],a['id'])).fetchone()
                if not role or role['role'] not in ('owner','manager'):
                    raise HTTPException(403,'Project manager role required')
            if row['status'] not in ('ASSIGNED','ACCEPTED'):
                raise HTTPException(409,'Only an active assignment can be recovered')
            activity=row['updated_at'] or row['created_at']
            try:
                activity_dt=datetime.fromisoformat(activity.replace('Z','+00:00'))
                if activity_dt.tzinfo is None: activity_dt=activity_dt.replace(tzinfo=timezone.utc)
            except (TypeError,ValueError):
                raise HTTPException(409,'Assignment activity timestamp is invalid')
            age_seconds=(datetime.now(timezone.utc)-activity_dt.astimezone(timezone.utc)).total_seconds()
            if age_seconds<stale_after*60:
                raise HTTPException(409,'Agent assignment is not stale yet')
            stamp=now()
            c.execute("""UPDATE agent_task_assignments SET status='REVOKED',revoked_at=?,updated_at=?
                WHERE id=? AND status IN ('ASSIGNED','ACCEPTED')""",(stamp,stamp,assignment_id))
            event(c,'task.agent_assignment_recovered',a['id'],row['task_id'],{
                'assignment_id':assignment_id,'agent_id':row['agent_id'],
                'previous_status':row['status'],'stale_after_minutes':stale_after,
                'inactive_seconds':int(age_seconds),'reason':reason})
            return {'id':assignment_id,'status':'REVOKED','recovered':True,
                'previous_status':row['status'],'inactive_seconds':int(age_seconds),'revoked_at':stamp}




def register_delegation_routes(app, conn, actor, require_member_actor, require_task_access,
    require_project_access, task_project, begin_serialized_write, event, now, DATABASE_URL):
    register_delegation_read_routes(app, conn, actor, require_member_actor, require_project_access, now)
    @app.post('/api/v1/tasks/{tid}/delegations')
    def create_task_delegation(tid:str,b:DelegationIn,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        with conn() as c:
            # Authorize access to the Task before returning request-validation details;
            # otherwise cross-tenant callers can probe business rules on hidden Tasks.
            require_task_access(c,tid,a,assigned_only=True)
            if b.recipient_member_id == a['id']: raise HTTPException(400,'A task cannot be delegated to yourself')
            agent_name=b.agent_name.strip()
            if not agent_name: raise HTTPException(422,'agent_name must not be blank')
            did='dlg_'+uuid.uuid4().hex
            pid=task_project(c,tid)
            scope_lock(c, pid, closing=False)
            # Recheck after waiting for the exclusive project closure lock.
            require_task_access(c,tid,a,assigned_only=True)
            project=c.execute('SELECT tenant_id,status FROM projects WHERE id=?',(pid,)).fetchone()
            if not project or project['status']!='ACTIVE':
                raise HTTPException(409,'Project is closed or unavailable')
            recipient=c.execute('SELECT tenant_id FROM members WHERE id=?',(b.recipient_member_id,)).fetchone()
            if not recipient or recipient['tenant_id'] != project['tenant_id']: raise HTTPException(404,'Recipient not found in this tenant')
            if not c.execute('SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',(pid,b.recipient_member_id)).fetchone(): raise HTTPException(400,'Recipient is not a project member')
            agent=c.execute("SELECT id,status,last_seen FROM project_agents WHERE project_id=? AND member_id=? AND agent_name=?",(pid,b.recipient_member_id,agent_name)).fetchone()
            if not agent: raise HTTPException(404,'Recipient Agent is not registered in this project')
            if agent['status']=='OFFLINE' or agent['last_seen'] < datetime.fromtimestamp(time.time()-120,timezone.utc).isoformat():
                raise HTTPException(409,'Recipient Agent presence is offline or stale')
            stamp=now(); expiry=datetime.fromtimestamp(time.time()+b.expires_in_seconds,timezone.utc).isoformat()
            mid='msg_'+uuid.uuid4().hex[:12]
            title='Task delegation offer: '+tid
            content=json.dumps({'delegation_id':did,'task_id':tid,'agent_name':agent_name,'reason':b.reason,'expires_at':expiry},ensure_ascii=False)
            c.execute("INSERT INTO task_delegations(id,task_id,project_id,tenant_id,requester_member_id,recipient_member_id,agent_name,reason,status,message_id,expires_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(did,tid,pid,project['tenant_id'],a['id'],b.recipient_member_id,agent_name,b.reason,'PENDING',mid,expiry,stamp,stamp))
            c.execute("INSERT INTO messages(id,recipient_member_id,tenant_id,task_id,message_type,title,content,priority,status,created_at,acked_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(mid,b.recipient_member_id,project['tenant_id'],tid,'TASK_DELEGATION',title,content,'HIGH','PENDING',stamp,None))
            payload={'message_id':mid,'recipient_member_id':b.recipient_member_id,'project_id':pid,'task_id':tid,'message_type':'TASK_DELEGATION','title':title,'content':content,'priority':'HIGH'}
            c.execute('INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)',('obx_'+uuid.uuid4().hex,'message.created',json.dumps(payload), 'PENDING',0,stamp,stamp,project['tenant_id']))
            event(c,'task.delegation.offered',a['id'],tid,{'delegation_id':did,'recipient_member_id':b.recipient_member_id,'agent_name':agent_name})
        return {'id':did,'task_id':tid,'recipient_member_id':b.recipient_member_id,'agent_name':agent_name,'status':'PENDING','expires_at':expiry,'message_id':mid}
    

    @app.post('/api/v1/delegations/{did}/respond')
    def respond_task_delegation(did:str,b:dict,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        decision=b.get('decision')
        if decision not in ('ACCEPT','REJECT'): raise HTTPException(422,'decision must be ACCEPT or REJECT')
        with conn() as c:
            begin_serialized_write(c)
            preliminary=c.execute('SELECT project_id,recipient_member_id FROM task_delegations WHERE id=?',(did,)).fetchone()
            if not preliminary or preliminary['recipient_member_id'] != a['id']:
                raise HTTPException(404,'Delegation not found')
            require_project_access(c,preliminary['project_id'],a)
            scope_lock(c, preliminary['project_id'], closing=False)
            if DATABASE_URL.startswith(('postgresql://','postgres://')):
                row=c.execute('SELECT * FROM task_delegations WHERE id=? FOR UPDATE',(did,)).fetchone()
            else:
                row=c.execute('SELECT * FROM task_delegations WHERE id=?',(did,)).fetchone()
            if not row or row['recipient_member_id'] != a['id']: raise HTTPException(404,'Delegation not found')
            # Re-check the live project membership/tenant scope at response time so a
            # stale or legacy delegation cannot grant a cross-project assignment.
            require_project_access(c,row['project_id'],a)
            task_pid=task_project(c,row['task_id'])
            if task_pid != row['project_id']: raise HTTPException(409,'Delegation project scope is invalid')
            if row['status'] != 'PENDING': raise HTTPException(409,'Delegation is no longer pending')
            if row['expires_at'] <= now():
                stamp=now()
                cur=c.execute("UPDATE task_delegations SET status='EXPIRED',updated_at=? WHERE id=? AND status='PENDING'",(stamp,did))
                if cur.rowcount:
                    event(c,'task.delegation.expired',a['id'],row['task_id'],{'delegation_id':did})
                return JSONResponse(status_code=410,content={'detail':'Delegation offer has expired','status':'EXPIRED'})
            if decision=='ACCEPT':
                c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(row['task_id'],a['id']))
                c.execute('INSERT INTO project_members(project_id,member_id,role,joined_at) VALUES(?,?,?,?) ON CONFLICT(project_id,member_id) DO NOTHING',(row['project_id'],a['id'],'member',now()))
                status='ACCEPTED'
            else: status='REJECTED'
            stamp=now()
            cur=c.execute('UPDATE task_delegations SET status=?,responded_at=?,updated_at=? WHERE id=? AND status=\'PENDING\'',(status,stamp,stamp,did))
            if cur.rowcount != 1:
                raise HTTPException(409,'Delegation response raced with another decision')
            event(c,'task.delegation.'+status.lower(),a['id'],row['task_id'],{'delegation_id':did,'agent_name':row['agent_name']})
            return {'id':did,'task_id':row['task_id'],'status':status,'responded_at':stamp}
    

    @app.get('/api/v1/tasks/{tid}/delegations')
    def list_task_delegations(tid:str,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        with conn() as c:
            require_task_access(c,tid,a)
            scope_lock(c, task_project(c,tid), closing=False)
            rows=c.execute('SELECT * FROM task_delegations WHERE task_id=? ORDER BY created_at DESC',(tid,)).fetchall()
            result=[]
            for raw in sorted(rows,key=lambda x:x["id"]):
                row=dict(raw)
                if row['status']=='PENDING' and row['expires_at'] <= now():
                    stamp=now()
                    cur=c.execute("UPDATE task_delegations SET status='EXPIRED',updated_at=? WHERE id=? AND status='PENDING'",(stamp,row['id']))
                    if cur.rowcount:
                        event(c,'task.delegation.expired',a['id'],tid,{'delegation_id':row['id']})
                    row['status']='EXPIRED'
                result.append(row)
            ordering={row["id"]:i for i,row in enumerate(rows)}
            return sorted(result,key=lambda item:ordering[item["id"]])
    

    @app.get('/api/v1/projects/{pid}/delegations')
    def project_delegations(pid:str,limit:int=100,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        limit=max(1,min(limit,500))
        with conn() as c:
            require_project_access(c,pid,a)
            scope_lock(c,pid,closing=False)
            rows=c.execute("""SELECT d.*,rq.name AS requester_name,rc.name AS recipient_name,t.title AS task_title
                FROM task_delegations d
                JOIN members rq ON rq.id=d.requester_member_id
                JOIN members rc ON rc.id=d.recipient_member_id
                JOIN tasks t ON t.id=d.task_id
                WHERE d.project_id=? ORDER BY d.created_at DESC LIMIT ?""",(pid,limit)).fetchall()
            items=[]
            for raw in sorted(rows,key=lambda x:x["id"]):
                row=dict(raw)
                if row['status']=='PENDING' and row['expires_at'] <= now():
                    stamp=now()
                    cur=c.execute("UPDATE task_delegations SET status='EXPIRED',updated_at=? WHERE id=? AND status='PENDING'",(stamp,row['id']))
                    if cur.rowcount:
                        event(c,'task.delegation.expired',a['id'],row['task_id'],{'delegation_id':row['id']})
                    row['status']='EXPIRED'
                items.append(row)
            ordering={row['id']:i for i,row in enumerate(rows)}
            return {'project_id':pid,'count':len(items),'items':sorted(items,key=lambda item:ordering[item['id']])}

