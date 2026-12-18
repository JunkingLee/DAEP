"""Explicit human Task delivery after a published Workflow Run completes."""
import json

from app.core.technical_acceptance import lock_technical_requirement, require_confirmed_technical_delivery

from fastapi import Header, HTTPException
from pydantic import BaseModel, Field

from app.workflow.engine.governance import enforce_project_gate
from app.workflow.stores.runs import workflow_snapshot_digest


class FinalizeDeliveryIn(BaseModel):
    comment: str = Field(default="", max_length=4000)


def latest_run_id(c, tenant, project_id, task_id):
    row = c.execute("""SELECT id FROM workflow_runs WHERE tenant_id=? AND project_id=? AND task_id=?
                     ORDER BY started_at DESC,id DESC LIMIT 1""", (tenant,project_id,task_id)).fetchone()
    return row["id"] if row else None


def enforce_published_run_complete(c, run):
    if not run["workflow_version_id"] or run["status"] != "COMPLETED":
        raise HTTPException(409, "A completed published Workflow Run is required")
    tenant, rid = run["tenant_id"], run["id"]
    version = c.execute("""SELECT snapshot_sha256 FROM workflow_versions
        WHERE tenant_id=? AND project_id=? AND id=?""",
        (tenant,run["project_id"],run["workflow_version_id"])).fetchone()
    try:
        digest = workflow_snapshot_digest(run["workflow_snapshot_json"])
        snapshot = json.loads(run["workflow_snapshot_json"])
        stage = next((s for s in snapshot if s["key"] == run["current_stage_key"]), None)
    except (TypeError, ValueError, KeyError):
        raise HTTPException(409, "Workflow Run snapshot is not valid") from None
    if not version or version["snapshot_sha256"] != digest or run["workflow_snapshot_sha256"] != digest:
        raise HTTPException(409, "Workflow Run snapshot does not match its published version")

    # Published graphs can end at a custom node key. A valid terminal
    # execution, not the string DONE, is the prerequisite for Task delivery.
    final_step = c.execute("""SELECT status,step_definition_snapshot_json FROM workflow_step_instances
        WHERE tenant_id=? AND workflow_run_id=? AND step_key=?
        ORDER BY COALESCE(started_at,updated_at) DESC,updated_at DESC,id DESC LIMIT 1""",
        (tenant,rid,run["current_stage_key"])).fetchone()
    try:
        terminal_definition = json.loads(final_step["step_definition_snapshot_json"]) if final_step else None
    except (TypeError, ValueError):
        terminal_definition = None
    if (not stage or stage.get("next_keys") or ((stage.get("node_config") or {}).get("gate") or {}).get("enabled")
            or not final_step or final_step["status"] != "COMPLETED" or not run["completed_at"]
            or terminal_definition != stage):
        raise HTTPException(409, "Published Workflow has no confirmed terminal step")
    if c.execute("""SELECT 1 FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=?
                    AND status IN ('PENDING','READY','RUNNING','PAUSED') LIMIT 1""", (tenant,rid)).fetchone() or c.execute(
        """SELECT 1 FROM workflow_gate_instances WHERE tenant_id=? AND workflow_run_id=?
           AND status='WAITING' LIMIT 1""", (tenant,rid)
    ).fetchone():
        raise HTTPException(409, "Workflow still has an unfinished step or gate")

    # Rework history still contains rejected attempts. Revalidate the
    # completed Agent steps, not historical rejected/superseded attempts.
    blocked = c.execute("""SELECT s.id FROM workflow_step_instances s
        WHERE s.tenant_id=? AND s.workflow_run_id=? AND s.status='COMPLETED'
          AND s.step_definition_snapshot_json::jsonb #>> '{node_config,node_type}' = 'AGENT'
          AND NOT EXISTS (
              SELECT 1 FROM workflow_agent_executions e
              WHERE e.tenant_id=s.tenant_id AND e.workflow_run_id=s.workflow_run_id
                AND e.step_instance_id=s.id AND e.project_id=? AND e.task_id=?
                AND e.superseded_by_execution_id IS NULL AND e.worker_outcome='SUCCEEDED'
                AND EXISTS (SELECT 1 FROM workflow_agent_execution_artifacts a
                            WHERE a.tenant_id=e.tenant_id AND a.execution_id=e.id)
                AND NOT EXISTS (SELECT 1 FROM workflow_agent_execution_artifacts a
                                WHERE a.tenant_id=e.tenant_id AND a.execution_id=e.id
                                  AND a.review_status IS DISTINCT FROM 'APPROVED')
          ) LIMIT 1""", (tenant,rid,run["project_id"],run["task_id"])).fetchone()
    if blocked:
        raise HTTPException(409, "Workflow Agent evidence is not fully human-approved")


