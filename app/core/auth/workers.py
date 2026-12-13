"""Worker credential authentication and service-context binding."""

import hashlib
import os
import secrets

from fastapi import HTTPException


def build_worker_auth_service(*, conn, service_ctx, admin_token, environ=None):
    """Build the Worker bearer-token authenticator.

    Per-instance credentials are preferred. The legacy shared token remains
    supported for existing deployments, but must be distinct from Member,
    Agent, and platform-admin credentials.
    """
    env = os.environ if environ is None else environ

    def require_worker(authorization):
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "Worker bearer token required")

        supplied = authorization[7:]
        supplied_digest = hashlib.sha256(supplied.encode()).digest()

        # Resolve identity from the credential hash, never from request data.
        lookup_reset = service_ctx.set(True)
        try:
            with conn() as cursor:
                registered = cursor.execute(
                    "SELECT id AS worker_id,tenant_id,project_id,status,max_concurrency "
                    "FROM workflow_workers WHERE token_hash=?",
                    (supplied_digest.hex(),),
                ).fetchone()
        finally:
            service_ctx.reset(lookup_reset)

        if registered:
            service_ctx.set(True)
            if registered["status"] == "REVOKED":
                raise HTTPException(401, "Worker credential has been revoked")
            return dict(registered)

        expected = env.get("DAEP_WORKER_TOKEN", "")
        if len(expected) < 32:
            raise HTTPException(503, "Dedicated DAEP_WORKER_TOKEN is not configured")

        expected_digest = hashlib.sha256(expected.encode()).digest()
        admin_digest = hashlib.sha256(admin_token.encode()).digest()
        if secrets.compare_digest(expected_digest, admin_digest):
            raise HTTPException(
                503, "Worker credential must be different from DAEP_ADMIN_TOKEN"
            )
        if not secrets.compare_digest(supplied_digest, expected_digest):
            raise HTTPException(401, "Invalid worker credential")

        # Legacy shared credentials remain temporarily supported.
        service_reset = service_ctx.set(True)
        try:
            with conn() as cursor:
                if cursor.execute(
                    "SELECT 1 FROM members WHERE token=? LIMIT 1",
                    (expected_digest.hex(),),
                ).fetchone():
                    raise HTTPException(
                        503, "Worker credential must be distinct from Member credentials"
                    )
                if cursor.execute(
                    "SELECT 1 FROM agent_tokens WHERE token_hash=? LIMIT 1",
                    (expected_digest.hex(),),
                ).fetchone():
                    raise HTTPException(
                        503, "Worker credential must be distinct from Agent credentials"
                    )
        finally:
            service_ctx.reset(service_reset)

        service_ctx.set(True)
        return None

    return require_worker
