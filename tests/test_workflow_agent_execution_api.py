import json
import sqlite3

import pytest
from fastapi import HTTPException

from app.workflow_agent_execution_api import register_workflow_agent_execution_routes
from app.workflow_run_store import ensure_workflow_run_schema
from app.workflow_agent_execution_store import (
    create_or_get_execution,
    create_or_get_orchestrated_execution,
    ensure_workflow_agent_execution_schema,
    report_execution_result,
)
from app.workflow_agent_runtime import AgentExecutionContext, AgentProfile, AgentProfileRegistry, plan_agent_execution


class FakeApp:
    def __init__(self):
        self.routes = {}

    def get(self, path, **_kwargs):
        def decorator(fn):
            self.routes[path] = fn
            return fn
        return decorator

    def post(self, path, **_kwargs):
        def decorator(fn):
            self.routes[path] = fn
            return fn
        return decorator

    def patch(self, path, **_kwargs):
        def decorator(fn):
            self.routes[path] = fn
            return fn
        return decorator


def _setup():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute(
        "CREATE TABLE projects(id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, status TEXT NOT NULL, name TEXT NOT NULL DEFAULT 'Project A')"
    )
    c.execute(
        """CREATE TABLE requirements(
            id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT 'Requirement',
            description TEXT NOT NULL DEFAULT '',
            acceptance_criteria TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'OPEN',
            created_at TEXT NOT NULL DEFAULT '2026-12-07T00:00:00+00:00'
        )"""
    )
    c.execute(
        """CREATE TABLE tasks(
            id TEXT PRIMARY KEY, requirement_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT 'Task',
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'READY',
            progress INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT '2026-12-07T00:00:00+00:00',
            updated_at TEXT NOT NULL DEFAULT '2026-12-07T00:00:00+00:00'
        )"""
    )
    c.execute(
        """INSERT INTO projects(id,tenant_id,status) VALUES('project-a','tenant-a','ACTIVE')"""
    )
    c.execute("CREATE TABLE members(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,name TEXT NOT NULL)")
    c.execute("INSERT INTO members(id,tenant_id,name) VALUES('member-a','tenant-a','Reviewer A')")
    c.execute("INSERT INTO members(id,tenant_id,name) VALUES('member-b','tenant-a','Manager B')")
    c.execute("CREATE TABLE project_members(project_id TEXT NOT NULL,member_id TEXT NOT NULL,role TEXT NOT NULL)")
    c.execute("""CREATE TABLE workflow_runs(
        id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,task_id TEXT NOT NULL,
        status TEXT NOT NULL,current_stage_key TEXT NOT NULL,workflow_snapshot_json TEXT NOT NULL,
        started_at TEXT NOT NULL DEFAULT '',updated_at TEXT NOT NULL DEFAULT ''
    )""")
    c.execute("INSERT INTO project_members(project_id,member_id,role) VALUES('project-a','member-a','reviewer')")
    c.execute("INSERT INTO project_members(project_id,member_id,role) VALUES('project-a','member-b','manager')")
    c.execute(
        """INSERT INTO requirements(id,project_id) VALUES('req-a','project-a')"""
    )
    c.execute(
        """INSERT INTO tasks(id,requirement_id) VALUES('task-a','req-a')"""
    )
    ensure_workflow_agent_execution_schema(lambda: c)
    ensure_workflow_run_schema(lambda: c)
    c.commit()
    return c


def _plan():
    context = AgentExecutionContext(
        tenant_id="tenant-a", project_id="project-a", task_id="task-a",
        workflow_run_id="run-a", stage_key="IMPLEMENT", actor_member_id="member-a",
        actor_type="MEMBER", task_status="IN_PROGRESS", assignment_status="ACCEPTED",
    )
    registry = AgentProfileRegistry((
        AgentProfile(
            key="engineering.default", tenant_id="tenant-a",
            allowed_project_ids=("project-a",),
        ),
    ))
    return plan_agent_execution(
        {
            "node_type": "AGENT",
            "agent_profile_key": "engineering.default",
            "timeout_seconds": 120,
            "max_retries": 2,
            "retry_delay_seconds": 15,
        },
        context,
        registry,
    )


def _routes(c, *, require_worker=None, now=None, enqueue_notification=None, tapd_client_factory=None, actor_override=None):
    app = FakeApp()

    def actor(_authorization):
        return actor_override or {
            "id": "member-a",
            "tenant_id": "tenant-a",
            "role": "developer",
            "actor_type": "MEMBER",
        }

    def require_project_access(db, project_id, current):
        row = db.execute(
            "SELECT tenant_id,status FROM projects WHERE id=?", (project_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Project not found")
        if row["tenant_id"] != current["tenant_id"]:
            raise HTTPException(403, "Tenant isolation violation")

    def require_task_access(db, task_id, current):
        row = db.execute(
            """SELECT p.tenant_id FROM tasks t
               JOIN requirements r ON r.id=t.requirement_id
               JOIN projects p ON p.id=r.project_id
               WHERE t.id=?""",
            (task_id,),
        ).fetchone()
        if not row or row["tenant_id"] != current["tenant_id"]:
            raise HTTPException(403, "Task access denied")

    register_workflow_agent_execution_routes(
        app, lambda: c, actor, require_project_access, require_task_access,
        require_worker=require_worker, now=now,
        enqueue_notification=enqueue_notification,
        tapd_client_factory=tapd_client_factory or __import__('app.tapd_integration', fromlist=['TapdClient']).TapdClient,
    )
    return app.routes


def test_execution_api_lists_filters_and_paginates_without_sensitive_fields():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """UPDATE workflow_agent_executions
           SET result_json=? WHERE id=?""",
        (json.dumps({"message": "No dispatch", "token": "secret-token"}), record["id"]),
    )
    routes = _routes(c)
    list_route = routes["/api/v1/projects/{project_id}/workflow-agent-executions"]
    detail_route = routes["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}"]

    listed = list_route("project-a", limit=1, offset=0, authorization="Bearer member")
    assert listed["total"] == 1
    assert listed["has_more"] is False
    assert listed["items"][0]["status"] == "PLANNED"
    assert listed["items"][0]["result"] == {"message": "No dispatch"}
    assert "failure_message" not in listed["items"][0]
    assert "token" not in json.dumps(listed)

    detail = detail_route("project-a", record["id"], authorization="Bearer member")
    assert detail["id"] == record["id"]
    assert "failure_message" not in detail


def test_execution_queue_overview_separates_queued_leased_delayed_and_expired_items():
    c = _setup()
    records = []
    for index in range(4):
        task_id = f"task-{index}"
        c.execute(
            "INSERT INTO tasks(id,requirement_id,title) VALUES(?,?,?)",
            (task_id, "req-a", f"Task {index}"),
        )
        context = AgentExecutionContext(
            tenant_id="tenant-a", project_id="project-a", task_id=task_id,
            workflow_run_id="run-a", stage_key="IMPLEMENT", actor_member_id="member-a",
            actor_type="MEMBER", task_status="IN_PROGRESS", assignment_status="ACCEPTED",
        )
        registry = AgentProfileRegistry((
            AgentProfile(
                key="engineering.default", tenant_id="tenant-a",
                allowed_project_ids=("project-a",),
            ),
        ))
        plan = plan_agent_execution(
            {"node_type": "AGENT", "agent_profile_key": "engineering.default",
             "timeout_seconds": 120, "max_retries": 2, "retry_delay_seconds": 15},
            context, registry,
        )
        record, _ = create_or_get_execution(c, plan, "2026-12-08T00:00:00+00:00")
        records.append(record)
    c.execute(
        """UPDATE workflow_agent_executions SET worker_id='worker-a',
           lease_expires_at='2026-12-08T00:10:00+00:00',
           heartbeat_at='2026-12-08T00:09:00+00:00' WHERE id=?""",
        (records[1]["id"],),
    )
    c.execute(
        """UPDATE workflow_agent_executions SET available_at='2026-12-08T01:00:00+00:00'
           WHERE id=?""",
        (records[2]["id"],),
    )
    c.execute(
        """UPDATE workflow_agent_executions SET worker_id='worker-old',
           lease_expires_at='2026-12-08T00:01:00+00:00' WHERE id=?""",
        (records[3]["id"],),
    )
    routes = _routes(c, now=lambda: "2026-12-08T00:05:00+00:00")
    result = routes[
        "/api/v1/projects/{project_id}/workflow-agent-executions/queue"
    ]("project-a", authorization="Bearer member")
    assert result["summary"]["queued"] == 1
    assert result["summary"]["leased"] == 1
    assert result["summary"]["delayed"] == 1
    assert result["summary"]["expired"] == 1
    assert result["summary"]["active_workers"] == 1
    assert result["workers"][0]["worker_id"] == "worker-a"
    assert result["queued_items"][0]["id"] == records[0]["id"]
    assert "lease_token" not in json.dumps(result)
    assert "secret" not in json.dumps(result)



def test_execution_queue_reports_read_only_runtime_and_waiting_alerts(monkeypatch):
    from dataclasses import replace

    c = _setup()
    records = []
    for index in range(4):
        task_id = "task-a" if index == 0 else f"alert-task-{index}"
        if index:
            c.execute("INSERT INTO tasks(id,requirement_id,title) VALUES(?,?,?)",
                      (task_id, "req-a", f"Alert Task {index}"))
        plan = replace(_plan(), task_id=task_id, idempotency_key=f"alert-case-{index}")
        record, _ = create_or_get_execution(c, plan, "2026-12-08T00:00:00+00:00")
        records.append(record)
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_id='worker-timeout',lease_expires_at='2026-12-08T00:10:00+00:00',
               heartbeat_at='2026-12-08T00:04:50+00:00',
               worker_started_at='2026-12-08T00:00:00+00:00',timeout_seconds=60
           WHERE id=?""", (records[0]["id"],)
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_id='worker-expired',lease_expires_at='2026-12-08T00:04:00+00:00',
               heartbeat_at='2026-12-08T00:04:30+00:00',
               worker_started_at='2026-12-08T00:04:00+00:00',timeout_seconds=600
           WHERE id=?""", (records[1]["id"],)
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_id='worker-stale',lease_expires_at='2026-12-08T00:10:00+00:00',
               heartbeat_at='2026-12-08T00:00:00+00:00',
               worker_started_at='2026-12-08T00:04:00+00:00',timeout_seconds=600
           WHERE id=?""", (records[2]["id"],)
    )
    c.execute(
        "UPDATE workflow_agent_executions SET created_at='2026-12-08T00:00:00+00:00' WHERE id=?",
        (records[3]["id"],)
    )
    c.commit()
    monkeypatch.setenv("DAEP_WORKER_HEARTBEAT_STALE_SECONDS", "180")
    monkeypatch.setenv("DAEP_WORKFLOW_QUEUE_ALERT_SECONDS", "60")
    routes = _routes(c, now=lambda: "2026-12-08T00:05:00+00:00")
    result = routes["/api/v1/projects/{project_id}/workflow-agent-executions/queue"](
        "project-a", limit=10, authorization="Bearer member"
    )
    assert result["alert_summary"] == {
        "LEASE_EXPIRED": 1, "EXECUTION_TIMEOUT": 1,
        "HEARTBEAT_STALE": 1, "QUEUE_WAIT_LONG": 1, "total": 4,
    }
    assert {item["type"] for item in result["alerts"]} == {
        "LEASE_EXPIRED", "EXECUTION_TIMEOUT", "HEARTBEAT_STALE", "QUEUE_WAIT_LONG",
    }
    assert all("lease_token" not in item for item in result["alerts"])
    assert result["worker_max_concurrency"] == 5

def test_execution_queue_overview_validates_limit_and_project_scope():
    c = _setup()
    routes = _routes(c)
    queue = routes["/api/v1/projects/{project_id}/workflow-agent-executions/queue"]
    with pytest.raises(HTTPException) as invalid_limit:
        queue("project-a", limit=100, authorization="Bearer member")
    assert invalid_limit.value.status_code == 422
    with pytest.raises(HTTPException) as missing_project:
        queue("missing-project", authorization="Bearer member")
    assert missing_project.value.status_code == 404


def test_execution_api_enforces_project_tenant_and_audit_event_pagination():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_agent_execution_events
           (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
           VALUES(?,?,?,?,?,?,?)""",
        (
            "evt-2", record["id"], "tenant-a", "workflow.agent_execution.dry_run",
            "member-a", "{}", "2026-12-07T00:01:00+00:00",
        ),
    )
    routes = _routes(c)
    events_route = routes["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/events"]
    events = events_route(
        "project-a", record["id"], limit=1, offset=1, authorization="Bearer member"
    )
    assert events["total"] == 2
    assert events["items"][0]["event_type"] == "workflow.agent_execution.dry_run"

    with pytest.raises(HTTPException) as cross_tenant:
        _routes(c)["/api/v1/projects/{project_id}/workflow-agent-executions"](
            "project-b", authorization="Bearer member"
        )
    # A non-existent or cross-tenant project is intentionally indistinguishable to callers.\n    assert cross_tenant.value.status_code == 404


