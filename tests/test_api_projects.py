from app.core.database.connection import conn
from tests.api_support import ADMIN, client, setup_project_task
from tests.technical_acceptance_support import scope_technical_task, technical_approve, technical_proof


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

def test_rc19_project_health_detects_sla_overdue_and_dependency_blockers():
    pid,member_id,token,parent_id=setup_project_task()
    db=conn()
    req_id=db.execute('SELECT requirement_id FROM tasks WHERE id=?',(parent_id,)).fetchone()[0]
    db.close()
    dep=client.post('/api/v1/tasks',headers=ADMIN,json={'requirement_id':req_id,'title':'External prerequisite','assignee_member_ids':[member_id]})
    assert dep.status_code==200
    mh={'Authorization':'Bearer '+token}
    assert client.post(f'/api/v1/projects/{pid}/agents/register',headers=mh,json={'agent_name':'health-agent','protocols':['mcp'],'status':'AVAILABLE'}).status_code==200
    overdue=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'SLA package','assignee_member_id':member_id,'agent_name':'health-agent','sla_seconds':300})
    blocked=client.post(f'/api/v1/tasks/{parent_id}/work-packages',headers=ADMIN,json={'title':'Dependent package','assignee_member_id':member_id,'agent_name':'health-agent','dependencies':[dep.json()['id']]})
    assert overdue.status_code==200 and blocked.status_code==200
    db=conn()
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
    db=conn()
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
    duplicate_decision=client.post(
        f'/api/v1/projects/{pid}/approvals/{approval_id}/decision',
        headers=owner_h,
        json={'decision':'APPROVE','reason':'Duplicate decision must be rejected'},
    )
    assert duplicate_decision.status_code==409, duplicate_decision.text
    members=client.get(f'/api/v1/projects/{pid}/members',headers=ADMIN).json()
    assert next(x for x in members if x['id']==member_id)['project_role']=='manager'
    third=client.post('/api/v1/members',headers=ADMIN,json={'name':'Third project member'}).json()
    assert client.post(f'/api/v1/projects/{pid}/members',headers=ADMIN,json={'member_id':third['id'],'role':'member'}).status_code==200
    manager_h={'Authorization':'Bearer '+token}
    forbidden_grant=client.post(f'/api/v1/projects/{pid}/members',headers=manager_h,json={'member_id':third['id'],'role':'manager'})
    assert forbidden_grant.status_code==409
    rejected_req=client.post(f'/api/v1/projects/{pid}/role-change-requests',headers=manager_h,json={'member_id':third['id'],'new_role':'manager','reason':'Request manager access'})
    assert rejected_req.status_code==200
    rejected_id=rejected_req.json()['approval_id']
    manager_decision=client.post(
        f'/api/v1/projects/{pid}/approvals/{rejected_id}/decision',
        headers=manager_h,
        json={'decision':'APPROVE','reason':'Manager must not approve role changes'},
    )
    assert manager_decision.status_code==403, manager_decision.text
    rejected=client.post(f'/api/v1/projects/{pid}/approvals/{rejected_id}/decision',headers=owner_h,json={'decision':'REJECT','reason':'Not required at this time'})
    assert rejected.status_code==200 and rejected.json()['status']=='REJECTED'

    pending = client.post(f'/api/v1/projects/{pid}/role-change-requests', headers=ADMIN, json={
        'member_id': third['id'], 'new_role': 'manager', 'reason': 'A new request for the independent owner',
    })
    assert pending.status_code == 200, pending.text
    pending_id = pending.json()['approval_id']

    other_pid, other_member_id, _, _ = setup_project_task()
    other_project_request = client.post(f'/api/v1/projects/{other_pid}/role-change-requests', headers=ADMIN, json={
        'member_id': other_member_id, 'new_role': 'manager', 'reason': 'Different project',
    })
    assert other_project_request.status_code == 200, other_project_request.text

    def list_approvals(headers, query=''):
        response = client.get(f'/api/v1/projects/{pid}/approvals{query}', headers=headers)
        assert response.status_code == 200, response.text
        return {item['id']: item for item in response.json()['items']}

    history = list_approvals(owner_h, '?status=ALL')
    assert {key: row['status'] for key, row in history.items()} == {
        approval_id: 'APPROVED', rejected_id: 'REJECTED', pending_id: 'PENDING',
    }
    assert all(row['project_id'] == pid for row in history.values())
    assert {key for key, row in history.items() if row['can_decide']} == {pending_id}
    assert list_approvals(owner_h) == list_approvals(owner_h, '?status=PENDING') == {pending_id: history[pending_id]}
    assert set(list_approvals(owner_h, '?status=REJECTED')) == {rejected_id}
    assert not list_approvals(ADMIN)[pending_id]['can_decide']  # Platform admin requested it.
    assert not list_approvals(manager_h)[pending_id]['can_decide']
    audit=client.get(f'/api/v1/projects/{pid}/audit',headers=ADMIN)
    assert audit.status_code==200 and any(x['event_type']=='project.role_change.approved' for x in audit.json()['items'])
    csv=client.get(f'/api/v1/projects/{pid}/audit.csv',headers=ADMIN)
    assert csv.status_code==200 and 'text/csv' in csv.headers['content-type'] and 'project.role_change.approved' in csv.text
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'Audit outsider'}).json()
    assert client.get(f'/api/v1/projects/{pid}/audit',headers={'Authorization':'Bearer '+outsider['token']}).status_code==403


