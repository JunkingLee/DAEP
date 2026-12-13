from fastapi.testclient import TestClient

from app.core.database.connection import conn
from app.main import create_app
from tests.api_support import client


def test_runtime_requires_postgres_without_legacy_test_switch(monkeypatch):
    import pytest

    from app.core.database import connection as database_connection

    monkeypatch.setattr(database_connection, "DATABASE_URL", "")
    monkeypatch.delenv("DAEP_TEST_ALLOW_SQLITE", raising=False)
    with pytest.raises(RuntimeError, match="PostgreSQL is required"):
        conn()


def test_health():
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/readyz").json()["status"] == "ready"


def test_readiness_does_not_leak_database_exception():
    def fail_conn():
        raise RuntimeError("postgres://secret-password@db/daep")

    client = TestClient(create_app(connection_factory=fail_conn))
    response = client.get("/readyz")
    assert response.status_code == 503
    assert "secret-password" not in response.text
    assert "readiness check failed" in response.text


def test_web_entrypoint_and_security_headers():
    r = client.get("/")
    assert r.status_code in (200, 503)
    if r.status_code == 200:
        assert "DAEP" in r.text
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
