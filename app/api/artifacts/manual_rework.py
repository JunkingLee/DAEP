"""Explicit task Artifact Version rework; never a Workflow Agent execution."""
from datetime import datetime, timedelta
import json
from uuid import uuid4

from fastapi import Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field


class OpenManualReworkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    responsible_member_id: str = Field(min_length=1, max_length=120)


def _utc_timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.utcoffset() == timedelta(0) else None


def _run_starts(c, tenant_id, project_id, task_id):
    rows = c.execute("""SELECT id,started_at FROM workflow_runs
        WHERE tenant_id=? AND project_id=? AND task_id=?""", (tenant_id, project_id, task_id)).fetchall()
    starts = [(row["id"], _utc_timestamp(row["started_at"])) for row in rows]
    return starts if all(stamp is not None for _, stamp in starts) else []


def _unique_latest_run(starts):
    if not starts:
        return None
    latest = max(stamp for _, stamp in starts)
    matches = [run_id for run_id, stamp in starts if stamp == latest]
    return matches[0] if len(matches) == 1 else None


def historical_run_for_timestamp(starts, value):
    stamp = _utc_timestamp(value)
    if stamp is None or any(start == stamp for _, start in starts):
        # Historical events at a Run boundary have no reliable ordering.
        return None
    return _unique_latest_run([(run_id, start) for run_id, start in starts if start < stamp])


def latest_task_run_id(c, tenant_id, project_id, task_id):
    return _unique_latest_run(_run_starts(c, tenant_id, project_id, task_id))


def verified_source_run(starts, submission_payload, review_payload, created_at, reviewed_at):
    current = _unique_latest_run(starts)
    if not current:
        return None
    if "workflow_run_id" in submission_payload and "workflow_run_id" in review_payload:
        return current if submission_payload["workflow_run_id"] == review_payload["workflow_run_id"] == current else None
    submitted = historical_run_for_timestamp(starts, created_at)
    reviewed = historical_run_for_timestamp(starts, reviewed_at)
    return current if (submitted == reviewed == current
        and submission_payload.get("workflow_run_id", current) == current
        and review_payload.get("workflow_run_id", current) == current) else None


def list_manual_reworks(c, tenant_id, project_id, *, task_id=None, run_id=None):
    if (task_id is None) == (run_id is None):
        raise ValueError("Select exactly one manual rework scope")
    scope = "m.task_id=?" if task_id is not None else "m.run_id=?"
    rows = c.execute(f"""SELECT m.id,m.task_id,m.run_id,m.source_version_id,m.source_review_event_id,
        m.source_review_reason,m.source_reviewed_by,m.source_reviewed_at,
        m.responsible_member_id,m.opened_at,m.opened_by,mem.name AS responsible_name,
        source.version_number AS source_version_number,
        d.replacement_version_id,d.linked_at,replacement.version_number AS replacement_version_number
        FROM artifact_manual_reworks m JOIN artifact_versions source ON source.id=m.source_version_id
        JOIN members mem ON mem.id=m.responsible_member_id AND mem.tenant_id=m.tenant_id
        LEFT JOIN artifact_manual_rework_deliveries d ON d.rework_id=m.id
          AND d.tenant_id=m.tenant_id AND d.project_id=m.project_id AND d.task_id=m.task_id
        LEFT JOIN artifact_versions replacement ON replacement.id=d.replacement_version_id
        WHERE m.tenant_id=? AND m.project_id=? AND {scope} ORDER BY m.opened_at DESC,m.id DESC""",
        (tenant_id, project_id, task_id if task_id is not None else run_id)).fetchall()
    return [{**dict(row), "status": "RESUBMITTED" if row["replacement_version_id"] else "OPEN"} for row in rows]


def validate_manual_rework_link(c, rework_id, tenant, pid, tid, actor):
    # The caller owns the Task lock shared by submissions and rework registration.
    row = c.execute("""SELECT m.id,m.run_id,m.responsible_member_id,d.replacement_version_id
        FROM artifact_manual_reworks m
        LEFT JOIN artifact_manual_rework_deliveries d ON d.rework_id=m.id
        WHERE m.id=? AND m.tenant_id=? AND m.project_id=? AND m.task_id=?""",
        (rework_id, tenant, pid, tid)).fetchone()
    if not row:
        raise HTTPException(409, "Manual rework does not belong to this task")
    if row["responsible_member_id"] != actor["id"]:
        raise HTTPException(403, "Only the responsible Member or their authorized Agent can link a replacement")
    if not c.execute("SELECT 1 FROM assignments WHERE task_id=? AND member_id=?",
                     (tid, row["responsible_member_id"])).fetchone():
        raise HTTPException(409, "The manual rework responsible Member is no longer assigned")
    if not row["run_id"] or row["run_id"] != latest_task_run_id(c, tenant, pid, tid):
        raise HTTPException(409, "Manual rework is tied to an earlier Workflow Run")
    if row["replacement_version_id"]:
        raise HTTPException(409, "Manual rework already has a replacement version")


