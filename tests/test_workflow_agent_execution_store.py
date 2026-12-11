import sqlite3
from types import SimpleNamespace

import pytest

from app.workflow_agent_runtime import (
    AgentExecutionContext, AgentProfile, AgentProfileRegistry, plan_agent_execution,
)
from app.workflow_run_store import ensure_workflow_run_schema

from app.workflow_agent_execution_store import (
    complete_dry_run, create_or_get_execution, ensure_workflow_agent_execution_schema,
    get_execution, list_execution_events, task_execution_acceptance_blockers,
)


class ConnectionFactory:
    def __init__(self, connection):
        self.connection = connection

    def __call__(self):
        return self.connection


def setup_store():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    ensure_workflow_agent_execution_schema(ConnectionFactory(connection))
    return connection


def make_plan():
    context = AgentExecutionContext(
        tenant_id="tenant-a", project_id="project-a", task_id="task-a",
        workflow_run_id="run-a", stage_key="IMPLEMENT", actor_member_id="member-a",
        actor_type="MEMBER", task_status="IN_PROGRESS", assignment_status="ACCEPTED",
    )
    config = {
        "node_type": "AGENT", "agent_profile_key": "engineering.default",
        "timeout_seconds": 120, "max_retries": 2, "retry_delay_seconds": 15,
    }
    registry = AgentProfileRegistry((AgentProfile(
        key="engineering.default", tenant_id="tenant-a",
        allowed_project_ids=("project-a",),
    ),))
    return plan_agent_execution(config, context, registry)


def test_create_or_get_is_idempotent_and_audits_only_first_insert():
    c = setup_store()
    plan = make_plan()
    first, created = create_or_get_execution(c, plan, "2026-12-07T00:00:00+00:00")
    second, created_again = create_or_get_execution(c, plan, "2026-12-07T00:01:00+00:00")
    assert created is True
    assert created_again is False
    assert first["id"] == second["id"]
    events = list_execution_events(c, tenant_id="tenant-a", execution_id=first["id"])
    assert [event["event_type"] for event in events] == ["workflow.agent_execution.planned"]


def test_dry_run_transition_is_terminal_and_redacts_untrusted_result_fields():
    c = setup_store()
    plan = make_plan()
    record, _ = create_or_get_execution(c, plan, "2026-12-07T00:00:00+00:00")
    result = complete_dry_run(
        c, tenant_id="tenant-a", execution_id=record["id"],
        actor_member_id="member-a", timestamp="2026-12-07T00:00:01+00:00",
        result={"message": "No dispatch", "timeout_seconds": 120,
                "prompt": "secret prompt", "token": "secret token"},
    )
    assert result["status"] == "DRY_RUN"
    assert "secret" not in result["result_json"]
    assert len(list_execution_events(c, tenant_id="tenant-a", execution_id=record["id"])) == 2
    complete_dry_run(
        c, tenant_id="tenant-a", execution_id=record["id"],
        actor_member_id="member-a", timestamp="2026-12-07T00:00:02+00:00",
        result={"message": "second"},
    )
    assert len(list_execution_events(c, tenant_id="tenant-a", execution_id=record["id"])) == 2


def test_execution_records_and_events_are_tenant_scoped():
    c = setup_store()
    record, _ = create_or_get_execution(c, make_plan(), "2026-12-07T00:00:00+00:00")
    assert get_execution(c, tenant_id="tenant-b", execution_id=record["id"]) is None
    assert list_execution_events(c, tenant_id="tenant-b", execution_id=record["id"]) == []


