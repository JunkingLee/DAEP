from fastapi import FastAPI

from app.api.artifacts.review import register_artifact_review_routes
from app.api.tasks.crud import register_task_crud_routes
from app.api.tasks.mine import register_my_task_routes
from app.api.tasks.regressions import register_task_regression_routes
from app.api.tasks.status import register_task_status_routes
from app.api.tasks.work_packages import register_work_package_routes
from app.api.tasks.work_results import register_work_result_route
from app.api.tasks.workspace import register_workspace_routes
from app.api.tasks.workflow import register_task_workflow_transition_route
from app.core.access.policies import task_project
from app.core.container import Services
from app.core.database.connection import (
    DATABASE_URL,
    begin_serialized_write,
)
from app.core.quality.artifacts import assess_artifact_quality
from app.core.quality.policy import artifact_quality_policy_snapshot
from app.core.time import now
from app.workflow.api.agent_execution import register_workflow_agent_execution_routes
from app.workflow.api.configuration import register_workflow_configuration_routes
from app.workflow.api.runs import register_workflow_run_routes
from app.workflow.api.delivery import register_workflow_delivery_route
from app.workflow.engine.governance import (
    DEFAULT_PROJECT_WORKFLOW,
    active_workflow_run_stages,
    enforce_workflow_exit,
    enforce_workflow_stage,
    enforce_workflow_transition,
    project_role,
    project_workflow_config,
    validate_workflow_node_config,
)
from app.workflow.engine.transitions import (
    record_human_task_completion,
    record_task_review_rejection_stage,
    record_task_review_stage,
)


def register_tasks_api(app: FastAPI, services: Services):
    register_workspace_routes(app, services)
    conn = services.conn
    actor = services.actor
    event = services.event
    enforce_required_artifact_types = services.quality["enforce_required_artifact_types"]
    ensure_task_regressions = services.quality["ensure_task_regressions"]
    enforce_task_risk_resolution = services.quality["enforce_task_risk_resolution"]
    enforce_task_quality_stage = services.quality["enforce_task_quality_stage"]
    artifact_version_quality = services.quality["artifact_version_quality"]
    record_project_quality_risks = services.quality["record_project_quality_risks"]
    sync_work_package_parent = services.workflow["sync_work_package_parent"]
    require_agent_task_grant = services.grants["require_agent_task_grant"]
    is_admin = services.access["is_admin"]
    require_member_actor = services.access["require_member_actor"]
    require_project_planning_access = services.access["require_project_planning_access"]
    require_project_access = services.access["require_project_access"]
    require_task_access = services.access["require_task_access"]
    _lock_agent_policy_task = services.grants["_lock_agent_policy_task"]
    _close_task_agent_grants = services.grants["_close_task_agent_grants"]
    _revoke_task_agent_grants_for_assignee_change = services.grants[
        "_revoke_task_agent_grants_for_assignee_change"
    ]
    enforce_task_review_request = services.workflow["enforce_task_review_request"]
    enforce_agent_execution_acceptance = services.workflow["enforce_agent_execution_acceptance"]
    enforce_orchestrated_stage_exit = services.workflow["enforce_orchestrated_stage_exit"]
    transition_task_workflow = services.workflow["transition_task_workflow"]

    task_review_authorization = register_artifact_review_routes(
        app,
        conn,
        actor,
        begin_serialized_write,
        require_task_access,
        require_agent_task_grant,
        task_project,
        is_admin,
        artifact_quality_policy_snapshot,
        artifact_version_quality,
        record_project_quality_risks,
        ensure_task_regressions,
        event,
        enforce_required_artifact_types,
        enforce_task_quality_stage,
        enforce_task_risk_resolution,
        enforce_agent_execution_acceptance,
        active_workflow_run_stages,
        project_workflow_config,
        enforce_workflow_transition,
        enforce_workflow_exit,
        enforce_workflow_stage,
        _close_task_agent_grants,
        record_human_task_completion,
        record_task_review_rejection_stage,
        sync_work_package_parent,
        DATABASE_URL,
        now,
        require_project_access,
    )

    register_work_package_routes(
        app,
        conn,
        actor,
        begin_serialized_write,
        require_task_access,
        require_project_access,
        task_project,
        event,
        now,
        DATABASE_URL,
        _lock_agent_policy_task,
        _revoke_task_agent_grants_for_assignee_change,
    )

    register_my_task_routes(app, conn, actor)

    register_workflow_agent_execution_routes(
        app,
        conn,
        actor,
        require_project_access,
        require_task_access,
        services.require_worker,
        now,
        enqueue_notification=services.enqueue_member_notification,
    )

    workflow_delivery_status = register_workflow_delivery_route(app, services, task_review_authorization, now)

    register_workflow_run_routes(
        app,
        conn,
        actor,
        require_project_access,
        now,
        advance_task=transition_task_workflow,
        sync_work_package_parent=sync_work_package_parent,
        workflow_delivery_status=workflow_delivery_status,
    )

    register_task_crud_routes(
        app,
        conn,
        actor,
        require_agent_task_grant,
        require_task_access,
        require_project_planning_access,
        require_project_access,
        task_project,
        project_workflow_config,
        event,
        now,
    )

    register_task_status_routes(
        app,
        conn,
        actor,
        require_agent_task_grant,
        require_task_access,
        task_project,
        active_workflow_run_stages,
        project_workflow_config,
        enforce_workflow_transition,
        enforce_orchestrated_stage_exit,
        enforce_task_review_request,
        enforce_task_quality_stage,
        record_task_review_stage,
        sync_work_package_parent,
        event,
        now,
    )

    register_task_workflow_transition_route(
        app,
        conn,
        actor,
        require_member_actor,
        task_project,
        active_workflow_run_stages,
        project_workflow_config,
        is_admin,
        require_project_access,
        require_task_access,
        enforce_workflow_transition,
        enforce_workflow_stage,
        enforce_task_quality_stage,
        transition_task_workflow,
        event,
        sync_work_package_parent,
        enforce_orchestrated_stage_exit,
        enforce_task_review_request,
        record_task_review_stage,
    )

    register_workflow_configuration_routes(
        app,
        conn,
        actor,
        require_member_actor,
        require_project_access,
        now,
        is_admin,
        project_role,
        validate_workflow_node_config,
        DEFAULT_PROJECT_WORKFLOW,
        event,
    )

    register_task_regression_routes(
        app,
        conn,
        actor,
        require_agent_task_grant,
        require_task_access,
        begin_serialized_write,
        DATABASE_URL,
        now,
        assess_artifact_quality,
        artifact_quality_policy_snapshot,
        task_project,
        event,
    )

    register_work_result_route(
        app,
        conn,
        actor,
        require_member_actor,
        begin_serialized_write,
        require_task_access,
        DATABASE_URL,
        task_project,
        active_workflow_run_stages,
        project_workflow_config,
        enforce_workflow_transition,
        enforce_orchestrated_stage_exit,
        now,
        record_task_review_stage,
        sync_work_package_parent,
        event,
    )