def test_worker_claim_and_heartbeat_are_authenticated_leased_and_audited():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    stamps = iter([
        "2026-12-07T00:01:00+00:00",
        "2026-12-07T00:01:30+00:00",
        "2026-12-07T00:01:31+00:00",
        "2026-12-07T00:01:32+00:00",
    ])
    auth_calls = []
    def require_worker(authorization):
        auth_calls.append(authorization)
        if authorization != "Bearer worker-secret":
            raise HTTPException(401, "invalid worker")
    routes = _routes(c, require_worker=require_worker, now=lambda: next(stamps))
    claim = routes["/internal/v1/workflow-agent-executions/claim"]
    heartbeat = routes["/internal/v1/workflow-agent-executions/{execution_id}/heartbeat"]

    claimed = claim({"worker_id": "worker-a", "limit": 5, "lease_seconds": 60},
                    authorization="Bearer worker-secret")
    assert claimed["count"] == 1
    lease = claimed["items"][0]
    assert lease["id"] == record["id"]
    assert lease["attempt_count"] == 1
    assert lease["lease_expires_at"] == "2026-12-07T00:02:00+00:00"
    assert "lease_token" in lease

    assert claim({"worker_id": "worker-b"}, authorization="Bearer worker-secret")["count"] == 0
    renewed = heartbeat(record["id"], {
        "worker_id": "worker-a", "lease_token": lease["lease_token"], "lease_seconds": 120
    }, authorization="Bearer worker-secret")
    assert renewed["heartbeat_at"] == "2026-12-07T00:01:31+00:00"
    assert renewed["lease_expires_at"] == "2026-12-07T00:03:31+00:00"

    with pytest.raises(HTTPException) as wrong_owner:
        heartbeat(record["id"], {
            "worker_id": "worker-b", "lease_token": lease["lease_token"]
        }, authorization="Bearer worker-secret")
    assert wrong_owner.value.status_code == 409

    events = c.execute(
        "SELECT event_type,worker_id FROM workflow_agent_execution_worker_events ORDER BY created_at,id"
    ).fetchall()
    assert [row["event_type"] for row in events] == [
        "workflow.agent_execution.lease_claimed", "workflow.agent_execution.heartbeat"
    ]
    assert all(row["worker_id"] == "worker-a" for row in events)
    timeline = routes["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/events"](
        "project-a", record["id"], limit=10, offset=0, authorization="Bearer member"
    )
    worker_events = [item for item in timeline["items"] if item["actor_type"] == "WORKER"]
    assert [item["event_type"] for item in worker_events] == [
        "workflow.agent_execution.lease_claimed", "workflow.agent_execution.heartbeat"
    ]
    assert len(auth_calls) == 4


def test_worker_claim_never_leases_two_executions_for_the_same_task():
    from dataclasses import replace

    c = _setup()
    first, _ = create_or_get_execution(c, _plan(), "2026-12-08T00:00:00+00:00")
    second, _ = create_or_get_execution(
        c, replace(_plan(), idempotency_key="same-task-second-execution"),
        "2026-12-08T00:00:01+00:00",
    )
    stamps = iter([
        "2026-12-08T00:01:00+00:00",
        "2026-12-08T00:01:01+00:00",
        "2026-12-08T00:01:02+00:00",
    ])
    routes = _routes(
        c, require_worker=lambda authorization: None,
        now=lambda: next(stamps),
    )
    claim = routes["/internal/v1/workflow-agent-executions/claim"]
    first_claim = claim(
        {"worker_id": "worker-a", "limit": 10, "lease_seconds": 60},
        authorization="Bearer worker-secret",
    )
    assert [item["id"] for item in first_claim["items"]] == [first["id"]]

    blocked = claim(
        {"worker_id": "worker-b", "limit": 10, "lease_seconds": 60},
        authorization="Bearer worker-secret",
    )
    assert blocked["count"] == 0

    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_outcome='SUCCEEDED',lease_token=NULL,lease_expires_at=NULL
           WHERE id=?""",
        (first["id"],),
    )
    c.commit()
    next_claim = claim(
        {"worker_id": "worker-b", "limit": 10, "lease_seconds": 60},
        authorization="Bearer worker-secret",
    )
    assert [item["id"] for item in next_claim["items"]] == [second["id"]]


def test_worker_claim_respects_per_worker_concurrency_limit(monkeypatch):
    from dataclasses import replace

    c = _setup()
    first, _ = create_or_get_execution(c, _plan(), "2026-12-08T00:00:00+00:00")
    second, _ = create_or_get_execution(
        c, replace(_plan(), idempotency_key="second-task-capacity"),
        "2026-12-08T00:00:01+00:00",
    )
    c.execute("UPDATE workflow_agent_executions SET task_id='task-b' WHERE id=?", (second["id"],))
    c.commit()
    monkeypatch.setenv("DAEP_WORKER_MAX_CONCURRENCY", "1")
    stamps = iter(["2026-12-08T00:01:00+00:00", "2026-12-08T00:01:01+00:00"])
    routes = _routes(c, require_worker=lambda authorization: None, now=lambda: next(stamps))
    claim = routes["/internal/v1/workflow-agent-executions/claim"]
    first_claim = claim(
        {"worker_id": "worker-cap", "limit": 10, "lease_seconds": 60},
        authorization="Bearer worker-secret",
    )
    assert first_claim["count"] == 1
    assert first_claim["max_concurrency"] == 1
    assert first_claim["active_executions"] == 1
    blocked = claim(
        {"worker_id": "worker-cap", "limit": 10, "lease_seconds": 60},
        authorization="Bearer worker-secret",
    )
    assert blocked["count"] == 0
    assert blocked["active_executions"] == 1

def test_worker_expired_lease_is_quarantined_until_runtime_stop_confirmation():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute("UPDATE workflow_agent_executions SET max_retries=1 WHERE id=?", (record["id"],))
    stamps = iter(["2026-12-07T00:01:00+00:00", "2026-12-07T00:01:11+00:00", "2026-12-07T00:01:22+00:00"])
    def require_worker(authorization):
        if authorization != "Bearer worker-secret": raise HTTPException(401, "invalid worker")
    routes = _routes(c, require_worker=require_worker, now=lambda: next(stamps))
    claim = routes["/internal/v1/workflow-agent-executions/claim"]
    first = claim({"worker_id":"worker-a","lease_seconds":10,"limit":1}, authorization="Bearer worker-secret")
    assert first["count"] == 1 and first["items"][0]["attempt_count"] == 1
    second = claim({"worker_id":"worker-b","lease_seconds":10}, authorization="Bearer worker-secret")
    assert second["count"] == 0
    row = c.execute("SELECT status,attempt_count,lease_recovery_state,worker_id FROM workflow_agent_executions WHERE id=?", (record["id"],)).fetchone()
    assert row["status"] == "PLANNED" and row["attempt_count"] == 1
    assert row["lease_recovery_state"] == "REQUIRED" and row["worker_id"] == "worker-a"
    blocked = claim({"worker_id":"worker-c","lease_seconds":10}, authorization="Bearer worker-secret")
    assert blocked["count"] == 0
    event = c.execute("SELECT event_type,payload_json FROM workflow_agent_execution_worker_events WHERE execution_id=? ORDER BY created_at DESC,id DESC LIMIT 1", (record["id"],)).fetchone()
    assert event["event_type"] == "workflow.agent_execution.lease_recovery_required"
    assert "does not prove" in json.loads(event["payload_json"])["warning"]


def test_worker_result_requires_live_lease_and_records_success_and_failure():
    from dataclasses import replace

    c = _setup()
    success_record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    failure_plan = replace(_plan(), idempotency_key="wfagent_failure_case")
    stamps = iter([
        "2026-12-07T00:01:00+00:00",
        "2026-12-07T00:01:05+00:00",
        "2026-12-07T00:01:06+00:00",
        "2026-12-07T00:02:00+00:00",
        "2026-12-07T00:02:05+00:00",
        "2026-12-07T00:02:06+00:00",
        "2026-12-07T00:03:00+00:00",
        "2026-12-07T00:03:01+00:00",
        "2026-12-07T00:03:02+00:00",
        "2026-12-07T00:03:03+00:00",
    ])

    def require_worker(authorization):
        if authorization != "Bearer worker-secret":
            raise HTTPException(401, "invalid worker")

    routes = _routes(c, require_worker=require_worker, now=lambda: next(stamps))
    claim = routes["/internal/v1/workflow-agent-executions/claim"]
    report = routes["/internal/v1/workflow-agent-executions/{execution_id}/result"]

    first = claim({"worker_id": "worker-a", "lease_seconds": 10},
                  authorization="Bearer worker-secret")
    success_lease = first["items"][0]
    assert success_lease["id"] == success_record["id"]
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json)
           VALUES(?,?,?,?,?,?,?)""",
        ("run-a","tenant-a","project-a","task-a","ACTIVE","IMPLEMENT",json.dumps([
            {"key":"IMPLEMENT","name":"开发","node_config":{"node_type":"AGENT"},"next_keys":["REVIEW"]},
            {"key":"REVIEW","name":"人工审核","node_config":{"node_type":"MANUAL"},"next_keys":[]},
        ])),
    )

    success = report(success_record["id"], {
        "worker_id": "worker-a", "lease_token": success_lease["lease_token"],
        "outcome": "SUCCEEDED", "summary": "Worker completed its assigned operation",
        "artifacts": [{
            "artifact_key": "commit-main", "artifact_type": "git_commit",
            "title": "Implementation commit", "uri": "https://git.example/commit/abc1234",
            "commit_sha": "abc1234", "metadata": {"branch": "feature/example"},
        }],
    }, authorization="Bearer worker-secret")
    assert success["worker_outcome"] == "SUCCEEDED"
    assert success["status"] == "PLANNED"  # Worker success is not business acceptance.
    assert success["worker_result"]["summary"] == "Worker completed its assigned operation"
    assert success["orchestration"]["decision"] == "WAITING_FOR_HUMAN_ACCEPTANCE"
    assert success["orchestration"]["stage_advanced"] is False
    saved_artifacts = c.execute(
        "SELECT artifact_key,artifact_type,title,uri,commit_sha,metadata_json FROM workflow_agent_execution_artifacts WHERE execution_id=?",
        (success_record["id"],),
    ).fetchall()
    assert len(saved_artifacts) == 1
    assert saved_artifacts[0]["artifact_key"] == "commit-main"
    submitted_event = c.execute(
        """SELECT event_type,worker_id,payload_json
           FROM workflow_agent_execution_worker_events
           WHERE execution_id=? AND event_type='workflow.agent_execution.artifact_submitted'""",
        (success_record["id"],),
    ).fetchone()
    assert submitted_event["event_type"] == "workflow.agent_execution.artifact_submitted"
    assert submitted_event["worker_id"] == "worker-a"
    submitted_payload = json.loads(submitted_event["payload_json"])
    assert submitted_payload["artifact_key"] == "commit-main"
    assert submitted_payload["title"] == "Implementation commit"
    assert submitted_payload["artifact_id"] == c.execute(
        "SELECT id FROM workflow_agent_execution_artifacts WHERE execution_id=?",
        (success_record["id"],),
    ).fetchone()["id"]
    assert json.loads(saved_artifacts[0]["metadata_json"]) == {"branch": "feature/example"}
    public_detail = routes["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}"](
        "project-a", success_record["id"], authorization="Bearer member"
    )
    assert public_detail["artifacts"][0]["title"] == "Implementation commit"

    assert claim({"worker_id": "worker-b"}, authorization="Bearer worker-secret")["count"] == 0
    with pytest.raises(HTTPException) as duplicate:
        report(success_record["id"], {
            "worker_id": "worker-a", "lease_token": success_lease["lease_token"],
            "outcome": "SUCCEEDED", "summary": "duplicate",
        }, authorization="Bearer worker-secret")
    assert duplicate.value.status_code == 409

    failure_record, _ = create_or_get_execution(c, failure_plan, "2026-12-07T00:00:01+00:00")
    second = claim({"worker_id": "worker-c", "lease_seconds": 10, "limit": 1},
                   authorization="Bearer worker-secret")
    failure_lease = second["items"][0]
    assert failure_lease["id"] == failure_record["id"]
    failure = report(failure_record["id"], {
        "worker_id": "worker-c", "lease_token": failure_lease["lease_token"],
        "outcome": "FAILED", "summary": "Worker could not complete the operation",
    }, authorization="Bearer worker-secret")
    assert failure["worker_outcome"] == "FAILED"
    assert failure["status"] == "FAILED"

    invalid_record, _ = create_or_get_execution(
        c, replace(_plan(), idempotency_key="wfagent_invalid_artifact"),
        "2026-12-07T00:00:02+00:00",
    )
    invalid_lease = claim(
        {"worker_id": "worker-z", "lease_seconds": 10, "limit": 1},
        authorization="Bearer worker-secret",
    )["items"][0]
    with pytest.raises(HTTPException) as invalid_uri:
        report(invalid_record["id"], {
            "worker_id": "worker-z", "lease_token": invalid_lease["lease_token"],
            "outcome": "SUCCEEDED", "summary": "bad artifact",
            "artifacts": [{
                "artifact_key": "bad", "artifact_type": "document",
                "title": "Unsafe", "uri": "file:///etc/passwd",
            }],
        }, authorization="Bearer worker-secret")
    assert invalid_uri.value.status_code == 422
    assert c.execute(
        "SELECT COUNT(*) FROM workflow_agent_execution_artifacts WHERE execution_id=?",
        (invalid_record["id"],),
    ).fetchone()[0] == 0

    review_route = routes["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/artifacts/{artifact_id}/review"]
    artifact_id = c.execute(
        "SELECT id FROM workflow_agent_execution_artifacts WHERE execution_id=?",
        (success_record["id"],),
    ).fetchone()["id"]
    reviewed = review_route(
        "project-a", success_record["id"], artifact_id,
        {"decision": "APPROVE", "comment": "已核对 Commit 与任务范围"},
        authorization="Bearer member",
    )
    assert reviewed["review_status"] == "APPROVED"
    with pytest.raises(HTTPException) as duplicate_review:
        review_route(
            "project-a", success_record["id"], artifact_id,
            {"decision": "APPROVE"},
            authorization="Bearer member",
        )
    assert duplicate_review.value.status_code == 409
    reviewed_artifact = routes["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}"](
        "project-a", success_record["id"], authorization="Bearer member"
    )["artifacts"][0]
    assert reviewed_artifact["review_status"] == "APPROVED"
    assert reviewed_artifact["review_comment"] == "已核对 Commit 与任务范围"
    review_event = c.execute(
        """SELECT event_type,payload_json FROM workflow_agent_execution_events
           WHERE execution_id=? AND event_type='workflow.agent_execution.artifact_reviewed'""",
        (success_record["id"],),
    ).fetchone()
    assert review_event["event_type"] == "workflow.agent_execution.artifact_reviewed"
    assert json.loads(review_event["payload_json"])["decision"] == "APPROVE"

    audit = c.execute(
        """SELECT event_type,worker_id,payload_json
           FROM workflow_agent_execution_worker_events
           WHERE event_type='workflow.agent_execution.result_reported'
           ORDER BY created_at,id"""
    ).fetchall()
    assert [json.loads(row["payload_json"])["outcome"] for row in audit] == [
        "SUCCEEDED", "FAILED"
    ]
    assert [row["worker_id"] for row in audit] == ["worker-a", "worker-c"]


