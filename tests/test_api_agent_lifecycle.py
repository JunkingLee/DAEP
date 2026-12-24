from datetime import datetime, timezone
from pathlib import Path
import os
from app.core.database.connection import conn
from tests.api_support import ADMIN, client, setup_project_task, bind_agent_to_task_project
from tests.technical_acceptance_support import scope_technical_task, technical_approve, technical_proof


def test_agent_lifecycle_unbind_rebind_and_audit_attribution_rc9():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    project_a=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC9 Agent Lifecycle A'}).json()
    project_b=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC9 Agent Lifecycle B'}).json()
    pid_a,pid_b=project_a['id'],project_b['id']
    owner=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC9 Task Owner'})
    assert owner.status_code==200,owner.text
    owner_id=owner.json()['id']
    owner_headers={'Authorization':'Bearer '+owner.json()['token']}

    req_a=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid_a,'title':'RC9 Agent lifecycle requirement',
        'acceptance_criteria':['Agent delivery artifact is present']}).json()
    task_a=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':req_a['id'],'title':'RC9 Agent lifecycle task',
        'assignee_member_ids':[owner_id]}).json()
    tid_a=task_a['id']
    req_b=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid_b,'title':'RC9 Agent isolation requirement'}).json()
    task_b=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':req_b['id'],'title':'RC9 Agent isolation task',
        'assignee_member_ids':[owner_id]}).json()
    tid_b=task_b['id']

    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'RC9 lifecycle Agent','description':'unbind/rebind regression'})
    assert created.status_code==200,created.text
    agent=created.json()
    agent_id=agent['agent']['id']
    agent_h={'Authorization':'Bearer '+agent['token']}

    # Active project binding is required at grant issuance; the explicit task grant survives later unbinding.
    assert client.post(f'/api/v1/agents/{agent_id}/projects',headers=ADMIN,json={
        'project_id':pid_b,'role':'member','work_function':'developer'}).status_code==200
    cross=client.post(f'/api/v1/tasks/{tid_a}/agent-assignments',headers=ADMIN,json={
        'agent_id':agent_id})
    assert cross.status_code==409,cross.text

    assert client.post(f'/api/v1/agents/{agent_id}/projects',headers=ADMIN,json={
        'project_id':pid_a,'role':'member','work_function':'developer'}).status_code==200
    assigned=client.post(f'/api/v1/tasks/{tid_a}/agent-assignments',headers=ADMIN,json={
        'agent_id':agent_id})
    assert assigned.status_code==200,assigned.text
    assignment_id=assigned.json()['id']
    accepted=client.post(f'/api/v1/agent-assignments/{assignment_id}/accept',headers=agent_h)
    assert accepted.status_code==200,accepted.text

    bind_agent_to_task_project(agent_id, tid_a)

    grant=client.post(f'/api/v1/tasks/{tid_a}/agent-grants',headers=owner_headers,json={
        'agent_id':agent_id,'requested_scope':['task.read','task.progress.report','task.artifact.submit']})
    assert grant.status_code==200,grant.text
    accepted_grant=client.post(f"/api/v1/agent-grants/{grant.json()['id']}/accept",headers=agent_h)
    assert accepted_grant.status_code==200,accepted_grant.text

    # Artifact submission and reads use the owner-issued Grant, independent of project binding.
    artifact=client.post(f'/api/v1/tasks/{tid_a}/artifacts',headers=agent_h,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/rc9-agent',
        'commit_sha':'a9e0001','metadata':{'source':'agent'}})
    assert artifact.status_code==200,artifact.text
    assert client.get(f'/api/v1/tasks/{tid_a}/artifacts',headers=agent_h).status_code==200
    assert client.get(f'/api/v1/tasks/{tid_a}/artifact-versions',headers=agent_h).status_code==200
    assert client.get(f'/api/v1/tasks/{tid_a}/artifact-quality',headers=agent_h).status_code==200
    audit=client.get(f'/api/v1/projects/{pid_a}/audit',headers=ADMIN)
    assert audit.status_code==200,audit.text
    submitted=[x for x in audit.json()['items'] if x['event_type']=='artifact.submitted'
               and x['task_id']==tid_a]
    assert submitted
    assert submitted[0]['actor_member_id'] is None
    assert submitted[0]['payload']['actor_type']=='AGENT'
    assert submitted[0]['payload']['agent_id']==agent_id

    # Removing a project binding revokes the legacy assignment but does not revoke
    # the independently owner-authorized AgentTaskGrant.
    unbound=client.delete(f'/api/v1/agents/{agent_id}/projects/{pid_a}',headers=ADMIN)
    assert unbound.status_code==200,unbound.text
    assert unbound.json()['revoked_assignment_count']==1
    mine=client.get('/api/v1/agents/me/tasks',headers=agent_h)
    assert mine.status_code==200 and mine.json()['items']==[]
    with conn() as c:
        legacy=c.execute('SELECT status FROM agent_task_assignments WHERE id=?',(assignment_id,)).fetchone()
        grant_state=c.execute('SELECT status FROM agent_task_grants WHERE id=?',(grant.json()['id'],)).fetchone()
    assert legacy['status']=='REVOKED'
    assert grant_state['status']=='ACCEPTED'
    assert client.get(f'/api/v1/tasks/{tid_a}',headers=agent_h).status_code==200
    progress=client.post(f'/api/v1/tasks/{tid_a}/progress',headers=agent_h,json={'progress':35})
    assert progress.status_code==200,progress.text

    rebound=client.post(f'/api/v1/agents/{agent_id}/projects',headers=ADMIN,json={
        'project_id':pid_a,'role':'member','work_function':'developer'})
    assert rebound.status_code==200,rebound.text
    mine_again=client.get('/api/v1/agents/me/tasks',headers=agent_h)
    assert mine_again.status_code==200 and mine_again.json()['items']==[]
    # Rebinding restores only legacy project visibility; the Grant remains the execution authority.
    assert client.get(f'/api/v1/tasks/{tid_a}',headers=agent_h).status_code==200
    rows=client.get(f'/api/v1/tasks/{tid_a}/agent-assignments',headers=ADMIN)
    assert rows.status_code==200
    restored=[x for x in rows.json()['items'] if x['id']==assignment_id]
    assert restored and restored[0]['status']=='REVOKED'

    reassigned=client.post(f'/api/v1/tasks/{tid_a}/agent-assignments',headers=ADMIN,json={
        'agent_id':agent_id})
    assert reassigned.status_code==200,reassigned.text
    new_assignment_id=reassigned.json()['id']
    assert new_assignment_id!=assignment_id
    accepted_legacy=client.post(f'/api/v1/agent-assignments/{new_assignment_id}/accept',headers=agent_h)
    assert accepted_legacy.status_code==200 and accepted_legacy.json()['status']=='ACCEPTED'
    scope = scope_technical_task(tid_a)
    delivered=client.post(f'/api/v1/tasks/{tid_a}/artifacts',headers=agent_h,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/rc9-agent-final',
        'commit_sha':'a9e0002','metadata':{'acceptance_criterion':0},'technical_acceptance':technical_proof(scope)})
    assert delivered.status_code==200,delivered.text

    # Agent progress can report implementation state but cannot request human review.
    requested_review=client.post(f'/api/v1/tasks/{tid_a}/progress',headers=agent_h,json={
        'progress':100,'note':'Implementation and evidence delivered'})
    assert requested_review.status_code==403,requested_review.text
    admin_progress=client.post(f'/api/v1/tasks/{tid_a}/progress',headers=ADMIN,json={
        'progress':100,'note':'Human review requested'})
    assert admin_progress.status_code==200,admin_progress.text
    agent_approval=client.post(f'/api/v1/tasks/{tid_a}/review',headers=agent_h,json={
        'decision':'APPROVE'})
    assert agent_approval.status_code==403,agent_approval.text
    technical_approve(delivered.json()['artifact_version_id'], scope)
    human_review=client.post(f'/api/v1/tasks/{tid_a}/review',headers=ADMIN,json={
        'decision':'APPROVE','comment':'Reviewed Agent delivery evidence'})
    assert human_review.status_code==200 and human_review.json()['status']=='DONE'
    accepted_requirement=client.post(f"/api/v1/requirements/{req_a['id']}/acceptance",
        headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0],
                            'comment':'Verified Agent artifact and human task review'})
    assert accepted_requirement.status_code==200
    assert accepted_requirement.json()['status']=='ACCEPTED'
    with conn() as c:
        legacy_final=c.execute('SELECT status FROM agent_task_assignments WHERE id=?',
            (new_assignment_id,)).fetchone()
        grant_final=c.execute('SELECT status FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
    assert legacy_final['status']=='COMPLETED'
    # Once the Task reaches DONE, its independently authorized Grant is completed as well.
    assert grant_final['status']=='COMPLETED'



def test_agent_assignment_active_uniqueness_and_state_machine():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    pid,_,_,tid=setup_project_task()
    created=client.post('/api/v1/agents',headers=ADMIN,json={'name':'Assignment State Agent'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']; agent_token=created.json()['token']
    assert client.post(f"/api/v1/agents/{agent['id']}/projects",headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'}).status_code==200
    first=client.post(f'/api/v1/tasks/{tid}/agent-assignments',headers=ADMIN,json={'agent_id':agent['id']})
    assert first.status_code==200,first.text
    assignment_id=first.json()['id']
    duplicate=client.post(f'/api/v1/tasks/{tid}/agent-assignments',headers=ADMIN,json={'agent_id':agent['id']})
    assert duplicate.status_code==409,duplicate.text

    ah={'Authorization':'Bearer '+agent_token}
    accepted=client.post(f'/api/v1/agent-assignments/{assignment_id}/accept',headers=ah)
    assert accepted.status_code==200 and accepted.json()['status']=='ACCEPTED'
    accepted_again=client.post(f'/api/v1/agent-assignments/{assignment_id}/accept',headers=ah)
    assert accepted_again.status_code==200 and accepted_again.json()['status']=='ACCEPTED'

    revoked=client.post(f'/api/v1/agent-assignments/{assignment_id}/revoke',headers=ADMIN,json={'reason':'state machine test'})
    assert revoked.status_code==200 and revoked.json()['status']=='REVOKED'
    revoke_again=client.post(f'/api/v1/agent-assignments/{assignment_id}/revoke',headers=ADMIN,json={'reason':'duplicate revoke'})
    assert revoke_again.status_code==409,revoke_again.text

    second=client.post(f'/api/v1/tasks/{tid}/agent-assignments',headers=ADMIN,json={'agent_id':agent['id']})
    assert second.status_code==200,second.text
    assert second.json()['id']!=assignment_id

    other=client.post('/api/v1/agents',headers=ADMIN,json={'name':'Competing Assignment Agent'})
    assert other.status_code==200,other.text
    assert client.post(f"/api/v1/agents/{other.json()['agent']['id']}/projects",headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'}).status_code==200
    competing=client.post(f'/api/v1/tasks/{tid}/agent-assignments',headers=ADMIN,json={
        'agent_id':other.json()['agent']['id']})
    assert competing.status_code==409,competing.text
    assert competing.json()['detail']['message']=='Task already has an active Agent assignment'

    with conn() as c:
        indexes=c.execute("SELECT indexname AS name FROM pg_indexes WHERE schemaname='public' AND indexname='uq_agent_task_assignments_active'").fetchall()
    assert indexes



def test_project_planning_role_is_independent_of_work_function():
    pid, developer_id, developer_token, _ = setup_project_task()
    participants=[]
    for name,role,function in (('Product member','member','product'),
                               ('Product manager','manager','product'),
                               ('Tester manager','manager','tester'),
                               ('Product reviewer','reviewer','product')):
        created=client.post('/api/v1/members',headers=ADMIN,json={'name':name})
        assert created.status_code==200,created.text
        body=created.json()
        added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
            'member_id':body['id'],'role':role,'work_function':function})
        assert added.status_code==200,added.text
        participants.append((body['id'],{'Authorization':'Bearer '+body['token']},role))
    participants.append((developer_id,{'Authorization':'Bearer '+developer_token},'member'))
    requirement=client.post('/api/v1/requirements',headers=ADMIN,json={'project_id':pid,'title':'Existing requirement'})
    assert requirement.status_code==200,requirement.text
    def check():
        for mid,headers,role in participants:
            expected=200 if role=='manager' else 403
            planned=client.post('/api/v1/requirements',headers=headers,json={'project_id':pid,'title':'Role planned requirement'})
            assert planned.status_code==expected,planned.text
            task=client.post('/api/v1/tasks',headers=headers,json={
                'requirement_id':requirement.json()['id'],'title':'Role planned task',
                'assignee_member_ids':[developer_id]})
            assert task.status_code==expected,task.text
    check()
    for mid,_,_ in participants:
        changed=client.patch(f'/api/v1/projects/{pid}/members/{mid}/function',headers=ADMIN,json={'work_function':'architect'})
        assert changed.status_code==200,changed.text
    check()


def test_rc41_member_credentials_never_revive_after_disable_enable_or_disabled_rotation():
    created=client.post('/api/v1/members',headers=ADMIN,json={
        'name':'Credential Lifecycle','username':'credential.lifecycle',
        'password':'InitialStrongPassw0rd!'})
    assert created.status_code==200,created.text
    member_id=created.json()['id']

    login=client.post('/api/v1/auth/login',json={
        'username':'credential.lifecycle','password':'InitialStrongPassw0rd!'})
    assert login.status_code==200,login.text
    original_token=login.json()['access_token']
    original_headers={'Authorization':'Bearer '+original_token}
    assert client.get('/api/v1/me',headers=original_headers).status_code==200

    disabled=client.post(f'/api/v1/members/{member_id}/disable',headers=ADMIN)
    assert disabled.status_code==200,disabled.text
    assert client.get('/api/v1/me',headers=original_headers).status_code==401
    assert client.post('/api/v1/auth/login',json={
        'username':'credential.lifecycle','password':'InitialStrongPassw0rd!'}).status_code==401

    enabled=client.post(f'/api/v1/members/{member_id}/enable',headers=ADMIN)
    assert enabled.status_code==200,enabled.text
    assert enabled.json()['token_status']=='REVOKED'
    assert client.get('/api/v1/me',headers=original_headers).status_code==401

    # Rotating a token while the account is disabled must not bypass account status.
    assert client.post(f'/api/v1/members/{member_id}/disable',headers=ADMIN).status_code==200
    rotated_while_disabled=client.post(f'/api/v1/members/{member_id}/rotate-token',headers=ADMIN)
    assert rotated_while_disabled.status_code==200,rotated_while_disabled.text
    disabled_rotation_headers={'Authorization':'Bearer '+rotated_while_disabled.json()['token']}
    assert client.get('/api/v1/me',headers=disabled_rotation_headers).status_code==401
    assert client.post(f'/api/v1/members/{member_id}/enable',headers=ADMIN).status_code==200
    assert client.get('/api/v1/me',headers=disabled_rotation_headers).status_code==401

    # A fresh login issues a new token; password reset also revokes machine credentials.
    fresh_login=client.post('/api/v1/auth/login',json={
        'username':'credential.lifecycle','password':'InitialStrongPassw0rd!'})
    assert fresh_login.status_code==200,fresh_login.text
    fresh_token=fresh_login.json()['access_token']
    fresh_headers={'Authorization':'Bearer '+fresh_token}
    assert client.get('/api/v1/me',headers=fresh_headers).status_code==200
    reset=client.post(f'/api/v1/members/{member_id}/reset-password',headers=ADMIN,
        json={'password':'ReplacementStrongPassw0rd!'})
    assert reset.status_code==200,reset.text
    assert reset.json()['token_status']=='REVOKED'
    assert client.get('/api/v1/me',headers=fresh_headers).status_code==401
    assert client.post('/api/v1/auth/login',json={
        'username':'credential.lifecycle','password':'InitialStrongPassw0rd!'}).status_code==401
    replacement_login=client.post('/api/v1/auth/login',json={
        'username':'credential.lifecycle','password':'ReplacementStrongPassw0rd!'})
    assert replacement_login.status_code==200,replacement_login.text
    replacement_headers={'Authorization':'Bearer '+replacement_login.json()['access_token']}
    assert client.get('/api/v1/me',headers=replacement_headers).status_code==200

    db=conn()
    audit_types={row[0] for row in db.execute(
        "SELECT event_type FROM events WHERE payload LIKE ?",
        ('%'+member_id+'%',)).fetchall()}
    db.close()
    assert {'member.account.disabled','member.account.enabled',
            'member.password.reset'} <= audit_types


def test_rc41_project_member_removal_cleans_assignments_and_preserves_owner_guard():
    pid,member_id,member_token,task_id=setup_project_task()
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'Removal Manager'})
    assert manager.status_code==200,manager.text
    added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager.json()['id'],'role':'manager','work_function':'developer'})
    assert added.status_code==200,added.text
    manager_headers={'Authorization':'Bearer '+manager.json()['token']}
    member_headers={'Authorization':'Bearer '+member_token}

    # Create a real accepted CollaborationGrant owned by the departing Member.
    owned_agent=client.post('/api/v1/agents',headers=member_headers,json={
        'name':'Member Exit Collaboration Agent','description':'revoked when owner leaves project'})
    assert owned_agent.status_code==200,owned_agent.text
    session=client.get(f'/api/v1/tasks/{task_id}/collaboration-session',headers=member_headers)
    assert session.status_code==200,session.text
    collab_grant=client.post(f'/api/v1/tasks/{task_id}/collaboration-grants',headers=member_headers,json={
        'agent_id':owned_agent.json()['agent']['id'],
        'scopes':['session.read','session.message.send']})
    assert collab_grant.status_code==200,collab_grant.text
    accepted_collab=client.post(f"/api/v1/collaboration-grants/{collab_grant.json()['id']}/accept",
        headers={'Authorization':'Bearer '+owned_agent.json()['token']})
    assert accepted_collab.status_code==200,accepted_collab.text

    # Existing membership writes cannot overwrite a role; role changes use a dedicated route.
    direct_change=client.post(f'/api/v1/projects/{pid}/members',headers=manager_headers,json={
        'member_id':member_id,'role':'reviewer','work_function':'tester'})
    assert direct_change.status_code==409,direct_change.text

    owner_id=client.get('/api/v1/me',headers=ADMIN).json()['id']
    owner_removal=client.delete(f'/api/v1/projects/{pid}/members/{owner_id}',headers=manager_headers)
    assert owner_removal.status_code==403,owner_removal.text

    # Seed all project-scoped collaboration records owned by this member.
    db=conn()
    tenant_id=db.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()['tenant_id']
    requirement_id=db.execute('SELECT requirement_id FROM tasks WHERE id=?',(task_id,)).fetchone()['requirement_id']
    child_id='tsk_member_exit_'+os.urandom(4).hex()
    agent_id='agt_member_exit_'+os.urandom(4).hex()
    package_id='wp_member_exit_'+os.urandom(4).hex()
    assignment_id='ata_member_exit_'+os.urandom(4).hex()
    stamp=datetime.now(timezone.utc).isoformat()
    db.execute('INSERT INTO tasks(id,requirement_id,title,description,status,progress,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
        (child_id,requirement_id,'Member-owned package','', 'IN_PROGRESS',20,stamp,stamp))
    db.execute('INSERT INTO agents(id,owner_member_id,tenant_id,name,description,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
        (agent_id,member_id,tenant_id,'member-exit-agent','', 'ACTIVE',stamp,stamp))
    db.execute('INSERT INTO agent_project_bindings(project_id,agent_id,tenant_id,role,work_function,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
        (pid,agent_id,tenant_id,'member','developer','ACTIVE',stamp,stamp))
    db.execute('INSERT INTO agent_task_assignments(id,task_id,project_id,agent_id,tenant_id,assigned_by_member_id,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
        (assignment_id,child_id,pid,agent_id,tenant_id,manager.json()['id'],'ACCEPTED',stamp,stamp))
    db.execute('INSERT INTO task_work_packages(id,parent_task_id,child_task_id,project_id,tenant_id,assignee_member_id,agent_name,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
        (package_id,task_id,child_id,pid,tenant_id,member_id,'member-exit-agent','ACTIVE',stamp,stamp))
    message_id='msg_member_exit_'+os.urandom(4).hex()
    db.execute('INSERT INTO messages(id,recipient_member_id,tenant_id,task_id,message_type,title,content,priority,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
        (message_id,member_id,tenant_id,child_id,'WORK_PACKAGE_ASSIGNED','Exit package','{}','HIGH','PENDING',stamp))
    db.commit()
    db.close()

    role_request=client.post(f'/api/v1/projects/{pid}/role-change-requests/self',headers=member_headers,
        json={'new_role':'reviewer','reason':'Review access requested'})
    assert role_request.status_code==200,role_request.text

    removed=client.delete(f'/api/v1/projects/{pid}/members/{member_id}',headers=manager_headers)
    assert removed.status_code==200,removed.text
    assert removed.json()['removed'] is True
    assert removed.json()['removed_assignment_count']==1
    assert removed.json()['revoked_agent_binding_count']==1
    assert removed.json()['revoked_agent_assignment_count']==1
    assert removed.json()['revoked_collaboration_grant_count']==1
    assert removed.json()['cancelled_work_package_count']==1
    assert removed.json()['cancelled_message_count']==3
    assert removed.json()['cancelled_approval_count']==1
    assert client.get('/api/v1/projects',headers=member_headers).json()==[]
    assert client.get(f'/api/v1/tasks/{task_id}',headers=member_headers).status_code==403
    assert client.get('/api/v1/me/tasks',headers=member_headers).json()==[]

    # A project cannot be left without an owner, even for the platform administrator.
    last_owner=client.delete(f'/api/v1/projects/{pid}/members/{owner_id}',headers=ADMIN)
    assert last_owner.status_code==409,last_owner.text

    db=conn()
    assert db.execute('SELECT status FROM task_work_packages WHERE id=?',(package_id,)).fetchone()[0]=='CANCELLED'
    assert db.execute('SELECT status FROM agent_project_bindings WHERE project_id=? AND agent_id=?',(pid,agent_id)).fetchone()[0]=='DISABLED'
    assert db.execute('SELECT status FROM agent_task_assignments WHERE id=?',(assignment_id,)).fetchone()[0]=='REVOKED'
    assert db.execute('SELECT status FROM agent_collaboration_grants WHERE id=?',(collab_grant.json()['id'],)).fetchone()[0]=='REVOKED'
    assert db.execute("SELECT 1 FROM events WHERE event_type='agent.collaboration_grant.revoked' AND payload LIKE ?",
        ('%'+collab_grant.json()['id']+'%',)).fetchone() is not None
    assert db.execute('SELECT status FROM messages WHERE id=?',(message_id,)).fetchone()[0]=='CANCELLED'
    assert db.execute('SELECT status FROM project_approvals WHERE id=?',(role_request.json()['approval_id'],)).fetchone()[0]=='CANCELLED'
    assert db.execute('SELECT 1 FROM assignments WHERE task_id=? AND member_id=?',
        (task_id,member_id)).fetchone() is None
    assert db.execute('SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',
        (pid,member_id)).fetchone() is None
    assert db.execute("SELECT 1 FROM events WHERE event_type='project.member.removed' AND payload LIKE ?",
        ('%'+member_id+'%',)).fetchone() is not None
    db.close()


