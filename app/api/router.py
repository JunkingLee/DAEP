from pathlib import Path

from fastapi import FastAPI

from app.api.agents.router import register_agents_api
from app.api.auth.router import register_auth_api
from app.api.notifications.router import register_notifications_api
from app.api.projects.router import register_projects_api
from app.api.system.router import register_system_api
from app.api.tasks.router import register_tasks_api
from app.core.container import Services


def register_routes(app: FastAPI, services: Services, web_dist: Path):
    register_projects_api(app, services)
    register_tasks_api(app, services)
    register_agents_api(app, services)
    register_notifications_api(app, services)
    oidc = register_auth_api(app, services)
    # The SPA catch-all must be registered after every API endpoint.
    register_system_api(app, services, web_dist)
    return oidc