def test_worker_context_requires_current_lease_and_returns_only_scoped_task_data():
    c = _setup()
    c.execute(
        "UPDATE requirements SET title=?,description=?,acceptance_criteria=? WHERE id='req-a'",
        ("Approved requirement", "Requirement background", json.dumps(["Must pass tests", "No cross-tenant access"])),
    )
    c.execute(
        "UPDATE tasks SET title=?,description=?,status='IN_PROGRESS' WHERE id='task-a'",
        ("Implement API", "Implement the approved endpoint"),
    )
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    stamps = iter([
        "2026-12-07T00:01:00+00:00",
        "2026-12-07T00:01:01+00:00",
        "2026-12-07T00:01:02+00:00",
    ])

    def require_worker(authorization):
        if authorization != "Bearer worker-secret":
            raise HTTPException(401, "invalid worker")

    routes = _routes(c, require_worker=require_worker, now=lambda: next(stamps))
    claim = routes["/internal/v1/workflow-agent-executions/claim"]
    context_route = routes["/internal/v1/workflow-agent-executions/{execution_id}/context"]
    lease = claim(
        {"worker_id": "worker-a", "lease_seconds": 60, "limit": 1},
        authorization="Bearer worker-secret",
    )["items"][0]

    context = context_route(
        record["id"],
        {"worker_id": "worker-a", "lease_token": lease["lease_token"]},
        authorization="Bearer worker-secret",
    )
    assert context["project"]["id"] == "project-a"
    assert context["task"] == {
        "id": "task-a", "title": "Implement API",
        "description": "Implement the approved endpoint", "status": "IN_PROGRESS",
    }
    assert context["requirement"]["title"] == "Approved requirement"
    assert context["requirement"]["acceptance_criteria"] == [
        "Must pass tests", "No cross-tenant access"
    ]
    assert context["execution"]["profile_key"] == "engineering.default"
    assert "lease_token" not in json.dumps(context)
    assert "worker-secret" not in json.dumps(context)

    with pytest.raises(HTTPException) as wrong_lease:
        context_route(
            record["id"],
            {"worker_id": "worker-a", "lease_token": "not-the-current-lease"},
            authorization="Bearer worker-secret",
        )
    assert wrong_lease.value.status_code == 409

    event = c.execute(
        """SELECT event_type,payload_json FROM workflow_agent_execution_worker_events
           WHERE execution_id=? AND event_type='workflow.agent_execution.context_accessed'""",
        (record["id"],),
    ).fetchone()
    assert event["event_type"] == "workflow.agent_execution.context_accessed"
    assert "Implement the approved endpoint" not in event["payload_json"]


