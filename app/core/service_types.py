from collections.abc import Callable
from typing import TypedDict


class AccessPolicies(TypedDict):
    is_admin: Callable
    require_member_actor: Callable
    require_project_planning_access: Callable
    require_project_access: Callable
    task_project: Callable
    require_task_access: Callable


class QualityServices(TypedDict):
    enforce_required_artifact_types: Callable
    evaluate_task_quality_for_stage: Callable
    regression_quality_gate: Callable
    ensure_task_regressions: Callable
    evaluate_task_regression_gate: Callable
    enforce_task_risk_resolution: Callable
    enforce_task_quality_stage: Callable
    artifact_version_quality: Callable
    record_project_quality_risks: Callable


class GrantServices(TypedDict):
    AGENT_TASK_GRANT_SCOPES: set[str]
    require_agent_task_grant: Callable
    _grant_effective_status: Callable
    _grant_task_context: Callable
    _lock_agent_policy_task: Callable
    _lock_member_agent_grants: Callable
    _ensure_agent_task_policy: Callable
    _active_agent_grants: Callable
    _close_task_agent_grants: Callable
    _revoke_task_agent_grants_for_assignee_change: Callable
    _agent_policy_payload: Callable


class WorkflowServices(TypedDict):
    enforce_task_review_request: Callable
    enforce_agent_execution_acceptance: Callable
    enforce_orchestrated_stage_exit: Callable
    transition_task_workflow: Callable
    sync_work_package_parent: Callable