def test_rc25_dependency_updates_enforce_project_scope_and_prevent_cycles():
    pid, member_id, member_token, first_id = setup_project_task()
    db=conn()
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
    with conn() as db:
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
    db=conn()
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
        ('Tester','reviewer','tester'),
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
        'enabled':True,'required_roles':['reviewer'],'required_evidence':True,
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

    scope = scope_technical_task(tid, headers=manager_h)
    evidence=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=tester_h,json={
        'artifact_type':'test_report','uri':'https://example.invalid/full-e2e-report',
        'technical_acceptance':technical_proof(scope),
        'commit_sha':'full-e2e-test','metadata':{'test_summary':{'total':12,'passed':12,'failed':0}}})
    assert evidence.status_code==200,evidence.text
    assert client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=tester_h,
        json={'target_stage':'REVIEW'}).status_code==200
    technical_approve(evidence.json()['artifact_version_id'], scope, headers=reviewer_h)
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
    parent_scope = scope_technical_task(parent_id, headers=owner_h)
    for child in (api_child, test_child):
        child_scope = client.get(f'/api/v1/tasks/{child}', headers=owner_h).json()['technical_acceptance']
        assert child_scope['work_package'] and child_scope['state'] == 'UNSCOPED_REQUIRED'
        unsupported = client.put(f'/api/v1/tasks/{child}/technical-acceptance-scope', headers=owner_h, json={
            'baseline_sha256': child_scope['baseline_sha256'], 'criterion_ids': ['AC-01'], 'reason': 'No independent Run'})
        assert unsupported.status_code == 409, unsupported.text
        assert scope_technical_task(child, headers=owner_h, ids=[], reason='Supports the parent bundle')['state'] == 'NOT_APPLICABLE'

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
        'technical_acceptance':technical_proof(parent_scope),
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
    premature_close=client.post(f'/api/v1/tasks/{parent_id}/review',headers=owner_h,json={
        'decision':'APPROVE','comment':'Child DONE does not confirm the parent bundle'})
    assert premature_close.status_code==409,premature_close.text
    technical_approve(parent_artifact.json()['artifact_version_id'], parent_scope, headers=owner_h)
    closed=client.post(f'/api/v1/tasks/{parent_id}/review',headers=owner_h,json={
        'decision':'APPROVE','comment':'Both member deliveries and parent technical evidence accepted'})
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
    from pathlib import Path
    api_root=Path(__file__).resolve().parents[1] / 'app'
    api_source=(api_root / 'main.py').read_text(encoding='utf-8') + (api_root / 'api' / 'requirements' / 'crud.py').read_text(encoding='utf-8')
    assert "@app.get('/api/v1/requirements/{rid}/acceptance-report')" in api_source
    assert "@app.post('/api/v1/requirements/{rid}/acceptance')" in api_source
    frontend_root=Path(__file__).resolve().parents[1]
    assert (frontend_root / 'web2.0' / 'src' / 'App.vue').is_file()
    assert not (frontend_root / 'web').exists()


