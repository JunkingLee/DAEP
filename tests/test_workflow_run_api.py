import json
import sqlite3

import pytest

from fastapi import HTTPException

from app.workflow_run_api import register_workflow_run_routes
from app.workflow_run_store import ensure_workflow_run_schema, workflow_snapshot_digest


class FakeApp:
    def __init__(self):
        self.routes = {}

    def get(self, path, **kwargs):
        return lambda fn: self.routes.setdefault(("GET", path), fn) or fn

    def post(self, path, **kwargs):
        return lambda fn: self.routes.setdefault(("POST", path), fn) or fn


def test_workflow_run_list_and_event_history_are_paginated_and_tenant_scoped():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks(id,requirement_id,title) VALUES('task1','req1','Task');
    """)
    ensure_workflow_run_schema(lambda: db)
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         started_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)""",
        ("run1","tenant-a","p1","task1","ACTIVE","BUILD","[]","2026-12-07T00:00:00Z","2026-12-07T01:00:00Z"))
    for sequence in range(1,102):
        db.execute("""INSERT INTO workflow_run_events
            (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,
             to_stage_key,actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (f"event{sequence}","tenant-a","run1","p1","task1","STAGE_TRANSITIONED",
             "BUILD","BUILD","member1","MEMBER","",json.dumps({"key":"BUILD","name":"Build"}),
             f"2026-12-07T00:{sequence//60:02d}:{sequence%60:02d}Z",sequence))

    current = {"actor_type":"MEMBER","tenant_id":"tenant-a","role":"member"}
    app = FakeApp()

    def actor(_authorization):
        return dict(current)

    def require_project_access(_c, project_id, _actor):
        if project_id != "p1":
            raise HTTPException(404, "Project not found")

    register_workflow_run_routes(app, lambda: db, actor, require_project_access, lambda: "2026-12-07T02:00:00Z")
    list_runs = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs")]
    detail = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}")]
    list_events = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}/events")]

    first_page = list_runs("p1", limit=50, offset=0, authorization="member")
    second_page = list_runs("p1", limit=50, offset=50, authorization="member")
    by_task_title = list_runs("p1", search="task", limit=50, offset=0, authorization="member")
    by_requirement_title = list_runs("p1", search="REQUIREMENT", limit=50, offset=0, authorization="member")
    by_run_id = list_runs("p1", search="run1", limit=50, offset=0, authorization="member")
    no_match = list_runs("p1", search="missing", limit=50, offset=0, authorization="member")
    assert first_page["total"] == 1
    assert first_page["has_more"] is False
    assert second_page["items"] == []
    assert by_task_title["total"] == 1
    assert by_requirement_title["total"] == 1
    assert by_run_id["total"] == 1
    assert no_match["total"] == 0

    run = detail("p1","run1",authorization="member")
    assert len(run["events"]) == 50
    assert run["events_total"] == 101
    assert run["events"][0]["sequence_no"] == 52
    assert run["events"][-1]["sequence_no"] == 101
    assert run["events_has_more"] is True
    older = list_events("p1","run1",before_sequence=52,limit=50,authorization="member")
    assert [x["sequence_no"] for x in older["items"]] == list(range(2,52))
    assert older["has_more"] is True
    oldest = list_events("p1","run1",before_sequence=2,limit=50,authorization="member")
    assert [x["sequence_no"] for x in oldest["items"]] == [1]
    assert oldest["has_more"] is False

    # Exactly one full page remains: do not advertise a phantom next page.
    exact_page = list_events("p1","run1",before_sequence=51,limit=50,authorization="member")
    assert [x["sequence_no"] for x in exact_page["items"]] == list(range(1,51))
    assert exact_page["has_more"] is False

    current["tenant_id"] = "tenant-b"
    try:
        detail("p1","run1",authorization="other-tenant")
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("cross-tenant Workflow Run access must be rejected")


def test_workflow_run_termination_requires_project_manager_and_records_audit_event():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
    """)
    ensure_workflow_run_schema(lambda: db)
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         started_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)""",
        ("run1","tenant-a","p1","task1","ACTIVE","BUILD",
         json.dumps([{"key":"BUILD","name":"开发"}]),"2026-12-07T00:00:00Z","2026-12-07T01:00:00Z"))
    db.commit()
    current = {"id":"member1","actor_type":"MEMBER","tenant_id":"tenant-a","role":"member"}
    app = FakeApp()

    def actor(_authorization):
        return dict(current)

    def require_project_access(_c, project_id, _actor, write=False):
        if project_id != "p1":
            raise HTTPException(404, "Project not found")
        if write and current["role"] not in ("owner","manager"):
            raise HTTPException(403, "Project manager role required")

    register_workflow_run_routes(app, lambda: db, actor, require_project_access,
                                 lambda: "2026-12-07T02:00:00Z")
    terminate = app.routes[("POST","/api/v1/projects/{project_id}/workflow-runs/{run_id}/terminate")]

    try:
        terminate("p1","run1",{"reason":"测试终止"},authorization="member")
    except HTTPException as exc:
        assert exc.status_code == 403
    else:
        raise AssertionError("ordinary project members cannot terminate Workflow Runs")

    current["role"] = "manager"
    result = terminate("p1","run1",{"reason":"确认该执行实例已无后续工作"},authorization="manager")
    assert result["status"] == "CANCELLED"
    run = db.execute("SELECT status,completed_at FROM workflow_runs WHERE id='run1'").fetchone()
    assert run["status"] == "CANCELLED"
    assert run["completed_at"] == "2026-12-07T02:00:00Z"
    event = db.execute("""SELECT event_type,actor_member_id,actor_type,comment,sequence_no
        FROM workflow_run_events WHERE workflow_run_id='run1' ORDER BY sequence_no DESC LIMIT 1""").fetchone()
    assert dict(event) == {"event_type":"RUN_TERMINATED","actor_member_id":"member1",
                           "actor_type":"MEMBER","comment":"确认该执行实例已无后续工作","sequence_no":1}
    try:
        terminate("p1","run1",{"reason":"重复终止"},authorization="manager")
    except HTTPException as exc:
        assert exc.status_code == 409
    else:
        raise AssertionError("terminal Workflow Runs cannot be terminated again")
    try:
        terminate("p1","missing",{"reason":"不存在"},authorization="manager")
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("unknown Workflow Run must be hidden")
    try:
        terminate("p1","run1",{"reason":" "},authorization="manager")
    except HTTPException as exc:
        assert exc.status_code == 422
    else:
        raise AssertionError("termination reason is mandatory")




def test_workflow_run_restart_creates_new_lineage_and_is_idempotent():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(
            id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL,
            description TEXT,status TEXT NOT NULL DEFAULT 'READY',
            progress INTEGER NOT NULL DEFAULT 0,created_at TEXT,updated_at TEXT
        );
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks(id,requirement_id,title) VALUES('task1','req1','Task');
        INSERT INTO tasks(id,requirement_id,title,status) VALUES('parent-task','req1','Parent Task','DONE');
        CREATE TABLE task_work_packages(
            id TEXT PRIMARY KEY,parent_task_id TEXT NOT NULL,child_task_id TEXT NOT NULL UNIQUE,
            project_id TEXT NOT NULL,tenant_id TEXT NOT NULL,assignee_member_id TEXT NOT NULL,
            agent_name TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'ACTIVE',
            created_at TEXT NOT NULL,updated_at TEXT NOT NULL
        );
        INSERT INTO task_work_packages VALUES(
            'package1','parent-task','task1','p1','tenant-a','manager1','engineering','ACTIVE',
            '2026-12-07T00:00:00Z','2026-12-07T00:00:00Z'
        );
        CREATE TABLE events(
            id TEXT PRIMARY KEY,event_type TEXT NOT NULL,actor_member_id TEXT,
            task_id TEXT,payload TEXT NOT NULL,created_at TEXT NOT NULL,
            idempotency_key TEXT UNIQUE,tenant_id TEXT NOT NULL DEFAULT 'tenant-default'
        );
    """)
    ensure_workflow_run_schema(lambda: db)
    snapshot = [
        {"key":"PLAN","name":"计划","order":1},
        {"key":"BUILD","name":"开发","order":2},
    ]
    snapshot_json = json.dumps(snapshot, ensure_ascii=False)
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("parent","tenant-a","p1","task1","CANCELLED","BUILD",snapshot_json,
         workflow_snapshot_digest(snapshot_json),"2026-12-07T00:00:00Z","2026-12-07T01:00:00Z"))
    db.commit()
    current = {"id":"manager1","actor_type":"MEMBER","tenant_id":"tenant-a","role":"manager"}
    app = FakeApp()
    def require_project_access(_c, project_id, _actor, write=False):
        assert project_id == "p1"
        if write:
            assert _actor["role"] in ("owner","manager")
    register_workflow_run_routes(app, lambda: db, lambda _: dict(current),
                                 require_project_access, lambda: "2026-12-07T02:00:00Z")
    restart = app.routes[("POST","/api/v1/projects/{project_id}/workflow-runs/{run_id}/restart")]
    payload = {"reason":"按审核意见重新执行","idempotency_key":"restart-parent-001"}
    with pytest.raises(HTTPException) as blocked_child_restart:
        restart("p1","parent",payload,authorization="manager")
    assert blocked_child_restart.value.status_code == 409
    assert blocked_child_restart.value.detail["code"] == "WORK_PACKAGE_PARENT_TERMINAL"
    assert blocked_child_restart.value.detail["parent_task_id"] == "parent-task"
    db.execute("UPDATE tasks SET status='IN_PROGRESS' WHERE id='parent-task'")
    db.commit()
    created = restart("p1","parent",payload,authorization="manager")
    assert created["created"] is True
    assert created["status"] == "ACTIVE"
    assert created["current_stage_key"] == "PLAN"
    child = db.execute("SELECT * FROM workflow_runs WHERE id=?", (created["id"],)).fetchone()
    assert child["parent_run_id"] == "parent"
    assert child["restart_idempotency_key"] == payload["idempotency_key"]
    assert child["restart_reason"] == payload["reason"]
    event = db.execute("""SELECT event_type,comment,sequence_no FROM workflow_run_events
        WHERE workflow_run_id=?""", (created["id"],)).fetchone()
    assert dict(event) == {"event_type":"RUN_RESTARTED","comment":payload["reason"],"sequence_no":1}
    task_event = db.execute("""SELECT event_type,actor_member_id,task_id,payload,tenant_id
        FROM events WHERE task_id='task1' AND event_type='task.workflow.restarted'""").fetchone()
    assert task_event["event_type"] == "task.workflow.restarted"
    assert task_event["actor_member_id"] == "manager1"
    assert task_event["task_id"] == "task1"
    assert task_event["tenant_id"] == "tenant-a"
    task_payload = json.loads(task_event["payload"])
    assert task_payload["from_status"] == "READY"
    assert task_payload["to_status"] == "PLAN"
    assert task_payload["parent_workflow_run_id"] == "parent"
    assert task_payload["workflow_run_id"] == created["id"]
    assert task_payload["reason"] == payload["reason"]
    replay = restart("p1","parent",payload,authorization="manager")
    assert replay["id"] == created["id"]
    assert replay["created"] is False
    assert replay["idempotent_replay"] is True
    assert db.execute("SELECT COUNT(*) AS n FROM workflow_runs WHERE task_id='task1'").fetchone()["n"] == 2
    try:
        restart("p1","parent",{"reason":"different","idempotency_key":"restart-parent-002"},authorization="manager")
    except HTTPException as exc:
        assert exc.status_code == 409
        assert exc.detail["code"] == "WORKFLOW_RUN_ALREADY_ACTIVE"
    else:
        raise AssertionError("a task cannot have multiple ACTIVE Workflow Runs")

