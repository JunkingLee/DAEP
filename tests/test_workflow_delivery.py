"""Published Run completion and human Task delivery are distinct."""
import pytest

from app.core.database.connection import conn

from tests.api_support import ADMIN, bind_agent_to_task_project, client, setup_project_task
from tests.technical_acceptance_support import scope_technical_task, technical_approve, technical_proof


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

    preflight = path + "/delivery-preflight"
    assert call("GET", preflight, reviewer_h)["reason"] == "LATEST_COMPLETED_RUN_REQUIRED"
    call("GET", preflight, agent_h, status=403)
    outsider = call("POST", "/api/v1/members", body={"name": "Not a member of this project"})
    call("GET", preflight, {"Authorization": "Bearer " + outsider["token"]}, status=403)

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

    before = call("GET", base + "/audit")["items"]
    first_read = client.get(preflight, headers=reviewer_h)
    assert first_read.status_code == 200 and first_read.headers["cache-control"] == "private, no-store"
    missing = first_read.json()
    assert missing == call("GET", preflight, reviewer_h)
    assert call("GET", base + "/audit")["items"] == before
    assert missing["execution"] == {"run_id": run["id"], "status": "COMPLETED", "is_current": True}
    assert missing["task"] == {"id": tid, "status": "IN_PROGRESS"}
    assert missing["requirement"] == {"id": requirement["id"], "current_status": "OPEN"}
    assert (missing["reviewer_authorized"], missing["assessment"], missing["reason"]) == (
        True, "BLOCKED", "MISSING_TASK_ARTIFACT")
    masked = call("GET", preflight, worker)
    assert (masked["reviewer_authorized"], masked["assessment"], masked["reason"]) == (
        False, "NOT_EVALUATED", "REVIEWER_REQUIRED")
    assert "artifact" not in masked and "gate_key" not in masked and "technical_verification" not in masked

    scope = scope_technical_task(tid)
    evidence = call("POST", task_path + "/artifacts", agent_h, {
        "artifact_type": "test_report", "uri": "https://example.invalid/published-delivery-report",
        "metadata": {"test_summary": {"total": 2, "passed": 2, "failed": 0}},
        "technical_acceptance": technical_proof(scope),
    })
    assert call("GET", "/api/v1/agents/me/grants", agent_h)["items"]
    call("POST", path + "/finalize-delivery", reviewer_h, {}, 409)
    # The same human gains the existing Agent-owner review source only after
    # an artifact is attributable to their Agent. The Agent token still cannot review.
    positive_owner = call("GET", preflight, worker)
    assert positive_owner["reviewer_authorized"] and positive_owner["reason"] == "ARTIFACT_REVIEW_REQUIRED"
    assert call("GET", preflight, reviewer_h)["reason"] == "ARTIFACT_REVIEW_REQUIRED"
    confirmation = technical_approve(evidence['artifact_version_id'], scope, headers=reviewer_h)
    clear = call("GET", preflight, reviewer_h)
    assert clear["technical_verification"] == {
        "event_id": confirmation["event_id"], "decision": "APPROVE", "reviewer_member_id": reviewer["id"],
        "reviewed_at": confirmation["reviewed_at"], "artifact_version_id": evidence["artifact_version_id"],
        "artifact_version_number": clear["artifact"]["version_number"], "run_id": run["id"],
        "confirmed_criterion_ids": confirmation["technical_acceptance"]["confirmed_criterion_ids"],
    }
    assert clear["assessment"] == "NO_KNOWN_BLOCKER"
    assert clear["artifact"]["version_id"] == evidence["artifact_version_id"]
    assert clear["artifact"]["association"] == "TASK_VERSION_IN_RUN_WINDOW"
    # An imported duty/mixed gate must not disappear or be auto-converted.
    # Seed only obsolete historical config in isolated PostgreSQL; all repair
    # and delivery operations are real API routes.
    import json
    legacy_key = "LEGACY_DUTY_GATE"
    legacy_path = base + "/gates/" + legacy_key
    legacy = {"enabled": True, "required_roles": ["reviewer","tester"],
              "required_evidence": True, "required_all_tasks_done": False, "applies_to": "DONE"}
    with conn() as c:
        tenant = c.execute("SELECT tenant_id FROM projects WHERE id=?", (pid,)).fetchone()["tenant_id"]
        c.execute("""INSERT INTO project_gates(project_id,gate_key,tenant_id,config,updated_by,updated_at)
                     VALUES(?,?,?,?,?,?)""", (pid,legacy_key,tenant,json.dumps(legacy),"member-admin","2026-01-01T00:00:00+00:00"))
    audit_before = call("GET", base + "/audit")["items"]
    for headers in (ADMIN, reviewer_h):
        old_gate = call("GET", preflight, headers)
        assert (old_gate["assessment"], old_gate["reason"],old_gate["gate_key"]) == ("BLOCKED","GATE_CONFIGURATION_REQUIRED",legacy_key)
        failure=call("POST", path + "/finalize-delivery", headers, {}, 409)["detail"]
        assert failure["code"]=="INVALID_GATE_REQUIRED_ROLES" and failure["gate_key"]==legacy_key
    assert call("GET", base + "/audit")["items"] == audit_before
    assert call("GET", task_path)["status"] == "IN_PROGRESS"
    assert call("GET", base + "/gates")["gates"][legacy_key]["configuration_requires_review"]
    call("PUT",legacy_path,reviewer_h,{**legacy,"required_roles":["reviewer"]},403)
    for invalid in (["tester"],["reviewer","product"],["unknown"]):
        bad=call("PUT",legacy_path,ADMIN,{**legacy,"required_roles":invalid},422)["detail"]
        assert bad["code"]=="INVALID_GATE_REQUIRED_ROLES"
    for changes in ({"required_roles":[]},{"required_roles":["reviewer"],"enabled":False},
                    {"required_roles":["reviewer"],"required_evidence":False},
                    {"required_roles":["reviewer"],"required_all_tasks_done":True},
                    {"required_roles":["reviewer"],"applies_to":"REVIEW"}):
        denied=call("PUT",legacy_path,ADMIN,{**legacy,**changes,"repair_legacy_roles":True,"expected_legacy_config":legacy},409)["detail"]
        assert denied["code"]=="LEGACY_GATE_REPAIR_REQUIRED"
    assert call("GET", base + "/audit")["items"] == audit_before
    # Plain PUT is not an explicit legacy repair. A stale config is also rejected.
    no_flag=call("PUT",legacy_path,ADMIN,{**legacy,"required_roles":["reviewer"]},409)["detail"]
    assert no_flag["code"]=="LEGACY_GATE_REPAIR_REQUIRED"
    stale=call("PUT",legacy_path,ADMIN,{**legacy,"required_roles":["reviewer"],"repair_legacy_roles":True,
                                        "expected_legacy_config":{**legacy,"required_evidence":False}},409)["detail"]
    assert stale["code"]=="LEGACY_GATE_REPAIR_REQUIRED"
    repair_body={**legacy,"required_roles":["reviewer"],"repair_legacy_roles":True,"expected_legacy_config":legacy}
    call("PUT",legacy_path,ADMIN,repair_body)
    corrected = call("GET", preflight, reviewer_h)
    assert corrected["assessment"]=="NO_KNOWN_BLOCKER"
    repair = next(e for e in call("GET",base+"/audit")["items"] if e["event_type"]=="project.gate.updated" and e["payload"].get("gate_key")==legacy_key)
    assert repair["payload"]["legacy_config_repaired"] is True and repair["payload"]["legacy_required_roles_before"]==legacy["required_roles"]
    # Another operator may subsequently edit an already valid configuration.
    # Replaying the stale repair must preserve that newer configuration/audit.
    changed={**legacy,"required_roles":["reviewer"],"required_evidence":False,"applies_to":"REVIEW"}
    call("PUT",legacy_path,ADMIN,changed)
    stable=call("GET",base+"/audit")["items"]
    replay=call("PUT",legacy_path,ADMIN,repair_body,409)["detail"]
    assert replay["code"]=="LEGACY_GATE_REPAIR_REQUIRED"
    assert call("GET",base+"/gates")["gates"][legacy_key]["config"]==changed
    assert call("GET",base+"/audit")["items"]==stable
    # Restore the originally repaired DONE gate before completing this same Run.
    # The CAS replay exercise intentionally changed its evidence/stage conditions.
    restored={**legacy,"required_roles":["reviewer"]}
    call("PUT",legacy_path,ADMIN,restored)
    assert call("GET",base+"/gates")["gates"][legacy_key]["config"]==restored
    assert call("GET",preflight,reviewer_h)["assessment"]=="NO_KNOWN_BLOCKER"
    # A previously clear snapshot cannot authorize a later POST.
    gate_path = base + "/gates/LOCAL_RELEASE_REVIEW"
    call("PUT", gate_path, body={"enabled": True, "required_roles": ["manager"], "applies_to": "DONE"})
    denied = call("POST", path + "/finalize-delivery", reviewer_h, {}, 403)
    assert "LOCAL_RELEASE_REVIEW" in denied["detail"]
    gated = call("GET", preflight, reviewer_h)
    assert (gated["reviewer_authorized"], gated["assessment"], gated["reason"]) == (True, "BLOCKED", "PROJECT_GATE_ROLE")
    assert gated["gate_key"] == "LOCAL_RELEASE_REVIEW"
    assert gated["technical_verification"] == clear["technical_verification"]
    assert "artifact" not in gated and "delivery_receipt" not in gated
    assert call("GET", task_path)["status"] == "IN_PROGRESS"
    call("PUT", gate_path, body={"enabled": False, "applies_to": "DONE"})
    # Changing the Task via a project-default transition must not create a second Run.
    call("POST", task_path + "/workflow-transition", ADMIN, {"target_stage": "REVIEW"}, 409)
    assert call("GET", task_path)["status"] == "IN_PROGRESS"
    queue = base + "/qa-decisions"
    detail = queue + "/" + requirement["id"]
    assert call("GET", detail, reviewer_h)["state"] == "NOT_READY"
    assert not any(i["requirement_id"] == requirement["id"] for i in call("GET", queue, reviewer_h)["items"])
    call("GET", queue, worker, status=403)  # Task reviewer via Agent ownership does not confer QA authority
    call("GET", queue, agent_h, status=403)
    call("GET", detail, {"Authorization": "Bearer " + outsider["token"]}, status=403)
    closed = call("POST", path + "/finalize-delivery", reviewer_h, {"comment": "Task evidence confirmed"})
    assert closed["status"] == "DONE" and closed["progress"] == 100
    assert not closed["idempotent_replay"]
    repeated = call("POST", path + "/finalize-delivery", reviewer_h, {"comment": "Retry"})
    assert repeated["event_id"] == closed["event_id"] and repeated["idempotent_replay"]
    assert call("GET", preflight, reviewer_h)["reason"] == "ALREADY_DELIVERED"
    assert call("GET", preflight, reviewer_h)["requirement"]["current_status"] == "OPEN"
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
    snapshot = call("GET", base + "/audit")["items"]
    assert call("GET", path, reviewer_h)["requirement_id"] == requirement["id"]
    call("GET", detail, worker, status=403)
    call("GET", detail, agent_h, status=403)
    assert call("GET", base + "/audit")["items"] == snapshot
    receipt = call("GET", preflight, reviewer_h)["delivery_receipt"]
    assert receipt == {"event_id": closed["event_id"], "task_id": tid, "run_id": run["id"],
                       "artifact_version_id": evidence["artifact_version_id"],
                       "artifact_version_number": clear["artifact"]["version_number"]}
    before_reads = call("GET", base + "/audit")["items"]
    http = client.get(queue, headers=reviewer_h)
    assert http.status_code == 200 and http.headers["cache-control"] == "private, no-store"
    pending = next(i for i in http.json()["items"] if i["requirement_id"] == requirement["id"])
    assert pending == call("GET", detail, reviewer_h)
    assert pending["state"] == "PENDING" and pending["ready_for_acceptance"] and pending["decision"] is None
    assert call("GET", base + "/audit")["items"] == before_reads
    call("POST", req_path + "/acceptance", worker, {"decision": "APPROVE", "verified_criteria": [0]}, 403)
    call("POST", req_path + "/acceptance", agent_h, {"decision": "REJECT"}, 403)
    rejected = call("POST", req_path + "/acceptance", reviewer_h, {"decision": "REJECT", "comment": "Not accepted"})
    old = call("GET", detail + "?event_id=" + rejected["event_id"], reviewer_h)
    assert old["state"] == "DECIDED" and old["decision"]["decision"] == "REJECT" and not old["ready_for_acceptance"]
    accepted = call("POST", req_path + "/acceptance", reviewer_h,
                    {"decision": "APPROVE", "verified_criteria": [0]})
    assert accepted["status"] == "ACCEPTED"
    assert call("GET", detail + "?event_id=" + rejected["event_id"], reviewer_h) == old
    done = call("GET", detail, reviewer_h)
    assert done["state"] == "DECIDED" and done["decision"]["event_id"] == accepted["event_id"]
    assert call("GET", detail + "?event_id=" + accepted["event_id"], reviewer_h)["decision"]["decision"] == "APPROVE"
    assert not done["ready_for_acceptance"]
    assert done in call("GET", queue, reviewer_h)["items"]
    call("GET", detail + "?event_id=" + closed["event_id"], reviewer_h, status=404)
    other = call("POST", "/api/v1/projects", body={"name": "Other project"})
    call("GET", f"/api/v1/projects/{other['id']}/qa-decisions/{requirement['id']}?event_id={accepted['event_id']}", status=404)

    assert call("GET", preflight, reviewer_h)["requirement"]["current_status"] == "ACCEPTED"