def test_role_management_separates_direct_grants_and_independent_self_requests():
    from concurrent.futures import ThreadPoolExecutor

    pid, target_id, target_token, _ = setup_project_task()
    base = f'/api/v1/projects/{pid}'
    self_path = base + '/role-change-requests/self'
    direct_path = base + f'/members/{target_id}/role'
    target_headers = {'Authorization': f'Bearer {target_token}'}

    def project_member(name, role):
        row = client.post('/api/v1/members', headers=ADMIN, json={'name': name}).json()
        added = client.post(base + '/members', headers=ADMIN, json={'member_id': row['id'], 'role': role})
        assert added.status_code == 200, added.text
        return row['id'], {'Authorization': 'Bearer ' + row['token']}

    manager_id, manager_headers = project_member('Direct role administrator', 'manager')
    reviewer_id, reviewer_headers = project_member('Other project reviewer', 'reviewer')

    def current_role(member_id):
        rows = client.get(base + '/members', headers=ADMIN).json()
        return next(item['project_role'] for item in rows if item['id'] == member_id)

    def change(path, headers, old, new, reason='Independent audit evidence'):
        return client.patch(path, headers=headers, json={'expected_role': old, 'new_role': new, 'reason': reason})

    assert change(direct_path, target_headers, 'member', 'reviewer').status_code == 403
    assert change(direct_path, reviewer_headers, 'member', 'reviewer').status_code == 403
    outsider_pid, outsider_id, _, _ = setup_project_task()
    other_project_grant = f'/api/v1/projects/{outsider_pid}/members/{outsider_id}/role'
    assert change(other_project_grant, manager_headers, 'member', 'manager').status_code == 403
    assert change(base + f'/members/{manager_id}/role', manager_headers, 'member', 'reviewer').status_code == 403
    assert change(direct_path, manager_headers, 'member', 'owner').status_code == 422
    assert change(base + f'/members/{manager_id}/role', ADMIN, 'member', 'reviewer').status_code == 403
    assert change(direct_path, manager_headers, 'member', 'reviewer', ' ').status_code == 422
    outdated_path = client.post(base + '/role-change-requests', headers=manager_headers,
                                json={'member_id': target_id, 'new_role': 'reviewer', 'reason': 'Legacy caller'})
    assert outdated_path.status_code == 409
    assert current_role(target_id) == 'member'
    # Re-adding with an old role may finish first or conflict, but cannot overwrite the direct grant.
    with ThreadPoolExecutor(max_workers=2) as pool:
        add_member = pool.submit(client.post, base + '/members', headers=manager_headers,
                                 json={'member_id': target_id, 'role': 'member', 'work_function': 'tester'})
        changed = pool.submit(change, direct_path, manager_headers, 'member', 'reviewer').result()
        repeated_add = add_member.result()
    assert changed.status_code == 200, changed.text
    assert repeated_add.status_code in (200, 409), repeated_add.text
    assert current_role(target_id) == 'reviewer'
    assert change(direct_path, manager_headers, 'member', 'reviewer').status_code == 409
    assert client.get(base + '/approvals?status=ALL', headers=ADMIN).json()['items'] == []
    direct_events = client.get(base + '/audit?event_type=project.role_change.assigned', headers=ADMIN).json()['items']
    assert len(direct_events) == 1
    assert direct_events[0]['actor_member_id'] == manager_id
    expected = {'project_id': pid, 'member_id': target_id, 'previous_role': 'member',
                'new_role': 'reviewer', 'reason': 'Independent audit evidence'}
    assert {key: direct_events[0]['payload'][key] for key in expected} == expected

    req = {'new_role': 'member', 'reason': 'Apply for my ordinary role'}
    assert client.post(self_path, headers=target_headers, json={**req, 'member_id': reviewer_id}).status_code == 422
    assert client.post(self_path, headers=target_headers, json={**req, 'new_role': 'manager'}).status_code == 422
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: client.post(self_path, headers=target_headers, json=req), range(2)))
    assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
    approval = next(r.json() for r in results if r.status_code == 200)
    assert approval['payload']['member_id'] == target_id
    assert approval['payload']['request_kind'] == 'SELF'
    assert approval['status'] == 'PENDING'
    assert current_role(target_id) == 'reviewer'
    assert change(direct_path, manager_headers, 'reviewer', 'member').status_code == 409
    assert client.get(self_path, headers=reviewer_headers).json()['items'] == []
    assert [item['id'] for item in client.get(self_path, headers=target_headers).json()['items']] == [approval['approval_id']]

    # Privileged third-party request remains an independently controlled legacy operation.
    legacy = client.post(base + '/role-change-requests', headers=ADMIN,
                        json={'member_id': reviewer_id, 'new_role': 'manager', 'reason': 'Existing higher role process'})
    assert legacy.status_code == 200, legacy.text
    manager_inbox = {item['id']: item for item in client.get(base + '/approvals?status=ALL', headers=manager_headers).json()['items']}
    assert manager_inbox[approval['approval_id']]['can_decide'] is True
    assert manager_inbox[legacy.json()['approval_id']]['can_decide'] is False

    def decision(approval_id, headers):
        return client.post(base + f'/approvals/{approval_id}/decision', headers=headers,
                           json={'decision': 'APPROVE', 'reason': 'Independent decision'})

    assert decision(legacy.json()['approval_id'], manager_headers).status_code == 403
    assert decision(approval['approval_id'], target_headers).status_code == 403
    allowed = decision(approval['approval_id'], manager_headers)
    assert allowed.status_code == 200, allowed.text
    assert current_role(target_id) == 'member'
    assert decision(approval['approval_id'], manager_headers).status_code == 409
    assert current_role(reviewer_id) == 'reviewer'
    decided = client.get(self_path, headers=target_headers).json()['items'][0]
    assert decided['status'] == 'APPROVED' and decided['decided_by'] == manager_id
    audits = client.get(base + '/audit?event_type=project.role_change.approved', headers=ADMIN).json()['items']
    assert [record['payload']['approval_id'] for record in audits] == [approval['approval_id']]

    promoted = change(direct_path, manager_headers, 'member', 'manager', 'Appoint project peer')
    assert promoted.status_code == 200, promoted.text
    assert current_role(target_id) == 'manager'
    assert change(direct_path, manager_headers, 'member', 'reviewer').status_code == 403
    assert client.delete(base + f'/members/{target_id}', headers=manager_headers).status_code == 403
    assert client.post(base + '/role-change-requests', headers=target_headers,
                       json={'member_id': target_id, 'new_role': 'reviewer', 'reason': 'Self-change'}).status_code == 403
    mine = client.get(self_path, headers=target_headers).json()['items']
    assert len(mine) == 1 and mine[0]['id'] == approval['approval_id']

    candidate = client.post('/api/v1/members', headers=ADMIN, json={'name': 'New appointed manager'}).json()
    join = {'member_id': candidate['id'], 'role': 'manager', 'reason': 'Appoint on joining'}
    assert client.post(base + '/members', headers=reviewer_headers, json=join).status_code == 403
    assert client.post(base + '/members', headers=manager_headers,
                       json={'member_id': candidate['id'], 'role': 'owner', 'reason': 'Not permitted'}).status_code == 403
    assert client.post(base + '/members', headers=manager_headers,
                       json={'member_id': candidate['id'], 'role': 'manager'}).status_code == 422
    joined = client.post(base + '/members', headers=manager_headers, json=join)
    assert joined.status_code == 200, joined.text
    assert current_role(candidate['id']) == 'manager'
    events = client.get(base + '/audit', headers=ADMIN).json()['items']
    assigned, = [event for event in events if event['event_type'] == 'project.role_change.assigned'
                 and event['payload']['new_role'] == 'manager']
    assert assigned['actor_member_id'] == manager_id
    assert assigned['payload']['reason'] == 'Appoint project peer'
    added, = [event for event in events if event['event_type'] == 'project.member.role_set'
              and event['payload']['member_id'] == candidate['id']]
    assert added['actor_member_id'] == manager_id
    assert added['payload']['reason'] == 'Appoint on joining' and added['payload']['previous_role'] is None

    # An ordinary pending request created before the split has no SELF marker.
    # Seed the durable old payload, not a new request created under the updated API.
    import json
    from uuid import uuid4

    legacy_subject, _ = project_member('Pre-upgrade pending request target', 'member')
    approval_id = 'apr_' + uuid4().hex
    payload = {'member_id': legacy_subject, 'previous_role': 'member', 'new_role': 'reviewer',
               'reason': 'Ordinary pending request saved before upgrade'}
    with conn() as db:
        tenant = db.execute('SELECT tenant_id FROM projects WHERE id=?', (pid,)).fetchone()['tenant_id']
        db.execute(
            "INSERT INTO project_approvals(id,project_id,tenant_id,requester_member_id,action,payload,status,created_at) "
            "VALUES(?,?,?,?,?,?,'PENDING',?)",
            (approval_id, pid, tenant, target_id, 'PROJECT_ROLE_CHANGE', json.dumps(payload), '2026-12-17T09:00:00+00:00'),
        )
    history = {item['id']: item for item in client.get(base + '/approvals?status=ALL', headers=manager_headers).json()['items']}
    assert history[approval_id]['status'] == 'PENDING' and history[approval_id]['can_decide'] is False
    assert history[approval_id]['payload'] == payload
    blocked_by_history = change(base + f'/members/{legacy_subject}/role', manager_headers, 'member', 'reviewer')
    assert blocked_by_history.status_code == 409
    assert decision(approval_id, manager_headers).status_code == 403
    assert current_role(legacy_subject) == 'member'
    independent_admin = decision(approval_id, ADMIN)
    assert independent_admin.status_code == 200, independent_admin.text
    assert current_role(legacy_subject) == 'reviewer'


