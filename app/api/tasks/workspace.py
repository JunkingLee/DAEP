"""Member-facing task projections. Keep worker payloads out of the UI."""
from typing import Literal

from fastapi import Body, Header, HTTPException, Query

from app.core.access.policies import task_project
from app.core.time import now
from app.workflow.engine.governance import project_role


_TASKS = """SELECT t.id,t.title,t.progress,t.status,t.updated_at,r.title AS requirement,
            EXISTS (SELECT 1 FROM assignments WHERE task_id=t.id AND member_id=?) AS mine,
            NOT EXISTS (SELECT 1 FROM assignments WHERE task_id=t.id) AS unassigned,
            e.profile_key,e.status AS execution_status,e.stage_key,
            EXISTS (SELECT 1 FROM workflow_agent_execution_artifacts a
                    WHERE a.tenant_id=p.tenant_id AND a.project_id=p.id AND a.task_id=t.id
                      AND a.execution_id=e.id AND a.review_status='PENDING') AS pending_review
        FROM tasks t JOIN requirements r ON t.requirement_id=r.id
        JOIN projects p ON r.project_id=p.id
        LEFT JOIN LATERAL (
            SELECT id,status,profile_key,stage_key FROM workflow_agent_executions
            WHERE tenant_id=p.tenant_id AND project_id=p.id AND task_id=t.id
            ORDER BY created_at DESC,id DESC LIMIT 1
        ) e ON TRUE
        WHERE p.id=?"""
Scope = Literal["all", "mine", "review", "blocked", "unassigned"]


def _agenda_page(c, pid, member_id, *, manager, reviewer, attention_only, scope, q, limit, offset):
    # Count the whole agenda independently of the current search and page.
    # A task may be mine and also need review. Show it once, in priority order.
    sql = f"""
        WITH candidates AS ({_TASKS} AND t.status <> 'DONE'),
        classified AS (
            SELECT *, CASE
                WHEN (status='BLOCKED' OR execution_status='FAILED') AND (mine OR ?) THEN 'blocked'
                WHEN (status='REVIEW' OR pending_review) AND ? THEN 'review'
                WHEN unassigned AND ? THEN 'unassigned'
                WHEN mine AND ? THEN 'mine'
            END AS reason
            FROM candidates
        ), agenda AS (
            SELECT * FROM classified WHERE reason IS NOT NULL
        ), filtered AS (
            SELECT * FROM agenda
            WHERE (?='all' OR (?='mine' AND mine) OR reason=?)
              AND strpos(lower(concat_ws(' ',title,requirement,profile_key,id)),lower(?))>0
        ), stats AS (
            SELECT count(*) AS total,
                   count(*) FILTER (WHERE mine) AS assigned_count,
                   count(*) FILTER (WHERE reason='blocked') AS blocked_count,
                   count(*) FILTER (WHERE reason='review') AS review_count,
                   count(*) FILTER (WHERE reason='unassigned') AS vacant_count,
                   (SELECT count(*) FROM filtered) AS matched FROM agenda
        )
        SELECT stats.*, page.* FROM stats LEFT JOIN (
            SELECT *, CASE reason WHEN 'blocked' THEN 1 WHEN 'review' THEN 2
                       WHEN 'mine' THEN 3 ELSE 4 END AS priority
            FROM filtered ORDER BY priority,updated_at DESC,id LIMIT ? OFFSET ?
        ) page ON TRUE ORDER BY priority,updated_at DESC,id"""
    rows = c.execute(sql, (member_id, pid, manager, reviewer, manager, not attention_only,
                           scope, scope, scope, q.strip(), limit, offset)).fetchall()
    stats = rows[0]
    counts = {"all": stats["total"], "mine": stats["assigned_count"], "blocked": stats["blocked_count"],
              "review": stats["review_count"], "unassigned": stats["vacant_count"]}
    items = [{k: v for k, v in row.items() if k not in ("total", "matched", "priority") and not k.endswith("_count")}
             for row in rows if row["id"]]
    return {"project_id": pid, "items": items, "counts": counts, "total": stats["matched"],
            "offset": offset, "has_more": offset + len(items) < stats["matched"]}


