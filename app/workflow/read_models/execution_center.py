"""Runtime read model for the 1.1.0 Workflow Execution Center.

This module is intentionally read-only: it projects existing runtime facts into
one deterministic response for the Web 2.0 Execution Center. It does not create
a second source of truth or persist a duplicate projection.
"""
from __future__ import annotations

from app.api.artifacts.manual_rework import list_manual_reworks

import json
from typing import Any


def _json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _dict(row) -> dict[str, Any]:
    return dict(row) if row is not None else {}


def _timeline_item(kind: str, item_id: str, at: str | None, title: str,
                   status: str | None = None, step_instance_id: str | None = None,
                   payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "kind": kind,
        "id": item_id,
        "at": at,
        "title": title,
        "status": status,
        "step_instance_id": step_instance_id,
        "payload": payload or {},
    }


def _build_rework_lineage(steps: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[list[str]]]:
    """Build explicit Step Instance lineage without collapsing historical loops."""
    by_id = {str(item["id"]): item for item in steps}
    links: list[dict[str, Any]] = []
    children: dict[str, list[str]] = {}
    for item in steps:
        parent_id = item.get("rework_of_step_instance_id")
        if not parent_id or str(parent_id) not in by_id:
            continue
        parent_id = str(parent_id)
        child_id = str(item["id"])
        links.append({
            "from_step_instance_id": parent_id,
            "to_step_instance_id": child_id,
            "from_step_key": by_id[parent_id]["step_key"],
            "to_step_key": item["step_key"],
            "kind": "REWORK",
            "attempt_no": item.get("attempt_no"),
        })
        children.setdefault(parent_id, []).append(child_id)

    # A chain is only a presentation aid. The Step Instance rows remain authoritative.
    chains: list[list[str]] = []
    roots = [sid for sid in by_id if not by_id[sid].get("rework_of_step_instance_id")]
    for root in roots:
        frontier = [root]
        while frontier:
            current = frontier.pop(0)
            descendants = children.get(current, [])
            if descendants:
                for child in descendants:
                    chains.append([current, child])
                    frontier.append(child)
    return links, chains


