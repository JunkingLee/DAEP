import json
from app.main import app
from app.core.database.connection import begin_serialized_write, conn
from app.core.time import now
from tests.api_support import ADMIN, client, setup_project_task, bind_agent_to_task_project


def test_agent_unbind_enforces_project_tenant_boundary():
    from app.api.agents.identity import ensure_agent_schema
    import uuid
    ensure_agent_schema(conn)
    suffix=uuid.uuid4().hex[:10]

    # Create an isolated second tenant and an Agent owned inside it.
    tenant=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Agent Isolation '+suffix})
    assert tenant.status_code==200,tenant.text
    tenant_id=tenant.json()['id']
    member=client.post('/api/v1/members',headers=ADMIN,json={
        'name':'Tenant Agent Owner '+suffix,'tenant_id':tenant_id})
    assert member.status_code==200,member.text
    tenant_headers={'Authorization':'Bearer '+member.json()['token']}
    tenant_project=client.post('/api/v1/projects',headers=ADMIN,json={
        'name':'Tenant B Agent Project '+suffix,'tenant_id':tenant_id})
    assert tenant_project.status_code==200,tenant_project.text
    tenant_project_id=tenant_project.json()['id']
    tenant_approver=client.post('/api/v1/members',headers=ADMIN,json={
        'name':'Tenant Project Approver '+suffix,'tenant_id':tenant_id})
    assert tenant_approver.status_code==200,tenant_approver.text
    tenant_approver_headers={'Authorization':'Bearer '+tenant_approver.json()['token']}
    tenant_approver_membership=client.post(
        f'/api/v1/projects/{tenant_project_id}/members',headers=ADMIN,json={
            'member_id':tenant_approver.json()['id'],'role':'manager','work_function':'product'})
    assert tenant_approver_membership.status_code==200,tenant_approver_membership.text
    membership=client.post(f'/api/v1/projects/{tenant_project_id}/members',headers=ADMIN,json={
        'member_id':member.json()['id'],'role':'manager','work_function':'developer'})
    assert membership.status_code==200,membership.text
    created=client.post('/api/v1/agents',headers=tenant_headers,json={
        'name':'Tenant B Private Agent '+suffix})
    assert created.status_code==200,created.text
    agent_id=created.json()['agent']['id']
    agent_token=created.json()['token']

    # A platform admin operating in tenant-default must not unbind or even
    # address the other tenant's Agent through a project in tenant-default.
    local_project=client.post('/api/v1/projects',headers=ADMIN,json={
        'name':'Tenant Default Project '+suffix})
    assert local_project.status_code==200,local_project.text
    local_project_id=local_project.json()['id']
    cross_tenant_unbind=client.delete(
        f'/api/v1/agents/{agent_id}/projects/{local_project_id}',headers=ADMIN)
    assert cross_tenant_unbind.status_code==404,cross_tenant_unbind.text

    # The legitimate tenant owner can bind the Agent only to its own tenant's
    # project, and the MCP context must expose only that tenant's binding.
    bound=client.post(f'/api/v1/agents/{agent_id}/projects',headers=tenant_headers,json={
        'project_id':tenant_project_id,'role':'member','work_function':'developer'})
    assert bound.status_code==200,bound.text
    assert bound.json()['status']=='PENDING'
    approved=client.post(
        f"/api/v1/agent-project-binding-requests/{bound.json()['id']}/approve",
        headers=tenant_approver_headers,json={'review_note':'Tenant project manager approval'})
    assert approved.status_code==200,approved.text
    context=client.get('/api/v1/mcp/context',headers={'Authorization':'Bearer '+agent_token})
    assert context.status_code==200,context.text
    assert context.json()['tenant_id']==tenant_id
    assert {item['project_id'] for item in context.json()['projects']}=={tenant_project_id}
    removed=client.delete(
        f'/api/v1/agents/{agent_id}/projects/{tenant_project_id}',headers=tenant_headers)
    assert removed.status_code==200,removed.text



