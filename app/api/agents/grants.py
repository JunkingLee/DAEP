"""HTTP routes for Agent task grants and execution policies."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import Header, HTTPException

def register_agent_grant_routes(
    app, conn, actor, event, begin_serialized_write, require_project_access,
    DATABASE_URL, now, services,
):
    """Register Member and Agent grant endpoints using injected services."""
    AGENT_TASK_GRANT_SCOPES = services["AGENT_TASK_GRANT_SCOPES"]
    require_agent_task_grant = services["require_agent_task_grant"]
    _grant_effective_status = services["_grant_effective_status"]
    _grant_task_context = services["_grant_task_context"]
    _lock_agent_policy_task = services["_lock_agent_policy_task"]
    _lock_member_agent_grants = services["_lock_member_agent_grants"]
    _ensure_agent_task_policy = services["_ensure_agent_task_policy"]
    _active_agent_grants = services["_active_agent_grants"]
    _close_task_agent_grants = services["_close_task_agent_grants"]
    _revoke_task_agent_grants_for_assignee_change = services["_revoke_task_agent_grants_for_assignee_change"]
    _agent_policy_payload = services["_agent_policy_payload"]
    @app.get('/api/v1/tasks/{task_id}/agent-execution-policy')
    def get_agent_task_execution_policy(task_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='MEMBER':
            raise HTTPException(403,'Member authentication required')
        with conn() as c:
            begin_serialized_write(c)
            _lock_member_agent_grants(c,a['id'])
            _lock_agent_policy_task(c,task_id)
            task=_grant_task_context(c,task_id,a)
            policy=_ensure_agent_task_policy(c,task,a['id'])
            return _agent_policy_payload(policy)

    @app.put('/api/v1/tasks/{task_id}/agent-execution-policy')
    def update_agent_task_execution_policy(task_id:str,body:dict,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='MEMBER':
            raise HTTPException(403,'Member authentication required')
        allow_multiple=body.get('allow_multiple_agents')
        max_agents=body.get('max_agents')
        if not isinstance(allow_multiple,bool):
            raise HTTPException(422,'allow_multiple_agents must be a boolean')
        if max_agents is not None and (isinstance(max_agents,bool) or not isinstance(max_agents,int) or max_agents<1):
            raise HTTPException(422,'max_agents must be null or a positive integer')
        if not allow_multiple and max_agents not in (None,1):
            raise HTTPException(422,'max_agents must be null or 1 when multiple Agents are disabled')
        with conn() as c:
            begin_serialized_write(c)
            _lock_member_agent_grants(c,a['id'])
            member=c.execute("SELECT password_status FROM members WHERE id=?",(a['id'],)).fetchone()
            if not member or member['password_status']!='ACTIVE':
                raise HTTPException(403,'Active Member account required')
            _lock_agent_policy_task(c,task_id)
            task=_grant_task_context(c,task_id,a)
            policy=_ensure_agent_task_policy(c,task,a['id'],allow_takeover=True)
            stamp=now()
            active=_active_agent_grants(c,task_id,stamp)
            effective_limit=1 if not allow_multiple else max_agents
            if effective_limit is not None and len(active)>effective_limit:
                raise HTTPException(409,'The new Agent execution policy is below the number of active grants')
            c.execute("""UPDATE agent_task_execution_policies
                SET allow_multiple_agents=?,max_agents=?,policy_version=policy_version+1,updated_at=?
                WHERE id=? AND task_id=? AND responsible_member_id=?""",
                (allow_multiple,max_agents,stamp,policy['id'],task_id,a['id']))
            updated=c.execute("""SELECT id,tenant_id,project_id,task_id,responsible_member_id,
                allow_multiple_agents,max_agents,collaboration_mode,policy_version,created_at,updated_at
                FROM agent_task_execution_policies WHERE id=?""",(policy['id'],)).fetchone()
            event(c,'agent.task_execution_policy.updated',a['id'],task_id,{
                'policy_id':policy['id'],'allow_multiple_agents':allow_multiple,
                'max_agents':max_agents,'policy_version':updated['policy_version']},
                tenant_override=task['project_tenant_id'])
            return _agent_policy_payload(updated)

    @app.post('/api/v1/tasks/{task_id}/agent-grants')
    def create_agent_task_grant(task_id:str, body:dict, authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type') != 'MEMBER':
            raise HTTPException(403,'Member authentication required to authorize an Agent')
        agent_id=str(body.get('agent_id','')).strip()
        if not agent_id or len(agent_id)>120:
            raise HTTPException(422,'agent_id is required')
        permanent=body.get('permanent',False)
        if not isinstance(permanent,bool):
            raise HTTPException(422,'permanent must be a boolean')
        days=body.get('expires_in_days',30)
        if not permanent and (isinstance(days,bool) or not isinstance(days,int) or days<1 or days>90):
            raise HTTPException(422,'expires_in_days must be an integer between 1 and 90')
        requested=body.get('requested_scope')
        if requested is None:
            requested=['task.read','task.progress.report','task.blocked.report','task.artifact.submit']
        if not isinstance(requested,list) or not requested or len(requested)>len(AGENT_TASK_GRANT_SCOPES):
            raise HTTPException(422,'requested_scope must be a non-empty list of allowed task actions')
        if any(not isinstance(x,str) for x in requested) or len(set(requested))!=len(requested) or not set(requested).issubset(AGENT_TASK_GRANT_SCOPES):
            raise HTTPException(422,'requested_scope contains unsupported or duplicate actions')
        with conn() as c:
            begin_serialized_write(c)
            # Resolve the task and Agent first, then lock both the task authorizer
            # and Agent owner in stable order before taking Agent/binding/Task locks.
            task=_grant_task_context(c,task_id,a)
            agent=c.execute("""SELECT id,name,status,owner_member_id,tenant_id
                FROM agents WHERE id=? AND tenant_id=?""",(agent_id,task['project_tenant_id'])).fetchone()
            if not agent or agent['status']!='ACTIVE':
                raise HTTPException(404,'Active Agent not found in this tenant')
            for member_id in sorted({a['id'],agent['owner_member_id']}):
                _lock_member_agent_grants(c,member_id)
            member=c.execute("SELECT password_status,tenant_id FROM members WHERE id=?",(a['id'],)).fetchone()
            owner=c.execute("SELECT password_status,tenant_id FROM members WHERE id=?",(agent['owner_member_id'],)).fetchone()
            if not member or member['password_status']!='ACTIVE' or member['tenant_id']!=task['project_tenant_id']:
                raise HTTPException(403,'Active task authorizer account required')
            if not owner or owner['password_status']!='ACTIVE' or owner['tenant_id']!=task['project_tenant_id']:
                raise HTTPException(403,'Active Agent owner account required')
            agent_lock_sql="""SELECT id,name,status,owner_member_id,tenant_id
                FROM agents WHERE id=? AND tenant_id=?"""
            agent_lock_sql += " FOR UPDATE"
            agent=c.execute(agent_lock_sql,(agent_id,task['project_tenant_id'])).fetchone()
            if not agent or agent['status']!='ACTIVE':
                raise HTTPException(404,'Active Agent not found in this tenant')
            binding_lock_sql="""SELECT status FROM agent_project_bindings
                WHERE project_id=? AND agent_id=? AND tenant_id=?"""
            if DATABASE_URL.startswith(('postgresql://','postgres://')):
                binding_lock_sql += " FOR UPDATE"
            binding=c.execute(binding_lock_sql,(task['project_id'],agent_id,task['project_tenant_id'])).fetchone()
            if not binding or binding['status']!='ACTIVE':
                raise HTTPException(409,'Agent must have an active binding to this project before it can receive a task grant')
            _lock_agent_policy_task(c,task_id)
            task=_grant_task_context(c,task_id,a)
            policy=_ensure_agent_task_policy(c,task,a['id'])
            stamp=now()
            active=_active_agent_grants(c,task_id,stamp)
            if any(row['agent_id']==agent_id for row in active):
                existing=next(row for row in active if row['agent_id']==agent_id)
                raise HTTPException(409,detail={'message':'This Agent already has an active grant for the task',
                    'grant_id':existing['id'],'status':existing['status']})
            if active and not bool(policy['allow_multiple_agents']):
                raise HTTPException(409,detail={'message':'Task policy does not allow multiple Agents',
                    'policy_id':policy['id'],'active_agent_count':len(active)})
            effective_limit=1 if not bool(policy['allow_multiple_agents']) else policy['max_agents']
            if effective_limit is not None and len(active)>=effective_limit:
                raise HTTPException(409,detail={'message':'Task Agent limit has been reached',
                    'policy_id':policy['id'],'max_agents':effective_limit,'active_agent_count':len(active)})
            expires='9999-12-31T23:59:59+00:00' if permanent else (datetime.now(timezone.utc)+timedelta(days=days)).isoformat()
            grant_id='agtg_'+uuid.uuid4().hex[:20]
            scope_json=json.dumps(sorted(requested),separators=(',',':'))
            c.execute("""INSERT INTO agent_task_grants
                (id,tenant_id,project_id,task_id,agent_id,owner_member_id,human_assignee_member_id,
                 authorized_by_member_id,scope_json,status,created_at,updated_at,expires_at)
                VALUES(?,?,?,?,?,?,?,?,?,'AUTHORIZED',?,?,?)""",
                (grant_id,task['project_tenant_id'],task['project_id'],task_id,agent_id,agent['owner_member_id'],a['id'],
                 a['id'],scope_json,stamp,stamp,expires))
            event(c,'agent.task_grant.authorized',a['id'],task_id,{
                'grant_id':grant_id,'agent_id':agent_id,'scope':sorted(requested),
                'policy_id':policy['id'],'policy_version':policy['policy_version'],
                'active_agent_count':len(active)+1,'expires_at':expires},
                tenant_override=task['project_tenant_id'])
            return {'id':grant_id,'task_id':task_id,'project_id':task['project_id'],
                'agent_id':agent_id,'agent_name':agent['name'],'owner_member_id':agent['owner_member_id'],
                'human_assignee_member_id':a['id'],'authorized_by_member_id':a['id'],
                'scope':sorted(requested),'status':'AUTHORIZED','created_at':stamp,'permanent':permanent,'expires_at':expires,
                'policy_id':policy['id'],'policy_version':policy['policy_version'],
                'active_agent_count':len(active)+1}

    @app.get('/api/v1/agent-grants/me')
    def list_my_agent_task_grants(authorization:str=Header(None)):
        """Human view: Execution Grants received by Agents owned by the current member."""
        a=actor(authorization)
        if a.get('actor_type')!='MEMBER':
            raise HTTPException(403,'Member authentication required')
        with conn() as c:
            rows=c.execute("""SELECT g.id,g.task_id,g.project_id,t.title task_title,g.agent_id,a.name agent_name,
                g.owner_member_id,m.name owner_name,g.human_assignee_member_id,g.authorized_by_member_id,
                g.scope_json,g.status,g.created_at,g.updated_at,g.expires_at,g.accepted_at,
                g.revoked_at,g.completed_at,g.revoke_reason,g.last_activity_at
                FROM agent_task_grants g
                JOIN agents a ON a.id=g.agent_id
                JOIN tasks t ON t.id=g.task_id
                JOIN members m ON m.id=g.owner_member_id
                WHERE g.tenant_id=? AND g.owner_member_id=?
                ORDER BY g.created_at DESC LIMIT 200""",
                (a.get('tenant_id','tenant-default'),a['id'])).fetchall()
            stamp=now()
            return {'items':[{**dict(row),'scope':json.loads(row['scope_json']),
                'permanent':str(row['expires_at']).startswith('9999-12-31'),
                'effective_status':_grant_effective_status(row,stamp)} for row in rows]}

    @app.get('/api/v1/agent-grants/me/issued')
    def list_my_issued_agent_task_grants(authorization:str=Header(None)):
        """Human view: Execution Grants issued by the current task assignee."""
        a=actor(authorization)
        if a.get('actor_type')!='MEMBER':
            raise HTTPException(403,'Member authentication required')
        with conn() as c:
            rows=c.execute("""SELECT g.id,g.task_id,g.project_id,t.title task_title,g.agent_id,a.name agent_name,
                g.owner_member_id,m.name owner_name,g.human_assignee_member_id,g.authorized_by_member_id,
                g.scope_json,g.status,g.created_at,g.updated_at,g.expires_at,g.accepted_at,
                g.revoked_at,g.completed_at,g.revoke_reason,g.last_activity_at
                FROM agent_task_grants g
                JOIN agents a ON a.id=g.agent_id
                JOIN tasks t ON t.id=g.task_id
                JOIN members m ON m.id=g.owner_member_id
                WHERE g.tenant_id=? AND g.authorized_by_member_id=?
                ORDER BY g.created_at DESC LIMIT 200""",
                (a.get('tenant_id','tenant-default'),a['id'])).fetchall()
            stamp=now()
            return {'items':[{**dict(row),'scope':json.loads(row['scope_json']),
                'permanent':str(row['expires_at']).startswith('9999-12-31'),
                'effective_status':_grant_effective_status(row,stamp)} for row in rows]}
    @app.get('/api/v1/tasks/{task_id}/agent-grants')
    def list_task_agent_grants(task_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='MEMBER':
            raise HTTPException(403,'Member authentication required')
        with conn() as c:
            task=_grant_task_context(c,task_id,a)
            rows=c.execute("""SELECT g.id,g.task_id,g.project_id,g.agent_id,a.name agent_name,
                g.owner_member_id,g.human_assignee_member_id,g.authorized_by_member_id,
                g.scope_json,g.status,g.created_at,g.updated_at,g.expires_at,g.accepted_at,
                g.revoked_at,g.completed_at,g.revoke_reason,g.last_activity_at
                FROM agent_task_grants g JOIN agents a ON a.id=g.agent_id
                WHERE g.tenant_id=? AND g.task_id=?
                ORDER BY g.created_at DESC""",
                (task['project_tenant_id'],task_id)).fetchall()
            stamp=now()
            return {'task_id':task_id,'items':[{**dict(row),'scope':json.loads(row['scope_json']),
                'permanent':str(row['expires_at']).startswith('9999-12-31'),
                'effective_status':_grant_effective_status(row,stamp)} for row in rows]}

    @app.delete('/api/v1/agent-grants/{grant_id}')
    def revoke_agent_task_grant(grant_id:str,body:dict=None,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='MEMBER':
            raise HTTPException(403,'Member authentication required')
        reason=str((body or {}).get('reason','')).strip()
        if len(reason)>1000:
            raise HTTPException(422,'reason must be at most 1000 characters')
        expired=False
        result=None
        with conn() as c:
            begin_serialized_write(c)
            lookup=c.execute('SELECT task_id FROM agent_task_grants WHERE id=? AND tenant_id=?',
                (grant_id,a.get('tenant_id','tenant-default'))).fetchone()
            if not lookup:
                raise HTTPException(404,'Agent grant not found')
            _lock_agent_policy_task(c,lookup['task_id'])
            row=c.execute('SELECT * FROM agent_task_grants WHERE id=? AND tenant_id=?',
                (grant_id,a.get('tenant_id','tenant-default'))).fetchone()
            if not row:
                raise HTTPException(404,'Agent grant not found')
            if a['id'] not in (row['owner_member_id'],row['authorized_by_member_id']):
                raise HTTPException(403,'Only the Agent owner or the human authorizer can revoke this grant')
            if row['status'] not in ('AUTHORIZED','ACCEPTED'):
                raise HTTPException(409,'Agent grant is no longer active')
            stamp=now()
            if row['expires_at']<=stamp:
                # Commit the EXPIRED transition before returning the expected 409.
                # Raising inside this connection context would roll the transaction back.
                c.execute("""UPDATE agent_task_grants SET status='EXPIRED',updated_at=?
                    WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",(stamp,grant_id))
                event(c,'agent.task_grant.expired',a['id'],row['task_id'],{
                    'grant_id':grant_id,'agent_id':row['agent_id'],'source':'revoke_attempt'},
                    tenant_override=row['tenant_id'])
                expired=True
            else:
                c.execute("""UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=?,
                    revoked_by_member_id=?,revoke_reason=? WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                    (stamp,stamp,a['id'],reason or None,grant_id))
                event(c,'agent.task_grant.revoked',a['id'],row['task_id'],{
                    'grant_id':grant_id,'agent_id':row['agent_id'],'reason':reason or 'Owner revoked grant'},
                    tenant_override=row['tenant_id'])
                result={'id':grant_id,'status':'REVOKED','revoked_at':stamp,'revoked_by_member_id':a['id']}
        if expired:
            raise HTTPException(409,'Agent grant has expired')
        return result

    @app.get('/api/v1/agents/me/grants')
    def list_my_agent_task_grants_inbox(authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='AGENT':
            raise HTTPException(403,'Agent Token required')
        stamp=now()
        with conn() as c:
            rows=c.execute("""SELECT g.id grant_id,g.task_id,g.project_id,g.agent_id,
                g.owner_member_id,g.human_assignee_member_id,g.authorized_by_member_id,
                g.scope_json,g.status grant_status,g.created_at,g.expires_at,g.accepted_at,
                t.title,t.description,t.status task_status,t.progress,t.updated_at task_updated_at,
                r.id requirement_id,r.title requirement_title,p.name project_name
                FROM agent_task_grants g
                JOIN agents ag ON ag.id=g.agent_id
                JOIN members owner ON owner.id=g.owner_member_id
                JOIN tasks t ON t.id=g.task_id
                JOIN requirements r ON r.id=t.requirement_id
                JOIN projects p ON p.id=g.project_id
                WHERE g.tenant_id=? AND g.agent_id=?
                  AND ag.status='ACTIVE' AND ag.owner_member_id=g.owner_member_id
                  AND ag.tenant_id=g.tenant_id
                  AND owner.tenant_id=g.tenant_id AND owner.password_status='ACTIVE'
                  AND p.tenant_id=g.tenant_id AND p.status='ACTIVE'
                  AND t.status NOT IN ('DONE','CANCELLED','CLOSED','ARCHIVED')
                  AND g.status IN ('AUTHORIZED','ACCEPTED') AND g.expires_at>?
                  AND (SELECT COUNT(*) FROM assignments ax WHERE ax.task_id=g.task_id)=1
                  AND EXISTS (SELECT 1 FROM assignments ax WHERE ax.task_id=g.task_id
                              AND ax.member_id=g.human_assignee_member_id)
                ORDER BY g.created_at DESC LIMIT 200""",
                (a.get('tenant_id','tenant-default'),a['agent_id'],stamp)).fetchall()
            return {'agent_id':a['agent_id'],'items':[{**dict(row),
                'scope':json.loads(row['scope_json']),
                'permanent':str(row['expires_at']).startswith('9999-12-31')} for row in rows]}

    @app.post('/api/v1/agent-grants/{grant_id}/accept')
    def accept_agent_task_grant(grant_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        if a.get('actor_type')!='AGENT':
            raise HTTPException(403,'Agent Token required')
        with conn() as c:
            begin_serialized_write(c)
            grant_lookup=c.execute(
                'SELECT task_id FROM agent_task_grants WHERE id=? AND agent_id=? AND tenant_id=?',
                (grant_id,a['agent_id'],a.get('tenant_id','tenant-default'))).fetchone()
            if not grant_lookup:
                raise HTTPException(404,'Agent grant not found for this Agent')
            task_lock_sql="SELECT id FROM tasks WHERE id=?"
            if DATABASE_URL.startswith(('postgresql://','postgres://')):
                task_lock_sql += " FOR UPDATE"
            if not c.execute(task_lock_sql,(grant_lookup['task_id'],)).fetchone():
                raise HTTPException(404,'Agent grant task not found')
            sql="""SELECT g.*,ag.status agent_status,ag.owner_member_id current_agent_owner,
                ag.tenant_id agent_tenant_id,owner.password_status owner_status,
                owner.tenant_id owner_tenant_id,t.status task_status,
                p.status project_status,p.tenant_id project_tenant_id
                FROM agent_task_grants g
                JOIN agents ag ON ag.id=g.agent_id
                JOIN members owner ON owner.id=g.owner_member_id
                JOIN tasks t ON t.id=g.task_id
                JOIN requirements r ON r.id=t.requirement_id
                JOIN projects p ON p.id=g.project_id
                WHERE g.id=? AND g.agent_id=? AND g.tenant_id=?"""
            if DATABASE_URL.startswith(('postgresql://','postgres://')):
                sql += " FOR UPDATE OF g"
            row=c.execute(sql,(grant_id,a['agent_id'],a.get('tenant_id','tenant-default'))).fetchone()
            if not row:
                raise HTTPException(404,'Agent grant not found for this Agent')
            stamp=now()
            if row['status'] not in ('AUTHORIZED','ACCEPTED'):
                raise HTTPException(409,'Agent grant is no longer available')
            if row['expires_at']<=stamp:
                raise HTTPException(409,'Agent grant has expired')
            if row['agent_status']!='ACTIVE' or row['current_agent_owner']!=row['owner_member_id']:
                raise HTTPException(409,'Agent identity or ownership is no longer valid')
            if row['owner_status']!='ACTIVE' or row['owner_tenant_id']!=row['tenant_id']:
                raise HTTPException(409,'Agent owner account is no longer active')
            if row['agent_tenant_id']!=row['tenant_id'] or row['project_tenant_id']!=row['tenant_id']:
                raise HTTPException(409,'Agent grant tenant relationship is invalid')
            if row['project_status']!='ACTIVE':
                raise HTTPException(409,'Project is not active')
            if row['task_status'] in ('DONE','CANCELLED','CLOSED','ARCHIVED'):
                raise HTTPException(409,'Task is no longer eligible for Agent execution')
            assignees=c.execute("""SELECT a.member_id,m.password_status FROM assignments a
                JOIN members m ON m.id=a.member_id WHERE a.task_id=? AND m.tenant_id=?""",
                (row['task_id'],row['tenant_id'])).fetchall()
            if len(assignees)!=1 or assignees[0]['member_id']!=row['human_assignee_member_id']:
                raise HTTPException(409,'Task human assignee changed or is ambiguous')
            if assignees[0]['password_status']!='ACTIVE' or row['authorized_by_member_id']!=row['human_assignee_member_id']:
                raise HTTPException(409,'Task authorizer is no longer active or does not match the current assignee')
            if row['status']=='ACCEPTED':
                return {'id':grant_id,'status':'ACCEPTED','accepted_at':row['accepted_at'],'already_accepted':True}
            c.execute("""UPDATE agent_task_grants SET status='ACCEPTED',accepted_at=?,updated_at=?
                WHERE id=? AND agent_id=? AND status='AUTHORIZED'""",
                (stamp,stamp,grant_id,a['agent_id']))
            event(c,'agent.task_grant.accepted',a['id'],row['task_id'],{
                'grant_id':grant_id,'agent_id':a['agent_id'],
                'scope':json.loads(row['scope_json']),'accepted_at':stamp},
                tenant_override=row['tenant_id'])
            return {'id':grant_id,'status':'ACCEPTED','accepted_at':stamp,'already_accepted':False}