def build_workflow_execution_center(c, *, tenant_id: str, project_id: str,
                                    workflow_run_id: str) -> dict[str, Any]:
    """Build the authoritative read model for one Workflow Run."""
    run = c.execute(
        """SELECT wr.id,wr.project_id,wr.task_id,wr.status,wr.current_stage_key,wr.workflow_version_id,
                  (SELECT version_number FROM workflow_versions WHERE id=wr.workflow_version_id) AS version_number,
                  wr.workflow_snapshot_json,wr.workflow_snapshot_sha256,
                  wr.started_at,wr.updated_at,wr.completed_at,
                  wr.parent_run_id,wr.restart_idempotency_key,wr.restart_reason,
                  t.title AS task_title,t.status AS task_status,t.progress AS task_progress
           FROM workflow_runs wr
           JOIN tasks t ON t.id=wr.task_id
           WHERE wr.tenant_id=? AND wr.project_id=? AND wr.id=?""",
        (tenant_id, project_id, workflow_run_id),
    ).fetchone()
    if not run:
        raise LookupError("Workflow Run not found")

    snapshot = _json(run["workflow_snapshot_json"], [])
    if not isinstance(snapshot, list):
        snapshot = []
    definitions = {
        str(item.get("key")): item for item in snapshot
        if isinstance(item, dict) and item.get("key")
    }

    step_rows = c.execute(
        """SELECT id,workflow_run_id,step_key,step_definition_snapshot_json,status,
                  attempt_no,rework_of_step_instance_id,started_at,updated_at,completed_at
           FROM workflow_step_instances
           WHERE tenant_id=? AND workflow_run_id=?
           ORDER BY COALESCE(started_at,updated_at),id""",
        (tenant_id, workflow_run_id),
    ).fetchall()
    steps = []
    step_ids = [row["id"] for row in step_rows]
    for row in step_rows:
        definition = _json(row["step_definition_snapshot_json"], {})
        if not isinstance(definition, dict):
            definition = {}
        config = definition.get("node_config") or {}
        definition.setdefault("node_type", config.get("node_type"))
        definition.setdefault("actor_member_ids", config.get("actor_member_ids", []))
        steps.append({
            **_dict(row),
            "definition": definition,
            "rework": {
                "is_rework": bool(row["rework_of_step_instance_id"]),
                "of_step_instance_id": row["rework_of_step_instance_id"],
            },
        })
    rework_links, rework_chains = _build_rework_lineage(steps)

    agent_executions = []
    human_executions = []
    artifacts = []
    revisions = []
    reviews = []
    gates = []
    decisions = []
    execution_events = []
    if step_ids:
        marks = ",".join("?" for _ in step_ids)
        agent_rows = c.execute(
            f"""SELECT e.*
                FROM workflow_agent_executions e
                WHERE e.tenant_id=? AND e.workflow_run_id=?
                  AND e.step_instance_id IN ({marks})
                ORDER BY e.created_at,e.id""",
            (tenant_id, workflow_run_id, *step_ids),
        ).fetchall()
        agent_executions = [_dict(x) for x in agent_rows]
        for execution in agent_executions:
            execution.pop("lease_token", None)

        human_rows = c.execute(
            f"""SELECT h.*,m.name AS actor_name
                FROM workflow_human_step_executions h
                LEFT JOIN members m ON m.id=h.actor_member_id
                WHERE h.tenant_id=? AND h.workflow_run_id=?
                  AND h.step_instance_id IN ({marks})
                ORDER BY h.started_at,h.id""",
            (tenant_id, workflow_run_id, *step_ids),
        ).fetchall()
        human_executions = [_dict(x) for x in human_rows]

        artifact_rows = c.execute(
            f"""SELECT a.*,e.workflow_run_id,e.step_instance_id,e.stage_key,e.profile_key,
                       e.status AS execution_status
                FROM workflow_agent_execution_artifacts a
                JOIN workflow_agent_executions e
                  ON e.tenant_id=a.tenant_id AND e.id=a.execution_id
                WHERE a.tenant_id=? AND e.workflow_run_id=?
                  AND e.step_instance_id IN ({marks})
                ORDER BY a.created_at,a.id""",
            (tenant_id, workflow_run_id, *step_ids),
        ).fetchall()
        artifacts = [_dict(x) for x in artifact_rows]
        artifact_ids = [x["id"] for x in artifact_rows]

        revision_rows = c.execute(
            f"""SELECT r.*
                FROM workflow_artifact_revisions r
                JOIN workflow_agent_execution_artifacts a
                  ON a.tenant_id=r.tenant_id AND a.id=r.artifact_id
                WHERE r.tenant_id=? AND r.execution_id IN (
                    SELECT id FROM workflow_agent_executions
                    WHERE tenant_id=? AND workflow_run_id=?
                      AND step_instance_id IN ({marks})
                )
                ORDER BY r.created_at,r.id""",
            (tenant_id, tenant_id, workflow_run_id, *step_ids),
        ).fetchall()
        revisions = [_dict(x) for x in revision_rows]
        revision_ids = [x["id"] for x in revision_rows]

        if revision_ids:
            marks_r = ",".join("?" for _ in revision_ids)
            review_rows = c.execute(
                f"""SELECT r.*,m.name AS reviewer_name
                    FROM workflow_agent_artifact_reviews r
                    LEFT JOIN members m ON m.id=r.reviewer_member_id
                    WHERE r.tenant_id=? AND r.artifact_revision_id IN ({marks_r})
                    ORDER BY r.created_at,r.id""",
                (tenant_id, *revision_ids),
            ).fetchall()
            reviews = [_dict(x) for x in review_rows]
        elif artifact_ids:
            # Legacy artifact review columns remain a compatibility projection.
            reviews = [{
                "id": f"artifact-review:{row['id']}",
                "artifact_revision_id": None,
                "artifact_id": row["id"],
                "reviewer_member_id": row.get("reviewed_by_member_id"),
                "decision": row.get("review_status"),
                "comment": row.get("review_comment") or "",
                "created_at": row.get("reviewed_at"),
                "reviewer_name": None,
                "projection": True,
            } for row in artifact_rows if row.get("review_status") in ("APPROVED", "REJECTED")]

        gate_rows = c.execute(
            """SELECT * FROM workflow_gate_instances
               WHERE tenant_id=? AND workflow_run_id=?
               ORDER BY opened_at,id""",
            (tenant_id, workflow_run_id),
        ).fetchall()
        gates = [_dict(x) for x in gate_rows]
        for gate in gates:
            gate["approvers"] = _json(gate["approver_snapshot_json"], [])
        gate_ids = [x["id"] for x in gate_rows]
        if gate_ids:
            marks_g = ",".join("?" for _ in gate_ids)
            decision_rows = c.execute(
                f"""SELECT d.*,m.name AS decided_by_name
                    FROM workflow_gate_decisions d
                    LEFT JOIN members m ON m.id=d.decided_by_member_id
                    WHERE d.tenant_id=? AND d.gate_instance_id IN ({marks_g})
                    ORDER BY d.created_at,d.id""",
                (tenant_id, *gate_ids),
            ).fetchall()
            decisions = [_dict(x) for x in decision_rows]

        execution_ids = [x["id"] for x in agent_rows]
        if execution_ids:
            marks_e = ",".join("?" for _ in execution_ids)
            event_rows = c.execute(
                f"""SELECT id,execution_id,event_type,actor_member_id,payload_json,created_at
                    FROM workflow_agent_execution_events
                    WHERE tenant_id=? AND execution_id IN ({marks_e})
                    ORDER BY created_at,id""",
                (tenant_id, *execution_ids),
            ).fetchall()
            execution_events = [{
                **_dict(x),
                "payload": _json(x["payload_json"], {}),
            } for x in event_rows]

    run_events = c.execute(
        """SELECT id,event_type,to_stage_key,stage_snapshot_json,actor_member_id,comment,created_at,sequence_no
           FROM workflow_run_events
           WHERE tenant_id=? AND project_id=? AND workflow_run_id=?
           ORDER BY sequence_no,id""",
        (tenant_id, project_id, workflow_run_id),
    ).fetchall()

    branch_selections = []
    for row in run_events:
        if row["event_type"] == "BRANCH_SELECTED":
            comment = row.get("comment") or ""
            selection = _json(row["stage_snapshot_json"], {})
            branch_selections.append({
                "id": row["id"],
                "selected_next_key": row["to_stage_key"],
                "step_instance_id": selection.get("step_instance_id"),
                "actor_member_id": row.get("actor_member_id"),
                "created_at": row.get("created_at"),
                "sequence_no": row.get("sequence_no"),
                "comment": comment,
            })

    timeline = []
    for row in run_events:
        timeline.append(_timeline_item(
            "RUN_EVENT", row["id"], row["created_at"], row["event_type"],
            payload={
                "stage_key": row["to_stage_key"],
                "sequence_no": row["sequence_no"],
                "snapshot": _json(row["stage_snapshot_json"], {}),
            },
        ))
    for row in step_rows:
        definition = _json(row["step_definition_snapshot_json"], {})
        timeline.append(_timeline_item(
            "STEP", row["id"], row["updated_at"],
            f"Step {definition.get('name') or row['step_key']}",
            row["status"], row["id"],
            {"step_key": row["step_key"], "attempt_no": row["attempt_no"],
             "rework_of_step_instance_id": row["rework_of_step_instance_id"]},
        ))
    for row in agent_executions:
        timeline.append(_timeline_item(
            "AGENT_EXECUTION", row["id"], row.get("created_at"),
            f"Agent Execution {row.get('stage_key') or row['id']}",
            row.get("status"), row.get("step_instance_id"),
            {"profile_key": row.get("profile_key"),
             "worker_outcome": row.get("worker_outcome"),
             "retry_of_execution_id": row.get("retry_of_execution_id"),
             "attempt_count": row.get("attempt_count")},
        ))
    step_names = {step["id"]: step["definition"].get("name") or step["step_key"] for step in steps}
    for row in human_executions:
        payload = {"actor_member_id": row["actor_member_id"], "actor_name": row.get("actor_name"),
                   "outcome": row["outcome"], "execution_id": row["id"],
                   "stage_name": step_names.get(row["step_instance_id"])}
        timeline.append(_timeline_item(
            "HUMAN_EXECUTION", row["id"], row["started_at"],
            f"Human Step {row['id']}", row["status"], row["step_instance_id"], payload,
        ))
        if row.get("completed_at"):
            timeline.append(_timeline_item(
                "HUMAN_EXECUTION_COMPLETED", row["id"] + ":completed", row["completed_at"],
                "人工阶段完成记录", row["status"], row["step_instance_id"], payload,
            ))

    # Only show Task artifact events that recorded this exact Run.
    # Historical events with no linkage are not attributed by timestamp guesses.
    task_artifact_events = c.execute("""SELECT id,event_type,created_at,payload
        FROM events WHERE tenant_id=? AND task_id=? AND event_type IN ('artifact.submitted','artifact.version.reviewed')
          AND payload::jsonb->>'workflow_run_id'=?
        ORDER BY created_at DESC,id DESC LIMIT 100""",
        (tenant_id, run["task_id"], workflow_run_id)).fetchall()
    for row in task_artifact_events:
        info = _json(row["payload"], {})
        review = row["event_type"] == "artifact.version.reviewed"
        timeline.append(_timeline_item(
            "TASK_ARTIFACT_REVIEWED" if review else "TASK_ARTIFACT_SUBMITTED", row["id"], row["created_at"],
            "任务制品审核" if review else "任务制品提交", info.get("review_status") if review else None,
            payload={"artifact_version_id": info.get("artifact_version_id"), "version_number": info.get("version_number")},
        ))
    for row in artifacts:
        timeline.append(_timeline_item(
            "ARTIFACT", row["id"], row["created_at"], row["title"],
            row["review_status"], row.get("step_instance_id"),
            {"artifact_type": row["artifact_type"], "artifact_key": row["artifact_key"],
             "uri": row["uri"], "execution_id": row["execution_id"]},
        ))
    for row in revisions:
        timeline.append(_timeline_item(
            "ARTIFACT_REVISION", row["id"], row["created_at"],
            f"Artifact Revision {row['revision_number']}", None, row.get("step_instance_id"),
            {"artifact_id": row["artifact_id"], "revision_number": row["revision_number"],
             "uri": row["uri"], "commit_sha": row.get("commit_sha")},
        ))
    for row in reviews:
        timeline.append(_timeline_item(
            "AGENT_REVIEW", row["id"], row["created_at"],
            f"Agent Review {row['decision']}", row["decision"], None,
            {"artifact_id": row["artifact_id"], "artifact_revision_id": row.get("artifact_revision_id"),
             "reviewer_member_id": row.get("reviewer_member_id"),
             "reviewer_name": row.get("reviewer_name"), "comment": row.get("comment") or ""},
        ))
    for row in gates:
        timeline.append(_timeline_item(
            "GATE", row["id"], row["opened_at"], f"Gate {row['gate_key']}",
            row["status"], row.get("step_instance_id"),
            {"approvers": _json(row["approver_snapshot_json"], []),
             "definition": _json(row["definition_snapshot_json"], {})},
        ))
        if row.get("resolved_at"):
            timeline.append(_timeline_item(
                "GATE_RESOLVED", row["id"] + ":resolved", row["resolved_at"],
                f"Gate {row['gate_key']} resolved", row["status"], row.get("step_instance_id"),
            ))
    for row in decisions:
        timeline.append(_timeline_item(
            "GATE_DECISION", row["id"], row["created_at"],
            f"Gate Decision {row['decision']}", row["decision"], None,
            {"gate_instance_id": row["gate_instance_id"],
             "decided_by_member_id": row["decided_by_member_id"],
             "decided_by_name": row.get("decided_by_name"),
             "comment": row["comment"]},
        ))
    for row in execution_events:
        timeline.append(_timeline_item(
            "EXECUTION_EVENT", row["id"], row["created_at"], row["event_type"], None,
            None, {"execution_id": row["execution_id"], "actor_member_id": row["actor_member_id"],
                   "payload": row["payload"]},
        ))
    intervention_rows = c.execute(
        """SELECT i.*,m.name AS created_by_name,rm.name AS resolved_by_name
           FROM workflow_step_interventions i
           LEFT JOIN members m ON m.id=i.created_by_member_id
           LEFT JOIN members rm ON rm.id=i.resolved_by_member_id
           WHERE i.tenant_id=? AND i.workflow_run_id=?
           ORDER BY i.created_at,i.id""",
        (tenant_id, workflow_run_id),
    ).fetchall()
    interventions = [_dict(x) for x in intervention_rows]
    for row in interventions:
        timeline.append(_timeline_item(
            "INTERVENTION", row["id"], row.get("created_at") or row.get("resolved_at"),
            f"Step Intervention {row['step_instance_id']}", row.get("status"),
            row.get("step_instance_id"),
            {"reason": row.get("reason"), "created_by_member_id": row.get("created_by_member_id"),
             "created_by_name": row.get("created_by_name"), "resolution_note": row.get("resolution_note"),
             "resolved_by_member_id": row.get("resolved_by_member_id"),
             "resolved_by_name": row.get("resolved_by_name")},
        ))

    timeline.sort(key=lambda x: (x["at"] or "", x["kind"], x["id"]))

    active_steps = [x for x in steps if run["status"] == "ACTIVE" and x["status"] in ("PENDING", "READY", "RUNNING", "PAUSED")]
    from app.workflow.stores.runs import workflow_snapshot_digest
    integrity = "UNVERIFIED"
    if run["workflow_snapshot_sha256"]:
        try:
            integrity = "TRUSTED" if workflow_snapshot_digest(run["workflow_snapshot_json"]) == run["workflow_snapshot_sha256"] else "MISMATCH"
        except (TypeError, ValueError):
            integrity = "MISMATCH"
    current_step = next((x for x in active_steps if x["step_key"] == run["current_stage_key"]), None)
    if current_step is None and active_steps:
        current_step = active_steps[0]

    return {
        "project_id": project_id,
        "workflow_run": {
            **_dict(run),
            "workflow_snapshot": snapshot,
            "current_step_instance_id": current_step["id"] if current_step else None,
            "snapshot_integrity": integrity,
        },
        "steps": steps,
        "agent_executions": agent_executions,
        "human_executions": human_executions,
        "artifacts": artifacts,
        "artifact_revisions": revisions,
        "agent_reviews": reviews,
        "gates": gates,
        "gate_decisions": decisions,
        "execution_events": execution_events,
        "interventions": interventions,
        "branch_selections": branch_selections,
        "manual_artifact_reworks": list_manual_reworks(c, tenant_id, project_id, run_id=workflow_run_id),
        "rework_links": rework_links,
        "rework_chains": rework_chains,
        "timeline": timeline,
        "meta": {
            "model": "workflow-runtime-read-model-v1",
            "source_of_truth": "runtime tables and immutable Workflow Run snapshot",
            "projection_only_fields": ["workflow_run.current_stage_key"],
            "history_is_immutable": True,
        },
    }
