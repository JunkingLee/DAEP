"""Read-only delegation projections. Never invoke expiry settlement from a navigation GET."""
from contextlib import contextmanager
from datetime import datetime

from fastapi import Header, HTTPException, Query, Response

# Link the task via its actual owning requirement, not only d.project_id.
_SCOPE = """ FROM task_delegations d
    JOIN projects p ON p.id=d.project_id AND p.tenant_id=d.tenant_id
    JOIN tasks t ON t.id=d.task_id
    JOIN requirements r ON r.id=t.requirement_id AND r.project_id=p.id
    JOIN members rq ON rq.id=d.requester_member_id AND rq.tenant_id=p.tenant_id
    JOIN members rc ON rc.id=d.recipient_member_id AND rc.tenant_id=p.tenant_id
    WHERE p.id=?"""


def _projection(raw, stamp):
    row = dict(raw)
    if row["status"] == "PENDING":
        try:
            expiry = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                raise ValueError("ambiguous expiry")
            if expiry <= stamp:
                row["status"] = "EXPIRED"
        except (AttributeError, TypeError, ValueError):
            row["status"] = "UNKNOWN"
    return row


def pending_for_coordination(c, pid, stamp):
    rows = c.execute("""SELECT d.id,d.task_id,d.status,d.requester_member_id,d.recipient_member_id,
        d.agent_name,d.reason,d.created_at,d.expires_at,t.title AS task_title,
        rq.name AS requester_name,rc.name AS recipient_name""" + _SCOPE +
        " AND d.status='PENDING' ORDER BY d.created_at,d.id", (pid,)).fetchall()
    return [row for raw in rows if (row := _projection(raw, stamp))["status"] == "PENDING"]


def register_delegation_read_routes(app, conn, actor, require_member_actor, require_project_access, now):
    @contextmanager
    def authorized(pid, authorization):
        member = actor(authorization)
        require_member_actor(member)
        with conn() as c:
            c.commit()
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            require_project_access(c, pid, member)
            yield c, member

    # New routes rather than an optional query flag ignored by older servers.
    @app.get("/api/v1/projects/{pid}/delegation-snapshots")
    def snapshots(pid: str, response: Response, limit: int = Query(100, ge=1, le=500),
                  authorization: str = Header(None)):
        response.headers["Cache-Control"] = "private, no-store"
        with authorized(pid, authorization) as (c, _):
            rows = c.execute("""SELECT d.id,d.task_id,d.project_id,d.tenant_id,d.requester_member_id,
                d.recipient_member_id,d.agent_name,d.reason,d.status,d.message_id,d.expires_at,
                d.created_at,d.updated_at,d.responded_at,rq.name AS requester_name,rc.name AS recipient_name,
                t.title AS task_title""" + _SCOPE + " ORDER BY d.created_at DESC,d.id DESC LIMIT ?",
                (pid, limit)).fetchall()
            stamp = datetime.fromisoformat(now())
            items = [_projection(r, stamp) for r in rows]
            return {"project_id": pid, "count": len(items), "items": items}

    @app.get("/api/v1/projects/{pid}/tasks/{tid}/outgoing-delegations/{did}")
    def outgoing(pid: str, tid: str, did: str, response: Response, authorization: str = Header(None)):
        response.headers["Cache-Control"] = "private, no-store"
        with authorized(pid, authorization) as (c, member):
            row = c.execute("""SELECT d.id,d.project_id,d.task_id,d.requester_member_id,
                t.title AS task_title,d.status,d.created_at,d.expires_at,d.responded_at""" + _SCOPE +
                " AND p.tenant_id=? AND d.task_id=? AND d.id=? AND d.requester_member_id=?",
                (pid, member.get("tenant_id"), tid, did, member["id"])).fetchone()
            if not row:
                raise HTTPException(404, "Outgoing delegation not found")
            return _projection(row, datetime.fromisoformat(now()))
