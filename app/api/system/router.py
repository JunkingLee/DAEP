from pathlib import Path

from fastapi import FastAPI

from app.api.integrations.git_webhook import register_git_webhook_route
from app.api.integrations.gitlab_evidence import register_gitlab_evidence_routes
from app.api.system.health import register_health_routes
from app.api.system.web import register_web_routes
from app.core.container import Services
from app.core.database.connection import (
    DATABASE_URL,
    begin_serialized_write,
)
from app.core.database.context import (
    _admin_ctx,
    _service_ctx,
    _tenant_ctx,
)
from app.core.time import now


def register_system_api(app: FastAPI, services: Services, web_dist: Path):
    conn = services.conn
    actor = services.actor
    event = services.event
    require_project_access = services.access["require_project_access"]

    register_gitlab_evidence_routes(
        app, conn, actor, require_project_access, now, event, begin_serialized_write
    )

    register_git_webhook_route(app, conn, event, _service_ctx, _tenant_ctx, _admin_ctx)

    settings = app.state.settings
    register_health_routes(
        app, conn, _service_ctx, DATABASE_URL, version=settings.version, revision=settings.revision
    )

    register_web_routes(app, web_dist)