def test_rc46_agent_task_grants_initial_schema_contract():
    import sqlite3
    from pathlib import Path
    import subprocess
    root=Path(__file__).resolve().parents[1]
    heads=subprocess.check_output(['alembic','heads'],cwd=root,text=True)
    history=subprocess.check_output(['alembic','history'],cwd=root,text=True)
    assert '0051_rc61_agent_identity_scope' in history
    assert '(head)' in heads
    migration=(root/'alembic/versions/0036_rc46_agent_task_grants.py').read_text()
    assert 'ENABLE ROW LEVEL SECURITY' in migration
    assert 'FORCE ROW LEVEL SECURITY' in migration
    assert 'daep_tenant_visible(tenant_id)' in migration
    assert 'REVOKE ALL ON TABLE agent_task_grants FROM daep_authenticator' in migration
    assert "WHERE status IN ('AUTHORIZED','ACCEPTED')" in migration

    db=sqlite3.connect(':memory:')
    db.execute('PRAGMA foreign_keys=ON')
    # Exercise the target initial grant schema contract.
    db.executescript("""
      CREATE TABLE projects(id TEXT PRIMARY KEY);
      CREATE TABLE tasks(id TEXT PRIMARY KEY);
      CREATE TABLE agents(id TEXT PRIMARY KEY);
      CREATE TABLE members(id TEXT PRIMARY KEY);
      CREATE TABLE agent_task_assignments(id TEXT PRIMARY KEY);
      CREATE TABLE agent_task_grants(
        id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,task_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,owner_member_id TEXT NOT NULL,human_assignee_member_id TEXT NOT NULL,
        authorized_by_member_id TEXT NOT NULL,scope_json TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'AUTHORIZED' CHECK(status IN ('AUTHORIZED','ACCEPTED','REVOKED','COMPLETED','EXPIRED')),
        created_at TEXT NOT NULL,updated_at TEXT NOT NULL,expires_at TEXT NOT NULL,
        accepted_at TEXT,revoked_at TEXT,completed_at TEXT,revoked_by_member_id TEXT,
        revoke_reason TEXT,last_activity_at TEXT,
        UNIQUE(id,task_id,agent_id),
        CHECK(expires_at>created_at),
        CHECK((status<>'ACCEPTED' OR accepted_at IS NOT NULL)
          AND (status<>'REVOKED' OR revoked_at IS NOT NULL)
          AND (status<>'COMPLETED' OR completed_at IS NOT NULL)),
        FOREIGN KEY(project_id) REFERENCES projects(id),FOREIGN KEY(task_id) REFERENCES tasks(id),
        FOREIGN KEY(agent_id) REFERENCES agents(id),FOREIGN KEY(owner_member_id) REFERENCES members(id),
        FOREIGN KEY(human_assignee_member_id) REFERENCES members(id),
        FOREIGN KEY(authorized_by_member_id) REFERENCES members(id),
        FOREIGN KEY(revoked_by_member_id) REFERENCES members(id)
      );
      CREATE UNIQUE INDEX uq_agent_task_grants_active_task_agent
        ON agent_task_grants(task_id,agent_id) WHERE status IN ('AUTHORIZED','ACCEPTED');
      CREATE INDEX idx_agent_task_grants_agent_status_expiry
        ON agent_task_grants(tenant_id,agent_id,status,expires_at);
      CREATE INDEX idx_agent_task_grants_task_status
        ON agent_task_grants(tenant_id,task_id,status);
      CREATE INDEX idx_agent_task_grants_owner_status_created
        ON agent_task_grants(owner_member_id,status,created_at);
    """)
    columns={row[1] for row in db.execute('PRAGMA table_info(agent_task_grants)')}
    assert {'tenant_id','project_id','task_id','agent_id','owner_member_id',
            'human_assignee_member_id','authorized_by_member_id','scope_json',
            'status','expires_at'} <= columns
    indexes={row[1] for row in db.execute('PRAGMA index_list(agent_task_grants)')}
    assert 'uq_agent_task_grants_active_task_agent' in indexes
    db.close()

    # Verify the real application bootstrap, not only a detached DDL fixture.
    app_db=conn()
    try:
        app_columns={row['name'] for row in app_db.execute('PRAGMA table_info(agent_task_grants)').fetchall()}
        assert {'tenant_id','project_id','task_id','agent_id','owner_member_id',
                'human_assignee_member_id','authorized_by_member_id','scope_json',
                'status','expires_at'} <= app_columns
        app_indexes={row['name'] for row in app_db.execute('PRAGMA index_list(agent_task_grants)').fetchall()}
        assert 'uq_agent_task_grants_active_task_agent' in app_indexes
    finally:
        app_db.close()


