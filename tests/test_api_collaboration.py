import json
from app.core.database.connection import conn
from tests.api_support import ADMIN, client, setup_project_task, bind_agent_to_task_project


def test_task_collaboration_session_owner_grant_and_agent_acceptance_lifecycle():
    pid, member_id, token, task_id = setup_project_task()
    headers = {"Authorization": "Bearer " + token}

    session_response = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers
    )
    assert session_response.status_code == 200, session_response.text
    session = session_response.json()
    assert session["status"] == "OPEN"
    assert session["responsible_member_id"] == member_id

    repeated = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == session["id"]

    created = client.post(
        "/api/v1/agents", headers=headers,
        json={"name": "Collaboration Owner Agent"},
    )
    assert created.status_code == 200, created.text
    agent = created.json()["agent"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}

    bind_agent_to_task_project(agent["id"], task_id)

    execution_grant = client.post(
        f"/api/v1/tasks/{task_id}/agent-grants", headers=headers,
        json={"agent_id": agent["id"], "requested_scope": ["task.read"]},
    )
    assert execution_grant.status_code == 200, execution_grant.text

    paused = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "PAUSED"},
    )
    assert paused.status_code == 200, paused.text
    blocked = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=headers,
        json={"agent_id": agent["id"]},
    )
    assert blocked.status_code == 409, blocked.text

    reopened = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "OPEN", "title": "Task collaboration"},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["title"] == "Task collaboration"

    collaboration_grant = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=headers,
        json={
            "agent_id": agent["id"],
            "scopes": ["session.read", "session.message.send"],
            "resource_scope": {"resource_ids": ["artifact-1"]},
            "expires_in_days": 7,
        },
    )
    assert collaboration_grant.status_code == 200, collaboration_grant.text
    grant = collaboration_grant.json()
    assert grant["owner_member_id"] == member_id
    assert grant["resource_scope"] == {"resource_ids": ["artifact-1"]}

    inbox = client.get("/api/v1/agents/me/collaboration-grants", headers=agent_headers)
    assert inbox.status_code == 200, inbox.text
    assert [item["grant_id"] for item in inbox.json()["items"]] == [grant["id"]]

    accepted = client.post(
        f"/api/v1/collaboration-grants/{grant['id']}/accept", headers=agent_headers
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "ACCEPTED"

    agent_session_write = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=agent_headers,
        json={"status": "CLOSED"},
    )
    assert agent_session_write.status_code == 403, agent_session_write.text

    revoked = client.request(
        "DELETE", f"/api/v1/collaboration-grants/{grant['id']}",
        headers=headers, json={"reason": "Owner ended collaboration"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "REVOKED"

    closed = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "CLOSED"},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["closed_at"]
    cannot_reopen = client.patch(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=headers,
        json={"status": "OPEN"},
    )
    assert cannot_reopen.status_code == 409, cannot_reopen.text

    cannot_join_closed = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=headers,
        json={"agent_id": agent["id"]},
    )
    assert cannot_join_closed.status_code == 409, cannot_join_closed.text

    # Closing the collaboration Session must not revoke the independent execution Grant.
    grants = client.get(f"/api/v1/tasks/{task_id}/agent-grants", headers=headers)
    assert grants.status_code == 200, grants.text
    execution = next(item for item in grants.json()["items"]
                     if item["id"] == execution_grant.json()["id"])
    assert execution["status"] == "AUTHORIZED"

    with conn() as c:
        sessions = c.execute(
            "SELECT COUNT(*) AS n FROM agent_collaboration_sessions WHERE task_id=?",
            (task_id,),
        ).fetchone()
        audit = c.execute(
            """SELECT COUNT(*) AS n FROM events
               WHERE task_id=? AND event_type LIKE 'agent.collaboration_%'""",
            (task_id,),
        ).fetchone()
    assert sessions["n"] == 1
    assert audit["n"] >= 3



