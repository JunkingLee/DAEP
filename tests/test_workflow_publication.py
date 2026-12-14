from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from app.core.database.connection import conn
from tests.api_support import ADMIN, WORKER, client


def test_published_run_rework_history_and_system_completion():
    project = client.post("/api/v1/projects", headers=ADMIN, json={"name":"Publication"}).json()["id"]
    base = f"/api/v1/projects/{project}"
    requirement = client.post("/api/v1/requirements", headers=ADMIN, json={
        "project_id":project, "title":"Published flow"
    }).json()["id"]
    member = client.get("/api/v1/me", headers=ADMIN).json()["id"]
    agent = client.post("/api/v1/agents",headers=ADMIN,json={"name":"Writer"}).json()["agent"]["id"]
    binding = client.post(f"/api/v1/agents/{agent}/projects",headers=ADMIN,json={
        "project_id":project,"role":"member","work_function":"developer"})
    assert binding.status_code == 200, binding.text
    stages = [
        {"key":"WRITE","name":"Write","agent_id":agent,"reject_target_key":"WRITE","order":1,"next_keys":["CHECK"],"node_config":{"node_type":"AGENT","agent_profile_key":"writer"}},
        {"key":"CHECK","name":"Check","order":2,"node_config":{
            "node_type":"MANUAL","actor_member_ids":[member],
            "gate":{"enabled":True,"key":"SIGN","approver_member_ids":[member],
                    "approved_next_key":"SHIP","rejected_next_key":"WRITE"}}},
        {"key":"SHIP","name":"Ship","order":3,"node_config":{"node_type":"SYSTEM"}},
    ]
    def post(path, **data):
        response = client.post(base+path, headers=ADMIN, json=data)
        assert response.status_code == 200, response.text
        return response.json()

    with ThreadPoolExecutor(2) as pool:
        versions = list(pool.map(lambda _: post("/workflow-versions", stages=stages), range(2)))
    version = versions[0]
    assert versions[1] == version
    stages[0]["name"] = "Edited"
    assert post("/workflow-versions", stages=stages)["version_number"] == 2
    task = client.post("/api/v1/tasks",headers=ADMIN,json={
        "requirement_id":requirement,"title":"Old version","workflow_version_id":version["id"]})
    assert task.status_code == 200, task.text
    run = client.get(base+"/workflow-runs", headers=ADMIN).json()["items"][0]
    path = "/workflow-runs/"+run["id"]
    def center():
        response = client.get(base+path+"/execution-center",headers=ADMIN)
        assert response.status_code == 200, response.text
        return response.json()
    def current():
        return center()["workflow_run"]["current_step_instance_id"]
    assert center()["workflow_run"]["version_number"] == 1
    assert center()["steps"][0]["definition"]["name"] == "Write"
    with conn() as db:
        db.execute("SET LOCAL SESSION AUTHORIZATION daep_runtime")
        db.execute("SELECT set_config('app.tenant_id', ?, true)", (version["tenant_id"],))
        assert db.execute("SELECT id FROM workflow_versions WHERE id=?", (version["id"],)).fetchone()
        assert not db.execute("SELECT has_table_privilege(current_user,'workflow_versions','UPDATE') AS allowed").fetchone()["allowed"]
        db.execute("SELECT set_config('app.tenant_id','other-tenant',true)")
        assert not db.execute("SELECT id FROM workflow_versions WHERE id=?", (version["id"],)).fetchone()
    with pytest.raises(psycopg.errors.CheckViolation), conn() as db:
        db.execute("UPDATE workflow_runs SET workflow_snapshot_json='[]' WHERE id=?", (run["id"],))
    first = path+"/steps/"+current()
    pause = dict(reason="Check",idempotency_key="pause-"+run["id"])
    assert post(first+"/pause",**pause) == post(first+"/pause",**pause)
    assert center()["steps"][0]["status"] == "PAUSED"
    resume = dict(resolution_note="Continue",idempotency_key="resume-"+run["id"])
    assert post(first+"/resume",**resume) == post(first+"/resume",**resume)
    assert center()["steps"][0]["status"] == "READY"
    for decision in ("REJECT_ARTIFACT","REJECTED","APPROVED"):
        agent = path+"/steps/"+current()+"/agent-execution"
        plan = post(agent)
        assert post(agent)["id"] == plan["id"]
        worker = "test-publication"
        queue = "/internal/v1/workflow-agent-executions"
        claim = client.post(queue+"/claim",headers=WORKER,json={"worker_id":worker,"limit":50})
        assert claim.status_code == 200, claim.text
        lease = next(item for item in claim.json()["items"] if item["id"] == plan["id"])
        report = client.post(queue+"/"+plan["id"]+"/result",headers=WORKER,json={
            "worker_id":worker,"lease_token":lease["lease_token"],"outcome":"SUCCEEDED","summary":"ready",
            "artifacts":[{"artifact_key":"draft","artifact_type":"report","title":"Draft",
                          "uri":"https://example.org/"+plan["id"]}]})
        assert report.status_code == 200, report.text
        revision = next(r for r in center()["artifact_revisions"] if r["execution_id"] == plan["id"])
        feed = client.get(f"/api/v1/me/workbench?project_id={project}", headers=ADMIN).json()
        assert feed["items"][0]["reason"] == "review"
        assert feed["results"][0]["revision_id"] == revision["id"]
        assert "uri" not in feed["results"][0]
        workspace = client.get("/api/v1/tasks/" + task.json()["id"] + "/workspace", headers=ADMIN)
        assert workspace.status_code == 200, workspace.text
        assert lease["lease_token"] not in workspace.text
        assert workspace.json()["results"][0]["uri"] == "https://example.org/" + plan["id"]
        review = dict(artifact_id=revision["artifact_id"],artifact_revision_id=revision["id"],
                      decision="REJECTED" if decision=="REJECT_ARTIFACT" else "APPROVED", comment="Checked",idempotency_key=revision["id"])
        assert post(path+"/artifacts/review",**review) == post(path+"/artifacts/review",**review)
        if decision == "REJECT_ARTIFACT":
            assert current() != plan["step_instance_id"]
            continue
        step = current()
        human = post(path+"/steps/"+step+"/human-execution",actor_member_id=member,
                     idempotency_key=step)["human_execution"]
        post(path+"/human-executions/"+human["id"]+"/complete")
        gate = next(g for g in center()["gates"] if g["status"]=="WAITING")
        def resolve(key):
            return client.post(base+path+"/gates/"+gate["id"]+"/decision", headers=ADMIN,
                               json=dict(decision=decision, comment="Decision", idempotency_key=key))
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(resolve, [gate["id"]+"-a",gate["id"]+"-b"]))
        assert sorted(r.status_code for r in replies) == [200,409]
    post(path+"/steps/"+current()+"/system-execution")
    result = center()
    assert result["workflow_run"]["status"] == "COMPLETED"
    assert result["steps"][0]["definition"]["owner_member_id"] == member
    assert sorted(r["revision_number"] for r in result["artifact_revisions"]) == [1,2,3]
    assert len(result["steps"]) == 6
    assert len(result["artifact_revisions"]) == len(result["agent_reviews"]) == 3
    assert len({row["step_instance_id"] for row in result["artifact_revisions"]}) == 3
    assert len(result["rework_links"]) == 2
    assert len(result["gate_decisions"]) == 2
    restarted = post(path+"/restart",reason="Another run",idempotency_key="restart-"+run["id"])
    child = client.get(base+"/workflow-runs/"+restarted["id"]+"/execution-center",headers=ADMIN).json()
    assert child["workflow_run"]["workflow_version_id"] == version["id"]
    assert child["workflow_run"]["parent_run_id"] == run["id"]
    assert child["steps"][0]["status"] == "READY"
    assert center()["workflow_run"]["status"] == "COMPLETED"
