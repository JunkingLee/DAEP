"""Project role approval and decision-record API routes."""

import json
import uuid

from fastapi import Header, HTTPException


def register_project_governance_routes(
    app, conn, actor, require_project_access, require_member_actor,
    begin_serialized_write, is_admin, event, now, DATABASE_URL,
    ProjectDecisionIn, task_project,
):
    @app.post('/api/v1/projects/{pid}/role-change-requests')
    def request_project_role_change(pid:str,b:dict,authorization:str=Header(None)):
        a=actor(authorization); member_id=str(b.get('member_id','')).strip(); new_role=str(b.get('new_role','')).strip()
        reason=str(b.get('reason','')).strip()
        if not member_id or new_role not in ('member','reviewer','manager') or not reason or len(reason)>1000:
            raise HTTPException(422,'member_id, valid new_role and reason (1-1000 chars) are required')
        with conn() as c:
            require_project_access(c,pid,a,write=True)
            target=c.execute('SELECT tenant_id FROM members WHERE id=?',(member_id,)).fetchone()
            project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
            if not target or target['tenant_id']!=project['tenant_id']: raise HTTPException(404,'Member not found in project tenant')
            if not c.execute('SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',(pid,member_id)).fetchone(): raise HTTPException(404,'Target is not a project member')
            current=c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',(pid,member_id)).fetchone()['role']
            if current==new_role: raise HTTPException(409,'Member already has requested role')
            aid='apr_'+uuid.uuid4().hex
            payload={'member_id':member_id,'previous_role':current,'new_role':new_role,'reason':reason}
            c.execute("INSERT INTO project_approvals(id,project_id,tenant_id,requester_member_id,action,payload,status,created_at) VALUES(?,?,?,?,? ,?,'PENDING',?)",
                      (aid,pid,project['tenant_id'],a['id'],'PROJECT_ROLE_CHANGE',json.dumps(payload),now()))
            event(c,'project.role_change.requested',a['id'],None,{'approval_id':aid,'project_id':pid,**payload},tenant_override=project['tenant_id'])
            return {'approval_id':aid,'status':'PENDING','project_id':pid,'payload':payload}
    
    def can_decide_project_approvals(c, pid, member):
        if member.get('actor_type') != 'MEMBER':
            return False
        if is_admin(member):
            return True
        role = c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',
                         (pid, member['id'])).fetchone()
        return bool(role and role['role'] == 'owner')

    @app.get('/api/v1/projects/{pid}/approvals')
    def list_project_approvals(pid:str,status:str='PENDING',limit:int=100,authorization:str=Header(None)):
        a=actor(authorization); limit=max(1,min(limit,200))
        with conn() as c:
            require_project_access(c,pid,a)
            query = 'SELECT * FROM project_approvals WHERE project_id=?'
            params = (pid,)
            if status != 'ALL':
                query += ' AND status=?'
                params += (status,)
            rows = c.execute(query + ' ORDER BY created_at DESC,id DESC LIMIT ?', params + (limit,)).fetchall()
            can_decide = can_decide_project_approvals(c, pid, a)
            return {'items': [
                {'id': row['id'], 'project_id': pid, 'action': row['action'], 'payload': json.loads(row['payload']),
                 'status': row['status'], 'requester_member_id': row['requester_member_id'],
                 'decided_by': row['decided_by'], 'decision_reason': row['decision_reason'],
                 'created_at': row['created_at'], 'decided_at': row['decided_at'],
                 'can_decide': (can_decide and row['requester_member_id'] != a['id']
                                and row['status'] == 'PENDING' and row['action'] == 'PROJECT_ROLE_CHANGE')}
                for row in rows
            ]}
    
    @app.post('/api/v1/projects/{pid}/approvals/{approval_id}/decision')
    def decide_project_approval(pid:str,approval_id:str,b:dict,authorization:str=Header(None)):
        a=actor(authorization)
        require_member_actor(a)
        decision=str(b.get('decision','')).upper(); reason=str(b.get('reason','')).strip()
        if decision not in ('APPROVE','REJECT') or not reason or len(reason)>1000: raise HTTPException(422,'decision must be APPROVE or REJECT and reason is required')
        with conn() as c:
            begin_serialized_write(c)
            require_project_access(c,pid,a)
            if not can_decide_project_approvals(c, pid, a):
                raise HTTPException(403, 'Project owner approval required')
            approval_sql='SELECT * FROM project_approvals WHERE id=? AND project_id=?'
            if DATABASE_URL.startswith(('postgresql://','postgres://')): approval_sql += ' FOR UPDATE'
            row=c.execute(approval_sql,(approval_id,pid)).fetchone()
            if not row: raise HTTPException(404,'Approval not found')
            if row['status']!='PENDING': raise HTTPException(409,'Approval already decided')
            if row['requester_member_id']==a['id']: raise HTTPException(403,'Requester cannot approve their own request')
            payload=json.loads(row['payload'])
            if row['action']!='PROJECT_ROLE_CHANGE': raise HTTPException(409,'Unsupported approval action')
            if decision=='APPROVE':
                target_sql='SELECT role FROM project_members WHERE project_id=? AND member_id=?'
                if DATABASE_URL.startswith(('postgresql://','postgres://')): target_sql += ' FOR UPDATE'
                current=c.execute(target_sql,(pid,payload['member_id'])).fetchone()
                if not current or current['role']!=payload['previous_role']: raise HTTPException(409,'Target role changed since request; submit a new request')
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