def register_workflow_delivery_route(app, services, task_review_authorization, now):
    conn, actor, event = services.conn, services.actor, services.event
    require_project_access = services.access["require_project_access"]
    quality = services.quality

    def delivery_status(c, tenant, pid, run, member):
        if not run["workflow_version_id"] or run["status"] != "COMPLETED":
            return None
        task = c.execute("SELECT status FROM tasks WHERE id=?", (run["task_id"],)).fetchone()
        project = c.execute("SELECT status FROM projects WHERE id=?", (pid,)).fetchone()
        current = latest_run_id(c, tenant, pid, run["task_id"]) == run["id"]
        if not current or not task or task["status"] in ("CANCELLED", "CLOSED", "ARCHIVED"):
            return {"status": "UNAVAILABLE", "can_finalize": False}
        if task["status"] == "DONE":
            return {"status": "DONE", "can_finalize": False}
        return {"status": "PENDING", "can_finalize": bool(
            project and project["status"] == "ACTIVE"
            and task_review_authorization(c, pid, run["task_id"], member)
        )}

    @app.post("/api/v1/projects/{pid}/workflow-runs/{run_id}/finalize-delivery")
    def finalize_delivery(pid: str, run_id: str, body: FinalizeDeliveryIn, authorization: str = Header(None)):
        member = actor(authorization)
        if member.get("actor_type") != "MEMBER":
            raise HTTPException(403, "Human task reviewer required")
        with conn() as c:
            require_project_access(c, pid, member)
            project = c.execute("SELECT tenant_id,status FROM projects WHERE id=? FOR SHARE", (pid,)).fetchone()
            if not project or project["status"] != "ACTIVE":
                raise HTTPException(409, "Project is closed")
            tenant = project["tenant_id"]
            run = c.execute("""SELECT * FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=?""",
                            (tenant,pid,run_id)).fetchone()
            if not run:
                raise HTTPException(404, "Workflow Run not found")
            tid = run["task_id"]
            lock_technical_requirement(c, tid)
            task = c.execute("""SELECT t.status,t.progress FROM tasks t JOIN requirements r
                ON r.id=t.requirement_id WHERE t.id=? AND r.project_id=? FOR UPDATE OF t""", (tid,pid)).fetchone()
            if not task:
                raise HTTPException(404, "Workflow task not found")
            source = task_review_authorization(c, pid, tid, member)
            if not source:
                raise HTTPException(403, "Reviewer role required")
            if latest_run_id(c, tenant, pid, tid) != run_id or c.execute("""SELECT 1 FROM workflow_runs
                WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'""", (tenant,pid,tid)).fetchone():
                raise HTTPException(409, "Only the latest completed Run can finalize this task")
            enforce_published_run_complete(c, run)

            key = f"published-delivery:{run_id}"
            prior = c.execute("SELECT id FROM events WHERE tenant_id=? AND task_id=? AND idempotency_key=?",
                              (tenant,tid,key)).fetchone()
            if prior and task["status"] == "DONE":
                return {"task_id":tid,"status":"DONE","progress":100,"event_id":prior["id"],"idempotent_replay":True}
            if prior or task["status"] in ("DONE", "CANCELLED", "CLOSED", "ARCHIVED"):
                raise HTTPException(409, "Task is already terminal; no delivery changes were made")

            evidence = c.execute("""SELECT id,version_number,review_status,created_at FROM artifact_versions
                WHERE task_id=? ORDER BY version_number DESC LIMIT 1""",(tid,)).fetchone()
            if not evidence or evidence["review_status"] != "APPROVED" or evidence["created_at"] < run["started_at"]:
                raise HTTPException(409, "The latest Task artifact version must be submitted for this Run and human-approved")
            require_confirmed_technical_delivery(c,tid,evidence["id"])
            report = quality["artifact_version_quality"](c, evidence["id"])
            if not report or report["status"] == "FAIL":
                raise HTTPException(409, "Artifact quality gate failed; task delivery is blocked")
            quality["enforce_required_artifact_types"](c, tid, report)
            quality["enforce_task_quality_stage"](c, tid, "DONE")
            quality["enforce_task_risk_resolution"](c, tid)

            for gate in c.execute("SELECT gate_key FROM project_gates WHERE project_id=?", (pid,)).fetchall():
                enforce_project_gate(c, pid, gate["gate_key"], member["id"], tid, "DONE")
            unfinished = c.execute("""SELECT 1 FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id
                WHERE w.parent_task_id=? AND w.status='ACTIVE' AND
                  (t.status<>'DONE' OR NOT EXISTS (SELECT 1 FROM artifacts a WHERE a.task_id=t.id))
                LIMIT 1""", (tid,)).fetchone()
            if unfinished:
                raise HTTPException(409, "Active work packages must be completed and carry delivery evidence")

            stamp = now()
            c.execute("UPDATE tasks SET status='DONE',progress=100,updated_at=? WHERE id=?", (stamp,tid))
            services.grants["_close_task_agent_grants"](c, tid, "DONE", member["id"], stamp)
            c.execute("UPDATE agent_task_assignments SET status='COMPLETED',updated_at=? WHERE task_id=? AND status='ACCEPTED'",
                      (stamp,tid))
            services.workflow["sync_work_package_parent"](c, tid, member["id"], "published_task_delivery")
            event_id = event(c, "task.workflow.transitioned", member["id"], tid, {
                "project_id": pid, "workflow_run_id": run_id, "workflow_version_id": run["workflow_version_id"],
                "from_status": task["status"], "to_status": "DONE", "authorization_source": source,
                "artifact_version_id": evidence["id"], "artifact_version_number": evidence["version_number"],
                "comment": body.comment,
            }, key=key, tenant_override=tenant)
            return {"task_id":tid,"status":"DONE","progress":100,"event_id":event_id,"idempotent_replay":False}

    return delivery_status
