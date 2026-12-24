"""Project membership and work-function API routes."""

import json

from fastapi import Header, HTTPException

from app.api.projects.member_role_changes import lock_project_role_changes, protect_workflow_approver


def register_project_member_routes(
    app,
    conn,
    actor,
    require_project_access,
    is_admin,
    event,
    now,
    ProjectMemberFunctionIn,
    begin_serialized_write,
    _lock_member_agent_grants,
    _lock_agent_policy_task,
    _revoke_task_agent_grants_for_assignee_change,
    enqueue_member_notification,
):
    @app.get('/api/v1/projects/{pid}/members')
    def project_members(pid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a)
            return [dict(x) for x in c.execute('SELECT m.id,m.name,m.username,m.role AS account_role,pm.role AS project_role,pm.work_function,pm.joined_at FROM project_members pm JOIN members m ON m.id=pm.member_id WHERE pm.project_id=? ORDER BY pm.joined_at',(pid,))]
    @app.get('/api/v1/projects/{pid}/member-candidates')
    def project_member_candidates(pid:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a,write=True)
            project=c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
            if not project: raise HTTPException(404,'Project not found')
            rows=c.execute("""
                SELECT m.id,m.name,m.username,m.role AS account_role,
                       CASE WHEN pm.member_id IS NULL THEN 0 ELSE 1 END AS already_member,
                       pm.role AS project_role,pm.work_function
                FROM members m
                LEFT JOIN project_members pm ON pm.project_id=? AND pm.member_id=m.id
                WHERE m.tenant_id=? AND m.password_status='ACTIVE'
                ORDER BY m.name
            """,(pid,project['tenant_id'])).fetchall()
            return [dict(x) for x in rows]
    
    @app.post('/api/v1/projects/{pid}/members')
    def add_project_member(pid:str,b:dict,authorization:str=Header(None)):
        a=actor(authorization)
        mid=b.get('member_id') or b.get('member_username'); role=b.get('role','member'); work_function=b.get('work_function','other')
        if role not in ('member','reviewer','manager','owner'): raise HTTPException(422,'Invalid project role')
        if work_function not in ('developer','tester','product','architect','other'): raise HTTPException(422,'Invalid work function')
        with conn() as c:
            require_project_access(c,pid,a,write=True)
            project = lock_project_role_changes(c, pid)
            require_project_access(c,pid,a,write=True)
            if role=='owner' and not is_admin(a):
                raise HTTPException(403,'Project Owner role cannot be granted directly; use the platform ownership process')
            if role=='manager' and mid==a['id']:
                raise HTTPException(403, 'Changing your own role directly is not allowed')
            actor_role = None if is_admin(a) else c.execute(
                'SELECT role FROM project_members WHERE project_id=? AND member_id=?', (pid,a['id'])
            ).fetchone()
            reason = b.get('reason')
            if reason is not None and (not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000):
                raise HTTPException(422, 'Role grant reason must contain 1-1000 characters')
            reason = reason.strip() if reason is not None else None
            member_row=c.execute('SELECT tenant_id FROM members WHERE id=?',(mid,)).fetchone()
            if not member_row: raise HTTPException(404,'Member not found')
            if project['tenant_id'] != member_row['tenant_id']: raise HTTPException(400,'Member belongs to a different tenant')  # recipient tenant is validated against the project tenant before membership mutation
            current=c.execute('SELECT role,work_function FROM project_members WHERE project_id=? AND member_id=?',(pid,mid)).fetchone()
            if current and current['role']!=role:
                raise HTTPException(409, 'Use the dedicated role-change operation for an existing member')
            if not current and role == 'manager' and actor_role and actor_role['role'] == 'manager' and reason is None:
                raise HTTPException(422, 'An audit reason is required to appoint another project Manager')
            if current:
                c.execute('UPDATE project_members SET work_function=? WHERE project_id=? AND member_id=?',
                          (work_function,pid,mid))
                event(c,'project.member.work_function_set',a['id'],None,
                      {'project_id':pid,'member_id':mid,'previous_work_function':current['work_function'],
                       'work_function':work_function,'project_role':current['role']},tenant_override=project['tenant_id'])
            else:
                c.execute('INSERT INTO project_members(project_id,member_id,role,work_function,joined_at) VALUES(?,?,?,?,?)',
                          (pid,mid,role,work_function,now()))
                event(c, 'project.member.role_set', a['id'], None,
                      {'project_id': pid, 'member_id': mid, 'previous_role': None,
                       'role': role, 'reason': reason}, tenant_override=project['tenant_id'])
            return {'project_id':pid,'member_id':mid,'role':role,'work_function':work_function}
    @app.patch('/api/v1/projects/{pid}/members/{member_id}/function')
    def update_project_member_function(pid:str,member_id:str,b:ProjectMemberFunctionIn,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a,write=True)
            project = lock_project_role_changes(c, pid)
            require_project_access(c,pid,a,write=True)
            target=c.execute('SELECT role,work_function FROM project_members WHERE project_id=? AND member_id=?',(pid,member_id)).fetchone()
            if not target: raise HTTPException(404,'Target is not a project member')
            c.execute('UPDATE project_members SET work_function=? WHERE project_id=? AND member_id=?',(b.work_function,pid,member_id))
            event(c,'project.member.work_function_set',a['id'],None,
                  {'project_id':pid,'member_id':member_id,'previous_work_function':target['work_function'],
                   'work_function':b.work_function,'project_role':target['role']},tenant_override=project['tenant_id'])
            return {'project_id':pid,'member_id':member_id,'project_role':target['role'],'work_function':b.work_function}
    
    @app.delete('/api/v1/projects/{pid}/members/{member_id}')
    def remove_project_member(pid:str,member_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        with conn() as c:
            require_project_access(c,pid,a,write=True)
            project = lock_project_role_changes(c, pid)
            require_project_access(c,pid,a,write=True)
            target=c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',
                (pid,member_id)).fetchone()
            if not target:
                raise HTTPException(404,'Target is not a project member')
            protect_workflow_approver(c, pid, member_id, target['role'], removing=True)
            if target['role'] in ('owner','manager') and not is_admin(a):
                own=c.execute('SELECT role FROM project_members WHERE project_id=? AND member_id=?',
                    (pid,a['id'])).fetchone()
                if not own or own['role']!='owner':
                    raise HTTPException(403,'Only project owners may remove project owners or managers')
            if target['role']=='owner':
                owner_count=c.execute("SELECT COUNT(*) AS n FROM project_members WHERE project_id=? AND role='owner'",
                    (pid,)).fetchone()['n']
                if owner_count<=1:
                    raise HTTPException(409,'A project must retain at least one owner')
            begin_serialized_write(c)
            # Match grant-creation lock order after locking the project (Member advisory lock -> sorted Task locks)
            # so a concurrent authorization cannot appear after the cleanup snapshot.
            _lock_member_agent_grants(c,member_id)
            affected_task_ids=[x['task_id'] for x in c.execute("""SELECT a.task_id FROM assignments a
                JOIN tasks t ON t.id=a.task_id JOIN requirements r ON r.id=t.requirement_id
                WHERE a.member_id=? AND r.project_id=?
                UNION
                SELECT g.task_id FROM agent_task_grants g
                WHERE g.owner_member_id=? AND g.project_id=?
                  AND g.status IN ('AUTHORIZED','ACCEPTED')
                UNION
                SELECT g.task_id FROM agent_collaboration_grants g
                WHERE g.owner_member_id=? AND g.project_id=?
                  AND g.status IN ('AUTHORIZED','ACCEPTED')
                ORDER BY task_id""",(member_id,pid,member_id,pid,member_id,pid)).fetchall()]
            for affected_task_id in affected_task_ids:
                _lock_agent_policy_task(c,affected_task_id)
    
            # Removing an Agent owner invalidates their explicit grants. Apply this
            # reason first when that Member is also the human task assignee.
            stamp=now()
            revoked_execution_grants=0
            owned_grants=c.execute("""SELECT id,task_id,agent_id FROM agent_task_grants
                WHERE tenant_id=? AND project_id=? AND owner_member_id=?
                  AND status IN ('AUTHORIZED','ACCEPTED')""",(project['tenant_id'],pid,member_id)).fetchall()
            for grant in owned_grants:
                changed=c.execute("""UPDATE agent_task_grants
                    SET status='REVOKED',revoked_at=?,updated_at=?,revoked_by_member_id=?,
                        revoke_reason='Agent Owner removed from project'
                    WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",(stamp,stamp,a['id'],grant['id'])).rowcount
                if changed:
                    revoked_execution_grants+=1
                    event(c,'agent.task_grant.revoked',a['id'],grant['task_id'],{
                        'grant_id':grant['id'],'agent_id':grant['agent_id'],
                        'reason':'Agent Owner removed from project','owner_member_id':member_id},
                        tenant_override=project['tenant_id'])
            # A departing human assignee also loses grants they authorized, but
            # grants owned by a different Agent owner remain unaffected.
            for affected_task_id in affected_task_ids:
                revoked_execution_grants += _revoke_task_agent_grants_for_assignee_change(
                    c,affected_task_id,a['id'],'Human task assignee removed from project',stamp,
                    assignee_member_id=member_id)
            removed_assignments=c.execute("""
                DELETE FROM assignments
                WHERE member_id=? AND task_id IN (
                    SELECT t.id FROM tasks t JOIN requirements r ON r.id=t.requirement_id
                    WHERE r.project_id=?
                )
            """,(member_id,pid)).rowcount
    
            # Revoke every collaboration capability owned by the departing member
            # within this project; removing project_members alone does not revoke
            # first-class Agent identities or their active task grants.
            stamp=now()
            owned_agent_ids=[x['id'] for x in c.execute(
                'SELECT id FROM agents WHERE owner_member_id=? AND tenant_id=?',
                (member_id,project['tenant_id'])).fetchall()]
            revoked_agent_assignments=0
            if owned_agent_ids:
                placeholders=','.join('?' for _ in owned_agent_ids)
                revoked_agent_assignments=c.execute(f"""
                    UPDATE agent_task_assignments
                    SET status='REVOKED',revoked_at=?,updated_at=?
                    WHERE project_id=? AND agent_id IN ({placeholders})
                      AND status IN ('ASSIGNED','ACCEPTED')
                """,(stamp,stamp,pid,*owned_agent_ids)).rowcount
                revoked_agent_bindings=c.execute(f"""
                    UPDATE agent_project_bindings
                    SET status='DISABLED',updated_at=?
                    WHERE project_id=? AND agent_id IN ({placeholders}) AND status='ACTIVE'
                """,(stamp,pid,*owned_agent_ids)).rowcount
            else:
                revoked_agent_bindings=0
    
            cancelled_work_packages=c.execute("""
                UPDATE task_work_packages
                SET status='CANCELLED',risk_state='CANCELLED',needs_attention=1,
                    stalled_at=?,stall_reason='Assignee removed from project',updated_at=?
                WHERE project_id=? AND assignee_member_id=? AND status='ACTIVE'
            """,(stamp,stamp,pid,member_id)).rowcount
            cancelled_messages=c.execute("""
                UPDATE messages SET status='CANCELLED'
                WHERE recipient_member_id=? AND tenant_id=? AND status IN ('PENDING','SENT')
                  AND task_id IN (
                    SELECT t.id FROM tasks t JOIN requirements r ON r.id=t.requirement_id
                    WHERE r.project_id=?
                  )
            """,(member_id,project['tenant_id'],pid)).rowcount
    
            collaboration_grants=c.execute("""SELECT id,agent_id,task_id,session_id
                FROM agent_collaboration_grants
                WHERE owner_member_id=? AND project_id=? AND status IN ('AUTHORIZED','ACCEPTED')
                ORDER BY task_id,id""",(member_id,pid)).fetchall()
            revoked_collaboration_grants=0
            for grant in collaboration_grants:
                changed=c.execute("""UPDATE agent_collaboration_grants
                    SET status='REVOKED',revoked_at=?,updated_at=?,revoked_by_member_id=?,
                        revoke_reason='Agent Owner removed from project'
                    WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                    (stamp,stamp,a['id'],grant['id'])).rowcount
                if changed:
                    revoked_collaboration_grants+=1
                    event(c,'agent.collaboration_grant.revoked',a['id'],grant['task_id'],{
                        'grant_id':grant['id'],'session_id':grant['session_id'],
                        'agent_id':grant['agent_id'],'reason':'Agent Owner removed from project',
                        'owner_member_id':member_id},tenant_override=project['tenant_id'])
                    enqueue_member_notification(c,member_id,project['tenant_id'],grant['task_id'],pid,
                        'AGENT_COLLABORATION_GRANT','Agent 协作授权已撤销',
                        f"由于你已退出项目，Agent「{grant['agent_id']}」在 Task「{grant['task_id']}」的协作授权已撤销。",
                        'HIGH',f"agent-collaboration-grant:project-member-removed:{grant['id']}")
    
            pending_approvals=c.execute(
                "SELECT id,requester_member_id,payload FROM project_approvals WHERE project_id=? AND status='PENDING'",
                (pid,)).fetchall()
            cancelled_approvals=0
            for approval in pending_approvals:
                try:
                    approval_payload=json.loads(approval['payload'])
                except (TypeError,ValueError):
                    approval_payload={}
                if approval['requester_member_id']==member_id or approval_payload.get('member_id')==member_id:
                    cancelled_approvals+=c.execute("""
                        UPDATE project_approvals SET status='CANCELLED',decided_by=?,
                            decision_reason='Related member removed from project',decided_at=?
                        WHERE id=? AND status='PENDING'
                    """,(a['id'],stamp,approval['id'])).rowcount
    
            c.execute('DELETE FROM project_members WHERE project_id=? AND member_id=?',(pid,member_id))
            event(c,'project.member.removed',a['id'],None,{
                'project_id':pid,'member_id':member_id,'previous_role':target['role'],
                'removed_assignment_count':removed_assignments,
                'revoked_agent_binding_count':revoked_agent_bindings,
                'revoked_agent_assignment_count':revoked_agent_assignments,
                'revoked_execution_grant_count':revoked_execution_grants,
                'revoked_collaboration_grant_count':revoked_collaboration_grants,
                'cancelled_work_package_count':cancelled_work_packages,
                'cancelled_message_count':cancelled_messages,
                'cancelled_approval_count':cancelled_approvals
            },tenant_override=project['tenant_id'])
            return {'project_id':pid,'member_id':member_id,'removed':True,
                'previous_role':target['role'],'removed_assignment_count':removed_assignments,
                'revoked_agent_binding_count':revoked_agent_bindings,
                'revoked_agent_assignment_count':revoked_agent_assignments,
                'revoked_execution_grant_count':revoked_execution_grants,
                'revoked_collaboration_grant_count':revoked_collaboration_grants,
                'cancelled_work_package_count':cancelled_work_packages,
                'cancelled_message_count':cancelled_messages,
                'cancelled_approval_count':cancelled_approvals}
