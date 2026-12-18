from app.core.database.connection import conn
from tests.api_support import ADMIN, client, setup_project_task, bind_agent_to_task_project


def test_regular_member_can_create_project_and_become_owner():
    member = client.post('/api/v1/members', headers=ADMIN, json={
        'name': 'Project Creator',
        'username': 'project-creator',
        'password': 'project-creator-password-2026',
        'role': 'member',
    })
    assert member.status_code == 200, member.text
    body = member.json()
    headers = {'Authorization': f"Bearer {body['token']}"}

    created = client.post('/api/v1/projects', headers=headers, json={
        'name': 'Member Owned Project',
        'description': 'Created by a normal platform member',
        'tenant_id': 'tenant-default',
    })
    assert created.status_code == 200, created.text
    payload = created.json()
    assert payload['project_role'] == 'owner'
    assert payload['tenant_id'] == 'tenant-default'

    projects = client.get('/api/v1/projects', headers=headers)
    assert projects.status_code == 200, projects.text
    project = next(item for item in projects.json() if item['id'] == payload['id'])
    assert project['project_role'] == 'owner'

    members = client.get(f"/api/v1/projects/{payload['id']}/members", headers=headers)
    assert members.status_code == 200, members.text
    assert any(item['id'] == body['id'] and item['project_role'] == 'owner'
               for item in members.json())

    with conn() as db:
        event_row = db.execute(
            "SELECT event_type,actor_member_id FROM events WHERE event_type='project.created' "
            "AND payload::jsonb->>'project_id'=?",
            (payload['id'],),
        ).fetchone()
    assert event_row == ('project.created', body['id'])


def test_agent_token_cannot_create_or_manage_agent_identities():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {'Authorization': f'Bearer {owner_token}'}
    created = client.post('/api/v1/agents', headers=owner_headers, json={
        'name':'Owner Managed Agent','description':'identity boundary regression'})
    assert created.status_code == 200, created.text
    agent = created.json()['agent']
    agent_token = created.json()['token']
    agent_headers = {'Authorization': f'Bearer {agent_token}'}
    # Make the human owner a project manager so bind/unbind checks reach the
    # actor-type guard rather than failing only on the project-role boundary.
    with conn() as db:
        db.execute("UPDATE project_members SET role='manager' WHERE project_id=? AND member_id=?",
                   (pid,owner_id))

    before_count = None
    with conn() as db:
        before_count = db.execute('SELECT COUNT(*) AS n FROM agents').fetchone()['n']

    denied = [
        client.get('/api/v1/agents', headers=agent_headers),
        client.post('/api/v1/agents', headers=agent_headers, json={
            'name':'Nested Agent','description':'must be denied'}),
        client.get(f"/api/v1/agents/{agent['id']}", headers=agent_headers),
        client.patch(f"/api/v1/agents/{agent['id']}", headers=agent_headers, json={
            'name':'Changed by Agent','description':'must be denied','status':'DISABLED'}),
        client.post(f"/api/v1/agents/{agent['id']}/tokens/rotate", headers=agent_headers),
        client.post(f"/api/v1/agents/{agent['id']}/tokens/revoke", headers=agent_headers),
        client.post(f"/api/v1/agents/{agent['id']}/projects", headers=agent_headers, json={
            'project_id':pid,'role':'member','work_function':'developer'}),
        client.delete(f"/api/v1/agents/{agent['id']}/projects/{pid}", headers=agent_headers),
    ]
    assert [response.status_code for response in denied] == [403] * len(denied)

    with conn() as db:
        after_count = db.execute('SELECT COUNT(*) AS n FROM agents').fetchone()['n']
        token_state = db.execute(
            "SELECT status FROM agent_tokens WHERE agent_id=? ORDER BY created_at DESC LIMIT 1",
            (agent['id'],),
        ).fetchone()['status']
        agent_state = db.execute(
            "SELECT status FROM agents WHERE id=?", (agent['id'],)
        ).fetchone()['status']
        bindings = db.execute(
            "SELECT COUNT(*) AS n FROM agent_project_bindings WHERE agent_id=? AND project_id=? AND status='ACTIVE'",
            (agent['id'], pid),
        ).fetchone()['n']
    assert after_count == before_count
    assert token_state == 'ACTIVE'
    assert agent_state == 'ACTIVE'
    assert bindings == 0



