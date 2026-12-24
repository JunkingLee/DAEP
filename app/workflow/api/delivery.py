"""Explicit human Task delivery after a published Workflow Run completes."""
from app.core.technical_acceptance import lock_technical_requirement

from fastapi import Header, HTTPException, Response
from pydantic import BaseModel, Field

from app.workflow.api.technical_receipt import technical_receipt
from app.workflow.api.delivery_checks import DeliveryBlock, check_evidence, check_run, latest_run_id, prior_delivery, signed_delivery_receipt


class FinalizeDeliveryIn(BaseModel):
    comment: str = Field(default="", max_length=4000)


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

    @app.get("/api/v1/projects/{pid}/workflow-runs/{run_id}/delivery-preflight")
    def delivery_preflight(pid: str, run_id: str, response: Response, authorization: str = Header(None)):
        response.headers["Cache-Control"] = "private, no-store"
        member = actor(authorization)
        if member.get("actor_type") != "MEMBER":
            raise HTTPException(403, "Member authentication required")
        with conn() as c:
            # conn() has opened a transaction to set session-scoped RLS identity.
            # Start a fresh, consistent, physically read-only snapshot for this GET.
            c.commit()
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            require_project_access(c, pid, member)
            project = c.execute("SELECT tenant_id,status FROM projects WHERE id=?", (pid,)).fetchone()
            if not project or (project["tenant_id"] != member.get("tenant_id") and not
                    (member.get("role") == "admin" and member.get("tenant_id") == "tenant-default")):
                raise HTTPException(404, "Project not found")
            tenant = project["tenant_id"]
            run = c.execute("""SELECT * FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=?""",
                            (tenant, pid, run_id)).fetchone()
            if not run:
                raise HTTPException(404, "Workflow Run not found")
            tid = run["task_id"]
            task = c.execute("""SELECT t.status,r.id AS requirement_id,r.status AS requirement_status
                FROM tasks t JOIN requirements r ON r.id=t.requirement_id WHERE t.id=? AND r.project_id=?""",
                (tid, pid)).fetchone()
            if not task:
                raise HTTPException(404, "Workflow task not found")
            current = latest_run_id(c, tenant, pid, tid) == run_id
            reviewer = bool(task_review_authorization(c, pid, tid, member))
            result = {
                "project_id": pid, "execution": {"run_id": run_id, "status": run["status"], "is_current": current},
                "task": {"id": tid, "status": task["status"]},
                "requirement": {"id": task["requirement_id"], "current_status": task["requirement_status"]},
                "reviewer_authorized": reviewer, "assessment": "NOT_EVALUATED", "reason": None,
            }
            technical_candidate = {}
            if not reviewer:
                result["reason"] = "REVIEWER_REQUIRED"
            elif project["status"] != "ACTIVE":
                result["reason"] = "PROJECT_CLOSED"
            elif not current:
                result["reason"] = "HISTORICAL_RUN"
            elif run["workflow_version_id"] is None:
                # Legacy Runs neither require nor support published-Run finalization.
                result["reason"] = "NO_PUBLISHED_RUN"
            else:
                try:
                    check_run(c, tenant, pid, tid, run)
                    if prior_delivery(c, tenant, tid, f"published-delivery:{run_id}", task):
                        result["reason"] = "ALREADY_DELIVERED"
                    else:
                        evidence = check_evidence(c, quality, pid, tid, run, member,
                                                  technical_candidate=technical_candidate)
                        result.update(assessment="NO_KNOWN_BLOCKER",
                                      artifact={"version_id": evidence["id"], "version_number": evidence["version_number"],
                                                "association": "TASK_VERSION_IN_RUN_WINDOW"})
                except DeliveryBlock as exc:
                    result.update(assessment="BLOCKED", reason=exc.code)
                    if exc.gate_key:
                        result["gate_key"] = exc.gate_key
                    if exc.related:
                        result["related"] = exc.related
            # This audit fact is distinct from preflight's prospective artifact.
            # Permit historical links to read their own receipt, never the current Run's.
            if reviewer:
                receipt = signed_delivery_receipt(c, tenant, pid, tid, run)
                if receipt:
                    result["delivery_receipt"] = receipt
                vid = receipt["artifact_version_id"] if receipt else technical_candidate.get("version_id")
                num = receipt["artifact_version_number"] if receipt else technical_candidate.get("version_number")
                result["technical_verification"] = (technical_receipt(c, run, task["requirement_id"], vid, num)
                                                   if vid is not None else None)
            return result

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
            check_run(c, tenant, pid, tid, run)
            key = f"published-delivery:{run_id}"
            prior = prior_delivery(c, tenant, tid, key, task)
            if prior:
                return {"task_id":tid,"status":"DONE","progress":100,"event_id":prior["id"],"idempotent_replay":True}
            evidence = check_evidence(c, quality, pid, tid, run, member)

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
