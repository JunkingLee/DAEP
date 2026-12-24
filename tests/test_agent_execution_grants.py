import json
import sqlite3

from app.core.database.connection import conn
from app.core.time import now
from app.workflow.engine.transitions import record_task_review_stage
from tests.api_support import client, setup_project_task, ADMIN, bind_agent_to_task_project


def test_execution_grant_permanent_flag_validation_and_finite_expiry():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "Execution Grant Validation Agent",
        "description": "finite and permanent validation",
    })
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    bind_agent_to_task_project(agent_id, task_id)

    invalid = client.post(f"/api/v1/tasks/{task_id}/agent-grants",
                          headers=owner_headers, json={
                              "agent_id": agent_id,
                              "requested_scope": ["task.read"],
                              "permanent": "true",
                          })
    assert invalid.status_code == 422, invalid.text

    finite = client.post(f"/api/v1/tasks/{task_id}/agent-grants",
                         headers=owner_headers, json={
                             "agent_id": agent_id,
                             "requested_scope": ["task.read"],
                             "expires_in_days": 30,
                         })
    assert finite.status_code == 200, finite.text
    body = finite.json()
    assert body["permanent"] is False
    assert not body["expires_at"].startswith("9999-12-31")

    with conn() as db:
        row = db.execute(
            "SELECT expires_at,status FROM agent_task_grants WHERE id=?",
            (body["id"],),
        ).fetchone()
    assert row["status"] == "AUTHORIZED"
    assert not row["expires_at"].startswith("9999-12-31")


def test_permanent_execution_grant_ignores_expiry_days_and_remains_active():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "Permanent Grant Active Agent",
        "description": "permanent grant active-state regression",
    })
    assert created.status_code == 200, created.text
    agent = created.json()["agent"]
    agent_headers = {"Authorization": f"Bearer {created.json()['token']}"}
    bind_agent_to_task_project(agent["id"], task_id)

    grant = client.post(f"/api/v1/tasks/{task_id}/agent-grants",
                        headers=owner_headers, json={
                            "agent_id": agent["id"],
                            "requested_scope": ["task.read"],
                            "permanent": True,
                            "expires_in_days": 1,
                        })
    assert grant.status_code == 200, grant.text
    body = grant.json()
    assert body["permanent"] is True
    assert body["expires_at"].startswith("9999-12-31")

    listed = client.get(f"/api/v1/tasks/{task_id}/agent-grants",
                         headers=owner_headers)
    assert listed.status_code == 200, listed.text
    item = next(x for x in listed.json()["items"] if x["id"] == body["id"])
    assert item["status"] == "AUTHORIZED"
    assert item["permanent"] is True

    accepted = client.post(f"/api/v1/agent-grants/{body['id']}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "ACCEPTED"

    inbox = client.get("/api/v1/agents/me/grants", headers=agent_headers)
    assert inbox.status_code == 200, inbox.text
    item = next(x for x in inbox.json()["items"] if x["grant_id"] == body["id"])
    assert item["grant_status"] == "ACCEPTED"
    assert item["expires_at"].startswith("9999-12-31")

    revoked = client.request(
        "DELETE", f"/api/v1/agent-grants/{body['id']}",
        headers=owner_headers,
        json={"reason": "Permanent grant active-state regression"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "REVOKED"

def test_execution_grant_requires_current_assignee_and_member_actor():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "Execution Boundary Agent",
        "description": "authorization boundary coverage",
    })
    assert created.status_code == 200, created.text
    agent = created.json()["agent"]
    agent_headers = {"Authorization": f"Bearer {created.json()['token']}"}

    agent_actor = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=agent_headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"]},
    )
    assert agent_actor.status_code == 403, agent_actor.text

    other = client.post("/api/v1/members", headers=ADMIN, json={"name": "Other Assignee"})
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": f"Bearer {other.json()['token']}"}

    non_assignee = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=other_headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"]},
    )
    assert non_assignee.status_code == 403, non_assignee.text


