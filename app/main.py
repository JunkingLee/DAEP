from fastapi import FastAPI

from app.api.middleware import register_http_middleware
from app.api.router import register_routes
from app.core.config import Settings
from app.core.container import build_services
from app.core.database.connection import conn
from app.core.lifespan import build_lifespan
from app.core.time import now


def create_app(settings: Settings | None = None, *, connection_factory=None) -> FastAPI:
    settings = settings or Settings()
    services = build_services(settings, connection_factory or conn)
    application = FastAPI(
        title=settings.app_name,
        version=settings.version,
        description=settings.description,
        lifespan=build_lifespan(services.bootstrap),
    )
    application.state.settings = settings
    application.state.services = services
    register_http_middleware(application, services.conn, now, settings.cors_origins)
    application.state.oidc = register_routes(application, services, settings.web_dist)
    return application


app = create_app()
# Used by CI and deployment before Alembic migrations.
bootstrap = app.state.services.bootstrap