def test_workflow_orchestration_api_reports_agent_acceptance_and_next_node():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
        CREATE TABLE workflow_agent_executions(
            id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,
            task_id TEXT NOT NULL,workflow_run_id TEXT NOT NULL,stage_key TEXT NOT NULL,
            profile_key TEXT,worker_outcome TEXT,superseded_by_execution_id TEXT,created_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'SUCCEEDED',attempt_count INTEGER NOT NULL DEFAULT 1,
            max_retries INTEGER NOT NULL DEFAULT 0,available_at TEXT
        );
        CREATE TABLE workflow_agent_execution_artifacts(
            id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,execution_id TEXT NOT NULL,
            review_status TEXT NOT NULL,review_comment TEXT,
            reviewed_by_member_id TEXT,reviewed_at TEXT,artifact_key TEXT,title TEXT,
            created_at TEXT NOT NULL
        );
    """)
    ensure_workflow_run_schema(lambda: db)
    snapshot = [
        {"key":"IMPLEMENT","name":"开发","node_config":{"node_type":"AGENT","agent_profile_key":"engineering.default"},"next_keys":["REVIEW"]},
        {"key":"REVIEW","name":"人工验收","node_config":{"node_type":"MANUAL"},"next_keys":["DONE"]},
        {"key":"DONE","name":"完成","node_config":{"node_type":"SYSTEM"},"next_keys":[]},
    ]
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("run1","tenant-a","p1","task1","ACTIVE","IMPLEMENT",json.dumps(snapshot),
         workflow_snapshot_digest(json.dumps(snapshot)),"2026-12-07T00:00:00Z","2026-12-07T01:00:00Z"))
    db.execute("""INSERT INTO workflow_agent_executions
        (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,worker_outcome,
         superseded_by_execution_id,created_at)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        ("exec1","tenant-a","p1","task1","run1","IMPLEMENT","SUCCEEDED",None,"2026-12-07T01:00:00Z"))
    db.execute("""INSERT INTO workflow_agent_execution_artifacts
        (id,tenant_id,execution_id,review_status,created_at)
        VALUES(?,?,?,?,?)""",
        ("artifact1","tenant-a","exec1","APPROVED","2026-12-07T01:01:00Z"))

    app = FakeApp()
    current = {"actor_type":"MEMBER","tenant_id":"tenant-a","role":"member"}

    def actor(_authorization):
        return dict(current)

    def require_project_access(_c, project_id, _actor):
        if project_id != "p1":
            raise HTTPException(404, "Project not found")

    register_workflow_run_routes(app, lambda: db, actor, require_project_access,
                                 lambda: "2026-12-07T02:00:00Z")
    route = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}/orchestration")]
    db.commit()
    db.execute("UPDATE workflow_runs SET workflow_snapshot_sha256=NULL WHERE id='run1'")
    db.commit()
    with pytest.raises(HTTPException) as unverified:
        route("p1","run1",authorization="member")
    assert unverified.value.status_code == 409
    assert unverified.value.detail["code"] == "WORKFLOW_RUN_SNAPSHOT_UNVERIFIED"
    db.execute("UPDATE workflow_runs SET workflow_snapshot_sha256=? WHERE id='run1'",
               (workflow_snapshot_digest(json.dumps(snapshot)),))
    db.commit()
    result = route("p1","run1",authorization="member")
    assert result["decision"] == "READY_FOR_NEXT_STAGE"
    assert result["current_node_type"] == "AGENT"
    assert result["next_stage_key"] == "REVIEW"
    assert result["next_node_type"] == "MANUAL"
    assert result["action"] == "WAIT_FOR_HUMAN_STAGE"

    current["tenant_id"] = "tenant-b"
    try:
        route("p1","run1",authorization="other-tenant")
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("cross-tenant orchestration decisions must be hidden")


