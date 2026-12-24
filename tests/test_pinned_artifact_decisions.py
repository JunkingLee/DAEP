"""A pinned decision must never move across a real concurrent Run restart."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

from tests.api_support import ADMIN, client, conn, setup_project_task


def test_restart_winning_task_lock_rejects_old_pinned_review_without_write():
    pid, mid, token, _ = setup_project_task()
    dev = {"Authorization":"Bearer "+token}
    base = f"/api/v1/projects/{pid}"

    def post(url, data, headers=ADMIN):
        res = client.post(url, headers=headers, json=data)
        assert res.status_code == 200, res.text
        return res.json()

    req = post("/api/v1/requirements", {"project_id":pid, "title":"Pinned artifact"})
    wf = post(base+"/workflow-versions", {"stages":[{"key":"READY","name":"Ready","order":1,
                                                   "node_config":{"node_type":"SYSTEM"}}]})
    task = post("/api/v1/tasks", {"title":"Pinned task","workflow_version_id":wf["id"],
                "assignee_member_ids":[mid],"requirement_id":req["id"]})["id"]
    rv = next(r for r in client.get(base+"/workflow-runs",headers=ADMIN).json()["items"] if r["task_id"]==task)
    run = base+"/workflow-runs/"+rv["id"]
    def submit():
        return post(f"/api/v1/tasks/{task}/artifacts", {"artifact_type":"test_report","uri":"https://example.invalid/proof",
                    "metadata":{"test_summary":{"total":1,"passed":1,"failed":0}}}, dev)["artifact_version_id"]
    vid = submit()
    route = f"/api/v1/artifact-versions/{vid}/review"
    detail = base+f"/tasks/{task}/artifact-decisions/{vid}"
    decision = client.get(detail,headers=ADMIN).json()
    context = {k:decision[k] for k in ("project_id","task_id","artifact_version_id","run_id")}
    assert decision["can_review"] and context["run_id"] == rv["id"]
    for bad in [None, {}, {**context, "run_id":None}, {**context, "artifact_version_id":"wrong"}]:
        res = client.post(route, headers=ADMIN, json={"decision":"APPROVE","review_context":bad})
        assert res.status_code == 409, res.text
    step = client.get(run+"/execution-center", headers=ADMIN).json()["workflow_run"]["current_step_instance_id"]
    post(run+f"/steps/{step}/system-execution", {})
    # First queue the real restart on the Task lock; then launch the real review
    # while that restart is blocked. Confirm both PostgreSQL lock waiters.
    with ThreadPoolExecutor(max_workers=2) as pool:
        with conn() as lock:
            lock.execute("SELECT id FROM tasks WHERE id=? FOR UPDATE", (task,))
            locker = lock.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
            def wait_blocked(n):
                until = monotonic()+10
                while monotonic()<until:
                    with conn() as observe:
                        count = observe.execute("""WITH RECURSIVE queue(pid) AS (
                          SELECT ?::int UNION SELECT a.pid FROM pg_stat_activity a JOIN queue q
                          ON q.pid=ANY(pg_blocking_pids(a.pid))) SELECT count(*)-1 AS n FROM queue""", (locker,)).fetchone()["n"]
                    if count >= n:
                        return
                    sleep(.025)
                raise AssertionError(f"Did not observe {n} database lock waiters")
            restart = pool.submit(post, run+"/restart", {"reason":"New round","idempotency_key":"pinned-review-restart"})
            wait_blocked(1)
            old = pool.submit(client.post, route, headers=ADMIN, json={"decision":"APPROVE","review_context":context})
            wait_blocked(2)
        assert restart.result(timeout=15)["id"] != rv["id"]
        rejected = old.result(timeout=15)
    assert rejected.status_code == 409 and rejected.json()["detail"]["code"]=="ARTIFACT_REVIEW_CONTEXT_CHANGED"
    assert client.get(detail,headers=ADMIN).json()["review_status"] == "PENDING"
    with conn() as c:
        assert not c.execute("SELECT 1 FROM events WHERE task_id=? AND event_type='artifact.version.reviewed'",
                             (task,)).fetchone()
    # The existing unscoped non-pinned contract is unchanged.
    post(route, {"decision":"APPROVE"})
    current = submit()
    current_detail=client.get(base+f"/tasks/{task}/artifact-decisions/{current}",headers=ADMIN).json()
    post(f"/api/v1/artifact-versions/{current}/review", {"decision":"APPROVE",
         "review_context":{key:current_detail[key] for key in context}})
