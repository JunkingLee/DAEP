import hashlib
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone


def _token():
    return "daep_at_" + secrets.token_urlsafe(36)


def hash_agent_token(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def _agent_token_expiry(timestamp):
    """Return the default Agent Token expiry; legacy NULL expiries remain valid."""
    raw_days = os.getenv("DAEP_AGENT_TOKEN_TTL_DAYS", "90")
    try:
        ttl_days = int(raw_days)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("DAEP_AGENT_TOKEN_TTL_DAYS must be a positive integer") from exc
    if ttl_days <= 0:
        raise RuntimeError("DAEP_AGENT_TOKEN_TTL_DAYS must be a positive integer")
    issued_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if issued_at.tzinfo is None:
        issued_at = issued_at.replace(tzinfo=timezone.utc)
    return (issued_at + timedelta(days=ttl_days)).isoformat()


def issue_agent_token(c, agent_id, timestamp, tenant_id):
    raw = _token()
    expires_at = _agent_token_expiry(timestamp)
    c.execute(
        "UPDATE agent_tokens SET status='REVOKED',revoked_at=? WHERE agent_id=? AND status='ACTIVE'",
        (timestamp, agent_id),
    )
    tid = "agtok_" + uuid.uuid4().hex
    c.execute(
        "INSERT INTO agent_tokens(id,agent_id,tenant_id,token_hash,status,created_at,expires_at) VALUES(?,?,?,?,?,?,?)",
        (tid, agent_id, tenant_id, hash_agent_token(raw), "ACTIVE", timestamp, expires_at),
    )
    return raw, tid, expires_at


def revoke_agent_access(c, agent_id, member_id, *, now, event, lock_task):
    """Run inside the caller’s transaction after locking and authorizing the Agent."""
    task_ids = [
        x["task_id"]
        for x in c.execute(
            """SELECT DISTINCT task_id FROM agent_task_grants
        WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED') ORDER BY task_id""",
            (agent_id,),
        ).fetchall()
    ]
    for task_id in task_ids:
        lock_task(c, task_id)
    ts = now()
    c.execute(
        "UPDATE agent_tokens SET status='REVOKED',revoked_at=? WHERE agent_id=? AND status='ACTIVE'",
        (ts, agent_id),
    )
    grants = c.execute(
        """SELECT id,task_id FROM agent_task_grants
        WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
        (agent_id,),
    ).fetchall()
    for grant in grants:
        c.execute(
            """UPDATE agent_task_grants SET status='REVOKED',revoked_at=?,updated_at=?,
            revoked_by_member_id=?,revoke_reason='Agent token revoked'
            WHERE id=? AND status IN ('AUTHORIZED','ACCEPTED')""",
            (ts, ts, member_id, grant["id"]),
        )
        event(
            c,
            "agent.task_grant.revoked",
            member_id,
            grant["task_id"],
            {"grant_id": grant["id"], "agent_id": agent_id, "reason": "Agent token revoked"},
        )

    assignments = c.execute(
        """SELECT id,task_id,project_id FROM agent_task_assignments
        WHERE agent_id=? AND status IN ('ASSIGNED','ACCEPTED')""",
        (agent_id,),
    ).fetchall()
    for assignment in assignments:
        c.execute(
            """UPDATE agent_task_assignments SET status='REVOKED',revoked_at=?,updated_at=?
            WHERE id=? AND status IN ('ASSIGNED','ACCEPTED')""",
            (ts, ts, assignment["id"]),
        )
        event(
            c,
            "task.agent_assignment_revoked",
            member_id,
            assignment["task_id"],
            {
                "assignment_id": assignment["id"],
                "agent_id": agent_id,
                "reason": "Agent token explicitly revoked",
            },
        )
    event(
        c,
        "agent.token.revoked",
        member_id,
        None,
        {
            "agent_id": agent_id,
            "revoked_assignment_count": len(assignments),
            "revoked_grant_count": len(grants),
        },
    )
    return {
        "agent_id": agent_id,
        "status": "REVOKED",
        "revoked_assignment_count": len(assignments),
        "revoked_grant_count": len(grants),
    }
