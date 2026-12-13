from fastapi import FastAPI

from app.api.agents.reminders import register_collaboration_reminder_route
from app.api.messages import register_message_route
from app.api.notifications.delivery import register_notification_delivery_routes
from app.api.notifications.governance import register_notification_governance_routes
from app.api.projects.governance_snapshot import (
    register_project_governance_snapshot_routes,
)
from app.api.realtime.websocket import register_notification_websocket_route
from app.core.access.policies import task_project
from app.core.container import Services
from app.core.database.connection import (
    DATABASE_URL,
    begin_serialized_write,
)
from app.core.database.context import (
    _admin_ctx,
    _auth_lookup_ctx,
    _tenant_ctx,
)
from app.core.schemas import AckIn
from app.core.time import now


def register_notifications_api(app: FastAPI, services: Services):
    conn = services.conn
    actor = services.actor
    event = services.event
    is_admin = services.access["is_admin"]
    require_member_actor = services.access["require_member_actor"]
    require_project_access = services.access["require_project_access"]
    require_task_access = services.access["require_task_access"]

    register_notification_governance_routes(app, conn, actor, now)

    notification_delivery_helpers = register_notification_delivery_routes(
        app,
        conn,
        actor,
        now,
        AckIn,
        require_task_access,
        services.require_worker,
        DATABASE_URL,
        is_admin,
        begin_serialized_write,
        require_project_access,
        event,
    )

    project_message_delivery_health = notification_delivery_helpers["project_message_delivery_health"]

    register_project_governance_snapshot_routes(
        app,
        conn,
        actor,
        require_project_access,
        project_message_delivery_health,
    )

    register_message_route(
        app,
        conn,
        actor,
        require_member_actor,
        require_task_access,
        task_project,
        require_project_access,
        is_admin,
        now,
        event,
    )

    register_collaboration_reminder_route(
        app,
        conn,
        services.require_worker,
        begin_serialized_write,
        event,
        services.enqueue_member_notification,
    )

    register_notification_websocket_route(
        app, conn, DATABASE_URL, now, _auth_lookup_ctx, _tenant_ctx, _admin_ctx
    )
