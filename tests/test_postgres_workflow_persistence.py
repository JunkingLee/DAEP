"""PostgreSQL-backed Workflow Run persistence regression tests."""
import json
import os
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
pytestmark = pytest.mark.skipif(
    not os.getenv('DATABASE_URL', '').startswith(('postgresql://', 'postgres://')),
    reason='requires the PostgreSQL service configured by the migrations CI job',
)

from app.main import app
from app.core.database import connection
from app.workflow.stores.runs import record_workflow_transition


def test_task_creation_and_workflow_rework_history_persist_in_postgres():
    assert connection.DATABASE_URL.startswith(("postgresql://", "postgres://"))
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers,
                          json={"name": f"PG Workflow persistence {suffix}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"PG Workflow requirement {suffix}",
        "description": "Exercise PostgreSQL Workflow persistence",
        "acceptance_criteria": ["Workflow history is durable"],
    })
    assert requirement.status_code == 200, requirement.text
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"],
        "title": f"PG Workflow task {suffix}",
        "description": "Task creation must create a Workflow Run atomically",
    })
    assert task.status_code == 200, task.text
    task_id = task.json()["id"]

    with connection.conn() as db:
        run = db.execute("""SELECT id,tenant_id,project_id,task_id,status,
            current_stage_key,workflow_snapshot_sha256 FROM workflow_runs
            WHERE project_id=? AND task_id=? AND status='ACTIVE'""",
            (project_id, task_id)).fetchone()
        assert run is not None
        assert run["task_id"] == task_id and run["project_id"] == project_id
        assert run["workflow_snapshot_sha256"]
        started = db.execute("""SELECT event_type,sequence_no FROM workflow_run_events
            WHERE tenant_id=? AND workflow_run_id=? ORDER BY sequence_no""",
            (run["tenant_id"], run["id"])).fetchall()
        assert [x["event_type"] for x in started] == ["RUN_STARTED"]
        assert [x["sequence_no"] for x in started] == [1]
        stages = [
            {"key":"OPEN","name":"需求待办","order":1},
            {"key":"IMPLEMENT","name":"研发实施","order":2},
            {"key":"TEST","name":"测试验证","order":3},
        ]
        first_stage = run["current_stage_key"]
        next_stage = "TEST" if first_stage != "TEST" else "IMPLEMENT"
        record_workflow_transition(db, tenant_id=run["tenant_id"],
            project_id=project_id, task_id=task_id, from_stage=first_stage,
            to_stage=next_stage, actor_member_id=None, actor_type="SYSTEM",
            comment="PostgreSQL persistence regression", stages=stages,
            stamp="2026-12-10T00:00:00+00:00")

    with connection.conn() as db:
        current = db.execute("SELECT current_stage_key FROM workflow_runs WHERE id=?",
                             (run["id"],)).fetchone()
        history = db.execute("""SELECT event_type,from_stage_key,to_stage_key,sequence_no
            FROM workflow_run_events WHERE tenant_id=? AND workflow_run_id=?
            ORDER BY sequence_no""", (run["tenant_id"],run["id"])).fetchall()
    assert current["current_stage_key"] == next_stage
    assert [x["sequence_no"] for x in history] == [1,2]
    assert history[-1]["event_type"] == "STAGE_TRANSITIONED"
    assert history[-1]["from_stage_key"] == first_stage
    assert history[-1]["to_stage_key"] == next_stage



def test_runtime_step_and_gate_instances_are_authoritative_runtime_state():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers, json={"name": f"Runtime domain {suffix}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Runtime requirement {suffix}",
        "description": "Runtime domain test", "acceptance_criteria": ["step state"],
    })
    assert requirement.status_code == 200, requirement.text
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"], "title": f"Runtime task {suffix}",
        "description": "Runtime domain test",
    })
    assert task.status_code == 200, task.text
    task_id = task.json()["id"]
    with connection.conn() as db:
        run = db.execute("SELECT id,tenant_id,current_stage_key FROM workflow_runs WHERE task_id=? AND status='ACTIVE'", (task_id,)).fetchone()
        assert run is not None
        steps = db.execute("SELECT step_key,status FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? ORDER BY updated_at,id", (run["tenant_id"], run["id"])).fetchall()
        assert len(steps) == 1
        assert steps[0]["step_key"] == run["current_stage_key"]
        assert steps[0]["status"] == "READY"
        db.execute("UPDATE workflow_step_instances SET status='COMPLETED',completed_at=?,updated_at=? WHERE tenant_id=? AND workflow_run_id=?", ("2026-12-12T00:00:00+00:00","2026-12-12T00:00:00+00:00",run["tenant_id"],run["id"]))
        db.execute("INSERT INTO workflow_gate_instances (id,tenant_id,workflow_run_id,step_instance_id,gate_key,status,approver_snapshot_json,definition_snapshot_json,opened_at) VALUES (?,?,?,?,?,?,?,?,?)", ("gate_test_"+suffix,run["tenant_id"],run["id"],steps[0]["id"] if "id" in steps[0] else db.execute("SELECT id FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? LIMIT 1",(run["tenant_id"],run["id"])).fetchone()["id"],"human-check","WAITING",'[{"member_id":"member-admin"}]','{"required":true}',"2026-12-12T00:00:00+00:00"))
        gate = db.execute("SELECT status,gate_key FROM workflow_gate_instances WHERE tenant_id=? AND id=?", (run["tenant_id"],"gate_test_"+suffix)).fetchone()
        assert gate["status"] == "WAITING"
        assert gate["gate_key"] == "human-check"