@pytest.mark.parametrize("extra_gate,initial_node", [(None, "READY"), ("sibling", "READY"), ("work_package", "READY"),
                                                    (None, "DONE"), (None, "INSPECT")])
def test_corrective_restart_keeps_approved_history_but_requires_a_new_run_bound_artifact(extra_gate, initial_node):
    def call(method, path, body=None, status=200):
        response = client.request(method, "/api/v1" + path, headers=ADMIN, json=body)
        assert response.status_code == status, (path, response.text)
        return response.json()

    pid = call("POST", "/projects", {"name": "Corrective technical rerun"})["id"]
    base = f"/projects/{pid}"
    requirement = call("POST", "/requirements", {"project_id": pid, "title": "Original product baseline",
                                                  "acceptance_criteria": ["Match request and response"]})
    owned = {"node_type": "MANUAL", "actor_member_ids": ["member-admin"]}
    stages = [{"key": "DONE", "name": "End Run", "order": 1 if initial_node == "DONE" else 2, "node_config": owned}]
    if initial_node != "DONE":
        stages.insert(0, {"key": initial_node, "name": "Check delivery", "order": 1, "next_keys": ["DONE"], "node_config": owned})
    version = call("POST", base + "/workflow-versions", {"stages": stages})
    task = call("POST", "/tasks", {"requirement_id": requirement["id"], "title": "Deliver unchanged baseline",
                                 "workflow_version_id": version["id"]})
    tid = task["id"]
    task_path = f"/tasks/{tid}"
    scope = scope_technical_task(tid)
    old_run = scope["run_id"]
    assert old_run

    def complete_run(run_id):
        target = base + f"/workflow-runs/{run_id}"
        for _ in stages:
            state = call("GET", target + "/execution-center")["workflow_run"]
            step = state["current_step_instance_id"]
            human = call("POST", target + f"/steps/{step}/human-execution",
                         {"actor_member_id": "member-admin", "idempotency_key": step})["human_execution"]
            call("POST", target + f"/human-executions/{human['id']}/complete")
        assert call("GET", target + "/execution-center")["workflow_run"]["status"] == "COMPLETED"
        return target

    def submit(label, proof, expected=200):
        result = call("POST", task_path + "/artifacts", {
            "artifact_type": "test_report", "uri": "https://example.invalid/" + label,
            "metadata": {"test_summary": {"total": 1, "passed": 1, "failed": 0}},
            "technical_acceptance": proof,
        }, status=expected)
        return result["artifact_version_id"] if expected == 200 else result

    old_proof = technical_proof(scope, "https://example.invalid/A2-report", "a" * 64)
    first = submit("A2-before-correction", old_proof)
    technical_approve(first, scope)
    original_path = complete_run(old_run)
    assert call("POST", original_path + "/finalize-delivery", {"comment": "First delivery"})["status"] == "DONE"

    restarted = call("POST", original_path + "/restart", {
        "reason": f"QA reported original criterion gap for historical artifact {first}",
        "idempotency_key": "gap129-corrective-restart",
    })
    new_run = restarted["id"]
    assert new_run != old_run and restarted["parent_run_id"] == old_run
    current = call("GET", task_path)
    assert (current["status"], current["progress"], restarted["current_stage_key"]) == ("READY", 0, initial_node)
    restart_audit = [r["payload"] for r in call("GET", base + "/audit")["items"] if
                     r["event_type"] == "task.workflow.restarted" and r["task_id"] == tid and r["payload"]["workflow_run_id"] == new_run]
    assert len(restart_audit) == 1 and restart_audit[0]["to_status"] == "READY" and restart_audit[0]["from_status"] == "DONE"
    assert current["requirement_id"] == requirement["id"] and current["technical_acceptance"]["run_id"] == new_run
    held = call("GET", task_path + "/artifact-versions")["items"][0]
    assert held["id"] == first and held["review_status"] == "APPROVED"
    assert held["technical_acceptance"]["run_id"] == old_run
    assert held["technical_acceptance_blockers"] == ["TECHNICAL_EVIDENCE_STALE"]
    history = call("GET", original_path + "/delivery-preflight")
    assert not history["execution"]["is_current"] and history["reason"] == "HISTORICAL_RUN"
    assert "artifact" not in history
    assert history["delivery_receipt"]["artifact_version_id"] == first
    assert history["delivery_receipt"]["run_id"] == old_run
    assert history["technical_verification"]["run_id"] == old_run
    assert history["technical_verification"]["artifact_version_id"] == first

    corrected_path = complete_run(new_run)
    empty = call("GET", corrected_path + "/delivery-preflight")
    assert empty["reason"] == "ARTIFACT_BEFORE_RUN" and empty["technical_verification"] is None
    call("POST", corrected_path + "/finalize-delivery", {"comment": "Cannot reuse historical A2"}, 409)
    late = submit("late-evidence", old_proof, expected=409)
    assert late["detail"]["code"] == "TECHNICAL_RUN_CHANGED"
    copied = submit("relabelled-evidence", {**old_proof, "run_id": new_run}, expected=409)
    assert copied["detail"]["code"] == "TECHNICAL_EVIDENCE_REUSED"
    current_scope = current["technical_acceptance"]
    new_proof = technical_proof(current_scope, "https://example.invalid/A3-report", "b" * 64)
    new_artifact = submit("A3-after-correction", new_proof)
    confirmed = technical_approve(new_artifact, current_scope)
    assert confirmed["technical_acceptance"]["run_id"] == new_run
    new_tech = call("GET", corrected_path + "/delivery-preflight")["technical_verification"]
    assert (new_tech["event_id"],new_tech["run_id"],new_tech["artifact_version_id"]) == (
        confirmed["event_id"],new_run,new_artifact)
    assert call("GET", original_path + "/delivery-preflight")["technical_verification"] == history["technical_verification"]
    # The configurable sibling rule applies to other tasks of the same requirement,
    # not every explicit dependency. Turning it off restores the existing policy.
    expected_versions = [(new_artifact, "APPROVED"), (first, "APPROVED")]
    if extra_gate == "sibling":
        gate_path = base + "/gates/ALL_SIBLINGS"
        call("PUT", gate_path, {"enabled": True, "required_all_tasks_done": True})
        assert call("GET", corrected_path + "/delivery-preflight")["assessment"] == "NO_KNOWN_BLOCKER"
        sibling = call("POST", "/tasks", {"requirement_id": requirement["id"], "title": "Independent sibling"})
        blocked = call("GET", corrected_path + "/delivery-preflight")
        assert blocked["reason"] == "OTHER_REQUIREMENT_TASKS_PENDING" and blocked["gate_key"] == "ALL_SIBLINGS"
        rejected = call("POST", corrected_path + "/finalize-delivery", {}, 409)["detail"]
        assert blocked["related"] == {"kind": "REQUIREMENT_TASK", "task_id": sibling["id"]}
        assert sibling["id"] in rejected["pending_task_ids"]
        assert blocked["assessment"] == "BLOCKED" and blocked["technical_verification"] == new_tech
        assert "artifact" not in blocked and "delivery_receipt" not in blocked
        # Superseding the approved candidate WITHIN this Run must revoke this
        # projection, not accidentally surface the previous review of the same Run.
        new_artifact = submit("same-run-new-candidate", technical_proof(current_scope, digest="c" * 64))
        pending = call("GET", corrected_path + "/delivery-preflight")
        assert pending["reason"] == "ARTIFACT_REVIEW_REQUIRED" and pending["technical_verification"] is None
        second = technical_approve(new_artifact, current_scope)
        rebound = call("GET", corrected_path + "/delivery-preflight")
        assert rebound["reason"] == "OTHER_REQUIREMENT_TASKS_PENDING"
        assert rebound["technical_verification"]["event_id"] == second["event_id"] != new_tech["event_id"]
        assert rebound["technical_verification"]["artifact_version_id"] == new_artifact
        assert call("GET", original_path + "/delivery-preflight")["technical_verification"] == history["technical_verification"]
        expected_versions.insert(0, (new_artifact, "APPROVED"))
        call("PUT", gate_path, {"enabled": False})
    if extra_gate == "work_package":
        # The custom all-siblings gate is absent. This must be the distinct child-WP condition.
        teammate = call("POST", "/members", {"name": "Preflight supporting work"})
        call("POST", base + "/members", {"member_id": teammate["id"], "role": "member"})
        member_h = {"Authorization": "Bearer " + teammate["token"]}
        registered = client.post("/api/v1" + base + "/agents/register", headers=member_h, json={
            "agent_name": "preflight-worker", "capabilities": [], "protocols": ["mcp"], "status": "AVAILABLE"})
        assert registered.status_code == 200, registered.text
        package = call("POST", task_path + "/work-packages", {
            "title": "Supporting evidence", "assignee_member_id": teammate["id"], "agent_name": "preflight-worker"})
        child = package["task_id"]
        child_path = f"/tasks/{child}"
        scope_technical_task(child, ids=[], reason="Supporting work only; parent owns technical acceptance")

        def check_package_block(done, has_artifact):
            result = call("GET", corrected_path + "/delivery-preflight")
            assert result["reason"] == "ACTIVE_WORK_PACKAGES_UNDELIVERED"
            assert result["assessment"] == "BLOCKED" and result["technical_verification"] == new_tech
            assert "artifact" not in result and "delivery_receipt" not in result
            assert result["related"] == {"kind": "WORK_PACKAGE", "work_package_id": package["id"], "task_id": child,
                                         "task_done": done, "has_artifact": has_artifact}
            denied = call("POST", corrected_path + "/finalize-delivery", {}, 409)
            assert denied["detail"] == "Active work packages must be completed and carry delivery evidence"

        check_package_block(False, False)
        # A DONE child without artifacts may exist in imported history. Only this
        # isolated fixture seeds it; the assertions use the real GET and POST.
        with conn() as c:
            c.execute("UPDATE tasks SET status='DONE' WHERE id=?", (child,))
        check_package_block(True, False)
        with conn() as c:
            c.execute("UPDATE tasks SET status='READY' WHERE id=?", (child,))
        call("POST", child_path + "/artifacts", {"artifact_type": "test_report",
             "uri": "https://example.invalid/support-report", "metadata": {"test_summary": {"total": 1, "passed": 1}}})
        check_package_block(False, True)
        with conn() as c:
            c.execute("UPDATE tasks SET status='DONE' WHERE id=?", (child,))
        assert call("GET", corrected_path + "/delivery-preflight")["assessment"] == "NO_KNOWN_BLOCKER"
    assert call("POST", corrected_path + "/finalize-delivery", {"comment": "A3 evidence matched"})["status"] == "DONE"
    versions = call("GET", task_path + "/artifact-versions")["items"]
    assert [(v["id"], v["review_status"]) for v in versions] == expected_versions
    report = call("GET", f"/requirements/{requirement['id']}/acceptance-report")
    assert report["status"] == "OPEN"
    if extra_gate == "sibling":
        assert not report["ready_for_acceptance"] and sibling["id"] in report["missing_delivery_evidence_task_ids"]
    elif extra_gate == "work_package":
        # Child has an artifact, but its version has not been independently approved for QA.
        assert not report["ready_for_acceptance"] and child in report["missing_artifact_version_task_ids"]
    else:
        assert report["ready_for_acceptance"] is True
    assert next(item for item in report["tasks"] if item["id"] == tid)["latest_artifact_version"]["id"] == new_artifact
