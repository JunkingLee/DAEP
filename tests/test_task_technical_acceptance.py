"""GAP-129 technical evidence is distinct from independent requirement acceptance."""
from app.core.database.connection import conn
from tests.api_support import ADMIN, client


def test_technical_artifact_evidence_covers_only_the_task_scope():
    def post(path, payload, expected=200, headers=ADMIN):
        r = client.post('/api/v1' + path, headers=headers, json=payload)
        assert r.status_code == expected, r.text
        return r.json()

    project = post('/projects', {'name': 'GAP 129 technical acceptance'})
    pid = project['id']
    description = ("K1: synthetic MESSAGE with CSeq 1 MESSAGE. K2: 200 OK with the same Call-ID and CSeq. "
                   "K3: truncated headers without Call-ID; display missing/incomplete, never guess.")
    requirement = post('/requirements', {'project_id': pid, 'title': 'Offline SIP demonstration',
        'description': description, 'acceptance_criteria': ['Match K1 with K2', 'Explicitly report truncated K3']})
    task = post('/tasks', {'requirement_id': requirement['id'], 'title': 'Only implement fixed pairing'})
    path = f"/tasks/{task['id']}"
    initial = task['technical_acceptance']
    assert initial['state'] == 'UNSCOPED_REQUIRED'
    assert [x['id'] for x in initial['criteria']] == ['AC-01', 'AC-02']
    assert initial['run_id'] and initial['requirement_description'] == description

    def submit(label, scope=None, outcome='PASS', evidence=True):
        payload = {'artifact_type': 'test_report', 'uri': 'https://example.invalid/' + label,
                   'metadata': {'test_summary': {'total': 1, 'passed': 1, 'failed': 0}}}
        if scope:
            payload['technical_acceptance'] = {'scope_sha256': scope['scope_sha256'], 'run_id': scope['run_id'], 'checks': [
                {'criterion_id': 'AC-01', 'note': label, 'outcome': outcome,
                 'evidence': [{'reference': 'https://example.invalid/report', 'sha256': 'a' * 64}] if evidence else []},
            ]}
        return post(path + '/artifacts', payload)['artifact_version_id']

    def review(version_id, data, status):
        return post(f'/artifact-versions/{version_id}/review', data, status)

    first = submit('Unscoped old submission')
    denied = review(first, {'decision': 'APPROVE', 'comment': 'Quality tests passed'}, 409)
    assert denied['detail']['blockers'] == ['TASK_SCOPE_REQUIRED']
    denied_scope = client.put('/api/v1' + path + '/technical-acceptance-scope', headers=ADMIN,
        json={'baseline_sha256': '0' * 64, 'criterion_ids': ['AC-01'], 'reason': 'Must reject stale baseline'})
    assert denied_scope.status_code == 409, denied_scope.text

    def configure(ids, reason, baseline=initial['baseline_sha256']):
        r = client.put('/api/v1' + path + '/technical-acceptance-scope', headers=ADMIN,
            json={'baseline_sha256': baseline, 'criterion_ids': ids, 'reason': reason})
        assert r.status_code == 200, r.text
        return r.json()

    scope = configure(['AC-01'], 'This task implements pairing; another task owns truncation')
    assert scope['state'] == 'SCOPED' and scope['criteria'][0]['applicable']
    assert not scope['criteria'][1]['applicable']
    assert configure(['AC-01'], scope['reason'])['scope_sha256'] == scope['scope_sha256']
    failure = submit('Pairing remains absent', scope, 'FAIL')
    cannot_waive = client.put('/api/v1' + path + '/technical-acceptance-scope', headers=ADMIN,
        json={'baseline_sha256': scope['baseline_sha256'], 'criterion_ids': [], 'reason': 'Try to ignore failed acceptance'})
    assert cannot_waive.status_code == 409 and 'cannot be marked not applicable' in cannot_waive.text
    blocked = review(failure, {'decision': 'APPROVE', 'comment': 'Overall tests passed'}, 409)
    assert blocked['detail']['blockers'] == ['TECHNICAL_CHECK_FAILED']
    rejected = review(failure, {'decision': 'REJECT', 'comment': 'Original AC-01 not met'}, 200)
    assert rejected['technical_acceptance']['submission']['checks'][0]['outcome'] == 'FAIL'

    missing = submit('Unsubstantiated success', scope, evidence=False)
    blocked = review(missing, {'decision': 'APPROVE', 'comment': 'Claim without proof'}, 409)
    assert blocked['detail']['blockers'] == ['TECHNICAL_EVIDENCE_MISSING']
    prepared = submit('Prepared for previous scope', scope)
    newer = configure(['AC-01'], 'Rebaseline technical pairing assignment before approval')
    assert newer['scope_sha256'] != scope['scope_sha256']
    stale = review(prepared, {'decision': 'APPROVE', 'comment': 'Wrong scope'}, 409)
    assert stale['detail']['blockers'] == ['TECHNICAL_EVIDENCE_STALE']

    before_description_change = submit('Prepared against old K1 and K2 definitions', newer)
    revised_description = description + " Also verify the literal Call-ID is displayed."
    # Model a change to the authoritative requirement record in the isolated test database.
    # No product edit endpoint or rewrite of the old artifact is used.
    with conn() as c:
        c.execute('UPDATE requirements SET description=? WHERE id=?', (revised_description, requirement['id']))
    updated = client.get('/api/v1' + path, headers=ADMIN).json()['technical_acceptance']
    assert updated['requirement_description'] == revised_description and updated['state'] == 'STALE'
    assert updated['baseline_sha256'] != initial['baseline_sha256']
    changed = review(before_description_change, {'decision': 'APPROVE', 'comment': 'Old definition'}, 409)
    assert changed['detail']['blockers'] == ['BASELINE_CHANGED']
    newer = configure(['AC-01'], 'Current K1/K2 sample has literal Call-ID display', updated['baseline_sha256'])
    final = submit('Pairing and negative control confirmed', newer)
    review(final, {'decision': 'APPROVE', 'comment': 'No technical confirmation provided'}, 422)
    decision = review(final, {'decision': 'APPROVE', 'comment': 'Verified this artifact against AC-01',
        'technical_acceptance': {'scope_sha256': newer['scope_sha256'], 'confirmed_criterion_ids': ['AC-01']}}, 200)
    assert decision['review_status'] == 'APPROVED'
    evidence = decision['technical_acceptance']
    assert evidence['submission']['run_id'] == initial['run_id']
    assert evidence['submission']['artifact_version_id'] == final
    assert evidence['confirmed_criterion_ids'] == ['AC-01']
    assert evidence['baseline_sha256'] == updated['baseline_sha256']
    read = client.get('/api/v1' + path + '/artifact-versions', headers=ADMIN).json()['items']
    assert read[0]['id'] == final and not read[0]['technical_acceptance_blockers']
    assert client.get('/api/v1/requirements/' + requirement['id'], headers=ADMIN).json()['status'] == 'OPEN'

    supporting = post('/tasks', {'requirement_id': requirement['id'], 'title': 'Supporting tooling'})
    response = client.put(f"/api/v1/tasks/{supporting['id']}/technical-acceptance-scope", headers=ADMIN,
        json={'baseline_sha256': updated['baseline_sha256'], 'criterion_ids': [], 'reason': 'Supporting tooling only'})
    assert response.status_code == 200 and response.json()['state'] == 'NOT_APPLICABLE'