def test_collaboration_grant_owner_revoke_invalidates_all_agent_access_and_is_audited():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN, json={"name": "Different Grant Owner"})
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}
    created = client.post("/api/v1/agents", headers=owner_headers, json={"name": "Revocation Lifecycle Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers, json={
        "agent_id": agent_id, "scopes": ["session.read", "session.message.send", "session.proposal.create"],
        "resource_scope": {"resource_ids": ["artifact-1"]}, "expires_in_days": 12})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept", headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    listed = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers)
    assert listed.status_code == 200, listed.text
    item = next(x for x in listed.json()["items"] if x["id"] == grant_id)
    assert item["effective_status"] == "ACCEPTED" and item["owner_member_id"] == owner_id
    assert set(item["scopes"]) == {"session.read", "session.message.send", "session.proposal.create"}
    assert item["resource_scope"] == {"resource_ids": ["artifact-1"]} and item["expires_at"]
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages", headers=agent_headers,
        json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "before revoke"}).status_code == 200
    denied = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}", headers=other_headers, json={"reason": "not my Agent"})
    assert denied.status_code == 403, denied.text
    revoked = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}", headers=owner_headers, json={"reason": "Owner withdrew authorization"})
    assert revoked.status_code == 200 and revoked.json()["status"] == "REVOKED", revoked.text
    assert revoked.json()["revoked_by_member_id"] == owner_id
    assert client.get(f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}", headers=agent_headers).status_code == 403
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages", headers=agent_headers,
        json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "after revoke"}).status_code == 403
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals", headers=agent_headers,
        json={"grant_id": grant_id, "proposal_type": "HELP_REQUEST", "payload": {"summary": "after revoke"}}).status_code == 403
    assert client.delete(f"/api/v1/collaboration-grants/{grant_id}", headers=owner_headers).status_code == 409
    after = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers).json()
    revoked_item = next(x for x in after["items"] if x["id"] == grant_id)
    assert revoked_item["effective_status"] == "REVOKED" and revoked_item["revoked_at"]
    with conn() as db:
        events = db.execute("SELECT event_type,payload FROM events WHERE event_type=?", ("agent.collaboration_grant.revoked",)).fetchall()
    assert any(json.loads(payload).get("grant_id") == grant_id and
        json.loads(payload).get("reason") == "Owner withdrew authorization" for _, payload in events)

def test_collaboration_grant_expiry_materializes_and_owner_inbox_isolated_from_task_roster():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    observer = client.post("/api/v1/members", headers=ADMIN, json={"name": "Task Observer"})
    assert observer.status_code == 200, observer.text
    observer_id, observer_token = observer.json()["id"], observer.json()["token"]
    observer_headers = {"Authorization": "Bearer " + observer_token}
    added = client.post(f"/api/v1/projects/{pid}/members", headers=ADMIN,
        json={"member_id": observer_id, "role": "member"})
    assert added.status_code == 200, added.text
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Owner Inbox Agent"})
    assert created.status_code == 200, created.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": created.json()["agent"]["id"],
        "scopes": ["session.read"], "expires_in_days": 30})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]

    owner_list = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants",
                            headers=owner_headers)
    assert owner_list.status_code == 200, owner_list.text
    assert owner_list.json()["visibility"] == "TASK_WIDE"
    assert any(x["id"] == grant_id for x in owner_list.json()["items"])

    observer_list = client.get(f"/api/v1/tasks/{task_id}/collaboration-grants",
                               headers=observer_headers)
    assert observer_list.status_code == 200, observer_list.text
    assert observer_list.json()["visibility"] == "OWNER_ONLY"
    assert observer_list.json()["items"] == []

    inbox = client.get("/api/v1/members/me/collaboration-grants", headers=owner_headers)
    assert inbox.status_code == 200, inbox.text
    inbox_item = next(x for x in inbox.json()["items"] if x["grant_id"] == grant_id)
    assert inbox_item["agent_name"] == "Owner Inbox Agent"
    assert inbox_item["effective_status"] == "AUTHORIZED"
    assert inbox_item["task_title"] == "Implement API"
    assert client.get("/api/v1/members/me/collaboration-grants",
                      headers=observer_headers).json()["items"] == []

    expired_created_at = "1999-12-31T23:59:59+00:00"
    expired_at = "2000-01-01T00:00:00+00:00"
    with conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  (expired_created_at, expired_at, grant_id))
    expired_inbox = client.get("/api/v1/members/me/collaboration-grants",
                               headers=owner_headers)
    assert expired_inbox.status_code == 200, expired_inbox.text
    expired_item = next(x for x in expired_inbox.json()["items"] if x["grant_id"] == grant_id)
    assert expired_item["effective_status"] == "EXPIRED"
    with conn() as c:
        stored = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                           (grant_id,)).fetchone()
        audit = c.execute("SELECT payload FROM events WHERE event_type=?",
                          ("agent.collaboration_grant.expired",)).fetchall()
    assert stored["status"] == "EXPIRED"
    assert any(json.loads(row["payload"]).get("grant_id") == grant_id for row in audit)