def test_agent_task_grant_member_owner_create_list_revoke_and_audit():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    pid,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Member Private Grant Agent','description':'Owned by the task assignee'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    assert agent['owner_member_id']==member_id

    # A manager who is not the current task assignee cannot issue this task-specific grant.
    bind_agent_to_task_project(agent['id'], task_id)
    manager_attempt=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=ADMIN,json={'agent_id':agent['id']})
    assert manager_attempt.status_code==403,manager_attempt.text

    bind_agent_to_task_project(agent['id'], task_id)

    invalid_scope=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=owner_headers,json={'agent_id':agent['id'],'requested_scope':['project.write']})
    assert invalid_scope.status_code==422,invalid_scope.text
    bind_agent_to_task_project(agent['id'], task_id)
    invalid_expiry=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=owner_headers,json={'agent_id':agent['id'],'expires_in_days':91})
    assert invalid_expiry.status_code==422,invalid_expiry.text

    bind_agent_to_task_project(agent['id'], task_id)

    granted=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=owner_headers,json={'agent_id':agent['id'],'requested_scope':['task.read','task.progress.report']})
    assert granted.status_code==200,granted.text
    grant=granted.json()
    assert grant['status']=='AUTHORIZED'
    assert grant['owner_member_id']==member_id
    assert grant['human_assignee_member_id']==member_id
    assert grant['authorized_by_member_id']==member_id
    assert set(grant['scope'])=={'task.read','task.progress.report'}
    assert grant['agent_id']==agent['id']
    assert 'token' not in grant

    bind_agent_to_task_project(agent['id'], task_id)

    duplicate=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=owner_headers,json={'agent_id':agent['id']})
    assert duplicate.status_code==409,duplicate.text

    personal=client.get('/api/v1/agent-grants/me',headers=owner_headers)
    assert personal.status_code==200,personal.text
    assert any(x['id']==grant['id'] for x in personal.json()['items'])
    task_list=client.get(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers)
    assert task_list.status_code==200,task_list.text
    assert [x['id'] for x in task_list.json()['items']]==[grant['id']]

    # A different Member cannot list or revoke another Member's private grant.
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Grant Outsider'})
    assert outsider.status_code==200,outsider.text
    outsider_headers={'Authorization':'Bearer '+outsider.json()['token']}
    assert client.get('/api/v1/agent-grants/me',headers=outsider_headers).json()['items']==[]
    assert client.get(f'/api/v1/tasks/{task_id}/agent-grants',headers=outsider_headers).status_code==403
    assert client.delete(f"/api/v1/agent-grants/{grant['id']}",headers=outsider_headers).status_code==403

    revoked=client.request('DELETE',f"/api/v1/agent-grants/{grant['id']}",headers=owner_headers,
        json={'reason':'Owner no longer needs Agent execution'})
    assert revoked.status_code==200,revoked.text
    assert revoked.json()['status']=='REVOKED'
    assert revoked.json()['revoked_by_member_id']==member_id
    with conn() as c:
        row=c.execute('SELECT status,revoked_by_member_id,revoke_reason FROM agent_task_grants WHERE id=?',
            (grant['id'],)).fetchone()
        audit=c.execute("""SELECT actor_member_id,payload FROM events
            WHERE event_type='agent.task_grant.revoked' AND task_id=? ORDER BY created_at DESC LIMIT 1""",
            (task_id,)).fetchone()
    assert row['status']=='REVOKED' and row['revoked_by_member_id']==member_id
    assert row['revoke_reason']=='Owner no longer needs Agent execution'
    assert audit['actor_member_id']==member_id
    assert json.loads(audit['payload'])['grant_id']==grant['id']


def test_agent_task_grant_allows_cross_owner_project_agent_and_rejects_multi_assignee_task():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    pid,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    other=client.post('/api/v1/members',headers=ADMIN,json={'name':'Different Agent Owner'})
    assert other.status_code==200,other.text
    other_headers={'Authorization':'Bearer '+other.json()['token']}
    private_agent=client.post('/api/v1/agents',headers=other_headers,json={
        'name':'Not The Assignee Owner Agent'})
    assert private_agent.status_code==200,private_agent.text
    bind_agent_to_task_project(private_agent.json()['agent']['id'], task_id)
    authorized=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':private_agent.json()['agent']['id']})
    assert authorized.status_code==200,authorized.text
    assert authorized.json()['owner_member_id']==other.json()['id']

    second=client.post('/api/v1/members',headers=ADMIN,json={'name':'Second Human Assignee'})
    assert second.status_code==200,second.text
    with conn() as c:
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',
            (task_id,second.json()['id']))
    own_agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Multi Assignee Agent'})
    assert own_agent.status_code==200,own_agent.text
    bind_agent_to_task_project(own_agent.json()['agent']['id'], task_id)
    ambiguous=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':own_agent.json()['agent']['id']})
    assert ambiguous.status_code==409,ambiguous.text


def test_agent_task_grant_owner_can_revoke_after_task_reassignment():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    pid,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Reassignment Revocation Agent'})
    assert agent.status_code==200,agent.text
    bind_agent_to_task_project(agent.json()['agent']['id'], task_id)
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert grant.status_code==200,grant.text
    new_assignee=client.post('/api/v1/members',headers=ADMIN,json={'name':'Replacement Assignee'})
    assert new_assignee.status_code==200,new_assignee.text
    with conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,new_assignee.json()['id']))
    revoked=client.delete(f"/api/v1/agent-grants/{grant.json()['id']}",headers=owner_headers)
    assert revoked.status_code==200,revoked.text
    assert revoked.json()['status']=='REVOKED'


