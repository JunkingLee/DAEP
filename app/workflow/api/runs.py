"""Project-scoped Workflow execution center read APIs."""
from __future__ import annotations
import json
from app.workflow.runtime.service import create_step_instance, execute_system_step, plan_step_execution
from app.workflow.stores.runs import workflow_snapshot_digest
from fastapi import Header, HTTPException
from pydantic import BaseModel, Field
from app.workflow.runtime.service import create_human_execution, complete_human_execution, decide_gate, record_agent_artifact_review, select_next_branch, pause_step_instance, resume_step_instance
from app.workflow.read_models.execution_center import build_workflow_execution_center


class HumanStepExecutionIn(BaseModel):
    actor_member_id: str = Field(min_length=1, max_length=128)
    idempotency_key: str = Field(min_length=1, max_length=200)

class WorkflowBranchSelectionIn(BaseModel):
    selected_next_key: str = Field(min_length=1, max_length=128)
    comment: str = Field(default="", max_length=4000)
    idempotency_key: str = Field(min_length=1, max_length=200)

class AgentArtifactReviewIn(BaseModel):
    artifact_id: str = Field(min_length=1, max_length=128)
    artifact_revision_id: str = Field(min_length=1, max_length=128)
    decision: str = Field(pattern=r"^(APPROVED|REJECTED)$")
    comment: str = Field(default="", max_length=4000)
    idempotency_key: str = Field(min_length=1, max_length=200)

class WorkflowStepPauseIn(BaseModel):
    reason: str = Field(min_length=1, max_length=4000)
    idempotency_key: str = Field(min_length=1, max_length=200)

class WorkflowStepResumeIn(BaseModel):
    resolution_note: str = Field(default="", max_length=4000)
    idempotency_key: str = Field(min_length=1, max_length=200)

class WorkflowGateDecisionIn(BaseModel):
    decision: str = Field(pattern=r"^(APPROVED|REJECTED|CANCELLED)$")
    comment: str = Field(default="", max_length=4000)
    idempotency_key: str = Field(min_length=1, max_length=200)


