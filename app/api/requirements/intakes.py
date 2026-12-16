"""Human-owned intake queue for explicitly assigned local Agents."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets
import uuid

from fastapi import Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

CLAIM_MINUTES = 30
BASE = "/api/v1/projects/{pid}/requirement-intakes"

VIEW = """SELECT i.id,i.title,i.description,i.source_reference,
                 CASE WHEN i.status IN ('ASSIGNED','IN_ANALYSIS') AND (b.agent_id IS NULL OR NOT COALESCE(ag.status='ACTIVE' AND m.password_status='ACTIVE',false))
                      THEN 'WAITING' ELSE i.status END AS status,i.created_at,
                 i.created_by,i.assigned_agent_id,ag.name AS assigned_agent_name,
                 i.claim_expires_at,i.last_error,a.id AS analysis_id,a.status AS analysis_status,
                 l.requirement_id
          FROM requirement_intakes i
          LEFT JOIN agents ag ON ag.id=i.assigned_agent_id AND ag.tenant_id=i.tenant_id
          LEFT JOIN members m ON m.id=ag.owner_member_id AND m.tenant_id=i.tenant_id
          LEFT JOIN agent_project_bindings b ON b.agent_id=ag.id AND b.project_id=i.project_id
            AND b.tenant_id=i.tenant_id AND b.status='ACTIVE'
          LEFT JOIN LATERAL (
              SELECT id,status FROM requirement_analyses
              WHERE tenant_id=i.tenant_id AND project_id=i.project_id
                AND (id=i.analysis_id OR root_analysis_id=i.analysis_id)
              ORDER BY version DESC LIMIT 1
          ) a ON true
          LEFT JOIN requirement_analysis_links l ON l.analysis_id=a.id
            AND l.tenant_id=i.tenant_id AND l.project_id=i.project_id"""

ELIGIBLE = """SELECT ag.id,ag.name FROM agents ag
              JOIN agent_project_bindings b ON b.agent_id=ag.id AND b.tenant_id=ag.tenant_id
              JOIN members m ON m.id=ag.owner_member_id AND m.tenant_id=ag.tenant_id
              WHERE b.project_id=? AND ag.tenant_id=? AND ag.status='ACTIVE'
                AND b.status='ACTIVE' AND m.password_status='ACTIVE'"""


class IntakeIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=10000)
    source_reference: str = Field("", max_length=2048)


class AssignmentIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=128)


class ReleaseIn(BaseModel):
    claim_token: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=1000)

    @field_validator("reason")
    @classmethod
    def require_reason(cls, value):
        if not value.strip():
            raise ValueError("Failure reason is required")
        return value.strip()


def get_locked(c, tenant, pid, intake_id):
    row = c.execute(
        "SELECT * FROM requirement_intakes WHERE tenant_id=? AND project_id=? AND id=? FOR UPDATE",
        (tenant, pid, intake_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Requirement intake not found")
    return row


def require_eligible(c, tenant, pid, agent_id):
    if not c.execute(ELIGIBLE + " AND ag.id=?", (pid, tenant, agent_id)).fetchone():
        raise HTTPException(403, "Active project Agent binding required")


def require_claim(row, agent_id, claim_token):
    if row["assigned_agent_id"] != agent_id or not hmac.compare_digest(
        row["claim_token"] or "", claim_token or ""
    ) or not claim_token:
        raise HTTPException(403, "Requirement intake belongs to another assignment")


def claim_expired(row):
    value = row["claim_expires_at"]
    return not value or datetime.fromisoformat(value) <= datetime.now(timezone.utc)


def digest_submission(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def register_requirement_intake_routes(app, conn, actor, require_project_access, event, now):
    def scope(c, pid, current, *, kind="MEMBER", manage=False, mutate=False):
        if current.get("actor_type") != kind:
            raise HTTPException(403, "Authenticated actor of the required type is needed")
        require_project_access(c, pid, current, write=manage)
        sql = "SELECT tenant_id,status FROM projects WHERE id=?"
        if mutate:
            sql += " FOR SHARE"
        project = c.execute(sql, (pid,)).fetchone()
        if not project:
            raise HTTPException(404, "Project not found")
        if mutate and project["status"] == "CLOSED":
            raise HTTPException(409, "Project is closed")
        return project["tenant_id"]

    def one(c, tenant, pid, intake_id):
        return dict(c.execute(
            VIEW + " WHERE i.tenant_id=? AND i.project_id=? AND i.id=?",
            (tenant, pid, intake_id),
        ).fetchone())

    def audit(c, tenant, pid, intake_id, current, action, **extra):
        event(c, "requirement.intake." + action, current["id"], None,
              {"project_id": pid, "intake_id": intake_id, **extra}, tenant_override=tenant)

    @app.get(BASE)
    def list_intakes(pid: str, authorization: str = Header(None)):
        current = actor(authorization)
        with conn() as c:
            tenant = scope(c, pid, current)
            rows = c.execute(VIEW + """ WHERE i.tenant_id=? AND i.project_id=?
                ORDER BY CASE WHEN i.status='ANALYZED' THEN 1 ELSE 0 END,i.created_at DESC,i.id DESC
                LIMIT 100""", (tenant, pid)).fetchall()
            return {"items": [dict(row) for row in rows]}

    @app.post(BASE)
    def create_intake(pid: str, body: IntakeIn, authorization: str = Header(None),
                      idempotency_key: str | None = Header(None, max_length=120)):
        current = actor(authorization)
        with conn() as c:
            tenant = scope(c, pid, current, mutate=True)
            intake_id = "rqi_" + uuid.uuid4().hex
            inserted = c.execute("""INSERT INTO requirement_intakes
                (id,tenant_id,project_id,title,description,source_reference,created_by,created_at,request_key)
                VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT (tenant_id,project_id,created_by,request_key)
                DO NOTHING RETURNING id""",
                (intake_id,tenant,pid,body.title,body.description,body.source_reference,
                 current["id"],now(),idempotency_key)).fetchone()
            if inserted:
                audit(c, tenant, pid, intake_id, current, "created")
            else:
                existing = c.execute("""SELECT id,title,description,source_reference FROM requirement_intakes
                    WHERE tenant_id=? AND project_id=? AND created_by=? AND request_key=?""",
                    (tenant,pid,current["id"],idempotency_key)).fetchone()
                if not existing or any(existing[key] != value for key,value in body.model_dump().items()):
                    raise HTTPException(409, "Idempotency key was used for a different intake")
                intake_id = existing["id"]
            return one(c, tenant, pid, intake_id)

    @app.get(BASE + "/eligible-agents")
    def eligible_agents(pid: str, authorization: str = Header(None)):
        current = actor(authorization)
        with conn() as c:
            tenant = scope(c, pid, current, manage=True)
            rows = c.execute(ELIGIBLE + " ORDER BY ag.name,ag.id", (pid, tenant)).fetchall()
            return {"items": [dict(row) for row in rows]}

    @app.post(BASE + "/{intake_id}/assign")
    def assign_intake(pid: str, intake_id: str, body: AssignmentIn, authorization: str = Header(None)):
        current = actor(authorization)
        with conn() as c:
            tenant = scope(c, pid, current, manage=True, mutate=True)
            row = get_locked(c, tenant, pid, intake_id)
            if row["status"] == "ANALYZED":
                raise HTTPException(409, "Completed intakes cannot be reassigned")
            if row["status"] == "IN_ANALYSIS" and not claim_expired(row) and c.execute(
                ELIGIBLE + " AND ag.id=?", (pid,tenant,row["assigned_agent_id"])
            ).fetchone():
                raise HTTPException(409, "Wait for the active claim to finish or expire")
            require_eligible(c, tenant, pid, body.agent_id)
            if row["status"] != "ASSIGNED" or row["assigned_agent_id"] != body.agent_id:
                c.execute("""UPDATE requirement_intakes SET status='ASSIGNED', assigned_agent_id=?,
                    claim_token=NULL, claim_expires_at=NULL, last_error=NULL WHERE id=?""",
                    (body.agent_id,intake_id))
                audit(c, tenant, pid, intake_id, current, "assigned", agent_id=body.agent_id)
            return one(c, tenant, pid, intake_id)

    @app.get(BASE + "/assigned")
    def assigned_intakes(pid: str, authorization: str = Header(None)):
        current = actor(authorization)
        with conn() as c:
            tenant = scope(c, pid, current, kind="AGENT")
            require_eligible(c, tenant, pid, current["agent_id"])
            project = c.execute("SELECT status FROM projects WHERE id=?", (pid,)).fetchone()
            if not project or project["status"] == "CLOSED":
                return {"items": []}
            rows = c.execute(VIEW + """ WHERE i.tenant_id=? AND i.project_id=? AND i.assigned_agent_id=?
                AND (i.status='ASSIGNED' OR (i.status='IN_ANALYSIS' AND i.claim_expires_at>?))
                ORDER BY i.created_at,i.id LIMIT 100""", (tenant, pid, current["agent_id"], now())).fetchall()
            return {"items": [dict(row) for row in rows]}

    @app.post(BASE + "/{intake_id}/claim")
    def claim_intake(pid: str, intake_id: str, authorization: str = Header(None)):
        current = actor(authorization)
        with conn() as c:
            tenant = scope(c, pid, current, kind="AGENT", mutate=True)
            agent_id = current["agent_id"]
            require_eligible(c, tenant, pid, agent_id)
            row = get_locked(c, tenant, pid, intake_id)
            if row["assigned_agent_id"] != agent_id:
                raise HTTPException(403, "Requirement intake has not been assigned to this Agent")
            if row["status"] == "ASSIGNED":
                token = secrets.token_urlsafe(32)
                expires = (datetime.now(timezone.utc) + timedelta(minutes=CLAIM_MINUTES)).isoformat()
                c.execute("""UPDATE requirement_intakes SET status='IN_ANALYSIS',claim_token=?,
                    claim_expires_at=? WHERE id=?""", (token,expires,intake_id))
                audit(c, tenant, pid, intake_id, current, "claimed", agent_id=agent_id)
            elif row["status"] == "IN_ANALYSIS" and not claim_expired(row):
                token = row["claim_token"]
            else:
                raise HTTPException(409, "Claim expired or completed; ask a project manager to reassign")
            return {**one(c, tenant, pid, intake_id), "claim_token": token}

    @app.post(BASE + "/{intake_id}/release")
    def release_intake(pid: str, intake_id: str, body: ReleaseIn, authorization: str = Header(None)):
        current = actor(authorization)
        with conn() as c:
            tenant = scope(c, pid, current, kind="AGENT", mutate=True)
            agent_id = current["agent_id"]
            require_eligible(c, tenant, pid, agent_id)
            row = get_locked(c, tenant, pid, intake_id)
            require_claim(row, agent_id, body.claim_token)
            if row["status"] != "IN_ANALYSIS":
                raise HTTPException(409, "Only a claimed intake can be released")
            c.execute("""UPDATE requirement_intakes SET status='WAITING', assigned_agent_id=NULL,
                claim_token=NULL, claim_expires_at=NULL,last_error=? WHERE id=?""", (body.reason,intake_id))
            audit(c, tenant, pid, intake_id, current, "released", agent_id=agent_id)
            return one(c, tenant, pid, intake_id)
