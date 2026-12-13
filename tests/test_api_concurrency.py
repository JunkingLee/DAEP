import json
from app.core.database.connection import conn
from tests.api_support import ADMIN, WORKER, client, setup_project_task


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

    with conn() as db:
        row=db.execute('SELECT status FROM task_delegations WHERE id=?',(delegation_id,)).fetchone()
        assert row[0] == successful[0]['status']


def test_rc26_stage13_concurrent_delegation_expiry_does_not_duplicate_audit():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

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

    db=conn()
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

    with conn() as db:
        row=db.execute('SELECT status,task_id FROM messages WHERE id=?',(mid,)).fetchone()
        assert row==('ACKNOWLEDGED',task_id)
