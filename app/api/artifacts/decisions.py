"""Human decision projections; no event creation and no inferred historical Run."""
from contextlib import contextmanager

from fastapi import Header, HTTPException, Query, Response


_SELECT = """SELECT p.id AS project_id,t.id AS task_id,t.title AS task_title,v.id AS artifact_version_id,
    v.version_number,v.review_status,v.created_at,v.reviewed_at,v.reviewed_by_member_id,
    v.agent_id,wr.id AS run_id,
    (v.review_status='PENDING' AND p.status<>'CLOSED' AND t.status<>'DONE'
     AND NOT EXISTS (SELECT 1 FROM artifact_versions later WHERE later.tenant_id=p.tenant_id
       AND later.task_id=t.id AND later.version_number>v.version_number)
     AND (NOT EXISTS (SELECT 1 FROM workflow_runs x WHERE x.tenant_id=p.tenant_id AND x.project_id=p.id
       AND x.task_id=t.id) OR (wr.id IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM workflow_runs other WHERE other.tenant_id=p.tenant_id AND other.project_id=p.id
       AND other.task_id=t.id AND other.id<>wr.id AND other.started_at>=wr.started_at)))) AS actionable
    FROM artifact_versions v JOIN tasks t ON t.id=v.task_id
    JOIN artifacts ar ON ar.id=v.artifact_id AND ar.task_id=t.id AND ar.tenant_id=v.tenant_id
    JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id AND p.tenant_id=v.tenant_id
    LEFT JOIN LATERAL (SELECT CASE WHEN count(*)=1 THEN min(e.payload::jsonb->>'workflow_run_id') END AS rid
       FROM events e WHERE e.tenant_id=p.tenant_id AND e.task_id=t.id AND e.event_type='artifact.submitted'
       AND e.payload::jsonb->>'artifact_version_id'=v.id AND e.payload::jsonb->>'artifact_id'=ar.id) binding ON TRUE
    LEFT JOIN workflow_runs wr ON wr.id=binding.rid AND wr.tenant_id=p.tenant_id AND wr.project_id=p.id AND wr.task_id=t.id
    WHERE p.id=? AND p.tenant_id=?"""


def require_pinned_context(c, project_id, tenant_id, task_id, version_id, expected):
    """Call after the Task row lock, also held by submission and workflow restart."""
    row = c.execute(_SELECT+" AND t.id=? AND v.id=?",
                    (project_id, tenant_id, task_id, version_id)).fetchone()
    if (not row or not row["actionable"] or not isinstance(expected, dict)
            or expected != {"project_id":project_id, "task_id":task_id,
                            "artifact_version_id":version_id, "run_id":row["run_id"]}):
        raise HTTPException(409, detail={"code":"ARTIFACT_REVIEW_CONTEXT_CHANGED",
                                        "message":"Reopen the original artifact decision before reviewing."})


def register_artifact_decisions(app, conn, actor, require_project_access, authorization_for):
    @contextmanager
    def authorized(pid, header):
        person = actor(header)
        if person.get("actor_type") != "MEMBER":
            raise HTTPException(403, "Human Member authentication required")
        with conn() as c:
            c.commit()
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            require_project_access(c, pid, person)
            if not c.execute("SELECT 1 FROM projects WHERE id=? AND tenant_id=?",
                             (pid, person["tenant_id"])).fetchone():
                raise HTTPException(403, "Artifact decisions are tenant-local")
            yield c, person

    def item(row):
        result = dict(row)
        result.pop("agent_id")
        result["can_review"] = bool(result.pop("actionable"))
        return result

    @app.get("/api/v1/projects/{pid}/artifact-decisions")
    def pending(pid: str, response: Response, limit: int = Query(40, ge=1, le=100),
                offset: int = Query(0, ge=0), authorization: str = Header(None)):
        response.headers["Cache-Control"] = "private, no-store"
        with authorized(pid, authorization) as (c, person):
            # Global/project authority does not depend on a particular submission.
            # For the remaining owners, filter by the actual submitting Agent before paging.
            project_authority = authorization_for(c, pid, None, None, person)
            owner_filter = "" if project_authority else (
                " AND EXISTS (SELECT 1 FROM agents own WHERE own.id=v.agent_id "
                "AND own.tenant_id=p.tenant_id AND own.owner_member_id=?)")
            params = [pid, person["tenant_id"]]
            if not project_authority:
                params.append(person["id"])
            rows = c.execute("SELECT * FROM (" + _SELECT + " AND v.review_status='PENDING'" + owner_filter
                             + ") d WHERE actionable ORDER BY created_at DESC,artifact_version_id LIMIT ? OFFSET ?",
                             (*params, limit+1, offset)).fetchall()
            # Reuse POST's actual version authorization as the final boundary.
            visible = [item(row) for row in rows[:limit]
                       if authorization_for(c, pid, row["task_id"], row["agent_id"], person)]
            more = len(rows) > limit
            return {"items": visible, "has_more": more, "next_offset": offset+limit if more else None}

    @app.get("/api/v1/projects/{pid}/tasks/{tid}/artifact-decisions/{version_id}")
    def detail(pid: str, tid: str, version_id: str, response: Response, authorization: str = Header(None)):
        response.headers["Cache-Control"] = "private, no-store"
        with authorized(pid, authorization) as (c, person):
            row = c.execute(_SELECT+" AND t.id=? AND v.id=?", (pid, person["tenant_id"], tid, version_id)).fetchone()
            if not row:
                raise HTTPException(404, "Artifact decision not found")
            if not authorization_for(c, pid, tid, row["agent_id"], person):
                raise HTTPException(403, "Artifact reviewer required")
            return item(row)
