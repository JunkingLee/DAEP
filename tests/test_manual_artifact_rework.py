"""Regressions for provenance, repeat requests and current Run ownership."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.api.artifacts.manual_rework import _utc_timestamp, verified_source_run
from tests.api_support import ADMIN, client, setup_project_task


def test_historical_source_run_requires_unambiguous_valid_timestamps():
    start = _utc_timestamp("2026-01-01T10:00:00+00:00")
    later = _utc_timestamp("2026-01-01T11:00:00Z")
    submitted, reviewed = "2026-01-01T10:01:00+00:00", "2026-01-01T10:02:00Z"
    assert verified_source_run([("first", start)], {}, {}, submitted, reviewed) == "first"
    assert verified_source_run([], {}, {}, submitted, reviewed) is None
    assert verified_source_run([("first", start), ("second", start)], {}, {}, submitted, reviewed) is None
    assert verified_source_run([("first", start)], {}, {}, start.isoformat(), reviewed) is None
    assert verified_source_run([("first", start)], {}, {}, submitted, "2026-01-01T10:03:00") is None
    assert verified_source_run([("first", start), ("second", later)], {}, {}, submitted, reviewed) is None
    assert verified_source_run([("first", start)], {"workflow_run_id": "first"}, {"workflow_run_id": "other"},
                               submitted, reviewed) is None
    assert verified_source_run([("first", start)], {"workflow_run_id": "first"}, {"workflow_run_id": "first"},
                               submitted, reviewed) == "first"


def test_rework_refuses_old_run_and_serializes_duplicate_registration():
    pid, developer_id, developer_token, _ = setup_project_task()
    developer = {"Authorization": "Bearer " + developer_token}
    base = f"/api/v1/projects/{pid}"

    def call(method, path, payload=None, *, headers=ADMIN, status=200):
        response = client.request(method, path, headers=headers, json=payload)
        assert response.status_code == status, (path, response.text)
        return response.json()

    requirement = call("POST", "/api/v1/requirements", {"project_id": pid, "title": "Rework Run provenance"})
    version = call("POST", base + "/workflow-versions", {"stages": [
        {"key": "READY", "name": "Single checkpoint", "order": 1, "node_config": {"node_type": "SYSTEM"}},
    ]})
    task = call("POST", "/api/v1/tasks", {"requirement_id": requirement["id"], "title": "Run provenance task",
        "workflow_version_id": version["id"], "assignee_member_ids": [developer_id]})
    tid = task["id"]
    task_url = f"/api/v1/tasks/{tid}"
    run = next(row for row in call("GET", base + "/workflow-runs")["items"] if row["task_id"] == tid)
    run_url = base + f"/workflow-runs/{run['id']}"
    body = {"responsible_member_id": developer_id}

    def reject_latest(label):
        artifact = call("POST", task_url + "/artifacts", {"artifact_type": "test_report",
            "uri": f"https://example.invalid/{label}", "metadata": {"test_summary": {"total": 1, "passed": 1, "failed": 0}}},
            headers=developer)
        av = "/api/v1/artifact-versions/" + artifact["artifact_version_id"]
        call("POST", av + "/review", {"decision": "REJECT", "comment": label})
        return av + "/manual-rework"

    old = reject_latest("older delivery")
    step = call("GET", run_url + "/execution-center")["workflow_run"]["current_step_instance_id"]
    call("POST", run_url + f"/steps/{step}/system-execution")
    restarted = call("POST", run_url + "/restart", {"reason": "Start a second run",
        "idempotency_key": "rework-restart-provenance"})
    assert restarted["id"] != run["id"]
    old_response = call("POST", old, body, status=409)
    assert "earlier or unverified" in old_response["detail"]
    assert call("GET", task_url + "/artifact-versions")["manual_reworks"] == []

    old_id = old.split("/")[-2]
    history = base + f"/tasks/{tid}/artifact-decisions/{old_id}"
    original = call("GET", history)
    assert original["run_id"] == run["id"] and not original["can_review"]
    current = reject_latest("current delivery")
    assert call("GET", history) == original
    current_id = current.split("/")[-2]
    assert call("GET", base + f"/tasks/{tid}/artifact-decisions/{current_id}")["run_id"] == restarted["id"]
    barrier = Barrier(2)

    def create():
        barrier.wait(timeout=10)
        return call("POST", current, body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(create) for _ in range(2)]
        a, b = [request.result(timeout=30) for request in calls]
    assert a["id"] == b["id"] and a["run_id"] == b["run_id"] == restarted["id"]
    audit = call("GET", base + "/audit")["items"]
    assert len([event for event in audit if event["event_type"] == "artifact.manual_rework.opened"
                and event["task_id"] == tid]) == 1
