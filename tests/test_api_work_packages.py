import json
from app.core.database.connection import conn
from tests.api_support import ADMIN, client, setup_project_task, bind_agent_to_task_project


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
    with conn() as c:
        child_run=c.execute("SELECT current_stage_key FROM workflow_runs WHERE project_id=? AND task_id=?",
                             (pid,child)).fetchone()
        assert child_run and child_run['current_stage_key']=='REVIEW'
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
    with conn() as c:
        parent_run=c.execute("SELECT current_stage_key FROM workflow_runs WHERE project_id=? AND task_id=?",
                              (pid,parent_id)).fetchone()
        assert parent_run and parent_run['current_stage_key']=='REVIEW'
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
    db=conn()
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
    bind_agent_to_task_project(old_identity.json()['agent']['id'], child)
    old_grant=client.post(f'/api/v1/tasks/{child}/agent-grants',headers=old_headers,
        json={'agent_id':old_identity.json()['agent']['id']})
    assert old_grant.status_code==200,old_grant.text

    reassigned=client.post(f'/api/v1/work-packages/{package_id}/reassign',headers=ADMIN,json={
        'assignee_member_id':new_member['id'],'agent_name':'replacement-agent','reason':'Original Agent has been inactive'})
    assert reassigned.status_code==200 and reassigned.json()['needs_attention'] is False
    assert reassigned.json()['revoked_agent_assignment_count']==1
    with conn() as c:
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
    bind_agent_to_task_project(new_identity.json()['agent']['id'], child)
    new_grant=client.post(f'/api/v1/tasks/{child}/agent-grants',headers=new_headers,
        json={'agent_id':new_identity.json()['agent']['id']})
    assert new_grant.status_code==200,new_grant.text
    bind_agent_to_task_project(old_identity.json()['agent']['id'], child)
    stale_owner=client.post(f'/api/v1/tasks/{child}/agent-grants',headers=old_headers,
        json={'agent_id':old_identity.json()['agent']['id']})
    assert stale_owner.status_code==403,stale_owner.text
    assert client.post(f'/api/v1/tasks/{child}/progress',headers=identity_agent_h,json={
        'progress':50,'note':'Old Agent after human takeover'}).status_code==403
    db=conn()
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
    with conn() as c:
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
    db=conn()
    req_id=db.execute('SELECT requirement_id FROM tasks WHERE id=?',(parent_id,)).fetchone()[0]
    db.close()
    unclaimed=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':req_id,'title':'Unclaimed follow-up','assignee_member_ids':[]})
    assert unclaimed.status_code==200
    mh={'Authorization':'Bearer '+token}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'coord-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    package=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'Stalled coordination package','assignee_member_id':member_id,'agent_name':'coord-agent'})
    assert package.status_code==200
    db=conn()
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