def test_collaboration_grant_renewal_reauthorization_and_owner_audit_filters():
    pid, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN, json={"name": "Other Grant Owner"})
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Renewable Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    created_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id, "scopes": ["session.read"],
        "resource_scope": {"resource_ids": ["artifact-1"]}, "expires_in_days": 5})
    assert created_grant.status_code == 200, created_grant.text
    grant_id = created_grant.json()["id"]

    denied = client.post(f"/api/v1/collaboration-grants/{grant_id}/renew",
        headers=other_headers, json={"expires_in_days": 45})
    assert denied.status_code == 403, denied.text
    renewed = client.post(f"/api/v1/collaboration-grants/{grant_id}/renew",
        headers=owner_headers, json={"expires_in_days": 45})
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["id"] == grant_id
    assert renewed.json()["status"] == "AUTHORIZED"
    assert renewed.json()["expires_at"] > renewed.json()["previous_expires_at"]

    audit = client.get("/api/v1/members/me/collaboration-grant-audit",
        headers=owner_headers, params={"agent_id": agent_id, "task_id": task_id,
        "status": "RENEWED", "limit": 20})
    assert audit.status_code == 200, audit.text
    assert len(audit.json()["items"]) == 1
    assert audit.json()["items"][0]["payload"]["grant_id"] == grant_id
    assert audit.json()["items"][0]["event_type"] == "agent.collaboration_grant.renewed"
    assert client.get("/api/v1/members/me/collaboration-grant-audit",
        headers=other_headers, params={"owner_member_id": owner_id}).status_code == 403
    assert client.get("/api/v1/members/me/collaboration-grant-audit",
        headers=owner_headers, params={"status": "UNKNOWN"}).status_code == 422

    revoked = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}",
        headers=owner_headers, json={"reason": "renewal lifecycle test"})
    assert revoked.status_code == 200, revoked.text
    cannot_restore = client.post(f"/api/v1/collaboration-grants/{grant_id}/renew",
        headers=owner_headers, json={"expires_in_days": 30})
    assert cannot_restore.status_code == 409, cannot_restore.text

    replacement = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id, "scopes": ["session.read"],
        "resource_scope": {"resource_ids": ["artifact-1"]}, "expires_in_days": 30})
    assert replacement.status_code == 200, replacement.text
    assert replacement.json()["id"] != grant_id
    with conn() as c:
        old = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (grant_id,)).fetchone()
        new = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (replacement.json()["id"],)).fetchone()
    assert old["status"] == "REVOKED"
    assert new["status"] == "AUTHORIZED"

    expiring_agent = client.post("/api/v1/agents", headers=owner_headers,
                                 json={"name": "Expiring Collaboration Agent"})
    assert expiring_agent.status_code == 200, expiring_agent.text
    expiring_id = expiring_agent.json()["agent"]["id"]
    expiring_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": expiring_id, "scopes": ["session.read"],
        "expires_in_days": 10})
    assert expiring_grant.status_code == 200, expiring_grant.text
    expiring_grant_id = expiring_grant.json()["id"]
    with conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-12-31T00:00:00+00:00", "2000-01-01T00:00:00+00:00", expiring_grant_id))
    expired_renewal = client.post(f"/api/v1/collaboration-grants/{expiring_grant_id}/renew",
        headers=owner_headers, json={"expires_in_days": 30})
    assert expired_renewal.status_code == 200, expired_renewal.text
    assert expired_renewal.json()["status"] == "EXPIRED"
    expired_replacement = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": expiring_id, "scopes": ["session.read"],
        "expires_in_days": 30})
    assert expired_replacement.status_code == 200, expired_replacement.text
    assert expired_replacement.json()["id"] != expiring_grant_id
    with conn() as c:
        expired = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                            (expiring_grant_id,)).fetchone()
    assert expired["status"] == "EXPIRED"