def test_execution_grant_accept_rejects_expired_and_revoked_grants():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "Execution Lifecycle Agent",
        "description": "expired and revoked grant coverage",
    })
    assert created.status_code == 200, created.text
    agent = created.json()["agent"]
    agent_headers = {"Authorization": f"Bearer {created.json()['token']}"}
    bind_agent_to_task_project(agent["id"], task_id)

    expired = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=owner_headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"], "expires_in_days": 1},
    )
    assert expired.status_code == 200, expired.text
    expired_id = expired.json()["id"]

    with conn() as db:
        db.execute(
            "UPDATE agent_task_grants SET created_at=?,expires_at=? WHERE id=?",
            ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", expired_id),
        )

    expired_accept = client.post(
        f"/api/v1/agent-grants/{expired_id}/accept",
        headers=agent_headers,
    )
    assert expired_accept.status_code == 409, expired_accept.text

    revoked = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=owner_headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"], "expires_in_days": 30},
    )
    assert revoked.status_code == 200, revoked.text
    revoked_id = revoked.json()["id"]

    revoke = client.request(
        "DELETE", f"/api/v1/agent-grants/{revoked_id}",
        headers=owner_headers,
        json={"reason": "boundary test"},
    )
    assert revoke.status_code == 200, revoke.text

    revoked_accept = client.post(
        f"/api/v1/agent-grants/{revoked_id}/accept",
        headers=agent_headers,
    )
    assert revoked_accept.status_code == 409, revoked_accept.text




def test_execution_grant_is_completed_when_task_review_is_approved():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    project_id, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    reviewer = client.post("/api/v1/members", headers=ADMIN, json={"name": "Execution Grant Reviewer"})
    assert reviewer.status_code == 200, reviewer.text
    reviewer_headers = {"Authorization": f"Bearer {reviewer.json()['token']}"}
    added = client.post(f"/api/v1/projects/{project_id}/members", headers=ADMIN, json={
        "member_id": reviewer.json()["id"], "role": "reviewer"})
    assert added.status_code == 200, added.text

    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "Execution Grant Completion Agent",
        "description": "grant lifecycle completion coverage",
    })
    assert created.status_code == 200, created.text
    agent = created.json()["agent"]
    bind_agent_to_task_project(agent["id"], task_id)

    grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=owner_headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"], "permanent": True},
    )
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    with conn() as db:
        db.execute("UPDATE tasks SET status='REVIEW', progress=100 WHERE id=?", (task_id,))
        record_task_review_stage(db,project_id,task_id,reviewer.json()["id"],now(),"test fixture review request")
        row = db.execute(
            "SELECT status FROM agent_task_grants WHERE id=?", (grant_id,)
        ).fetchone()
        assert row["status"] == "AUTHORIZED"

    approved = client.post(
        f"/api/v1/tasks/{task_id}/review",
        headers=reviewer_headers,
        json={"decision": "APPROVE", "comment": "Execution grant lifecycle test"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "DONE"

    with conn() as db:
        row = db.execute(
            "SELECT status,completed_at,revoked_at FROM agent_task_grants WHERE id=?",
            (grant_id,),
        ).fetchone()
    assert row["status"] == "COMPLETED"
    assert row["completed_at"]
    assert row["revoked_at"] is None



def test_execution_grant_is_revoked_when_agent_owner_leaves_project():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    project_id, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "Project Exit Grant Agent",
        "description": "project membership removal revokes execution authorization",
    })
    assert created.status_code == 200, created.text
    agent = created.json()["agent"]
    bind_agent_to_task_project(agent["id"], task_id)

    grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=owner_headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"], "permanent": True},
    )
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    # Keep the human task assignee in place so this specifically covers the
    # Agent-owner authorization boundary rather than assignee removal.
    other = client.post("/api/v1/members", headers=ADMIN, json={"name": "Remaining Assignee"})
    assert other.status_code == 200, other.text
    other_id = other.json()["id"]
    with conn() as db:
        db.execute(
            "INSERT OR IGNORE INTO project_members(project_id,member_id,role,work_function,joined_at) VALUES(?,?,?,?,?)",
            (project_id, other_id, "owner", "developer", now()),
        )
        db.execute("INSERT OR IGNORE INTO assignments(task_id,member_id) VALUES(?,?)", (task_id, other_id))

    removed = client.delete(
        f"/api/v1/projects/{project_id}/members/{owner_id}",
        headers=ADMIN,
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["revoked_execution_grant_count"] == 1

    with conn() as db:
        row = db.execute(
            "SELECT status,revoked_at,revoked_by_member_id,revoke_reason FROM agent_task_grants WHERE id=?",
            (grant_id,),
        ).fetchone()
    assert row["status"] == "REVOKED"
    assert row["revoked_at"]
    assert row["revoked_by_member_id"]
    assert row["revoke_reason"] == "Agent Owner removed from project"


def test_execution_grant_is_revoked_when_member_is_disabled_after_agent_was_already_disabled():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "Disabled Owner Stale Grant Agent",
        "description": "disabled-owner lifecycle coverage",
    })
    assert created.status_code == 200, created.text
    agent = created.json()["agent"]
    bind_agent_to_task_project(agent["id"], task_id)

    grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=owner_headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"], "permanent": True},
    )
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    with conn() as db:
        db.execute(
            "UPDATE agents SET status='DISABLED' WHERE id=?",
            (agent["id"],),
        )

    disabled = client.post(
        f"/api/v1/members/{owner_id}/disable",
        headers=ADMIN,
    )
    assert disabled.status_code == 200, disabled.text

    with conn() as db:
        row = db.execute(
            "SELECT status,revoked_at,revoke_reason FROM agent_task_grants WHERE id=?",
            (grant_id,),
        ).fetchone()
    assert row["status"] == "REVOKED"
    assert row["revoked_at"]
    assert row["revoke_reason"] == "Agent owner account disabled"


