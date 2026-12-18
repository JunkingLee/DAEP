import json
from app.main import app
from app.core.database.connection import conn
from app.core.database.context import _agent_ctx
from app.workflow.engine.transitions import record_task_review_stage
from tests.api_support import ADMIN, client, setup_project_task, bind_agent_to_task_project
from tests.technical_acceptance_support import scope_technical_task, technical_approve, technical_proof


def test_agent_collaboration_proposal_full_lifecycle_and_human_decision_boundary():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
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

    with conn() as db:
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
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {'Authorization': f'Bearer {owner_token}'}

    created = client.post('/api/v1/agents', headers=owner_headers, json={
        'name':'Permanent Execution Agent','description':'permanent execution grant test'})
    assert created.status_code == 200, created.text
    agent = created.json()['agent']
    agent_headers = {'Authorization': f"Bearer {created.json()['token']}"}

    bind_agent_to_task_project(agent['id'], task_id)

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

    revoked = client.request('DELETE', f"/api/v1/agent-grants/{payload['id']}",
                              headers=owner_headers, json={'reason':'Permanent grant lifecycle test'})
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()['status'] == 'REVOKED'

def test_task_review_cannot_bypass_current_workflow_agent_artifact_acceptance():
    pid, developer_id, developer_token, tid = setup_project_task()
    reviewer = client.post('/api/v1/members', headers=ADMIN, json={'name':'Agent Artifact Reviewer'}).json()
    added = client.post(f'/api/v1/projects/{pid}/members', headers=ADMIN, json={
        'member_id': reviewer['id'], 'role': 'reviewer'})
    assert added.status_code == 200, added.text

    with conn() as c:
        project = c.execute('SELECT tenant_id FROM projects WHERE id=?', (pid,)).fetchone()
        run = c.execute("""SELECT id FROM workflow_runs
            WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
            ORDER BY started_at DESC LIMIT 1""", (project['tenant_id'], pid, tid)).fetchone()
        assert run, 'Task creation must create its active Workflow Run'
        stamp = '2026-12-09T00:00:00+00:00'
        c.execute("""INSERT INTO workflow_agent_executions
            (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
             initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
             retry_delay_seconds,result_json,created_at,updated_at,worker_outcome)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ('wfexec_review_gate', project['tenant_id'], pid, tid, run['id'], 'IMPLEMENT',
             'default', developer_id, 'review-gate-test', 'PLANNED', 300, 0, 0, '{}',
             stamp, stamp, 'SUCCEEDED'))
        c.execute("""INSERT INTO workflow_agent_execution_artifacts
            (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,
             title,uri,metadata_json,review_status,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            ('wfart_review_gate', project['tenant_id'], 'wfexec_review_gate', pid, tid,
             'delivery', 'test_report', 'Agent test report',
             'https://example.invalid/agent-report', '{}', 'PENDING', stamp))
        c.execute("UPDATE tasks SET status='REVIEW',progress=100 WHERE id=?", (tid,))
        record_task_review_stage(c,pid,tid,reviewer['id'],stamp,'test fixture review request')

    reviewer_headers = {'Authorization': 'Bearer ' + reviewer['token']}
    blocked = client.post(f'/api/v1/tasks/{tid}/review', headers=reviewer_headers,
                          json={'decision':'APPROVE','comment':'Must respect Agent artifact gate'})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()['detail']['gate_key'] == 'AGENT_EXECUTION_ACCEPTANCE'
    assert blocked.json()['detail']['blockers'][0]['pending_artifact_ids'] == ['wfart_review_gate']

    artifact_review = client.post(
        f'/api/v1/projects/{pid}/workflow-agent-executions/wfexec_review_gate/artifacts/wfart_review_gate/review',
        headers=reviewer_headers, json={'decision':'APPROVE','comment':'Human verified'})
    assert artifact_review.status_code == 200, artifact_review.text
    approved = client.post(f'/api/v1/tasks/{tid}/review', headers=reviewer_headers,
                           json={'decision':'APPROVE','comment':'Agent deliverable accepted'})
    assert approved.status_code == 200, approved.text
    assert approved.json()['status'] == 'DONE'



def test_orchestrated_agent_stage_exit_requires_success_and_human_approved_artifacts():
    from fastapi import HTTPException
    import pytest

    pid, developer_id, _, tid = setup_project_task()
    snapshot = [
        {'key':'OPEN','name':'Agent 执行','order':1,'approval_role':'none',
         'next_keys':['REVIEW'],'node_config':{'node_type':'AGENT'}},
        {'key':'REVIEW','name':'人工审核','order':2,'approval_role':'reviewer',
         'next_keys':['DONE']},
        {'key':'DONE','name':'完成','order':3,'approval_role':'none','next_keys':[]},
    ]
    stamp = '2026-12-09T00:00:00+00:00'
    with conn() as c:
        project = c.execute('SELECT tenant_id FROM projects WHERE id=?',(pid,)).fetchone()
        run = c.execute("""SELECT id FROM workflow_runs
            WHERE tenant_id=? AND project_id=? AND task_id=?""",
            (project['tenant_id'],pid,tid)).fetchone()
        assert run, 'Task setup must create its owning Workflow Run'
        c.execute("""UPDATE workflow_runs SET status='ACTIVE',current_stage_key='OPEN',
            workflow_snapshot_json=?,updated_at=? WHERE id=?""",
            (json.dumps(snapshot,ensure_ascii=False),stamp,run['id']))
        run_id=run['id']
        c.execute("""INSERT INTO workflow_agent_executions
            (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
             initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
             retry_delay_seconds,result_json,created_at,updated_at,worker_outcome)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ('wfexec_orchestrator_gate',project['tenant_id'],pid,tid,run_id,
             'OPEN','engineering.default',developer_id,'orchestrator-gate','PLANNED',
             300,0,0,'{}',stamp,stamp,'SUCCEEDED'))
        c.execute("""INSERT INTO workflow_agent_execution_artifacts
            (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,
             title,uri,metadata_json,review_status,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            ('wfart_orchestrator_gate',project['tenant_id'],'wfexec_orchestrator_gate',
             pid,tid,'delivery','test_report','Agent test report',
             'https://example.invalid/orchestrator-report','{}','PENDING',stamp))

        with pytest.raises(HTTPException) as blocked:
            app.state.services.workflow["enforce_orchestrated_stage_exit"](c,pid,tid,'REVIEW')
        assert blocked.value.status_code == 409
        assert blocked.value.detail['gate_key'] == 'WORKFLOW_ORCHESTRATION'
        assert blocked.value.detail['orchestration']['decision'] == 'WAITING_FOR_HUMAN_ACCEPTANCE'

        c.execute("UPDATE workflow_agent_execution_artifacts SET review_status='APPROVED' WHERE id=?",
                  ('wfart_orchestrator_gate',))
        ready = app.state.services.workflow["enforce_orchestrated_stage_exit"](c,pid,tid,'REVIEW')
        assert ready['decision'] == 'READY_FOR_NEXT_STAGE'
        assert ready['next_stage_key'] == 'REVIEW'

        with pytest.raises(HTTPException) as wrong_target:
            app.state.services.workflow["enforce_orchestrated_stage_exit"](c,pid,tid,'DONE')
        assert wrong_target.value.status_code == 409
        assert wrong_target.value.detail['expected_target_stage'] == 'REVIEW'


def test_agent_cannot_review_accept_or_close_and_disable_revokes_grants():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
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
    bind_agent_to_task_project(agent['id'], tid)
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
    scope = scope_technical_task(tid)
    assert client.get(f'/api/v1/tasks/{tid}', headers=ah).json()['technical_acceptance']['criteria'] == scope['criteria']
    assert client.put(f'/api/v1/tasks/{tid}/technical-acceptance-scope',headers=ah,json={
        'baseline_sha256':scope['baseline_sha256'],'criterion_ids':[],'reason':'Requires project manager'}).status_code==403
    artifact=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=ADMIN,json={
        'artifact_type':'test_report','uri':'https://example.invalid/governance-proof',
        'commit_sha':'governance-proof','technical_acceptance':technical_proof(scope),
        'metadata':{'verified':True,'test_summary':{'total':1,'passed':1,'failed':0}}})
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
    with conn() as c:
        state=c.execute("SELECT status FROM agent_task_assignments WHERE id=?",(assignment_id,)).fetchone()
        grant_state=c.execute("SELECT status FROM agent_task_grants WHERE id=?",(task_grant.json()['id'],)).fetchone()
        token_state=c.execute("SELECT status FROM agent_tokens WHERE agent_id=?",(agent['id'],)).fetchone()
    assert state['status']=='REVOKED'
    assert grant_state['status']=='REVOKED'
    assert token_state['status']=='REVOKED'

    reenabled=client.patch(f"/api/v1/agents/{agent['id']}",headers=owner_headers,json={
        'name':agent['name'],'description':agent['description'],'status':'ACTIVE'})
    assert reenabled.status_code==200,reenabled.text
    technical_approve(artifact.json()['artifact_version_id'], scope)
    human_review=client.post(f'/api/v1/tasks/{tid}/review',headers=ADMIN,json={'decision':'APPROVE'})
    assert human_review.status_code==200,human_review.text
    assert client.get('/api/v1/mcp/context',headers=ah).status_code==401
    assert client.get('/api/v1/agents/me/tasks',headers=ah).status_code==401


def test_agent_task_assignment_is_identity_scoped_and_revocable():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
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
    bind_agent_to_task_project(agent['id'], tid)
    task_grant=client.post(f'/api/v1/tasks/{tid}/agent-grants',headers=owner_headers,json={
        'agent_id':agent['id'],'requested_scope':['task.read','task.progress.report']})
    assert task_grant.status_code==200,task_grant.text
    assert client.post(f"/api/v1/agent-grants/{task_grant.json()['id']}/accept",headers=ah).status_code==200
    progress=client.post(f'/api/v1/tasks/{tid}/progress',headers=ah,json={'progress':25,'note':'Agent execution'})
    assert progress.status_code==200,progress.text
    import json
    with conn() as c:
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
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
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
    with conn() as c:
        agent_state=c.execute("SELECT status FROM agents WHERE id=?",(agent['id'],)).fetchone()
        token_state=c.execute("SELECT status FROM agent_tokens WHERE agent_id=?",(agent['id'],)).fetchone()
        assignment_state=c.execute("SELECT status FROM agent_task_assignments WHERE id=?",(assignment_id,)).fetchone()
    assert agent_state['status']=='DISABLED'
    assert token_state['status']=='REVOKED'
    assert assignment_state['status']=='REVOKED'

    enabled=client.post(f'/api/v1/members/{owner_id}/enable',headers=ADMIN)
    assert enabled.status_code==200,enabled.text
    assert client.get('/api/v1/mcp/context',headers=agent_headers).status_code==401
    with conn() as c:
        assert c.execute("SELECT status FROM agents WHERE id=?",(agent['id'],)).fetchone()['status']=='DISABLED'



def test_disabling_agent_owner_account_revokes_collaboration_grants():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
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
    with conn() as c:
        row=c.execute("""SELECT status,revoked_at,revoked_by_member_id,revoke_reason
            FROM agent_collaboration_grants WHERE id=?""",(grant_id,)).fetchone()
    assert row['status']=='REVOKED' and row['revoked_at']
    admin_id=client.get('/api/v1/me',headers=ADMIN).json()['id']
    assert row['revoked_by_member_id']==admin_id
    assert row['revoke_reason']=='Agent owner account disabled'

    enabled=client.post(f'/api/v1/members/{owner_id}/enable',headers=ADMIN)
    assert enabled.status_code==200,enabled.text
    assert client.get('/api/v1/mcp/context',headers=agent_headers).status_code==401
    with conn() as c:
        assert c.execute("SELECT status FROM agents WHERE id=?",(agent['id'],)).fetchone()['status']=='DISABLED'
        assert c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
            (grant_id,)).fetchone()['status']=='REVOKED'


def test_agent_unbind_revokes_legacy_assignment_but_not_owner_task_grant():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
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
    bind_agent_to_task_project(agent['id'], task_id)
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
    with conn() as c:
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
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
    project_id,member_id,member_token,task_id=setup_project_task()
    owner_headers={'Authorization':'Bearer '+member_token}
    created=client.post('/api/v1/agents',headers=owner_headers,json={
        'name':'Token Lifecycle Agent','description':'Token rotation and revocation contract'})
    assert created.status_code==200,created.text
    agent=created.json()['agent']
    original=created.json()['token']
    assert created.json()['token_once'] is True
    original_headers={'Authorization':'Bearer '+original}

    bind_agent_to_task_project(agent['id'], task_id)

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
    from app.core.auth.agents import authenticate_agent_token
    prior_agent_context=_agent_ctx.get()
    identity=authenticate_agent_token(conn,original)
    assert identity['agent_id']==agent['id']
    assert _agent_ctx.get()==prior_agent_context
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
    with conn() as c:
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
    with conn() as c:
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

    with conn() as c:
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
