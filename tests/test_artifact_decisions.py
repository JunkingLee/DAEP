"""Exercise version identity after replacement, Run provenance and ordinary project reviewer."""
import json

from tests.api_support import ADMIN, client, conn, setup_project_task


def test_pending_version_queue_preserves_identity_and_fails_closed_on_legacy_run():
    pid, mid, token, tid = setup_project_task()
    hdr = {"Authorization": "Bearer " + token}
    base = f"/api/v1/projects/{pid}"
    queue = base + "/artifact-decisions"
    detail = base + f"/tasks/{tid}/artifact-decisions/"
    reviewer = client.post("/api/v1/members", headers=ADMIN, json={"name":"technical reviewer"}).json()
    assert client.post(base + "/members", headers=ADMIN,
                       json={"member_id":reviewer["id"], "role":"reviewer","work_function":"developer"}).status_code == 200
    rh = {"Authorization": "Bearer " + reviewer["token"]}
    def submit(task):
        res = client.post(f"/api/v1/tasks/{task}/artifacts", headers=hdr, json={
            "artifact_type":"test_report","uri":"https://example.invalid/proof",
            "metadata":{"test_summary":{"total":1,"passed":1,"failed":0}}})
        assert res.status_code == 200, res.text
        return res.json()["artifact_version_id"]
    old, new = submit(tid), submit(tid)
    with conn() as c:
        rid = c.execute("SELECT requirement_id FROM tasks WHERE id=?", (tid,)).fetchone()["requirement_id"]
    another = client.post("/api/v1/tasks", headers=ADMIN, json={"title":"Other work","requirement_id":rid,
                          "assignee_member_ids":[mid]}).json()["id"]
    other = submit(another)
    assert not client.get(detail + old, headers=rh).json()["can_review"]
    assert client.get(detail + other, headers=rh).status_code == 404
    first = client.get(queue+"?limit=1", headers=rh).json()
    assert first["has_more"] and first["next_offset"] == 1
    second = client.get(queue+"?limit=1&offset=1", headers=rh).json()
    assert not second["has_more"] and second["next_offset"] is None
    assert {first["items"][0]["artifact_version_id"],second["items"][0]["artifact_version_id"]} == {new, other}
    assert client.get(detail+new, headers=rh).json()["run_id"]
    # Pre-provenance historical row. Never derive the missing binding from timestamps.
    with conn() as c:
        e = c.execute("SELECT id,payload FROM events WHERE event_type='artifact.submitted' AND task_id=? "
                      "AND payload::jsonb->>'artifact_version_id'=?", (tid,new)).fetchone()
        data = json.loads(e["payload"])
        del data["workflow_run_id"]
        c.execute("UPDATE events SET payload=? WHERE id=?", (json.dumps(data),e["id"]))
    legacy = client.get(detail + new, headers=rh).json()
    assert legacy["artifact_version_id"] == new and legacy["run_id"] is None and not legacy["can_review"]
    assert [row["artifact_version_id"] for row in client.get(queue, headers=rh).json()["items"]] == [other]


def test_technical_queue_does_not_cross_tenant_even_for_platform_admin():
    pid, mid, token, tid = setup_project_task()
    tenant = client.post("/api/v1/tenants", headers=ADMIN, json={"name":"Other decision tenant"}).json()["id"]
    other = client.post("/api/v1/projects", headers=ADMIN, json={"name":"Other tenant project","tenant_id":tenant}).json()["id"]
    foreign = client.post("/api/v1/members", headers=ADMIN, json={"name":"Different tenant","tenant_id":tenant}).json()
    fh = {"Authorization":"Bearer "+foreign["token"]}
    assert client.get(f"/api/v1/projects/{pid}/artifact-decisions", headers=fh).status_code == 403
    assert client.get(f"/api/v1/projects/{other}/artifact-decisions", headers=ADMIN).status_code == 403
    assert client.get(f"/api/v1/projects/{other}/tasks/{tid}/artifact-decisions/unrelated", headers=ADMIN).status_code == 403
    assert client.get(f"/api/v1/projects/{pid}/artifact-decisions", headers=ADMIN).headers["cache-control"] == "private, no-store"
