import uuid

from fastapi import Header, HTTPException
from pydantic import BaseModel, Field

from app.agents.services.identity import (
    lock_agent_identity,
    require_agent_owner,
    require_member_actor,
)
from app.core.database.connection import DATABASE_URL


class AgentProjectBindingIn(BaseModel):
    project_id: str = Field(min_length=1, max_length=120)
    role: str = Field(default="member", pattern="^member$")
    work_function: str = Field(default="other", pattern="^(developer|tester|product|architect|other)$")


def register_binding_routes(
    app,
    conn,
    actor,
    is_admin,
    require_project_access,
    event,
    now,
    begin_serialized_write,
    _lock_agent_policy_task,
):
    @app.post("/api/v1/agents/{agent_id}/projects")
    def request_agent_project_binding(
        agent_id: str, body: AgentProjectBindingIn, authorization: str = Header(default="")
    ):
        a = actor(authorization)
        require_member_actor(a)
        if body.role != "member":
            raise HTTPException(
                422, "Agent project role must be member; governance roles are reserved for human users"
            )
        with conn() as c:
            project = c.execute(
                "SELECT tenant_id,status FROM projects WHERE id=?", (body.project_id,)
            ).fetchone()
            if not project:
                raise HTTPException(404, "Project not found")
            if project["tenant_id"] != a.get("tenant_id", "tenant-default"):
                raise HTTPException(403, "Tenant isolation violation")
            if project["status"] == "CLOSED":
                raise HTTPException(409, "Project is closed")
            require_project_access(c, body.project_id, a)
            r = require_agent_owner(c, agent_id, a, is_admin)
            if r["tenant_id"] != project["tenant_id"] or r["status"] != "ACTIVE":
                raise HTTPException(404, "Agent not found or inactive")
            lock_agent_identity(c, agent_id, project["tenant_id"])
            active_binding = c.execute(
                """SELECT status FROM agent_project_bindings
                WHERE project_id=? AND agent_id=? AND status='ACTIVE'""",
                (body.project_id, agent_id),
            ).fetchone()
            if active_binding:
                return {
                    "project_id": body.project_id,
                    "agent_id": agent_id,
                    "status": "ACTIVE",
                    "message": "Agent is already bound to this project",
                }
            if is_admin(a):
                ts = now()
                c.execute(
                    """INSERT INTO agent_project_bindings(
                    project_id,agent_id,tenant_id,role,work_function,status,created_at,updated_at)
                    VALUES(?,?,?,?,?,'ACTIVE',?,?)
                    ON CONFLICT(project_id,agent_id) DO UPDATE SET
                    role=excluded.role,work_function=excluded.work_function,status='ACTIVE',
                    updated_at=excluded.updated_at""",
                    (
                        body.project_id,
                        agent_id,
                        project["tenant_id"],
                        "member",
                        body.work_function,
                        ts,
                        ts,
                    ),
                )
                event(
                    c,
                    "agent.project.bound",
                    a["id"],
                    None,
                    {
                        "agent_id": agent_id,
                        "project_id": body.project_id,
                        "role": "member",
                        "work_function": body.work_function,
                        "admin_override": True,
                    },
                    tenant_override=project["tenant_id"],
                )
                return {
                    "project_id": body.project_id,
                    "agent_id": agent_id,
                    "role": "member",
                    "work_function": body.work_function,
                    "status": "ACTIVE",
                    "admin_override": True,
                }
            existing = c.execute(
                """SELECT id,status FROM agent_project_binding_requests
                WHERE project_id=? AND agent_id=? AND status='PENDING'""",
                (body.project_id, agent_id),
            ).fetchone()
            if existing:
                return {
                    "id": existing["id"],
                    "project_id": body.project_id,
                    "agent_id": agent_id,
                    "status": "PENDING",
                    "message": "Binding request is already pending",
                }
            ts = now()
            request_id = "apbr_" + uuid.uuid4().hex[:16]
            c.execute(
                """INSERT INTO agent_project_binding_requests(
                id,tenant_id,project_id,agent_id,owner_member_id,requested_by_member_id,
                role,work_function,status,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?, 'PENDING',?,?)""",
                (
                    request_id,
                    project["tenant_id"],
                    body.project_id,
                    agent_id,
                    r["owner_member_id"],
                    a["id"],
                    body.role,
                    body.work_function,
                    ts,
                    ts,
                ),
            )
            event(
                c,
                "agent.project_binding.requested",
                a["id"],
                None,
                {
                    "request_id": request_id,
                    "agent_id": agent_id,
                    "project_id": body.project_id,
                    "work_function": body.work_function,
                },
                tenant_override=project["tenant_id"],
            )
            return {
                "id": request_id,
                "project_id": body.project_id,
                "agent_id": agent_id,
                "role": body.role,
                "work_function": body.work_function,
                "status": "PENDING",
            }

    @app.get("/api/v1/projects/{pid}/agent-binding-requests")
    def list_agent_binding_requests(
        pid: str, status: str = "PENDING", authorization: str = Header(default="")
    ):
        a = actor(authorization)
        require_member_actor(a)
        if status not in ("PENDING", "APPROVED", "REJECTED", "ALL"):
            raise HTTPException(422, "Invalid binding request status")
        with conn() as c:
            project = c.execute("SELECT tenant_id FROM projects WHERE id=?", (pid,)).fetchone()
            if not project:
                raise HTTPException(404, "Project not found")
            require_project_access(c, pid, a, write=True)
            params = [project["tenant_id"], pid]
            status_sql = ""
            if status != "ALL":
                status_sql = " AND q.status=?"
                params.append(status)
            rows = c.execute(
                """SELECT q.id,q.project_id,q.agent_id,q.owner_member_id,
                    q.requested_by_member_id,q.role,q.work_function,q.status,q.created_at,
                    q.updated_at,q.reviewed_by_member_id,q.reviewed_at,q.review_note,
                    g.name agent_name,g.description agent_description,
                    owner.name owner_name,reviewer.name reviewer_name
                FROM agent_project_binding_requests q
                JOIN agents g ON g.id=q.agent_id AND g.tenant_id=q.tenant_id
                JOIN members owner ON owner.id=q.owner_member_id
                LEFT JOIN members reviewer ON reviewer.id=q.reviewed_by_member_id
                WHERE q.tenant_id=? AND q.project_id=?"""
                + status_sql
                + """
                ORDER BY CASE q.status WHEN 'PENDING' THEN 0 ELSE 1 END,q.created_at DESC""",
                params,
            ).fetchall()
            return {"items": [dict(x) for x in rows]}

    def _review_agent_project_binding(request_id: str, decision: str, note: str, authorization: str):
        a = actor(authorization)
        require_member_actor(a)
        with conn() as c:
            request_sql = """SELECT q.*,p.status project_status
                FROM agent_project_binding_requests q
                JOIN projects p ON p.id=q.project_id
                WHERE q.id=? AND q.tenant_id=?"""
            if DATABASE_URL.startswith(("postgresql://", "postgres://")):
                request_sql += " FOR UPDATE OF q"
            request = c.execute(
                request_sql, (request_id, a.get("tenant_id", "tenant-default"))
            ).fetchone()
            if not request:
                raise HTTPException(404, "Binding request not found")
            require_project_access(c, request["project_id"], a, write=True)
            if not is_admin(a) and request["owner_member_id"] == a["id"]:
                raise HTTPException(403, "Agent owner cannot approve their own binding request")
            if request["project_status"] == "CLOSED":
                raise HTTPException(409, "Project is closed")
            if request["status"] != "PENDING":
                raise HTTPException(409, "Binding request is no longer pending")
            ts = now()
            if decision == "APPROVED":
                agent = c.execute(
                    "SELECT id,status,tenant_id FROM agents WHERE id=? AND tenant_id=?",
                    (request["agent_id"], request["tenant_id"]),
                ).fetchone()
                if not agent or agent["status"] != "ACTIVE":
                    raise HTTPException(409, "Agent is no longer active")
                c.execute(
                    """INSERT INTO agent_project_bindings(
                    project_id,agent_id,tenant_id,role,work_function,status,created_at,updated_at)
                    VALUES(?,?,?,?,?,'ACTIVE',?,?)
                    ON CONFLICT(project_id,agent_id) DO UPDATE SET
                    role=excluded.role,work_function=excluded.work_function,status='ACTIVE',
                    updated_at=excluded.updated_at""",
                    (
                        request["project_id"],
                        request["agent_id"],
                        request["tenant_id"],
                        "member",
                        request["work_function"],
                        ts,
                        ts,
                    ),
                )
            c.execute(
                """UPDATE agent_project_binding_requests
                SET status=?,reviewed_by_member_id=?,reviewed_at=?,review_note=?,updated_at=?
                WHERE id=? AND tenant_id=? AND status='PENDING'""",
                (decision, a["id"], ts, note, ts, request_id, request["tenant_id"]),
            )
            event(
                c,
                "agent.project_binding." + decision.lower(),
                a["id"],
                None,
                {
                    "request_id": request_id,
                    "agent_id": request["agent_id"],
                    "project_id": request["project_id"],
                    "owner_member_id": request["owner_member_id"],
                    "review_note": note,
                },
                tenant_override=request["tenant_id"],
            )
            return {
                "id": request_id,
                "agent_id": request["agent_id"],
                "project_id": request["project_id"],
                "status": decision,
                "reviewed_by_member_id": a["id"],
                "reviewed_at": ts,
                "review_note": note,
            }

    @app.post("/api/v1/agent-project-binding-requests/{request_id}/approve")
    def approve_agent_project_binding(
        request_id: str, body: dict = None, authorization: str = Header(default="")
    ):
        return _review_agent_project_binding(
            request_id, "APPROVED", str((body or {}).get("review_note") or "")[:1000], authorization
        )

    @app.post("/api/v1/agent-project-binding-requests/{request_id}/reject")
    def reject_agent_project_binding(
        request_id: str, body: dict = None, authorization: str = Header(default="")
    ):
        return _review_agent_project_binding(
            request_id, "REJECTED", str((body or {}).get("review_note") or "")[:1000], authorization
        )

    @app.delete("/api/v1/agents/{agent_id}/projects/{project_id}")
    def unbind_agent(agent_id: str, project_id: str, authorization: str = Header(default="")):
        a = actor(authorization)
        require_member_actor(a)
        with conn() as c:
            begin_serialized_write(c)
            project = c.execute(
                "SELECT tenant_id,status FROM projects WHERE id=?", (project_id,)
            ).fetchone()
            if not project:
                raise HTTPException(404, "Project not found")
            if project["tenant_id"] != a.get("tenant_id", "tenant-default"):
                raise HTTPException(403, "Tenant isolation violation")
            if not is_admin(a):
                prow = c.execute(
                    "SELECT role FROM project_members WHERE project_id=? AND member_id=?",
                    (project_id, a["id"]),
                ).fetchone()
                if not prow or prow["role"] not in ("owner", "manager"):
                    raise HTTPException(403, "Project manager role required")
            # Resolve the Agent inside the caller's tenant before touching
            # assignments. A project manager may unbind an Agent from their
            # project, but must never mutate grants for another tenant's Agent.
            agent = c.execute(
                "SELECT id,tenant_id FROM agents WHERE id=? AND tenant_id=?",
                (agent_id, project["tenant_id"]),
            ).fetchone()
            if not agent:
                raise HTTPException(404, "Agent not found")
            # Serialize unbinding with new assignments by locking the binding
            # row first. Assignment creation takes this same lock before its
            # Task lock, so either it commits first and is revoked below, or
            # it observes the deleted binding and is rejected.
            binding_lock_sql = """SELECT agent_id FROM agent_project_bindings
                WHERE agent_id=? AND project_id=? AND tenant_id=?"""
            if DATABASE_URL.startswith(("postgresql://", "postgres://")):
                binding_lock_sql += " FOR UPDATE"
            c.execute(binding_lock_sql, (agent_id, project_id, project["tenant_id"])).fetchone()
            affected_task_ids = [
                row["task_id"]
                for row in c.execute(
                    """SELECT task_id FROM agent_task_assignments
                    WHERE agent_id=? AND project_id=? AND tenant_id=? AND status IN ('ASSIGNED','ACCEPTED')
                ORDER BY task_id""",
                    (agent_id, project_id, project["tenant_id"]),
                ).fetchall()
            ]
            for affected_task_id in affected_task_ids:
                _lock_agent_policy_task(c, affected_task_id)
            # Project binding is discovery/legacy-assignment state only.
            # Task Execution Grants and Collaboration Grants are independent,
            # explicit task/session authorizations and survive this unbind.
            active_assignments = c.execute(
                """SELECT id,task_id FROM agent_task_assignments
                WHERE agent_id=? AND project_id=? AND tenant_id=? AND status IN ('ASSIGNED','ACCEPTED')""",
                (agent_id, project_id, project["tenant_id"]),
            ).fetchall()
            ts = now()
            for assignment in active_assignments:
                c.execute(
                    """UPDATE agent_task_assignments
                    SET status='REVOKED',revoked_at=?,updated_at=?
                    WHERE id=? AND status IN ('ASSIGNED','ACCEPTED')""",
                    (ts, ts, assignment["id"]),
                )
                event(
                    c,
                    "task.agent_assignment_revoked",
                    a["id"],
                    assignment["task_id"],
                    {
                        "assignment_id": assignment["id"],
                        "agent_id": agent_id,
                        "reason": "Agent unbound from project",
                    },
                )
            c.execute(
                "DELETE FROM agent_project_bindings WHERE agent_id=? AND project_id=? AND tenant_id=?",
                (agent_id, project_id, project["tenant_id"]),
            )
            event(
                c,
                "agent.project.unbound",
                a["id"],
                None,
                {
                    "agent_id": agent_id,
                    "project_id": project_id,
                    "revoked_assignment_count": len(active_assignments),
                    "revoked_execution_grant_count": 0,
                    "revoked_collaboration_grant_count": 0,
                },
            )
            return {
                "status": "UNBOUND",
                "revoked_assignment_count": len(active_assignments),
                "revoked_execution_grant_count": 0,
                "revoked_collaboration_grant_count": 0,
            }
