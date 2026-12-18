from pathlib import Path
import sqlite3, json
import psycopg
from app.main import app
from app.core.database.connection import conn
from app.core.time import now
from app.workflow.engine.transitions import record_task_review_stage
from tests.api_support import ADMIN, client, setup_project_task, bind_agent_to_task_project
from tests.technical_acceptance_support import scope_technical_task, technical_approve, technical_proof


def test_artifact_versions_are_monotonic_immutable_and_reviewed_by_exact_version():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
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
    # The human assignee authorizes this Agent after its active project binding is approved.
    bind_agent_to_task_project(agent['id'], tid)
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

    scope = scope_technical_task(tid)
    resubmitted=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/version-three',
        'commit_sha':'a000003','metadata':{'iteration':'resubmission'},'technical_acceptance':technical_proof(scope)})
    assert resubmitted.status_code==200,resubmitted.text
    assert resubmitted.json()['version_number']==4
    technical_approve(resubmitted.json()['artifact_version_id'], scope)

    # The Agent can read only the artifacts and quality evidence of its granted task.
    agent_artifacts=client.get(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers)
    assert agent_artifacts.status_code==200 and len(agent_artifacts.json())==4
    agent_versions=client.get(f'/api/v1/tasks/{tid}/artifact-versions',headers=agent_headers)
    assert agent_versions.status_code==200 and len(agent_versions.json()['items'])==4
    assert agent_versions.json()['total']==4
    agent_quality=client.get(f'/api/v1/tasks/{tid}/artifact-quality',headers=agent_headers)
    assert agent_quality.status_code==200 and agent_quality.json()['artifact_count']==4
    versions=client.get(f'/api/v1/tasks/{tid}/artifact-versions',headers=ADMIN)
    assert versions.status_code==200,versions.text
    payload=versions.json()
    assert payload['total']==4
    rows=payload['items']
    assert [x['version_number'] for x in rows]==[4,3,2,1]
    assert [x['review_status'] for x in rows]==['APPROVED','REJECTED','PENDING','PENDING']
    assert rows[0]['actor_type']=='AGENT' and rows[0]['agent_id']==agent['id']
    assert rows[0]['actor_member_id'] is None
    assert rows[1]['review_comment']=='Missing integration test evidence'
    assert rows[2]['commit_sha']=='a000001'
    assert rows[3]['actor_type']=='MEMBER' and rows[3]['actor_member_id']=='member-admin'
    assert rows[3]['commit_sha']=='human-version-one'

    with conn() as c:
        audit=c.execute("SELECT actor_member_id,payload FROM events WHERE event_type='artifact.submitted' AND task_id=? ORDER BY created_at",(tid,)).fetchall()
    latest_audit=[x for x in audit if json.loads(x['payload']).get('artifact_version_id')==resubmitted.json()['artifact_version_id']][0]
    assert latest_audit['actor_member_id'] is None
    assert json.loads(latest_audit['payload'])['agent_id']==agent['id']

    pending_latest=client.post(f'/api/v1/tasks/{tid}/artifacts',headers=agent_headers,json={
        'artifact_type':'git_commit','uri':'https://example.invalid/version-five',
        'commit_sha':'a000005','metadata':{'iteration':'unreviewed-latest'}})
    assert pending_latest.status_code==200 and pending_latest.json()['version_number']==5
    with conn() as c:
        c.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
    report=client.get(f"/api/v1/requirements/{requirement.json()['id']}/acceptance-report",headers=ADMIN)
    assert report.status_code==200 and report.json()['ready_for_acceptance'] is False
    assert tid in report.json()['missing_artifact_version_task_ids']
    acceptance=client.post(f"/api/v1/requirements/{requirement.json()['id']}/acceptance",headers=ADMIN,json={
        'decision':'APPROVE','verified_criteria':[0],'comment':'Must not accept pending latest version'})
    assert acceptance.status_code==409
    assert tid in acceptance.json()['detail']['pending_artifact_version_task_ids']

    frontend=Path('web2.0/src/components/modals/TaskDetailModal.vue').read_text(encoding='utf-8')
    assert '/artifact-versions' in frontend
    assert '/work-summary' in frontend
    assert 'artifactVersions' in frontend
    assert 'workSummary' in frontend
    assert '交付物已提交并记录版本' in frontend
    assert 'reviewArtifactVersion' in frontend


def test_artifact_quality_rules_validate_commit_and_test_evidence():
    from app.core.quality.artifacts import assess_artifact_quality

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
    routes = [r for r in app.routes if getattr(r, 'path', '') == '/api/v1/tasks/{tid}/artifact-quality']
    assert len(routes) == 1
    assert 'GET' in routes[0].methods


def test_artifact_quality_gate_is_enforced_for_human_approval():
    from pathlib import Path
    source = Path('app/main.py').read_text(encoding='utf-8') + Path('app/api/artifacts/review.py').read_text(encoding='utf-8') + Path('app/core/quality/services.py').read_text(encoding='utf-8')
    assert "Artifact quality gate failed; task approval is blocked" in source
    assert "Artifact quality gate failed; work package approval is blocked" in source
    assert "Artifact quality gate failed; version approval is blocked" in source
    assert "def artifact_version_quality(c, version_id):" in source


def test_task_detail_loads_and_renders_artifact_quality():
    from pathlib import Path
    source = Path('web2.0/src/components/modals/TaskDetailModal.vue').read_text(encoding='utf-8')
    assert '/artifact-quality' in source
    assert 'artifactQuality' in source
    assert 'artifactVersions' in source


def test_project_artifact_quality_policy_is_scoped_and_snapshotted():
    from app.api.agents.identity import ensure_agent_schema
    ensure_agent_schema(conn)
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

    with conn() as c:
        version_id=c.execute('SELECT id FROM artifact_versions WHERE task_id=?',(tid,)).fetchone()['id']
        try:
            c.execute("UPDATE artifact_versions SET quality_policy_snapshot='{}' WHERE id=?",(version_id,))
            raise AssertionError('quality policy snapshot mutation unexpectedly succeeded')
        except psycopg.errors.RaiseException:
            c.rollback()
        c.execute("UPDATE tasks SET status='REVIEW',progress=90 WHERE id=?",(tid,))
        record_task_review_stage(c,pid,tid,owner_id,now(),'test fixture review request')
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
    with conn() as c:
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
    with conn() as c:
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
    source=Path('web2.0/src/views/GovernanceView.vue').read_text(encoding='utf-8')
    assert 'qualityPolicy' in source
    assert '配置质量策略' in source
    assert 'qualityPolicy' in source and 'appState.modals.qualityPolicy' in source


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
    with conn() as c:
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
    with conn() as c:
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
    source=Path('web2.0/src/views/GovernanceView.vue').read_text(encoding='utf-8')
    assert 'quality_totals' in source
    assert '每日质量趋势' in source
    assert 'qualityRangeDays' in source


def test_requirement_acceptance_ui_shows_quality_blockers_and_guards_approval():
    from pathlib import Path
    source=Path('web2.0/src/views/GovernanceView.vue').read_text(encoding='utf-8')
    assert '需求验收门禁' in source
    assert '验收报告' in source
    assert 'activeRequirementId' in source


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

    db=conn()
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

    db=conn()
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
    db=conn()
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
    source=Path('web2.0/src/views/GovernanceView.vue').read_text(encoding='utf-8')
    assert 'Quality Risks' in source
    assert 'qualityRisks' in source
    assert 'riskDetailId' in source
    assert '项目审计日志' in source
