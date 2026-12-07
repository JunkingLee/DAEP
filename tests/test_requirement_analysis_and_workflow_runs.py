import json
import sqlite3

import pytest
from fastapi import HTTPException

from app.requirement_analysis_api import (
    RequirementAnalysisIn,
    RequirementAnalysisReviewIn,
    ensure_requirement_analysis_schema,
    register_requirement_analysis_routes,
)
from app.workflow_run_store import ensure_workflow_run_schema, record_workflow_transition, start_workflow_run


class FakeApp:
    def __init__(self):
        self.routes = {}
    def get(self, path, **kwargs):
        return lambda fn: self.routes.setdefault(("GET", path), fn) or fn
    def post(self, path, **kwargs):
        return lambda fn: self.routes.setdefault(("POST", path), fn) or fn


def test_workflow_run_persists_stage_snapshot_and_rework_history():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    ensure_workflow_run_schema(lambda: db)
    stages = [
        {"key":"OPEN","name":"需求待办","order":1},
        {"key":"IMPLEMENT","name":"研发实施","order":2},
        {"key":"TEST","name":"测试验证","order":3},
        {"key":"DONE","name":"完成","order":4},
    ]
    first = record_workflow_transition(
        db, tenant_id="tenant-a", project_id="p1", task_id="t1",
        from_stage="OPEN", to_stage="IMPLEMENT", actor_member_id="m1",
        actor_type="MEMBER", comment="开始研发", stages=stages,
        stamp="2026-12-07T10:00:00+00:00",
    )
    second = record_workflow_transition(
        db, tenant_id="tenant-a", project_id="p1", task_id="t1",
        from_stage="IMPLEMENT", to_stage="TEST", actor_member_id="m2",
        actor_type="MEMBER", comment="提交测试", stages=stages,
        stamp="2026-12-07T10:00:00+00:00",
    )
    third = record_workflow_transition(
        db, tenant_id="tenant-a", project_id="p1", task_id="t1",
        from_stage="TEST", to_stage="IMPLEMENT", actor_member_id="m2",
        actor_type="MEMBER", comment="测试失败，回退修复", stages=stages,
        stamp="2026-12-07T10:00:00+00:00",
    )
    assert first == second == third
    run = db.execute("SELECT * FROM workflow_runs WHERE id=?", (first,)).fetchone()
    assert run["current_stage_key"] == "IMPLEMENT"
    assert run["status"] == "ACTIVE"
    events = db.execute(
        "SELECT * FROM workflow_run_events WHERE workflow_run_id=? ORDER BY sequence_no,id",
        (first,),
    ).fetchall()
    assert [x["event_type"] for x in events] == [
        "RUN_BASELINED", "STAGE_TRANSITIONED", "STAGE_TRANSITIONED", "STAGE_TRANSITIONED"
    ]
    assert [x["sequence_no"] for x in events] == [1, 2, 3, 4]
    assert events[-1]["from_stage_key"] == "TEST"
    assert events[-1]["to_stage_key"] == "IMPLEMENT"
    assert json.loads(events[-1]["stage_snapshot_json"])["name"] == "研发实施"


