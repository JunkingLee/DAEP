"""PostgreSQL-backed API smoke tests.

These tests run in the migrations CI job against the same PostgreSQL 17
instance used for Alembic/RLS verification. They deliberately do not use the
legacy SQLite test database.
"""
import os
import uuid

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif(
    not os.getenv('DATABASE_URL', '').startswith(('postgresql://', 'postgres://')),
    reason='requires the PostgreSQL service configured by the migrations CI job',
)

import app.main as main


def test_postgres_runtime_and_api_crud():
    assert main.DATABASE_URL.startswith(("postgresql://", "postgres://"))
    assert main.PRIVILEGED_DATABASE_URL.startswith(("postgresql://", "postgres://"))

    from app.workflow_agent_execution_store import ensure_workflow_agent_execution_schema
    from app.workflow_run_store import ensure_workflow_run_schema

    # Exercise the migration-only guards without running DDL in the shared CI
    # database. The live table check below verifies Alembic created the schema.
    class PostgreSQLConnectionMarker:
        c = object()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    def pg_connection_factory():
        return PostgreSQLConnectionMarker()

    ensure_workflow_agent_execution_schema(pg_connection_factory)
    ensure_workflow_run_schema(pg_connection_factory)
    token = main.ADMIN_TOKEN
    headers = {"Authorization": f"Bearer {token}"}
    suffix = uuid.uuid4().hex[:10]

    client = TestClient(main.app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"

    project_response = client.post(
        "/api/v1/projects", headers=headers,
        json={"name": f"PostgreSQL runtime smoke {suffix}"},
    )
    assert project_response.status_code == 200, project_response.text
    project_id = project_response.json()["id"]

    member_response = client.post(
        "/api/v1/members", headers=headers,
        json={"name": f"PostgreSQL smoke member {suffix}"},
    )
    assert member_response.status_code == 200, member_response.text
    member_id = member_response.json()["id"]

    requirement_response = client.post(
        "/api/v1/requirements", headers=headers,
        json={
            "project_id": project_id,
            "title": f"PostgreSQL requirement {suffix}",
            "description": "PostgreSQL-only runtime smoke test",
        },
    )
    assert requirement_response.status_code == 200, requirement_response.text
    requirement_id = requirement_response.json()["id"]

    with main.conn() as db:
        project = db.execute(
            "SELECT id FROM projects WHERE id=?", (project_id,)
        ).fetchone()
        member = db.execute(
            "SELECT id FROM members WHERE id=?", (member_id,)
        ).fetchone()
        requirement = db.execute(
            "SELECT id FROM requirements WHERE id=?", (requirement_id,)
        ).fetchone()
        workflow_tables = {
            row["table_name"] for row in db.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='public'"
            ).fetchall()
        }

    assert {
        "workflow_runs",
        "workflow_run_events",
        "workflow_agent_executions",
        "workflow_agent_execution_events",
        "workflow_agent_execution_artifacts",
        "workflow_agent_execution_worker_events",
        "workflow_workers",
        "workflow_worker_events",
        "workflow_worker_heartbeat_samples",
        "workflow_sdlc_feedback_items",
    } <= workflow_tables
    assert project and project["id"] == project_id
    assert member and member["id"] == member_id
    assert requirement and requirement["id"] == requirement_id
