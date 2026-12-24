"""Pure delegation projections and explicit, serialized expiry settlement."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.core.database.connection import conn
from tests.api_support import ADMIN, client, setup_project_task


def fixture():
    pid, requester_id, token, tid = setup_project_task()
    requester = {"Authorization": "Bearer " + token}
    member = client.post("/api/v1/members", headers=ADMIN, json={"name": "Recipient"}).json()
    assert client.post(f"/api/v1/projects/{pid}/members", headers=ADMIN,
                       json={"member_id": member["id"], "role": "member"}).status_code == 200
    recipient = {"Authorization": "Bearer " + member["token"]}
    response = client.post(f"/api/v1/projects/{pid}/agents/register", headers=recipient,
                           json={"agent_name": "delegation-agent", "capabilities": ["testing"],
                                 "protocols": ["mcp"], "status": "AVAILABLE"})
    assert response.status_code == 200, response.text

    def offer(expired=True):
        response = client.post(f"/api/v1/tasks/{tid}/delegations", headers=requester,
            json={"recipient_member_id": member["id"], "agent_name": "delegation-agent",
                  "reason": "Delegation regression", "expires_in_seconds": 3600})
        assert response.status_code == 200, response.text
        did = response.json()["id"]
        if expired:
            with conn() as db:
                db.execute("UPDATE task_delegations SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (did,))
        return did
    return pid, tid, requester, recipient, offer


def snapshot(tid):
    with conn() as db:
        rows = db.execute("SELECT * FROM task_delegations WHERE task_id=? ORDER BY id",(tid,)).fetchall()
        audit = db.execute("SELECT * FROM events WHERE task_id=? ORDER BY id",(tid,)).fetchall()
        messages = db.execute("SELECT * FROM messages WHERE task_id=? ORDER BY id",(tid,)).fetchall()
        return (rows,audit,messages)


def complete(tid):
    with conn() as db:
        db.execute("UPDATE tasks SET status='DONE',progress=100 WHERE id=?",(tid,))
        db.execute("UPDATE requirements SET status='ACCEPTED' WHERE id=(SELECT requirement_id FROM tasks WHERE id=?)",(tid,))


def expired_events(tid, did):
    return [x for x in snapshot(tid)[1] if x["event_type"] == "task.delegation.expired" and
            json.loads(x["payload"]).get("delegation_id") == did]


def test_read_snapshots_exclude_overdue_and_exact_requester_only_without_writes():
    pid, tid, requester, recipient, offer = fixture()
    expired, live = offer(), offer(False)
    before = snapshot(tid)
    base = f"/api/v1/projects/{pid}"
    rows = client.get(base+"/delegation-snapshots", headers=requester)
    assert rows.status_code == 200 and rows.headers["cache-control"] == "private, no-store"
    assert {x["id"]:x["status"] for x in rows.json()["items"]} == {expired:"EXPIRED",live:"PENDING"}
    response = client.get(base+f"/tasks/{tid}/outgoing-delegations/{expired}", headers=requester)
    assert response.status_code == 200 and response.json()["status"]=="EXPIRED"
    assert response.json()["created_at"] and response.json()["task_title"]
    assert client.get(base+f"/tasks/{tid}/outgoing-delegations/{expired}", headers=recipient).status_code==404
    assert client.get(base+f"/tasks/{tid}/outgoing-delegations/{expired}", headers=ADMIN).status_code==404
    assert client.get(base+f"/tasks/no-such-task/outgoing-delegations/{expired}", headers=requester).status_code==404
    coordination=client.get(base+"/coordination", headers=requester)
    assert coordination.status_code==200 and [x["id"] for x in coordination.json()["pending_delegations"]]==[live]
    assert snapshot(tid)==before


def test_close_rolls_back_settlement_if_live_delegation_blocks_then_settles():
    pid,tid,_,recipient,offer=fixture()
    expired,live=offer(),offer(False)
    complete(tid)
    base=f"/api/v1/projects/{pid}"
    before=snapshot(tid)
    close=lambda:client.post(base+"/close",headers=ADMIN,json={"reason":"All deliverables formally completed"})
    rejected=close()
    assert rejected.status_code==409,rejected.text
    assert any(x["type"]=="pending_delegations" and x["ids"]==[live] for x in rejected.json()["detail"]["blockers"])
    assert snapshot(tid)==before
    ended=client.post(f"/api/v1/delegations/{live}/respond",headers=recipient,json={"decision":"REJECT"})
    assert ended.status_code==200,ended.text
    closed=close()
    assert closed.status_code==200,closed.text
    assert len(expired_events(tid,expired))==1
    assert next(x for x in snapshot(tid)[0] if x["id"]==expired)["status"]=="EXPIRED"


def test_mixed_legacy_get_expiry_order_and_close_are_serialized():
    pid,tid,_,_,offer=fixture()
    ids=[offer(),offer()]
    complete(tid)
    gate=Barrier(3)
    base=f"/api/v1/projects/{pid}"
    def request(method,url,body=None):
        gate.wait(timeout=10)
        return client.request(method,url,headers=ADMIN,json=body)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures=[pool.submit(request,"GET",f"/api/v1/tasks/{tid}/delegations"),
                 pool.submit(request,"GET",base+"/delegations"),
                 pool.submit(request,"POST",base+"/close",{"reason":"All deliverables formally completed"})]
        responses=[f.result(timeout=30) for f in futures]
    assert [r.status_code for r in responses]==[200,200,200],[r.text for r in responses]
    assert all(len(expired_events(tid,did))==1 for did in ids)
    assert all(x["status"]=="EXPIRED" for x in snapshot(tid)[0])
