"""Shared, non-mutating prerequisites for published Task delivery.

Both preflight and the locked command stop at the first failing prerequisite.
HTTP errors from the command keep their previous status and public detail.
"""
import json

from fastapi import HTTPException

from app.core.technical_acceptance import require_confirmed_technical_delivery
from app.workflow.engine.governance import enforce_project_gate
from app.workflow.stores.runs import workflow_snapshot_digest


class DeliveryBlock(HTTPException):
    def __init__(self, code, detail, *, status_code=409, gate_key=None, related=None):
        super().__init__(status_code=status_code, detail=detail)
        self.code = code
        self.gate_key = gate_key
        self.related = related


def checked(code, check, *args):
    try:
        return check(*args)
    except HTTPException as exc:
        if exc.status_code not in (403, 409):
            raise
        raise DeliveryBlock(code, exc.detail, status_code=exc.status_code) from exc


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


def check_run(c, tenant, pid, tid, run):
    if latest_run_id(c, tenant, pid, tid) != run["id"] or c.execute("""
        SELECT 1 FROM workflow_runs WHERE tenant_id=? AND project_id=? AND task_id=? AND status='ACTIVE'
    """, (tenant, pid, tid)).fetchone():
        raise DeliveryBlock("LATEST_COMPLETED_RUN_REQUIRED", "Only the latest completed Run can finalize this task")
    checked("PUBLISHED_RUN_INCOMPLETE", enforce_published_run_complete, c, run)


def prior_delivery(c, tenant, tid, key, task):
    prior = c.execute("SELECT id FROM events WHERE tenant_id=? AND task_id=? AND idempotency_key=?",
                      (tenant, tid, key)).fetchone()
    if prior and task["status"] == "DONE":
        return prior
    if prior or task["status"] in ("DONE", "CANCELLED", "CLOSED", "ARCHIVED"):
        raise DeliveryBlock("TASK_TERMINAL", "Task is already terminal; no delivery changes were made")
    return None


def signed_delivery_receipt(c, tenant, pid, tid, run):
    """Read a historical signature, never the current/latest artifact on the task."""
    row = c.execute("""SELECT id,payload FROM events WHERE tenant_id=? AND task_id=?
        AND idempotency_key=? AND event_type='task.workflow.transitioned'
        AND actor_member_id IS NOT NULL""", (tenant, tid, "published-delivery:" + run["id"])).fetchone()
    if not row:
        return None
    try:
        data = json.loads(row["payload"])
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or (
        data.get("project_id"), data.get("workflow_run_id"), data.get("workflow_version_id"),
        data.get("to_status"), data.get("actor_type"),
    ) != (pid, run["id"], run["workflow_version_id"], "DONE", "MEMBER"):
        return None
    vid, number = data.get("artifact_version_id"), data.get("artifact_version_number")
    if not isinstance(vid, str) or type(number) is not int or number <= 0:
        return None
    matching = c.execute("""SELECT 1 FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id
        AND a.task_id=v.task_id AND a.tenant_id=v.tenant_id
        WHERE v.tenant_id=? AND v.task_id=? AND v.id=? AND v.version_number=?""",
        (tenant, tid, vid, number)).fetchone()
    if not matching:
        return None
    return {"event_id": row["id"], "task_id": tid, "run_id": run["id"],
            "artifact_version_id": vid, "artifact_version_number": number}