def test_collaboration_session_pause_close_history_and_owner_boundaries():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN,
                        json={"name": "Non Responsible Collaborator"})
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}

    agent = client.post("/api/v1/agents", headers=owner_headers,
                        json={"name": "Session Lifecycle Agent"})
    assert agent.status_code == 200, agent.text
    agent_id = agent.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + agent.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read", "session.message.send", "session.proposal.create"]})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]
    assert client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                       headers=agent_headers).status_code == 200

    # Non-responsible Members cannot change Session governance or decide
    # proposals owned by a different Agent Owner.
    denied_session = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=other_headers, json={"status": "PAUSED"})
    assert denied_session.status_code in (403, 409), denied_session.text
    proposal = client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals",
        headers=agent_headers, json={"grant_id": grant_id,
        "proposal_type": "HELP_REQUEST", "payload": {"summary": "owner-only decision"}})
    assert proposal.status_code == 200, proposal.text
    denied_decision = client.post(
        f"/api/v1/collaboration-proposals/{proposal.json()['id']}/decision",
        headers=other_headers, json={"decision": "ACCEPTED"})
    assert denied_decision.status_code == 403, denied_decision.text

    agent_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "before pause"})
    assert agent_message.status_code == 200, agent_message.text
    member_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=owner_headers, json={"content": "member history"})
    assert member_message.status_code == 200, member_message.text

    paused = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "PAUSED"})
    assert paused.status_code == 200, paused.text
    history_url = f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}"
    assert client.get(history_url, headers=agent_headers).status_code == 200
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "paused send"}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals",
        headers=agent_headers, json={"grant_id": grant_id, "proposal_type": "HELP_REQUEST",
        "payload": {"summary": "paused proposal"}}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id}).status_code == 409

    resumed = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "OPEN"})
    assert resumed.status_code == 200, resumed.text
    closed = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "CLOSED"})
    assert closed.status_code == 200, closed.text
    assert closed.json()["closed_at"]
    # Closed Sessions retain readable history but reject every new collaboration write.
    history = client.get(history_url, headers=agent_headers)
    assert history.status_code == 200, history.text
    assert {item["content"] for item in history.json()["items"]} >= {"before pause", "member history"}
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "closed send"}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=owner_headers, json={"content": "closed member send"}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-proposals",
        headers=agent_headers, json={"grant_id": grant_id, "proposal_type": "HELP_REQUEST",
        "payload": {"summary": "closed proposal"}}).status_code == 409
    assert client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id}).status_code == 409
    assert client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
        headers=owner_headers, json={"status": "OPEN"}).status_code == 409

    # Session closure is independent of the Agent Task Execution Grant lifecycle.
    assert client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                      headers=owner_headers).json()["status"] == "CLOSED"



