import contextvars
import hashlib

import pytest
from fastapi import HTTPException

from app.core.auth.workers import build_worker_auth_service


class Cursor:
    def __init__(self, registered=None, conflicts=None):
        self.registered = registered
        self.conflicts = conflicts or {}
    def execute(self, sql, params=()):
        self.sql = sql
        self.params = params
        return self
    def fetchone(self):
        if "workflow_workers" in self.sql:
            return self.registered
        if "FROM members" in self.sql:
            return self.conflicts.get("member")
        if "FROM agent_tokens" in self.sql:
            return self.conflicts.get("agent")
        return None


class Connection:
    def __init__(self, cursor):
        self.cursor = cursor
    def __enter__(self):
        return self.cursor
    def __exit__(self, *args):
        return False


def make_auth(cursor, environ=None):
    context = contextvars.ContextVar("worker_service", default=False)
    auth = build_worker_auth_service(
        conn=lambda: Connection(cursor),
        service_ctx=context,
        admin_token="admin-" + "a" * 40,
        environ=environ or {},
    )
    return auth, context


def test_registered_worker_credential_returns_database_identity():
    identity = {
        "worker_id": "worker-1", "tenant_id": "tenant-a",
        "project_id": "project-a", "status": "ACTIVE", "max_concurrency": 2,
    }
    auth, context = make_auth(Cursor(registered=identity))
    result = auth("Bearer worker-secret")
    assert result == identity
    assert context.get() is True


def test_revoked_worker_credential_is_rejected():
    auth, context = make_auth(Cursor(registered={
        "worker_id": "worker-1", "status": "REVOKED",
    }))
    with pytest.raises(HTTPException) as exc:
        auth("Bearer worker-secret")
    assert exc.value.status_code == 401
    assert "revoked" in exc.value.detail
    assert context.get() is True


def test_legacy_worker_token_must_not_match_member_token():
    token = "worker-secret-" + "x" * 40
    digest = hashlib.sha256(token.encode()).hexdigest()
    cursor = Cursor(conflicts={"member": {"id": "member-1"}})
    auth, context = make_auth(cursor, {"DAEP_WORKER_TOKEN": token})
    with pytest.raises(HTTPException) as exc:
        auth("Bearer " + token)
    assert exc.value.status_code == 503
    assert "Member" in exc.value.detail
    assert context.get() is False
