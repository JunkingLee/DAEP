"""Deterministic Workflow orchestration decisions.

This module decides what should happen next; it does not execute Agents, scripts,
subworkflows, or bypass human approvals. Runtime adapters consume its decisions.
"""
from __future__ import annotations

from typing import Any


_SUPPORTED_NODE_TYPES = {"MANUAL", "AGENT", "SCRIPT", "CONDITION", "SUBWORKFLOW", "SYSTEM"}


def evaluate_workflow_orchestration(
    *,
    workflow_snapshot: list[dict[str, Any]],
    current_stage_key: str,
    executions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return a safe next-action decision for one active Workflow Run."""
    stages = [item for item in workflow_snapshot if isinstance(item, dict)]
    by_key = {str(item.get("key") or "").upper(): item for item in stages}
    current_key = str(current_stage_key or "").strip().upper()
    current = by_key.get(current_key)
    if not current:
        return {
            "decision": "CONFIGURATION_ERROR",
            "reason": "CURRENT_STAGE_NOT_IN_SNAPSHOT",
            "current_stage_key": current_key,
            "next_stage_key": None,
            "action": "RECONCILE_WORKFLOW_CONFIGURATION",
            "blockers": [],
        }

    node_config = current.get("node_config") or {}
    node_type = str(node_config.get("node_type") or ("SYSTEM" if current_key == "DONE" else "MANUAL")).upper()
    if node_type not in _SUPPORTED_NODE_TYPES:
        return {
            "decision": "CONFIGURATION_ERROR",
            "reason": "UNSUPPORTED_NODE_TYPE",
            "current_stage_key": current_key,
            "node_type": node_type,
            "next_stage_key": None,
            "action": "RECONCILE_WORKFLOW_CONFIGURATION",
            "blockers": [],
        }

    stage_executions = [
        item for item in executions
        if str(item.get("stage_key") or "").upper() == current_key
        and not item.get("superseded_by_execution_id")
    ]
    blockers: list[dict[str, Any]] = []
    decision = "READY_TO_EVALUATE_EXIT"
    action = "EVALUATE_NEXT_STAGE"

    # Stage-level ledger exposes the result of every current execution.
    execution_ledger: list[dict[str, Any]] = []
    artifact_totals = {"total": 0, "approved": 0, "pending": 0, "rejected": 0, "unknown": 0}
    for execution in stage_executions:
        artifacts = execution.get("artifacts") or []
        counts = {
            "total": len(artifacts),
            "approved": sum(1 for item in artifacts if item.get("review_status") == "APPROVED"),
            "pending": sum(1 for item in artifacts if item.get("review_status") == "PENDING"),
            "rejected": sum(1 for item in artifacts if item.get("review_status") == "REJECTED"),
            "unknown": sum(1 for item in artifacts if item.get("review_status") not in ("PENDING", "APPROVED", "REJECTED")),
        }
        for key, value in counts.items():
            artifact_totals[key] += value
        execution_ledger.append({
            "execution_id": execution.get("id"),
            "profile_key": execution.get("profile_key"),
            "status": execution.get("status"),
            "worker_outcome": execution.get("worker_outcome"),
            "attempt_count": int(execution.get("attempt_count") or 0),
            "max_retries": int(execution.get("max_retries") or 0),
            "artifact_counts": counts,
            "accepted": (
                execution.get("worker_outcome") == "SUCCEEDED"
                and counts["total"] > 0
                and counts["approved"] == counts["total"]
            ),
        })
    stage_acceptance = {
        "execution_count": len(stage_executions),
        "accepted_execution_count": sum(1 for item in execution_ledger if item["accepted"]),
        "artifact_counts": artifact_totals,
        "all_accepted": bool(execution_ledger) and all(item["accepted"] for item in execution_ledger),
        "executions": execution_ledger,
    }

    if node_type == "MANUAL":
        decision, action = "WAITING_FOR_HUMAN", "HUMAN_STAGE_ACTION"
    elif node_type == "AGENT":
        if not stage_executions:
            decision, action = "WAITING_FOR_AGENT_EXECUTION", "PLAN_AGENT_EXECUTION"
            blockers.append({"reason": "NO_ACTIVE_AGENT_EXECUTION"})
        else:
            exhausted = [
                item for item in stage_executions
                if item.get("worker_outcome") == "FAILED"
                and int(item.get("attempt_count") or 0) > int(item.get("max_retries") or 0)
            ]
            if exhausted:
                decision, action = "MANUAL_INTERVENTION_REQUIRED", "HUMAN_REVIEW_AGENT_FAILURE"
                blockers.extend({
                    "execution_id": item.get("id"),
                    "reason": "AGENT_RETRY_BUDGET_EXHAUSTED",
                    "attempt_count": int(item.get("attempt_count") or 0),
                    "max_retries": int(item.get("max_retries") or 0),
                } for item in exhausted)
            waiting_retry = [
                item for item in stage_executions
                if item.get("status") == "PLANNED" and item.get("available_at")
            ]
            if waiting_retry and not exhausted:
                decision, action = "WAITING_FOR_AGENT_RETRY", "WAIT_FOR_RETRY_WINDOW"
                blockers.extend({
                    "execution_id": item.get("id"),
                    "reason": "RETRY_DELAY_NOT_ELAPSED",
                    "available_at": item.get("available_at"),
                } for item in waiting_retry)
            for execution in stage_executions:
                reasons = []
                if decision in ("MANUAL_INTERVENTION_REQUIRED", "WAITING_FOR_AGENT_RETRY"):
                    continue
                if execution.get("worker_outcome") != "SUCCEEDED":
                    reasons.append("WORKER_NOT_SUCCEEDED")
                artifacts = execution.get("artifacts") or []
                if not artifacts:
                    reasons.append("NO_ARTIFACTS")
                pending = [a.get("id") for a in artifacts if a.get("review_status") == "PENDING"]
                rejected = [a.get("id") for a in artifacts if a.get("review_status") == "REJECTED"]
                unknown_review = [
                    a.get("id") for a in artifacts
                    if a.get("review_status") not in ("PENDING", "APPROVED", "REJECTED")
                ]
                if pending:
                    reasons.append("ARTIFACTS_PENDING_REVIEW")
                if rejected:
                    reasons.append("ARTIFACTS_REJECTED")
                if unknown_review:
                    reasons.append("ARTIFACT_REVIEW_STATUS_UNKNOWN")
                if reasons:
                    blockers.append({
                        "execution_id": execution.get("id"),
                        "reasons": reasons,
                        "pending_artifact_ids": pending,
                        "rejected_artifact_ids": rejected,
                        "unknown_review_artifact_ids": unknown_review,
                    })
            if blockers and decision not in ("MANUAL_INTERVENTION_REQUIRED", "WAITING_FOR_AGENT_RETRY"):
                if any("ARTIFACTS_REJECTED" in item.get("reasons", []) for item in blockers):
                    decision, action = "REWORK_REQUIRED", "CREATE_REWORK_EXECUTION"
                elif any(
                    "ARTIFACTS_PENDING_REVIEW" in item.get("reasons", [])
                    or "ARTIFACT_REVIEW_STATUS_UNKNOWN" in item.get("reasons", [])
                    for item in blockers
                ):
                    decision, action = "WAITING_FOR_HUMAN_ACCEPTANCE", "REVIEW_AGENT_ARTIFACTS"
                else:
                    decision, action = "WAITING_FOR_AGENT_EXECUTION", "WAIT_FOR_AGENT_EXECUTION"
    elif node_type == "SCRIPT":
        decision, action = "RUNTIME_NOT_CONFIGURED", "WAIT_FOR_APPROVED_SCRIPT_RUNTIME"
        blockers.append({"reason": "SCRIPT_RUNTIME_ADAPTER_REQUIRED"})
    elif node_type == "SUBWORKFLOW":
        decision, action = "RUNTIME_NOT_CONFIGURED", "WAIT_FOR_SUBWORKFLOW_RUNTIME"
        blockers.append({"reason": "SUBWORKFLOW_RUNTIME_ADAPTER_REQUIRED"})
    elif node_type == "CONDITION":
        decision, action = "CONDITION_EVALUATION_REQUIRED", "EVALUATE_DECLARATIVE_CONDITIONS"
        blockers.append({"reason": "CONDITION_CONTEXT_NOT_PROVIDED"})
    # SYSTEM nodes are eligible for system-controlled progression, subject to
    # governance checks at the transition boundary.

    raw_next = current.get("next_keys")
    if not isinstance(raw_next, list):
        raw_next = []
    next_keys = list(dict.fromkeys(
        str(key).strip().upper() for key in raw_next
        if isinstance(key, str) and str(key).strip().upper() in by_key
    ))
    next_stage = by_key.get(next_keys[0]) if len(next_keys) == 1 else None
    if decision == "READY_TO_EVALUATE_EXIT":
        if not next_keys:
            decision, action = "NO_NEXT_STAGE", "REVIEW_WORKFLOW_TERMINAL_CONFIGURATION"
            blockers.append({"reason": "NO_CONFIGURED_NEXT_STAGE"})
        elif len(next_keys) > 1:
            decision, action = "BRANCH_SELECTION_REQUIRED", "EVALUATE_BRANCH_CONDITIONS"
            blockers.append({"reason": "MULTIPLE_NEXT_STAGES", "candidate_stage_keys": next_keys})
        else:
            next_type = str((next_stage.get("node_config") or {}).get("node_type") or "MANUAL").upper()
            action = {
                "AGENT": "PLAN_AGENT_EXECUTION",
                "MANUAL": "WAIT_FOR_HUMAN_STAGE",
                "SYSTEM": "SYSTEM_TRANSITION_AFTER_GOVERNANCE_CHECKS",
                "SCRIPT": "WAIT_FOR_APPROVED_SCRIPT_RUNTIME",
                "CONDITION": "EVALUATE_DECLARATIVE_CONDITIONS",
                "SUBWORKFLOW": "WAIT_FOR_SUBWORKFLOW_RUNTIME",
            }.get(next_type, "RECONCILE_WORKFLOW_CONFIGURATION")
            decision = "READY_FOR_NEXT_STAGE"

    return {
        "decision": decision,
        "current_stage_key": current_key,
        "current_node_type": node_type,
        "next_stage_key": next_stage.get("key") if next_stage else None,
        "next_stage_name": next_stage.get("name") if next_stage else None,
        "next_node_type": (
            str((next_stage.get("node_config") or {}).get("node_type") or "MANUAL").upper()
            if next_stage else None
        ),
        "candidate_next_stage_keys": next_keys,
        "action": action,
        "blockers": blockers,
        "execution_count": len(stage_executions),
        "stage_acceptance": stage_acceptance,
    }