def test_workflow_advance_rechecks_decision_and_uses_governed_transition_adapter():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
        CREATE TABLE workflow_agent_executions(
            id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,
            task_id TEXT NOT NULL,workflow_run_id TEXT NOT NULL,stage_key TEXT NOT NULL,
            profile_key TEXT,worker_outcome TEXT,superseded_by_execution_id TEXT,created_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'SUCCEEDED',attempt_count INTEGER NOT NULL DEFAULT 1,
            max_retries INTEGER NOT NULL DEFAULT 0,available_at TEXT
        );
        CREATE TABLE workflow_agent_execution_artifacts(
            id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,execution_id TEXT NOT NULL,
            review_status TEXT NOT NULL,review_comment TEXT,
            reviewed_by_member_id TEXT,reviewed_at TEXT,artifact_key TEXT,title TEXT,
            created_at TEXT NOT NULL
        );
    """)
    ensure_workflow_run_schema(lambda: db)
    snapshot = [
        {"key":"IMPLEMENT","name":"开发","node_config":{"node_type":"AGENT"},"next_keys":["REVIEW"]},
        {"key":"REVIEW","name":"人工验收","node_config":{"node_type":"MANUAL"},"next_keys":["DONE"]},
        {"key":"DONE","name":"完成","node_config":{"node_type":"SYSTEM"},"next_keys":[]},
    ]
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("run1","tenant-a","p1","task1","ACTIVE","IMPLEMENT",json.dumps(snapshot),
         workflow_snapshot_digest(json.dumps(snapshot)),"2026-12-07T00:00:00Z","2026-12-07T01:00:00Z"))
    db.execute("""INSERT INTO workflow_agent_executions
        (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,worker_outcome,superseded_by_execution_id,created_at)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        ("exec1","tenant-a","p1","task1","run1","IMPLEMENT","SUCCEEDED",None,"2026-12-07T01:00:00Z"))
    db.execute("""INSERT INTO workflow_agent_execution_artifacts
        (id,tenant_id,execution_id,review_status,review_comment,reviewed_by_member_id,
         reviewed_at,artifact_key,title,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("artifact1","tenant-a","exec1","APPROVED","验收通过","reviewer1",
         "2026-12-07T01:02:00Z","source","源代码交付","2026-12-07T01:01:00Z"))
    current = {"actor_type":"MEMBER","tenant_id":"tenant-a","role":"owner","id":"member1"}
    calls = []

    def actor(_authorization):
        return dict(current)

    def require_project_access(_c, project_id, _actor, write=False):
        assert project_id == "p1"
        if write:
            assert _actor["role"] == "owner"

    def advance_task(c, task_id, target, member_id, comment):
        calls.append((task_id,target,member_id,comment))
        c.execute("UPDATE workflow_runs SET current_stage_key=? WHERE id='run1'", (target,))
        c.execute("""INSERT INTO workflow_run_events
            (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,
             to_stage_key,actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("wfre-test","tenant-a","run1","p1","task1","STAGE_TRANSITIONED",
             "IMPLEMENT",target,member_id,"MEMBER",comment,"{}", "2026-12-07T02:00:00Z",2))
        return "transition-event-1"

    app = FakeApp()
    register_workflow_run_routes(
        app, lambda: db, actor, require_project_access,
        lambda: "2026-12-07T02:00:00Z", advance_task=advance_task,
    )
    route = app.routes[("POST","/api/v1/projects/{project_id}/workflow-runs/{run_id}/advance")]
    db.commit()
    db.execute("UPDATE workflow_runs SET workflow_snapshot_sha256=NULL WHERE id='run1'")
    db.commit()
    with pytest.raises(HTTPException) as unverified:
        route("p1","run1",{"expected_current_stage_key":"IMPLEMENT"},authorization="member")
    assert unverified.value.status_code == 409
    assert unverified.value.detail["code"] == "WORKFLOW_RUN_SNAPSHOT_UNVERIFIED"
    db.execute("UPDATE workflow_runs SET workflow_snapshot_sha256=? WHERE id='run1'",
               (workflow_snapshot_digest(json.dumps(snapshot)),))
    db.commit()
    result = route("p1","run1",{"expected_current_stage_key":"IMPLEMENT"},authorization="member")
    assert result["status"] == "ADVANCED"
    assert result["from_stage_key"] == "IMPLEMENT"
    assert result["to_stage_key"] == "REVIEW"
    assert result["transition_event_id"] == "transition-event-1"
    assert result["workflow_run_event_id"] == "wfre-test"
    audit_event = db.execute(
        "SELECT stage_snapshot_json FROM workflow_run_events WHERE id='wfre-test'"
    ).fetchone()
    audit = json.loads(audit_event["stage_snapshot_json"])["acceptance_audit"]
    assert audit["stage_key"] == "IMPLEMENT"
    assert audit["from_stage_key"] == "IMPLEMENT"
    assert audit["to_stage_key"] == "REVIEW"
    assert audit["actor_member_id"] == "member1"
    assert audit["stage_acceptance"]["all_accepted"] is True
    assert audit["executions"][0]["execution_id"] == "exec1"
    assert audit["executions"][0]["artifacts"][0]["artifact_id"] == "artifact1"
    artifact_audit = audit["executions"][0]["artifacts"][0]
    assert artifact_audit["reviewer_member_id"] == "reviewer1"
    assert artifact_audit["reviewed_at"] == "2026-12-07T01:02:00Z"
    assert artifact_audit["review_comment"] == "验收通过"
    assert len(calls) == 1
    assert calls[0][0:3] == ("task1","REVIEW","member1")

    try:
        route("p1","run1",{"expected_current_stage_key":"IMPLEMENT"},authorization="member")
    except HTTPException as exc:
        assert exc.status_code == 409
    else:
        raise AssertionError("stale transition request must be rejected")
    assert len(calls) == 1


def test_workflow_advance_cannot_skip_pending_human_artifact_acceptance():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
        CREATE TABLE workflow_agent_executions(
            id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,
            task_id TEXT NOT NULL,workflow_run_id TEXT NOT NULL,stage_key TEXT NOT NULL,
            profile_key TEXT,worker_outcome TEXT,superseded_by_execution_id TEXT,created_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'SUCCEEDED',attempt_count INTEGER NOT NULL DEFAULT 1,
            max_retries INTEGER NOT NULL DEFAULT 0,available_at TEXT
        );
        CREATE TABLE workflow_agent_execution_artifacts(
            id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,execution_id TEXT NOT NULL,
            review_status TEXT NOT NULL,review_comment TEXT,
            reviewed_by_member_id TEXT,reviewed_at TEXT,artifact_key TEXT,title TEXT,
            created_at TEXT NOT NULL
        );
    """)
    ensure_workflow_run_schema(lambda: db)
    snapshot = [
        {"key":"IMPLEMENT","name":"开发","node_config":{"node_type":"AGENT"},"next_keys":["REVIEW"]},
        {"key":"REVIEW","name":"人工验收","node_config":{"node_type":"MANUAL"},"next_keys":[]},
    ]
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("run1","tenant-a","p1","task1","ACTIVE","IMPLEMENT",json.dumps(snapshot),
         workflow_snapshot_digest(json.dumps(snapshot)),"2026-12-07T00:00:00Z","2026-12-07T01:00:00Z"))
    db.execute("""INSERT INTO workflow_agent_executions
        (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,worker_outcome,superseded_by_execution_id,created_at)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        ("exec1","tenant-a","p1","task1","run1","IMPLEMENT","SUCCEEDED",None,"2026-12-07T01:00:00Z"))
    db.execute("INSERT INTO workflow_agent_execution_artifacts (id,tenant_id,execution_id,review_status,created_at) VALUES(?,?,?,?,?)",
        ("artifact1","tenant-a","exec1","PENDING","2026-12-07T01:01:00Z"))
    current = {"actor_type":"MEMBER","tenant_id":"tenant-a","role":"owner","id":"member1"}
    calls = []
    app = FakeApp()
    register_workflow_run_routes(
        app, lambda: db, lambda _: dict(current),
        lambda *_args, **_kwargs: None, lambda: "2026-12-07T02:00:00Z",
        advance_task=lambda *args: calls.append(args),
    )
    route = app.routes[("POST","/api/v1/projects/{project_id}/workflow-runs/{run_id}/advance")]
    try:
        route("p1","run1",{"expected_current_stage_key":"IMPLEMENT"},authorization="member")
    except HTTPException as exc:
        assert exc.status_code == 409
        assert exc.detail["decision"]["decision"] == "WAITING_FOR_HUMAN_ACCEPTANCE"
    else:
        raise AssertionError("pending artifacts must block advancement")
    assert calls == []


