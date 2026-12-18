"""Project role approval and decision-record API routes."""

import json
import uuid

from fastapi import Header, HTTPException

from app.api.projects.member_role_changes import lock_project_role_changes, protect_workflow_approver


def register_project_governance_routes(
    app, conn, actor, require_project_access, require_member_actor,
    begin_serialized_write, is_admin, event, now, DATABASE_URL,
    ProjectDecisionIn, task_project,
):
    ordinary_roles = {'member', 'reviewer'}
    direct_grant_roles = ordinary_roles | {'manager'}

    def lock_role_changes(c, pid, a):
        # Every role-change writer locks this project before reading membership or approval state.
        begin_serialized_write(c)
        require_project_access(c, pid, a)
        return lock_project_role_changes(c, pid)

    def member_role(c, pid, member_id, *, lock=False):
        sql = 'SELECT role FROM project_members WHERE project_id=? AND member_id=?'
        if lock and DATABASE_URL.startswith(('postgresql://', 'postgres://')):
            sql += ' FOR UPDATE'
        row = c.execute(sql, (pid, member_id)).fetchone()
        return row['role'] if row else None

    def validate_role_details(b, allowed_roles):
        new_role, reason = b.get('new_role'), b.get('reason')
        if not isinstance(new_role, str) or new_role not in allowed_roles:
            raise HTTPException(422, 'Requested role is not supported')
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000:
            raise HTTPException(422, 'Role change reason must contain 1-1000 characters')
        return new_role, reason.strip()

    def ensure_no_pending_role_change(c, pid, member_id):
        rows = c.execute(
            "SELECT payload FROM project_approvals "
            "WHERE project_id=? AND action='PROJECT_ROLE_CHANGE' AND status='PENDING'", (pid,)
        ).fetchall()
        if any(json.loads(row['payload']).get('member_id') == member_id for row in rows):
            raise HTTPException(409, 'This member already has a pending role change; decide it first')

    def create_approval(c, pid, tenant_id, actor_id, payload):
        aid='apr_'+uuid.uuid4().hex
        c.execute(
            "INSERT INTO project_approvals(id,project_id,tenant_id,requester_member_id,action,payload,status,created_at) "
            "VALUES(?,?,?,?,?,?,'PENDING',?)",
            (aid, pid, tenant_id, actor_id, 'PROJECT_ROLE_CHANGE', json.dumps(payload), now()),
        )
        event(c, 'project.role_change.requested', actor_id, None,
              {'approval_id': aid, 'project_id': pid, **payload}, tenant_override=tenant_id)
        return {'approval_id': aid, 'status': 'PENDING', 'project_id': pid, 'payload': payload}

    def approval_view(row, pid, can_decide=False):
        return {'id': row['id'], 'project_id': pid, 'action': row['action'],
                'payload': json.loads(row['payload']), 'status': row['status'],
                'requester_member_id': row['requester_member_id'], 'decided_by': row['decided_by'],
                'decision_reason': row['decision_reason'], 'created_at': row['created_at'],
                'decided_at': row['decided_at'], 'can_decide': can_decide}

    @app.get('/api/v1/projects/{pid}/role-change-requests/self')
    def my_project_role_changes(pid: str, authorization: str = Header(None)):
        a = actor(authorization)
        require_member_actor(a)
        with conn() as c:
            require_project_access(c, pid, a)
            if not member_role(c, pid, a['id']):
                raise HTTPException(403, 'Project membership required')
            rows = c.execute(
                "SELECT * FROM project_approvals WHERE project_id=? AND requester_member_id=? "
                "AND action='PROJECT_ROLE_CHANGE' ORDER BY created_at DESC,id DESC", (pid, a['id']),
            ).fetchall()
            return {'items': [approval_view(row, pid) for row in rows
                              if json.loads(row['payload']).get('request_kind') == 'SELF'][:30]}

    @app.post('/api/v1/projects/{pid}/role-change-requests/self')
    def request_my_project_role_change(pid: str, b: dict, authorization: str = Header(None)):
        a = actor(authorization)
        require_member_actor(a)
        if set(b) - {'new_role', 'reason'}:
            raise HTTPException(422, 'Self-service requests only accept new_role and reason')
        new_role, reason = validate_role_details(b, ordinary_roles)
        with conn() as c:
            project = lock_role_changes(c, pid, a)
            current = member_role(c, pid, a['id'], lock=True)
            if current not in ordinary_roles:
                raise HTTPException(403, 'Self-service only supports current project members and reviewers')
            if current == new_role:
                raise HTTPException(409, 'Member already has requested role')
            ensure_no_pending_role_change(c, pid, a['id'])
            return create_approval(c, pid, project['tenant_id'], a['id'],
                                   {'member_id': a['id'], 'previous_role': current, 'new_role': new_role,
                                    'reason': reason, 'request_kind': 'SELF'})

    @app.patch('/api/v1/projects/{pid}/members/{member_id}/role')
    def directly_change_project_role(pid: str, member_id: str, b: dict, authorization: str = Header(None)):
        a = actor(authorization)
        require_member_actor(a)
        if member_id == a['id']:
            raise HTTPException(403, 'Changing your own role directly is not allowed')
        new_role, reason = validate_role_details(b, direct_grant_roles)
        expected_role = b.get('expected_role')
        if not isinstance(expected_role, str) or expected_role not in ordinary_roles:
            raise HTTPException(422, 'expected_role must be the current member or reviewer role')
        with conn() as c:
            project = lock_role_changes(c, pid, a)
            require_project_access(c, pid, a, write=True)
            previous_role = member_role(c, pid, member_id, lock=True)
            if previous_role is None:
                raise HTTPException(404, 'Target is not a project member')
            if previous_role not in ordinary_roles:
                raise HTTPException(403, 'Only another ordinary member or reviewer can receive a direct role change')
            if previous_role != expected_role:
                raise HTTPException(409, 'Target role changed; refresh before applying')
            if previous_role == new_role:
                raise HTTPException(409, 'Member already has requested role')
            ensure_no_pending_role_change(c, pid, member_id)
            protect_workflow_approver(c, pid, member_id, previous_role)
            changed = c.execute(
                'UPDATE project_members SET role=? WHERE project_id=? AND member_id=? AND role=?',
                (new_role, pid, member_id, previous_role),
            )
            if changed.rowcount != 1:
                raise HTTPException(409, 'Target role changed while update was being applied')
            event(c, 'project.role_change.assigned', a['id'], None,
                  {'project_id': pid, 'member_id': member_id, 'previous_role': previous_role,
                   'new_role': new_role, 'reason': reason}, tenant_override=project['tenant_id'])
            return {'project_id': pid, 'member_id': member_id, 'role': new_role}

    @app.post('/api/v1/projects/{pid}/role-change-requests')
    def request_project_role_change(pid:str,b:dict,authorization:str=Header(None)):
        a = actor(authorization)
        require_member_actor(a)
        member_id = str(b.get('member_id', '')).strip()
        new_role, reason = validate_role_details(b, {'member', 'reviewer', 'manager'})
        if not member_id:
            raise HTTPException(422, 'member_id is required')
        if member_id == a['id']:
            raise HTTPException(403, 'Use the bounded self-service role request for your own membership')
        with conn() as c:
            project = lock_role_changes(c, pid, a)
            require_project_access(c, pid, a, write=True)
            target = c.execute('SELECT tenant_id FROM members WHERE id=?', (member_id,)).fetchone()
            if not target or target['tenant_id'] != project['tenant_id']:
                raise HTTPException(404, 'Member not found in project tenant')
            current = member_role(c, pid, member_id, lock=True)
            if current is None:
                raise HTTPException(404, 'Target is not a project member')
            if current == 'owner':
                raise HTTPException(403, 'Project Owner changes require the platform ownership process')
            if current == new_role:
                raise HTTPException(409, 'Member already has requested role')
            if current in ordinary_roles and new_role in ordinary_roles:
                raise HTTPException(409, 'Use member role assignment or the self-service request for this role change')
            ensure_no_pending_role_change(c, pid, member_id)
            return create_approval(c, pid, project['tenant_id'], a['id'],
                                   {'member_id': member_id, 'previous_role': current,
                                    'new_role': new_role, 'reason': reason})

    def decision_role(c, pid, member):
        if member.get('actor_type') != 'MEMBER':
            return None
        return 'platform_admin' if is_admin(member) else member_role(c, pid, member['id'])

    def can_decide_project_approval(role, actor_id, row):
        if (row['requester_member_id'] == actor_id or row['status'] != 'PENDING'
                or row['action'] != 'PROJECT_ROLE_CHANGE'):
            return False
        if role in ('owner', 'platform_admin'):
            return True
        payload = json.loads(row['payload'])
        return (role == 'manager' and payload.get('request_kind') == 'SELF'
                and payload.get('member_id') == row['requester_member_id']
                and payload.get('previous_role') in ordinary_roles
                and payload.get('new_role') in ordinary_roles)

    @app.get('/api/v1/projects/{pid}/approvals')
    def list_project_approvals(pid:str,status:str='PENDING',limit:int=100,authorization:str=Header(None)):
        a = actor(authorization)
        limit = max(1, min(limit, 200))
        with conn() as c:
            require_project_access(c, pid, a)
            project = c.execute('SELECT status FROM projects WHERE id=?', (pid,)).fetchone()
            query = 'SELECT * FROM project_approvals WHERE project_id=?'
            params = (pid,)
            if status != 'ALL':
                query += ' AND status=?'
                params += (status,)
            rows = c.execute(query + ' ORDER BY created_at DESC,id DESC LIMIT ?', params + (limit,)).fetchall()
            role = decision_role(c, pid, a)
            return {'items': [
                approval_view(row, pid, project['status'] != 'CLOSED' and can_decide_project_approval(role, a['id'], row))
                for row in rows
            ]}

    @app.post('/api/v1/projects/{pid}/approvals/{approval_id}/decision')
    def decide_project_approval(pid:str,approval_id:str,b:dict,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        decision=str(b.get('decision','')).upper(); reason=str(b.get('reason','')).strip()
        if decision not in ('APPROVE','REJECT') or not reason or len(reason)>1000: raise HTTPException(422,'decision must be APPROVE or REJECT and reason is required')
        with conn() as c:
            lock_role_changes(c, pid, a)
            role = decision_role(c, pid, a)
            if role not in ('platform_admin', 'owner', 'manager'):
                raise HTTPException(403, 'Project role approval is not allowed')
            approval_sql='SELECT * FROM project_approvals WHERE id=? AND project_id=?'
            if DATABASE_URL.startswith(('postgresql://','postgres://')): approval_sql += ' FOR UPDATE'
            row=c.execute(approval_sql,(approval_id,pid)).fetchone()
            if not row: raise HTTPException(404,'Approval not found')
            if row['status']!='PENDING': raise HTTPException(409,'Approval already decided')
            if row['requester_member_id']==a['id']: raise HTTPException(403,'Requester cannot approve their own request')
            payload=json.loads(row['payload'])
            if row['action']!='PROJECT_ROLE_CHANGE': raise HTTPException(409,'Unsupported approval action')
            if not can_decide_project_approval(role, a['id'], row):
                raise HTTPException(403, 'Project Owner or platform administrator approval required')
            if decision=='APPROVE':
                current = member_role(c, pid, payload['member_id'], lock=True)
                if current == 'owner':
                    raise HTTPException(403, 'Project Owner changes require the platform ownership process')
                if current != payload['previous_role']:
                    raise HTTPException(409, 'Target role changed since request; reject the stale request')
                protect_workflow_approver(c, pid, payload['member_id'], current)
                changed=c.execute('UPDATE project_members SET role=? WHERE project_id=? AND member_id=? AND role=?',
                    (payload['new_role'],pid,payload['member_id'],payload['previous_role']))
                if changed.rowcount!=1: raise HTTPException(409,'Target role changed while approval was being applied')
            stamp=now()
            approval_status='APPROVED' if decision=='APPROVE' else 'REJECTED'
            changed=c.execute('UPDATE project_approvals SET status=?,decided_by=?,decision_reason=?,decided_at=? WHERE id=? AND status=?',
                (approval_status,a['id'],reason,stamp,approval_id,'PENDING'))
            if changed.rowcount!=1: raise HTTPException(409,'Approval was already decided')
            event(c,'project.role_change.'+('approved' if decision=='APPROVE' else 'rejected'),a['id'],None,{'approval_id':approval_id,'project_id':pid,**payload,'decision_reason':reason},tenant_override=row['tenant_id'])
            return {'approval_id':approval_id,'status':approval_status,'member_id':payload['member_id'],'role':payload['new_role'] if decision=='APPROVE' else payload['previous_role']}
    
    @app.post('/api/v1/projects/{pid}/decisions')
    def record_project_decision(pid:str,b:ProjectDecisionIn,authorization:str=Header(None)):
        a=actor(authorization); decision_id='dec_'+uuid.uuid4().hex
        with conn() as c:
            require_project_access(c,pid,a,write=True)
            accountable=c.execute('SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',(pid,b.accountable_member_id)).fetchone()
            if not accountable: raise HTTPException(422,'Accountable member must belong to this project')
            task_ids=list(dict.fromkeys(b.related_task_ids))
            if len(task_ids)!=len(b.related_task_ids): raise HTTPException(422,'related_task_ids must be unique')
            for task_id in task_ids:
                if task_project(c,task_id)!=pid: raise HTTPException(422,'Every related task must belong to this project')
            payload={'project_id':pid,'decision_id':decision_id,'title':b.title,'decision':b.decision,
                'rationale':b.rationale,'accountable_member_id':b.accountable_member_id,
                'related_task_ids':task_ids,'due_at':b.due_at,'recorded_by':a['id']}
            event(c,'project.decision.created',a['id'],None,payload)
        return {'id':decision_id,'project_id':pid,'status':'RECORDED','created_at':now(),**payload}
    
    @app.get('/api/v1/projects/{pid}/decisions')
    def list_project_decisions(pid:str,limit:int=100,authorization:str=Header(None)):
        a=actor(authorization); limit=max(1,min(limit,500))
        with conn() as c:
            require_project_access(c,pid,a)
            rows=c.execute("SELECT e.id,e.actor_member_id,e.payload,e.created_at,m.name AS actor_name FROM events e LEFT JOIN members m ON m.id=e.actor_member_id WHERE e.event_type='project.decision.created' AND e.payload LIKE ? ORDER BY e.created_at DESC LIMIT ?",('%"project_id"%"'+pid+'"%',limit)).fetchall()
            items=[]
            for row in rows:
                payload=json.loads(row['payload'] or '{}')
                if payload.get('project_id')!=pid: continue
                accountable=c.execute('SELECT name FROM members WHERE id=?',(payload.get('accountable_member_id'),)).fetchone()
                items.append({'id':payload.get('decision_id'),'title':payload.get('title'),'decision':payload.get('decision'),
                    'rationale':payload.get('rationale',''),'accountable_member_id':payload.get('accountable_member_id'),
                    'accountable_member_name':accountable['name'] if accountable else None,'related_task_ids':payload.get('related_task_ids',[]),
                    'due_at':payload.get('due_at'),'recorded_by':row['actor_member_id'],'recorded_by_name':row['actor_name'],
                    'created_at':row['created_at'],'audit_event_id':row['id']})
            return {'project_id':pid,'items':items,'count':len(items)}
