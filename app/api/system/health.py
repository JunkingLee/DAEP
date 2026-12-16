"""Liveness and database readiness endpoints."""

from fastapi import HTTPException


def register_health_routes(app, conn, service_ctx, database_url, *, version, revision=None):
    identity = {'service': 'daep-api', 'version': version}
    if revision:
        identity['revision'] = revision
    @app.get('/health')
    def health():
        service_reset = service_ctx.set(True)
        try:
            with conn() as c:
                pending = c.execute(
                    "SELECT COUNT(*) n FROM outbox WHERE status IN ('PENDING','IN_FLIGHT')"
                ).fetchone()['n']
            return {
                'status': 'ok',
                **identity,
                'outbox_pending': pending,
            }
        finally:
            service_ctx.reset(service_reset)

    @app.get('/readyz')
    def readiness():
        service_reset = service_ctx.set(True)
        try:
            with conn() as c:
                c.execute('SELECT 1').fetchone()
                if database_url.startswith(('postgresql://', 'postgres://')):
                    c.execute(
                        "SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema='public' AND table_name='members'"
                    ).fetchone()
            return {'status': 'ready', **identity}
        except Exception:
            raise HTTPException(503, 'DAEP database readiness check failed')
        finally:
            service_ctx.reset(service_reset)