def test_workflow_advance_to_agent_plans_execution_claimable_by_worker():
    from app.workflow_agent_execution_store import (
        claim_execution_leases, ensure_workflow_agent_execution_schema,
    )

    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
    """)
    ensure_workflow_run_schema(lambda: db)
    ensure_workflow_agent_execution_schema(lambda: db)
    snapshot = [
        {"key":"REVIEW","name":"人工验收","node_config":{"node_type":"MANUAL"},"next_keys":["IMPLEMENT"]},
        {"key":"IMPLEMENT","name":"开发","node_config":{
            "node_type":"AGENT","agent_profile_key":"engineering.default",
            "timeout_seconds":600,"max_retries":2,"retry_delay_seconds":15,
        },"next_keys":["TEST"]},
        {"key":"TEST","name":"测试","node_config":{"node_type":"MANUAL"},"next_keys":[]},
    ]
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("run1","tenant-a","p1","task1","ACTIVE","REVIEW",json.dumps(snapshot),
         workflow_snapshot_digest(json.dumps(snapshot)),"2026-12-08T00:00:00Z","2026-12-08T00:00:00Z"))
    current = {"id":"member1","actor_type":"MEMBER","tenant_id":"tenant-a","role":"owner"}
    app = FakeApp()

    def advance_task(c, task_id, target, member_id, comment):
        c.execute("UPDATE workflow_runs SET current_stage_key=? WHERE id='run1'", (target,))
        return "transition-event-agent"

    register_workflow_run_routes(
        app, lambda: db, lambda _: dict(current),
        lambda *_args, **_kwargs: None, lambda: "2026-12-08T00:01:00Z",
        advance_task=advance_task,
    )
    route = app.routes[("POST","/api/v1/projects/{project_id}/workflow-runs/{run_id}/advance")]
    result = route("p1","run1",{"expected_current_stage_key":"REVIEW"},authorization="member")
    assert result["status"] == "ADVANCED"
    assert result["next_node_type"] == "AGENT"
    assert result["agent_execution"]["status"] == "PLANNED"
    assert result["agent_execution"]["created"] is True

    executions = db.execute(
        "SELECT * FROM workflow_agent_executions WHERE workflow_run_id='run1'"
    ).fetchall()
    assert len(executions) == 1
    assert executions[0]["profile_key"] == "engineering.default"
    assert executions[0]["timeout_seconds"] == 600
    assert executions[0]["max_retries"] == 2

    claimed = claim_execution_leases(
        db, worker_id="worker-a", limit=10, lease_seconds=60,
        timestamp="2026-12-08T00:02:00Z", lease_expires_at="2026-12-08T00:03:00Z",
    )
    assert len(claimed) == 1
    assert claimed[0]["id"] == result["agent_execution"]["id"]
    assert claimed[0]["profile_key"] == "engineering.default"
    assert claimed[0]["attempt_count"] == 1



def test_workflow_run_observability_reports_stage_sla_worker_outcomes_and_rework_read_only():
    from app.workflow_agent_execution_store import ensure_workflow_agent_execution_schema

    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
    """)
    ensure_workflow_run_schema(lambda: db)
    ensure_workflow_agent_execution_schema(lambda: db)
    snapshot = [
        {"key":"DESIGN","name":"设计","node_config":{"node_type":"MANUAL","timeout_seconds":60}},
        {"key":"BUILD","name":"开发","node_config":{"node_type":"AGENT","timeout_seconds":120}},
        {"key":"DONE","name":"完成","node_config":{"node_type":"SYSTEM"}},
    ]
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("run1","tenant-a","p1","task1","ACTIVE","BUILD",json.dumps(snapshot),
         workflow_snapshot_digest(json.dumps(snapshot)),"2026-12-08T00:00:00Z","2026-12-08T00:02:00Z"))
    for sequence, stage, stamp, event_type in (
        (1,"DESIGN","2026-12-08T00:00:00Z","RUN_STARTED"),
        (2,"BUILD","2026-12-08T00:02:00Z","STAGE_TRANSITIONED"),
    ):
        db.execute("""INSERT INTO workflow_run_events
            (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,
             to_stage_key,actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (f"event{sequence}","tenant-a","run1","p1","task1",event_type,
             None if sequence == 1 else "DESIGN",stage,"member1","MEMBER","",
             json.dumps(next(x for x in snapshot if x["key"] == stage)),stamp,sequence))

    base = ("tenant-a","p1","task1","run1","BUILD","engineering.default","member1")
    db.execute("""INSERT INTO workflow_agent_executions
        (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
         initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
         retry_delay_seconds,created_at,updated_at,worker_outcome,worker_started_at,
         worker_finished_at,retry_of_execution_id)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("exec1",*base,"idem1","FAILED",120,1,30,"2026-12-08T00:02:00Z",
         "2026-12-08T00:04:00Z","FAILED","2026-12-08T00:02:10Z",
         "2026-12-08T00:04:00Z","exec0"))
    db.execute("""INSERT INTO workflow_agent_execution_artifacts
        (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,title,uri,
         review_status,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        ("artifact1","tenant-a","exec1","p1","task1","report","REPORT","报告",
         "https://example.test/report","REJECTED","2026-12-08T00:04:00Z"))
    db.commit()

    current = {"actor_type":"MEMBER","tenant_id":"tenant-a","role":"member"}
    app = FakeApp()
    register_workflow_run_routes(
        app, lambda: db, lambda _: dict(current),
        lambda _c, project_id, _actor: None if project_id == "p1" else
            (_ for _ in ()).throw(HTTPException(404, "Project not found")),
        lambda: "2026-12-08T00:05:00Z",
    )
    route = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/observability")]
    result = route("p1",days=7,authorization="member")
    assert result["read_only"] is True
    assert result["summary"]["total_runs"] == 1
    assert result["summary"]["active_runs"] == 1
    assert result["summary"]["configured_sla_breaches"] == 2
    stages = {item["stage_key"]: item for item in result["stage_metrics"]}
    assert stages["DESIGN"]["average_duration_seconds"] == 120.0
    assert stages["DESIGN"]["sla_breaches"] == 1
    assert stages["BUILD"]["sla_overdue_active"] == 1
    assert stages["BUILD"]["sla_configured"] is True
    assert result["execution_metrics"]["reported"] == 1
    assert result["execution_metrics"]["failed"] == 1
    assert result["execution_metrics"]["rework_attempts"] == 1
    assert result["execution_metrics"]["rejected_artifacts"] == 1
    assert result["execution_metrics"]["success_rate"] == 0.0
    assert any("PLANNED" in note for note in result["metric_notes"])
    occurrences = result["runs"][0]["stage_occurrences"]
    assert [item["stage_key"] for item in occurrences] == ["DESIGN", "BUILD"]
    assert occurrences[0]["duration_seconds"] == 120.0
    assert occurrences[0]["sla_breached"] is True
    assert occurrences[0]["active"] is False
    assert occurrences[1]["duration_seconds"] == 180.0
    assert occurrences[1]["sla_breached"] is True
    assert occurrences[1]["active"] is True

    try:
        route("p1",days=14,authorization="member")
    except HTTPException as exc:
        assert exc.status_code == 422
    else:
        raise AssertionError("unsupported observability window must be rejected")
    current["tenant_id"] = "tenant-b"
    try:
        route("p1",days=7,authorization="member")
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("cross-tenant observability access must be rejected")


def test_workflow_run_quality_groups_snapshot_profiles_workers_and_human_reviews():
    from app.workflow_agent_execution_store import ensure_workflow_agent_execution_schema

    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
    """)
    ensure_workflow_run_schema(lambda: db)
    ensure_workflow_agent_execution_schema(lambda: db)
    snapshot = [
        {"key":"BUILD","name":"开发","node_config":{"node_type":"AGENT"}},
        {"key":"REVIEW","name":"人工审核","node_config":{"node_type":"MANUAL"}},
    ]
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         started_at,updated_at,completed_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("run1","tenant-a","p1","task1","COMPLETED","REVIEW",json.dumps(snapshot),
         "2026-12-08T00:00:00Z","2026-12-09T00:10:00Z","2026-12-09T00:10:00Z"))
    base = ("tenant-a","p1","task1","run1","BUILD","engineering.default","member1")
    rows = [
        ("exec-failed",*base,"idem-failed","FAILED",120,1,30,"2026-12-08T00:01:00Z",
         "2026-12-08T00:03:00Z","FAILED","worker-a","2026-12-08T00:01:00Z",
         "2026-12-08T00:03:00Z",None),
        ("exec-retry",*base,"idem-retry","FAILED",120,1,30,"2026-12-08T00:04:00Z",
         "2026-12-08T00:06:00Z","SUCCEEDED","worker-b","2026-12-08T00:04:00Z",
         "2026-12-08T00:06:00Z","exec-failed"),
        ("exec-planned",*base,"idem-planned","PLANNED",120,1,30,"2026-12-08T00:07:00Z",
         "2026-12-08T00:07:00Z",None,None,None,None,None),
    ]
    for item in rows:
        db.execute("""INSERT INTO workflow_agent_executions
            (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
             initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
             retry_delay_seconds,created_at,updated_at,worker_outcome,worker_id,
             worker_started_at,worker_finished_at,retry_of_execution_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", item)
    artifact_base = ("tenant-a","exec-failed","p1","task1")
    db.execute("""INSERT INTO workflow_agent_execution_artifacts
        (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,title,uri,
         review_status,review_comment,reviewed_at,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("artifact-rejected",*artifact_base,"report","REPORT","报告",
         "https://example.test/report","REJECTED","缺少异常场景说明","2026-12-08T00:04:00Z","2026-12-08T00:03:00Z"))
    db.execute("""INSERT INTO workflow_agent_execution_artifacts
        (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,title,uri,
         review_status,review_comment,reviewed_at,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("artifact-approved","tenant-a","exec-retry","p1","task1","report2","REPORT","修订报告",
         "https://example.test/report2","APPROVED","已补充","2026-12-08T00:07:00Z","2026-12-08T00:06:00Z"))
    db.commit()

    current = {"actor_type":"MEMBER","tenant_id":"tenant-a","role":"member"}
    app = FakeApp()
    register_workflow_run_routes(
        app, lambda: db, lambda _: dict(current),
        lambda _c, project_id, _actor: None if project_id == "p1" else
            (_ for _ in ()).throw(HTTPException(404, "Project not found")),
        lambda: "2026-12-09T00:00:00Z",
    )
    route = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/quality")]
    result = route("p1",days=7,authorization="member")

    assert result["read_only"] is True
    assert result["summary"]["total_runs"] == 1
    assert result["summary"]["reported_executions"] == 2
    assert result["summary"]["failed_executions"] == 1
    assert result["summary"]["rework_executions"] == 1
    assert result["summary"]["execution_failure_rate"] == 50.0
    assert result["summary"]["artifact_reviews"] == 2
    assert result["summary"]["artifact_rejection_rate"] == 50.0
    assert len(result["workflow_structures"]) == 1
    assert result["workflow_structures"][0]["runs"] == 1
    profile = result["agent_profiles"][0]
    assert profile["reported"] == 2
    assert profile["failed"] == 1
    assert profile["rework_attempts"] == 1
    workers = {item["key"]: item for item in result["workers"]}
    assert workers["worker-a"]["failed"] == 1
    assert workers["worker-b"]["succeeded"] == 1
    assert result["artifact_reviews"]["top_rejection_reasons"][0]["reason"] == "缺少异常场景说明"
    traceability = result["traceability"]
    assert traceability["execution_records_total"] == 3
    execution_records = {item["execution_id"]: item for item in traceability["execution_records"]}
    assert execution_records["exec-failed"]["is_actual_report"] is True
    assert execution_records["exec-retry"]["retry_of_execution_id"] == "exec-failed"
    assert execution_records["exec-planned"]["is_actual_report"] is False
    assert traceability["artifact_review_records_total"] == 2
    review_records = {item["artifact_id"]: item for item in traceability["artifact_review_records"]}
    assert review_records["artifact-rejected"]["review_comment"] == "缺少异常场景说明"
    assert review_records["artifact-rejected"]["execution_id"] == "exec-failed"
    assert review_records["artifact-approved"]["review_status"] == "APPROVED"
    assert traceability["execution_records_truncated"] is False
    assert traceability["artifact_review_records_truncated"] is False
    first_page = route("p1",days=7,execution_offset=0,artifact_review_offset=0,detail_limit=1,authorization="member")["traceability"]
    second_execution_page = route("p1",days=7,execution_offset=1,artifact_review_offset=0,detail_limit=1,authorization="member")["traceability"]
    final_execution_page = route("p1",days=7,execution_offset=2,artifact_review_offset=0,detail_limit=1,authorization="member")["traceability"]
    assert len(first_page["execution_records"]) == 1
    assert first_page["execution_records_has_more"] is True
    assert len(second_execution_page["execution_records"]) == 1
    assert second_execution_page["execution_records"][0]["execution_id"] != first_page["execution_records"][0]["execution_id"]
    assert final_execution_page["execution_records_has_more"] is False
    assert len(final_execution_page["execution_records"]) == 1
    first_review_page = route("p1",days=7,execution_offset=0,artifact_review_offset=0,detail_limit=1,authorization="member")["traceability"]
    second_review_page = route("p1",days=7,execution_offset=0,artifact_review_offset=1,detail_limit=1,authorization="member")["traceability"]
    assert first_review_page["artifact_review_records_has_more"] is True
    assert second_review_page["artifact_review_records_has_more"] is False
    assert first_review_page["artifact_review_records"][0]["artifact_id"] != second_review_page["artifact_review_records"][0]["artifact_id"]
    with pytest.raises(HTTPException):
        route("p1",days=7,execution_offset=-1,authorization="member")
    with pytest.raises(HTTPException):
        route("p1",days=7,detail_limit=101,authorization="member")
    assert all("PLANNED" not in note or "不统计" in note for note in result["metric_notes"])
    assert len(result["daily_trends"]) == 7
    trend = next(item for item in result["daily_trends"] if item["date"] == "2026-12-08")
    assert trend["runs_started"] == 1
    assert trend["runs_completed"] == 0
    assert trend["actual_executions"] == 2
    assert trend["failed_executions"] == 1
    assert trend["rework_executions"] == 1
    assert trend["execution_failure_rate"] == 50.0
    assert trend["artifact_reviews"] == 2
    assert trend["artifacts_rejected"] == 1
    assert trend["artifact_rejection_rate"] == 50.0
    completion_day = next(item for item in result["daily_trends"] if item["date"] == "2026-12-09")
    assert completion_day["runs_started"] == 0
    assert completion_day["runs_completed"] == 1
    assert completion_day["execution_failure_rate"] is None
    assert completion_day["artifact_rejection_rate"] is None

    current["tenant_id"] = "tenant-b"
    try:
        route("p1",days=7,authorization="other-tenant")
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("quality analytics must enforce tenant isolation")

    try:
        route("p1",days=14,authorization="member")
    except HTTPException as exc:
        assert exc.status_code == 422
    else:
        raise AssertionError("unsupported quality time window must be rejected")


def test_workflow_snapshot_digest_is_stable_and_detects_content_changes():
    from app.workflow_run_store import workflow_snapshot_digest
    first = '[{"key":"BUILD","name":"构建","order":1}]'
    reordered = '[ { "order": 1, "name": "构建", "key": "BUILD" } ]'
    changed = '[{"key":"BUILD","name":"发布","order":1}]'
    assert workflow_snapshot_digest(first) == workflow_snapshot_digest(reordered)
    assert workflow_snapshot_digest(first) != workflow_snapshot_digest(changed)


def test_workflow_run_detail_reports_snapshot_integrity_and_flags_tampering():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
    """)
    ensure_workflow_run_schema(lambda: db)
    from app.workflow_run_store import workflow_snapshot_digest
    snapshot = '[{"key":"BUILD","name":"构建"}]'
    digest = workflow_snapshot_digest(snapshot)
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("run1","tenant-a","p1","task1","ACTIVE","BUILD",snapshot,digest,
         "2026-12-10T00:00:00Z","2026-12-10T00:00:00Z"))
    app = FakeApp()
    register_workflow_run_routes(
        app, lambda: db,
        lambda _: {"actor_type":"MEMBER","tenant_id":"tenant-a","role":"member"},
        lambda *_args, **_kwargs: None,
        lambda: "2026-12-10T01:00:00Z",
    )
    detail = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}")]
    assert detail("p1","run1",authorization="member")["snapshot_integrity"]["status"] == "VALID"
    db.execute("UPDATE workflow_runs SET workflow_snapshot_json=? WHERE id='run1'",
               ('[{"key":"RELEASE","name":"发布"}]',))
    assert detail("p1","run1",authorization="member")["snapshot_integrity"]["status"] == "INVALID"

