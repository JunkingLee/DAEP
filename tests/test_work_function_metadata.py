"""Work function is identity metadata; real project roles and grants remain authoritative."""
import json
from uuid import uuid4

import pytest
from fastapi import HTTPException
from app.workflow.engine.governance import enforce_project_gate

from tests.api_support import ADMIN, bind_agent_to_task_project, client, conn, setup_project_task


def call(method, path, headers=ADMIN, body=None, status=200):
    response=client.request(method,path,headers=headers,json=body)
    assert response.status_code==status,(path,response.text)
    return response.json()


def test_analysis_submit_and_review_role_independent_of_duty():
    slug=uuid4().hex[:8]
    pid=call("POST","/api/v1/projects",body={"name":"Role-only analysis "+slug})["id"]
    base=f"/api/v1/projects/{pid}"
    people=[]
    for role in ("member","reviewer","manager"):
        for function in ("product","developer"):
            human=call("POST","/api/v1/members",body={"name":role+"-"+function+"-"+slug})
            call("POST",base+"/members",body={"member_id":human["id"],"role":role,"work_function":function})
            people.append((role,function,human["id"],{"Authorization":"Bearer "+human["token"]}))
    for role,function,mid,h in people:
        # All project members still have the pre-existing submission path.
        analysis=call("POST",base+"/requirement-analyses",h,
                      {"title":"Original analysis "+slug,"description":"Scope","acceptance_criteria":["Ready"]})
        result=call("POST",base+f"/requirement-analyses/{analysis['id']}/review",h,
                    {"decision":"APPROVE"},200 if role!="member" else 403)
        if role!="member":
            assert result["requirement_id"]
        else:
            actual=call("GET",base+f"/requirement-analyses/{analysis['id']}")
            assert actual["status"]=="SUBMITTED" and not actual.get("requirement_id")
        call("PATCH",base+f"/members/{mid}/function",body={"work_function":"tester"})
        another=call("POST",base+"/requirement-analyses",h,
                     {"title":"Changed duty "+slug,"description":"Scope","acceptance_criteria":["Ready"]})
        call("POST",base+f"/requirement-analyses/{another['id']}/review",h,
             {"decision":"APPROVE"},200 if role!="member" else 403)
    other=call("POST","/api/v1/projects",body={"name":"Outsider "+slug})["id"]
    call("POST",f"/api/v1/projects/{other}/requirement-analyses",people[-1][-1],
         {"title":"Forbidden","description":"Scope"},403)


def test_duty_changes_preserve_assignments_grants_run_and_artifacts():
    pid,worker_id,token,tid=setup_project_task()
    base=f"/api/v1/projects/{pid}";task=f"/api/v1/tasks/{tid}"
    worker={"Authorization":"Bearer "+token}
    ag=call("POST","/api/v1/agents",worker,{"name":"Duty metadata test"})
    aid=ag["agent"]["id"];ah={"Authorization":"Bearer "+ag["token"]}
    bind_agent_to_task_project(aid,tid)
    grant=call("POST",task+"/agent-grants",worker,{"agent_id":aid,"requested_scope":["task.read","task.progress.report","task.artifact.submit"]})
    call("POST",f"/api/v1/agent-grants/{grant['id']}/accept",ah)
    proof=call("POST",task+"/artifacts",ah,{"artifact_type":"test_report","uri":"https://example.invalid/identity-only",
                                          "metadata":{"test_summary":{"total":1,"passed":1,"failed":0}}})
    assert proof["artifact_version_id"]

    def snapshot():
        with conn() as c:
            return {
                "task":dict(c.execute("SELECT * FROM tasks WHERE id=?",(tid,)).fetchone()),
                "assignments":[dict(r) for r in c.execute("SELECT * FROM assignments WHERE task_id=? ORDER BY member_id",(tid,)).fetchall()],
                "grants":[dict(r) for r in c.execute("SELECT * FROM agent_task_grants WHERE task_id=? ORDER BY id",(tid,)).fetchall()],
                "runs":[dict(r) for r in c.execute("SELECT * FROM workflow_runs WHERE task_id=? ORDER BY id",(tid,)).fetchall()],
                "versions":[dict(r) for r in c.execute("SELECT * FROM artifact_versions WHERE task_id=? ORDER BY id",(tid,)).fetchall()],
            }
    before=snapshot()
    # The usual PATCH and old same-role POST both only change the descriptive label.
    call("PATCH",base+f"/members/{worker_id}/function",body={"work_function":"product"})
    call("POST",base+"/members",body={"member_id":worker_id,"role":"member","work_function":"tester"})
    assert snapshot()==before
    audit=call("GET",base+"/audit")["items"]
    duty_events=[e["payload"] for e in audit if e["event_type"]=="project.member.work_function_set"
                 and e["payload"].get("member_id")==worker_id]
    assert len(duty_events)==2
    assert {(e["previous_work_function"],e["work_function"],e["project_role"]) for e in duty_events}=={
        ("other","product","member"),("product","tester","member")}
    # Exact current Agent grant remains usable. Plain member cannot create plan/approve.
    assert call("GET",task,ah)["id"]==tid
    call("POST",task+"/progress",ah,{"progress":35})
    call("POST","/api/v1/requirements",worker,{"project_id":pid,"title":"Not a manager"},403)
    rid=before["task"]["requirement_id"]
    # Agent ownership may legitimately authorize technical artifact review;
    # it must never confer independent requirement QA authority.
    call("POST",f"/api/v1/requirements/{rid}/acceptance",worker,{"decision":"REJECT"},403)
    m=call("POST","/api/v1/members",body={"name":"Manager other project"})
    foreign=call("POST","/api/v1/projects",body={"name":"Other project"})["id"]
    call("POST",f"/api/v1/projects/{foreign}/members",body={"member_id":m["id"],"role":"manager","work_function":"product"})
    mh={"Authorization":"Bearer "+m["token"]}
    call("PATCH",base+f"/members/{worker_id}/function",mh,{"work_function":"developer"},403)
    closed=call("POST","/api/v1/projects",body={"name":"Closed duty test"})["id"]
    call("POST",f"/api/v1/projects/{closed}/members",body={"member_id":worker_id,"role":"member"})
    call("POST",f"/api/v1/projects/{closed}/close",body={"reason":"Completed independent isolated project review"})
    call("PATCH",f"/api/v1/projects/{closed}/members/{worker_id}/function",body={"work_function":"product"},status=409)
    call("POST",f"/api/v1/projects/{closed}/members",body={"member_id":worker_id,"role":"member","work_function":"product"},status=409)


