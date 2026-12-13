"""Tenant-aware audit event persistence primitives."""

import json
import uuid

from fastapi import HTTPException


def build_event_service(*, now, agent_ctx):
    """Build the audit writer against the application clock and Agent context.

    The caller owns the database connection and transaction. This service only
    writes through the supplied cursor, preserving the surrounding transaction.
    """

    def event(c, typ, member, task, payload, key=None, tenant_override=None):
        eid = "evt_" + uuid.uuid4().hex
        tenant = tenant_override or "tenant-default"
        if not tenant_override and task:
            rr = c.execute(
                "SELECT p.tenant_id FROM tasks t "
                "JOIN requirements r ON r.id=t.requirement_id "
                "JOIN projects p ON p.id=r.project_id WHERE t.id=?",
                (task,),
            ).fetchone()
            if rr:
                tenant = rr["tenant_id"]
        elif not tenant_override and member:
            rr = c.execute(
                "SELECT tenant_id FROM members WHERE id=?", (member,)
            ).fetchone()
            if rr:
                tenant = rr["tenant_id"]

        agent_id = agent_ctx.get()
        audit_payload = dict(payload or {})
        audit_payload.setdefault("actor_type", "AGENT" if agent_id else "MEMBER")
        if agent_id:
            audit_payload.setdefault("agent_id", agent_id)

        # Agent actions are attributed to the Agent identity, never to its
        # owner's member row.
        actor_member_id = None if agent_id else member
        payload_json = json.dumps(audit_payload)
        if key:
            c.execute(
                "INSERT INTO events(id,event_type,actor_member_id,task_id,payload,"
                "created_at,idempotency_key,tenant_id) "
                "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(idempotency_key) DO NOTHING",
                (eid, typ, actor_member_id, task, payload_json, now(), key, tenant),
            )
            prior = c.execute(
                "SELECT id,payload FROM events WHERE idempotency_key=?", (key,)
            ).fetchone()
            if prior:
                if prior["payload"] != payload_json:
                    raise HTTPException(
                        409, "Idempotency key was used with a different payload"
                    )
                return prior["id"]
        else:
            c.execute(
                "INSERT INTO events(id,event_type,actor_member_id,task_id,payload,"
                "created_at,idempotency_key,tenant_id) VALUES(?,?,?,?,?,?,?,?)",
                (eid, typ, actor_member_id, task, payload_json, now(), key, tenant),
            )
        return eid

    return event