def test_unbinding_agent_from_project_preserves_task_grants_and_revokes_assignments():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    project_id, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "Unbind Lifecycle Agent",
        "description": "project unbind invalidates grants and assignments",
    })
    assert created.status_code == 200, created.text
    agent = created.json()["agent"]

    bound = client.post(
        f"/api/v1/agents/{agent['id']}/projects",
        headers=ADMIN,
        json={"project_id": project_id},
    )
    assert bound.status_code == 200, bound.text

    grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=owner_headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"], "permanent": True},
    )
    assert grant.status_code == 200, grant.text

    assignment = client.post(
        f"/api/v1/tasks/{task_id}/agent-assignments",
        headers=ADMIN,
        json={"agent_id": agent["id"]},
    )
    assert assignment.status_code == 200, assignment.text

    unbound = client.delete(
        f"/api/v1/agents/{agent['id']}/projects/{project_id}",
        headers=ADMIN,
    )
    assert unbound.status_code == 200, unbound.text
    body = unbound.json()
    assert body["revoked_execution_grant_count"] == 0
    assert body["revoked_assignment_count"] == 1

    # A removed project binding must not permit a subsequent Agent assignment.
    reassignment = client.post(
        f"/api/v1/tasks/{task_id}/agent-assignments",
        headers=ADMIN,
        json={"agent_id": agent["id"]},
    )
    assert reassignment.status_code == 409, reassignment.text

    with conn() as db:
        grant_row = db.execute(
            "SELECT status,revoke_reason,revoked_by_member_id FROM agent_task_grants WHERE id=?",
            (grant.json()["id"],),
        ).fetchone()
        assignment_row = db.execute(
            "SELECT status FROM agent_task_assignments WHERE id=?",
            (assignment.json()["id"],),
        ).fetchone()
    assert grant_row["status"] == "AUTHORIZED"
    assert grant_row["revoke_reason"] is None
    assert grant_row["revoked_by_member_id"] is None
    assert assignment_row["status"] == "REVOKED"



