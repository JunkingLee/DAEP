"""SEC-08 PostgreSQL concurrency regression for Task Grant revoke vs Agent I/O.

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
SCOPES = ["task.read", "task.progress.report", "task.blocked.report"]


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


def _grant(client, owner_headers, agent_id, task_id):
    grant = _ok(client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=owner_headers,
        json={"agent_id": agent_id, "requested_scope": SCOPES},
    ))
    return grant["id"]


def _assert_revoked(grant_id):
    with conn() as db:
        row = db.execute(
            "SELECT status FROM agent_task_grants WHERE id=?", (grant_id,)
        ).fetchone()
    assert row and row["status"] == "REVOKED", (
        f"SEC-08 race left Task Grant in state {row['status'] if row else None}"
    )


def main():
    with TestClient(app) as client:
        project = _ok(client.post(
            "/api/v1/projects", headers=ADMIN,
            json={"name": "SEC08 Task Grant race project"},
        ))
        member = _ok(client.post(
            "/api/v1/members", headers=ADMIN,
            json={"name": "SEC08 Task Grant owner"},
        ))
        owner_headers = {"Authorization": f"Bearer {member['token']}"}
        requirement = _ok(client.post(
            "/api/v1/requirements", headers=ADMIN,
            json={"project_id": project["id"], "title": "SEC08 race requirement"},
        ))
        tasks = []
        for title in ("SEC08 read race task", "SEC08 write race task"):
            tasks.append(_ok(client.post(
                "/api/v1/tasks", headers=ADMIN,
                json={
                    "requirement_id": requirement["id"],
                    "title": title,
                    "assignee_member_ids": [member["id"]],
                },
            )))
        created_agent = _ok(client.post(
            "/api/v1/agents", headers=owner_headers,
            json={"name": "SEC08 Task Grant race agent", "description": "concurrency fixture"},
        ))
        agent = created_agent["agent"]
        agent_headers = {"Authorization": f"Bearer {created_agent['token']}"}
        binding = _ok(client.post(
            f"/api/v1/agents/{agent['id']}/projects",
            headers=ADMIN,
            json={"project_id": project["id"], "role": "member", "work_function": "developer"},
        ))
        assert binding["status"] == "ACTIVE", binding

        # Read race: a request already in flight may complete before revocation,
        # but the grant must be REVOKED and all later reads must be denied.
        read_grant_id = _grant(client, owner_headers, agent["id"], tasks[0]["id"])
        _ok(client.post(
            f"/api/v1/agent-grants/{read_grant_id}/accept",
            headers=agent_headers, json={},
        ))
        read_response, read_revoke = _race(
            client,
            lambda: client.get(f"/api/v1/tasks/{tasks[0]['id']}", headers=agent_headers),
            lambda: client.request(
                "DELETE", f"/api/v1/agent-grants/{read_grant_id}",
                headers=owner_headers, json={"reason": "SEC-08 concurrent read revoke"},
            ),
        )
        assert read_response.status_code in (200, 403), read_response.text
        assert read_revoke.status_code == 200, read_revoke.text
        _assert_revoked(read_grant_id)
        after_revoke_read = client.get(
            f"/api/v1/tasks/{tasks[0]['id']}", headers=agent_headers
        )
        assert after_revoke_read.status_code == 403, after_revoke_read.text

        # Write race: Agent blocked-state reporting and Owner revocation share
        # the same Task -> Grant lock order; no write is permitted after revoke.
        write_grant_id = _grant(client, owner_headers, agent["id"], tasks[1]["id"])
        _ok(client.post(
            f"/api/v1/agent-grants/{write_grant_id}/accept",
            headers=agent_headers, json={},
        ))
        write_response, write_revoke = _race(
            client,
            lambda: client.post(
                f"/api/v1/tasks/{tasks[1]['id']}/blocked",
                headers=agent_headers,
                json={"reason": "SEC-08 concurrent blocked report"},
            ),
            lambda: client.request(
                "DELETE", f"/api/v1/agent-grants/{write_grant_id}",
                headers=owner_headers, json={"reason": "SEC-08 concurrent write revoke"},
            ),
        )
        assert write_response.status_code in (200, 403), write_response.text
        assert write_revoke.status_code == 200, write_revoke.text
        _assert_revoked(write_grant_id)
        after_revoke_write = client.post(
            f"/api/v1/tasks/{tasks[1]['id']}/blocked",
            headers=agent_headers,
            json={"reason": "must be denied after revoke"},
        )
        assert after_revoke_write.status_code == 403, after_revoke_write.text

    print("SEC-08 PostgreSQL concurrent Task Grant revoke vs Agent I/O regression passed")


if __name__ == "__main__":
    main()
