import uuid

from fastapi import Header, HTTPException
from pydantic import BaseModel, Field

from app.agents.services.identity import (
    lock_agent_identity,
    require_agent_owner,
    require_member_actor,
    update_agent_identity,
)
from app.agents.services.tokens import issue_agent_token, revoke_agent_access


class AgentCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)


class AgentUpdateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    status: str = Field(default="ACTIVE", pattern="^(ACTIVE|DISABLED)$")


def ensure_agent_schema(conn):
    """Schema ownership is centralized in Alembic; runtime code never creates tables."""
    return None


def register_agent_routes(
    app,
    conn,
    actor,
    is_admin,
    event,
    now,
    begin_serialized_write,
    lock_member_agent_grants,
    _lock_agent_policy_task,
):

    @app.get("/api/v1/agents")
    def list_agents(authorization: str = Header(default=""), owned_only: bool = False):
        a = actor(authorization)
        require_member_actor(a)
        with conn() as c:
            if is_admin(a) and not owned_only:
                rows = c.execute(
                    "SELECT id,name,description,status,owner_member_id,created_at,updated_at,last_seen_at FROM agents WHERE tenant_id=? ORDER BY created_at DESC",
                    (a.get("tenant_id", "tenant-default"),),
                ).fetchall()
            else:
                rows = c.execute(
                    "SELECT id,name,description,status,owner_member_id,created_at,updated_at,last_seen_at FROM agents WHERE tenant_id=? AND owner_member_id=? ORDER BY created_at DESC",
                    (a.get("tenant_id", "tenant-default"), a["id"]),
                ).fetchall()
            out = []
            for r in rows:
                b = c.execute(
                    """SELECT b.project_id,p.name project_name,b.role,b.work_function,b.status
                               FROM agent_project_bindings b JOIN projects p ON p.id=b.project_id
                               WHERE b.agent_id=? ORDER BY p.name""",
                    (r["id"],),
                ).fetchall()
                requests = c.execute(
                    """SELECT q.id,q.project_id,p.name project_name,q.role,q.work_function,
                                             q.status,q.created_at,q.updated_at,q.reviewed_at,q.review_note
                                      FROM agent_project_binding_requests q
                                      JOIN projects p ON p.id=q.project_id
                                      WHERE q.agent_id=? AND q.tenant_id=? ORDER BY q.created_at DESC""",
                    (r["id"], a.get("tenant_id", "tenant-default")),
                ).fetchall()
                out.append(
                    {
                        **dict(r),
                        "projects": [dict(x) for x in b],
                        "project_requests": [dict(x) for x in requests],
                    }
                )
            return out

    @app.post("/api/v1/agents")
    def create_agent(body: AgentCreateIn, authorization: str = Header(default="")):
        a = actor(authorization)
        require_member_actor(a)
        aid = "agt_" + uuid.uuid4().hex[:16]
        ts = now()
        with conn() as c:
            begin_serialized_write(c)
            lock_member_agent_grants(c, a["id"])
            member = c.execute("SELECT password_status FROM members WHERE id=?", (a["id"],)).fetchone()
            if not member or member["password_status"] != "ACTIVE":
                raise HTTPException(403, "Active Member account required")
            c.execute(
                "INSERT INTO agents(id,owner_member_id,tenant_id,name,description,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (
                    aid,
                    a["id"],
                    a.get("tenant_id", "tenant-default"),
                    body.name,
                    body.description,
                    "ACTIVE",
                    ts,
                    ts,
                ),
            )
            raw, token_id, expires_at = issue_agent_token(
                c, aid, ts, a.get("tenant_id", "tenant-default")
            )
            event(c, "agent.created", a["id"], None, {"agent_id": aid, "name": body.name})
            event(
                c,
                "agent.token.issued",
                a["id"],
                None,
                {"agent_id": aid, "token_id": token_id, "expires_at": expires_at},
            )
            return {
                "agent": dict(
                    c.execute(
                        "SELECT id,name,description,status,owner_member_id,created_at,updated_at,last_seen_at FROM agents WHERE id=?",
                        (aid,),
                    ).fetchone()
                ),
                "token": raw,
                "token_id": token_id,
                "expires_at": expires_at,
                "token_once": True,
            }

    @app.get("/api/v1/agents/{agent_id}")
    def get_agent(agent_id: str, authorization: str = Header(default="")):
        a = actor(authorization)
        with conn() as c:
            r = require_agent_owner(c, agent_id, a, is_admin)
            b = c.execute(
                """SELECT b.project_id,p.name project_name,b.role,b.work_function,b.status
                           FROM agent_project_bindings b JOIN projects p ON p.id=b.project_id
                           WHERE b.agent_id=? ORDER BY p.name""",
                (agent_id,),
            ).fetchall()
            t = c.execute(
                "SELECT id,status,created_at,last_used_at,expires_at,revoked_at FROM agent_tokens WHERE agent_id=? ORDER BY created_at DESC",
                (agent_id,),
            ).fetchall()
            task_grants = c.execute(
                """SELECT id,task_id,human_assignee_member_id,authorized_by_member_id,scope_json,status,
                                            created_at,updated_at,expires_at,accepted_at,revoked_at,completed_at,
                                            revoked_by_member_id,revoke_reason,last_activity_at
                                     FROM agent_task_grants
                                     WHERE agent_id=?
                                     ORDER BY created_at DESC""",
                (agent_id,),
            ).fetchall()
            collaboration_grants = c.execute(
                """SELECT id,task_id,session_id,owner_member_id,authorized_by_member_id,
                                                     scopes_json,resource_scope_json,status,created_at,updated_at,
                                                     expires_at,accepted_at,revoked_at,revoked_by_member_id,revoke_reason
                                              FROM agent_collaboration_grants
                                              WHERE agent_id=?
                                              ORDER BY created_at DESC""",
                (agent_id,),
            ).fetchall()
            return {
                **dict(r),
                "projects": [dict(x) for x in b],
                "tokens": [dict(x) for x in t],
                "task_grants": [dict(x) for x in task_grants],
                "collaboration_grants": [dict(x) for x in collaboration_grants],
            }

    @app.patch("/api/v1/agents/{agent_id}")
    def update_agent(agent_id: str, body: AgentUpdateIn, authorization: str = Header(default="")):
        a = actor(authorization)
        with conn() as c:
            begin_serialized_write(c)
            lock_agent_identity(c, agent_id, a.get("tenant_id", "tenant-default"))
            require_agent_owner(c, agent_id, a, is_admin)
            return update_agent_identity(
                c,
                agent_id,
                a["id"],
                name=body.name,
                description=body.description,
                status=body.status,
                now=now,
                event=event,
                lock_task=_lock_agent_policy_task,
            )

    @app.post("/api/v1/agents/{agent_id}/tokens/rotate")
    def rotate_agent_token(agent_id: str, authorization: str = Header(default="")):
        a = actor(authorization)
        with conn() as c:
            begin_serialized_write(c)
            lock_agent_identity(c, agent_id, a.get("tenant_id", "tenant-default"))
            r = require_agent_owner(c, agent_id, a, is_admin)
            raw, token_id, expires_at = issue_agent_token(c, agent_id, now(), r["tenant_id"])
            event(
                c,
                "agent.token.rotated",
                a["id"],
                None,
                {"agent_id": agent_id, "token_id": token_id, "expires_at": expires_at},
            )
            return {
                "agent_id": agent_id,
                "token": raw,
                "token_id": token_id,
                "expires_at": expires_at,
                "token_once": True,
            }

    @app.post("/api/v1/agents/{agent_id}/tokens/revoke")
    def revoke_agent_token(agent_id: str, authorization: str = Header(default="")):
        a = actor(authorization)
        with conn() as c:
            begin_serialized_write(c)
            lock_agent_identity(c, agent_id, a.get("tenant_id", "tenant-default"))
            require_agent_owner(c, agent_id, a, is_admin)
            return revoke_agent_access(
                c,
                agent_id,
                a["id"],
                now=now,
                event=event,
                lock_task=_lock_agent_policy_task,
            )

    @app.get("/api/v1/mcp/context")
    def mcp_context(authorization: str = Header(default="")):
        # Route through the common actor resolver so PostgreSQL tenant/member
        # context is established after the definer-based credential lookup.
        a = actor(authorization)
        if a.get("actor_type") != "AGENT":
            raise HTTPException(401, "Agent token required")
        with conn() as c:
            projects = c.execute(
                """SELECT b.project_id,p.name,b.role,b.work_function,p.status
                                  FROM agent_project_bindings b JOIN projects p ON p.id=b.project_id
                                  WHERE b.agent_id=? AND b.status='ACTIVE'""",
                (a["agent_id"],),
            ).fetchall()
            return {
                "actor_type": "AGENT",
                "agent_id": a["agent_id"],
                "owner_member_id": a["id"],
                "tenant_id": a["tenant_id"],
                "projects": [dict(x) for x in projects],
            }

    return ensure_agent_schema