def test_rejected_artifact_retry_creates_new_execution_and_passes_review_feedback_to_worker():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[{"key":"IMPLEMENT","name":"实施","node_config":{"node_type":"AGENT"},"next_keys":["REVIEW"]},{"key":"REVIEW","name":"人工审核","node_config":{"node_type":"MANUAL"},"next_keys":[]}]',
                  '2026-12-07T00:00:00+00:00','2026-12-07T00:00:00+00:00')"""
    )
    c.execute(
        """UPDATE workflow_agent_executions SET worker_outcome='SUCCEEDED',
           worker_result_json='{"summary":"first attempt"}' WHERE id=?""",
        (record["id"],),
    )
    c.execute(
        """INSERT INTO workflow_agent_execution_artifacts
           (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,title,uri,
            review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at)
           VALUES('artifact-rejected','tenant-a',?,'project-a','task-a','commit-main','git_commit',
                  'First implementation','https://git.example/commit/abc','REJECTED',
                  '缺少异常处理和对应测试','member-a','2026-12-07T00:01:00+00:00',
                  '2026-12-07T00:00:30+00:00')""",
        (record["id"],),
    )
    stamps = iter([
        "2026-12-07T00:02:00+00:00",
        "2026-12-07T00:02:01+00:00",
        "2026-12-07T00:02:02+00:00",
        "2026-12-07T00:02:03+00:00",
        "2026-12-07T00:03:01+00:00",
    ])

    def require_worker(authorization):
        if authorization != "Bearer worker-secret":
            raise HTTPException(401, "invalid worker")

    routes = _routes(c, require_worker=require_worker, now=lambda: next(stamps))
    retry = routes["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/retry"](
        "project-a", record["id"], {"reason": "补齐缺失的异常处理和测试"},
        authorization="Bearer member",
    )
    new_execution = retry["execution"]
    assert new_execution["status"] == "PLANNED"
    assert new_execution["retry_of_execution_id"] == record["id"]
    assert new_execution["superseded_by_execution_id"] is None
    review_route = routes[
        "/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/artifacts/{artifact_id}/review"
    ]
    with pytest.raises(HTTPException) as stale_review:
        review_route(
            "project-a", record["id"], "artifact-rejected",
            {"decision": "APPROVE", "comment": "不应允许修改历史驳回记录"},
            authorization="Bearer member",
        )
    assert stale_review.value.status_code == 409
    assert "immutable" in str(stale_review.value.detail).lower()
    assert new_execution["source_artifacts"] == [{
        "artifact_id": "artifact-rejected",
        "artifact_key": "commit-main",
        "artifact_type": "git_commit",
        "title": "First implementation",
        "review_comment": "缺少异常处理和对应测试",
        "reviewed_by_member_id": "member-a",
        "reviewed_at": "2026-12-07T00:01:00+00:00",
    }]

    retry_event = c.execute(
        """SELECT event_type,payload_json FROM workflow_agent_execution_events
           WHERE execution_id=? AND event_type='workflow.agent_execution.retry_created'""",
        (new_execution["id"],),
    ).fetchone()
    retry_payload = json.loads(retry_event["payload_json"])
    assert retry_payload["retry_of_execution_id"] == record["id"]
    assert retry_payload["source_artifacts"][0]["artifact_id"] == "artifact-rejected"
    assert retry_payload["source_artifacts"][0]["review_comment"] == "缺少异常处理和对应测试"
    assert retry_payload["lineage_chain"] == [{"execution_id": record["id"], "source_artifacts": retry_payload["source_artifacts"]}]

    old = c.execute(
        "SELECT superseded_by_execution_id FROM workflow_agent_executions WHERE id=?",
        (record["id"],),
    ).fetchone()
    assert old["superseded_by_execution_id"] == new_execution["id"]

    blockers = __import__(
        "app.workflow_agent_execution_store", fromlist=["task_execution_acceptance_blockers"]
    ).task_execution_acceptance_blockers(
        c, tenant_id="tenant-a", project_id="project-a", task_id="task-a"
    )
    assert len(blockers) == 1
    assert blockers[0]["execution_id"] == new_execution["id"]
    assert "WORKER_NOT_SUCCEEDED" in blockers[0]["reasons"]

    claimed = routes["/internal/v1/workflow-agent-executions/claim"](
        {"worker_id": "worker-retry", "limit": 1, "lease_seconds": 60},
        authorization="Bearer worker-secret",
    )
    lease = claimed["items"][0]
    assert lease["id"] == new_execution["id"]
    context = routes["/internal/v1/workflow-agent-executions/{execution_id}/context"](
        new_execution["id"],
        {"worker_id": "worker-retry", "lease_token": lease["lease_token"]},
        authorization="Bearer worker-secret",
    )
    assert context["execution"]["retry_of_execution_id"] == record["id"]
    assert context["execution"]["retry_feedback"][0]["artifact_id"] == "artifact-rejected"
    assert context["execution"]["retry_feedback"][0]["artifact_key"] == "commit-main"
    assert context["execution"]["retry_feedback"][0]["review_comment"] == "缺少异常处理和对应测试"
    assert context["execution"]["retry_feedback"][0]["reviewed_by_member_id"] == "member-a"
    assert context["execution"]["retry_lineage"][0]["execution_id"] == record["id"]
    assert context["execution"]["retry_lineage"][0]["source_artifacts"][0]["artifact_id"] == "artifact-rejected"
    assert "lease_token" not in json.dumps(context)

    # A successful rework submission creates a distinct, pending Artifact.
    report = report_execution_result(
        c, tenant_id="tenant-a", execution_id=new_execution["id"],
        worker_id="worker-retry", lease_token=lease["lease_token"],
        outcome="SUCCEEDED", summary="已补齐异常处理和测试",
        timestamp="2026-12-07T00:03:00+00:00",
        artifacts=[{
            "artifact_key": "commit-rework",
            "artifact_type": "git_commit",
            "title": "Reworked implementation",
            "uri": "https://git.example/commit/rework",
            "commit_sha": "rework123",
        }],
    )
    assert report["worker_outcome"] == "SUCCEEDED"
    new_artifact = c.execute(
        "SELECT id,review_status FROM workflow_agent_execution_artifacts WHERE execution_id=?",
        (new_execution["id"],),
    ).fetchone()
    assert new_artifact["id"] != "artifact-rejected"
    assert new_artifact["review_status"] == "PENDING"
    old_artifact = c.execute(
        "SELECT review_status,review_comment,reviewed_by_member_id FROM workflow_agent_execution_artifacts WHERE id='artifact-rejected'"
    ).fetchone()
    assert dict(old_artifact) == {
        "review_status": "REJECTED",
        "review_comment": "缺少异常处理和对应测试",
        "reviewed_by_member_id": "member-a",
    }

    blockers = __import__(
        "app.workflow_agent_execution_store", fromlist=["task_execution_acceptance_blockers"]
    ).task_execution_acceptance_blockers(
        c, tenant_id="tenant-a", project_id="project-a", task_id="task-a"
    )
    assert len(blockers) == 1
    assert blockers[0]["execution_id"] == new_execution["id"]
    assert "ARTIFACTS_PENDING_REVIEW" in blockers[0]["reasons"]

    reviewed = routes[
        "/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/artifacts/{artifact_id}/review"
    ](
        "project-a", new_execution["id"], new_artifact["id"],
        {"decision": "APPROVE", "comment": "复核通过"},
        authorization="Bearer member",
    )
    assert reviewed["review_status"] == "APPROVED"
    assert reviewed["reviewed_by_member_id"] == "member-a"
    assert reviewed["orchestration"]["decision"] == "READY_FOR_NEXT_STAGE"
    assert reviewed["orchestration"]["next_stage_key"] == "REVIEW"
    assert reviewed["orchestration"]["action"] == "WAIT_FOR_HUMAN_STAGE"
    assert reviewed["orchestration"]["stage_advanced"] is False
    assert reviewed["stage_advanced"] is False
    assert __import__(
        "app.workflow_agent_execution_store", fromlist=["task_execution_acceptance_blockers"]
    ).task_execution_acceptance_blockers(
        c, tenant_id="tenant-a", project_id="project-a", task_id="task-a"
    ) == []
    old_artifact_after = c.execute(
        "SELECT review_status,review_comment FROM workflow_agent_execution_artifacts WHERE id='artifact-rejected'"
    ).fetchone()
    assert dict(old_artifact_after) == {
        "review_status": "REJECTED",
        "review_comment": "缺少异常处理和对应测试",
    }



def test_orchestrator_agent_execution_planning_is_idempotent_and_validates_profile():
    c = _setup()
    args = {
        "tenant_id": "tenant-a",
        "project_id": "project-a",
        "task_id": "task-a",
        "workflow_run_id": "run-a",
        "stage_key": "TEST",
        "profile_key": "engineering.default",
        "initiated_by_member_id": "member-a",
        "timeout_seconds": 1800,
        "max_retries": 1,
        "retry_delay_seconds": 30,
        "timestamp": "2026-12-08T02:10:00+00:00",
    }
    first, created = create_or_get_orchestrated_execution(c, **args)
    second, created_again = create_or_get_orchestrated_execution(c, **args)
    assert created is True
    assert created_again is False
    assert first["id"] == second["id"]
    assert first["status"] == "PLANNED"
    assert c.execute(
        "SELECT COUNT(*) FROM workflow_agent_executions WHERE workflow_run_id='run-a' AND stage_key='TEST'"
    ).fetchone()[0] == 1
    assert c.execute(
        """SELECT COUNT(*) FROM workflow_agent_execution_events
           WHERE execution_id=? AND event_type='workflow.agent_execution.orchestrator_planned'""",
        (first["id"],),
    ).fetchone()[0] == 1

    with pytest.raises(ValueError):
        create_or_get_orchestrated_execution(
            c, **{**args, "stage_key": "INVALID", "profile_key": ""}
        )


def test_manager_can_manually_retry_failed_execution_after_retry_budget_exhaustion():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]',
                  '2026-12-07T00:00:00+00:00','2026-12-07T00:00:00+00:00')"""
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET status='FAILED',worker_outcome='FAILED',attempt_count=3
           WHERE id=?""",
        (record["id"],),
    )
    retry = _routes(c)["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/retry"]
    result = retry(
        "project-a", record["id"], {"reason":"负责人确认失败原因已修复，批准人工重新执行"},
        authorization="Bearer member",
    )
    assert result["status"] == "PLANNED"
    assert result["retry_of_execution_id"] == record["id"]
    old = c.execute(
        "SELECT superseded_by_execution_id FROM workflow_agent_executions WHERE id=?",
        (record["id"],),
    ).fetchone()
    assert old["superseded_by_execution_id"] == result["execution"]["id"]
    event = c.execute(
        "SELECT event_type,payload_json FROM workflow_agent_execution_events WHERE execution_id=?",
        (result["execution"]["id"],),
    ).fetchone()
    assert event["event_type"] == "workflow.agent_execution.retry_created"
    assert "负责人确认失败原因已修复" in json.loads(event["payload_json"])["reason"]

def test_worker_reported_failure_schedules_bounded_retry_after_delay():
    from dataclasses import replace

    c = _setup()
    plan = replace(_plan(), max_retries=1, retry_delay_seconds=15,
                   idempotency_key="wfagent_bounded_failure_retry")
    original, _ = create_or_get_execution(c, plan, "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]',
                  '2026-12-07T00:00:00+00:00','2026-12-07T00:00:00+00:00')"""
    )
    stamps = iter([
        "2026-12-07T10:00:00+00:00",
        "2026-12-07T10:00:01+00:00",
        "2026-12-07T10:00:10+00:00",
        "2026-12-07T10:00:16+00:00",
        "2026-12-07T10:00:17+00:00",
    ])

    def require_worker(authorization):
        if authorization != "Bearer worker-secret":
            raise HTTPException(401, "invalid worker")

    routes = _routes(c, require_worker=require_worker, now=lambda: next(stamps))
    claim = routes["/internal/v1/workflow-agent-executions/claim"]
    report = routes["/internal/v1/workflow-agent-executions/{execution_id}/result"]

    first = claim({"worker_id": "worker-a", "limit": 1, "lease_seconds": 60},
                  authorization="Bearer worker-secret")["items"][0]
    failed = report(original["id"], {
        "worker_id": "worker-a", "lease_token": first["lease_token"],
        "outcome": "FAILED", "summary": "Agent Runtime returned a failure",
    }, authorization="Bearer worker-secret")

    scheduled = failed["retry_execution"]
    assert scheduled["created"] is True
    assert scheduled["available_at"] == "2026-12-07T10:00:16+00:00"
    child = c.execute(
        """SELECT id,status,attempt_count,max_retries,retry_of_execution_id,
                  available_at,superseded_by_execution_id
           FROM workflow_agent_executions WHERE id=?""",
        (scheduled["id"],),
    ).fetchone()
    assert child["status"] == "PLANNED"
    assert child["attempt_count"] == 1
    assert child["max_retries"] == 1
    assert child["retry_of_execution_id"] == original["id"]
    assert child["available_at"] == scheduled["available_at"]
    assert child["superseded_by_execution_id"] is None
    assert c.execute(
        "SELECT superseded_by_execution_id FROM workflow_agent_executions WHERE id=?",
        (original["id"],),
    ).fetchone()[0] == child["id"]

    # The retry is not claimable before retry_delay_seconds has elapsed.
    early = claim({"worker_id": "worker-b", "limit": 1, "lease_seconds": 60},
                  authorization="Bearer worker-secret")
    assert early["count"] == 0

    retry_lease = claim({"worker_id": "worker-b", "limit": 1, "lease_seconds": 60},
                        authorization="Bearer worker-secret")["items"][0]
    assert retry_lease["id"] == child["id"]
    assert retry_lease["attempt_count"] == 2
    exhausted = report(child["id"], {
        "worker_id": "worker-b", "lease_token": retry_lease["lease_token"],
        "outcome": "FAILED", "summary": "Retry also failed",
    }, authorization="Bearer worker-secret")
    assert exhausted["retry_execution"] is None
    assert c.execute(
        "SELECT COUNT(*) FROM workflow_agent_executions WHERE retry_of_execution_id=?",
        (child["id"],),
    ).fetchone()[0] == 0


def test_worker_failure_with_submitted_artifact_waits_for_human_review_instead_of_auto_retry():
    from dataclasses import replace

    c = _setup()
    plan = replace(_plan(), max_retries=2, idempotency_key="wfagent_failure_with_artifact")
    original, _ = create_or_get_execution(c, plan, "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]',
                  '2026-12-07T00:00:00+00:00','2026-12-07T00:00:00+00:00')"""
    )
    stamps = iter(["2026-12-07T10:00:00+00:00", "2026-12-07T10:00:01+00:00"])
    routes = _routes(c, require_worker=lambda authorization: None, now=lambda: next(stamps))
    lease = routes["/internal/v1/workflow-agent-executions/claim"](
        {"worker_id":"worker-a","limit":1,"lease_seconds":60},
        authorization="Bearer worker-secret",
    )["items"][0]
    result = routes["/internal/v1/workflow-agent-executions/{execution_id}/result"](
        original["id"],
        {"worker_id":"worker-a","lease_token":lease["lease_token"],"outcome":"FAILED",
         "summary":"Partial output requires review",
         "artifacts":[{"artifact_key":"partial","artifact_type":"document","title":"Partial result",
                       "uri":"https://example.com/partial"}]},
        authorization="Bearer worker-secret",
    )
    assert result["retry_execution"] is None
    assert c.execute(
        "SELECT COUNT(*) FROM workflow_agent_executions WHERE retry_of_execution_id=?",
        (original["id"],),
    ).fetchone()[0] == 0
    artifact = c.execute(
        "SELECT review_status FROM workflow_agent_execution_artifacts WHERE execution_id=?",
        (original["id"],),
    ).fetchone()
    assert artifact["review_status"] == "PENDING"


def test_intervention_queue_only_lists_active_non_superseded_actionable_executions():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
            started_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        ("run-a","tenant-a","project-a","task-a","ACTIVE","IMPLEMENT","[]",
         "2026-12-07T00:00:00+00:00","2026-12-07T01:00:00+00:00"),
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET status='FAILED',worker_outcome='FAILED',attempt_count=3,max_retries=2,
               failure_code='RUNTIME_ERROR',failure_message='Agent Runtime returned an error',
               worker_result_json=?
           WHERE id=?""",
        (json.dumps({"summary":"Worker failed while generating implementation"}),record["id"]),
    )
    routes = _routes(c)
    queue = routes["/api/v1/projects/{project_id}/workflow-agent-executions/interventions"]
    result = queue("project-a",authorization="Bearer member")
    assert result["total"] == 1
    item = result["items"][0]
    assert item["execution_id"] == record["id"]
    assert item["categories"] == ["RETRY_BUDGET_EXHAUSTED"]
    assert item["failure_code"] == "RUNTIME_ERROR"
    assert item["worker_summary"] == "Worker failed while generating implementation"
    assert item["workflow_run_id"] == "run-a"

    filtered = queue("project-a",category="REJECTED_ARTIFACTS",authorization="Bearer member")
    assert filtered["total"] == 0

    c.execute("UPDATE workflow_runs SET status='COMPLETED' WHERE id='run-a'")
    assert queue("project-a",authorization="Bearer member")["total"] == 0


def test_intervention_queue_includes_rejected_artifact_and_excludes_superseded_execution():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
            started_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        ("run-a","tenant-a","project-a","task-a","ACTIVE","IMPLEMENT","[]",
         "2026-12-07T00:00:00+00:00","2026-12-07T01:00:00+00:00"),
    )
    c.execute(
        """INSERT INTO workflow_agent_execution_artifacts
           (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,title,uri,
            review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at)
           VALUES(?,?,?,?,?,?,?,?,?,'REJECTED',?,?,?,?)""",
        ("artifact-rejected","tenant-a",record["id"],"project-a","task-a","api-change",
         "git_commit","API implementation","https://git.example/commit/abc",
         "缺少异常处理测试","member-a","2026-12-07T01:00:00+00:00",
         "2026-12-07T00:30:00+00:00"),
    )
    queue = _routes(c)["/api/v1/projects/{project_id}/workflow-agent-executions/interventions"]
    result = queue("project-a",authorization="Bearer member")
    assert result["total"] == 1
    item = result["items"][0]
    assert item["categories"] == ["REJECTED_ARTIFACTS"]
    assert item["rejected_artifacts"][0]["id"] == "artifact-rejected"
    assert item["rejected_artifacts"][0]["review_comment"] == "缺少异常处理测试"

    c.execute(
        "UPDATE workflow_agent_executions SET superseded_by_execution_id='replacement-execution' WHERE id=?",
        (record["id"],),
    )
    assert queue("project-a",authorization="Bearer member")["total"] == 0