def test_project_members_cannot_directly_grant_project_owner_role():
    owner = client.post('/api/v1/members', headers=ADMIN, json={
        'name':'Project Owner Boundary','role':'member','password':'owner-boundary-password-2026'})
    assert owner.status_code == 200, owner.text
    owner_headers = {'Authorization': f"Bearer {owner.json()['token']}"}
    project = client.post('/api/v1/projects', headers=owner_headers, json={
        'name':'Project Owner Escalation Boundary'})
    assert project.status_code == 200, project.text
    pid = project.json()['id']
    manager = client.post('/api/v1/members', headers=ADMIN, json={
        'name':'Project Manager Boundary','role':'member','password':'manager-boundary-password-2026'})
    target = client.post('/api/v1/members', headers=ADMIN, json={
        'name':'Owner Escalation Target','role':'member','password':'target-boundary-password-2026'})
    assert manager.status_code == 200, manager.text
    assert target.status_code == 200, target.text
    manager_id = manager.json()['id']
    target_id = target.json()['id']
    added_manager = client.post(f'/api/v1/projects/{pid}/members', headers=owner_headers, json={
        'member_id':manager_id,'role':'manager'})
    assert added_manager.status_code == 200, added_manager.text
    manager_headers = {'Authorization': f"Bearer {manager.json()['token']}"}

    owner_attempt = client.post(f'/api/v1/projects/{pid}/members', headers=owner_headers, json={
        'member_id':target_id,'role':'owner'})
    manager_attempt = client.post(f'/api/v1/projects/{pid}/members', headers=manager_headers, json={
        'member_id':target_id,'role':'owner'})
    assert owner_attempt.status_code == 403
    assert manager_attempt.status_code == 403
    with conn() as db:
        assert db.execute(
            'SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',
            (pid,target_id),
        ).fetchone() is None


