from fastapi import FastAPI

from app.api.agents.assignment import (
    register_agent_assignment_routes,
    register_delegation_routes,
)
from app.api.agents.bindings import register_binding_routes
from app.api.agents.collaboration import register_agent_collaboration_routes
from app.api.agents.grants import register_agent_grant_routes
from app.api.agents.identity import register_agent_routes
from app.api.agents.identity_lookup import register_bound_agent_identity_route
from app.api.agents.my_tasks import register_agent_my_tasks_route
from app.api.agents.presence import register_project_agent_presence_routes
from app.core.access.policies import task_project
from app.core.container import Services
from app.core.database.connection import (
    DATABASE_URL,
    begin_serialized_write,
)
from app.core.schemas import AgentPresenceIn
from app.core.time import now


def register_agents_api(app: FastAPI, services: Services):
    conn = services.conn
    actor = services.actor
    event = services.event
    is_admin = services.access["is_admin"]
    require_member_actor = services.access["require_member_actor"]
    require_project_access = services.access["require_project_access"]
    require_task_access = services.access["require_task_access"]
    _grant_task_context = services.grants["_grant_task_context"]
    _lock_agent_policy_task = services.grants["_lock_agent_policy_task"]
    _lock_member_agent_grants = services.grants["_lock_member_agent_grants"]
    _ensure_agent_task_policy = services.grants["_ensure_agent_task_policy"]

    register_agent_assignment_routes(
        app,
        conn,
        actor,
        begin_serialized_write,
        task_project,
        require_project_access,
        is_admin,
        event,
        now,
        DATABASE_URL,
    )

    register_delegation_routes(
        app,
        conn,
        actor,
        require_member_actor,
        require_task_access,
        require_project_access,
        task_project,
        begin_serialized_write,
        event,
        now,
        DATABASE_URL,
    )

    register_agent_routes(
        app,
        conn,
        actor,
        is_admin,
        event,
        now,
        begin_serialized_write,
        _lock_member_agent_grants,
        _lock_agent_policy_task,
    )

    register_binding_routes(
        app,
        conn,
        actor,
        is_admin,
        require_project_access,
        event,
        now,
        begin_serialized_write,
        _lock_agent_policy_task,
    )

    register_project_agent_presence_routes(
        app, conn, actor, require_project_access, event, now, AgentPresenceIn
    )

    register_agent_grant_routes(
        app,
        conn,
        actor,
        event,
        begin_serialized_write,
        require_project_access,
        DATABASE_URL,
        now,
        services.grants,
    )

    register_agent_collaboration_routes(
        app,
        conn,
        actor,
        event,
        now,
        begin_serialized_write,
        _lock_agent_policy_task,
        _grant_task_context,
        _ensure_agent_task_policy,
        DATABASE_URL,
        services.enqueue_member_notification,
        _lock_member_agent_grants,
    )

    register_bound_agent_identity_route(app, conn, actor, require_project_access)

    register_agent_my_tasks_route(app, conn, actor)