def _analysis_api():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,tenant_id TEXT,status TEXT);
        CREATE TABLE project_members(project_id TEXT,member_id TEXT,role TEXT,work_function TEXT);
        CREATE TABLE requirements(id TEXT PRIMARY KEY,project_id TEXT,title TEXT,description TEXT,
            acceptance_criteria TEXT,status TEXT,created_at TEXT);
        CREATE TABLE agent_project_bindings(agent_id TEXT,project_id TEXT,tenant_id TEXT,status TEXT);
        INSERT INTO projects VALUES('p1','tenant-a','ACTIVE');
        INSERT INTO project_members VALUES('p1','reviewer-1','reviewer','product');
        INSERT INTO agent_project_bindings VALUES('agent-1','p1','tenant-a','ACTIVE');
    """)
    ensure_requirement_analysis_schema(lambda: db)
    current = {"id":"agent-owner","tenant_id":"tenant-a","role":"developer",
               "actor_type":"AGENT","agent_id":"agent-1"}
    app = FakeApp()
    def actor(_authorization):
        return dict(current)
    def access(c,pid,a):
        row=c.execute("SELECT tenant_id FROM projects WHERE id=?",(pid,)).fetchone()
        if not row or row["tenant_id"] != a["tenant_id"]:
            raise HTTPException(404,"Project not found")
    events=[]
    def event(c,*args,**kwargs):
        events.append((args,kwargs))
        return "event-1"
    register_requirement_analysis_routes(app,lambda:db,actor,access,event,
                                         lambda:"2026-12-07T12:00:00+00:00")
    return db,current,app.routes


def test_agent_analysis_requires_binding_and_human_approval_creates_once():
    db,current,routes=_analysis_api()
    create=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses")]
    review=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses/{analysis_id}/review")]
    payload=RequirementAnalysisIn(
        title="统一订单查询",description="为运营提供统一订单检索能力",
        acceptance_criteria=["支持按订单号查询","支持状态筛选"],
        business_context="多个业务系统需要统一查询入口",
        scenarios=["运营查询异常订单"],scope=["订单查询 API"],risks=["历史数据兼容"],
    )
    created=create("p1",payload,authorization="Bearer agent")
    assert created["status"]=="SUBMITTED"
    analysis_id=created["id"]
    assert db.execute("SELECT author_type,author_agent_id FROM requirement_analyses WHERE id=?",
                      (analysis_id,)).fetchone()["author_agent_id"]=="agent-1"

    with pytest.raises(HTTPException) as agent_review:
        review("p1",analysis_id,RequirementAnalysisReviewIn(decision="APPROVE"),
               authorization="Bearer agent")
    assert agent_review.value.status_code==403

    current.update({"id":"reviewer-1","actor_type":"MEMBER","agent_id":None,"role":"reviewer"})
    approved=review("p1",analysis_id,RequirementAnalysisReviewIn(
        decision="APPROVE",comment="验收标准清晰，同意进入需求池"),
        authorization="Bearer reviewer")
    assert approved["status"]=="CONVERTED"
    assert approved["creation_mode"]=="SYSTEM"
    req=db.execute("SELECT * FROM requirements WHERE id=?",(approved["requirement_id"],)).fetchone()
    assert req["title"]=="统一订单查询"
    assert json.loads(req["acceptance_criteria"])==["支持按订单号查询","支持状态筛选"]
    link=db.execute("SELECT * FROM requirement_analysis_links WHERE analysis_id=?",
                    (analysis_id,)).fetchone()
    assert link["requirement_id"]==approved["requirement_id"]
    with pytest.raises(HTTPException) as duplicate:
        review("p1",analysis_id,RequirementAnalysisReviewIn(decision="APPROVE"),
               authorization="Bearer reviewer")
    assert duplicate.value.status_code==409
    assert db.execute("SELECT COUNT(*) AS n FROM requirements").fetchone()["n"]==1


def test_agent_cannot_submit_analysis_without_project_binding():
    db,current,routes=_analysis_api()
    db.execute("DELETE FROM agent_project_bindings")
    create=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses")]
    payload=RequirementAnalysisIn(title="A",description="B")
    with pytest.raises(HTTPException) as denied:
        create("p1",payload,authorization="Bearer agent")
    assert denied.value.status_code==403



def test_new_task_run_starts_at_creation_and_transition_uses_configured_initial_stage():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    ensure_workflow_run_schema(lambda: db)
    stages = [
        {"key":"OPEN","name":"需求待办","order":1},
        {"key":"IMPLEMENT","name":"研发实施","order":2},
        {"key":"DONE","name":"完成","order":3},
    ]
    first = start_workflow_run(
        db,tenant_id="tenant-a",project_id="p1",task_id="t-new",
        actor_member_id="member-a",actor_type="MEMBER",stages=stages,
        stamp="2026-12-07T09:00:00+00:00")
    replay = start_workflow_run(
        db,tenant_id="tenant-a",project_id="p1",task_id="t-new",
        actor_member_id="member-a",actor_type="MEMBER",stages=stages,
        stamp="2026-12-07T09:01:00+00:00")
    assert replay == first
    run = db.execute("SELECT * FROM workflow_runs WHERE id=?",(first,)).fetchone()
    assert run["current_stage_key"] == "OPEN"
    assert run["started_at"] == "2026-12-07T09:00:00+00:00"
    record_workflow_transition(
        db,tenant_id="tenant-a",project_id="p1",task_id="t-new",
        from_stage="READY",to_stage="IMPLEMENT",actor_member_id="member-a",
        actor_type="MEMBER",comment="",stages=stages,
        stamp="2026-12-07T10:00:00+00:00")
    transition = db.execute(
        "SELECT * FROM workflow_run_events WHERE workflow_run_id=? AND event_type='STAGE_TRANSITIONED'",
        (first,)).fetchone()
    assert transition["from_stage_key"] == "OPEN"
    assert transition["to_stage_key"] == "IMPLEMENT"



def test_changes_requested_analysis_version_cannot_be_reapproved_without_resubmission():
    db,current,routes=_analysis_api()
    create=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses")]
    review=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses/{analysis_id}/review")]
    created=create("p1",RequirementAnalysisIn(title="需要补充的需求",description="分析尚不完整"),
                   authorization="Bearer agent")
    current.update({"id":"reviewer-1","actor_type":"MEMBER","agent_id":None,"role":"reviewer"})
    returned=review("p1",created["id"],RequirementAnalysisReviewIn(
        decision="CHANGES_REQUESTED",comment="请补充异常场景"),
        authorization="Bearer reviewer")
    assert returned["status"]=="CHANGES_REQUESTED"
    with pytest.raises(HTTPException) as repeated:
        review("p1",created["id"],RequirementAnalysisReviewIn(decision="APPROVE"),
               authorization="Bearer reviewer")
    assert repeated.value.status_code==409


def test_requirement_analysis_list_qualifies_join_filters_and_returns_formal_link():
    db,current,routes=_analysis_api()
    create=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses")]
    list_items=routes[("GET","/api/v1/projects/{project_id}/requirement-analyses")]
    created=create("p1",RequirementAnalysisIn(title="列表查询验证",description="验证需求分析列表"),
                   authorization="Bearer agent")
    current.update({"id":"reviewer-1","actor_type":"MEMBER","agent_id":None,"role":"reviewer"})
    review=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses/{analysis_id}/review")]
    review("p1",created["id"],RequirementAnalysisReviewIn(decision="APPROVE"),
           authorization="Bearer reviewer")
    result=list_items("p1",status="CONVERTED",limit=20,offset=0,authorization="Bearer reviewer")
    assert result["total"]==1
    assert result["items"][0]["id"]==created["id"]
    assert result["items"][0]["requirement_id"]
    assert result["items"][0]["status"]=="CONVERTED"



def test_requirement_analysis_revisions_form_a_single_auditable_lineage():
    db,current,routes=_analysis_api()
    create=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses")]
    review=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses/{analysis_id}/review")]
    first=create("p1",RequirementAnalysisIn(title="订单查询",description="初版分析"),
                 authorization="Bearer agent")
    current.update({"id":"reviewer-1","actor_type":"MEMBER","agent_id":None,"role":"reviewer"})
    review("p1",first["id"],RequirementAnalysisReviewIn(
        decision="CHANGES_REQUESTED",comment="补充权限和异常场景"),
        authorization="Bearer reviewer")
    current.update({"id":"agent-owner","actor_type":"AGENT","agent_id":"agent-1"})
    second=create("p1",RequirementAnalysisIn(
        title="订单查询",description="补充权限和异常场景后的分析",
        supersedes_analysis_id=first["id"],acceptance_criteria=["权限隔离","异常可追踪"]),
        authorization="Bearer agent")
    assert second["version"]==2
    assert second["root_analysis_id"]==first["id"]
    assert second["supersedes_analysis_id"]==first["id"]
    row=db.execute("SELECT * FROM requirement_analyses WHERE id=?",(second["id"],)).fetchone()
    assert row["version"]==2
    assert row["root_analysis_id"]==first["id"]
    current.update({"id":"reviewer-1","actor_type":"MEMBER","agent_id":None,"role":"reviewer"})
    approved=review("p1",second["id"],RequirementAnalysisReviewIn(decision="APPROVE"),
                    authorization="Bearer reviewer")
    assert approved["status"]=="CONVERTED"
    assert db.execute("SELECT analysis_version FROM requirement_analysis_links WHERE analysis_id=?",
                      (second["id"],)).fetchone()["analysis_version"]==2
    detail=routes[("GET","/api/v1/projects/{project_id}/requirement-analyses/{analysis_id}")](
        "p1",second["id"],authorization="Bearer reviewer")
    assert detail["version"]==2
    assert detail["root_analysis_id"]==first["id"]
    assert detail["supersedes_analysis_id"]==first["id"]
    assert detail["reviews"][0]["analysis_version"]==2


def test_requirement_analysis_revision_requires_changes_requested_parent_and_is_single_successor():
    db,current,routes=_analysis_api()
    create=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses")]
    first=create("p1",RequirementAnalysisIn(title="需求",description="分析"),authorization="Bearer agent")
    with pytest.raises(HTTPException) as invalid_parent:
        create("p1",RequirementAnalysisIn(title="需求",description="修改",supersedes_analysis_id=first["id"]),
               authorization="Bearer agent")
    assert invalid_parent.value.status_code==409
    current.update({"id":"reviewer-1","actor_type":"MEMBER","agent_id":None,"role":"reviewer"})
    review=routes[("POST","/api/v1/projects/{project_id}/requirement-analyses/{analysis_id}/review")]
    review("p1",first["id"],RequirementAnalysisReviewIn(decision="CHANGES_REQUESTED"),
           authorization="Bearer reviewer")
    current.update({"id":"agent-owner","actor_type":"AGENT","agent_id":"agent-1"})
    second=create("p1",RequirementAnalysisIn(title="需求",description="修改1",supersedes_analysis_id=first["id"]),
                  authorization="Bearer agent")
    with pytest.raises(HTTPException) as duplicate_successor:
        create("p1",RequirementAnalysisIn(title="需求",description="修改2",supersedes_analysis_id=first["id"]),
               authorization="Bearer agent")
    assert duplicate_successor.value.status_code==409
    assert second["version"]==2



def test_workflow_run_closes_on_cancel_and_reopen_starts_a_new_run_without_losing_history():
    db=sqlite3.connect(":memory:")
    db.row_factory=sqlite3.Row
    ensure_workflow_run_schema(lambda:db)
    stages=[{"key":"OPEN","name":"待开始","order":1},
            {"key":"IMPLEMENT","name":"研发","order":2},
            {"key":"DONE","name":"完成","order":3},
            {"key":"CANCELLED","name":"已取消","order":4}]
    first=start_workflow_run(db,tenant_id="tenant-a",project_id="p1",task_id="t-reopen",
        actor_member_id="m1",actor_type="MEMBER",stages=stages,stamp="2026-12-07T09:00:00Z")
    record_workflow_transition(db,tenant_id="tenant-a",project_id="p1",task_id="t-reopen",
        from_stage="OPEN",to_stage="CANCELLED",actor_member_id="m1",actor_type="MEMBER",
        comment="取消任务",stages=stages,stamp="2026-12-07T10:00:00Z")
    closed=db.execute("SELECT status,completed_at FROM workflow_runs WHERE id=?",(first,)).fetchone()
    assert closed["status"]=="CANCELLED"
    assert closed["completed_at"]=="2026-12-07T10:00:00Z"
    second=record_workflow_transition(db,tenant_id="tenant-a",project_id="p1",task_id="t-reopen",
        from_stage="CANCELLED",to_stage="OPEN",actor_member_id="m2",actor_type="MEMBER",
        comment="重新开启",stages=stages,stamp="2026-12-07T11:00:00Z")
    assert second!=first
    runs=db.execute("SELECT id,status,current_stage_key FROM workflow_runs WHERE task_id=? ORDER BY started_at,id",
                    ("t-reopen",)).fetchall()
    assert [(x["id"],x["status"],x["current_stage_key"]) for x in runs]==[
        (first,"CANCELLED","CANCELLED"),(second,"ACTIVE","OPEN")]
    old_events=db.execute("SELECT COUNT(*) AS n FROM workflow_run_events WHERE workflow_run_id=?",(first,)).fetchone()["n"]
    new_events=db.execute("SELECT event_type FROM workflow_run_events WHERE workflow_run_id=? ORDER BY rowid",(second,)).fetchall()
    assert old_events==2
    assert [x["event_type"] for x in new_events]==["RUN_BASELINED","STAGE_TRANSITIONED"]
    assert [x["sequence_no"] for x in db.execute("SELECT sequence_no FROM workflow_run_events WHERE workflow_run_id=? ORDER BY sequence_no",(second,)).fetchall()]==[1,2]


def test_workflow_run_event_sequence_backfills_legacy_sqlite_rows_in_insertion_order():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE workflow_run_events (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, workflow_run_id TEXT NOT NULL,
        project_id TEXT NOT NULL, task_id TEXT NOT NULL, event_type TEXT NOT NULL,
        from_stage_key TEXT, to_stage_key TEXT NOT NULL, actor_member_id TEXT,
        actor_type TEXT NOT NULL DEFAULT 'MEMBER', comment TEXT NOT NULL DEFAULT '',
        stage_snapshot_json TEXT NOT NULL, created_at TEXT NOT NULL
    )""")
    stamp = "2026-12-07T10:00:00+00:00"
    # Deliberately use IDs whose lexical order differs from their insertion order.
    for event_id, event_type, stage in (
        ("z-baseline", "RUN_BASELINED", "OPEN"),
        ("a-first", "STAGE_TRANSITIONED", "IMPLEMENT"),
        ("m-second", "STAGE_TRANSITIONED", "TEST"),
    ):
        db.execute("""INSERT INTO workflow_run_events
            (id,tenant_id,workflow_run_id,project_id,task_id,event_type,to_stage_key,
             stage_snapshot_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
            (event_id,"tenant-a","run-a","p1","t1",event_type,stage,"{}",stamp))
    ensure_workflow_run_schema(lambda: db)
    events = db.execute("""SELECT id,sequence_no FROM workflow_run_events
        WHERE workflow_run_id='run-a' ORDER BY sequence_no""").fetchall()
    assert [(row["id"], row["sequence_no"]) for row in events] == [
        ("z-baseline", 1), ("a-first", 2), ("m-second", 3)
    ]


def test_workflow_run_schema_enforces_one_active_run_per_task_and_refuses_legacy_duplicates():
    db=sqlite3.connect(":memory:")
    db.row_factory=sqlite3.Row
    ensure_workflow_run_schema(lambda:db)
    stages=[{"key":"OPEN","name":"待开始","order":1}]
    first=start_workflow_run(db,tenant_id="tenant-a",project_id="p1",task_id="t-unique",
        actor_member_id="m1",actor_type="MEMBER",stages=stages,stamp="2026-12-07T09:00:00Z")
    replay=start_workflow_run(db,tenant_id="tenant-a",project_id="p1",task_id="t-unique",
        actor_member_id="m1",actor_type="MEMBER",stages=stages,stamp="2026-12-07T09:01:00Z")
    assert replay==first
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("""INSERT INTO workflow_runs
            (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
            VALUES('wfr_duplicate','tenant-a','p1','t-unique','ACTIVE','OPEN','[]','2026-12-07T09:02:00Z','2026-12-07T09:02:00Z')""")
    # Persist the valid state first, then simulate legacy duplicate rows in a
    # separate committed transaction. Startup's failure must not roll back history.
    db.commit()
    db.execute("DROP INDEX idx_workflow_runs_one_active_task")
    db.execute("""INSERT INTO workflow_runs
        (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,started_at,updated_at)
        VALUES('wfr_legacy_duplicate','tenant-a','p1','t-unique','ACTIVE','OPEN','[]','2026-12-07T09:03:00Z','2026-12-07T09:03:00Z')""")
    db.commit()
    with pytest.raises(RuntimeError,match="Multiple ACTIVE Workflow Runs"):
        ensure_workflow_run_schema(lambda:db)
    assert db.execute("SELECT COUNT(*) FROM workflow_runs WHERE task_id='t-unique' AND status='ACTIVE'").fetchone()[0]==2
