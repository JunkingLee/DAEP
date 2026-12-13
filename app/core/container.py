from collections.abc import Callable
from dataclasses import dataclass

from app.agents.services.task_grants import build_task_grant_services
from app.core.access.policies import build_access_policy_services, task_project
from app.core.audit.events import build_event_service
from app.core.auth.actor import build_actor_resolver
from app.core.auth.agents import authenticate_agent_token
from app.core.auth.member_tokens import build_member_token_issuer
from app.core.auth.passwords import hash_password
from app.core.auth.workers import build_worker_auth_service
from app.core.config import Settings
from app.core.database.connection import DATABASE_URL
from app.core.database.context import (
    _admin_ctx,
    _agent_ctx,
    _auth_lookup_ctx,
    _member_ctx,
    _service_ctx,
    _tenant_ctx,
)
from app.core.database.initialization import build_database_initializer
from app.core.notifications.member_inbox import build_member_notification_enqueuer
from app.core.quality.artifacts import (
    DEFAULT_ARTIFACT_QUALITY_POLICY,
    assess_artifact_quality,
)
from app.core.quality.policy import (
    effective_artifact_quality_policy,
    project_artifact_quality_policy,
)
from app.core.quality.services import build_task_quality_services
from app.core.service_types import (
    AccessPolicies,
    GrantServices,
    QualityServices,
    WorkflowServices,
)
from app.core.time import now
from app.workflow.container import build_workflow_services


@dataclass(frozen=True)
class Services:
    conn: Callable
    init: Callable[[], None]
    bootstrap: Callable[[], None]
    actor: Callable[[str | None], dict]
    event: Callable
    issue_member_token: Callable
    require_worker: Callable
    enqueue_member_notification: Callable
    grants: GrantServices
    access: AccessPolicies
    quality: QualityServices
    workflow: WorkflowServices


def build_services(settings: Settings, conn: Callable) -> Services:
    init, bootstrap = build_database_initializer(
        conn=conn,
        now=now,
        hash_password=hash_password,
        admin_token=settings.admin_token,
        service_ctx=_service_ctx,
    )
    event = build_event_service(now=now, agent_ctx=_agent_ctx)
    grants = build_task_grant_services(now=now, event=event, DATABASE_URL=DATABASE_URL)
    access = build_access_policy_services(require_agent_task_grant=grants["require_agent_task_grant"])
    actor = build_actor_resolver(
        conn=conn,
        now=now,
        auth_lookup_ctx=_auth_lookup_ctx,
        tenant_ctx=_tenant_ctx,
        member_ctx=_member_ctx,
        admin_ctx=_admin_ctx,
        agent_ctx=_agent_ctx,
        is_admin=access["is_admin"],
        authenticate_agent_token=authenticate_agent_token,
    )
    quality = build_task_quality_services(
        task_project=task_project,
        project_artifact_quality_policy=project_artifact_quality_policy,
        DEFAULT_ARTIFACT_QUALITY_POLICY=DEFAULT_ARTIFACT_QUALITY_POLICY,
        assess_artifact_quality=assess_artifact_quality,
        effective_artifact_quality_policy=effective_artifact_quality_policy,
        now=now,
        event=event,
    )

    return Services(
        conn=conn,
        init=init,
        bootstrap=bootstrap,
        actor=actor,
        event=event,
        issue_member_token=build_member_token_issuer(conn=conn, now=now),
        require_worker=build_worker_auth_service(
            conn=conn, service_ctx=_service_ctx, admin_token=settings.admin_token
        ),
        enqueue_member_notification=build_member_notification_enqueuer(now=now, event=event),
        grants=grants,
        access=access,
        quality=quality,
        workflow=build_workflow_services(grants=grants, event=event, now=now),
    )