def test_intervention_queue_requires_project_reviewer_permission():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
            started_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        ("run-a","tenant-a","project-a","task-a","ACTIVE","IMPLEMENT","[]",
         "2026-12-07T00:00:00+00:00","2026-12-07T01:00:00+00:00"),
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_outcome='FAILED',attempt_count=3,max_retries=2 WHERE id=?""",
        (record["id"],),
    )
    c.execute("DELETE FROM project_members WHERE project_id='project-a' AND member_id='member-a'")
    queue = _routes(c)["/api/v1/projects/{project_id}/workflow-agent-executions/interventions"]
    with pytest.raises(HTTPException) as denied:
        queue("project-a",authorization="Bearer member")
    assert denied.value.status_code == 403


def test_workflow_intervention_reminders_are_worker_only_and_idempotent():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-01T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]',
                  '2026-12-01T00:00:00+00:00','2026-12-01T00:00:00+00:00')"""
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_outcome='FAILED',attempt_count=3,max_retries=2,
               worker_finished_at='2026-12-01T00:00:00+00:00',
               updated_at='2026-12-01T00:00:00+00:00',
               assigned_to_member_id='member-a'
           WHERE id=?""",
        (record["id"],),
    )
    stamps = iter([
        "2026-12-02T01:00:00+00:00",
        "2026-12-02T01:00:01+00:00",
        "2026-12-04T01:00:00+00:00",
    ])
    keys = set()
    sent = []

    def enqueue(_c, recipient, tenant, task, project, message_type, title, content,
                priority, idempotency_key=None):
        if idempotency_key in keys:
            return None
        keys.add(idempotency_key)
        sent.append((recipient, message_type, priority, idempotency_key))
        return "msg-" + str(len(sent))

    def require_worker(authorization):
        if authorization != "Bearer worker-secret":
            raise HTTPException(401, "invalid worker")

    route = _routes(
        c, require_worker=require_worker, now=lambda: next(stamps),
        enqueue_notification=enqueue,
    )["/internal/v1/workflow-agent-executions/interventions/reminders/dispatch"]

    first = route(authorization="Bearer worker-secret")
    assert first["examined"] == 1
    assert first["dispatched"] == 1
    assert sent[0][1] == "WORKFLOW_AGENT_INTERVENTION_REMINDER"
    assert sent[0][2] == "NORMAL"

    duplicate = route(authorization="Bearer worker-secret")
    assert duplicate["dispatched"] == 0
    assert len(sent) == 1

    escalated = route(authorization="Bearer worker-secret")
    assert escalated["dispatched"] == 1
    assert sent[-1][2] == "HIGH"
    assert len({item[3] for item in sent}) == 2

    with pytest.raises(HTTPException) as denied:
        route(authorization="Bearer invalid")
    assert denied.value.status_code == 401


def test_intervention_owner_assignment_is_scoped_audited_and_notifies_assignee():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
            started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]',
                  '2026-12-07T00:00:00+00:00','2026-12-07T00:00:00+00:00')"""
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_outcome='FAILED',attempt_count=3,max_retries=2
           WHERE id=?""",
        (record["id"],),
    )
    notifications = []

    def enqueue(_c, recipient, tenant, task, project, message_type, title, content,
                priority, idempotency_key=None):
        notifications.append((recipient, message_type, priority, idempotency_key))
        return "msg-assigned"

    routes = _routes(c, enqueue_notification=enqueue)
    eligible = routes["/api/v1/projects/{project_id}/workflow-agent-executions/intervention-assignees"]
    assert {item["id"] for item in eligible("project-a", authorization="Bearer member")["items"]} == {
        "member-a", "member-b"
    }
    assign = routes["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/assignment"]
    result = assign("project-a", record["id"], {"assigned_to_member_id": "member-b"},
                    authorization="Bearer member")
    assert result["assigned_to_member_id"] == "member-b"
    assert result["assignee_name"] == "Manager B"
    assert result["processing_status"] == "ASSIGNED"
    assert notifications == [(
        "member-b", "WORKFLOW_AGENT_INTERVENTION_ASSIGNED", "HIGH",
        notifications[0][3],
    )]
    assert notifications[0][3].startswith("workflow-agent-intervention-assigned:")
    event = c.execute(
        """SELECT event_type,actor_member_id,payload_json
           FROM workflow_agent_execution_events
           WHERE execution_id=? AND event_type='workflow.agent_execution.intervention_assigned'
           ORDER BY created_at DESC LIMIT 1""",
        (record["id"],),
    ).fetchone()
    assert event["event_type"] == "workflow.agent_execution.intervention_assigned"
    assert event["actor_member_id"] == "member-a"
    assert json.loads(event["payload_json"])["assigned_to_member_id"] == "member-b"

    queue = routes["/api/v1/projects/{project_id}/workflow-agent-executions/interventions"]
    item = queue("project-a", authorization="Bearer member")["items"][0]
    assert item["assigned_to_member_id"] == "member-b"
    assert item["assignee_name"] == "Manager B"
    assert item["processing_status"] == "ASSIGNED"
    assert "age_hours" in item

    with pytest.raises(HTTPException) as invalid:
        assign("project-a", record["id"], {"assigned_to_member_id": "not-a-project-member"},
               authorization="Bearer member")
    assert invalid.value.status_code == 422


def test_intervention_metrics_calculate_response_sla_and_overdue_backlog():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-01T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
            started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]',
                  '2026-12-01T00:00:00+00:00','2026-12-08T00:00:00+00:00')"""
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_outcome='FAILED',attempt_count=3,max_retries=2,
               worker_finished_at='2026-12-01T00:00:00+00:00',
               assigned_to_member_id='member-b',
               assigned_by_member_id='member-a',
               assigned_at='2026-12-02T00:00:00+00:00'
           WHERE id=?""",
        (record["id"],),
    )
    c.execute(
        """INSERT INTO workflow_agent_execution_events
           (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
           VALUES('evt-assigned',?,?,?,'member-a','{}','2026-12-02T00:00:00+00:00')""",
        (record["id"], "tenant-a", "workflow.agent_execution.intervention_assigned"),
    )
    routes = _routes(c)
    metrics = routes["/api/v1/projects/{project_id}/workflow-agent-executions/intervention-metrics"](
        "project-a", authorization="Bearer member"
    )
    assert metrics["open_count"] == 1
    assert metrics["assigned_count"] == 1
    assert metrics["unassigned_count"] == 0
    assert metrics["first_response_overdue_count"] == 0
    assert metrics["overdue_72h_count"] == 1
    assert metrics["average_first_response_hours"] == 24.0
    assert metrics["assignees"][0]["member_id"] == "member-b"
    assert metrics["assignees"][0]["overdue_72h_count"] == 1


def test_intervention_lifecycle_requires_human_resolution_note_and_closes_queue():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
            started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]',
                  '2026-12-07T00:00:00+00:00','2026-12-08T00:00:00+00:00')"""
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_outcome='FAILED',attempt_count=3,max_retries=2
           WHERE id=?""",
        (record["id"],),
    )
    routes = _routes(c)
    update = routes[
        "/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/intervention-lifecycle"
    ]
    with pytest.raises(HTTPException) as missing_note:
        update("project-a", record["id"], {"status": "RESOLVED"}, authorization="Bearer member")
    assert missing_note.value.status_code == 422
    with pytest.raises(HTTPException) as missing_evidence:
        update("project-a", record["id"], {
            "status": "RESOLVED", "note": "已处理", "root_cause_category": "DEVELOPMENT",
            "root_cause_note": "边界条件遗漏", "corrective_action": "补充回归",
        }, authorization="Bearer member")
    assert missing_evidence.value.status_code == 422

    acknowledged = update(
        "project-a", record["id"], {"status": "IN_PROGRESS"},
        authorization="Bearer member",
    )
    assert acknowledged["intervention_status"] == "IN_PROGRESS"
    row = c.execute(
        "SELECT intervention_acknowledged_at FROM workflow_agent_executions WHERE id=?",
        (record["id"],),
    ).fetchone()
    assert row["intervention_acknowledged_at"]

    resolved = update(
        "project-a", record["id"],
        {
            "status": "RESOLVED",
            "note": "已由人工修复并完成复核",
            "verification_evidence": "回归测试通过：CI run #123；人工复核 commit abc123",
            "root_cause_category": "DEVELOPMENT",
            "root_cause_note": "代码边界条件遗漏",
            "corrective_action": "补充边界校验并增加回归测试",
            "feedback_stage_key": "DEVELOP",
        },
        authorization="Bearer member",
    )
    assert resolved["intervention_status"] == "RESOLVED"
    row = c.execute(
        """SELECT intervention_status,intervention_resolved_at,intervention_resolution_note,
                  intervention_verification_evidence,intervention_root_cause_category,intervention_root_cause_note,
                  intervention_corrective_action,intervention_feedback_stage_key
           FROM workflow_agent_executions WHERE id=?""",
        (record["id"],),
    ).fetchone()
    assert row["intervention_status"] == "RESOLVED"
    assert row["intervention_resolved_at"]
    assert row["intervention_resolution_note"] == "已由人工修复并完成复核"
    assert row["intervention_verification_evidence"] == "回归测试通过：CI run #123；人工复核 commit abc123"
    assert row["intervention_root_cause_category"] == "DEVELOPMENT"
    assert row["intervention_root_cause_note"] == "代码边界条件遗漏"
    assert row["intervention_corrective_action"] == "补充边界校验并增加回归测试"
    assert row["intervention_feedback_stage_key"] == "DEVELOP"
    events = c.execute(
        """SELECT event_type FROM workflow_agent_execution_events
           WHERE execution_id=? AND event_type IN (
             'workflow.agent_execution.intervention_acknowledged',
             'workflow.agent_execution.intervention_resolved'
           ) ORDER BY created_at,id""",
        (record["id"],),
    ).fetchall()
    assert [row["event_type"] for row in events] == [
        "workflow.agent_execution.intervention_acknowledged",
        "workflow.agent_execution.intervention_resolved",
    ]


def test_resolved_intervention_creates_human_managed_sdlc_feedback_item():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
            started_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        ("run-a", "tenant-a", "project-a", "task-a", "ACTIVE", "IMPLEMENT", "[]",
         "2026-12-07T00:00:00+00:00", "2026-12-07T00:00:00+00:00"),
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_outcome='FAILED',attempt_count=3,max_retries=2,status='FAILED'
           WHERE id=?""",
        (record["id"],),
    )
    routes = _routes(c, now=lambda: "2026-12-08T02:00:00+00:00")
    resolve = routes[
        "/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/intervention-lifecycle"
    ]
    result = resolve("project-a", record["id"], {
        "status": "RESOLVED",
        "note": "已定位并处理",
        "verification_evidence": "人工复核回归结果：全部通过",
        "root_cause_category": "TESTING",
        "root_cause_note": "测试阶段未覆盖边界条件",
        "corrective_action": "补充回归用例并更新测试策略",
        "feedback_stage_key": "TEST",
    }, authorization="Bearer member")
    assert result["feedback_item_id"]

    item = c.execute(
        """SELECT * FROM workflow_sdlc_feedback_items WHERE execution_id=?""",
        (record["id"],),
    ).fetchone()
    assert item["requirement_id"] == "req-a"
    assert item["task_id"] == "task-a"
    assert item["workflow_run_id"] == "run-a"
    assert item["feedback_stage_key"] == "TEST"
    assert item["status"] == "OPEN"
    assert item["created_by_member_id"] == "member-a"

    listed = routes["/api/v1/projects/{project_id}/workflow-feedback-items"](
        "project-a", authorization="Bearer member"
    )
    assert listed["total"] == 1
    assert listed["items"][0]["requirement_title"] == "Requirement"

    updated = routes["/api/v1/projects/{project_id}/workflow-feedback-items/{item_id}"](
        "project-a", item["id"],
        {"status": "IN_PROGRESS", "assigned_to_member_id": "member-b"},
        authorization="Bearer member",
    )
    assert updated["status"] == "IN_PROGRESS"
    assert updated["assigned_to_member_id"] == "member-b"
    assert updated["workflow_advanced"] is False
    assert updated["execution_created"] is False
    assert c.execute(
        "SELECT current_stage_key,status FROM workflow_runs WHERE id='run-a'"
    ).fetchone()["current_stage_key"] == "IMPLEMENT"


