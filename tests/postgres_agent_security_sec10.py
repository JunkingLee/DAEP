"""SEC-10 PostgreSQL regression for durable Task Grant expiration transitions."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/daep_ci")
os.environ.setdefault("DAEP_PRIVILEGED_DATABASE_URL", os.environ["DATABASE_URL"])
from fastapi.testclient import TestClient
from app.main import app, conn  # noqa: E402

ADMIN = {"Authorization": f"Bearer {os.environ['DAEP_ADMIN_TOKEN']}"}


def _ok(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json()


def main():
    with TestClient(app) as client:
        project = _ok(client.post(
            "/api/v1/projects", headers=ADMIN,
            json={"name": "SEC10 expired Task Grant persistence"},
        ))
        owner = _ok(client.post(
            "/api/v1/members", headers=ADMIN,
            json={"name": "SEC10 Task Grant owner"},
        ))
        owner_headers = {"Authorization": f"Bearer {owner['token']}"}
        requirement = _ok(client.post(
            "/api/v1/requirements", headers=ADMIN,
            json={"project_id": project["id"], "title": "SEC10 lifecycle requirement"},
        ))
        task = _ok(client.post(
            "/api/v1/tasks", headers=ADMIN,
            json={
                "requirement_id": requirement["id"],
                "title": "SEC10 expired grant task",
                "assignee_member_ids": [owner["id"]],
            },
        ))
        agent = _ok(client.post(
            "/api/v1/agents", headers=owner_headers,
            json={"name": "SEC10 expiry Agent", "description": "PostgreSQL expiry transition"},
        ))
        grant = _ok(client.post(
            f"/api/v1/tasks/{task['id']}/agent-grants",
            headers=owner_headers,
            json={"agent_id": agent["agent"]["id"], "requested_scope": ["task.read"]},
        ))
        grant_id = grant["id"]

        with conn() as db:
            db.execute(
                "UPDATE agent_task_grants SET created_at=?,expires_at=? WHERE id=?",
                ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", grant_id),
            )

        denied = client.request(
            "DELETE", f"/api/v1/agent-grants/{grant_id}",
            headers=owner_headers,
            json={"reason": "SEC-10 PostgreSQL expired grant"},
        )
        assert denied.status_code == 409, denied.text

        with conn() as db:
            row = db.execute(
                "SELECT status,revoked_at FROM agent_task_grants WHERE id=?",
                (grant_id,),
            ).fetchone()
            events = db.execute(
                "SELECT COUNT(*) n FROM events WHERE event_type='agent.task_grant.expired' "
                "AND payload LIKE ?",
                (f'%"{grant_id}"%',),
            ).fetchone()
        assert row["status"] == "EXPIRED", row
        assert row["revoked_at"] is None, row
        assert events["n"] == 1, events

        # Collaboration Grant expiry materialization must persist state and audit.
        collaboration_agent = _ok(client.post(
            "/api/v1/agents", headers=owner_headers,
            json={"name": "SEC10 collaboration expiry Agent", "description": "expiry materialization"},
        ))
        next_agent = _ok(client.post(
            "/api/v1/agents", headers=owner_headers,
            json={"name": "SEC10 collaboration next Agent", "description": "expiry trigger"},
        ))
        _ok(client.get(f"/api/v1/tasks/{task['id']}/collaboration-session",
                       headers=owner_headers))
        collaboration_grant = _ok(client.post(
            f"/api/v1/tasks/{task['id']}/collaboration-grants",
            headers=owner_headers,
            json={"agent_id": collaboration_agent["agent"]["id"],
                  "scopes": ["session.read"]},
        ))
        collaboration_grant_id = collaboration_grant["id"]
        with conn() as db:
            db.execute(
                "UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00",
                 collaboration_grant_id),
            )

        _ok(client.post(
            f"/api/v1/tasks/{task['id']}/collaboration-grants",
            headers=owner_headers,
            json={"agent_id": next_agent["agent"]["id"], "scopes": ["session.read"]},
        ))
        with conn() as db:
            collaboration_row = db.execute(
                "SELECT status,revoked_at FROM agent_collaboration_grants WHERE id=?",
                (collaboration_grant_id,),
            ).fetchone()
            collaboration_events = db.execute(
                "SELECT COUNT(*) n FROM events "
                "WHERE event_type='agent.collaboration_grant.expired' AND payload LIKE ?",
                (f'%"{collaboration_grant_id}"%',),
            ).fetchone()
        assert collaboration_row["status"] == "EXPIRED", collaboration_row
        assert collaboration_row["revoked_at"] is None, collaboration_row
        assert collaboration_events["n"] == 1, collaboration_events

    print("SEC-10 PostgreSQL expired Task and Collaboration Grant persistence passed")


if __name__ == "__main__":
    main()
