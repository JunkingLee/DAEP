"""Deterministic Workflow orchestration decisions.

This module decides what should happen next; it does not execute Agents, scripts,
subworkflows, or bypass human approvals. Runtime adapters consume its decisions.
"""
from __future__ import annotations

from typing import Any


_SUPPORTED_NODE_TYPES = {"MANUAL", "AGENT", "SCRIPT", "CONDITION", "SUBWORKFLOW", "SYSTEM"}


def _resolve_branch_rules(node_config: dict[str, Any], next_keys: list[str], context: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    """Resolve allowlisted declarative branch predicates; never execute user expressions."""
    rules = node_config.get("branch_rules")
    if not isinstance(rules, list) or not rules:
        return None, {"reason": "MULTIPLE_NEXT_STAGES", "candidate_stage_keys": next_keys}
    acceptance = context["stage_acceptance"]
    allowed = {
        "stage_acceptance.all_accepted": acceptance["all_accepted"],
        "stage_acceptance.execution_count": acceptance["execution_count"],
        "stage_acceptance.artifact_counts.total": acceptance["artifact_counts"]["total"],
        "stage_acceptance.artifact_counts.approved": acceptance["artifact_counts"]["approved"],
        "stage_acceptance.artifact_counts.pending": acceptance["artifact_counts"]["pending"],
        "stage_acceptance.artifact_counts.rejected": acceptance["artifact_counts"]["rejected"],
        "failed_execution_count": context["failed_execution_count"],
    }
    matched, default_target = [], None
    for rule in rules:
        if not isinstance(rule, dict):
            return None, {"reason": "INVALID_BRANCH_RULE"}
        target = str(rule.get("to") or "").strip().upper()
        if not target or target not in next_keys:
            return None, {"reason": "BRANCH_TARGET_NOT_CONFIGURED", "target_stage_key": target or None}
        if rule.get("default") is True:
            if default_target is not None:
                return None, {"reason": "MULTIPLE_DEFAULT_BRANCHES"}
            default_target = target
            continue
        predicate = rule.get("when")
        if not isinstance(predicate, dict):
            return None, {"reason": "BRANCH_PREDICATE_REQUIRED", "target_stage_key": target}
        field, operator = predicate.get("field"), str(predicate.get("operator") or "eq").lower()
        if field not in allowed:
            return None, {"reason": "UNSUPPORTED_BRANCH_FIELD", "field": field}
        actual, expected = allowed[field], predicate.get("value")
        try:
            if operator == "eq":
                is_match = actual == expected
            elif operator == "ne":
                is_match = actual != expected
            elif operator == "in":
                is_match = isinstance(expected, list) and actual in expected
            elif operator in ("gt", "gte", "lt", "lte"):
                if actual is None:
                    is_match = False
                elif operator == "gt":
                    is_match = actual > expected
                elif operator == "gte":
                    is_match = actual >= expected
                elif operator == "lt":
                    is_match = actual < expected
                else:
                    is_match = actual <= expected
            else:
                return None, {"reason": "UNSUPPORTED_BRANCH_OPERATOR", "operator": operator}
        except TypeError:
            return None, {"reason": "BRANCH_PREDICATE_TYPE_MISMATCH", "field": field}
        if is_match:
            matched.append(target)
    matched = list(dict.fromkeys(matched))
    if len(matched) > 1:
        return None, {"reason": "AMBIGUOUS_BRANCH_RULES", "matched_stage_keys": matched}
    if matched:
        return matched[0], None
    if default_target:
        return default_target, None
    return None, {"reason": "NO_BRANCH_RULE_MATCHED", "candidate_stage_keys": next_keys}

def evaluate_workflow_orchestration(
    *,
    workflow_snapshot: list[dict[str, Any]],
    current_stage_key: str,
    executions: list[dict[str, Any]],
    active_step_instance: dict[str, Any] | None = None,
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
    node_type = str(node_config.get("node_type") or "MANUAL").upper()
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

    active_step_id = str((active_step_instance or {}).get("id") or "").strip()
    stage_executions = [
        item for item in executions
        if (
            (active_step_id and str(item.get("step_instance_id") or "") == active_step_id)
            or (not active_step_id and str(item.get("stage_key") or "").upper() == current_key)
        )
        and not item.get("superseded_by_execution_id")
    ]
    if active_step_id:
        mismatched = [
            item.get("id") for item in executions
            if str(item.get("stage_key") or "").upper() == current_key
            and item.get("step_instance_id")
            and str(item.get("step_instance_id")) != active_step_id
            and not item.get("superseded_by_execution_id")
        ]
    else:
        mismatched = []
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
                # The aggregate ledger is authoritative even if a blocker payload is
                # extended or normalized by a future execution adapter.
                if artifact_totals["rejected"] > 0 or any("ARTIFACTS_REJECTED" in item.get("reasons", []) for item in blockers):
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
    branch_context = {
        "stage_acceptance": stage_acceptance,
        "failed_execution_count": sum(1 for item in stage_executions if item.get("worker_outcome") == "FAILED"),
    }
    selected_branch = None
    next_stage = by_key.get(next_keys[0]) if len(next_keys) == 1 else None
    if decision in ("READY_TO_EVALUATE_EXIT", "REWORK_REQUIRED"):
        if not next_keys:
            decision, action = "NO_NEXT_STAGE", "REVIEW_WORKFLOW_TERMINAL_CONFIGURATION"
            blockers.append({"reason": "NO_CONFIGURED_NEXT_STAGE"})
        elif len(next_keys) > 1:
            selected_branch, branch_error = _resolve_branch_rules(node_config, next_keys, branch_context)
            # Never index the snapshot with an unresolved or untrusted branch key.
            if branch_error or not selected_branch or selected_branch not in by_key:
                decision, action = "BRANCH_SELECTION_REQUIRED", "EVALUATE_BRANCH_CONDITIONS"
                blockers.append(branch_error or {
                    "reason": "BRANCH_TARGET_NOT_CONFIGURED",
                    "target_stage_key": selected_branch,
                })
            else:
                next_stage = by_key[selected_branch]
                if decision != "REWORK_REQUIRED":
                    decision = "READY_FOR_NEXT_STAGE"
        else:
            if decision != "REWORK_REQUIRED":
                decision = "READY_FOR_NEXT_STAGE"
        if decision == "READY_FOR_NEXT_STAGE" and next_stage:
            next_type = str((next_stage.get("node_config") or {}).get("node_type") or "MANUAL").upper()
            action = {
                "AGENT": "PLAN_AGENT_EXECUTION",
                "MANUAL": "WAIT_FOR_HUMAN_STAGE",
                "SYSTEM": "SYSTEM_TRANSITION_AFTER_GOVERNANCE_CHECKS",
                "SCRIPT": "WAIT_FOR_APPROVED_SCRIPT_RUNTIME",
                "CONDITION": "EVALUATE_DECLARATIVE_CONDITIONS",
                "SUBWORKFLOW": "WAIT_FOR_SUBWORKFLOW_RUNTIME",
            }.get(next_type, "RECONCILE_WORKFLOW_CONFIGURATION")

    return {
        "decision": decision,
        "current_stage_key": current_key,
        "current_node_type": node_type,
        "active_step_instance_id": active_step_id or None,
        "active_step_status": (active_step_instance or {}).get("status") if active_step_instance else None,
        "mismatched_execution_ids": mismatched,
        "next_stage_key": next_stage.get("key") if next_stage else None,
        "next_stage_name": next_stage.get("name") if next_stage else None,
        "next_node_type": (
            str((next_stage.get("node_config") or {}).get("node_type") or "MANUAL").upper()
            if next_stage else None
        ),
        "candidate_next_stage_keys": next_keys,
        "selected_branch_stage_key": selected_branch,
        "branch_context": branch_context,
        "action": action,
        "blockers": blockers,
        "execution_count": len(stage_executions),
        "stage_acceptance": stage_acceptance,
    }