def test_feedback_item_tapd_sync_is_queued_and_dispatched_idempotently(monkeypatch):
    monkeypatch.setenv("DAEP_TAPD_API_USER", "api-user")
    monkeypatch.setenv("DAEP_TAPD_API_PASSWORD", "api-password")
    monkeypatch.setenv("DAEP_TAPD_WORKSPACE_ID", "123456")

    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_sdlc_feedback_items
           (id,tenant_id,project_id,requirement_id,task_id,workflow_run_id,execution_id,
            feedback_stage_key,root_cause_category,root_cause_note,corrective_action,
            status,created_by_member_id,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,'OPEN',?,?,?)""",
        ("feedback-a","tenant-a","project-a","req-a","task-a","run-a",record["id"],
         "TEST","TESTING","边界条件遗漏","补充回归用例","member-a",
         "2026-12-08T00:00:00+00:00","2026-12-08T00:00:00+00:00"),
    )

    class FakeTapdClient:
        def __init__(self, config):
            assert config.workspace_id == "123456"
        def create_feedback_bug(self, item):
            assert item["id"] == "feedback-a"
            assert item["requirement_title"] == "Requirement"
            return "tapd-bug-9001"

    def require_worker(_authorization):
        return True

    routes = _routes(c, require_worker=require_worker,
                     tapd_client_factory=FakeTapdClient,
                     now=lambda: "2026-12-08T02:00:00+00:00")
    queued = routes[
        "/api/v1/projects/{project_id}/workflow-feedback-items/{item_id}/tapd-sync"
    ]("project-a","feedback-a",authorization="Bearer member")
    assert queued["tapd_sync_status"] == "PENDING"

    dispatched = routes["/internal/v1/workflow-feedback-items/tapd/dispatch"](
        {"limit":10},authorization="Bearer worker"
    )
    assert dispatched["count"] == 1
    assert dispatched["processed"][0]["status"] == "SYNCED"
    row = c.execute(
        "SELECT tapd_sync_status,tapd_bug_id,tapd_bug_url,tapd_attempts FROM workflow_sdlc_feedback_items WHERE id='feedback-a'"
    ).fetchone()
    assert row["tapd_sync_status"] == "SYNCED"
    assert row["tapd_bug_id"] == "tapd-bug-9001"
    assert row["tapd_bug_url"] == "https://www.tapd.cn/123456/bug/detail/tapd-bug-9001"
    assert row["tapd_attempts"] == 1

    again = routes[
        "/api/v1/projects/{project_id}/workflow-feedback-items/{item_id}/tapd-sync"
    ]("project-a","feedback-a",authorization="Bearer member")
    assert again["tapd_sync_status"] == "SYNCED"
    assert c.execute("SELECT COUNT(*) FROM workflow_agent_execution_events WHERE event_type='workflow.agent_execution.tapd_sync_succeeded'").fetchone()[0] == 1


def test_feedback_item_tapd_sync_requires_configuration(monkeypatch):
    monkeypatch.delenv("DAEP_TAPD_API_USER", raising=False)
    monkeypatch.delenv("DAEP_TAPD_API_PASSWORD", raising=False)
    monkeypatch.delenv("DAEP_TAPD_WORKSPACE_ID", raising=False)
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_sdlc_feedback_items
           (id,tenant_id,project_id,requirement_id,task_id,workflow_run_id,execution_id,
            feedback_stage_key,root_cause_category,root_cause_note,corrective_action,
            status,created_by_member_id,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,'OPEN',?,?,?)""",
        ("feedback-b","tenant-a","project-a","req-a","task-a","run-a",record["id"],
         "TEST","TESTING","note","action","member-a","2026-12-08T00:00:00+00:00",
         "2026-12-08T00:00:00+00:00"),
    )
    routes = _routes(c)
    with pytest.raises(HTTPException) as missing:
        routes["/api/v1/projects/{project_id}/workflow-feedback-items/{item_id}/tapd-sync"](
            "project-a","feedback-b",authorization="Bearer member"
        )
    assert missing.value.status_code == 503


def test_feedback_item_tapd_sync_retries_transient_failures(monkeypatch):
    from app.tapd_integration import TapdApiError

    monkeypatch.setenv("DAEP_TAPD_API_USER", "api-user")
    monkeypatch.setenv("DAEP_TAPD_API_PASSWORD", "api-password")
    monkeypatch.setenv("DAEP_TAPD_WORKSPACE_ID", "123456")
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_sdlc_feedback_items
           (id,tenant_id,project_id,requirement_id,task_id,workflow_run_id,execution_id,
            feedback_stage_key,root_cause_category,root_cause_note,corrective_action,
            status,created_by_member_id,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,'OPEN',?,?,?)""",
        ("feedback-retry","tenant-a","project-a","req-a","task-a","run-a",record["id"],
         "TEST","TESTING","note","action","member-a","2026-12-08T00:00:00+00:00",
         "2026-12-08T00:00:00+00:00"),
    )

    class FailingTapdClient:
        def __init__(self, config):
            pass
        def create_feedback_bug(self, item):
            raise TapdApiError("temporary upstream outage", retryable=True)

    routes = _routes(c, require_worker=lambda _authorization: True,
                     tapd_client_factory=FailingTapdClient,
                     now=lambda: "2026-12-08T02:00:00+00:00")
    routes["/api/v1/projects/{project_id}/workflow-feedback-items/{item_id}/tapd-sync"](
        "project-a","feedback-retry",authorization="Bearer member"
    )
    result = routes["/internal/v1/workflow-feedback-items/tapd/dispatch"](
        {"limit":10},authorization="Bearer worker"
    )
    assert result["processed"][0]["status"] == "RETRY"
    row = c.execute(
        "SELECT tapd_sync_status,tapd_attempts,tapd_next_attempt_at FROM workflow_sdlc_feedback_items WHERE id='feedback-retry'"
    ).fetchone()
    assert row["tapd_sync_status"] == "RETRY"
    assert row["tapd_attempts"] == 1
    assert row["tapd_next_attempt_at"] == "2026-12-08T02:00:30+00:00"
    second = routes["/internal/v1/workflow-feedback-items/tapd/dispatch"](
        {"limit":10},authorization="Bearer worker"
    )
    assert second["count"] == 0


def test_member_cancels_single_execution_revokes_worker_lease_and_audits_reason():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]')"""
    )
    routes = _routes(
        c,
        require_worker=lambda authorization: authorization == "Bearer worker-secret",
        now=lambda: "2026-12-08T03:00:00+00:00",
    )
    claimed = routes["/internal/v1/workflow-agent-executions/claim"](
        {"worker_id": "worker-a", "limit": 1, "lease_seconds": 60},
        authorization="Bearer worker-secret",
    )
    lease = claimed["items"][0]
    assert lease["id"] == record["id"]

    cancel = routes[
        "/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/cancel"
    ]
    result = cancel(
        "project-a", record["id"], {"reason": "发现执行参数配置错误，先停止本次执行"},
        authorization="Bearer member",
    )
    assert result["status"] == "CANCELLED"
    assert result["lease_revoked"] is True

    row = c.execute(
        """SELECT status,worker_id,lease_token,lease_expires_at,failure_code,failure_message
           FROM workflow_agent_executions WHERE id=?""",
        (record["id"],),
    ).fetchone()
    assert row["status"] == "CANCELLED"
    assert row["worker_id"] is None
    assert row["lease_token"] is None
    assert row["lease_expires_at"] is None
    assert row["failure_code"] == "CANCELLED_BY_MEMBER"
    assert row["failure_message"] == "发现执行参数配置错误，先停止本次执行"

    with pytest.raises(HTTPException) as stale_heartbeat:
        routes["/internal/v1/workflow-agent-executions/{execution_id}/heartbeat"](
            record["id"],
            {"worker_id": "worker-a", "lease_token": lease["lease_token"]},
            authorization="Bearer worker-secret",
        )
    assert stale_heartbeat.value.status_code == 409

    event = c.execute(
        """SELECT event_type,actor_member_id,payload_json
           FROM workflow_agent_execution_events
           WHERE execution_id=? AND event_type='workflow.agent_execution.cancelled'""",
        (record["id"],),
    ).fetchone()
    assert event["event_type"] == "workflow.agent_execution.cancelled"
    assert event["actor_member_id"] == "member-a"
    payload = json.loads(event["payload_json"])
    assert payload["reason"] == "发现执行参数配置错误，先停止本次执行"
    assert payload["previous_worker_id"] == "worker-a"
    assert payload["lease_revoked"] is True


def test_execution_cancellation_requires_reason_and_reviewer_role():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]')"""
    )
    routes = _routes(c)
    cancel = routes[
        "/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/cancel"
    ]
    with pytest.raises(HTTPException) as missing_reason:
        cancel("project-a", record["id"], {}, authorization="Bearer member")
    assert missing_reason.value.status_code == 422

    c.execute("DELETE FROM project_members WHERE project_id='project-a' AND member_id='member-a'")
    with pytest.raises(HTTPException) as forbidden:
        cancel(
            "project-a", record["id"], {"reason": "stop"},
            authorization="Bearer member",
        )
    assert forbidden.value.status_code == 403

