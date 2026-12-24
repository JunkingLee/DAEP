"""Serialize offer creation vs project closure without adding UPDATE rights to assignees."""
from datetime import datetime
from fastapi import HTTPException


def scope_lock(c, pid, *, closing):
    # Namespace is part of the lock key; a rare hash collision serializes unrelated
    # projects only. Never take this lock from ordinary GETs or after an offer lock.
    fn = "pg_advisory_xact_lock" if closing else "pg_advisory_xact_lock_shared"
    c.execute("SELECT " + fn + "(hashtextextended(?,0))", ("daep:project:delegation-close:" + pid,))


def pending_at_close(c, pid, tenant, actor_id, stamp, event):
    clock = datetime.fromisoformat(stamp)
    unresolved, invalid_scope = [], False
    rows = c.execute("""SELECT d.id,d.task_id,d.expires_at,
        (d.tenant_id=? AND EXISTS (
            SELECT 1 FROM tasks t JOIN requirements r ON r.id=t.requirement_id
            WHERE t.id=d.task_id AND r.project_id=d.project_id
        )) AS anchored FROM task_delegations d WHERE d.project_id=? AND d.status='PENDING'
        ORDER BY d.id FOR UPDATE OF d""", (tenant, pid)).fetchall()
    for row in rows:
        if not row["anchored"]:
            # Do not expose corrupted cross-scope identifiers or permit closure.
            invalid_scope = True
            continue
        try:
            expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
            expired = expires.tzinfo is not None and expires <= clock
        except (AttributeError, TypeError, ValueError):
            expired = False
        if not expired:
            unresolved.append(row["id"])
            continue
        changed = c.execute("""UPDATE task_delegations SET status='EXPIRED',updated_at=?
            WHERE id=? AND tenant_id=? AND project_id=? AND task_id=? AND status='PENDING'""",
            (stamp, row["id"], tenant, pid, row["task_id"])).rowcount
        if changed != 1:
            raise HTTPException(409, "Delegation changed during closure")
        event(c, "task.delegation.expired", actor_id, row["task_id"], {"delegation_id": row["id"]},
              tenant_override=tenant)
    if unresolved or invalid_scope:
        blocker = {"type": "pending_delegations", "ids": unresolved}
        if invalid_scope:
            blocker["scope_requires_verification"] = True
        return blocker
    return None