def test_disabling_agent_revokes_owner_authorized_task_grants():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    _,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=headers,json={'name':'Disable Revokes Grant'})
    assert agent.status_code==200,agent.text
    bind_agent_to_task_project(agent.json()['agent']['id'], task_id)
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert grant.status_code==200,grant.text
    disabled=client.patch(f"/api/v1/agents/{agent.json()['agent']['id']}",headers=headers,json={
        'name':agent.json()['agent']['name'],'description':agent.json()['agent']['description'],
        'status':'DISABLED'})
    assert disabled.status_code==200,disabled.text
    with conn() as c:
        row=c.execute('SELECT status,revoked_by_member_id,revoke_reason FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
    assert row['status']=='REVOKED'
    assert row['revoked_by_member_id']==member_id
    assert row['revoke_reason']=='Agent identity disabled'



def test_agent_disable_revokes_accepted_collaboration_grants_without_revival():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    _, owner_id, owner_token, task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+owner_token}
    created=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Collaboration Disable Agent'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    agent_headers={'Authorization':'Bearer '+created.json()['token']}
    session=client.get(f'/api/v1/tasks/{task_id}/collaboration-session',headers=owner_headers)
    assert session.status_code==200,session.text
    grant=client.post(f'/api/v1/tasks/{task_id}/collaboration-grants',headers=owner_headers,json={
        'agent_id':agent['id'],'scopes':['session.read','session.message.send']})
    assert grant.status_code==200,grant.text
    grant_id=grant.json()['id']
    accepted=client.post(f'/api/v1/collaboration-grants/{grant_id}/accept',headers=agent_headers)
    assert accepted.status_code==200,accepted.text

    disabled=client.patch(f"/api/v1/agents/{agent['id']}",headers=owner_headers,json={
        'name':agent['name'],'description':'','status':'DISABLED'})
    assert disabled.status_code==200,disabled.text
    with conn() as c:
        row=c.execute("""SELECT status,revoked_at,revoked_by_member_id,revoke_reason
            FROM agent_collaboration_grants WHERE id=?""",(grant_id,)).fetchone()
        audit=c.execute("""SELECT COUNT(*) n FROM events
            WHERE event_type='agent.collaboration_grant.revoked' AND task_id=?""",(task_id,)).fetchone()
    assert row['status']=='REVOKED' and row['revoked_at']
    assert row['revoked_by_member_id']==owner_id
    assert row['revoke_reason']=='Agent identity disabled'
    assert audit['n']==1

    enabled=client.patch(f"/api/v1/agents/{agent['id']}",headers=owner_headers,json={
        'name':agent['name'],'description':'','status':'ACTIVE'})
    assert enabled.status_code==200,enabled.text
    rotated=client.post(f"/api/v1/agents/{agent['id']}/tokens/rotate",headers=owner_headers)
    assert rotated.status_code==200,rotated.text
    new_agent_headers={'Authorization':'Bearer '+rotated.json()['token']}
    inbox=client.get('/api/v1/agents/me/collaboration-grants',headers=new_agent_headers)
    assert inbox.status_code==200,inbox.text
    assert not any(item['grant_id']==grant_id for item in inbox.json()['items'])
    assert client.get(f'/api/v1/tasks/{task_id}/collaboration-messages',
        headers=new_agent_headers,params={'grant_id':grant_id}).status_code==403


