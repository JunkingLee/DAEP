"""Published execution state and closed-project startup remain independent of business delivery."""
import subprocess
import sys
from app.core.database.connection import conn
from tests.api_support import ADMIN, client


def call(method,path,body=None):
    r=client.request(method,"/api/v1"+path,headers=ADMIN,json=body)
    assert r.status_code==200,(path,r.text)
    return r.json()


def test_closed_default_project_survives_new_process_bootstrap_without_rewriting_row():
    pid=call("POST","/projects",{"name":"Frozen project restart"})["id"]
    call("POST",f"/projects/{pid}/close",{"reason":"Finished all planned work"})
    def state():
        with conn() as c:
            row=c.execute("SELECT status,tenant_id,xmin::text AS stamp FROM projects WHERE id=?",(pid,)).fetchone()
            return dict(row)
    before=state()
    subprocess.run([sys.executable,"-c","import app.main; app.main.bootstrap()"],check=True,timeout=45)
    assert state()==before and before["status"]=="CLOSED"


def test_published_single_done_node_restart_starts_ready_task_without_rewriting_stage():
    pid=call("POST","/projects",{"name":"Run restart boundary"})["id"]
    base=f"/projects/{pid}"
    req=call("POST","/requirements",{"project_id":pid,"title":"Restart","acceptance_criteria":["Review report"]})
    ver=call("POST",base+"/workflow-versions",{"stages":[{"key":"DONE","name":"End","order":1,
        "node_config":{"node_type":"MANUAL","actor_member_ids":["member-admin"]}}]})
    task=call("POST","/tasks",{"title":"One stage","requirement_id":req["id"],"workflow_version_id":ver["id"]})
    tid=task["id"]
    old=next(r for r in call("GET",base+"/workflow-runs")["items"] if r["task_id"]==tid)
    path=base+"/workflow-runs/"+old["id"]
    step=call("GET",path+"/execution-center")["workflow_run"]["current_step_instance_id"]
    human=call("POST",path+f"/steps/{step}/human-execution",{"actor_member_id":"member-admin","idempotency_key":step})["human_execution"]
    call("POST",path+f"/human-executions/{human['id']}/complete")
    child=call("POST",path+"/restart",{"reason":"New execution evidence is required","idempotency_key":"new-attempt"})
    assert child["current_stage_key"]=="DONE" and child["status"]=="ACTIVE"
    result=call("GET",f"/tasks/{tid}")
    assert (result["status"],result["progress"])==("READY",0)
    assert call("GET",path)["status"]=="COMPLETED"
