import json
import sqlite3

from fastapi import HTTPException

from app.workflow_run_api import register_workflow_run_routes
from app.workflow_run_store import ensure_workflow_run_schema


class FakeApp:
    def __init__(self):
        self.routes = {}

    def get(self, path, **kwargs):
        return lambda fn: self.routes.setdefault(("GET", path), fn) or fn


def test_workflow_run_list_and_event_history_are_paginated_and_tenant_scoped():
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

    register_workflow_run_routes(app, lambda: db, actor, require_project_access)
    list_runs = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs")]
    detail = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}")]
    list_events = app.routes[("GET","/api/v1/projects/{project_id}/workflow-runs/{run_id}/events")]

    first_page = list_runs("p1", limit=50, offset=0, authorization="member")
    second_page = list_runs("p1", limit=50, offset=50, authorization="member")
    assert first_page["total"] == 1
    assert first_page["has_more"] is False
    assert second_page["items"] == []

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