def test_agent_grant_inbox_and_accept_with_active_project_binding():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Grant Inbox Agent','description':'Active project binding required'})
    assert agent.status_code==200,agent.text
    agent_body=agent.json()
    agent_headers={'Authorization':'Bearer '+agent_body['token']}
    bind_agent_to_task_project(agent_body['agent']['id'], task_id)
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent_body['agent']['id'],'requested_scope':['task.read','task.progress.report']})
    assert grant.status_code==200,grant.text
    grant_id=grant.json()['id']

    # The new inbox is driven by AgentTaskGrant; an active project binding is required at issuance.
    inbox=client.get('/api/v1/agents/me/grants',headers=agent_headers)
    assert inbox.status_code==200,inbox.text
    assert any(x['grant_id']==grant_id and x['grant_status']=='AUTHORIZED'
        and x['task_id']==task_id for x in inbox.json()['items'])
    assert client.get('/api/v1/agents/me/grants',headers=owner_headers).status_code==403

    other=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Other Agent Identity'})
    assert other.status_code==200,other.text
    other_headers={'Authorization':'Bearer '+other.json()['token']}
    assert client.post(f'/api/v1/agent-grants/{grant_id}/accept',
        headers=other_headers).status_code==404

    accepted=client.post(f'/api/v1/agent-grants/{grant_id}/accept',headers=agent_headers)
    assert accepted.status_code==200,accepted.text
    assert accepted.json()['status']=='ACCEPTED'
    assert accepted.json()['already_accepted'] is False
    repeated=client.post(f'/api/v1/agent-grants/{grant_id}/accept',headers=agent_headers)
    assert repeated.status_code==200,repeated.text
    assert repeated.json()['already_accepted'] is True
    refreshed=client.get('/api/v1/agents/me/grants',headers=agent_headers)
    accepted_item=next(x for x in refreshed.json()['items'] if x['grant_id']==grant_id)
    assert accepted_item['grant_status']=='ACCEPTED'
    assert accepted_item['scope']==['task.progress.report','task.read']
    with conn() as c:
        row=c.execute('SELECT status,accepted_at FROM agent_task_grants WHERE id=?',(grant_id,)).fetchone()
        audit=c.execute("""SELECT payload FROM events WHERE event_type='agent.task_grant.accepted'
            AND task_id=? ORDER BY created_at DESC LIMIT 1""",(task_id,)).fetchone()
    assert row['status']=='ACCEPTED' and row['accepted_at']
    assert json.loads(audit['payload'])['agent_id']==agent_body['agent']['id']


def test_agent_grant_accept_rechecks_current_assignee_and_expiry():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Grant Revalidation Agent'})
    assert agent.status_code==200,agent.text
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}
    bind_agent_to_task_project(agent.json()['agent']['id'], task_id)
    first=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert first.status_code==200,first.text
    replacement=client.post('/api/v1/members',headers=ADMIN,json={'name':'Changed Task Assignee'})
    assert replacement.status_code==200,replacement.text
    with conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,replacement.json()['id']))
    rejected=client.post(f"/api/v1/agent-grants/{first.json()['id']}/accept",headers=agent_headers)
    assert rejected.status_code==409,rejected.text

    # Reassign to the original owner, then expire the second grant before acceptance.
    with conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,member_id))
        c.execute("UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=? WHERE id=?",
            (now(),now(),first.json()['id']))
    bind_agent_to_task_project(agent.json()['agent']['id'], task_id)
    second=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert second.status_code==200,second.text
    with conn() as c:
        c.execute("""UPDATE agent_task_grants
            SET created_at='2000-01-01T00:00:00+00:00',
                expires_at='2000-01-02T00:00:00+00:00' WHERE id=?""",
            (second.json()['id'],))
    expired=client.post(f"/api/v1/agent-grants/{second.json()['id']}/accept",headers=agent_headers)
    assert expired.status_code==409,expired.text
    inbox=client.get('/api/v1/agents/me/grants',headers=agent_headers)
    assert all(x['grant_id']!=second.json()['id'] for x in inbox.json()['items'])


def test_agent_task_grant_guard_controls_task_read_progress_and_blocked_with_binding():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Scoped Execution Agent'})
    assert agent.status_code==200,agent.text
    agent_id=agent.json()['agent']['id']
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}

    # Active project binding is a prerequisite; only an accepted task grant authorizes execution.
    no_grant=client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers)
    assert no_grant.status_code==403,no_grant.text

    bind_agent_to_task_project(agent_id, task_id)

    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,json={
        'agent_id':agent_id,'requested_scope':['task.read','task.progress.report']})
    assert grant.status_code==200,grant.text
    accepted=client.post(f"/api/v1/agent-grants/{grant.json()['id']}/accept",headers=agent_headers)
    assert accepted.status_code==200,accepted.text

    detail=client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers)
    assert detail.status_code==200,detail.text
    assert detail.json()['id']==task_id
    progress=client.post(f'/api/v1/tasks/{task_id}/progress',headers=agent_headers,json={'progress':45})
    assert progress.status_code==200,progress.text
    assert progress.json()['progress']==45

    blocked_denied=client.post(f'/api/v1/tasks/{task_id}/blocked',headers=agent_headers,json={
        'reason':'Missing permission in this grant'})
    assert blocked_denied.status_code==403,blocked_denied.text
    review_denied=client.post(f'/api/v1/tasks/{task_id}/progress',headers=agent_headers,json={'progress':100})
    assert review_denied.status_code==403,review_denied.text

    # A new, separately scoped grant can authorize blocked reporting.
    revoked=client.delete(f"/api/v1/agent-grants/{grant.json()['id']}",headers=owner_headers)
    assert revoked.status_code==200,revoked.text
    bind_agent_to_task_project(agent_id, task_id)
    second=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,json={
        'agent_id':agent_id,'requested_scope':['task.read','task.blocked.report']})
    assert second.status_code==200,second.text
    assert client.post(f"/api/v1/agent-grants/{second.json()['id']}/accept",
        headers=agent_headers).status_code==200
    old_scope = client.post(
        f"/api/v1/tasks/{task_id}/progress", headers=agent_headers, json={"progress": 55}
    )
    assert old_scope.status_code == 403, old_scope.text
    blocked=client.post(f'/api/v1/tasks/{task_id}/blocked',headers=agent_headers,json={
        'reason':'External dependency unavailable'})
    assert blocked.status_code==200,blocked.text
    with conn() as c:
        row=c.execute('SELECT status FROM tasks WHERE id=?',(task_id,)).fetchone()
        events=c.execute("""SELECT COUNT(*) n FROM events
            WHERE task_id=? AND event_type='task.blocked'""",(task_id,)).fetchone()
    assert row['status']=='BLOCKED' and events['n']==1


