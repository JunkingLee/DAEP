"""Real-browser regression for cross-functional Execution Grant views.

This test uses an isolated PostgreSQL-backed server and separate human sessions:
Agent Owner (BA), Task Assignee / Grant Issuer (developer), and the Agent token.
"""
from __future__ import annotations

import os
import re

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 to run browser acceptance tests", allow_module_level=True)

playwright_api = pytest.importorskip("playwright.sync_api")
expect = playwright_api.expect
sync_playwright = playwright_api.sync_playwright

from test_agent_management_e2e import daep_server, ADMIN_PASSWORD, ADMIN_USERNAME
from app.core.database.connection import conn


def test_cross_function_execution_grant_is_visible_in_agent_and_task_contexts(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        admin = browser.new_page()
        owner = browser.new_page()
        issuer = browser.new_page()
        try:
            admin.goto(daep_server, wait_until="networkidle")
            expect(admin.locator("#login-username")).to_be_visible()
            admin.locator("#login-username").fill(ADMIN_USERNAME)
            admin.locator("#login-password").fill(ADMIN_PASSWORD)
            admin.get_by_role("button", name="登录并进入平台").click()
            expect(admin.get_by_role("button", name="工作台", exact=True)).to_be_visible(timeout=20000)

            setup = admin.evaluate("""async () => {
                const adminToken = localStorage.getItem('daep.web.access_token');
                const call = async (path, method='GET', body, bearer=adminToken) => {
                    const headers = {'Authorization':'Bearer '+bearer};
                    if (body !== undefined) headers['Content-Type']='application/json';
                    const response = await fetch(path, {method, headers,
                        body: body === undefined ? undefined : JSON.stringify(body)});
                    const data = await response.json();
                    if (!response.ok) throw new Error(method+' '+path+' => '+response.status+' '+JSON.stringify(data));
                    return data;
                };
                const ownerMember = await call('/api/v1/members','POST',{name:'E2E Business Analyst'});
                const developer = await call('/api/v1/members','POST',{name:'E2E Developer'});
                const project = await call('/api/v1/projects','POST',{
                    name:'Cross-function Grant E2E Project',
                    description:'Isolated browser test for Agent Owner and Grant Issuer'
                });
                for (const [member, workFunction] of [[ownerMember,'product'],[developer,'developer']]) {
                    await call('/api/v1/projects/'+project.id+'/members','POST',{
                        member_id:member.id, role:'member', work_function:workFunction
                    });
                }
                const requirement = await call('/api/v1/requirements','POST',{
                    project_id:project.id, title:'Cross-function Grant E2E Requirement'
                });
                const task = await call('/api/v1/tasks','POST',{
                    requirement_id:requirement.id,
                    title:'Cross-function Grant E2E Task',
                    assignee_member_ids:[developer.id]
                });
                const agent = await call('/api/v1/agents','POST',{
                    name:'BA Owned E2E Agent',
                    description:'Owned by BA; authorized by developer'
                }, ownerMember.token);
                const binding = await call('/api/v1/agents/'+agent.agent.id+'/projects','POST',{
                    project_id:project.id, role:'member', work_function:'product'
                });
                if (binding.status !== 'PENDING' && binding.status !== 'ACTIVE') {
                    throw new Error('Unexpected binding status: '+JSON.stringify(binding));
                }
                if (binding.status === 'PENDING') {
                    await call('/api/v1/agent-project-binding-requests/'+binding.id+'/approve','POST',{
                        review_note:'Approved for isolated E2E test'
                    });
                }
                const grant = await call('/api/v1/tasks/'+task.id+'/agent-grants','POST',{
                    agent_id:agent.agent.id,
                    requested_scope:['task.read','task.progress.report'],
                    expires_in_days:7
                }, developer.token);
                const accepted = await call('/api/v1/agent-grants/'+grant.id+'/accept','POST',{},agent.token);
                if (accepted.status !== 'ACCEPTED') throw new Error('Agent did not accept grant');
                await call('/api/v1/agents','POST',{name:'Other BA Agent'},ownerMember.token);
                const version = await call('/api/v1/projects/'+project.id+'/workflow-versions','POST',{stages:[{key:'DONE',name:'Test system checkpoint',order:1,node_config:{node_type:'SYSTEM'}}]});
                const waitingTask = await call('/api/v1/tasks','POST',{requirement_id:requirement.id,title:'Direct grant task',assignee_member_ids:[developer.id],workflow_version_id:version.id});
                const expiredTask = await call('/api/v1/tasks','POST',{requirement_id:requirement.id,title:'Expired grant task',assignee_member_ids:[developer.id]});
                const expiredGrant = await call('/api/v1/tasks/'+expiredTask.id+'/agent-grants','POST',{
                    agent_id:agent.agent.id,requested_scope:['task.read'],expires_in_days:1
                },developer.token);
                return {
                    expiredGrantId:expiredGrant.id,
                    ownerToken:ownerMember.token, issuerToken:developer.token,
                    agentId:agent.agent.id, waitingTaskId:waitingTask.id,
                    projectId:project.id, taskId:task.id, agentName:agent.agent.name, taskTitle:task.title, grantId:grant.id
                };
            }""")

            # Isolated fixture simulates elapsed time without lying about the real effective-status API.
            with conn() as db:
                db.execute("UPDATE agent_task_grants SET created_at=?,expires_at=? WHERE id=?",
                    ("1999-01-01T00:00:00+00:00","2000-01-01T00:00:00+00:00",setup["expiredGrantId"]))

            def open_workbench(page, token):
                page.goto(daep_server, wait_until="domcontentloaded")
                page.evaluate(
                    "(token) => localStorage.setItem('daep.web.access_token', token)",
                    token,
                )
                page.reload(wait_until="networkidle")
                expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible(timeout=20000)
                expect(page.get_by_role("heading", name=re.compile("我的工作台"))).to_be_visible(timeout=20000)
                nav=page.get_by_role("navigation",name="交接队列")
                expect(nav.get_by_role("button")).to_have_text(["待办","跟进","阻塞"])
                expect(page.locator(".grants")).to_have_count(0)

            open_workbench(owner, setup["ownerToken"])
            owner.get_by_role("navigation",name="主导航").get_by_role("button",name="Agent",exact=True).click()
            card=owner.locator("article").filter(has_text="BA Owned E2E Agent")
            card.get_by_role("button",name="执行授权",exact=True).click()
            expect(owner.get_by_test_id("agent-execution-grant-focus")).to_be_focused()
            owner_records=owner.get_by_role("region",name="此 Agent 获得的执行授权")
            received=owner_records.get_by_test_id("execution-grant-"+setup["grantId"])
            expect(received).to_contain_text("已接受")
            expect(received).to_contain_text("task.progress.report")
            expect(received).to_contain_text("Cross-function Grant E2E Project")
            expired=owner_records.get_by_test_id("execution-grant-"+setup["expiredGrantId"])
            expect(expired).to_contain_text("已过期")
            expect(expired.get_by_role("button",name="撤销此授权")).to_have_count(0)

            owner.keyboard.press("Escape")
            owner.locator("article").filter(has_text="Other BA Agent").get_by_role("button",name="执行授权",exact=True).click()
            expect(owner.get_by_role("region",name="此 Agent 获得的执行授权")).to_contain_text("未发现执行授权")
            expect(owner.get_by_test_id("execution-grant-"+setup["grantId"])).to_have_count(0)
            owner.keyboard.press("Escape")
            owner.get_by_role("button",name="工作台",exact=True).click()

            # Same project member role: the product label grants neither planning nor requirement QA.
            expect(owner.get_by_role("heading", name="需求交付与验收队列")).to_have_count(0)
            expect(owner.get_by_role("button", name="新建需求", exact=True)).to_have_count(0)
            expect(owner.get_by_role("button", name="新建任务", exact=True)).to_have_count(0)
            expect(owner.get_by_label("独立 QA 验收队列")).to_have_count(0)
            expect(owner.get_by_role("button", name="原始需求录入与评审", exact=True)).to_be_visible()
            expect(owner.locator(".agenda-row")).to_have_count(0)
            open_workbench(issuer, setup["issuerToken"])
            expect(issuer.get_by_role("heading", name="需求交付与验收队列")).to_have_count(0)
            issuer.locator(".agenda-row").filter(has_text="Cross-function Grant E2E Task").click()
            issuer.get_by_test_id("open-handoff-task").click()
            task_dialog=issuer.get_by_role("dialog", name="Cross-function Grant E2E Task")
            expect(task_dialog).to_be_visible()
            task_dialog.get_by_role("button",name="查看执行授权记录").click()
            task_records=task_dialog.get_by_role("region",name="当前任务执行授权")
            expect(task_records.get_by_test_id("execution-grant-"+setup["grantId"])).to_contain_text("BA Owned E2E Agent")
            expect(task_records).to_contain_text("已接受")
            # Delayed *real* list response must not initialize a subsequently
            # opened Task's authorization editor. Closing is allowed before submission.
            bound_url=daep_server+"/api/v1/projects/"+setup["projectId"]+"/bound-agent-identities"
            held=[]
            posts=[]
            issuer.on("request",lambda r:posts.append(r.url)
                      if r.method=="POST" and r.url.endswith("/agent-grants") else None)
            def hold_first_bound(route):
                if not held:
                    actual=route.fetch()
                    assert actual.ok
                    held.append((route,actual))
                else:
                    route.continue_()
            issuer.route(bound_url,hold_first_bound)
            with issuer.expect_request(bound_url):
                task_dialog.get_by_role("button",name="授权 Agent 执行",exact=True).click()
            grant_dialog=issuer.get_by_role("dialog",name=re.compile("签发 Agent 任务执行授权"))
            expect(grant_dialog.get_by_text("正在核对本项目 Agent…")).to_be_visible()
            expect(grant_dialog.locator("select").nth(1)).to_be_disabled()
            expect(grant_dialog.get_by_role("button",name="签发授权",exact=True)).to_be_disabled()
            grant_dialog.get_by_role("button",name="取消",exact=True).click()
            issuer.keyboard.press("Escape")
            expect(task_dialog).to_have_count(0)
            issuer.locator(".agenda-row").filter(has_text="Direct grant task").click()
            issuer.get_by_test_id("open-handoff-task").click()
            different=issuer.get_by_role("dialog",name="Direct grant task")
            different.get_by_role("button",name="授权 Agent 执行",exact=True).click()
            expect(grant_dialog.locator("select").first).to_have_value(setup["waitingTaskId"])
            expect(grant_dialog.locator("select").nth(1)).to_be_enabled()
            expect(grant_dialog.get_by_role("button",name="签发授权",exact=True)).to_be_enabled()
            old_route,old_response=held[0]
            with issuer.expect_response(lambda r:r.request==old_route.request):
                old_route.fulfill(response=old_response)
            expect(grant_dialog.locator("select").first).to_have_value(setup["waitingTaskId"])
            expect(grant_dialog.locator("select").first).to_be_disabled()
            assert posts==[]
            issuer.unroute(bound_url,hold_first_bound)
            grant_dialog.get_by_role("button",name="取消",exact=True).click()
            issuer.keyboard.press("Escape")
            expect(different).to_have_count(0)
            issuer.locator(".agenda-row").filter(has_text="Cross-function Grant E2E Task").click()
            issuer.get_by_test_id("open-handoff-task").click()
            expect(task_dialog).to_be_visible()
            # Malformed successful response is NOT a verified empty list;
            # it leaves the editor disabled until a new real request succeeds.
            def malformed_bound(route):
                route.fulfill(status=200,json={"unexpected":[]})
            issuer.route(bound_url,malformed_bound)
            task_dialog.get_by_role("button",name="授权 Agent 执行",exact=True).click()
            expect(grant_dialog.get_by_role("alert")).to_contain_text("无法读取本项目 Agent")
            expect(grant_dialog.locator("select").nth(1)).to_be_disabled()
            expect(grant_dialog.get_by_role("button",name="签发授权",exact=True)).to_be_disabled()
            assert posts==[]
            grant_dialog.get_by_role("button",name="取消",exact=True).click()
            issuer.unroute(bound_url,malformed_bound)
            task_dialog.get_by_role("button",name="授权 Agent 执行",exact=True).click()
            expect(grant_dialog.locator("select").nth(1)).to_be_enabled()
            expect(grant_dialog.get_by_role("button",name="签发授权",exact=True)).to_be_enabled()
            assert posts==[]
            task_select=grant_dialog.locator("select").first
            expect(task_select).to_be_disabled()
            expect(task_select).to_have_value(setup["taskId"])
            week = grant_dialog.get_by_role("button", name="7 天", exact=True)
            permanent = grant_dialog.get_by_role("button", name="长期有效", exact=True)
            notice = grant_dialog.get_by_role("status").filter(has_text="长期授权不会自动到期")
            expect(week).to_have_attribute("aria-pressed", "true")
            expect(notice).to_have_count(0)
            permanent.click()
            expect(notice).to_be_visible()
            week.click()
            expect(notice).to_have_count(0)

            # The task can become terminal after the browser loaded a valid
            # assignment. Exercise the real submit control with that exact
            # backend refusal, without making any new authorization record.
            stale_grant_url = re.compile(r"/api/v1/tasks/[^/]+/agent-grants$")

            def stale_grant(route):
                if route.request.method == "POST":
                    route.fulfill(status=409, json={"detail": "Task is not eligible for Agent authorization"})
                else:
                    route.continue_()

            issuer.route(stale_grant_url, stale_grant)
            with issuer.expect_response(lambda r: stale_grant_url.search(r.url)
                                        and r.request.method == "POST") as refused:
                grant_dialog.get_by_role("button", name="签发授权", exact=True).click()
            assert refused.value.status == 409
            expect(issuer.get_by_text("任务已结束，不能再签发 Agent 执行授权。", exact=True)).to_be_visible()
            expect(grant_dialog).to_be_visible()
            issuer.unroute(stale_grant_url, stale_grant)
            grant_dialog.get_by_role("button", name="取消", exact=True).click()
            issuer.keyboard.press("Escape")
            expect(issuer.get_by_role("dialog")).to_have_count(0)
            issuer.locator(".agenda-row").filter(has_text="Direct grant task").click()
            issuer.get_by_test_id("open-handoff-task").click()
            direct=issuer.get_by_role("dialog",name="Direct grant task")
            expect(direct).to_be_visible()
            direct.get_by_role("button",name="查看执行授权记录").click()
            direct.get_by_role("button",name="授权 Agent 执行",exact=True).click()
            grant_dialog=issuer.get_by_role("dialog",name=re.compile("签发 Agent 任务执行授权"))
            expect(grant_dialog.locator("select").first).to_have_value(setup["waitingTaskId"])
            expect(grant_dialog.locator("select").first).to_be_disabled()
            grant_dialog.locator("select").nth(1).select_option(setup["agentId"])
            with issuer.expect_response(lambda r: r.url.endswith("/"+setup["waitingTaskId"]+"/agent-grants") and r.request.method=="POST") as signed:
                grant_dialog.get_by_role("button",name="签发授权",exact=True).click()
            assert signed.value.ok,signed.value.text()
            new_id=signed.value.json()["id"]
            expect(direct.get_by_test_id("execution-grant-"+new_id)).to_contain_text("待接受")
            expect(direct.get_by_test_id("execution-grant-"+setup["grantId"])).to_have_count(0)
            issuer.once("dialog",lambda dialog:dialog.accept())
            direct.get_by_test_id("execution-grant-"+new_id).get_by_role("button",name="撤销此授权").click()
            expect(direct.get_by_test_id("execution-grant-"+new_id)).to_contain_text("已撤销")
            # Exercise a real terminal transition: a completed Run plus human-approved evidence,
            # then the formal delivery command. Task history must remain issuer-scoped and
            # must never speculatively call the active-task authorization API.
            admin_token=admin.evaluate("localStorage.getItem('daep.web.access_token')")
            ah={"Authorization":"Bearer "+admin_token}
            ih={"Authorization":"Bearer "+setup["issuerToken"]}
            base=daep_server+"/api/v1/projects/"+setup["projectId"]
            tid=setup["waitingTaskId"]
            task_path=daep_server+"/api/v1/tasks/"+tid
            runs=admin.request.get(base+"/workflow-runs",headers=ah)
            assert runs.ok
            run=next(r for r in runs.json()["items"] if r["task_id"]==tid)
            run_path=base+"/workflow-runs/"+run["id"]
            center=admin.request.get(run_path+"/execution-center",headers=ah)
            assert center.ok
            step=center.json()["workflow_run"]["current_step_instance_id"]
            system=admin.request.post(run_path+"/steps/"+step+"/system-execution",headers=ah)
            assert system.ok,system.text()
            artifact=admin.request.post(task_path+"/artifacts",headers=ah,data={
                "artifact_type":"test_report","uri":"https://example.invalid/terminal-grant",
                "metadata":{"test_summary":{"total":2,"passed":2,"failed":0}}})
            assert artifact.ok,artifact.text()
            approval=admin.request.post(daep_server+"/api/v1/artifact-versions/"+artifact.json()["artifact_version_id"]+"/review",
                headers=ah,data={"decision":"APPROVE","comment":"Verified evidence"})
            assert approval.ok,approval.text()
            finalized=admin.request.post(run_path+"/finalize-delivery",headers=ah,data={"comment":"Verified task delivery"})
            assert finalized.ok,finalized.text()
            assert issuer.request.get(task_path+"/agent-grants",headers=ih).status==409
            issuer.reload(wait_until="networkidle")
            issuer.get_by_role("button",name="项目",exact=True).click()
            issuer.get_by_role("button",name="工作与看板",exact=True).click()
            requests=[]
            issuer.on("request",lambda r:requests.append(r.url) if r.url.endswith("/"+tid+"/agent-grants") else None)
            issuer.get_by_role("heading",name="Direct grant task",exact=True).click()
            terminal=issuer.get_by_role("dialog",name="Direct grant task")
            expect(terminal.get_by_role("button",name="授权 Agent 执行")).to_have_count(0)
            terminal.get_by_role("button",name="查看执行授权记录").click()
            expect(terminal.get_by_test_id("execution-grant-"+new_id)).to_contain_text("已撤销")
            expect(terminal.get_by_text("不代表全部授权",exact=False)).to_be_visible()
            assert requests==[]

        finally:
            browser.close()
