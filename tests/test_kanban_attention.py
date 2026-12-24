"""Project scoped board advice: real system-step and delivery waiting, not Task completion."""
import json
from app.core.database.connection import conn
from tests.api_support import ADMIN, client, setup_project_task

def test_kanban_attention_projects_real_run_facts_without_writes():
    pid, mid, token, ordinary = setup_project_task()
    other, _, _, other_task = setup_project_task()
    base = f"/api/v1/projects/{pid}"
    def call(method,path,body=None,headers=ADMIN,code=200):
        result=client.request(method,path,headers=headers,json=body)
        assert result.status_code==code,result.text
        return result.json()
    req=call("POST","/api/v1/requirements",{"project_id":pid,"title":"Board evidence"})
    version=call("POST",base+"/workflow-versions",{"stages":[{"key":"DONE","name":"System checkpoint","order":1,"node_config":{"node_type":"SYSTEM"}}]})
    task=call("POST","/api/v1/tasks",{"requirement_id":req["id"],"title":"Real run","workflow_version_id":version["id"],"assignee_member_ids":[mid]})
    tid=task["id"]
    def rows():
        return {r["id"]:r for r in call("GET",base+"/tasks")}
    before=rows()
    assert other_task not in before
    assert before[tid]["kanban_attention"]=={"reason":"SYSTEM_READY","waiting_since":None,"completed_at":None}
    assert before[ordinary]["kanban_attention"]["reason"] is None
    run=next(x for x in call("GET",base+"/workflow-runs")["items"] if x["task_id"]==tid)
    path=base+"/workflow-runs/"+run["id"]
    center=call("GET",path+"/execution-center")
    step=center["workflow_run"]["current_step_instance_id"]
    call("POST",path+"/steps/"+step+"/system-execution",{})
    after=rows()
    assert after[tid]["kanban_attention"]["reason"]=="DELIVERY_WAITING"
    assert after[tid]["kanban_attention"]["waiting_since"]
    assert after[tid]["kanban_attention"]["completed_at"] is None
    assert after[tid]["status"]!="DONE"
    assert rows()==after
    call("GET",f"/api/v1/projects/{other}/tasks",headers={"Authorization":"Bearer "+token},code=403)

    evidence=call("POST",f"/api/v1/tasks/{tid}/artifacts",{"artifact_type":"test_report",
                 "uri":"https://example.invalid/kanban-delivery",
                 "metadata":{"test_summary":{"total":2,"passed":2,"failed":0}}})
    call("POST","/api/v1/artifact-versions/"+evidence["artifact_version_id"]+"/review",
         {"decision":"APPROVE","comment":"Checked"})
    delivery=call("POST",path+"/finalize-delivery",{"comment":"Signed"})
    with conn() as db:
        event=db.execute("SELECT created_at,payload FROM events WHERE id=?",(delivery["event_id"],)).fetchone()
    assert rows()[tid]["kanban_attention"]=={"reason":None,"waiting_since":None,"completed_at":event["created_at"]}
    # Isolated DB fault injection only: malformed historical reference must not become a completion fact.
    try:
        for mutation in ({"artifact_version_id":"missing"}, {"artifact_version_number":True}):
            payload={**json.loads(event["payload"]),**mutation}
            with conn() as db:
                db.execute("UPDATE events SET payload=? WHERE id=?",(json.dumps(payload),delivery["event_id"]))
            assert rows()[tid]["kanban_attention"]["completed_at"] is None
    finally:
        with conn() as db:
            db.execute("UPDATE events SET payload=? WHERE id=?",(event["payload"],delivery["event_id"]))
    call("POST",path+"/restart",{"reason":"Reopened","idempotency_key":"restart-"+run["id"]})
    assert rows()[tid]["kanban_attention"]["completed_at"] is None


def test_kanban_waiting_gate_after_completed_step_and_history():
    pid, mid, token, _ = setup_project_task()
    base = f"/api/v1/projects/{pid}"
    def call(method,path,body=None):
        result=client.request(method,path,headers=ADMIN,json=body)
        assert result.status_code==200,result.text
        return result.json()
    member=call("GET","/api/v1/me")["id"]
    req=call("POST","/api/v1/requirements",{"project_id":pid,"title":"Gate evidence"})
    version=call("POST",base+"/workflow-versions",{"stages":[
        {"key":"PREP","name":"Prepare","order":1,"next_keys":["CHECK"],"node_config":{"node_type":"MANUAL","actor_member_ids":[member]}},
        {"key":"CHECK","name":"Review","order":2,"node_config":{"node_type":"MANUAL","actor_member_ids":[member],
         "gate":{"enabled":True,"key":"SIGN","approver_member_ids":[member],"approved_next_key":"SHIP","rejected_next_key":"PREP"}}},
        {"key":"SHIP","name":"Ship","order":3,"node_config":{"node_type":"SYSTEM"}},
    ]})
    tid=call("POST","/api/v1/tasks",{"requirement_id":req["id"],"title":"Gate retry","workflow_version_id":version["id"]})["id"]
    def advice():
        return next(x["kanban_attention"] for x in call("GET",base+"/tasks") if x["id"]==tid)
    run=next(x for x in call("GET",base+"/workflow-runs")["items"] if x["task_id"]==tid)
    path=base+"/workflow-runs/"+run["id"]
    def center():
        return call("GET",path+"/execution-center")
    def complete_manual():
        step=center()["workflow_run"]["current_step_instance_id"]
        human=call("POST",path+"/steps/"+step+"/human-execution",
                   {"actor_member_id":member,"idempotency_key":step})["human_execution"]
        call("POST",path+"/human-executions/"+human["id"]+"/complete")
    opened=[]
    for decision in ("REJECTED","APPROVED"):
        complete_manual()
        complete_manual()
        gate=next(g for g in center()["gates"] if g["status"]=="WAITING")
        opened.append(gate["id"])
        assert advice()=={"reason":"GATE_WAITING","waiting_since":gate["opened_at"],"completed_at":None}
        call("POST",path+"/gates/"+gate["id"]+"/decision",
             {"decision":decision,"comment":"Checked","idempotency_key":gate["id"]})
        assert advice()["reason"]==("MANUAL_READY" if decision=="REJECTED" else "SYSTEM_READY")
        assert advice()["waiting_since"] is None
    assert opened[0]!=opened[1]
    step=center()["workflow_run"]["current_step_instance_id"]
    call("POST",path+"/steps/"+step+"/system-execution")
    assert advice()["reason"]=="DELIVERY_WAITING"
    call("POST",path+"/restart",{"reason":"New run","idempotency_key":"retry-"+run["id"]})
    assert advice()["reason"]=="MANUAL_READY"
    assert advice()["waiting_since"] is None