def test_agent_task_grant_guard_rejects_reassignment_and_expiry():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Grant Guard Revalidation'})
    assert agent.status_code==200,agent.text
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}
    bind_agent_to_task_project(agent.json()['agent']['id'], task_id)
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,json={
        'agent_id':agent.json()['agent']['id'],'requested_scope':['task.read','task.progress.report']})
    assert grant.status_code==200,grant.text
    assert client.post(f"/api/v1/agent-grants/{grant.json()['id']}/accept",
        headers=agent_headers).status_code==200

    replacement=client.post('/api/v1/members',headers=ADMIN,json={'name':'Guard Reassignment Target'})
    assert replacement.status_code==200,replacement.text
    with conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,replacement.json()['id']))
    denied=client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers)
    assert denied.status_code==403,denied.text
    denied_write=client.post(f'/api/v1/tasks/{task_id}/progress',headers=agent_headers,json={'progress':50})
    assert denied_write.status_code==403,denied_write.text

def test_agent_task_execution_policy_controls_team_grant_cardinality():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agents=[]
    for name in ('Policy Agent One','Policy Agent Two','Policy Agent Three'):
        created=client.post('/api/v1/agents',headers=owner_headers,json={'name':name})
        assert created.status_code==200,created.text
        agents.append(created.json()['agent'])

    policy=client.get(f'/api/v1/tasks/{task_id}/agent-execution-policy',headers=owner_headers)
    assert policy.status_code==200,policy.text
    assert policy.json()['collaboration_mode']=='TEAM'
    assert policy.json()['allow_multiple_agents'] is False
    assert policy.json()['max_agents'] is None

    bind_agent_to_task_project(agents[0]['id'], task_id)

    first=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[0]['id']})
    assert first.status_code==200,first.text
    bind_agent_to_task_project(agents[1]['id'], task_id)
    denied=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[1]['id']})
    assert denied.status_code==409,denied.text

    updated=client.put(f'/api/v1/tasks/{task_id}/agent-execution-policy',headers=owner_headers,
        json={'allow_multiple_agents':True,'max_agents':2})
    assert updated.status_code==200,updated.text
    assert updated.json()['allow_multiple_agents'] is True
    assert updated.json()['max_agents']==2

    bind_agent_to_task_project(agents[1]['id'], task_id)

    second=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[1]['id']})
    assert second.status_code==200,second.text
    bind_agent_to_task_project(agents[2]['id'], task_id)
    capped=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[2]['id']})
    assert capped.status_code==409,capped.text

    unlimited=client.put(f'/api/v1/tasks/{task_id}/agent-execution-policy',headers=owner_headers,
        json={'allow_multiple_agents':True,'max_agents':None})
    assert unlimited.status_code==200,unlimited.text
    assert unlimited.json()['max_agents'] is None
    bind_agent_to_task_project(agents[2]['id'], task_id)
    third=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[2]['id']})
    assert third.status_code==200,third.text

    bind_agent_to_task_project(agents[2]['id'], task_id)

    duplicate=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[2]['id']})
    assert duplicate.status_code==409,duplicate.text

    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Policy Outsider'})
    assert outsider.status_code==200,outsider.text
    outsider_headers={'Authorization':'Bearer '+outsider.json()['token']}
    forbidden=client.put(f'/api/v1/tasks/{task_id}/agent-execution-policy',
        headers=outsider_headers,json={'allow_multiple_agents':True,'max_agents':5})
    assert forbidden.status_code==403,forbidden.text

    invalid=client.put(f'/api/v1/tasks/{task_id}/agent-execution-policy',headers=owner_headers,
        json={'allow_multiple_agents':False,'max_agents':2})
    assert invalid.status_code==422,invalid.text

    with conn() as c:
        policy_row=c.execute('SELECT responsible_member_id,allow_multiple_agents,max_agents,policy_version '
            'FROM agent_task_execution_policies WHERE task_id=?',(task_id,)).fetchone()
        grants=c.execute("SELECT COUNT(*) AS n FROM agent_task_grants "
            "WHERE task_id=? AND status IN ('AUTHORIZED','ACCEPTED')",(task_id,)).fetchone()
    assert policy_row['responsible_member_id']==member_id
    assert policy_row['allow_multiple_agents'] is True and policy_row['max_agents'] is None
    assert policy_row['policy_version']==3
    assert grants['n']==3