def test_system_gate_history_does_not_override_actual_locked_configuration():
    pid,worker_id,token,tid=setup_project_task()
    base=f"/api/v1/projects/{pid}"
    historical={"enabled":False,"required_roles":["tester"],"required_evidence":False}
    with conn() as c:
        tenant=c.execute("SELECT tenant_id FROM projects WHERE id=?",(pid,)).fetchone()["tenant_id"]
        c.execute("""INSERT INTO project_gates(project_id,gate_key,tenant_id,config,updated_by,updated_at)
            VALUES(?,?,?,?,?,?)""",(pid,"REVIEW_REQUIRED",tenant,json.dumps(historical),"member-admin","2026-01-01T00:00:00+00:00"))
    visible=call("GET",base+"/gates")["gates"]["REVIEW_REQUIRED"]
    assert visible["system_locked"] and visible["stored_legacy_config_ignored"]
    assert visible["config"]["enabled"] and visible["config"]["required_roles"]==["reviewer"] and visible["config"]["applies_to"]=="DONE"
    call("PUT",base+"/gates/REVIEW_REQUIRED",body={"enabled":False,"required_roles":["member"]},status=409)
    worker={"Authorization":"Bearer "+token}
    call("PATCH",base+f"/members/{worker_id}/function",body={"work_function":"tester"})
    reviewer=call("POST","/api/v1/members",body={"name":"Actual system gate reviewer"})
    call("POST",base+"/members",body={"member_id":reviewer["id"],"role":"reviewer","work_function":"other"})
    # Execute the actual engine policy on real DB resources, in addition to
    # the GET/locked-configuration API checks. Only project role matters.
    with conn() as c:
        with pytest.raises(HTTPException) as denied:
            enforce_project_gate(c,pid,"REVIEW_REQUIRED",worker_id,tid,"DONE")
        assert denied.value.status_code==403
        with pytest.raises(HTTPException) as missing:
            enforce_project_gate(c,pid,"REVIEW_REQUIRED",reviewer["id"],tid,"DONE")
        assert missing.value.status_code==409 and "delivery evidence" in missing.value.detail["message"]
    call("POST",f"/api/v1/tasks/{tid}/artifacts",worker,{"artifact_type":"test_report","uri":"https://example.invalid/gate-proof"})
    with conn() as c:
        enforce_project_gate(c,pid,"REVIEW_REQUIRED",reviewer["id"],tid,"DONE")
        with pytest.raises(HTTPException) as denied:
            enforce_project_gate(c,pid,"REVIEW_REQUIRED",worker_id,tid,"DONE")
        assert denied.value.status_code==403
    with conn() as c:
        assert json.loads(c.execute("SELECT config FROM project_gates WHERE project_id=? AND gate_key='REVIEW_REQUIRED'",(pid,)).fetchone()["config"])==historical
