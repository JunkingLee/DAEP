from fastapi import FastAPI

from app.api.projects.audit import register_project_audit_routes
from app.api.projects.governance import register_project_governance_routes
from app.api.projects.lifecycle import register_project_lifecycle_routes
from app.api.projects.members import register_project_member_routes
from app.api.projects.operations import register_project_operations_routes
from app.api.projects.quality import register_project_quality_routes
from app.api.projects.quality_risks import register_project_quality_risk_routes
from app.api.requirements.analysis import register_requirement_analysis_routes
from app.api.requirements.intakes import register_requirement_intake_routes
from app.api.requirements.crud import register_requirement_crud_routes
from app.core.access.policies import task_project
from app.core.container import Services
from app.core.database.connection import (
    DATABASE_URL,
    begin_serialized_write,
)
from app.core.database.context import _lifecycle_action_ctx
from app.core.quality.policy import (
    project_artifact_quality_policy,
    validate_artifact_quality_policy,
)
from app.core.schemas import (
    ProjectDecisionIn,
    ProjectIn,
    ProjectMemberFunctionIn,
)
from app.core.time import now
from app.workflow.engine.governance import project_role


def register_projects_api(app: FastAPI, services: Services):
    conn = services.conn
    actor = services.actor
    event = services.event
    evaluate_task_quality_for_stage = services.quality["evaluate_task_quality_for_stage"]
    enforce_task_risk_resolution = services.quality["enforce_task_risk_resolution"]
    artifact_version_quality = services.quality["artifact_version_quality"]
    is_admin = services.access["is_admin"]
    require_member_actor = services.access["require_member_actor"]
    require_project_planning_access = services.access["require_project_planning_access"]
    require_project_access = services.access["require_project_access"]
    _lock_agent_policy_task = services.grants["_lock_agent_policy_task"]
    _lock_member_agent_grants = services.grants["_lock_member_agent_grants"]
    _revoke_task_agent_grants_for_assignee_change = services.grants[
        "_revoke_task_agent_grants_for_assignee_change"
    ]

    register_project_governance_routes(
        app,
        conn,
        actor,
        require_project_access,
        require_member_actor,
        begin_serialized_write,
        is_admin,
        event,
        now,
        DATABASE_URL,
        ProjectDecisionIn,
        task_project,
    )

    register_project_quality_risk_routes(
        app,
        conn,
        actor,
        require_project_access,
        begin_serialized_write,
        project_role,
        is_admin,
        event,
        now,
        DATABASE_URL,
    )

    register_project_lifecycle_routes(
        app,
        conn,
        actor,
        require_member_actor,
        require_project_access,
        require_project_planning_access,
        is_admin,
        begin_serialized_write,
        event,
        now,
        ProjectIn,
        _lifecycle_action_ctx,
    )

    register_project_member_routes(
        app,
        conn,
        actor,
        require_project_access,
        is_admin,
        event,
        now,
        ProjectMemberFunctionIn,
        begin_serialized_write,
        _lock_member_agent_grants,
        _lock_agent_policy_task,
        _revoke_task_agent_grants_for_assignee_change,
        services.enqueue_member_notification,
    )

    register_project_audit_routes(app, conn, actor, require_project_access)

    register_requirement_analysis_routes(app, conn, actor, require_project_access, event, now)
    register_requirement_intake_routes(app, conn, actor, require_project_access, event, now)

    register_requirement_crud_routes(
        app,
        conn,
        actor,
        require_project_access,
        require_project_planning_access,
        is_admin,
        evaluate_task_quality_for_stage,
        enforce_task_risk_resolution,
        event,
        now,
    )

    register_project_quality_routes(
        app,
        conn,
        actor,
        require_project_access,
        project_artifact_quality_policy,
        artifact_version_quality,
        validate_artifact_quality_policy,
        begin_serialized_write,
        is_admin,
        project_role,
        now,
        event,
    )

    register_project_operations_routes(app, conn, actor, require_project_access)