def test_rc42_agent_project_binding_requires_owner_consent_and_is_project_scoped():
    project_a=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC42 Agent Consent A'}).json()
    project_b=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC42 Agent Consent B'}).json()
    pid_a,pid_b=project_a['id'],project_b['id']

    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC42 Project Manager'}).json()
    owner=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC42 Agent Owner'}).json()
    manager_h={'Authorization':'Bearer '+manager['token']}
    owner_h={'Authorization':'Bearer '+owner['token']}

    for pid in (pid_a,pid_b):
        assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
            'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':owner['id'],'role':'manager'}).status_code==200

    req_a=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid_a,'title':'RC42 project A requirement'}).json()
    req_b=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid_b,'title':'RC42 project B requirement'}).json()
    task_a=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':req_a['id'],'title':'RC42 project A task'}).json()
    task_b=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':req_b['id'],'title':'RC42 project B task'}).json()

    created=client.post('/api/v1/agents',headers=owner_h,json={
        'name':'RC42 privately owned Agent','description':'consent boundary'})
    assert created.status_code==200,created.text
    agent_id=created.json()['agent']['id']
    agent_h={'Authorization':'Bearer '+created.json()['token']}

    # Project manager authority alone must not expose another member's Agent.
    denied=client.post(f'/api/v1/agents/{agent_id}/projects',headers=manager_h,json={
        'project_id':pid_a,'role':'member','work_function':'developer'})
    assert denied.status_code==403,denied.text
    assert client.get(f'/api/v1/agents/{agent_id}',headers=manager_h).status_code==403
    assert all(x['id']!=agent_id for x in client.get('/api/v1/agents',headers=manager_h).json())

    # The Agent owner explicitly consents while holding project governance
    # authority. Thereafter the project manager may allocate scoped work.
    bound=client.post(f'/api/v1/agents/{agent_id}/projects',headers=owner_h,json={
        'project_id':pid_a,'role':'member','work_function':'developer'})
    assert bound.status_code==200,bound.text
    assert bound.json()['status']=='PENDING'
    self_approval=client.post(f"/api/v1/agent-project-binding-requests/{bound.json()['id']}/approve",
        headers=owner_h,json={'review_note':'self approval must be denied'})
    assert self_approval.status_code==403,self_approval.text
    approved=client.post(f"/api/v1/agent-project-binding-requests/{bound.json()['id']}/approve",
        headers=manager_h,json={'review_note':'Independent project manager approval'})
    assert approved.status_code==200,approved.text
    assert approved.json()['status']=='APPROVED'
    assigned=client.post(f'/api/v1/tasks/{task_a["id"]}/agent-assignments',headers=manager_h,json={
        'agent_id':agent_id})
    assert assigned.status_code==200,assigned.text
    accepted=client.post(f'/api/v1/agent-assignments/{assigned.json()["id"]}/accept',headers=agent_h)
    assert accepted.status_code==200,accepted.text

    # A valid binding and accepted assignment in project A confer no rights
    # to project B, even when the same human manager manages both projects.
    cross=client.post(f'/api/v1/tasks/{task_b["id"]}/agent-assignments',headers=manager_h,json={
        'agent_id':agent_id})
    assert cross.status_code==409,cross.text
    context=client.get('/api/v1/mcp/context',headers=agent_h)
    assert context.status_code==200,context.text
    assert [x['project_id'] for x in context.json()['projects']]==[pid_a]
    mine=client.get('/api/v1/agents/me/tasks',headers=agent_h)
    assert mine.status_code==200, mine.text
    assert [x['task_id'] for x in mine.json()['items']]==[task_a['id']]