def test_role_change_preserves_configured_reviewer_and_removed_member_history():
    pid, ordinary_id, ordinary_token, _ = setup_project_task()
    base = f'/api/v1/projects/{pid}'
    reviewer = client.post('/api/v1/members', headers=ADMIN, json={'name': 'Last configured workflow reviewer'}).json()
    reviewer_id = reviewer['id']
    reviewer_headers = {'Authorization': 'Bearer ' + reviewer['token']}
    assert client.post(base + '/members', headers=ADMIN, json={'member_id': reviewer_id, 'role': 'reviewer'}).status_code == 200
    configured = client.put(base + '/workflow', headers=ADMIN, json={'enabled': True, 'stages': [
        {'key': 'OPEN', 'name': '需求', 'order': 1, 'approval_role': 'none', 'sla_seconds': None},
        {'key': 'REVIEW', 'name': '审核', 'order': 2, 'approval_role': 'reviewer', 'sla_seconds': 7200},
        {'key': 'DONE', 'name': '完成', 'order': 3, 'approval_role': 'none', 'sla_seconds': None},
    ]})
    assert configured.status_code == 200, configured.text

    blocked = client.patch(base + f'/members/{reviewer_id}/role', headers=ADMIN,
                           json={'new_role': 'member', 'expected_role': 'reviewer', 'reason': 'Role review'})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()['detail']['approval_role'] == 'reviewer'
    request = client.post(base + '/role-change-requests/self', headers=reviewer_headers,
                          json={'new_role': 'member', 'reason': 'Self-service request'})
    assert request.status_code == 200, request.text
    blocked_approval = client.post(base + f"/approvals/{request.json()['approval_id']}/decision", headers=ADMIN,
                                   json={'decision': 'APPROVE', 'reason': 'Role review'})
    assert blocked_approval.status_code == 409, blocked_approval.text
    assert blocked_approval.json()['detail']['stage_key'] == 'REVIEW'

    regular_headers = {'Authorization': 'Bearer ' + ordinary_token}
    before_removal = client.post(base + '/role-change-requests/self', headers=regular_headers,
                                 json={'new_role': 'reviewer', 'reason': 'Waiting before removal'})
    assert before_removal.status_code == 200, before_removal.text
    approval_id = before_removal.json()['approval_id']
    removed = client.delete(base + f'/members/{ordinary_id}', headers=ADMIN)
    assert removed.status_code == 200 and removed.json()['cancelled_approval_count'] == 1, removed.text
    assert client.post(base + '/members', headers=ADMIN, json={'member_id': ordinary_id, 'role': 'member'}).status_code == 200
    rows = client.get(base + '/role-change-requests/self', headers=regular_headers).json()['items']
    assert len(rows) == 1 and rows[0]['id'] == approval_id and rows[0]['status'] == 'CANCELLED'
    stale = client.post(base + f'/approvals/{approval_id}/decision', headers=ADMIN,
                        json={'decision': 'APPROVE', 'reason': 'Do not accept a retired request'})
    assert stale.status_code == 409, stale.text
    assert next(row['project_role'] for row in client.get(base + '/members', headers=ADMIN).json()
                if row['id'] == ordinary_id) == 'member'
