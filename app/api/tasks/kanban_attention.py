"""Project board advisory facts; never used as workflow authorization."""
import json
from datetime import datetime


def _utc(value):
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.isoformat() if parsed.utcoffset() is not None else None
    except (ValueError, TypeError):
        return None


def kanban_attention(c, pid):
    # Project-scoped read: latest Run, exact unambiguous current step, its waiting gate,
    # and the formal delivery command's audit event. No historical payload exposed.
    rows = c.execute("""WITH latest AS (
        SELECT DISTINCT ON (w.task_id) w.task_id,w.id,w.tenant_id,w.status,w.workflow_version_id,
               w.current_stage_key,w.completed_at,t.status AS task_status
        FROM workflow_runs w JOIN projects p ON p.id=w.project_id AND p.tenant_id=w.tenant_id
        JOIN tasks t ON t.id=w.task_id JOIN requirements r ON r.id=t.requirement_id AND r.project_id=p.id
        WHERE p.id=? ORDER BY w.task_id,w.started_at DESC,w.id DESC
    ), current_steps AS (
        SELECT s.workflow_run_id,s.tenant_id,s.step_key,s.status,
               CASE WHEN s.status='READY' THEN s.step_definition_snapshot_json END AS step_definition_snapshot_json,
               count(*) OVER (PARTITION BY s.workflow_run_id) AS matches
        FROM workflow_step_instances s JOIN latest w ON w.id=s.workflow_run_id AND w.tenant_id=s.tenant_id
        WHERE w.status='ACTIVE' AND s.status IN ('PENDING','READY','RUNNING','PAUSED')
    )
    SELECT w.task_id,w.tenant_id,w.id AS run_id,w.status,w.task_status,w.workflow_version_id,w.completed_at,
           s.status AS step_status,s.step_definition_snapshot_json,
           g.opened_at AS gate_opened_at,g.id AS gate_id,e.created_at AS delivery_at,e.payload AS delivery_payload
    FROM latest w LEFT JOIN current_steps s ON s.workflow_run_id=w.id AND s.tenant_id=w.tenant_id AND s.matches=1 AND s.step_key=w.current_stage_key
    LEFT JOIN LATERAL (
        SELECT g.id,g.opened_at FROM workflow_gate_instances g
        JOIN workflow_step_instances source ON source.id=g.step_instance_id
            AND source.tenant_id=g.tenant_id AND source.workflow_run_id=g.workflow_run_id
        WHERE g.workflow_run_id=w.id AND g.tenant_id=w.tenant_id AND g.status='WAITING'
          AND w.status='ACTIVE' AND w.workflow_version_id IS NOT NULL
          AND source.step_key=w.current_stage_key AND source.status='COMPLETED'
          AND NOT EXISTS (
              SELECT 1 FROM workflow_step_instances active
              WHERE active.workflow_run_id=w.id AND active.tenant_id=w.tenant_id
              AND active.status IN ('PENDING','READY','RUNNING','PAUSED')
          )
          AND (SELECT count(*) FROM workflow_gate_instances pending
               WHERE pending.workflow_run_id=w.id AND pending.tenant_id=w.tenant_id
                 AND pending.status='WAITING')=1
    ) g ON TRUE
    LEFT JOIN events e ON e.idempotency_key=('published-delivery:' || w.id)
      AND e.tenant_id=w.tenant_id AND e.task_id=w.task_id AND e.event_type='task.workflow.transitioned'
      AND e.actor_member_id IS NOT NULL AND w.task_status='DONE' AND w.status='COMPLETED'""",(pid,)).fetchall()
    result = {}
    receipts = {}
    for row in rows:
        reason, waiting, completed = None, None, None
        if row["task_status"] == "DONE":
            if row["workflow_version_id"] and row["delivery_payload"]:
                try:
                    payload = json.loads(row["delivery_payload"])
                    if isinstance(payload,dict) and (
                        payload.get("project_id"),payload.get("workflow_run_id"),payload.get("workflow_version_id"),
                        payload.get("actor_type"),payload.get("to_status")
                    ) == (pid,row["run_id"],row["workflow_version_id"],"MEMBER","DONE"):
                        vid,number = payload.get("artifact_version_id"),payload.get("artifact_version_number")
                        if isinstance(vid,str) and type(number) is int and number>0:
                            receipts[row["task_id"]] = (row["tenant_id"],vid,number,_utc(row["delivery_at"]))
                except (TypeError,ValueError):
                    pass
        elif row["task_status"] not in ("CLOSED","CANCELLED","ARCHIVED"):
            if row["step_status"] == "PAUSED":
                reason = "STEP_PAUSED"
            elif row["gate_id"]:
                reason, waiting = "GATE_WAITING", _utc(row["gate_opened_at"])
            elif row["workflow_version_id"] and row["status"] == "COMPLETED":
                reason, waiting = "DELIVERY_WAITING", _utc(row["completed_at"])
            elif row["workflow_version_id"] and row["step_status"] == "READY":
                try:
                    definition = json.loads(row["step_definition_snapshot_json"])
                    cfg = definition.get("node_config") if isinstance(definition,dict) else None
                    kind = cfg.get("node_type") if isinstance(cfg,dict) else None
                    reason = {"SYSTEM":"SYSTEM_READY","MANUAL":"MANUAL_READY"}.get(kind)
                except (TypeError, ValueError):
                    pass
        result[row["task_id"]] = (row["task_status"],{"reason":reason,"waiting_since":waiting,"completed_at":completed})
    # Compare receipt references in one bounded project query, not one query per Task.
    # Do not cast legacy/corrupt event payload text to JSON in SQL.
    if receipts:
        ids = sorted({item[1] for item in receipts.values()})
        placeholders = ",".join("?" for _ in ids)
        matching = c.execute(f"""SELECT v.tenant_id,v.task_id,v.id,v.version_number
            FROM artifact_versions v JOIN artifacts a ON a.id=v.artifact_id AND a.task_id=v.task_id AND a.tenant_id=v.tenant_id
            JOIN tasks t ON t.id=v.task_id JOIN requirements r ON t.requirement_id=r.id
            JOIN projects p ON p.id=r.project_id AND p.tenant_id=v.tenant_id
            WHERE p.id=? AND v.id IN ({placeholders})""",(pid,*ids)).fetchall()
        for row in matching:
            receipt = receipts.get(row["task_id"])
            if receipt and receipt[:3] == (row["tenant_id"],row["id"],row["version_number"]):
                result[row["task_id"]][1]["completed_at"] = receipt[3]
    return result