def check_evidence(c, quality, pid, tid, run, member, *, technical_candidate=None):
    evidence = c.execute("""SELECT id,version_number,review_status,created_at FROM artifact_versions
        WHERE task_id=? ORDER BY version_number DESC LIMIT 1""", (tid,)).fetchone()
    error = "The latest Task artifact version must be submitted for this Run and human-approved"
    if not evidence:
        raise DeliveryBlock("MISSING_TASK_ARTIFACT", error)
    if evidence["created_at"] < run["started_at"]:
        raise DeliveryBlock("ARTIFACT_BEFORE_RUN", error)
    if evidence["review_status"] != "APPROVED":
        code = "LATEST_ARTIFACT_REJECTED" if evidence["review_status"] == "REJECTED" else "ARTIFACT_REVIEW_REQUIRED"
        raise DeliveryBlock(code, error)
    checked("TECHNICAL_ACCEPTANCE_REQUIRED", require_confirmed_technical_delivery, c, tid, evidence["id"])
    # Only preflight asks for this intermediate fact. The command continues to
    # require ALL guards below; this is never a delivery candidate or signature.
    if technical_candidate is not None:
        technical_candidate.update(version_id=evidence["id"], version_number=evidence["version_number"])
    report = quality["artifact_version_quality"](c, evidence["id"])
    if not report or report["status"] == "FAIL":
        raise DeliveryBlock("ARTIFACT_QUALITY_UNKNOWN" if not report else "ARTIFACT_QUALITY_FAILED",
                            "Artifact quality gate failed; task delivery is blocked")
    checked("REQUIRED_ARTIFACT_TYPES", quality["enforce_required_artifact_types"], c, tid, report)
    checked("DONE_QUALITY_GATE", quality["enforce_task_quality_stage"], c, tid, "DONE")
    checked("OPEN_TASK_RISK", quality["enforce_task_risk_resolution"], c, tid)

    for gate in c.execute("SELECT gate_key FROM project_gates WHERE project_id=?", (pid,)).fetchall():
        try:
            enforce_project_gate(c, pid, gate["gate_key"], member["id"], tid, "DONE")
        except HTTPException as exc:
            if exc.status_code not in (403, 409):
                raise
            code = "PROJECT_GATE_ROLE" if exc.status_code == 403 else "PROJECT_GATE"
            if isinstance(exc.detail, dict) and exc.detail.get("code") == "INVALID_GATE_REQUIRED_ROLES":
                code = "GATE_CONFIGURATION_REQUIRED"
            elif isinstance(exc.detail, dict) and exc.detail.get("pending_task_ids"):
                code = "OTHER_REQUIREMENT_TASKS_PENDING"
            related = ({"kind": "REQUIREMENT_TASK", "task_id": exc.detail["pending_task_ids"][0]}
                       if code == "OTHER_REQUIREMENT_TASKS_PENDING" else None)
            raise DeliveryBlock(code, exc.detail, status_code=exc.status_code,
                                gate_key=gate["gate_key"], related=related) from exc
    unfinished = c.execute("""SELECT w.id,t.id AS child_id,t.status,w.project_id,w.tenant_id,
            r.project_id AS child_project_id, EXISTS (SELECT 1 FROM artifacts a WHERE a.task_id=t.id) AS has_artifact
        FROM task_work_packages w JOIN tasks t ON t.id=w.child_task_id
        LEFT JOIN requirements r ON r.id=t.requirement_id
        WHERE w.parent_task_id=? AND w.status='ACTIVE' AND
          (t.status<>'DONE' OR NOT EXISTS (SELECT 1 FROM artifacts a WHERE a.task_id=t.id))
        ORDER BY w.id LIMIT 1""", (tid,)).fetchone()
    if unfinished:
        # Preserve the original blocker even for inconsistent historical links.
        # Never expose a cross-project identity from such a link in the read model.
        related = None
        if unfinished["project_id"] == unfinished["child_project_id"] == pid and unfinished["tenant_id"] == run["tenant_id"]:
            related = {"kind": "WORK_PACKAGE", "work_package_id": unfinished["id"], "task_id": unfinished["child_id"],
                       "task_done": unfinished["status"] == "DONE", "has_artifact": unfinished["has_artifact"]}
        raise DeliveryBlock("ACTIVE_WORK_PACKAGES_UNDELIVERED",
                            "Active work packages must be completed and carry delivery evidence", related=related)
    return evidence
