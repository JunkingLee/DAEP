from fastapi import HTTPException

from app.core.database.connection import DATABASE_URL


def require_member_actor(a):
    if a.get("actor_type") != "MEMBER":
        raise HTTPException(403, "Human Member authentication required for Agent management")


def require_agent_owner(c, agent_id, a, is_admin):
    require_member_actor(a)
    row = c.execute(
        "SELECT * FROM agents WHERE id=? AND tenant_id=?",
        (agent_id, a.get("tenant_id", "tenant-default")),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Agent not found")
    if not is_admin(a) and row["owner_member_id"] != a["id"]:
        raise HTTPException(403, "Agent owner permission required")
    return row


def lock_agent_identity(c, agent_id, tenant_id):
    """Serialize token lifecycle transitions for one Agent identity."""
    sql = "SELECT id FROM agents WHERE id=? AND tenant_id=?"
    if DATABASE_URL.startswith(("postgresql://", "postgres://")):
        sql += " FOR UPDATE"
    return c.execute(sql, (agent_id, tenant_id)).fetchone()


def update_agent_identity(c, agent_id, member_id, *, name, description, status, now, event, lock_task):
    """Run inside the caller’s transaction after locking and authorizing the Agent."""
    stamp = now()
    if status == "DISABLED":
        task_ids = [
            x["task_id"]
            for x in c.execute(
                """SELECT task_id FROM agent_task_grants
            WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')
            UNION SELECT task_id FROM agent_collaboration_grants
            WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')
            ORDER BY task_id""",
                (agent_id, agent_id),
            ).fetchall()
        ]
        for task_id in task_ids:
            lock_task(c, task_id)
    c.execute(
        "UPDATE agents SET name=?,description=?,status=?,updated_at=? WHERE id=?",
        (name, description, status, stamp, agent_id),
    )
    revoked_assignment_count = 0
    if status == "DISABLED":
        c.execute(
            "UPDATE agent_tokens SET status='REVOKED',revoked_at=? WHERE agent_id=? AND status='ACTIVE'",
            (stamp, agent_id),
        )
        assignments = c.execute(
            """SELECT id,task_id FROM agent_task_assignments
            WHERE agent_id=? AND status IN ('ASSIGNED','ACCEPTED')""",
            (agent_id,),
        ).fetchall()
        for assignment in assignments:
            c.execute(
                """UPDATE agent_task_assignments SET status='REVOKED',revoked_at=?,updated_at=?
                WHERE id=? AND status IN ('ASSIGNED','ACCEPTED')""",
                (stamp, stamp, assignment["id"]),
            )
            event(
                c,
                "task.agent_assignment_revoked",
                member_id,
                assignment["task_id"],
                {
                    "assignment_id": assignment["id"],
                    "agent_id": agent_id,
                    "reason": "Agent identity disabled",
                },
            )
        revoked_assignment_count = len(assignments)
        grants = c.execute(
            """SELECT id,task_id FROM agent_task_grants
            WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
            (agent_id,),
        ).fetchall()
        for grant in grants:
            c.execute(
                """UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=?,
                revoked_by_member_id=?,revoke_reason='Agent identity disabled'
                WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                (stamp, stamp, member_id, grant["id"]),
            )
            event(
                c,
                "agent.task_grant.revoked",
                member_id,
                grant["task_id"],
                {"grant_id": grant["id"], "agent_id": agent_id, "reason": "Agent identity disabled"},
            )
        revoked_grant_count = len(grants)
        collaboration_grants = c.execute(
            """SELECT id,task_id,session_id FROM agent_collaboration_grants
            WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
            (agent_id,),
        ).fetchall()
        for grant in collaboration_grants:
            c.execute(
                """UPDATE agent_collaboration_grants SET status='REVOKED',revoked_at=?,
                updated_at=?,revoked_by_member_id=?,revoke_reason='Agent identity disabled'
                WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
                (stamp, stamp, member_id, grant["id"]),
            )
            event(
                c,
                "agent.collaboration_grant.revoked",
                member_id,
                grant["task_id"],
                {
                    "grant_id": grant["id"],
                    "session_id": grant["session_id"],
                    "agent_id": agent_id,
                    "reason": "Agent identity disabled",
                },
            )
        revoked_collaboration_grant_count = len(collaboration_grants)
    else:
        revoked_grant_count = 0
        revoked_collaboration_grant_count = 0
    event(
        c,
        "agent.updated",
        member_id,
        None,
        {
            "agent_id": agent_id,
            "status": status,
            "revoked_assignment_count": revoked_assignment_count,
            "revoked_grant_count": revoked_grant_count,
            "revoked_collaboration_grant_count": revoked_collaboration_grant_count,
        },
    )
    return dict(
        c.execute(
            "SELECT id,name,description,status,owner_member_id,created_at,updated_at,last_seen_at FROM agents WHERE id=?",
            (agent_id,),
        ).fetchone()
    )