def test_workflow_run_restart_realigns_task_to_new_run_stage():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL,status TEXT NOT NULL,progress INTEGER NOT NULL,updated_at TEXT);
        CREATE TABLE events(
            id TEXT PRIMARY KEY,event_type TEXT NOT NULL,actor_member_id TEXT,task_id TEXT,
            payload TEXT NOT NULL,created_at TEXT NOT NULL,tenant_id TEXT NOT NULL DEFAULT 'tenant-default'
        );
        CREATE TABLE task_work_packages(
            id TEXT PRIMARY KEY,parent_task_id TEXT NOT NULL,child_task_id TEXT NOT NULL UNIQUE,
            project_id TEXT NOT NULL,tenant_id TEXT NOT NULL,assignee_member_id TEXT NOT NULL,
            agent_name TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'ACTIVE',
            created_at TEXT NOT NULL,updated_at TEXT NOT NULL
        );
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task','DONE',100,'2026-12-07T00:00:00Z');
    """)
    ensure_workflow_run_schema(lambda: db)
    snapshot = json.dumps([
        {"key":"PLAN","name":"计划","order":1},
        {"key":"DONE","name":"完成","order":2},
    ], ensure_ascii=False)
    digest = workflow_snapshot_digest(snapshot)
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at,completed_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        ("run0","tenant-a","p1","task1","COMPLETED","DONE",snapshot,digest,
         "2026-12-07T00:00:00Z","2026-12-07T01:00:00Z","2026-12-07T01:00:00Z"))
    db.commit()
    current={"id":"manager1","actor_type":"MEMBER","tenant_id":"tenant-a","role":"manager"}
    app=FakeApp()
    register_workflow_run_routes(
        app, lambda: db, lambda _: dict(current),
        lambda _c,_p,_a,write=False: None,
        lambda: "2026-12-07T02:00:00Z")
    restart=app.routes[("POST","/api/v1/projects/{project_id}/workflow-runs/{run_id}/restart")]
    result=restart("p1","run0",{"reason":"返工验证","idempotency_key":"restart-key-01"},authorization="manager")
    assert result["created"] is True
    task=db.execute("SELECT status,progress FROM tasks WHERE id='task1'").fetchone()
    assert task["status"]=="PLAN"
    assert task["progress"]==0
    event=db.execute("SELECT event_type,payload FROM events WHERE task_id='task1'").fetchone()
    assert event["event_type"]=="task.workflow.restarted"
    assert json.loads(event["payload"])["parent_workflow_run_id"]=="run0"




def test_workflow_run_lineage_is_tenant_scoped_and_tracks_multiple_restarts():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
    """)
    ensure_workflow_run_schema(lambda: db)
    snapshot = json.dumps([{"key":"PLAN","name":"计划","order":"bad"},{"key":"DONE","name":"完成","order":2}], ensure_ascii=False)
    digest = workflow_snapshot_digest(snapshot)
    for run_id,parent,status,started in [
        ("run0",None,"CANCELLED","2026-12-07T00:00:00Z"),
        ("run1","run0","CANCELLED","2026-12-07T01:00:00Z"),
        ("run2","run1","ACTIVE","2026-12-07T02:00:00Z"),
    ]:
        db.execute("""INSERT INTO workflow_runs
            (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
             workflow_snapshot_sha256,started_at,updated_at,parent_run_id,restart_reason)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id,"tenant-a","p1","task1",status,"PLAN",snapshot,digest,started,started,parent,
             "人工重新执行" if parent else None))
    db.commit()
    current={"id":"manager1","actor_type":"MEMBER","tenant_id":"tenant-a","role":"manager"}
    app=FakeApp()
    def access(_c, project_id, _actor, write=False):
        if project_id!="p1": raise HTTPException(404,"Project not found")
    register_workflow_run_routes(app, lambda: db, lambda _: dict(current), access,
                                 lambda: "2026-12-07T03:00:00Z")
    lineage=app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}/lineage")]
    result=lineage("p1","run2",authorization="manager")
    assert [item["id"] for item in result["ancestors"]]==["run0","run1","run2"]
    assert result["children"]==[]
    detail=app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}")]
    assert [item["id"] for item in detail("p1","run0",authorization="manager")["child_runs"]]==["run1"]
    current["tenant_id"]="tenant-b"
    with pytest.raises(HTTPException) as exc:
        lineage("p1","run2",authorization="other")
    assert exc.value.status_code==404


def test_workflow_run_sdlc_trace_links_requirement_work_package_execution_and_reviews():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL,description TEXT NOT NULL DEFAULT '');
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'READY',progress INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE task_work_packages(id TEXT PRIMARY KEY,parent_task_id TEXT NOT NULL,child_task_id TEXT NOT NULL,
            project_id TEXT NOT NULL,tenant_id TEXT NOT NULL,status TEXT NOT NULL,assignee_member_id TEXT,
            agent_name TEXT,correlation_id TEXT,sla_due_at TEXT,created_at TEXT NOT NULL);
        CREATE TABLE workflow_agent_executions(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,
            task_id TEXT NOT NULL,workflow_run_id TEXT NOT NULL,stage_key TEXT NOT NULL,profile_key TEXT,
            status TEXT NOT NULL,worker_outcome TEXT,worker_id TEXT,attempt_count INTEGER,max_retries INTEGER,
            retry_of_execution_id TEXT,superseded_by_execution_id TEXT,created_at TEXT NOT NULL,
            worker_started_at TEXT,worker_finished_at TEXT);
        CREATE TABLE workflow_agent_execution_artifacts(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,
            execution_id TEXT NOT NULL,artifact_key TEXT,title TEXT,review_status TEXT NOT NULL,
            review_comment TEXT,reviewed_by_member_id TEXT,reviewed_at TEXT,created_at TEXT NOT NULL);
        CREATE TABLE artifacts(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,task_id TEXT NOT NULL,
            artifact_type TEXT,uri TEXT,commit_sha TEXT,metadata TEXT NOT NULL DEFAULT '{}',created_at TEXT NOT NULL);
        CREATE TABLE artifact_versions(id TEXT PRIMARY KEY,artifact_id TEXT NOT NULL,task_id TEXT NOT NULL,
            work_package_id TEXT,version_number INTEGER,review_status TEXT,review_comment TEXT,
            reviewed_by_member_id TEXT,reviewed_at TEXT,actor_type TEXT,actor_member_id TEXT,agent_id TEXT);
        CREATE TABLE events(id TEXT PRIMARY KEY,event_type TEXT,actor_member_id TEXT,task_id TEXT,
            payload TEXT,created_at TEXT,tenant_id TEXT);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','需求标题','需求背景');
        INSERT INTO tasks VALUES('task1','req1','父任务','任务说明','IN_PROGRESS',50);
        INSERT INTO tasks VALUES('child1','req1','子任务','工作包任务','DONE',100);
        INSERT INTO task_work_packages VALUES('wp1','task1','child1','p1','tenant-a','ACTIVE',
            'member2','Agent A','corr1',NULL,'2026-12-07T01:00:00Z');
    """)
    ensure_workflow_run_schema(lambda: db)
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("run1","tenant-a","p1","task1","ACTIVE","BUILD","[]",
         workflow_snapshot_digest("[]"),"2026-12-07T00:00:00Z","2026-12-07T01:00:00Z"))
    db.execute("""INSERT INTO workflow_agent_executions
        (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,status,
         worker_outcome,worker_id,attempt_count,max_retries,retry_of_execution_id,
         superseded_by_execution_id,created_at,worker_started_at,worker_finished_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("exec1","tenant-a","p1","task1","run1","BUILD","developer","SUCCEEDED",
         "SUCCEEDED","worker1",1,2,None,None,"2026-12-07T01:00:00Z",
         "2026-12-07T01:01:00Z","2026-12-07T01:05:00Z"))
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at,parent_run_id,restart_reason)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("run2","tenant-a","p1","task1","COMPLETED","REVIEW","[]",
         workflow_snapshot_digest("[]"),"2026-12-08T00:00:00Z","2026-12-08T01:00:00Z",
         "run1","重新验收"))
    db.execute("""INSERT INTO workflow_agent_executions
        (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,status,
         worker_outcome,worker_id,attempt_count,max_retries,retry_of_execution_id,
         superseded_by_execution_id,created_at,worker_started_at,worker_finished_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("exec2","tenant-a","p1","task1","run2","BUILD","developer","SUCCEEDED",
         "SUCCEEDED","worker1",1,2,"exec1",None,"2026-12-08T01:00:00Z",
         "2026-12-08T01:01:00Z","2026-12-08T01:05:00Z"))
    db.execute("""INSERT INTO workflow_agent_execution_artifacts
        (id,tenant_id,execution_id,artifact_key,title,review_status,review_comment,
         reviewed_by_member_id,reviewed_at,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("ea1","tenant-a","exec1","source","源码交付","APPROVED","验收通过",
         "reviewer1","2026-12-07T01:06:00Z","2026-12-07T01:05:00Z"))
    db.execute("""INSERT INTO artifacts(id,tenant_id,task_id,artifact_type,uri,commit_sha,metadata,created_at)
        VALUES(?,?,?,?,?,?,?,?)""",
        ("artifact1","tenant-a","task1","SOURCE","https://example.test/repo","abc123",
         json.dumps({"repository_url":"https://git.example.test/team/repo",
                     "branch":"main","merge_request_url":"https://git.example.test/team/repo/merge_requests/7",
                     "pipeline_url":"https://ci.example.test/pipelines/88","pipeline_status":"success",
                     "test_report_url":"https://ci.example.test/reports/88"}),"2026-12-07T01:05:00Z"))
    db.execute("""INSERT INTO artifact_versions
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("av1","artifact1","task1","wp1",1,"APPROVED","通过","reviewer1",
         "2026-12-07T01:06:00Z","AGENT",None,"agent1"))
    db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)",
        ("evt1","artifact.submitted","member1","task1",'{"artifact_id":"artifact1"}',
         "2026-12-07T01:05:00Z","tenant-a"))
    current={"actor_type":"MEMBER","tenant_id":"tenant-a","role":"member"}
    app=FakeApp()
    def access(_c,project_id,_actor):
        if project_id!="p1": raise HTTPException(404,"Project not found")
    register_workflow_run_routes(app,lambda:db,lambda _:dict(current),access,
                                 lambda:"2026-12-07T02:00:00Z")
    trace=app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}/trace")]
    reverse_trace=app.routes[("GET","/api/v1/projects/{project_id}/artifacts/{artifact_id}/trace")]
    result=trace("p1","run1",authorization="member")
    assert result["requirement"]["id"]=="req1"
    assert result["task"]["id"]=="task1"
    assert result["work_packages"][0]["id"]=="wp1"
    assert result["executions"][0]["id"]=="exec1"
    assert [item["id"] for item in result["lineage_runs"]]==["run1","run2"]
    assert {item["workflow_run_id"] for item in result["executions"]}=={"run1","run2"}
    assert result["executions"][1]["retry_of_execution_id"]=="exec1"
    assert {item["id"] for item in result["tasks"]}=={"task1","child1"}
    assert result["work_packages"][0]["child_task_id"]=="child1"
    assert result["executions"][0]["artifacts"][0]["reviewed_by_member_id"]=="reviewer1"
    assert result["artifacts"][0]["artifact_version_id"]=="av1"
    assert result["artifacts"][0]["engineering_evidence"]["commit_sha"]=="abc123"
    assert result["artifacts"][0]["engineering_evidence"]["submitted_evidence"]["pipeline_status"]=="success"
    reverse=reverse_trace("p1","artifact1",authorization="member")
    assert reverse["artifact"]["id"]=="artifact1"
    assert reverse["requirement"]["id"]=="req1"