def test_agent_disable_and_token_revocation_revoke_active_task_grants():
    pid,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=headers,json={'name':'Lifecycle Disabled Agent'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    bind_agent_to_task_project(agent['id'], task_id)
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':agent['id']})
    assert grant.status_code==200,grant.text

    disabled=client.patch(f"/api/v1/agents/{agent['id']}",headers=headers,json={
        'name':'Lifecycle Disabled Agent','description':'','status':'DISABLED'})
    assert disabled.status_code==200,disabled.text
    with conn() as c:
        row=c.execute('SELECT status,revoke_reason,revoked_by_member_id FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
    assert row['status']=='REVOKED'
    assert row['revoke_reason']=='Agent identity disabled'
    assert row['revoked_by_member_id']==member_id

    created2=client.post('/api/v1/agents',headers=headers,json={'name':'Lifecycle Token Agent'})
    assert created2.status_code==200,created2.text
    agent2=created2.json()['agent']
    bind_agent_to_task_project(agent2['id'], task_id)
    grant2=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':agent2['id']})
    assert grant2.status_code==200,grant2.text
    revoked=client.post(f"/api/v1/agents/{agent2['id']}/tokens/revoke",headers=headers)
    assert revoked.status_code==200,revoked.text
    assert revoked.json()['revoked_grant_count']==1
    with conn() as c:
        row2=c.execute('SELECT status,revoke_reason,revoked_by_member_id FROM agent_task_grants WHERE id=?',
            (grant2.json()['id'],)).fetchone()
        token=c.execute("SELECT status FROM agent_tokens WHERE agent_id=? ORDER BY created_at DESC LIMIT 1",
            (agent2['id'],)).fetchone()
    assert row2['status']=='REVOKED'
    assert row2['revoke_reason']=='Agent token revoked'
    assert row2['revoked_by_member_id']==member_id
    assert token['status']=='REVOKED'


def test_task_terminal_lifecycle_completes_or_revokes_agent_grants():
    pid,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=headers,json={'name':'Lifecycle Completed Agent'})
    assert created.status_code==200,created.text
    bind_agent_to_task_project(created.json()['agent']['id'], task_id)
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':created.json()['agent']['id']})
    assert grant.status_code==200,grant.text

    with conn() as c:
        begin_serialized_write(c)
        app.state.services.grants["_lock_agent_policy_task"](c,task_id)
        count=app.state.services.grants["_close_task_agent_grants"](c,task_id,'DONE',member_id)
        row=c.execute('SELECT status,completed_at FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
    assert count==1
    assert row['status']=='COMPLETED'
    assert row['completed_at'] is not None

    created2=client.post('/api/v1/agents',headers=headers,json={'name':'Lifecycle Cancelled Agent'})
    assert created2.status_code==200,created2.text
    # Create a second task because terminal tasks reject new Agent grants.
    req=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid,'title':'Lifecycle cancellation requirement','description':'','acceptance_criteria':[]})
    assert req.status_code==200,req.text
    task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':req.json()['id'],'title':'Lifecycle cancellation task',
        'description':'','assignee_member_ids':[member_id],'dependencies':[]})
    assert task.status_code==200,task.text
    task2=task.json()['id']
    bind_agent_to_task_project(created2.json()['agent']['id'], task2)
    grant2=client.post(f'/api/v1/tasks/{task2}/agent-grants',headers=headers,
        json={'agent_id':created2.json()['agent']['id']})
    assert grant2.status_code==200,grant2.text
    with conn() as c:
        begin_serialized_write(c)
        app.state.services.grants["_lock_agent_policy_task"](c,task2)
        count2=app.state.services.grants["_close_task_agent_grants"](c,task2,'CANCELLED',member_id)
        row2=c.execute('SELECT status,revoke_reason,revoked_at FROM agent_task_grants WHERE id=?',
            (grant2.json()['id'],)).fetchone()
    assert count2==1
    assert row2['status']=='REVOKED'
    assert row2['revoke_reason']=='Task became CANCELLED'
    assert row2['revoked_at'] is not None