def test_task_acceptance_gate_requires_worker_success_and_all_current_run_artifacts_approved():
    c = setup_store()
    ensure_workflow_run_schema(ConnectionFactory(c))
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','REVIEW','[]','2026-12-07T00:00:00Z','2026-12-07T00:00:00Z')"""
    )
    record, _ = create_or_get_execution(c, make_plan(), "2026-12-07T00:00:01+00:00")
    blockers = task_execution_acceptance_blockers(
        c, tenant_id="tenant-a", project_id="project-a", task_id="task-a")
    assert blockers[0]["reasons"] == ["WORKER_NOT_SUCCEEDED", "NO_ARTIFACTS"]

    c.execute(
        "UPDATE workflow_agent_executions SET worker_outcome='SUCCEEDED' WHERE id=?",
        (record["id"],),
    )
    c.execute(
        """INSERT INTO workflow_agent_execution_artifacts
           (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,title,uri,created_at)
           VALUES('artifact-a','tenant-a',?,'project-a','task-a','commit-a','git_commit',
                  'Implementation','https://git.example/commit/abc','2026-12-07T00:00:02Z')""",
        (record["id"],),
    )
    blockers = task_execution_acceptance_blockers(
        c, tenant_id="tenant-a", project_id="project-a", task_id="task-a")
    assert blockers[0]["reasons"] == ["ARTIFACTS_PENDING_REVIEW"]
    assert blockers[0]["pending_artifact_ids"] == ["artifact-a"]

    c.execute(
        """UPDATE workflow_agent_execution_artifacts
           SET review_status='APPROVED',reviewed_by_member_id='reviewer-a',
               reviewed_at='2026-12-07T00:00:03Z'
           WHERE id='artifact-a'"""
    )
    assert task_execution_acceptance_blockers(
        c, tenant_id="tenant-a", project_id="project-a", task_id="task-a") == []

    # Unknown or missing review states are not equivalent to human approval.
    c.execute(
        "UPDATE workflow_agent_execution_artifacts SET review_status='UNKNOWN' WHERE id='artifact-a'"
    )
    blockers = task_execution_acceptance_blockers(
        c, tenant_id="tenant-a", project_id="project-a", task_id="task-a")
    assert blockers[0]["reasons"] == ["ARTIFACT_REVIEW_STATUS_UNKNOWN"]
    assert blockers[0]["unknown_review_artifact_ids"] == ["artifact-a"]
    c.execute(
        "UPDATE workflow_agent_execution_artifacts SET review_status='APPROVED' WHERE id='artifact-a'"
    )

    # A historical execution from a closed Run must not block a reopened Task.
    c.execute("UPDATE workflow_runs SET status='COMPLETED' WHERE id='run-a'")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
           VALUES('run-b','tenant-a','project-a','task-a','ACTIVE','REVIEW','[]','2026-12-08T00:00:00Z','2026-12-08T00:00:00Z')"""
    )
    assert task_execution_acceptance_blockers(
        c, tenant_id="tenant-a", project_id="project-a", task_id="task-a") == []


def test_registered_worker_claim_is_tenant_scoped_for_expiry_sweep_and_queue():
    from app.workflow_agent_execution_store import claim_execution_leases

    c = setup_store()
    stamp = "2026-12-09T00:00:00+00:00"
    for execution_id, tenant_id, project_id, worker_id, lease_expiry in (
        ("own-expired", "tenant-a", "project-a", "worker-a", "2026-12-08T23:59:00+00:00"),
        ("other-expired", "tenant-b", "project-b", "worker-b", "2026-12-08T23:59:00+00:00"),
    ):
        c.execute(
            """INSERT INTO workflow_agent_executions
               (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
                initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
                retry_delay_seconds,worker_id,lease_token,lease_expires_at,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,'PLANNED',120,2,0,?,'lease-token',?,?,?)""",
            (execution_id,tenant_id,project_id,"task-"+tenant_id,"run-"+tenant_id,
             "IMPLEMENT","engineering.default","member-a","key-"+execution_id,
             worker_id,lease_expiry,stamp,stamp),
        )
    # A queued record in another tenant must not be leased by this registered Worker.
    c.execute(
        """INSERT INTO workflow_agent_executions
           (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
            initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
            retry_delay_seconds,created_at,updated_at)
           VALUES('other-queued','tenant-b','project-b','task-b','run-b','IMPLEMENT',
                  'engineering.default','member-b','key-other-queued','PLANNED',120,2,0,?,?)""",
        (stamp,stamp),
    )

    claimed = claim_execution_leases(
        c, worker_id="worker-a", limit=5, lease_seconds=60,
        timestamp=stamp, lease_expires_at="2026-12-09T00:01:00+00:00",
        project_id="project-a", tenant_id="tenant-a",
    )
    assert claimed == []
    own = c.execute(
        "SELECT lease_recovery_state FROM workflow_agent_executions WHERE id='own-expired'"
    ).fetchone()
    other = c.execute(
        "SELECT lease_recovery_state FROM workflow_agent_executions WHERE id='other-expired'"
    ).fetchone()
    queued = c.execute(
        "SELECT worker_id,lease_recovery_state FROM workflow_agent_executions WHERE id='other-queued'"
    ).fetchone()
    assert own["lease_recovery_state"] == "REQUIRED"
    assert other["lease_recovery_state"] == "NONE"
    assert queued["worker_id"] is None
    assert queued["lease_recovery_state"] == "NONE"