def test_agent_execution_binds_to_step_and_review_completes_agent_step():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers,
                          json={"name": f"Execution binding {suffix}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Execution requirement {suffix}",
        "description": "Step binding", "acceptance_criteria": ["execution is bound"],
    })
    assert requirement.status_code == 200, requirement.text
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"],
        "title": f"Execution task {suffix}",
        "description": "Agent execution binds to the runtime Step Instance",
    })
    assert task.status_code == 200, task.text
    task_id = task.json()["id"]

    with connection.conn() as db:
        run = db.execute(
            "SELECT id,tenant_id,current_stage_key FROM workflow_runs "
            "WHERE project_id=? AND task_id=? AND status='ACTIVE'",
            (project_id, task_id),
        ).fetchone()
        step = db.execute(
            "SELECT id,status,step_key FROM workflow_step_instances "
            "WHERE tenant_id=? AND workflow_run_id=? ORDER BY updated_at,id LIMIT 1",
            (run["tenant_id"], run["id"]),
        ).fetchone()
        assert step["status"] == "READY"

        plan = SimpleNamespace(
            tenant_id=run["tenant_id"], project_id=project_id, task_id=task_id,
            workflow_run_id=run["id"], stage_key=step["step_key"],
            profile_key="default", initiated_by_member_id="member-admin",
            idempotency_key=f"binding:{suffix}", timeout_seconds=300,
            max_retries=1, retry_delay_seconds=0,
        )
        from app.workflow.stores.agent_execution import create_or_get_execution
        execution, created = create_or_get_execution(
            db, plan, "2026-12-12T00:00:00+00:00"
        )
        assert created is True
        assert execution["step_instance_id"] == step["id"]

        db.execute(
            "UPDATE workflow_step_instances SET status='RUNNING',started_at=?,updated_at=? "
            "WHERE tenant_id=? AND id=?",
            ("2026-12-12T00:01:00+00:00", "2026-12-12T00:01:00+00:00",
             run["tenant_id"], step["id"]),
        )
        db.execute(
            "UPDATE workflow_agent_executions SET worker_outcome='SUCCEEDED',updated_at=? "
            "WHERE tenant_id=? AND id=?",
            ("2026-12-12T00:02:00+00:00", run["tenant_id"], execution["id"]),
        )
        artifact_id = "wfaart_" + suffix
        db.execute(
            """INSERT INTO workflow_agent_execution_artifacts
               (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,
                title,uri,commit_sha,metadata_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (artifact_id, run["tenant_id"], execution["id"], project_id, task_id,
             "deliverable", "report", "Agent deliverable",
             "https://example.com/artifacts/" + suffix, None, "{}", "2026-12-12T00:02:00+00:00"),
        )
        from app.workflow.runtime.service import create_artifact_revision, record_agent_artifact_review
        revision = create_artifact_revision(
            db, tenant_id=run["tenant_id"], artifact_id=artifact_id,
            execution_id=execution["id"], step_instance_id=step["id"],
            uri="https://example.com/artifacts/" + suffix,
            commit_sha=None, metadata={}, timestamp="2026-12-12T00:02:00+00:00",
        )
        record_agent_artifact_review(
            db, tenant_id=run["tenant_id"], artifact_revision_id=revision["id"],
            artifact_id=artifact_id, reviewer_member_id="member-admin",
            decision="APPROVED", comment="accepted",
            idempotency_key=f"review:{suffix}", timestamp="2026-12-12T00:03:00+00:00",
        )
        final_step = db.execute(
            "SELECT status FROM workflow_step_instances WHERE tenant_id=? AND id=?",
            (run["tenant_id"], step["id"]),
        ).fetchone()
        assert final_step["status"] == "COMPLETED"


def test_agent_execution_claim_moves_bound_step_to_running():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers,
                          json={"name": f"Execution lifecycle {suffix}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Lifecycle requirement {suffix}",
        "description": "Execution claim lifecycle", "acceptance_criteria": ["running"],
    })
    assert requirement.status_code == 200, requirement.text
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"],
        "title": f"Lifecycle task {suffix}",
        "description": "Claiming an execution starts its Step Instance",
    })
    assert task.status_code == 200, task.text

    with connection.conn() as db:
        run = db.execute(
            "SELECT id,tenant_id,current_stage_key FROM workflow_runs "
            "WHERE project_id=? AND task_id=? AND status='ACTIVE'",
            (project_id, task.json()["id"]),
        ).fetchone()
        step = db.execute(
            "SELECT id,status,step_key FROM workflow_step_instances "
            "WHERE tenant_id=? AND workflow_run_id=? ORDER BY updated_at,id LIMIT 1",
            (run["tenant_id"], run["id"]),
        ).fetchone()
        from app.workflow.stores.agent_execution import create_or_get_execution, claim_execution_leases

        plan = SimpleNamespace(
            tenant_id=run["tenant_id"], project_id=project_id, task_id=task.json()["id"],
            workflow_run_id=run["id"], stage_key=step["step_key"], profile_key="default",
            initiated_by_member_id="member-admin", idempotency_key=f"lifecycle:{suffix}",
            timeout_seconds=300, max_retries=0, retry_delay_seconds=0,
        )
        execution, created = create_or_get_execution(
            db, plan, "2026-12-12T01:00:00+00:00"
        )
        assert created is True
        assert execution["step_instance_id"] == step["id"]

        claimed = claim_execution_leases(
            db, worker_id="worker-lifecycle", limit=1, lease_seconds=300,
            timestamp="2026-12-12T01:01:00+00:00",
            lease_expires_at="2026-12-12T01:06:00+00:00",
            project_id=project_id, tenant_id=run["tenant_id"],
        )
        assert len(claimed) == 1
        assert claimed[0]["step_instance_id"] == step["id"]
        current = db.execute(
            "SELECT status FROM workflow_step_instances WHERE tenant_id=? AND id=?",
            (run["tenant_id"], step["id"]),
        ).fetchone()
        assert current["status"] == "RUNNING"


def test_same_stage_transition_does_not_create_duplicate_step_or_force_terminal_run():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers,
                          json={"name": f"Same stage runtime {suffix}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Same stage requirement {suffix}",
        "description": "Same-stage transition", "acceptance_criteria": ["no duplicate step"],
    })
    assert requirement.status_code == 200, requirement.text
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"],
        "title": f"Same stage task {suffix}", "description": "Runtime transition",
    })
    assert task.status_code == 200, task.text

    with connection.conn() as db:
        run = db.execute(
            "SELECT id,tenant_id,current_stage_key,status FROM workflow_runs "
            "WHERE project_id=? AND task_id=? AND status='ACTIVE'",
            (project_id, task.json()["id"]),
        ).fetchone()
        key = run["current_stage_key"]
        from app.workflow.stores.runs import record_workflow_transition
        stages = [
            {"key": key, "name": "Configured current", "order": 1,
             "node_config": {"node_type": "MANUAL"}},
            {"key": "NEXT_" + suffix, "name": "Configured next", "order": 2,
             "node_config": {"node_type": "SYSTEM", "run_status": "COMPLETED"}},
        ]
        before = db.execute(
            "SELECT COUNT(*) AS n FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=?",
            (run["tenant_id"], run["id"]),
        ).fetchone()["n"]
        record_workflow_transition(
            db, tenant_id=run["tenant_id"], project_id=project_id, task_id=task.json()["id"],
            from_stage=key, to_stage=key, actor_member_id=None, actor_type="SYSTEM",
            comment="same-stage observation", stages=stages,
            stamp="2026-12-12T02:00:00+00:00",
        )
        after = db.execute(
            "SELECT COUNT(*) AS n FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=?",
            (run["tenant_id"], run["id"]),
        ).fetchone()["n"]
        assert after == before
        current = db.execute(
            "SELECT status,current_stage_key FROM workflow_runs WHERE tenant_id=? AND id=?",
            (run["tenant_id"], run["id"]),
        ).fetchone()
        assert current["status"] == "ACTIVE"
        assert current["current_stage_key"] == key

        record_workflow_transition(
            db, tenant_id=run["tenant_id"], project_id=project_id, task_id=task.json()["id"],
            from_stage=key, to_stage="NEXT_" + suffix, actor_member_id=None, actor_type="SYSTEM",
            comment="configured terminal", stages=stages,
            stamp="2026-12-12T02:01:00+00:00",
        )
        final = db.execute(
            "SELECT status,current_stage_key FROM workflow_runs WHERE tenant_id=? AND id=?",
            (run["tenant_id"], run["id"]),
        ).fetchone()
        assert final["status"] == "COMPLETED"
        assert final["current_stage_key"] == "NEXT_" + suffix


def _configure_runtime_snapshot(db, run_id, tenant_id, stages):
    import json
    payload = json.dumps(stages, ensure_ascii=False)
    db.execute(
        "UPDATE workflow_runs SET workflow_snapshot_json=?,current_stage_key=? WHERE tenant_id=? AND id=?",
        (payload, stages[0]["key"], tenant_id, run_id),
    )
    step = db.execute(
        "SELECT id FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? "
        "ORDER BY updated_at,id LIMIT 1", (tenant_id, run_id)
    ).fetchone()
    db.execute(
        "UPDATE workflow_step_instances SET step_key=?,step_definition_snapshot_json=? "
        "WHERE tenant_id=? AND id=?",
        (stages[0]["key"], json.dumps(stages[0], ensure_ascii=False), tenant_id, step["id"]),
    )
    return step["id"]


def test_completed_step_automatically_activates_configured_next_step():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers, json={"name": f"Auto next {suffix}"})
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Auto next req {suffix}",
        "description": "auto next", "acceptance_criteria": ["next"],
    })
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"], "title": f"Auto next task {suffix}",
        "description": "auto next",
    })
    assert task.status_code == 200, task.text
    with connection.conn() as db:
        run = db.execute(
            "SELECT id,tenant_id FROM workflow_runs WHERE project_id=? AND task_id=? AND status='ACTIVE'",
            (project_id, task.json()["id"]),
        ).fetchone()
        stages = [
            {"key":"A_"+suffix, "name":"A", "order":1, "next_keys":["B_"+suffix],
             "node_config":{"node_type":"SYSTEM"}},
            {"key":"B_"+suffix, "name":"B", "order":2, "next_keys":[],
             "node_config":{"node_type":"MANUAL"}},
        ]
        step_id = _configure_runtime_snapshot(db, run["id"], run["tenant_id"], stages)
        from app.workflow.runtime.service import transition_step_instance, advance_completed_step
        transition_step_instance(db, tenant_id=run["tenant_id"], step_instance_id=step_id,
                                 to_status="RUNNING", timestamp="2026-12-12T03:00:00+00:00")
        transition_step_instance(db, tenant_id=run["tenant_id"], step_instance_id=step_id,
                                 to_status="COMPLETED", timestamp="2026-12-12T03:01:00+00:00")
        result = advance_completed_step(db, tenant_id=run["tenant_id"], workflow_run_id=run["id"],
                                        step_instance_id=step_id, timestamp="2026-12-12T03:01:00+00:00")
        assert result["advanced"] is True
        next_step = db.execute(
            "SELECT step_key,status FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? AND step_key=?",
            (run["tenant_id"], run["id"], "B_"+suffix),
        ).fetchone()
        assert next_step["status"] == "READY"


def test_completed_step_opens_gate_and_approval_activates_configured_path():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers, json={"name": f"Gate next {suffix}"})
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Gate req {suffix}",
        "description": "gate runtime", "acceptance_criteria": ["gate"],
    })
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"], "title": f"Gate task {suffix}",
        "description": "gate runtime",
    })
    assert task.status_code == 200, task.text
    with connection.conn() as db:
        run = db.execute(
            "SELECT id,tenant_id FROM workflow_runs WHERE project_id=? AND task_id=? AND status='ACTIVE'",
            (project_id, task.json()["id"]),
        ).fetchone()
        stages = [
            {"key":"REVIEW_STEP_"+suffix, "name":"Review", "order":1, "next_keys":[],
             "node_config":{"node_type":"MANUAL","gate":{
                 "enabled":True,"key":"GATE_"+suffix,"approver_member_ids":["member-admin"],
                 "approved_next_key":"PASS_"+suffix,"rejected_next_key":"REWORK_"+suffix}}},
            {"key":"PASS_"+suffix, "name":"Pass", "order":2, "next_keys":[],
             "node_config":{"node_type":"SYSTEM"}},
            {"key":"REWORK_"+suffix, "name":"Rework", "order":3, "next_keys":[],
             "node_config":{"node_type":"MANUAL"}},
        ]
        step_id = _configure_runtime_snapshot(db, run["id"], run["tenant_id"], stages)
        from app.workflow.runtime.service import transition_step_instance, advance_completed_step, decide_gate
        transition_step_instance(db, tenant_id=run["tenant_id"], step_instance_id=step_id,
                                 to_status="RUNNING", timestamp="2026-12-12T04:00:00+00:00")
        transition_step_instance(db, tenant_id=run["tenant_id"], step_instance_id=step_id,
                                 to_status="COMPLETED", timestamp="2026-12-12T04:01:00+00:00")
        opened = advance_completed_step(db, tenant_id=run["tenant_id"], workflow_run_id=run["id"],
                                        step_instance_id=step_id, timestamp="2026-12-12T04:01:00+00:00")
        gate = opened["gate"]
        assert gate["status"] == "WAITING"
        assert __import__("json").loads(gate["approver_snapshot_json"])[0]["member_id"] == "member-admin"
        approved = decide_gate(db, tenant_id=run["tenant_id"], gate_instance_id=gate["id"],
                               decision="APPROVED", decided_by_member_id="member-admin", comment="ok",
                               idempotency_key=f"gate:{suffix}:approve", timestamp="2026-12-12T04:02:00+00:00")
        assert approved["decision"] == "APPROVED"
        replay = decide_gate(
            db, tenant_id=run["tenant_id"], gate_instance_id=gate["id"],
            decision="APPROVED", decided_by_member_id="member-admin", comment="ok",
            idempotency_key=f"gate:{suffix}:approve", timestamp="2026-12-12T04:03:00+00:00")
        assert replay["id"] == approved["id"]
        decision_count = db.execute(
            "SELECT COUNT(*) AS n FROM workflow_gate_decisions WHERE tenant_id=? AND gate_instance_id=?",
            (run["tenant_id"], gate["id"]),
        ).fetchone()
        assert decision_count["n"] == 1
        next_step = db.execute(
            "SELECT step_key,status FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? AND step_key=?",
            (run["tenant_id"], run["id"], "PASS_"+suffix),
        ).fetchone()
        assert next_step["status"] == "READY"


def test_rejected_gate_creates_configured_rework_step_and_preserves_history():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers, json={"name": f"Gate rework {suffix}"})
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Gate rework req {suffix}",
        "description": "gate rework", "acceptance_criteria": ["rework"],
    })
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"], "title": f"Gate rework task {suffix}",
        "description": "gate rework",
    })
    assert task.status_code == 200, task.text
    with connection.conn() as db:
        run = db.execute(
            "SELECT id,tenant_id FROM workflow_runs WHERE project_id=? AND task_id=? AND status='ACTIVE'",
            (project_id, task.json()["id"]),
        ).fetchone()
        stages = [
            {"key":"REVIEW_"+suffix, "name":"Review", "order":1, "next_keys":[],
             "node_config":{"node_type":"MANUAL","gate":{
                 "enabled":True,"key":"GATE_"+suffix,"approver_member_ids":["member-admin"],
                 "approved_next_key":"PASS_"+suffix,"rejected_next_key":"REWORK_"+suffix}}},
            {"key":"PASS_"+suffix, "name":"Pass", "order":2, "next_keys":[],
             "node_config":{"node_type":"SYSTEM"}},
            {"key":"REWORK_"+suffix, "name":"Rework", "order":3, "next_keys":[],
             "node_config":{"node_type":"MANUAL"}},
        ]
        step_id = _configure_runtime_snapshot(db, run["id"], run["tenant_id"], stages)
        from app.workflow.runtime.service import transition_step_instance, advance_completed_step, decide_gate
        transition_step_instance(db, tenant_id=run["tenant_id"], step_instance_id=step_id,
                                 to_status="RUNNING", timestamp="2026-12-12T05:00:00+00:00")
        transition_step_instance(db, tenant_id=run["tenant_id"], step_instance_id=step_id,
                                 to_status="COMPLETED", timestamp="2026-12-12T05:01:00+00:00")
        gate = advance_completed_step(db, tenant_id=run["tenant_id"], workflow_run_id=run["id"],
                                      step_instance_id=step_id, timestamp="2026-12-12T05:01:00+00:00")["gate"]
        decision = decide_gate(db, tenant_id=run["tenant_id"], gate_instance_id=gate["id"],
                               decision="REJECTED", decided_by_member_id="member-admin", comment="需要返工",
                               idempotency_key=f"gate:{suffix}:reject", timestamp="2026-12-12T05:02:00+00:00")
        assert decision["decision"] == "REJECTED"
        rework = db.execute(
            "SELECT id,status,rework_of_step_instance_id FROM workflow_step_instances "
            "WHERE tenant_id=? AND workflow_run_id=? AND step_key=?",
            (run["tenant_id"], run["id"], "REWORK_"+suffix),
        ).fetchone()
        assert rework["status"] == "READY"
        assert rework["rework_of_step_instance_id"] == step_id
        gate_row = db.execute(
            "SELECT status FROM workflow_gate_instances WHERE tenant_id=? AND id=?",
            (run["tenant_id"], gate["id"]),
        ).fetchone()
        assert gate_row["status"] == "REJECTED"


def test_human_step_execution_completes_step_and_uses_runtime_continuation():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers, json={"name": f"Human runtime {suffix}"})
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Human req {suffix}",
        "description": "human runtime", "acceptance_criteria": ["human"],
    })
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"], "title": f"Human task {suffix}",
        "description": "human runtime",
    })
    assert task.status_code == 200, task.text
    with connection.conn() as db:
        run = db.execute(
            "SELECT id,tenant_id FROM workflow_runs WHERE project_id=? AND task_id=? AND status='ACTIVE'",
            (project_id, task.json()["id"]),
        ).fetchone()
        stages = [
            {"key":"HUMAN_"+suffix, "name":"Human Work", "order":1, "next_keys":["NEXT_"+suffix],
             "actor_member_ids":["member-admin"], "node_config":{"node_type":"MANUAL"}},
            {"key":"NEXT_"+suffix, "name":"Next", "order":2, "next_keys":[],
             "node_config":{"node_type":"SYSTEM"}},
        ]
        step_id = _configure_runtime_snapshot(db, run["id"], run["tenant_id"], stages)
        from app.workflow.runtime.service import create_human_execution, complete_human_execution
        execution = create_human_execution(
            db, tenant_id=run["tenant_id"], workflow_run_id=run["id"],
            step_instance_id=step_id, actor_member_id="member-admin",
            timestamp="2026-12-12T06:00:00+00:00", idempotency_key=f"human:{suffix}",
        )
        assert execution["status"] == "RUNNING"
        completed = complete_human_execution(
            db, tenant_id=run["tenant_id"], execution_id=execution["id"],
            actor_member_id="member-admin", timestamp="2026-12-12T06:01:00+00:00",
        )
        assert completed["status"] == "COMPLETED"
        current = db.execute(
            "SELECT step_key,status FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? "
            "AND status IN ('READY','RUNNING') ORDER BY updated_at DESC,id DESC LIMIT 1", (run["tenant_id"], run["id"])
        ).fetchone()
        assert current["step_key"] == "NEXT_"+suffix
        assert current["status"] == "READY"



def test_execution_center_returns_unified_runtime_read_model():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers,
                          json={"name": f"Execution center {suffix}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Execution center requirement {suffix}",
        "description": "Unified runtime read model",
        "acceptance_criteria": ["read model exposes runtime facts"],
    })
    assert requirement.status_code == 200, requirement.text
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"],
        "title": f"Execution center task {suffix}",
        "description": "Execution Center should not require frontend stitching",
    })
    assert task.status_code == 200, task.text
    task_id = task.json()["id"]

    with connection.conn() as db:
        run = db.execute(
            "SELECT id,tenant_id,current_stage_key FROM workflow_runs "
            "WHERE project_id=? AND task_id=? AND status='ACTIVE'",
            (project_id, task_id),
        ).fetchone()
        step = db.execute(
            "SELECT id,step_key FROM workflow_step_instances "
            "WHERE tenant_id=? AND workflow_run_id=? ORDER BY updated_at,id LIMIT 1",
            (run["tenant_id"], run["id"]),
        ).fetchone()
        assert step is not None
        artifact_id = "wfaart_center_" + suffix
        execution_id = "wfaexec_center_" + suffix
        db.execute(
            """INSERT INTO workflow_agent_executions
               (id,tenant_id,project_id,task_id,workflow_run_id,step_instance_id,stage_key,
                profile_key,initiated_by_member_id,idempotency_key,status,timeout_seconds,
                max_retries,retry_delay_seconds,result_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (execution_id,run["tenant_id"],project_id,task_id,run["id"],step["id"],
             step["step_key"],"default","member-admin","center:"+suffix,"PLANNED",300,1,1,"{}",
             "2026-12-12T00:00:00+00:00","2026-12-12T00:00:00+00:00"),
        )
        db.execute(
            """INSERT INTO workflow_agent_execution_artifacts
               (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,
                title,uri,commit_sha,metadata_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (artifact_id,run["tenant_id"],execution_id,project_id,task_id,
             "deliverable","report","Center artifact","https://example.com/"+suffix,
             None,"{}","2026-12-12T00:01:00+00:00"),
        )

    response = client.get(
        f"/api/v1/projects/{project_id}/workflow-runs/{run['id']}/execution-center",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["workflow_run"]["id"] == run["id"]
    assert body["steps"][0]["id"] == step["id"]
    assert body["agent_executions"][0]["id"] == execution_id
    assert body["artifacts"][0]["id"] == artifact_id
    assert body["meta"]["source_of_truth"].startswith("runtime tables")
    assert {item["kind"] for item in body["timeline"]} >= {"STEP","AGENT_EXECUTION","ARTIFACT"}


def test_multi_branch_requires_explicit_runtime_selection():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers, json={"name": f"Branch {suffix}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Branch requirement {suffix}",
        "description": "explicit branch selection", "acceptance_criteria": ["branch"],
    })
    assert requirement.status_code == 200, requirement.text
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"], "title": f"Branch task {suffix}",
        "description": "runtime branch selection",
    })
    assert task.status_code == 200, task.text
    with connection.conn() as db:
        run = db.execute("SELECT id,tenant_id FROM workflow_runs WHERE project_id=? AND task_id=? AND status='ACTIVE'",
                         (project_id, task.json()["id"])).fetchone()
        step = db.execute("SELECT * FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? ORDER BY updated_at,id LIMIT 1",
                          (run["tenant_id"], run["id"])).fetchone()
        definition = json.loads(step["step_definition_snapshot_json"])
        definition["next_keys"] = ["BRANCH_A", "BRANCH_B"]
        db.execute("UPDATE workflow_step_instances SET step_definition_snapshot_json=?,status='COMPLETED' WHERE tenant_id=? AND id=?",
                   (json.dumps(definition), run["tenant_id"], step["id"]))
        for key in ("BRANCH_A", "BRANCH_B"):
            node = {"key": key, "name": key, "node_type": "HUMAN", "next_keys": []}
            snapshot = json.loads(run["workflow_snapshot_json"]) if run.get("workflow_snapshot_json") else []
            snapshot.append(node)
        db.execute("UPDATE workflow_runs SET workflow_snapshot_json=? WHERE tenant_id=? AND id=?",
                   (json.dumps(snapshot), run["tenant_id"], run["id"]))
    response = client.post(
        f"/api/v1/projects/{project_id}/workflow-runs/{run['id']}/steps/{step['id']}/branch-selection",
        headers=headers,
        json={"selected_next_key":"BRANCH_B","comment":"choose B","idempotency_key":"branch-"+suffix},
    )
    assert response.status_code == 200, response.text
    assert response.json()["branch_selection"]["step_instance"]["step_key"] == "BRANCH_B"

def test_execution_center_exposes_explicit_branch_and_rework_lineage():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers, json={"name": f"Lineage center {suffix}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Lineage requirement {suffix}",
        "description": "Execution Center lineage", "acceptance_criteria": ["branch and rework"],
    })
    assert requirement.status_code == 200, requirement.text
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"], "title": f"Lineage task {suffix}",
        "description": "Explicit branch selection and rework lineage",
    })
    assert task.status_code == 200, task.text

    with connection.conn() as db:
        run = db.execute(
            "SELECT id,tenant_id,current_stage_key FROM workflow_runs "
            "WHERE project_id=? AND task_id=? AND status='ACTIVE'",
            (project_id, task.json()["id"]),
        ).fetchone()
        assert run is not None
        stages = [
            {"key": "BRANCH_" + suffix, "name": "分支入口", "order": 1,
             "next_keys": ["PATH_A_" + suffix, "PATH_B_" + suffix],
             "node_config": {"node_type": "SYSTEM"}},
            {"key": "PATH_A_" + suffix, "name": "路径 A", "order": 2,
             "next_keys": ["BRANCH_" + suffix], "node_config": {"node_type": "SYSTEM"}},
            {"key": "PATH_B_" + suffix, "name": "路径 B", "order": 3,
             "node_config": {"node_type": "SYSTEM"}},
        ]
        step_id = _configure_runtime_snapshot(db, run["id"], run["tenant_id"], stages)
        db.execute(
            "UPDATE workflow_step_instances SET status='COMPLETED',completed_at=?,updated_at=? "
            "WHERE tenant_id=? AND id=?",
            ("2026-12-12T03:00:00+00:00", "2026-12-12T03:00:00+00:00",
             run["tenant_id"], step_id),
        )
        from app.workflow.runtime.service import advance_completed_step, select_next_branch, _activate_next_step
        result = advance_completed_step(
            db, tenant_id=run["tenant_id"], workflow_run_id=run["id"],
            step_instance_id=step_id, timestamp="2026-12-12T03:01:00+00:00",
        )
        assert result["reason"] == "branch_selection_required"
        branch = select_next_branch(
            db, tenant_id=run["tenant_id"], workflow_run_id=run["id"],
            step_instance_id=step_id, selected_next_key="PATH_A_" + suffix,
            decided_by_member_id="member-admin", idempotency_key="branch-lineage-"+suffix,
            comment="choose configured A", timestamp="2026-12-12T03:02:00+00:00",
        )
        assert branch["selected_next_key"] == "PATH_A_" + suffix
        path_a = branch["step_instance"]
        rework = _activate_next_step(
            db, tenant_id=run["tenant_id"], workflow_run_id=run["id"],
            source_step=path_a, target_key="BRANCH_" + suffix,
            timestamp="2026-12-12T03:03:00+00:00", rework=True,
        )
        assert rework["rework_of_step_instance_id"] == path_a["id"]

        from app.workflow.read_models.execution_center import build_workflow_execution_center
        model = build_workflow_execution_center(
            db, tenant_id=run["tenant_id"], project_id=project_id, workflow_run_id=run["id"],
        )
        assert model["branch_selections"][0]["selected_next_key"] == "PATH_A_" + suffix
        assert any(
            link["from_step_instance_id"] == path_a["id"]
            and link["to_step_instance_id"] == rework["id"]
            for link in model["rework_links"]
        )
        assert any(
            step["id"] == rework["id"] and step["rework"]["is_rework"]
            for step in model["steps"]
        )

def test_terminal_completed_step_completes_workflow_run_without_inventing_next_step():
    headers = {"Authorization": f"Bearer {app.state.settings.admin_token}"}
    suffix = uuid.uuid4().hex[:10]
    client = TestClient(app)
    project = client.post("/api/v1/projects", headers=headers, json={"name": f"Terminal run {suffix}"})
    assert project.status_code == 200, project.text
    project_id = project.json()["id"]
    requirement = client.post("/api/v1/requirements", headers=headers, json={
        "project_id": project_id, "title": f"Terminal req {suffix}",
        "description": "terminal runtime", "acceptance_criteria": ["run completion"],
    })
    task = client.post("/api/v1/tasks", headers=headers, json={
        "requirement_id": requirement.json()["id"], "title": f"Terminal task {suffix}",
        "description": "terminal runtime",
    })
    assert task.status_code == 200, task.text
    with connection.conn() as db:
        run = db.execute(
            "SELECT id,tenant_id FROM workflow_runs WHERE project_id=? AND task_id=? AND status='ACTIVE'",
            (project_id, task.json()["id"]),
        ).fetchone()
        stages = [{
            "key": "TERMINAL_" + suffix, "name": "Terminal",
            "order": 1, "next_keys": [], "node_config": {"node_type": "SYSTEM"},
        }]
        step_id = _configure_runtime_snapshot(db, run["id"], run["tenant_id"], stages)
        from app.workflow.runtime.service import transition_step_instance, advance_completed_step
        transition_step_instance(db, tenant_id=run["tenant_id"], step_instance_id=step_id,
                                 to_status="RUNNING", timestamp="2026-12-12T07:00:00+00:00")
        transition_step_instance(db, tenant_id=run["tenant_id"], step_instance_id=step_id,
                                 to_status="COMPLETED", timestamp="2026-12-12T07:01:00+00:00")
        result = advance_completed_step(
            db, tenant_id=run["tenant_id"], workflow_run_id=run["id"],
            step_instance_id=step_id, timestamp="2026-12-12T07:01:00+00:00",
        )
        assert result["reason"] == "workflow_run_completed"
        assert result["run"]["status"] == "COMPLETED"
        stored = db.execute(
            "SELECT status,completed_at FROM workflow_runs WHERE tenant_id=? AND id=?",
            (run["tenant_id"], run["id"]),
        ).fetchone()
        assert stored["status"] == "COMPLETED"
        assert stored["completed_at"] is not None