def test_workflow_transition_http_revokes_agent_grant_on_task_cancellation():
    pid,member_id,member_token,task_id=setup_project_task()
    member_headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=member_headers,json={
        'name':'Workflow Cancellation Agent'})
    assert created.status_code==200,created.text
    agent_id=created.json()['agent']['id']
    bind_agent_to_task_project(agent_id, task_id)
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=member_headers,
        json={'agent_id':agent_id})
    assert grant.status_code==200,grant.text

    workflow=client.put(f'/api/v1/projects/{pid}/workflow',headers=ADMIN,json={
        'enabled':True,
        'stages':[
            {'key':'OPEN','name':'Open','order':1},
            {'key':'IN_PROGRESS','name':'In progress','order':2},
            {'key':'REVIEW','name':'Review','order':3,'approval_role':'reviewer'},
            {'key':'DONE','name':'Done','order':4},
            {'key':'CANCELLED','name':'Cancelled','order':5}
        ]
    })
    assert workflow.status_code==200,workflow.text

    transitioned=client.post(f'/api/v1/tasks/{task_id}/workflow-transition',
        headers=member_headers,json={'target_stage':'CANCELLED','comment':'Cancelled by owner'})
    assert transitioned.status_code==200,transitioned.text
    assert transitioned.json()['status']=='CANCELLED'

    with conn() as c:
        task=c.execute('SELECT status FROM tasks WHERE id=?',(task_id,)).fetchone()
        row=c.execute('SELECT status,revoke_reason,revoked_by_member_id FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
        events=c.execute("SELECT COUNT(*) AS n FROM events WHERE task_id=? AND event_type='agent.task_grant.revoked'",
            (task_id,)).fetchone()
    assert task['status']=='CANCELLED'
    assert row['status']=='REVOKED'
    assert row['revoke_reason']=='Task became CANCELLED'
    assert row['revoked_by_member_id']==member_id
    assert events['n']==1

def test_agent_task_grant_concurrent_create_and_revoke_share_task_lock():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    agents=[]
    for name in ('Concurrent Grant One','Concurrent Grant Two','Concurrent Grant Three'):
        created=client.post('/api/v1/agents',headers=headers,json={'name':name})
        assert created.status_code==200,created.text
        agents.append(created.json()['agent'])
    for agent in agents:
        bind_agent_to_task_project(agent['id'], task_id)

    policy=client.put(f'/api/v1/tasks/{task_id}/agent-execution-policy',headers=headers,json={
        'allow_multiple_agents':True,'max_agents':1})
    assert policy.status_code==200,policy.text

    gate=Barrier(2)
    def create(index):
        gate.wait(timeout=10)
        return client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
            json={'agent_id':agents[index]['id']})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[future.result(timeout=30) for future in (
            pool.submit(create,0),pool.submit(create,1))]
    assert sorted(response.status_code for response in responses)==[200,409],[
        response.text for response in responses]
    first=next(response for response in responses if response.status_code==200)
    active=client.get(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers)
    assert active.status_code==200,active.text
    active_rows=[row for row in active.json()['items'] if row['status'] in ('AUTHORIZED','ACCEPTED')]
    assert len(active_rows)==1
    existing=active_rows[0]

    gate=Barrier(2)
    def revoke():
        gate.wait(timeout=10)
        return client.request('DELETE',f"/api/v1/agent-grants/{existing['id']}",headers=headers,
            json={'reason':'Concurrent replacement'})
    def replace():
        gate.wait(timeout=10)
        return client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
            json={'agent_id':agents[2]['id']})
    with ThreadPoolExecutor(max_workers=2) as pool:
        revoke_future=pool.submit(revoke)
        replace_future=pool.submit(replace)
        revoked,replacement=revoke_future.result(timeout=30),replace_future.result(timeout=30)

    assert revoked.status_code in (200,409),revoked.text
    assert replacement.status_code in (200,409),replacement.text
    final_list=client.get(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers)
    assert final_list.status_code==200,final_list.text
    final_active=[row for row in final_list.json()['items'] if row['status'] in ('AUTHORIZED','ACCEPTED')]
    assert len(final_active)<=1
    if replacement.status_code==200:
        assert len(final_active)==1
        assert final_active[0]['agent_id']==agents[2]['id']
    else:
        assert len(final_active)==0
    with conn() as c:
        task_grants=c.execute("SELECT COUNT(*) AS n FROM agent_task_grants WHERE task_id=? "
            "AND status IN ('AUTHORIZED','ACCEPTED')",(task_id,)).fetchone()
    assert task_grants['n']<=1
