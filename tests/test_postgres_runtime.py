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

    # PostgreSQL must already have the complete schema from Alembic.
    ensure_workflow_agent_execution_schema(main.conn)
    ensure_workflow_run_schema(main.conn)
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

    assert project and project["id"] == project_id
    assert member and member["id"] == member_id
    assert requirement and requirement["id"] == requirement_id