def register_manual_rework_route(app, conn, actor, require_task_access, review_authorization, event, now):
    @app.post("/api/v1/artifact-versions/{version_id}/manual-rework")
    def open_manual_rework(version_id: str, body: OpenManualReworkIn, authorization: str = Header(None)):
        member = actor(authorization)
        if member.get("actor_type") != "MEMBER":
            raise HTTPException(403, "Human reviewer required")
        with conn() as c:
            source = c.execute("""SELECT v.task_id,p.id AS project_id,p.tenant_id
                FROM artifact_versions v JOIN tasks t ON t.id=v.task_id
                JOIN requirements r ON r.id=t.requirement_id JOIN projects p ON p.id=r.project_id
                WHERE v.id=? AND v.tenant_id=p.tenant_id""", (version_id,)).fetchone()
            if not source:
                raise HTTPException(404, "Artifact version not found")
            tid, pid, tenant = source["task_id"], source["project_id"], source["tenant_id"]
            require_task_access(c, tid, member)
            project = c.execute("SELECT status FROM projects WHERE id=? FOR SHARE", (pid,)).fetchone()
            if not project or project["status"] != "ACTIVE":
                raise HTTPException(409, "Project is closed")
            task = c.execute("SELECT status FROM tasks WHERE id=? FOR UPDATE", (tid,)).fetchone()
            version = c.execute("""SELECT agent_id,review_status,review_comment,reviewed_by_member_id,reviewed_at,created_at
                FROM artifact_versions WHERE id=? AND task_id=? AND tenant_id=?""",
                (version_id, tid, tenant)).fetchone()
            if not task or not version:
                raise HTTPException(404, "Artifact version not found")
            if not review_authorization(c, pid, tid, version["agent_id"], member):
                raise HTTPException(403, "Reviewer role required")
            existing = next((row for row in list_manual_reworks(c, tenant, pid, task_id=tid)
                             if row["source_version_id"] == version_id), None)
            if existing:
                if existing["responsible_member_id"] != body.responsible_member_id:
                    raise HTTPException(409, "This rejection already has a manual rework with a different owner")
                return existing
            if task["status"] in ("DONE", "CANCELLED", "CLOSED", "ARCHIVED"):
                raise HTTPException(409, "Manual rework requires an open Task")
            latest = c.execute("""SELECT id FROM artifact_versions WHERE task_id=? AND tenant_id=?
                ORDER BY version_number DESC LIMIT 1""", (tid, tenant)).fetchone()
            if not latest or latest["id"] != version_id or version["review_status"] != "REJECTED":
                raise HTTPException(409, "Manual rework requires the latest rejected Artifact Version")
            if not c.execute("""SELECT 1 FROM assignments a JOIN members m ON m.id=a.member_id
                JOIN project_members pm ON pm.project_id=? AND pm.member_id=m.id
                WHERE a.task_id=? AND m.id=? AND m.tenant_id=? AND m.password_status='ACTIVE'""",
                (pid, tid, body.responsible_member_id, tenant)).fetchone():
                raise HTTPException(422, "Choose an active Member assigned to this task")
            source_event = c.execute("""SELECT id,actor_member_id,payload FROM events
                WHERE tenant_id=? AND task_id=? AND event_type='artifact.version.reviewed'
                    AND payload::jsonb->>'artifact_version_id'=? AND payload::jsonb->>'decision'='REJECT'
                ORDER BY created_at DESC,id DESC LIMIT 1""", (tenant, tid, version_id)).fetchone()
            if (not source_event or not version["review_comment"] or not version["reviewed_at"]
                    or source_event["actor_member_id"] != version["reviewed_by_member_id"]
                    or json.loads(source_event["payload"]).get("comment") != version["review_comment"]):
                raise HTTPException(409, "The original rejection does not have a matching review record")
            submission_event = c.execute("""SELECT payload FROM events WHERE tenant_id=? AND task_id=?
                AND event_type='artifact.submitted' AND payload::jsonb->>'artifact_version_id'=?
                ORDER BY created_at DESC,id DESC LIMIT 1""", (tenant, tid, version_id)).fetchone()
            submission_payload = json.loads(submission_event["payload"]) if submission_event else {}
            review_payload = json.loads(source_event["payload"])
            run_id = verified_source_run(_run_starts(c, tenant, pid, tid), submission_payload, review_payload,
                                        version["created_at"], version["reviewed_at"])
            if not submission_event or not run_id:
                raise HTTPException(409, "The rejected version belongs to an earlier or unverified Workflow Run")
            rid, stamp = "mrw_" + uuid4().hex, now()
            c.execute("""INSERT INTO artifact_manual_reworks
                (id,tenant_id,project_id,task_id,run_id,source_version_id,source_review_event_id,
                 source_review_reason,source_reviewed_by,source_reviewed_at,responsible_member_id,opened_by,opened_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (rid, tenant, pid, tid, run_id, version_id, source_event["id"], version["review_comment"],
                 version["reviewed_by_member_id"], version["reviewed_at"], body.responsible_member_id,
                 member["id"], stamp))
            event(c, "artifact.manual_rework.opened", member["id"], tid, {
                "manual_rework_id": rid, "source_version_id": version_id,
                "source_review_event_id": source_event["id"], "workflow_run_id": run_id,
                "responsible_member_id": body.responsible_member_id,
            }, tenant_override=tenant)
            return next(row for row in list_manual_reworks(c, tenant, pid, task_id=tid) if row["id"] == rid)
