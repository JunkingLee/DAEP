"""1.1.0 Workflow Runtime domain services.

This module owns Step Instance, Gate Instance, Artifact Revision and Agent Review
state transitions. Existing Run/Execution stores remain the authoritative owners of
Workflow Run and Agent Execution infrastructure.
"""
from __future__ import annotations

import json
import uuid
from typing import Any


STEP_TERMINAL = {"COMPLETED", "REJECTED", "FAILED", "CANCELLED"}
GATE_TERMINAL = {"APPROVED", "REJECTED", "CANCELLED"}

BRANCH_DECISION_TERMINAL = {"SELECTED", "CANCELLED"}


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def create_step_instance(c, *, tenant_id: str, workflow_run_id: str, step_key: str,
                         step_definition: dict[str, Any], timestamp: str,
                         status: str = "READY", attempt_no: int = 1,
                         rework_of_step_instance_id: str | None = None) -> dict[str, Any]:
    """Create one immutable definition snapshot for a runtime Step Instance."""
    if status not in {"PENDING", "READY"}:
        raise ValueError("new Step Instance must start in PENDING or READY")
    if attempt_no < 1:
        raise ValueError("attempt_no must be positive")
    step_id = _id("wfstep")
    c.execute(
        """INSERT INTO workflow_step_instances
           (id,tenant_id,workflow_run_id,step_key,step_definition_snapshot_json,status,
            attempt_no,rework_of_step_instance_id,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (step_id, tenant_id, workflow_run_id, step_key,
         json.dumps(step_definition, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
         status, attempt_no, rework_of_step_instance_id, timestamp),
    )
    return get_step_instance(c, tenant_id=tenant_id, step_instance_id=step_id)


def get_step_instance(c, *, tenant_id: str, step_instance_id: str) -> dict[str, Any]:
    row = c.execute(
        "SELECT * FROM workflow_step_instances WHERE tenant_id=? AND id=?",
        (tenant_id, step_instance_id),
    ).fetchone()
    if not row:
        raise LookupError("step instance not found")
    return dict(row)


def transition_step_instance(c, *, tenant_id: str, step_instance_id: str,
                            to_status: str, timestamp: str) -> dict[str, Any]:
    """Apply the Step Instance state machine with an atomic compare-and-set."""
    if to_status not in {"READY", "RUNNING", "PAUSED", "COMPLETED", "REJECTED", "FAILED", "CANCELLED"}:
        raise ValueError("unsupported Step Instance status")
    row = c.execute(
        "SELECT * FROM workflow_step_instances WHERE tenant_id=? AND id=? FOR UPDATE",
        (tenant_id, step_instance_id),
    ).fetchone()
    if not row:
        raise LookupError("step instance not found")
    current = str(row["status"])
    allowed = {
        "PENDING": {"READY", "CANCELLED"},
        "READY": {"RUNNING", "PAUSED", "COMPLETED", "CANCELLED"},
        "RUNNING": {"COMPLETED", "REJECTED", "FAILED", "CANCELLED", "PAUSED"},
        "PAUSED": {"READY", "RUNNING", "CANCELLED"},
        "COMPLETED": set(), "REJECTED": set(), "FAILED": set(), "CANCELLED": set(),
    }
    if to_status != current and to_status not in allowed.get(current, set()):
        raise ValueError(f"invalid Step Instance transition: {current} -> {to_status}")
    started_at = row["started_at"] or (timestamp if to_status == "RUNNING" else None)
    completed_at = timestamp if to_status in STEP_TERMINAL else row["completed_at"]
    c.execute(
        """UPDATE workflow_step_instances SET status=?,started_at=?,updated_at=?,completed_at=?
           WHERE tenant_id=? AND id=?""",
        (to_status, started_at, timestamp, completed_at, tenant_id, step_instance_id),
    )
    return get_step_instance(c, tenant_id=tenant_id, step_instance_id=step_instance_id)


def create_gate_instance(c, *, tenant_id: str, workflow_run_id: str,
                         step_instance_id: str | None, gate_key: str,
                         approver_snapshot: list[dict[str, Any]],
                         definition_snapshot: dict[str, Any], timestamp: str) -> dict[str, Any]:
    gate_id = _id("wfgate")
    c.execute(
        """INSERT INTO workflow_gate_instances
           (id,tenant_id,workflow_run_id,step_instance_id,gate_key,status,
            approver_snapshot_json,definition_snapshot_json,opened_at)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (gate_id, tenant_id, workflow_run_id, step_instance_id, gate_key, "WAITING",
         json.dumps(approver_snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
         json.dumps(definition_snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
         timestamp),
    )
    return get_gate_instance(c, tenant_id=tenant_id, gate_instance_id=gate_id)


def get_gate_instance(c, *, tenant_id: str, gate_instance_id: str) -> dict[str, Any]:
    row = c.execute(
        "SELECT * FROM workflow_gate_instances WHERE tenant_id=? AND id=?",
        (tenant_id, gate_instance_id),
    ).fetchone()
    if not row:
        raise LookupError("gate instance not found")
    return dict(row)


def decide_gate(c, *, tenant_id: str, gate_instance_id: str, decision: str,
                decided_by_member_id: str, comment: str, idempotency_key: str,
                timestamp: str) -> dict[str, Any]:
    """Record one idempotent Gate Decision and atomically resolve the Gate."""
    if decision not in GATE_TERMINAL:
        raise ValueError("unsupported Gate decision")
    if decision == "REJECTED" and not (comment or "").strip():
        raise ValueError("rejected Gate decisions require a comment")
    gate = c.execute(
        "SELECT * FROM workflow_gate_instances WHERE tenant_id=? AND id=? FOR UPDATE",
        (tenant_id, gate_instance_id),
    ).fetchone()
    if not gate:
        raise LookupError("gate instance not found")
    existing = c.execute(
        """SELECT * FROM workflow_gate_decisions
           WHERE tenant_id=? AND idempotency_key=? AND gate_instance_id=?""",
        (tenant_id, idempotency_key, gate_instance_id),
    ).fetchone()
    if existing:
        if (existing["decided_by_member_id"],existing["decision"],existing["comment"]) != (decided_by_member_id,decision,comment or ""):
            raise ValueError("Gate decision idempotency key conflict")
        return dict(existing)
    if gate["status"] != "WAITING":
        raise ValueError(f"gate is already resolved: {gate['status']}")
    approvers = json.loads(gate["approver_snapshot_json"] or "[]")
    allowed_ids = {str(item.get("member_id")) for item in approvers if isinstance(item, dict)}
    if decided_by_member_id not in allowed_ids:
        raise PermissionError("member is not an authorized Gate approver")
    run = _workflow_run(c, tenant_id=tenant_id, workflow_run_id=gate["workflow_run_id"])
    member = c.execute(
        """SELECT 1 FROM project_members
           WHERE project_id=? AND member_id=?""",
        (run["project_id"], decided_by_member_id),
    ).fetchone()
    if run["status"] != "ACTIVE":
        raise ValueError("Workflow run is closed")
    if not member:
        raise PermissionError("Gate approver must remain a current project member")
    decision_id = _id("wfgdec")
    c.execute(
        """INSERT INTO workflow_gate_decisions
           (id,tenant_id,gate_instance_id,decision,decided_by_member_id,comment,idempotency_key,created_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (decision_id, tenant_id, gate_instance_id, decision, decided_by_member_id, comment or "",
         idempotency_key, timestamp),
    )
    c.execute(
        """UPDATE workflow_gate_instances SET status=?,resolved_at=?
           WHERE tenant_id=? AND id=? AND status='WAITING'""",
        (decision, timestamp, tenant_id, gate_instance_id),
    )
    decision_row = dict(c.execute(
        "SELECT * FROM workflow_gate_decisions WHERE tenant_id=? AND id=?",
        (tenant_id, decision_id),
    ).fetchone())
    _continue_after_gate(
        c, tenant_id=tenant_id,
        gate=dict(c.execute(
            "SELECT * FROM workflow_gate_instances WHERE tenant_id=? AND id=?",
            (tenant_id, gate_instance_id),
        ).fetchone()),
        decision=decision, timestamp=timestamp,
    )
    return decision_row


def _json_object(value: Any, message: str) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}") if isinstance(value, str) else (value or {})
    except (TypeError, ValueError) as exc:
        raise ValueError(message) from exc
    if not isinstance(parsed, dict):
        raise ValueError(message)
    return parsed


def _workflow_run(c, *, tenant_id: str, workflow_run_id: str, lock: bool = False) -> dict[str, Any]:
    sql = "SELECT * FROM workflow_runs WHERE tenant_id=? AND id=?"
    if lock:
        sql += " FOR UPDATE"
    row = c.execute(sql, (tenant_id, workflow_run_id)).fetchone()
    if not row:
        raise LookupError("workflow run not found")
    if row.get("workflow_version_id"):
        from app.workflow.stores.runs import workflow_snapshot_digest
        if workflow_snapshot_digest(row["workflow_snapshot_json"]) != row["workflow_snapshot_sha256"]:
            raise ValueError("Workflow version snapshot integrity check failed")
    return dict(row)


def _workflow_snapshot_nodes(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    try:
        raw = json.loads(run.get("workflow_snapshot_json") or "[]")
    except (TypeError, ValueError) as exc:
        raise ValueError("workflow run snapshot is invalid") from exc
    if not isinstance(raw, list):
        raise ValueError("workflow run snapshot must be a list")
    nodes: dict[str, dict[str, Any]] = {}
    for node in raw:
        if isinstance(node, dict):
            key = str(node.get("key") or "").strip().upper()
            if key:
                nodes[key] = node
    return nodes


def _configured_gate(step_definition: dict[str, Any]) -> dict[str, Any] | None:
    config = step_definition.get("node_config")
    if not isinstance(config, dict):
        return None
    gate = config.get("gate")
    if not isinstance(gate, dict) or not gate.get("enabled"):
        return None
    key = str(gate.get("key") or "").strip()
    approvers = gate.get("approver_member_ids")
    rejected = str(gate.get("rejected_next_key") or "").strip()
    approved = str(gate.get("approved_next_key") or "").strip()
    if not key or not isinstance(approvers, list) or not approvers or not rejected:
        raise ValueError("configured Gate is incomplete")
    return {
        "enabled": True,
        "key": key,
        "approver_member_ids": [str(x).strip() for x in approvers if str(x).strip()],
        "approved_next_key": approved or None,
        "rejected_next_key": rejected,
    }


def _validate_gate_approvers(c, *, project_id: str, approver_member_ids: list[str]) -> list[dict[str, Any]]:
    unique_ids = list(dict.fromkeys(approver_member_ids))
    if not unique_ids:
        raise ValueError("Gate requires at least one approver")
    marks = ",".join("?" for _ in unique_ids)
    rows = c.execute(
        f"""SELECT pm.member_id,m.role
            FROM project_members pm
            JOIN members m ON m.id=pm.member_id
            WHERE pm.project_id=? AND pm.member_id IN ({marks})""",
        (project_id, *unique_ids),
    ).fetchall()
    found = {str(row["member_id"]): row for row in rows}
    if set(unique_ids) != set(found):
        missing = sorted(set(unique_ids) - set(found))
        raise PermissionError(f"Gate approver is not a human project member: {missing}")
    return [{"member_id": member_id, "role": found[member_id]["role"]} for member_id in unique_ids]


def _append_run_event(c, *, run: dict[str, Any], event_type: str, actor_member_id: str | None,
                      actor_type: str, comment: str, stage: dict[str, Any], timestamp: str) -> None:
    row = c.execute(
        "SELECT COALESCE(MAX(sequence_no),0) AS n FROM workflow_run_events WHERE tenant_id=? AND workflow_run_id=?",
        (run["tenant_id"], run["id"]),
    ).fetchone()
    sequence = int(row["n"] or 0) + 1
    c.execute(
        """INSERT INTO workflow_run_events
           (id,tenant_id,workflow_run_id,project_id,task_id,event_type,from_stage_key,to_stage_key,
            actor_member_id,actor_type,comment,stage_snapshot_json,created_at,sequence_no)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (f"wfre_{uuid.uuid4().hex[:16]}", run["tenant_id"], run["id"],
         run["project_id"], run["task_id"], event_type,
         run["current_stage_key"], stage["key"], actor_member_id, actor_type,
         comment or "", json.dumps(stage, ensure_ascii=False), timestamp, sequence),
    )


def _activate_next_step(c, *, tenant_id: str, workflow_run_id: str, source_step: dict[str, Any],
                        target_key: str, timestamp: str, rework: bool = False) -> dict[str, Any]:
    run = _workflow_run(c, tenant_id=tenant_id, workflow_run_id=workflow_run_id, lock=True)
    nodes = _workflow_snapshot_nodes(run)
    target = nodes.get(str(target_key or "").strip().upper())
    if not target:
        raise ValueError(f"configured Workflow target step not found: {target_key}")
    target_key = str(target.get("key")).strip()
    existing = c.execute(
        """SELECT * FROM workflow_step_instances
           WHERE tenant_id=? AND workflow_run_id=? AND step_key=?
             AND status IN ('PENDING','READY','RUNNING')
           ORDER BY updated_at DESC,id DESC LIMIT 1""",
        (tenant_id, workflow_run_id, target_key),
    ).fetchone()
    if existing and not rework and str(existing["id"]) != str(source_step["id"]):
        return dict(existing)
    created = create_step_instance(
        c, tenant_id=tenant_id, workflow_run_id=workflow_run_id, step_key=target_key,
        step_definition=target, timestamp=timestamp, status="READY", attempt_no=1,
        rework_of_step_instance_id=source_step["id"] if rework else None,
    )
    lifecycle = str(target.get("run_status") or ((target.get("node_config") or {}).get("run_status") if isinstance(target.get("node_config"), dict) else "") or "").upper()
    status = lifecycle if lifecycle in {"ACTIVE", "COMPLETED", "CANCELLED"} else "ACTIVE"
    completed_at = timestamp if status in {"COMPLETED", "CANCELLED"} else None
    c.execute(
        """UPDATE workflow_runs SET current_stage_key=?,status=?,updated_at=?,completed_at=?
           WHERE tenant_id=? AND id=?""",
        (target_key, status, timestamp, completed_at, tenant_id, workflow_run_id),
    )
    _append_run_event(
        c, run=run, event_type="STEP_ACTIVATED", actor_member_id=None, actor_type="SYSTEM",
        comment="Workflow Runtime activated configured next Step", stage=target, timestamp=timestamp,
    )
    return created


def _complete_run(c, *, tenant_id: str, workflow_run_id: str, timestamp: str) -> dict[str, Any]:
    """Complete the execution Run, without assuming that the Task is delivered."""
    run = _workflow_run(c, tenant_id=tenant_id, workflow_run_id=workflow_run_id, lock=True)
    if run["status"] == "ACTIVE":
        updated = c.execute(
            """UPDATE workflow_runs SET status='COMPLETED',updated_at=?,completed_at=?
               WHERE tenant_id=? AND id=? AND status='ACTIVE'""",
            (timestamp, timestamp, tenant_id, workflow_run_id),
        )
        if updated.rowcount == 1 and run["workflow_version_id"]:
            stage = _workflow_snapshot_nodes(run)[run["current_stage_key"].upper()]
            _append_run_event(
                c, run=run, event_type="RUN_COMPLETED", actor_member_id=None, actor_type="SYSTEM",
                comment="Published Workflow execution completed; Task delivery is a separate decision",
                stage=stage, timestamp=timestamp,
            )
    return _workflow_run(c, tenant_id=tenant_id, workflow_run_id=workflow_run_id)


def advance_completed_step(c, *, tenant_id: str, workflow_run_id: str,
                           step_instance_id: str, timestamp: str) -> dict[str, Any]:
    """Continue a completed Step using only the immutable Workflow Run snapshot."""
    step = c.execute(
        "SELECT * FROM workflow_step_instances WHERE tenant_id=? AND id=? FOR UPDATE",
        (tenant_id, step_instance_id),
    ).fetchone()
    if not step:
        raise LookupError("step instance not found")
    if step["workflow_run_id"] != workflow_run_id:
        raise LookupError("Step does not belong to this run")
    if step["status"] != "COMPLETED":
        return {"step": dict(step), "advanced": False, "reason": "step_not_completed"}
    step_definition = _json_object(step["step_definition_snapshot_json"], "step definition snapshot is invalid")
    run = _workflow_run(c, tenant_id=tenant_id, workflow_run_id=workflow_run_id, lock=True)
    gate = _configured_gate(step_definition)
    if gate:
        approvers = _validate_gate_approvers(
            c, project_id=str(run["project_id"]), approver_member_ids=gate["approver_member_ids"]
        )
        existing = c.execute(
            """SELECT * FROM workflow_gate_instances
               WHERE tenant_id=? AND workflow_run_id=? AND step_instance_id=? AND gate_key=?
               ORDER BY opened_at DESC,id DESC LIMIT 1""",
            (tenant_id, workflow_run_id, step_instance_id, gate["key"]),
        ).fetchone()
        if existing:
            return {"step": dict(step), "advanced": False, "gate": dict(existing)}
        gate_instance = create_gate_instance(
            c, tenant_id=tenant_id, workflow_run_id=workflow_run_id,
            step_instance_id=step_instance_id, gate_key=gate["key"],
            approver_snapshot=approvers, definition_snapshot={
                **gate, "source_step_key": step["step_key"]
            }, timestamp=timestamp,
        )
        _append_run_event(
            c, run=run, event_type="GATE_WAITING", actor_member_id=None, actor_type="SYSTEM",
            comment="Workflow Runtime opened configured Gate", stage=step_definition, timestamp=timestamp,
        )
        return {"step": dict(step), "advanced": True, "gate": gate_instance}
    next_keys = step_definition.get("next_keys")
    normalized = [str(x).strip() for x in next_keys or [] if str(x).strip()] if isinstance(next_keys, list) else []
    if not normalized:
        completed_run = _complete_run(
            c, tenant_id=tenant_id, workflow_run_id=workflow_run_id, timestamp=timestamp,
        )
        return {
            "step": dict(step), "advanced": False,
            "reason": "workflow_run_completed", "run": completed_run,
        }
    if len(normalized) > 1:
        return {"step": dict(step), "advanced": False, "reason": "branch_selection_required",
                "candidate_next_keys": normalized}
    next_step = _activate_next_step(
        c, tenant_id=tenant_id, workflow_run_id=workflow_run_id, source_step=dict(step),
        target_key=normalized[0], timestamp=timestamp,
    )
    return {"step": dict(step), "advanced": True, "step_instance": next_step}


def select_next_branch(c, *, tenant_id: str, workflow_run_id: str,
                       step_instance_id: str, selected_next_key: str,
                       decided_by_member_id: str, idempotency_key: str,
                       comment: str, timestamp: str) -> dict[str, Any]:
    """Explicitly select one configured branch; never infer a branch automatically."""
    if not selected_next_key or not idempotency_key:
        raise ValueError("branch selection requires target and idempotency key")
    step = c.execute(
        "SELECT * FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? AND id=? FOR UPDATE",
        (tenant_id, workflow_run_id, step_instance_id),
    ).fetchone()
    if not step:
        raise LookupError("step instance not found")
    previous = c.execute(
        """SELECT id,actor_member_id,to_stage_key,stage_snapshot_json,comment FROM workflow_run_events
           WHERE tenant_id=? AND workflow_run_id=? AND event_type='BRANCH_SELECTED'
           AND from_stage_key=? ORDER BY sequence_no DESC""",
        (tenant_id, workflow_run_id, step["step_key"]),
    ).fetchall()
    for event in previous:
        snapshot = _json_object(event["stage_snapshot_json"], "Invalid branch event")
        if snapshot.get("step_instance_id"):
            if snapshot["step_instance_id"] != step_instance_id:
                continue
            same_key = snapshot.get("idempotency_key") == idempotency_key
        else:
            marker = " step:" + step_instance_id + " branch:"
            if marker not in event["comment"]:
                continue
            same_key = event["comment"].startswith("idempotency:" + idempotency_key + marker)
        if (same_key and event["actor_member_id"] == decided_by_member_id
                and event["to_stage_key"] == selected_next_key.strip().upper()):
            return {"idempotent": True, "event_id": event["id"], "selected_next_key": event["to_stage_key"]}
        raise ValueError("a branch has already been selected for this Step Instance")
    if step["status"] != "COMPLETED":
        raise ValueError("branch selection requires a completed Step Instance")
    definition = _json_object(step["step_definition_snapshot_json"], "step definition snapshot is invalid")
    if _configured_gate(definition):
        raise ValueError("This step requires a gate decision")
    candidates = [str(x).strip() for x in definition.get("next_keys", [])
                  if str(x).strip()] if isinstance(definition.get("next_keys"), list) else []
    requested_target = str(selected_next_key).strip()
    if len(candidates) < 2:
        raise ValueError("branch selection requires multiple configured next steps")
    target = next((item for item in candidates if item.upper() == requested_target.upper()), None)
    if target is None:
        raise ValueError("selected branch is not configured for this Step")
    run = _workflow_run(c, tenant_id=tenant_id, workflow_run_id=workflow_run_id, lock=True)
    nodes = _workflow_snapshot_nodes(run)
    if target.upper() not in nodes:
        raise ValueError("selected branch target is not in the Workflow Run snapshot")
    _append_run_event(
        c, run=run, event_type="BRANCH_SELECTED", actor_member_id=decided_by_member_id,
        actor_type="MEMBER",
        comment="idempotency:"+idempotency_key+" step:"+step_instance_id+" branch:"+target+" "+(comment or ""),
        stage={**nodes[target.upper()], "step_instance_id": step_instance_id, "idempotency_key": idempotency_key}, timestamp=timestamp,
    )
    next_step = _activate_next_step(
        c, tenant_id=tenant_id, workflow_run_id=workflow_run_id, source_step=dict(step),
        target_key=target, timestamp=timestamp,
    )
    return {"idempotent": False, "selected_next_key": target, "step_instance": next_step}


def _continue_after_gate(c, *, tenant_id: str, gate: dict[str, Any],
                         decision: str, timestamp: str) -> dict[str, Any]:
    definition = _json_object(gate["definition_snapshot_json"], "Gate definition snapshot is invalid")
    run = _workflow_run(c, tenant_id=tenant_id, workflow_run_id=gate["workflow_run_id"], lock=True)
    step_row = c.execute(
        "SELECT * FROM workflow_step_instances WHERE tenant_id=? AND id=? FOR UPDATE",
        (tenant_id, gate["step_instance_id"]),
    ).fetchone() if gate.get("step_instance_id") else None
    source = dict(step_row) if step_row else {"id": gate["step_instance_id"], "step_key": run["current_stage_key"]}
    if decision == "CANCELLED":
        c.execute("UPDATE workflow_runs SET status='CANCELLED',updated_at=?,completed_at=? WHERE tenant_id=? AND id=? AND status='ACTIVE'",
                  (timestamp,timestamp,tenant_id,run["id"]))
        return {"advanced": False, "reason": "gate_cancelled"}
    target = definition.get("approved_next_key") if decision == "APPROVED" else definition.get("rejected_next_key")
    if target:
        return _activate_next_step(
            c, tenant_id=tenant_id, workflow_run_id=run["id"], source_step=source,
            target_key=str(target), timestamp=timestamp, rework=decision == "REJECTED",
        )
    return {
        "run": run,
        "advanced": False,
        "reason": "no_configured_gate_target",
    }





def pause_step_instance(c, *, tenant_id: str, workflow_run_id: str, step_instance_id: str,
                        member_id: str, reason: str, idempotency_key: str, timestamp: str) -> dict[str, Any]:
    if not reason.strip() or not idempotency_key:
        raise ValueError("pause requires reason and idempotency key")
    step = c.execute("SELECT * FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? AND id=? FOR UPDATE",
                      (tenant_id, workflow_run_id, step_instance_id)).fetchone()
    if not step:
        raise LookupError("step instance not found")
    existing = c.execute("SELECT * FROM workflow_step_interventions WHERE tenant_id=? AND idempotency_key=?",
                         (tenant_id, idempotency_key)).fetchone()
    if existing:
        if existing["step_instance_id"] != step_instance_id or existing["created_by_member_id"] != member_id or existing["reason"] != reason.strip():
            raise ValueError("Pause idempotency key conflict")
        return dict(existing)
    if step["status"] not in {"READY", "RUNNING"}:
        raise ValueError("only READY or RUNNING Step Instances can be paused")
    intervention_id = _id("wfint")
    c.execute("""INSERT INTO workflow_step_interventions
        (id,tenant_id,workflow_run_id,step_instance_id,status,reason,created_by_member_id,created_at,idempotency_key)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        (intervention_id,tenant_id,workflow_run_id,step_instance_id,"OPEN",reason.strip(),member_id,timestamp,idempotency_key))
    transition_step_instance(c, tenant_id=tenant_id, step_instance_id=step_instance_id,
                             to_status="PAUSED", timestamp=timestamp)
    return dict(c.execute("SELECT * FROM workflow_step_interventions WHERE tenant_id=? AND id=?",
                          (tenant_id, intervention_id)).fetchone())

def resume_step_instance(c, *, tenant_id: str, workflow_run_id: str, step_instance_id: str,
                         member_id: str, resolution_note: str, idempotency_key: str,
                         timestamp: str) -> dict[str, Any]:
    if not idempotency_key:
        raise ValueError("resume requires idempotency key")
    step = c.execute("SELECT * FROM workflow_step_instances WHERE tenant_id=? AND workflow_run_id=? AND id=? FOR UPDATE",
                      (tenant_id, workflow_run_id, step_instance_id)).fetchone()
    if not step:
        raise LookupError("step instance not found")
    replay = c.execute("""SELECT * FROM workflow_step_interventions
        WHERE tenant_id=? AND resume_key=?""", (tenant_id, idempotency_key)).fetchone()
    if replay:
        if replay["step_instance_id"] != step_instance_id or replay["resolved_by_member_id"] != member_id or replay["resolution_note"] != resolution_note.strip():
            raise ValueError("Resume idempotency key conflict")
        return dict(replay)
    if step["status"] != "PAUSED":
        raise ValueError("only PAUSED Step Instances can be resumed")
    intervention = c.execute("""SELECT * FROM workflow_step_interventions
        WHERE tenant_id=? AND step_instance_id=? AND status='OPEN'
        ORDER BY created_at DESC,id DESC LIMIT 1 FOR UPDATE""",
        (tenant_id, step_instance_id)).fetchone()
    if not intervention:
        raise LookupError("open intervention not found")
    c.execute("""UPDATE workflow_step_interventions SET status='RESOLVED',resolution_note=?,
        resolved_by_member_id=?,resolved_at=?,resume_key=? WHERE tenant_id=? AND id=?""",
        (resolution_note.strip(),member_id,timestamp,idempotency_key,tenant_id,intervention["id"]))
    transition_step_instance(c, tenant_id=tenant_id, step_instance_id=step_instance_id,
                             to_status="RUNNING" if step["started_at"] else "READY", timestamp=timestamp)
    return dict(c.execute("SELECT * FROM workflow_step_interventions WHERE tenant_id=? AND id=?",
                          (tenant_id, intervention["id"])).fetchone())

def create_human_execution(c, *, tenant_id: str, workflow_run_id: str,
                           step_instance_id: str, actor_member_id: str,
                           timestamp: str, idempotency_key: str) -> dict[str, Any]:
    """Record a human Step execution without creating a second execution store."""
    if not actor_member_id:
        raise ValueError("human execution requires a member")
    step = c.execute(
        """SELECT * FROM workflow_step_instances
           WHERE tenant_id=? AND id=? AND workflow_run_id=? FOR UPDATE""",
        (tenant_id, step_instance_id, workflow_run_id),
    ).fetchone()
    if not step:
        raise LookupError("step instance not found")
    if step["status"] not in {"READY", "RUNNING"}:
        raise ValueError("human execution requires a READY or RUNNING Step Instance")
    definition = _json_object(step["step_definition_snapshot_json"], "step definition snapshot is invalid")
    config = definition.get("node_config") or {}
    if config.get("node_type", "MANUAL") != "MANUAL":
        raise ValueError("Only manual steps accept human executions")
    actor_ids = config.get("actor_member_ids") or definition.get("actor_member_ids") or definition.get("human_actor_member_ids") or []
    if actor_ids and actor_member_id not in {str(x) for x in actor_ids}:
        raise PermissionError("member is not configured as the Human Step actor")
    if not actor_ids:
        raise ValueError("Human Step requires configured actor_member_ids")
    marks = ",".join("?" for _ in actor_ids)
    member = c.execute(
        f"""SELECT pm.member_id FROM project_members pm
            WHERE pm.project_id=(SELECT project_id FROM workflow_runs WHERE tenant_id=? AND id=?)
              AND pm.member_id=? AND pm.member_id IN ({marks})""",
        (tenant_id, workflow_run_id, actor_member_id, *actor_ids),
    ).fetchone()
    if not member:
        raise PermissionError("Human Step actor must be a project member")
    existing = c.execute(
        """SELECT * FROM workflow_human_step_executions
           WHERE tenant_id=? AND step_instance_id=? AND idempotency_key=?""",
        (tenant_id, step_instance_id, idempotency_key),
    ).fetchone()
    if existing:
        if existing["actor_member_id"] != actor_member_id:
            raise PermissionError("Human execution belongs to another member")
        return dict(existing)
    if step["status"] != "READY":
        raise ValueError("This step already has a running execution")
    transition_step_instance(c, tenant_id=tenant_id, step_instance_id=step_instance_id,
                             to_status="RUNNING", timestamp=timestamp)
    execution_id = _id("wfhexec")
    c.execute(
        """INSERT INTO workflow_human_step_executions
           (id,tenant_id,workflow_run_id,step_instance_id,actor_member_id,status,
            idempotency_key,started_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (execution_id, tenant_id, workflow_run_id, step_instance_id, actor_member_id,
         "RUNNING", idempotency_key, timestamp, timestamp),
    )
    return dict(c.execute(
        "SELECT * FROM workflow_human_step_executions WHERE tenant_id=? AND id=?",
        (tenant_id, execution_id),
    ).fetchone())


def complete_human_execution(c, *, tenant_id: str, execution_id: str,
                              actor_member_id: str, timestamp: str,
                              outcome: str = "COMPLETED") -> dict[str, Any]:
    row = c.execute(
        "SELECT * FROM workflow_human_step_executions WHERE tenant_id=? AND id=? FOR UPDATE",
        (tenant_id, execution_id),
    ).fetchone()
    if not row:
        raise LookupError("human execution not found")
    if str(row["actor_member_id"]) != str(actor_member_id):
        raise PermissionError("only the configured Human Step actor can complete the execution")
    if row["status"] != "RUNNING":
        return dict(row)
    if outcome not in {"COMPLETED", "FAILED", "CANCELLED"}:
        raise ValueError("unsupported Human Step outcome")
    c.execute(
        """UPDATE workflow_human_step_executions
           SET status=?,outcome=?,updated_at=?,completed_at=?
           WHERE tenant_id=? AND id=?""",
        (outcome, outcome, timestamp, timestamp, tenant_id, execution_id),
    )
    if outcome == "COMPLETED":
        step = c.execute(
            "SELECT step_instance_id FROM workflow_human_step_executions WHERE tenant_id=? AND id=?",
            (tenant_id, execution_id),
        ).fetchone()
        transition_step_instance(c, tenant_id=tenant_id, step_instance_id=step["step_instance_id"],
                                 to_status="COMPLETED", timestamp=timestamp)
        run = c.execute(
            "SELECT workflow_run_id FROM workflow_human_step_executions WHERE tenant_id=? AND id=?",
            (tenant_id, execution_id),
        ).fetchone()
        advance_completed_step(
            c, tenant_id=tenant_id, workflow_run_id=run["workflow_run_id"],
            step_instance_id=step["step_instance_id"], timestamp=timestamp,
        )
    return dict(c.execute(
        "SELECT * FROM workflow_human_step_executions WHERE tenant_id=? AND id=?",
        (tenant_id, execution_id),
    ).fetchone())

def create_artifact_revision(c, *, tenant_id: str, artifact_id: str, execution_id: str,
                             step_instance_id: str | None, uri: str, commit_sha: str | None,
                             metadata: dict[str, Any], timestamp: str) -> dict[str, Any]:
    artifact = c.execute(
        "SELECT id FROM workflow_agent_execution_artifacts WHERE tenant_id=? AND id=? FOR UPDATE",
        (tenant_id, artifact_id),
    ).fetchone()
    if not artifact:
        raise LookupError("artifact not found")
    # Each rework execution owns a new artifact row. Number its revisions within
    # the same run, stage and declared output so a rework never overwrites v1.
    row = c.execute(
        """SELECT COALESCE(MAX(r.revision_number),0) AS n
           FROM workflow_agent_execution_artifacts current_artifact
           JOIN workflow_agent_executions current_execution ON current_execution.id=current_artifact.execution_id
           JOIN workflow_agent_executions prior ON prior.workflow_run_id=current_execution.workflow_run_id
             AND prior.stage_key=current_execution.stage_key AND prior.tenant_id=current_execution.tenant_id
           JOIN workflow_agent_execution_artifacts a ON a.execution_id=prior.id
             AND a.artifact_key=current_artifact.artifact_key AND a.tenant_id=current_artifact.tenant_id
           JOIN workflow_artifact_revisions r ON r.artifact_id=a.id AND r.tenant_id=a.tenant_id
           WHERE current_artifact.tenant_id=? AND current_artifact.id=?""",
        (tenant_id, artifact_id),
    ).fetchone()
    revision_number = int(row["n"] or 0) + 1
    revision_id = _id("wfrev")
    c.execute(
        """INSERT INTO workflow_artifact_revisions
           (id,tenant_id,artifact_id,execution_id,step_instance_id,revision_number,uri,commit_sha,metadata_json,created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (revision_id, tenant_id, artifact_id, execution_id, step_instance_id, revision_number, uri,
         commit_sha, json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":")), timestamp),
    )
    return dict(c.execute(
        "SELECT * FROM workflow_artifact_revisions WHERE tenant_id=? AND id=?",
        (tenant_id, revision_id),
    ).fetchone())


def record_agent_artifact_review(c, *, tenant_id: str, artifact_revision_id: str,
                                 artifact_id: str, reviewer_member_id: str, decision: str,
                                 comment: str, idempotency_key: str, timestamp: str) -> dict[str, Any]:
    """Record an immutable human review for one Artifact Revision."""
    if decision not in {"APPROVED", "REJECTED"}:
        raise ValueError("unsupported Agent artifact review decision")
    artifact = c.execute(
        "SELECT review_status FROM workflow_agent_execution_artifacts WHERE tenant_id=? AND id=? FOR UPDATE",
        (tenant_id, artifact_id),
    ).fetchone()
    if not artifact:
        raise LookupError("Artifact not found")
    existing = c.execute(
        "SELECT * FROM workflow_agent_artifact_reviews WHERE tenant_id=? AND idempotency_key=?",
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing:
        if (existing["artifact_revision_id"], existing["reviewer_member_id"], existing["decision"], existing["comment"]) != (
            artifact_revision_id, reviewer_member_id, decision, comment or ""
        ) or existing["artifact_id"] != artifact_id:
            raise ValueError("Review idempotency key conflict")
        return dict(existing)
    if decision == "REJECTED" and not comment.strip():
        raise ValueError("A rejection reason is required")
    owner = c.execute(
        """SELECT e.superseded_by_execution_id,r.status AS run_status,s.status AS step_status
           FROM workflow_agent_execution_artifacts a JOIN workflow_agent_executions e
             ON e.id=a.execution_id AND e.tenant_id=a.tenant_id
           JOIN workflow_runs r ON r.id=e.workflow_run_id AND r.tenant_id=e.tenant_id
           LEFT JOIN workflow_step_instances s ON s.id=e.step_instance_id
           WHERE a.id=? AND a.tenant_id=?""", (artifact_id,tenant_id)
    ).fetchone()
    if not owner or owner["superseded_by_execution_id"] or owner["run_status"] != "ACTIVE":
        raise ValueError("Only current executions in active runs can be reviewed")
    if owner["step_status"] is not None and owner["step_status"] != "RUNNING":
        raise ValueError("Agent step is not running")
    if artifact["review_status"] != "PENDING":
        raise ValueError("Artifact already reviewed")
    revision = c.execute(
        """SELECT id,artifact_id FROM workflow_artifact_revisions WHERE tenant_id=? AND artifact_id=?
           ORDER BY revision_number DESC LIMIT 1""",
        (tenant_id, artifact_id),
    ).fetchone()
    if not revision or revision["id"] != artifact_revision_id:
        raise LookupError("artifact revision not found")
    review_id = _id("wfarev")
    c.execute(
        """INSERT INTO workflow_agent_artifact_reviews
           (id,tenant_id,artifact_revision_id,artifact_id,reviewer_member_id,decision,comment,idempotency_key,created_at)
           VALUES(?,?,?,?,?,?,?,?,?)""",
        (review_id, tenant_id, artifact_revision_id, artifact_id, reviewer_member_id, decision,
         comment or "", idempotency_key, timestamp),
    )
    # Existing artifact review columns remain a compatibility projection.
    c.execute(
        """UPDATE workflow_agent_execution_artifacts SET review_status=?,review_comment=?,
               reviewed_by_member_id=?,reviewed_at=?
           WHERE tenant_id=? AND id=?""",
        (decision, comment or "", reviewer_member_id, timestamp, tenant_id, artifact_id),
    )
    review = dict(c.execute(
        "SELECT * FROM workflow_agent_artifact_reviews WHERE tenant_id=? AND id=?",
        (tenant_id, review_id),
    ).fetchone())

    # Agent Review is a runtime fact, not a draggable Workflow node. Once the
    # reviewed revision is accepted, the owning Agent Step may complete only when
    # the execution itself succeeded and every formal artifact for that execution
    # is human-approved. Rejection closes this Step Instance as REJECTED; a later
    # Workflow rework creates a new Step Instance and preserves this history.
    execution = c.execute(
        """SELECT e.id,e.workflow_run_id,e.worker_outcome,e.step_instance_id
           FROM workflow_agent_execution_artifacts a
           JOIN workflow_agent_executions e
             ON e.id=a.execution_id AND e.tenant_id=a.tenant_id
           WHERE a.tenant_id=? AND a.id=?""",
        (tenant_id, artifact_id),
    ).fetchone()
    if execution and execution["step_instance_id"]:
        step = c.execute(
            "SELECT id,status FROM workflow_step_instances WHERE tenant_id=? AND id=? FOR UPDATE",
            (tenant_id, execution["step_instance_id"]),
        ).fetchone()
        if step and step["status"] == "RUNNING":
            if decision == "REJECTED":
                rejected = transition_step_instance(
                    c, tenant_id=tenant_id, step_instance_id=step["id"],
                    to_status="REJECTED", timestamp=timestamp,
                )
                definition = _json_object(rejected["step_definition_snapshot_json"], "Invalid step snapshot")
                if definition.get("reject_target_key"):
                    _activate_next_step(
                        c, tenant_id=tenant_id, workflow_run_id=execution["workflow_run_id"],
                        source_step=rejected, target_key=definition["reject_target_key"],
                        timestamp=timestamp, rework=True,
                    )
            else:
                artifact_counts = c.execute(
                    """SELECT
                         COUNT(*) AS total,
                         SUM(CASE WHEN review_status='APPROVED' THEN 1 ELSE 0 END) AS approved
                       FROM workflow_agent_execution_artifacts
                       WHERE tenant_id=? AND execution_id=?""",
                    (tenant_id, execution["id"]),
                ).fetchone()
                if (execution["worker_outcome"] == "SUCCEEDED"
                        and int(artifact_counts["total"] or 0) > 0
                        and int(artifact_counts["approved"] or 0) == int(artifact_counts["total"] or 0)):
                    transition_step_instance(
                        c, tenant_id=tenant_id, step_instance_id=step["id"],
                        to_status="COMPLETED", timestamp=timestamp,
                    )
                    advance_completed_step(
                        c, tenant_id=tenant_id, workflow_run_id=execution["workflow_run_id"],
                        step_instance_id=step["id"], timestamp=timestamp,
                    )
    return review


def execute_system_step(c, *, tenant_id, project_id, workflow_run_id, step_instance_id, member_id, timestamp):
    """A system checkpoint performs no external work. Its instance ID is its replay key."""
    step = c.execute(
        """SELECT s.* FROM workflow_step_instances s JOIN workflow_runs r
           ON r.id=s.workflow_run_id AND r.tenant_id=s.tenant_id
           WHERE s.tenant_id=? AND r.project_id=? AND r.id=? AND s.id=? FOR UPDATE OF s""",
        (tenant_id, project_id, workflow_run_id, step_instance_id),
    ).fetchone()
    if not step:
        raise LookupError("System step not found")
    run = _workflow_run(c, tenant_id=tenant_id, workflow_run_id=workflow_run_id, lock=True)
    definition = _json_object(step["step_definition_snapshot_json"], "Invalid step snapshot")
    if (definition.get("node_config") or {}).get("node_type") != "SYSTEM":
        raise ValueError("Expected a SYSTEM step")
    if step["status"] == "COMPLETED":
        return dict(step)
    if run["status"] != "ACTIVE" or step["status"] != "READY" or step["step_key"] != run["current_stage_key"]:
        raise ValueError("System step is not ready")
    completed = transition_step_instance(c, tenant_id=tenant_id, step_instance_id=step_instance_id,
                                         to_status="COMPLETED", timestamp=timestamp)
    _append_run_event(c, run=run, event_type="SYSTEM_STEP_COMPLETED", actor_type="SYSTEM",
                      actor_member_id=member_id, comment="System checkpoint completed",
                      stage={**definition, "step_instance_id": step_instance_id}, timestamp=timestamp)
    advance_completed_step(c, tenant_id=tenant_id, workflow_run_id=workflow_run_id,
                           step_instance_id=step_instance_id, timestamp=timestamp)
    return completed


def plan_step_execution(c, *, tenant_id, project_id, workflow_run_id, step_instance_id, member_id, timestamp):
    """Use the existing Worker queue, with one plan per Step Instance (including rework)."""
    from app.workflow.stores.agent_execution import create_or_get_orchestrated_execution

    step = c.execute(
        """SELECT * FROM workflow_step_instances
           WHERE tenant_id=? AND workflow_run_id=? AND id=? FOR UPDATE""",
        (tenant_id, workflow_run_id, step_instance_id),
    ).fetchone()
    run = _workflow_run(c, tenant_id=tenant_id, workflow_run_id=workflow_run_id, lock=True)
    if not step or run["project_id"] != project_id:
        raise LookupError("Agent step not found")
    if run["status"] != "ACTIVE" or step["status"] not in {"READY", "RUNNING"} or step["step_key"] != run["current_stage_key"]:
        raise ValueError("Agent step is not active")
    definition = _workflow_snapshot_nodes(run)[step["step_key"]]
    config = definition["node_config"]
    if run["workflow_version_id"] and not c.execute(
        """SELECT 1 FROM agents a JOIN agent_project_bindings b ON b.agent_id=a.id AND b.tenant_id=a.tenant_id
           JOIN members m ON m.id=a.owner_member_id AND m.tenant_id=a.tenant_id
           WHERE b.project_id=? AND a.tenant_id=? AND a.id=? AND a.owner_member_id=?
             AND a.status='ACTIVE' AND b.status='ACTIVE' AND m.password_status='ACTIVE'""",
        (project_id,tenant_id,definition.get("agent_id"),definition.get("owner_member_id")),
    ).fetchone():
        raise ValueError("Published Agent or owner is no longer active in this project")
    if config.get("node_type") != "AGENT":
        raise ValueError("Expected an Agent step")
    execution, created = create_or_get_orchestrated_execution(
        c, tenant_id=tenant_id, project_id=project_id, task_id=run["task_id"],
        workflow_run_id=workflow_run_id, stage_key=step["step_key"],
        profile_key=config["agent_profile_key"], initiated_by_member_id=member_id,
        timeout_seconds=config["timeout_seconds"], max_retries=config["max_retries"],
        retry_delay_seconds=config["retry_delay_seconds"], timestamp=timestamp,
    )
    return {"id": execution["id"], "step_instance_id": step_instance_id, "created": created}