# Artifact belongs to the Task, so reverse trace includes all runs for that Task.
    assert reverse["workflow_run_ids"]==["run1","run2"]
    assert [item["workflow_run"]["id"] for item in reverse["workflow_traces"]]==["run1","run2"]
    assert result["task_events"][0]["payload"]["artifact_id"]=="artifact1"
    current["tenant_id"]="tenant-b"
    with pytest.raises(HTTPException) as exc:
        trace("p1","run1",authorization="other")
    assert exc.value.status_code==404
    with pytest.raises(HTTPException) as artifact_exc:
        reverse_trace("p1","artifact1",authorization="other")
    assert artifact_exc.value.status_code==404


def test_workflow_manual_stage_can_be_explicitly_advanced_by_manager():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
    """)
    ensure_workflow_run_schema(lambda: db)
    from app.workflow_agent_execution_store import ensure_workflow_agent_execution_schema
    ensure_workflow_agent_execution_schema(lambda: db)
    snapshot = [
        {"key":"REVIEW","name":"人工审核","node_config":{"node_type":"MANUAL"},"next_keys":["DONE"]},
        {"key":"DONE","name":"完成","node_config":{"node_type":"SYSTEM"},"next_keys":[]},
    ]
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("run-manual","tenant-a","p1","task1","ACTIVE","REVIEW",json.dumps(snapshot),
         workflow_snapshot_digest(json.dumps(snapshot)),"2026-12-10T00:00:00Z","2026-12-10T00:00:00Z"))
    current = {"actor_type":"MEMBER","tenant_id":"tenant-a","role":"manager","id":"manager1"}
    calls = []

    def advance_task(c, task_id, target, member_id, comment):
        calls.append((task_id,target,member_id,comment))
        c.execute("UPDATE workflow_runs SET current_stage_key=? WHERE id='run-manual'",(target,))
        c.execute("""INSERT INTO workflow_run_events
            (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,
             to_stage_key,actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("wfre-manual","tenant-a","run-manual","p1","task1","STAGE_TRANSITIONED",
             "REVIEW",target,member_id,"MEMBER",comment,"{}","2026-12-10T01:00:00Z",1))
        return "transition-manual"

    app = FakeApp()
    register_workflow_run_routes(
        app, lambda: db, lambda _: dict(current),
        lambda *_args, **_kwargs: None, lambda: "2026-12-10T01:00:00Z",
        advance_task=advance_task,
    )
    decision_route = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}/orchestration")]
    advance_route = app.routes[("POST","/api/v1/projects/{project_id}/workflow-runs/{run_id}/advance")]
    decision = decision_route("p1","run-manual",authorization="manager")
    assert decision["decision"] == "WAITING_FOR_HUMAN"
    assert decision["current_node_type"] == "MANUAL"
    assert decision["next_stage_key"] == "DONE"

    result = advance_route("p1","run-manual",{"expected_current_stage_key":"REVIEW"},authorization="manager")
    assert result["status"] == "ADVANCED"
    assert result["to_stage_key"] == "DONE"
    assert calls[0][3] == "人工确认推进：REVIEW → DONE"
    audit = json.loads(db.execute(
        "SELECT stage_snapshot_json FROM workflow_run_events WHERE id='wfre-manual'"
    ).fetchone()["stage_snapshot_json"])["acceptance_audit"]
    assert audit["stage_decision"] == "WAITING_FOR_HUMAN"
    assert audit["actor_member_id"] == "manager1"
    assert audit["from_stage_key"] == "REVIEW"
    assert audit["to_stage_key"] == "DONE"


