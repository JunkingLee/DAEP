"""SEC-06 PostgreSQL concurrency regression for collaboration grant revoke vs Agent I/O.

Run only against the migrated disposable CI PostgreSQL database.
"""
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/daep_ci")
os.environ.setdefault("DAEP_PRIVILEGED_DATABASE_URL", os.environ["DATABASE_URL"])
from app.main import app  # noqa: E402
from app.core.database.connection import conn  # noqa: E402

ADMIN = {"Authorization": f"Bearer {os.environ['DAEP_ADMIN_TOKEN']}"}
SCOPES = ["session.read", "session.message.send"]


def _ok(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json()


def _race(client, left, right):
    barrier = threading.Barrier(3)

    def run(fn):
        barrier.wait(timeout=10)
        return fn()

    with ThreadPoolExecutor(max_workers=2) as pool:
        left_future = pool.submit(run, left)
        right_future = pool.submit(run, right)
        barrier.wait(timeout=10)
        return left_future.result(timeout=30), right_future.result(timeout=30)


def main():
    # Keep one application lifespan active while concurrent requests execute.
    with TestClient(app) as client:
        project = _ok(client.post("/api/v1/projects", headers=ADMIN,
                                  json={"name": "SEC06 collaboration race project"}))
        member = _ok(client.post("/api/v1/members", headers=ADMIN,
                                  json={"name": "SEC06 collaboration owner"}))
        owner_headers = {"Authorization": f"Bearer {member['token']}"}
        requirement = _ok(client.post("/api/v1/requirements", headers=ADMIN, json={
            "project_id": project["id"], "title": "SEC06 collaboration race requirement"}))
        task = _ok(client.post("/api/v1/tasks", headers=ADMIN, json={
            "requirement_id": requirement["id"], "title": "SEC06 collaboration race task",
            "assignee_member_ids": [member["id"]]}))
        created_agent = _ok(client.post("/api/v1/agents", headers=owner_headers, json={
            "name": "SEC06 collaboration race agent", "description": "concurrency fixture"}))
        agent = created_agent["agent"]
        agent_headers = {"Authorization": f"Bearer {created_agent['token']}"}

        _ok(client.get(f"/api/v1/tasks/{task['id']}/collaboration-session",
                       headers=owner_headers))

        # First race: Agent message write vs Owner revocation.
        first_grant = _ok(client.post(
            f"/api/v1/tasks/{task['id']}/collaboration-grants", headers=owner_headers,
            json={"agent_id": agent["id"], "scopes": SCOPES}))
        _ok(client.post(f"/api/v1/collaboration-grants/{first_grant['id']}/accept",
                        headers=agent_headers, json={}))

        send_response, revoke_response = _race(
            client,
            lambda: client.post(f"/api/v1/tasks/{task['id']}/collaboration-messages",
                headers=agent_headers, json={"grant_id": first_grant["id"],
                "message_type": "MESSAGE", "content": "SEC-06 concurrent message"}),
            lambda: client.request("DELETE", f"/api/v1/collaboration-grants/{first_grant['id']}",
                headers=owner_headers, json={"reason": "SEC-06 concurrent revoke"}),
        )
        assert send_response.status_code in (200, 403), send_response.text
        assert revoke_response.status_code == 200, revoke_response.text
        with conn() as db:
            first_status = db.execute(
                "SELECT status FROM agent_collaboration_grants WHERE id=?",
                (first_grant["id"],)).fetchone()["status"]
        assert first_status == "REVOKED", f"SEC-06 write race left grant status {first_status}"
        after_revoke_send = client.post(
            f"/api/v1/tasks/{task['id']}/collaboration-messages", headers=agent_headers,
            json={"grant_id": first_grant["id"], "content": "must be denied after revoke"})
        assert after_revoke_send.status_code == 403, after_revoke_send.text

        # Re-authorize the same Agent for a second independent read-vs-revoke race.
        second_grant = _ok(client.post(
            f"/api/v1/tasks/{task['id']}/collaboration-grants", headers=owner_headers,
            json={"agent_id": agent["id"], "scopes": SCOPES}))
        _ok(client.post(f"/api/v1/collaboration-grants/{second_grant['id']}/accept",
                        headers=agent_headers, json={}))

        history_response, second_revoke_response = _race(
            client,
            lambda: client.get(
                f"/api/v1/tasks/{task['id']}/collaboration-messages?{urlencode({'grant_id': second_grant['id']})}",
                headers=agent_headers),
            lambda: client.request("DELETE", f"/api/v1/collaboration-grants/{second_grant['id']}",
                headers=owner_headers, json={"reason": "SEC-06 concurrent history revoke"}),
        )
        assert history_response.status_code in (200, 403), history_response.text
        assert second_revoke_response.status_code == 200, second_revoke_response.text
        with conn() as db:
            second_status = db.execute(
                "SELECT status FROM agent_collaboration_grants WHERE id=?",
                (second_grant["id"],)).fetchone()["status"]
        assert second_status == "REVOKED", f"SEC-06 history race left grant status {second_status}"
        after_revoke_history = client.get(
            f"/api/v1/tasks/{task['id']}/collaboration-messages?{urlencode({'grant_id': second_grant['id']})}",
            headers=agent_headers)
        assert after_revoke_history.status_code == 403, after_revoke_history.text

    print("SEC-06 PostgreSQL concurrent CollaborationGrant revoke vs Agent I/O regression passed")


if __name__ == "__main__":
    main()