def _results(c, pid, task_id=None, member_id=None):
    clauses = ["a.project_id=?"]
    params = [pid]
    if task_id:
        clauses.append("a.task_id=?")
        params.append(task_id)
    if member_id:
        clauses.append("EXISTS (SELECT 1 FROM assignments WHERE task_id=a.task_id AND member_id=?)")
        params.append(member_id)
    evidence = ",a.uri,a.commit_sha,a.review_comment" if task_id else ""
    return [dict(row) for row in c.execute(
        f"""SELECT a.id,a.execution_id,a.title,a.artifact_type,a.task_id,t.title AS task_title,a.review_status,
            a.created_at,e.profile_key,e.workflow_run_id,v.id AS revision_id,v.revision_number{evidence}
        FROM workflow_agent_execution_artifacts a
        JOIN projects p ON a.project_id=p.id AND a.tenant_id=p.tenant_id
        JOIN tasks t ON t.id=a.task_id
        JOIN requirements r ON r.id=t.requirement_id AND r.project_id=p.id
        JOIN workflow_agent_executions e ON e.id=a.execution_id AND e.tenant_id=a.tenant_id
            AND e.project_id=p.id AND e.task_id=t.id
        LEFT JOIN LATERAL (
            SELECT id,revision_number FROM workflow_artifact_revisions
            WHERE tenant_id=a.tenant_id AND artifact_id=a.id AND execution_id=e.id
            ORDER BY revision_number DESC LIMIT 1
        ) v ON TRUE
        WHERE {' AND '.join(clauses)}
        ORDER BY a.created_at DESC,a.id DESC {'LIMIT 5' if not task_id else ''}""", tuple(params),
    )]


def register_workspace_routes(app, services):
    access = services.access

    def member(authorization):
        actor = services.actor(authorization)
        access["require_member_actor"](actor)
        return actor

    def agenda(pid, authorization, attention_only, scope, q, limit, offset):
        actor = member(authorization)
        with services.conn() as c:
            access["require_project_access"](c, pid, actor)
            role = project_role(c, pid, actor)
            manager = access["is_admin"](actor) or role in ("owner", "manager")
            reviewer = manager or role == "reviewer"
            response = _agenda_page(
                c, pid, actor["id"], manager=manager, reviewer=reviewer, attention_only=attention_only,
                scope=scope, q=q, limit=limit, offset=offset,
            )
            if not attention_only:
                response["results"] = _results(c, pid, member_id=None if reviewer else actor["id"])
            return response

    @app.get("/api/v1/me/workbench")
    def workbench(project_id: str, scope: Scope = "all", q: str = Query("", max_length=200),
                  limit: int = Query(40, ge=1, le=100), offset: int = Query(0, ge=0),
                  authorization: str = Header(None)):
        return agenda(project_id, authorization, False, scope, q, limit, offset)

    @app.get("/api/v1/projects/{project_id}/attention-items")
    def attention(project_id: str, scope: Scope = "all", q: str = Query("", max_length=200),
                  limit: int = Query(40, ge=1, le=100), offset: int = Query(0, ge=0),
                  authorization: str = Header(None)):
        return agenda(project_id, authorization, True, scope, q, limit, offset)

    @app.get("/api/v1/tasks/{task_id}/workspace")
    def workspace(task_id: str, authorization: str = Header(None)):
        actor = member(authorization)
        with services.conn() as c:
            access["require_task_access"](c, task_id, actor)
            pid = task_project(c, task_id)
            access["require_project_access"](c, pid, actor)
            return {
                "project_id": pid,
                "task": dict(c.execute(_TASKS + " AND t.id=?", (actor["id"], pid, task_id)).fetchone()),
                "results": _results(c, pid, task_id),
            }

    @app.post("/api/v1/tasks/{task_id}/initial-assignee")
    def assign(task_id: str, member_id: str = Body(embed=True), authorization: str = Header(None)):
        """Assign only a vacant task. Never replace a member or invalidate a grant."""
        actor = member(authorization)
        with services.conn() as c:
            access["require_task_access"](c, task_id, actor)
            pid = task_project(c, task_id)
            access["require_project_access"](c, pid, actor, write=True)
            task = c.execute("SELECT status FROM tasks WHERE id=? FOR UPDATE", (task_id,)).fetchone()
            if not task or task["status"] == "DONE" or c.execute(
                "SELECT 1 FROM assignments WHERE task_id=?", (task_id,),
            ).fetchone():
                raise HTTPException(409, "任务已完成或已有负责人，请刷新")
            if not c.execute(
                """SELECT 1 FROM project_members pm
                   JOIN members m ON pm.member_id=m.id JOIN projects p ON pm.project_id=p.id
                   WHERE pm.project_id=? AND pm.member_id=? AND p.tenant_id=m.tenant_id FOR SHARE""",
                (pid, member_id),
            ).fetchone():
                raise HTTPException(400, "请选择当前项目的成员")
            c.execute("INSERT INTO assignments(task_id,member_id) VALUES(?,?)", (task_id, member_id))
            c.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now(), task_id))
            services.event(c, "task.assigned", actor["id"], task_id, {"member_id": member_id})
            return {"task_id": task_id, "member_id": member_id}