def test_rejected_artifact_can_advance_to_configured_rework_agent_stage():
    from app.workflow_agent_execution_store import ensure_workflow_agent_execution_schema

    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT NOT NULL,title TEXT NOT NULL);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,requirement_id TEXT NOT NULL,title TEXT NOT NULL);
        INSERT INTO projects VALUES('p1','tenant-a');
        INSERT INTO requirements VALUES('req1','p1','Requirement');
        INSERT INTO tasks VALUES('task1','req1','Task');
    """)
    ensure_workflow_run_schema(lambda: db)
    ensure_workflow_agent_execution_schema(lambda: db)
    snapshot = [
        {"key":"IMPLEMENT","name":"开发","node_config":{
            "node_type":"AGENT","branch_rules":[
                {"to":"REVIEW","when":{"field":"stage_acceptance.all_accepted","value":True}},
                {"to":"REWORK","default":True},
            ]},"next_keys":["REVIEW","REWORK"]},
        {"key":"REVIEW","name":"人工验收","node_config":{"node_type":"MANUAL"},"next_keys":["DONE"]},
        {"key":"REWORK","name":"返工开发","node_config":{
            "node_type":"AGENT","agent_profile_key":"engineering.default"},"next_keys":["REVIEW"]},
        {"key":"DONE","name":"完成","node_config":{"node_type":"SYSTEM"},"next_keys":[]},
    ]
    snapshot_json = json.dumps(snapshot)
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
         workflow_snapshot_sha256,started_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        ("run-rework","tenant-a","p1","task1","ACTIVE","IMPLEMENT",snapshot_json,
         workflow_snapshot_digest(snapshot_json),"2026-12-10T00:00:00Z","2026-12-10T00:00:00Z"))
    db.execute("""INSERT INTO workflow_agent_executions
        (id,tenant_id,project_id,task_id,workflow_run_id,stage_key,profile_key,
         initiated_by_member_id,idempotency_key,status,timeout_seconds,max_retries,
         retry_delay_seconds,worker_outcome,superseded_by_execution_id,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("exec-rejected","tenant-a","p1","task1","run-rework","IMPLEMENT","engineering.default",
         "manager1","idem-rejected","DRY_RUN",1800,0,0,"SUCCEEDED",None,
         "2026-12-10T00:01:00Z","2026-12-10T00:01:00Z"))
    db.execute("""INSERT INTO workflow_agent_execution_artifacts
        (id,tenant_id,execution_id,project_id,task_id,artifact_key,artifact_type,title,uri,
         review_status,review_comment,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("artifact-rejected","tenant-a","exec-rejected","p1","task1","report","REPORT","测试报告",
         "https://example.test/report","REJECTED","缺少异常场景测试","2026-12-10T00:02:00Z"))
    current = {"actor_type":"MEMBER","tenant_id":"tenant-a","role":"manager","id":"manager1"}
    calls = []

    def advance_task(c, task_id, target, member_id, comment):
        calls.append((task_id,target,member_id,comment))
        c.execute("UPDATE workflow_runs SET current_stage_key=? WHERE id='run-rework'",(target,))
        c.execute("""INSERT INTO workflow_run_events
            (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,
             to_stage_key,actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
            ("wfre-rework","tenant-a","run-rework","p1","task1","STAGE_TRANSITIONED",
             "IMPLEMENT",target,member_id,"MEMBER",comment,"{}","2026-12-10T00:03:00Z"))
        return "transition-rework"

    app = FakeApp()
    register_workflow_run_routes(
        app, lambda: db, lambda _: dict(current),
        lambda *_args, **_kwargs: None, lambda: "2026-12-10T00:03:00Z",
        advance_task=advance_task,
    )
    decision_route = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}/orchestration")]
    advance_route = app.routes[("POST","/api/v1/projects/{project_id}/workflow-runs/{run_id}/advance")]
    decision = decision_route("p1","run-rework",authorization="manager")
    assert decision["decision"] == "REWORK_REQUIRED"
    assert decision["next_stage_key"] == "REWORK"

    result = advance_route("p1","run-rework",{"expected_current_stage_key":"IMPLEMENT"},authorization="manager")
    assert result["status"] == "ADVANCED"
    assert result["to_stage_key"] == "REWORK"
    assert result["agent_execution"]["profile_key"] == "engineering.default"
    assert result["agent_execution"]["retry_of_execution_id"] == "exec-rejected"
    assert result["agent_executions"][0]["retry_of_execution_id"] == "exec-rejected"
    rework = db.execute(
        "SELECT stage_key,retry_of_execution_id,superseded_by_execution_id FROM workflow_agent_executions WHERE retry_of_execution_id='exec-rejected'"
    ).fetchone()
    assert rework["stage_key"] == "REWORK"
    assert rework["retry_of_execution_id"] == "exec-rejected"
    assert rework["superseded_by_execution_id"] is None
    original = db.execute(
        "SELECT superseded_by_execution_id FROM workflow_agent_executions WHERE id='exec-rejected'"
    ).fetchone()
    assert original["superseded_by_execution_id"] == result["agent_execution"]["id"]
    assert calls[0][3] == "Orchestrator 推进：IMPLEMENT → REWORK"
    audit = json.loads(db.execute(
        "SELECT stage_snapshot_json FROM workflow_run_events WHERE id='wfre-rework'"
    ).fetchone()["stage_snapshot_json"])["acceptance_audit"]
    assert audit["stage_decision"] == "REWORK_REQUIRED"
    assert audit["actor_member_id"] == "manager1"
    assert audit["from_stage_key"] == "IMPLEMENT"
    assert audit["to_stage_key"] == "REWORK"
