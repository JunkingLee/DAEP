"""Read-only API for Workflow Agent execution records and audit timelines.

The API is intentionally observational: it never changes execution state and
never exposes prompts, credentials, artifact contents, or failure messages.
"""

from __future__ import annotations

import json
from typing import Optional

from fastapi import Header, HTTPException


def _public_execution(row: dict) -> dict:
    """Return the stable, non-sensitive execution projection."""
    try:
        result = json.loads(row.get("result_json") or "{}")
    except (TypeError, ValueError):
        result = {}
    return {
        "id": row["id"],
        "tenant_id": row["tenant_id"],
        "project_id": row["project_id"],
        "task_id": row["task_id"],
        "workflow_run_id": row["workflow_run_id"],
        "stage_key": row["stage_key"],
        "profile_key": row["profile_key"],
        "initiated_by_member_id": row["initiated_by_member_id"],
        "idempotency_key": row["idempotency_key"],
        "status": row["status"],
        "timeout_seconds": row["timeout_seconds"],
        "max_retries": row["max_retries"],
        "retry_delay_seconds": row["retry_delay_seconds"],
        "result": {
            key: result[key]
            for key in ("message", "timeout_seconds", "max_retries", "retry_delay_seconds")
            if key in result
        },
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _public_event(row: dict) -> dict:
    try:
        payload = json.loads(row["payload_json"] or "{}")
    except (TypeError, ValueError):
        payload = {}
    return {
        "event_type": row["event_type"],
        "actor_member_id": row["actor_member_id"],
        "payload": payload,
        "created_at": row["created_at"],
    }


def register_workflow_agent_execution_routes(
    app,
    conn,
    actor,
    require_project_access,
    require_task_access,
):
    """Register tenant/project-authorized, read-only execution observability."""

    def _member_actor(authorization):
        current = actor(authorization)
        if current.get("actor_type") != "MEMBER":
            raise HTTPException(403, "Member authentication required")
        return current

    def _project_context(c, project_id, current):
        require_project_access(c, project_id, current)
        project = c.execute(
            "SELECT tenant_id,status FROM projects WHERE id=?",
            (project_id,),
        ).fetchone()
        if not project:
            raise HTTPException(404, "Project not found")
        if project["tenant_id"] != current.get("tenant_id", "tenant-default") and not (
            current.get("role") == "admin" and current.get("tenant_id") == "tenant-default"
        ):
            raise HTTPException(404, "Project not found")
        return project

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions")
    def list_workflow_agent_executions(
        project_id: str,
        task_id: Optional[str] = None,
        workflow_run_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
        authorization: str = Header(None),
    ):
        current = _member_actor(authorization)
        if limit < 1 or limit > 100:
            raise HTTPException(422, "limit must be between 1 and 100")
        if offset < 0:
            raise HTTPException(422, "offset must be non-negative")
        if status is not None and status not in ("PLANNED", "DRY_RUN", "FAILED", "CANCELLED"):
            raise HTTPException(422, "Unsupported execution status")

        with conn() as c:
            project = _project_context(c, project_id, current)
            if task_id:
                if require_task_access(c, task_id, current) is None:
                    pass
                task_project = c.execute(
                    """SELECT r.project_id FROM tasks t
                       JOIN requirements r ON r.id=t.requirement_id
                       WHERE t.id=?""",
                    (task_id,),
                ).fetchone()
                if not task_project or task_project["project_id"] != project_id:
                    raise HTTPException(404, "Task not found in project")

            clauses = ["tenant_id=?", "project_id=?"]
            args = [project["tenant_id"], project_id]
            if task_id:
                clauses.append("task_id=?")
                args.append(task_id)
            if workflow_run_id:
                if len(workflow_run_id) > 160:
                    raise HTTPException(422, "workflow_run_id is too long")
                clauses.append("workflow_run_id=?")
                args.append(workflow_run_id)
            if status:
                clauses.append("status=?")
                args.append(status)
            where = " AND ".join(clauses)

            total = c.execute(
                f"SELECT COUNT(*) AS n FROM workflow_agent_executions WHERE {where}",
                tuple(args),
            ).fetchone()["n"]
            rows = c.execute(
                f"""SELECT id,tenant_id,project_id,task_id,workflow_run_id,stage_key,
                           profile_key,initiated_by_member_id,idempotency_key,status,
                           timeout_seconds,max_retries,retry_delay_seconds,result_json,
                           created_at,updated_at
                    FROM workflow_agent_executions
                    WHERE {where}
                    ORDER BY created_at DESC,id DESC
                    LIMIT ? OFFSET ?""",
                tuple(args) + (limit, offset),
            ).fetchall()

            return {
                "project_id": project_id,
                "items": [_public_execution(dict(row)) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(rows) < total,
            }

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}")
    def get_workflow_agent_execution(
        project_id: str,
        execution_id: str,
        authorization: str = Header(None),
    ):
        current = _member_actor(authorization)
        with conn() as c:
            project = _project_context(c, project_id, current)
            row = c.execute(
                """SELECT id,tenant_id,project_id,task_id,workflow_run_id,stage_key,
                          profile_key,initiated_by_member_id,idempotency_key,status,
                          timeout_seconds,max_retries,retry_delay_seconds,result_json,
                          created_at,updated_at
                   FROM workflow_agent_executions
                   WHERE tenant_id=? AND project_id=? AND id=?""",
                (project["tenant_id"], project_id, execution_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Workflow Agent execution not found")
            return _public_execution(dict(row))

    @app.get("/api/v1/projects/{project_id}/workflow-agent-executions/{execution_id}/events")
    def get_workflow_agent_execution_events(
        project_id: str,
        execution_id: str,
        limit: int = 100,
        offset: int = 0,
        authorization: str = Header(None),
    ):
        current = _member_actor(authorization)
        if limit < 1 or limit > 200:
            raise HTTPException(422, "limit must be between 1 and 200")
        if offset < 0:
            raise HTTPException(422, "offset must be non-negative")
        with conn() as c:
            project = _project_context(c, project_id, current)
            execution = c.execute(
                """SELECT id FROM workflow_agent_executions
                   WHERE tenant_id=? AND project_id=? AND id=?""",
                (project["tenant_id"], project_id, execution_id),
            ).fetchone()
            if not execution:
                raise HTTPException(404, "Workflow Agent execution not found")
            rows = c.execute(
                """SELECT event_type,actor_member_id,payload_json,created_at,id
                   FROM workflow_agent_execution_events
                   WHERE tenant_id=? AND execution_id=?
                   ORDER BY created_at,id
                   LIMIT ? OFFSET ?""",
                (project["tenant_id"], execution_id, limit, offset),
            ).fetchall()
            total = c.execute(
                """SELECT COUNT(*) AS n
                   FROM workflow_agent_execution_events
                   WHERE tenant_id=? AND execution_id=?""",
                (project["tenant_id"], execution_id),
            ).fetchone()["n"]
            return {
                "execution_id": execution_id,
                "items": [_public_event(dict(row)) for row in rows],
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(rows) < total,
            }
