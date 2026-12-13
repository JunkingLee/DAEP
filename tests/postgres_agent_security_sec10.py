"""SEC-10 PostgreSQL regression for durable Task Grant expiration transitions."""
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/daep_ci")
os.environ.setdefault("DAEP_PRIVILEGED_DATABASE_URL", os.environ["DATABASE_URL"])
os.environ.setdefault("DAEP_WORKER_TOKEN", "ci-worker-token-abcdefghijklmnopqrstuvwxyz-678901")
from fastapi.testclient import TestClient
from app.main import app  # noqa: E402
from app.core.database.connection import conn  # noqa: E402

ADMIN = {"Authorization": f"Bearer {os.environ['DAEP_ADMIN_TOKEN']}"}


def _ok(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json()


def _race(left, right):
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
        binding = _ok(client.post(
            f"/api/v1/agents/{agent['agent']['id']}/projects",
            headers=ADMIN,
            json={"project_id": project["id"], "role": "member", "work_function": "developer"},
        ))
        assert binding["status"] == "ACTIVE", binding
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

        # Concurrent token rotation and revocation must serialize on the Agent row.
        token_race_agent = _ok(client.post(
            "/api/v1/agents", headers=owner_headers,
            json={"name": "SEC10 token race Agent", "description": "rotation vs revoke"},
        ))
        token_race_id = token_race_agent["agent"]["id"]
        initial_token = token_race_agent["token"]
        rotate_response, revoke_response = _race(
            lambda: client.post(f"/api/v1/agents/{token_race_id}/tokens/rotate",
                                headers=owner_headers, json={}),
            lambda: client.post(f"/api/v1/agents/{token_race_id}/tokens/revoke",
                                headers=owner_headers, json={}),
        )
        assert rotate_response.status_code == 200, rotate_response.text
        assert revoke_response.status_code == 200, revoke_response.text
        rotated_token = rotate_response.json()["token"]
        with conn() as db:
            active_tokens = db.execute(
                "SELECT COUNT(*) n FROM agent_tokens WHERE agent_id=? AND status='ACTIVE'",
                (token_race_id,),
            ).fetchone()["n"]
        assert active_tokens in (0, 1), active_tokens
        old_token_check = client.get(
            "/api/v1/mcp/context", headers={"Authorization": f"Bearer {initial_token}"})
        assert old_token_check.status_code == 401, old_token_check.text
        rotated_token_check = client.get(
            "/api/v1/mcp/context", headers={"Authorization": f"Bearer {rotated_token}"})
        assert rotated_token_check.status_code in (200, 401), rotated_token_check.text
        assert active_tokens == (1 if rotated_token_check.status_code == 200 else 0), (
            active_tokens, rotated_token_check.status_code
        )

        # A crashed worker's expired lease must be reclaimable; its stale token
        # must not be able to acknowledge the reclaimed delivery.
        outbox_id = "sec10-crash-recovery-" + token_race_id
        old_lease = "old-lease-token-" + ("x" * 40)
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        with conn() as db:
            db.execute(
                """INSERT INTO outbox
                   (id,event_type,payload,status,attempts,available_at,lease_until,
                    lease_owner,lease_token,created_at,tenant_id)
                   VALUES(?,?,?,'IN_FLIGHT',2,?,?,?,?,?,?)""",
                (outbox_id, "sec10.recovery.test", "{}", past, past,
                 "crashed-worker", old_lease, "1900-01-01T00:00:00+00:00",
                 project.get("tenant_id", "tenant-default")),
            )
        worker_headers = {"Authorization": f"Bearer {os.environ['DAEP_WORKER_TOKEN']}"}
        claimed = _ok(client.post(
            "/internal/v1/outbox/claim", headers=worker_headers,
            json={"worker_id": "sec10-recovery-worker", "limit": 1, "lease_seconds": 60},
        ))
        assert claimed["count"] == 1, claimed
        item = claimed["items"][0]
        assert item["id"] == outbox_id, item
        assert item["attempts"] == 3, item
        assert item["lease_token"] != old_lease, item
        stale_ack = client.post(
            f"/internal/v1/outbox/{outbox_id}/complete", headers=worker_headers,
            json={"worker_id": "crashed-worker", "lease_token": old_lease},
        )
        assert stale_ack.status_code == 409, stale_ack.text
        completed = _ok(client.post(
            f"/internal/v1/outbox/{outbox_id}/complete", headers=worker_headers,
            json={"worker_id": "sec10-recovery-worker", "lease_token": item["lease_token"]},
        ))
        assert completed["status"] == "SENT", completed
        with conn() as db:
            recovered = db.execute(
                "SELECT status,lease_owner,lease_token,attempts FROM outbox WHERE id=?",
                (outbox_id,),
            ).fetchone()
        assert recovered["status"] == "SENT", recovered
        assert recovered["lease_owner"] is None and recovered["lease_token"] is None, recovered
        assert recovered["attempts"] == 3, recovered


        # Concurrent Collaboration Grant renewal and revocation must serialize
        # on the Task row. The only valid terminal state is REVOKED.
        lifecycle_agent = _ok(client.post(
            "/api/v1/agents", headers=owner_headers,
            json={"name": "SEC10 collaboration race Agent", "description": "renew vs revoke"},
        ))
        lifecycle_grant = _ok(client.post(
            f"/api/v1/tasks/{task['id']}/collaboration-grants",
            headers=owner_headers,
            json={"agent_id": lifecycle_agent["agent"]["id"], "scopes": ["session.read"]},
        ))
        lifecycle_id = lifecycle_grant["id"]
        renew_response, revoke_collaboration_response = _race(
            lambda: client.post(
                f"/api/v1/collaboration-grants/{lifecycle_id}/renew",
                headers=owner_headers, json={"expires_in_days": 30},
            ),
            lambda: client.request(
                "DELETE", f"/api/v1/collaboration-grants/{lifecycle_id}",
                headers=owner_headers, json={"reason": "SEC-10 concurrent revoke"},
            ),
        )
        assert renew_response.status_code in (200, 409), renew_response.text
        assert revoke_collaboration_response.status_code in (200, 409), revoke_collaboration_response.text
        with conn() as db:
            lifecycle_row = db.execute(
                "SELECT status,revoked_at FROM agent_collaboration_grants WHERE id=?",
                (lifecycle_id,),
            ).fetchone()
            lifecycle_events = db.execute(
                "SELECT event_type,COUNT(*) n FROM events WHERE payload LIKE ? "
                "AND event_type IN ('agent.collaboration_grant.renewed',"
                "'agent.collaboration_grant.revoked','agent.collaboration_grant.expired') "
                "GROUP BY event_type",
                (f'%"grant_id": "{lifecycle_id}"%',),
            ).fetchall()
        assert lifecycle_row["status"] == "REVOKED", lifecycle_row
        assert lifecycle_row["revoked_at"] is not None, lifecycle_row
        lifecycle_counts = {row["event_type"]: row["n"] for row in lifecycle_events}
        assert lifecycle_counts.get("agent.collaboration_grant.revoked") == 1, lifecycle_counts
        assert lifecycle_counts.get("agent.collaboration_grant.expired", 0) == 0, lifecycle_counts
        if renew_response.status_code == 200:
            assert lifecycle_counts.get("agent.collaboration_grant.renewed") == 1, lifecycle_counts
        else:
            assert lifecycle_counts.get("agent.collaboration_grant.renewed", 0) == 0, lifecycle_counts

        # Project-member removal and new Collaboration Grant authorization must
        # share the Member advisory lock. A grant created first is revoked by
        # removal; a removal committed first prevents the new grant.
        removal_project = _ok(client.post(
            "/api/v1/projects", headers=ADMIN,
            json={"name": "SEC10 project removal race"},
        ))
        removal_owner = _ok(client.post(
            "/api/v1/members", headers=ADMIN,
            json={"name": "SEC10 project removal owner"},
        ))
        removal_headers = {"Authorization": f"Bearer {removal_owner['token']}"}
        _ok(client.post(
            f"/api/v1/projects/{removal_project['id']}/members",
            headers=ADMIN, json={"member_id": removal_owner["id"], "role": "member"},
        ))
        removal_requirement = _ok(client.post(
            "/api/v1/requirements", headers=ADMIN,
            json={"project_id": removal_project["id"], "title": "SEC10 removal race requirement"},
        ))
        removal_task = _ok(client.post(
            "/api/v1/tasks", headers=ADMIN,
            json={"requirement_id": removal_requirement["id"],
                  "title": "SEC10 removal race task",
                  "assignee_member_ids": [removal_owner["id"]]},
        ))
        _ok(client.get(
            f"/api/v1/tasks/{removal_task['id']}/collaboration-session",
            headers=removal_headers,
        ))
        removal_agent = _ok(client.post(
            "/api/v1/agents", headers=removal_headers,
            json={"name": "SEC10 removal existing Agent", "description": "cleanup baseline"},
        ))
        existing_removal_grant = _ok(client.post(
            f"/api/v1/tasks/{removal_task['id']}/collaboration-grants",
            headers=removal_headers,
            json={"agent_id": removal_agent["agent"]["id"], "scopes": ["session.read"]},
        ))
        race_new_agent = _ok(client.post(
            "/api/v1/agents", headers=removal_headers,
            json={"name": "SEC10 removal concurrent Agent", "description": "authorization race"},
        ))
        create_during_removal, remove_member_response = _race(
            lambda: client.post(
                f"/api/v1/tasks/{removal_task['id']}/collaboration-grants",
                headers=removal_headers,
                json={"agent_id": race_new_agent["agent"]["id"], "scopes": ["session.read"]},
            ),
            lambda: client.delete(
                f"/api/v1/projects/{removal_project['id']}/members/{removal_owner['id']}",
                headers=ADMIN,
            ),
        )
        assert remove_member_response.status_code == 200, remove_member_response.text
        assert create_during_removal.status_code in (200, 403, 404, 409), create_during_removal.text
        with conn() as db:
            removal_rows = db.execute(
                "SELECT id,status,revoked_at,revoke_reason FROM agent_collaboration_grants "
                "WHERE owner_member_id=? AND project_id=?",
                (removal_owner["id"], removal_project["id"]),
            ).fetchall()
            removal_events = db.execute(
                "SELECT COUNT(*) n FROM events WHERE event_type='agent.collaboration_grant.revoked' "
                "AND payload LIKE ? AND payload LIKE ?",
                (f'%"owner_member_id": "{removal_owner["id"]}"%',
                 '%Agent Owner removed from project%'),
            ).fetchone()
        assert all(row["status"] == "REVOKED" and row["revoked_at"] is not None
                   and row["revoke_reason"] == "Agent Owner removed from project"
                   for row in removal_rows), removal_rows
        assert len(removal_rows) in (1, 2), removal_rows
        assert removal_events["n"] == len(removal_rows), removal_events

        # Disabling an Agent Owner must revoke every active Collaboration Grant
        # and leave a durable audit event before the owner account is disabled.
        owner_disable_agent = _ok(client.post(
            "/api/v1/agents", headers=owner_headers,
            json={"name": "SEC10 owner disable Agent", "description": "owner lifecycle cleanup"},
        ))
        owner_disable_grant = _ok(client.post(
            f"/api/v1/tasks/{task['id']}/collaboration-grants",
            headers=owner_headers,
            json={"agent_id": owner_disable_agent["agent"]["id"], "scopes": ["session.read"]},
        ))
        disabled_owner = _ok(client.post(
            f"/api/v1/members/{owner['id']}/disable", headers=ADMIN, json={},
        ))
        assert disabled_owner["password_status"] == "DISABLED", disabled_owner
        with conn() as db:
            owner_disable_row = db.execute(
                "SELECT status,revoked_at,revoke_reason FROM agent_collaboration_grants WHERE id=?",
                (owner_disable_grant["id"],),
            ).fetchone()
            owner_disable_agent_row = db.execute(
                "SELECT status FROM agents WHERE id=?",
                (owner_disable_agent["agent"]["id"],),
            ).fetchone()
            owner_disable_events = db.execute(
                "SELECT COUNT(*) n FROM events WHERE event_type='agent.collaboration_grant.revoked' "
                "AND payload LIKE ? AND payload LIKE ?",
                (f'%"grant_id": "{owner_disable_grant["id"]}"%',
                 '%Agent owner account disabled%'),
            ).fetchone()
        assert owner_disable_row["status"] == "REVOKED", owner_disable_row
        assert owner_disable_row["revoked_at"] is not None, owner_disable_row
        assert owner_disable_row["revoke_reason"] == "Agent owner account disabled", owner_disable_row
        assert owner_disable_agent_row["status"] == "DISABLED", owner_disable_agent_row
        assert owner_disable_events["n"] == 1, owner_disable_events

    print("SEC-10 PostgreSQL Grant, Token and outbox recovery regressions passed")


if __name__ == "__main__":
    main()
