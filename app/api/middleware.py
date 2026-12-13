import hashlib

from fastapi.middleware.cors import CORSMiddleware

from app.core.database.context import (
    _tenant_ctx,
    _admin_ctx,
    _auth_lookup_ctx,
    _service_ctx,
    _member_ctx,
    _lifecycle_action_ctx,
    _agent_ctx,
)


def register_http_middleware(app, conn, now, cors_origins):
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def tenant_context(request, call_next):
        token = request.headers.get("authorization", "")
        tok = token[7:] if token.startswith("Bearer ") else ""
        reset_tenant = _tenant_ctx.set("")
        reset_member = _member_ctx.set("")
        reset_agent = _agent_ctx.set("")
        reset_lifecycle = _lifecycle_action_ctx.set("")
        reset_admin = _admin_ctx.set(False)
        reset_service = _service_ctx.set(False)
        if tok:
            try:
                digest = hashlib.sha256(tok.encode()).hexdigest()
                lookup_reset = _auth_lookup_ctx.set(True)
                try:
                    with conn() as c:
                        row = c.execute(
                            "SELECT tenant_id,role FROM daep_authenticate_member(?,?)",
                            (digest, now()),
                        ).fetchone()
                finally:
                    _auth_lookup_ctx.reset(lookup_reset)
                if row:
                    _tenant_ctx.set(row["tenant_id"])
                    _admin_ctx.set(
                        row["role"] == "admin" and row["tenant_id"] == "tenant-default"
                    )
            except Exception:
                pass
        try:
            return await call_next(request)
        finally:
            _tenant_ctx.reset(reset_tenant)
            _member_ctx.reset(reset_member)
            _agent_ctx.reset(reset_agent)
            _lifecycle_action_ctx.reset(reset_lifecycle)
            _admin_ctx.reset(reset_admin)
            _service_ctx.reset(reset_service)

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
        )
        return response
