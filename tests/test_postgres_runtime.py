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

    agent_owner_response = client.post(
        "/api/v1/members", headers=headers,
        json={"name": f"PostgreSQL Agent owner {suffix}"},
    )
    manager_response = client.post(
        "/api/v1/members", headers=headers,
        json={"name": f"PostgreSQL project manager {suffix}"},
    )
    assert agent_owner_response.status_code == 200, agent_owner_response.text
    assert manager_response.status_code == 200, manager_response.text
    agent_owner = agent_owner_response.json()
    manager = manager_response.json()
    agent_owner_headers = {"Authorization": f"Bearer {agent_owner['token']}"}
    manager_headers = {"Authorization": f"Bearer {manager['token']}"}
    assert client.post(
        f"/api/v1/projects/{project_id}/members", headers=headers,
        json={"member_id": agent_owner["id"], "role": "member", "work_function": "product"},
    ).status_code == 200
    assert client.post(
        f"/api/v1/projects/{project_id}/members", headers=headers,
        json={"member_id": manager["id"], "role": "manager", "work_function": "product"},
    ).status_code == 200

    agent_response = client.post(
        "/api/v1/agents", headers=agent_owner_headers,
        json={"name": f"PostgreSQL Agent {suffix}", "description": "Two-party binding regression"},
    )
    assert agent_response.status_code == 200, agent_response.text
    agent_id = agent_response.json()["agent"]["id"]
    binding_request = client.post(
        f"/api/v1/agents/{agent_id}/projects", headers=agent_owner_headers,
        json={"project_id": project_id, "role": "member", "work_function": "product"},
    )
    assert binding_request.status_code == 200, binding_request.text
    assert binding_request.json()["status"] == "PENDING"
    inbox = client.get(
        f"/api/v1/projects/{project_id}/agent-binding-requests", headers=manager_headers,
    )
    assert inbox.status_code == 200, inbox.text
    assert len(inbox.json()["items"]) == 1
    approval = client.post(
        f"/api/v1/agent-project-binding-requests/{binding_request.json()['id']}/approve",
        headers=manager_headers, json={"review_note": "PostgreSQL approval regression"},
    )
    assert approval.status_code == 200, approval.text
    assert approval.json()["status"] == "APPROVED"
    owner_detail = client.get(f"/api/v1/agents/{agent_id}", headers=agent_owner_headers)
    assert owner_detail.status_code == 200, owner_detail.text
    assert any(x["project_id"] == project_id for x in owner_detail.json()["projects"])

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
        "agent_project_binding_requests",
        "workflow_sdlc_feedback_items",
    } <= workflow_tables
    assert project and project["id"] == project_id
    assert member and member["id"] == member_id
    assert requirement and requirement["id"] == requirement_id