def test_execution_grant_expired_revoke_commits_expiration_and_audit_event():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "Expired Revoke Commit Agent",
        "description": "SEC-10 expired grant transition persistence",
    })
    assert created.status_code == 200, created.text
    bind_agent_to_task_project(created.json()["agent"]["id"], task_id)
    grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=owner_headers,
        json={"agent_id": created.json()["agent"]["id"], "requested_scope": ["task.read"]},
    )
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    with conn() as db:
        db.execute(
            "UPDATE agent_task_grants SET created_at=?,expires_at=? WHERE id=?",
            ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", grant_id),
        )

    denied = client.request(
        "DELETE", f"/api/v1/agent-grants/{grant_id}",
        headers=owner_headers,
        json={"reason": "SEC-10 expired revoke transition"},
    )
    assert denied.status_code == 409, denied.text

    with conn() as db:
        row = db.execute(
            "SELECT status,revoked_at FROM agent_task_grants WHERE id=?", (grant_id,)
        ).fetchone()
        events = db.execute(
            "SELECT COUNT(*) FROM events WHERE event_type='agent.task_grant.expired' "
            "AND payload LIKE ?",
            (f'%"{grant_id}"%',),
        ).fetchone()[0]
    assert row["status"] == "EXPIRED"
    assert row["revoked_at"] is None
    assert events == 1


def test_agent_token_expiry_is_enforced_at_authentication_boundary():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    _, _, owner_token, _ = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "Expired Token Boundary Agent",
        "description": "SEC-10 Agent credential expiry enforcement",
    })
    assert created.status_code == 200, created.text
    agent_token = created.json()["token"]

    with conn() as db:
        db.execute(
            "UPDATE agent_tokens SET expires_at=? WHERE id=?",
            ("2000-01-01T00:00:00+00:00", created.json()["token_id"]),
        )

    denied = client.get(
        "/api/v1/mcp/context",
        headers={"Authorization": f"Bearer {agent_token}"},
    )
    assert denied.status_code == 401, denied.text


def test_active_grant_materialization_persists_expiry_audit_once():
    from app.api.agents.identity import ensure_agent_schema
    from datetime import datetime, timedelta, timezone

    ensure_agent_schema(conn)
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    def create_agent(name):
        response = client.post("/api/v1/agents", headers=owner_headers, json={
            "name": name, "description": "expiry materialization audit regression",
        })
        assert response.status_code == 200, response.text
        agent_id = response.json()["agent"]["id"]
        bind_agent_to_task_project(agent_id, task_id)
        return agent_id

    first_agent = create_agent("Expiry Materialization First Agent")
    second_agent = create_agent("Expiry Materialization Second Agent")
    first = client.post(f"/api/v1/tasks/{task_id}/agent-grants",
                        headers=owner_headers, json={
                            "agent_id": first_agent, "requested_scope": ["task.read"],
                        })
    assert first.status_code == 200, first.text
    grant_id = first.json()["id"]

    created_at = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    expired_at = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with conn() as db:
        db.execute("UPDATE agent_task_grants SET created_at=?,expires_at=? WHERE id=?",
                   (created_at, expired_at, grant_id))

    second = client.post(f"/api/v1/tasks/{task_id}/agent-grants",
                         headers=owner_headers, json={
                             "agent_id": second_agent, "requested_scope": ["task.read"],
                         })
    assert second.status_code == 200, second.text

    with conn() as db:
        row = db.execute("SELECT status,revoked_at FROM agent_task_grants WHERE id=?",
                         (grant_id,)).fetchone()
        events = db.execute(
            "SELECT COUNT(*) AS n FROM events WHERE event_type='agent.task_grant.expired' "
            "AND task_id=? AND payload LIKE ?",
            (task_id, f"%{grant_id}%"),
        ).fetchone()["n"]
    assert row["status"] == "EXPIRED"
    assert row["revoked_at"] is None
    assert events == 1


