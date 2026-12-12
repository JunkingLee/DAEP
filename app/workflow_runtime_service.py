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
    if to_status not in {"READY", "RUNNING", "COMPLETED", "REJECTED", "FAILED", "CANCELLED"}:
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
        "READY": {"RUNNING", "CANCELLED"},
        "RUNNING": {"COMPLETED", "REJECTED", "FAILED", "CANCELLED"},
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
    existing = c.execute(
        """SELECT * FROM workflow_gate_decisions
           WHERE tenant_id=? AND idempotency_key=?""",
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing:
        return dict(existing)
    gate = c.execute(
        "SELECT * FROM workflow_gate_instances WHERE tenant_id=? AND id=? FOR UPDATE",
        (tenant_id, gate_instance_id),
    ).fetchone()
    if not gate:
        raise LookupError("gate instance not found")
    if gate["status"] != "WAITING":
        raise ValueError(f"gate is already resolved: {gate['status']}")
    approvers = json.loads(gate["approver_snapshot_json"] or "[]")
    allowed_ids = {str(item.get("member_id")) for item in approvers if isinstance(item, dict)}
    if decided_by_member_id not in allowed_ids:
        raise PermissionError("member is not an authorized Gate approver")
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
    return dict(c.execute(
        "SELECT * FROM workflow_gate_decisions WHERE tenant_id=? AND id=?",
        (tenant_id, decision_id),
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
    row = c.execute(
        "SELECT COALESCE(MAX(revision_number),0) AS n FROM workflow_artifact_revisions WHERE tenant_id=? AND artifact_id=?",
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
    existing = c.execute(
        "SELECT * FROM workflow_agent_artifact_reviews WHERE tenant_id=? AND idempotency_key=?",
        (tenant_id, idempotency_key),
    ).fetchone()
    if existing:
        return dict(existing)
    revision = c.execute(
        "SELECT id,artifact_id FROM workflow_artifact_revisions WHERE tenant_id=? AND id=?",
        (tenant_id, artifact_revision_id),
    ).fetchone()
    if not revision or revision["artifact_id"] != artifact_id:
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
        """SELECT e.id,e.worker_outcome,e.step_instance_id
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
                transition_step_instance(
                    c, tenant_id=tenant_id, step_instance_id=step["id"],
                    to_status="REJECTED", timestamp=timestamp,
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
    return review
