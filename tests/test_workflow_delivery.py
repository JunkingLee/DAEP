"""Published Run completion and human Task delivery are distinct."""
from tests.api_support import ADMIN, bind_agent_to_task_project, client, setup_project_task


def test_published_manual_terminal_delivery_requires_evidence_and_finalizes_once():
    pid, worker_id, worker_token, _ = setup_project_task()
    worker = {"Authorization": "Bearer " + worker_token}
    base = f"/api/v1/projects/{pid}"

    def call(method, path, headers=ADMIN, body=None, status=200):
        response = client.request(method, path, headers=headers, json=body)
        assert response.status_code == status, (path, response.text)
        return response.json()

    reviewer = call("POST", "/api/v1/members", body={"name": "Published delivery reviewer"})
    reviewer_h = {"Authorization": "Bearer " + reviewer["token"]}
    call("POST", base + "/members", body={"member_id": reviewer["id"], "role": "reviewer"})

    requirement = call("POST", "/api/v1/requirements", body={
        "project_id": pid, "title": "Published delivery acceptance",
        "acceptance_criteria": ["Report is complete"],
    })
    version = call("POST", base + "/workflow-versions", body={"stages": [
        {"key": "DONE", "name": "Complete delivery", "order": 1,
         "node_config": {"node_type": "MANUAL", "actor_member_ids": [reviewer["id"]]}},
    ]})
    task = call("POST", "/api/v1/tasks", body={"requirement_id": requirement["id"],
        "title": "Published task", "assignee_member_ids": [worker_id], "workflow_version_id": version["id"]})
    tid = task["id"]
    task_path = f"/api/v1/tasks/{tid}"
    run = next(r for r in call("GET", base + "/workflow-runs")["items"] if r["task_id"] == tid)
    path = base + f"/workflow-runs/{run['id']}"
    req_path = f"/api/v1/requirements/{requirement['id']}"

    agent = call("POST", "/api/v1/agents", worker, {"name": "Published delivery Agent"})
    aid, agent_h = agent["agent"]["id"], {"Authorization": "Bearer " + agent["token"]}
    bind_agent_to_task_project(aid, tid)
    grant = call("POST", task_path + "/agent-grants", worker, {
        "agent_id": aid, "requested_scope": ["task.read", "task.progress.report", "task.artifact.submit"],
    })
    call("POST", f"/api/v1/agent-grants/{grant['id']}/accept", agent_h)
    call("POST", task_path + "/progress", agent_h, {"progress": 60})
    assert call("GET", task_path)["status"] == "IN_PROGRESS"
    call("POST", path + "/finalize-delivery", reviewer_h, {}, 409)

    step = call("GET", path + "/execution-center")["workflow_run"]["current_step_instance_id"]
    manual = call("POST", path + f"/steps/{step}/human-execution", reviewer_h, {
        "actor_member_id": reviewer["id"], "idempotency_key": step,
    })["human_execution"]
    call("POST", path + f"/human-executions/{manual['id']}/complete", reviewer_h)
    center = call("GET", path + "/execution-center", reviewer_h)
    assert center["workflow_run"]["status"] == "COMPLETED"
    assert center["delivery"] == {"status": "PENDING", "can_finalize": True}
    assert sum(x["title"] == "RUN_COMPLETED" and x["kind"] == "RUN_EVENT" for x in center["timeline"]) == 1
    assert call("GET", path + "/execution-center", worker)["delivery"]["can_finalize"] is False
    assert call("GET", task_path)["progress"] == 60
    assert call("GET", req_path + "/acceptance-report", reviewer_h)["ready_for_acceptance"] is False
    call("POST", path + "/finalize-delivery", worker, {}, 403)
    call("POST", path + "/finalize-delivery", reviewer_h, {}, 409)

    evidence = call("POST", task_path + "/artifacts", agent_h, {
        "artifact_type": "test_report", "uri": "https://example.invalid/published-delivery-report",
        "metadata": {"test_summary": {"total": 2, "passed": 2, "failed": 0}},
    })
    assert call("GET", "/api/v1/agents/me/grants", agent_h)["items"]
    call("POST", path + "/finalize-delivery", reviewer_h, {}, 409)
    call("POST", f"/api/v1/artifact-versions/{evidence['artifact_version_id']}/review", reviewer_h,
         {"decision": "APPROVE", "comment": "Delivery report verified"})
    # Changing the Task via a project-default transition must not create a second Run.
    call("POST", task_path + "/workflow-transition", ADMIN, {"target_stage": "REVIEW"}, 409)
    assert call("GET", task_path)["status"] == "IN_PROGRESS"
    closed = call("POST", path + "/finalize-delivery", reviewer_h, {"comment": "Task evidence confirmed"})
    assert closed["status"] == "DONE" and closed["progress"] == 100
    assert not closed["idempotent_replay"]
    repeated = call("POST", path + "/finalize-delivery", reviewer_h, {"comment": "Retry"})
    assert repeated["event_id"] == closed["event_id"] and repeated["idempotent_replay"]
    assert call("GET", path + "/execution-center", reviewer_h)["delivery"]["status"] == "DONE"
    assert len([r for r in call("GET", base + "/workflow-runs")["items"] if r["task_id"] == tid]) == 1
    call("GET", task_path + "/agent-grants", worker, status=409)
    call("GET", task_path, agent_h, status=403)
    grants = call("GET", "/api/v1/agent-grants/me", worker)["items"]
    settled = next(g for g in grants if g["id"] == grant["id"])
    assert settled["status"] == "COMPLETED" and settled["completed_at"] and settled["revoked_at"] is None
    events = call("GET", base + "/audit")["items"]
    results = [e for e in events if e["event_type"] == "task.workflow.transitioned" and e["task_id"] == tid]
    assert len(results) == 1 and results[0]["id"] == closed["event_id"]
    assert results[0]["actor_member_id"] == reviewer["id"]
    assert results[0]["payload"]["artifact_version_id"] == evidence["artifact_version_id"]
    assert len([e for e in events if e["event_type"] == "agent.task_grant.completed" and e["task_id"] == tid]) == 1
    assert call("GET", req_path + "/acceptance-report", reviewer_h)["ready_for_acceptance"] is True
    accepted = call("POST", req_path + "/acceptance", reviewer_h,
                    {"decision": "APPROVE", "verified_criteria": [0]})
    assert accepted["status"] == "ACCEPTED"
