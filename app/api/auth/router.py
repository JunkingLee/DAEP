from fastapi import FastAPI

from app.api.auth.login import register_password_login_route
from app.api.auth.logout import register_logout_route
from app.api.auth.oidc import register_oidc_routes
from app.api.auth.password import register_password_routes
from app.api.auth.profile import register_profile_routes
from app.api.auth.registration import register_self_registration_routes
from app.api.members import register_platform_member_admin_routes
from app.api.members_create import register_member_creation_route
from app.core.auth.passwords import hash_password, verify_password
from app.core.container import Services
from app.core.database.connection import begin_serialized_write
from app.core.database.context import _service_ctx
from app.core.time import now


def register_auth_api(app: FastAPI, services: Services):
    conn = services.conn
    actor = services.actor
    event = services.event
    is_admin = services.access["is_admin"]
    require_member_actor = services.access["require_member_actor"]
    _lock_agent_policy_task = services.grants["_lock_agent_policy_task"]
    _lock_member_agent_grants = services.grants["_lock_member_agent_grants"]

    register_platform_member_admin_routes(
        app,
        conn,
        actor,
        is_admin,
        now,
        event,
        begin_serialized_write,
        _lock_member_agent_grants,
        _lock_agent_policy_task,
        hash_password,
    )

    register_member_creation_route(app, conn, actor, is_admin, now, hash_password)
    register_self_registration_routes(app, conn, now, hash_password, event)

    register_logout_route(app, conn, actor, require_member_actor, now, event)

    register_profile_routes(app, conn, actor, require_member_actor, event)

    register_password_routes(
        app,
        conn,
        actor,
        require_member_actor,
        verify_password,
        hash_password,
        services.issue_member_token,
    )

    _oidc_helpers = register_oidc_routes(app, conn=conn, now=now, service_ctx=_service_ctx)

    register_password_login_route(app, conn, verify_password, services.issue_member_token)
    return _oidc_helpers