def test_agent_collaboration_messages_enforce_grants_scopes_resources_and_session_state():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Message Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers)
    assert session.status_code == 200, session.text
    grant_response = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": agent_id,
        "scopes": ["session.read", "session.message.send"],
        "resource_scope": {"resource_ids": ["artifact-1"]}})
    assert grant_response.status_code == 200, grant_response.text
    grant_id = grant_response.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept", headers=agent_headers)
    assert accepted.status_code == 200, accepted.text

    missing_resource = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "outside scope"})
    assert missing_resource.status_code == 403, missing_resource.text
    wrong_resource = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-2", "content": "outside"})
    assert wrong_resource.status_code == 403, wrong_resource.text
    agent_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-1",
        "content": "Agent progress update", "author_type": "MEMBER", "author_member_id": owner_id})
    assert agent_message.status_code == 200, agent_message.text
    assert agent_message.json()["author_type"] == "AGENT"
    assert agent_message.json()["author_member_id"] is None
    assert agent_message.json()["author_agent_id"] == agent_id
    assert agent_message.json()["agent_owner_member_id"] == owner_id
    assert agent_message.json()["collaboration_grant_id"] == grant_id

    member_message = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=owner_headers, json={"content": "Human response"})
    assert member_message.status_code == 200, member_message.text
    assert member_message.json()["author_type"] == "MEMBER"
    assert member_message.json()["author_member_id"] == owner_id
    assert member_message.json()["author_agent_id"] is None
    history_url = f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}"
    history = client.get(history_url, headers=agent_headers)
    assert history.status_code == 200, history.text
    assert len(history.json()["items"]) == 2
    assert {item["author_type"] for item in history.json()["items"]} == {"AGENT", "MEMBER"}

    paused = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
                          headers=owner_headers, json={"status": "PAUSED"})
    assert paused.status_code == 200, paused.text
    assert client.get(history_url, headers=agent_headers).status_code == 200
    blocked_send = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "blocked"})
    assert blocked_send.status_code == 409, blocked_send.text
    closed = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
                          headers=owner_headers, json={"status": "CLOSED"})
    assert closed.status_code == 200, closed.text
    assert client.get(history_url, headers=agent_headers).status_code == 200
    blocked_closed = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "resource_id": "artifact-1", "content": "closed"})
    assert blocked_closed.status_code == 409, blocked_closed.text
    revoked = client.request("DELETE", f"/api/v1/collaboration-grants/{grant_id}",
                             headers=owner_headers, json={"reason": "End message access"})
    assert revoked.status_code == 200, revoked.text
    denied = client.get(history_url, headers=agent_headers)
    assert denied.status_code == 403, denied.text

    with conn() as c:
        rows = c.execute("""SELECT author_type,author_member_id,author_agent_id,
            agent_owner_member_id,collaboration_grant_id FROM agent_collaboration_messages
            WHERE task_id=? ORDER BY created_at,id""", (task_id,)).fetchall()
        audit = c.execute("""SELECT COUNT(*) AS n FROM events WHERE task_id=?
            AND event_type='agent.collaboration_message.created'""", (task_id,)).fetchone()
    assert len(rows) == 2
    assert audit["n"] == 2
    agent_row = next(row for row in rows if row["author_type"] == "AGENT")
    assert agent_row["author_member_id"] is None
    assert agent_row["agent_owner_member_id"] == owner_id
    assert agent_row["collaboration_grant_id"] == grant_id



def test_agent_collaboration_message_send_requires_message_scope():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Read Only Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers)
    assert session.status_code == 200, session.text
    grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={"agent_id": created.json()["agent"]["id"],
        "scopes": ["session.read"]})
    assert grant.status_code == 200, grant.text
    grant_id = grant.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text
    denied = client.post(f"/api/v1/tasks/{task_id}/collaboration-messages",
        headers=agent_headers, json={"grant_id": grant_id, "content": "read-only agent"})
    assert denied.status_code == 403, denied.text

def test_agent_collaboration_grant_cannot_be_authorized_by_non_owner():
    _, owner_id, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post(
        "/api/v1/members", headers=ADMIN, json={"name": "Different Agent Owner"}
    )
    assert other.status_code == 200, other.text
    other_headers = {"Authorization": "Bearer " + other.json()["token"]}

    created = client.post(
        "/api/v1/agents", headers=owner_headers, json={"name": "Private Agent"}
    )
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]

    # A different Member cannot manage the Task Session or authorize another
    # Member's private Agent on that Task.
    session = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-session", headers=owner_headers
    )
    assert session.status_code == 200, session.text
    denied = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=other_headers,
        json={"agent_id": agent_id},
    )
    assert denied.status_code == 403, denied.text


