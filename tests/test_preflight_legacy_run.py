"""A legacy Run is not a pending delivery of a published workflow."""
from tests.api_support import ADMIN, client, setup_project_task


def test_preflight_legacy_is_not_applicable_but_published_incomplete_blocks():
    pid, _, token, tid = setup_project_task()
    base = f"/api/v1/projects/{pid}"
    path = base + "/workflow-runs"
    def get_run(task_id):
        items = client.get(path, headers=ADMIN).json()["items"]
        return next(item for item in items if item["task_id"] == task_id)
    legacy = get_run(tid)
    assert legacy["workflow_version_id"] is None and legacy["status"] == "ACTIVE"
    target = path + "/" + legacy["id"]
    before = client.get(base + "/audit", headers=ADMIN).json()
    check = client.get(target + "/delivery-preflight", headers=ADMIN)
    assert check.status_code == 200
    assert (check.json()["assessment"], check.json()["reason"]) == ("NOT_EVALUATED", "NO_PUBLISHED_RUN")
    low = client.get(target + "/delivery-preflight", headers={"Authorization":"Bearer " + token})
    assert low.status_code == 200 and low.json()["reason"] == "REVIEWER_REQUIRED"
    assert client.post(target + "/finalize-delivery", headers=ADMIN, json={}).status_code == 409
    assert client.get(base + "/audit", headers=ADMIN).json() == before
    version = client.post(base + "/workflow-versions", headers=ADMIN, json={"stages":[{
        "key":"DONE", "name":"Manual decision", "order":1,
        "node_config":{"node_type":"MANUAL", "actor_member_ids":["member-admin"]}}]})
    assert version.status_code == 200
    task = client.post("/api/v1/tasks", headers=ADMIN, json={
        "requirement_id":legacy["requirement_id"], "title":"Published", "workflow_version_id":version.json()["id"]})
    assert task.status_code == 200
    published = get_run(task.json()["id"])
    assert published["status"] == "ACTIVE" and published["workflow_version_id"] == version.json()["id"]
    checked = client.get(path + "/" + published["id"] + "/delivery-preflight", headers=ADMIN)
    assert checked.status_code == 200
    assert (checked.json()["assessment"], checked.json()["reason"]) == ("BLOCKED", "LATEST_COMPLETED_RUN_REQUIRED")
