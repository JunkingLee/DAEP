import json
from app.core.database.connection import conn
from app.core.time import now
from tests.api_support import ADMIN, client, setup_project_task
from tests.technical_acceptance_support import scope_technical_task, technical_approve, technical_proof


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
    with conn() as db:
        db.execute("UPDATE outbox SET status='DEAD',attempts=5,last_error='integration test' WHERE event_type='message.created' AND payload::jsonb->>'message_id'=?",(mid,))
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
    with conn() as db:
        types=[x[0] for x in db.execute("SELECT event_type FROM events WHERE event_type IN ('project.workflow.updated','project.gate.updated')").fetchall()]
    assert 'project.workflow.updated' in types
    assert 'project.gate.updated' in types




def test_rc26_workflow_runtime_custom_gate_is_project_scoped_and_idempotent():
    pid, developer_id, developer_token, tid = setup_project_task()
    workflow = client.put(f'/api/v1/projects/{pid}/workflow', headers=ADMIN, json={
        'enabled': True,
        'stages': [
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','sla_seconds':None,'next_keys':['TEST']},
            {'key':'TEST','name':'测试','order':2,'approval_role':'none','sla_seconds':3600,'next_keys':['REVIEW']},
            {'key':'REVIEW','name':'审核','order':3,'approval_role':'reviewer','sla_seconds':7200,'next_keys':['DONE']},
            {'key':'DONE','name':'完成','order':4,'approval_role':'none','sla_seconds':None,'next_keys':[]},
        ],
    })
    assert workflow.status_code == 200, workflow.text
    # This regression covers the legacy human-governed stage flow. Keep the
    # immutable Run snapshot explicit so it is not interpreted as an Agent stage.
    with conn() as c:
        run = c.execute("SELECT id FROM workflow_runs WHERE project_id=? AND task_id=?",
                        (pid,tid)).fetchone()
        assert run
        manual_snapshot = [
            {'key':'OPEN','name':'需求','order':1,'approval_role':'none','next_keys':['TEST'],
             'node_config':{'node_type':'MANUAL'}},
            {'key':'TEST','name':'测试','order':2,'approval_role':'none','next_keys':['REVIEW'],
             'node_config':{'node_type':'MANUAL'}},
            {'key':'REVIEW','name':'审核','order':3,'approval_role':'reviewer','next_keys':['DONE'],
             'node_config':{'node_type':'MANUAL'}},
            {'key':'DONE','name':'完成','order':4,'approval_role':'none','next_keys':[],
             'node_config':{'node_type':'SYSTEM'}},
        ]
        c.execute("UPDATE workflow_runs SET status='ACTIVE',current_stage_key='OPEN',workflow_snapshot_json=? WHERE id=?",
                  (json.dumps(manual_snapshot,ensure_ascii=False),run['id']))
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

    # A Manager can appoint a peer in an assigned project, but only with an audit reason.
    peer=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC36 Peer Manager'}).json()
    appointment={'member_id':peer['id'],'role':'manager','reason':'Delegated project administration'}
    absent_reason=client.post(f"/api/v1/projects/{project_a['id']}/members",headers=manager_h,json={
        'member_id':peer['id'],'role':'manager'})
    assert absent_reason.status_code==422,absent_reason.text
    outside_scope=client.post(f"/api/v1/projects/{outsider_project['id']}/members",headers=manager_h,json=appointment)
    assert outside_scope.status_code==403,outside_scope.text
    appointed=client.post(f"/api/v1/projects/{project_a['id']}/members",headers=manager_h,json=appointment)
    assert appointed.status_code==200 and appointed.json()['role']=='manager',appointed.text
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
            {'key':'DONE','name':'完成','order':4,'approval_role':'none','sla_seconds':None,'run_status':'COMPLETED'},
        ],
    })
    assert workflow.status_code == 200, workflow.text
    # The Task fixture predates this project-specific workflow. Rebase its
    # owning Run snapshot to the configured MANUAL stages before exercising
    # the transition API; stale snapshots must not masquerade as Agent stages.
    with conn() as db:
        run = db.execute(
            "SELECT id FROM workflow_runs WHERE project_id=? AND task_id=? AND status='ACTIVE' ORDER BY started_at DESC LIMIT 1",
            (pid, tid),
        ).fetchone()
        assert run
        db.execute(
            "UPDATE workflow_runs SET current_stage_key='OPEN',workflow_snapshot_json=?,updated_at=? WHERE id=?",
            (json.dumps(workflow.json()['config']['stages'], ensure_ascii=False), now(), run['id']),
        )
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
    with conn() as c:
        run=c.execute("SELECT status,current_stage_key FROM workflow_runs WHERE project_id=? AND task_id=?",
                      (pid,tid)).fetchone()
        assert run and run['status']=='COMPLETED' and run['current_stage_key']=='DONE'
        completion=c.execute("""SELECT event_type,from_stage_key,to_stage_key,actor_type
            FROM workflow_run_events WHERE project_id=? AND task_id=? ORDER BY sequence_no DESC LIMIT 1""",
            (pid,tid)).fetchone()
        assert completion and completion['event_type']=='STAGE_TRANSITIONED'
        assert completion['from_stage_key']=='REVIEW' and completion['to_stage_key']=='DONE'
        assert completion['actor_type']=='MEMBER'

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
    tester_id,tester_h=member('RC32 Tester','reviewer','tester')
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

    gate={'enabled':True,'required_roles':['reviewer'],'required_evidence':True,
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
    scope = scope_technical_task(tid, headers=manager_h)
    evidence=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=tester_h,json={
        'artifact_type':'test_report','uri':'https://example.invalid/rc32-report',
        'technical_acceptance':technical_proof(scope),
        'commit_sha':'rc32-test','metadata':{'test_summary':{'total':8,'passed':8,'failed':0}}})
    assert evidence.status_code==200,evidence.text
    moved=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=tester_h,
                      json={'target_stage':'REVIEW'})
    assert moved.status_code==200,moved.text
    no_technical_record=client.post(f'/api/v1/tasks/{tid}/workflow-transition',headers=ADMIN,
        json={'target_stage':'DONE'})
    assert no_technical_record.status_code==409 and 'technical scope' in no_technical_record.text, no_technical_record.text
    technical_approve(evidence.json()['artifact_version_id'], scope, headers=reviewer_h)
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
    reviewer=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC32 Scope Reviewer'}).json()
    outsider=client.post('/api/v1/members',headers=ADMIN,json={'name':'RC32 Scope Outsider'}).json()
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':manager['id'],'role':'manager'}).status_code==200
    assert client.post(f'/api/v1/projects/{pid_a}/members',headers=ADMIN,json={
        'member_id':reviewer['id'],'role':'reviewer'}).status_code==200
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
    db=conn()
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

    db=conn()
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
    db=conn()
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
    db=conn()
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
    db=conn()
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
    db=conn()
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