def test_agent_token_default_ttl_is_90_days_and_legacy_null_expiry_remains_valid(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.api.agents.identity import ensure_agent_schema

    monkeypatch.delenv("DAEP_AGENT_TOKEN_TTL_DAYS", raising=False)
    ensure_agent_schema(conn)
    _, _, owner_token, _ = setup_project_task()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "90 Day Token TTL Agent",
        "description": "default expiry and legacy compatibility",
    })
    assert created.status_code == 200, created.text
    created_body = created.json()
    assert created_body["expires_at"]

    with conn() as db:
        issued = db.execute(
            "SELECT created_at,expires_at,status FROM agent_tokens WHERE id=?",
            (created_body["token_id"],),
        ).fetchone()
    issued_at = datetime.fromisoformat(issued["created_at"])
    expires_at = datetime.fromisoformat(issued["expires_at"])
    assert expires_at == issued_at + timedelta(days=90)
    assert issued["status"] == "ACTIVE"

    rotated = client.post(
        f"/api/v1/agents/{created_body['agent']['id']}/tokens/rotate",
        headers=owner_headers,
    )
    assert rotated.status_code == 200, rotated.text
    rotated_body = rotated.json()
    assert rotated_body["expires_at"]
    with conn() as db:
        rotated_row = db.execute(
            "SELECT created_at,expires_at,status FROM agent_tokens WHERE id=?",
            (rotated_body["token_id"],),
        ).fetchone()
        old_row = db.execute(
            "SELECT status,revoked_at FROM agent_tokens WHERE id=?",
            (created_body["token_id"],),
        ).fetchone()
    rotated_at = datetime.fromisoformat(rotated_row["created_at"])
    rotated_expiry = datetime.fromisoformat(rotated_row["expires_at"])
    assert rotated_expiry == rotated_at + timedelta(days=90)
    assert rotated_row["status"] == "ACTIVE"
    assert old_row["status"] == "REVOKED"
    assert old_row["revoked_at"]

    # Existing installations may contain non-expiring credentials issued
    # before the 90-day policy. NULL remains an explicit legacy-compatible value.
    with conn() as db:
        db.execute(
            "UPDATE agent_tokens SET expires_at=NULL WHERE id=?",
            (rotated_body["token_id"],),
        )
    legacy_token_response = client.get(
        "/api/v1/mcp/context",
        headers={"Authorization": f"Bearer {rotated_body['token']}"},
    )
    assert legacy_token_response.status_code == 200, legacy_token_response.text


def test_agent_token_ttl_can_be_overridden_by_positive_day_count(monkeypatch):
    from datetime import datetime, timedelta
    from app.api.agents.identity import ensure_agent_schema

    monkeypatch.setenv("DAEP_AGENT_TOKEN_TTL_DAYS", "30")
    ensure_agent_schema(conn)
    _, _, owner_token, _ = setup_project_task()
    created = client.post("/api/v1/agents",
                          headers={"Authorization": f"Bearer {owner_token}"},
                          json={"name": "Configurable Token TTL Agent"})
    assert created.status_code == 200, created.text
    with conn() as db:
        row = db.execute(
            "SELECT created_at,expires_at FROM agent_tokens WHERE id=?",
            (created.json()["token_id"],),
        ).fetchone()
    assert datetime.fromisoformat(row["expires_at"]) == (
        datetime.fromisoformat(row["created_at"]) + timedelta(days=30)
    )