def test_dispatch_controls_pause_resume_priority_and_reject_claimed_execution():
    c = _setup()
    first, _ = create_or_get_execution(c, _plan(), "2026-12-08T00:00:00+00:00")
    from dataclasses import replace
    second, _ = create_or_get_execution(
        c, replace(_plan(), idempotency_key="priority-second"),
        "2026-12-08T00:00:01+00:00",
    )
    stamps = iter([
        "2026-12-08T00:01:00+00:00",
        "2026-12-08T00:01:01+00:00",
        "2026-12-08T00:01:02+00:00",
        "2026-12-08T00:01:03+00:00",
        "2026-12-08T00:01:04+00:00",
        "2026-12-08T00:01:05+00:00",
    ])
    def require_worker(authorization):
        if authorization != "Bearer worker-secret":
            raise HTTPException(401, "invalid worker")
    routes = _routes(c, require_worker=require_worker, now=lambda: next(stamps))
    control = routes["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/dispatch-control"]
    paused = control("project-a", first["id"], {"action": "PAUSE", "reason": "等待人工确认资源"},
                     authorization="Bearer member")
    assert paused["dispatch_paused_at"] == "2026-12-08T00:01:00+00:00"
    prioritized = control("project-a", second["id"], {"action": "SET_PRIORITY", "priority": 50},
                          authorization="Bearer member")
    assert prioritized["dispatch_priority"] == 50
    claim = routes["/internal/v1/workflow-agent-executions/claim"]
    claimed = claim({"worker_id": "worker-a", "limit": 10, "lease_seconds": 60},
                    authorization="Bearer worker-secret")
    assert claimed["count"] == 1
    assert claimed["items"][0]["id"] == second["id"]
    with pytest.raises(HTTPException) as claimed_pause:
        control("project-a", second["id"], {"action": "PAUSE", "reason": "too late"},
                authorization="Bearer member")
    assert claimed_pause.value.status_code == 409
    resumed = control("project-a", first["id"], {"action": "RESUME"},
                      authorization="Bearer member")
    assert resumed["dispatch_paused_at"] is None
    assert resumed["dispatch_pause_reason"] is None
    # The same Task cannot receive another lease until its current execution ends.
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_outcome='SUCCEEDED',lease_token=NULL,lease_expires_at=NULL
           WHERE id=?""",
        (second["id"],),
    )
    c.commit()
    claimed_again = claim({"worker_id": "worker-b", "limit": 10, "lease_seconds": 60},
                          authorization="Bearer worker-secret")
    assert claimed_again["count"] == 1
    assert claimed_again["items"][0]["id"] == first["id"]
    events = c.execute(
        "SELECT event_type FROM workflow_agent_execution_events WHERE execution_id=? ORDER BY created_at,id",
        (first["id"],),
    ).fetchall()
    assert [row["event_type"] for row in events] == [
        "workflow.agent_execution.planned",
        "workflow.agent_execution.dispatch_paused",
        "workflow.agent_execution.dispatch_resumed",
    ]


def test_dispatch_controls_require_pause_reason_and_validate_priority():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-08T00:00:00+00:00")
    control = _routes(c)["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/dispatch-control"]
    with pytest.raises(HTTPException) as missing_reason:
        control("project-a", record["id"], {"action": "PAUSE"}, authorization="Bearer member")
    assert missing_reason.value.status_code == 422
    with pytest.raises(HTTPException) as invalid_priority:
        control("project-a", record["id"], {"action": "SET_PRIORITY", "priority": 101},
                authorization="Bearer member")
    assert invalid_priority.value.status_code == 422


def test_registered_worker_identity_heartbeat_and_graceful_drain():
    c = _setup()
    app = FakeApp()
    member = {"actor_type": "MEMBER", "id": "member-b", "tenant_id": "tenant-a"}
    worker_identity = {"worker_id": "wkr_test", "tenant_id": "tenant-a", "project_id": "project-a",
                       "status": "ACTIVE", "max_concurrency": 5}
    def require_worker(_authorization): return worker_identity
    register_workflow_agent_execution_routes(
        app, lambda: c, lambda _authorization: member,
        lambda _c, _pid, _actor: None, lambda *_args: None,
        require_worker=require_worker, now=lambda: "2026-12-08T00:00:00+00:00")
    created = app.routes["/api/v1/projects/{project_id}/workflow-workers"](
        "project-a", {"name": "worker-a"}, authorization="Bearer member")
    assert created["id"].startswith("wkr_")
    assert created["token"].startswith("daep_wk_")
    assert created["token_once"] is True
    row = c.execute("SELECT token_hash,status FROM workflow_workers WHERE id=?", (created["id"],)).fetchone()
    import hashlib
    assert row["token_hash"] == hashlib.sha256(created["token"].encode()).hexdigest()
    assert created["token"] not in row["token_hash"]
    worker_identity.update({"worker_id": created["id"], "tenant_id": "tenant-a", "project_id": "project-a"})
    heartbeat = app.routes["/internal/v1/workflow-workers/heartbeat"](authorization="Bearer worker")
    assert heartbeat["worker_id"] == created["id"]
    assert heartbeat["status"] == "ACTIVE"


def test_worker_token_rotation_revocation_maintenance_and_health():
    c = _setup()
    app = FakeApp()
    member = {"actor_type": "MEMBER", "id": "member-b", "tenant_id": "tenant-a"}
    register_workflow_agent_execution_routes(
        app, lambda: c, lambda _authorization: member,
        lambda _c, _pid, _actor: None, lambda *_args: None,
        require_worker=lambda _authorization: None,
        now=lambda: "2026-12-08T00:10:00+00:00",
    )
    create = app.routes["/api/v1/projects/{project_id}/workflow-workers"](
        "project-a", {"name": "worker-secure"}, authorization="Bearer member"
    )
    worker_id = create["id"]
    drained = app.routes["/api/v1/workflow-workers/{worker_id}/drain"](
        worker_id, {"reason": "planned worker maintenance"}, authorization="Bearer member"
    )
    assert drained["status"] == "DRAINING"
    app.routes["/api/v1/workflow-workers/{worker_id}/resume"](
        worker_id, authorization="Bearer member"
    )
    listed = app.routes["/api/v1/projects/{project_id}/workflow-workers/list"](
        "project-a", authorization="Bearer member"
    )
    assert listed["items"][0]["health"] == "UNKNOWN"

    maintenance = app.routes["/api/v1/workflow-workers/{worker_id}/maintenance"]
    changed = maintenance(worker_id, {"enabled": True, "reason": "planned patch"},
                          authorization="Bearer member")
    assert changed["status"] == "MAINTENANCE"
    resumed_maintenance = maintenance(worker_id, {"enabled": False}, authorization="Bearer member")
    assert resumed_maintenance["status"] == "ACTIVE"
    app.routes["/api/v1/workflow-workers/{worker_id}/resume"](
        worker_id, authorization="Bearer member"
    )

    rotated = app.routes["/api/v1/workflow-workers/{worker_id}/rotate-token"](
        worker_id, authorization="Bearer member"
    )
    assert rotated["token_once"] is True
    assert rotated["status"] == "OFFLINE"
    row = c.execute("SELECT token_hash,status FROM workflow_workers WHERE id=?", (worker_id,)).fetchone()
    import hashlib
    assert row["token_hash"] == hashlib.sha256(rotated["token"].encode()).hexdigest()
    assert row["status"] == "OFFLINE"
    events = c.execute("SELECT event_type FROM workflow_worker_events WHERE worker_id=?",
                       (worker_id,)).fetchall()
    assert any(event["event_type"] == "TOKEN_ROTATED" for event in events)
    assert any(event["event_type"] == "DRAIN_REQUESTED" for event in events)
    assert any(event["event_type"] == "RESUMED" for event in events)
    assert any(event["event_type"] == "MAINTENANCE_ENABLED" for event in events)
    assert any(event["event_type"] == "MAINTENANCE_DISABLED" for event in events)

    revoked = app.routes["/api/v1/workflow-workers/{worker_id}/revoke"](
        worker_id, {"reason": "credential exposure"}, authorization="Bearer member"
    )
    assert revoked["status"] == "REVOKED"
    assert revoked["active_leases_preserved"] is True
def test_worker_metrics_count_only_actual_worker_outcomes_and_average_real_duration():
    from dataclasses import replace

    c = _setup()
    base = _plan()
    success_plan = replace(base, idempotency_key="metrics-success")
    failed_plan = replace(base, idempotency_key="metrics-failed")
    planned_plan = replace(base, idempotency_key="metrics-planned")
    success, _ = create_or_get_execution(c, success_plan, "2026-12-08T00:00:00+00:00")
    failed, _ = create_or_get_execution(c, failed_plan, "2026-12-08T00:00:00+00:00")
    planned, _ = create_or_get_execution(c, planned_plan, "2026-12-08T00:00:00+00:00")
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_id='wkr_metrics',worker_outcome='SUCCEEDED',
               worker_started_at='2026-12-08T00:00:00+00:00',
               worker_finished_at='2026-12-08T00:01:00+00:00'
           WHERE id=?""",
        (success["id"],),
    )
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_id='wkr_metrics',worker_outcome='FAILED',
               worker_started_at='2026-12-08T00:02:00+00:00',
               worker_finished_at='2026-12-08T00:02:30+00:00'
           WHERE id=?""",
        (failed["id"],),
    )
    # A claimed or planned execution is not a completed outcome and must not enter the denominator.
    c.execute(
        """UPDATE workflow_agent_executions SET worker_id='wkr_metrics'
           WHERE id=?""",
        (planned["id"],),
    )
    c.commit()

    metrics = _routes(c)[
        "/api/v1/projects/{project_id}/workflow-workers/metrics"
    ]
    result = metrics("project-a", days=30, authorization="Bearer member")
    assert result["totals"]["total"] == 2
    assert result["totals"]["succeeded"] == 1
    assert result["totals"]["failed"] == 1
    assert result["totals"]["success_rate"] == 50.0
    assert result["totals"]["failure_rate"] == 50.0
    assert result["totals"]["average_duration_seconds"] == 45.0
    assert result["workers"][0]["worker_id"] == "wkr_metrics"
    assert result["metric_scope"].startswith("worker-reported terminal outcomes")

    filtered = metrics("project-a", days=7, worker_id="wkr_metrics", authorization="Bearer member")
    assert filtered["totals"]["total"] == 2
    with pytest.raises(HTTPException) as invalid_days:
        metrics("project-a", days=14, authorization="Bearer member")
    assert invalid_days.value.status_code == 422


def test_worker_heartbeat_history_is_sampled_and_project_scoped():
    c = _setup()
    app = FakeApp()
    manager = {"actor_type": "MEMBER", "id": "member-b", "tenant_id": "tenant-a"}
    worker_identity = {}
    stamps = iter([
        "2026-12-08T00:00:00+00:00",  # registration
        "2026-12-08T00:00:01+00:00",  # first heartbeat sample
        "2026-12-08T00:00:20+00:00",  # suppressed by sampling interval
        "2026-12-08T00:01:01+00:00",  # next sample
    ])
    def require_worker(_authorization):
        return worker_identity
    register_workflow_agent_execution_routes(
        app, lambda: c, lambda _authorization: manager,
        lambda _c, _pid, _actor: None, lambda *_args: None,
        require_worker=require_worker, now=lambda: next(stamps),
    )
    created = app.routes["/api/v1/projects/{project_id}/workflow-workers"](
        "project-a", {"name": "history-worker"}, authorization="Bearer manager"
    )
    worker_identity.update({
        "worker_id": created["id"], "tenant_id": "tenant-a",
        "project_id": "project-a", "status": "ACTIVE", "max_concurrency": 5,
    })
    heartbeat = app.routes["/internal/v1/workflow-workers/heartbeat"]
    heartbeat(authorization="Bearer worker")
    heartbeat(authorization="Bearer worker")
    heartbeat(authorization="Bearer worker")

    history = app.routes[
        "/api/v1/projects/{project_id}/workflow-workers/{worker_id}/heartbeat-history"
    ]("project-a", created["id"], limit=20, authorization="Bearer manager")
    assert history["count"] == 2
    assert history["sample_interval_seconds"] == 60
    assert history["retention_days"] == 30
    assert history["items"][0]["observed_at"] == "2026-12-08T00:01:01+00:00"
    assert history["items"][0]["runtime_health"] == "UNKNOWN"
    assert history["items"][0]["drained"] is False
    assert "does not represent Runtime" in history["runtime_health_note"] or "不代表 Runtime" in history["runtime_health_note"]

    with pytest.raises(HTTPException) as missing_worker:
        app.routes[
            "/api/v1/projects/{project_id}/workflow-workers/{worker_id}/heartbeat-history"
        ]("project-a", "wkr_other_project", limit=20, authorization="Bearer manager")
    assert missing_worker.value.status_code == 404


def test_manager_must_confirm_runtime_stopped_before_reclaiming_expired_lease():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    stamps = iter(["2026-12-07T00:01:00+00:00", "2026-12-07T00:01:11+00:00", "2026-12-07T00:01:12+00:00", "2026-12-07T00:01:13+00:00", "2026-12-07T00:01:14+00:00"])
    def require_worker(authorization):
        if authorization != "Bearer worker-secret": raise HTTPException(401, "invalid worker")
    manager = {"id":"member-b","tenant_id":"tenant-a","role":"manager","actor_type":"MEMBER"}
    routes = _routes(c, require_worker=require_worker, now=lambda: next(stamps), actor_override=manager)
    claim = routes["/internal/v1/workflow-agent-executions/claim"]
    first = claim({"worker_id":"worker-a","limit":1,"lease_seconds":10}, authorization="Bearer worker-secret")["items"][0]
    assert first["id"] == record["id"]
    expired = claim({"worker_id":"worker-b","limit":1,"lease_seconds":10}, authorization="Bearer worker-secret")
    assert expired["count"] == 0
    pending = routes["/api/v1/projects/{project_id}/workflow-agent-executions/recovery"]("project-a", authorization="Bearer manager")
    assert pending["count"] == 1 and pending["items"][0]["lease_recovery_state"] == "REQUIRED"
    recover = routes["/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/lease-recovery"]
    with pytest.raises(HTTPException) as invalid:
        recover("project-a", record["id"], {"action":"REQUEUE","reason":"retry safely"}, authorization="Bearer manager")
    assert invalid.value.status_code == 422
    result = recover("project-a", record["id"], {"action":"CONFIRM_RUNTIME_STOPPED","reason":"已在执行节点确认 Agent Runtime 进程停止"}, authorization="Bearer manager")
    assert result["status"] == "QUEUED"
    row = c.execute("SELECT worker_id,lease_token,lease_expires_at,lease_recovery_state FROM workflow_agent_executions WHERE id=?", (record["id"],)).fetchone()
    assert row["worker_id"] is None and row["lease_token"] is None and row["lease_expires_at"] is None
    assert row["lease_recovery_state"] == "CLEARED"
    reclaimed = claim({"worker_id":"worker-b","limit":1,"lease_seconds":10}, authorization="Bearer worker-secret")
    assert reclaimed["count"] == 1 and reclaimed["items"][0]["attempt_count"] == 2



def test_unified_worker_audit_query_combines_sources_filters_and_redacts_secrets():
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-08T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_workers
           (id,tenant_id,project_id,name,status,token_hash,capabilities_json,max_concurrency,
            created_by_member_id,created_at,updated_at)
           VALUES('wkr-audit','tenant-a','project-a','audit-worker','ACTIVE','hash','[]',5,
                  'member-a','2026-12-08T00:00:00+00:00','2026-12-08T00:00:00+00:00')"""
    )
    c.execute(
        """INSERT INTO workflow_worker_events
           (id,worker_id,tenant_id,project_id,actor_member_id,event_type,details_json,created_at)
           VALUES('life-1','wkr-audit','tenant-a','project-a','member-a','TOKEN_ROTATED',
                  '{"token":"should-not-leak","reason":"planned rotation"}','2026-12-08T00:01:00+00:00')"""
    )
    c.execute(
        """INSERT INTO workflow_agent_execution_events
           (id,execution_id,tenant_id,event_type,actor_member_id,payload_json,created_at)
           VALUES('member-1',?,'tenant-a','workflow.agent_execution.retry_created','member-b',
                  '{"reason":"manual retry"}','2026-12-08T00:02:00+00:00')""",
        (record["id"],),
    )
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','DESIGN','[]',
                  '2026-12-08T00:00:00+00:00','2026-12-08T00:00:00+00:00')"""
    )
    c.execute(
        """INSERT INTO workflow_run_events
           (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,to_stage_key,
            actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
           VALUES('run-event-1','tenant-a','run-a','project-a','task-a','STAGE_TRANSITIONED',
                  'DESIGN','DEVELOPMENT','member-a','MEMBER','阶段审核通过',
                  '{"key":"DEVELOPMENT","name":"研发"}','2026-12-08T00:01:30+00:00',2)"""
    )
    c.execute(
        """INSERT INTO workflow_agent_execution_worker_events
           (id,execution_id,tenant_id,worker_id,event_type,payload_json,created_at)
           VALUES('worker-1',?,'tenant-a','wkr-audit','workflow.agent_execution.claimed',
                  '{"lease_token":"sensitive","attempt":1}','2026-12-08T00:03:00+00:00')""",
        (record["id"],),
    )
    c.commit()
    route = _routes(c)[
        "/api/v1/projects/{project_id}/workflow-audit-events"
    ]
    result = route("project-a", limit=10, offset=0, authorization="Bearer member")
    assert result["read_only"] is True
    assert result["total"] == 5
    assert {item["event_type"] for item in result["items"]} == {
        "workflow.agent_execution.planned",
        "TOKEN_ROTATED", "workflow.agent_execution.retry_created",
        "workflow.agent_execution.claimed", "STAGE_TRANSITIONED",
    }
    lifecycle = next(item for item in result["items"] if item["id"] == "life-1")
    worker_event = next(item for item in result["items"] if item["id"] == "worker-1")
    assert lifecycle["payload"]["token"] == "[REDACTED]"
    assert worker_event["payload"]["lease_token"] == "[REDACTED]"
    assert worker_event["actor_type"] == "WORKER"
    assert worker_event["workflow_run_id"] == "run-a"
    assert worker_event["task_id"] == "task-a"
    run_event = next(item for item in result["items"] if item["id"] == "run-event-1")
    assert run_event["workflow_run_id"] == "run-a"
    assert run_event["task_id"] == "task-a"
    assert run_event["execution_id"] is None
    assert run_event["payload"]["from_stage_key"] == "DESIGN"
    assert run_event["payload"]["to_stage_key"] == "DEVELOPMENT"

    filtered = route(
        "project-a", limit=10, offset=0, worker_id="wkr-audit",
        event_type="workflow.agent_execution.claimed",
        authorization="Bearer member",
    )
    assert filtered["total"] == 1
    assert filtered["items"][0]["execution_id"] == record["id"]

    run_filtered = route(
        "project-a", limit=10, offset=0, workflow_run_id="run-a",
        authorization="Bearer member",
    )
    assert run_filtered["total"] == 4
    assert all(item["workflow_run_id"] == "run-a" for item in run_filtered["items"])
    no_match = route(
        "project-a", limit=10, offset=0, workflow_run_id="run-other",
        authorization="Bearer member",
    )
    assert no_match["total"] == 0

    paged = route("project-a", limit=1, offset=1, authorization="Bearer member")
    assert paged["total"] == 5
    assert len(paged["items"]) == 1
    assert paged["has_more"] is True

    with pytest.raises(HTTPException) as invalid_range:
        route("project-a", since="2026-12-09T00:00:00Z",
              until="2026-12-08T00:00:00Z", authorization="Bearer member")
    assert invalid_range.value.status_code == 422

    with pytest.raises(HTTPException) as cross_project:
        route("project-b", authorization="Bearer member")
    assert cross_project.value.status_code == 404


def test_workflow_alert_feed_correlates_queue_recovery_and_worker_health_read_only(monkeypatch):
    c = _setup()
    record, _ = create_or_get_execution(c, _plan(), "2026-12-08T00:00:00+00:00")
    c.execute(
        """UPDATE workflow_agent_executions
           SET worker_id='wkr-stale',lease_expires_at='2026-12-08T00:04:00+00:00',
               heartbeat_at='2026-12-08T00:00:00+00:00'
           WHERE id=?""",
        (record["id"],),
    )
    c.execute(
        """INSERT INTO workflow_workers
           (id,tenant_id,project_id,name,status,token_hash,capabilities_json,max_concurrency,
            created_by_member_id,created_at,updated_at,last_seen_at)
           VALUES('wkr-stale','tenant-a','project-a','stale-worker','ACTIVE','hash','[]',5,
                  'member-a','2026-12-08T00:00:00+00:00','2026-12-08T00:00:00+00:00',
                  '2026-12-08T00:00:00+00:00')"""
    )
    c.commit()
    monkeypatch.setenv("DAEP_WORKER_HEARTBEAT_STALE_SECONDS", "180")
    routes = _routes(c, now=lambda: "2026-12-08T00:05:00+00:00")
    route = routes["/api/v1/projects/{project_id}/workflow-alerts"]
    result = route("project-a", limit=20, offset=0, authorization="Bearer member")
    assert result["read_only"] is True
    assert result["persisted"] is False
    assert result["runtime_health"] == "UNKNOWN"
    assert {item["type"] for item in result["items"]} >= {
        "LEASE_EXPIRED", "LEASE_RECOVERY_REQUIRED", "WORKER_HEARTBEAT_STALE",
    }
    assert all(item["requires_human_review"] for item in result["items"])
    assert any(item["execution_id"] == record["id"] and item["workflow_run_id"] == "run-a"
               for item in result["items"])
    assert any(item["worker_id"] == "wkr-stale" and item["source"] == "WORKER_HEALTH"
               for item in result["items"])
    assert "不会自动重试" in result["safety_note"]

    filtered = route("project-a", alert_type="WORKER_HEARTBEAT_STALE",
                     authorization="Bearer member")
    assert filtered["total"] == 1
    assert filtered["items"][0]["worker_id"] == "wkr-stale"

    paged = route("project-a", limit=1, offset=1, authorization="Bearer member")
    assert len(paged["items"]) == 1
    assert paged["has_more"] is True

    with pytest.raises(HTTPException) as invalid_severity:
        route("project-a", severity="CRITICAL", authorization="Bearer member")
    assert invalid_severity.value.status_code == 422

    with pytest.raises(HTTPException) as cross_project:
        route("project-b", authorization="Bearer member")
    assert cross_project.value.status_code == 404


def test_multi_round_rework_preserves_root_artifact_lineage():
    from app.workflow_agent_execution_store import create_retry_execution

    c = _setup()
    original, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]',
                  '2026-12-07T00:00:00+00:00','2026-12-07T00:00:00+00:00')"""
    )
    c.execute(
        """UPDATE workflow_agent_executions SET worker_outcome='SUCCEEDED',
           worker_result_json='{"summary":"original implementation"}' WHERE id=?""",
        (original["id"],),
    )
    for artifact_id, execution_id, title, comment, stamp in [
        ("artifact-round-1", original["id"], "Original delivery", "初始版本缺少测试", "2026-12-07T00:01:00+00:00"),
    ]:
        c.execute(
            """INSERT INTO workflow_agent_execution_artifacts
               (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,title,uri,
                review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at)
               VALUES(?, 'tenant-a', ?, 'project-a', 'task-a', 'commit', 'git_commit', ?,
                      'https://git.example/commit', 'REJECTED', ?, 'member-a', ?, ?)""",
            (artifact_id, execution_id, title, comment, stamp, stamp),
        )
    first = create_retry_execution(
        c, tenant_id="tenant-a", project_id="project-a", execution_id=original["id"],
        actor_member_id="member-a", reason="第一轮返工", timestamp="2026-12-07T00:02:00+00:00",
    )
    assert first is not None
    c.execute(
        """INSERT INTO workflow_agent_execution_artifacts
           (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,title,uri,
            review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at)
           VALUES('artifact-round-2','tenant-a',?,'project-a','task-a','commit','git_commit',
                  'First rework delivery','https://git.example/rework-1','REJECTED',
                  '仍缺少边界场景','member-b','2026-12-07T00:03:00+00:00',
                  '2026-12-07T00:02:30+00:00')""",
        (first["id"],),
    )
    c.execute(
        """UPDATE workflow_agent_executions SET worker_outcome='SUCCEEDED',
           worker_result_json='{"summary":"first rework implementation"}' WHERE id=?""",
        (first["id"],),
    )
    second = create_retry_execution(
        c, tenant_id="tenant-a", project_id="project-a", execution_id=first["id"],
        actor_member_id="member-b", reason="第二轮返工", timestamp="2026-12-07T00:04:00+00:00",
    )
    assert second is not None
    assert second["retry_of_execution_id"] == first["id"]
    assert [item["execution_id"] for item in second["lineage_chain"]] == [
        original["id"], first["id"],
    ]
    assert [item["source_artifacts"][0]["artifact_id"] for item in second["lineage_chain"]] == [
        "artifact-round-1", "artifact-round-2",
    ]
    second_event = c.execute(
        """SELECT payload_json FROM workflow_agent_execution_events
           WHERE execution_id=? AND event_type='workflow.agent_execution.retry_created'""",
        (second["id"],),
    ).fetchone()
    payload = json.loads(second_event["payload_json"])
    assert payload["lineage_chain"] == second["lineage_chain"]
    historical = c.execute(
        "SELECT review_status,review_comment,reviewed_by_member_id FROM workflow_agent_execution_artifacts WHERE id='artifact-round-1'"
    ).fetchone()
    assert dict(historical) == {
        "review_status": "REJECTED", "review_comment": "初始版本缺少测试",
        "reviewed_by_member_id": "member-a",
    }



