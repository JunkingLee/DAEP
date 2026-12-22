"""Published pilot acceptance over HTTP with real PostgreSQL and existing human roles."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from tests.api_support import ADMIN, client, setup_project_task
from tests.technical_acceptance_support import scope_technical_task, technical_approve, technical_proof


def test_pilot_signs_exact_snapshot_and_preserves_rejected_history():
    pid, worker_id, worker_token, _ = setup_project_task()
    worker = {"Authorization": "Bearer " + worker_token}
    base = f"/api/v1/projects/{pid}"

    def call(method, path, body=None, *, headers=ADMIN, status=200):
        response = client.request(method, path, headers=headers, json=body)
        assert response.status_code == status, (path, response.text)
        return response.json()

    reviewer = call("POST", "/api/v1/members", {"name": "Pilot acceptance reviewer"})
    qa = {"Authorization": "Bearer " + reviewer["token"]}
    call("POST", base + "/members", {"member_id": reviewer["id"], "role": "reviewer"})
    technician = call("POST", "/api/v1/members", {"name": "Pilot technical reviewer"})
    tech = {"Authorization": "Bearer " + technician["token"]}
    call("POST", base + "/members", {"member_id": technician["id"], "role": "reviewer"})
    assert technician["id"] != reviewer["id"]
    req = call("POST", "/api/v1/requirements", {"project_id": pid, "title": "Pilot playback",
        "acceptance_criteria": ["Legacy text is not the pilot baseline"]})
    req_url = f"/api/v1/requirements/{req['id']}"
    report_url = req_url + "/acceptance-report"
    decision_url = req_url + "/acceptance"
    evidence_url = req_url + "/acceptance-evidence"
    manifest = {"repository": "JunkingLee/DAEP", "commit_sha": "a"*40, "path": "specs/playback.md",
        "blob_sha256": "b"*64, "criteria": [{"id": "playback", "text": "Play fixed UTC window",
            "evidence_kind": "DEVICE"}]}
    baseline = call("POST", req_url + "/acceptance-baseline", manifest)
    assert call("POST", req_url + "/acceptance-baseline", manifest)["id"] == baseline["id"]
    call("POST", req_url + "/acceptance-baseline", manifest, headers=qa, status=403)

    version = call("POST", base + "/workflow-versions", {"stages": [
        {"key": "READY", "name": "Delivery checkpoint", "order": 1, "node_config":
            {"node_type": "MANUAL", "actor_member_ids": [reviewer["id"]]}},
    ]})
    task_input = {"requirement_id": req["id"], "title": "Pilot playback task",
        "workflow_version_id": version["id"], "assignee_member_ids": [worker_id]}
    task = call("POST", "/api/v1/tasks", task_input)
    call("POST", "/api/v1/tasks", task_input, status=409)
    task_url = f"/api/v1/tasks/{task['id']}"
    run = next(r for r in call("GET", base + "/workflow-runs")["items"] if r["task_id"] == task["id"])
    run_url = base + f"/workflow-runs/{run['id']}"
    execution = call("GET", run_url + "/execution-center", headers=qa)
    step = execution["workflow_run"]["current_step_instance_id"]
    human = call("POST", run_url + f"/steps/{step}/human-execution", {
        "actor_member_id": reviewer["id"], "idempotency_key": step,
    }, headers=qa)["human_execution"]
    call("POST", run_url + f"/human-executions/{human['id']}/complete", headers=qa)
    blocked = call("GET", report_url, headers=qa)["versioned_acceptance"]
    assert blocked["candidate"] is None and blocked["blockers"] == ["TASK_NOT_DONE"]
    artifact_body = {"artifact_type": "test_report", "uri": "https://example.invalid/pilot/artifact", "commit_sha": "9"*40,
        "metadata": {"workflow_run_id": run["id"], "artifact_sha256": "c"*64,
            "test_summary": {"total": 2, "passed": 2, "failed": 0}}}
    scope = scope_technical_task(task["id"])
    assert scope["baseline_source"]["id"] == baseline["id"]
    assert [item["id"] for item in scope["criteria"]] == ["playback"]
    artifact = call("POST", task_url + "/artifacts", {**artifact_body,
        "technical_acceptance": technical_proof(scope)}, headers=worker)
    technical_approve(artifact["artifact_version_id"], scope, headers=tech)
    call("POST", run_url + "/finalize-delivery", {}, headers=qa)
    raw = call("GET", report_url, headers=qa)["versioned_acceptance"]
    candidate = raw["candidate"]
    assert candidate["delivery_commit_sha"] == "9"*40 and candidate["delivery_commit_sha"] != baseline["commit_sha"]
    assert candidate["artifact_version_id"] == artifact["artifact_version_id"]
    assert candidate["run_id"] == run["id"] and candidate["workflow_version_id"] == version["id"]
    assert raw["blockers"] == ["EVIDENCE_MISSING"] and raw["receipt"] is None
    call("POST", decision_url, {"decision": "APPROVE", "verified_criteria": [0]}, headers=qa, status=409)
    decision = {"decision": "APPROVE", "verified_criterion_ids": ["playback"],
        "snapshot_sha256": candidate["snapshot_sha256"]}
    call("POST", decision_url, decision, headers=worker, status=403)
    call("POST", decision_url, decision, headers=qa, status=409)
    evidence = {"criterion_id": "playback", "kind": "DEVICE", "result": "PASS",
        "uri": "https://example.invalid/pilot/device-report", "sha256": "d"*64, "environment": "fixture-device/fw"}
    synthetic = {"snapshot_sha256": candidate["snapshot_sha256"], "evidence": [{**evidence, "kind": "SIMULATION"}]}
    call("POST", evidence_url, synthetic, headers=qa, status=422)
    call("POST", evidence_url, {"snapshot_sha256": candidate["snapshot_sha256"],
        "evidence": [evidence]}, headers=worker, status=403)
    rejected = call("POST", decision_url, {"decision": "REJECT", "comment": "Device report missing",
        "snapshot_sha256": candidate["snapshot_sha256"]}, headers=qa)
    assert rejected["status"] == "OPEN"
    receipt_url = req_url + f"/acceptance-receipts/{rejected['event_id']}"
    old_receipt = call("GET", receipt_url, headers=qa)

    # An amended approved spec cannot reuse the old evidence or rejection snapshot.
    # An import and a specification amendment serialize on the same Requirement.
    # Import may win first, but the new baseline must never inherit the old evidence.
    baseline_race = Barrier(2)
    def amend_or_import(path, body, headers):
        baseline_race.wait(timeout=10)
        result = client.post(path, headers=headers, json=body)
        return result.status_code, result.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        amendment = pool.submit(amend_or_import, req_url + "/acceptance-baseline",
            {**manifest, "commit_sha": "e"*40}, ADMIN)
        import_old = pool.submit(amend_or_import, evidence_url,
            {"snapshot_sha256": candidate["snapshot_sha256"], "evidence": [evidence]}, qa)
        amendment_status, baseline2 = amendment.result(timeout=30)
        import_status, imported_old = import_old.result(timeout=30)
    assert amendment_status == 200, baseline2
    assert import_status in (200, 409), imported_old
    assert baseline2["id"] != baseline["id"] and baseline2["generation"] == 2
    amended = call("GET", report_url, headers=qa)["versioned_acceptance"]
    assert amended["candidate"] is None and amended["blockers"] == ["TECHNICAL_REVIEW_REQUIRED"]
    restarted = call("POST", run_url + "/restart", {"reason": "Apply amended baseline",
        "idempotency_key": "pilot-amended-baseline"})
    new_run_url = base + "/workflow-runs/" + restarted["id"]
    scope2 = scope_technical_task(task["id"])
    assert scope2["baseline_sha256"] != scope["baseline_sha256"]
    step2 = call("GET", new_run_url + "/execution-center", headers=qa)["workflow_run"]["current_step_instance_id"]
    human2 = call("POST", new_run_url + f"/steps/{step2}/human-execution", {
        "actor_member_id": reviewer["id"], "idempotency_key": step2,
    }, headers=qa)["human_execution"]
    call("POST", new_run_url + f"/human-executions/{human2['id']}/complete", headers=qa)
    body2 = {**artifact_body, "metadata": {**artifact_body["metadata"], "workflow_run_id": restarted["id"],
        "artifact_sha256": "e"*64}, "technical_acceptance": technical_proof(scope2, digest="f"*64)}
    artifact2 = call("POST", task_url + "/artifacts", body2, headers=worker)
    technical_approve(artifact2["artifact_version_id"], scope2, headers=tech)
    call("POST", new_run_url + "/finalize-delivery", {}, headers=qa)
    amended = call("GET", report_url, headers=qa)["versioned_acceptance"]
    assert amended["candidate"]["artifact_version_id"] == artifact2["artifact_version_id"]
    assert amended["candidate"]["evidence"] == [] and amended["blockers"] == ["EVIDENCE_MISSING"]
    call("POST", evidence_url, {"snapshot_sha256": candidate["snapshot_sha256"],
        "evidence": [evidence]}, headers=qa, status=409)
    imported = call("POST", evidence_url, {"snapshot_sha256": amended["candidate"]["snapshot_sha256"],
        "evidence": [evidence]}, headers=qa)
    assert not imported["blockers"]
    call("POST", decision_url, decision, headers=qa, status=409)
    current_snapshot = imported["candidate"]["snapshot_sha256"]
    shuffled_locator = {**evidence,"uri":"https://example.invalid/pilot/report-relocated"}
    relocated = call("POST", evidence_url, {"snapshot_sha256": current_snapshot,
        "evidence": [shuffled_locator]}, headers=qa)
    assert relocated["candidate"]["snapshot_sha256"] == current_snapshot
    assert relocated["candidate"]["evidence"][0]["uri"] == shuffled_locator["uri"]
    call("POST", decision_url, {**decision,"snapshot_sha256":current_snapshot,"verified_criterion_ids":[]},
        headers=qa, status=409)

    # Race a real evidence amendment against signing the current snapshot.
    # Either QA signs first and the amendment is refused, or the amendment wins
    # and the sign request becomes stale; both succeeding would be incorrect.
    race = Barrier(2)
    def attempt(path, body):
        race.wait(timeout=10)
        result = client.post(path, headers=qa, json=body)
        return result.status_code, result.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        amendment = pool.submit(attempt, evidence_url, {"snapshot_sha256": current_snapshot,
            "evidence": [{**evidence, "sha256":"f"*64}]})
        approval = pool.submit(attempt, decision_url, {**decision, "snapshot_sha256": current_snapshot})
        amended_status, amendment_body = amendment.result(timeout=30)
        signed_status, sign_body = approval.result(timeout=30)
    assert sorted((amended_status, signed_status)) == [200, 409], (amendment_body, sign_body)
    if amended_status == 200:
        current_snapshot = amendment_body["candidate"]["snapshot_sha256"]
        sign_body = call("POST", decision_url, {**decision, "snapshot_sha256": current_snapshot}, headers=qa)
    assert sign_body["status"] == "ACCEPTED"
    replay = call("POST", decision_url, {**decision, "snapshot_sha256": current_snapshot}, headers=qa)
    assert replay["event_id"] == sign_body["event_id"] and replay["idempotent_replay"]
    assert call("GET", receipt_url, headers=qa) == old_receipt
    report = call("GET", report_url, headers=qa)["versioned_acceptance"]
    assert report["receipt"]["event_id"] == sign_body["event_id"]
    assert report["receipt"]["decided_by"] == reviewer["id"]
    assert report["receipt"]["snapshot_sha256"] == current_snapshot
    assert len(report["recent_decisions"]) == 2
    call("POST", task_url + "/artifacts", artifact_body, headers=worker, status=409)
    call("POST", task_url + "/progress", {"progress": 50}, headers=worker, status=409)
    call("POST", task_url + "/blocked", {"reason": "another delivery"}, headers=worker, status=409)
    call("POST", run_url + "/restart", {"reason": "New version requires a new requirement",
        "idempotency_key": "pilot-restart-guard"}, status=409)