def test_agent_token_revocation_releases_active_assignments():
    pid,_,_,tid=setup_project_task()
    created=client.post('/api/v1/agents',headers=ADMIN,json={'name':'Token Revocation Agent'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']; token=created.json()['token']
    agent_id=agent['id']
    assert client.post(f'/api/v1/agents/{agent_id}/projects',headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'}).status_code==200

    assigned=client.post(f'/api/v1/tasks/{tid}/agent-assignments',headers=ADMIN,json={'agent_id':agent_id})
    assert assigned.status_code==200,assigned.text
    assignment_id=assigned.json()['id']
    ah={'Authorization':'Bearer '+token}
    accepted=client.post(f'/api/v1/agent-assignments/{assignment_id}/accept',headers=ah)
    assert accepted.status_code==200,accepted.text

    revoked=client.post(f'/api/v1/agents/{agent_id}/tokens/revoke',headers=ADMIN)
    assert revoked.status_code==200,revoked.text
    assert revoked.json()['revoked_assignment_count']==1
    assert client.get('/api/v1/agents/me/tasks',headers=ah).status_code==401
    with conn() as c:
        row=c.execute('SELECT status FROM agent_task_assignments WHERE id=?',(assignment_id,)).fetchone()
        events=c.execute("""SELECT event_type,payload FROM events
            WHERE event_type IN ('agent.token.revoked','task.agent_assignment_revoked')
            AND payload LIKE ?""",('%'+assignment_id+'%',)).fetchall()
    assert row['status']=='REVOKED'
    assert any(x['event_type']=='task.agent_assignment_revoked' for x in events)

    # A later credential rotation restores authentication, not the old grant.
    rotated=client.post(f'/api/v1/agents/{agent_id}/tokens/rotate',headers=ADMIN)
    assert rotated.status_code==200,rotated.text
    new_headers={'Authorization':'Bearer '+rotated.json()['token']}
    assert client.get('/api/v1/agents/me/tasks',headers=new_headers).json()['items']==[]
    new_assignment=client.post(f'/api/v1/tasks/{tid}/agent-assignments',headers=ADMIN,json={'agent_id':agent_id})
    assert new_assignment.status_code==200,new_assignment.text
    assert new_assignment.json()['id']!=assignment_id

def test_agent_assignment_heartbeat_and_stale_recovery():
    pid,_,_,tid=setup_project_task()
    created=client.post('/api/v1/agents',headers=ADMIN,json={'name':'Heartbeat Recovery Agent'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']; token=created.json()['token']
    agent_id=agent['id']
    assert client.post(f'/api/v1/agents/{agent_id}/projects',headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'}).status_code==200
    assigned=client.post(f'/api/v1/tasks/{tid}/agent-assignments',headers=ADMIN,json={'agent_id':agent_id})
    assert assigned.status_code==200,assigned.text
    assignment_id=assigned.json()['id']
    ah={'Authorization':'Bearer '+token}
    accepted=client.post(f'/api/v1/agent-assignments/{assignment_id}/accept',headers=ah)
    assert accepted.status_code==200,accepted.text

    # Agent heartbeats are restricted to its own accepted grant.
    heartbeat=client.post(f'/api/v1/agent-assignments/{assignment_id}/heartbeat',headers=ah)
    assert heartbeat.status_code==200,heartbeat.text
    assert heartbeat.json()['status']=='ACCEPTED'
    too_soon=client.post(f'/api/v1/agent-assignments/{assignment_id}/recover',headers=ADMIN,json={
        'stale_after_minutes':5,'reason':'Premature recovery'})
    assert too_soon.status_code==409,too_soon.text

    # Simulate an Agent that stopped heartbeating. Recovery is an explicit
    # manager action and preserves the old assignment as an auditable record.
    db=conn()
    db.execute("UPDATE agent_task_assignments SET updated_at='2000-01-01T00:00:00+00:00' WHERE id=?",(assignment_id,))
    db.commit(); db.close()
    recovered=client.post(f'/api/v1/agent-assignments/{assignment_id}/recover',headers=ADMIN,json={
        'stale_after_minutes':5,'reason':'Agent heartbeat timed out'})
    assert recovered.status_code==200,recovered.text
    assert recovered.json()['status']=='REVOKED'
    assert recovered.json()['previous_status']=='ACCEPTED'
    assert client.post(f'/api/v1/tasks/{tid}/progress',headers=ah,json={
        'progress':50,'note':'Old Agent must no longer write'}).status_code==403
    assert client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ah,json={
        'artifact_type':'late-delivery','uri':'https://example.invalid/late','commit_sha':'',
        'metadata':{'source':'revoked-agent'}}).status_code==403
    assert client.post(f'/api/v1/tasks/{tid}/blocked',headers=ah,json={
        'reason':'Late blocked report from revoked Agent'}).status_code==403

    replacement=client.post(f'/api/v1/tasks/{tid}/agent-assignments',headers=ADMIN,json={'agent_id':agent_id})
    assert replacement.status_code==200,replacement.text
    assert replacement.json()['id']!=assignment_id
    with conn() as c:
        old=c.execute('SELECT status FROM agent_task_assignments WHERE id=?',(assignment_id,)).fetchone()
        audit=c.execute("SELECT 1 FROM events WHERE event_type='task.agent_assignment_recovered' AND task_id=? AND payload LIKE ?",
            (tid,'%'+assignment_id+'%')).fetchone()
    assert old['status']=='REVOKED'
    assert audit is not None

def test_agent_assignment_recovery_controls_are_visible_in_task_detail():
    frontend=Path('web2.0/src/components/modals/TaskDetailModal.vue').read_text(encoding='utf-8')
    assert '/agent-assignments' in frontend
    assert 'agentAssignments' in frontend
    assert 'recoverAgentAssignment' in frontend
    assert '/recover' in frontend
    assert 'Agent 任务指派' in frontend
    assert 'assignAgentToTask' in frontend
