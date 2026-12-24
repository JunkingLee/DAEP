"""Requirement intake queue integrates with, but never replaces, human review."""
from uuid import uuid4

from tests.api_support import ADMIN, client


def test_requirement_intake_claim_release_retry_review_and_conversion():
    slug = uuid4().hex[:8]

    def call(method, path, headers=ADMIN, body=None, status=200):
        response = client.request(method, path, headers=headers, json=body)
        assert response.status_code == status, response.text
        return response.json()

    def auth(token):
        return {"Authorization": f"Bearer {token}"}

    project = call("POST", "/api/v1/projects", body={"name": f"Intake API {slug}"})
    pid = project["id"]
    base = f"/api/v1/projects/{pid}"
    queue = base + "/requirement-intakes"
    analyses = base + "/requirement-analyses"
    person = call("POST", "/api/v1/members", body={"name": f"Intake member {slug}"})
    call("POST", base + "/members", body={"member_id": person["id"], "role": "member"})
    member = auth(person["token"])
    agent = call("POST", "/api/v1/agents", member, {"name": f"Intake agent {slug}"})
    aid, agent_headers = agent["agent"]["id"], auth(agent["token"])

    original = {"title": "Shorten reporting time", "description": "Collect once.",
                "source_reference": "https://example.invalid/source"}
    intake_headers = {**member, "Idempotency-Key": "web-" + slug}
    intake = call("POST", queue, intake_headers, original)
    iid = intake["id"]
    assert intake["status"] == "WAITING"
    assert call("POST", queue, intake_headers, original)["id"] == iid
    call("POST", queue, intake_headers, {**original, "description": "Changed."}, status=409)
    assert call("GET", base + "/requirements") == []
    call("POST", queue + f"/{iid}/assign", member, {"agent_id": aid}, status=403)
    assert call("GET", queue + "/eligible-agents")["items"] == []

    call("POST", f"/api/v1/agents/{aid}/projects", body={
        "project_id": pid, "role": "member", "work_function": "developer",
    })
    assert call("GET", queue + "/eligible-agents")["items"] == [{"id": aid, "name": agent["agent"]["name"]}]
    assert call("GET", queue + "/assigned", agent_headers)["items"] == []
    call("POST", queue + f"/{iid}/assign", body={"agent_id": aid})
    assert [row["id"] for row in call("GET", queue + "/assigned", agent_headers)["items"]] == [iid]
    claim = call("POST", queue + f"/{iid}/claim", agent_headers)
    assert claim["status"] == "IN_ANALYSIS"
    first_claim = claim["claim_token"]
    assert call("POST", queue + f"/{iid}/claim", agent_headers)["claim_token"] == first_claim
    released = call("POST", queue + f"/{iid}/release", agent_headers,
                    {"claim_token": first_claim, "reason": "Temporary input unavailable"})
    assert released["status"] == "WAITING" and not released["assigned_agent_id"]
    assert released["last_error"] == "Temporary input unavailable"
    assert call("GET", queue + "/assigned", agent_headers)["items"] == []

    call("POST", queue + f"/{iid}/assign", body={"agent_id": aid})
    next_claim = call("POST", queue + f"/{iid}/claim", agent_headers)["claim_token"]
    assert next_claim != first_claim
    payload = {"title": "Single reporting source", "description": "Publish one report per period.",
               "acceptance_criteria": ["Produces one report"], "intake_id": iid, "claim_token": next_claim}
    analyzed = call("POST", analyses, agent_headers, payload)
    assert analyzed["id"] == call("POST", analyses, agent_headers, payload)["id"]
    assert call("GET", base + "/requirements") == []
    assert call("GET", queue, member)["items"][0]["analysis_id"] == analyzed["id"]

    def review(analysis, decision, expected=200):
        return call("POST", f"{analyses}/{analysis}/review",
                    body={"decision": decision, "comment": "Reviewed"}, status=expected)

    assert not review(analyzed["id"], "CHANGES_REQUESTED")["requirement_id"]
    assert call("GET", base + "/requirements") == []
    mine = analyses + "/mine"
    assert call("GET", mine, agent_headers)["items"][0]["id"] == analyzed["id"]
    assert call("GET", mine + "?status=SUBMITTED", agent_headers)["items"] == []
    feedback = call("GET", mine + f"/{analyzed['id']}", agent_headers)
    assert feedback["status"] == "CHANGES_REQUESTED" and feedback["can_resubmit"]
    assert feedback["reviews"] == [{
        "decision": "CHANGES_REQUESTED", "comment": "Reviewed",
        "created_at": feedback["reviews"][0]["created_at"],
    }]
    assert feedback["acceptance_criteria"] == ["Produces one report"]
    assert "actor_member_id" not in feedback and "tenant_id" not in feedback
    call("GET", mine, member, status=403)

    other = call("POST", "/api/v1/agents", member, {"name": f"Other analyst {slug}"})
    other_id, other_headers = other["agent"]["id"], auth(other["token"])
    call("GET", mine, other_headers, status=403)
    call("POST", f"/api/v1/agents/{other_id}/projects", body={
        "project_id": pid, "role": "member", "work_function": "developer",
    })
    assert call("GET", mine, other_headers)["items"] == []
    call("GET", mine + f"/{analyzed['id']}", other_headers, status=404)
    revision = call("POST", analyses, agent_headers, {
        "title": "Single reporting source v2", "description": "Include scope.",
        "acceptance_criteria": ["Produces one validated report"],
        "supersedes_analysis_id": feedback["id"],
    })
    assert call("GET", queue, member)["items"][0]["analysis_id"] == revision["id"]
    assert call("GET", mine + f"/{analyzed['id']}", agent_headers)["can_resubmit"] is False
    result = review(revision["id"], "APPROVE")
    review(revision["id"], "APPROVE", 409)
    assert call("GET", queue, member)["items"][0]["requirement_id"] == result["requirement_id"]
    assert [r["id"] for r in call("GET", base + "/requirements")] == [result["requirement_id"]]
    accepted_feedback = call("GET", mine + f"/{revision['id']}", agent_headers)
    assert accepted_feedback["status"] == "CONVERTED"
    assert accepted_feedback["requirement_id"] == result["requirement_id"]
    call("DELETE", f"/api/v1/agents/{aid}/projects/{pid}")
    call("GET", mine + f"/{revision['id']}", agent_headers, status=403)

    direct = call("POST", "/api/v1/requirements", body={
        "project_id": pid, "title": "Already reviewed direct requirement", "acceptance_criteria": ["Observed"],
    })
    assert direct["status"] == "OPEN" and direct["id"] != result["requirement_id"]

    report = "/api/v1/requirements/" + result["requirement_id"] + "/acceptance-report"
    lineage = call("GET", report, member)["source_lineage"]
    assert lineage["state"] == "INTAKE_REVIEWED"
    assert lineage["intake"] == {"id": iid, "title": original["title"], "created_at": intake["created_at"]}
    assert lineage["analysis"] == {"id": revision["id"], "version": 2, "title": "Single reporting source v2",
                                    "author_type": "AGENT"}
    assert lineage["review"] == {"id": result["review_id"], "decision": "APPROVE",
                                  "reviewer_member_id": "member-admin", "decided_at": result["created_at"]}
    standalone = call("POST", analyses, member, {"title": original["title"], "description": "No intake"})
    reviewed = review(standalone["id"], "APPROVE")
    standalone_source = call("GET", "/api/v1/requirements/" + reviewed["requirement_id"] + "/acceptance-report",
                             member)["source_lineage"]
    assert standalone_source["state"] == "ANALYSIS_REVIEWED" and "intake" not in standalone_source
    assert standalone_source["analysis"]["id"] == standalone["id"]
    assert call("GET", "/api/v1/requirements/" + direct["id"] + "/acceptance-report", member)["source_lineage"] == {
        "state": "UNLINKED"}
    outsider = call("POST", "/api/v1/members", body={"name": f"outsider {slug}"})
    call("GET", report, auth(outsider["token"]), status=403)

    # Even a corrupted historical link cannot substitute a same-project decision for another requirement.
    from app.core.database.connection import conn
    with conn() as c:
        c.execute("UPDATE requirement_analysis_links SET review_id=? WHERE requirement_id=?",
                  (reviewed["review_id"],result["requirement_id"]))
    assert call("GET", report, member)["source_lineage"] == {"state": "UNKNOWN"}