def test_agent_collaboration_message_access_rejects_unaccepted_wrong_agent_and_expired_grants():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    first = client.post("/api/v1/agents", headers=owner_headers,
                        json={"name": "Grant-bound Collaboration Agent"})
    second = client.post("/api/v1/agents", headers=owner_headers,
                         json={"name": "Different Collaboration Agent"})
    assert first.status_code == second.status_code == 200
    agent_headers = {"Authorization": "Bearer " + first.json()["token"]}
    other_agent_headers = {"Authorization": "Bearer " + second.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant_response = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": first.json()["agent"]["id"],
              "scopes": ["session.read", "session.message.send"]})
    assert grant_response.status_code == 200, grant_response.text
    grant_id = grant_response.json()["id"]
    history_url = f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}"
    message_url = f"/api/v1/tasks/{task_id}/collaboration-messages"

    # An invitation is not usable until the addressed Agent explicitly accepts it.
    assert client.get(history_url, headers=agent_headers).status_code == 403
    assert client.post(message_url, headers=agent_headers,
                       json={"grant_id": grant_id, "content": "not accepted"}).status_code == 403

    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text

    # A different Agent cannot borrow the accepted Agent's grant identifier.
    assert client.get(history_url, headers=other_agent_headers).status_code == 404
    assert client.post(message_url, headers=other_agent_headers,
                       json={"grant_id": grant_id, "content": "wrong agent"}).status_code == 404

    # Expiration is enforced on every read and write, not only by inbox display.
    with conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", grant_id))
    assert client.get(history_url, headers=agent_headers).status_code == 403
    assert client.post(message_url, headers=agent_headers,
                       json={"grant_id": grant_id, "content": "expired"}).status_code == 403



def test_expired_collaboration_grant_accept_and_revoke_attempts_commit_expiration():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    agent = client.post("/api/v1/agents", headers=owner_headers,
                        json={"name": "Expired Grant Lifecycle Agent"})
    assert agent.status_code == 200, agent.text
    agent_headers = {"Authorization": "Bearer " + agent.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text

    # An Agent acceptance attempt against an expired invitation must commit EXPIRED
    # before returning the expected conflict response.
    accept_grant = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": agent.json()["agent"]["id"], "scopes": ["session.read"]})
    assert accept_grant.status_code == 200, accept_grant.text
    accept_id = accept_grant.json()["id"]
    with conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", accept_id))
    accepted = client.post(f"/api/v1/collaboration-grants/{accept_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 409, accepted.text
    with conn() as c:
        row = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (accept_id,)).fetchone()
        expired_events = c.execute(
            "SELECT COUNT(*) FROM events WHERE event_type='agent.collaboration_grant.expired' AND payload LIKE ?",
            (f'%{accept_id}%',)).fetchone()[0]
    assert row["status"] == "EXPIRED"
    assert expired_events == 1

    # The Owner revoke path has the same commit-before-conflict requirement.
    revoke_grant = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": agent.json()["agent"]["id"], "scopes": ["session.read"]})
    assert revoke_grant.status_code == 200, revoke_grant.text
    revoke_id = revoke_grant.json()["id"]
    with conn() as c:
        c.execute("UPDATE agent_collaboration_grants SET created_at=?,expires_at=? WHERE id=?",
                  ("1999-01-01T00:00:00+00:00", "2000-01-01T00:00:00+00:00", revoke_id))
    revoked = client.delete(f"/api/v1/collaboration-grants/{revoke_id}",
                            headers=owner_headers)
    assert revoked.status_code == 409, revoked.text
    with conn() as c:
        row = c.execute("SELECT status FROM agent_collaboration_grants WHERE id=?",
                        (revoke_id,)).fetchone()
        expired_events = c.execute(
            "SELECT COUNT(*) FROM events WHERE event_type='agent.collaboration_grant.expired' AND payload LIKE ?",
            (f'%{revoke_id}%',)).fetchone()[0]
    assert row["status"] == "EXPIRED"
    assert expired_events == 1


def test_agent_collaboration_message_access_rejects_owner_relationship_drift():
    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    other = client.post("/api/v1/members", headers=ADMIN,
                        json={"name": "Replacement Agent Owner"})
    assert other.status_code == 200, other.text
    created = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "Owner-bound Collaboration Agent"})
    assert created.status_code == 200, created.text
    agent_id = created.json()["agent"]["id"]
    agent_headers = {"Authorization": "Bearer " + created.json()["token"]}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text
    grant_response = client.post(
        f"/api/v1/tasks/{task_id}/collaboration-grants", headers=owner_headers,
        json={"agent_id": agent_id, "scopes": ["session.read"]})
    assert grant_response.status_code == 200, grant_response.text
    grant_id = grant_response.json()["id"]
    accepted = client.post(f"/api/v1/collaboration-grants/{grant_id}/accept",
                           headers=agent_headers)
    assert accepted.status_code == 200, accepted.text

    # Simulate an inconsistent ownership relationship; the API must fail closed.
    with conn() as c:
        c.execute("UPDATE agents SET owner_member_id=? WHERE id=?",
                  (other.json()["id"], agent_id))
    denied = client.get(
        f"/api/v1/tasks/{task_id}/collaboration-messages?grant_id={grant_id}",
        headers=agent_headers)
    assert denied.status_code == 403, denied.text