def test_agent_token_cannot_impersonate_owner_on_member_and_governance_apis():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)

    owner=client.post('/api/v1/members',headers=ADMIN,json={'name':'Agent Owner Identity Boundary'})
    target=client.post('/api/v1/members',headers=ADMIN,json={'name':'Delegation Target Boundary'})
    assert owner.status_code==200 and target.status_code==200
    owner_headers={'Authorization':'Bearer '+owner.json()['token']}
    project=client.post('/api/v1/projects',headers=owner_headers,json={'name':'Agent Owner Governance Boundary'})
    assert project.status_code==200,project.text
    pid=project.json()['id']
    added=client.post(f'/api/v1/projects/{pid}/members',headers=owner_headers,json={
        'member_id':target.json()['id'],'role':'member'})
    assert added.status_code==200,added.text
    requirement=client.post('/api/v1/requirements',headers=owner_headers,json={
        'project_id':pid,'title':'Owner identity authorization boundary'})
    assert requirement.status_code==200,requirement.text
    task=client.post('/api/v1/tasks',headers=owner_headers,json={
        'requirement_id':requirement.json()['id'],'title':'Task for Agent identity boundary',
        'assignee_member_ids':[owner.json()['id']]})
    assert task.status_code==200,task.text
    tid=task.json()['id']

    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Owner Boundary Agent','description':'must not impersonate its owner'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    agent_headers={'Authorization':'Bearer '+created.json()['token']}
    binding=client.post(f"/api/v1/agents/{agent['id']}/projects",headers=owner_headers,json={
        'project_id':pid,'role':'member','work_function':'developer'})
    assert binding.status_code==200,binding.text
    assert binding.json()['status']=='PENDING'
    approver=client.post('/api/v1/members',headers=ADMIN,json={'name':'Independent Agent Binding Approver'})
    assert approver.status_code==200,approver.text
    approver_headers={'Authorization':'Bearer '+approver.json()['token']}
    assert client.post(f'/api/v1/projects/{pid}/members',headers=owner_headers,json={
        'member_id':approver.json()['id'],'role':'manager'}).status_code==200
    approved=client.post(f"/api/v1/agent-project-binding-requests/{binding.json()['id']}/approve",
        headers=approver_headers,json={'review_note':'Independent approval'})
    assert approved.status_code==200,approved.text

    # A project binding is not a substitute for a Task Execution Grant.
    assert client.get(f'/api/v1/tasks/{tid}/events',headers=agent_headers).status_code==403

    bind_agent_to_task_project(agent['id'], tid)

    task_grant=client.post(f'/api/v1/tasks/{tid}/agent-grants',headers=owner_headers,json={
        'agent_id':agent['id'],'requested_scope':['task.read']})
    assert task_grant.status_code==200,task_grant.text
    accepted=client.post(f"/api/v1/agent-grants/{task_grant.json()['id']}/accept",headers=agent_headers)
    assert accepted.status_code==200,accepted.text
    assert client.get(f'/api/v1/tasks/{tid}/events',headers=agent_headers).status_code==200

    # Agent credentials must never operate on the human Owner's Member identity.
    assert client.get('/api/v1/me',headers=agent_headers).status_code==403
    assert client.patch('/api/v1/me',headers=agent_headers,json={
        'name':'Impersonated Owner','username':'impersonated.owner'}).status_code==403
    assert client.post('/api/v1/auth/change-password',headers=agent_headers,json={
        'current_password':'irrelevant-owner-password','new_password':'new-password-should-not-apply'}).status_code==403
    assert client.post('/api/v1/auth/logout',headers=agent_headers).status_code==403
    assert client.get('/api/v1/projects',headers=agent_headers).status_code==403

    # Human-only governance and workflow mutations cannot be performed via Owner ID.
    target_headers={'Authorization':'Bearer '+target.json()['token']}
    role_request=client.post(f'/api/v1/projects/{pid}/role-change-requests/self',headers=target_headers,json={
        'new_role':'reviewer','reason':'Require a formal reviewer role'})
    assert client.post(f'/api/v1/projects/{pid}/role-change-requests/self',headers=agent_headers,json={
        'new_role':'reviewer','reason':'Agent cannot change project membership'}).status_code==403
    assert client.patch(f"/api/v1/projects/{pid}/members/{target.json()['id']}/role",headers=agent_headers,json={
        'expected_role':'member','new_role':'reviewer','reason':'Agent cannot grant project roles'}).status_code==403
    assert role_request.status_code==200,role_request.text
    approval_id=role_request.json()['approval_id']
    assert client.post(f'/api/v1/projects/{pid}/approvals/{approval_id}/decision',
        headers=agent_headers,json={'decision':'APPROVE','reason':'Agent must not decide'}).status_code==403
    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=agent_headers,json={
        'target_stage':'IN_PROGRESS','comment':'Agent must use scoped progress reporting'}).status_code==403
    assert client.post(f'/api/v1/tasks/{tid}/delegations',headers=agent_headers,json={
        'recipient_member_id':target.json()['id'],'agent_name':'another-agent',
        'reason':'Agent cannot create a human delegation'}).status_code==403
    assert client.post('/api/v1/delegations/not-a-real-delegation/respond',headers=agent_headers,
        json={'decision':'ACCEPT'}).status_code==403
    assert client.get(f'/api/v1/tasks/{tid}/delegations',headers=agent_headers).status_code==403
    assert client.get(f'/api/v1/projects/{pid}/delegations',headers=agent_headers).status_code==403
    assert client.post('/api/v1/messages',headers=agent_headers,json={
        'recipient_member_id':target.json()['id'],'project_id':pid,
        'title':'Agent identity bypass','content':'Must use collaboration messaging'}).status_code==403
    assert client.post(f'/api/v1/tasks/{tid}/work-result',headers=agent_headers,json={
        'outcome':'COMPLETE','summary':'Agent must not set formal work-package review status'}).status_code==403

    # Revoke the only Task Execution Grant and verify generic task reads close immediately.
    revoked=client.request('DELETE',f"/api/v1/agent-grants/{task_grant.json()['id']}",headers=owner_headers,
        json={'reason':'Identity-boundary regression test'})
    assert revoked.status_code==200,revoked.text
    assert client.get(f'/api/v1/tasks/{tid}/events',headers=agent_headers).status_code==403

    # Project Owner identity remains unchanged after all denied impersonation attempts.
    with conn() as db:
        owner_row=db.execute('SELECT name,username,token_status FROM members WHERE id=?',
            (owner.json()['id'],)).fetchone()
        approval=db.execute('SELECT status,decided_by FROM project_approvals WHERE id=?',
            (approval_id,)).fetchone()
    assert owner_row['name']=='Agent Owner Identity Boundary'
    assert owner_row['token_status']=='ACTIVE'
    assert approval['status']=='PENDING'
    assert approval['decided_by'] is None

    with conn() as db:
        db.execute("UPDATE projects SET status='CLOSED' WHERE id=?",(pid,))
    assert client.post(f'/api/v1/projects/{pid}/reopen',headers=agent_headers,json={
        'reason':'Agent must not reopen a closed project'}).status_code==403
    with conn() as db:
        assert db.execute('SELECT status FROM projects WHERE id=?',(pid,)).fetchone()['status']=='CLOSED'