def register_workflow_run_routes(app, conn, actor, require_project_access, now, advance_task=None, sync_work_package_parent=None, workflow_delivery_status=None):
    def snapshot_integrity(snapshot_json, expected_digest):
        if not expected_digest:
            return {"status": "UNVERIFIED", "algorithm": "SHA-256"}
        try:
            actual = workflow_snapshot_digest(snapshot_json)
        except (TypeError, ValueError):
            return {"status": "INVALID", "algorithm": "SHA-256"}
        return {"status": "VALID" if actual == expected_digest else "INVALID", "algorithm": "SHA-256"}

    def require_valid_snapshot(snapshot_json, expected_digest):
        integrity = snapshot_integrity(snapshot_json, expected_digest)
        if integrity["status"] == "INVALID":
            raise HTTPException(409, detail={
                "code": "WORKFLOW_RUN_SNAPSHOT_INTEGRITY_FAILED",
                "message": "Workflow Run snapshot integrity check failed",
            })
        if integrity["status"] == "UNVERIFIED":
            raise HTTPException(409, detail={
                "code": "WORKFLOW_RUN_SNAPSHOT_UNVERIFIED",
                "message": "Workflow Run snapshot has no trusted integrity fingerprint; it must be explicitly reconciled before orchestration or advancement",
            })
        return integrity

    def project_context(c, project_id, authorization):
        current = actor(authorization)
        if current.get("actor_type") != "MEMBER":
            raise HTTPException(403, "Member authentication required")
        require_project_access(c, project_id, current)
        project = c.execute("SELECT tenant_id FROM projects WHERE id=?", (project_id,)).fetchone()
        if not project or (project["tenant_id"] != current.get("tenant_id") and not
            (current.get("role") == "admin" and current.get("tenant_id") == "tenant-default")):
            raise HTTPException(404, "Project not found")
        return current, project["tenant_id"]

    @app.get("/api/v1/projects/{project_id}/workflow-runs")
    def list_workflow_runs(project_id: str, status: str = "", stage_key: str = "",
                           search: str = "", limit: int = 50, offset: int = 0,
                           authorization: str = Header(None)):
        if limit < 1 or limit > 100 or offset < 0:
            raise HTTPException(422, "Invalid pagination")
        if status and status not in ("ACTIVE", "COMPLETED", "CANCELLED"):
            raise HTTPException(422, "Unsupported Workflow Run status")
        search = search.strip()
        if len(search) > 200:
            raise HTTPException(422, "Workflow Run search is too long")
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            clauses = ["wr.tenant_id=?", "wr.project_id=?"]
            args = [tenant_id, project_id]
            if status:
                clauses.append("wr.status=?"); args.append(status)
            if stage_key:
                clauses.append("wr.current_stage_key=?"); args.append(stage_key)
            if search:
                pattern = "%" + search.lower() + "%"
                clauses.append("(LOWER(wr.id) LIKE ? OR LOWER(wr.task_id) LIKE ? OR LOWER(t.title) LIKE ? OR LOWER(r.title) LIKE ?)")
                args.extend([pattern, pattern, pattern, pattern])
            where = " AND ".join(clauses)
            joins = "FROM workflow_runs wr JOIN tasks t ON t.id=wr.task_id JOIN requirements r ON r.id=t.requirement_id"
            total = c.execute(f"SELECT COUNT(*) AS n {joins} WHERE {where}", tuple(args)).fetchone()["n"]
            rows = c.execute(f"""SELECT wr.id,wr.project_id,wr.task_id,t.title AS task_title,
                r.id AS requirement_id,r.title AS requirement_title,wr.status,wr.current_stage_key,
                wr.started_at,wr.updated_at,wr.completed_at,wr.workflow_version_id
                {joins}
                WHERE {where} ORDER BY wr.updated_at DESC,wr.id LIMIT ? OFFSET ?""",
                tuple(args)+(limit,offset)).fetchall()
            items = [dict(x) for x in rows]
            return {"project_id":project_id,"items":items,"total":total,"limit":limit,
                    "offset":offset,"has_more":offset+len(items)<total}



    @app.get("/api/v1/projects/{project_id}/workflow-runs/{run_id}/execution-center")
    def workflow_run_execution_center(project_id: str, run_id: str,
                                      authorization: str = Header(None)):
        """Return one unified, read-only runtime model for the Web 2.0 Execution Center."""
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            try:
                result = build_workflow_execution_center(
                    c, tenant_id=tenant_id, project_id=project_id,
                    workflow_run_id=run_id,
                )
                if workflow_delivery_status:
                    result["delivery"] = workflow_delivery_status(c, tenant_id, project_id, result["workflow_run"], current)
                return result
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc


    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/steps/{step_instance_id}/agent-execution")
    def plan_agent_step(project_id: str, run_id: str, step_instance_id: str, authorization: str = Header(None)):
        with conn() as c:
            member, tenant_id = project_context(c, project_id, authorization)
            require_project_access(c, project_id, member, write=True)
            try:
                return plan_step_execution(c, tenant_id=tenant_id, project_id=project_id,
                    workflow_run_id=run_id, step_instance_id=step_instance_id,
                    member_id=member["id"], timestamp=now())
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/steps/{step_instance_id}/system-execution")
    def run_system_step(project_id: str, run_id: str, step_instance_id: str, authorization: str = Header(None)):
        with conn() as c:
            member, tenant_id = project_context(c, project_id, authorization)
            require_project_access(c, project_id, member, write=True)
            try:
                return execute_system_step(c, tenant_id=tenant_id, project_id=project_id,
                    workflow_run_id=run_id, step_instance_id=step_instance_id,
                    member_id=member["id"], timestamp=now())
            except LookupError as exc:
                raise HTTPException(404, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/steps/{step_instance_id}/human-execution")
    def start_human_execution(project_id: str, run_id: str, step_instance_id: str,
                              body: HumanStepExecutionIn, authorization: str = Header(None)):
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            if not c.execute("SELECT 1 FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=? AND status='ACTIVE'",
                             (tenant_id, project_id, run_id)).fetchone():
                raise HTTPException(404, "Active workflow run not found")
            if str(body.actor_member_id) != str(current["id"]):
                raise HTTPException(403, "Human Step actor must be the authenticated member")
            try:
                result = create_human_execution(c, tenant_id=tenant_id, workflow_run_id=run_id,
                    step_instance_id=step_instance_id, actor_member_id=current["id"],
                    timestamp=now(), idempotency_key=body.idempotency_key)
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
            except (LookupError, ValueError) as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"human_execution": result}

    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/human-executions/{execution_id}/complete")
    def finish_human_execution(project_id: str, run_id: str, execution_id: str,
                               authorization: str = Header(None)):
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            ownership = c.execute(
                """SELECT e.id
                   FROM workflow_human_step_executions e
                   JOIN workflow_runs wr ON wr.id=e.workflow_run_id AND wr.tenant_id=e.tenant_id
                   WHERE e.tenant_id=? AND e.id=? AND e.workflow_run_id=? AND wr.project_id=? AND wr.status='ACTIVE'""",
                (tenant_id, execution_id, run_id, project_id),
            ).fetchone()
            if not ownership:
                raise HTTPException(404, "Human Step execution not found in Workflow Run")
            try:
                result = complete_human_execution(c, tenant_id=tenant_id, execution_id=execution_id,
                    actor_member_id=current["id"], timestamp=now())
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
            except (LookupError, ValueError) as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"human_execution": result}

    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/steps/{step_instance_id}/pause")
    def pause_workflow_step(project_id: str, run_id: str, step_instance_id: str,
                            body: WorkflowStepPauseIn, authorization: str = Header(None)):
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            require_project_access(c, project_id, current, write=True)
            if not c.execute("SELECT 1 FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=? AND status='ACTIVE'",
                             (tenant_id, project_id, run_id)).fetchone():
                raise HTTPException(404, "Active Workflow Run not found")
            try:
                result = pause_step_instance(c, tenant_id=tenant_id, workflow_run_id=run_id,
                    step_instance_id=step_instance_id, member_id=current["id"],
                    reason=body.reason.strip(), idempotency_key=body.idempotency_key, timestamp=now())
            except (LookupError, ValueError) as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"intervention": result}

    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/steps/{step_instance_id}/resume")
    def resume_workflow_step(project_id: str, run_id: str, step_instance_id: str,
                             body: WorkflowStepResumeIn, authorization: str = Header(None)):
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            require_project_access(c, project_id, current, write=True)
            if not c.execute("SELECT 1 FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=? AND status='ACTIVE'",
                             (tenant_id, project_id, run_id)).fetchone():
                raise HTTPException(404, "Active Workflow Run not found")
            try:
                result = resume_step_instance(c, tenant_id=tenant_id, workflow_run_id=run_id,
                    step_instance_id=step_instance_id, member_id=current["id"],
                    resolution_note=body.resolution_note.strip(), idempotency_key=body.idempotency_key, timestamp=now())
            except (LookupError, ValueError) as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"intervention": result}

    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/steps/{step_instance_id}/branch-selection")
    def select_workflow_branch(project_id: str, run_id: str, step_instance_id: str,
                                body: WorkflowBranchSelectionIn,
                                authorization: str = Header(None)):
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            require_project_access(c, project_id, current, write=True)
            if not c.execute("SELECT 1 FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=? AND status='ACTIVE'",
                             (tenant_id, project_id, run_id)).fetchone():
                raise HTTPException(404, "Active Workflow Run not found")
            try:
                result = select_next_branch(
                    c, tenant_id=tenant_id, workflow_run_id=run_id,
                    step_instance_id=step_instance_id, selected_next_key=body.selected_next_key,
                    decided_by_member_id=current["id"], idempotency_key=body.idempotency_key,
                    comment=body.comment.strip(), timestamp=now(),
                )
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
            except (LookupError, ValueError) as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"branch_selection": result}


    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/artifacts/review")
    def review_workflow_artifact(project_id: str, run_id: str,
                                 body: AgentArtifactReviewIn,
                                 authorization: str = Header(None)):
        """Record a human Agent Review and let the Runtime continue if the review completes the Agent Step."""
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            run = c.execute(
                "SELECT id FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=?",
                (tenant_id, project_id, run_id),
            ).fetchone()
            if not run:
                raise HTTPException(404, "Workflow Run not found")
            artifact = c.execute(
                """SELECT a.id,e.workflow_run_id,e.step_instance_id,
                          e.project_id,e.task_id
                   FROM workflow_agent_execution_artifacts a
                   JOIN workflow_agent_executions e ON e.id=a.execution_id
                   WHERE a.tenant_id=? AND a.id=? AND e.workflow_run_id=?
                     AND e.project_id=?""",
                (tenant_id, body.artifact_id, run_id, project_id),
            ).fetchone()
            if not artifact:
                raise HTTPException(404, "Artifact not found in Workflow Run")
            if current.get("role") != "admin" and not c.execute(
                """SELECT 1 FROM project_members WHERE project_id=? AND member_id=?
                   AND role IN ('owner','manager','reviewer')""", (project_id, current["id"])
            ).fetchone():
                raise HTTPException(403, "Reviewer role required")
            revision = c.execute(
                """SELECT ar.id,ar.artifact_id,ar.execution_id,ar.step_instance_id
                   FROM workflow_artifact_revisions ar
                   JOIN workflow_agent_execution_artifacts a
                     ON a.id=ar.artifact_id AND a.tenant_id=ar.tenant_id
                   JOIN workflow_agent_executions e
                     ON e.id=ar.execution_id AND e.tenant_id=ar.tenant_id
                   WHERE ar.tenant_id=? AND ar.id=? AND ar.artifact_id=?
                     AND e.workflow_run_id=? AND e.project_id=?""",
                (tenant_id, body.artifact_revision_id, body.artifact_id, run_id, project_id),
            ).fetchone()
            if not revision:
                raise HTTPException(404, "Artifact revision not found in Workflow Run")
            try:
                result = record_agent_artifact_review(
                    c, tenant_id=tenant_id, artifact_revision_id=body.artifact_revision_id,
                    artifact_id=body.artifact_id, reviewer_member_id=current["id"],
                    decision=body.decision, comment=body.comment.strip(),
                    idempotency_key=body.idempotency_key, timestamp=now(),
                )
            except (LookupError, ValueError) as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"review": result}


    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/gates/{gate_instance_id}/decision")
    def decide_workflow_gate(project_id: str, run_id: str, gate_instance_id: str,
                             body: WorkflowGateDecisionIn,
                             authorization: str = Header(None)):
        """Resolve a runtime Gate and continue only along its immutable Workflow snapshot path."""
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            run = c.execute(
                """SELECT id,project_id,task_id,status,current_stage_key,
                          workflow_snapshot_json,workflow_snapshot_sha256
                   FROM workflow_runs
                   WHERE tenant_id=? AND project_id=? AND id=?""",
                (tenant_id, project_id, run_id),
            ).fetchone()
            if not run:
                raise HTTPException(404, "Workflow Run not found")
            require_valid_snapshot(run["workflow_snapshot_json"], run["workflow_snapshot_sha256"])
            gate = c.execute(
                """SELECT * FROM workflow_gate_instances
                   WHERE tenant_id=? AND workflow_run_id=? AND id=?""",
                (tenant_id, run_id, gate_instance_id),
            ).fetchone()
            if not gate:
                raise HTTPException(404, "Gate Instance not found")
            try:
                decision = decide_gate(
                    c, tenant_id=tenant_id, gate_instance_id=gate_instance_id,
                    decision=body.decision, decided_by_member_id=current["id"],
                    comment=body.comment, idempotency_key=body.idempotency_key,
                    timestamp=now(),
                )
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
            except (LookupError, ValueError) as exc:
                raise HTTPException(409, str(exc)) from exc
            resolved = c.execute(
                "SELECT * FROM workflow_gate_instances WHERE tenant_id=? AND id=?",
                (tenant_id, gate_instance_id),
            ).fetchone()
            return {
                "workflow_run_id": run_id,
                "gate_instance": dict(resolved) if resolved else None,
                "decision": decision,
            }

    @app.get("/api/v1/projects/{project_id}/workflow-runs/summary")
    def workflow_run_summary(project_id: str, authorization: str = Header(None)):
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            totals = c.execute("""SELECT
                SUM(CASE WHEN status='ACTIVE' THEN 1 ELSE 0 END) AS active,
                SUM(CASE WHEN status='COMPLETED' THEN 1 ELSE 0 END) AS completed,
                SUM(CASE WHEN status='CANCELLED' THEN 1 ELSE 0 END) AS cancelled,
                COUNT(*) AS total FROM workflow_runs WHERE tenant_id=? AND project_id=?""",
                (tenant_id,project_id)).fetchone()
            stages = c.execute("""SELECT current_stage_key AS stage_key,COUNT(*) AS count
                FROM workflow_runs WHERE tenant_id=? AND project_id=? AND status='ACTIVE'
                GROUP BY current_stage_key ORDER BY count DESC,current_stage_key""",
                (tenant_id,project_id)).fetchall()
            untracked = c.execute("""SELECT COUNT(*) AS n FROM tasks t
                JOIN requirements r ON r.id=t.requirement_id
                LEFT JOIN workflow_runs wr ON wr.task_id=t.id AND wr.tenant_id=?
                WHERE r.project_id=? AND wr.id IS NULL""",(tenant_id,project_id)).fetchone()["n"]
            return {"project_id":project_id,"active":totals["active"] or 0,
                    "completed":totals["completed"] or 0,"cancelled":totals["cancelled"] or 0,
                    "total":totals["total"] or 0,"untracked_tasks":untracked,
                    "stage_distribution":[dict(x) for x in stages]}


    @app.get("/api/v1/projects/{project_id}/workflow-runs/observability")
    def workflow_run_observability(
        project_id: str, days: int = 30, authorization: str = Header(None)
    ):
        """Read-only stage duration, execution outcome, rework and configured SLA metrics."""
        if days not in (7, 30, 90):
            raise HTTPException(422, "days must be one of 7, 30, or 90")
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            stamp = now()
            try:
                as_of = __import__("datetime").datetime.fromisoformat(
                    str(stamp).replace("Z", "+00:00")
                )
                if as_of.tzinfo is None:
                    as_of = as_of.replace(tzinfo=__import__("datetime").timezone.utc)
            except (TypeError, ValueError):
                as_of = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
            cutoff = (as_of - __import__("datetime").timedelta(days=days)).isoformat()
            run_rows = c.execute(
                """SELECT wr.id,wr.task_id,t.title AS task_title,wr.status,wr.current_stage_key,
                          wr.workflow_snapshot_json,wr.workflow_snapshot_sha256,wr.started_at,wr.updated_at,wr.completed_at
                   FROM workflow_runs wr JOIN tasks t ON t.id=wr.task_id
                   WHERE wr.tenant_id=? AND wr.project_id=? AND wr.started_at>=?
                   ORDER BY wr.started_at DESC,wr.id""",
                (tenant_id, project_id, cutoff),
            ).fetchall()
            run_ids = [row["id"] for row in run_rows]
            events_by_run = {run_id: [] for run_id in run_ids}
            executions_by_run = {run_id: [] for run_id in run_ids}
            if run_ids:
                placeholders = ",".join("?" for _ in run_ids)
                event_rows = c.execute(
                    f"""SELECT workflow_run_id,event_type,to_stage_key,stage_snapshot_json,created_at,sequence_no
                        FROM workflow_run_events
                        WHERE tenant_id=? AND project_id=? AND workflow_run_id IN ({placeholders})
                        ORDER BY workflow_run_id,sequence_no,id""",
                    (tenant_id, project_id, *run_ids),
                ).fetchall()
                for event in event_rows:
                    try:
                        snapshot = json.loads(event["stage_snapshot_json"] or "{}")
                    except (TypeError, ValueError):
                        snapshot = {}
                    events_by_run[event["workflow_run_id"]].append({
                        "stage_key": event["to_stage_key"], "event_type": event["event_type"],
                        "created_at": event["created_at"], "snapshot": snapshot,
                    })
                execution_rows = c.execute(
                    f"""SELECT e.id,e.workflow_run_id,e.stage_key,e.worker_outcome,e.worker_finished_at,
                               e.worker_started_at,e.retry_of_execution_id,e.superseded_by_execution_id,
                               (SELECT COUNT(*) FROM workflow_agent_execution_artifacts a
                                WHERE a.tenant_id=e.tenant_id AND a.execution_id=e.id) AS artifact_count,
                               (SELECT COUNT(*) FROM workflow_agent_execution_artifacts a
                                WHERE a.tenant_id=e.tenant_id AND a.execution_id=e.id
                                  AND a.review_status='APPROVED') AS approved_artifact_count,
                               (SELECT COUNT(*) FROM workflow_agent_execution_artifacts a
                                WHERE a.tenant_id=e.tenant_id AND a.execution_id=e.id
                                  AND a.review_status='REJECTED') AS rejected_artifact_count,
                               (SELECT COUNT(*) FROM workflow_agent_execution_artifacts a
                                WHERE a.tenant_id=e.tenant_id AND a.execution_id=e.id
                                  AND a.review_status='PENDING') AS pending_artifact_count
                        FROM workflow_agent_executions e
                        WHERE e.tenant_id=? AND e.project_id=? AND e.workflow_run_id IN ({placeholders})""",
                    (tenant_id, project_id, *run_ids),
                ).fetchall()
                for execution in execution_rows:
                    executions_by_run[execution["workflow_run_id"]].append(dict(execution))

        def parse_time(value):
            if not value:
                return None
            try:
                parsed = __import__("datetime").datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                return parsed.replace(tzinfo=__import__("datetime").timezone.utc) if parsed.tzinfo is None else parsed
            except (TypeError, ValueError):
                return None

        stage_buckets = {}
        run_durations = []
        run_counts = {"ACTIVE": 0, "COMPLETED": 0, "CANCELLED": 0}
        run_sla_breaches = 0
        execution_totals = {"reported": 0, "succeeded": 0, "failed": 0,
                            "rework_attempts": 0, "artifacts": 0,
                            "approved_artifacts": 0, "rejected_artifacts": 0,
                            "pending_artifacts": 0}
        run_items = []
        for run in run_rows:
            status = run["status"]
            run_counts[status] = run_counts.get(status, 0) + 1
            started = parse_time(run["started_at"])
            ended = parse_time(run["completed_at"]) if run["completed_at"] else (
                as_of if status == "ACTIVE" else parse_time(run["updated_at"])
            )
            duration = max(0.0, (ended - started).total_seconds()) if started and ended else None
            if status == "COMPLETED" and duration is not None:
                run_durations.append(duration)
            # Observability is read-only: report legacy integrity state without blocking metrics.
            try:
                snapshot = json.loads(run["workflow_snapshot_json"] or "[]")
            except (TypeError, ValueError):
                snapshot = []
            stage_defs = {str(item.get("key")): item for item in snapshot if isinstance(item, dict)}
            events = events_by_run.get(run["id"], [])
            stage_occurrences = []
            for index, event in enumerate(events):
                stage_key = str(event["stage_key"] or "")
                if not stage_key:
                    continue
                entered = parse_time(event["created_at"])
                next_event = events[index + 1] if index + 1 < len(events) else None
                exited = parse_time(next_event["created_at"]) if next_event else None
                seconds = max(0.0, (exited - entered).total_seconds()) if entered and exited else None
                definition = stage_defs.get(stage_key) or event["snapshot"] or {}
                config = definition.get("node_config") if isinstance(definition, dict) else {}
                config = config if isinstance(config, dict) else {}
                timeout = config.get("timeout_seconds")
                try:
                    timeout = int(timeout) if timeout is not None else None
                    if timeout is not None and timeout <= 0:
                        timeout = None
                except (TypeError, ValueError):
                    timeout = None
                bucket = stage_buckets.setdefault(stage_key, {
                    "stage_key": stage_key, "stage_name": definition.get("name", stage_key),
                    "entries": 0, "closed": 0, "active": 0, "duration_samples": [],
                    "sla_timeout_seconds": timeout, "sla_breaches": 0, "sla_overdue_active": 0,
                    "runs": set(),
                })
                bucket["entries"] += 1
                bucket["runs"].add(run["id"])
                if seconds is not None:
                    bucket["closed"] += 1
                    bucket["duration_samples"].append(seconds)
                    if timeout is not None and seconds > timeout:
                        bucket["sla_breaches"] += 1
                        run_sla_breaches += 1
                elif status == "ACTIVE" and stage_key == run["current_stage_key"]:
                    bucket["active"] += 1
                    if timeout is not None and entered and (as_of - entered).total_seconds() > timeout:
                        bucket["sla_overdue_active"] += 1
                        run_sla_breaches += 1
                active_stage = seconds is None and status == "ACTIVE" and stage_key == run["current_stage_key"]
                stage_occurrences.append({
                    "stage_key": stage_key,
                    "stage_name": definition.get("name", stage_key),
                    "entered_at": event["created_at"],
                    "exited_at": next_event["created_at"] if next_event and seconds is not None else None,
                    "duration_seconds": round(seconds, 1) if seconds is not None else (
                        round(max(0.0, (as_of - entered).total_seconds()), 1) if active_stage and entered else None
                    ),
                    "sla_timeout_seconds": timeout,
                    "sla_breached": bool(timeout is not None and (
                        (seconds is not None and seconds > timeout) or
                        (active_stage and entered and (as_of - entered).total_seconds() > timeout)
                    )),
                    "active": active_stage,
                })
            run_executions = executions_by_run.get(run["id"], [])
            for execution in run_executions:
                outcome = execution["worker_outcome"]
                if outcome in ("SUCCEEDED", "FAILED") and execution["worker_finished_at"]:
                    execution_totals["reported"] += 1
                    execution_totals["succeeded" if outcome == "SUCCEEDED" else "failed"] += 1
                if execution["retry_of_execution_id"]:
                    execution_totals["rework_attempts"] += 1
                for field, total_field in (
                    ("artifact_count", "artifacts"),
                    ("approved_artifact_count", "approved_artifacts"),
                    ("rejected_artifact_count", "rejected_artifacts"),
                    ("pending_artifact_count", "pending_artifacts"),
                ):
                    execution_totals[total_field] += int(execution[field] or 0)
            run_items.append({
                "workflow_run_id": run["id"], "task_id": run["task_id"],
                "task_title": run["task_title"], "status": status,
                "current_stage_key": run["current_stage_key"],
                "started_at": run["started_at"], "completed_at": run["completed_at"],
                "duration_seconds": round(duration, 1) if duration is not None else None,
                "stage_event_count": len(events),
                "stage_occurrences": stage_occurrences,
            })

        stage_metrics = []
        for bucket in stage_buckets.values():
            samples = bucket.pop("duration_samples")
            run_set = bucket.pop("runs")
            stage_metrics.append({
                **bucket, "run_count": len(run_set),
                "average_duration_seconds": round(sum(samples) / len(samples), 1) if samples else None,
                "max_duration_seconds": round(max(samples), 1) if samples else None,
                "sla_configured": bucket["sla_timeout_seconds"] is not None,
            })
        stage_metrics.sort(key=lambda item: (-item["entries"], item["stage_key"]))
        completed = run_counts.get("COMPLETED", 0)
        total = len(run_rows)
        return {
            "project_id": project_id, "days": days, "generated_at": as_of.isoformat(),
            "scope": "Workflow Runs started within the selected window; stage durations are derived from immutable transition events",
            "summary": {
                "total_runs": total, "active_runs": run_counts.get("ACTIVE", 0),
                "completed_runs": completed, "cancelled_runs": run_counts.get("CANCELLED", 0),
                "completion_rate": round(completed / total * 100, 1) if total else 0.0,
                "average_completed_run_duration_seconds": round(sum(run_durations) / len(run_durations), 1) if run_durations else None,
                "configured_sla_breaches": run_sla_breaches,
            },
            "stage_metrics": stage_metrics,
            "execution_metrics": {
                **execution_totals,
                "success_rate": round(execution_totals["succeeded"] / execution_totals["reported"] * 100, 1)
                    if execution_totals["reported"] else 0.0,
                "failure_rate": round(execution_totals["failed"] / execution_totals["reported"] * 100, 1)
                    if execution_totals["reported"] else 0.0,
                "rework_rate": round(execution_totals["rework_attempts"] / execution_totals["reported"] * 100, 1)
                    if execution_totals["reported"] else 0.0,
            },
            "runs": run_items[:100],
            "runs_truncated": len(run_items) > 100,
            "read_only": True,
            "metric_notes": [
                "PLANNED、仅领取或没有 Worker 终态回报的执行不计入成功率和失败率。",
                "每次返工执行按 retry_of_execution_id 单独计数；返工率分母为实际 Worker 终态回报次数。",
                "交付物审核状态只统计记录数，不等同于 Task 或 Workflow Run 自动完成。",
                "阶段 SLA 仅在该 Run 的不可变 Workflow 快照包含 node_config.timeout_seconds 时计算；未配置时不套用默认阈值。",
                "当前阶段的耗时按查询时刻计算；历史阶段耗时由阶段进入事件至下一事件推导。",
            ],
        }


    @app.get("/api/v1/projects/{project_id}/workflow-runs/quality")
    def workflow_run_quality(
        project_id: str, days: int = 30, execution_offset: int = 0,
        artifact_review_offset: int = 0, detail_limit: int = 100,
        authorization: str = Header(None),
    ):
        """Read-only quality analytics with independently paginated traceability records."""
        if days not in (7, 30, 90):
            raise HTTPException(422, "days must be one of 7, 30, or 90")
        if execution_offset < 0 or artifact_review_offset < 0:
            raise HTTPException(422, "traceability offsets must be non-negative")
        if detail_limit < 1 or detail_limit > 100:
            raise HTTPException(422, "detail_limit must be between 1 and 100")
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            stamp = now()
            try:
                as_of = __import__("datetime").datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                if as_of.tzinfo is None:
                    as_of = as_of.replace(tzinfo=__import__("datetime").timezone.utc)
            except (TypeError, ValueError):
                as_of = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
            cutoff = (as_of - __import__("datetime").timedelta(days=days)).isoformat()
            runs = c.execute(
                """SELECT wr.id,wr.task_id,t.title AS task_title,wr.status,wr.workflow_snapshot_json,wr.started_at,
                          wr.completed_at,wr.updated_at
                   FROM workflow_runs wr JOIN tasks t ON t.id=wr.task_id
                   WHERE wr.tenant_id=? AND wr.project_id=? AND wr.started_at>=?
                   ORDER BY wr.started_at DESC,wr.id""",
                (tenant_id, project_id, cutoff),
            ).fetchall()
            run_ids = [row["id"] for row in runs]
            executions = []
            artifacts = []
            if run_ids:
                marks = ",".join("?" for _ in run_ids)
                executions = c.execute(
                    f"""SELECT e.id,e.workflow_run_id,e.task_id,t.title AS task_title,e.stage_key,e.profile_key,e.worker_id,
                               e.worker_outcome,e.worker_started_at,e.worker_finished_at,
                               e.retry_of_execution_id,e.status
                        FROM workflow_agent_executions e JOIN tasks t ON t.id=e.task_id
                        WHERE e.tenant_id=? AND e.project_id=? AND e.workflow_run_id IN ({marks})
                        ORDER BY e.created_at,e.id""",
                    (tenant_id, project_id, *run_ids),
                ).fetchall()
                artifacts = c.execute(
                    f"""SELECT a.id,a.execution_id,a.artifact_key,a.title,a.review_status,a.review_comment,a.reviewed_at,
                               e.workflow_run_id,e.task_id,t.title AS task_title,e.stage_key,e.profile_key
                        FROM workflow_agent_execution_artifacts a
                        JOIN workflow_agent_executions e
                          ON e.tenant_id=a.tenant_id AND e.id=a.execution_id
                        JOIN tasks t ON t.id=e.task_id
                        WHERE a.tenant_id=? AND a.project_id=? AND e.workflow_run_id IN ({marks})
                        ORDER BY a.created_at,a.id""",
                    (tenant_id, project_id, *run_ids),
                ).fetchall()

        def parse_quality_time(value):
            if not value:
                return None
            try:
                parsed = __import__("datetime").datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                return parsed.replace(tzinfo=__import__("datetime").timezone.utc) if parsed.tzinfo is None else parsed
            except (TypeError, ValueError):
                return None

        template_buckets = {}
        run_template = {}
        run_duration_samples = {}
        run_counts = {"ACTIVE": 0, "COMPLETED": 0, "CANCELLED": 0}
        for run in runs:
            run_counts[run["status"]] = run_counts.get(run["status"], 0) + 1
            try:
                snapshot = json.loads(run["workflow_snapshot_json"] or "[]")
            except (TypeError, ValueError):
                snapshot = []
            stages = [
                {"key": str(item.get("key") or ""), "name": str(item.get("name") or item.get("key") or "")}
                for item in snapshot if isinstance(item, dict)
            ]
            signature = json.dumps(stages, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            bucket = template_buckets.setdefault(signature, {
                "template_key": "structure:" + __import__("hashlib").sha1(signature.encode("utf-8")).hexdigest()[:12],
                "template_label": " → ".join(item["name"] for item in stages) or "未命名流程结构",
                "stage_keys": [item["key"] for item in stages],
                "runs": 0, "completed": 0, "active": 0, "cancelled": 0, "durations": [],
            })
            bucket["runs"] += 1
            bucket[run["status"].lower()] += 1
            run_template[run["id"]] = bucket["template_key"]
            if run["status"] == "COMPLETED":
                started = parse_quality_time(run["started_at"])
                ended = parse_quality_time(run["completed_at"] or run["updated_at"])
                if started and ended:
                    bucket["durations"].append(max(0.0, (ended - started).total_seconds()))

        def new_execution_bucket(key, label):
            return {"key": key, "label": label, "reported": 0, "succeeded": 0, "failed": 0,
                    "rework_attempts": 0, "duration_samples": []}

        profile_buckets = {}
        worker_buckets = {}
        stage_buckets = {}
        template_execution_buckets = {}
        reported_execution_ids = set()
        for row in executions:
            outcome = row["worker_outcome"]
            actual = outcome in ("SUCCEEDED", "FAILED") and bool(row["worker_finished_at"])
            if not actual:
                continue
            reported_execution_ids.add(row["id"])
            duration = None
            started = parse_quality_time(row["worker_started_at"])
            finished = parse_quality_time(row["worker_finished_at"])
            if started and finished:
                duration = max(0.0, (finished - started).total_seconds())
            keys = [
                (profile_buckets, row["profile_key"], row["profile_key"]),
                (stage_buckets, row["stage_key"], row["stage_key"]),
                (template_execution_buckets, run_template.get(row["workflow_run_id"], "unknown"), run_template.get(row["workflow_run_id"], "未知流程结构")),
            ]
            if row["worker_id"]:
                keys.append((worker_buckets, row["worker_id"], row["worker_id"]))
            for buckets, key, label in keys:
                bucket = buckets.setdefault(key, new_execution_bucket(key, label))
                bucket["reported"] += 1
                bucket["succeeded" if outcome == "SUCCEEDED" else "failed"] += 1
                if row["retry_of_execution_id"]:
                    bucket["rework_attempts"] += 1
                if duration is not None:
                    bucket["duration_samples"].append(duration)

        def finish_execution_buckets(buckets):
            result = []
            for bucket in buckets.values():
                samples = bucket.pop("duration_samples")
                reported = bucket["reported"]
                result.append({
                    **bucket,
                    "success_rate": round(bucket["succeeded"] / reported * 100, 1) if reported else 0.0,
                    "failure_rate": round(bucket["failed"] / reported * 100, 1) if reported else 0.0,
                    "rework_rate": round(bucket["rework_attempts"] / reported * 100, 1) if reported else 0.0,
                    "average_duration_seconds": round(sum(samples) / len(samples), 1) if samples else None,
                    "duration_sample_count": len(samples),
                })
            result.sort(key=lambda item: (-item["failed"], -item["rework_attempts"], item["label"]))
            return result

        stage_quality = {}
        for key, bucket in stage_buckets.items():
            stage_quality[key] = bucket
        artifact_totals = {"total": 0, "approved": 0, "rejected": 0, "pending": 0}
        review_reasons = {}
        for artifact in artifacts:
            status = artifact["review_status"]
            artifact_totals["total"] += 1
            if status == "APPROVED":
                artifact_totals["approved"] += 1
            elif status == "REJECTED":
                artifact_totals["rejected"] += 1
                reason = " ".join(str(artifact["review_comment"] or "").split()).strip() or "未填写驳回原因"
                reason_bucket = review_reasons.setdefault(reason, {"reason": reason, "count": 0, "stage_key": artifact["stage_key"]})
                reason_bucket["count"] += 1
            elif status == "PENDING":
                artifact_totals["pending"] += 1
        reviewed = artifact_totals["approved"] + artifact_totals["rejected"]

        # Daily trend buckets use the event's own timestamp: Run start, actual Worker
        # terminal report, and human artifact review. They are deliberately not blended.
        first_day = (as_of.date() - __import__("datetime").timedelta(days=days - 1))
        daily = {}
        for offset in range(days):
            day = (first_day + __import__("datetime").timedelta(days=offset)).isoformat()
            daily[day] = {
                "date": day, "runs_started": 0, "runs_completed": 0,
                "actual_executions": 0, "failed_executions": 0, "rework_executions": 0,
                "artifact_reviews": 0, "artifacts_approved": 0, "artifacts_rejected": 0,
            }

        def trend_day(value):
            parsed = parse_quality_time(value)
            if not parsed:
                return None
            key = parsed.date().isoformat()
            return key if key in daily else None

        for run in runs:
            started_key = trend_day(run["started_at"])
            if started_key:
                daily[started_key]["runs_started"] += 1
            # Completion is a separate event and must be bucketed by completed_at,
            # not attributed to the day the Run originally started.
            if run["status"] == "COMPLETED":
                completed_key = trend_day(run["completed_at"] or run["updated_at"])
                if completed_key:
                    daily[completed_key]["runs_completed"] += 1
        for execution in executions:
            if execution["worker_outcome"] not in ("SUCCEEDED", "FAILED") or not execution["worker_finished_at"]:
                continue
            key = trend_day(execution["worker_finished_at"])
            if not key:
                continue
            daily[key]["actual_executions"] += 1
            if execution["worker_outcome"] == "FAILED":
                daily[key]["failed_executions"] += 1
            if execution["retry_of_execution_id"]:
                daily[key]["rework_executions"] += 1
        for artifact in artifacts:
            if artifact["review_status"] not in ("APPROVED", "REJECTED") or not artifact["reviewed_at"]:
                continue
            key = trend_day(artifact["reviewed_at"])
            if not key:
                continue
            daily[key]["artifact_reviews"] += 1
            if artifact["review_status"] == "APPROVED":
                daily[key]["artifacts_approved"] += 1
            else:
                daily[key]["artifacts_rejected"] += 1
        daily_trends = []
        for item in daily.values():
            actual = item["actual_executions"]
            reviewed_day = item["artifact_reviews"]
            daily_trends.append({
                **item,
                "execution_failure_rate": round(item["failed_executions"] / actual * 100, 1) if actual else None,
                "artifact_rejection_rate": round(item["artifacts_rejected"] / reviewed_day * 100, 1) if reviewed_day else None,
            })
        template_metrics = []
        for bucket in template_buckets.values():
            samples = bucket.pop("durations")
            template_metrics.append({
                **bucket,
                "completion_rate": round(bucket["completed"] / bucket["runs"] * 100, 1) if bucket["runs"] else 0.0,
                "average_completed_duration_seconds": round(sum(samples) / len(samples), 1) if samples else None,
                "duration_sample_count": len(samples),
            })
        template_metrics.sort(key=lambda item: (-item["runs"], item["template_label"]))
        stage_metrics = finish_execution_buckets(stage_buckets)
        for item in stage_metrics:
            item["failed_executions"] = item["failed"]
            item["rework_executions"] = item["rework_attempts"]
        total_reported = sum(item["reported"] for item in profile_buckets.values())
        total_failed = sum(item["failed"] for item in profile_buckets.values())
        total_rework = sum(item["rework_attempts"] for item in profile_buckets.values())
        execution_records = [{
            "execution_id": row["id"], "workflow_run_id": row["workflow_run_id"],
            "task_id": row["task_id"], "task_title": row["task_title"],
            "stage_key": row["stage_key"], "agent_profile": row["profile_key"],
            "worker_id": row["worker_id"], "status": row["status"],
            "worker_outcome": row["worker_outcome"],
            "worker_started_at": row["worker_started_at"],
            "worker_finished_at": row["worker_finished_at"],
            "retry_of_execution_id": row["retry_of_execution_id"],
            "is_actual_report": row["id"] in reported_execution_ids,
        } for row in executions]
        artifact_review_records = [{
            "artifact_id": row["id"], "artifact_key": row["artifact_key"],
            "title": row["title"], "execution_id": row["execution_id"],
            "workflow_run_id": row["workflow_run_id"], "task_id": row["task_id"],
            "task_title": row["task_title"], "stage_key": row["stage_key"],
            "agent_profile": row["profile_key"], "review_status": row["review_status"],
            "review_comment": row["review_comment"], "reviewed_at": row["reviewed_at"],
        } for row in artifacts]
        return {
            "project_id": project_id, "days": days, "generated_at": as_of.isoformat(),
            "summary": {
                "total_runs": len(runs), "completed_runs": run_counts.get("COMPLETED", 0),
                "active_runs": run_counts.get("ACTIVE", 0), "cancelled_runs": run_counts.get("CANCELLED", 0),
                "reported_executions": total_reported, "failed_executions": total_failed,
                "rework_executions": total_rework,
                "execution_failure_rate": round(total_failed / total_reported * 100, 1) if total_reported else 0.0,
                "artifact_reviews": reviewed,
                "artifact_rejection_rate": round(artifact_totals["rejected"] / reviewed * 100, 1) if reviewed else 0.0,
            },
            "workflow_structures": template_metrics,
            "daily_trends": daily_trends,
            "traceability": {
                "execution_records": execution_records[execution_offset:execution_offset + detail_limit],
                "execution_records_total": len(execution_records),
                "execution_records_offset": execution_offset,
                "execution_records_limit": detail_limit,
                "execution_records_has_more": execution_offset + detail_limit < len(execution_records),
                "execution_records_truncated": execution_offset + detail_limit < len(execution_records),
                "artifact_review_records": artifact_review_records[artifact_review_offset:artifact_review_offset + detail_limit],
                "artifact_review_records_total": len(artifact_review_records),
                "artifact_review_records_offset": artifact_review_offset,
                "artifact_review_records_limit": detail_limit,
                "artifact_review_records_has_more": artifact_review_offset + detail_limit < len(artifact_review_records),
                "artifact_review_records_truncated": artifact_review_offset + detail_limit < len(artifact_review_records),
            },
            "stage_quality": stage_metrics,
            "agent_profiles": finish_execution_buckets(profile_buckets),
            "workers": finish_execution_buckets(worker_buckets),
            "artifact_reviews": {
                **artifact_totals,
                "reviewed": reviewed,
                "rejection_rate": round(artifact_totals["rejected"] / reviewed * 100, 1) if reviewed else 0.0,
                "top_rejection_reasons": sorted(review_reasons.values(), key=lambda item: (-item["count"], item["reason"]))[:10],
            },
            "metric_notes": [
                "当前 Workflow Run 不保存独立模板 ID/版本；workflow_structures 按 Run 不可变快照中的阶段 key/name 序列归并，不冒充模板名称。",
                "执行成功率、失败率和耗时只统计 worker_outcome 为 SUCCEEDED/FAILED 且存在 worker_finished_at 的真实终态回报。",
                "返工次数按 retry_of_execution_id 统计；返工执行仍作为独立实际执行样本。",
                "Worker 维度仅统计有 worker_id 的终态回报；未分配 Worker 的执行不归入任何 Worker。",
                "交付物驳回率分母为已审核（APPROVED + REJECTED）数量；PENDING 不进入分母。",
                "驳回原因按人工审核意见原文归并，不推断根因类别；请勿将统计结果当作自动责任判定。",
                "每日趋势按 Run 开始日、Worker 终态回报日、人工审核日分别统计；空样本日的比率为 null，不以 0% 表示质量良好。",
            ],
            "read_only": True,
        }

    @app.get("/api/v1/projects/{project_id}/workflow-runs/{run_id}")
    def get_workflow_run(project_id: str, run_id: str, authorization: str = Header(None)):
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            row = c.execute("""SELECT wr.*,t.title AS task_title,r.title AS requirement_title
                FROM workflow_runs wr JOIN tasks t ON t.id=wr.task_id
                JOIN requirements r ON r.id=t.requirement_id
                WHERE wr.tenant_id=? AND wr.project_id=? AND wr.id=?""",
                (tenant_id,project_id,run_id)).fetchone()
            if not row: raise HTTPException(404,"Workflow Run not found")
            data = dict(row)
            snapshot_json = data.pop("workflow_snapshot_json") or "[]"
            data["snapshot_integrity"] = snapshot_integrity(snapshot_json, data.get("workflow_snapshot_sha256"))
            try:
                data["workflow_snapshot"] = json.loads(snapshot_json)
            except (TypeError, ValueError):
                data["workflow_snapshot"] = []
            event_total = c.execute("""SELECT COUNT(*) AS n FROM workflow_run_events
                WHERE tenant_id=? AND project_id=? AND workflow_run_id=?""",
                (tenant_id,project_id,run_id)).fetchone()["n"]
            events = c.execute("""SELECT id,event_type,from_stage_key,to_stage_key,actor_member_id,
                actor_type,comment,stage_snapshot_json,created_at,sequence_no FROM workflow_run_events
                WHERE tenant_id=? AND project_id=? AND workflow_run_id=?
                ORDER BY sequence_no DESC,id DESC LIMIT 50""",
                (tenant_id,project_id,run_id)).fetchall()
            data["events"] = []
            for event in reversed(events):
                item = dict(event)
                item["stage_snapshot"] = json.loads(item.pop("stage_snapshot_json") or "{}")
                data["events"].append(item)
            data["events_total"] = event_total
            data["events_has_more"] = event_total > len(data["events"])
            data["events_before_sequence"] = data["events"][0]["sequence_no"] if data["events"] else None
            children = c.execute("""SELECT id,status,current_stage_key,started_at,updated_at,completed_at,
                    restart_reason FROM workflow_runs
                    WHERE tenant_id=? AND project_id=? AND parent_run_id=?
                    ORDER BY started_at,id""", (tenant_id, project_id, run_id)).fetchall()
            data["child_runs"] = [dict(item) for item in children]
            return data

    @app.get("/api/v1/projects/{project_id}/workflow-runs/{run_id}/orchestration")
    def get_workflow_orchestration_decision(
        project_id: str,
        run_id: str,
        authorization: str = Header(None),
    ):
        """Explain the next safe Workflow action without executing it."""
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            run = c.execute(
                """SELECT id,task_id,status,current_stage_key,workflow_snapshot_json,workflow_snapshot_sha256
                   FROM workflow_runs
                   WHERE tenant_id=? AND project_id=? AND id=?""",
                (tenant_id, project_id, run_id),
            ).fetchone()
            if not run:
                raise HTTPException(404, "Workflow Run not found")
            require_valid_snapshot(run["workflow_snapshot_json"], run["workflow_snapshot_sha256"])
            try:
                snapshot = json.loads(run["workflow_snapshot_json"] or "[]")
            except (TypeError, ValueError):
                snapshot = []
            active_step = c.execute(
                """SELECT id,step_key,status,attempt_no,rework_of_step_instance_id
                   FROM workflow_step_instances
                   WHERE tenant_id=? AND workflow_run_id=? AND step_key=?
                     AND status IN ('PENDING','READY','RUNNING','REJECTED')
                   ORDER BY updated_at DESC,id DESC LIMIT 1""",
                (tenant_id, run_id, run["current_stage_key"]),
            ).fetchone()
            execution_rows = c.execute(
                """SELECT id,step_instance_id,stage_key,profile_key,status,worker_outcome,attempt_count,max_retries,available_at,superseded_by_execution_id
                   FROM workflow_agent_executions
                   WHERE tenant_id=? AND project_id=? AND task_id=? AND workflow_run_id=?
                     AND superseded_by_execution_id IS NULL
                   ORDER BY created_at,id""",
                (tenant_id, project_id, run["task_id"], run_id),
            ).fetchall()
            executions = []
            for execution in execution_rows:
                artifacts = c.execute(
                    """SELECT id,artifact_key,title,review_status,review_comment,
                              reviewed_by_member_id,reviewed_at
                       FROM workflow_agent_execution_artifacts
                       WHERE tenant_id=? AND execution_id=? ORDER BY created_at,id""",
                    (tenant_id, execution["id"]),
                ).fetchall()
                executions.append({
                    **dict(execution),
                    "artifacts": [dict(item) for item in artifacts],
                })
            from app.workflow.engine.orchestrator import evaluate_workflow_orchestration
            decision = evaluate_workflow_orchestration(
                workflow_snapshot=snapshot,
                current_stage_key=run["current_stage_key"],
                active_step_instance=dict(active_step) if active_step else None,
                executions=executions,
            )
            if run["status"] != "ACTIVE":
                decision = {
                    **decision,
                    "decision": "RUN_NOT_ACTIVE",
                    "action": "NO_AUTOMATIC_ACTION",
                    "blockers": [{"reason": "WORKFLOW_RUN_IS_" + run["status"]}],
                }
            return {
                "workflow_run_id": run_id,
                "task_id": run["task_id"],
                "run_status": run["status"],
                **decision,
            }

    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/advance")
    def advance_workflow_run(project_id: str, run_id: str, body: dict,
                             authorization: str = Header(None)):
        """Apply a freshly evaluated, single-edge transition through task governance."""
        expected_stage = body.get("expected_current_stage_key") if isinstance(body, dict) else None
        if not isinstance(expected_stage, str) or not expected_stage.strip():
            raise HTTPException(422, "expected_current_stage_key is required")
        if advance_task is None:
            raise HTTPException(503, "Workflow transition adapter is not configured")
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            require_project_access(c, project_id, current, write=True)
            run = c.execute(
                """SELECT id,task_id,status,current_stage_key,workflow_version_id,workflow_snapshot_json,workflow_snapshot_sha256
                   FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=?""",
                (tenant_id, project_id, run_id),
            ).fetchone()
            if not run:
                raise HTTPException(404, "Workflow Run not found")
            if run["workflow_version_id"]:
                raise HTTPException(409, "Use the active step or gate for a published workflow")
            if run["status"] != "ACTIVE":
                raise HTTPException(409, "Workflow Run is not active")
            if run["current_stage_key"] != expected_stage.strip():
                raise HTTPException(409, detail={
                    "message": "Workflow stage changed; refresh orchestration decision",
                    "current_stage_key": run["current_stage_key"],
                })
            require_valid_snapshot(run["workflow_snapshot_json"], run["workflow_snapshot_sha256"])
            snapshot = json.loads(run["workflow_snapshot_json"] or "[]")
            active_step = c.execute(
                """SELECT id,step_key,status,attempt_no,rework_of_step_instance_id
                   FROM workflow_step_instances
                   WHERE tenant_id=? AND workflow_run_id=? AND step_key=?
                     AND status IN ('PENDING','READY','RUNNING','REJECTED')
                   ORDER BY updated_at DESC,id DESC LIMIT 1""",
                (tenant_id, run_id, run["current_stage_key"]),
            ).fetchone()
            rows = c.execute(
                """SELECT id,step_instance_id,stage_key,profile_key,status,worker_outcome,attempt_count,max_retries,available_at,superseded_by_execution_id
                   FROM workflow_agent_executions
                   WHERE tenant_id=? AND project_id=? AND task_id=? AND workflow_run_id=?
                     AND superseded_by_execution_id IS NULL ORDER BY created_at,id""",
                (tenant_id, project_id, run["task_id"], run_id),
            ).fetchall()
            executions = []
            for execution in rows:
                artifacts = c.execute(
                    """SELECT id,artifact_key,title,review_status,review_comment,
                              reviewed_by_member_id,reviewed_at
                       FROM workflow_agent_execution_artifacts
                       WHERE tenant_id=? AND execution_id=? ORDER BY created_at,id""",
                    (tenant_id, execution["id"]),
                ).fetchall()
                executions.append({**dict(execution), "artifacts": [dict(a) for a in artifacts]})
            from app.workflow.engine.orchestrator import evaluate_workflow_orchestration
            decision = evaluate_workflow_orchestration(
                workflow_snapshot=snapshot,
                current_stage_key=run["current_stage_key"],
                active_step_instance=dict(active_step) if active_step else None,
                executions=executions,
            )
            human_manual_action = (
                decision.get("decision") == "WAITING_FOR_HUMAN"
                and decision.get("current_node_type") == "MANUAL"
            )
            orchestrator_transition = decision.get("decision") in ("READY_FOR_NEXT_STAGE", "REWORK_REQUIRED")
            if (not orchestrator_transition and not human_manual_action) or not decision.get("next_stage_key"):
                raise HTTPException(409, detail={
                    "message": "Workflow Orchestrator has not approved an automatic transition; a MANUAL stage requires an explicit human action",
                    "decision": decision,
                })
            next_type = decision.get("next_node_type")
            if next_type not in ("MANUAL", "SYSTEM", "AGENT"):
                raise HTTPException(409, detail={
                    "message": "Next node requires a configured runtime or explicit human action",
                    "decision": decision,
                })
            next_node = next(
                (node for node in snapshot if node.get("key") == decision["next_stage_key"]), None
            )
            node_config = (next_node or {}).get("node_config") or {}
            profile_key = str(node_config.get("agent_profile_key") or "").strip()
            if next_type == "AGENT" and not profile_key:
                raise HTTPException(409, detail={
                    "message": "AGENT node has no agent_profile_key; execution was not planned",
                    "decision": decision,
                })
            result = advance_task(
                c, run["task_id"], decision["next_stage_key"], current["id"],
                ("人工确认推进：" if human_manual_action else "Orchestrator 推进：")
                + run["current_stage_key"] + " → " + decision["next_stage_key"],
            )
            # Freeze the exact stage acceptance evidence into the immutable transition
            # event. This is written in the same transaction as the stage change.
            audit_stamp = now()
            acceptance_audit = {
                "schema_version": 1,
                "stage_key": run["current_stage_key"],
                "stage_decision": decision.get("decision"),
                "stage_acceptance": decision.get("stage_acceptance") or {},
                "actor_member_id": current["id"],
                "actor_type": "MEMBER",
                "advanced_at": audit_stamp,
                "from_stage_key": run["current_stage_key"],
                "to_stage_key": decision["next_stage_key"],
                "executions": [{
                    "execution_id": item.get("id"),
                    "profile_key": item.get("profile_key"),
                    "status": item.get("status"),
                    "worker_outcome": item.get("worker_outcome"),
                    "attempt_count": item.get("attempt_count"),
                    "max_retries": item.get("max_retries"),
                    "artifacts": [{
                        "artifact_id": artifact.get("id"),
                        "artifact_key": artifact.get("artifact_key"),
                        "title": artifact.get("title"),
                        "review_status": artifact.get("review_status"),
                        "reviewer_member_id": artifact.get("reviewed_by_member_id"),
                        "reviewed_at": artifact.get("reviewed_at"),
                        "review_comment": artifact.get("review_comment") or "",
                    } for artifact in item.get("artifacts") or []],
                } for item in executions if str(item.get("stage_key") or "").upper()
                     == str(run["current_stage_key"] or "").upper()
                     and not item.get("superseded_by_execution_id")],
            }
            workflow_event = c.execute(
                """SELECT id,stage_snapshot_json FROM workflow_run_events
                   WHERE tenant_id=? AND project_id=? AND workflow_run_id=?
                     AND actor_member_id=? AND from_stage_key=? AND to_stage_key=?
                   ORDER BY sequence_no DESC,id DESC LIMIT 1""",
                (tenant_id, project_id, run_id, current["id"],
                 run["current_stage_key"], decision["next_stage_key"]),
            ).fetchone()
            workflow_run_event_id = None
            if workflow_event:
                try:
                    transition_snapshot = json.loads(workflow_event["stage_snapshot_json"] or "{}")
                except (TypeError, ValueError):
                    transition_snapshot = {}
                if not isinstance(transition_snapshot, dict):
                    transition_snapshot = {}
                transition_snapshot["acceptance_audit"] = acceptance_audit
                c.execute(
                    "UPDATE workflow_run_events SET stage_snapshot_json=? WHERE tenant_id=? AND id=?",
                    (json.dumps(transition_snapshot, ensure_ascii=False, sort_keys=True),
                     tenant_id, workflow_event["id"]),
                )
                workflow_run_event_id = workflow_event["id"]
            planned_execution = None
            rework_executions = []
            if next_type == "AGENT" and decision.get("decision") == "REWORK_REQUIRED":
                from app.workflow.stores.agent_execution import create_retry_execution
                rework_sources = [
                    item for item in executions
                    if str(item.get("stage_key") or "").upper() == str(run["current_stage_key"] or "").upper()
                    and not item.get("superseded_by_execution_id")
                    and any(artifact.get("review_status") == "REJECTED"
                            for artifact in item.get("artifacts") or [])
                ]
                if not rework_sources:
                    raise HTTPException(409, detail={
                        "message": "Rework transition has no explicitly rejected source execution",
                        "decision": decision,
                    })
                try:
                    for source_execution in rework_sources:
                        created_rework = create_retry_execution(
                            c, tenant_id=tenant_id, project_id=project_id,
                            execution_id=source_execution["id"], actor_member_id=current["id"],
                            reason=("Workflow 回退返工：" + run["current_stage_key"]
                                    + " → " + decision["next_stage_key"]),
                            timestamp=now(), target_stage_key=decision["next_stage_key"],
                            profile_key=profile_key,
                            timeout_seconds=int(node_config.get("timeout_seconds", 1800)),
                            max_retries=int(node_config.get("max_retries", 1)),
                            retry_delay_seconds=int(node_config.get("retry_delay_seconds", 30)),
                        )
                        if created_rework is None:
                            raise HTTPException(409, detail={
                                "message": "Rejected source execution could not be linked to the rework stage",
                                "source_execution_id": source_execution["id"],
                            })
                        rework_executions.append(created_rework)
                except (TypeError, ValueError) as exc:
                    raise HTTPException(409, detail={
                        "message": "Rework AGENT node execution policy is invalid",
                        "reason": str(exc),
                    })
                planned_execution = rework_executions[0] if rework_executions else None
                created = bool(rework_executions)
            elif next_type == "AGENT":
                from app.workflow.stores.agent_execution import create_or_get_orchestrated_execution
                try:
                    planned_execution, created = create_or_get_orchestrated_execution(
                        c, tenant_id=tenant_id, project_id=project_id, task_id=run["task_id"],
                        workflow_run_id=run_id, stage_key=decision["next_stage_key"],
                        profile_key=profile_key, initiated_by_member_id=current["id"],
                        timeout_seconds=int(node_config.get("timeout_seconds", 1800)),
                        max_retries=int(node_config.get("max_retries", 1)),
                        retry_delay_seconds=int(node_config.get("retry_delay_seconds", 30)),
                        timestamp=now(),
                    )
                except (TypeError, ValueError) as exc:
                    raise HTTPException(409, detail={
                        "message": "AGENT node execution policy is invalid",
                        "reason": str(exc),
                    })
            else:
                created = False
            return {
                "workflow_run_id": run_id,
                "task_id": run["task_id"],
                "from_stage_key": run["current_stage_key"],
                "to_stage_key": decision["next_stage_key"],
                "next_node_type": next_type,
                "transition_event_id": result,
                "workflow_run_event_id": workflow_run_event_id,
                "agent_execution": ({
                    "id": planned_execution["id"],
                    "profile_key": planned_execution["profile_key"],
                    "status": planned_execution["status"],
                    "retry_of_execution_id": planned_execution.get("retry_of_execution_id"),
                    "created": created,
                } if planned_execution else None),
                "agent_executions": [{
                    "id": item["id"], "profile_key": item["profile_key"],
                    "status": item["status"], "retry_of_execution_id": item.get("retry_of_execution_id"),
                } for item in rework_executions],
                "status": "ADVANCED",
            }

    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/terminate")
    def terminate_workflow_run(project_id: str, run_id: str, body: dict,
                               authorization: str = Header(None)):
        reason = body.get("reason") if isinstance(body, dict) else None
        if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 1000:
            raise HTTPException(422, "A termination reason of 1 to 1000 characters is required")
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            # Termination is a governance action: only project owners/managers may do it.
            require_project_access(c, project_id, current, write=True)
            row = c.execute("""SELECT id,task_id,current_stage_key,workflow_snapshot_json
                FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=? AND status='ACTIVE'""",
                (tenant_id, project_id, run_id)).fetchone()
            if not row:
                exists = c.execute("""SELECT 1 FROM workflow_runs
                    WHERE tenant_id=? AND project_id=? AND id=?""",
                    (tenant_id, project_id, run_id)).fetchone()
                if not exists:
                    raise HTTPException(404, "Workflow Run not found")
                raise HTTPException(409, "Only an ACTIVE Workflow Run can be terminated")
            stamp = now()
            changed = c.execute("""UPDATE workflow_runs SET status='CANCELLED',
                completed_at=?,updated_at=? WHERE tenant_id=? AND project_id=? AND id=? AND status='ACTIVE'""",
                (stamp, stamp, tenant_id, project_id, run_id))
            if changed.rowcount != 1:
                raise HTTPException(409, "Workflow Run changed concurrently; refresh and retry")
            c.execute("""UPDATE workflow_step_instances SET status='CANCELLED',updated_at=?,completed_at=?
                WHERE tenant_id=? AND workflow_run_id=? AND status IN ('READY','RUNNING','PAUSED','PENDING')""",
                (stamp,stamp,tenant_id,run_id))
            c.execute("""UPDATE workflow_gate_instances SET status='CANCELLED',resolved_at=?
                WHERE tenant_id=? AND workflow_run_id=? AND status='WAITING'""",(stamp,tenant_id,run_id))
            c.execute("""UPDATE workflow_human_step_executions SET status='CANCELLED',updated_at=?,completed_at=?
                WHERE tenant_id=? AND workflow_run_id=? AND status='RUNNING'""",(stamp,stamp,tenant_id,run_id))
            c.execute("""UPDATE workflow_step_interventions SET status='CANCELLED',resolved_at=?
                WHERE tenant_id=? AND workflow_run_id=? AND status='OPEN'""",(stamp,tenant_id,run_id))
            try:
                snapshot = json.loads(row["workflow_snapshot_json"] or "[]")
            except (TypeError, ValueError):
                snapshot = []
            stage = next((item for item in snapshot if isinstance(item, dict)
                          and str(item.get("key")) == row["current_stage_key"]), {})
            c.execute("""INSERT INTO workflow_run_events
                (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,
                 to_stage_key,actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("wfre_" + __import__("uuid").uuid4().hex[:16], tenant_id, run_id,
                 project_id, row["task_id"], "RUN_TERMINATED", row["current_stage_key"],
                 row["current_stage_key"], current["id"], "MEMBER", reason.strip(),
                 json.dumps(stage, ensure_ascii=False), stamp,
                 c.execute("""SELECT COALESCE(MAX(sequence_no),0)+1 AS n FROM workflow_run_events
                    WHERE tenant_id=? AND workflow_run_id=?""", (tenant_id, run_id)).fetchone()["n"]))
            return {"id": run_id, "status": "CANCELLED", "completed_at": stamp}

    @app.post("/api/v1/projects/{project_id}/workflow-runs/{run_id}/restart")
    def restart_workflow_run(project_id: str, run_id: str, body: dict,
                              authorization: str = Header(None)):
        """Create a new immutable Run linked to a terminal parent Run."""
        reason = body.get("reason") if isinstance(body, dict) else None
        key = body.get("idempotency_key") if isinstance(body, dict) else None
        if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 1000:
            raise HTTPException(422, "A restart reason of 1 to 1000 characters is required")
        if not isinstance(key, str) or not (8 <= len(key.strip()) <= 128):
            raise HTTPException(422, "An idempotency_key of 8 to 128 characters is required")
        key = key.strip()
        with conn() as c:
            current, tenant_id = project_context(c, project_id, authorization)
            require_project_access(c, project_id, current, write=True)
            parent = c.execute("""SELECT id,task_id,status,workflow_snapshot_json,workflow_snapshot_sha256,workflow_version_id
                FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=?""",
                (tenant_id, project_id, run_id)).fetchone()
            if not parent:
                raise HTTPException(404, "Workflow Run not found")
            # Serialize a restart with the explicit delivery of this task.
            c.execute("SELECT id FROM tasks WHERE id=? FOR UPDATE", (parent["task_id"],))
            # Idempotent replay is resolved before parent-state validation: a retry of the
            # same request must return the already-created child even if its parent later changes.
            prior = c.execute("""SELECT id,parent_run_id,status,current_stage_key FROM workflow_runs
                WHERE tenant_id=? AND project_id=? AND task_id=? AND restart_idempotency_key=?""",
                (tenant_id, project_id, parent["task_id"], key)).fetchone()
            if prior:
                if prior["parent_run_id"] != run_id:
                    raise HTTPException(409, "Idempotency key was already used for another parent Workflow Run")
                return {"id": prior["id"], "parent_run_id": run_id, "status": prior["status"],
                        "current_stage_key": prior["current_stage_key"],
                        "created": False, "idempotent_replay": True}
            from app.api.requirements.versioned_acceptance import protect_accepted_pilot_task
            protect_accepted_pilot_task(c, parent["task_id"])
            if parent["status"] not in ("COMPLETED", "CANCELLED"):
                raise HTTPException(409, detail={
                    "code": "WORKFLOW_RUN_NOT_TERMINAL",
                    "message": "Only a completed or cancelled Workflow Run can be restarted",
                    "status": parent["status"],
                })
            require_valid_snapshot(parent["workflow_snapshot_json"], parent["workflow_snapshot_sha256"])
            # A child Task cannot be reopened underneath a completed Work Package parent.
            # Restart the parent workflow first so aggregate state remains truthful.
            package_parent = c.execute("""SELECT w.parent_task_id,parent.status
                FROM task_work_packages w JOIN tasks parent ON parent.id=w.parent_task_id
                WHERE w.tenant_id=? AND w.project_id=? AND w.child_task_id=? AND w.status='ACTIVE'
                LIMIT 1""", (tenant_id, project_id, parent["task_id"])).fetchone()
            if package_parent and package_parent["status"] == "DONE":
                raise HTTPException(409, detail={
                    "code": "WORK_PACKAGE_PARENT_TERMINAL",
                    "parent_task_id": package_parent["parent_task_id"],
                    "message": "Restart the completed Work Package parent before restarting this child Task",
                })
            active = c.execute("""SELECT id FROM workflow_runs
                WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE' LIMIT 1""",
                (tenant_id, project_id, parent["task_id"])).fetchone()
            if active:
                raise HTTPException(409, detail={
                    "code": "WORKFLOW_RUN_ALREADY_ACTIVE",
                    "active_workflow_run_id": active["id"],
                    "message": "Task already has an ACTIVE Workflow Run",
                })
            try:
                snapshot = json.loads(parent["workflow_snapshot_json"] or "[]")
            except (TypeError, ValueError):
                raise HTTPException(409, "Parent Workflow Run snapshot is malformed")
            if not isinstance(snapshot, list) or not snapshot:
                raise HTTPException(409, "Parent Workflow Run snapshot is empty or invalid")
            nodes = [node for node in snapshot if isinstance(node, dict) and str(node.get("key") or "").strip()]
            if not nodes:
                raise HTTPException(409, "Parent Workflow Run has no valid stages")
            def stage_sort_key(node):
                raw_order = node.get("order", 999)
                try:
                    order = int(raw_order)
                except (TypeError, ValueError):
                    order = 999
                return (order, str(node.get("key", "")))
            ordered = sorted(nodes, key=stage_sort_key)
            if not ordered or not str(ordered[0].get("key") or "").strip():
                raise HTTPException(409, "Parent Workflow Run has no valid initial stage")
            initial = ordered[0]
            stage_key = str(initial["key"]).strip()
            # Restart creates a new execution attempt for the same Task. Keep the Task
            # status aligned with the new Run's first stage instead of leaving it DONE/CANCELLED.
            task_row = c.execute("""SELECT status,progress FROM tasks
                WHERE id=? AND EXISTS (
                    SELECT 1 FROM requirements r JOIN projects p ON p.id=r.project_id
                    WHERE r.id=tasks.requirement_id AND p.id=? AND p.tenant_id=?
                )""", (parent["task_id"], project_id, tenant_id)).fetchone()
            if not task_row:
                raise HTTPException(404, "Workflow Run task not found")
            if not parent["workflow_version_id"] and stage_key in ("DONE", "CANCELLED", "CLOSED", "ARCHIVED"):
                raise HTTPException(409, detail={
                    "code": "WORKFLOW_RUN_INVALID_INITIAL_STAGE",
                    "message": "Restart snapshot cannot start from a terminal stage",
                    "stage_key": stage_key,
                })
            stamp = now()
            new_id = "wfr_" + __import__("uuid").uuid4().hex[:16]
            inserted = c.execute("""INSERT INTO workflow_runs
                (id,tenant_id,project_id,task_id,status,current_stage_key,workflow_snapshot_json,
                 workflow_snapshot_sha256,started_at,updated_at,parent_run_id,restart_idempotency_key,restart_reason,workflow_version_id)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                (new_id,tenant_id,project_id,parent["task_id"],"ACTIVE",stage_key,
                 parent["workflow_snapshot_json"],parent["workflow_snapshot_sha256"],stamp,stamp,
                 run_id,key,reason.strip(),parent["workflow_version_id"]))
            if inserted.rowcount != 1:
                prior = c.execute("""SELECT id,parent_run_id,status,current_stage_key FROM workflow_runs
                    WHERE tenant_id=? AND project_id=? AND task_id=? AND restart_idempotency_key=?""",
                    (tenant_id, project_id, parent["task_id"], key)).fetchone()
                if prior and prior["parent_run_id"] == run_id:
                    return {"id":prior["id"],"parent_run_id":run_id,"status":prior["status"],
                            "current_stage_key":prior["current_stage_key"],
                            "created":False,"idempotent_replay":True}
                active = c.execute("""SELECT id FROM workflow_runs
                    WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE' LIMIT 1""",
                    (tenant_id, project_id, parent["task_id"])).fetchone()
                raise HTTPException(409, detail={
                    "code":"WORKFLOW_RUN_ALREADY_ACTIVE",
                    "active_workflow_run_id":active["id"] if active else None,
                    "message":"Task already has an ACTIVE Workflow Run",
                })
            create_step_instance(c, tenant_id=tenant_id, workflow_run_id=new_id, step_key=stage_key,
                                 step_definition=initial, timestamp=stamp, status="READY", attempt_no=1)
            # The new Run becomes the source of truth for the Task's workflow stage.
            # Reset progress because prior delivery evidence belongs to the parent attempt.
            c.execute("""UPDATE tasks SET status=?,progress=?,updated_at=?
                WHERE id=?""", (stage_key, 0, stamp, parent["task_id"]))
            if sync_work_package_parent:
                sync_work_package_parent(c, parent["task_id"], current.get("id"), "workflow_run_restarted")
            c.execute("""INSERT INTO events
                (id,event_type,actor_member_id,task_id,payload,created_at,tenant_id)
                VALUES(?,?,?,?,?,?,?)""",
                ("evt_"+__import__("uuid").uuid4().hex[:16], "task.workflow.restarted",
                 current.get("id"), parent["task_id"],
                 json.dumps({"from_status":task_row["status"],"to_status":stage_key,
                             "parent_workflow_run_id":run_id,"workflow_run_id":new_id,
                             "reason":reason.strip()}, ensure_ascii=False), stamp, tenant_id))
            c.execute("""INSERT INTO workflow_run_events
                (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,to_stage_key,
                 actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
                ("wfre_"+__import__("uuid").uuid4().hex[:16],tenant_id,new_id,project_id,
                 parent["task_id"],"RUN_RESTARTED",None,stage_key,current.get("id"),"MEMBER",
                 reason.strip(),json.dumps(initial,ensure_ascii=False),stamp))
            return {"id":new_id,"parent_run_id":run_id,"status":"ACTIVE",
                    "current_stage_key":stage_key,"created":True,"idempotent_replay":False}

    @app.get("/api/v1/projects/{project_id}/workflow-runs/{run_id}/lineage")
    def get_workflow_run_lineage(project_id: str, run_id: str, authorization: str = Header(None)):
        """Return the tenant/project-scoped parent/child restart lineage for one Run."""
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            root = c.execute("""SELECT id,task_id,status,current_stage_key,started_at,updated_at,
                    completed_at,parent_run_id,restart_reason FROM workflow_runs
                    WHERE tenant_id=? AND project_id=? AND id=?""",
                (tenant_id, project_id, run_id)).fetchone()
            if not root:
                raise HTTPException(404, "Workflow Run not found")
            chain = []
            cursor = root
            seen = set()
            while cursor and cursor["id"] not in seen:
                seen.add(cursor["id"])
                chain.append(dict(cursor))
                parent_id = cursor["parent_run_id"]
                if not parent_id:
                    break
                cursor = c.execute("""SELECT id,task_id,status,current_stage_key,started_at,updated_at,
                        completed_at,parent_run_id,restart_reason FROM workflow_runs
                        WHERE tenant_id=? AND project_id=? AND id=?""",
                    (tenant_id, project_id, parent_id)).fetchone()
            children = c.execute("""SELECT id,task_id,status,current_stage_key,started_at,updated_at,
                    completed_at,parent_run_id,restart_reason FROM workflow_runs
                    WHERE tenant_id=? AND project_id=? AND parent_run_id=?
                    ORDER BY started_at,id""", (tenant_id, project_id, run_id)).fetchall()
            return {"workflow_run_id":run_id,"ancestors":list(reversed(chain)),
                    "children":[dict(item) for item in children]}
    
    @app.get("/api/v1/projects/{project_id}/workflow-runs/{run_id}/trace")
    def get_workflow_run_trace(project_id: str, run_id: str, authorization: str = Header(None)):
        """Read-only SDLC trace across restart lineage and related Work Package tasks."""
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            run = c.execute("""SELECT wr.id,wr.task_id,wr.status,wr.current_stage_key,
                    wr.parent_run_id,wr.started_at,wr.updated_at,wr.completed_at,
                    t.title AS task_title,t.description AS task_description,t.status AS task_status,
                    t.progress,t.requirement_id,r.title AS requirement_title,r.description AS requirement_description
                FROM workflow_runs wr JOIN tasks t ON t.id=wr.task_id
                JOIN requirements r ON r.id=t.requirement_id
                WHERE wr.tenant_id=? AND wr.project_id=? AND wr.id=?""",
                (tenant_id,project_id,run_id)).fetchone()
            if not run:
                raise HTTPException(404,"Workflow Run not found")

            # Traverse the whole restart family (ancestors, siblings and descendants),
            # always scoped by tenant and project. A visited set also protects legacy cycles.
            family={}
            pending=[run_id]
            while pending:
                current_id=pending.pop()
                if current_id in family:
                    continue
                current=c.execute("""SELECT id,task_id,status,current_stage_key,parent_run_id,
                        started_at,updated_at,completed_at,restart_reason
                    FROM workflow_runs WHERE tenant_id=? AND project_id=? AND id=?""",
                    (tenant_id,project_id,current_id)).fetchone()
                if not current:
                    continue
                family[current_id]=dict(current)
                if current["parent_run_id"]:
                    pending.append(current["parent_run_id"])
                child_rows=c.execute("""SELECT id FROM workflow_runs
                    WHERE tenant_id=? AND project_id=? AND parent_run_id=?""",
                    (tenant_id,project_id,current_id)).fetchall()
                pending.extend(row["id"] for row in child_rows if row["id"] not in family)
            lineage_runs=sorted(family.values(),key=lambda item:(item.get("started_at") or "",item["id"]))
            run_ids=list(family)
            run_marks=",".join("?" for _ in run_ids)

            task_ids={item["task_id"] for item in lineage_runs}
            # Expand the task set through the Work Package edges connected to any
            # task in the restart family; this captures parent/child delivery lineage.
            package_rows=[]
            changed=True
            while changed:
                changed=False
                marks=",".join("?" for _ in task_ids)
                rows=c.execute(f"""SELECT w.id,w.parent_task_id,w.child_task_id,w.status,
                        w.assignee_member_id,w.agent_name,w.correlation_id,w.sla_due_at,
                        w.created_at,child.title AS child_task_title,
                        child.status AS child_task_status,child.progress AS child_task_progress,
                        parent.title AS parent_task_title,parent.status AS parent_task_status
                    FROM task_work_packages w
                    JOIN tasks child ON child.id=w.child_task_id
                    JOIN tasks parent ON parent.id=w.parent_task_id
                    WHERE w.tenant_id=? AND w.project_id=?
                      AND (w.parent_task_id IN ({marks}) OR w.child_task_id IN ({marks}))
                    ORDER BY w.created_at,w.id""",
                    (tenant_id,project_id,*task_ids,*task_ids)).fetchall()
                known={row["id"] for row in package_rows}
                for row in rows:
                    if row["id"] not in known:
                        package_rows.append(dict(row))
                    for linked in (row["parent_task_id"],row["child_task_id"]):
                        if linked not in task_ids:
                            task_ids.add(linked); changed=True
            task_ids_list=sorted(task_ids)
            task_marks=",".join("?" for _ in task_ids_list)
            task_rows=c.execute(f"""SELECT t.id,t.title,t.description,t.status,t.progress,
                    t.requirement_id FROM tasks t
                    JOIN requirements r ON r.id=t.requirement_id
                    JOIN projects p ON p.id=r.project_id
                    WHERE p.tenant_id=? AND p.id=? AND t.id IN ({task_marks})
                    ORDER BY t.id""",(tenant_id,project_id,*task_ids_list)).fetchall()

            execution_rows=c.execute(f"""SELECT id,tenant_id,project_id,task_id,workflow_run_id,
                    stage_key,profile_key,status,worker_outcome,worker_id,attempt_count,max_retries,
                    retry_of_execution_id,superseded_by_execution_id,created_at,worker_started_at,worker_finished_at
                FROM workflow_agent_executions
                WHERE tenant_id=? AND project_id=? AND workflow_run_id IN ({run_marks})
                ORDER BY created_at,id""",(tenant_id,project_id,*run_ids)).fetchall()
            executions=[]
            for execution in execution_rows:
                item=dict(execution)
                artifact_rows=c.execute("""SELECT id,artifact_key,title,review_status,review_comment,
                        reviewed_by_member_id,reviewed_at,created_at
                    FROM workflow_agent_execution_artifacts
                    WHERE tenant_id=? AND execution_id=? ORDER BY created_at,id""",
                    (tenant_id,execution["id"])).fetchall()
                item["artifacts"]=[dict(a) for a in artifact_rows]
                executions.append(item)

            artifact_rows=c.execute(f"""SELECT a.id AS artifact_id,a.task_id,a.artifact_type,a.uri,a.commit_sha,a.metadata AS metadata_json,
                    a.created_at,v.id AS artifact_version_id,v.version_number,v.review_status,
                    v.review_comment,v.reviewed_by_member_id,v.reviewed_at,v.work_package_id,
                    v.actor_type,v.actor_member_id,v.agent_id
                FROM artifacts a LEFT JOIN artifact_versions v ON v.artifact_id=a.id
                WHERE a.tenant_id=? AND a.task_id IN ({task_marks})
                ORDER BY a.created_at,a.id,v.version_number""",
                (tenant_id,*task_ids_list)).fetchall()
            task_events=c.execute(f"""SELECT id,event_type,actor_member_id,task_id,payload,created_at
                FROM events WHERE tenant_id=? AND task_id IN ({task_marks})
                ORDER BY created_at,id""",(tenant_id,*task_ids_list)).fetchall()
            step_instance_rows = c.execute(
                """SELECT id,step_key,status,attempt_no,rework_of_step_instance_id,
                          started_at,updated_at,completed_at
                   FROM workflow_step_instances
                   WHERE tenant_id=? AND workflow_run_id IN ({})
                   ORDER BY updated_at,id""".format(run_marks),
                (tenant_id,*run_ids),
            ).fetchall()
            gate_instance_rows = c.execute(
                """SELECT id,workflow_run_id,step_instance_id,gate_key,status,
                          approver_snapshot_json,definition_snapshot_json,opened_at,resolved_at
                   FROM workflow_gate_instances
                   WHERE tenant_id=? AND workflow_run_id IN ({})
                   ORDER BY opened_at,id""".format(run_marks),
                (tenant_id,*run_ids),
            ).fetchall()
            run_events=c.execute(f"""SELECT id,workflow_run_id,event_type,from_stage_key,to_stage_key,
                    actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no
                FROM workflow_run_events WHERE tenant_id=? AND project_id=?
                  AND workflow_run_id IN ({run_marks})
                ORDER BY created_at,workflow_run_id,sequence_no,id""",
                (tenant_id,project_id,*run_ids)).fetchall()
            parsed_task_events=[]
            for event in task_events:
                value=dict(event)
                try: value["payload"]=json.loads(value.get("payload") or "{}")
                except (TypeError,ValueError): value["payload"]={}
                parsed_task_events.append(value)
            parsed_run_events=[]
            for event in run_events:
                value=dict(event)
                try: value["stage_snapshot"]=json.loads(value.pop("stage_snapshot_json") or "{}")
                except (TypeError,ValueError):
                    value.pop("stage_snapshot_json",None); value["stage_snapshot"]={}
                parsed_run_events.append(value)
            parsed_artifacts=[]
            for raw_artifact in artifact_rows:
                artifact=dict(raw_artifact)
                try:
                    metadata=json.loads(artifact.pop("metadata_json",None) or "{}")
                except (TypeError,ValueError):
                    metadata={}
                if not isinstance(metadata,dict):
                    metadata={}
                # These are submitted claims/links, not proof that an external
                # Git provider or CI system was queried by DAEP.
                evidence_fields=("repository_url","repository","branch","commit_url",
                    "merge_request_url","merge_request_id","merge_request_iid",
                    "pipeline_url","pipeline_id","pipeline_status","pipeline_provider",
                    "test_report_url","test_report_uri","test_status","coverage_percent",
                    "failed_tests","passed_tests","total_tests")
                evidence={key:metadata[key] for key in evidence_fields if key in metadata}
                artifact["metadata"]=metadata
                artifact["engineering_evidence"]={
                    "commit_sha":artifact.get("commit_sha"),
                    "submitted_evidence":evidence,
                    "source":"artifact_submission_metadata" if evidence else "commit_sha_only" if artifact.get("commit_sha") else "not_provided",
                }
                parsed_artifacts.append(artifact)
            return {
                "workflow_run":dict(run),
                "requirement":{"id":run["requirement_id"],"title":run["requirement_title"],
                               "description":run["requirement_description"]},
                "task":{"id":run["task_id"],"title":run["task_title"],"description":run["task_description"],
                        "status":run["task_status"],"progress":run["progress"]},
                "tasks":[dict(item) for item in task_rows],
                "lineage_runs":lineage_runs,
                "work_packages":package_rows,
                "step_instances":[dict(item) for item in step_instance_rows],
                "gate_instances":[dict(item) for item in gate_instance_rows],
                "executions":executions,
                "artifacts":parsed_artifacts,
                "workflow_events":parsed_run_events,
                "task_events":parsed_task_events,
            }

    @app.get("/api/v1/projects/{project_id}/artifacts/{artifact_id}/trace")
    def get_artifact_sdlc_trace(project_id: str, artifact_id: str, authorization: str = Header(None)):
        """Reverse lookup from a formal Artifact to its Task and all associated Workflow Runs."""
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            artifact = c.execute("""SELECT a.id,a.task_id,a.artifact_type,a.uri,a.commit_sha,
                    a.metadata,a.created_at,t.title AS task_title,r.id AS requirement_id,
                    r.title AS requirement_title
                FROM artifacts a JOIN tasks t ON t.id=a.task_id
                JOIN requirements r ON r.id=t.requirement_id
                JOIN projects p ON p.id=r.project_id
                WHERE a.id=? AND a.tenant_id=? AND p.id=? AND p.tenant_id=?""",
                (artifact_id,tenant_id,project_id,tenant_id)).fetchone()
            if not artifact:
                raise HTTPException(404,"Artifact not found")
            run_rows=c.execute("""SELECT id FROM workflow_runs
                WHERE tenant_id=? AND project_id=? AND task_id=?
                ORDER BY started_at,id""",(tenant_id,project_id,artifact["task_id"])).fetchall()
            run_ids=[row["id"] for row in run_rows]
            return {
                "artifact":dict(artifact),
                "requirement":{"id":artifact["requirement_id"],"title":artifact["requirement_title"]},
                "task":{"id":artifact["task_id"],"title":artifact["task_title"]},
                "workflow_run_ids":run_ids,
                "workflow_traces":[get_workflow_run_trace(project_id,item,authorization) for item in run_ids],
            }

    @app.get("/api/v1/projects/{project_id}/workflow-runs/{run_id}/events")
    def list_workflow_run_events(project_id: str, run_id: str, before_sequence: int,
                                 limit: int = 50, authorization: str = Header(None)):
        if limit < 1 or limit > 100 or before_sequence < 1:
            raise HTTPException(422, "Invalid event pagination")
        with conn() as c:
            _, tenant_id = project_context(c, project_id, authorization)
            exists = c.execute("""SELECT 1 FROM workflow_runs
                WHERE tenant_id=? AND project_id=? AND id=?""",
                (tenant_id,project_id,run_id)).fetchone()
            if not exists:
                raise HTTPException(404,"Workflow Run not found")
            rows = c.execute("""SELECT id,event_type,from_stage_key,to_stage_key,actor_member_id,
                actor_type,comment,stage_snapshot_json,created_at,sequence_no
                FROM workflow_run_events WHERE tenant_id=? AND project_id=? AND workflow_run_id=?
                AND sequence_no<? ORDER BY sequence_no DESC,id DESC LIMIT ?""",
                (tenant_id,project_id,run_id,before_sequence,limit + 1)).fetchall()
            has_more = len(rows) > limit
            rows = rows[:limit]
            items=[]
            for event in reversed(rows):
                item=dict(event)
                item["stage_snapshot"]=json.loads(item.pop("stage_snapshot_json") or "{}")
                items.append(item)
            return {"items":items,"has_more":has_more,
                    "before_sequence":items[0]["sequence_no"] if items else None}
