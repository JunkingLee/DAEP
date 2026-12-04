from datetime import datetime, timezone
import os, tempfile, hashlib, sqlite3, json
os.environ['DAEP_DB_PATH']=os.path.join(tempfile.gettempdir(),'daep-test-suite-v3.db')
os.environ['DAEP_ADMIN_TOKEN']='test-admin-token-with-32-characters-minimum'
os.environ['DAEP_WORKER_TOKEN']='test-worker-token-with-32-characters-minimum'
try: os.remove(os.environ['DAEP_DB_PATH'])
except FileNotFoundError: pass
from fastapi.testclient import TestClient
from app.main import app, init
import app.main as main_module
init()
client=TestClient(app)
ADMIN={'Authorization':'Bearer test-admin-token-with-32-characters-minimum'}
WORKER={'Authorization':'Bearer test-worker-token-with-32-characters-minimum'}


def test_agent_collaboration_proposal_full_lifecycle_and_human_decision_boundary():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {'Authorization': f'Bearer {owner_token}'}

    created = client.post('/api/v1/agents', headers=owner_headers, json={
        'name':'Proposal Loop Agent','description':'proposal lifecycle test'})
    assert created.status_code == 200, created.text
    agent = created.json()['agent']
    agent_headers = {'Authorization': f"Bearer {created.json()['token']}"}

    session = client.get(f'/api/v1/tasks/{task_id}/collaboration-session',
                          headers=owner_headers)
    assert session.status_code == 200, session.text

    grant = client.post(f'/api/v1/tasks/{task_id}/collaboration-grants',
                         headers=owner_headers, json={
                             'agent_id': agent['id'],
                             'scopes':['session.read','session.proposal.create'],
                             'expires_in_days':30})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()['id']
    accepted = client.post(f'/api/v1/collaboration-grants/{grant_id}/accept',
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text

    proposal = client.post(f'/api/v1/tasks/{task_id}/collaboration-proposals',
                            headers=agent_headers, json={
                                'grant_id':grant_id,
                                'proposal_type':'HELP_REQUEST',
                                'payload':{'reason':'Need a human decision','severity':'HIGH'}})
    assert proposal.status_code == 200, proposal.text
    proposal_id = proposal.json()['id']
    assert proposal.json()['status'] == 'PENDING'

    agent_list = client.get(f'/api/v1/tasks/{task_id}/collaboration-proposals',
                            headers=agent_headers, params={'grant_id':grant_id})
    assert agent_list.status_code == 200, agent_list.text
    assert agent_list.json()['items'][0]['id'] == proposal_id

    member_list = client.get(f'/api/v1/tasks/{task_id}/collaboration-proposals',
                             headers=owner_headers)
    assert member_list.status_code == 200, member_list.text
    assert member_list.json()['items'][0]['payload']['reason'] == 'Need a human decision'

    denied_decision = client.post(f'/api/v1/collaboration-proposals/{proposal_id}/decision',
                                  headers=agent_headers, json={'decision':'ACCEPTED'})
    assert denied_decision.status_code == 403

    decision = client.post(f'/api/v1/collaboration-proposals/{proposal_id}/decision',
                           headers=owner_headers, json={
                               'decision':'ACCEPTED',
                               'decision_note':'Human reviewed; formal mutation remains separate'})
    assert decision.status_code == 200, decision.text
    assert decision.json()['status'] == 'ACCEPTED'
    assert decision.json()['formal_mutation_required'] is True

    repeated = client.post(f'/api/v1/collaboration-proposals/{proposal_id}/decision',
                           headers=owner_headers, json={'decision':'REJECTED'})
    assert repeated.status_code == 409

    withdraw = client.post(f'/api/v1/collaboration-proposals/{proposal_id}/withdraw',
                           headers=agent_headers)
    assert withdraw.status_code == 409

    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        row = db.execute(
            "SELECT status,decided_by_member_id,decision_note FROM agent_collaboration_proposals WHERE id=?",
            (proposal_id,)).fetchone()
        assert row[0] == 'ACCEPTED'
        assert row[1] == owner_id
        assert 'formal mutation remains separate' in row[2]
        events = db.execute(
            "SELECT event_type,payload FROM events WHERE event_type IN "
            "('agent.collaboration_proposal.created','agent.collaboration_proposal.decided')").fetchall()
    assert any(json.loads(payload).get('proposal_id') == proposal_id
               for event_type,payload in events if event_type == 'agent.collaboration_proposal.created')
    assert any(json.loads(payload).get('proposal_id') == proposal_id
               for event_type,payload in events if event_type == 'agent.collaboration_proposal.decided')

def test_agent_execution_grant_supports_permanent_lifecycle():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {'Authorization': f'Bearer {owner_token}'}

    created = client.post('/api/v1/agents', headers=owner_headers, json={
        'name':'Permanent Execution Agent','description':'permanent execution grant test'})
    assert created.status_code == 200, created.text
    agent = created.json()['agent']
    agent_headers = {'Authorization': f"Bearer {created.json()['token']}"}

    grant = client.post(f'/api/v1/tasks/{task_id}/agent-grants',
                         headers=owner_headers, json={
                             'agent_id': agent['id'],
                             'requested_scope':['task.read','task.progress.report'],
                             'permanent':True})
    assert grant.status_code == 200, grant.text
    payload = grant.json()
    assert payload['status'] == 'AUTHORIZED'
    assert payload['permanent'] is True
    assert payload['expires_at'].startswith('9999-12-31')

    listed = client.get('/api/v1/agents/me/grants', headers=agent_headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()['items'][0]['expires_at'].startswith('9999-12-31')

    accepted = client.post(f"/api/v1/agent-grants/{payload['id']}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()['status'] == 'ACCEPTED'

    revoked = client.delete(f"/api/v1/agent-grants/{payload['id']}",
                            headers=owner_headers, json={'reason':'Permanent grant lifecycle test'})
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()['status'] == 'REVOKED'

def test_health():
    assert client.get('/health').json()['status']=='ok'
    assert client.get('/readyz').json()['status']=='ready'

def test_readiness_does_not_leak_database_exception(monkeypatch):
    def fail_conn():
        raise RuntimeError('postgres://secret-password@db/daep')
    monkeypatch.setattr(main_module,'conn',fail_conn)
    response=client.get('/readyz')
    assert response.status_code==503
    assert 'secret-password' not in response.text
    assert 'readiness check failed' in response.text

def setup_project_task():
    p=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Demo'}); assert p.status_code==200; pid=p.json()['id']
    m=client.post('/api/v1/members',headers=ADMIN,json={'name':'Developer'}); assert m.status_code==200
    mid,token=m.json()['id'],m.json()['token']
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    stored=db.execute('SELECT token FROM members WHERE id=?',(mid,)).fetchone()[0]
    db.close()
    assert stored==hashlib.sha256(token.encode()).hexdigest() and stored!=token
    r=client.post('/api/v1/requirements',headers=ADMIN,json={'project_id':pid,'title':'Order API'}); assert r.status_code==200
    t=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':r.json()['id'],'title':'Implement API','assignee_member_ids':[mid]}); assert t.status_code==200
    return pid,mid,token,t.json()['id']


def test_agent_cannot_review_accept_or_close_and_disable_revokes_grants():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Agent Human Governance Boundary'}).json()
    pid=project['id']
    owner=client.post('/api/v1/members',headers=ADMIN,json={'name':'Reviewer Agent Owner'})
    assert owner.status_code==200,owner.text
    owner_body=owner.json()
    owner_headers={'Authorization':'Bearer '+owner_body['token']}
    added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':owner_body['id'],'role':'reviewer'})
    assert added.status_code==200,added.text

    req=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid,'title':'Human acceptance required',
        'acceptance_criteria':['Implementation verified']})
    assert req.status_code==200,req.text
    task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':req.json()['id'],'title':'Governed task',
        'assignee_member_ids':[owner_body['id']]})
    assert task.status_code==200,task.text
    tid=task.json()['id']

    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Reviewer Owner Agent','description':'Must never inherit reviewer authority'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']; raw_token=created.json()['token']
    ah={'Authorization':'Bearer '+raw_token}
    bound=client.post(f"/api/v1/agents/{agent['id']}/projects",headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'})
    assert bound.status_code==200,bound.text
    forbidden_role=client.post(f"/api/v1/agents/{agent['id']}/projects",headers=ADMIN,json={
        'project_id':pid,'role':'reviewer','work_function':'tester'})
    assert forbidden_role.status_code==422,forbidden_role.text
    assigned=client.post(f'/api/v1/tasks/{tid}/agent-assignments',headers=ADMIN,json={
        'agent_id':agent['id']})
    assert assigned.status_code==200,assigned.text
    assignment_id=assigned.json()['id']
    accepted=client.post(f'/api/v1/agent-assignments/{assignment_id}/accept',headers=ah)
    assert accepted.status_code==200,accepted.text
    task_grant=client.post(f'/api/v1/tasks/{tid}/agent-grants',headers=owner_headers,json={
        'agent_id':agent['id'],'requested_scope':['task.read','task.progress.report']})
    assert task_grant.status_code==200,task_grant.text
    accepted_task_grant=client.post(f"/api/v1/agent-grants/{task_grant.json()['id']}/accept",headers=ah)
    assert accepted_task_grant.status_code==200,accepted_task_grant.text

    # An Agent cannot use its owner's reviewer membership to self-close work.
    progress_100=client.post(f'/api/v1/tasks/{tid}/progress',headers=ah,json={'progress':100})
    assert progress_100.status_code==403,progress_100.text
    close=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=ah,json={'target_stage':'DONE'})
    assert close.status_code==403,close.text
    governance_write=client.put(f'/api/v1/projects/{pid}/workflow',headers=ah,json={
        'enabled':True,'stages':[{'key':'OPEN','name':'Open','order':1,'approval_role':'none','sla_seconds':None}]})
    assert governance_write.status_code==403,governance_write.text
    artifact=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/governance-proof',
        'commit_sha':'governance-proof','metadata':{'verified':True,'test_summary':{'total':1,'passed':1,'failed':0}}})
    assert artifact.status_code==200,artifact.text
    admin_progress=client.post(f'/api/v1/tasks/{tid}/progress',headers=ADMIN,json={'progress':100})
    assert admin_progress.status_code==200,admin_progress.text
    self_review=client.post(f'/api/v1/tasks/{tid}/review',headers=ah,json={'decision':'APPROVE'})
    assert self_review.status_code==403,self_review.text
    self_acceptance=client.post(f"/api/v1/requirements/{req.json()['id']}/acceptance",
        headers=ah,json={'decision':'APPROVE','verified_criteria':[0]})
    assert self_acceptance.status_code==403,self_acceptance.text

    # Disabling the Agent itself revokes its credential and active task grant.
    disabled=client.patch(f"/api/v1/agents/{agent['id']}",headers=owner_headers,json={
        'name':agent['name'],'description':agent['description'],'status':'DISABLED'})
    assert disabled.status_code==200,disabled.text
    assert client.get('/api/v1/mcp/context',headers=ah).status_code==401
    with main_module.conn() as c:
        state=c.execute("SELECT status FROM agent_task_assignments WHERE id=?",(assignment_id,)).fetchone()
        grant_state=c.execute("SELECT status FROM agent_task_grants WHERE id=?",(task_grant.json()['id'],)).fetchone()
        token_state=c.execute("SELECT status FROM agent_tokens WHERE agent_id=?",(agent['id'],)).fetchone()
    assert state['status']=='REVOKED'
    assert grant_state['status']=='REVOKED'
    assert token_state['status']=='REVOKED'

    reenabled=client.patch(f"/api/v1/agents/{agent['id']}",headers=owner_headers,json={
        'name':agent['name'],'description':agent['description'],'status':'ACTIVE'})
    assert reenabled.status_code==200,reenabled.text
    human_review=client.post(f'/api/v1/tasks/{tid}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert human_review.status_code==200,human_review.text
    assert client.get('/api/v1/mcp/context',headers=ah).status_code==401
    assert client.get('/api/v1/agents/me/tasks',headers=ah).status_code==401


def test_agent_task_assignment_is_identity_scoped_and_revocable():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid,member_id,member_token,tid=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Assigned Agent','description':'Agent assignment regression test'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']; agent_token=created.json()['token']
    bound=client.post(f"/api/v1/agents/{agent['id']}/projects",headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'})
    assert bound.status_code==200,bound.text
    assigned=client.post(f'/api/v1/tasks/{tid}/agent-assignments',headers=ADMIN,json={
        'agent_id':agent['id']})
    assert assigned.status_code==200,assigned.text
    assignment_id=assigned.json()['id']
    ah={'Authorization':'Bearer '+agent_token}
    inbox=client.get('/api/v1/agents/me/tasks',headers=ah)
    assert inbox.status_code==200 and any(x['task_id']==tid for x in inbox.json()['items'])
    accepted=client.post(f'/api/v1/agent-assignments/{assignment_id}/accept',headers=ah,json={})
    assert accepted.status_code==200 and accepted.json()['status']=='ACCEPTED'
    task_grant=client.post(f'/api/v1/tasks/{tid}/agent-grants',headers=owner_headers,json={
        'agent_id':agent['id'],'requested_scope':['task.read','task.progress.report']})
    assert task_grant.status_code==200,task_grant.text
    assert client.post(f"/api/v1/agent-grants/{task_grant.json()['id']}/accept",headers=ah).status_code==200
    progress=client.post(f'/api/v1/tasks/{tid}/progress',headers=ah,json={'progress':25,'note':'Agent execution'})
    assert progress.status_code==200,progress.text
    import json
    with main_module.conn() as c:
        audit=c.execute('SELECT actor_member_id,payload FROM events WHERE id=?',(progress.json()['event_id'],)).fetchone()
    audit_payload=json.loads(audit['payload'])
    assert audit['actor_member_id'] is None
    assert audit_payload['actor_type']=='AGENT' and audit_payload['agent_id']==agent['id']

    other=client.post('/api/v1/agents',headers=ADMIN,json={'name':'Unassigned Agent'}).json()
    assert client.post(f"/api/v1/agents/{other['agent']['id']}/projects",headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'}).status_code==200
    oh={'Authorization':'Bearer '+other['token']}
    denied=client.post(f'/api/v1/tasks/{tid}/progress',headers=oh,json={'progress':40})
    assert denied.status_code==403

    revoked=client.post(f'/api/v1/agent-assignments/{assignment_id}/revoke',headers=ADMIN,json={
        'reason':'Legacy assignment retired'})
    assert revoked.status_code==200 and revoked.json()['status']=='REVOKED'
    # The legacy assignment lifecycle is independent; the accepted owner Grant still authorizes progress.
    still_allowed=client.post(f'/api/v1/tasks/{tid}/progress',headers=ah,json={'progress':50})
    assert still_allowed.status_code==200,still_allowed.text
    grant_revoked=client.delete(f"/api/v1/agent-grants/{task_grant.json()['id']}",headers=owner_headers)
    assert grant_revoked.status_code==200,grant_revoked.text
    denied_after_revoke=client.post(f'/api/v1/tasks/{tid}/progress',headers=ah,json={'progress':60})
    assert denied_after_revoke.status_code==403





def test_disabling_agent_owner_revokes_agent_identity_and_assignments_permanently():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    project_id,_,_,task_id=setup_project_task()
    owner=client.post('/api/v1/members',headers=ADMIN,json={'name':'Agent Owner To Disable'})
    assert owner.status_code==200,owner.text
    owner_id=owner.json()['id']
    owner_headers={'Authorization':'Bearer '+owner.json()['token']}

    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Owner Controlled Agent','description':'Disabled with owner account'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']; agent_token=created.json()['token']
    agent_headers={'Authorization':'Bearer '+agent_token}
    bound=client.post(f"/api/v1/agents/{agent['id']}/projects",headers=ADMIN,json={
        'project_id':project_id,'role':'member','work_function':'developer'})
    assert bound.status_code==200,bound.text
    assigned=client.post(f'/api/v1/tasks/{task_id}/agent-assignments',headers=ADMIN,json={
        'agent_id':agent['id']})
    assert assigned.status_code==200,assigned.text
    assignment_id=assigned.json()['id']
    assert client.post(f'/api/v1/agent-assignments/{assignment_id}/accept',
        headers=agent_headers,json={}).status_code==200

    disabled=client.post(f'/api/v1/members/{owner_id}/disable',headers=ADMIN)
    assert disabled.status_code==200,disabled.text
    assert disabled.json()['disabled_agent_count']==1
    assert client.get('/api/v1/mcp/context',headers=agent_headers).status_code==401
    with main_module.conn() as c:
        agent_state=c.execute("SELECT status FROM agents WHERE id=?",(agent['id'],)).fetchone()
        token_state=c.execute("SELECT status FROM agent_tokens WHERE agent_id=?",(agent['id'],)).fetchone()
        assignment_state=c.execute("SELECT status FROM agent_task_assignments WHERE id=?",(assignment_id,)).fetchone()
    assert agent_state['status']=='DISABLED'
    assert token_state['status']=='REVOKED'
    assert assignment_state['status']=='REVOKED'

    enabled=client.post(f'/api/v1/members/{owner_id}/enable',headers=ADMIN)
    assert enabled.status_code==200,enabled.text
    assert client.get('/api/v1/mcp/context',headers=agent_headers).status_code==401
    with main_module.conn() as c:
        assert c.execute("SELECT status FROM agents WHERE id=?",(agent['id'],)).fetchone()['status']=='DISABLED'



def test_disabling_agent_owner_account_revokes_collaboration_grants():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _, owner_id, owner_token, task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+owner_token}
    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Owner Disable Collaboration Agent'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    agent_headers={'Authorization':'Bearer '+created.json()['token']}
    client.get(f'/api/v1/tasks/{task_id}/collaboration-session',headers=owner_headers)
    grant=client.post(f'/api/v1/tasks/{task_id}/collaboration-grants',headers=owner_headers,json={
        'agent_id':agent['id'],'scopes':['session.read']})
    assert grant.status_code==200,grant.text
    grant_id=grant.json()['id']
    accepted=client.post(f'/api/v1/collaboration-grants/{grant_id}/accept',headers=agent_headers)
    assert accepted.status_code==200,accepted.text

    disabled=client.post(f'/api/v1/members/{owner_id}/disable',headers=ADMIN)
    assert disabled.status_code==200,disabled.text
    with main_module.conn() as c:
        row=c.execute("""SELECT status,revoked_at,revoked_by_member_id,revoke_reason
            FROM agent_collaboration_grants WHERE id=?""",(grant_id,)).fetchone()
    assert row['status']=='REVOKED' and row['revoked_at']
    admin_id=client.get('/api/v1/me',headers=ADMIN).json()['id']
    assert row['revoked_by_member_id']==admin_id
    assert row['revoke_reason']=='Agent owner account disabled'

    enabled=client.post(f'/api/v1/members/{owner_id}/enable',headers=ADMIN)
    assert enabled.status_code==200,enabled.text
    assert client.get('/api/v1/mcp/context',headers=agent_headers).status_code==401
    with main_module.conn() as c:
        assert c.execute("SELECT status FROM agents WHERE id=?",(agent['id'],)).fetchone()['status']=='DISABLED'
        assert c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
            (grant_id,)).fetchone()['status']=='REVOKED'


def test_agent_unbind_revokes_legacy_assignment_but_not_owner_task_grant():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    project_id,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Unbind Revocation Agent','description':'Task grant is independent of project binding'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']; token=created.json()['token']
    agent_headers={'Authorization':'Bearer '+token}

    bound=client.post(f"/api/v1/agents/{agent['id']}/projects",headers=ADMIN,json={
        'project_id':project_id,'role':'member','work_function':'developer'})
    assert bound.status_code==200,bound.text
    assigned=client.post(f'/api/v1/tasks/{task_id}/agent-assignments',headers=ADMIN,json={
        'agent_id':agent['id']})
    assert assigned.status_code==200,assigned.text
    assignment_id=assigned.json()['id']
    accepted=client.post(f'/api/v1/agent-assignments/{assignment_id}/accept',
        headers=agent_headers,json={})
    assert accepted.status_code==200,accepted.text
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,json={
        'agent_id':agent['id'],'requested_scope':['task.read','task.progress.report']})
    assert grant.status_code==200,grant.text
    assert client.post(f"/api/v1/agent-grants/{grant.json()['id']}/accept",
        headers=agent_headers).status_code==200
    assert client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers).status_code==200

    # A valid Grant authorizes only its task, not unrelated tasks in the same project.
    other_project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Unbound Agent Project'})
    assert other_project.status_code==200,other_project.text
    other_requirement=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':other_project.json()['id'],'title':'Private requirement'})
    assert other_requirement.status_code==200,other_requirement.text
    other_task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':other_requirement.json()['id'],'title':'Unassigned task'})
    assert other_task.status_code==200,other_task.text
    assert client.get(f"/api/v1/tasks/{other_task.json()['id']}",headers=agent_headers).status_code==403

    unbound=client.delete(f"/api/v1/agents/{agent['id']}/projects/{project_id}",headers=ADMIN)
    assert unbound.status_code==200,unbound.text
    assert unbound.json()['revoked_assignment_count']==1
    with main_module.conn() as c:
        state=c.execute("SELECT status FROM agent_task_assignments WHERE id=?",(assignment_id,)).fetchone()
        grant_state=c.execute("SELECT status FROM agent_task_grants WHERE id=?",(grant.json()['id'],)).fetchone()
    assert state['status']=='REVOKED'
    assert grant_state['status']=='ACCEPTED'
    assert client.get('/api/v1/agents/me/tasks',headers=agent_headers).json()['items']==[]
    assert client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers).status_code==200
    assert client.post(f'/api/v1/tasks/{task_id}/progress',headers=agent_headers,
        json={'progress':40,'note':'Still authorized by owner task grant'}).status_code==200

    rebound=client.post(f"/api/v1/agents/{agent['id']}/projects",headers=ADMIN,json={
        'project_id':project_id,'role':'member','work_function':'developer'})
    assert rebound.status_code==200,rebound.text
    assert client.get('/api/v1/agents/me/tasks',headers=agent_headers).json()['items']==[]
    assert client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers).status_code==200

    # Revoking the owner Grant, not changing project binding, ends task access.
    revoked=client.delete(f"/api/v1/agent-grants/{grant.json()['id']}",headers=owner_headers)
    assert revoked.status_code==200,revoked.text
    assert client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers).status_code==403
    assert client.post(f'/api/v1/tasks/{task_id}/progress',headers=agent_headers,
        json={'progress':50,'note':'Grant was revoked'}).status_code==403


def test_agent_token_rotation_and_revocation_preserve_collaboration_grant_only():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    project_id,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Token Lifecycle Agent','description':'Token rotation and revocation contract'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    original=created.json()['token']
    assert created.json()['token_once'] is True
    original_headers={'Authorization':'Bearer '+original}

    task_grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,json={
        'agent_id':agent['id'],'requested_scope':['task.read','task.progress.report']})
    assert task_grant.status_code==200,task_grant.text
    task_grant_id=task_grant.json()['id']
    session=client.get(f'/api/v1/tasks/{task_id}/collaboration-session',headers=owner_headers)
    assert session.status_code==200,session.text
    collaboration_grant=client.post(f'/api/v1/tasks/{task_id}/collaboration-grants',
        headers=owner_headers,json={'agent_id':agent['id'],'scopes':['session.read']})
    assert collaboration_grant.status_code==200,collaboration_grant.text
    collaboration_grant_id=collaboration_grant.json()['id']
    accepted_task=client.post(f'/api/v1/agent-grants/{task_grant_id}/accept',headers=original_headers)
    assert accepted_task.status_code==200,accepted_task.text
    accepted_collaboration=client.post(
        f'/api/v1/collaboration-grants/{collaboration_grant_id}/accept',headers=original_headers)
    assert accepted_collaboration.status_code==200,accepted_collaboration.text

    # Credential verification must return identity data without mutating request-scoped audit context.
    from app.agent_identity import authenticate_agent_token
    prior_agent_context=main_module._agent_ctx.get()
    identity=authenticate_agent_token(main_module.conn,original)
    assert identity['agent_id']==agent['id']
    assert main_module._agent_ctx.get()==prior_agent_context
    assert client.get('/api/v1/mcp/context',headers=original_headers).status_code==200

    rotated=client.post(f"/api/v1/agents/{agent['id']}/tokens/rotate",headers=owner_headers)
    assert rotated.status_code==200,rotated.text
    replacement=rotated.json()['token']
    assert rotated.json()['token_once'] is True
    assert replacement != original
    assert client.get('/api/v1/mcp/context',headers=original_headers).status_code==401
    replacement_headers={'Authorization':'Bearer '+replacement}
    context=client.get('/api/v1/mcp/context',headers=replacement_headers)
    assert context.status_code==200,context.text
    assert context.json()['actor_type']=='AGENT'
    assert context.json()['agent_id']==agent['id']
    with main_module.conn() as c:
        task_state=c.execute("SELECT status FROM agent_task_grants WHERE id=?",(task_grant_id,)).fetchone()
        collaboration_state=c.execute(
            "SELECT status FROM agent_collaboration_grants WHERE id=?",(collaboration_grant_id,)).fetchone()
    assert task_state['status']=='ACCEPTED'
    assert collaboration_state['status']=='ACCEPTED'
    assert client.get(f'/api/v1/tasks/{task_id}/collaboration-messages',
        headers=replacement_headers,params={'grant_id':collaboration_grant_id}).status_code==200

    revoked=client.post(f"/api/v1/agents/{agent['id']}/tokens/revoke",headers=owner_headers)
    assert revoked.status_code==200 and revoked.json()['status']=='REVOKED'
    assert client.get('/api/v1/mcp/context',headers=replacement_headers).status_code==401
    with main_module.conn() as c:
        task_state=c.execute("SELECT status FROM agent_task_grants WHERE id=?",(task_grant_id,)).fetchone()
        collaboration_state=c.execute(
            "SELECT status FROM agent_collaboration_grants WHERE id=?",(collaboration_grant_id,)).fetchone()
    assert task_state['status']=='REVOKED'
    assert collaboration_state['status']=='ACCEPTED'

    # A fresh credential can use the still-valid identity-level CollaborationGrant,
    # while the revoked Task Execution Grant remains permanently revoked.
    reissued=client.post(f"/api/v1/agents/{agent['id']}/tokens/rotate",headers=owner_headers)
    assert reissued.status_code==200,reissued.text
    reissued_headers={'Authorization':'Bearer '+reissued.json()['token']}
    assert client.get('/api/v1/mcp/context',headers=reissued_headers).status_code==200
    assert client.get(f'/api/v1/tasks/{task_id}/collaboration-messages',
        headers=reissued_headers,params={'grant_id':collaboration_grant_id}).status_code==200
    assert client.get(f'/api/v1/tasks/{task_id}',headers=reissued_headers).status_code==403

    with main_module.conn() as c:
        token_rows=c.execute("SELECT token_hash,status FROM agent_tokens WHERE agent_id=?",(agent['id'],)).fetchall()
        events=c.execute("SELECT event_type,payload FROM events WHERE actor_member_id=? ORDER BY created_at DESC LIMIT 30",
            (member_id,)).fetchall()
    assert len(token_rows)>=3
    assert all(row['token_hash'] not in (original,replacement,reissued.json()['token']) for row in token_rows)
    assert sum(row['status']=='ACTIVE' for row in token_rows)==1
    assert sum(row['status']=='REVOKED' for row in token_rows)>=2
    event_types={row['event_type'] for row in events}
    assert 'agent.token.rotated' in event_types
    assert 'agent.token.revoked' in event_types


def test_agent_management_is_scoped_to_owning_member_identity():
    first=client.post('/api/v1/members',headers=ADMIN,json={'name':'Agent Owner One'}).json()
    second=client.post('/api/v1/members',headers=ADMIN,json={'name':'Agent Owner Two'}).json()
    first_headers={'Authorization':'Bearer '+first['token']}
    second_headers={'Authorization':'Bearer '+second['token']}

    created=client.post('/api/v1/agents',headers=first_headers,json={
        'name':'Private Member Agent','description':'Owner-scoped Agent'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    assert agent['owner_member_id']==first['id']
    assert [item['id'] for item in client.get('/api/v1/agents',headers=first_headers).json()]==[agent['id']]
    assert client.get('/api/v1/agents',headers=second_headers).json()==[]

    assert client.get(f"/api/v1/agents/{agent['id']}",headers=second_headers).status_code==403
    assert client.post(f"/api/v1/agents/{agent['id']}/tokens/rotate",headers=second_headers).status_code==403
    assert client.post(f"/api/v1/agents/{agent['id']}/tokens/revoke",headers=second_headers).status_code==403

    owner_view=client.get(f"/api/v1/agents/{agent['id']}",headers=first_headers)
    assert owner_view.status_code==200 and owner_view.json()['owner_member_id']==first['id']
    assert owner_view.json()['task_grants']==[]
    assert owner_view.json()['collaboration_grants']==[]


def test_web_password_login_change_password_and_logout_session_lifecycle():
    username='session.lifecycle.user'
    old_password='Initial-Password-123!'
    new_password='Changed-Password-456!'
    created=client.post('/api/v1/members',headers=ADMIN,json={
        'name':'Session Lifecycle User','username':username,'password':old_password})
    assert created.status_code==200,created.text
    member_id=created.json()['id']

    login=client.post('/api/v1/auth/login',json={'username':username,'password':old_password})
    assert login.status_code==200,login.text
    access_token=login.json()['access_token']
    headers={'Authorization':'Bearer '+access_token}
    assert client.get('/api/v1/me',headers=headers).json()['id']==member_id

    changed=client.post('/api/v1/auth/change-password',headers=headers,json={
        'current_password':old_password,'new_password':new_password})
    assert changed.status_code==200,changed.text
    rotated_token=changed.json()['access_token']
    assert rotated_token and rotated_token != access_token
    assert client.get('/api/v1/me',headers=headers).status_code==401
    rotated_headers={'Authorization':'Bearer '+rotated_token}
    assert client.get('/api/v1/me',headers=rotated_headers).status_code==200

    old_password_login=client.post('/api/v1/auth/login',json={
        'username':username,'password':old_password})
    assert old_password_login.status_code==401
    new_password_login=client.post('/api/v1/auth/login',json={
        'username':username,'password':new_password})
    assert new_password_login.status_code==200
    latest_headers={'Authorization':'Bearer '+new_password_login.json()['access_token']}

    logout=client.post('/api/v1/auth/logout',headers=latest_headers)
    assert logout.status_code==200 and logout.json()['logged_out'] is True
    assert client.get('/api/v1/me',headers=latest_headers).status_code==401


def test_project_requirement_task_message_flow():
    _,mid,token,tid=setup_project_task()
    msg=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Start','content':'Please begin'}); assert msg.status_code==200
    nh={'Authorization':f'Bearer {token}'}
    n=client.get('/api/v1/me/notifications',headers=nh); assert len(n.json()['items'])==1
    assert n.json()['next_cursor'] > 0
    ack=client.post('/api/v1/messages/'+msg.json()['id']+'/ack',headers=nh,json={'status':'ACKNOWLEDGED'}); assert ack.status_code==200
    duplicate=client.post('/api/v1/messages/'+msg.json()['id']+'/ack',headers=nh,json={'status':'ACKNOWLEDGED'})
    assert duplicate.status_code==200 and duplicate.json()['idempotent'] is True
    conflict=client.post('/api/v1/messages/'+msg.json()['id']+'/ack',headers=nh,json={'status':'REJECTED'})
    assert conflict.status_code==409
    pr=client.post(f'/api/v1/tasks/{tid}/progress',headers=nh,json={'progress':100,'note':'Ready for review'}); assert pr.status_code==200
    assert client.get(f'/api/v1/tasks/{tid}',headers=nh).json()['status']=='REVIEW'

def test_project_isolation_and_assignment_enforcement():
    _,mid,token,tid=setup_project_task()
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Outsider'}).json()
    oh={'Authorization':f"Bearer {outsider['token']}"}
    assert client.get(f'/api/v1/tasks/{tid}',headers=oh).status_code==403
    assert client.get('/api/v1/projects',headers=oh).json()==[]
    assert client.post(f'/api/v1/tasks/{tid}/progress',headers=oh,json={'progress':10}).status_code==403
    assert client.get(f'/api/v1/tasks/{tid}',headers={'Authorization':f'Bearer {token}'}).status_code==200

def test_notification_cursor_and_idempotency():
    _,mid,token,tid=setup_project_task()
    nh={'Authorization':f'Bearer {token}'}
    for i in range(3):
        assert client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':f'M{i}','content':'x'}).status_code==200
    page1=client.get('/api/v1/me/notifications?limit=2',headers=nh).json()
    assert len(page1['items'])==2 and page1['has_more']
    page2=client.get(f"/api/v1/me/notifications?after={page1['next_cursor']}&limit=2",headers=nh).json()
    assert len(page2['items'])==1 and page2['items'][0]['seq']>page1['next_cursor']
    headers={**nh,'Idempotency-Key':'progress-once'}
    first=client.post(f'/api/v1/tasks/{tid}/progress',headers=headers,json={'progress':30}).json()
    second=client.post(f'/api/v1/tasks/{tid}/progress',headers=headers,json={'progress':30}).json()
    assert first['event_id']==second['event_id'] and second['idempotent_replay']

def test_project_member_management_and_review_gate():
    pid,_,developer_token,tid=setup_project_task()
    reviewer=client.post('/api/v1/members',headers=ADMIN,json={'name':'Reviewer'}).json()
    add=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':reviewer['id'],'role':'reviewer'})
    assert add.status_code==200
    listing=client.get(f'/api/v1/projects/{pid}/members',headers=ADMIN).json()
    assert any(x['id']==reviewer['id'] and x['project_role']=='reviewer' for x in listing)
    rh={'Authorization':f"Bearer {reviewer['token']}"}
    assert client.post(f'/api/v1/tasks/{tid}/review',headers=rh,json={'decision':'APPROVE'}).status_code==409
    dh={'Authorization':f'Bearer {developer_token}'}
    assert client.post(f'/api/v1/tasks/{tid}/progress',headers=dh,json={'progress':100}).status_code==200
    approved=client.post(f'/api/v1/tasks/{tid}/review',headers=rh,json={'decision':'APPROVE','comment':'Acceptance criteria met'})
    assert approved.status_code==200 and approved.json()['status']=='DONE'

def test_dashboard_and_security_headers():
    r=client.get('/')
    assert r.status_code==200 and 'DAEP' in r.text
    assert r.headers['x-frame-options']=='DENY'
    assert r.headers['x-content-type-options']=='nosniff'

def test_rc2_database_migration_is_additive(tmp_path):
    import sqlite3
    import app.main as module
    old_db=module.DB
    target=str(tmp_path/'legacy.db')
    db=sqlite3.connect(target)
    db.execute("CREATE TABLE members(id TEXT PRIMARY KEY,name TEXT NOT NULL,role TEXT NOT NULL DEFAULT 'developer',token TEXT UNIQUE NOT NULL,created_at TEXT NOT NULL)")
    db.execute("INSERT INTO members VALUES('legacy-member','Legacy','developer','legacy-plaintext-token','2026-01-01T00:00:00+00:00')")
    db.execute("CREATE TABLE messages(id TEXT PRIMARY KEY,recipient_member_id TEXT NOT NULL,task_id TEXT,message_type TEXT,title TEXT,content TEXT,priority TEXT,status TEXT NOT NULL DEFAULT 'PENDING',created_at TEXT NOT NULL,acked_at TEXT)")
    db.execute("INSERT INTO messages VALUES('msg-old','member-old',NULL,'COLLABORATION','legacy','body','NORMAL','PENDING','2026-01-01T00:00:00+00:00',NULL)")
    db.commit(); db.close()
    module.DB=target
    try:
        module.init()
        db=sqlite3.connect(target)
        cols={x[1] for x in db.execute('PRAGMA table_info(messages)')}
        row=db.execute("SELECT id,seq,attempts FROM messages WHERE id='msg-old'").fetchone()
        assert {'seq','attempts','last_attempt_at'} <= cols
        assert row[0]=='msg-old' and row[1]>0 and row[2]==0
        digest=db.execute("SELECT token FROM members WHERE id='legacy-member'").fetchone()[0]
        assert digest==hashlib.sha256(b'legacy-plaintext-token').hexdigest()
        db.close()
    finally:
        module.DB=old_db

def test_transactional_outbox_claim_and_lease_ownership():
    _,mid,_,tid=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Dispatch','content':'hello'})
    assert sent.status_code==200
    claim=client.post('/internal/v1/outbox/claim',headers=WORKER,json={'worker_id':'worker-a','limit':100,'lease_seconds':30})
    assert claim.status_code==200 and claim.json()['count']>=1
    item=next(x for x in claim.json()['items'] if x['payload']['message_id']==sent.json()['id'])
    wrong=client.post(f"/internal/v1/outbox/{item['id']}/complete",headers=WORKER,json={'worker_id':'worker-a','lease_token':'x'*40})
    assert wrong.status_code==409
    done=client.post(f"/internal/v1/outbox/{item['id']}/complete",headers=WORKER,json={'worker_id':'worker-a','lease_token':item['lease_token']})
    assert done.status_code==200 and done.json()['status']=='SENT'
    empty=client.post('/internal/v1/outbox/claim',headers=WORKER,json={'worker_id':'worker-a','lease_token':item['lease_token']})
    assert empty.json()['count']==0

def test_outbox_failure_schedules_retry():
    _,mid,member_token,tid=setup_project_task()
    client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Retry','content':'hello'})
    claim=client.post('/internal/v1/outbox/claim',headers=WORKER,json={'worker_id':'worker-retry'}).json()
    item=next(x for x in claim['items'] if x['payload']['title']=='Retry')
    failed=client.post(f"/internal/v1/outbox/{item['id']}/fail",headers=WORKER,json={'worker_id':'worker-retry','lease_token':item['lease_token'],'error':'temporary broker outage'})
    assert failed.status_code==200 and failed.json()['status']=='PENDING'
    # Backoff keeps it unavailable until retry time; the inbox copy remains durable.
    assert client.post('/internal/v1/outbox/claim',headers=WORKER,json={'worker_id':'worker-retry'}).json()['count']==0
    inbox=client.get('/api/v1/me/notifications',headers={'Authorization':f'Bearer {member_token}'})
    assert inbox.status_code==200 and len(inbox.json()['items'])==1



def test_rc26_stage9_expired_outbox_lease_reclaims_and_rejects_stale_worker():
    import sqlite3
    _,member_id,member_token,task_id=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':member_id,'task_id':task_id,
        'title':'Lease recovery','content':'Recover after worker interruption'})
    assert sent.status_code==200
    first_claim=client.post('/internal/v1/outbox/claim',headers=WORKER,json={
        'worker_id':'worker-interrupted','lease_seconds':30,'limit':100})
    assert first_claim.status_code==200
    item=next(x for x in first_claim.json()['items']
              if x['payload'].get('message_id')==sent.json()['id'])
    old_token=item['lease_token']

    # Simulate process death after claim: the lease expires without completion.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE outbox SET lease_until='2000-01-01T00:00:00+00:00' WHERE id=?",(item['id'],))
    db.commit();db.close()

    second_claim=client.post('/internal/v1/outbox/claim',headers=WORKER,json={
        'worker_id':'worker-recovery','lease_seconds':30,'limit':100})
    assert second_claim.status_code==200
    recovered=next(x for x in second_claim.json()['items'] if x['id']==item['id'])
    assert recovered['attempts']==item['attempts']+1
    assert recovered['lease_token']!=old_token

    stale=client.post(f"/internal/v1/outbox/{item['id']}/complete",headers=WORKER,json={
        'worker_id':'worker-interrupted','lease_token':old_token})
    assert stale.status_code==409
    completed=client.post(f"/internal/v1/outbox/{item['id']}/complete",headers=WORKER,json={
        'worker_id':'worker-recovery','lease_token':recovered['lease_token']})
    assert completed.status_code==200 and completed.json()['status']=='SENT'
    duplicate=client.post(f"/internal/v1/outbox/{item['id']}/complete",headers=WORKER,json={
        'worker_id':'worker-recovery','lease_token':recovered['lease_token']})
    assert duplicate.status_code==409

    inbox=client.get('/api/v1/me/notifications',headers={'Authorization':'Bearer '+member_token})
    assert inbox.status_code==200
    assert sum(1 for x in inbox.json()['items'] if x['id']==sent.json()['id'])==1


def test_websocket_auth_uses_hashed_member_token():
    _,_,member_token,_=setup_project_task()
    with client.websocket_connect(f'/ws/v1?token={member_token}') as ws:
        greeting=ws.receive_json()
        assert greeting['type']=='connected'


def test_websocket_rejects_member_with_disabled_password_status():
    from starlette.websockets import WebSocketDisconnect
    _,member_id,member_token,_=setup_project_task()
    disabled=client.post(f'/api/v1/members/{member_id}/disable',headers=ADMIN)
    assert disabled.status_code==200, disabled.text
    # Simulate a legacy/inconsistent row where a stale token remains ACTIVE
    # after password deactivation; password_status must independently deny it.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE members SET token_status='ACTIVE' WHERE id=?",(member_id,))
    db.commit(); db.close()
    try:
        with client.websocket_connect(f'/ws/v1?token={member_token}'):
            assert False, 'Disabled Member must not establish a notification websocket'
    except WebSocketDisconnect as exc:
        assert exc.code==1008

def test_tenant_creation_and_token_lifecycle():
    t=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Tenant B'}); assert t.status_code==200
    tid=t.json()['id']
    m=client.post('/api/v1/members',headers=ADMIN,json={'name':'Tenant B Dev','tenant_id':tid}); assert m.status_code==200
    token=m.json()['token']; mid=m.json()['id']
    assert client.get('/api/v1/me',headers={'Authorization':f'Bearer {token}'}).json()['id']==mid
    revoked=client.post(f'/api/v1/members/{mid}/revoke-token',headers=ADMIN); assert revoked.status_code==200
    assert client.get('/api/v1/me',headers={'Authorization':f'Bearer {token}'}).status_code==401
    rotated=client.post(f'/api/v1/members/{mid}/rotate-token',headers=ADMIN); assert rotated.status_code==200
    new=rotated.json()['token']
    assert client.get('/api/v1/me',headers={'Authorization':f'Bearer {new}'}).status_code==200

def test_tenant_project_isolation():
    t=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Tenant C'}).json()['id']
    m=client.post('/api/v1/members',headers=ADMIN,json={'name':'Tenant C Dev','tenant_id':t}).json()
    ch={'Authorization':f"Bearer {m['token']}"}
    p=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Tenant C Project','tenant_id':t}); assert p.status_code==200
    add=client.post(f"/api/v1/projects/{p.json()['id']}/members",headers=ADMIN,json={'member_id':m['id'],'role':'manager'}); assert add.status_code==200
    # The global admin can see all tenants; a tenant member cannot see default-tenant resources.
    default_project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Default Tenant Project'}).json()
    listed=client.get('/api/v1/projects',headers=ch).json()
    assert default_project['id'] not in [x['id'] for x in listed]
    assert p.json()['id'] in [x['id'] for x in listed]

def test_cross_tenant_membership_and_assignment_rejected():
    t=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Tenant D'}).json()['id']
    m=client.post('/api/v1/members',headers=ADMIN,json={'name':'Tenant D Dev','tenant_id':t}).json()
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Default Only'}).json()
    add=client.post(f"/api/v1/projects/{project['id']}/members",headers=ADMIN,json={'member_id':m['id'],'role':'member'})
    assert add.status_code==400


def test_oidc_state_is_one_time_and_pkce_verifier_is_server_side():
    import app.main as module
    state, nonce, verifier = module._oidc_state_record()
    assert len(state) > 30 and len(nonce) > 30 and len(verifier) > 40
    module._verify_oidc_browser_state(state,state)
    from fastapi import HTTPException
    try:
        module._verify_oidc_browser_state(state,'attacker-controlled-state')
        assert False, 'OIDC state must be bound to the initiating browser'
    except HTTPException as exc:
        assert exc.status_code == 400
    consumed_nonce, consumed_verifier = module._consume_oidc_state(state)
    assert consumed_nonce == nonce and consumed_verifier == verifier
    try:
        module._consume_oidc_state(state)
        assert False, 'OIDC state must not be reusable'
    except HTTPException as exc:
        assert exc.status_code == 400


def test_postgres_adapter_translates_sqlite_compatibility_statements():
    import app.main as module

    class FakeCursor:
        rowcount = 1
        def fetchone(self): return {'name': 'tenant_id'}
        def fetchall(self): return [{'name': 'tenant_id'}]

    class FakeConnection:
        def __init__(self): self.calls=[]
        def execute(self, sql, args=()):
            self.calls.append((sql,args))
            return FakeCursor()

    pg = module._PGConn.__new__(module._PGConn)
    pg.c = FakeConnection()
    noop = pg.execute('PRAGMA foreign_keys=ON')
    assert noop.rowcount == 0 and pg.c.calls == []
    pg.execute('PRAGMA table_info(members)')
    assert 'information_schema.columns' in pg.c.calls[-1][0]
    pg.execute("INSERT OR IGNORE INTO tenants(id,name,status) VALUES(?,?,?)", ('t1','Tenant','ACTIVE'))
    sql,args = pg.c.calls[-1]
    assert sql == 'INSERT INTO tenants(id,name,status) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING'
    assert args == ('t1','Tenant','ACTIVE')
    pg.execute('BEGIN IMMEDIATE')
    assert pg.c.calls[-1][0] == 'BEGIN'


def test_outbox_and_audit_events_use_resource_tenant():
    import sqlite3, os
    tenant = client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Outbox Tenant'}).json()['id']
    member = client.post('/api/v1/members',headers=ADMIN,json={'name':'Tenant User','tenant_id':tenant}).json()
    mh={'Authorization':f"Bearer {member['token']}"}
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Tenant Project','tenant_id':tenant}).json()
    assert client.post(f"/api/v1/projects/{project['id']}/members",headers=ADMIN,json={'member_id':member['id'],'role':'manager'}).status_code==200
    req=client.post('/api/v1/requirements',headers=mh,json={'project_id':project['id'],'title':'Tenant Req'}).json()
    task=client.post('/api/v1/tasks',headers=mh,json={'requirement_id':req['id'],'title':'Tenant Task','assignee_member_ids':[member['id']]}).json()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':member['id'],'project_id':project['id'],'task_id':task['id'],'title':'Tenant dispatch','content':'hello'})
    assert sent.status_code == 200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    outbox_tenant=db.execute("SELECT tenant_id FROM outbox WHERE json_extract(payload,'$.message_id')=?",(sent.json()['id'],)).fetchone()[0]
    assert outbox_tenant == tenant
    db.close()
    revoke=client.post(f"/api/v1/members/{member['id']}/revoke-token",headers=ADMIN)
    assert revoke.status_code == 200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    audit=db.execute("SELECT tenant_id FROM events WHERE event_type='member.token.revoked' ORDER BY created_at DESC LIMIT 1").fetchone()[0]
    db.close()
    assert audit == tenant


def test_outbox_endpoints_reject_admin_credential_and_accept_worker_credential():
    _,mid,_,tid=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Worker auth','content':'payload'})
    assert sent.status_code==200
    denied=client.post('/internal/v1/outbox/claim',headers=ADMIN,json={'worker_id':'worker-secure'})
    assert denied.status_code==401
    accepted=client.post('/internal/v1/outbox/claim',headers=WORKER,json={'worker_id':'worker-secure'})
    assert accepted.status_code==200 and accepted.json()['count']>=1


def test_legacy_cross_tenant_links_are_not_exposed_by_reads():
    tenant_a=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Isolation A'}).json()['id']
    tenant_b=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Isolation B'}).json()['id']
    member_a=client.post('/api/v1/members',headers=ADMIN,json={'name':'A owner','tenant_id':tenant_a}).json()
    member_b=client.post('/api/v1/members',headers=ADMIN,json={'name':'B outsider','tenant_id':tenant_b}).json()
    ha={'Authorization':f"Bearer {member_a['token']}"}
    hb={'Authorization':f"Bearer {member_b['token']}"}
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'A project','tenant_id':tenant_a}).json()
    assert client.post(f"/api/v1/projects/{project['id']}/members",headers=ADMIN,json={'member_id':member_a['id'],'role':'owner'}).status_code==200
    req=client.post('/api/v1/requirements',headers=ha,json={'project_id':project['id'],'title':'A requirement'}).json()
    task=client.post('/api/v1/tasks',headers=ha,json={'requirement_id':req['id'],'title':'A task'}).json()
    # Simulate a bad legacy row written before strict tenant checks existed.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task['id'],member_b['id']))
    db.execute('INSERT INTO project_members(project_id,member_id,role,joined_at) VALUES(?,?,?,?)',(project['id'],member_b['id'],'member','2026-01-01T00:00:00+00:00'))
    db.commit(); db.close()
    from app.main import init
    init()  # Startup migration must quarantine the invalid legacy grants.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    assert db.execute('SELECT 1 FROM assignments WHERE task_id=? AND member_id=?',(task['id'],member_b['id'])).fetchone() is None
    assert db.execute('SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',(project['id'],member_b['id'])).fetchone() is None
    db.close()
    assert project['id'] not in [x['id'] for x in client.get('/api/v1/projects',headers=hb).json()]
    assert client.get('/api/v1/me/tasks',headers=hb).json() == []
    detail=client.get(f"/api/v1/tasks/{task['id']}",headers=ha).json()
    assert all(x['id'] != member_b['id'] for x in detail['assignees'])


def test_schema_migration_ledger_is_idempotent():
    import app.main as module
    module.init()
    module.init()
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    versions={row[0] for row in db.execute('SELECT version FROM schema_migrations')}
    db.close()
    assert {'0005-rc5-baseline','0006-tenant-indexes-oidc-state','0007-platform-admin-boundary'} <= versions


def test_tenant_member_cannot_escalate_to_platform_admin():
    tenant=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Admin Boundary'}).json()['id']
    denied=client.post('/api/v1/members',headers=ADMIN,json={'name':'Fake Admin','role':'admin','tenant_id':tenant})
    assert denied.status_code==422
    tenant_member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Tenant Manager','role':'manager','tenant_id':tenant}).json()
    headers={'Authorization':f"Bearer {tenant_member['token']}"}
    assert client.get('/api/v1/tenants',headers=headers).status_code==403
    assert client.get('/api/v1/members',headers=headers).status_code==403
    assert client.post('/api/v1/tenants',headers=headers,json={'name':'forbidden'}).status_code==403


def test_rc5_secondary_admin_accounts_are_demoted_on_upgrade():
    legacy_raw='legacy-secondary-admin-token-with-32chars'
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute('INSERT INTO members(id,name,role,token,created_at,tenant_id,token_status) VALUES(?,?,?,?,?,?,?)',
               ('legacy-admin','Legacy secondary admin','admin',hashlib.sha256(legacy_raw.encode()).hexdigest(),'2026-01-01T00:00:00+00:00','tenant-default','ACTIVE'))
    db.commit(); db.close()
    from app.main import init
    init()
    headers={'Authorization':f'Bearer {legacy_raw}'}
    assert client.get('/api/v1/me',headers=headers).status_code==200
    assert client.get('/api/v1/tenants',headers=headers).status_code==403
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    role=db.execute("SELECT role FROM members WHERE id='legacy-admin'").fetchone()[0]
    db.close()
    assert role=='manager'

def test_rc44_alembic_head_and_quality_risk_rls_migration_contract():
    from pathlib import Path
    import subprocess
    root=Path(__file__).resolve().parents[1]
    heads=subprocess.check_output(['alembic','heads'],cwd=root,text=True)
    assert '0051_rc61_agent_identity_scope (head)' in heads
    version_migration=(root/'alembic/versions/0038_rc48_workflow_governance_rls.py').read_text()
    assert 'ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(64)' in version_migration
    assert '0038_rc48_workflow_governance_rls' in version_migration
    owner_migration=(root/'alembic/versions/0043_rc53_schema_owner.py').read_text()
    assert "DO " + chr(36) + "daep_owner_transfer" + chr(36) in owner_migration
    assert 'ALTER TABLE public.%I OWNER TO daep_schema_owner' in owner_migration
    assert 'ALTER SEQUENCE public.%I OWNER TO daep_schema_owner' in owner_migration
    assert 'exec_driver_sql' not in owner_migration
    oidc_migration=(root/'alembic/versions/0045_rc55_oidc_state_rls.py').read_text()
    assert 'ALTER TABLE oidc_states ENABLE ROW LEVEL SECURITY' in oidc_migration
    assert 'ALTER TABLE oidc_states FORCE ROW LEVEL SECURITY' in oidc_migration
    assert 'TO daep_runtime, daep_privileged_login' in oidc_migration
    metadata_migration=(root/'alembic/versions/0046_rc56_schema_meta_rls.py').read_text()
    assert '("schema_meta", "daep_schema_meta_privileged")' in metadata_migration
    assert '("schema_migrations", "daep_schema_migrations_privileged")' in metadata_migration
    assert 'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY' in metadata_migration
    assert 'ALTER TABLE {table} FORCE ROW LEVEL SECURITY' in metadata_migration
    assert 'TO daep_privileged_login' in metadata_migration
    assert 'CREATE POLICY daep_tenants_select ON tenants' in metadata_migration
    regression_scope_migration=(root/'alembic/versions/0048_rc58_task_regression_scope.py').read_text()
    assert 'CREATE TRIGGER daep_task_regression_scope_guard' in regression_scope_migration
    assert 'failed_artifact_version_id' in regression_scope_migration
    assert 'NEW.project_id' in regression_scope_migration
    assert "USING ERRCODE = '23514'" in regression_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.daep_validate_task_regression_scope() TO daep_runtime' in regression_scope_migration
    quality_scope_migration=(root/'alembic/versions/0049_rc59_quality_artifact_scope.py').read_text()
    assert '0049_rc59_quality_artifact_scope' in quality_scope_migration
    assert 'daep_artifact_version_scope_guard' in quality_scope_migration
    assert 'daep_project_risk_event_scope_guard' in quality_scope_migration
    assert 'daep_project_risk_occurrence_scope_guard' in quality_scope_migration
    assert 'NEW.artifact_id' in quality_scope_migration
    assert 'NEW.risk_id' in quality_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.daep_validate_artifact_version_scope() TO daep_runtime' in quality_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.daep_validate_project_risk_event_scope() TO daep_runtime' in quality_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.daep_validate_project_risk_occurrence_scope() TO daep_runtime' in quality_scope_migration
    agent_scope_migration=(root/'alembic/versions/0050_rc60_agent_collaboration_scope.py').read_text()
    assert '0050_rc60_agent_collaboration_scope' in agent_scope_migration
    for trigger in (
        'daep_agent_task_grant_scope_guard',
        'daep_agent_task_policy_scope_guard',
        'daep_agent_task_contribution_scope_guard',
        'daep_agent_collaboration_session_scope_guard',
        'daep_agent_collaboration_grant_scope_guard',
        'daep_agent_collaboration_message_scope_guard',
        'daep_agent_collaboration_proposal_scope_guard',
    ):
        assert trigger in agent_scope_migration
    assert 'scope_agent_owner_id <> NEW.owner_member_id' in agent_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.daep_validate_agent_collaboration_proposal_scope() TO daep_runtime' in agent_scope_migration
    assert 'SECURITY DEFINER' not in agent_scope_migration
    assert 'DO $' in agent_scope_migration
    agent_identity_scope_migration=(root/'alembic/versions/0051_rc61_agent_identity_scope.py').read_text()
    assert '0051_rc61_agent_identity_scope' in agent_identity_scope_migration
    for trigger in (
        'daep_agent_identity_scope_guard',
        'daep_agent_token_scope_guard',
        'daep_agent_project_binding_scope_guard',
        'daep_agent_task_assignment_scope_guard',
    ):
        assert trigger in agent_identity_scope_migration
    assert "b.status = 'ACTIVE'" in agent_identity_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.daep_validate_agent_task_assignment_scope() TO daep_runtime' in agent_identity_scope_migration
    assert 'SECURITY DEFINER' not in agent_identity_scope_migration
    assert 'CREATE POLICY daep_tenants_insert ON tenants' in metadata_migration
    assert 'CREATE POLICY daep_tenants_update ON tenants' in metadata_migration
    assert 'CREATE POLICY daep_tenants_delete ON tenants' in metadata_migration
    agent_auth_migration=(root/'alembic/versions/0035_rc45_agent_auth_lookup.py').read_text()
    assert 'daep_authenticate_agent_token' in agent_auth_migration
    assert 'SECURITY DEFINER' in agent_auth_migration
    assert 'daep_authenticator' in agent_auth_migration
    migration=(root/'alembic/versions/0010_rc8_postgres_rls.py').read_text()
    assert 'FORCE ROW LEVEL SECURITY' in migration
    assert 'app.tenant_id' in migration
    assert 'WITH CHECK' in migration
    artifact_migration=(root/'alembic/versions/0032_rc42_artifact_versions.py').read_text()
    assert 'FORCE ROW LEVEL SECURITY' in artifact_migration
    assert 'UNIQUE(task_id, version_number)' in artifact_migration
    assert 'daep_artifact_versions_tenant' in artifact_migration
    risk_migration=(root/'alembic/versions/0034_rc44_quality_risk_events.py').read_text()
    assert 'project_risk_events' in risk_migration
    assert 'project_risk_occurrences' in risk_migration
    assert 'FORCE ROW LEVEL SECURITY' in risk_migration
    assert 'daep_{table}_tenant' in risk_migration
    assert 'project_risk_events' in risk_migration and 'project_risk_occurrences' in risk_migration


def test_rc8_messages_have_explicit_tenant_ownership():
    import sqlite3, app.main as module
    with module.conn() as c:
        cols={r['name'] for r in c.execute('PRAGMA table_info(messages)').fetchall()}
    assert 'tenant_id' in cols

def test_rc8_git_webhook_requires_tenant_for_unscoped_events():
    import app.main as module
    old=module.os.environ.get('DAEP_GIT_WEBHOOK_SECRET')
    module.os.environ['DAEP_GIT_WEBHOOK_SECRET']='git-secret-rc8'
    try:
        missing=client.post('/api/v1/integrations/git/webhook',headers={'X-DAEP-Webhook-Secret':'git-secret-rc8'},json={'event_type':'push','commit_sha':'abc'})
        assert missing.status_code==422
        tenant=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Git Tenant'}).json()['id']
        accepted=client.post('/api/v1/integrations/git/webhook',headers={'X-DAEP-Webhook-Secret':'git-secret-rc8','X-DAEP-Tenant-ID':tenant},json={'event_type':'push','commit_sha':'abc'})
        assert accepted.status_code==200 and accepted.json()['tenant_id']==tenant
    finally:
        if old is None: module.os.environ.pop('DAEP_GIT_WEBHOOK_SECRET',None)
        else: module.os.environ['DAEP_GIT_WEBHOOK_SECRET']=old


def test_dead_letter_operator_replay_is_audited_and_admin_only():
    import sqlite3
    _,mid,_,tid=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Dead letter','content':'recover me'})
    assert sent.status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    outbox_id=db.execute("SELECT id FROM outbox WHERE json_extract(payload,'$.message_id')=?",(sent.json()['id'],)).fetchone()[0]
    db.execute("UPDATE outbox SET status='DEAD',attempts=8,last_error='gateway unavailable' WHERE id=?",(outbox_id,))
    db.commit(); db.close()
    _,_,member_token,_=setup_project_task()
    member_headers={'Authorization':f'Bearer {member_token}'}
    assert client.get('/api/v1/admin/outbox/dead',headers=member_headers).status_code==403
    listing=client.get('/api/v1/admin/outbox/dead',headers=ADMIN)
    assert listing.status_code==200 and any(x['id']==outbox_id for x in listing.json()['items'])
    missing_reason=client.post(f'/api/v1/admin/outbox/{outbox_id}/replay',headers=ADMIN,json={})
    assert missing_reason.status_code==422
    replay=client.post(f'/api/v1/admin/outbox/{outbox_id}/replay',headers=ADMIN,json={'reason':'Broker credentials rotated'})
    assert replay.status_code==200 and replay.json()['status']=='PENDING'
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    row=db.execute("SELECT status,attempts,lease_token,last_error FROM outbox WHERE id=?",(outbox_id,)).fetchone()
    audit=db.execute("SELECT payload FROM events WHERE event_type='outbox.dead.replayed' ORDER BY created_at DESC LIMIT 1").fetchone()
    db.close()
    assert row==('PENDING',0,None,None)
    assert json.loads(audit[0])['reason']=='Broker credentials rotated'
    duplicate=client.post(f'/api/v1/admin/outbox/{outbox_id}/replay',headers=ADMIN,json={'reason':'duplicate'})
    assert duplicate.status_code==409


def test_websocket_can_resume_from_client_cursor():
    _,mid,token,tid=setup_project_task()
    first=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Cursor one','content':'one'}).json()
    second=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Cursor two','content':'two'}).json()
    headers={'Authorization':f'Bearer {token}'}
    inbox=client.get('/api/v1/me/notifications',headers=headers).json()
    seqs={x['id']:x['seq'] for x in inbox['items']}
    with client.websocket_connect(f"/ws/v1?token={token}&after={seqs[first['id']]}") as ws:
        connected=ws.receive_json()
        assert connected['type']=='connected' and connected['cursor']==seqs[first['id']]
        event=ws.receive_json()
        assert event['type']=='notification' and event['message']['id']==second['id']


def test_project_agent_registry_is_member_scoped_and_discoverable():
    pid,_,member_token,_=setup_project_task()
    headers={'Authorization':f'Bearer {member_token}'}
    registered=client.post(f'/api/v1/projects/{pid}/agents/register',headers=headers,json={
        'agent_name':'local-coder','capabilities':['python','code-review','python'],
        'protocols':['mcp'],'status':'AVAILABLE','metadata':{'host':'workstation-1'}})
    assert registered.status_code==200
    agent=registered.json()
    assert agent['capabilities']==['code-review','python'] and agent['protocols']==['mcp']
    duplicate=client.post(f'/api/v1/projects/{pid}/agents/register',headers=headers,json={
        'agent_name':'local-coder','capabilities':['python','testing'],'protocols':['mcp'],'status':'BUSY'})
    assert duplicate.status_code==200 and duplicate.json()['id']==agent['id']
    found=client.get(f'/api/v1/projects/{pid}/agents?capability=testing&protocol=mcp',headers=headers)
    assert found.status_code==200 and found.json()['count']==1
    assert found.json()['items'][0]['status']=='BUSY'
    heartbeat=client.post(f'/api/v1/projects/{pid}/agents/heartbeat',headers=headers,json={'agent_name':'local-coder','status':'AVAILABLE'})
    assert heartbeat.status_code==200 and heartbeat.json()['status']=='AVAILABLE'
    filtered=client.get(f'/api/v1/projects/{pid}/agents?capability=missing',headers=headers)
    assert filtered.status_code==200 and filtered.json()['count']==0


def test_project_agent_registry_rejects_nonmember_and_invalid_protocol():
    pid,_,member_token,_=setup_project_task()
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Agent outsider'}).json()
    oh={'Authorization':f"Bearer {outsider['token']}"}
    denied=client.post(f'/api/v1/projects/{pid}/agents/register',headers=oh,json={'agent_name':'intruder','protocols':['mcp']})
    assert denied.status_code==403
    mh={'Authorization':f'Bearer {member_token}'}
    invalid=client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'bad-agent','protocols':[]})
    assert invalid.status_code==422
    missing=client.post(f'/api/v1/projects/{pid}/agents/heartbeat',headers=mh,json={'agent_name':'not-registered'})
    assert missing.status_code==404

def test_rc14_task_delegation_accept_reject_and_audit():
    pid,requester_id,requester_token,tid=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Delegation Recipient'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    registered=client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'local-coder','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'})
    assert registered.status_code==200
    qh={'Authorization':'Bearer '+requester_token}
    offered=client.post(f'/api/v1/tasks/{tid}/delegations',headers=qh,json={
        'recipient_member_id':recipient['id'],'agent_name':'local-coder','reason':'Implement the API client'})
    assert offered.status_code==200 and offered.json()['status']=='PENDING'
    inbox=client.get('/api/v1/me/notifications',headers=rh).json()['items']
    assert any(x['id']==offered.json()['message_id'] and x['message_type']=='TASK_DELEGATION' for x in inbox)
    accepted=client.post(f"/api/v1/delegations/{offered.json()['id']}/respond",headers=rh,json={'decision':'ACCEPT'})
    assert accepted.status_code==200 and accepted.json()['status']=='ACCEPTED'
    detail=client.get(f'/api/v1/tasks/{tid}',headers=qh).json()
    assert any(x['id']==recipient['id'] for x in detail['assignees'])
    history=client.get(f'/api/v1/tasks/{tid}/delegations',headers=qh).json()
    assert history[0]['status']=='ACCEPTED'
    events=client.get(f'/api/v1/tasks/{tid}/events',headers=qh).json()
    assert any(x['event_type']=='task.delegation.offered' for x in events)
    assert any(x['event_type']=='task.delegation.accepted' for x in events)
    rejected_offer=client.post(f'/api/v1/tasks/{tid}/delegations',headers=qh,json={
        'recipient_member_id':recipient['id'],'agent_name':'local-coder','reason':'Second work package'})
    assert rejected_offer.status_code==200
    rejected=client.post(f"/api/v1/delegations/{rejected_offer.json()['id']}/respond",headers=rh,json={'decision':'REJECT'})
    assert rejected.status_code==200 and rejected.json()['status']=='REJECTED'


def test_rc15_work_packages_progress_blockers_and_artifact_aggregation():
    pid,owner_id,owner_token,parent_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Work Package Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'worker-python','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    oh=ADMIN
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=oh,json={
        'title':'Implement API layer','description':'Build and test endpoints',
        'assignee_member_id':recipient['id'],'agent_name':'worker-python'})
    assert created.status_code==200,created.text
    package=created.json()
    inbox=client.get('/api/v1/me/notifications',headers=rh).json()['items']
    assert any(x['id']==package['message_id'] and x['message_type']=='WORK_PACKAGE_ASSIGNED' for x in inbox)
    summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=oh).json()
    assert summary['work_package_count']==1 and summary['progress']==0
    child=package['task_id']
    assert client.post(f'/api/v1/tasks/{child}/progress',headers=rh,json={'progress':40,'note':'API scaffold'}).status_code==200
    summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=oh).json()
    assert summary['progress']==40 and summary['status_counts']['IN_PROGRESS']==1
    assert client.post(f'/api/v1/tasks/{child}/artifacts',headers=rh,json={
        'artifact_type':'git_commit','uri':'https://github.com/example/repo/commit/abc123',
        'commit_sha':'abc123','metadata':{}}).status_code==200
    assert client.post(f'/api/v1/tasks/{child}/blocked',headers=rh,json={'reason':'Waiting for schema'}).status_code==200
    summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=oh).json()
    assert summary['status_counts']['BLOCKED']==1 and summary['blocked_tasks'][0]['id']==child
    assert summary['artifact_count']==1
    parent_detail=client.get(f'/api/v1/tasks/{parent_id}',headers=oh).json()
    assert parent_detail['status']=='BLOCKED'
    resumed=client.post(f'/api/v1/tasks/{child}/progress',headers=rh,json={'progress':60,'note':'Dependency restored'})
    assert resumed.status_code==200
    parent_detail=client.get(f'/api/v1/tasks/{parent_id}',headers=oh).json()
    assert parent_detail['status']=='IN_PROGRESS'
    listed=client.get(f'/api/v1/tasks/{parent_id}/work-packages',headers=oh).json()
    assert listed[0]['agent_name']=='worker-python' and len(listed[0]['artifacts'])==1
    events=client.get(f'/api/v1/tasks/{parent_id}/events',headers=oh).json()
    assert any(e['event_type']=='task.work_package.created' for e in events)

def test_rc15_work_package_rejects_offline_agent_and_cross_project_dependency():
    pid,_,owner_token,parent_id=setup_project_task()
    member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Offline Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':member['id'],'role':'member'}).status_code==200
    h={'Authorization':'Bearer '+member['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=h,json={
        'agent_name':'offline','capabilities':[],'protocols':['mcp'],'status':'OFFLINE'}).status_code==200
    res=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Should fail','assignee_member_id':member['id'],'agent_name':'offline'})
    assert res.status_code==409



def test_rc16_work_package_result_requires_artifact_and_parent_approval_gate():
    pid,_,owner_token,parent_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+owner_token}
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC16 Result Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'result-agent','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Implement feature','assignee_member_id':recipient['id'],'agent_name':'result-agent'})
    assert created.status_code==200
    child=created.json()['task_id']
    no_artifact=client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json={
        'outcome':'COMPLETE','summary':'Implementation finished','idempotency_key':'result-1'})
    assert no_artifact.status_code==409
    artifact=client.post(f'/api/v1/tasks/{child}/artifacts',headers=rh,json={
        'artifact_type':'git_commit','uri':'https://github.com/example/repo/commit/def456',
        'commit_sha':'def4567','metadata':{}})
    assert artifact.status_code==200
    reported=client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json={
        'outcome':'COMPLETE','summary':'Implementation and tests finished','idempotency_key':'result-1'})
    assert reported.status_code==200 and reported.json()['status']=='REVIEW'
    replay=client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json={
        'outcome':'COMPLETE','summary':'Implementation and tests finished','idempotency_key':'result-1'})
    assert replay.status_code==200 and replay.json()['idempotent_replay'] is True
    parent_request_blocked=client.post(f'/api/v1/tasks/{parent_id}/progress',headers=owner_headers,json={'progress':100,'note':'Premature review request'})
    assert parent_request_blocked.status_code==409
    parent_detail=client.get(f'/api/v1/tasks/{parent_id}',headers=ADMIN).json()
    assert parent_detail['status']=='IN_PROGRESS'
    child_approved=client.post(f'/api/v1/tasks/{child}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert child_approved.status_code==200 and child_approved.json()['status']=='DONE'
    parent_detail=client.get(f'/api/v1/tasks/{parent_id}',headers=ADMIN).json()
    assert parent_detail['status']=='IN_PROGRESS' and parent_detail['progress']==90
    assert client.post(f'/api/v1/tasks/{parent_id}/progress',headers=owner_headers,json={'progress':100,'note':'All work packages approved'}).status_code==200
    parent_approved=client.post(f'/api/v1/tasks/{parent_id}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert parent_approved.status_code==200 and parent_approved.json()['status']=='DONE'
    summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=ADMIN).json()
    assert summary['all_done'] is True and summary['artifact_count']==1
    assert summary['artifacts'][0]['commit_sha']=='def4567'


def test_rc16_failed_work_package_becomes_blocked():
    pid,_,_,parent_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC16 Failed Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'failure-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Potential failure','assignee_member_id':recipient['id'],'agent_name':'failure-agent'})
    assert created.status_code==200
    child=created.json()['task_id']
    failed=client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json={
        'outcome':'FAILED','summary':'External dependency unavailable'})
    assert failed.status_code==200 and failed.json()['status']=='BLOCKED'
    detail=client.get(f'/api/v1/tasks/{child}',headers=ADMIN).json()
    assert detail['status']=='BLOCKED'


def test_rc17_stalled_work_package_requires_manager_reassignment_and_notifies_new_agent():
    pid,_,_,parent_id=setup_project_task()
    old_member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stalled Agent'}).json()
    new_member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Replacement Agent'}).json()
    for member,name in ((old_member,'old-agent'),(new_member,'replacement-agent')):
        h={'Authorization':'Bearer '+member['token']}
        assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':member['id'],'role':'member'}).status_code==200
        assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=h,json={
            'agent_name':name,'capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Stalled implementation','assignee_member_id':old_member['id'],'agent_name':'old-agent'})
    assert created.status_code==200
    package_id=created.json()['id']; child=created.json()['task_id']
    # The child task also has an identity-scoped Agent grant. Human takeover
    # must revoke that grant before a replacement member/Agent is notified.
    identity_agent=client.post('/api/v1/agents',headers=ADMIN,json={'name':'Takeover Identity Agent'})
    assert identity_agent.status_code==200,identity_agent.text
    identity_agent_id=identity_agent.json()['agent']['id']
    identity_agent_h={'Authorization':'Bearer '+identity_agent.json()['token']}
    bound=client.post(f'/api/v1/agents/{identity_agent_id}/projects',headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'})
    assert bound.status_code==200,bound.text
    grant=client.post(f'/api/v1/tasks/{child}/agent-assignments',headers=ADMIN,json={'agent_id':identity_agent_id})
    assert grant.status_code==200,grant.text
    assert client.post(f"/api/v1/agent-assignments/{grant.json()['id']}/accept",
        headers=identity_agent_h).status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET updated_at='2000-01-01T00:00:00+00:00' WHERE id=?",(child,))
    db.commit(); db.close()
    premature=client.post(f'/api/v1/work-packages/{package_id}/reassign',headers=ADMIN,json={
        'assignee_member_id':new_member['id'],'agent_name':'replacement-agent','reason':'Not yet reviewed'})
    assert premature.status_code==409
    scanned=client.post(f'/api/v1/projects/{pid}/work-packages/scan-stalled',headers=ADMIN,json={'stale_after_seconds':300})
    assert scanned.status_code==200 and scanned.json()['marked_count']==1
    assert scanned.json()['items'][0]['child_task_id']==child
    repeated=client.post(f'/api/v1/projects/{pid}/work-packages/scan-stalled',headers=ADMIN,json={'stale_after_seconds':300})
    assert repeated.status_code==200 and repeated.json()['marked_count']==0
    # Add identity-scoped grants owned by the old assignee. Reassignment must
    # revoke the old owner's grant, and only the new assignee may take over
    # the execution policy and authorize their own Agent afterward.
    old_headers={'Authorization':'Bearer '+old_member['token']}
    new_headers={'Authorization':'Bearer '+new_member['token']}
    old_identity=client.post('/api/v1/agents',headers=old_headers,json={'name':'Old Assignee Private Agent'})
    assert old_identity.status_code==200,old_identity.text
    old_grant=client.post(f'/api/v1/tasks/{child}/agent-grants',headers=old_headers,
        json={'agent_id':old_identity.json()['agent']['id']})
    assert old_grant.status_code==200,old_grant.text

    reassigned=client.post(f'/api/v1/work-packages/{package_id}/reassign',headers=ADMIN,json={
        'assignee_member_id':new_member['id'],'agent_name':'replacement-agent','reason':'Original Agent has been inactive'})
    assert reassigned.status_code==200 and reassigned.json()['needs_attention'] is False
    assert reassigned.json()['revoked_agent_assignment_count']==1
    with main_module.conn() as c:
        old_identity_grant=c.execute('SELECT status,revoke_reason,revoked_by_member_id FROM agent_task_grants WHERE id=?',
            (old_grant.json()['id'],)).fetchone()
    assert old_identity_grant['status']=='REVOKED'
    assert old_identity_grant['revoke_reason']=='Human task assignee changed'
    assert old_identity_grant['revoked_by_member_id'] is not None

    new_identity=client.post('/api/v1/agents',headers=new_headers,json={'name':'New Assignee Private Agent'})
    assert new_identity.status_code==200,new_identity.text
    takeover=client.put(f'/api/v1/tasks/{child}/agent-execution-policy',headers=new_headers,
        json={'allow_multiple_agents':False,'max_agents':None})
    assert takeover.status_code==200,takeover.text
    assert takeover.json()['responsible_member_id']==new_member['id']
    new_grant=client.post(f'/api/v1/tasks/{child}/agent-grants',headers=new_headers,
        json={'agent_id':new_identity.json()['agent']['id']})
    assert new_grant.status_code==200,new_grant.text
    stale_owner=client.post(f'/api/v1/tasks/{child}/agent-grants',headers=old_headers,
        json={'agent_id':old_identity.json()['agent']['id']})
    assert stale_owner.status_code==403,stale_owner.text
    assert client.post(f'/api/v1/tasks/{child}/progress',headers=identity_agent_h,json={
        'progress':50,'note':'Old Agent after human takeover'}).status_code==403
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    assert db.execute('SELECT status FROM agent_task_assignments WHERE id=?',
        (grant.json()['id'],)).fetchone()[0]=='REVOKED'
    assert db.execute("SELECT 1 FROM events WHERE event_type='task.agent_assignment_revoked' AND payload LIKE ?",
        ('%'+grant.json()['id']+'%',)).fetchone() is not None
    db.close()
    detail=client.get(f'/api/v1/tasks/{child}',headers=ADMIN).json()
    assert any(x['id']==new_member['id'] for x in detail['assignees'])
    assert not any(x['id']==old_member['id'] for x in detail['assignees'])
    inbox=client.get('/api/v1/me/notifications',headers={'Authorization':'Bearer '+new_member['token']}).json()['items']
    assert any(x['message_type']=='WORK_PACKAGE_REASSIGNED' and x['task_id']==child for x in inbox)
    packages=client.get(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN).json()
    row=next(x for x in packages if x['id']==package_id)
    assert row['assignee_member_id']==new_member['id'] and row['needs_attention']==0 and row['stalled_at'] is None
    events=client.get(f'/api/v1/tasks/{parent_id}/events',headers=ADMIN).json()
    assert any(x['event_type']=='task.work_package.stalled' for x in events)
    assert any(x['event_type']=='task.work_package.reassigned' for x in events)


def test_rc18_work_timeline_correlates_assignment_result_and_artifact():
    pid,owner_id,owner_token,parent_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+owner_token}
    member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Timeline Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':member['id'],'role':'member'}).status_code==200
    mh={'Authorization':'Bearer '+member['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'timeline-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Timeline Recipient'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={'agent_name':'recipient-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    prerequisite=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':client.get(f'/api/v1/tasks/{parent_id}',headers=ADMIN).json()['requirement_id'],'title':'Timeline prerequisite','assignee_member_ids':[owner_id]})
    assert prerequisite.status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'Timeline package','assignee_member_id':member['id'],'agent_name':'timeline-agent','dependencies':[prerequisite.json()['id']]})
    assert created.status_code==200
    package=created.json(); child=package['task_id']; cid=package['correlation_id']
    assert cid.startswith('corr_')
    offer=client.post(f'/api/v1/tasks/{parent_id}/delegations',headers=owner_headers,json={'recipient_member_id':recipient['id'],'agent_name':'recipient-agent','reason':'Cross-member review'})
    assert offer.status_code==200
    decision=client.post(f'/api/v1/delegations/{offer.json()["id"]}/respond',headers=rh,json={'decision':'ACCEPT'})
    assert decision.status_code==200 and decision.json()['status']=='ACCEPTED'
    assert client.post(f'/api/v1/tasks/{child}/artifacts',headers=mh,json={'artifact_type':'git_commit','uri':'https://github.com/example/repo/commit/abc123','commit_sha':'abc123','metadata':{}}).status_code==200
    assert client.post(f'/api/v1/tasks/{child}/work-result',headers=mh,json={'outcome':'COMPLETE','summary':'Completed with artifact','idempotency_key':'timeline-result'}).status_code==200
    timeline=client.get(f'/api/v1/tasks/{parent_id}/work-timeline',headers=ADMIN)
    assert timeline.status_code==200
    body=timeline.json()
    assert body['work_packages'][0]['correlation_id']==cid
    assert any(x['kind']=='message' and x['correlation_id']==cid for x in body['items'])
    assert any(x['kind']=='artifact' and x['correlation_id']==cid for x in body['items'])
    assert any(x['kind']=='delegation' and x['stage']=='OFFERED' for x in body['items'])
    assert any(x['kind']=='delegation' and x['stage']=='ACCEPTED' for x in body['items'])
    assert body['delegations'][0]['requester_name']
    assert body['delegations'][0]['recipient_name']=='Timeline Recipient'
    assert any(x['task_id']==child and x['blocked'] for x in body['dependency_edges'])
    reported=next(x for x in body['items'] if x.get('event_type')=='task.work_package.reported')
    assert reported['payload']['correlation_id']==cid



def test_rc26_stage4_work_package_review_reject_and_approve_gate():
    pid,member_id,token,parent_id=setup_project_task()
    mh={'Authorization':'Bearer '+token}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'stage4-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'Reviewable package','description':'stage4','assignee_member_id':member_id,'agent_name':'stage4-agent'})
    assert created.status_code==200
    package=created.json()
    child=package['task_id']
    first_artifact=client.post(f'/api/v1/tasks/{child}/artifacts',headers=mh,json={'artifact_type':'git_commit','uri':'https://example.invalid/commit/stage4','commit_sha':'a4e0004','metadata':{}})
    assert first_artifact.status_code==200,first_artifact.text
    assert client.post(f'/api/v1/tasks/{child}/work-result',headers=mh,json={'outcome':'COMPLETE','summary':'ready','idempotency_key':'stage4-result'}).status_code==200
    rejected=client.post(f'/api/v1/work-packages/{package["id"]}/review',headers=ADMIN,json={
        'decision':'REJECT','comment':'Please address review feedback',
        'artifact_version_id':first_artifact.json()['artifact_version_id']})
    assert rejected.status_code==200 and rejected.json()['status']=='IN_PROGRESS'
    assert rejected.json()['artifact_version_id']==first_artifact.json()['artifact_version_id']
    assert client.get(f'/api/v1/tasks/{child}',headers=ADMIN).json()['status']=='IN_PROGRESS'
    second_artifact=client.post(f'/api/v1/tasks/{child}/artifacts',headers=mh,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/commit/stage4-v2',
        'commit_sha':'a4e0005','metadata':{'resubmission':True}})
    assert second_artifact.status_code==200 and second_artifact.json()['version_number']==2
    assert client.post(f'/api/v1/tasks/{child}/progress',headers=mh,json={'progress':100,'note':'resubmitted'}).status_code==200
    stale_approval=client.post(f'/api/v1/work-packages/{package["id"]}/review',headers=ADMIN,json={
        'decision':'APPROVE','comment':'Must not approve stale evidence',
        'artifact_version_id':first_artifact.json()['artifact_version_id']})
    assert stale_approval.status_code==409,stale_approval.text
    approved=client.post(f'/api/v1/work-packages/{package["id"]}/review',headers=ADMIN,json={
        'decision':'APPROVE','comment':'Accepted',
        'artifact_version_id':second_artifact.json()['artifact_version_id']})
    assert approved.status_code==200 and approved.json()['status']=='DONE'
    assert approved.json()['artifact_version_number']==2
    assert client.get(f'/api/v1/tasks/{child}',headers=ADMIN).json()['status']=='DONE'
    parent_summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=ADMIN)
    assert parent_summary.status_code==200,parent_summary.text
    latest=next(x for x in parent_summary.json()['latest_artifact_versions'] if x['child_task_id']==child)
    assert latest['version_number']==2 and latest['review_status']=='APPROVED'
    assert latest['artifact_version_id']==second_artifact.json()['artifact_version_id']
    assert parent_summary.json()['approved_latest_versions']==1
    with main_module.conn() as c:
        reviewed_versions=c.execute('SELECT version_number,review_status,review_comment FROM artifact_versions WHERE task_id=? ORDER BY version_number',(child,)).fetchall()
    assert [(x['version_number'],x['review_status']) for x in reviewed_versions]==[(1,'REJECTED'),(2,'APPROVED')]
    events=client.get(f'/api/v1/tasks/{child}/events',headers=ADMIN).json()
    package_review=[x for x in events if x['event_type']=='task.work_package.reviewed'][-1]
    review_payload=json.loads(package_review['payload'])
    assert review_payload['artifact_version_id']==second_artifact.json()['artifact_version_id']
    assert review_payload['artifact_version_number']==2
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage4 outsider'}).json()
    forbidden=client.post(f'/api/v1/work-packages/{package["id"]}/review',headers={'Authorization':'Bearer '+outsider['token']},json={'decision':'APPROVE'})
    assert forbidden.status_code==403



def test_rc26_stage5_coordination_center_collects_unclaimed_reviews_and_exceptions():
    pid,member_id,token,parent_id=setup_project_task()
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    req_id=db.execute('SELECT requirement_id FROM tasks WHERE id=?',(parent_id,)).fetchone()[0]
    db.close()
    unclaimed=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':req_id,'title':'Unclaimed follow-up','assignee_member_ids':[]})
    assert unclaimed.status_code==200
    mh={'Authorization':'Bearer '+token}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'coord-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    package=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'Stalled coordination package','assignee_member_id':member_id,'agent_name':'coord-agent'})
    assert package.status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE task_work_packages SET needs_attention=1,risk_state='STALLED',stall_reason='coordination test' WHERE id=?",(package.json()['id'],))
    db.commit();db.close()
    report=client.get(f'/api/v1/projects/{pid}/coordination',headers=ADMIN)
    assert report.status_code==200
    body=report.json()
    assert any(x['task_id']==unclaimed.json()['id'] for x in body['unclaimed_tasks'])
    assert any(x['work_package_id']==package.json()['id'] and x['stall_reason']=='coordination test' for x in body['exception_work_packages'])
    assert body['counts']['unclaimed_tasks']==1
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Coordination outsider'}).json()
    assert client.get(f'/api/v1/projects/{pid}/coordination',headers={'Authorization':'Bearer '+outsider['token']}).status_code==403


def test_rc19_project_health_detects_sla_overdue_and_dependency_blockers():
    pid,member_id,token,parent_id=setup_project_task()
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    req_id=db.execute('SELECT requirement_id FROM tasks WHERE id=?',(parent_id,)).fetchone()[0]
    db.close()
    dep=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':req_id,'title':'External prerequisite','assignee_member_ids':[member_id]})
    assert dep.status_code==200
    mh={'Authorization':'Bearer '+token}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'health-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    overdue=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'SLA package','assignee_member_id':member_id,'agent_name':'health-agent','sla_seconds':300})
    blocked=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'Dependent package','assignee_member_id':member_id,'agent_name':'health-agent','dependencies':[dep.json()['id']]})
    assert overdue.status_code==200 and blocked.status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE task_work_packages SET sla_due_at='2000-01-01T00:00:00+00:00' WHERE id=?",(overdue.json()['id'],))
    db.commit();db.close()
    scan=client.post(f'/api/v1/projects/{pid}/work-packages/scan-health',headers=ADMIN)
    assert scan.status_code==200
    assert scan.json()['risk_counts']['OVERDUE']==1
    assert scan.json()['risk_counts']['BLOCKED_DEPENDENCY']==1
    report=client.get(f'/api/v1/projects/{pid}/work-health',headers=ADMIN)
    assert report.status_code==200
    assert report.json()['at_risk_count']==2 and report.json()['health_score']==0
    assert any(x['blocking_dependencies'] for x in report.json()['items'])
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Health outsider'}).json()
    assert client.get(f'/api/v1/projects/{pid}/work-health',headers={'Authorization':'Bearer '+outsider['token']}).status_code==403


def test_rc20_role_change_requires_independent_owner_approval_and_audit_export():
    pid,member_id,token,parent_id=setup_project_task()
    owner=client.post('/api/v1/members',headers=ADMIN,json={'name':'Second project owner'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':owner['id'],'role':'member'}).status_code==200
    # Promote second member to owner only in the test fixture to exercise independent approval authority.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE project_members SET role='owner' WHERE project_id=? AND member_id=?",(pid,owner['id']))
    db.commit();db.close()
    req=client.post(f'/api/v1/projects/{pid}/role-change-requests',headers=ADMIN,json={'member_id':member_id,'new_role':'manager','reason':'Needs manager permissions'})
    assert req.status_code==200
    approval_id=req.json()['approval_id']
    self_approve=client.post(f'/api/v1/projects/{pid}/approvals/{approval_id}/decision',headers=ADMIN,json={'decision':'APPROVE','reason':'Not allowed'})
    assert self_approve.status_code==403
    owner_h={'Authorization':'Bearer '+owner['token']}
    nonowner=client.post(f'/api/v1/projects/{pid}/approvals/{approval_id}/decision',headers={'Authorization':'Bearer '+token},json={'decision':'APPROVE','reason':'Not an owner'})
    assert nonowner.status_code==403
    approved=client.post(f'/api/v1/projects/{pid}/approvals/{approval_id}/decision',headers=owner_h,json={'decision':'APPROVE','reason':'Approved for project governance'})
    assert approved.status_code==200 and approved.json()['status']=='APPROVED'
    members=client.get(f'/api/v1/projects/{pid}/members',headers=ADMIN).json()
    assert next(x for x in members if x['id']==member_id)['project_role']=='manager'
    third=client.post('/api/v1/members',headers=ADMIN,json={'name':'Third project member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':third['id'],'role':'member'}).status_code==200
    manager_h={'Authorization':'Bearer '+token}
    forbidden_grant=client.post(f'/api/v1/projects/{pid}/members',headers=manager_h,json={'member_id':third['id'],'role':'manager'})
    assert forbidden_grant.status_code==403
    rejected_req=client.post(f'/api/v1/projects/{pid}/role-change-requests',headers=manager_h,json={'member_id':third['id'],'new_role':'reviewer','reason':'Request reviewer access'})
    assert rejected_req.status_code==200
    rejected_id=rejected_req.json()['approval_id']
    rejected=client.post(f'/api/v1/projects/{pid}/approvals/{rejected_id}/decision',headers=owner_h,json={'decision':'REJECT','reason':'Not required at this time'})
    assert rejected.status_code==200 and rejected.json()['status']=='REJECTED'
    audit=client.get(f'/api/v1/projects/{pid}/audit',headers=ADMIN)
    assert audit.status_code==200 and any(x['event_type']=='project.role_change.approved' for x in audit.json()['items'])
    csv=client.get(f'/api/v1/projects/{pid}/audit.csv',headers=ADMIN)
    assert csv.status_code==200 and 'text/csv' in csv.headers['content-type'] and 'project.role_change.approved' in csv.text
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Audit outsider'}).json()
    assert client.get(f'/api/v1/projects/{pid}/audit',headers={'Authorization':'Bearer '+outsider['token']}).status_code==403


def test_rc25_dependency_updates_enforce_project_scope_and_prevent_cycles():
    pid, member_id, member_token, first_id = setup_project_task()
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    req_id=db.execute('SELECT requirement_id FROM tasks WHERE id=?',(first_id,)).fetchone()[0]
    db.close()
    second=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':req_id,'title':'Second task','dependencies':[first_id]})
    assert second.status_code==200
    second_id=second.json()['id']
    listed=client.get(f'/api/v1/projects/{pid}/tasks',headers=ADMIN)
    assert listed.status_code==200
    assert next(x for x in listed.json() if x['id']==second_id)['dependencies']==[first_id]

    cycle=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=ADMIN,json={'dependencies':[second_id]})
    assert cycle.status_code==409 and 'cycle' in cycle.json()['detail'].lower()
    self_link=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=ADMIN,json={'dependencies':[first_id]})
    assert self_link.status_code==400
    duplicate=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=ADMIN,json={'dependencies':[second_id,second_id]})
    assert duplicate.status_code==400

    outsider_role={'Authorization':'Bearer '+member_token}
    forbidden=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=outsider_role,json={'dependencies':[]})
    assert forbidden.status_code==403

    other_project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Separate project'}).json()
    other_req=client.post('/api/v1/requirements',headers=ADMIN,json={'project_id':other_project['id'],'title':'Separate requirement'}).json()
    other_task=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':other_req['id'],'title':'Other project task'}).json()
    cross=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=ADMIN,json={'dependencies':[other_task['id']]})
    assert cross.status_code==400

    saved=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=ADMIN,json={'dependencies':[]})
    assert saved.status_code==200 and saved.json()['dependencies']==[]
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        event_row=db.execute("SELECT COUNT(*) FROM events WHERE task_id=? AND event_type='task.dependencies.updated'",(first_id,)).fetchone()
    assert event_row[0]==1


def test_rc26_project_delegation_history_is_scoped_and_includes_member_names():
    pid, requester_id, requester_token, task_id = setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Topology Recipient'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    recipient_headers={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=recipient_headers,json={'agent_name':'topology-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    requester_headers={'Authorization':'Bearer '+requester_token}
    offer=client.post(f'/api/v1/tasks/{task_id}/delegations',headers=requester_headers,json={'recipient_member_id':recipient['id'],'agent_name':'topology-agent','reason':'Topology test'})
    assert offer.status_code==200
    response=client.post(f"/api/v1/delegations/{offer.json()['id']}/respond",headers=recipient_headers,json={'decision':'ACCEPT'})
    assert response.status_code==200
    history=client.get(f'/api/v1/projects/{pid}/delegations',headers=ADMIN)
    assert history.status_code==200
    item=history.json()['items'][0]
    assert item['id']==offer.json()['id']
    assert item['requester_name'] and item['recipient_name']=='Topology Recipient'
    assert item['task_title']=='Implement API'
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Delegation Outsider'}).json()
    assert client.get(f'/api/v1/projects/{pid}/delegations',headers={'Authorization':'Bearer '+outsider['token']}).status_code==403
    limited=client.get(f'/api/v1/projects/{pid}/delegations?limit=0',headers=ADMIN)
    assert limited.status_code==200 and limited.json()['count']==1



def test_rc26_stage2_agent_matching_ranks_capabilities_and_presence_without_assignment():
    pid,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    second=client.post('/api/v1/members',headers=ADMIN,json={'name':'Matching Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':second['id'],'role':'member'}).status_code==200
    second_headers={'Authorization':'Bearer '+second['token']}
    exact=client.post(f'/api/v1/projects/{pid}/agents/register',headers=headers,json={
        'agent_name':'full-match','capabilities':['python','testing'],'protocols':['mcp'],'status':'AVAILABLE'})
    partial=client.post(f'/api/v1/projects/{pid}/agents/register',headers=second_headers,json={
        'agent_name':'partial-match','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'})
    assert exact.status_code==200 and partial.status_code==200
    result=client.get(f'/api/v1/projects/{pid}/agent-matches?required_capabilities=python%2Ctesting&protocol=mcp',headers=headers)
    assert result.status_code==200
    data=result.json()
    assert data['eligible_count']==1 and data['recommendation_only'] is True and data['runtime_controlled'] is False
    assert data['items'][0]['agent_name']=='full-match' and data['items'][0]['eligible'] is True
    partial_item=next(x for x in data['items'] if x['agent_name']=='partial-match')
    assert partial_item['matched_capabilities']==['python']
    assert partial_item['missing_capabilities']==['testing'] and partial_item['eligible'] is False
    before=client.get(f'/api/v1/tasks/{task_id}',headers=headers).json()
    assert [x['id'] for x in before['assignees']]==[member_id]
    after=client.get(f'/api/v1/tasks/{task_id}',headers=headers).json()
    assert [x['id'] for x in after['assignees']]==[member_id]


def test_rc26_stage2_agent_matching_enforces_project_scope_and_input_bounds():
    pid,_,member_token,_=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Matching outsider'}).json()
    denied=client.get(f'/api/v1/projects/{pid}/agent-matches?required_capabilities=python',headers={'Authorization':'Bearer '+outsider['token']})
    assert denied.status_code==403
    too_many=','.join(f'cap{i}' for i in range(51))
    invalid=client.get(f'/api/v1/projects/{pid}/agent-matches',params={'required_capabilities':too_many},headers=headers)
    assert invalid.status_code==422



def test_rc26_stage6_project_decisions_and_governance_snapshot_are_auditable_and_scoped():
    pid,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    created=client.post(f'/api/v1/projects/{pid}/decisions',headers=ADMIN,json={
        'title':'Adopt MCP collaboration','decision':'Use MCP-compatible local Agents',
        'rationale':'Keep runtime ownership with each member','accountable_member_id':member_id,
        'related_task_ids':[task_id]})
    assert created.status_code==200, created.text
    assert created.json()['status']=='RECORDED'
    listed=client.get(f'/api/v1/projects/{pid}/decisions',headers=headers)
    assert listed.status_code==200 and listed.json()['count']==1
    decision=listed.json()['items'][0]
    assert decision['title']=='Adopt MCP collaboration'
    assert decision['accountable_member_id']==member_id
    assert decision['related_task_ids']==[task_id]
    governance=client.get(f'/api/v1/projects/{pid}/governance',headers=headers)
    assert governance.status_code==200
    snapshot=governance.json()
    assert snapshot['task_total']==1 and snapshot['open_tasks']==1
    assert snapshot['completion_gate']=='OPEN'
    assert snapshot['responsibility'][0]['member_id']==member_id
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Governance outsider'}).json()
    outsider_headers={'Authorization':'Bearer '+outsider['token']}
    assert client.get(f'/api/v1/projects/{pid}/governance',headers=outsider_headers).status_code==403
    assert client.get(f'/api/v1/projects/{pid}/decisions',headers=outsider_headers).status_code==403


def test_rc26_stage6_project_decision_rejects_cross_project_task_and_nonmember_owner():
    pid,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    other_pid,_,_,other_task=setup_project_task()
    cross=client.post(f'/api/v1/projects/{pid}/decisions',headers=ADMIN,json={
        'title':'Invalid scope','decision':'Do not accept','accountable_member_id':member_id,'related_task_ids':[other_task]})
    assert cross.status_code==422
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Not a project member'}).json()
    invalid_owner=client.post(f'/api/v1/projects/{pid}/decisions',headers=ADMIN,json={
        'title':'Invalid owner','decision':'Do not accept','accountable_member_id':outsider['id']})
    assert invalid_owner.status_code==422



def test_rc26_stage7_requirement_acceptance_requires_all_criteria_tasks_and_artifacts():
    p=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Acceptance project'}).json()
    pid=p['id']
    m=client.post('/api/v1/members',headers=ADMIN,json={'name':'Acceptance developer'}).json()
    req=client.post('/api/v1/requirements',headers=ADMIN,json={'project_id':pid,'title':'Checkout','acceptance_criteria':['Payment is idempotent','Receipt is downloadable']}).json()
    task=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':req['id'],'title':'Implement checkout','assignee_member_ids':[m['id']]}).json()
    report=client.get(f"/api/v1/requirements/{req['id']}/acceptance-report",headers=ADMIN).json()
    assert report['ready_for_acceptance'] is False and report['task_count']==1
    incomplete=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0,1]})
    assert incomplete.status_code==409
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(task['id'],))
    db.execute("INSERT INTO artifacts(id,task_id,artifact_type,uri,commit_sha,metadata,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)",
        ('art_acceptance',task['id'],'TEST_REPORT','https://example.invalid/report',None,'{}','2026-01-01T00:00:00+00:00','tenant-default'))
    db.execute("INSERT INTO artifact_versions(id,artifact_id,task_id,version_number,actor_type,actor_member_id,tenant_id,review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ('av_acceptance','art_acceptance',task['id'],1,'MEMBER',m['id'],'tenant-default','APPROVED','Evidence reviewed','member-admin','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00'))
    db.commit(); db.close()
    report=client.get(f"/api/v1/requirements/{req['id']}/acceptance-report",headers=ADMIN).json()
    assert report['ready_for_acceptance'] is True and report['missing_delivery_evidence_task_ids']==[]
    partial=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0]})
    assert partial.status_code==409
    accepted=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0,1],'comment':'Evidence checked'})
    assert accepted.status_code==200 and accepted.json()['status']=='ACCEPTED'
    duplicate=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0,1]})
    assert duplicate.status_code==409
    events=client.get(f'/api/v1/projects/{pid}/audit',headers=ADMIN).json()['items']
    assert any(x['event_type']=='requirement.acceptance.approve' and x['payload']['requirement_id']==req['id'] for x in events)


def test_rc26_stage7_requirement_acceptance_is_project_scoped_and_reviewer_only():
    pid,member_id,member_token,_=setup_project_task()
    req=client.post('/api/v1/requirements',headers=ADMIN,json={'project_id':pid,'title':'Scoped requirement','acceptance_criteria':['Works']}).json()
    headers={'Authorization':'Bearer '+member_token}
    denied=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=headers,json={'decision':'REJECT','comment':'Needs changes'})
    assert denied.status_code==403
    report=client.get(f"/api/v1/requirements/{req['id']}/acceptance-report",headers=headers)
    assert report.status_code==200
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Acceptance outsider'}).json()
    denied_report=client.get(f"/api/v1/requirements/{req['id']}/acceptance-report",headers={'Authorization':'Bearer '+outsider['token']})
    assert denied_report.status_code==403





def test_rc26_full_role_delivery_to_project_closure_e2e():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC26 Full Delivery Closure'}).json()
    pid=project['id']
    members=[]
    for name,role,function in (
        ('Product Owner','member','product'),
        ('Developer','member','developer'),
        ('Tester','member','tester'),
        ('Reviewer','reviewer','other'),
        ('Project Manager','manager','other'),
    ):
        created=client.post('/api/v1/members',headers=ADMIN,json={'name':name})
        assert created.status_code==200,created.text
        mid,token=created.json()['id'],created.json()['token']
        added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
            'member_id':mid,'role':role,'work_function':function})
        assert added.status_code==200,added.text
        members.append((name,mid,token))
    identities={x[0]:(x[1],{'Authorization':'Bearer '+x[2]}) for x in members}
    product_id,product_h=identities['Product Owner']
    dev_id,dev_h=identities['Developer']
    tester_id,tester_h=identities['Tester']
    reviewer_id,reviewer_h=identities['Reviewer']
    manager_id,manager_h=identities['Project Manager']

    configured=client.put(f'/api/v1/projects/{pid}/workflow',headers=manager_h,json={
        'enabled':True,'stages':[
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
            {'key':'IMPLEMENT','name':'开发','order':2,'approval_role':'none','sla_seconds':7200},
            {'key':'TEST','name':'测试','order':3,'approval_role':'none','sla_seconds':7200},
            {'key':'REVIEW','name':'审核','order':4,'approval_role':'reviewer','sla_seconds':7200},
            {'key':'DONE','name':'完成','order':5,'approval_role':'none','sla_seconds':None},
        ]})
    assert configured.status_code==200,configured.text
    gate=client.put(f'/api/v1/projects/{pid}/gates/TEST_EVIDENCE',headers=manager_h,json={
        'enabled':True,'required_roles':['tester'],'required_evidence':True,
        'required_all_tasks_done':False,'applies_to':'REVIEW'})
    assert gate.status_code==200,gate.text

    req=client.post('/api/v1/requirements',headers=manager_h,json={
        'project_id':pid,'title':'Checkout delivery','acceptance_criteria':['API works','Regression passes']})
    assert req.status_code==200,req.text
    task_response=client.post('/api/v1/tasks',headers=manager_h,json={
        'requirement_id':req.json()['id'],'title':'Implement and validate checkout',
        'assignee_member_ids':[dev_id,tester_id]})
    assert task_response.status_code==200,task_response.text
    tid=task_response.json()['id']

    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=dev_h,
        json={'target_stage':'IMPLEMENT'}).status_code==200
    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=dev_h,
        json={'target_stage':'TEST'}).status_code==200
    blocked=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=dev_h,
        json={'target_stage':'REVIEW'})
    assert blocked.status_code in (403,409),blocked.text

    evidence=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=tester_h,json={
        'artifact_type':'test_report','uri':'https://example.invalid/full-e2e-report',
        'commit_sha':'full-e2e-test','metadata':{'test_summary':{'total':12,'passed':12,'failed':0}}})
    assert evidence.status_code==200,evidence.text
    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=tester_h,
        json={'target_stage':'REVIEW'}).status_code==200
    approved=client.post(f'/api/v1/tasks/{tid}/review',headers=reviewer_h,json={
        'decision':'APPROVE','comment':'Test evidence verified'})
    assert approved.status_code==200,approved.text
    assert approved.json()['status']=='DONE'

    decision=client.post(f'/api/v1/projects/{pid}/decisions',headers=manager_h,json={
        'title':'Checkout delivery approved','decision':'Release accepted',
        'rationale':'Development and regression evidence verified',
        'accountable_member_id':manager_id,'related_task_ids':[tid]})
    assert decision.status_code==200,decision.text
    report=client.get(f"/api/v1/requirements/{req.json()['id']}/acceptance-report",headers=reviewer_h)
    assert report.status_code==200 and report.json()['ready_for_acceptance'] is True
    accepted=client.post(f"/api/v1/requirements/{req.json()['id']}/acceptance",headers=reviewer_h,json={
        'decision':'APPROVE','verified_criteria':[0,1],'comment':'All acceptance evidence verified'})
    assert accepted.status_code==200,accepted.text
    governance=client.get(f'/api/v1/projects/{pid}/governance',headers=manager_h)
    assert governance.status_code==200 and governance.json()['completed_tasks']==1
    audit=client.get(f'/api/v1/projects/{pid}/audit',headers=manager_h)
    assert audit.status_code==200
    types={x['event_type'] for x in audit.json()['items']}
    assert 'project.workflow.updated' in types
    assert 'project.gate.updated' in types
    assert 'requirement.acceptance.approve' in types

def test_rc26_stage8_two_member_agent_delivery_to_requirement_acceptance_e2e():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC26 Stage 8 E2E'}).json()
    pid=project['id']
    first=client.post('/api/v1/members',headers=ADMIN,json={'name':'Local Agent Member A'}).json()
    second=client.post('/api/v1/members',headers=ADMIN,json={'name':'Local Agent Member B'}).json()
    for member in (first,second):
        added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
            'member_id':member['id'],'role':'member'})
        assert added.status_code==200,added.text
    # Platform administrator acts as the human coordinator for this integration scenario.
    owner_h=ADMIN
    first_h={'Authorization':'Bearer '+first['token']}
    second_h={'Authorization':'Bearer '+second['token']}
    requirement=client.post('/api/v1/requirements',headers=owner_h,json={
        'project_id':pid,'title':'Distributed checkout delivery',
        'acceptance_criteria':['API implementation is delivered','Integration tests are delivered']})
    assert requirement.status_code==200,requirement.text
    parent=client.post('/api/v1/tasks',headers=owner_h,json={
        'requirement_id':requirement.json()['id'],'title':'Deliver distributed checkout'})
    assert parent.status_code==200,parent.text
    parent_id=parent.json()['id']

    for member,agent,capability,headers in (
        (first,'checkout-api-agent','python',first_h),
        (second,'checkout-test-agent','testing',second_h)):
        registered=client.post(f'/api/v1/projects/{pid}/agents/register',headers=headers,json={
            'agent_name':agent,'capabilities':[capability],'protocols':['mcp'],'status':'AVAILABLE'})
        assert registered.status_code==200,registered.text

    api_package=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=owner_h,json={
        'title':'Implement checkout API','description':'Implement idempotent checkout API',
        'assignee_member_id':first['id'],'agent_name':'checkout-api-agent'})
    test_package=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=owner_h,json={
        'title':'Build integration tests','description':'Verify checkout and idempotency',
        'assignee_member_id':second['id'],'agent_name':'checkout-test-agent'})
    assert api_package.status_code==200 and test_package.status_code==200
    api_child=api_package.json()['task_id']
    test_child=test_package.json()['task_id']

    # A message sent between independently authenticated local-Agent members is
    # durably visible to the recipient and can be acknowledged idempotently.
    coordination=client.post('/api/v1/messages',headers=first_h,json={
        'recipient_member_id':second['id'],'task_id':parent_id,
        'title':'API contract ready','content':'Use POST /checkout with Idempotency-Key.'})
    assert coordination.status_code==200,coordination.text
    inbox=client.get('/api/v1/me/notifications',headers=second_h).json()['items']
    assert any(item['id']==coordination.json()['id'] for item in inbox)
    ack=client.post(f"/api/v1/messages/{coordination.json()['id']}/ack",
        headers=second_h,json={'status':'ACKNOWLEDGED'})
    assert ack.status_code==200 and ack.json()['status']=='ACKNOWLEDGED'

    for child,headers,sha,kind in (
        (api_child,first_h,'a9e2601','git_commit'),
        (test_child,second_h,'tests-e2e-commit','test_report')):
        artifact=client.post(f'/api/v1/tasks/{child}/artifacts',headers=headers,json={
            'artifact_type':kind,'uri':f'https://example.invalid/{sha}',
            'commit_sha':sha,'metadata':({'stage':'rc26-stage8','test_summary':{'total':10,'passed':10,'failed':0}} if kind=='test_report' else {'stage':'rc26-stage8'})})
        assert artifact.status_code==200,artifact.text
        result=client.post(f'/api/v1/tasks/{child}/work-result',headers=headers,json={
            'outcome':'COMPLETE','summary':f'Delivered {kind}','idempotency_key':f'{sha}-result'})
        assert result.status_code==200 and result.json()['status']=='REVIEW'

    # The parent cannot request review until every package has passed human review.
    assert client.post(f'/api/v1/tasks/{parent_id}/progress',headers=owner_h,json={
        'progress':100,'note':'Premature parent review request'}).status_code==409
    for child in (api_child,test_child):
        reviewed=client.post(f'/api/v1/tasks/{child}/review',headers=owner_h,json={
            'decision':'APPROVE','comment':'Artifact evidence reviewed'})
        assert reviewed.status_code==200 and reviewed.json()['status']=='DONE'
    assert client.post(f'/api/v1/tasks/{parent_id}/progress',headers=owner_h,json={
        'progress':100,'note':'Both work packages approved'}).status_code==200

    summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=owner_h).json()
    assert summary['all_done'] is True and summary['work_package_count']==2
    assert summary['artifact_count']==2
    timeline=client.get(f'/api/v1/tasks/{parent_id}/work-timeline',headers=owner_h)
    assert timeline.status_code==200
    trace=timeline.json()
    assert len(trace['work_packages'])==2
    assert {item['artifact']['commit_sha'] for item in trace['items'] if item.get('kind')=='artifact'} >= {'a9e2601','tests-e2e-commit'}

    parent_artifact=client.post(f'/api/v1/tasks/{parent_id}/artifacts',headers=owner_h,json={
        'artifact_type':'delivery_bundle','uri':'https://example.invalid/checkout-delivery',
        'commit_sha':'delivery-e2e-commit','metadata':{'child_artifacts':2}})
    assert parent_artifact.status_code==200,parent_artifact.text
    # The parent timeline must include coordination messages and its own final bundle,
    # not only events/artifacts attached to child work packages.
    complete_timeline=client.get(f'/api/v1/tasks/{parent_id}/work-timeline',headers=owner_h)
    assert complete_timeline.status_code==200
    timeline_items=complete_timeline.json()['items']
    assert any(item.get('kind')=='message' and item.get('message_id')==coordination.json()['id']
               for item in timeline_items)
    assert any(item.get('kind')=='artifact' and item.get('artifact',{}).get('commit_sha')=='delivery-e2e-commit'
               for item in timeline_items)
    closed=client.post(f'/api/v1/tasks/{parent_id}/review',headers=owner_h,json={
        'decision':'APPROVE','comment':'Both member deliveries accepted'})
    assert closed.status_code==200 and closed.json()['status']=='DONE',closed.text

    report=client.get(f"/api/v1/requirements/{requirement.json()['id']}/acceptance-report",
        headers=owner_h)
    assert report.status_code==200 and report.json()['ready_for_acceptance'] is True
    assert report.json()['missing_artifact_version_task_ids']==[]
    assert all(x['latest_artifact_review_status']=='APPROVED' for x in report.json()['tasks'])
    accepted=client.post(f"/api/v1/requirements/{requirement.json()['id']}/acceptance",
        headers=owner_h,json={'decision':'APPROVE','verified_criteria':[0,1],
                              'comment':'Verified both member deliverables and parent bundle'})
    assert accepted.status_code==200 and accepted.json()['status']=='ACCEPTED'
    assert len(accepted.json()['artifact_versions'])==3
    audit=client.get(f'/api/v1/projects/{pid}/audit',headers=owner_h).json()['items']
    acceptance_event=next(x for x in audit if x['event_type']=='requirement.acceptance.approve' and
        x['payload']['requirement_id']==requirement.json()['id'])
    assert len(acceptance_event['payload']['artifact_versions'])==3

def test_rc26_stage7_acceptance_frontend_exposes_report_and_explicit_criteria_confirmation():
    frontend=open(os.path.join(os.path.dirname(__file__),'..','web','index.html'),encoding='utf-8').read()
    assert 'showRequirementAcceptance' in frontend
    assert '/acceptance-report' in frontend
    assert 'decideRequirementAcceptance' in frontend
    assert 'verified_criteria' in frontend
    assert '请输入已逐项核验的标准编号' in frontend



def test_rc26_stage10_concurrent_outbox_claims_never_lease_same_row_twice():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _,member_id,_,task_id=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':member_id,'task_id':task_id,
        'title':'Concurrent claim invariant','content':'Only one worker may own this outbox row'})
    assert sent.status_code==200,sent.text

    # Start two independent worker requests together. SQLite serializes claim
    # transactions with BEGIN IMMEDIATE; PostgreSQL uses FOR UPDATE SKIP LOCKED.
    gate=Barrier(2)
    def claim(worker_id):
        gate.wait(timeout=10)
        response=client.post('/internal/v1/outbox/claim',headers=WORKER,json={
            'worker_id':worker_id,'limit':100,'lease_seconds':60})
        assert response.status_code==200,response.text
        return response.json()['items']

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(claim,'stage10-worker-a'),pool.submit(claim,'stage10-worker-b')]
        claimed=[item for future in futures for item in future.result(timeout=30)]

    target=[item for item in claimed if item['payload'].get('message_id')==sent.json()['id']]
    assert len(target)==1, f'target outbox row must have exactly one lease, got {len(target)}'
    ids=[item['id'] for item in claimed]
    assert len(ids)==len(set(ids)), 'competing workers must not receive duplicate outbox rows'
    assert target[0]['status']=='IN_FLIGHT'
    assert target[0]['lease_owner'] in ('stage10-worker-a','stage10-worker-b')
    assert len(target[0]['lease_token'])>=32


def test_rc26_stage11_concurrent_work_result_idempotency_is_single_event_and_conflict_safe():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    pid,_,_,parent_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage11 Result Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'stage11-agent','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Concurrent result','assignee_member_id':recipient['id'],'agent_name':'stage11-agent'})
    assert created.status_code==200,created.text
    child=created.json()['task_id']
    assert client.post(f'/api/v1/tasks/{child}/artifacts',headers=rh,json={
        'artifact_type':'git_commit','uri':'https://github.com/example/repo/commit/stage11',
        'commit_sha':'stage11','metadata':{}}).status_code==200

    payload={'outcome':'COMPLETE','summary':'Concurrent completion','idempotency_key':'stage11-result-once'}
    gate=Barrier(2)
    def submit():
        gate.wait(timeout=10)
        return client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json=payload)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [pool.submit(submit),pool.submit(submit)]]
    assert all(r.status_code==200 for r in responses),[r.text for r in responses]
    bodies=[r.json() for r in responses]
    assert bodies[0]['event_id']==bodies[1]['event_id']
    events=client.get(f'/api/v1/tasks/{child}/events',headers=ADMIN)
    assert events.status_code==200
    matching=[e for e in events.json() if e['event_type']=='task.work_package.reported']
    assert len(matching)==1

    conflict=client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json={
        'outcome':'FAILED','summary':'Conflicting reuse','idempotency_key':'stage11-result-once'})
    assert conflict.status_code==409


def test_rc26_stage11_concurrent_task_approval_emits_one_governance_event():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _,_,owner_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+owner_token}
    assert client.post(f'/api/v1/tasks/{task_id}/progress',headers=owner_headers,json={
        'progress':100,'note':'Ready for concurrent review'}).status_code==200

    gate=Barrier(2)
    def approve():
        gate.wait(timeout=10)
        return client.post(f'/api/v1/tasks/{task_id}/review',headers=ADMIN,json={
            'decision':'APPROVE','comment':'Stage11 concurrent approval'})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [pool.submit(approve),pool.submit(approve)]]
    statuses=sorted(r.status_code for r in responses)
    assert statuses==[200,409],[r.text for r in responses]
    assert all(r.json().get('status')=='DONE' for r in responses if r.status_code==200)
    events=client.get(f'/api/v1/tasks/{task_id}/events',headers=ADMIN)
    assert events.status_code==200
    matching=[e for e in events.json() if e['event_type']=='task.reviewed']
    assert len(matching)==1


def test_rc26_stage12_concurrent_work_package_reviews_emit_one_governance_event():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    pid,_,_,parent_id=setup_project_task()
    member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage12 Review Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':member['id'],'role':'member'}).status_code==200
    mh={'Authorization':'Bearer '+member['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={
        'agent_name':'stage12-agent','capabilities':['testing'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Concurrent package review','assignee_member_id':member['id'],'agent_name':'stage12-agent'})
    assert created.status_code==200,created.text
    child=created.json()['task_id']
    assert client.post(f'/api/v1/tasks/{child}/artifacts',headers=mh,json={
        'artifact_type':'git_commit','uri':'https://github.com/example/repo/commit/stage12',
        'commit_sha':'a120012','metadata':{}}).status_code==200
    result=client.post(f'/api/v1/tasks/{child}/work-result',headers=mh,json={
        'outcome':'COMPLETE','summary':'Ready for concurrent review','idempotency_key':'stage12-review-result'})
    assert result.status_code==200,result.text

    gate=Barrier(2)
    def approve():
        gate.wait(timeout=10)
        return client.post(f'/api/v1/work-packages/{created.json()["id"]}/review',headers=ADMIN,json={
            'decision':'APPROVE','comment':'Stage12 concurrent review'})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [pool.submit(approve),pool.submit(approve)]]
    statuses=sorted(r.status_code for r in responses)
    assert statuses==[200,409],[r.text for r in responses]
    events=client.get(f'/api/v1/tasks/{child}/events',headers=ADMIN)
    assert events.status_code==200
    matching=[e for e in events.json() if e['event_type']=='task.work_package.reviewed']
    assert len(matching)==1


def test_rc26_stage13_concurrent_delegation_decisions_emit_one_terminal_event():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    pid,member_id,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage13 Delegation Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    recipient_h={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=recipient_h,json={
        'agent_name':'stage13-agent','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200

    offered=client.post(f'/api/v1/tasks/{task_id}/delegations',headers=ADMIN,json={
        'recipient_member_id':recipient['id'],'agent_name':'stage13-agent',
        'reason':'Stage13 concurrent decision invariant','expires_in_seconds':3600})
    assert offered.status_code==200,offered.text
    delegation_id=offered.json()['id']

    gate=Barrier(2)
    def decide(decision):
        gate.wait(timeout=10)
        return client.post(f'/api/v1/delegations/{delegation_id}/respond',
                           headers=recipient_h,json={'decision':decision})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [
            pool.submit(decide,'ACCEPT'),pool.submit(decide,'REJECT')]]

    statuses=sorted(r.status_code for r in responses)
    assert statuses==[200,409],[r.text for r in responses]
    successful=[r.json() for r in responses if r.status_code==200]
    assert successful[0]['status'] in ('ACCEPTED','REJECTED')

    events=client.get(f'/api/v1/tasks/{task_id}/events',headers=ADMIN)
    assert events.status_code==200
    matching=[e for e in events.json()
              if e['event_type'] in ('task.delegation.accepted','task.delegation.rejected')
              and json.loads(e['payload']).get('delegation_id')==delegation_id]
    assert len(matching)==1

    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        row=db.execute('SELECT status FROM task_delegations WHERE id=?',(delegation_id,)).fetchone()
        assert row[0] == successful[0]['status']


def test_rc26_stage13_concurrent_delegation_expiry_does_not_duplicate_audit():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from datetime import datetime, timezone, timedelta

    pid,recipient_id,_,task_id=setup_project_task()
    offered=client.post(f'/api/v1/tasks/{task_id}/delegations',headers=ADMIN,json={
        'recipient_member_id':recipient_id,
        'agent_name':'unused-stage13-agent',
        'reason':'Expiry consistency test','expires_in_seconds':3600})
    assert offered.status_code==404 or offered.status_code==409
    # Create an actual offer with a registered Agent.

    member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage13 Expiry Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':member['id'],'role':'member'}).status_code==200
    mh={'Authorization':f'Bearer {member["token"]}'}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={
        'agent_name':'stage13-expiry-agent','capabilities':['testing'],
        'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    offered=client.post(f'/api/v1/tasks/{task_id}/delegations',headers=ADMIN,json={
        'recipient_member_id':member['id'],'agent_name':'stage13-expiry-agent',
        'reason':'Expiry consistency test','expires_in_seconds':3600})
    assert offered.status_code==200
    delegation_id=offered.json()['id']

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE task_delegations SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?",(delegation_id,))
    db.commit();db.close()

    gate=Barrier(2)
    def list_delegations():
        gate.wait(timeout=10)
        return client.get(f'/api/v1/tasks/{task_id}/delegations',headers=ADMIN)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [pool.submit(list_delegations),pool.submit(list_delegations)]]
    assert all(r.status_code==200 for r in responses)

    events=client.get(f'/api/v1/tasks/{task_id}/events',headers=ADMIN).json()
    matching=[e for e in events if e['event_type']=='task.delegation.expired'
              and json.loads(e['payload']).get('delegation_id')==delegation_id]
    assert len(matching)==1


def test_rc26_stage14_concurrent_message_ack_is_single_event_and_keeps_task_context():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    pid,recipient_id,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage14 Ack Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
        'message_type':'COLLABORATION','title':'Stage14 ack race',
        'content':'Concurrent acknowledgement consistency test'})
    assert sent.status_code==200,sent.text
    mid=sent.json()['id']

    gate=Barrier(2)
    def acknowledge():
        gate.wait(timeout=10)
        return client.post(f'/api/v1/messages/{mid}/ack',headers=rh,
                           json={'status':'ACKNOWLEDGED'})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [
            pool.submit(acknowledge),pool.submit(acknowledge)]]

    statuses=sorted(r.status_code for r in responses)
    # A concurrent loser may observe the committed terminal state and receive
    # the documented idempotent 200, or lose the conditional update and get 409.
    assert statuses in ([200,409],[200,200]),[r.text for r in responses]
    successful=[r.json() for r in responses if r.status_code==200]
    assert all(item['status']=='ACKNOWLEDGED' for item in successful)
    if len(successful)==2:
        assert sorted(item.get('idempotent') for item in successful)==[False,True]

    events=client.get(f'/api/v1/tasks/{task_id}/events',headers=ADMIN)
    assert events.status_code==200
    matching=[e for e in events.json()
              if e['event_type']=='message.acknowledged'
              and json.loads(e['payload']).get('message_id')==mid]
    assert len(matching)==1
    assert matching[0]['task_id']==task_id

    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        row=db.execute('SELECT status,task_id FROM messages WHERE id=?',(mid,)).fetchone()
        assert row==('ACKNOWLEDGED',task_id)



def test_rc26_stage15_message_outbox_integrity_reconciliation_is_read_only():
    _, member_id, _, task_id = setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':member_id,'task_id':task_id,'title':'Integrity','content':'payload'})
    assert sent.status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    original=db.execute("SELECT tenant_id FROM messages WHERE id=?",(sent.json()['id'],)).fetchone()[0]
    # Inject duplicate and orphan dispatch records to exercise reconciliation findings.
    duplicate_id='obx_stage15_duplicate'
    db.execute("INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)",
        (duplicate_id,'message.created',json.dumps({'message_id':sent.json()['id'],'recipient_member_id':member_id,'task_id':task_id}), 'PENDING',0,'2026-01-01','2026-01-01',original))
    db.execute("INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)",
        ('obx_stage15_orphan','message.created',json.dumps({'message_id':'msg_missing','recipient_member_id':member_id,'task_id':task_id}), 'PENDING',0,'2026-01-01','2026-01-01',original))
    db.commit(); db.close()
    report=client.get('/api/v1/admin/message-delivery-integrity',headers=ADMIN)
    assert report.status_code==200
    body=report.json()
    assert body['healthy'] is False
    assert body['issue_counts']['duplicate_outbox_by_message']==1
    assert body['issue_counts']['orphaned_outbox']==1
    assert duplicate_id in body['issues']['duplicate_outbox_by_message'][sent.json()['id']]
    assert 'obx_stage15_orphan' in body['issues']['orphaned_outbox']
    # The diagnostic endpoint must not mutate either source table.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    assert db.execute("SELECT COUNT(*) FROM outbox WHERE id IN (?,?)",(duplicate_id,'obx_stage15_orphan')).fetchone()[0]==2
    db.close()
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Integrity outsider'}).json()
    denied=client.get('/api/v1/admin/message-delivery-integrity',headers={'Authorization':f"Bearer {outsider['token']}"})
    assert denied.status_code==403



def test_rc26_stage16_admin_restores_only_missing_message_outbox_once():
    pid,member_id,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage16 Recovery Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
        'message_type':'COLLABORATION','title':'Stage16 recovery','content':'recover payload'})
    assert sent.status_code==200,sent.text
    mid=sent.json()['id']
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        db.execute("DELETE FROM outbox WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(mid,))
    denied_member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage16 Non Admin'}).json()
    denied=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',
        headers={'Authorization':f"Bearer {denied_member['token']}"},json={'reason':'unauthorized'})
    assert denied.status_code==403
    missing_reason=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',headers=ADMIN,json={})
    assert missing_reason.status_code==422
    restored=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',headers=ADMIN,
                         json={'reason':'Operator confirmed missing dispatch record'})
    assert restored.status_code==200,restored.text
    body=restored.json()
    assert body['restored'] is True and body['status']=='PENDING'
    repeated=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',headers=ADMIN,
                         json={'reason':'Retry should be refused'})
    assert repeated.status_code==409
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        rows=db.execute("SELECT id,status,payload,tenant_id FROM outbox WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(mid,)).fetchall()
        assert len(rows)==1
        assert rows[0][0]==body['outbox_id'] and rows[0][1]=='PENDING'
        payload=json.loads(rows[0][2])
        assert payload['recipient_member_id']==recipient['id']
        assert payload['project_id']==pid and payload['task_id']==task_id
        assert rows[0][3]
        audits=db.execute("SELECT event_type,payload,task_id FROM events WHERE event_type='message.outbox.restored'").fetchall()
        matches=[x for x in audits if json.loads(x[1]).get('message_id')==mid]
        assert len(matches)==1 and matches[0][2]==task_id



def test_rc26_stage17_message_delivery_overview_separates_dispatch_and_ack():
    pid,_,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage17 Delivery Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    mids=[]
    for label in ('pending','sent','dead'):
        response=client.post('/api/v1/messages',headers=ADMIN,json={
            'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
            'message_type':'COLLABORATION','title':label,'content':'private body'})
        assert response.status_code==200,response.text
        mids.append(response.json()['id'])
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        for mid,status in zip(mids,('PENDING','SENT','DEAD')):
            db.execute("UPDATE outbox SET status=?,attempts=CASE WHEN ?='DEAD' THEN 8 ELSE attempts END,last_error=CASE WHEN ?='DEAD' THEN 'broker unavailable' ELSE NULL END,sent_at=CASE WHEN ?='SENT' THEN '2026-11-19T00:00:00+00:00' ELSE NULL END WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",
                       (status,status,status,status,mid))
    ack=client.post(f'/api/v1/messages/{mids[1]}/ack',
        headers={'Authorization':f"Bearer {recipient['token']}"},json={'status':'ACKNOWLEDGED'})
    assert ack.status_code==200,ack.text
    overview=client.get('/api/v1/admin/message-delivery',headers=ADMIN)
    assert overview.status_code==200,overview.text
    data=overview.json()
    rows={item['message_id']:item for item in data['items'] if item['message_id'] in mids}
    assert rows[mids[0]]['dispatch_status']=='PENDING'
    assert rows[mids[0]]['ack_status']=='PENDING'
    assert rows[mids[1]]['dispatch_status']=='SENT'
    assert rows[mids[1]]['ack_status']=='ACKNOWLEDGED'
    assert rows[mids[2]]['dispatch_status']=='DEAD'
    assert rows[mids[2]]['ack_status']=='PENDING'
    assert rows[mids[2]]['dispatch_records'][0]['last_error']=='broker unavailable'
    assert 'content' not in rows[mids[0]] and 'title' not in rows[mids[0]]
    filtered=client.get('/api/v1/admin/message-delivery?dispatch_status=DEAD',headers=ADMIN)
    assert filtered.status_code==200
    assert all(x['dispatch_status']=='DEAD' for x in filtered.json()['items'])
    invalid=client.get('/api/v1/admin/message-delivery?ack_status=DELIVERED',headers=ADMIN)
    assert invalid.status_code==422
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage17 outsider'}).json()
    denied=client.get('/api/v1/admin/message-delivery',
        headers={'Authorization':f"Bearer {outsider['token']}"})
    assert denied.status_code==403



def test_rc26_stage18_project_message_delivery_sla_and_incident_review():
    pid,_,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage18 SLA Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    mids=[]
    for label in ('dead','ack-overdue','healthy'):
        response=client.post('/api/v1/messages',headers=ADMIN,json={
            'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
            'message_type':'COLLABORATION','title':label,'content':'not exposed'})
        assert response.status_code==200,response.text
        mids.append(response.json()['id'])
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        db.execute("UPDATE outbox SET status='DEAD',attempts=8,last_error='broker failed' WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(mids[0],))
        db.execute("UPDATE outbox SET status='SENT',sent_at='2020-01-01T00:00:00+00:00' WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(mids[1],))
        db.execute("UPDATE outbox SET status='SENT',sent_at=? WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(datetime.now(timezone.utc).isoformat(),mids[2]))
        db.execute("UPDATE messages SET status='ACKNOWLEDGED',acked_at=? WHERE id=?",(datetime.now(timezone.utc).isoformat(),mids[2]))
    health=client.get(f'/api/v1/projects/{pid}/message-delivery-health?dispatch_sla_seconds=10&ack_sla_seconds=10',headers=ADMIN)
    assert health.status_code==200,health.text
    report=health.json()
    categories={x['message_id']:x['category'] for x in report['incidents']}
    assert categories[mids[0]]=='DISPATCH_DEAD'
    assert categories[mids[1]]=='ACK_OVERDUE'
    assert mids[2] not in categories
    assert report['ack_counts']['ACKNOWLEDGED']>=1
    assert 'content' not in str(report)
    member_header={'Authorization':f"Bearer {recipient['token']}"}
    visible=client.get(f'/api/v1/projects/{pid}/message-delivery-health',headers=member_header)
    assert visible.status_code==200
    other=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Stage18 other project'}).json()
    denied=client.get(f"/api/v1/projects/{other['id']}/message-delivery-health",headers=member_header)
    assert denied.status_code==403
    bad=client.post(f'/api/v1/projects/{pid}/message-delivery-incidents/{mids[0]}/review',
        headers=member_header,json={'disposition':'RESOLVED','comment':'checked'})
    assert bad.status_code==403
    reviewed=client.post(f'/api/v1/projects/{pid}/message-delivery-incidents/{mids[0]}/review',
        headers=ADMIN,json={'disposition':'INVESTIGATING','comment':'Investigating broker failure'})
    assert reviewed.status_code==200,reviewed.text
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        events=db.execute("SELECT event_type,payload FROM events WHERE event_type='message.delivery.incident.reviewed'").fetchall()
    assert any(json.loads(payload).get('message_id')==mids[0] for _,payload in events)



def test_rc26_stage19_project_governance_includes_message_reliability_and_review_closure():
    pid,_,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage19 Governance Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    created=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
        'message_type':'COLLABORATION','title':'governance integration','content':'private'} )
    assert created.status_code==200,created.text
    mid=created.json()['id']
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        db.execute("UPDATE outbox SET status='DEAD',attempts=5,last_error='integration test' WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(mid,))
    before=client.get(f'/api/v1/projects/{pid}/governance',headers=ADMIN)
    assert before.status_code==200,before.text
    metrics=before.json()['message_delivery']
    assert metrics['incident_count']==1
    assert metrics['open_incidents']==1
    assert metrics['incidents'][0]['message_id']==mid
    assert metrics['incidents'][0]['review_disposition']=='UNREVIEWED'
    reviewed=client.post(f'/api/v1/projects/{pid}/message-delivery-incidents/{mid}/review',
        headers=ADMIN,json={'disposition':'RESOLVED','comment':'Dispatch record restored and verified'})
    assert reviewed.status_code==200,reviewed.text
    after=client.get(f'/api/v1/projects/{pid}/governance',headers=ADMIN)
    assert after.status_code==200,after.text
    metrics=after.json()['message_delivery']
    assert metrics['resolved_incidents']==1
    assert metrics['open_incidents']==0
    assert metrics['incidents'][0]['review_disposition']=='RESOLVED'
    assert 'private' not in str(metrics)
    member_header={'Authorization':f"Bearer {recipient['token']}"}
    member_view=client.get(f'/api/v1/projects/{pid}/governance',headers=member_header)
    assert member_view.status_code==200
    other=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Stage19 isolation'}).json()
    denied=client.get(f"/api/v1/projects/{other['id']}/governance",headers=member_header)
    assert denied.status_code==403


def test_rc26_ui_role_function_is_project_scoped():
    pid, owner_id, owner_token, tid = setup_project_task()
    developer = client.post('/api/v1/members', headers=ADMIN, json={'name':'Developer Function'}).json()
    tester = client.post('/api/v1/members', headers=ADMIN, json={'name':'Tester Function'}).json()
    add_dev = client.post(f'/api/v1/projects/{pid}/members', headers=ADMIN, json={'member_id':developer['id'],'role':'member','work_function':'developer'})
    assert add_dev.status_code == 200
    assert add_dev.json()['work_function'] == 'developer'
    add_test = client.post(f'/api/v1/projects/{pid}/members', headers=ADMIN, json={'member_id':tester['id'],'role':'member','work_function':'tester'})
    assert add_test.status_code == 200
    members = client.get(f'/api/v1/projects/{pid}/members', headers=ADMIN)
    assert members.status_code == 200
    by_id = {row['id']: row for row in members.json()}
    assert by_id[developer['id']]['work_function'] == 'developer'
    assert by_id[tester['id']]['work_function'] == 'tester'
    update = client.patch(f'/api/v1/projects/{pid}/members/{developer["id"]}/function', headers=ADMIN, json={'work_function':'architect'})
    assert update.status_code == 200
    assert update.json()['work_function'] == 'architect'
    projects = client.get('/api/v1/projects', headers={'Authorization':f'Bearer {owner_token}'})
    assert projects.status_code == 200
    project = next(p for p in projects.json() if p['id'] == pid)
    assert project['project_role'] == 'member'
    assert project['work_function'] == 'other'
    invalid = client.patch(f'/api/v1/projects/{pid}/members/{developer["id"]}/function', headers=ADMIN, json={'work_function':'ops'})
    assert invalid.status_code == 422


def test_rc26_workflow_and_gate_configuration_is_project_scoped_and_system_gates_locked():
    pid, _, _, _ = setup_project_task()
    other = client.post('/api/v1/projects', headers=ADMIN, json={'name':'Workflow isolation'}).json()
    default = client.get(f'/api/v1/projects/{pid}/workflow', headers=ADMIN)
    assert default.status_code == 200
    assert any(x['key'] == 'REVIEW' for x in default.json()['config']['stages'])
    updated = client.put(f'/api/v1/projects/{pid}/workflow', headers=ADMIN, json={'enabled':True,'stages':[
        {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
        {'key':'TEST','name':'测试','order':2,'approval_role':'none','sla_seconds':3600},
        {'key':'REVIEW','name':'审核','order':3,'approval_role':'reviewer','sla_seconds':7200},
        {'key':'DONE','name':'完成','order':4,'approval_role':'none','sla_seconds':None}]})
    assert updated.status_code == 200, updated.text
    assert [x['key'] for x in updated.json()['config']['stages']] == ['OPEN','TEST','REVIEW','DONE']
    invalid = client.put(f'/api/v1/projects/{pid}/workflow', headers=ADMIN, json={'enabled':True,'stages':[
        {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
        {'key':'DONE','name':'完成','order':2,'approval_role':'none','sla_seconds':None}]})
    assert invalid.status_code == 422
    locked = client.put(f'/api/v1/projects/{pid}/gates/REVIEW_REQUIRED', headers=ADMIN, json={'enabled':False})
    assert locked.status_code == 409
    custom = client.put(f'/api/v1/projects/{pid}/gates/SECURITY_REVIEW', headers=ADMIN, json={'enabled':True,'required_roles':['reviewer'],'required_evidence':True,'required_all_tasks_done':False})
    assert custom.status_code == 200, custom.text
    gates = client.get(f'/api/v1/projects/{pid}/gates', headers=ADMIN)
    assert gates.status_code == 200
    assert gates.json()['gates']['SECURITY_REVIEW']['config']['required_evidence'] is True
    assert gates.json()['gates']['REVIEW_REQUIRED']['system_locked'] is True
    other_gates = client.get(f"/api/v1/projects/{other['id']}/gates", headers=ADMIN)
    assert other_gates.status_code == 200
    assert 'SECURITY_REVIEW' not in other_gates.json()['gates']
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        types=[x[0] for x in db.execute("SELECT event_type FROM events WHERE event_type IN ('project.workflow.updated','project.gate.updated')").fetchall()]
    assert 'project.workflow.updated' in types
    assert 'project.gate.updated' in types




def test_rc26_workflow_runtime_custom_gate_is_project_scoped_and_idempotent():
    pid, developer_id, developer_token, tid = setup_project_task()
    workflow = client.put(f'/api/v1/projects/{pid}/workflow', headers=ADMIN, json={
        'enabled': True,
        'stages': [
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
            {'key':'TEST','name':'测试','order':2,'approval_role':'none','sla_seconds':3600},
            {'key':'REVIEW','name':'审核','order':3,'approval_role':'reviewer','sla_seconds':7200},
            {'key':'DONE','name':'完成','order':4,'approval_role':'none','sla_seconds':None},
        ],
    })
    assert workflow.status_code == 200, workflow.text
    gate = client.put(f'/api/v1/projects/{pid}/gates/SECURITY_REVIEW', headers=ADMIN, json={
        'enabled': True, 'required_roles':['reviewer'], 'required_evidence':False,
        'required_all_tasks_done':False, 'applies_to':'REVIEW',
    })
    assert gate.status_code == 200, gate.text
    dh={'Authorization':f'Bearer {developer_token}'}
    artifact=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=dh,json={
        'artifact_type':'test-report','uri':'https://example.invalid/test-report.txt','metadata':{'case_count':3,'test_summary':{'total':3,'passed':3,'failed':0}}
    })
    assert artifact.status_code == 200, artifact.text
    blocked=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers={**dh,'Idempotency-Key':'scoped-review'},json={'target_stage':'REVIEW'})
    assert blocked.status_code == 403, blocked.text
    replay=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers={**dh,'Idempotency-Key':'scoped-review'},json={'target_stage':'REVIEW'})
    assert replay.status_code == 403, replay.text


def test_rc26_multi_project_role_isolation_and_function_navigation_contract():
    project_a, _, _, _ = setup_project_task()
    manager = client.post('/api/v1/members', headers=ADMIN, json={'name':'Multi Project Manager'})
    assert manager.status_code == 200
    manager_id, manager_token = manager.json()['id'], manager.json()['token']
    assert client.post(f'/api/v1/projects/{project_a}/members', headers=ADMIN, json={
        'member_id': manager_id, 'role':'manager', 'work_function':'other'
    }).status_code == 200
    project_b = client.post('/api/v1/projects', headers=ADMIN, json={'name':'Role Isolation B'}).json()['id']
    project_c = client.post('/api/v1/projects', headers=ADMIN, json={'name':'Role Isolation C'}).json()['id']
    assert client.post(f'/api/v1/projects/{project_b}/members', headers=ADMIN, json={
        'member_id': manager_id, 'role':'member', 'work_function':'tester'
    }).status_code == 200
    assert client.post(f'/api/v1/projects/{project_c}/members', headers=ADMIN, json={
        'member_id': manager_id, 'role':'reviewer', 'work_function':'other'
    }).status_code == 200
    a=client.get(f'/api/v1/projects/{project_a}/members',headers=ADMIN)
    b=client.get(f'/api/v1/projects/{project_b}/members',headers=ADMIN)
    c=client.get(f'/api/v1/projects/{project_c}/members',headers=ADMIN)
    assert a.status_code == b.status_code == c.status_code == 200
    aj=a.json(); amap={x['id']:x for x in aj}
    bj=b.json(); bmap={x['id']:x for x in bj}
    cj=c.json(); cmap={x['id']:x for x in cj}
    assert amap[manager_id]['project_role'] in ('owner','manager')
    assert bmap[manager_id]['project_role']=='member'
    assert bmap[manager_id]['work_function']=='tester'
    assert cmap[manager_id]['project_role']=='reviewer'
    assert cmap[manager_id]['work_function']=='other'
    denied=client.put(f'/api/v1/projects/{project_b}/workflow',headers={'Authorization':f'Bearer {manager_token}'},json={
        'enabled':True,'stages':[
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
            {'key':'REVIEW','name':'审核','order':2,'approval_role':'reviewer','sla_seconds':3600},
            {'key':'DONE','name':'完成','order':3,'approval_role':'none','sla_seconds':None},
        ]
    })
    assert denied.status_code == 403

def test_rc36_platform_admin_project_creation_and_project_manager_scope():
    project_a=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC36 Manager Scope A'}).json()
    project_b=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC36 Manager Scope B'}).json()
    outsider_project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC36 Outsider Project'}).json()
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC36 Multi Project Manager'}).json()
    target=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC36 Target Member'}).json()
    manager_h={'Authorization':'Bearer '+manager['token']}
    target_h={'Authorization':'Bearer '+target['token']}
    assert client.post(f"/api/v1/projects/{project_a['id']}/members",headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f"/api/v1/projects/{project_b['id']}/members",headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200

    # Project creation is a member-owned operation; the creator becomes project owner.
    manager_project=client.post('/api/v1/projects',headers=manager_h,json={'name':'Manager-Owned Project'})
    assert manager_project.status_code==200,manager_project.text
    assert manager_project.json()['project_role']=='owner'
    member_project=client.post('/api/v1/projects',headers=target_h,json={'name':'Member-Owned Project'})
    assert member_project.status_code==200,member_project.text
    assert member_project.json()['project_role']=='owner'

    # Project managers can operate in each explicitly assigned project, but not outside them.
    visible=client.get('/api/v1/projects',headers=manager_h)
    assert visible.status_code==200
    assert {p['id'] for p in visible.json()}=={project_a['id'],project_b['id'],manager_project.json()['id']}
    assert client.get(f"/api/v1/projects/{outsider_project['id']}/members",headers=manager_h).status_code==403
    assert client.post(f"/api/v1/projects/{outsider_project['id']}/members",headers=manager_h,json={
        'member_id':target['id'],'role':'member'}).status_code==403

    # A manager cannot grant another manager role; only the project owner/platform admin can.
    manager_escalation=client.post(f"/api/v1/projects/{project_a['id']}/members",headers=manager_h,json={
        'member_id':target['id'],'role':'manager'})
    assert manager_escalation.status_code==403,manager_escalation.text
    regular_add=client.post(f"/api/v1/projects/{project_a['id']}/members",headers=manager_h,json={
        'member_id':target['id'],'role':'member','work_function':'developer'})
    assert regular_add.status_code==200,regular_add.text

    # Platform account directory and lifecycle actions remain platform-admin only.
    assert client.get('/api/v1/members',headers=manager_h).status_code==403
    assert client.get(f"/api/v1/members/{target['id']}",headers=manager_h).status_code==403
    assert client.post(f"/api/v1/members/{target['id']}/disable",headers=manager_h).status_code==403
    assert client.post(f"/api/v1/members/{target['id']}/enable",headers=manager_h).status_code==403
    assert client.post(f"/api/v1/members/{target['id']}/reset-password",headers=manager_h,
        json={'password':'StrongPassw0rd!'}).status_code==403
    assert client.post(f"/api/v1/members/{target['id']}/rotate-token",headers=manager_h).status_code==403
    assert client.post(f"/api/v1/members/{target['id']}/revoke-token",headers=manager_h).status_code==403


def test_rc26_workflow_runtime_enforces_custom_gate_and_stage_exit_approval():
    pid, developer_id, developer_token, tid = setup_project_task()
    workflow = client.put(f'/api/v1/projects/{pid}/workflow', headers=ADMIN, json={
        'enabled': True,
        'stages': [
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
            {'key':'TEST','name':'测试','order':2,'approval_role':'none','sla_seconds':3600},
            {'key':'REVIEW','name':'审核','order':3,'approval_role':'reviewer','sla_seconds':7200},
            {'key':'DONE','name':'完成','order':4,'approval_role':'none','sla_seconds':None},
        ],
    })
    assert workflow.status_code == 200, workflow.text
    gate = client.put(f'/api/v1/projects/{pid}/gates/SECURITY_REVIEW', headers=ADMIN, json={
        'enabled': True, 'required_roles': [], 'required_evidence': True,
        'required_all_tasks_done': False, 'applies_to': 'TEST',
    })
    assert gate.status_code == 200, gate.text
    dh={'Authorization':f'Bearer {developer_token}'}
    blocked=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=dh,json={'target_stage':'TEST'})
    assert blocked.status_code == 409
    artifact=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=dh,json={
        'artifact_type':'test-report','uri':'https://example.invalid/test-report.txt','metadata':{'case_count':3,'test_summary':{'total':3,'passed':3,'failed':0}}
    })
    assert artifact.status_code == 200, artifact.text
    moved=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers={**dh,'Idempotency-Key':'to-test'},json={'target_stage':'TEST'})
    assert moved.status_code == 200 and moved.json()['status']=='TEST'
    review=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers={**dh,'Idempotency-Key':'to-review'},json={'target_stage':'REVIEW'})
    assert review.status_code == 200 and review.json()['status']=='REVIEW'
    reviewer=client.post('/api/v1/members',headers=ADMIN,json={'name':'Workflow Reviewer'}).json()
    add=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':reviewer['id'],'role':'reviewer'})
    assert add.status_code == 200, add.text
    rh={'Authorization':f"Bearer {reviewer['token']}"}
    approved=client.post(f'/api/v1/tasks/{tid}/review',headers=rh,json={'decision':'APPROVE','comment':'workflow gate passed'})
    assert approved.status_code == 200, approved.text
    assert approved.json()['status']=='DONE'

def test_rc32_workflow_gate_review_role_matrix_is_enforced_end_to_end():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC32 Role Matrix'}).json()
    pid=project['id']

    def member(name, role='member', work_function='other'):
        created=client.post('/api/v1/members',headers=ADMIN,json={'name':name})
        assert created.status_code==200,created.text
        body=created.json()
        added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
            'member_id':body['id'],'role':role,'work_function':work_function})
        assert added.status_code==200,added.text
        return body['id'], {'Authorization':'Bearer '+body['token']}

    manager_id,manager_h=member('RC32 Manager','manager')
    developer_id,developer_h=member('RC32 Developer','member','developer')
    tester_id,tester_h=member('RC32 Tester','member','tester')
    product_id,product_h=member('RC32 Product','member','product')
    reviewer_id,reviewer_h=member('RC32 Reviewer','reviewer')

    workflow={
        'enabled':True,
        'stages':[
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
            {'key':'IMPLEMENT','name':'开发','order':2,'approval_role':'none','sla_seconds':7200},
            {'key':'TEST','name':'测试','order':3,'approval_role':'none','sla_seconds':7200},
            {'key':'REVIEW','name':'审核','order':4,'approval_role':'reviewer','sla_seconds':7200},
            {'key':'DONE','name':'完成','order':5,'approval_role':'none','sla_seconds':None},
        ],
    }
    assert client.put(f'/api/v1/projects/{pid}/workflow',headers=manager_h,json=workflow).status_code==200

    gate={'enabled':True,'required_roles':['tester'],'required_evidence':True,
          'required_all_tasks_done':False,'applies_to':'REVIEW'}
    assert client.put(f'/api/v1/projects/{pid}/gates/TEST_EVIDENCE',headers=manager_h,json=gate).status_code==200

    # Project controls cannot be changed by execution/review roles.
    for headers in (developer_h,tester_h,product_h,reviewer_h):
        assert client.put(f'/api/v1/projects/{pid}/workflow',headers=headers,json=workflow).status_code==403
        assert client.put(f'/api/v1/projects/{pid}/gates/TEST_EVIDENCE',headers=headers,json=gate).status_code==403

    req=client.post('/api/v1/requirements',headers=manager_h,json={
        'project_id':pid,'title':'RC32 gated requirement','acceptance_criteria':['Implemented','Tested']})
    assert req.status_code==200,req.text
    task=client.post('/api/v1/tasks',headers=manager_h,json={
        'requirement_id':req.json()['id'],'title':'RC32 gated task',
        'assignee_member_ids':[developer_id,tester_id]})
    assert task.status_code==200,task.text
    tid=task.json()['id']

    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=developer_h,
                       json={'target_stage':'IMPLEMENT'}).status_code==200
    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=developer_h,
                       json={'target_stage':'TEST'}).status_code==200

    # The developer cannot bypass the REVIEW gate or impersonate a reviewer.
    bypass=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=developer_h,
                       json={'target_stage':'REVIEW'})
    assert bypass.status_code in (403,409),bypass.text
    assert client.post(f'/api/v1/tasks/{tid}/review',headers=developer_h,
                       json={'decision':'APPROVE'}).status_code==403
    assert client.post(f'/api/v1/tasks/{tid}/review',headers=product_h,
                       json={'decision':'APPROVE'}).status_code==403

    # A gate requiring evidence remains closed until the designated execution
    # role submits evidence; the project reviewer then owns the approval step.
    evidence=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=tester_h,json={
        'artifact_type':'test_report','uri':'https://example.invalid/rc32-report',
        'commit_sha':'rc32-test','metadata':{'test_summary':{'total':8,'passed':8,'failed':0}}})
    assert evidence.status_code==200,evidence.text
    moved=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=tester_h,
                      json={'target_stage':'REVIEW'})
    assert moved.status_code==200,moved.text
    approved=client.post(f'/api/v1/tasks/{tid}/review',headers=reviewer_h,json={
        'decision':'APPROVE','comment':'RC32 evidence verified'})
    assert approved.status_code==200,approved.text
    assert approved.json()['status']=='DONE'

    # Completion is not a substitute for requirement acceptance.
    acceptance=client.post(f"/api/v1/requirements/{req.json()['id']}/acceptance",
                           headers=developer_h,json={'decision':'APPROVE','verified_criteria':[0,1]})
    assert acceptance.status_code==403

    # The progress shortcut must not bypass the REVIEW-stage role/evidence gate.
    bypass_task=client.post('/api/v1/tasks',headers=manager_h,json={
        'requirement_id':req.json()['id'],'title':'RC32 progress gate bypass',
        'assignee_member_ids':[developer_id,tester_id]})
    assert bypass_task.status_code==200,bypass_task.text
    bypass_tid=bypass_task.json()['id']
    developer_review=client.post(f'/api/v1/tasks/{bypass_tid}/progress',
        headers=developer_h,json={'progress':100})
    assert developer_review.status_code==403,developer_review.text
    missing_evidence=client.post(f'/api/v1/tasks/{bypass_tid}/progress',
        headers=tester_h,json={'progress':100})
    assert missing_evidence.status_code==409,missing_evidence.text
    test_evidence=client.post(f'/api/v1/tasks/{bypass_tid}/artifacts',headers=tester_h,json={
        'artifact_type':'test_report','uri':'https://example.invalid/rc32-progress-gate',
        'commit_sha':'rc32-progress-gate','metadata':{'test_summary':{'total':3,'passed':3,'failed':0}}})
    assert test_evidence.status_code==200,test_evidence.text
    tester_review=client.post(f'/api/v1/tasks/{bypass_tid}/progress',
        headers=tester_h,json={'progress':100})
    assert tester_review.status_code==200,tester_review.text


def test_rc32_gate_and_workflow_scope_cannot_cross_projects():
    project_a=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC32 Scope A'}).json()
    project_b=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC32 Scope B'}).json()
    pid_a,pid_b=project_a['id'],project_b['id']
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC32 Scope Manager'}).json()
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC32 Scope Outsider'}).json()
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid_b}/members',headers=ADMIN,json={
        'member_id':outsider['id'],'role':'member'}).status_code==200
    mh={'Authorization':'Bearer '+manager['token']}
    oh={'Authorization':'Bearer '+outsider['token']}

    payload={'enabled':True,'stages':[
        {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
        {'key':'REVIEW','name':'审核','order':2,'approval_role':'reviewer','sla_seconds':3600},
        {'key':'DONE','name':'完成','order':3,'approval_role':'none','sla_seconds':None}]}
    assert client.put(f'/api/v1/projects/{pid_a}/workflow',headers=mh,json=payload).status_code==200
    assert client.put(f'/api/v1/projects/{pid_a}/gates/SECURITY_REVIEW',headers=mh,json={
        'enabled':True,'required_roles':['reviewer'],'required_evidence':True,
        'required_all_tasks_done':False,'applies_to':'REVIEW'}).status_code==200

    assert client.get(f'/api/v1/projects/{pid_a}/workflow',headers=oh).status_code==403
    assert client.get(f'/api/v1/projects/{pid_a}/gates',headers=oh).status_code==403
    assert client.put(f'/api/v1/projects/{pid_a}/workflow',headers=oh,json=payload).status_code==403
    assert client.put(f'/api/v1/projects/{pid_a}/gates/SECURITY_REVIEW',headers=oh,json={
        'enabled':False}).status_code==403


def test_rc33_release_decision_is_manager_scoped_and_project_bound():
    project_a=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC33 Release A'}).json()
    project_b=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC33 Release B'}).json()
    pid_a,pid_b=project_a['id'],project_b['id']

    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC33 Release Manager'}).json()
    developer=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC33 Release Developer'}).json()
    reviewer=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC33 Release Reviewer'}).json()
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':developer['id'],'role':'member','work_function':'developer'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':reviewer['id'],'role':'reviewer'}).status_code==200

    mh={'Authorization':f"Bearer {manager['token']}"}
    dh={'Authorization':f"Bearer {developer['token']}"}
    rh={'Authorization':f"Bearer {reviewer['token']}"}

    req=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid_a,'title':'RC33 release-bound requirement',
        'acceptance_criteria':['Implemented','Validated']})
    assert req.status_code==200,req.text
    task=client.post('/api/v1/tasks',headers=mh,json={
        'requirement_id':req.json()['id'],'title':'RC33 release-bound task',
        'assignee_member_ids':[developer['id']]})
    assert task.status_code==200,task.text
    tid=task.json()['id']

    # Release decisions are governance writes, not execution/review writes.
    payload={
        'title':'RC33 Release Decision','decision':'Release accepted',
        'rationale':'Evidence and review completed',
        'accountable_member_id':manager['id'],'related_task_ids':[tid]}
    assert client.post(f'/api/v1/projects/{pid_a}/decisions',headers=dh,json=payload).status_code==403
    assert client.post(f'/api/v1/projects/{pid_a}/decisions',headers=rh,json=payload).status_code==403

    # A task from another project cannot be smuggled into this project's decision.
    other_req=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid_b,'title':'Other project requirement'}).json()
    other_task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':other_req['id'],'title':'Other project task'}).json()
    cross=dict(payload)
    cross['related_task_ids']=[other_task['id']]
    assert client.post(f'/api/v1/projects/{pid_a}/decisions',headers=mh,json=cross).status_code in (400,403,409,422)

    created=client.post(f'/api/v1/projects/{pid_a}/decisions',headers=mh,json=payload)
    assert created.status_code==200,created.text

    # Acceptance remains independently governed by the acceptance contract.
    report=client.get(f"/api/v1/requirements/{req.json()['id']}/acceptance-report",headers=rh)
    assert report.status_code==200,report.text
    assert report.json()['ready_for_acceptance'] is False

    # Finish the task with delivery evidence, then acceptance becomes eligible.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    db.execute(
        "INSERT INTO artifacts(id,task_id,artifact_type,uri,commit_sha,metadata,created_at,tenant_id) "
        "VALUES(?,?,?,?,?,?,?,?)",
        ('rc33_release_artifact',tid,'TEST_REPORT',
         'https://example.invalid/rc33-report','rc33-release','{}',
         '2026-01-01T00:00:00+00:00','tenant-default'))
    db.execute("INSERT INTO artifact_versions(id,artifact_id,task_id,version_number,actor_type,actor_member_id,tenant_id,review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ('av_rc33_release','rc33_release_artifact',tid,1,'MEMBER',developer['id'],'tenant-default','APPROVED','Release evidence approved',reviewer['id'],'2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00'))
    db.commit()
    db.close()

    ready=client.get(f"/api/v1/requirements/{req.json()['id']}/acceptance-report",headers=rh)
    assert ready.status_code==200 and ready.json()['ready_for_acceptance'] is True

    accepted=client.post(f"/api/v1/requirements/{req.json()['id']}/acceptance",headers=rh,json={
        'decision':'APPROVE','verified_criteria':[0,1],
        'comment':'RC33 release evidence verified'})
    assert accepted.status_code==200,accepted.text
    assert accepted.json()['status']=='ACCEPTED'

    governance=client.get(f'/api/v1/projects/{pid_a}/governance',headers=mh)
    assert governance.status_code==200,governance.text
    assert governance.json()['completed_tasks']>=1

    audit=client.get(f'/api/v1/projects/{pid_a}/audit',headers=mh)
    assert audit.status_code==200
    types={x['event_type'] for x in audit.json()['items']}
    assert 'project.decision.created' in types
    assert 'requirement.acceptance.approve' in types


def test_rc33_acceptance_rejects_missing_delivery_evidence_and_cross_project_access():
    project_a=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC33 Acceptance A'}).json()
    project_b=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC33 Acceptance B'}).json()
    pid_a,pid_b=project_a['id'],project_b['id']

    reviewer=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC33 Acceptance Reviewer'}).json()
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':reviewer['id'],'role':'reviewer'}).status_code==200
    rh={'Authorization':f"Bearer {reviewer['token']}"}

    req=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid_a,'title':'RC33 evidence gate',
        'acceptance_criteria':['Criterion A']}).json()
    task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':req['id'],'title':'RC33 incomplete task'}).json()

    incomplete=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=rh,json={
        'decision':'APPROVE','verified_criteria':[0]})
    assert incomplete.status_code==409

    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC33 Cross Project Reviewer'}).json()
    assert client.post(f'/api/v1/projects/{pid_b}/members',headers=ADMIN,json={
        'member_id':outsider['id'],'role':'reviewer'}).status_code==200
    outsider_h={'Authorization':f"Bearer {outsider['token']}"}
    assert client.get(f"/api/v1/requirements/{req['id']}/acceptance-report",headers=outsider_h).status_code==403
    assert client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=outsider_h,json={
        'decision':'APPROVE','verified_criteria':[0]}).status_code==403

def test_rc34_project_closure_blocks_incomplete_delivery_and_freezes_writes():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC34 Closure'}).json()
    pid=project['id']
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC34 Closure Manager'}).json()
    mh={'Authorization':'Bearer '+manager['token']}
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200

    req=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid,'title':'RC34 closure requirement',
        'acceptance_criteria':['Implemented']})
    assert req.status_code==200,req.text

    blocked=client.post(f'/api/v1/projects/{pid}/close',headers=mh,json={
        'reason':'Attempted closure before acceptance'})
    assert blocked.status_code==409
    assert 'blockers' in blocked.json()['detail']
    assert any(x['type']=='requirements' for x in blocked.json()['detail']['blockers'])

    task=client.post('/api/v1/tasks',headers=mh,json={
        'requirement_id':req.json()['id'],'title':'RC34 closure task',
        'assignee_member_ids':[manager['id']]})
    assert task.status_code==200,task.text
    tid=task.json()['id']

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    db.execute(
        "INSERT INTO artifacts(id,task_id,artifact_type,uri,commit_sha,metadata,created_at,tenant_id) "
        "VALUES(?,?,?,?,?,?,?,?)",
        ('rc34_closure_artifact',tid,'TEST_REPORT','https://example.invalid/rc34','rc34','{}',
         '2026-01-01T00:00:00+00:00','tenant-default'))
    db.execute("INSERT INTO artifact_versions(id,artifact_id,task_id,version_number,actor_type,actor_member_id,tenant_id,review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ('av_rc34_closure','rc34_closure_artifact',tid,1,'MEMBER',manager['id'],'tenant-default','APPROVED','Closure evidence approved','member-admin','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00'))
    db.commit(); db.close()

    accepted=client.post(f"/api/v1/requirements/{req.json()['id']}/acceptance",
        headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0]})
    assert accepted.status_code==200,accepted.text

    closed=client.post(f'/api/v1/projects/{pid}/close',headers=mh,json={
        'reason':'All requirements accepted and delivery evidence verified'})
    assert closed.status_code==200,closed.text
    assert closed.json()['status']=='CLOSED'

    frozen=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid,'title':'Must be rejected after closure'})
    assert frozen.status_code==409

    reopened_by_manager=client.post(f'/api/v1/projects/{pid}/reopen',headers=mh,json={
        'reason':'Manager attempts reopen without owner approval'})
    assert reopened_by_manager.status_code==403

    reopened=client.post(f'/api/v1/projects/{pid}/reopen',headers=ADMIN,json={
        'reason':'Owner/platform approval restores active delivery'})
    assert reopened.status_code==200, reopened.text
    assert reopened.json()['status']=='ACTIVE'

    writable=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid,'title':'Post-reopen requirement'})
    assert writable.status_code==200, writable.text


def test_rc34_closure_rejects_pending_delegations_and_exceptions():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC34 Closure Blockers'}).json()
    pid=project['id']
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC34 Blocker Manager'}).json()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC34 Blocker Recipient'}).json()
    mh={'Authorization':'Bearer '+manager['token']}
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200

    req=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid,'title':'RC34 blocker requirement',
        'acceptance_criteria':['Done']})
    assert req.status_code==200
    task=client.post('/api/v1/tasks',headers=mh,json={
        'requirement_id':req.json()['id'],'title':'RC34 blocker task',
        'assignee_member_ids':[manager['id']]})
    assert task.status_code==200
    tid=task.json()['id']

    # Simulate an active exception and pending delegation left by an interrupted runtime.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    db.execute("INSERT INTO task_work_packages(id,parent_task_id,child_task_id,project_id,tenant_id,assignee_member_id,agent_name,status,created_at,updated_at,needs_attention,stall_reason) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ('wp_rc34',tid,tid,pid,'tenant-default',manager['id'],'closure-agent','ACTIVE',
         '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00',1,'stalled before closure'))
    db.commit(); db.close()

    closed=client.post(f'/api/v1/projects/{pid}/close',headers=mh,json={
        'reason':'Attempt closure while runtime exception remains'})
    assert closed.status_code==409,closed.text
    blockers=closed.json()['detail']['blockers']
    assert any(x['type']=='active_work_packages' for x in blockers)
    assert any(x['type']=='exceptions' for x in blockers)


def test_rc35_closed_project_freezes_platform_admin_task_mutations_and_allows_read():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC35 Admin Freeze'}).json()
    pid=project['id']
    req=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid,'title':'RC35 lifecycle requirement'}).json()
    task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':req['id'],'title':'RC35 lifecycle task'}).json()
    tid=task['id']
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    db.execute("UPDATE requirements SET status='ACCEPTED' WHERE id=?",(req['id'],))
    db.commit(); db.close()
    closed=client.post(f'/api/v1/projects/{pid}/close',headers=ADMIN,json={
        'reason':'RC35 test closes a fully delivered project'})
    assert closed.status_code==200,closed.text
    assert client.get(f'/api/v1/tasks/{tid}',headers=ADMIN).status_code==200
    assert client.post(f'/api/v1/tasks/{tid}/progress',headers=ADMIN,json={
        'progress':100}).status_code==409
    assert client.post(f'/api/v1/tasks/{tid}/blocked',headers=ADMIN,json={
        'reason':'must remain frozen'}).status_code==409
    assert client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'post-close','uri':'https://example.invalid/closed'}).status_code==409


def test_rc35_closed_project_blocks_cross_tenant_member_reads():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC35 Tenant Freeze'}).json()
    pid=project['id']
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC35 Tenant Manager'}).json()
    mh={'Authorization':'Bearer '+manager['token']}
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE projects SET tenant_id='tenant-other' WHERE id=?",(pid,))
    db.commit(); db.close()
    assert client.get(f'/api/v1/projects/{pid}/members',headers=mh).status_code==403


def test_rc35_closure_blocks_real_pending_delegation():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC35 Pending Delegation'}).json()
    pid=project['id']
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC35 Delegation Manager'}).json()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC35 Delegation Recipient'}).json()
    mh={'Authorization':'Bearer '+manager['token']}
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'rc35-agent','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    req=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid,'title':'RC35 delegation requirement'}).json()
    task=client.post('/api/v1/tasks',headers=mh,json={
        'requirement_id':req['id'],'title':'RC35 delegation task',
        'assignee_member_ids':[manager['id']]}).json()
    tid=task['id']
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    db.execute("UPDATE requirements SET status='ACCEPTED' WHERE id=?",(req['id'],))
    db.commit(); db.close()
    delegation=client.post(f'/api/v1/tasks/{tid}/delegations',headers=mh,json={
        'recipient_member_id':recipient['id'],'agent_name':'rc35-agent',
        'reason':'Pending closure blocker'}).json()
    assert delegation['status']=='PENDING'
    blocked=client.post(f'/api/v1/projects/{pid}/close',headers=mh,json={
        'reason':'Pending delegation must block project closure'})
    assert blocked.status_code==409,blocked.text
    assert any(x['type']=='pending_delegations' for x in blocked.json()['detail']['blockers'])
    assert client.post(f'/api/v1/delegations/{delegation["id"]}/respond',headers=rh,json={
        'decision':'REJECT','reason':'Close test cleanup'}).status_code==200


def test_rc35_lifecycle_migration_contract_is_additive_and_postgres_scoped():
    migration=open('alembic/versions/0025_rc35_project_lifecycle.py',encoding='utf-8').read()
    assert 'revision = "0025_rc35_project_lifecycle"' in migration
    assert 'down_revision = "0024_rc26_workflow_gates"' in migration
    assert "ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'ACTIVE'" in migration
    assert "CHECK (status IN ('ACTIVE','CLOSED'))" in migration
    assert "CREATE POLICY daep_projects_tenant" in migration
    assert "daep_project_owner" in migration
    assert "current_setting('app.lifecycle_action', true)='REOPEN'" in migration
    assert "if bind.dialect.name != 'postgresql':" in migration


def test_rc35_sqlite_upgrade_adds_active_project_status():
    import app.main as module
    old_db=module.DB
    target=os.path.join(tempfile.gettempdir(),'rc35-legacy-projects.db')
    try: os.remove(target)
    except FileNotFoundError: pass
    db=sqlite3.connect(target)
    db.execute("CREATE TABLE tenants(id TEXT PRIMARY KEY,name TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'ACTIVE',created_at TEXT NOT NULL)")
    db.execute("CREATE TABLE members(id TEXT PRIMARY KEY,name TEXT NOT NULL,role TEXT NOT NULL,token TEXT UNIQUE NOT NULL,created_at TEXT NOT NULL,tenant_id TEXT NOT NULL DEFAULT 'tenant-default')")
    db.execute("CREATE TABLE projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT,created_by TEXT,created_at TEXT NOT NULL,tenant_id TEXT NOT NULL DEFAULT 'tenant-default')")
    db.execute("INSERT INTO tenants VALUES('tenant-default','Default','ACTIVE','2026-01-01')")
    db.execute("INSERT INTO members VALUES('m1','Legacy','admin','legacy-token','2026-01-01','tenant-default')")
    db.execute("INSERT INTO projects(id,name,description,created_by,created_at,tenant_id) VALUES('legacy-p','Legacy','','m1','2026-01-01','tenant-default')")
    db.commit(); db.close()
    module.DB=target
    try:
        module.init()
        db=sqlite3.connect(target)
        cols={r[1] for r in db.execute('PRAGMA table_info(projects)').fetchall()}
        status=db.execute("SELECT status FROM projects WHERE id='legacy-p'").fetchone()[0]
        db.close()
        assert 'status' in cols and status=='ACTIVE'
    finally:
        module.DB=old_db


def test_agent_lifecycle_unbind_rebind_and_audit_attribution_rc9():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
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

    # Project binding remains legacy discovery/assignment compatibility, not task execution authority.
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
    with main_module.conn() as c:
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
    delivered=client.post(f'/api/v1/tasks/{tid_a}/artifacts',headers=agent_h,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/rc9-agent-final',
        'commit_sha':'a9e0002','metadata':{'acceptance_criterion':0}})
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
    human_review=client.post(f'/api/v1/tasks/{tid_a}/review',headers=ADMIN,json={
        'decision':'APPROVE','comment':'Reviewed Agent delivery evidence'})
    assert human_review.status_code==200 and human_review.json()['status']=='DONE'
    accepted_requirement=client.post(f"/api/v1/requirements/{req_a['id']}/acceptance",
        headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0],
                            'comment':'Verified Agent artifact and human task review'})
    assert accepted_requirement.status_code==200
    assert accepted_requirement.json()['status']=='ACCEPTED'
    with main_module.conn() as c:
        legacy_final=c.execute('SELECT status FROM agent_task_assignments WHERE id=?',
            (new_assignment_id,)).fetchone()
        grant_final=c.execute('SELECT status FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
    assert legacy_final['status']=='COMPLETED'
    # Completion is still guarded by task state; a later Stage B step will persist Grant completion.
    assert grant_final['status']=='ACCEPTED'



def test_agent_assignment_active_uniqueness_and_state_machine():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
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

    with main_module.conn() as c:
        indexes=c.execute("SELECT name FROM sqlite_master WHERE type='index' AND name='uq_agent_task_assignments_active'").fetchall()
    assert indexes



def test_product_work_function_can_create_requirements_and_tasks_but_developer_cannot():
    pid, developer_id, developer_token, _ = setup_project_task()
    product = client.post('/api/v1/members', headers=ADMIN, json={'name':'Product Planner'})
    assert product.status_code == 200, product.text
    product_id = product.json()['id']
    added = client.post(f'/api/v1/projects/{pid}/members', headers=ADMIN, json={
        'member_id': product_id, 'role':'member', 'work_function':'product'})
    assert added.status_code == 200, added.text
    product_headers = {'Authorization':'Bearer '+product.json()['token']}
    developer_headers = {'Authorization':'Bearer '+developer_token}

    requirement = client.post('/api/v1/requirements', headers=product_headers, json={
        'project_id':pid, 'title':'Product-owned requirement',
        'description':'Product role may define scope and acceptance criteria',
        'acceptance_criteria':['A user-visible outcome is documented']})
    assert requirement.status_code == 200, requirement.text

    task = client.post('/api/v1/tasks', headers=product_headers, json={
        'requirement_id':requirement.json()['id'], 'title':'Product-planned task',
        'description':'Create an implementation task from an approved requirement',
        'assignee_member_ids':[developer_id]})
    assert task.status_code == 200, task.text

    denied_requirement = client.post('/api/v1/requirements', headers=developer_headers, json={
        'project_id':pid, 'title':'Developer cannot create project requirement'})
    assert denied_requirement.status_code == 403, denied_requirement.text

    denied_task = client.post('/api/v1/tasks', headers=developer_headers, json={
        'requirement_id':requirement.json()['id'], 'title':'Developer cannot create unassigned task'})
    assert denied_task.status_code == 403, denied_task.text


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

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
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

    # Existing role changes must go through the independent approval workflow.
    direct_change=client.post(f'/api/v1/projects/{pid}/members',headers=manager_headers,json={
        'member_id':member_id,'role':'reviewer','work_function':'tester'})
    assert direct_change.status_code==409,direct_change.text

    owner_id=client.get('/api/v1/me',headers=ADMIN).json()['id']
    owner_removal=client.delete(f'/api/v1/projects/{pid}/members/{owner_id}',headers=manager_headers)
    assert owner_removal.status_code==403,owner_removal.text

    # Seed all project-scoped collaboration records owned by this member.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.row_factory=sqlite3.Row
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

    role_request=client.post(f'/api/v1/projects/{pid}/role-change-requests',headers=manager_headers,
        json={'member_id':member_id,'new_role':'reviewer','reason':'Review access requested'})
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

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    assert db.execute('SELECT status FROM task_work_packages WHERE id=?',(package_id,)).fetchone()[0]=='CANCELLED'
    assert db.execute('SELECT status FROM agent_project_bindings WHERE project_id=? AND agent_id=?',(pid,agent_id)).fetchone()[0]=='REVOKED'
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
    with main_module.conn() as c:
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
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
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
    with main_module.conn() as c:
        old=c.execute('SELECT status FROM agent_task_assignments WHERE id=?',(assignment_id,)).fetchone()
        audit=c.execute("SELECT 1 FROM events WHERE event_type='task.agent_assignment_recovered' AND task_id=? AND payload LIKE ?",
            (tid,'%'+assignment_id+'%')).fetchone()
    assert old['status']=='REVOKED'
    assert audit is not None

def test_agent_assignment_recovery_controls_are_visible_in_task_detail():
    frontend=open(os.path.join(os.path.dirname(__file__),'..','web','index.html'),encoding='utf-8').read()
    assert "api('/api/v1/tasks/'+id+'/agent-assignments')" in frontend
    assert 'renderAgentAssignments(agentAssignments.items||[],canManage,id)' in frontend
    assert '最近活动/心跳' in frontend
    assert 'recoverAgentAssignment' in frontend
    assert "api('/api/v1/agent-assignments/'+assignmentId+'/recover'" in frontend
    assert 'task.agent_assignment_recovered' in frontend
    assert 'assignTaskToAgent' in frontend
    assert '同一任务只允许一个活动 Agent 执行' in frontend
    assert '当前任务没有 Agent 分配记录' in frontend
    assert 'const rows=items.map' in frontend

def test_artifact_versions_are_monotonic_immutable_and_reviewed_by_exact_version():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Artifact Version Governance'}).json()
    pid=project['id']
    requirement=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid,'title':'Versioned delivery','acceptance_criteria':['Latest artifact approved']})
    assert requirement.status_code==200,requirement.text
    task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':requirement.json()['id'],'title':'Submit versioned evidence',
        'assignee_member_ids':['member-admin']})
    assert task.status_code==200,task.text
    tid=task.json()['id']

    human_submission=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'design_spec','uri':'https://example.invalid/human-v1',
        'commit_sha':'human-version-one','metadata':{'submitter':'human'}})
    assert human_submission.status_code==200,human_submission.text
    assert human_submission.json()['version_number']==1

    created=client.post('/api/v1/agents',headers=ADMIN,json={
        'name':'Versioned Delivery Agent','description':'Submit immutable artifact versions'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    agent_headers={'Authorization':'Bearer '+created.json()['token']}
    # No project binding or legacy assignment is needed: the human assignee authorizes this Agent.
    grant=client.post(f'/api/v1/tasks/{tid}/agent-grants',headers=ADMIN,json={
        'agent_id':agent['id'],'requested_scope':['task.artifact.submit','task.read']})
    assert grant.status_code==200,grant.text
    accepted=client.post(f"/api/v1/agent-grants/{grant.json()['id']}/accept",headers=agent_headers)
    assert accepted.status_code==200,accepted.text

    submitted=[]
    for sha in ('version-one','version-two'):
        response=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers,json={
            'artifact_type':'git_commit','uri':f'https://example.invalid/{sha}',
            'commit_sha':{'version-one':'a000001','version-two':'a000002'}[sha],'metadata':{'iteration':sha}})
        assert response.status_code==200,response.text
        submitted.append(response.json())
    assert [x['version_number'] for x in submitted]==[2,3]

    old_approval=client.post(f"/api/v1/artifact-versions/{submitted[0]['artifact_version_id']}/review",
        headers=ADMIN,json={'decision':'APPROVE','comment':'Older version must not supersede latest'})
    assert old_approval.status_code==409,old_approval.text

    rejected=client.post(f"/api/v1/artifact-versions/{submitted[1]['artifact_version_id']}/review",
        headers=ADMIN,json={'decision':'REJECT','comment':'Missing integration test evidence'})
    assert rejected.status_code==200,rejected.text
    assert rejected.json()['review_status']=='REJECTED'

    resubmitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/version-three',
        'commit_sha':'a000003','metadata':{'iteration':'resubmission'}})
    assert resubmitted.status_code==200,resubmitted.text
    assert resubmitted.json()['version_number']==4
    approved=client.post(f"/api/v1/artifact-versions/{resubmitted.json()['artifact_version_id']}/review",
        headers=ADMIN,json={'decision':'APPROVE','comment':'Latest version verified'})
    assert approved.status_code==200,approved.text

    # The Agent can read only the artifacts and quality evidence of its granted task.
    agent_artifacts=client.get(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers)
    assert agent_artifacts.status_code==200 and len(agent_artifacts.json())==4
    agent_versions=client.get(f'/api/v1/tasks/{tid}/artifact-versions',headers=agent_headers)
    assert agent_versions.status_code==200 and len(agent_versions.json())==4
    agent_quality=client.get(f'/api/v1/tasks/{tid}/artifact-quality',headers=agent_headers)
    assert agent_quality.status_code==200 and agent_quality.json()['artifact_count']==4
    versions=client.get(f'/api/v1/tasks/{tid}/artifact-versions',headers=ADMIN)
    assert versions.status_code==200,versions.text
    rows=versions.json()
    assert [x['version_number'] for x in rows]==[4,3,2,1]
    assert [x['review_status'] for x in rows]==['APPROVED','REJECTED','PENDING','PENDING']
    assert rows[0]['actor_type']=='AGENT' and rows[0]['agent_id']==agent['id']
    assert rows[0]['actor_member_id'] is None
    assert rows[1]['review_comment']=='Missing integration test evidence'
    assert rows[2]['commit_sha']=='a000001'
    assert rows[3]['actor_type']=='MEMBER' and rows[3]['actor_member_id']=='member-admin'
    assert rows[3]['commit_sha']=='human-version-one'

    with main_module.conn() as c:
        audit=c.execute("SELECT actor_member_id,payload FROM events WHERE event_type='artifact.submitted' AND task_id=? ORDER BY created_at",(tid,)).fetchall()
    latest_audit=[x for x in audit if json.loads(x['payload']).get('artifact_version_id')==resubmitted.json()['artifact_version_id']][0]
    assert latest_audit['actor_member_id'] is None
    assert json.loads(latest_audit['payload'])['agent_id']==agent['id']

    pending_latest=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/version-five',
        'commit_sha':'a000005','metadata':{'iteration':'unreviewed-latest'}})
    assert pending_latest.status_code==200 and pending_latest.json()['version_number']==5
    with main_module.conn() as c:
        c.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    report=client.get(f"/api/v1/requirements/{requirement.json()['id']}/acceptance-report",headers=ADMIN)
    assert report.status_code==200 and report.json()['ready_for_acceptance'] is False
    assert tid in report.json()['missing_artifact_version_task_ids']
    acceptance=client.post(f"/api/v1/requirements/{requirement.json()['id']}/acceptance",headers=ADMIN,json={
        'decision':'APPROVE','verified_criteria':[0],'comment':'Must not accept pending latest version'})
    assert acceptance.status_code==409
    assert tid in acceptance.json()['detail']['pending_artifact_version_task_ids']

    frontend=open(os.path.join(os.path.dirname(__file__),'..','web','index.html'),encoding='utf-8').read()
    assert "api('/api/v1/tasks/'+id+'/artifact-versions')" in frontend
    assert "api('/api/v1/tasks/'+id+'/work-summary')" in frontend
    assert 'renderArtifactVersions(artifactVersions,canReview)' in frontend
    assert 'renderWorkSummaryVersions(workSummary)' in frontend
    assert '查看交付版本' in frontend
    assert 'reviewArtifactVersion' in frontend


def test_artifact_quality_rules_validate_commit_and_test_evidence():
    from app.artifact_quality import assess_artifact_quality

    commit = assess_artifact_quality('git_commit', 'https://git.example/repo/commit/abc', 'a1b2c3d')
    assert commit['status'] == 'PASS'
    invalid_commit = assess_artifact_quality('git_commit', 'https://git.example/repo/commit/abc', 'not-a-sha')
    assert invalid_commit['status'] == 'FAIL'
    assert any(x['key'] == 'commit_sha' and x['status'] == 'FAIL' for x in invalid_commit['checks'])

    report = assess_artifact_quality('test_report', 'https://ci.example/reports/123', metadata={
        'test_summary': {'total': 20, 'passed': 18, 'failed': 2}, 'coverage_percent': 82.5})
    assert report['status'] == 'NEEDS_REVIEW'
    assert report['warnings'] == 1
    broken = assess_artifact_quality('test_report', 'https://ci.example/reports/123', metadata={
        'test_summary': {'total': 20, 'passed': 18, 'failed': 1}, 'coverage_percent': 120})
    assert broken['status'] == 'FAIL'
    assert broken['failed_checks'] == 2


def test_artifact_quality_endpoint_is_registered():
    from app.main import app
    routes = [r for r in app.routes if getattr(r, 'path', '') == '/api/v1/tasks/{tid}/artifact-quality']
    assert len(routes) == 1
    assert 'GET' in routes[0].methods


def test_artifact_quality_gate_is_enforced_for_human_approval():
    from pathlib import Path
    source = Path('app/main.py').read_text(encoding='utf-8')
    assert "Artifact quality gate failed; task approval is blocked" in source
    assert "Artifact quality gate failed; work package approval is blocked" in source
    assert "Artifact quality gate failed; version approval is blocked" in source
    assert "def artifact_version_quality(c, version_id):" in source


def test_task_detail_loads_and_renders_artifact_quality():
    from pathlib import Path
    source = Path('web/index.html').read_text(encoding='utf-8')
    assert "'/artifact-quality'" in source
    assert 'function renderArtifactQuality(data)' in source
    assert 'artifactQualityPanel+' in source


def test_project_artifact_quality_policy_is_scoped_and_snapshotted():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid, owner_id, owner_token, tid = setup_project_task()
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'Quality Policy Manager'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':manager['id'],'role':'manager'}).status_code==200
    owner_headers={'Authorization':'Bearer '+manager['token']}
    policy={
        'min_coverage_percent':80,
        'max_failed_tests':0,
        'required_artifact_types':['test_report'],
        'require_test_report':True,
        'require_commit_sha':False,
        'stage_overrides':{'READY':{'min_coverage_percent':85}}
    }
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=owner_headers,json=policy)
    assert configured.status_code==200,configured.text
    assert configured.json()['policy']['min_coverage_percent']==80
    assert configured.json()['policy']['stage_overrides']['READY']['min_coverage_percent']==85
    generic_gate_write=client.put(f'/api/v1/projects/{pid}/gates/ARTIFACT_QUALITY',headers=owner_headers,json={'enabled':True,'required_roles':[],'required_evidence':False,'required_all_tasks_done':False})
    assert generic_gate_write.status_code==409

    other_pid, _, other_token, _ = setup_project_task()
    denied=client.get(f'/api/v1/projects/{pid}/quality-policy',
        headers={'Authorization':'Bearer '+other_token})
    assert denied.status_code==403

    agent=client.post('/api/v1/agents',headers=ADMIN,json={'name':'Quality Policy Guard Agent'})
    assert agent.status_code==200,agent.text
    agent_id=agent.json()['agent']['id']
    bound=client.post(f'/api/v1/agents/{agent_id}/projects',headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'})
    assert bound.status_code==200,bound.text
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}
    agent_update=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=agent_headers,json=policy)
    assert agent_update.status_code==403

    submitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/policy-report',
        'metadata':{'test_summary':{'total':10,'passed':10,'failed':0},'coverage_percent':85}})
    assert submitted.status_code==200,submitted.text

    changed=dict(policy)
    changed['min_coverage_percent']=95
    changed['stage_overrides']={}
    updated=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=owner_headers,json=changed)
    assert updated.status_code==200,updated.text

    quality=client.get(f'/api/v1/tasks/{tid}/artifact-quality',headers=ADMIN)
    assert quality.status_code==200,quality.text
    latest=quality.json()['latest']
    assert latest['quality']['status']=='PASS'
    assert latest['quality']['policy_snapshot']['policy']['min_coverage_percent']==85
    assert latest['quality']['policy_snapshot']['stage']=='READY'

    with main_module.conn() as c:
        version_id=c.execute('SELECT id FROM artifact_versions WHERE task_id=?',(tid,)).fetchone()['id']
        try:
            c.execute("UPDATE artifact_versions SET quality_policy_snapshot='{}' WHERE id=?",(version_id,))
            raise AssertionError('quality policy snapshot mutation unexpectedly succeeded')
        except sqlite3.IntegrityError:
            pass
        c.execute("UPDATE tasks SET status='REVIEW',progress=90 WHERE id=?",(tid,))
    approved=client.post(f'/api/v1/tasks/{tid}/review',headers=ADMIN,json={
        'decision':'APPROVE','comment':'Approved against immutable submission policy'})
    assert approved.status_code==200,approved.text


def test_project_quality_policy_required_artifacts_and_thresholds_block_approval():
    pid, _, _, tid = setup_project_task()
    policy={
        'min_coverage_percent':90,
        'max_failed_tests':0,
        'required_artifact_types':['git_commit'],
        'require_test_report':True,
        'require_commit_sha':False,
        'stage_overrides':{}
    }
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json=policy)
    assert configured.status_code==200,configured.text
    submitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/low-quality-report',
        'metadata':{'test_summary':{'total':10,'passed':9,'failed':1},'coverage_percent':75}})
    assert submitted.status_code==200,submitted.text
    with main_module.conn() as c:
        c.execute("UPDATE tasks SET status='REVIEW',progress=90 WHERE id=?",(tid,))
    blocked=client.post(f'/api/v1/tasks/{tid}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert blocked.status_code==409,blocked.text
    detail=blocked.json()['detail']
    assert detail['message']=='Artifact quality gate failed; task approval is blocked'
    assert {x['key'] for x in detail['quality']['checks']} >= {'policy_min_coverage','policy_max_failed_tests'}

    # A new project policy is snapshotted on the next submission and required
    # artifact types are checked independently from per-version quality scores.
    pid2, _, _, tid2 = setup_project_task()
    configured2=client.put(f'/api/v1/projects/{pid2}/quality-policy',headers=ADMIN,json={
        'required_artifact_types':['git_commit'],'require_test_report':False})
    assert configured2.status_code==200,configured2.text
    artifact=client.post(f'/api/v1/tasks/{tid2}/artifacts',headers=ADMIN,json={
        'artifact_type':'design_spec','uri':'https://example.invalid/design-spec','metadata':{}})
    assert artifact.status_code==200,artifact.text
    with main_module.conn() as c:
        c.execute("UPDATE tasks SET status='REVIEW',progress=90 WHERE id=?",(tid2,))
    missing=client.post(f'/api/v1/tasks/{tid2}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert missing.status_code==409,missing.text
    assert missing.json()['detail']['missing_artifact_types']==['git_commit']


def test_artifact_quality_policy_validation_rejects_invalid_thresholds():
    pid, _, _, _ = setup_project_task()
    invalid=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json={
        'min_coverage_percent':120,'max_failed_tests':-1})
    assert invalid.status_code==422


def test_project_quality_policy_controls_are_exposed_in_governance_ui():
    from pathlib import Path
    source=Path('web/index.html').read_text(encoding='utf-8')
    assert 'qualityPolicySummary' in source
    assert 'openQualityPolicyDesigner()' in source
    assert 'saveQualityPolicy()' in source
    assert "'/quality-policy'" in source


def test_required_artifact_type_quality_is_checked_even_when_not_latest():
    pid, _, _, tid = setup_project_task()
    policy={'min_coverage_percent':90,'max_failed_tests':0,
            'required_artifact_types':[],'require_test_report':True,
            'require_commit_sha':False,'stage_overrides':{}}
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json=policy)
    assert configured.status_code==200,configured.text
    report=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/required-report',
        'metadata':{'test_summary':{'total':10,'passed':10,'failed':0},'coverage_percent':75}})
    assert report.status_code==200,report.text
    commit=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/required-commit',
        'commit_sha':'a123abc','metadata':{}})
    assert commit.status_code==200,commit.text
    with main_module.conn() as c:
        c.execute("UPDATE tasks SET status='REVIEW',progress=90 WHERE id=?",(tid,))
    blocked=client.post(f'/api/v1/tasks/{tid}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert blocked.status_code==409,blocked.text
    assert blocked.json()['detail']['failed_required_artifacts'][0]['artifact_type']=='test_report'


def test_workflow_transition_enforces_stage_quality_policy_and_dashboard_reports():
    pid, _, _, tid = setup_project_task()
    policy={
        'min_coverage_percent':None,'max_failed_tests':None,
        'required_artifact_types':[],'require_commit_sha':False,
        'require_test_report':False,
        'stage_overrides':{'READY':{'min_coverage_percent':90,'require_test_report':True},'REVIEW':{'min_coverage_percent':90,'require_test_report':True}}
    }
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json=policy)
    assert configured.status_code==200,configured.text

    # The stage-specific requirement must block entering REVIEW before evidence exists.
    blocked=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=ADMIN,json={'target_stage':'REVIEW'})
    assert blocked.status_code==409,blocked.text
    assert blocked.json()['detail']['missing_artifact_types']==['test_report']

    report=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/stage-report',
        'metadata':{'test_summary':{'total':20,'passed':20,'failed':0},'coverage_percent':80}})
    assert report.status_code==200,report.text
    blocked_again=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=ADMIN,json={'target_stage':'REVIEW'})
    assert blocked_again.status_code==409,blocked_again.text
    assert blocked_again.json()['detail']['failed_required_artifacts'][0]['artifact_type']=='test_report'

    dashboard=client.get(f'/api/v1/projects/{pid}/quality-dashboard',headers=ADMIN)
    assert dashboard.status_code==200,dashboard.text
    data=dashboard.json()
    assert data['artifact_version_count']==1
    assert data['quality_totals']['FAIL']==1
    assert data['recent_failures'][0]['task_id']==tid


def test_requirement_acceptance_applies_acceptance_stage_quality_policy():
    pid, _, _, tid = setup_project_task()
    policy={
        'required_artifact_types':[],'require_test_report':True,
        'stage_overrides':{'ACCEPTANCE':{'min_coverage_percent':95}}
    }
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json=policy)
    assert configured.status_code==200,configured.text
    report=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/acceptance-report',
        'metadata':{'test_summary':{'total':5,'passed':5,'failed':0},'coverage_percent':90}})
    assert report.status_code==200,report.text
    # The task must be complete and its exact artifact version approved before the
    # acceptance quality gate can be reached.
    with main_module.conn() as c:
        c.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
        version=c.execute("SELECT id FROM artifact_versions WHERE task_id=? ORDER BY version_number DESC LIMIT 1",(tid,)).fetchone()
        c.execute("UPDATE artifact_versions SET review_status='APPROVED' WHERE id=?",(version['id'],))
        req=c.execute("SELECT requirement_id FROM tasks WHERE id=?",(tid,)).fetchone()
        c.execute("UPDATE requirements SET acceptance_criteria=? WHERE id=?",('["criterion"]',req['requirement_id']))
    readiness=client.get(f'/api/v1/requirements/{req["requirement_id"]}/acceptance-report',headers=ADMIN)
    assert readiness.status_code==200,readiness.text
    assert readiness.json()['ready_for_acceptance'] is False
    assert readiness.json()['quality_blockers']
    accepted=client.post(f'/api/v1/requirements/{req["requirement_id"]}/acceptance',headers=ADMIN,json={
        'decision':'APPROVE','verified_criteria':[0],'comment':'acceptance gate test'})
    assert accepted.status_code==409,accepted.text
    assert 'quality_blockers' in accepted.json()['detail']


def test_progress_shortcut_cannot_bypass_review_quality_stage_gate():
    pid, _, _, tid = setup_project_task()
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json={
        'required_artifact_types':[],'require_test_report':True,
        'stage_overrides':{'READY':{'min_coverage_percent':80,'require_test_report':True},
                           'REVIEW':{'min_coverage_percent':80,'require_test_report':True}}
    })
    assert configured.status_code==200,configured.text
    blocked=client.post(f'/api/v1/tasks/{tid}/progress',headers=ADMIN,json={'progress':100})
    assert blocked.status_code==409,blocked.text
    assert blocked.json()['detail']['missing_artifact_types']==['test_report']


def test_project_quality_dashboard_is_connected_to_governance_ui():
    from pathlib import Path
    source=Path('web/index.html').read_text(encoding='utf-8')
    assert '/quality-dashboard' in source
    assert 'renderQualityDashboard(qd)' in source
    assert 'qualityDashboardMetrics' in source
    assert 'qualityDashboardTrend' in source


def test_requirement_acceptance_ui_shows_quality_blockers_and_guards_approval():
    from pathlib import Path
    source=Path('web/index.html').read_text(encoding='utf-8')
    assert 'd.quality_blockers' in source
    assert 'd.ready_for_acceptance&&' in source
    assert '质量门禁检查' in source


def test_quality_failure_creates_and_escalates_project_risk_once_per_occurrence():
    pid, owner_id, owner_token, tid = setup_project_task()
    headers={'Authorization':'Bearer '+owner_token}
    payload={'artifact_type':'document','uri':'invalid-uri','metadata':{}}

    first=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json=payload)
    assert first.status_code==200,first.text
    first_body=first.json()
    assert first_body['quality']['status']=='FAIL'
    assert len(first_body['quality_risks'])==1
    assert first_body['quality_risks'][0]['severity']=='LOW'

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.row_factory=sqlite3.Row
    risks=db.execute('SELECT * FROM project_risk_events WHERE project_id=?',(pid,)).fetchall()
    assert len(risks)==1
    assert risks[0]['occurrence_count']==1
    assert risks[0]['status']=='OPEN'
    assert db.execute('SELECT COUNT(*) FROM project_risk_occurrences WHERE risk_id=?',(risks[0]['id'],)).fetchone()[0]==1
    db.close()

    second=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json=payload)
    assert second.status_code==200,second.text
    assert second.json()['quality_risks'][0]['severity']=='MEDIUM'

    third=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json=payload)
    assert third.status_code==200,third.text
    assert third.json()['quality_risks'][0]['severity']=='HIGH'

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    risk=db.execute('SELECT occurrence_count,severity FROM project_risk_events WHERE project_id=?',(pid,)).fetchone()
    assert tuple(risk)==(3,'HIGH')
    assert db.execute('SELECT COUNT(*) FROM project_risk_events WHERE project_id=?',(pid,)).fetchone()[0]==1
    assert db.execute('SELECT COUNT(*) FROM project_risk_occurrences WHERE project_id=?',(pid,)).fetchone()[0]==3
    assert db.execute("SELECT COUNT(*) FROM events WHERE event_type LIKE 'project.quality_risk.%' AND task_id=?",(tid,)).fetchone()[0]==3
    db.close()


def test_quality_dashboard_reads_do_not_create_additional_risk_occurrences():
    pid, owner_id, owner_token, tid = setup_project_task()
    headers={'Authorization':'Bearer '+owner_token}
    submitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json={
        'artifact_type':'document','uri':'bad-uri','metadata':{}})
    assert submitted.status_code==200,submitted.text
    for _ in range(2):
        dashboard=client.get(f'/api/v1/projects/{pid}/quality-dashboard?days=7',headers=headers)
        assert dashboard.status_code==200,dashboard.text
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    assert db.execute('SELECT COUNT(*) FROM project_risk_events WHERE project_id=?',(pid,)).fetchone()[0]==1
    assert db.execute('SELECT COUNT(*) FROM project_risk_occurrences WHERE project_id=?',(pid,)).fetchone()[0]==1
    db.close()


def test_project_quality_risk_list_detail_and_remediation_workflow():
    pid, owner_id, owner_token, tid = setup_project_task()
    headers={'Authorization':'Bearer '+owner_token}
    submitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json={
        'artifact_type':'document','uri':'invalid-uri','metadata':{}})
    assert submitted.status_code==200,submitted.text
    risk_id=submitted.json()['quality_risks'][0]['risk_id']

    listed=client.get(f'/api/v1/projects/{pid}/risks',headers=headers)
    assert listed.status_code==200,listed.text
    assert listed.json()['total']==1
    assert listed.json()['items'][0]['id']==risk_id

    detail=client.get(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=headers)
    assert detail.status_code==200,detail.text
    assert len(detail.json()['occurrences'])==1
    assert any(x['event_type']=='project.quality_risk.created' for x in detail.json()['audit_events'])

    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'Quality Risk Manager'}).json()
    added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'})
    assert added.status_code==200,added.text
    manager_headers={'Authorization':'Bearer '+manager['token']}
    updated=client.patch(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=manager_headers,json={
        'assignee_member_id':manager['id'],'due_at':'2026-12-01T10:00:00+00:00',
        'status':'IN_PROGRESS','resolution_note':'正在整改'})
    assert updated.status_code==200,updated.text
    assert updated.json()['risk']['assignee_member_id']==manager['id']
    assert updated.json()['risk']['status']=='IN_PROGRESS'
    assert updated.json()['risk']['due_at']=='2026-12-01T10:00:00+00:00'

    resolved=client.patch(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=manager_headers,json={
        'status':'RESOLVED','resolution_note':'已修复并重新提交'})
    assert resolved.status_code==200,resolved.text
    assert resolved.json()['risk']['status']=='RESOLVED'
    assert resolved.json()['risk']['resolved_at']

    invalid=client.patch(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=manager_headers,json={
        'status':'DISMISSED','resolution_note':''})
    assert invalid.status_code==422


def test_project_quality_risk_api_enforces_project_scope_and_manager_permissions():
    pid, owner_id, owner_token, tid = setup_project_task()
    other_pid, _, other_token, _ = setup_project_task()
    headers={'Authorization':'Bearer '+owner_token}
    submitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json={
        'artifact_type':'document','uri':'bad-uri','metadata':{}})
    assert submitted.status_code==200,submitted.text
    risk_id=submitted.json()['quality_risks'][0]['risk_id']
    outsider={'Authorization':'Bearer '+other_token}
    assert client.get(f'/api/v1/projects/{pid}/risks',headers=outsider).status_code==403
    assert client.get(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=outsider).status_code==403
    assert client.patch(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=headers,json={
        'status':'IN_PROGRESS'}).status_code==403


def test_project_quality_risk_ui_is_connected_to_project_governance():
    from pathlib import Path
    source=Path('web/index.html').read_text(encoding='utf-8')
    assert 'qualityRiskList' in source
    assert "'/risks?limit=100'" in source
    assert 'function renderProjectQualityRisks(data)' in source
    assert 'function openProjectQualityRisk(id)' in source
    assert 'function saveProjectQualityRisk(id)' in source
    assert '项目审计时间线' in source
    assert 'qualityRiskResolutionNote' in source

def test_agent_unbind_enforces_project_tenant_boundary():
    from app.agent_identity import ensure_agent_schema
    import uuid
    ensure_agent_schema(main_module.conn)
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
    assert '0046_rc56_schema_meta_rls (head)' in heads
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
    app_db=main_module.conn()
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
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Member Private Grant Agent','description':'Owned by the task assignee'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    assert agent['owner_member_id']==member_id

    # A manager/platform administrator cannot authorize someone else's private Agent.
    manager_attempt=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=ADMIN,json={'agent_id':agent['id']})
    assert manager_attempt.status_code==403,manager_attempt.text

    invalid_scope=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=owner_headers,json={'agent_id':agent['id'],'requested_scope':['project.write']})
    assert invalid_scope.status_code==422,invalid_scope.text
    invalid_expiry=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=owner_headers,json={'agent_id':agent['id'],'expires_in_days':91})
    assert invalid_expiry.status_code==422,invalid_expiry.text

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
    with main_module.conn() as c:
        row=c.execute('SELECT status,revoked_by_member_id,revoke_reason FROM agent_task_grants WHERE id=?',
            (grant['id'],)).fetchone()
        audit=c.execute("""SELECT actor_member_id,payload FROM events
            WHERE event_type='agent.task_grant.revoked' AND task_id=? ORDER BY created_at DESC LIMIT 1""",
            (task_id,)).fetchone()
    assert row['status']=='REVOKED' and row['revoked_by_member_id']==member_id
    assert row['revoke_reason']=='Owner no longer needs Agent execution'
    assert audit['actor_member_id']==member_id
    assert json.loads(audit['payload'])['grant_id']==grant['id']


def test_agent_task_grant_rejects_non_owner_agent_and_multi_assignee_task():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    other=client.post('/api/v1/members',headers=ADMIN,json={'name':'Different Agent Owner'})
    assert other.status_code==200,other.text
    other_headers={'Authorization':'Bearer '+other.json()['token']}
    private_agent=client.post('/api/v1/agents',headers=other_headers,json={
        'name':'Not The Assignee Owner Agent'})
    assert private_agent.status_code==200,private_agent.text
    denied=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':private_agent.json()['agent']['id']})
    assert denied.status_code==403,denied.text

    second=client.post('/api/v1/members',headers=ADMIN,json={'name':'Second Human Assignee'})
    assert second.status_code==200,second.text
    with main_module.conn() as c:
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',
            (task_id,second.json()['id']))
    own_agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Multi Assignee Agent'})
    assert own_agent.status_code==200,own_agent.text
    ambiguous=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':own_agent.json()['agent']['id']})
    assert ambiguous.status_code==409,ambiguous.text


def test_agent_task_grant_owner_can_revoke_after_task_reassignment():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Reassignment Revocation Agent'})
    assert agent.status_code==200,agent.text
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert grant.status_code==200,grant.text
    new_assignee=client.post('/api/v1/members',headers=ADMIN,json={'name':'Replacement Assignee'})
    assert new_assignee.status_code==200,new_assignee.text
    with main_module.conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,new_assignee.json()['id']))
    revoked=client.delete(f"/api/v1/agent-grants/{grant.json()['id']}",headers=owner_headers)
    assert revoked.status_code==200,revoked.text
    assert revoked.json()['status']=='REVOKED'


def test_disabling_agent_revokes_owner_authorized_task_grants():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=headers,json={'name':'Disable Revokes Grant'})
    assert agent.status_code==200,agent.text
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert grant.status_code==200,grant.text
    disabled=client.patch(f"/api/v1/agents/{agent.json()['agent']['id']}",headers=headers,json={
        'name':agent.json()['agent']['name'],'description':agent.json()['agent']['description'],
        'status':'DISABLED'})
    assert disabled.status_code==200,disabled.text
    with main_module.conn() as c:
        row=c.execute('SELECT status,revoked_by_member_id,revoke_reason FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
    assert row['status']=='REVOKED'
    assert row['revoked_by_member_id']==member_id
    assert row['revoke_reason']=='Agent identity disabled'



def test_agent_disable_revokes_accepted_collaboration_grants_without_revival():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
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
    with main_module.conn() as c:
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


def test_agent_grant_inbox_and_accept_without_project_binding():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Grant Inbox Agent','description':'No project binding required'})
    assert agent.status_code==200,agent.text
    agent_body=agent.json()
    agent_headers={'Authorization':'Bearer '+agent_body['token']}
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent_body['agent']['id'],'requested_scope':['task.read','task.progress.report']})
    assert grant.status_code==200,grant.text
    grant_id=grant.json()['id']

    # The new inbox is driven by AgentTaskGrant and must not require project binding.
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
    with main_module.conn() as c:
        row=c.execute('SELECT status,accepted_at FROM agent_task_grants WHERE id=?',(grant_id,)).fetchone()
        audit=c.execute("""SELECT payload FROM events WHERE event_type='agent.task_grant.accepted'
            AND task_id=? ORDER BY created_at DESC LIMIT 1""",(task_id,)).fetchone()
    assert row['status']=='ACCEPTED' and row['accepted_at']
    assert json.loads(audit['payload'])['agent_id']==agent_body['agent']['id']


def test_agent_grant_accept_rechecks_current_assignee_and_expiry():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Grant Revalidation Agent'})
    assert agent.status_code==200,agent.text
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}
    first=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert first.status_code==200,first.text
    replacement=client.post('/api/v1/members',headers=ADMIN,json={'name':'Changed Task Assignee'})
    assert replacement.status_code==200,replacement.text
    with main_module.conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,replacement.json()['id']))
    rejected=client.post(f"/api/v1/agent-grants/{first.json()['id']}/accept",headers=agent_headers)
    assert rejected.status_code==409,rejected.text

    # Reassign to the original owner, then expire the second grant before acceptance.
    with main_module.conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,member_id))
        c.execute("UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=? WHERE id=?",
            (main_module.now(),main_module.now(),first.json()['id']))
    second=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert second.status_code==200,second.text
    with main_module.conn() as c:
        c.execute("""UPDATE agent_task_grants
            SET created_at='2000-01-01T00:00:00+00:00',
                expires_at='2000-01-02T00:00:00+00:00' WHERE id=?""",
            (second.json()['id'],))
    expired=client.post(f"/api/v1/agent-grants/{second.json()['id']}/accept",headers=agent_headers)
    assert expired.status_code==409,expired.text
    inbox=client.get('/api/v1/agents/me/grants',headers=agent_headers)
    assert all(x['grant_id']!=second.json()['id'] for x in inbox.json()['items'])


def test_agent_task_grant_guard_controls_task_read_progress_and_blocked_without_binding():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Scoped Execution Agent'})
    assert agent.status_code==200,agent.text
    agent_id=agent.json()['agent']['id']
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}

    # A legacy assignment/binding is not sufficient: only an accepted owner-issued grant works.
    no_grant=client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers)
    assert no_grant.status_code==403,no_grant.text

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
    second=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,json={
        'agent_id':agent_id,'requested_scope':['task.read','task.blocked.report']})
    assert second.status_code==200,second.text
    assert client.post(f"/api/v1/agent-grants/{second.json()['id']}/accept",
        headers=agent_headers).status_code==200
    blocked=client.post(f'/api/v1/tasks/{task_id}/blocked',headers=agent_headers,json={
        'reason':'External dependency unavailable'})
    assert blocked.status_code==200,blocked.text
    with main_module.conn() as c:
        row=c.execute('SELECT status FROM tasks WHERE id=?',(task_id,)).fetchone()
        events=c.execute("""SELECT COUNT(*) n FROM events
            WHERE task_id=? AND event_type='task.blocked'""",(task_id,)).fetchone()
    assert row['status']=='BLOCKED' and events['n']==1


def test_agent_task_grant_guard_rejects_reassignment_and_expiry():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Grant Guard Revalidation'})
    assert agent.status_code==200,agent.text
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,json={
        'agent_id':agent.json()['agent']['id'],'requested_scope':['task.read','task.progress.report']})
    assert grant.status_code==200,grant.text
    assert client.post(f"/api/v1/agent-grants/{grant.json()['id']}/accept",
        headers=agent_headers).status_code==200

    replacement=client.post('/api/v1/members',headers=ADMIN,json={'name':'Guard Reassignment Target'})
    assert replacement.status_code==200,replacement.text
    with main_module.conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,replacement.json()['id']))
    denied=client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers)
    assert denied.status_code==403,denied.text
    denied_write=client.post(f'/api/v1/tasks/{task_id}/progress',headers=agent_headers,json={'progress':50})
    assert denied_write.status_code==403,denied_write.text

def test_agent_task_execution_policy_controls_team_grant_cardinality():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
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

    first=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[0]['id']})
    assert first.status_code==200,first.text
    denied=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[1]['id']})
    assert denied.status_code==409,denied.text

    updated=client.put(f'/api/v1/tasks/{task_id}/agent-execution-policy',headers=owner_headers,
        json={'allow_multiple_agents':True,'max_agents':2})
    assert updated.status_code==200,updated.text
    assert updated.json()['allow_multiple_agents'] is True
    assert updated.json()['max_agents']==2

    second=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[1]['id']})
    assert second.status_code==200,second.text
    capped=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[2]['id']})
    assert capped.status_code==409,capped.text

    unlimited=client.put(f'/api/v1/tasks/{task_id}/agent-execution-policy',headers=owner_headers,
        json={'allow_multiple_agents':True,'max_agents':None})
    assert unlimited.status_code==200,unlimited.text
    assert unlimited.json()['max_agents'] is None
    third=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[2]['id']})
    assert third.status_code==200,third.text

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

    with main_module.conn() as c:
        policy_row=c.execute('SELECT responsible_member_id,allow_multiple_agents,max_agents,policy_version '
            'FROM agent_task_execution_policies WHERE task_id=?',(task_id,)).fetchone()
        grants=c.execute("SELECT COUNT(*) AS n FROM agent_task_grants "
            "WHERE task_id=? AND status IN ('AUTHORIZED','ACCEPTED')",(task_id,)).fetchone()
    assert policy_row['responsible_member_id']==member_id
    assert policy_row['allow_multiple_agents']==1 and policy_row['max_agents'] is None
    assert policy_row['policy_version']==3
    assert grants['n']==3

def test_agent_disable_and_token_revocation_revoke_active_task_grants():
    pid,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=headers,json={'name':'Lifecycle Disabled Agent'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':agent['id']})
    assert grant.status_code==200,grant.text

    disabled=client.patch(f"/api/v1/agents/{agent['id']}",headers=headers,json={
        'name':'Lifecycle Disabled Agent','description':'','status':'DISABLED'})
    assert disabled.status_code==200,disabled.text
    with main_module.conn() as c:
        row=c.execute('SELECT status,revoke_reason,revoked_by_member_id FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
    assert row['status']=='REVOKED'
    assert row['revoke_reason']=='Agent identity disabled'
    assert row['revoked_by_member_id']==member_id

    created2=client.post('/api/v1/agents',headers=headers,json={'name':'Lifecycle Token Agent'})
    assert created2.status_code==200,created2.text
    agent2=created2.json()['agent']
    grant2=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':agent2['id']})
    assert grant2.status_code==200,grant2.text
    revoked=client.post(f"/api/v1/agents/{agent2['id']}/tokens/revoke",headers=headers)
    assert revoked.status_code==200,revoked.text
    assert revoked.json()['revoked_grant_count']==1
    with main_module.conn() as c:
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
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':created.json()['agent']['id']})
    assert grant.status_code==200,grant.text

    with main_module.conn() as c:
        main_module.begin_serialized_write(c)
        main_module._lock_agent_policy_task(c,task_id)
        count=main_module._close_task_agent_grants(c,task_id,'DONE',member_id)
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
    grant2=client.post(f'/api/v1/tasks/{task2}/agent-grants',headers=headers,
        json={'agent_id':created2.json()['agent']['id']})
    assert grant2.status_code==200,grant2.text
    with main_module.conn() as c:
        main_module.begin_serialized_write(c)
        main_module._lock_agent_policy_task(c,task2)
        count2=main_module._close_task_agent_grants(c,task2,'CANCELLED',member_id)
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

    with main_module.conn() as c:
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
    with main_module.conn() as c:
        task_grants=c.execute("SELECT COUNT(*) AS n FROM agent_task_grants WHERE task_id=? "
            "AND status IN ('AUTHORIZED','ACCEPTED')",(task_id,)).fetchone()
    assert task_grants['n']<=1



def test_task_collaboration_session_owner_grant_and_agent_acceptance_lifecycle():
    pid, member_id, token, task_id = setup_project_task()
    headers = {"Authorization": "Bearer " + token}

    session_response = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers
    )
    assert session_response.status_code == 200, session_response.text
    session = session_response.json()
    assert session["status"] == "OPEN"
    assert session["responsible_member_id"] == member_id

    repeated = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == session["id"]

    created = client.post(
        "/api/v1/agents", headers=headers,
        json={"name": "Collaboration Owner Agent"},
    )
    assert created.status_code == 200, created.text
    agent = created.json()["agent"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}

    execution_grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants", headers=headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"]},
    )
    assert execution_grant.status_code == 200, execution_grant.text

    paused = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "PAUSED"},
    )
    assert paused.status_code == 200, paused.text
    blocked = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=headers,
        json={"agent_id": agent["id"]},
    )
    assert blocked.status_code == 409, blocked.text

    reopened = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "OPEN", "title": "Task collaboration"},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["title"] == "Task collaboration"

    collaboration_grant = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=headers,
        json={
            "agent_id": agent["id"],
            "scopes": ["session.read", "session.message.send"],
            "resource_scope": {"resource_ids": ["artifact-1"]},
            "expires_in_days": 7,
        },
    )
    assert collaboration_grant.status_code == 200, collaboration_grant.text
    grant = collaboration_grant.json()
    assert grant["owner_member_id"] == member_id
    assert grant["resource_scope"] == {"resource_ids": ["artifact-1"]}

    inbox = client.get("/api/v1/agents/me/collaboration-grants", headers=agent_headers)
    assert inbox.status_code == 200, inbox.text
    assert [item["grant_id"] for item in inbox.json()["items"]] == [grant["id"]]

    accepted = client.post(
        f"/api/v1/collaboration-grants/{grant['id']}/accept", headers=agent_headers
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "ACCEPTED"

    agent_session_write = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=agent_headers,
        json={"status": "CLOSED"},
    )
    assert agent_session_write.status_code == 403, agent_session_write.text

    revoked = client.request(
        "DELETE", f"/api/v1/collaboration-grants/{grant['id']}",
        headers=headers, json={"reason": "Owner ended collaboration"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "REVOKED"

    closed = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "CLOSED"},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["closed_at"]
    cannot_reopen = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "OPEN"},
    )
    assert cannot_reopen.status_code == 409, cannot_reopen.text

    cannot_join_closed = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=headers,
        json={"agent_id": agent["id"]},
    )
    assert cannot_join_closed.status_code == 409, cannot_join_closed.text

    # Closing the collaboration Session must not revoke the independent execution Grant.
    grants = client.get(f"/api/v1/tasks/{task_id}/agent-grants", headers=headers)
    assert grants.status_code == 200, grants.text
    execution = next(item for item in grants.json()["items"]
                     if item["id"] == execution_grant.json()["id"])
    assert execution["status"] == "AUTHORIZED"

    with main_module.conn() as c:
        sessions = c.execute(
            "SELECT COUNT(*) AS n FROM agent_collaboration_sessions WHERE task_id=?",
            (task_id,),
        ).fetchone()
        audit = c.execute(
            """SELECT COUNT(*) AS n FROM events
               WHERE task_id=? AND event_type LIKE 'agent.collaboration_%'""",
            (task_id,),
        ).fetchone()
    assert sessions["n"] == 1
    assert audit["n"] >= 3



def test_collaboration_grant_owner_revoke_invalidates_all_agent_access_and_is_audited():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN, json={"name": "Different Grant Owner"})
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}
    created = client.post("/api/v1/agents", headers=owner_headers, json={"name": "Revocation Lifecycle Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers, json={
        "agent_id": agent_id, "scopes": ["session.read", "session.message.send", "session.proposal.create"],
        "resource_scope": {"resource_ids": ["artifact-1"]}, "expires_in_days": 12})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept", headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    listed = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers)
    assert listed.status_code == 200, listed.text
    item = next(x for x in listed.json()["items"] if x["id"] == grant_id)
    assert item["effective_status"] == "ACCEPTED" and item["owner_member_id"] == owner_id
    assert set(item["scopes"]) == {"session.read", "session.message.send", "session.proposal.create"}
    assert item["resource_scope"] == {"resource_ids": ["artifact-1"]} and item["expires_at"]
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages", headers=agent_headers,
        json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "before revoke"}).status_code == 200
    denied = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}", headers=other_headers, json={"reason": "not my Agent"})
    assert denied.status_code == 403, denied.text
    revoked = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}", headers=owner_headers, json={"reason": "Owner withdrew authorization"})
    assert revoked.status_code == 200 and revoked.json()["status"] == "REVOKED", revoked.text
    assert revoked.json()["revoked_by_member_id"] == owner_id
    assert client.get(f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}", headers=agent_headers).status_code == 403
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages", headers=agent_headers,
        json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "after revoke"}).status_code == 403
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals", headers=agent_headers,
        json={"grant_id": grant_id, "proposal_type": "HELP_REQUEST", "payload": {"summary": "after revoke"}}).status_code == 403
    assert client.delete(f"/api/v1/collaboration-grants/{grant_id}", headers=owner_headers).status_code == 409
    after = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers).json()
    revoked_item = next(x for x in after["items"] if x["id"] == grant_id)
    assert revoked_item["effective_status"] == "REVOKED" and revoked_item["revoked_at"]
    with sqlite3.connect(os.environ["DAEP_DB_PATH"]) as db:
        events = db.execute("SELECT event_type,payload FROM events WHERE event_type=?", ("agent.collaboration_grant.revoked",)).fetchall()
    assert any(json.loads(payload).get("grant_id") == grant_id and
        json.loads(payload).get("reason") == "Owner withdrew authorization" for _, payload in events)

def test_collaboration_grant_expiry_materializes_and_owner_inbox_isolated_from_task_roster():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    observer = client.post("/api/v1/members", headers=ADMIN, json={"name": "Task Observer"})
    assert observer.status_code == 200, observer.text
    observer_id, observer_token = observer.json()["id"], observer.json()["token"]
    observer_headers = {"Authorization": "Bearer " + observer_token}
    added = client.post(f"/api/v1/projects/{pid}/members", headers=ADMIN,
        json={"member_id": observer_id, "role": "member"})
    assert added.status_code == 200, added.text
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Owner Inbox Agent"})
    assert created.status_code == 200, created.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": created.json()["agent"]["id"],
        "scopes": ["session.read"], "expires_in_days": 30})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    owner_list = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants",
                            headers=owner_headers)
    assert owner_list.status_code == 200, owner_list.text
    assert owner_list.json()["visibility"] == "TASK_WIDE"
    assert any(x["id"] == grant_id for x in owner_list.json()["items"])

    observer_list = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants",
                               headers=observer_headers)
    assert observer_list.status_code == 200, observer_list.text
    assert observer_list.json()["visibility"] == "OWNER_ONLY"
    assert observer_list.json()["items"] == []

    inbox = client.get("/api/v1/members/me/collaboration-grants", headers=owner_headers)
    assert inbox.status_code == 200, inbox.text
    inbox_item = next(x for x in inbox.json()["items"] if x["grant_id"] == grant_id)
    assert inbox_item["agent_name"] == "Owner Inbox Agent"
    assert inbox_item["effective_status"] == "AUTHORIZED"
    assert inbox_item["task_title"] == "Implement API"
    assert client.get("/api/v1/members/me/collaboration-grants",
                      headers=observer_headers).json()["items"] == []

    expired_created_at = "1999-12-31T23:59:59+00:00"
    expired_at = "2000-01-01T00:00:00+00:00"
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  (expired_created_at, expired_at, grant_id))
    expired_inbox = client.get("/api/v1/members/me/collaboration-grants",
                               headers=owner_headers)
    assert expired_inbox.status_code == 200, expired_inbox.text
    expired_item = next(x for x in expired_inbox.json()["items"] if x["grant_id"] == grant_id)
    assert expired_item["effective_status"] == "EXPIRED"
    with main_module.conn() as c:
        stored = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                           (grant_id,)).fetchone()
        audit = c.execute("SELECT payload FROM events WHERE event_type=?",
                          ("agent.collaboration_grant.expired",)).fetchall()
    assert stored["status"] == "EXPIRED"
    assert any(json.loads(row["payload"]).get("grant_id") == grant_id for row in audit)


def test_collaboration_grant_renewal_reauthorization_and_owner_audit_filters():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN, json={"name": "Other Grant Owner"})
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Renewable Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    created_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id, "scopes": ["session.read"],
        "resource_scope": {"resource_ids": ["artifact-1"]}, "expires_in_days": 5})
    assert created_grant.status_code == 200, created_grant.text
    grant_id = created_grant.json()["id"]

    denied = client.post(f"/api/v1/collaboration-grants/{grant_id}/renew",
        headers=other_headers, json={"expires_in_days": 45})
    assert denied.status_code == 403, denied.text
    renewed = client.post(f"/api/v1/collaboration-grants/{grant_id}/renew",
        headers=owner_headers, json={"expires_in_days": 45})
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["id"] == grant_id
    assert renewed.json()["status"] == "AUTHORIZED"
    assert renewed.json()["expires_at"] > renewed.json()["previous_expires_at"]

    audit = client.get("/api/v1/members/me/collaboration-grant-audit",
        headers=owner_headers, params={"agent_id": agent_id, "task_id": task_id,
        "status": "RENEWED", "limit": 20})
    assert audit.status_code == 200, audit.text
    assert len(audit.json()["items"]) == 1
    assert audit.json()["items"][0]["payload"]["grant_id"] == grant_id
    assert audit.json()["items"][0]["event_type"] == "agent.collaboration_grant.renewed"
    assert client.get("/api/v1/members/me/collaboration-grant-audit",
        headers=other_headers, params={"owner_member_id": owner_id}).status_code == 403
    assert client.get("/api/v1/members/me/collaboration-grant-audit",
        headers=owner_headers, params={"status": "UNKNOWN"}).status_code == 422

    revoked = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}",
        headers=owner_headers, json={"reason": "renewal lifecycle test"})
    assert revoked.status_code == 200, revoked.text
    cannot_restore = client.post(f"/api/v1/collaboration-grants/{grant_id}/renew",
        headers=owner_headers, json={"expires_in_days": 30})
    assert cannot_restore.status_code == 409, cannot_restore.text

    replacement = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id, "scopes": ["session.read"],
        "resource_scope": {"resource_ids": ["artifact-1"]}, "expires_in_days": 30})
    assert replacement.status_code == 200, replacement.text
    assert replacement.json()["id"] != grant_id
    with main_module.conn() as c:
        old = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (grant_id,)).fetchone()
        new = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (replacement.json()["id"],)).fetchone()
    assert old["status"] == "REVOKED"
    assert new["status"] == "AUTHORIZED"

    expiring_agent = client.post("/api/v1/agents", headers=owner_headers,
                                 json={"name": "Expiring Collaboration Agent"})
    assert expiring_agent.status_code == 200, expiring_agent.text
    expiring_id = expiring_agent.json()["agent"]["id"]
    expiring_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": expiring_id, "scopes": ["session.read"],
        "expires_in_days": 10})
    assert expiring_grant.status_code == 200, expiring_grant.text
    expiring_grant_id = expiring_grant.json()["id"]
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-12-31T00:00:00+00:00", "2000-01-01T00:00:00+00:00", expiring_grant_id))
    expired_renewal = client.post(f"/api/v1/collaboration-grants/{expiring_grant_id}/renew",
        headers=owner_headers, json={"expires_in_days": 30})
    assert expired_renewal.status_code == 200, expired_renewal.text
    assert expired_renewal.json()["status"] == "EXPIRED"
    expired_replacement = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": expiring_id, "scopes": ["session.read"],
        "expires_in_days": 30})
    assert expired_replacement.status_code == 200, expired_replacement.text
    assert expired_replacement.json()["id"] != expiring_grant_id
    with main_module.conn() as c:
        expired = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                            (expiring_grant_id,)).fetchone()
    assert expired["status"] == "EXPIRED"


def test_collaboration_session_pause_close_history_and_owner_boundaries():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN,
                        json={"name": "Non Responsible Collaborator"})
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}

    agent = client.post("/api/v1/agents", headers=owner_headers,
                        json={"name": "Session Lifecycle Agent"})
    assert agent.status_code == 200, agent.text
    agent_id = agent.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + agent.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read", "session.message.send", "session.proposal.create"]})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]
    assert client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                       headers=agent_headers).status_code == 200

    # Non-responsible Members cannot change Session governance or decide
    # proposals owned by a different Agent Owner.
    denied_session = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=other_headers, json={"status": "PAUSED"})
    assert denied_session.status_code in (403, 409), denied_session.text
    proposal = client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals",
        headers=agent_headers, json={"grant_id": grant_id,
        "proposal_type": "HELP_REQUEST", "payload": {"summary": "owner-only decision"}})
    assert proposal.status_code == 200, proposal.text
    denied_decision = client.post(
        f"/api/v1/collaboration-proposals/{proposal.json()['id']}/decision",
        headers=other_headers, json={"decision": "ACCEPTED"})
    assert denied_decision.status_code == 403, denied_decision.text

    agent_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "before pause"})
    assert agent_message.status_code == 200, agent_message.text
    member_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=owner_headers, json={"content": "member history"})
    assert member_message.status_code == 200, member_message.text

    paused = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "PAUSED"})
    assert paused.status_code == 200, paused.text
    history_url = f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}"
    assert client.get(history_url, headers=agent_headers).status_code == 200
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "paused send"}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals",
        headers=agent_headers, json={"grant_id": grant_id, "proposal_type": "HELP_REQUEST",
        "payload": {"summary": "paused proposal"}}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id}).status_code == 409

    resumed = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "OPEN"})
    assert resumed.status_code == 200, resumed.text
    closed = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "CLOSED"})
    assert closed.status_code == 200, closed.text
    assert closed.json()["closed_at"]
    # Closed Sessions retain readable history but reject every new collaboration write.
    history = client.get(history_url, headers=agent_headers)
    assert history.status_code == 200, history.text
    assert {item["content"] for item in history.json()["items"]} >= {"before pause", "member history"}
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "closed send"}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=owner_headers, json={"content": "closed member send"}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals",
        headers=agent_headers, json={"grant_id": grant_id, "proposal_type": "HELP_REQUEST",
        "payload": {"summary": "closed proposal"}}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id}).status_code == 409
    assert client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "OPEN"}).status_code == 409

    # Session closure is independent of the Agent Task Execution Grant lifecycle.
    assert client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                      headers=owner_headers).json()["status"] == "CLOSED"



def test_agent_collaboration_messages_enforce_grants_scopes_resources_and_session_state():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Message Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers)
    assert session.status_code == 200, session.text
    grant_response = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read", "session.message.send"],
        "resource_scope": {"resource_ids": ["artifact-1"]}})
    assert grant_response.status_code == 200, grant_response.text
    grant_id = grant_response.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept", headers=agent_headers)
    assert accepted.status_code == 200, accepted.text

    missing_resource = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "outside scope"})
    assert missing_resource.status_code == 403, missing_resource.text
    wrong_resource = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-2", "content": "outside"})
    assert wrong_resource.status_code == 403, wrong_resource.text
    agent_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-1",
        "content": "Agent progress update", "author_type": "MEMBER", "author_member_id": owner_id})
    assert agent_message.status_code == 200, agent_message.text
    assert agent_message.json()["author_type"] == "AGENT"
    assert agent_message.json()["author_member_id"] is None
    assert agent_message.json()["author_agent_id"] == agent_id
    assert agent_message.json()["agent_owner_member_id"] == owner_id
    assert agent_message.json()["collaboration_grant_id"] == grant_id

    member_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=owner_headers, json={"content": "Human response"})
    assert member_message.status_code == 200, member_message.text
    assert member_message.json()["author_type"] == "MEMBER"
    assert member_message.json()["author_member_id"] == owner_id
    assert member_message.json()["author_agent_id"] is None
    history_url = f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}"
    history = client.get(history_url, headers=agent_headers)
    assert history.status_code == 200, history.text
    assert len(history.json()["items"]) == 2
    assert {item["author_type"] for item in history.json()["items"]} == {"AGENT", "MEMBER"}

    paused = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
                          headers=owner_headers, json={"status": "PAUSED"})
    assert paused.status_code == 200, paused.text
    assert client.get(history_url, headers=agent_headers).status_code == 200
    blocked_send = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "blocked"})
    assert blocked_send.status_code == 409, blocked_send.text
    closed = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
                          headers=owner_headers, json={"status": "CLOSED"})
    assert closed.status_code == 200, closed.text
    assert client.get(history_url, headers=agent_headers).status_code == 200
    blocked_closed = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "closed"})
    assert blocked_closed.status_code == 409, blocked_closed.text
    revoked = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}",
                             headers=owner_headers, json={"reason": "End message access"})
    assert revoked.status_code == 200, revoked.text
    denied = client.get(history_url, headers=agent_headers)
    assert denied.status_code == 403, denied.text

    with main_module.conn() as c:
        rows = c.execute("""SELECT author_type,author_member_id,author_agent_id,
            agent_owner_member_id,collaboration_grant_id FROM agent_collaboration_messages
            WHERE task_id=? ORDER BY created_at,id""", (task_id,)).fetchall()
        audit = c.execute("""SELECT COUNT(*) AS n FROM events WHERE task_id=?
            AND event_type='agent.collaboration_message.created'""", (task_id,)).fetchone()
    assert len(rows) == 2
    assert audit["n"] == 2
    agent_row = next(row for row in rows if row["author_type"] == "AGENT")
    assert agent_row["author_member_id"] is None
    assert agent_row["agent_owner_member_id"] == owner_id
    assert agent_row["collaboration_grant_id"] == grant_id



def test_agent_collaboration_message_send_requires_message_scope():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Read Only Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": created.json()["agent"]["id"],
        "scopes": ["session.read"]})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    denied = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "read-only agent"})
    assert denied.status_code == 403, denied.text

def test_agent_collaboration_grant_cannot_be_authorized_by_non_owner():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post(
        "/api/v1/members", headers=ADMIN, json={"name": "Different Agent Owner"}
    )
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}

    created = client.post(
        "/api/v1/agents", headers=owner_headers, json={"name": "Private Agent"}
    )
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]

    # A different Member cannot manage the Task Session or authorize another
    # Member's private Agent on that Task.
    session = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers
    )
    assert session.status_code == 200, session.text
    denied = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=other_headers,
        json={"agent_id": agent_id},
    )
    assert denied.status_code == 403, denied.text


def test_agent_collaboration_message_access_rejects_unaccepted_wrong_agent_and_expired_grants():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    first = client.post("/api/v1/agents", headers=owner_headers,
                        json={"name": "Grant-bound Collaboration Agent"})
    second = client.post("/api/v1/agents", headers=owner_headers,
                         json={"name": "Different Collaboration Agent"})
    assert first.status_code == second.status_code == 200
    agent_headers = {"Authorization": "Bearer " + first.json()["token"]}
    other_agent_headers = {"Authorization": "Bearer " + second.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant_response = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": first.json()["agent"]["id"],
              "scopes": ["session.read", "session.message.send"]})
    assert grant_response.status_code == 200, grant_response.text
    grant_id = grant_response.json()["id"]
    history_url = f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}"
    message_url = f"/api/v1/tasks/{task_id}/collaboration-messages"

    # An invitation is not usable until the addressed Agent explicitly accepts it.
    assert client.get(history_url, headers=agent_headers).status_code == 403
    assert client.post(message_url, headers=agent_headers,
                       json={"grant_id": grant_id, "content": "not accepted"}).status_code == 403

    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text

    # A different Agent cannot borrow the accepted Agent's grant identifier.
    assert client.get(history_url, headers=other_agent_headers).status_code == 404
    assert client.post(message_url, headers=other_agent_headers,
                       json={"grant_id": grant_id, "content": "wrong agent"}).status_code == 404

    # Expiration is enforced on every read and write, not only by inbox display.
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", grant_id))
    assert client.get(history_url, headers=agent_headers).status_code == 403
    assert client.post(message_url, headers=agent_headers,
                       json={"grant_id": grant_id, "content": "expired"}).status_code == 403



def test_expired_collaboration_grant_accept_and_revoke_attempts_commit_expiration():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    agent = client.post("/api/v1/agents", headers=owner_headers,
                        json={"name": "Expired Grant Lifecycle Agent"})
    assert agent.status_code == 200, agent.text
    agent_headers = {"Authorization": "Bearer " + agent.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text

    # An Agent acceptance attempt against an expired invitation must commit EXPIRED
    # before returning the expected conflict response.
    accept_grant = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": agent.json()["agent"]["id"], "scopes": ["session.read"]})
    assert accept_grant.status_code == 200, accept_grant.text
    accept_id = accept_grant.json()["id"]
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", accept_id))
    accepted = client.post(f"/api/v1/collaboration-grants/{accept_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 409, accepted.text
    with main_module.conn() as c:
        row = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (accept_id,)).fetchone()
        expired_events = c.execute(
            "SELECT COUNT(*) FROM events WHERE event_type='agent.collaboration_grant.expired' AND payload LIKE ?",
            (f'%{accept_id}%',)).fetchone()[0]
    assert row["status"] == "EXPIRED"
    assert expired_events == 1

    # The Owner revoke path has the same commit-before-conflict requirement.
    revoke_grant = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": agent.json()["agent"]["id"], "scopes": ["session.read"]})
    assert revoke_grant.status_code == 200, revoke_grant.text
    revoke_id = revoke_grant.json()["id"]
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", revoke_id))
    revoked = client.delete(f"/api/v1/collaboration-grants/{revoke_id}",
                            headers=owner_headers)
    assert revoked.status_code == 409, revoked.text
    with main_module.conn() as c:
        row = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (revoke_id,)).fetchone()
        expired_events = c.execute(
            "SELECT COUNT(*) FROM events WHERE event_type='agent.collaboration_grant.expired' AND payload LIKE ?",
            (f'%{revoke_id}%',)).fetchone()[0]
    assert row["status"] == "EXPIRED"
    assert expired_events == 1


def test_agent_collaboration_message_access_rejects_owner_relationship_drift():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN,
                        json={"name": "Replacement Agent Owner"})
    assert other.status_code == 200, other.text
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Owner-bound Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant_response = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": agent_id, "scopes": ["session.read"]})
    assert grant_response.status_code == 200, grant_response.text
    grant_id = grant_response.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text

    # Simulate an inconsistent ownership relationship; the API must fail closed.
    with main_module.conn() as c:
        c.execute("UPDATE agents SET owner_member_id=? WHERE id=?",
                  (other.json()["id"], agent_id))
    denied = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}",
        headers=agent_headers)
    assert denied.status_code == 403, denied.text


def test_agent_mcp_collaboration_tools_round_trip_through_rest_api(monkeypatch):
    import importlib
    import json as json_module
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text

    primary = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "MCP Collaboration Agent"})
    readonly = client.post("/api/v1/agents", headers=owner_headers,
                           json={"name": "MCP Read Only Agent"})
    assert primary.status_code == readonly.status_code == 200
    primary_token = primary.json()["token"]
    readonly_token = readonly.json()["token"]

    primary_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={
            "agent_id": primary.json()["agent"]["id"],
            "scopes": ["session.read", "session.message.send"],
            "resource_scope": {"resource_ids": ["artifact-1"]},
        })
    readonly_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={
            "agent_id": readonly.json()["agent"]["id"],
            "scopes": ["session.read"],
        })
    assert primary_grant.status_code == readonly_grant.status_code == 200
    primary_grant_id = primary_grant.json()["id"]
    readonly_grant_id = readonly_grant.json()["id"]

    class RestBridgeHandler(BaseHTTPRequestHandler):
        def _forward(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            payload = json_module.loads(raw) if raw else None
            headers = {}
            if self.headers.get("Authorization"):
                headers["Authorization"] = self.headers["Authorization"]
            response = client.request(self.command, self.path, headers=headers, json=payload)
            body = response.content
            self.send_response(response.status_code)
            self.send_header("Content-Type", response.headers.get("content-type", "application/json"))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._forward()

        def do_POST(self):
            self._forward()

        def log_message(self, *args):
            pass

    bridge = HTTPServer(("127.0.0.1", 0), RestBridgeHandler)
    thread = threading.Thread(target=bridge.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("DAEP_API_URL", f"http://127.0.0.1:{bridge.server_port}")
        monkeypatch.setenv("DAEP_AGENT_TOKEN", primary_token)
        monkeypatch.delenv("DAEP_MEMBER_TOKEN", raising=False)
        import daep_mcp.server as mcp_server
        mcp_server = importlib.reload(mcp_server)

        inbox = mcp_server.list_my_agent_collaboration_grants()
        assert any(item["grant_id"] == primary_grant_id for item in inbox["items"])
        accepted = mcp_server.accept_agent_collaboration_grant(primary_grant_id)
        assert accepted["status"] == "ACCEPTED"

        # Resource-scoped grants reject out-of-scope sends at the REST boundary.
        try:
            mcp_server.send_task_collaboration_message(
                task_id, primary_grant_id, "outside resource", "artifact-2")
            raise AssertionError("out-of-scope MCP message unexpectedly succeeded")
        except RuntimeError as exc:
            assert "403" in str(exc)

        sent = mcp_server.send_task_collaboration_message(
            task_id, primary_grant_id, "MCP Agent message", "artifact-1")
        assert sent["author_type"] == "AGENT"
        assert sent["author_agent_id"] == primary.json()["agent"]["id"]
        assert sent["collaboration_grant_id"] == primary_grant_id
        history = mcp_server.get_task_collaboration_messages(task_id, primary_grant_id)
        assert any(item["id"] == sent["id"] for item in history["items"])

        # A read-only grant can accept and read but cannot send.
        mcp_server.TOKEN = readonly_token
        accepted_readonly = mcp_server.accept_agent_collaboration_grant(readonly_grant_id)
        assert accepted_readonly["status"] == "ACCEPTED"
        readonly_history = mcp_server.get_task_collaboration_messages(task_id, readonly_grant_id)
        assert any(item["id"] == sent["id"] for item in readonly_history["items"])
        try:
            mcp_server.send_task_collaboration_message(
                task_id, readonly_grant_id, "read only cannot send")
            raise AssertionError("read-only MCP message unexpectedly succeeded")
        except RuntimeError as exc:
            assert "403" in str(exc)

        # Session state is enforced by REST on every MCP request.
        paused = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
                              headers=owner_headers, json={"status": "PAUSED"})
        assert paused.status_code == 200, paused.text

        # Keep the read-only Agent identity for its historical read, then
        # restore the primary Agent identity before testing its send denial.
        mcp_server.TOKEN = readonly_token
        assert mcp_server.get_task_collaboration_messages(task_id, readonly_grant_id)["items"]
        mcp_server.TOKEN = primary_token
        try:
            mcp_server.send_task_collaboration_message(
                task_id, primary_grant_id, "paused session", "artifact-1")
            raise AssertionError("paused Session unexpectedly accepted a message")
        except RuntimeError as exc:
            assert "409" in str(exc)
    finally:
        bridge.shutdown()
        thread.join(timeout=2)
        bridge.server_close()


def test_agent_token_allowlist_includes_collaboration_proposal_read_and_create_only():
    from daep_mcp.server import _agent_path_allowed
    assert _agent_path_allowed('GET','/api/v1/tasks/task-1/collaboration-proposals')
    assert _agent_path_allowed('POST','/api/v1/tasks/task-1/collaboration-proposals')
    assert not _agent_path_allowed('POST','/api/v1/collaboration-proposals/p-1/decision')
    assert not _agent_path_allowed('POST','/api/v1/collaboration-proposals/p-1/withdraw')


def test_collaboration_grant_notifications_read_state_and_worker_reminders():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Notification Lifecycle Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read", "session.message.send"], "expires_in_days": 30})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    pending = client.get("/api/v1/me/notifications", headers=owner_headers,
                         params={"status": "PENDING"})
    assert pending.status_code == 200, pending.text
    created_notice = [x for x in pending.json()["items"]
                      if x["message_type"] == "AGENT_COLLABORATION_GRANT"
                      and x["title"] == "Agent 协作授权已创建"]
    assert len(created_notice) == 1
    assert pending.json()["unread_count"] >= 1

    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    all_items = client.get("/api/v1/me/notifications", headers=owner_headers,
                           params={"status": "ALL"})
    assert all_items.status_code == 200, all_items.text
    accepted_notice = [x for x in all_items.json()["items"]
                       if x["title"] == "Agent 已接受协作授权"]
    assert len(accepted_notice) == 1

    notice_id = accepted_notice[0]["id"]
    acked = client.post(f"/api/v1/messages/{notice_id}/ack", headers=owner_headers,
                        json={"status": "ACKNOWLEDGED"})
    assert acked.status_code == 200, acked.text
    read_items = client.get("/api/v1/me/notifications", headers=owner_headers,
                            params={"status": "ACKNOWLEDGED"})
    assert read_items.status_code == 200, read_items.text
    assert any(x["id"] == notice_id for x in read_items.json()["items"])
    assert not any(x["id"] == notice_id for x in client.get(
        "/api/v1/me/notifications", headers=owner_headers,
        params={"status": "PENDING"}).json()["items"])

    with main_module.conn() as c:
        reminder_expiry = (datetime.now(timezone.utc) + __import__("datetime").timedelta(days=2)).isoformat()
        c.execute("UPDATE agent_collaboration_grants SET expires_at=? WHERE id=?",
                  (reminder_expiry, grant_id))
    denied = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                         headers=owner_headers, json={})
    assert denied.status_code == 401, denied.text
    first = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                        headers=WORKER, json={})
    assert first.status_code == 200, first.text
    assert first.json()["reminders_dispatched"] == 1
    assert first.json()["dispatched"] >= 1
    second = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                         headers=WORKER, json={})
    assert second.status_code == 200, second.text
    assert second.json()["dispatched"] == 0
    reminders = client.get("/api/v1/me/notifications", headers=owner_headers,
                           params={"status": "PENDING"})
    reminder_items = [x for x in reminders.json()["items"]
                      if x["message_type"] == "AGENT_COLLABORATION_GRANT_REMINDER"]
    assert len(reminder_items) == 1
    assert "不会自动续期" in reminder_items[0]["content"]
    with main_module.conn() as c:
        reminder_events = c.execute(
            "SELECT COUNT(*) n FROM events WHERE event_type='agent.collaboration_grant.reminder_sent' AND task_id=?",
            (task_id,)).fetchone()["n"]
        outbox_count = c.execute(
            "SELECT COUNT(*) n FROM outbox WHERE event_type='message.created' AND payload LIKE ?",
            ('%AGENT_COLLABORATION_GRANT_REMINDER%',)).fetchone()["n"]
    assert reminder_events == 1
    assert outbox_count >= 1

    # The same worker cycle also materializes already-expired Grants and notifies their Owner.
    second_agent = client.post("/api/v1/agents", headers=owner_headers,
                               json={"name": "Expired Grant Notification Agent"})
    assert second_agent.status_code == 200, second_agent.text
    second_id = second_agent.json()["agent"]["id"]
    second_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": second_id, "scopes": ["session.read"],
        "expires_in_days": 10})
    assert second_grant.status_code == 200, second_grant.text
    expired_id = second_grant.json()["id"]
    expired_created = (datetime.now(timezone.utc) - __import__("datetime").timedelta(days=3)).isoformat()
    expired_at = (datetime.now(timezone.utc) - __import__("datetime").timedelta(minutes=1)).isoformat()
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  (expired_created, expired_at, expired_id))
    swept = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                        headers=WORKER, json={})
    assert swept.status_code == 200, swept.text
    assert swept.json()["expired_dispatched"] >= 1
    with main_module.conn() as c:
        expired_status = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                                   (expired_id,)).fetchone()["status"]
    assert expired_status == "EXPIRED"
    expired_notices = client.get("/api/v1/me/notifications", headers=owner_headers,
                                 params={"status": "PENDING"})
    assert any(x["title"] == "Agent 协作授权已过期"
               and "Expired Grant Notification Agent" in x["content"] for x in expired_notices.json()["items"])

    invalid_filter = client.get("/api/v1/me/notifications", headers=owner_headers,
                                params={"status": "UNREAD"})
    assert invalid_filter.status_code == 422



def test_disabling_expiry_reminders_does_not_disable_grant_expiration():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Reminder Preference Boundary Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read"], "expires_in_days": 30})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    preferences = client.put("/api/v1/me/notification-preferences",
        headers=owner_headers, json={
            "collaboration_grant_events": True,
            "collaboration_expiry_reminders": False,
            "reminder_days": [7, 3, 1],
        })
    assert preferences.status_code == 200, preferences.text

    # Reminder suppression must not affect the authorization lifecycle.
    soon = (datetime.now(timezone.utc) + __import__("datetime").timedelta(days=2)).isoformat()
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET expires_at=? WHERE id=?",
                  (soon, grant_id))
    reminder_run = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                               headers=WORKER, json={})
    assert reminder_run.status_code == 200, reminder_run.text
    assert reminder_run.json()["reminders_dispatched"] == 0
    with main_module.conn() as c:
        state = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                          (grant_id,)).fetchone()["status"]
    assert state in ("AUTHORIZED", "ACCEPTED")

    # Even with reminders disabled, an actually expired grant is still expired.
    past = (datetime.now(timezone.utc) - __import__("datetime").timedelta(minutes=1)).isoformat()
    created_before_expiry = (datetime.now(timezone.utc) - __import__("datetime").timedelta(days=3)).isoformat()
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  (created_before_expiry, past, grant_id))
    expiry_run = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                             headers=WORKER, json={})
    assert expiry_run.status_code == 200, expiry_run.text
    assert expiry_run.json()["expired_dispatched"] == 1
    with main_module.conn() as c:
        state = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                          (grant_id,)).fetchone()["status"]
    assert state == "EXPIRED"

    # The preference suppresses reminders, not expiry lifecycle notices.
    notices = client.get("/api/v1/me/notifications", headers=owner_headers,
                         params={"status": "ALL"})
    assert notices.status_code == 200, notices.text
    assert not any(x["message_type"] == "AGENT_COLLABORATION_GRANT_REMINDER"
                   for x in notices.json()["items"])
    assert any(x["title"] == "Agent 协作授权已过期"
               for x in notices.json()["items"])



def test_member_notification_delivery_view_correlates_outbox_and_inbox_ack():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {'Authorization': f'Bearer {owner_token}'}
    with main_module.conn() as c:
        message_id = main_module.enqueue_member_notification(
            c, owner_id, 'tenant-default', task_id, pid,
            'AGENT_COLLABORATION_GRANT', 'Delivery observability test',
            'A notification used to verify outbox and inbox correlation.',
            'NORMAL', 'test-notification-delivery-observability:' + task_id)
    assert message_id

    pending = client.get('/api/v1/me/notification-delivery',
                         headers=owner_headers, params={'status':'PENDING'})
    assert pending.status_code == 200, pending.text
    item = next(x for x in pending.json()['items'] if x['id'] == message_id)
    assert item['delivery_status'] == 'PENDING'
    assert item['delivery']['event_type'] == 'message.created'
    assert item['delivery']['attempts'] == 0

    # A terminal broker failure remains visible to the owning Member without
    # exposing operator-only replay controls or lease credentials.
    with main_module.conn() as c:
        c.execute("UPDATE outbox SET status='DEAD',attempts=8,last_error=? "
                  "WHERE event_type='message.created' AND payload LIKE ?",
                  ('broker permanently unavailable', '%' + message_id + '%'))
    dead = client.get('/api/v1/me/notification-delivery',
                      headers=owner_headers, params={'status':'PENDING'})
    assert dead.status_code == 200, dead.text
    dead_item = next(x for x in dead.json()['items'] if x['id'] == message_id)
    assert dead_item['delivery_status'] == 'DEAD'
    assert dead_item['delivery']['attempts'] == 8
    assert dead_item['delivery']['last_error'] == 'broker permanently unavailable'
    assert 'lease_owner' not in dead_item['delivery']
    assert 'lease_token' not in dead_item['delivery']

    with main_module.conn() as c:
        c.execute("UPDATE outbox SET status='SENT',sent_at=?,last_error=NULL WHERE id IN "
                  "(SELECT id FROM outbox WHERE payload LIKE ?)",
                  (main_module.now(), '%' + message_id + '%'))
    ack = client.post(f'/api/v1/messages/{message_id}/ack',
                      headers=owner_headers, json={'status':'ACKNOWLEDGED'})
    assert ack.status_code == 200, ack.text

    acknowledged = client.get('/api/v1/me/notification-delivery',
                              headers=owner_headers, params={'status':'ACKNOWLEDGED'})
    assert acknowledged.status_code == 200, acknowledged.text
    item = next(x for x in acknowledged.json()['items'] if x['id'] == message_id)
    assert item['status'] == 'ACKNOWLEDGED'
    assert item['delivery_status'] == 'SENT'
    assert item['acked_at']
    assert item['delivery']['sent_at']

    audit = client.get('/api/v1/me/notification-audit',
                       headers=owner_headers, params={'task_id':task_id})
    assert audit.status_code == 200, audit.text
    assert any(x['event_type'] == 'notification.queued'
               and x['payload'].get('message_id') == message_id
               for x in audit.json()['items'])

    agent_denied = client.get('/api/v1/me/notification-delivery',
                              headers={'Authorization':'Bearer invalid-agent-token'})
    assert agent_denied.status_code == 401


def test_member_notification_preferences_defaults_validation_and_scope():
    project_id, owner_id, owner_token, task_id = setup_project_task()
    headers = {'Authorization': f'Bearer {owner_token}'}

    defaults = client.get('/api/v1/me/notification-preferences', headers=headers)
    assert defaults.status_code == 200, defaults.text
    assert defaults.json()['member_id'] == owner_id
    assert defaults.json()['collaboration_grant_events'] is True
    assert defaults.json()['collaboration_expiry_reminders'] is True
    assert defaults.json()['reminder_days'] == [7, 3, 1]

    updated = client.put('/api/v1/me/notification-preferences', headers=headers, json={
        'collaboration_grant_events': False,
        'collaboration_expiry_reminders': True,
        'reminder_days': [3, 1],
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()['collaboration_grant_events'] is False
    assert updated.json()['collaboration_expiry_reminders'] is True
    assert updated.json()['reminder_days'] == [3, 1]

    invalid = client.put('/api/v1/me/notification-preferences', headers=headers, json={
        'collaboration_grant_events': 'false',
        'collaboration_expiry_reminders': True,
        'reminder_days': [2],
    })
    assert invalid.status_code == 422, invalid.text

    persisted = client.get('/api/v1/me/notification-preferences', headers=headers)
    assert persisted.json()['reminder_days'] == [3, 1]
    assert persisted.json()['collaboration_grant_events'] is False

    # Disabling grant-event notifications suppresses only the notification;
    # it does not alter the underlying collaboration grant lifecycle.
    with main_module.conn() as c:
        suppressed = main_module.enqueue_member_notification(
            c, owner_id, 'tenant-default', task_id, project_id,
            'AGENT_COLLABORATION_GRANT', 'Suppressed preference test',
            'This message must not enter the inbox or outbox.',
            'NORMAL', 'preference-disabled:' + task_id)
    assert suppressed is None

    denied = client.get('/api/v1/me/notification-preferences',
                        headers={'Authorization': 'Bearer invalid-agent-token'})
    assert denied.status_code == 401, denied.text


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

    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        event_row = db.execute(
            "SELECT event_type,actor_member_id FROM events WHERE event_type='project.created' "
            "AND json_extract(payload,'$.project_id')=?",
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
    with main_module.conn() as db:
        db.execute("UPDATE project_members SET role='manager' WHERE project_id=? AND member_id=?",
                   (pid,owner_id))

    before_count = None
    with main_module.conn() as db:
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

    with main_module.conn() as db:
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
    with main_module.conn() as db:
        assert db.execute(
            'SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',
            (pid,target_id),
        ).fetchone() is None


def test_agent_token_cannot_impersonate_owner_on_member_and_governance_apis():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)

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

    # A project binding is not a substitute for a Task Execution Grant.
    assert client.get(f'/api/v1/tasks/{tid}/events',headers=agent_headers).status_code==403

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
    role_request=client.post(f'/api/v1/projects/{pid}/role-change-requests',headers=owner_headers,json={
        'member_id':target.json()['id'],'new_role':'reviewer','reason':'Require a formal reviewer role'})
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
    with main_module.conn() as db:
        owner_row=db.execute('SELECT name,username,token_status FROM members WHERE id=?',
            (owner.json()['id'],)).fetchone()
        approval=db.execute('SELECT status,decided_by FROM project_approvals WHERE id=?',
            (approval_id,)).fetchone()
    assert owner_row['name']=='Agent Owner Identity Boundary'
    assert owner_row['token_status']=='ACTIVE'
    assert approval['status']=='PENDING'
    assert approval['decided_by'] is None

    with main_module.conn() as db:
        db.execute("UPDATE projects SET status='CLOSED' WHERE id=?",(pid,))
    assert client.post(f'/api/v1/projects/{pid}/reopen',headers=agent_headers,json={
        'reason':'Agent must not reopen a closed project'}).status_code==403
    with main_module.conn() as db:
        assert db.execute('SELECT status FROM projects WHERE id=?',(pid,)).fetchone()['status']=='CLOSED'


def test_worker_credential_cannot_alias_member_or_agent_tokens(monkeypatch):
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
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
    with main_module.conn() as c:
        row=c.execute('SELECT status FROM agent_task_grants WHERE id=?',(grant_id,)).fetchone()
    assert row['status']=='REVOKED'
 in agent_scope_migration
    agent_identity_scope_migration=(root/'alembic/versions/0051_rc61_agent_identity_scope.py').read_text()
    assert '0051_rc61_agent_identity_scope' in agent_identity_scope_migration
    for trigger in (
        'daep_agent_identity_scope_guard',
        'daep_agent_token_scope_guard',
        'daep_agent_project_binding_scope_guard',
        'daep_agent_task_assignment_scope_guard',
    ):
        assert trigger in agent_identity_scope_migration
    assert "b.status = 'ACTIVE'" in agent_identity_scope_migration
    assert 'GRANT EXECUTE ON FUNCTION public.daep_validate_agent_task_assignment_scope() TO daep_runtime' in agent_identity_scope_migration
    assert 'SECURITY DEFINER' not in agent_identity_scope_migration
    assert "current_user = 'daep_privileged_login' OR status = 'ACTIVE'" in metadata_migration
    assert 'CREATE POLICY daep_tenants_insert ON tenants' in metadata_migration
    assert 'CREATE POLICY daep_tenants_update ON tenants' in metadata_migration
    assert 'CREATE POLICY daep_tenants_delete ON tenants' in metadata_migration
    agent_auth_migration=(root/'alembic/versions/0035_rc45_agent_auth_lookup.py').read_text()
    assert 'daep_authenticate_agent_token' in agent_auth_migration
    assert 'SECURITY DEFINER' in agent_auth_migration
    assert 'daep_authenticator' in agent_auth_migration
    migration=(root/'alembic/versions/0010_rc8_postgres_rls.py').read_text()
    assert 'FORCE ROW LEVEL SECURITY' in migration
    assert 'app.tenant_id' in migration
    assert 'WITH CHECK' in migration
    artifact_migration=(root/'alembic/versions/0032_rc42_artifact_versions.py').read_text()
    assert 'FORCE ROW LEVEL SECURITY' in artifact_migration
    assert 'UNIQUE(task_id, version_number)' in artifact_migration
    assert 'daep_artifact_versions_tenant' in artifact_migration
    risk_migration=(root/'alembic/versions/0034_rc44_quality_risk_events.py').read_text()
    assert 'project_risk_events' in risk_migration
    assert 'project_risk_occurrences' in risk_migration
    assert 'FORCE ROW LEVEL SECURITY' in risk_migration
    assert 'daep_{table}_tenant' in risk_migration
    assert 'project_risk_events' in risk_migration and 'project_risk_occurrences' in risk_migration


def test_rc8_messages_have_explicit_tenant_ownership():
    import sqlite3, app.main as module
    with module.conn() as c:
        cols={r['name'] for r in c.execute('PRAGMA table_info(messages)').fetchall()}
    assert 'tenant_id' in cols

def test_rc8_git_webhook_requires_tenant_for_unscoped_events():
    import app.main as module
    old=module.os.environ.get('DAEP_GIT_WEBHOOK_SECRET')
    module.os.environ['DAEP_GIT_WEBHOOK_SECRET']='git-secret-rc8'
    try:
        missing=client.post('/api/v1/integrations/git/webhook',headers={'X-DAEP-Webhook-Secret':'git-secret-rc8'},json={'event_type':'push','commit_sha':'abc'})
        assert missing.status_code==422
        tenant=client.post('/api/v1/tenants',headers=ADMIN,json={'name':'Git Tenant'}).json()['id']
        accepted=client.post('/api/v1/integrations/git/webhook',headers={'X-DAEP-Webhook-Secret':'git-secret-rc8','X-DAEP-Tenant-ID':tenant},json={'event_type':'push','commit_sha':'abc'})
        assert accepted.status_code==200 and accepted.json()['tenant_id']==tenant
    finally:
        if old is None: module.os.environ.pop('DAEP_GIT_WEBHOOK_SECRET',None)
        else: module.os.environ['DAEP_GIT_WEBHOOK_SECRET']=old


def test_dead_letter_operator_replay_is_audited_and_admin_only():
    import sqlite3
    _,mid,_,tid=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Dead letter','content':'recover me'})
    assert sent.status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    outbox_id=db.execute("SELECT id FROM outbox WHERE json_extract(payload,'$.message_id')=?",(sent.json()['id'],)).fetchone()[0]
    db.execute("UPDATE outbox SET status='DEAD',attempts=8,last_error='gateway unavailable' WHERE id=?",(outbox_id,))
    db.commit(); db.close()
    _,_,member_token,_=setup_project_task()
    member_headers={'Authorization':f'Bearer {member_token}'}
    assert client.get('/api/v1/admin/outbox/dead',headers=member_headers).status_code==403
    listing=client.get('/api/v1/admin/outbox/dead',headers=ADMIN)
    assert listing.status_code==200 and any(x['id']==outbox_id for x in listing.json()['items'])
    missing_reason=client.post(f'/api/v1/admin/outbox/{outbox_id}/replay',headers=ADMIN,json={})
    assert missing_reason.status_code==422
    replay=client.post(f'/api/v1/admin/outbox/{outbox_id}/replay',headers=ADMIN,json={'reason':'Broker credentials rotated'})
    assert replay.status_code==200 and replay.json()['status']=='PENDING'
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    row=db.execute("SELECT status,attempts,lease_token,last_error FROM outbox WHERE id=?",(outbox_id,)).fetchone()
    audit=db.execute("SELECT payload FROM events WHERE event_type='outbox.dead.replayed' ORDER BY created_at DESC LIMIT 1").fetchone()
    db.close()
    assert row==('PENDING',0,None,None)
    assert json.loads(audit[0])['reason']=='Broker credentials rotated'
    duplicate=client.post(f'/api/v1/admin/outbox/{outbox_id}/replay',headers=ADMIN,json={'reason':'duplicate'})
    assert duplicate.status_code==409


def test_websocket_can_resume_from_client_cursor():
    _,mid,token,tid=setup_project_task()
    first=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Cursor one','content':'one'}).json()
    second=client.post('/api/v1/messages',headers=ADMIN,json={'recipient_member_id':mid,'task_id':tid,'title':'Cursor two','content':'two'}).json()
    headers={'Authorization':f'Bearer {token}'}
    inbox=client.get('/api/v1/me/notifications',headers=headers).json()
    seqs={x['id']:x['seq'] for x in inbox['items']}
    with client.websocket_connect(f"/ws/v1?token={token}&after={seqs[first['id']]}") as ws:
        connected=ws.receive_json()
        assert connected['type']=='connected' and connected['cursor']==seqs[first['id']]
        event=ws.receive_json()
        assert event['type']=='notification' and event['message']['id']==second['id']


def test_project_agent_registry_is_member_scoped_and_discoverable():
    pid,_,member_token,_=setup_project_task()
    headers={'Authorization':f'Bearer {member_token}'}
    registered=client.post(f'/api/v1/projects/{pid}/agents/register',headers=headers,json={
        'agent_name':'local-coder','capabilities':['python','code-review','python'],
        'protocols':['mcp'],'status':'AVAILABLE','metadata':{'host':'workstation-1'}})
    assert registered.status_code==200
    agent=registered.json()
    assert agent['capabilities']==['code-review','python'] and agent['protocols']==['mcp']
    duplicate=client.post(f'/api/v1/projects/{pid}/agents/register',headers=headers,json={
        'agent_name':'local-coder','capabilities':['python','testing'],'protocols':['mcp'],'status':'BUSY'})
    assert duplicate.status_code==200 and duplicate.json()['id']==agent['id']
    found=client.get(f'/api/v1/projects/{pid}/agents?capability=testing&protocol=mcp',headers=headers)
    assert found.status_code==200 and found.json()['count']==1
    assert found.json()['items'][0]['status']=='BUSY'
    heartbeat=client.post(f'/api/v1/projects/{pid}/agents/heartbeat',headers=headers,json={'agent_name':'local-coder','status':'AVAILABLE'})
    assert heartbeat.status_code==200 and heartbeat.json()['status']=='AVAILABLE'
    filtered=client.get(f'/api/v1/projects/{pid}/agents?capability=missing',headers=headers)
    assert filtered.status_code==200 and filtered.json()['count']==0


def test_project_agent_registry_rejects_nonmember_and_invalid_protocol():
    pid,_,member_token,_=setup_project_task()
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Agent outsider'}).json()
    oh={'Authorization':f"Bearer {outsider['token']}"}
    denied=client.post(f'/api/v1/projects/{pid}/agents/register',headers=oh,json={'agent_name':'intruder','protocols':['mcp']})
    assert denied.status_code==403
    mh={'Authorization':f'Bearer {member_token}'}
    invalid=client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'bad-agent','protocols':[]})
    assert invalid.status_code==422
    missing=client.post(f'/api/v1/projects/{pid}/agents/heartbeat',headers=mh,json={'agent_name':'not-registered'})
    assert missing.status_code==404

def test_rc14_task_delegation_accept_reject_and_audit():
    pid,requester_id,requester_token,tid=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Delegation Recipient'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    registered=client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'local-coder','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'})
    assert registered.status_code==200
    qh={'Authorization':'Bearer '+requester_token}
    offered=client.post(f'/api/v1/tasks/{tid}/delegations',headers=qh,json={
        'recipient_member_id':recipient['id'],'agent_name':'local-coder','reason':'Implement the API client'})
    assert offered.status_code==200 and offered.json()['status']=='PENDING'
    inbox=client.get('/api/v1/me/notifications',headers=rh).json()['items']
    assert any(x['id']==offered.json()['message_id'] and x['message_type']=='TASK_DELEGATION' for x in inbox)
    accepted=client.post(f"/api/v1/delegations/{offered.json()['id']}/respond",headers=rh,json={'decision':'ACCEPT'})
    assert accepted.status_code==200 and accepted.json()['status']=='ACCEPTED'
    detail=client.get(f'/api/v1/tasks/{tid}',headers=qh).json()
    assert any(x['id']==recipient['id'] for x in detail['assignees'])
    history=client.get(f'/api/v1/tasks/{tid}/delegations',headers=qh).json()
    assert history[0]['status']=='ACCEPTED'
    events=client.get(f'/api/v1/tasks/{tid}/events',headers=qh).json()
    assert any(x['event_type']=='task.delegation.offered' for x in events)
    assert any(x['event_type']=='task.delegation.accepted' for x in events)
    rejected_offer=client.post(f'/api/v1/tasks/{tid}/delegations',headers=qh,json={
        'recipient_member_id':recipient['id'],'agent_name':'local-coder','reason':'Second work package'})
    assert rejected_offer.status_code==200
    rejected=client.post(f"/api/v1/delegations/{rejected_offer.json()['id']}/respond",headers=rh,json={'decision':'REJECT'})
    assert rejected.status_code==200 and rejected.json()['status']=='REJECTED'


def test_rc15_work_packages_progress_blockers_and_artifact_aggregation():
    pid,owner_id,owner_token,parent_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Work Package Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'worker-python','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    oh=ADMIN
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=oh,json={
        'title':'Implement API layer','description':'Build and test endpoints',
        'assignee_member_id':recipient['id'],'agent_name':'worker-python'})
    assert created.status_code==200,created.text
    package=created.json()
    inbox=client.get('/api/v1/me/notifications',headers=rh).json()['items']
    assert any(x['id']==package['message_id'] and x['message_type']=='WORK_PACKAGE_ASSIGNED' for x in inbox)
    summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=oh).json()
    assert summary['work_package_count']==1 and summary['progress']==0
    child=package['task_id']
    assert client.post(f'/api/v1/tasks/{child}/progress',headers=rh,json={'progress':40,'note':'API scaffold'}).status_code==200
    summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=oh).json()
    assert summary['progress']==40 and summary['status_counts']['IN_PROGRESS']==1
    assert client.post(f'/api/v1/tasks/{child}/artifacts',headers=rh,json={
        'artifact_type':'git_commit','uri':'https://github.com/example/repo/commit/abc123',
        'commit_sha':'abc123','metadata':{}}).status_code==200
    assert client.post(f'/api/v1/tasks/{child}/blocked',headers=rh,json={'reason':'Waiting for schema'}).status_code==200
    summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=oh).json()
    assert summary['status_counts']['BLOCKED']==1 and summary['blocked_tasks'][0]['id']==child
    assert summary['artifact_count']==1
    parent_detail=client.get(f'/api/v1/tasks/{parent_id}',headers=oh).json()
    assert parent_detail['status']=='BLOCKED'
    resumed=client.post(f'/api/v1/tasks/{child}/progress',headers=rh,json={'progress':60,'note':'Dependency restored'})
    assert resumed.status_code==200
    parent_detail=client.get(f'/api/v1/tasks/{parent_id}',headers=oh).json()
    assert parent_detail['status']=='IN_PROGRESS'
    listed=client.get(f'/api/v1/tasks/{parent_id}/work-packages',headers=oh).json()
    assert listed[0]['agent_name']=='worker-python' and len(listed[0]['artifacts'])==1
    events=client.get(f'/api/v1/tasks/{parent_id}/events',headers=oh).json()
    assert any(e['event_type']=='task.work_package.created' for e in events)

def test_rc15_work_package_rejects_offline_agent_and_cross_project_dependency():
    pid,_,owner_token,parent_id=setup_project_task()
    member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Offline Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':member['id'],'role':'member'}).status_code==200
    h={'Authorization':'Bearer '+member['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=h,json={
        'agent_name':'offline','capabilities':[],'protocols':['mcp'],'status':'OFFLINE'}).status_code==200
    res=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Should fail','assignee_member_id':member['id'],'agent_name':'offline'})
    assert res.status_code==409



def test_rc16_work_package_result_requires_artifact_and_parent_approval_gate():
    pid,_,owner_token,parent_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+owner_token}
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC16 Result Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'result-agent','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Implement feature','assignee_member_id':recipient['id'],'agent_name':'result-agent'})
    assert created.status_code==200
    child=created.json()['task_id']
    no_artifact=client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json={
        'outcome':'COMPLETE','summary':'Implementation finished','idempotency_key':'result-1'})
    assert no_artifact.status_code==409
    artifact=client.post(f'/api/v1/tasks/{child}/artifacts',headers=rh,json={
        'artifact_type':'git_commit','uri':'https://github.com/example/repo/commit/def456',
        'commit_sha':'def4567','metadata':{}})
    assert artifact.status_code==200
    reported=client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json={
        'outcome':'COMPLETE','summary':'Implementation and tests finished','idempotency_key':'result-1'})
    assert reported.status_code==200 and reported.json()['status']=='REVIEW'
    replay=client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json={
        'outcome':'COMPLETE','summary':'Implementation and tests finished','idempotency_key':'result-1'})
    assert replay.status_code==200 and replay.json()['idempotent_replay'] is True
    parent_request_blocked=client.post(f'/api/v1/tasks/{parent_id}/progress',headers=owner_headers,json={'progress':100,'note':'Premature review request'})
    assert parent_request_blocked.status_code==409
    parent_detail=client.get(f'/api/v1/tasks/{parent_id}',headers=ADMIN).json()
    assert parent_detail['status']=='IN_PROGRESS'
    child_approved=client.post(f'/api/v1/tasks/{child}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert child_approved.status_code==200 and child_approved.json()['status']=='DONE'
    parent_detail=client.get(f'/api/v1/tasks/{parent_id}',headers=ADMIN).json()
    assert parent_detail['status']=='IN_PROGRESS' and parent_detail['progress']==90
    assert client.post(f'/api/v1/tasks/{parent_id}/progress',headers=owner_headers,json={'progress':100,'note':'All work packages approved'}).status_code==200
    parent_approved=client.post(f'/api/v1/tasks/{parent_id}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert parent_approved.status_code==200 and parent_approved.json()['status']=='DONE'
    summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=ADMIN).json()
    assert summary['all_done'] is True and summary['artifact_count']==1
    assert summary['artifacts'][0]['commit_sha']=='def4567'


def test_rc16_failed_work_package_becomes_blocked():
    pid,_,_,parent_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC16 Failed Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'failure-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Potential failure','assignee_member_id':recipient['id'],'agent_name':'failure-agent'})
    assert created.status_code==200
    child=created.json()['task_id']
    failed=client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json={
        'outcome':'FAILED','summary':'External dependency unavailable'})
    assert failed.status_code==200 and failed.json()['status']=='BLOCKED'
    detail=client.get(f'/api/v1/tasks/{child}',headers=ADMIN).json()
    assert detail['status']=='BLOCKED'


def test_rc17_stalled_work_package_requires_manager_reassignment_and_notifies_new_agent():
    pid,_,_,parent_id=setup_project_task()
    old_member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stalled Agent'}).json()
    new_member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Replacement Agent'}).json()
    for member,name in ((old_member,'old-agent'),(new_member,'replacement-agent')):
        h={'Authorization':'Bearer '+member['token']}
        assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':member['id'],'role':'member'}).status_code==200
        assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=h,json={
            'agent_name':name,'capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Stalled implementation','assignee_member_id':old_member['id'],'agent_name':'old-agent'})
    assert created.status_code==200
    package_id=created.json()['id']; child=created.json()['task_id']
    # The child task also has an identity-scoped Agent grant. Human takeover
    # must revoke that grant before a replacement member/Agent is notified.
    identity_agent=client.post('/api/v1/agents',headers=ADMIN,json={'name':'Takeover Identity Agent'})
    assert identity_agent.status_code==200,identity_agent.text
    identity_agent_id=identity_agent.json()['agent']['id']
    identity_agent_h={'Authorization':'Bearer '+identity_agent.json()['token']}
    bound=client.post(f'/api/v1/agents/{identity_agent_id}/projects',headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'})
    assert bound.status_code==200,bound.text
    grant=client.post(f'/api/v1/tasks/{child}/agent-assignments',headers=ADMIN,json={'agent_id':identity_agent_id})
    assert grant.status_code==200,grant.text
    assert client.post(f"/api/v1/agent-assignments/{grant.json()['id']}/accept",
        headers=identity_agent_h).status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET updated_at='2000-01-01T00:00:00+00:00' WHERE id=?",(child,))
    db.commit(); db.close()
    premature=client.post(f'/api/v1/work-packages/{package_id}/reassign',headers=ADMIN,json={
        'assignee_member_id':new_member['id'],'agent_name':'replacement-agent','reason':'Not yet reviewed'})
    assert premature.status_code==409
    scanned=client.post(f'/api/v1/projects/{pid}/work-packages/scan-stalled',headers=ADMIN,json={'stale_after_seconds':300})
    assert scanned.status_code==200 and scanned.json()['marked_count']==1
    assert scanned.json()['items'][0]['child_task_id']==child
    repeated=client.post(f'/api/v1/projects/{pid}/work-packages/scan-stalled',headers=ADMIN,json={'stale_after_seconds':300})
    assert repeated.status_code==200 and repeated.json()['marked_count']==0
    # Add identity-scoped grants owned by the old assignee. Reassignment must
    # revoke the old owner's grant, and only the new assignee may take over
    # the execution policy and authorize their own Agent afterward.
    old_headers={'Authorization':'Bearer '+old_member['token']}
    new_headers={'Authorization':'Bearer '+new_member['token']}
    old_identity=client.post('/api/v1/agents',headers=old_headers,json={'name':'Old Assignee Private Agent'})
    assert old_identity.status_code==200,old_identity.text
    old_grant=client.post(f'/api/v1/tasks/{child}/agent-grants',headers=old_headers,
        json={'agent_id':old_identity.json()['agent']['id']})
    assert old_grant.status_code==200,old_grant.text

    reassigned=client.post(f'/api/v1/work-packages/{package_id}/reassign',headers=ADMIN,json={
        'assignee_member_id':new_member['id'],'agent_name':'replacement-agent','reason':'Original Agent has been inactive'})
    assert reassigned.status_code==200 and reassigned.json()['needs_attention'] is False
    assert reassigned.json()['revoked_agent_assignment_count']==1
    with main_module.conn() as c:
        old_identity_grant=c.execute('SELECT status,revoke_reason,revoked_by_member_id FROM agent_task_grants WHERE id=?',
            (old_grant.json()['id'],)).fetchone()
    assert old_identity_grant['status']=='REVOKED'
    assert old_identity_grant['revoke_reason']=='Human task assignee changed'
    assert old_identity_grant['revoked_by_member_id'] is not None

    new_identity=client.post('/api/v1/agents',headers=new_headers,json={'name':'New Assignee Private Agent'})
    assert new_identity.status_code==200,new_identity.text
    takeover=client.put(f'/api/v1/tasks/{child}/agent-execution-policy',headers=new_headers,
        json={'allow_multiple_agents':False,'max_agents':None})
    assert takeover.status_code==200,takeover.text
    assert takeover.json()['responsible_member_id']==new_member['id']
    new_grant=client.post(f'/api/v1/tasks/{child}/agent-grants',headers=new_headers,
        json={'agent_id':new_identity.json()['agent']['id']})
    assert new_grant.status_code==200,new_grant.text
    stale_owner=client.post(f'/api/v1/tasks/{child}/agent-grants',headers=old_headers,
        json={'agent_id':old_identity.json()['agent']['id']})
    assert stale_owner.status_code==403,stale_owner.text
    assert client.post(f'/api/v1/tasks/{child}/progress',headers=identity_agent_h,json={
        'progress':50,'note':'Old Agent after human takeover'}).status_code==403
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    assert db.execute('SELECT status FROM agent_task_assignments WHERE id=?',
        (grant.json()['id'],)).fetchone()[0]=='REVOKED'
    assert db.execute("SELECT 1 FROM events WHERE event_type='task.agent_assignment_revoked' AND payload LIKE ?",
        ('%'+grant.json()['id']+'%',)).fetchone() is not None
    db.close()
    detail=client.get(f'/api/v1/tasks/{child}',headers=ADMIN).json()
    assert any(x['id']==new_member['id'] for x in detail['assignees'])
    assert not any(x['id']==old_member['id'] for x in detail['assignees'])
    inbox=client.get('/api/v1/me/notifications',headers={'Authorization':'Bearer '+new_member['token']}).json()['items']
    assert any(x['message_type']=='WORK_PACKAGE_REASSIGNED' and x['task_id']==child for x in inbox)
    packages=client.get(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN).json()
    row=next(x for x in packages if x['id']==package_id)
    assert row['assignee_member_id']==new_member['id'] and row['needs_attention']==0 and row['stalled_at'] is None
    events=client.get(f'/api/v1/tasks/{parent_id}/events',headers=ADMIN).json()
    assert any(x['event_type']=='task.work_package.stalled' for x in events)
    assert any(x['event_type']=='task.work_package.reassigned' for x in events)


def test_rc18_work_timeline_correlates_assignment_result_and_artifact():
    pid,owner_id,owner_token,parent_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+owner_token}
    member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Timeline Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':member['id'],'role':'member'}).status_code==200
    mh={'Authorization':'Bearer '+member['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'timeline-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Timeline Recipient'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={'agent_name':'recipient-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    prerequisite=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':client.get(f'/api/v1/tasks/{parent_id}',headers=ADMIN).json()['requirement_id'],'title':'Timeline prerequisite','assignee_member_ids':[owner_id]})
    assert prerequisite.status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'Timeline package','assignee_member_id':member['id'],'agent_name':'timeline-agent','dependencies':[prerequisite.json()['id']]})
    assert created.status_code==200
    package=created.json(); child=package['task_id']; cid=package['correlation_id']
    assert cid.startswith('corr_')
    offer=client.post(f'/api/v1/tasks/{parent_id}/delegations',headers=owner_headers,json={'recipient_member_id':recipient['id'],'agent_name':'recipient-agent','reason':'Cross-member review'})
    assert offer.status_code==200
    decision=client.post(f'/api/v1/delegations/{offer.json()["id"]}/respond',headers=rh,json={'decision':'ACCEPT'})
    assert decision.status_code==200 and decision.json()['status']=='ACCEPTED'
    assert client.post(f'/api/v1/tasks/{child}/artifacts',headers=mh,json={'artifact_type':'git_commit','uri':'https://github.com/example/repo/commit/abc123','commit_sha':'abc123','metadata':{}}).status_code==200
    assert client.post(f'/api/v1/tasks/{child}/work-result',headers=mh,json={'outcome':'COMPLETE','summary':'Completed with artifact','idempotency_key':'timeline-result'}).status_code==200
    timeline=client.get(f'/api/v1/tasks/{parent_id}/work-timeline',headers=ADMIN)
    assert timeline.status_code==200
    body=timeline.json()
    assert body['work_packages'][0]['correlation_id']==cid
    assert any(x['kind']=='message' and x['correlation_id']==cid for x in body['items'])
    assert any(x['kind']=='artifact' and x['correlation_id']==cid for x in body['items'])
    assert any(x['kind']=='delegation' and x['stage']=='OFFERED' for x in body['items'])
    assert any(x['kind']=='delegation' and x['stage']=='ACCEPTED' for x in body['items'])
    assert body['delegations'][0]['requester_name']
    assert body['delegations'][0]['recipient_name']=='Timeline Recipient'
    assert any(x['task_id']==child and x['blocked'] for x in body['dependency_edges'])
    reported=next(x for x in body['items'] if x.get('event_type')=='task.work_package.reported')
    assert reported['payload']['correlation_id']==cid



def test_rc26_stage4_work_package_review_reject_and_approve_gate():
    pid,member_id,token,parent_id=setup_project_task()
    mh={'Authorization':'Bearer '+token}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'stage4-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'Reviewable package','description':'stage4','assignee_member_id':member_id,'agent_name':'stage4-agent'})
    assert created.status_code==200
    package=created.json()
    child=package['task_id']
    first_artifact=client.post(f'/api/v1/tasks/{child}/artifacts',headers=mh,json={'artifact_type':'git_commit','uri':'https://example.invalid/commit/stage4','commit_sha':'a4e0004','metadata':{}})
    assert first_artifact.status_code==200,first_artifact.text
    assert client.post(f'/api/v1/tasks/{child}/work-result',headers=mh,json={'outcome':'COMPLETE','summary':'ready','idempotency_key':'stage4-result'}).status_code==200
    rejected=client.post(f'/api/v1/work-packages/{package["id"]}/review',headers=ADMIN,json={
        'decision':'REJECT','comment':'Please address review feedback',
        'artifact_version_id':first_artifact.json()['artifact_version_id']})
    assert rejected.status_code==200 and rejected.json()['status']=='IN_PROGRESS'
    assert rejected.json()['artifact_version_id']==first_artifact.json()['artifact_version_id']
    assert client.get(f'/api/v1/tasks/{child}',headers=ADMIN).json()['status']=='IN_PROGRESS'
    second_artifact=client.post(f'/api/v1/tasks/{child}/artifacts',headers=mh,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/commit/stage4-v2',
        'commit_sha':'a4e0005','metadata':{'resubmission':True}})
    assert second_artifact.status_code==200 and second_artifact.json()['version_number']==2
    assert client.post(f'/api/v1/tasks/{child}/progress',headers=mh,json={'progress':100,'note':'resubmitted'}).status_code==200
    stale_approval=client.post(f'/api/v1/work-packages/{package["id"]}/review',headers=ADMIN,json={
        'decision':'APPROVE','comment':'Must not approve stale evidence',
        'artifact_version_id':first_artifact.json()['artifact_version_id']})
    assert stale_approval.status_code==409,stale_approval.text
    approved=client.post(f'/api/v1/work-packages/{package["id"]}/review',headers=ADMIN,json={
        'decision':'APPROVE','comment':'Accepted',
        'artifact_version_id':second_artifact.json()['artifact_version_id']})
    assert approved.status_code==200 and approved.json()['status']=='DONE'
    assert approved.json()['artifact_version_number']==2
    assert client.get(f'/api/v1/tasks/{child}',headers=ADMIN).json()['status']=='DONE'
    parent_summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=ADMIN)
    assert parent_summary.status_code==200,parent_summary.text
    latest=next(x for x in parent_summary.json()['latest_artifact_versions'] if x['child_task_id']==child)
    assert latest['version_number']==2 and latest['review_status']=='APPROVED'
    assert latest['artifact_version_id']==second_artifact.json()['artifact_version_id']
    assert parent_summary.json()['approved_latest_versions']==1
    with main_module.conn() as c:
        reviewed_versions=c.execute('SELECT version_number,review_status,review_comment FROM artifact_versions WHERE task_id=? ORDER BY version_number',(child,)).fetchall()
    assert [(x['version_number'],x['review_status']) for x in reviewed_versions]==[(1,'REJECTED'),(2,'APPROVED')]
    events=client.get(f'/api/v1/tasks/{child}/events',headers=ADMIN).json()
    package_review=[x for x in events if x['event_type']=='task.work_package.reviewed'][-1]
    review_payload=json.loads(package_review['payload'])
    assert review_payload['artifact_version_id']==second_artifact.json()['artifact_version_id']
    assert review_payload['artifact_version_number']==2
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage4 outsider'}).json()
    forbidden=client.post(f'/api/v1/work-packages/{package["id"]}/review',headers={'Authorization':'Bearer '+outsider['token']},json={'decision':'APPROVE'})
    assert forbidden.status_code==403



def test_rc26_stage5_coordination_center_collects_unclaimed_reviews_and_exceptions():
    pid,member_id,token,parent_id=setup_project_task()
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    req_id=db.execute('SELECT requirement_id FROM tasks WHERE id=?',(parent_id,)).fetchone()[0]
    db.close()
    unclaimed=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':req_id,'title':'Unclaimed follow-up','assignee_member_ids':[]})
    assert unclaimed.status_code==200
    mh={'Authorization':'Bearer '+token}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'coord-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    package=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'Stalled coordination package','assignee_member_id':member_id,'agent_name':'coord-agent'})
    assert package.status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE task_work_packages SET needs_attention=1,risk_state='STALLED',stall_reason='coordination test' WHERE id=?",(package.json()['id'],))
    db.commit();db.close()
    report=client.get(f'/api/v1/projects/{pid}/coordination',headers=ADMIN)
    assert report.status_code==200
    body=report.json()
    assert any(x['task_id']==unclaimed.json()['id'] for x in body['unclaimed_tasks'])
    assert any(x['work_package_id']==package.json()['id'] and x['stall_reason']=='coordination test' for x in body['exception_work_packages'])
    assert body['counts']['unclaimed_tasks']==1
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Coordination outsider'}).json()
    assert client.get(f'/api/v1/projects/{pid}/coordination',headers={'Authorization':'Bearer '+outsider['token']}).status_code==403


def test_rc19_project_health_detects_sla_overdue_and_dependency_blockers():
    pid,member_id,token,parent_id=setup_project_task()
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    req_id=db.execute('SELECT requirement_id FROM tasks WHERE id=?',(parent_id,)).fetchone()[0]
    db.close()
    dep=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':req_id,'title':'External prerequisite','assignee_member_ids':[member_id]})
    assert dep.status_code==200
    mh={'Authorization':'Bearer '+token}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'health-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    overdue=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'SLA package','assignee_member_id':member_id,'agent_name':'health-agent','sla_seconds':300})
    blocked=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'Dependent package','assignee_member_id':member_id,'agent_name':'health-agent','dependencies':[dep.json()['id']]})
    assert overdue.status_code==200 and blocked.status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE task_work_packages SET sla_due_at='2000-01-01T00:00:00+00:00' WHERE id=?",(overdue.json()['id'],))
    db.commit();db.close()
    scan=client.post(f'/api/v1/projects/{pid}/work-packages/scan-health',headers=ADMIN)
    assert scan.status_code==200
    assert scan.json()['risk_counts']['OVERDUE']==1
    assert scan.json()['risk_counts']['BLOCKED_DEPENDENCY']==1
    report=client.get(f'/api/v1/projects/{pid}/work-health',headers=ADMIN)
    assert report.status_code==200
    assert report.json()['at_risk_count']==2 and report.json()['health_score']==0
    assert any(x['blocking_dependencies'] for x in report.json()['items'])
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Health outsider'}).json()
    assert client.get(f'/api/v1/projects/{pid}/work-health',headers={'Authorization':'Bearer '+outsider['token']}).status_code==403


def test_rc20_role_change_requires_independent_owner_approval_and_audit_export():
    pid,member_id,token,parent_id=setup_project_task()
    owner=client.post('/api/v1/members',headers=ADMIN,json={'name':'Second project owner'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':owner['id'],'role':'member'}).status_code==200
    # Promote second member to owner only in the test fixture to exercise independent approval authority.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE project_members SET role='owner' WHERE project_id=? AND member_id=?",(pid,owner['id']))
    db.commit();db.close()
    req=client.post(f'/api/v1/projects/{pid}/role-change-requests',headers=ADMIN,json={'member_id':member_id,'new_role':'manager','reason':'Needs manager permissions'})
    assert req.status_code==200
    approval_id=req.json()['approval_id']
    self_approve=client.post(f'/api/v1/projects/{pid}/approvals/{approval_id}/decision',headers=ADMIN,json={'decision':'APPROVE','reason':'Not allowed'})
    assert self_approve.status_code==403
    owner_h={'Authorization':'Bearer '+owner['token']}
    nonowner=client.post(f'/api/v1/projects/{pid}/approvals/{approval_id}/decision',headers={'Authorization':'Bearer '+token},json={'decision':'APPROVE','reason':'Not an owner'})
    assert nonowner.status_code==403
    approved=client.post(f'/api/v1/projects/{pid}/approvals/{approval_id}/decision',headers=owner_h,json={'decision':'APPROVE','reason':'Approved for project governance'})
    assert approved.status_code==200 and approved.json()['status']=='APPROVED'
    members=client.get(f'/api/v1/projects/{pid}/members',headers=ADMIN).json()
    assert next(x for x in members if x['id']==member_id)['project_role']=='manager'
    third=client.post('/api/v1/members',headers=ADMIN,json={'name':'Third project member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':third['id'],'role':'member'}).status_code==200
    manager_h={'Authorization':'Bearer '+token}
    forbidden_grant=client.post(f'/api/v1/projects/{pid}/members',headers=manager_h,json={'member_id':third['id'],'role':'manager'})
    assert forbidden_grant.status_code==403
    rejected_req=client.post(f'/api/v1/projects/{pid}/role-change-requests',headers=manager_h,json={'member_id':third['id'],'new_role':'reviewer','reason':'Request reviewer access'})
    assert rejected_req.status_code==200
    rejected_id=rejected_req.json()['approval_id']
    rejected=client.post(f'/api/v1/projects/{pid}/approvals/{rejected_id}/decision',headers=owner_h,json={'decision':'REJECT','reason':'Not required at this time'})
    assert rejected.status_code==200 and rejected.json()['status']=='REJECTED'
    audit=client.get(f'/api/v1/projects/{pid}/audit',headers=ADMIN)
    assert audit.status_code==200 and any(x['event_type']=='project.role_change.approved' for x in audit.json()['items'])
    csv=client.get(f'/api/v1/projects/{pid}/audit.csv',headers=ADMIN)
    assert csv.status_code==200 and 'text/csv' in csv.headers['content-type'] and 'project.role_change.approved' in csv.text
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Audit outsider'}).json()
    assert client.get(f'/api/v1/projects/{pid}/audit',headers={'Authorization':'Bearer '+outsider['token']}).status_code==403


def test_rc25_dependency_updates_enforce_project_scope_and_prevent_cycles():
    pid, member_id, member_token, first_id = setup_project_task()
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    req_id=db.execute('SELECT requirement_id FROM tasks WHERE id=?',(first_id,)).fetchone()[0]
    db.close()
    second=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':req_id,'title':'Second task','dependencies':[first_id]})
    assert second.status_code==200
    second_id=second.json()['id']
    listed=client.get(f'/api/v1/projects/{pid}/tasks',headers=ADMIN)
    assert listed.status_code==200
    assert next(x for x in listed.json() if x['id']==second_id)['dependencies']==[first_id]

    cycle=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=ADMIN,json={'dependencies':[second_id]})
    assert cycle.status_code==409 and 'cycle' in cycle.json()['detail'].lower()
    self_link=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=ADMIN,json={'dependencies':[first_id]})
    assert self_link.status_code==400
    duplicate=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=ADMIN,json={'dependencies':[second_id,second_id]})
    assert duplicate.status_code==400

    outsider_role={'Authorization':'Bearer '+member_token}
    forbidden=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=outsider_role,json={'dependencies':[]})
    assert forbidden.status_code==403

    other_project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Separate project'}).json()
    other_req=client.post('/api/v1/requirements',headers=ADMIN,json={'project_id':other_project['id'],'title':'Separate requirement'}).json()
    other_task=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':other_req['id'],'title':'Other project task'}).json()
    cross=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=ADMIN,json={'dependencies':[other_task['id']]})
    assert cross.status_code==400

    saved=client.put(f'/api/v1/tasks/{first_id}/dependencies',headers=ADMIN,json={'dependencies':[]})
    assert saved.status_code==200 and saved.json()['dependencies']==[]
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        event_row=db.execute("SELECT COUNT(*) FROM events WHERE task_id=? AND event_type='task.dependencies.updated'",(first_id,)).fetchone()
    assert event_row[0]==1


def test_rc26_project_delegation_history_is_scoped_and_includes_member_names():
    pid, requester_id, requester_token, task_id = setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Topology Recipient'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':recipient['id'],'role':'member'}).status_code==200
    recipient_headers={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=recipient_headers,json={'agent_name':'topology-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    requester_headers={'Authorization':'Bearer '+requester_token}
    offer=client.post(f'/api/v1/tasks/{task_id}/delegations',headers=requester_headers,json={'recipient_member_id':recipient['id'],'agent_name':'topology-agent','reason':'Topology test'})
    assert offer.status_code==200
    response=client.post(f"/api/v1/delegations/{offer.json()['id']}/respond",headers=recipient_headers,json={'decision':'ACCEPT'})
    assert response.status_code==200
    history=client.get(f'/api/v1/projects/{pid}/delegations',headers=ADMIN)
    assert history.status_code==200
    item=history.json()['items'][0]
    assert item['id']==offer.json()['id']
    assert item['requester_name'] and item['recipient_name']=='Topology Recipient'
    assert item['task_title']=='Implement API'
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Delegation Outsider'}).json()
    assert client.get(f'/api/v1/projects/{pid}/delegations',headers={'Authorization':'Bearer '+outsider['token']}).status_code==403
    limited=client.get(f'/api/v1/projects/{pid}/delegations?limit=0',headers=ADMIN)
    assert limited.status_code==200 and limited.json()['count']==1



def test_rc26_stage2_agent_matching_ranks_capabilities_and_presence_without_assignment():
    pid,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    second=client.post('/api/v1/members',headers=ADMIN,json={'name':'Matching Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':second['id'],'role':'member'}).status_code==200
    second_headers={'Authorization':'Bearer '+second['token']}
    exact=client.post(f'/api/v1/projects/{pid}/agents/register',headers=headers,json={
        'agent_name':'full-match','capabilities':['python','testing'],'protocols':['mcp'],'status':'AVAILABLE'})
    partial=client.post(f'/api/v1/projects/{pid}/agents/register',headers=second_headers,json={
        'agent_name':'partial-match','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'})
    assert exact.status_code==200 and partial.status_code==200
    result=client.get(f'/api/v1/projects/{pid}/agent-matches?required_capabilities=python%2Ctesting&protocol=mcp',headers=headers)
    assert result.status_code==200
    data=result.json()
    assert data['eligible_count']==1 and data['recommendation_only'] is True and data['runtime_controlled'] is False
    assert data['items'][0]['agent_name']=='full-match' and data['items'][0]['eligible'] is True
    partial_item=next(x for x in data['items'] if x['agent_name']=='partial-match')
    assert partial_item['matched_capabilities']==['python']
    assert partial_item['missing_capabilities']==['testing'] and partial_item['eligible'] is False
    before=client.get(f'/api/v1/tasks/{task_id}',headers=headers).json()
    assert [x['id'] for x in before['assignees']]==[member_id]
    after=client.get(f'/api/v1/tasks/{task_id}',headers=headers).json()
    assert [x['id'] for x in after['assignees']]==[member_id]


def test_rc26_stage2_agent_matching_enforces_project_scope_and_input_bounds():
    pid,_,member_token,_=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Matching outsider'}).json()
    denied=client.get(f'/api/v1/projects/{pid}/agent-matches?required_capabilities=python',headers={'Authorization':'Bearer '+outsider['token']})
    assert denied.status_code==403
    too_many=','.join(f'cap{i}' for i in range(51))
    invalid=client.get(f'/api/v1/projects/{pid}/agent-matches',params={'required_capabilities':too_many},headers=headers)
    assert invalid.status_code==422



def test_rc26_stage6_project_decisions_and_governance_snapshot_are_auditable_and_scoped():
    pid,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    created=client.post(f'/api/v1/projects/{pid}/decisions',headers=ADMIN,json={
        'title':'Adopt MCP collaboration','decision':'Use MCP-compatible local Agents',
        'rationale':'Keep runtime ownership with each member','accountable_member_id':member_id,
        'related_task_ids':[task_id]})
    assert created.status_code==200, created.text
    assert created.json()['status']=='RECORDED'
    listed=client.get(f'/api/v1/projects/{pid}/decisions',headers=headers)
    assert listed.status_code==200 and listed.json()['count']==1
    decision=listed.json()['items'][0]
    assert decision['title']=='Adopt MCP collaboration'
    assert decision['accountable_member_id']==member_id
    assert decision['related_task_ids']==[task_id]
    governance=client.get(f'/api/v1/projects/{pid}/governance',headers=headers)
    assert governance.status_code==200
    snapshot=governance.json()
    assert snapshot['task_total']==1 and snapshot['open_tasks']==1
    assert snapshot['completion_gate']=='OPEN'
    assert snapshot['responsibility'][0]['member_id']==member_id
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Governance outsider'}).json()
    outsider_headers={'Authorization':'Bearer '+outsider['token']}
    assert client.get(f'/api/v1/projects/{pid}/governance',headers=outsider_headers).status_code==403
    assert client.get(f'/api/v1/projects/{pid}/decisions',headers=outsider_headers).status_code==403


def test_rc26_stage6_project_decision_rejects_cross_project_task_and_nonmember_owner():
    pid,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    other_pid,_,_,other_task=setup_project_task()
    cross=client.post(f'/api/v1/projects/{pid}/decisions',headers=ADMIN,json={
        'title':'Invalid scope','decision':'Do not accept','accountable_member_id':member_id,'related_task_ids':[other_task]})
    assert cross.status_code==422
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Not a project member'}).json()
    invalid_owner=client.post(f'/api/v1/projects/{pid}/decisions',headers=ADMIN,json={
        'title':'Invalid owner','decision':'Do not accept','accountable_member_id':outsider['id']})
    assert invalid_owner.status_code==422



def test_rc26_stage7_requirement_acceptance_requires_all_criteria_tasks_and_artifacts():
    p=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Acceptance project'}).json()
    pid=p['id']
    m=client.post('/api/v1/members',headers=ADMIN,json={'name':'Acceptance developer'}).json()
    req=client.post('/api/v1/requirements',headers=ADMIN,json={'project_id':pid,'title':'Checkout','acceptance_criteria':['Payment is idempotent','Receipt is downloadable']}).json()
    task=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':req['id'],'title':'Implement checkout','assignee_member_ids':[m['id']]}).json()
    report=client.get(f"/api/v1/requirements/{req['id']}/acceptance-report",headers=ADMIN).json()
    assert report['ready_for_acceptance'] is False and report['task_count']==1
    incomplete=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0,1]})
    assert incomplete.status_code==409
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(task['id'],))
    db.execute("INSERT INTO artifacts(id,task_id,artifact_type,uri,commit_sha,metadata,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)",
        ('art_acceptance',task['id'],'TEST_REPORT','https://example.invalid/report',None,'{}','2026-01-01T00:00:00+00:00','tenant-default'))
    db.execute("INSERT INTO artifact_versions(id,artifact_id,task_id,version_number,actor_type,actor_member_id,tenant_id,review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ('av_acceptance','art_acceptance',task['id'],1,'MEMBER',m['id'],'tenant-default','APPROVED','Evidence reviewed','member-admin','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00'))
    db.commit(); db.close()
    report=client.get(f"/api/v1/requirements/{req['id']}/acceptance-report",headers=ADMIN).json()
    assert report['ready_for_acceptance'] is True and report['missing_delivery_evidence_task_ids']==[]
    partial=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0]})
    assert partial.status_code==409
    accepted=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0,1],'comment':'Evidence checked'})
    assert accepted.status_code==200 and accepted.json()['status']=='ACCEPTED'
    duplicate=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0,1]})
    assert duplicate.status_code==409
    events=client.get(f'/api/v1/projects/{pid}/audit',headers=ADMIN).json()['items']
    assert any(x['event_type']=='requirement.acceptance.approve' and x['payload']['requirement_id']==req['id'] for x in events)


def test_rc26_stage7_requirement_acceptance_is_project_scoped_and_reviewer_only():
    pid,member_id,member_token,_=setup_project_task()
    req=client.post('/api/v1/requirements',headers=ADMIN,json={'project_id':pid,'title':'Scoped requirement','acceptance_criteria':['Works']}).json()
    headers={'Authorization':'Bearer '+member_token}
    denied=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=headers,json={'decision':'REJECT','comment':'Needs changes'})
    assert denied.status_code==403
    report=client.get(f"/api/v1/requirements/{req['id']}/acceptance-report",headers=headers)
    assert report.status_code==200
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Acceptance outsider'}).json()
    denied_report=client.get(f"/api/v1/requirements/{req['id']}/acceptance-report",headers={'Authorization':'Bearer '+outsider['token']})
    assert denied_report.status_code==403





def test_rc26_full_role_delivery_to_project_closure_e2e():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC26 Full Delivery Closure'}).json()
    pid=project['id']
    members=[]
    for name,role,function in (
        ('Product Owner','member','product'),
        ('Developer','member','developer'),
        ('Tester','member','tester'),
        ('Reviewer','reviewer','other'),
        ('Project Manager','manager','other'),
    ):
        created=client.post('/api/v1/members',headers=ADMIN,json={'name':name})
        assert created.status_code==200,created.text
        mid,token=created.json()['id'],created.json()['token']
        added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
            'member_id':mid,'role':role,'work_function':function})
        assert added.status_code==200,added.text
        members.append((name,mid,token))
    identities={x[0]:(x[1],{'Authorization':'Bearer '+x[2]}) for x in members}
    product_id,product_h=identities['Product Owner']
    dev_id,dev_h=identities['Developer']
    tester_id,tester_h=identities['Tester']
    reviewer_id,reviewer_h=identities['Reviewer']
    manager_id,manager_h=identities['Project Manager']

    configured=client.put(f'/api/v1/projects/{pid}/workflow',headers=manager_h,json={
        'enabled':True,'stages':[
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
            {'key':'IMPLEMENT','name':'开发','order':2,'approval_role':'none','sla_seconds':7200},
            {'key':'TEST','name':'测试','order':3,'approval_role':'none','sla_seconds':7200},
            {'key':'REVIEW','name':'审核','order':4,'approval_role':'reviewer','sla_seconds':7200},
            {'key':'DONE','name':'完成','order':5,'approval_role':'none','sla_seconds':None},
        ]})
    assert configured.status_code==200,configured.text
    gate=client.put(f'/api/v1/projects/{pid}/gates/TEST_EVIDENCE',headers=manager_h,json={
        'enabled':True,'required_roles':['tester'],'required_evidence':True,
        'required_all_tasks_done':False,'applies_to':'REVIEW'})
    assert gate.status_code==200,gate.text

    req=client.post('/api/v1/requirements',headers=manager_h,json={
        'project_id':pid,'title':'Checkout delivery','acceptance_criteria':['API works','Regression passes']})
    assert req.status_code==200,req.text
    task_response=client.post('/api/v1/tasks',headers=manager_h,json={
        'requirement_id':req.json()['id'],'title':'Implement and validate checkout',
        'assignee_member_ids':[dev_id,tester_id]})
    assert task_response.status_code==200,task_response.text
    tid=task_response.json()['id']

    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=dev_h,
        json={'target_stage':'IMPLEMENT'}).status_code==200
    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=dev_h,
        json={'target_stage':'TEST'}).status_code==200
    blocked=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=dev_h,
        json={'target_stage':'REVIEW'})
    assert blocked.status_code in (403,409),blocked.text

    evidence=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=tester_h,json={
        'artifact_type':'test_report','uri':'https://example.invalid/full-e2e-report',
        'commit_sha':'full-e2e-test','metadata':{'test_summary':{'total':12,'passed':12,'failed':0}}})
    assert evidence.status_code==200,evidence.text
    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=tester_h,
        json={'target_stage':'REVIEW'}).status_code==200
    approved=client.post(f'/api/v1/tasks/{tid}/review',headers=reviewer_h,json={
        'decision':'APPROVE','comment':'Test evidence verified'})
    assert approved.status_code==200,approved.text
    assert approved.json()['status']=='DONE'

    decision=client.post(f'/api/v1/projects/{pid}/decisions',headers=manager_h,json={
        'title':'Checkout delivery approved','decision':'Release accepted',
        'rationale':'Development and regression evidence verified',
        'accountable_member_id':manager_id,'related_task_ids':[tid]})
    assert decision.status_code==200,decision.text
    report=client.get(f"/api/v1/requirements/{req.json()['id']}/acceptance-report",headers=reviewer_h)
    assert report.status_code==200 and report.json()['ready_for_acceptance'] is True
    accepted=client.post(f"/api/v1/requirements/{req.json()['id']}/acceptance",headers=reviewer_h,json={
        'decision':'APPROVE','verified_criteria':[0,1],'comment':'All acceptance evidence verified'})
    assert accepted.status_code==200,accepted.text
    governance=client.get(f'/api/v1/projects/{pid}/governance',headers=manager_h)
    assert governance.status_code==200 and governance.json()['completed_tasks']==1
    audit=client.get(f'/api/v1/projects/{pid}/audit',headers=manager_h)
    assert audit.status_code==200
    types={x['event_type'] for x in audit.json()['items']}
    assert 'project.workflow.updated' in types
    assert 'project.gate.updated' in types
    assert 'requirement.acceptance.approve' in types

def test_rc26_stage8_two_member_agent_delivery_to_requirement_acceptance_e2e():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC26 Stage 8 E2E'}).json()
    pid=project['id']
    first=client.post('/api/v1/members',headers=ADMIN,json={'name':'Local Agent Member A'}).json()
    second=client.post('/api/v1/members',headers=ADMIN,json={'name':'Local Agent Member B'}).json()
    for member in (first,second):
        added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
            'member_id':member['id'],'role':'member'})
        assert added.status_code==200,added.text
    # Platform administrator acts as the human coordinator for this integration scenario.
    owner_h=ADMIN
    first_h={'Authorization':'Bearer '+first['token']}
    second_h={'Authorization':'Bearer '+second['token']}
    requirement=client.post('/api/v1/requirements',headers=owner_h,json={
        'project_id':pid,'title':'Distributed checkout delivery',
        'acceptance_criteria':['API implementation is delivered','Integration tests are delivered']})
    assert requirement.status_code==200,requirement.text
    parent=client.post('/api/v1/tasks',headers=owner_h,json={
        'requirement_id':requirement.json()['id'],'title':'Deliver distributed checkout'})
    assert parent.status_code==200,parent.text
    parent_id=parent.json()['id']

    for member,agent,capability,headers in (
        (first,'checkout-api-agent','python',first_h),
        (second,'checkout-test-agent','testing',second_h)):
        registered=client.post(f'/api/v1/projects/{pid}/agents/register',headers=headers,json={
            'agent_name':agent,'capabilities':[capability],'protocols':['mcp'],'status':'AVAILABLE'})
        assert registered.status_code==200,registered.text

    api_package=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=owner_h,json={
        'title':'Implement checkout API','description':'Implement idempotent checkout API',
        'assignee_member_id':first['id'],'agent_name':'checkout-api-agent'})
    test_package=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=owner_h,json={
        'title':'Build integration tests','description':'Verify checkout and idempotency',
        'assignee_member_id':second['id'],'agent_name':'checkout-test-agent'})
    assert api_package.status_code==200 and test_package.status_code==200
    api_child=api_package.json()['task_id']
    test_child=test_package.json()['task_id']

    # A message sent between independently authenticated local-Agent members is
    # durably visible to the recipient and can be acknowledged idempotently.
    coordination=client.post('/api/v1/messages',headers=first_h,json={
        'recipient_member_id':second['id'],'task_id':parent_id,
        'title':'API contract ready','content':'Use POST /checkout with Idempotency-Key.'})
    assert coordination.status_code==200,coordination.text
    inbox=client.get('/api/v1/me/notifications',headers=second_h).json()['items']
    assert any(item['id']==coordination.json()['id'] for item in inbox)
    ack=client.post(f"/api/v1/messages/{coordination.json()['id']}/ack",
        headers=second_h,json={'status':'ACKNOWLEDGED'})
    assert ack.status_code==200 and ack.json()['status']=='ACKNOWLEDGED'

    for child,headers,sha,kind in (
        (api_child,first_h,'a9e2601','git_commit'),
        (test_child,second_h,'tests-e2e-commit','test_report')):
        artifact=client.post(f'/api/v1/tasks/{child}/artifacts',headers=headers,json={
            'artifact_type':kind,'uri':f'https://example.invalid/{sha}',
            'commit_sha':sha,'metadata':({'stage':'rc26-stage8','test_summary':{'total':10,'passed':10,'failed':0}} if kind=='test_report' else {'stage':'rc26-stage8'})})
        assert artifact.status_code==200,artifact.text
        result=client.post(f'/api/v1/tasks/{child}/work-result',headers=headers,json={
            'outcome':'COMPLETE','summary':f'Delivered {kind}','idempotency_key':f'{sha}-result'})
        assert result.status_code==200 and result.json()['status']=='REVIEW'

    # The parent cannot request review until every package has passed human review.
    assert client.post(f'/api/v1/tasks/{parent_id}/progress',headers=owner_h,json={
        'progress':100,'note':'Premature parent review request'}).status_code==409
    for child in (api_child,test_child):
        reviewed=client.post(f'/api/v1/tasks/{child}/review',headers=owner_h,json={
            'decision':'APPROVE','comment':'Artifact evidence reviewed'})
        assert reviewed.status_code==200 and reviewed.json()['status']=='DONE'
    assert client.post(f'/api/v1/tasks/{parent_id}/progress',headers=owner_h,json={
        'progress':100,'note':'Both work packages approved'}).status_code==200

    summary=client.get(f'/api/v1/tasks/{parent_id}/work-summary',headers=owner_h).json()
    assert summary['all_done'] is True and summary['work_package_count']==2
    assert summary['artifact_count']==2
    timeline=client.get(f'/api/v1/tasks/{parent_id}/work-timeline',headers=owner_h)
    assert timeline.status_code==200
    trace=timeline.json()
    assert len(trace['work_packages'])==2
    assert {item['artifact']['commit_sha'] for item in trace['items'] if item.get('kind')=='artifact'} >= {'a9e2601','tests-e2e-commit'}

    parent_artifact=client.post(f'/api/v1/tasks/{parent_id}/artifacts',headers=owner_h,json={
        'artifact_type':'delivery_bundle','uri':'https://example.invalid/checkout-delivery',
        'commit_sha':'delivery-e2e-commit','metadata':{'child_artifacts':2}})
    assert parent_artifact.status_code==200,parent_artifact.text
    # The parent timeline must include coordination messages and its own final bundle,
    # not only events/artifacts attached to child work packages.
    complete_timeline=client.get(f'/api/v1/tasks/{parent_id}/work-timeline',headers=owner_h)
    assert complete_timeline.status_code==200
    timeline_items=complete_timeline.json()['items']
    assert any(item.get('kind')=='message' and item.get('message_id')==coordination.json()['id']
               for item in timeline_items)
    assert any(item.get('kind')=='artifact' and item.get('artifact',{}).get('commit_sha')=='delivery-e2e-commit'
               for item in timeline_items)
    closed=client.post(f'/api/v1/tasks/{parent_id}/review',headers=owner_h,json={
        'decision':'APPROVE','comment':'Both member deliveries accepted'})
    assert closed.status_code==200 and closed.json()['status']=='DONE',closed.text

    report=client.get(f"/api/v1/requirements/{requirement.json()['id']}/acceptance-report",
        headers=owner_h)
    assert report.status_code==200 and report.json()['ready_for_acceptance'] is True
    assert report.json()['missing_artifact_version_task_ids']==[]
    assert all(x['latest_artifact_review_status']=='APPROVED' for x in report.json()['tasks'])
    accepted=client.post(f"/api/v1/requirements/{requirement.json()['id']}/acceptance",
        headers=owner_h,json={'decision':'APPROVE','verified_criteria':[0,1],
                              'comment':'Verified both member deliverables and parent bundle'})
    assert accepted.status_code==200 and accepted.json()['status']=='ACCEPTED'
    assert len(accepted.json()['artifact_versions'])==3
    audit=client.get(f'/api/v1/projects/{pid}/audit',headers=owner_h).json()['items']
    acceptance_event=next(x for x in audit if x['event_type']=='requirement.acceptance.approve' and
        x['payload']['requirement_id']==requirement.json()['id'])
    assert len(acceptance_event['payload']['artifact_versions'])==3

def test_rc26_stage7_acceptance_frontend_exposes_report_and_explicit_criteria_confirmation():
    frontend=open(os.path.join(os.path.dirname(__file__),'..','web','index.html'),encoding='utf-8').read()
    assert 'showRequirementAcceptance' in frontend
    assert '/acceptance-report' in frontend
    assert 'decideRequirementAcceptance' in frontend
    assert 'verified_criteria' in frontend
    assert '请输入已逐项核验的标准编号' in frontend



def test_rc26_stage10_concurrent_outbox_claims_never_lease_same_row_twice():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _,member_id,_,task_id=setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':member_id,'task_id':task_id,
        'title':'Concurrent claim invariant','content':'Only one worker may own this outbox row'})
    assert sent.status_code==200,sent.text

    # Start two independent worker requests together. SQLite serializes claim
    # transactions with BEGIN IMMEDIATE; PostgreSQL uses FOR UPDATE SKIP LOCKED.
    gate=Barrier(2)
    def claim(worker_id):
        gate.wait(timeout=10)
        response=client.post('/internal/v1/outbox/claim',headers=WORKER,json={
            'worker_id':worker_id,'limit':100,'lease_seconds':60})
        assert response.status_code==200,response.text
        return response.json()['items']

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(claim,'stage10-worker-a'),pool.submit(claim,'stage10-worker-b')]
        claimed=[item for future in futures for item in future.result(timeout=30)]

    target=[item for item in claimed if item['payload'].get('message_id')==sent.json()['id']]
    assert len(target)==1, f'target outbox row must have exactly one lease, got {len(target)}'
    ids=[item['id'] for item in claimed]
    assert len(ids)==len(set(ids)), 'competing workers must not receive duplicate outbox rows'
    assert target[0]['status']=='IN_FLIGHT'
    assert target[0]['lease_owner'] in ('stage10-worker-a','stage10-worker-b')
    assert len(target[0]['lease_token'])>=32


def test_rc26_stage11_concurrent_work_result_idempotency_is_single_event_and_conflict_safe():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    pid,_,_,parent_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage11 Result Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'stage11-agent','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Concurrent result','assignee_member_id':recipient['id'],'agent_name':'stage11-agent'})
    assert created.status_code==200,created.text
    child=created.json()['task_id']
    assert client.post(f'/api/v1/tasks/{child}/artifacts',headers=rh,json={
        'artifact_type':'git_commit','uri':'https://github.com/example/repo/commit/stage11',
        'commit_sha':'stage11','metadata':{}}).status_code==200

    payload={'outcome':'COMPLETE','summary':'Concurrent completion','idempotency_key':'stage11-result-once'}
    gate=Barrier(2)
    def submit():
        gate.wait(timeout=10)
        return client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json=payload)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [pool.submit(submit),pool.submit(submit)]]
    assert all(r.status_code==200 for r in responses),[r.text for r in responses]
    bodies=[r.json() for r in responses]
    assert bodies[0]['event_id']==bodies[1]['event_id']
    events=client.get(f'/api/v1/tasks/{child}/events',headers=ADMIN)
    assert events.status_code==200
    matching=[e for e in events.json() if e['event_type']=='task.work_package.reported']
    assert len(matching)==1

    conflict=client.post(f'/api/v1/tasks/{child}/work-result',headers=rh,json={
        'outcome':'FAILED','summary':'Conflicting reuse','idempotency_key':'stage11-result-once'})
    assert conflict.status_code==409


def test_rc26_stage11_concurrent_task_approval_emits_one_governance_event():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _,_,owner_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+owner_token}
    assert client.post(f'/api/v1/tasks/{task_id}/progress',headers=owner_headers,json={
        'progress':100,'note':'Ready for concurrent review'}).status_code==200

    gate=Barrier(2)
    def approve():
        gate.wait(timeout=10)
        return client.post(f'/api/v1/tasks/{task_id}/review',headers=ADMIN,json={
            'decision':'APPROVE','comment':'Stage11 concurrent approval'})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [pool.submit(approve),pool.submit(approve)]]
    statuses=sorted(r.status_code for r in responses)
    assert statuses==[200,409],[r.text for r in responses]
    assert all(r.json().get('status')=='DONE' for r in responses if r.status_code==200)
    events=client.get(f'/api/v1/tasks/{task_id}/events',headers=ADMIN)
    assert events.status_code==200
    matching=[e for e in events.json() if e['event_type']=='task.reviewed']
    assert len(matching)==1


def test_rc26_stage12_concurrent_work_package_reviews_emit_one_governance_event():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    pid,_,_,parent_id=setup_project_task()
    member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage12 Review Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':member['id'],'role':'member'}).status_code==200
    mh={'Authorization':'Bearer '+member['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={
        'agent_name':'stage12-agent','capabilities':['testing'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    created=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={
        'title':'Concurrent package review','assignee_member_id':member['id'],'agent_name':'stage12-agent'})
    assert created.status_code==200,created.text
    child=created.json()['task_id']
    assert client.post(f'/api/v1/tasks/{child}/artifacts',headers=mh,json={
        'artifact_type':'git_commit','uri':'https://github.com/example/repo/commit/stage12',
        'commit_sha':'a120012','metadata':{}}).status_code==200
    result=client.post(f'/api/v1/tasks/{child}/work-result',headers=mh,json={
        'outcome':'COMPLETE','summary':'Ready for concurrent review','idempotency_key':'stage12-review-result'})
    assert result.status_code==200,result.text

    gate=Barrier(2)
    def approve():
        gate.wait(timeout=10)
        return client.post(f'/api/v1/work-packages/{created.json()["id"]}/review',headers=ADMIN,json={
            'decision':'APPROVE','comment':'Stage12 concurrent review'})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [pool.submit(approve),pool.submit(approve)]]
    statuses=sorted(r.status_code for r in responses)
    assert statuses==[200,409],[r.text for r in responses]
    events=client.get(f'/api/v1/tasks/{child}/events',headers=ADMIN)
    assert events.status_code==200
    matching=[e for e in events.json() if e['event_type']=='task.work_package.reviewed']
    assert len(matching)==1


def test_rc26_stage13_concurrent_delegation_decisions_emit_one_terminal_event():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    pid,member_id,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage13 Delegation Agent'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    recipient_h={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=recipient_h,json={
        'agent_name':'stage13-agent','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200

    offered=client.post(f'/api/v1/tasks/{task_id}/delegations',headers=ADMIN,json={
        'recipient_member_id':recipient['id'],'agent_name':'stage13-agent',
        'reason':'Stage13 concurrent decision invariant','expires_in_seconds':3600})
    assert offered.status_code==200,offered.text
    delegation_id=offered.json()['id']

    gate=Barrier(2)
    def decide(decision):
        gate.wait(timeout=10)
        return client.post(f'/api/v1/delegations/{delegation_id}/respond',
                           headers=recipient_h,json={'decision':decision})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [
            pool.submit(decide,'ACCEPT'),pool.submit(decide,'REJECT')]]

    statuses=sorted(r.status_code for r in responses)
    assert statuses==[200,409],[r.text for r in responses]
    successful=[r.json() for r in responses if r.status_code==200]
    assert successful[0]['status'] in ('ACCEPTED','REJECTED')

    events=client.get(f'/api/v1/tasks/{task_id}/events',headers=ADMIN)
    assert events.status_code==200
    matching=[e for e in events.json()
              if e['event_type'] in ('task.delegation.accepted','task.delegation.rejected')
              and json.loads(e['payload']).get('delegation_id')==delegation_id]
    assert len(matching)==1

    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        row=db.execute('SELECT status FROM task_delegations WHERE id=?',(delegation_id,)).fetchone()
        assert row[0] == successful[0]['status']


def test_rc26_stage13_concurrent_delegation_expiry_does_not_duplicate_audit():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from datetime import datetime, timezone, timedelta

    pid,recipient_id,_,task_id=setup_project_task()
    offered=client.post(f'/api/v1/tasks/{task_id}/delegations',headers=ADMIN,json={
        'recipient_member_id':recipient_id,
        'agent_name':'unused-stage13-agent',
        'reason':'Expiry consistency test','expires_in_seconds':3600})
    assert offered.status_code==404 or offered.status_code==409
    # Create an actual offer with a registered Agent.

    member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage13 Expiry Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':member['id'],'role':'member'}).status_code==200
    mh={'Authorization':f'Bearer {member["token"]}'}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={
        'agent_name':'stage13-expiry-agent','capabilities':['testing'],
        'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    offered=client.post(f'/api/v1/tasks/{task_id}/delegations',headers=ADMIN,json={
        'recipient_member_id':member['id'],'agent_name':'stage13-expiry-agent',
        'reason':'Expiry consistency test','expires_in_seconds':3600})
    assert offered.status_code==200
    delegation_id=offered.json()['id']

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE task_delegations SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?",(delegation_id,))
    db.commit();db.close()

    gate=Barrier(2)
    def list_delegations():
        gate.wait(timeout=10)
        return client.get(f'/api/v1/tasks/{task_id}/delegations',headers=ADMIN)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [pool.submit(list_delegations),pool.submit(list_delegations)]]
    assert all(r.status_code==200 for r in responses)

    events=client.get(f'/api/v1/tasks/{task_id}/events',headers=ADMIN).json()
    matching=[e for e in events if e['event_type']=='task.delegation.expired'
              and json.loads(e['payload']).get('delegation_id')==delegation_id]
    assert len(matching)==1


def test_rc26_stage14_concurrent_message_ack_is_single_event_and_keeps_task_context():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    pid,recipient_id,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage14 Ack Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    rh={'Authorization':'Bearer '+recipient['token']}
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
        'message_type':'COLLABORATION','title':'Stage14 ack race',
        'content':'Concurrent acknowledgement consistency test'})
    assert sent.status_code==200,sent.text
    mid=sent.json()['id']

    gate=Barrier(2)
    def acknowledge():
        gate.wait(timeout=10)
        return client.post(f'/api/v1/messages/{mid}/ack',headers=rh,
                           json={'status':'ACKNOWLEDGED'})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=[f.result(timeout=30) for f in [
            pool.submit(acknowledge),pool.submit(acknowledge)]]

    statuses=sorted(r.status_code for r in responses)
    # A concurrent loser may observe the committed terminal state and receive
    # the documented idempotent 200, or lose the conditional update and get 409.
    assert statuses in ([200,409],[200,200]),[r.text for r in responses]
    successful=[r.json() for r in responses if r.status_code==200]
    assert all(item['status']=='ACKNOWLEDGED' for item in successful)
    if len(successful)==2:
        assert sorted(item.get('idempotent') for item in successful)==[False,True]

    events=client.get(f'/api/v1/tasks/{task_id}/events',headers=ADMIN)
    assert events.status_code==200
    matching=[e for e in events.json()
              if e['event_type']=='message.acknowledged'
              and json.loads(e['payload']).get('message_id')==mid]
    assert len(matching)==1
    assert matching[0]['task_id']==task_id

    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        row=db.execute('SELECT status,task_id FROM messages WHERE id=?',(mid,)).fetchone()
        assert row==('ACKNOWLEDGED',task_id)



def test_rc26_stage15_message_outbox_integrity_reconciliation_is_read_only():
    _, member_id, _, task_id = setup_project_task()
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':member_id,'task_id':task_id,'title':'Integrity','content':'payload'})
    assert sent.status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    original=db.execute("SELECT tenant_id FROM messages WHERE id=?",(sent.json()['id'],)).fetchone()[0]
    # Inject duplicate and orphan dispatch records to exercise reconciliation findings.
    duplicate_id='obx_stage15_duplicate'
    db.execute("INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)",
        (duplicate_id,'message.created',json.dumps({'message_id':sent.json()['id'],'recipient_member_id':member_id,'task_id':task_id}), 'PENDING',0,'2026-01-01','2026-01-01',original))
    db.execute("INSERT INTO outbox(id,event_type,payload,status,attempts,available_at,created_at,tenant_id) VALUES(?,?,?,?,?,?,?,?)",
        ('obx_stage15_orphan','message.created',json.dumps({'message_id':'msg_missing','recipient_member_id':member_id,'task_id':task_id}), 'PENDING',0,'2026-01-01','2026-01-01',original))
    db.commit(); db.close()
    report=client.get('/api/v1/admin/message-delivery-integrity',headers=ADMIN)
    assert report.status_code==200
    body=report.json()
    assert body['healthy'] is False
    assert body['issue_counts']['duplicate_outbox_by_message']==1
    assert body['issue_counts']['orphaned_outbox']==1
    assert duplicate_id in body['issues']['duplicate_outbox_by_message'][sent.json()['id']]
    assert 'obx_stage15_orphan' in body['issues']['orphaned_outbox']
    # The diagnostic endpoint must not mutate either source table.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    assert db.execute("SELECT COUNT(*) FROM outbox WHERE id IN (?,?)",(duplicate_id,'obx_stage15_orphan')).fetchone()[0]==2
    db.close()
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Integrity outsider'}).json()
    denied=client.get('/api/v1/admin/message-delivery-integrity',headers={'Authorization':f"Bearer {outsider['token']}"})
    assert denied.status_code==403



def test_rc26_stage16_admin_restores_only_missing_message_outbox_once():
    pid,member_id,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage16 Recovery Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    sent=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
        'message_type':'COLLABORATION','title':'Stage16 recovery','content':'recover payload'})
    assert sent.status_code==200,sent.text
    mid=sent.json()['id']
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        db.execute("DELETE FROM outbox WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(mid,))
    denied_member=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage16 Non Admin'}).json()
    denied=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',
        headers={'Authorization':f"Bearer {denied_member['token']}"},json={'reason':'unauthorized'})
    assert denied.status_code==403
    missing_reason=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',headers=ADMIN,json={})
    assert missing_reason.status_code==422
    restored=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',headers=ADMIN,
                         json={'reason':'Operator confirmed missing dispatch record'})
    assert restored.status_code==200,restored.text
    body=restored.json()
    assert body['restored'] is True and body['status']=='PENDING'
    repeated=client.post(f'/api/v1/admin/messages/{mid}/restore-outbox',headers=ADMIN,
                         json={'reason':'Retry should be refused'})
    assert repeated.status_code==409
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        rows=db.execute("SELECT id,status,payload,tenant_id FROM outbox WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(mid,)).fetchall()
        assert len(rows)==1
        assert rows[0][0]==body['outbox_id'] and rows[0][1]=='PENDING'
        payload=json.loads(rows[0][2])
        assert payload['recipient_member_id']==recipient['id']
        assert payload['project_id']==pid and payload['task_id']==task_id
        assert rows[0][3]
        audits=db.execute("SELECT event_type,payload,task_id FROM events WHERE event_type='message.outbox.restored'").fetchall()
        matches=[x for x in audits if json.loads(x[1]).get('message_id')==mid]
        assert len(matches)==1 and matches[0][2]==task_id



def test_rc26_stage17_message_delivery_overview_separates_dispatch_and_ack():
    pid,_,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage17 Delivery Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    mids=[]
    for label in ('pending','sent','dead'):
        response=client.post('/api/v1/messages',headers=ADMIN,json={
            'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
            'message_type':'COLLABORATION','title':label,'content':'private body'})
        assert response.status_code==200,response.text
        mids.append(response.json()['id'])
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        for mid,status in zip(mids,('PENDING','SENT','DEAD')):
            db.execute("UPDATE outbox SET status=?,attempts=CASE WHEN ?='DEAD' THEN 8 ELSE attempts END,last_error=CASE WHEN ?='DEAD' THEN 'broker unavailable' ELSE NULL END,sent_at=CASE WHEN ?='SENT' THEN '2026-11-19T00:00:00+00:00' ELSE NULL END WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",
                       (status,status,status,status,mid))
    ack=client.post(f'/api/v1/messages/{mids[1]}/ack',
        headers={'Authorization':f"Bearer {recipient['token']}"},json={'status':'ACKNOWLEDGED'})
    assert ack.status_code==200,ack.text
    overview=client.get('/api/v1/admin/message-delivery',headers=ADMIN)
    assert overview.status_code==200,overview.text
    data=overview.json()
    rows={item['message_id']:item for item in data['items'] if item['message_id'] in mids}
    assert rows[mids[0]]['dispatch_status']=='PENDING'
    assert rows[mids[0]]['ack_status']=='PENDING'
    assert rows[mids[1]]['dispatch_status']=='SENT'
    assert rows[mids[1]]['ack_status']=='ACKNOWLEDGED'
    assert rows[mids[2]]['dispatch_status']=='DEAD'
    assert rows[mids[2]]['ack_status']=='PENDING'
    assert rows[mids[2]]['dispatch_records'][0]['last_error']=='broker unavailable'
    assert 'content' not in rows[mids[0]] and 'title' not in rows[mids[0]]
    filtered=client.get('/api/v1/admin/message-delivery?dispatch_status=DEAD',headers=ADMIN)
    assert filtered.status_code==200
    assert all(x['dispatch_status']=='DEAD' for x in filtered.json()['items'])
    invalid=client.get('/api/v1/admin/message-delivery?ack_status=DELIVERED',headers=ADMIN)
    assert invalid.status_code==422
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage17 outsider'}).json()
    denied=client.get('/api/v1/admin/message-delivery',
        headers={'Authorization':f"Bearer {outsider['token']}"})
    assert denied.status_code==403



def test_rc26_stage18_project_message_delivery_sla_and_incident_review():
    pid,_,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage18 SLA Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    mids=[]
    for label in ('dead','ack-overdue','healthy'):
        response=client.post('/api/v1/messages',headers=ADMIN,json={
            'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
            'message_type':'COLLABORATION','title':label,'content':'not exposed'})
        assert response.status_code==200,response.text
        mids.append(response.json()['id'])
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        db.execute("UPDATE outbox SET status='DEAD',attempts=8,last_error='broker failed' WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(mids[0],))
        db.execute("UPDATE outbox SET status='SENT',sent_at='2020-01-01T00:00:00+00:00' WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(mids[1],))
        db.execute("UPDATE outbox SET status='SENT',sent_at=? WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(datetime.now(timezone.utc).isoformat(),mids[2]))
        db.execute("UPDATE messages SET status='ACKNOWLEDGED',acked_at=? WHERE id=?",(datetime.now(timezone.utc).isoformat(),mids[2]))
    health=client.get(f'/api/v1/projects/{pid}/message-delivery-health?dispatch_sla_seconds=10&ack_sla_seconds=10',headers=ADMIN)
    assert health.status_code==200,health.text
    report=health.json()
    categories={x['message_id']:x['category'] for x in report['incidents']}
    assert categories[mids[0]]=='DISPATCH_DEAD'
    assert categories[mids[1]]=='ACK_OVERDUE'
    assert mids[2] not in categories
    assert report['ack_counts']['ACKNOWLEDGED']>=1
    assert 'content' not in str(report)
    member_header={'Authorization':f"Bearer {recipient['token']}"}
    visible=client.get(f'/api/v1/projects/{pid}/message-delivery-health',headers=member_header)
    assert visible.status_code==200
    other=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Stage18 other project'}).json()
    denied=client.get(f"/api/v1/projects/{other['id']}/message-delivery-health",headers=member_header)
    assert denied.status_code==403
    bad=client.post(f'/api/v1/projects/{pid}/message-delivery-incidents/{mids[0]}/review',
        headers=member_header,json={'disposition':'RESOLVED','comment':'checked'})
    assert bad.status_code==403
    reviewed=client.post(f'/api/v1/projects/{pid}/message-delivery-incidents/{mids[0]}/review',
        headers=ADMIN,json={'disposition':'INVESTIGATING','comment':'Investigating broker failure'})
    assert reviewed.status_code==200,reviewed.text
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        events=db.execute("SELECT event_type,payload FROM events WHERE event_type='message.delivery.incident.reviewed'").fetchall()
    assert any(json.loads(payload).get('message_id')==mids[0] for _,payload in events)



def test_rc26_stage19_project_governance_includes_message_reliability_and_review_closure():
    pid,_,_,task_id=setup_project_task()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'Stage19 Governance Member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    created=client.post('/api/v1/messages',headers=ADMIN,json={
        'recipient_member_id':recipient['id'],'project_id':pid,'task_id':task_id,
        'message_type':'COLLABORATION','title':'governance integration','content':'private'} )
    assert created.status_code==200,created.text
    mid=created.json()['id']
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        db.execute("UPDATE outbox SET status='DEAD',attempts=5,last_error='integration test' WHERE event_type='message.created' AND json_extract(payload,'$.message_id')=?",(mid,))
    before=client.get(f'/api/v1/projects/{pid}/governance',headers=ADMIN)
    assert before.status_code==200,before.text
    metrics=before.json()['message_delivery']
    assert metrics['incident_count']==1
    assert metrics['open_incidents']==1
    assert metrics['incidents'][0]['message_id']==mid
    assert metrics['incidents'][0]['review_disposition']=='UNREVIEWED'
    reviewed=client.post(f'/api/v1/projects/{pid}/message-delivery-incidents/{mid}/review',
        headers=ADMIN,json={'disposition':'RESOLVED','comment':'Dispatch record restored and verified'})
    assert reviewed.status_code==200,reviewed.text
    after=client.get(f'/api/v1/projects/{pid}/governance',headers=ADMIN)
    assert after.status_code==200,after.text
    metrics=after.json()['message_delivery']
    assert metrics['resolved_incidents']==1
    assert metrics['open_incidents']==0
    assert metrics['incidents'][0]['review_disposition']=='RESOLVED'
    assert 'private' not in str(metrics)
    member_header={'Authorization':f"Bearer {recipient['token']}"}
    member_view=client.get(f'/api/v1/projects/{pid}/governance',headers=member_header)
    assert member_view.status_code==200
    other=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Stage19 isolation'}).json()
    denied=client.get(f"/api/v1/projects/{other['id']}/governance",headers=member_header)
    assert denied.status_code==403


def test_rc26_ui_role_function_is_project_scoped():
    pid, owner_id, owner_token, tid = setup_project_task()
    developer = client.post('/api/v1/members', headers=ADMIN, json={'name':'Developer Function'}).json()
    tester = client.post('/api/v1/members', headers=ADMIN, json={'name':'Tester Function'}).json()
    add_dev = client.post(f'/api/v1/projects/{pid}/members', headers=ADMIN, json={'member_id':developer['id'],'role':'member','work_function':'developer'})
    assert add_dev.status_code == 200
    assert add_dev.json()['work_function'] == 'developer'
    add_test = client.post(f'/api/v1/projects/{pid}/members', headers=ADMIN, json={'member_id':tester['id'],'role':'member','work_function':'tester'})
    assert add_test.status_code == 200
    members = client.get(f'/api/v1/projects/{pid}/members', headers=ADMIN)
    assert members.status_code == 200
    by_id = {row['id']: row for row in members.json()}
    assert by_id[developer['id']]['work_function'] == 'developer'
    assert by_id[tester['id']]['work_function'] == 'tester'
    update = client.patch(f'/api/v1/projects/{pid}/members/{developer["id"]}/function', headers=ADMIN, json={'work_function':'architect'})
    assert update.status_code == 200
    assert update.json()['work_function'] == 'architect'
    projects = client.get('/api/v1/projects', headers={'Authorization':f'Bearer {owner_token}'})
    assert projects.status_code == 200
    project = next(p for p in projects.json() if p['id'] == pid)
    assert project['project_role'] == 'member'
    assert project['work_function'] == 'other'
    invalid = client.patch(f'/api/v1/projects/{pid}/members/{developer["id"]}/function', headers=ADMIN, json={'work_function':'ops'})
    assert invalid.status_code == 422


def test_rc26_workflow_and_gate_configuration_is_project_scoped_and_system_gates_locked():
    pid, _, _, _ = setup_project_task()
    other = client.post('/api/v1/projects', headers=ADMIN, json={'name':'Workflow isolation'}).json()
    default = client.get(f'/api/v1/projects/{pid}/workflow', headers=ADMIN)
    assert default.status_code == 200
    assert any(x['key'] == 'REVIEW' for x in default.json()['config']['stages'])
    updated = client.put(f'/api/v1/projects/{pid}/workflow', headers=ADMIN, json={'enabled':True,'stages':[
        {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
        {'key':'TEST','name':'测试','order':2,'approval_role':'none','sla_seconds':3600},
        {'key':'REVIEW','name':'审核','order':3,'approval_role':'reviewer','sla_seconds':7200},
        {'key':'DONE','name':'完成','order':4,'approval_role':'none','sla_seconds':None}]})
    assert updated.status_code == 200, updated.text
    assert [x['key'] for x in updated.json()['config']['stages']] == ['OPEN','TEST','REVIEW','DONE']
    invalid = client.put(f'/api/v1/projects/{pid}/workflow', headers=ADMIN, json={'enabled':True,'stages':[
        {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
        {'key':'DONE','name':'完成','order':2,'approval_role':'none','sla_seconds':None}]})
    assert invalid.status_code == 422
    locked = client.put(f'/api/v1/projects/{pid}/gates/REVIEW_REQUIRED', headers=ADMIN, json={'enabled':False})
    assert locked.status_code == 409
    custom = client.put(f'/api/v1/projects/{pid}/gates/SECURITY_REVIEW', headers=ADMIN, json={'enabled':True,'required_roles':['reviewer'],'required_evidence':True,'required_all_tasks_done':False})
    assert custom.status_code == 200, custom.text
    gates = client.get(f'/api/v1/projects/{pid}/gates', headers=ADMIN)
    assert gates.status_code == 200
    assert gates.json()['gates']['SECURITY_REVIEW']['config']['required_evidence'] is True
    assert gates.json()['gates']['REVIEW_REQUIRED']['system_locked'] is True
    other_gates = client.get(f"/api/v1/projects/{other['id']}/gates", headers=ADMIN)
    assert other_gates.status_code == 200
    assert 'SECURITY_REVIEW' not in other_gates.json()['gates']
    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        types=[x[0] for x in db.execute("SELECT event_type FROM events WHERE event_type IN ('project.workflow.updated','project.gate.updated')").fetchall()]
    assert 'project.workflow.updated' in types
    assert 'project.gate.updated' in types




def test_rc26_workflow_runtime_custom_gate_is_project_scoped_and_idempotent():
    pid, developer_id, developer_token, tid = setup_project_task()
    workflow = client.put(f'/api/v1/projects/{pid}/workflow', headers=ADMIN, json={
        'enabled': True,
        'stages': [
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
            {'key':'TEST','name':'测试','order':2,'approval_role':'none','sla_seconds':3600},
            {'key':'REVIEW','name':'审核','order':3,'approval_role':'reviewer','sla_seconds':7200},
            {'key':'DONE','name':'完成','order':4,'approval_role':'none','sla_seconds':None},
        ],
    })
    assert workflow.status_code == 200, workflow.text
    gate = client.put(f'/api/v1/projects/{pid}/gates/SECURITY_REVIEW', headers=ADMIN, json={
        'enabled': True, 'required_roles':['reviewer'], 'required_evidence':False,
        'required_all_tasks_done':False, 'applies_to':'REVIEW',
    })
    assert gate.status_code == 200, gate.text
    dh={'Authorization':f'Bearer {developer_token}'}
    artifact=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=dh,json={
        'artifact_type':'test-report','uri':'https://example.invalid/test-report.txt','metadata':{'case_count':3,'test_summary':{'total':3,'passed':3,'failed':0}}
    })
    assert artifact.status_code == 200, artifact.text
    blocked=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers={**dh,'Idempotency-Key':'scoped-review'},json={'target_stage':'REVIEW'})
    assert blocked.status_code == 403, blocked.text
    replay=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers={**dh,'Idempotency-Key':'scoped-review'},json={'target_stage':'REVIEW'})
    assert replay.status_code == 403, replay.text


def test_rc26_multi_project_role_isolation_and_function_navigation_contract():
    project_a, _, _, _ = setup_project_task()
    manager = client.post('/api/v1/members', headers=ADMIN, json={'name':'Multi Project Manager'})
    assert manager.status_code == 200
    manager_id, manager_token = manager.json()['id'], manager.json()['token']
    assert client.post(f'/api/v1/projects/{project_a}/members', headers=ADMIN, json={
        'member_id': manager_id, 'role':'manager', 'work_function':'other'
    }).status_code == 200
    project_b = client.post('/api/v1/projects', headers=ADMIN, json={'name':'Role Isolation B'}).json()['id']
    project_c = client.post('/api/v1/projects', headers=ADMIN, json={'name':'Role Isolation C'}).json()['id']
    assert client.post(f'/api/v1/projects/{project_b}/members', headers=ADMIN, json={
        'member_id': manager_id, 'role':'member', 'work_function':'tester'
    }).status_code == 200
    assert client.post(f'/api/v1/projects/{project_c}/members', headers=ADMIN, json={
        'member_id': manager_id, 'role':'reviewer', 'work_function':'other'
    }).status_code == 200
    a=client.get(f'/api/v1/projects/{project_a}/members',headers=ADMIN)
    b=client.get(f'/api/v1/projects/{project_b}/members',headers=ADMIN)
    c=client.get(f'/api/v1/projects/{project_c}/members',headers=ADMIN)
    assert a.status_code == b.status_code == c.status_code == 200
    aj=a.json(); amap={x['id']:x for x in aj}
    bj=b.json(); bmap={x['id']:x for x in bj}
    cj=c.json(); cmap={x['id']:x for x in cj}
    assert amap[manager_id]['project_role'] in ('owner','manager')
    assert bmap[manager_id]['project_role']=='member'
    assert bmap[manager_id]['work_function']=='tester'
    assert cmap[manager_id]['project_role']=='reviewer'
    assert cmap[manager_id]['work_function']=='other'
    denied=client.put(f'/api/v1/projects/{project_b}/workflow',headers={'Authorization':f'Bearer {manager_token}'},json={
        'enabled':True,'stages':[
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
            {'key':'REVIEW','name':'审核','order':2,'approval_role':'reviewer','sla_seconds':3600},
            {'key':'DONE','name':'完成','order':3,'approval_role':'none','sla_seconds':None},
        ]
    })
    assert denied.status_code == 403

def test_rc36_platform_admin_project_creation_and_project_manager_scope():
    project_a=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC36 Manager Scope A'}).json()
    project_b=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC36 Manager Scope B'}).json()
    outsider_project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC36 Outsider Project'}).json()
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC36 Multi Project Manager'}).json()
    target=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC36 Target Member'}).json()
    manager_h={'Authorization':'Bearer '+manager['token']}
    target_h={'Authorization':'Bearer '+target['token']}
    assert client.post(f"/api/v1/projects/{project_a['id']}/members",headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f"/api/v1/projects/{project_b['id']}/members",headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200

    # Project creation is a member-owned operation; the creator becomes project owner.
    manager_project=client.post('/api/v1/projects',headers=manager_h,json={'name':'Manager-Owned Project'})
    assert manager_project.status_code==200,manager_project.text
    assert manager_project.json()['project_role']=='owner'
    member_project=client.post('/api/v1/projects',headers=target_h,json={'name':'Member-Owned Project'})
    assert member_project.status_code==200,member_project.text
    assert member_project.json()['project_role']=='owner'

    # Project managers can operate in each explicitly assigned project, but not outside them.
    visible=client.get('/api/v1/projects',headers=manager_h)
    assert visible.status_code==200
    assert {p['id'] for p in visible.json()}=={project_a['id'],project_b['id'],manager_project.json()['id']}
    assert client.get(f"/api/v1/projects/{outsider_project['id']}/members",headers=manager_h).status_code==403
    assert client.post(f"/api/v1/projects/{outsider_project['id']}/members",headers=manager_h,json={
        'member_id':target['id'],'role':'member'}).status_code==403

    # A manager cannot grant another manager role; only the project owner/platform admin can.
    manager_escalation=client.post(f"/api/v1/projects/{project_a['id']}/members",headers=manager_h,json={
        'member_id':target['id'],'role':'manager'})
    assert manager_escalation.status_code==403,manager_escalation.text
    regular_add=client.post(f"/api/v1/projects/{project_a['id']}/members",headers=manager_h,json={
        'member_id':target['id'],'role':'member','work_function':'developer'})
    assert regular_add.status_code==200,regular_add.text

    # Platform account directory and lifecycle actions remain platform-admin only.
    assert client.get('/api/v1/members',headers=manager_h).status_code==403
    assert client.get(f"/api/v1/members/{target['id']}",headers=manager_h).status_code==403
    assert client.post(f"/api/v1/members/{target['id']}/disable",headers=manager_h).status_code==403
    assert client.post(f"/api/v1/members/{target['id']}/enable",headers=manager_h).status_code==403
    assert client.post(f"/api/v1/members/{target['id']}/reset-password",headers=manager_h,
        json={'password':'StrongPassw0rd!'}).status_code==403
    assert client.post(f"/api/v1/members/{target['id']}/rotate-token",headers=manager_h).status_code==403
    assert client.post(f"/api/v1/members/{target['id']}/revoke-token",headers=manager_h).status_code==403


def test_rc26_workflow_runtime_enforces_custom_gate_and_stage_exit_approval():
    pid, developer_id, developer_token, tid = setup_project_task()
    workflow = client.put(f'/api/v1/projects/{pid}/workflow', headers=ADMIN, json={
        'enabled': True,
        'stages': [
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
            {'key':'TEST','name':'测试','order':2,'approval_role':'none','sla_seconds':3600},
            {'key':'REVIEW','name':'审核','order':3,'approval_role':'reviewer','sla_seconds':7200},
            {'key':'DONE','name':'完成','order':4,'approval_role':'none','sla_seconds':None},
        ],
    })
    assert workflow.status_code == 200, workflow.text
    gate = client.put(f'/api/v1/projects/{pid}/gates/SECURITY_REVIEW', headers=ADMIN, json={
        'enabled': True, 'required_roles': [], 'required_evidence': True,
        'required_all_tasks_done': False, 'applies_to': 'TEST',
    })
    assert gate.status_code == 200, gate.text
    dh={'Authorization':f'Bearer {developer_token}'}
    blocked=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=dh,json={'target_stage':'TEST'})
    assert blocked.status_code == 409
    artifact=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=dh,json={
        'artifact_type':'test-report','uri':'https://example.invalid/test-report.txt','metadata':{'case_count':3,'test_summary':{'total':3,'passed':3,'failed':0}}
    })
    assert artifact.status_code == 200, artifact.text
    moved=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers={**dh,'Idempotency-Key':'to-test'},json={'target_stage':'TEST'})
    assert moved.status_code == 200 and moved.json()['status']=='TEST'
    review=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers={**dh,'Idempotency-Key':'to-review'},json={'target_stage':'REVIEW'})
    assert review.status_code == 200 and review.json()['status']=='REVIEW'
    reviewer=client.post('/api/v1/members',headers=ADMIN,json={'name':'Workflow Reviewer'}).json()
    add=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':reviewer['id'],'role':'reviewer'})
    assert add.status_code == 200, add.text
    rh={'Authorization':f"Bearer {reviewer['token']}"}
    approved=client.post(f'/api/v1/tasks/{tid}/review',headers=rh,json={'decision':'APPROVE','comment':'workflow gate passed'})
    assert approved.status_code == 200, approved.text
    assert approved.json()['status']=='DONE'

def test_rc32_workflow_gate_review_role_matrix_is_enforced_end_to_end():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC32 Role Matrix'}).json()
    pid=project['id']

    def member(name, role='member', work_function='other'):
        created=client.post('/api/v1/members',headers=ADMIN,json={'name':name})
        assert created.status_code==200,created.text
        body=created.json()
        added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
            'member_id':body['id'],'role':role,'work_function':work_function})
        assert added.status_code==200,added.text
        return body['id'], {'Authorization':'Bearer '+body['token']}

    manager_id,manager_h=member('RC32 Manager','manager')
    developer_id,developer_h=member('RC32 Developer','member','developer')
    tester_id,tester_h=member('RC32 Tester','member','tester')
    product_id,product_h=member('RC32 Product','member','product')
    reviewer_id,reviewer_h=member('RC32 Reviewer','reviewer')

    workflow={
        'enabled':True,
        'stages':[
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
            {'key':'IMPLEMENT','name':'开发','order':2,'approval_role':'none','sla_seconds':7200},
            {'key':'TEST','name':'测试','order':3,'approval_role':'none','sla_seconds':7200},
            {'key':'REVIEW','name':'审核','order':4,'approval_role':'reviewer','sla_seconds':7200},
            {'key':'DONE','name':'完成','order':5,'approval_role':'none','sla_seconds':None},
        ],
    }
    assert client.put(f'/api/v1/projects/{pid}/workflow',headers=manager_h,json=workflow).status_code==200

    gate={'enabled':True,'required_roles':['tester'],'required_evidence':True,
          'required_all_tasks_done':False,'applies_to':'REVIEW'}
    assert client.put(f'/api/v1/projects/{pid}/gates/TEST_EVIDENCE',headers=manager_h,json=gate).status_code==200

    # Project controls cannot be changed by execution/review roles.
    for headers in (developer_h,tester_h,product_h,reviewer_h):
        assert client.put(f'/api/v1/projects/{pid}/workflow',headers=headers,json=workflow).status_code==403
        assert client.put(f'/api/v1/projects/{pid}/gates/TEST_EVIDENCE',headers=headers,json=gate).status_code==403

    req=client.post('/api/v1/requirements',headers=manager_h,json={
        'project_id':pid,'title':'RC32 gated requirement','acceptance_criteria':['Implemented','Tested']})
    assert req.status_code==200,req.text
    task=client.post('/api/v1/tasks',headers=manager_h,json={
        'requirement_id':req.json()['id'],'title':'RC32 gated task',
        'assignee_member_ids':[developer_id,tester_id]})
    assert task.status_code==200,task.text
    tid=task.json()['id']

    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=developer_h,
                       json={'target_stage':'IMPLEMENT'}).status_code==200
    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=developer_h,
                       json={'target_stage':'TEST'}).status_code==200

    # The developer cannot bypass the REVIEW gate or impersonate a reviewer.
    bypass=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=developer_h,
                       json={'target_stage':'REVIEW'})
    assert bypass.status_code in (403,409),bypass.text
    assert client.post(f'/api/v1/tasks/{tid}/review',headers=developer_h,
                       json={'decision':'APPROVE'}).status_code==403
    assert client.post(f'/api/v1/tasks/{tid}/review',headers=product_h,
                       json={'decision':'APPROVE'}).status_code==403

    # A gate requiring evidence remains closed until the designated execution
    # role submits evidence; the project reviewer then owns the approval step.
    evidence=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=tester_h,json={
        'artifact_type':'test_report','uri':'https://example.invalid/rc32-report',
        'commit_sha':'rc32-test','metadata':{'test_summary':{'total':8,'passed':8,'failed':0}}})
    assert evidence.status_code==200,evidence.text
    moved=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=tester_h,
                      json={'target_stage':'REVIEW'})
    assert moved.status_code==200,moved.text
    approved=client.post(f'/api/v1/tasks/{tid}/review',headers=reviewer_h,json={
        'decision':'APPROVE','comment':'RC32 evidence verified'})
    assert approved.status_code==200,approved.text
    assert approved.json()['status']=='DONE'

    # Completion is not a substitute for requirement acceptance.
    acceptance=client.post(f"/api/v1/requirements/{req.json()['id']}/acceptance",
                           headers=developer_h,json={'decision':'APPROVE','verified_criteria':[0,1]})
    assert acceptance.status_code==403

    # The progress shortcut must not bypass the REVIEW-stage role/evidence gate.
    bypass_task=client.post('/api/v1/tasks',headers=manager_h,json={
        'requirement_id':req.json()['id'],'title':'RC32 progress gate bypass',
        'assignee_member_ids':[developer_id,tester_id]})
    assert bypass_task.status_code==200,bypass_task.text
    bypass_tid=bypass_task.json()['id']
    developer_review=client.post(f'/api/v1/tasks/{bypass_tid}/progress',
        headers=developer_h,json={'progress':100})
    assert developer_review.status_code==403,developer_review.text
    missing_evidence=client.post(f'/api/v1/tasks/{bypass_tid}/progress',
        headers=tester_h,json={'progress':100})
    assert missing_evidence.status_code==409,missing_evidence.text
    test_evidence=client.post(f'/api/v1/tasks/{bypass_tid}/artifacts',headers=tester_h,json={
        'artifact_type':'test_report','uri':'https://example.invalid/rc32-progress-gate',
        'commit_sha':'rc32-progress-gate','metadata':{'test_summary':{'total':3,'passed':3,'failed':0}}})
    assert test_evidence.status_code==200,test_evidence.text
    tester_review=client.post(f'/api/v1/tasks/{bypass_tid}/progress',
        headers=tester_h,json={'progress':100})
    assert tester_review.status_code==200,tester_review.text


def test_rc32_gate_and_workflow_scope_cannot_cross_projects():
    project_a=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC32 Scope A'}).json()
    project_b=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC32 Scope B'}).json()
    pid_a,pid_b=project_a['id'],project_b['id']
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC32 Scope Manager'}).json()
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC32 Scope Outsider'}).json()
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid_b}/members',headers=ADMIN,json={
        'member_id':outsider['id'],'role':'member'}).status_code==200
    mh={'Authorization':'Bearer '+manager['token']}
    oh={'Authorization':'Bearer '+outsider['token']}

    payload={'enabled':True,'stages':[
        {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None},
        {'key':'REVIEW','name':'审核','order':2,'approval_role':'reviewer','sla_seconds':3600},
        {'key':'DONE','name':'完成','order':3,'approval_role':'none','sla_seconds':None}]}
    assert client.put(f'/api/v1/projects/{pid_a}/workflow',headers=mh,json=payload).status_code==200
    assert client.put(f'/api/v1/projects/{pid_a}/gates/SECURITY_REVIEW',headers=mh,json={
        'enabled':True,'required_roles':['reviewer'],'required_evidence':True,
        'required_all_tasks_done':False,'applies_to':'REVIEW'}).status_code==200

    assert client.get(f'/api/v1/projects/{pid_a}/workflow',headers=oh).status_code==403
    assert client.get(f'/api/v1/projects/{pid_a}/gates',headers=oh).status_code==403
    assert client.put(f'/api/v1/projects/{pid_a}/workflow',headers=oh,json=payload).status_code==403
    assert client.put(f'/api/v1/projects/{pid_a}/gates/SECURITY_REVIEW',headers=oh,json={
        'enabled':False}).status_code==403


def test_rc33_release_decision_is_manager_scoped_and_project_bound():
    project_a=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC33 Release A'}).json()
    project_b=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC33 Release B'}).json()
    pid_a,pid_b=project_a['id'],project_b['id']

    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC33 Release Manager'}).json()
    developer=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC33 Release Developer'}).json()
    reviewer=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC33 Release Reviewer'}).json()
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':developer['id'],'role':'member','work_function':'developer'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':reviewer['id'],'role':'reviewer'}).status_code==200

    mh={'Authorization':f"Bearer {manager['token']}"}
    dh={'Authorization':f"Bearer {developer['token']}"}
    rh={'Authorization':f"Bearer {reviewer['token']}"}

    req=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid_a,'title':'RC33 release-bound requirement',
        'acceptance_criteria':['Implemented','Validated']})
    assert req.status_code==200,req.text
    task=client.post('/api/v1/tasks',headers=mh,json={
        'requirement_id':req.json()['id'],'title':'RC33 release-bound task',
        'assignee_member_ids':[developer['id']]})
    assert task.status_code==200,task.text
    tid=task.json()['id']

    # Release decisions are governance writes, not execution/review writes.
    payload={
        'title':'RC33 Release Decision','decision':'Release accepted',
        'rationale':'Evidence and review completed',
        'accountable_member_id':manager['id'],'related_task_ids':[tid]}
    assert client.post(f'/api/v1/projects/{pid_a}/decisions',headers=dh,json=payload).status_code==403
    assert client.post(f'/api/v1/projects/{pid_a}/decisions',headers=rh,json=payload).status_code==403

    # A task from another project cannot be smuggled into this project's decision.
    other_req=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid_b,'title':'Other project requirement'}).json()
    other_task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':other_req['id'],'title':'Other project task'}).json()
    cross=dict(payload)
    cross['related_task_ids']=[other_task['id']]
    assert client.post(f'/api/v1/projects/{pid_a}/decisions',headers=mh,json=cross).status_code in (400,403,409,422)

    created=client.post(f'/api/v1/projects/{pid_a}/decisions',headers=mh,json=payload)
    assert created.status_code==200,created.text

    # Acceptance remains independently governed by the acceptance contract.
    report=client.get(f"/api/v1/requirements/{req.json()['id']}/acceptance-report",headers=rh)
    assert report.status_code==200,report.text
    assert report.json()['ready_for_acceptance'] is False

    # Finish the task with delivery evidence, then acceptance becomes eligible.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    db.execute(
        "INSERT INTO artifacts(id,task_id,artifact_type,uri,commit_sha,metadata,created_at,tenant_id) "
        "VALUES(?,?,?,?,?,?,?,?)",
        ('rc33_release_artifact',tid,'TEST_REPORT',
         'https://example.invalid/rc33-report','rc33-release','{}',
         '2026-01-01T00:00:00+00:00','tenant-default'))
    db.execute("INSERT INTO artifact_versions(id,artifact_id,task_id,version_number,actor_type,actor_member_id,tenant_id,review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ('av_rc33_release','rc33_release_artifact',tid,1,'MEMBER',developer['id'],'tenant-default','APPROVED','Release evidence approved',reviewer['id'],'2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00'))
    db.commit()
    db.close()

    ready=client.get(f"/api/v1/requirements/{req.json()['id']}/acceptance-report",headers=rh)
    assert ready.status_code==200 and ready.json()['ready_for_acceptance'] is True

    accepted=client.post(f"/api/v1/requirements/{req.json()['id']}/acceptance",headers=rh,json={
        'decision':'APPROVE','verified_criteria':[0,1],
        'comment':'RC33 release evidence verified'})
    assert accepted.status_code==200,accepted.text
    assert accepted.json()['status']=='ACCEPTED'

    governance=client.get(f'/api/v1/projects/{pid_a}/governance',headers=mh)
    assert governance.status_code==200,governance.text
    assert governance.json()['completed_tasks']>=1

    audit=client.get(f'/api/v1/projects/{pid_a}/audit',headers=mh)
    assert audit.status_code==200
    types={x['event_type'] for x in audit.json()['items']}
    assert 'project.decision.created' in types
    assert 'requirement.acceptance.approve' in types


def test_rc33_acceptance_rejects_missing_delivery_evidence_and_cross_project_access():
    project_a=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC33 Acceptance A'}).json()
    project_b=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC33 Acceptance B'}).json()
    pid_a,pid_b=project_a['id'],project_b['id']

    reviewer=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC33 Acceptance Reviewer'}).json()
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':reviewer['id'],'role':'reviewer'}).status_code==200
    rh={'Authorization':f"Bearer {reviewer['token']}"}

    req=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid_a,'title':'RC33 evidence gate',
        'acceptance_criteria':['Criterion A']}).json()
    task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':req['id'],'title':'RC33 incomplete task'}).json()

    incomplete=client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=rh,json={
        'decision':'APPROVE','verified_criteria':[0]})
    assert incomplete.status_code==409

    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC33 Cross Project Reviewer'}).json()
    assert client.post(f'/api/v1/projects/{pid_b}/members',headers=ADMIN,json={
        'member_id':outsider['id'],'role':'reviewer'}).status_code==200
    outsider_h={'Authorization':f"Bearer {outsider['token']}"}
    assert client.get(f"/api/v1/requirements/{req['id']}/acceptance-report",headers=outsider_h).status_code==403
    assert client.post(f"/api/v1/requirements/{req['id']}/acceptance",headers=outsider_h,json={
        'decision':'APPROVE','verified_criteria':[0]}).status_code==403

def test_rc34_project_closure_blocks_incomplete_delivery_and_freezes_writes():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC34 Closure'}).json()
    pid=project['id']
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC34 Closure Manager'}).json()
    mh={'Authorization':'Bearer '+manager['token']}
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200

    req=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid,'title':'RC34 closure requirement',
        'acceptance_criteria':['Implemented']})
    assert req.status_code==200,req.text

    blocked=client.post(f'/api/v1/projects/{pid}/close',headers=mh,json={
        'reason':'Attempted closure before acceptance'})
    assert blocked.status_code==409
    assert 'blockers' in blocked.json()['detail']
    assert any(x['type']=='requirements' for x in blocked.json()['detail']['blockers'])

    task=client.post('/api/v1/tasks',headers=mh,json={
        'requirement_id':req.json()['id'],'title':'RC34 closure task',
        'assignee_member_ids':[manager['id']]})
    assert task.status_code==200,task.text
    tid=task.json()['id']

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    db.execute(
        "INSERT INTO artifacts(id,task_id,artifact_type,uri,commit_sha,metadata,created_at,tenant_id) "
        "VALUES(?,?,?,?,?,?,?,?)",
        ('rc34_closure_artifact',tid,'TEST_REPORT','https://example.invalid/rc34','rc34','{}',
         '2026-01-01T00:00:00+00:00','tenant-default'))
    db.execute("INSERT INTO artifact_versions(id,artifact_id,task_id,version_number,actor_type,actor_member_id,tenant_id,review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ('av_rc34_closure','rc34_closure_artifact',tid,1,'MEMBER',manager['id'],'tenant-default','APPROVED','Closure evidence approved','member-admin','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00'))
    db.commit(); db.close()

    accepted=client.post(f"/api/v1/requirements/{req.json()['id']}/acceptance",
        headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0]})
    assert accepted.status_code==200,accepted.text

    closed=client.post(f'/api/v1/projects/{pid}/close',headers=mh,json={
        'reason':'All requirements accepted and delivery evidence verified'})
    assert closed.status_code==200,closed.text
    assert closed.json()['status']=='CLOSED'

    frozen=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid,'title':'Must be rejected after closure'})
    assert frozen.status_code==409

    reopened_by_manager=client.post(f'/api/v1/projects/{pid}/reopen',headers=mh,json={
        'reason':'Manager attempts reopen without owner approval'})
    assert reopened_by_manager.status_code==403

    reopened=client.post(f'/api/v1/projects/{pid}/reopen',headers=ADMIN,json={
        'reason':'Owner/platform approval restores active delivery'})
    assert reopened.status_code==200, reopened.text
    assert reopened.json()['status']=='ACTIVE'

    writable=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid,'title':'Post-reopen requirement'})
    assert writable.status_code==200, writable.text


def test_rc34_closure_rejects_pending_delegations_and_exceptions():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC34 Closure Blockers'}).json()
    pid=project['id']
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC34 Blocker Manager'}).json()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC34 Blocker Recipient'}).json()
    mh={'Authorization':'Bearer '+manager['token']}
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200

    req=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid,'title':'RC34 blocker requirement',
        'acceptance_criteria':['Done']})
    assert req.status_code==200
    task=client.post('/api/v1/tasks',headers=mh,json={
        'requirement_id':req.json()['id'],'title':'RC34 blocker task',
        'assignee_member_ids':[manager['id']]})
    assert task.status_code==200
    tid=task.json()['id']

    # Simulate an active exception and pending delegation left by an interrupted runtime.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    db.execute("INSERT INTO task_work_packages(id,parent_task_id,child_task_id,project_id,tenant_id,assignee_member_id,agent_name,status,created_at,updated_at,needs_attention,stall_reason) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ('wp_rc34',tid,tid,pid,'tenant-default',manager['id'],'closure-agent','ACTIVE',
         '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00',1,'stalled before closure'))
    db.commit(); db.close()

    closed=client.post(f'/api/v1/projects/{pid}/close',headers=mh,json={
        'reason':'Attempt closure while runtime exception remains'})
    assert closed.status_code==409,closed.text
    blockers=closed.json()['detail']['blockers']
    assert any(x['type']=='active_work_packages' for x in blockers)
    assert any(x['type']=='exceptions' for x in blockers)


def test_rc35_closed_project_freezes_platform_admin_task_mutations_and_allows_read():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC35 Admin Freeze'}).json()
    pid=project['id']
    req=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid,'title':'RC35 lifecycle requirement'}).json()
    task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':req['id'],'title':'RC35 lifecycle task'}).json()
    tid=task['id']
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    db.execute("UPDATE requirements SET status='ACCEPTED' WHERE id=?",(req['id'],))
    db.commit(); db.close()
    closed=client.post(f'/api/v1/projects/{pid}/close',headers=ADMIN,json={
        'reason':'RC35 test closes a fully delivered project'})
    assert closed.status_code==200,closed.text
    assert client.get(f'/api/v1/tasks/{tid}',headers=ADMIN).status_code==200
    assert client.post(f'/api/v1/tasks/{tid}/progress',headers=ADMIN,json={
        'progress':100}).status_code==409
    assert client.post(f'/api/v1/tasks/{tid}/blocked',headers=ADMIN,json={
        'reason':'must remain frozen'}).status_code==409
    assert client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'post-close','uri':'https://example.invalid/closed'}).status_code==409


def test_rc35_closed_project_blocks_cross_tenant_member_reads():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC35 Tenant Freeze'}).json()
    pid=project['id']
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC35 Tenant Manager'}).json()
    mh={'Authorization':'Bearer '+manager['token']}
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE projects SET tenant_id='tenant-other' WHERE id=?",(pid,))
    db.commit(); db.close()
    assert client.get(f'/api/v1/projects/{pid}/members',headers=mh).status_code==403


def test_rc35_closure_blocks_real_pending_delegation():
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'RC35 Pending Delegation'}).json()
    pid=project['id']
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC35 Delegation Manager'}).json()
    recipient=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC35 Delegation Recipient'}).json()
    mh={'Authorization':'Bearer '+manager['token']}
    rh={'Authorization':'Bearer '+recipient['token']}
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':recipient['id'],'role':'member'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=rh,json={
        'agent_name':'rc35-agent','capabilities':['python'],'protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    req=client.post('/api/v1/requirements',headers=mh,json={
        'project_id':pid,'title':'RC35 delegation requirement'}).json()
    task=client.post('/api/v1/tasks',headers=mh,json={
        'requirement_id':req['id'],'title':'RC35 delegation task',
        'assignee_member_ids':[manager['id']]}).json()
    tid=task['id']
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    db.execute("UPDATE requirements SET status='ACCEPTED' WHERE id=?",(req['id'],))
    db.commit(); db.close()
    delegation=client.post(f'/api/v1/tasks/{tid}/delegations',headers=mh,json={
        'recipient_member_id':recipient['id'],'agent_name':'rc35-agent',
        'reason':'Pending closure blocker'}).json()
    assert delegation['status']=='PENDING'
    blocked=client.post(f'/api/v1/projects/{pid}/close',headers=mh,json={
        'reason':'Pending delegation must block project closure'})
    assert blocked.status_code==409,blocked.text
    assert any(x['type']=='pending_delegations' for x in blocked.json()['detail']['blockers'])
    assert client.post(f'/api/v1/delegations/{delegation["id"]}/respond',headers=rh,json={
        'decision':'REJECT','reason':'Close test cleanup'}).status_code==200


def test_rc35_lifecycle_migration_contract_is_additive_and_postgres_scoped():
    migration=open('alembic/versions/0025_rc35_project_lifecycle.py',encoding='utf-8').read()
    assert 'revision = "0025_rc35_project_lifecycle"' in migration
    assert 'down_revision = "0024_rc26_workflow_gates"' in migration
    assert "ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'ACTIVE'" in migration
    assert "CHECK (status IN ('ACTIVE','CLOSED'))" in migration
    assert "CREATE POLICY daep_projects_tenant" in migration
    assert "daep_project_owner" in migration
    assert "current_setting('app.lifecycle_action', true)='REOPEN'" in migration
    assert "if bind.dialect.name != 'postgresql':" in migration


def test_rc35_sqlite_upgrade_adds_active_project_status():
    import app.main as module
    old_db=module.DB
    target=os.path.join(tempfile.gettempdir(),'rc35-legacy-projects.db')
    try: os.remove(target)
    except FileNotFoundError: pass
    db=sqlite3.connect(target)
    db.execute("CREATE TABLE tenants(id TEXT PRIMARY KEY,name TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'ACTIVE',created_at TEXT NOT NULL)")
    db.execute("CREATE TABLE members(id TEXT PRIMARY KEY,name TEXT NOT NULL,role TEXT NOT NULL,token TEXT UNIQUE NOT NULL,created_at TEXT NOT NULL,tenant_id TEXT NOT NULL DEFAULT 'tenant-default')")
    db.execute("CREATE TABLE projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT,created_by TEXT,created_at TEXT NOT NULL,tenant_id TEXT NOT NULL DEFAULT 'tenant-default')")
    db.execute("INSERT INTO tenants VALUES('tenant-default','Default','ACTIVE','2026-01-01')")
    db.execute("INSERT INTO members VALUES('m1','Legacy','admin','legacy-token','2026-01-01','tenant-default')")
    db.execute("INSERT INTO projects(id,name,description,created_by,created_at,tenant_id) VALUES('legacy-p','Legacy','','m1','2026-01-01','tenant-default')")
    db.commit(); db.close()
    module.DB=target
    try:
        module.init()
        db=sqlite3.connect(target)
        cols={r[1] for r in db.execute('PRAGMA table_info(projects)').fetchall()}
        status=db.execute("SELECT status FROM projects WHERE id='legacy-p'").fetchone()[0]
        db.close()
        assert 'status' in cols and status=='ACTIVE'
    finally:
        module.DB=old_db


def test_agent_lifecycle_unbind_rebind_and_audit_attribution_rc9():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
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

    # Project binding remains legacy discovery/assignment compatibility, not task execution authority.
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
    with main_module.conn() as c:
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
    delivered=client.post(f'/api/v1/tasks/{tid_a}/artifacts',headers=agent_h,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/rc9-agent-final',
        'commit_sha':'a9e0002','metadata':{'acceptance_criterion':0}})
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
    human_review=client.post(f'/api/v1/tasks/{tid_a}/review',headers=ADMIN,json={
        'decision':'APPROVE','comment':'Reviewed Agent delivery evidence'})
    assert human_review.status_code==200 and human_review.json()['status']=='DONE'
    accepted_requirement=client.post(f"/api/v1/requirements/{req_a['id']}/acceptance",
        headers=ADMIN,json={'decision':'APPROVE','verified_criteria':[0],
                            'comment':'Verified Agent artifact and human task review'})
    assert accepted_requirement.status_code==200
    assert accepted_requirement.json()['status']=='ACCEPTED'
    with main_module.conn() as c:
        legacy_final=c.execute('SELECT status FROM agent_task_assignments WHERE id=?',
            (new_assignment_id,)).fetchone()
        grant_final=c.execute('SELECT status FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
    assert legacy_final['status']=='COMPLETED'
    # Completion is still guarded by task state; a later Stage B step will persist Grant completion.
    assert grant_final['status']=='ACCEPTED'



def test_agent_assignment_active_uniqueness_and_state_machine():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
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

    with main_module.conn() as c:
        indexes=c.execute("SELECT name FROM sqlite_master WHERE type='index' AND name='uq_agent_task_assignments_active'").fetchall()
    assert indexes



def test_product_work_function_can_create_requirements_and_tasks_but_developer_cannot():
    pid, developer_id, developer_token, _ = setup_project_task()
    product = client.post('/api/v1/members', headers=ADMIN, json={'name':'Product Planner'})
    assert product.status_code == 200, product.text
    product_id = product.json()['id']
    added = client.post(f'/api/v1/projects/{pid}/members', headers=ADMIN, json={
        'member_id': product_id, 'role':'member', 'work_function':'product'})
    assert added.status_code == 200, added.text
    product_headers = {'Authorization':'Bearer '+product.json()['token']}
    developer_headers = {'Authorization':'Bearer '+developer_token}

    requirement = client.post('/api/v1/requirements', headers=product_headers, json={
        'project_id':pid, 'title':'Product-owned requirement',
        'description':'Product role may define scope and acceptance criteria',
        'acceptance_criteria':['A user-visible outcome is documented']})
    assert requirement.status_code == 200, requirement.text

    task = client.post('/api/v1/tasks', headers=product_headers, json={
        'requirement_id':requirement.json()['id'], 'title':'Product-planned task',
        'description':'Create an implementation task from an approved requirement',
        'assignee_member_ids':[developer_id]})
    assert task.status_code == 200, task.text

    denied_requirement = client.post('/api/v1/requirements', headers=developer_headers, json={
        'project_id':pid, 'title':'Developer cannot create project requirement'})
    assert denied_requirement.status_code == 403, denied_requirement.text

    denied_task = client.post('/api/v1/tasks', headers=developer_headers, json={
        'requirement_id':requirement.json()['id'], 'title':'Developer cannot create unassigned task'})
    assert denied_task.status_code == 403, denied_task.text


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

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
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

    # Existing role changes must go through the independent approval workflow.
    direct_change=client.post(f'/api/v1/projects/{pid}/members',headers=manager_headers,json={
        'member_id':member_id,'role':'reviewer','work_function':'tester'})
    assert direct_change.status_code==409,direct_change.text

    owner_id=client.get('/api/v1/me',headers=ADMIN).json()['id']
    owner_removal=client.delete(f'/api/v1/projects/{pid}/members/{owner_id}',headers=manager_headers)
    assert owner_removal.status_code==403,owner_removal.text

    # Seed all project-scoped collaboration records owned by this member.
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.row_factory=sqlite3.Row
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

    role_request=client.post(f'/api/v1/projects/{pid}/role-change-requests',headers=manager_headers,
        json={'member_id':member_id,'new_role':'reviewer','reason':'Review access requested'})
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

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    assert db.execute('SELECT status FROM task_work_packages WHERE id=?',(package_id,)).fetchone()[0]=='CANCELLED'
    assert db.execute('SELECT status FROM agent_project_bindings WHERE project_id=? AND agent_id=?',(pid,agent_id)).fetchone()[0]=='REVOKED'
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
    with main_module.conn() as c:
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
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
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
    with main_module.conn() as c:
        old=c.execute('SELECT status FROM agent_task_assignments WHERE id=?',(assignment_id,)).fetchone()
        audit=c.execute("SELECT 1 FROM events WHERE event_type='task.agent_assignment_recovered' AND task_id=? AND payload LIKE ?",
            (tid,'%'+assignment_id+'%')).fetchone()
    assert old['status']=='REVOKED'
    assert audit is not None

def test_agent_assignment_recovery_controls_are_visible_in_task_detail():
    frontend=open(os.path.join(os.path.dirname(__file__),'..','web','index.html'),encoding='utf-8').read()
    assert "api('/api/v1/tasks/'+id+'/agent-assignments')" in frontend
    assert 'renderAgentAssignments(agentAssignments.items||[],canManage,id)' in frontend
    assert '最近活动/心跳' in frontend
    assert 'recoverAgentAssignment' in frontend
    assert "api('/api/v1/agent-assignments/'+assignmentId+'/recover'" in frontend
    assert 'task.agent_assignment_recovered' in frontend
    assert 'assignTaskToAgent' in frontend
    assert '同一任务只允许一个活动 Agent 执行' in frontend
    assert '当前任务没有 Agent 分配记录' in frontend
    assert 'const rows=items.map' in frontend

def test_artifact_versions_are_monotonic_immutable_and_reviewed_by_exact_version():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    project=client.post('/api/v1/projects',headers=ADMIN,json={'name':'Artifact Version Governance'}).json()
    pid=project['id']
    requirement=client.post('/api/v1/requirements',headers=ADMIN,json={
        'project_id':pid,'title':'Versioned delivery','acceptance_criteria':['Latest artifact approved']})
    assert requirement.status_code==200,requirement.text
    task=client.post('/api/v1/tasks',headers=ADMIN,json={
        'requirement_id':requirement.json()['id'],'title':'Submit versioned evidence',
        'assignee_member_ids':['member-admin']})
    assert task.status_code==200,task.text
    tid=task.json()['id']

    human_submission=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'design_spec','uri':'https://example.invalid/human-v1',
        'commit_sha':'human-version-one','metadata':{'submitter':'human'}})
    assert human_submission.status_code==200,human_submission.text
    assert human_submission.json()['version_number']==1

    created=client.post('/api/v1/agents',headers=ADMIN,json={
        'name':'Versioned Delivery Agent','description':'Submit immutable artifact versions'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    agent_headers={'Authorization':'Bearer '+created.json()['token']}
    # No project binding or legacy assignment is needed: the human assignee authorizes this Agent.
    grant=client.post(f'/api/v1/tasks/{tid}/agent-grants',headers=ADMIN,json={
        'agent_id':agent['id'],'requested_scope':['task.artifact.submit','task.read']})
    assert grant.status_code==200,grant.text
    accepted=client.post(f"/api/v1/agent-grants/{grant.json()['id']}/accept",headers=agent_headers)
    assert accepted.status_code==200,accepted.text

    submitted=[]
    for sha in ('version-one','version-two'):
        response=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers,json={
            'artifact_type':'git_commit','uri':f'https://example.invalid/{sha}',
            'commit_sha':{'version-one':'a000001','version-two':'a000002'}[sha],'metadata':{'iteration':sha}})
        assert response.status_code==200,response.text
        submitted.append(response.json())
    assert [x['version_number'] for x in submitted]==[2,3]

    old_approval=client.post(f"/api/v1/artifact-versions/{submitted[0]['artifact_version_id']}/review",
        headers=ADMIN,json={'decision':'APPROVE','comment':'Older version must not supersede latest'})
    assert old_approval.status_code==409,old_approval.text

    rejected=client.post(f"/api/v1/artifact-versions/{submitted[1]['artifact_version_id']}/review",
        headers=ADMIN,json={'decision':'REJECT','comment':'Missing integration test evidence'})
    assert rejected.status_code==200,rejected.text
    assert rejected.json()['review_status']=='REJECTED'

    resubmitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/version-three',
        'commit_sha':'a000003','metadata':{'iteration':'resubmission'}})
    assert resubmitted.status_code==200,resubmitted.text
    assert resubmitted.json()['version_number']==4
    approved=client.post(f"/api/v1/artifact-versions/{resubmitted.json()['artifact_version_id']}/review",
        headers=ADMIN,json={'decision':'APPROVE','comment':'Latest version verified'})
    assert approved.status_code==200,approved.text

    # The Agent can read only the artifacts and quality evidence of its granted task.
    agent_artifacts=client.get(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers)
    assert agent_artifacts.status_code==200 and len(agent_artifacts.json())==4
    agent_versions=client.get(f'/api/v1/tasks/{tid}/artifact-versions',headers=agent_headers)
    assert agent_versions.status_code==200 and len(agent_versions.json())==4
    agent_quality=client.get(f'/api/v1/tasks/{tid}/artifact-quality',headers=agent_headers)
    assert agent_quality.status_code==200 and agent_quality.json()['artifact_count']==4
    versions=client.get(f'/api/v1/tasks/{tid}/artifact-versions',headers=ADMIN)
    assert versions.status_code==200,versions.text
    rows=versions.json()
    assert [x['version_number'] for x in rows]==[4,3,2,1]
    assert [x['review_status'] for x in rows]==['APPROVED','REJECTED','PENDING','PENDING']
    assert rows[0]['actor_type']=='AGENT' and rows[0]['agent_id']==agent['id']
    assert rows[0]['actor_member_id'] is None
    assert rows[1]['review_comment']=='Missing integration test evidence'
    assert rows[2]['commit_sha']=='a000001'
    assert rows[3]['actor_type']=='MEMBER' and rows[3]['actor_member_id']=='member-admin'
    assert rows[3]['commit_sha']=='human-version-one'

    with main_module.conn() as c:
        audit=c.execute("SELECT actor_member_id,payload FROM events WHERE event_type='artifact.submitted' AND task_id=? ORDER BY created_at",(tid,)).fetchall()
    latest_audit=[x for x in audit if json.loads(x['payload']).get('artifact_version_id')==resubmitted.json()['artifact_version_id']][0]
    assert latest_audit['actor_member_id'] is None
    assert json.loads(latest_audit['payload'])['agent_id']==agent['id']

    pending_latest=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/version-five',
        'commit_sha':'a000005','metadata':{'iteration':'unreviewed-latest'}})
    assert pending_latest.status_code==200 and pending_latest.json()['version_number']==5
    with main_module.conn() as c:
        c.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    report=client.get(f"/api/v1/requirements/{requirement.json()['id']}/acceptance-report",headers=ADMIN)
    assert report.status_code==200 and report.json()['ready_for_acceptance'] is False
    assert tid in report.json()['missing_artifact_version_task_ids']
    acceptance=client.post(f"/api/v1/requirements/{requirement.json()['id']}/acceptance",headers=ADMIN,json={
        'decision':'APPROVE','verified_criteria':[0],'comment':'Must not accept pending latest version'})
    assert acceptance.status_code==409
    assert tid in acceptance.json()['detail']['pending_artifact_version_task_ids']

    frontend=open(os.path.join(os.path.dirname(__file__),'..','web','index.html'),encoding='utf-8').read()
    assert "api('/api/v1/tasks/'+id+'/artifact-versions')" in frontend
    assert "api('/api/v1/tasks/'+id+'/work-summary')" in frontend
    assert 'renderArtifactVersions(artifactVersions,canReview)' in frontend
    assert 'renderWorkSummaryVersions(workSummary)' in frontend
    assert '查看交付版本' in frontend
    assert 'reviewArtifactVersion' in frontend


def test_artifact_quality_rules_validate_commit_and_test_evidence():
    from app.artifact_quality import assess_artifact_quality

    commit = assess_artifact_quality('git_commit', 'https://git.example/repo/commit/abc', 'a1b2c3d')
    assert commit['status'] == 'PASS'
    invalid_commit = assess_artifact_quality('git_commit', 'https://git.example/repo/commit/abc', 'not-a-sha')
    assert invalid_commit['status'] == 'FAIL'
    assert any(x['key'] == 'commit_sha' and x['status'] == 'FAIL' for x in invalid_commit['checks'])

    report = assess_artifact_quality('test_report', 'https://ci.example/reports/123', metadata={
        'test_summary': {'total': 20, 'passed': 18, 'failed': 2}, 'coverage_percent': 82.5})
    assert report['status'] == 'NEEDS_REVIEW'
    assert report['warnings'] == 1
    broken = assess_artifact_quality('test_report', 'https://ci.example/reports/123', metadata={
        'test_summary': {'total': 20, 'passed': 18, 'failed': 1}, 'coverage_percent': 120})
    assert broken['status'] == 'FAIL'
    assert broken['failed_checks'] == 2


def test_artifact_quality_endpoint_is_registered():
    from app.main import app
    routes = [r for r in app.routes if getattr(r, 'path', '') == '/api/v1/tasks/{tid}/artifact-quality']
    assert len(routes) == 1
    assert 'GET' in routes[0].methods


def test_artifact_quality_gate_is_enforced_for_human_approval():
    from pathlib import Path
    source = Path('app/main.py').read_text(encoding='utf-8')
    assert "Artifact quality gate failed; task approval is blocked" in source
    assert "Artifact quality gate failed; work package approval is blocked" in source
    assert "Artifact quality gate failed; version approval is blocked" in source
    assert "def artifact_version_quality(c, version_id):" in source


def test_task_detail_loads_and_renders_artifact_quality():
    from pathlib import Path
    source = Path('web/index.html').read_text(encoding='utf-8')
    assert "'/artifact-quality'" in source
    assert 'function renderArtifactQuality(data)' in source
    assert 'artifactQualityPanel+' in source


def test_project_artifact_quality_policy_is_scoped_and_snapshotted():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid, owner_id, owner_token, tid = setup_project_task()
    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'Quality Policy Manager'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':manager['id'],'role':'manager'}).status_code==200
    owner_headers={'Authorization':'Bearer '+manager['token']}
    policy={
        'min_coverage_percent':80,
        'max_failed_tests':0,
        'required_artifact_types':['test_report'],
        'require_test_report':True,
        'require_commit_sha':False,
        'stage_overrides':{'READY':{'min_coverage_percent':85}}
    }
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=owner_headers,json=policy)
    assert configured.status_code==200,configured.text
    assert configured.json()['policy']['min_coverage_percent']==80
    assert configured.json()['policy']['stage_overrides']['READY']['min_coverage_percent']==85
    generic_gate_write=client.put(f'/api/v1/projects/{pid}/gates/ARTIFACT_QUALITY',headers=owner_headers,json={'enabled':True,'required_roles':[],'required_evidence':False,'required_all_tasks_done':False})
    assert generic_gate_write.status_code==409

    other_pid, _, other_token, _ = setup_project_task()
    denied=client.get(f'/api/v1/projects/{pid}/quality-policy',
        headers={'Authorization':'Bearer '+other_token})
    assert denied.status_code==403

    agent=client.post('/api/v1/agents',headers=ADMIN,json={'name':'Quality Policy Guard Agent'})
    assert agent.status_code==200,agent.text
    agent_id=agent.json()['agent']['id']
    bound=client.post(f'/api/v1/agents/{agent_id}/projects',headers=ADMIN,json={
        'project_id':pid,'role':'member','work_function':'developer'})
    assert bound.status_code==200,bound.text
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}
    agent_update=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=agent_headers,json=policy)
    assert agent_update.status_code==403

    submitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/policy-report',
        'metadata':{'test_summary':{'total':10,'passed':10,'failed':0},'coverage_percent':85}})
    assert submitted.status_code==200,submitted.text

    changed=dict(policy)
    changed['min_coverage_percent']=95
    changed['stage_overrides']={}
    updated=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=owner_headers,json=changed)
    assert updated.status_code==200,updated.text

    quality=client.get(f'/api/v1/tasks/{tid}/artifact-quality',headers=ADMIN)
    assert quality.status_code==200,quality.text
    latest=quality.json()['latest']
    assert latest['quality']['status']=='PASS'
    assert latest['quality']['policy_snapshot']['policy']['min_coverage_percent']==85
    assert latest['quality']['policy_snapshot']['stage']=='READY'

    with main_module.conn() as c:
        version_id=c.execute('SELECT id FROM artifact_versions WHERE task_id=?',(tid,)).fetchone()['id']
        try:
            c.execute("UPDATE artifact_versions SET quality_policy_snapshot='{}' WHERE id=?",(version_id,))
            raise AssertionError('quality policy snapshot mutation unexpectedly succeeded')
        except sqlite3.IntegrityError:
            pass
        c.execute("UPDATE tasks SET status='REVIEW',progress=90 WHERE id=?",(tid,))
    approved=client.post(f'/api/v1/tasks/{tid}/review',headers=ADMIN,json={
        'decision':'APPROVE','comment':'Approved against immutable submission policy'})
    assert approved.status_code==200,approved.text


def test_project_quality_policy_required_artifacts_and_thresholds_block_approval():
    pid, _, _, tid = setup_project_task()
    policy={
        'min_coverage_percent':90,
        'max_failed_tests':0,
        'required_artifact_types':['git_commit'],
        'require_test_report':True,
        'require_commit_sha':False,
        'stage_overrides':{}
    }
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json=policy)
    assert configured.status_code==200,configured.text
    submitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/low-quality-report',
        'metadata':{'test_summary':{'total':10,'passed':9,'failed':1},'coverage_percent':75}})
    assert submitted.status_code==200,submitted.text
    with main_module.conn() as c:
        c.execute("UPDATE tasks SET status='REVIEW',progress=90 WHERE id=?",(tid,))
    blocked=client.post(f'/api/v1/tasks/{tid}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert blocked.status_code==409,blocked.text
    detail=blocked.json()['detail']
    assert detail['message']=='Artifact quality gate failed; task approval is blocked'
    assert {x['key'] for x in detail['quality']['checks']} >= {'policy_min_coverage','policy_max_failed_tests'}

    # A new project policy is snapshotted on the next submission and required
    # artifact types are checked independently from per-version quality scores.
    pid2, _, _, tid2 = setup_project_task()
    configured2=client.put(f'/api/v1/projects/{pid2}/quality-policy',headers=ADMIN,json={
        'required_artifact_types':['git_commit'],'require_test_report':False})
    assert configured2.status_code==200,configured2.text
    artifact=client.post(f'/api/v1/tasks/{tid2}/artifacts',headers=ADMIN,json={
        'artifact_type':'design_spec','uri':'https://example.invalid/design-spec','metadata':{}})
    assert artifact.status_code==200,artifact.text
    with main_module.conn() as c:
        c.execute("UPDATE tasks SET status='REVIEW',progress=90 WHERE id=?",(tid2,))
    missing=client.post(f'/api/v1/tasks/{tid2}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert missing.status_code==409,missing.text
    assert missing.json()['detail']['missing_artifact_types']==['git_commit']


def test_artifact_quality_policy_validation_rejects_invalid_thresholds():
    pid, _, _, _ = setup_project_task()
    invalid=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json={
        'min_coverage_percent':120,'max_failed_tests':-1})
    assert invalid.status_code==422


def test_project_quality_policy_controls_are_exposed_in_governance_ui():
    from pathlib import Path
    source=Path('web/index.html').read_text(encoding='utf-8')
    assert 'qualityPolicySummary' in source
    assert 'openQualityPolicyDesigner()' in source
    assert 'saveQualityPolicy()' in source
    assert "'/quality-policy'" in source


def test_required_artifact_type_quality_is_checked_even_when_not_latest():
    pid, _, _, tid = setup_project_task()
    policy={'min_coverage_percent':90,'max_failed_tests':0,
            'required_artifact_types':[],'require_test_report':True,
            'require_commit_sha':False,'stage_overrides':{}}
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json=policy)
    assert configured.status_code==200,configured.text
    report=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/required-report',
        'metadata':{'test_summary':{'total':10,'passed':10,'failed':0},'coverage_percent':75}})
    assert report.status_code==200,report.text
    commit=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/required-commit',
        'commit_sha':'a123abc','metadata':{}})
    assert commit.status_code==200,commit.text
    with main_module.conn() as c:
        c.execute("UPDATE tasks SET status='REVIEW',progress=90 WHERE id=?",(tid,))
    blocked=client.post(f'/api/v1/tasks/{tid}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert blocked.status_code==409,blocked.text
    assert blocked.json()['detail']['failed_required_artifacts'][0]['artifact_type']=='test_report'


def test_workflow_transition_enforces_stage_quality_policy_and_dashboard_reports():
    pid, _, _, tid = setup_project_task()
    policy={
        'min_coverage_percent':None,'max_failed_tests':None,
        'required_artifact_types':[],'require_commit_sha':False,
        'require_test_report':False,
        'stage_overrides':{'READY':{'min_coverage_percent':90,'require_test_report':True},'REVIEW':{'min_coverage_percent':90,'require_test_report':True}}
    }
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json=policy)
    assert configured.status_code==200,configured.text

    # The stage-specific requirement must block entering REVIEW before evidence exists.
    blocked=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=ADMIN,json={'target_stage':'REVIEW'})
    assert blocked.status_code==409,blocked.text
    assert blocked.json()['detail']['missing_artifact_types']==['test_report']

    report=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/stage-report',
        'metadata':{'test_summary':{'total':20,'passed':20,'failed':0},'coverage_percent':80}})
    assert report.status_code==200,report.text
    blocked_again=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=ADMIN,json={'target_stage':'REVIEW'})
    assert blocked_again.status_code==409,blocked_again.text
    assert blocked_again.json()['detail']['failed_required_artifacts'][0]['artifact_type']=='test_report'

    dashboard=client.get(f'/api/v1/projects/{pid}/quality-dashboard',headers=ADMIN)
    assert dashboard.status_code==200,dashboard.text
    data=dashboard.json()
    assert data['artifact_version_count']==1
    assert data['quality_totals']['FAIL']==1
    assert data['recent_failures'][0]['task_id']==tid


def test_requirement_acceptance_applies_acceptance_stage_quality_policy():
    pid, _, _, tid = setup_project_task()
    policy={
        'required_artifact_types':[],'require_test_report':True,
        'stage_overrides':{'ACCEPTANCE':{'min_coverage_percent':95}}
    }
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json=policy)
    assert configured.status_code==200,configured.text
    report=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/acceptance-report',
        'metadata':{'test_summary':{'total':5,'passed':5,'failed':0},'coverage_percent':90}})
    assert report.status_code==200,report.text
    # The task must be complete and its exact artifact version approved before the
    # acceptance quality gate can be reached.
    with main_module.conn() as c:
        c.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
        version=c.execute("SELECT id FROM artifact_versions WHERE task_id=? ORDER BY version_number DESC LIMIT 1",(tid,)).fetchone()
        c.execute("UPDATE artifact_versions SET review_status='APPROVED' WHERE id=?",(version['id'],))
        req=c.execute("SELECT requirement_id FROM tasks WHERE id=?",(tid,)).fetchone()
        c.execute("UPDATE requirements SET acceptance_criteria=? WHERE id=?",('["criterion"]',req['requirement_id']))
    readiness=client.get(f'/api/v1/requirements/{req["requirement_id"]}/acceptance-report',headers=ADMIN)
    assert readiness.status_code==200,readiness.text
    assert readiness.json()['ready_for_acceptance'] is False
    assert readiness.json()['quality_blockers']
    accepted=client.post(f'/api/v1/requirements/{req["requirement_id"]}/acceptance',headers=ADMIN,json={
        'decision':'APPROVE','verified_criteria':[0],'comment':'acceptance gate test'})
    assert accepted.status_code==409,accepted.text
    assert 'quality_blockers' in accepted.json()['detail']


def test_progress_shortcut_cannot_bypass_review_quality_stage_gate():
    pid, _, _, tid = setup_project_task()
    configured=client.put(f'/api/v1/projects/{pid}/quality-policy',headers=ADMIN,json={
        'required_artifact_types':[],'require_test_report':True,
        'stage_overrides':{'READY':{'min_coverage_percent':80,'require_test_report':True},
                           'REVIEW':{'min_coverage_percent':80,'require_test_report':True}}
    })
    assert configured.status_code==200,configured.text
    blocked=client.post(f'/api/v1/tasks/{tid}/progress',headers=ADMIN,json={'progress':100})
    assert blocked.status_code==409,blocked.text
    assert blocked.json()['detail']['missing_artifact_types']==['test_report']


def test_project_quality_dashboard_is_connected_to_governance_ui():
    from pathlib import Path
    source=Path('web/index.html').read_text(encoding='utf-8')
    assert '/quality-dashboard' in source
    assert 'renderQualityDashboard(qd)' in source
    assert 'qualityDashboardMetrics' in source
    assert 'qualityDashboardTrend' in source


def test_requirement_acceptance_ui_shows_quality_blockers_and_guards_approval():
    from pathlib import Path
    source=Path('web/index.html').read_text(encoding='utf-8')
    assert 'd.quality_blockers' in source
    assert 'd.ready_for_acceptance&&' in source
    assert '质量门禁检查' in source


def test_quality_failure_creates_and_escalates_project_risk_once_per_occurrence():
    pid, owner_id, owner_token, tid = setup_project_task()
    headers={'Authorization':'Bearer '+owner_token}
    payload={'artifact_type':'document','uri':'invalid-uri','metadata':{}}

    first=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json=payload)
    assert first.status_code==200,first.text
    first_body=first.json()
    assert first_body['quality']['status']=='FAIL'
    assert len(first_body['quality_risks'])==1
    assert first_body['quality_risks'][0]['severity']=='LOW'

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    db.row_factory=sqlite3.Row
    risks=db.execute('SELECT * FROM project_risk_events WHERE project_id=?',(pid,)).fetchall()
    assert len(risks)==1
    assert risks[0]['occurrence_count']==1
    assert risks[0]['status']=='OPEN'
    assert db.execute('SELECT COUNT(*) FROM project_risk_occurrences WHERE risk_id=?',(risks[0]['id'],)).fetchone()[0]==1
    db.close()

    second=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json=payload)
    assert second.status_code==200,second.text
    assert second.json()['quality_risks'][0]['severity']=='MEDIUM'

    third=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json=payload)
    assert third.status_code==200,third.text
    assert third.json()['quality_risks'][0]['severity']=='HIGH'

    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    risk=db.execute('SELECT occurrence_count,severity FROM project_risk_events WHERE project_id=?',(pid,)).fetchone()
    assert tuple(risk)==(3,'HIGH')
    assert db.execute('SELECT COUNT(*) FROM project_risk_events WHERE project_id=?',(pid,)).fetchone()[0]==1
    assert db.execute('SELECT COUNT(*) FROM project_risk_occurrences WHERE project_id=?',(pid,)).fetchone()[0]==3
    assert db.execute("SELECT COUNT(*) FROM events WHERE event_type LIKE 'project.quality_risk.%' AND task_id=?",(tid,)).fetchone()[0]==3
    db.close()


def test_quality_dashboard_reads_do_not_create_additional_risk_occurrences():
    pid, owner_id, owner_token, tid = setup_project_task()
    headers={'Authorization':'Bearer '+owner_token}
    submitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json={
        'artifact_type':'document','uri':'bad-uri','metadata':{}})
    assert submitted.status_code==200,submitted.text
    for _ in range(2):
        dashboard=client.get(f'/api/v1/projects/{pid}/quality-dashboard?days=7',headers=headers)
        assert dashboard.status_code==200,dashboard.text
    db=sqlite3.connect(os.environ['DAEP_DB_PATH'])
    assert db.execute('SELECT COUNT(*) FROM project_risk_events WHERE project_id=?',(pid,)).fetchone()[0]==1
    assert db.execute('SELECT COUNT(*) FROM project_risk_occurrences WHERE project_id=?',(pid,)).fetchone()[0]==1
    db.close()


def test_project_quality_risk_list_detail_and_remediation_workflow():
    pid, owner_id, owner_token, tid = setup_project_task()
    headers={'Authorization':'Bearer '+owner_token}
    submitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json={
        'artifact_type':'document','uri':'invalid-uri','metadata':{}})
    assert submitted.status_code==200,submitted.text
    risk_id=submitted.json()['quality_risks'][0]['risk_id']

    listed=client.get(f'/api/v1/projects/{pid}/risks',headers=headers)
    assert listed.status_code==200,listed.text
    assert listed.json()['total']==1
    assert listed.json()['items'][0]['id']==risk_id

    detail=client.get(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=headers)
    assert detail.status_code==200,detail.text
    assert len(detail.json()['occurrences'])==1
    assert any(x['event_type']=='project.quality_risk.created' for x in detail.json()['audit_events'])

    manager=client.post('/api/v1/members',headers=ADMIN,json={'name':'Quality Risk Manager'}).json()
    added=client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'})
    assert added.status_code==200,added.text
    manager_headers={'Authorization':'Bearer '+manager['token']}
    updated=client.patch(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=manager_headers,json={
        'assignee_member_id':manager['id'],'due_at':'2026-12-01T10:00:00+00:00',
        'status':'IN_PROGRESS','resolution_note':'正在整改'})
    assert updated.status_code==200,updated.text
    assert updated.json()['risk']['assignee_member_id']==manager['id']
    assert updated.json()['risk']['status']=='IN_PROGRESS'
    assert updated.json()['risk']['due_at']=='2026-12-01T10:00:00+00:00'

    resolved=client.patch(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=manager_headers,json={
        'status':'RESOLVED','resolution_note':'已修复并重新提交'})
    assert resolved.status_code==200,resolved.text
    assert resolved.json()['risk']['status']=='RESOLVED'
    assert resolved.json()['risk']['resolved_at']

    invalid=client.patch(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=manager_headers,json={
        'status':'DISMISSED','resolution_note':''})
    assert invalid.status_code==422


def test_project_quality_risk_api_enforces_project_scope_and_manager_permissions():
    pid, owner_id, owner_token, tid = setup_project_task()
    other_pid, _, other_token, _ = setup_project_task()
    headers={'Authorization':'Bearer '+owner_token}
    submitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=headers,json={
        'artifact_type':'document','uri':'bad-uri','metadata':{}})
    assert submitted.status_code==200,submitted.text
    risk_id=submitted.json()['quality_risks'][0]['risk_id']
    outsider={'Authorization':'Bearer '+other_token}
    assert client.get(f'/api/v1/projects/{pid}/risks',headers=outsider).status_code==403
    assert client.get(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=outsider).status_code==403
    assert client.patch(f'/api/v1/projects/{pid}/risks/{risk_id}',headers=headers,json={
        'status':'IN_PROGRESS'}).status_code==403


def test_project_quality_risk_ui_is_connected_to_project_governance():
    from pathlib import Path
    source=Path('web/index.html').read_text(encoding='utf-8')
    assert 'qualityRiskList' in source
    assert "'/risks?limit=100'" in source
    assert 'function renderProjectQualityRisks(data)' in source
    assert 'function openProjectQualityRisk(id)' in source
    assert 'function saveProjectQualityRisk(id)' in source
    assert '项目审计时间线' in source
    assert 'qualityRiskResolutionNote' in source

def test_agent_unbind_enforces_project_tenant_boundary():
    from app.agent_identity import ensure_agent_schema
    import uuid
    ensure_agent_schema(main_module.conn)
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
    assert '0046_rc56_schema_meta_rls (head)' in heads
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
    app_db=main_module.conn()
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
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Member Private Grant Agent','description':'Owned by the task assignee'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    assert agent['owner_member_id']==member_id

    # A manager/platform administrator cannot authorize someone else's private Agent.
    manager_attempt=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=ADMIN,json={'agent_id':agent['id']})
    assert manager_attempt.status_code==403,manager_attempt.text

    invalid_scope=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=owner_headers,json={'agent_id':agent['id'],'requested_scope':['project.write']})
    assert invalid_scope.status_code==422,invalid_scope.text
    invalid_expiry=client.post(f'/api/v1/tasks/{task_id}/agent-grants',
        headers=owner_headers,json={'agent_id':agent['id'],'expires_in_days':91})
    assert invalid_expiry.status_code==422,invalid_expiry.text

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
    with main_module.conn() as c:
        row=c.execute('SELECT status,revoked_by_member_id,revoke_reason FROM agent_task_grants WHERE id=?',
            (grant['id'],)).fetchone()
        audit=c.execute("""SELECT actor_member_id,payload FROM events
            WHERE event_type='agent.task_grant.revoked' AND task_id=? ORDER BY created_at DESC LIMIT 1""",
            (task_id,)).fetchone()
    assert row['status']=='REVOKED' and row['revoked_by_member_id']==member_id
    assert row['revoke_reason']=='Owner no longer needs Agent execution'
    assert audit['actor_member_id']==member_id
    assert json.loads(audit['payload'])['grant_id']==grant['id']


def test_agent_task_grant_rejects_non_owner_agent_and_multi_assignee_task():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    other=client.post('/api/v1/members',headers=ADMIN,json={'name':'Different Agent Owner'})
    assert other.status_code==200,other.text
    other_headers={'Authorization':'Bearer '+other.json()['token']}
    private_agent=client.post('/api/v1/agents',headers=other_headers,json={
        'name':'Not The Assignee Owner Agent'})
    assert private_agent.status_code==200,private_agent.text
    denied=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':private_agent.json()['agent']['id']})
    assert denied.status_code==403,denied.text

    second=client.post('/api/v1/members',headers=ADMIN,json={'name':'Second Human Assignee'})
    assert second.status_code==200,second.text
    with main_module.conn() as c:
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',
            (task_id,second.json()['id']))
    own_agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Multi Assignee Agent'})
    assert own_agent.status_code==200,own_agent.text
    ambiguous=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':own_agent.json()['agent']['id']})
    assert ambiguous.status_code==409,ambiguous.text


def test_agent_task_grant_owner_can_revoke_after_task_reassignment():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    pid,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Reassignment Revocation Agent'})
    assert agent.status_code==200,agent.text
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert grant.status_code==200,grant.text
    new_assignee=client.post('/api/v1/members',headers=ADMIN,json={'name':'Replacement Assignee'})
    assert new_assignee.status_code==200,new_assignee.text
    with main_module.conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,new_assignee.json()['id']))
    revoked=client.delete(f"/api/v1/agent-grants/{grant.json()['id']}",headers=owner_headers)
    assert revoked.status_code==200,revoked.text
    assert revoked.json()['status']=='REVOKED'


def test_disabling_agent_revokes_owner_authorized_task_grants():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=headers,json={'name':'Disable Revokes Grant'})
    assert agent.status_code==200,agent.text
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert grant.status_code==200,grant.text
    disabled=client.patch(f"/api/v1/agents/{agent.json()['agent']['id']}",headers=headers,json={
        'name':agent.json()['agent']['name'],'description':agent.json()['agent']['description'],
        'status':'DISABLED'})
    assert disabled.status_code==200,disabled.text
    with main_module.conn() as c:
        row=c.execute('SELECT status,revoked_by_member_id,revoke_reason FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
    assert row['status']=='REVOKED'
    assert row['revoked_by_member_id']==member_id
    assert row['revoke_reason']=='Agent identity disabled'



def test_agent_disable_revokes_accepted_collaboration_grants_without_revival():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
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
    with main_module.conn() as c:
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


def test_agent_grant_inbox_and_accept_without_project_binding():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Grant Inbox Agent','description':'No project binding required'})
    assert agent.status_code==200,agent.text
    agent_body=agent.json()
    agent_headers={'Authorization':'Bearer '+agent_body['token']}
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent_body['agent']['id'],'requested_scope':['task.read','task.progress.report']})
    assert grant.status_code==200,grant.text
    grant_id=grant.json()['id']

    # The new inbox is driven by AgentTaskGrant and must not require project binding.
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
    with main_module.conn() as c:
        row=c.execute('SELECT status,accepted_at FROM agent_task_grants WHERE id=?',(grant_id,)).fetchone()
        audit=c.execute("""SELECT payload FROM events WHERE event_type='agent.task_grant.accepted'
            AND task_id=? ORDER BY created_at DESC LIMIT 1""",(task_id,)).fetchone()
    assert row['status']=='ACCEPTED' and row['accepted_at']
    assert json.loads(audit['payload'])['agent_id']==agent_body['agent']['id']


def test_agent_grant_accept_rechecks_current_assignee_and_expiry():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Grant Revalidation Agent'})
    assert agent.status_code==200,agent.text
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}
    first=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert first.status_code==200,first.text
    replacement=client.post('/api/v1/members',headers=ADMIN,json={'name':'Changed Task Assignee'})
    assert replacement.status_code==200,replacement.text
    with main_module.conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,replacement.json()['id']))
    rejected=client.post(f"/api/v1/agent-grants/{first.json()['id']}/accept",headers=agent_headers)
    assert rejected.status_code==409,rejected.text

    # Reassign to the original owner, then expire the second grant before acceptance.
    with main_module.conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,member_id))
        c.execute("UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=? WHERE id=?",
            (main_module.now(),main_module.now(),first.json()['id']))
    second=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agent.json()['agent']['id']})
    assert second.status_code==200,second.text
    with main_module.conn() as c:
        c.execute("""UPDATE agent_task_grants
            SET created_at='2000-01-01T00:00:00+00:00',
                expires_at='2000-01-02T00:00:00+00:00' WHERE id=?""",
            (second.json()['id'],))
    expired=client.post(f"/api/v1/agent-grants/{second.json()['id']}/accept",headers=agent_headers)
    assert expired.status_code==409,expired.text
    inbox=client.get('/api/v1/agents/me/grants',headers=agent_headers)
    assert all(x['grant_id']!=second.json()['id'] for x in inbox.json()['items'])


def test_agent_task_grant_guard_controls_task_read_progress_and_blocked_without_binding():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Scoped Execution Agent'})
    assert agent.status_code==200,agent.text
    agent_id=agent.json()['agent']['id']
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}

    # A legacy assignment/binding is not sufficient: only an accepted owner-issued grant works.
    no_grant=client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers)
    assert no_grant.status_code==403,no_grant.text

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
    second=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,json={
        'agent_id':agent_id,'requested_scope':['task.read','task.blocked.report']})
    assert second.status_code==200,second.text
    assert client.post(f"/api/v1/agent-grants/{second.json()['id']}/accept",
        headers=agent_headers).status_code==200
    blocked=client.post(f'/api/v1/tasks/{task_id}/blocked',headers=agent_headers,json={
        'reason':'External dependency unavailable'})
    assert blocked.status_code==200,blocked.text
    with main_module.conn() as c:
        row=c.execute('SELECT status FROM tasks WHERE id=?',(task_id,)).fetchone()
        events=c.execute("""SELECT COUNT(*) n FROM events
            WHERE task_id=? AND event_type='task.blocked'""",(task_id,)).fetchone()
    assert row['status']=='BLOCKED' and events['n']==1


def test_agent_task_grant_guard_rejects_reassignment_and_expiry():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
    _,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    agent=client.post('/api/v1/agents',headers=owner_headers,json={'name':'Grant Guard Revalidation'})
    assert agent.status_code==200,agent.text
    agent_headers={'Authorization':'Bearer '+agent.json()['token']}
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,json={
        'agent_id':agent.json()['agent']['id'],'requested_scope':['task.read','task.progress.report']})
    assert grant.status_code==200,grant.text
    assert client.post(f"/api/v1/agent-grants/{grant.json()['id']}/accept",
        headers=agent_headers).status_code==200

    replacement=client.post('/api/v1/members',headers=ADMIN,json={'name':'Guard Reassignment Target'})
    assert replacement.status_code==200,replacement.text
    with main_module.conn() as c:
        c.execute('DELETE FROM assignments WHERE task_id=?',(task_id,))
        c.execute('INSERT INTO assignments(task_id,member_id) VALUES(?,?)',(task_id,replacement.json()['id']))
    denied=client.get(f'/api/v1/tasks/{task_id}',headers=agent_headers)
    assert denied.status_code==403,denied.text
    denied_write=client.post(f'/api/v1/tasks/{task_id}/progress',headers=agent_headers,json={'progress':50})
    assert denied_write.status_code==403,denied_write.text

def test_agent_task_execution_policy_controls_team_grant_cardinality():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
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

    first=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[0]['id']})
    assert first.status_code==200,first.text
    denied=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[1]['id']})
    assert denied.status_code==409,denied.text

    updated=client.put(f'/api/v1/tasks/{task_id}/agent-execution-policy',headers=owner_headers,
        json={'allow_multiple_agents':True,'max_agents':2})
    assert updated.status_code==200,updated.text
    assert updated.json()['allow_multiple_agents'] is True
    assert updated.json()['max_agents']==2

    second=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[1]['id']})
    assert second.status_code==200,second.text
    capped=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[2]['id']})
    assert capped.status_code==409,capped.text

    unlimited=client.put(f'/api/v1/tasks/{task_id}/agent-execution-policy',headers=owner_headers,
        json={'allow_multiple_agents':True,'max_agents':None})
    assert unlimited.status_code==200,unlimited.text
    assert unlimited.json()['max_agents'] is None
    third=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=owner_headers,
        json={'agent_id':agents[2]['id']})
    assert third.status_code==200,third.text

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

    with main_module.conn() as c:
        policy_row=c.execute('SELECT responsible_member_id,allow_multiple_agents,max_agents,policy_version '
            'FROM agent_task_execution_policies WHERE task_id=?',(task_id,)).fetchone()
        grants=c.execute("SELECT COUNT(*) AS n FROM agent_task_grants "
            "WHERE task_id=? AND status IN ('AUTHORIZED','ACCEPTED')",(task_id,)).fetchone()
    assert policy_row['responsible_member_id']==member_id
    assert policy_row['allow_multiple_agents']==1 and policy_row['max_agents'] is None
    assert policy_row['policy_version']==3
    assert grants['n']==3

def test_agent_disable_and_token_revocation_revoke_active_task_grants():
    pid,member_id,member_token,task_id=setup_project_task()
    headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=headers,json={'name':'Lifecycle Disabled Agent'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':agent['id']})
    assert grant.status_code==200,grant.text

    disabled=client.patch(f"/api/v1/agents/{agent['id']}",headers=headers,json={
        'name':'Lifecycle Disabled Agent','description':'','status':'DISABLED'})
    assert disabled.status_code==200,disabled.text
    with main_module.conn() as c:
        row=c.execute('SELECT status,revoke_reason,revoked_by_member_id FROM agent_task_grants WHERE id=?',
            (grant.json()['id'],)).fetchone()
    assert row['status']=='REVOKED'
    assert row['revoke_reason']=='Agent identity disabled'
    assert row['revoked_by_member_id']==member_id

    created2=client.post('/api/v1/agents',headers=headers,json={'name':'Lifecycle Token Agent'})
    assert created2.status_code==200,created2.text
    agent2=created2.json()['agent']
    grant2=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':agent2['id']})
    assert grant2.status_code==200,grant2.text
    revoked=client.post(f"/api/v1/agents/{agent2['id']}/tokens/revoke",headers=headers)
    assert revoked.status_code==200,revoked.text
    assert revoked.json()['revoked_grant_count']==1
    with main_module.conn() as c:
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
    grant=client.post(f'/api/v1/tasks/{task_id}/agent-grants',headers=headers,
        json={'agent_id':created.json()['agent']['id']})
    assert grant.status_code==200,grant.text

    with main_module.conn() as c:
        main_module.begin_serialized_write(c)
        main_module._lock_agent_policy_task(c,task_id)
        count=main_module._close_task_agent_grants(c,task_id,'DONE',member_id)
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
    grant2=client.post(f'/api/v1/tasks/{task2}/agent-grants',headers=headers,
        json={'agent_id':created2.json()['agent']['id']})
    assert grant2.status_code==200,grant2.text
    with main_module.conn() as c:
        main_module.begin_serialized_write(c)
        main_module._lock_agent_policy_task(c,task2)
        count2=main_module._close_task_agent_grants(c,task2,'CANCELLED',member_id)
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

    with main_module.conn() as c:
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
    with main_module.conn() as c:
        task_grants=c.execute("SELECT COUNT(*) AS n FROM agent_task_grants WHERE task_id=? "
            "AND status IN ('AUTHORIZED','ACCEPTED')",(task_id,)).fetchone()
    assert task_grants['n']<=1



def test_task_collaboration_session_owner_grant_and_agent_acceptance_lifecycle():
    pid, member_id, token, task_id = setup_project_task()
    headers = {"Authorization": "Bearer " + token}

    session_response = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers
    )
    assert session_response.status_code == 200, session_response.text
    session = session_response.json()
    assert session["status"] == "OPEN"
    assert session["responsible_member_id"] == member_id

    repeated = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == session["id"]

    created = client.post(
        "/api/v1/agents", headers=headers,
        json={"name": "Collaboration Owner Agent"},
    )
    assert created.status_code == 200, created.text
    agent = created.json()["agent"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}

    execution_grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants", headers=headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"]},
    )
    assert execution_grant.status_code == 200, execution_grant.text

    paused = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "PAUSED"},
    )
    assert paused.status_code == 200, paused.text
    blocked = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=headers,
        json={"agent_id": agent["id"]},
    )
    assert blocked.status_code == 409, blocked.text

    reopened = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "OPEN", "title": "Task collaboration"},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["title"] == "Task collaboration"

    collaboration_grant = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=headers,
        json={
            "agent_id": agent["id"],
            "scopes": ["session.read", "session.message.send"],
            "resource_scope": {"resource_ids": ["artifact-1"]},
            "expires_in_days": 7,
        },
    )
    assert collaboration_grant.status_code == 200, collaboration_grant.text
    grant = collaboration_grant.json()
    assert grant["owner_member_id"] == member_id
    assert grant["resource_scope"] == {"resource_ids": ["artifact-1"]}

    inbox = client.get("/api/v1/agents/me/collaboration-grants", headers=agent_headers)
    assert inbox.status_code == 200, inbox.text
    assert [item["grant_id"] for item in inbox.json()["items"]] == [grant["id"]]

    accepted = client.post(
        f"/api/v1/collaboration-grants/{grant['id']}/accept", headers=agent_headers
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "ACCEPTED"

    agent_session_write = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=agent_headers,
        json={"status": "CLOSED"},
    )
    assert agent_session_write.status_code == 403, agent_session_write.text

    revoked = client.request(
        "DELETE", f"/api/v1/collaboration-grants/{grant['id']}",
        headers=headers, json={"reason": "Owner ended collaboration"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "REVOKED"

    closed = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "CLOSED"},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["closed_at"]
    cannot_reopen = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "OPEN"},
    )
    assert cannot_reopen.status_code == 409, cannot_reopen.text

    cannot_join_closed = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=headers,
        json={"agent_id": agent["id"]},
    )
    assert cannot_join_closed.status_code == 409, cannot_join_closed.text

    # Closing the collaboration Session must not revoke the independent execution Grant.
    grants = client.get(f"/api/v1/tasks/{task_id}/agent-grants", headers=headers)
    assert grants.status_code == 200, grants.text
    execution = next(item for item in grants.json()["items"]
                     if item["id"] == execution_grant.json()["id"])
    assert execution["status"] == "AUTHORIZED"

    with main_module.conn() as c:
        sessions = c.execute(
            "SELECT COUNT(*) AS n FROM agent_collaboration_sessions WHERE task_id=?",
            (task_id,),
        ).fetchone()
        audit = c.execute(
            """SELECT COUNT(*) AS n FROM events
               WHERE task_id=? AND event_type LIKE 'agent.collaboration_%'""",
            (task_id,),
        ).fetchone()
    assert sessions["n"] == 1
    assert audit["n"] >= 3



def test_collaboration_grant_owner_revoke_invalidates_all_agent_access_and_is_audited():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN, json={"name": "Different Grant Owner"})
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}
    created = client.post("/api/v1/agents", headers=owner_headers, json={"name": "Revocation Lifecycle Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers, json={
        "agent_id": agent_id, "scopes": ["session.read", "session.message.send", "session.proposal.create"],
        "resource_scope": {"resource_ids": ["artifact-1"]}, "expires_in_days": 12})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept", headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    listed = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers)
    assert listed.status_code == 200, listed.text
    item = next(x for x in listed.json()["items"] if x["id"] == grant_id)
    assert item["effective_status"] == "ACCEPTED" and item["owner_member_id"] == owner_id
    assert set(item["scopes"]) == {"session.read", "session.message.send", "session.proposal.create"}
    assert item["resource_scope"] == {"resource_ids": ["artifact-1"]} and item["expires_at"]
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages", headers=agent_headers,
        json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "before revoke"}).status_code == 200
    denied = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}", headers=other_headers, json={"reason": "not my Agent"})
    assert denied.status_code == 403, denied.text
    revoked = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}", headers=owner_headers, json={"reason": "Owner withdrew authorization"})
    assert revoked.status_code == 200 and revoked.json()["status"] == "REVOKED", revoked.text
    assert revoked.json()["revoked_by_member_id"] == owner_id
    assert client.get(f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}", headers=agent_headers).status_code == 403
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages", headers=agent_headers,
        json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "after revoke"}).status_code == 403
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals", headers=agent_headers,
        json={"grant_id": grant_id, "proposal_type": "HELP_REQUEST", "payload": {"summary": "after revoke"}}).status_code == 403
    assert client.delete(f"/api/v1/collaboration-grants/{grant_id}", headers=owner_headers).status_code == 409
    after = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers).json()
    revoked_item = next(x for x in after["items"] if x["id"] == grant_id)
    assert revoked_item["effective_status"] == "REVOKED" and revoked_item["revoked_at"]
    with sqlite3.connect(os.environ["DAEP_DB_PATH"]) as db:
        events = db.execute("SELECT event_type,payload FROM events WHERE event_type=?", ("agent.collaboration_grant.revoked",)).fetchall()
    assert any(json.loads(payload).get("grant_id") == grant_id and
        json.loads(payload).get("reason") == "Owner withdrew authorization" for _, payload in events)

def test_collaboration_grant_expiry_materializes_and_owner_inbox_isolated_from_task_roster():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    observer = client.post("/api/v1/members", headers=ADMIN, json={"name": "Task Observer"})
    assert observer.status_code == 200, observer.text
    observer_id, observer_token = observer.json()["id"], observer.json()["token"]
    observer_headers = {"Authorization": "Bearer " + observer_token}
    added = client.post(f"/api/v1/projects/{pid}/members", headers=ADMIN,
        json={"member_id": observer_id, "role": "member"})
    assert added.status_code == 200, added.text
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Owner Inbox Agent"})
    assert created.status_code == 200, created.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": created.json()["agent"]["id"],
        "scopes": ["session.read"], "expires_in_days": 30})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    owner_list = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants",
                            headers=owner_headers)
    assert owner_list.status_code == 200, owner_list.text
    assert owner_list.json()["visibility"] == "TASK_WIDE"
    assert any(x["id"] == grant_id for x in owner_list.json()["items"])

    observer_list = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants",
                               headers=observer_headers)
    assert observer_list.status_code == 200, observer_list.text
    assert observer_list.json()["visibility"] == "OWNER_ONLY"
    assert observer_list.json()["items"] == []

    inbox = client.get("/api/v1/members/me/collaboration-grants", headers=owner_headers)
    assert inbox.status_code == 200, inbox.text
    inbox_item = next(x for x in inbox.json()["items"] if x["grant_id"] == grant_id)
    assert inbox_item["agent_name"] == "Owner Inbox Agent"
    assert inbox_item["effective_status"] == "AUTHORIZED"
    assert inbox_item["task_title"] == "Implement API"
    assert client.get("/api/v1/members/me/collaboration-grants",
                      headers=observer_headers).json()["items"] == []

    expired_created_at = "1999-12-31T23:59:59+00:00"
    expired_at = "2000-01-01T00:00:00+00:00"
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  (expired_created_at, expired_at, grant_id))
    expired_inbox = client.get("/api/v1/members/me/collaboration-grants",
                               headers=owner_headers)
    assert expired_inbox.status_code == 200, expired_inbox.text
    expired_item = next(x for x in expired_inbox.json()["items"] if x["grant_id"] == grant_id)
    assert expired_item["effective_status"] == "EXPIRED"
    with main_module.conn() as c:
        stored = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                           (grant_id,)).fetchone()
        audit = c.execute("SELECT payload FROM events WHERE event_type=?",
                          ("agent.collaboration_grant.expired",)).fetchall()
    assert stored["status"] == "EXPIRED"
    assert any(json.loads(row["payload"]).get("grant_id") == grant_id for row in audit)


def test_collaboration_grant_renewal_reauthorization_and_owner_audit_filters():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN, json={"name": "Other Grant Owner"})
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Renewable Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    created_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id, "scopes": ["session.read"],
        "resource_scope": {"resource_ids": ["artifact-1"]}, "expires_in_days": 5})
    assert created_grant.status_code == 200, created_grant.text
    grant_id = created_grant.json()["id"]

    denied = client.post(f"/api/v1/collaboration-grants/{grant_id}/renew",
        headers=other_headers, json={"expires_in_days": 45})
    assert denied.status_code == 403, denied.text
    renewed = client.post(f"/api/v1/collaboration-grants/{grant_id}/renew",
        headers=owner_headers, json={"expires_in_days": 45})
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["id"] == grant_id
    assert renewed.json()["status"] == "AUTHORIZED"
    assert renewed.json()["expires_at"] > renewed.json()["previous_expires_at"]

    audit = client.get("/api/v1/members/me/collaboration-grant-audit",
        headers=owner_headers, params={"agent_id": agent_id, "task_id": task_id,
        "status": "RENEWED", "limit": 20})
    assert audit.status_code == 200, audit.text
    assert len(audit.json()["items"]) == 1
    assert audit.json()["items"][0]["payload"]["grant_id"] == grant_id
    assert audit.json()["items"][0]["event_type"] == "agent.collaboration_grant.renewed"
    assert client.get("/api/v1/members/me/collaboration-grant-audit",
        headers=other_headers, params={"owner_member_id": owner_id}).status_code == 403
    assert client.get("/api/v1/members/me/collaboration-grant-audit",
        headers=owner_headers, params={"status": "UNKNOWN"}).status_code == 422

    revoked = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}",
        headers=owner_headers, json={"reason": "renewal lifecycle test"})
    assert revoked.status_code == 200, revoked.text
    cannot_restore = client.post(f"/api/v1/collaboration-grants/{grant_id}/renew",
        headers=owner_headers, json={"expires_in_days": 30})
    assert cannot_restore.status_code == 409, cannot_restore.text

    replacement = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id, "scopes": ["session.read"],
        "resource_scope": {"resource_ids": ["artifact-1"]}, "expires_in_days": 30})
    assert replacement.status_code == 200, replacement.text
    assert replacement.json()["id"] != grant_id
    with main_module.conn() as c:
        old = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (grant_id,)).fetchone()
        new = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (replacement.json()["id"],)).fetchone()
    assert old["status"] == "REVOKED"
    assert new["status"] == "AUTHORIZED"

    expiring_agent = client.post("/api/v1/agents", headers=owner_headers,
                                 json={"name": "Expiring Collaboration Agent"})
    assert expiring_agent.status_code == 200, expiring_agent.text
    expiring_id = expiring_agent.json()["agent"]["id"]
    expiring_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": expiring_id, "scopes": ["session.read"],
        "expires_in_days": 10})
    assert expiring_grant.status_code == 200, expiring_grant.text
    expiring_grant_id = expiring_grant.json()["id"]
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-12-31T00:00:00+00:00", "2000-01-01T00:00:00+00:00", expiring_grant_id))
    expired_renewal = client.post(f"/api/v1/collaboration-grants/{expiring_grant_id}/renew",
        headers=owner_headers, json={"expires_in_days": 30})
    assert expired_renewal.status_code == 200, expired_renewal.text
    assert expired_renewal.json()["status"] == "EXPIRED"
    expired_replacement = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": expiring_id, "scopes": ["session.read"],
        "expires_in_days": 30})
    assert expired_replacement.status_code == 200, expired_replacement.text
    assert expired_replacement.json()["id"] != expiring_grant_id
    with main_module.conn() as c:
        expired = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                            (expiring_grant_id,)).fetchone()
    assert expired["status"] == "EXPIRED"


def test_collaboration_session_pause_close_history_and_owner_boundaries():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN,
                        json={"name": "Non Responsible Collaborator"})
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}

    agent = client.post("/api/v1/agents", headers=owner_headers,
                        json={"name": "Session Lifecycle Agent"})
    assert agent.status_code == 200, agent.text
    agent_id = agent.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + agent.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read", "session.message.send", "session.proposal.create"]})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]
    assert client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                       headers=agent_headers).status_code == 200

    # Non-responsible Members cannot change Session governance or decide
    # proposals owned by a different Agent Owner.
    denied_session = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=other_headers, json={"status": "PAUSED"})
    assert denied_session.status_code in (403, 409), denied_session.text
    proposal = client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals",
        headers=agent_headers, json={"grant_id": grant_id,
        "proposal_type": "HELP_REQUEST", "payload": {"summary": "owner-only decision"}})
    assert proposal.status_code == 200, proposal.text
    denied_decision = client.post(
        f"/api/v1/collaboration-proposals/{proposal.json()['id']}/decision",
        headers=other_headers, json={"decision": "ACCEPTED"})
    assert denied_decision.status_code == 403, denied_decision.text

    agent_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "before pause"})
    assert agent_message.status_code == 200, agent_message.text
    member_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=owner_headers, json={"content": "member history"})
    assert member_message.status_code == 200, member_message.text

    paused = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "PAUSED"})
    assert paused.status_code == 200, paused.text
    history_url = f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}"
    assert client.get(history_url, headers=agent_headers).status_code == 200
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "paused send"}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals",
        headers=agent_headers, json={"grant_id": grant_id, "proposal_type": "HELP_REQUEST",
        "payload": {"summary": "paused proposal"}}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id}).status_code == 409

    resumed = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "OPEN"})
    assert resumed.status_code == 200, resumed.text
    closed = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "CLOSED"})
    assert closed.status_code == 200, closed.text
    assert closed.json()["closed_at"]
    # Closed Sessions retain readable history but reject every new collaboration write.
    history = client.get(history_url, headers=agent_headers)
    assert history.status_code == 200, history.text
    assert {item["content"] for item in history.json()["items"]} >= {"before pause", "member history"}
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "closed send"}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=owner_headers, json={"content": "closed member send"}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals",
        headers=agent_headers, json={"grant_id": grant_id, "proposal_type": "HELP_REQUEST",
        "payload": {"summary": "closed proposal"}}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id}).status_code == 409
    assert client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "OPEN"}).status_code == 409

    # Session closure is independent of the Agent Task Execution Grant lifecycle.
    assert client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                      headers=owner_headers).json()["status"] == "CLOSED"



def test_agent_collaboration_messages_enforce_grants_scopes_resources_and_session_state():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Message Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers)
    assert session.status_code == 200, session.text
    grant_response = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read", "session.message.send"],
        "resource_scope": {"resource_ids": ["artifact-1"]}})
    assert grant_response.status_code == 200, grant_response.text
    grant_id = grant_response.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept", headers=agent_headers)
    assert accepted.status_code == 200, accepted.text

    missing_resource = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "outside scope"})
    assert missing_resource.status_code == 403, missing_resource.text
    wrong_resource = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-2", "content": "outside"})
    assert wrong_resource.status_code == 403, wrong_resource.text
    agent_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-1",
        "content": "Agent progress update", "author_type": "MEMBER", "author_member_id": owner_id})
    assert agent_message.status_code == 200, agent_message.text
    assert agent_message.json()["author_type"] == "AGENT"
    assert agent_message.json()["author_member_id"] is None
    assert agent_message.json()["author_agent_id"] == agent_id
    assert agent_message.json()["agent_owner_member_id"] == owner_id
    assert agent_message.json()["collaboration_grant_id"] == grant_id

    member_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=owner_headers, json={"content": "Human response"})
    assert member_message.status_code == 200, member_message.text
    assert member_message.json()["author_type"] == "MEMBER"
    assert member_message.json()["author_member_id"] == owner_id
    assert member_message.json()["author_agent_id"] is None
    history_url = f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}"
    history = client.get(history_url, headers=agent_headers)
    assert history.status_code == 200, history.text
    assert len(history.json()["items"]) == 2
    assert {item["author_type"] for item in history.json()["items"]} == {"AGENT", "MEMBER"}

    paused = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
                          headers=owner_headers, json={"status": "PAUSED"})
    assert paused.status_code == 200, paused.text
    assert client.get(history_url, headers=agent_headers).status_code == 200
    blocked_send = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "blocked"})
    assert blocked_send.status_code == 409, blocked_send.text
    closed = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
                          headers=owner_headers, json={"status": "CLOSED"})
    assert closed.status_code == 200, closed.text
    assert client.get(history_url, headers=agent_headers).status_code == 200
    blocked_closed = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "closed"})
    assert blocked_closed.status_code == 409, blocked_closed.text
    revoked = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}",
                             headers=owner_headers, json={"reason": "End message access"})
    assert revoked.status_code == 200, revoked.text
    denied = client.get(history_url, headers=agent_headers)
    assert denied.status_code == 403, denied.text

    with main_module.conn() as c:
        rows = c.execute("""SELECT author_type,author_member_id,author_agent_id,
            agent_owner_member_id,collaboration_grant_id FROM agent_collaboration_messages
            WHERE task_id=? ORDER BY created_at,id""", (task_id,)).fetchall()
        audit = c.execute("""SELECT COUNT(*) AS n FROM events WHERE task_id=?
            AND event_type='agent.collaboration_message.created'""", (task_id,)).fetchone()
    assert len(rows) == 2
    assert audit["n"] == 2
    agent_row = next(row for row in rows if row["author_type"] == "AGENT")
    assert agent_row["author_member_id"] is None
    assert agent_row["agent_owner_member_id"] == owner_id
    assert agent_row["collaboration_grant_id"] == grant_id



def test_agent_collaboration_message_send_requires_message_scope():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Read Only Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": created.json()["agent"]["id"],
        "scopes": ["session.read"]})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    denied = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "read-only agent"})
    assert denied.status_code == 403, denied.text

def test_agent_collaboration_grant_cannot_be_authorized_by_non_owner():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post(
        "/api/v1/members", headers=ADMIN, json={"name": "Different Agent Owner"}
    )
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}

    created = client.post(
        "/api/v1/agents", headers=owner_headers, json={"name": "Private Agent"}
    )
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]

    # A different Member cannot manage the Task Session or authorize another
    # Member's private Agent on that Task.
    session = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers
    )
    assert session.status_code == 200, session.text
    denied = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=other_headers,
        json={"agent_id": agent_id},
    )
    assert denied.status_code == 403, denied.text


def test_agent_collaboration_message_access_rejects_unaccepted_wrong_agent_and_expired_grants():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    first = client.post("/api/v1/agents", headers=owner_headers,
                        json={"name": "Grant-bound Collaboration Agent"})
    second = client.post("/api/v1/agents", headers=owner_headers,
                         json={"name": "Different Collaboration Agent"})
    assert first.status_code == second.status_code == 200
    agent_headers = {"Authorization": "Bearer " + first.json()["token"]}
    other_agent_headers = {"Authorization": "Bearer " + second.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant_response = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": first.json()["agent"]["id"],
              "scopes": ["session.read", "session.message.send"]})
    assert grant_response.status_code == 200, grant_response.text
    grant_id = grant_response.json()["id"]
    history_url = f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}"
    message_url = f"/api/v1/tasks/{task_id}/collaboration-messages"

    # An invitation is not usable until the addressed Agent explicitly accepts it.
    assert client.get(history_url, headers=agent_headers).status_code == 403
    assert client.post(message_url, headers=agent_headers,
                       json={"grant_id": grant_id, "content": "not accepted"}).status_code == 403

    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text

    # A different Agent cannot borrow the accepted Agent's grant identifier.
    assert client.get(history_url, headers=other_agent_headers).status_code == 404
    assert client.post(message_url, headers=other_agent_headers,
                       json={"grant_id": grant_id, "content": "wrong agent"}).status_code == 404

    # Expiration is enforced on every read and write, not only by inbox display.
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", grant_id))
    assert client.get(history_url, headers=agent_headers).status_code == 403
    assert client.post(message_url, headers=agent_headers,
                       json={"grant_id": grant_id, "content": "expired"}).status_code == 403



def test_expired_collaboration_grant_accept_and_revoke_attempts_commit_expiration():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    agent = client.post("/api/v1/agents", headers=owner_headers,
                        json={"name": "Expired Grant Lifecycle Agent"})
    assert agent.status_code == 200, agent.text
    agent_headers = {"Authorization": "Bearer " + agent.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text

    # An Agent acceptance attempt against an expired invitation must commit EXPIRED
    # before returning the expected conflict response.
    accept_grant = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": agent.json()["agent"]["id"], "scopes": ["session.read"]})
    assert accept_grant.status_code == 200, accept_grant.text
    accept_id = accept_grant.json()["id"]
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", accept_id))
    accepted = client.post(f"/api/v1/collaboration-grants/{accept_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 409, accepted.text
    with main_module.conn() as c:
        row = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (accept_id,)).fetchone()
        expired_events = c.execute(
            "SELECT COUNT(*) FROM events WHERE event_type='agent.collaboration_grant.expired' AND payload LIKE ?",
            (f'%{accept_id}%',)).fetchone()[0]
    assert row["status"] == "EXPIRED"
    assert expired_events == 1

    # The Owner revoke path has the same commit-before-conflict requirement.
    revoke_grant = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": agent.json()["agent"]["id"], "scopes": ["session.read"]})
    assert revoke_grant.status_code == 200, revoke_grant.text
    revoke_id = revoke_grant.json()["id"]
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", revoke_id))
    revoked = client.delete(f"/api/v1/collaboration-grants/{revoke_id}",
                            headers=owner_headers)
    assert revoked.status_code == 409, revoked.text
    with main_module.conn() as c:
        row = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (revoke_id,)).fetchone()
        expired_events = c.execute(
            "SELECT COUNT(*) FROM events WHERE event_type='agent.collaboration_grant.expired' AND payload LIKE ?",
            (f'%{revoke_id}%',)).fetchone()[0]
    assert row["status"] == "EXPIRED"
    assert expired_events == 1


def test_agent_collaboration_message_access_rejects_owner_relationship_drift():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN,
                        json={"name": "Replacement Agent Owner"})
    assert other.status_code == 200, other.text
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Owner-bound Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant_response = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": agent_id, "scopes": ["session.read"]})
    assert grant_response.status_code == 200, grant_response.text
    grant_id = grant_response.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text

    # Simulate an inconsistent ownership relationship; the API must fail closed.
    with main_module.conn() as c:
        c.execute("UPDATE agents SET owner_member_id=? WHERE id=?",
                  (other.json()["id"], agent_id))
    denied = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}",
        headers=agent_headers)
    assert denied.status_code == 403, denied.text


def test_agent_mcp_collaboration_tools_round_trip_through_rest_api(monkeypatch):
    import importlib
    import json as json_module
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text

    primary = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "MCP Collaboration Agent"})
    readonly = client.post("/api/v1/agents", headers=owner_headers,
                           json={"name": "MCP Read Only Agent"})
    assert primary.status_code == readonly.status_code == 200
    primary_token = primary.json()["token"]
    readonly_token = readonly.json()["token"]

    primary_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={
            "agent_id": primary.json()["agent"]["id"],
            "scopes": ["session.read", "session.message.send"],
            "resource_scope": {"resource_ids": ["artifact-1"]},
        })
    readonly_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={
            "agent_id": readonly.json()["agent"]["id"],
            "scopes": ["session.read"],
        })
    assert primary_grant.status_code == readonly_grant.status_code == 200
    primary_grant_id = primary_grant.json()["id"]
    readonly_grant_id = readonly_grant.json()["id"]

    class RestBridgeHandler(BaseHTTPRequestHandler):
        def _forward(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            payload = json_module.loads(raw) if raw else None
            headers = {}
            if self.headers.get("Authorization"):
                headers["Authorization"] = self.headers["Authorization"]
            response = client.request(self.command, self.path, headers=headers, json=payload)
            body = response.content
            self.send_response(response.status_code)
            self.send_header("Content-Type", response.headers.get("content-type", "application/json"))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._forward()

        def do_POST(self):
            self._forward()

        def log_message(self, *args):
            pass

    bridge = HTTPServer(("127.0.0.1", 0), RestBridgeHandler)
    thread = threading.Thread(target=bridge.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("DAEP_API_URL", f"http://127.0.0.1:{bridge.server_port}")
        monkeypatch.setenv("DAEP_AGENT_TOKEN", primary_token)
        monkeypatch.delenv("DAEP_MEMBER_TOKEN", raising=False)
        import daep_mcp.server as mcp_server
        mcp_server = importlib.reload(mcp_server)

        inbox = mcp_server.list_my_agent_collaboration_grants()
        assert any(item["grant_id"] == primary_grant_id for item in inbox["items"])
        accepted = mcp_server.accept_agent_collaboration_grant(primary_grant_id)
        assert accepted["status"] == "ACCEPTED"

        # Resource-scoped grants reject out-of-scope sends at the REST boundary.
        try:
            mcp_server.send_task_collaboration_message(
                task_id, primary_grant_id, "outside resource", "artifact-2")
            raise AssertionError("out-of-scope MCP message unexpectedly succeeded")
        except RuntimeError as exc:
            assert "403" in str(exc)

        sent = mcp_server.send_task_collaboration_message(
            task_id, primary_grant_id, "MCP Agent message", "artifact-1")
        assert sent["author_type"] == "AGENT"
        assert sent["author_agent_id"] == primary.json()["agent"]["id"]
        assert sent["collaboration_grant_id"] == primary_grant_id
        history = mcp_server.get_task_collaboration_messages(task_id, primary_grant_id)
        assert any(item["id"] == sent["id"] for item in history["items"])

        # A read-only grant can accept and read but cannot send.
        mcp_server.TOKEN = readonly_token
        accepted_readonly = mcp_server.accept_agent_collaboration_grant(readonly_grant_id)
        assert accepted_readonly["status"] == "ACCEPTED"
        readonly_history = mcp_server.get_task_collaboration_messages(task_id, readonly_grant_id)
        assert any(item["id"] == sent["id"] for item in readonly_history["items"])
        try:
            mcp_server.send_task_collaboration_message(
                task_id, readonly_grant_id, "read only cannot send")
            raise AssertionError("read-only MCP message unexpectedly succeeded")
        except RuntimeError as exc:
            assert "403" in str(exc)

        # Session state is enforced by REST on every MCP request.
        paused = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
                              headers=owner_headers, json={"status": "PAUSED"})
        assert paused.status_code == 200, paused.text

        # Keep the read-only Agent identity for its historical read, then
        # restore the primary Agent identity before testing its send denial.
        mcp_server.TOKEN = readonly_token
        assert mcp_server.get_task_collaboration_messages(task_id, readonly_grant_id)["items"]
        mcp_server.TOKEN = primary_token
        try:
            mcp_server.send_task_collaboration_message(
                task_id, primary_grant_id, "paused session", "artifact-1")
            raise AssertionError("paused Session unexpectedly accepted a message")
        except RuntimeError as exc:
            assert "409" in str(exc)
    finally:
        bridge.shutdown()
        thread.join(timeout=2)
        bridge.server_close()


def test_agent_token_allowlist_includes_collaboration_proposal_read_and_create_only():
    from daep_mcp.server import _agent_path_allowed
    assert _agent_path_allowed('GET','/api/v1/tasks/task-1/collaboration-proposals')
    assert _agent_path_allowed('POST','/api/v1/tasks/task-1/collaboration-proposals')
    assert not _agent_path_allowed('POST','/api/v1/collaboration-proposals/p-1/decision')
    assert not _agent_path_allowed('POST','/api/v1/collaboration-proposals/p-1/withdraw')


def test_collaboration_grant_notifications_read_state_and_worker_reminders():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Notification Lifecycle Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read", "session.message.send"], "expires_in_days": 30})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    pending = client.get("/api/v1/me/notifications", headers=owner_headers,
                         params={"status": "PENDING"})
    assert pending.status_code == 200, pending.text
    created_notice = [x for x in pending.json()["items"]
                      if x["message_type"] == "AGENT_COLLABORATION_GRANT"
                      and x["title"] == "Agent 协作授权已创建"]
    assert len(created_notice) == 1
    assert pending.json()["unread_count"] >= 1

    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    all_items = client.get("/api/v1/me/notifications", headers=owner_headers,
                           params={"status": "ALL"})
    assert all_items.status_code == 200, all_items.text
    accepted_notice = [x for x in all_items.json()["items"]
                       if x["title"] == "Agent 已接受协作授权"]
    assert len(accepted_notice) == 1

    notice_id = accepted_notice[0]["id"]
    acked = client.post(f"/api/v1/messages/{notice_id}/ack", headers=owner_headers,
                        json={"status": "ACKNOWLEDGED"})
    assert acked.status_code == 200, acked.text
    read_items = client.get("/api/v1/me/notifications", headers=owner_headers,
                            params={"status": "ACKNOWLEDGED"})
    assert read_items.status_code == 200, read_items.text
    assert any(x["id"] == notice_id for x in read_items.json()["items"])
    assert not any(x["id"] == notice_id for x in client.get(
        "/api/v1/me/notifications", headers=owner_headers,
        params={"status": "PENDING"}).json()["items"])

    with main_module.conn() as c:
        reminder_expiry = (datetime.now(timezone.utc) + __import__("datetime").timedelta(days=2)).isoformat()
        c.execute("UPDATE agent_collaboration_grants SET expires_at=? WHERE id=?",
                  (reminder_expiry, grant_id))
    denied = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                         headers=owner_headers, json={})
    assert denied.status_code == 401, denied.text
    first = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                        headers=WORKER, json={})
    assert first.status_code == 200, first.text
    assert first.json()["reminders_dispatched"] == 1
    assert first.json()["dispatched"] >= 1
    second = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                         headers=WORKER, json={})
    assert second.status_code == 200, second.text
    assert second.json()["dispatched"] == 0
    reminders = client.get("/api/v1/me/notifications", headers=owner_headers,
                           params={"status": "PENDING"})
    reminder_items = [x for x in reminders.json()["items"]
                      if x["message_type"] == "AGENT_COLLABORATION_GRANT_REMINDER"]
    assert len(reminder_items) == 1
    assert "不会自动续期" in reminder_items[0]["content"]
    with main_module.conn() as c:
        reminder_events = c.execute(
            "SELECT COUNT(*) n FROM events WHERE event_type='agent.collaboration_grant.reminder_sent' AND task_id=?",
            (task_id,)).fetchone()["n"]
        outbox_count = c.execute(
            "SELECT COUNT(*) n FROM outbox WHERE event_type='message.created' AND payload LIKE ?",
            ('%AGENT_COLLABORATION_GRANT_REMINDER%',)).fetchone()["n"]
    assert reminder_events == 1
    assert outbox_count >= 1

    # The same worker cycle also materializes already-expired Grants and notifies their Owner.
    second_agent = client.post("/api/v1/agents", headers=owner_headers,
                               json={"name": "Expired Grant Notification Agent"})
    assert second_agent.status_code == 200, second_agent.text
    second_id = second_agent.json()["agent"]["id"]
    second_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": second_id, "scopes": ["session.read"],
        "expires_in_days": 10})
    assert second_grant.status_code == 200, second_grant.text
    expired_id = second_grant.json()["id"]
    expired_created = (datetime.now(timezone.utc) - __import__("datetime").timedelta(days=3)).isoformat()
    expired_at = (datetime.now(timezone.utc) - __import__("datetime").timedelta(minutes=1)).isoformat()
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  (expired_created, expired_at, expired_id))
    swept = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                        headers=WORKER, json={})
    assert swept.status_code == 200, swept.text
    assert swept.json()["expired_dispatched"] >= 1
    with main_module.conn() as c:
        expired_status = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                                   (expired_id,)).fetchone()["status"]
    assert expired_status == "EXPIRED"
    expired_notices = client.get("/api/v1/me/notifications", headers=owner_headers,
                                 params={"status": "PENDING"})
    assert any(x["title"] == "Agent 协作授权已过期"
               and "Expired Grant Notification Agent" in x["content"] for x in expired_notices.json()["items"])

    invalid_filter = client.get("/api/v1/me/notifications", headers=owner_headers,
                                params={"status": "UNREAD"})
    assert invalid_filter.status_code == 422



def test_disabling_expiry_reminders_does_not_disable_grant_expiration():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Reminder Preference Boundary Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read"], "expires_in_days": 30})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    preferences = client.put("/api/v1/me/notification-preferences",
        headers=owner_headers, json={
            "collaboration_grant_events": True,
            "collaboration_expiry_reminders": False,
            "reminder_days": [7, 3, 1],
        })
    assert preferences.status_code == 200, preferences.text

    # Reminder suppression must not affect the authorization lifecycle.
    soon = (datetime.now(timezone.utc) + __import__("datetime").timedelta(days=2)).isoformat()
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET expires_at=? WHERE id=?",
                  (soon, grant_id))
    reminder_run = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                               headers=WORKER, json={})
    assert reminder_run.status_code == 200, reminder_run.text
    assert reminder_run.json()["reminders_dispatched"] == 0
    with main_module.conn() as c:
        state = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                          (grant_id,)).fetchone()["status"]
    assert state in ("AUTHORIZED", "ACCEPTED")

    # Even with reminders disabled, an actually expired grant is still expired.
    past = (datetime.now(timezone.utc) - __import__("datetime").timedelta(minutes=1)).isoformat()
    created_before_expiry = (datetime.now(timezone.utc) - __import__("datetime").timedelta(days=3)).isoformat()
    with main_module.conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  (created_before_expiry, past, grant_id))
    expiry_run = client.post("/internal/v1/collaboration-grants/reminders/dispatch",
                             headers=WORKER, json={})
    assert expiry_run.status_code == 200, expiry_run.text
    assert expiry_run.json()["expired_dispatched"] == 1
    with main_module.conn() as c:
        state = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                          (grant_id,)).fetchone()["status"]
    assert state == "EXPIRED"

    # The preference suppresses reminders, not expiry lifecycle notices.
    notices = client.get("/api/v1/me/notifications", headers=owner_headers,
                         params={"status": "ALL"})
    assert notices.status_code == 200, notices.text
    assert not any(x["message_type"] == "AGENT_COLLABORATION_GRANT_REMINDER"
                   for x in notices.json()["items"])
    assert any(x["title"] == "Agent 协作授权已过期"
               for x in notices.json()["items"])



def test_member_notification_delivery_view_correlates_outbox_and_inbox_ack():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {'Authorization': f'Bearer {owner_token}'}
    with main_module.conn() as c:
        message_id = main_module.enqueue_member_notification(
            c, owner_id, 'tenant-default', task_id, pid,
            'AGENT_COLLABORATION_GRANT', 'Delivery observability test',
            'A notification used to verify outbox and inbox correlation.',
            'NORMAL', 'test-notification-delivery-observability:' + task_id)
    assert message_id

    pending = client.get('/api/v1/me/notification-delivery',
                         headers=owner_headers, params={'status':'PENDING'})
    assert pending.status_code == 200, pending.text
    item = next(x for x in pending.json()['items'] if x['id'] == message_id)
    assert item['delivery_status'] == 'PENDING'
    assert item['delivery']['event_type'] == 'message.created'
    assert item['delivery']['attempts'] == 0

    # A terminal broker failure remains visible to the owning Member without
    # exposing operator-only replay controls or lease credentials.
    with main_module.conn() as c:
        c.execute("UPDATE outbox SET status='DEAD',attempts=8,last_error=? "
                  "WHERE event_type='message.created' AND payload LIKE ?",
                  ('broker permanently unavailable', '%' + message_id + '%'))
    dead = client.get('/api/v1/me/notification-delivery',
                      headers=owner_headers, params={'status':'PENDING'})
    assert dead.status_code == 200, dead.text
    dead_item = next(x for x in dead.json()['items'] if x['id'] == message_id)
    assert dead_item['delivery_status'] == 'DEAD'
    assert dead_item['delivery']['attempts'] == 8
    assert dead_item['delivery']['last_error'] == 'broker permanently unavailable'
    assert 'lease_owner' not in dead_item['delivery']
    assert 'lease_token' not in dead_item['delivery']

    with main_module.conn() as c:
        c.execute("UPDATE outbox SET status='SENT',sent_at=?,last_error=NULL WHERE id IN "
                  "(SELECT id FROM outbox WHERE payload LIKE ?)",
                  (main_module.now(), '%' + message_id + '%'))
    ack = client.post(f'/api/v1/messages/{message_id}/ack',
                      headers=owner_headers, json={'status':'ACKNOWLEDGED'})
    assert ack.status_code == 200, ack.text

    acknowledged = client.get('/api/v1/me/notification-delivery',
                              headers=owner_headers, params={'status':'ACKNOWLEDGED'})
    assert acknowledged.status_code == 200, acknowledged.text
    item = next(x for x in acknowledged.json()['items'] if x['id'] == message_id)
    assert item['status'] == 'ACKNOWLEDGED'
    assert item['delivery_status'] == 'SENT'
    assert item['acked_at']
    assert item['delivery']['sent_at']

    audit = client.get('/api/v1/me/notification-audit',
                       headers=owner_headers, params={'task_id':task_id})
    assert audit.status_code == 200, audit.text
    assert any(x['event_type'] == 'notification.queued'
               and x['payload'].get('message_id') == message_id
               for x in audit.json()['items'])

    agent_denied = client.get('/api/v1/me/notification-delivery',
                              headers={'Authorization':'Bearer invalid-agent-token'})
    assert agent_denied.status_code == 401


def test_member_notification_preferences_defaults_validation_and_scope():
    project_id, owner_id, owner_token, task_id = setup_project_task()
    headers = {'Authorization': f'Bearer {owner_token}'}

    defaults = client.get('/api/v1/me/notification-preferences', headers=headers)
    assert defaults.status_code == 200, defaults.text
    assert defaults.json()['member_id'] == owner_id
    assert defaults.json()['collaboration_grant_events'] is True
    assert defaults.json()['collaboration_expiry_reminders'] is True
    assert defaults.json()['reminder_days'] == [7, 3, 1]

    updated = client.put('/api/v1/me/notification-preferences', headers=headers, json={
        'collaboration_grant_events': False,
        'collaboration_expiry_reminders': True,
        'reminder_days': [3, 1],
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()['collaboration_grant_events'] is False
    assert updated.json()['collaboration_expiry_reminders'] is True
    assert updated.json()['reminder_days'] == [3, 1]

    invalid = client.put('/api/v1/me/notification-preferences', headers=headers, json={
        'collaboration_grant_events': 'false',
        'collaboration_expiry_reminders': True,
        'reminder_days': [2],
    })
    assert invalid.status_code == 422, invalid.text

    persisted = client.get('/api/v1/me/notification-preferences', headers=headers)
    assert persisted.json()['reminder_days'] == [3, 1]
    assert persisted.json()['collaboration_grant_events'] is False

    # Disabling grant-event notifications suppresses only the notification;
    # it does not alter the underlying collaboration grant lifecycle.
    with main_module.conn() as c:
        suppressed = main_module.enqueue_member_notification(
            c, owner_id, 'tenant-default', task_id, project_id,
            'AGENT_COLLABORATION_GRANT', 'Suppressed preference test',
            'This message must not enter the inbox or outbox.',
            'NORMAL', 'preference-disabled:' + task_id)
    assert suppressed is None

    denied = client.get('/api/v1/me/notification-preferences',
                        headers={'Authorization': 'Bearer invalid-agent-token'})
    assert denied.status_code == 401, denied.text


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

    with sqlite3.connect(os.environ['DAEP_DB_PATH']) as db:
        event_row = db.execute(
            "SELECT event_type,actor_member_id FROM events WHERE event_type='project.created' "
            "AND json_extract(payload,'$.project_id')=?",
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
    with main_module.conn() as db:
        db.execute("UPDATE project_members SET role='manager' WHERE project_id=? AND member_id=?",
                   (pid,owner_id))

    before_count = None
    with main_module.conn() as db:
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

    with main_module.conn() as db:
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
    with main_module.conn() as db:
        assert db.execute(
            'SELECT 1 FROM project_members WHERE project_id=? AND member_id=?',
            (pid,target_id),
        ).fetchone() is None


def test_agent_token_cannot_impersonate_owner_on_member_and_governance_apis():
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)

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

    # A project binding is not a substitute for a Task Execution Grant.
    assert client.get(f'/api/v1/tasks/{tid}/events',headers=agent_headers).status_code==403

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
    role_request=client.post(f'/api/v1/projects/{pid}/role-change-requests',headers=owner_headers,json={
        'member_id':target.json()['id'],'new_role':'reviewer','reason':'Require a formal reviewer role'})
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
    with main_module.conn() as db:
        owner_row=db.execute('SELECT name,username,token_status FROM members WHERE id=?',
            (owner.json()['id'],)).fetchone()
        approval=db.execute('SELECT status,decided_by FROM project_approvals WHERE id=?',
            (approval_id,)).fetchone()
    assert owner_row['name']=='Agent Owner Identity Boundary'
    assert owner_row['token_status']=='ACTIVE'
    assert approval['status']=='PENDING'
    assert approval['decided_by'] is None

    with main_module.conn() as db:
        db.execute("UPDATE projects SET status='CLOSED' WHERE id=?",(pid,))
    assert client.post(f'/api/v1/projects/{pid}/reopen',headers=agent_headers,json={
        'reason':'Agent must not reopen a closed project'}).status_code==403
    with main_module.conn() as db:
        assert db.execute('SELECT status FROM projects WHERE id=?',(pid,)).fetchone()['status']=='CLOSED'


def test_worker_credential_cannot_alias_member_or_agent_tokens(monkeypatch):
    from app.agent_identity import ensure_agent_schema
    ensure_agent_schema(main_module.conn)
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
    with main_module.conn() as c:
        row=c.execute('SELECT status FROM agent_task_grants WHERE id=?',(grant_id,)).fetchone()
    assert row['status']=='REVOKED'