def test_cross_function_agent_owner_and_task_assignee_can_share_grant_responsibilities():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    project_id, developer_id, developer_token, task_id = setup_project_task()
    developer_headers = {"Authorization": f"Bearer {developer_token}"}

    analyst = client.post("/api/v1/members", headers=ADMIN, json={"name": "Business Analyst"})
    assert analyst.status_code == 200, analyst.text
    analyst_headers = {"Authorization": f"Bearer {analyst.json()['token']}"}
    created = client.post("/api/v1/agents", headers=analyst_headers, json={
        "name": "Business Analyst Agent",
        "description": "Owned by the BA, authorized by the task assignee",
    })
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]

    bound = client.post(
        f"/api/v1/agents/{agent_id}/projects",
        headers=ADMIN,
        json={"project_id": project_id, "work_function": "product"},
    )
    assert bound.status_code == 200, bound.text
    assert bound.json()["status"] == "ACTIVE"

    discovered = client.get(
        f"/api/v1/projects/{project_id}/bound-agent-identities",
        headers=developer_headers,
    )
    assert discovered.status_code == 200, discovered.text
    assert any(item["id"] == agent_id for item in discovered.json()["items"])

    grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=developer_headers,
        json={
            "agent_id": agent_id,
            "requested_scope": ["task.read", "task.artifact.submit"],
            "expires_in_days": 7,
        },
    )
    assert grant.status_code == 200, grant.text
    body = grant.json()
    assert body["owner_member_id"] == analyst.json()["id"]
    assert body["human_assignee_member_id"] == developer_id
    assert body["authorized_by_member_id"] == developer_id
    assert body["scope"] == ["task.artifact.submit", "task.read"]

    agent_headers = {"Authorization": f"Bearer {created.json()['token']}"}
    accepted = client.post(
        f"/api/v1/agent-grants/{body['id']}/accept",
        headers=agent_headers,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "ACCEPTED"
    agent_task_read = client.get(f"/api/v1/tasks/{task_id}", headers=agent_headers)
    assert agent_task_read.status_code == 200, agent_task_read.text

    with conn() as db:
        row = db.execute(
            "SELECT owner_member_id,human_assignee_member_id,authorized_by_member_id "
            "FROM agent_task_grants WHERE id=?",
            (body["id"],),
        ).fetchone()
    assert row["owner_member_id"] == analyst.json()["id"]
    assert row["human_assignee_member_id"] == developer_id
    assert row["authorized_by_member_id"] == developer_id

    assignee_view = client.get(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=developer_headers,
    )
    assert assignee_view.status_code == 200, assignee_view.text
    assert any(item["id"] == body["id"] for item in assignee_view.json()["items"])

    owner_view = client.get("/api/v1/agent-grants/me", headers=analyst_headers)
    assert owner_view.status_code == 200, owner_view.text
    assert any(item["id"] == body["id"] for item in owner_view.json()["items"])

    issuer_view = client.get("/api/v1/agent-grants/me/issued", headers=developer_headers)
    assert issuer_view.status_code == 200, issuer_view.text
    issuer_item = next(item for item in issuer_view.json()["items"] if item["id"] == body["id"])
    assert issuer_item["authorized_by_member_id"] == developer_id
    assert issuer_item["human_assignee_member_id"] == developer_id
    assert issuer_item["owner_member_id"] == analyst.json()["id"]
    assert issuer_item["owner_name"] == "Business Analyst"
    assert issuer_item["task_title"]

    analyst_issuer_view = client.get("/api/v1/agent-grants/me/issued", headers=analyst_headers)
    assert analyst_issuer_view.status_code == 200, analyst_issuer_view.text
    assert all(item["id"] != body["id"] for item in analyst_issuer_view.json()["items"])

    # The Agent owner retains the lifecycle/security right to revoke a grant
    # even though another human member issued the task-specific authorization.
    revoked = client.request(
        "DELETE",
        f"/api/v1/agent-grants/{body['id']}",
        headers=analyst_headers,
        json={"reason": "Agent owner security revocation"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "REVOKED"


def test_execution_grant_rejects_agent_without_active_project_binding():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    _, _, developer_token, task_id = setup_project_task()
    developer_headers = {"Authorization": f"Bearer {developer_token}"}
    created = client.post("/api/v1/agents", headers=developer_headers, json={
        "name": "Unbound Agent",
        "description": "Must not receive task grants without active project binding",
    })
    assert created.status_code == 200, created.text

    denied = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=developer_headers,
        json={"agent_id": created.json()["agent"]["id"], "requested_scope": ["task.read"]},
    )
    assert denied.status_code == 409, denied.text
    assert "active binding" in denied.json()["detail"].lower()



def test_execution_grant_is_revoked_when_task_assignee_account_is_disabled():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    project_id, developer_id, developer_token, task_id = setup_project_task()
    developer_headers = {"Authorization": f"Bearer {developer_token}"}

    analyst = client.post("/api/v1/members", headers=ADMIN, json={"name": "Grant Owner Analyst"})
    assert analyst.status_code == 200, analyst.text
    analyst_headers = {"Authorization": f"Bearer {analyst.json()['token']}"}
    created = client.post("/api/v1/agents", headers=analyst_headers, json={
        "name": "Assignee Disable Lifecycle Agent",
        "description": "A disabled task authorizer must invalidate its grants",
    })
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    bound = client.post(
        f"/api/v1/agents/{agent_id}/projects",
        headers=ADMIN,
        json={"project_id": project_id, "work_function": "product"},
    )
    assert bound.status_code == 200, bound.text

    grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=developer_headers,
        json={"agent_id": agent_id, "requested_scope": ["task.read"], "permanent": True},
    )
    assert grant.status_code == 200, grant.text

    disabled = client.post(f"/api/v1/members/{developer_id}/disable", headers=ADMIN)
    assert disabled.status_code == 200, disabled.text

    with conn() as db:
        row = db.execute(
            "SELECT status,revoke_reason,revoked_by_member_id FROM agent_task_grants WHERE id=?",
            (grant.json()["id"],),
        ).fetchone()
    assert row["status"] == "REVOKED"
    assert row["revoke_reason"] == "Task assignee account disabled"
    assert row["revoked_by_member_id"]


def test_agent_owner_can_review_own_artifacts_and_task_as_project_member():
    from app.api.agents.identity import ensure_agent_schema

    ensure_agent_schema(conn)
    project_id, developer_id, developer_token, task_id = setup_project_task()
    developer_headers = {"Authorization": f"Bearer {developer_token}"}

    owner = client.post("/api/v1/members", headers=ADMIN, json={
        "name": "BA Agent Owner",
    })
    assert owner.status_code == 200, owner.text
    owner_body = owner.json()
    owner_headers = {"Authorization": f"Bearer {owner_body['token']}"}
    joined = client.post(
        f"/api/v1/projects/{project_id}/members",
        headers=ADMIN,
        json={"member_id": owner_body["id"], "role": "member"},
    )
    assert joined.status_code == 200, joined.text

    created = client.post("/api/v1/agents", headers=owner_headers, json={
        "name": "BA Owned Review Agent",
        "description": "The owner is responsible for this Agent's output",
    })
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": f"Bearer {created.json()['token']}"}
    bind_agent_to_task_project(agent_id, task_id)

    grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants",
        headers=developer_headers,
        json={"agent_id": agent_id, "requested_scope": ["task.read", "task.artifact.submit"]},
    )
    assert grant.status_code == 200, grant.text
    accepted = client.post(
        f"/api/v1/agent-grants/{grant.json()['id']}/accept",
        headers=agent_headers,
    )
    assert accepted.status_code == 200, accepted.text

    submitted = client.post(
        f"/api/v1/tasks/{task_id}/artifacts",
        headers=agent_headers,
        json={
            "artifact_type": "ANALYSIS_REPORT",
            "uri": "https://example.invalid/ba-analysis.md",
            "metadata": {"title": "BA analysis"},
        },
    )
    assert submitted.status_code == 200, submitted.text
    version_id = submitted.json()["artifact_version_id"]

    # A different Agent owner who is only a project member must not inherit
    # review rights for this Agent's artifact.
    other = client.post("/api/v1/members", headers=ADMIN, json={
        "name": "Unrelated Agent Owner",
    })
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": f"Bearer {other.json()['token']}"}
    other_joined = client.post(
        f"/api/v1/projects/{project_id}/members",
        headers=ADMIN,
        json={"member_id": other.json()["id"], "role": "member"},
    )
    assert other_joined.status_code == 200, other_joined.text
    denied = client.post(
        f"/api/v1/artifact-versions/{version_id}/review",
        headers=other_headers,
        json={"decision": "APPROVE", "comment": "Should not be authorized"},
    )
    assert denied.status_code == 403, denied.text

    queue = f"/api/v1/projects/{project_id}/artifact-decisions"
    route = f"/api/v1/projects/{project_id}/tasks/{task_id}/artifact-decisions/{version_id}"
    with conn() as db:
        before = db.execute("SELECT count(*) AS n FROM events WHERE task_id=?", (task_id,)).fetchone()["n"]
    item = client.get(route, headers=owner_headers).json()
    assert item["artifact_version_id"] == version_id and item["can_review"]
    assert client.get(queue, headers=owner_headers).json()["items"] == [item]
    assert client.get(queue, headers=other_headers).json()["items"] == []
    assert client.get(route, headers=other_headers).status_code == 403
    assert client.get(queue, headers=agent_headers).status_code == 403
    assert client.get(route, headers=agent_headers).status_code == 403
    with conn() as db:
        assert db.execute("SELECT count(*) AS n FROM events WHERE task_id=?", (task_id,)).fetchone()["n"] == before
    other_project = client.post("/api/v1/projects", headers=ADMIN, json={"name":"Other decision project"}).json()["id"]
    assert client.get(route.replace(project_id, other_project), headers=ADMIN).status_code == 404
    artifact_review = client.post(
        f"/api/v1/artifact-versions/{version_id}/review",
        headers=owner_headers,
        json={"decision": "APPROVE", "comment": "Reviewed by Agent owner"},
    )
    assert artifact_review.status_code == 200, artifact_review.text
    assert artifact_review.json()["authorization_source"] == "AGENT_OWNER"

    assert client.get(queue, headers=owner_headers).json()["items"] == []
    done = client.get(route, headers=owner_headers).json()
    assert done["review_status"] == "APPROVED" and not done["can_review"] and done["reviewed_at"]
    with conn() as db:
        rid = db.execute("SELECT requirement_id FROM tasks WHERE id=?", (task_id,)).fetchone()["requirement_id"]
    assert client.post(f"/api/v1/requirements/{rid}/acceptance", headers=owner_headers,
                       json={"decision":"APPROVE","verified_criteria":[0]}).status_code == 403
    assert done["reviewed_by_member_id"] == owner_body["id"]
    assert client.post(f"/api/v1/artifact-versions/{version_id}/review", headers=owner_headers,
                       json={"decision":"APPROVE"}).status_code == 409

    with conn() as db:
        db.execute(
            "UPDATE tasks SET status='REVIEW',progress=100 WHERE id=?",
            (task_id,),
        )
        project = db.execute("SELECT tenant_id FROM projects WHERE id=?", (project_id,)).fetchone()
        db.execute(
            """UPDATE workflow_runs SET status='ACTIVE',current_stage_key='REVIEW',
               workflow_snapshot_json=? WHERE tenant_id=? AND project_id=? AND task_id=?""",
            (
                json.dumps([{"key": "READY"}, {"key": "REVIEW"}]),
                project["tenant_id"], project_id, task_id,
            ),
        )
    task_review = client.post(
        f"/api/v1/tasks/{task_id}/review",
        headers=owner_headers,
        json={"decision": "REJECT", "comment": "Owner can perform task acceptance review"},
    )
    assert task_review.status_code == 200, task_review.text
    assert task_review.json()["authorization_source"] == "AGENT_OWNER"
