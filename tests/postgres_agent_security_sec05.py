"""SEC-05 PostgreSQL concurrency regression for Member disable vs Agent grants.

Run only against the migrated disposable CI PostgreSQL database.
"""
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/daep_ci")
os.environ.setdefault("DAEP_PRIVILEGED_DATABASE_URL", os.environ["DATABASE_URL"])
from app.main import app  # noqa: E402
from app.core.database.connection import conn  # noqa: E402

ADMIN = {"Authorization": f"Bearer {os.environ['DAEP_ADMIN_TOKEN']}"}


def _ok(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json()


def main():
    admin = TestClient(app)
    project = _ok(admin.post("/api/v1/projects", headers=ADMIN, json={"name": "SEC05 race project"}))
    member = _ok(admin.post("/api/v1/members", headers=ADMIN, json={"name": "SEC05 race owner"}))
    owner_headers = {"Authorization": f"Bearer {member['token']}"}
    requirement = _ok(admin.post("/api/v1/requirements", headers=ADMIN, json={
        "project_id": project["id"], "title": "SEC05 race requirement"}))
    task = _ok(admin.post("/api/v1/tasks", headers=ADMIN, json={
        "requirement_id": requirement["id"], "title": "SEC05 race task",
        "assignee_member_ids": [member["id"]]}))
    agent = _ok(admin.post("/api/v1/agents", headers=owner_headers, json={
        "name": "SEC05 race agent", "description": "concurrency fixture"}))["agent"]

    # Task grants require an independently approved project binding first.
    binding = _ok(admin.post(f"/api/v1/agents/{agent['id']}/projects",
        headers=owner_headers, json={"project_id": project["id"],
        "role": "member", "work_function": "developer"}))
    _ok(admin.post(f"/api/v1/agent-project-binding-requests/{binding['id']}/approve",
        headers=ADMIN, json={"review_note": "SEC05 concurrency fixture"}))

    barrier = threading.Barrier(3)

    # Start the app once so concurrent TestClient instances do not race through
    # the application's startup schema/backfill routine. The two HTTP requests
    # below still execute concurrently and each request obtains its own DB connection.
    with TestClient(app) as client:
        def authorize():
            barrier.wait(timeout=10)
            return client.post(f"/api/v1/tasks/{task['id']}/agent-grants",
                headers=owner_headers, json={"agent_id": agent["id"],
                "requested_scope": ["task.read"]})

        def disable():
            barrier.wait(timeout=10)
            return client.post(f"/api/v1/members/{member['id']}/disable", headers=ADMIN)

        with ThreadPoolExecutor(max_workers=2) as pool:
            grant_future = pool.submit(authorize)
            disable_future = pool.submit(disable)
            barrier.wait(timeout=10)
            grant_response = grant_future.result(timeout=30)
            disable_response = disable_future.result(timeout=30)

    assert disable_response.status_code == 200, disable_response.text
    assert grant_response.status_code in (200, 403, 404), grant_response.text
    with conn() as db:
        member_row = db.execute("SELECT password_status,token_status FROM members WHERE id=?",
            (member["id"],)).fetchone()
        agent_row = db.execute("SELECT status FROM agents WHERE id=?", (agent["id"],)).fetchone()
        active_grants = db.execute("""SELECT COUNT(*) AS n FROM agent_task_grants
            WHERE agent_id=? AND status IN ('AUTHORIZED','ACCEPTED')""", (agent["id"],)).fetchone()["n"]
    assert member_row["password_status"] == "DISABLED"
    assert member_row["token_status"] == "REVOKED"
    assert agent_row["status"] == "DISABLED"
    assert active_grants == 0, "SEC-05 race left an active Agent Task Grant after Member disable"
    if grant_response.status_code == 200:
        with conn() as db:
            grant_row = db.execute("SELECT status FROM agent_task_grants WHERE id=?",
                (grant_response.json()["id"],)).fetchone()
        assert grant_row and grant_row["status"] == "REVOKED", "grant created concurrently with disable was not revoked"
    print("SEC-05 PostgreSQL concurrent Member-disable / Agent-grant regression passed")


if __name__ == "__main__":
    main()