def test_failed_worker_partial_artifact_can_only_rework_after_human_rejection():
    from app.workflow_agent_execution_store import create_retry_execution

    c = _setup()
    original, _ = create_or_get_execution(c, _plan(), "2026-12-07T00:00:00+00:00")
    c.execute(
        """INSERT INTO workflow_runs
           (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
           VALUES('run-a','tenant-a','project-a','task-a','ACTIVE','IMPLEMENT','[]',
                  '2026-12-07T00:00:00+00:00','2026-12-07T00:00:00+00:00')"""
    )
    c.execute(
        "UPDATE workflow_agent_executions SET worker_outcome='FAILED' WHERE id=?",
        (original["id"],),
    )
    assert create_retry_execution(
        c, tenant_id="tenant-a", project_id="project-a", execution_id=original["id"],
        actor_member_id="member-a", reason="Worker 失败但尚无审核结论",
        timestamp="2026-12-07T00:01:00+00:00",
    ) is None
    c.execute(
        """INSERT INTO workflow_agent_execution_artifacts
           (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,title,uri,
            review_status,created_at)
           VALUES('partial-artifact','tenant-a',?,'project-a','task-a','partial','document',
                  'Partial output','https://example.com/partial','PENDING','2026-12-07T00:00:30+00:00')""",
        (original["id"],),
    )
    assert create_retry_execution(
        c, tenant_id="tenant-a", project_id="project-a", execution_id=original["id"],
        actor_member_id="member-a", reason="待审核交付物不得绕过人审",
        timestamp="2026-12-07T00:02:00+00:00",
    ) is None
    c.execute(
        """UPDATE workflow_agent_execution_artifacts
           SET review_status='REJECTED',review_comment='需要补齐完整实现',
               reviewed_by_member_id='member-a',reviewed_at='2026-12-07T00:03:00+00:00'
           WHERE id='partial-artifact'"""
    )
    rework = create_retry_execution(
        c, tenant_id="tenant-a", project_id="project-a", execution_id=original["id"],
        actor_member_id="member-a", reason="按驳回意见补齐实现",
        timestamp="2026-12-07T00:04:00+00:00",
    )
    assert rework is not None
    assert rework["retry_of_execution_id"] == original["id"]
    assert rework["source_artifacts"][0]["artifact_id"] == "partial-artifact"
    assert rework["source_artifacts"][0]["review_comment"] == "需要补齐完整实现"
