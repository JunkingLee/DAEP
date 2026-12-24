from contextlib import asynccontextmanager
import os


def build_lifespan(bootstrap):
    @asynccontextmanager
    async def lifespan(app):
        managed = os.getenv("DAEP_SCHEMA_MANAGED_BY_MIGRATIONS", "false").strip().lower()
        if managed == "true":
            from app.core.managed_schema import verify_managed_schema

            verify_managed_schema(app.state.services.conn, app.state.settings.admin_token)
        elif managed == "false":
            # Preserve standalone/dev/bootstrap behavior.
            bootstrap()
        else:
            raise RuntimeError("Invalid DAEP_SCHEMA_MANAGED_BY_MIGRATIONS; use true or false")
        yield

    return lifespan