def test_worker_credential_cannot_alias_member_or_agent_tokens(monkeypatch):
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    member=client.post('/api/v1/members',headers=ADMIN,json={
        'name':'Worker Credential Collision Member'})
    assert member.status_code==200,member.text
    member_headers={'Authorization':'Bearer '+member.json()['token']}

    monkeypatch.setenv('DAEP_WORKER_TOKEN',member.json()['token'])
    member_collision=client.post('/internal/v1/outbox/claim',headers=member_headers,
        json={'worker_id':'member-token-as-worker'})
    assert member_collision.status_code==503
    assert 'distinct from Member credentials' in member_collision.text
    assert client.get('/api/v1/me',headers=member_headers).status_code==200

    agent=client.post('/api/v1/agents',headers=member_headers,json={
        'name':'Worker Credential Collision Agent'})
    assert agent.status_code==200,agent.text
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}
    monkeypatch.setenv('DAEP_WORKER_TOKEN',agent.json()['token'])
    agent_collision=client.post('/internal/v1/collaboration-grants/reminders/dispatch',
        headers=agent_headers)
    assert agent_collision.status_code==503
    assert 'distinct from Agent credentials' in agent_collision.text


def test_agent_task_grant_revoke_vs_execution_read_has_no_deadlock_and_revokes_access():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _,member_id,member_token,task_id=setup_project_task()
    member_headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=member_headers,json={'name':'Grant Race Agent'})
    assert created.status_code==200,created.text
    agent_headers={'Authorization':'Bearer '+created.json()['token']}
    agent=created.json()['agent']
    bind_agent_to_task_project(agent['id'], task_id)
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=member_headers,json={
        'agent_id':agent['id'],'requested_scope':['task.read']})
    assert grant.status_code==200,grant.text
    grant_id=grant.json()['id']
    accepted=client.post(f'/api/v1/agent-grants/{grant_id}/accept',headers=agent_headers)
    assert accepted.status_code==200,accepted.text

    gate=Barrier(2)
    def revoke():
        gate.wait(timeout=10)
        return client.request('DELETE',f'/api/v1/agent-grants/{grant_id}',
            headers=member_headers,json={'reason':'Concurrent execution revoke race'})
    def read():
        gate.wait(timeout=10)
        return client.get(f'/api/v1/tasks/{task_id}/events',headers=agent_headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        revoke_future=pool.submit(revoke)
        read_future=pool.submit(read)
        revoked,retrieved=revoke_future.result(timeout=30),read_future.result(timeout=30)

    assert revoked.status_code==200,revoked.text
    assert retrieved.status_code in (200,403),retrieved.text
    final=client.get(f'/api/v1/tasks/{task_id}/events',headers=agent_headers)
    assert final.status_code==403,final.text
    with conn() as c:
        row=c.execute('SELECT status FROM agent_task_grants WHERE id=?',(grant_id,)).fetchone()
    assert row['status']=='REVOKED'


def test_sec09_project_governance_role_matrix():
    project = client.post('/api/v1/projects', headers=ADMIN, json={'name': 'SEC-09 Role Matrix'})
    assert project.status_code == 200, project.text
    pid = project.json()['id']

    identities = {}
    for name, role in (('SEC09 Manager', 'manager'), ('SEC09 Reviewer', 'reviewer'), ('SEC09 Member', 'member')):
        created = client.post('/api/v1/members', headers=ADMIN, json={'name': name})
        assert created.status_code == 200, created.text
        body = created.json()
        added = client.post(
            f'/api/v1/projects/{pid}/members',
            headers=ADMIN,
            json={'member_id': body['id'], 'role': role, 'work_function': 'developer'},
        )
        assert added.status_code == 200, added.text
        identities[role] = {'id': body['id'], 'headers': {'Authorization': f"Bearer {body['token']}"}}

    workflow = {
        'enabled': True,
        'stages': [
            {'key': 'OPEN', 'name': 'Open', 'order': 1, 'approval_role': 'none', 'sla_seconds': None},
            {'key': 'REVIEW', 'name': 'Review', 'order': 2, 'approval_role': 'reviewer', 'sla_seconds': None},
        ],
    }

    # Only project owners/managers may change governance configuration.
    for role in ('member', 'reviewer'):
        response = client.put(
            f'/api/v1/projects/{pid}/workflow',
            headers=identities[role]['headers'],
            json=workflow,
        )
        assert response.status_code == 403, (role, response.status_code, response.text)

    manager_update = client.put(
        f'/api/v1/projects/{pid}/workflow',
        headers=identities['manager']['headers'],
        json=workflow,
    )
    assert manager_update.status_code == 200, manager_update.text

    # Read access is available to project members but does not imply write access.
    for role in ('member', 'reviewer', 'manager'):
        response = client.get(
            f'/api/v1/projects/{pid}/workflow',
            headers=identities[role]['headers'],
        )
        assert response.status_code == 200, (role, response.status_code, response.text)

    # Artifact quality policy is governance configuration: only Owner/Manager
    # can change it; all project members may inspect the effective policy.
    for role in ('member', 'reviewer'):
        response = client.put(
            f'/api/v1/projects/{pid}/quality-policy',
            headers=identities[role]['headers'],
            json={},
        )
        assert response.status_code == 403, (role, response.status_code, response.text)

    manager_policy = client.put(
        f'/api/v1/projects/{pid}/quality-policy',
        headers=identities['manager']['headers'],
        json={},
    )
    assert manager_policy.status_code == 200, manager_policy.text

    for role in ('member', 'reviewer', 'manager'):
        response = client.get(
            f'/api/v1/projects/{pid}/quality-policy',
            headers=identities[role]['headers'],
        )
        assert response.status_code == 200, (role, response.status_code, response.text)

    # Agent identities never inherit their Owner's project governance role.
    agent = client.post(
        '/api/v1/agents',
        headers=identities['manager']['headers'],
        json={'name': 'SEC09 Governance Agent', 'description': 'Negative authorization control'},
    )
    assert agent.status_code == 200, agent.text
    agent_headers = {'Authorization': f"Bearer {agent.json()['token']}"}
    denied_agent_policy = client.put(
        f'/api/v1/projects/{pid}/quality-policy',
        headers=agent_headers,
        json={},
    )
    assert denied_agent_policy.status_code == 403, denied_agent_policy.text
    denied_agent_workflow = client.put(
        f'/api/v1/projects/{pid}/workflow',
        headers=agent_headers,
        json=workflow,
    )
    assert denied_agent_workflow.status_code == 403, denied_agent_workflow.text
