"""Platform tenant and member administration API routes."""

import hashlib
import uuid

from fastapi import Header, HTTPException


def register_platform_member_admin_routes(
    app, conn, actor, is_admin, now, event, begin_serialized_write,
    _lock_member_agent_grants, _lock_agent_policy_task, hash_password,
):
    @app.post('/api/v1/tenants')
    def create_tenant(body:dict,authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        name=str(body.get('name','')).strip()
        if not name or len(name)>160: raise HTTPException(422,'Tenant name is required')
        tid='ten_'+uuid.uuid4().hex[:12]
        with conn() as c: c.execute('INSERT INTO tenants(id,name,status,created_at) VALUES(?,?,?,?)',(tid,name,'ACTIVE',now()))
        return {'id':tid,'name':name,'status':'ACTIVE'}
    
    @app.get('/api/v1/tenants')
    def list_tenants(authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        with conn() as c: return [dict(x) for x in c.execute('SELECT * FROM tenants ORDER BY created_at')]
    
    @app.get('/api/v1/members')
    def members(authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        with conn() as c: return [dict(x) for x in c.execute("SELECT id,name,username,role,tenant_id,token_status,password_status,created_at FROM members ORDER BY created_at")]
    @app.get('/api/v1/members/{member_id}')
    def member_detail(member_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        with conn() as c:
            row=c.execute("SELECT id,name,username,role,tenant_id,token_status,password_status,created_at FROM members WHERE id=?",(member_id,)).fetchone()
            if not row: raise HTTPException(404,'Member not found')
            projects=c.execute("""
                SELECT p.id,p.name,pm.role AS project_role,pm.work_function,pm.joined_at
                FROM project_members pm JOIN projects p ON p.id=pm.project_id
                WHERE pm.member_id=? ORDER BY p.created_at DESC
            """,(member_id,)).fetchall()
            return {**dict(row),'projects':[dict(x) for x in projects]}
    
    @app.post('/api/v1/members/{member_id}/disable')
    def disable_member(member_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        if member_id==a['id']: raise HTTPException(409,'The active platform administrator cannot disable their own account')
        with conn() as c:
            begin_serialized_write(c)
            # Lock order is Member advisory lock -> sorted Task row locks. Grant
            # creation takes the same advisory lock before its Task row lock.
            _lock_member_agent_grants(c,member_id)
            target=c.execute('SELECT tenant_id FROM members WHERE id=?',(member_id,)).fetchone()
            if not target: raise HTTPException(404,'Member not found')
            owned_agents=c.execute("SELECT id FROM agents WHERE owner_member_id=? AND tenant_id=? ORDER BY id",
                (member_id,target['tenant_id'])).fetchall()
            affected_tasks=c.execute("""SELECT task_id FROM agent_task_assignments
                    WHERE agent_id IN (SELECT id FROM agents WHERE owner_member_id=? AND tenant_id=?)
                      AND status IN ('ASSIGNED','ACCEPTED')
                UNION SELECT task_id FROM agent_task_grants
                    WHERE agent_id IN (SELECT id FROM agents WHERE owner_member_id=? AND tenant_id=?)
                      AND status IN ('AUTHORIZED','ACCEPTED')
                UNION SELECT task_id FROM agent_collaboration_grants
                    WHERE agent_id IN (SELECT id FROM agents WHERE owner_member_id=? AND tenant_id=?)
                      AND status IN ('AUTHORIZED','ACCEPTED')
                UNION SELECT task_id FROM agent_task_grants
                    WHERE human_assignee_member_id=? AND tenant_id=? AND status IN ('AUTHORIZED','ACCEPTED')
                ORDER BY task_id""",
                (member_id,target['tenant_id'],member_id,target['tenant_id'],member_id,target['tenant_id'],member_id,target['tenant_id'])).fetchall()
            for task_row in affected_tasks:
                _lock_agent_policy_task(c,task_row['task_id'])
            # Re-read after all locks: a grant operation that held the advisory lock
            # first must have committed before this point and is included above.
            owned_agents=c.execute("SELECT id FROM agents WHERE owner_member_id=? AND tenant_id=? ORDER BY id",
                (member_id,target['tenant_id'])).fetchall()
            stamp=now()
            c.execute("UPDATE members SET password_status='DISABLED',token_status='REVOKED',token_revoked_at=? WHERE id=?",(stamp,member_id))
            assignee_grants=c.execute("""SELECT id,task_id,agent_id FROM agent_task_grants
                WHERE human_assignee_member_id=? AND owner_member_id<>? AND tenant_id=?
                  AND status IN ('AUTHORIZED','ACCEPTED')""",
                (member_id,member_id,target['tenant_id'])).fetchall()
            for grant in assignee_grants:
                c.execute("""UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=?,
                    revoked_by_member_id=?,revoke_reason='Task assignee account disabled'
                    WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                    (stamp,stamp,a['id'],grant['id']))
                event(c,'agent.task_grant.revoked',a['id'],grant['task_id'],{
                    'grant_id':grant['id'],'agent_id':grant['agent_id'],
                    'reason':'Task assignee account disabled'},tenant_override=target['tenant_id'])
            for agent_row in owned_agents:
                agent_id=agent_row['id']
                c.execute("UPDATE agents SET status='DISABLED',updated_at=? WHERE id=?",(stamp,agent_id))
                c.execute("UPDATE agent_tokens SET status='REVOKED',revoked_at=? WHERE agent_id=? AND status='ACTIVE'",
                    (stamp,agent_id))
                assignments=c.execute("""SELECT id,task_id FROM agent_task_assignments
                    WHERE agent_id=? AND status IN ('ASSIGNED','ACCEPTED')""",(agent_id,)).fetchall()
                for assignment in assignments:
                    c.execute("""UPDATE agent_task_assignments SET status='REVOKED',revoked_at=?,updated_at=?
                        WHERE id=? AND status IN ('ASSIGNED','ACCEPTED')""",(stamp,stamp,assignment['id']))
                    event(c,'task.agent_assignment_revoked',a['id'],assignment['task_id'],{
                        'assignment_id':assignment['id'],'agent_id':agent_id,
                        'reason':'Agent owner account disabled'},tenant_override=target['tenant_id'])
                grants=c.execute("""SELECT id,task_id FROM agent_task_grants
                    WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')""",(agent_id,)).fetchall()
                for grant in grants:
                    c.execute("""UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=?,
                        revoked_by_member_id=?,revoke_reason='Agent owner account disabled'
                        WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                        (stamp,stamp,a['id'],grant['id']))
                    event(c,'agent.task_grant.revoked',a['id'],grant['task_id'],{
                        'grant_id':grant['id'],'agent_id':agent_id,
                        'reason':'Agent owner account disabled'},tenant_override=target['tenant_id'])
                collaboration_grants=c.execute("""SELECT id,task_id,session_id FROM agent_collaboration_grants
                    WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')""",(agent_id,)).fetchall()
                for collaboration_grant in collaboration_grants:
                    c.execute("""UPDATE agent_collaboration_grants SET status='REVOKED',revoked_at=?,
                        updated_at=?,revoked_by_member_id=?,revoke_reason='Agent owner account disabled'
                        WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                        (stamp,stamp,a['id'],collaboration_grant['id']))
                    event(c,'agent.collaboration_grant.revoked',a['id'],collaboration_grant['task_id'],{
                        'grant_id':collaboration_grant['id'],'session_id':collaboration_grant['session_id'],
                        'agent_id':agent_id,'reason':'Agent owner account disabled'},
                        tenant_override=target['tenant_id'])
                event(c,'agent.owner_account_disabled',a['id'],None,{'agent_id':agent_id,
                    'revoked_assignment_count':len(assignments),'revoked_grant_count':len(grants),
                    'revoked_collaboration_grant_count':len(collaboration_grants)},
                    tenant_override=target['tenant_id'])
            event(c,'member.account.disabled',a['id'],None,{'member_id':member_id,
                'disabled_agent_count':len(owned_agents)},tenant_override=target['tenant_id'])
        return {'member_id':member_id,'password_status':'DISABLED','token_status':'REVOKED',
            'disabled_agent_count':len(owned_agents)}
    
    @app.post('/api/v1/members/{member_id}/enable')
    def enable_member(member_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        with conn() as c:
            target=c.execute('SELECT tenant_id,password_hash FROM members WHERE id=?',(member_id,)).fetchone()
            if not target: raise HTTPException(404,'Member not found')
            if not target['password_hash']: raise HTTPException(409,'Member has no password; reset password first')
            stamp=now()
            c.execute("UPDATE members SET password_status='ACTIVE',token_status='REVOKED',token_revoked_at=COALESCE(token_revoked_at,?) WHERE id=?",(stamp,member_id))
            event(c,'member.account.enabled',a['id'],None,{'member_id':member_id},tenant_override=target['tenant_id'])
        return {'member_id':member_id,'password_status':'ACTIVE','token_status':'REVOKED'}
    
    @app.post('/api/v1/members/{member_id}/reset-password')
    def reset_member_password(member_id:str,body:dict,authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        password=str(body.get('password',''))
        if len(password)<12 or len(password)>256: raise HTTPException(422,'Password must be 12-256 characters')
        with conn() as c:
            target=c.execute('SELECT tenant_id FROM members WHERE id=?',(member_id,)).fetchone()
            if not target: raise HTTPException(404,'Member not found')
            stamp=now()
            c.execute("UPDATE members SET password_hash=?,password_status='ACTIVE',token_status='REVOKED',token_revoked_at=? WHERE id=?",(hash_password(password),stamp,member_id))
            event(c,'member.password.reset',a['id'],None,{'member_id':member_id},tenant_override=target['tenant_id'])
        return {'member_id':member_id,'password_status':'ACTIVE','token_status':'REVOKED'}
    
    @app.post('/api/v1/members/{member_id}/revoke-token')
    def revoke_member_token(member_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        with conn() as c:
            target=c.execute('SELECT tenant_id FROM members WHERE id=?',(member_id,)).fetchone()
            if not target: raise HTTPException(404,'Member not found')
            cur=c.execute("UPDATE members SET token_status='REVOKED',token_revoked_at=? WHERE id=?" ,(now(),member_id))
            event(c,'member.token.revoked',a['id'],None,{'member_id':member_id},tenant_override=target['tenant_id'])
        return {'member_id':member_id,'token_status':'REVOKED'}
    
    @app.post('/api/v1/members/{member_id}/rotate-token')
    def rotate_member_token(member_id:str,authorization:str=Header(None)):
        a=actor(authorization)
        if not is_admin(a): raise HTTPException(403,'Platform administrator required')
        token=uuid.uuid4().hex+uuid.uuid4().hex; created=now(); digest=hashlib.sha256(token.encode()).hexdigest()
        with conn() as c:
            target=c.execute('SELECT tenant_id FROM members WHERE id=?',(member_id,)).fetchone()
            if not target: raise HTTPException(404,'Member not found')
            cur=c.execute("UPDATE members SET token=?,token_status='ACTIVE',token_created_at=?,token_revoked_at=NULL WHERE id=?",(digest,created,member_id))
            event(c,'member.token.rotated',a['id'],None,{'member_id':member_id},tenant_override=target['tenant_id'])
        return {'member_id':member_id,'token':token,'token_status':'ACTIVE','token_created_at':created}