def test_agent_mcp_collaboration_tools_round_trip_through_rest_api(monkeypatch):
    import importlib
    import json as json_module
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    _, _, owner_token, task_id = setup_project_task()
    owner_headers = {"Authorization": "Bearer " + owner_token}
    session = client.get(f"/api/v1/tasks/{task_id}/collaboration-session",
                         headers=owner_headers)
    assert session.status_code == 200, session.text

    primary = client.post("/api/v1/agents", headers=owner_headers,
                          json={"name": "MCP Collaboration Agent"})
    readonly = client.post("/api/v1/agents", headers=owner_headers,
                           json={"name": "MCP Read Only Agent"})
    assert primary.status_code == readonly.status_code == 200
    primary_token = primary.json()["token"]
    readonly_token = readonly.json()["token"]

    primary_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={
            "agent_id": primary.json()["agent"]["id"],
            "scopes": ["session.read", "session.message.send", "session.proposal.create"],
            "resource_scope": {"resource_ids": ["artifact-1"]},
        })
    readonly_grant = client.post(f"/api/v1/tasks/{task_id}/collaboration-grants",
        headers=owner_headers, json={
            "agent_id": readonly.json()["agent"]["id"],
            "scopes": ["session.read"],
        })
    assert primary_grant.status_code == readonly_grant.status_code == 200
    primary_grant_id = primary_grant.json()["id"]
    readonly_grant_id = readonly_grant.json()["id"]

    class RestBridgeHandler(BaseHTTPRequestHandler):
        def _forward(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            payload = json_module.loads(raw) if raw else None
            headers = {}
            if self.headers.get("Authorization"):
                headers["Authorization"] = self.headers["Authorization"]
            response = client.request(self.command, self.path, headers=headers, json=payload)
            body = response.content
            self.send_response(response.status_code)
            self.send_header("Content-Type", response.headers.get("content-type", "application/json"))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._forward()

        def do_POST(self):
            self._forward()

        def log_message(self, *args):
            pass

    bridge = HTTPServer(("127.0.0.1", 0), RestBridgeHandler)
    thread = threading.Thread(target=bridge.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("DAEP_API_URL", f"http://127.0.0.1:{bridge.server_port}")
        monkeypatch.setenv("DAEP_AGENT_TOKEN", primary_token)
        monkeypatch.delenv("DAEP_MEMBER_TOKEN", raising=False)
        import daep_mcp.server as mcp_server
        mcp_server = importlib.reload(mcp_server)

        inbox = mcp_server.list_my_agent_collaboration_grants()
        assert any(item["grant_id"] == primary_grant_id for item in inbox["items"])
        accepted = mcp_server.accept_agent_collaboration_grant(primary_grant_id)
        assert accepted["status"] == "ACCEPTED"

        # Resource-scoped grants reject out-of-scope sends at the REST boundary.
        try:
            mcp_server.send_task_collaboration_message(
                task_id, primary_grant_id, "outside resource", "artifact-2")
            raise AssertionError("out-of-scope MCP message unexpectedly succeeded")
        except RuntimeError as exc:
            assert "403" in str(exc)

        sent = mcp_server.send_task_collaboration_message(
            task_id, primary_grant_id, "MCP Agent message", "artifact-1")
        assert sent["author_type"] == "AGENT"
        assert sent["author_agent_id"] == primary.json()["agent"]["id"]
        assert sent["collaboration_grant_id"] == primary_grant_id
        history = mcp_server.get_task_collaboration_messages(task_id, primary_grant_id)
        assert any(item["id"] == sent["id"] for item in history["items"])

        proposed = mcp_server.create_task_collaboration_proposal(
            task_id, primary_grant_id, "HELP_REQUEST", {"summary": "Review the test evidence"})
        assert proposed["status"] == "PENDING"
        withdrawn = mcp_server.withdraw_task_collaboration_proposal(proposed["id"])
        assert withdrawn["status"] == "WITHDRAWN"
        listed = mcp_server.list_task_collaboration_proposals(task_id, primary_grant_id)["items"]
        assert any(item["id"] == proposed["id"] and item["status"] == "WITHDRAWN" for item in listed)

        # A read-only grant can accept and read but cannot send.
        mcp_server.TOKEN = readonly_token
        accepted_readonly = mcp_server.accept_agent_collaboration_grant(readonly_grant_id)
        assert accepted_readonly["status"] == "ACCEPTED"
        readonly_history = mcp_server.get_task_collaboration_messages(task_id, readonly_grant_id)
        assert any(item["id"] == sent["id"] for item in readonly_history["items"])
        try:
            mcp_server.send_task_collaboration_message(
                task_id, readonly_grant_id, "read only cannot send")
            raise AssertionError("read-only MCP message unexpectedly succeeded")
        except RuntimeError as exc:
            assert "403" in str(exc)

        # Session state is enforced by REST on every MCP request.
        paused = client.patch(f"/api/v1/tasks/{task_id}/collaboration-session",
                              headers=owner_headers, json={"status": "PAUSED"})
        assert paused.status_code == 200, paused.text

        # Keep the read-only Agent identity for its historical read, then
        # restore the primary Agent identity before testing its send denial.
        mcp_server.TOKEN = readonly_token
        assert mcp_server.get_task_collaboration_messages(task_id, readonly_grant_id)["items"]
        mcp_server.TOKEN = primary_token
        try:
            mcp_server.send_task_collaboration_message(
                task_id, primary_grant_id, "paused session", "artifact-1")
            raise AssertionError("paused Session unexpectedly accepted a message")
        except RuntimeError as exc:
            assert "409" in str(exc)
    finally:
        bridge.shutdown()
        thread.join(timeout=2)
        bridge.server_close()


def test_agent_token_allowlist_includes_collaboration_proposal_read_create_and_withdraw_not_decide():
    from daep_mcp.server import _agent_path_allowed
    assert _agent_path_allowed('GET','/api/v1/tasks/task-1/collaboration-proposals')
    assert _agent_path_allowed('POST','/api/v1/tasks/task-1/collaboration-proposals')
    assert not _agent_path_allowed('POST','/api/v1/collaboration-proposals/p-1/decision')
    assert _agent_path_allowed('POST','/api/v1/collaboration-proposals/p-1/withdraw')
