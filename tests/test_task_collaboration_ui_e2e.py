"""Browser regression for the Task Collaboration workspace.

Run with DAEP_RUN_BROWSER_E2E=1 and a working Playwright Chromium install.
"""
from __future__ import annotations

import os

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 to run browser acceptance tests", allow_module_level=True)

playwright_api = pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect, sync_playwright

from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


def open_task_with_retry(page, task_id):
    opened = page.evaluate("""async (id) => {
        for (let attempt = 0; attempt < 3; attempt++) {
            await openTask(id);
            const body = document.querySelector('#modalBody');
            if (body && body.textContent.trim()) return true;
            await new Promise(resolve => setTimeout(resolve, 200));
        }
        return false;
    }""", task_id)
    assert opened, "Task detail modal did not open"


def test_task_collaboration_workspace_proposal_and_messages(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        try:
            page.goto(daep_server, wait_until="domcontentloaded")
            expect(page.get_by_test_id("login-screen")).to_be_visible()
            page.get_by_test_id("username-input").fill(ADMIN_USERNAME)
            page.get_by_test_id("password-input").fill(ADMIN_PASSWORD)
            page.get_by_test_id("login-submit").click()
            expect(page.get_by_test_id("app-shell")).to_be_visible(timeout=20000)

            setup = page.evaluate("""async () => {
                const webToken = localStorage.getItem('daep.web.access_token');
                const auth = {'Authorization':'Bearer '+webToken,'Content-Type':'application/json'};
                const call = async (path, method='GET', body, bearer=webToken) => {
                    const headers = {'Authorization':'Bearer '+bearer};
                    if (body !== undefined) headers['Content-Type']='application/json';
                    const response = await fetch(path,{method,headers,body:body===undefined?undefined:JSON.stringify(body)});
                    let data=null; try { data=await response.json(); } catch (_) {}
                    if (!response.ok) throw new Error(method+' '+path+' => '+response.status+' '+JSON.stringify(data));
                    return data;
                };
                const me = await call('/api/v1/me');
                const project = await call('/api/v1/projects','POST',{
                    name:'Task Collaboration Browser E2E',description:'Isolated browser test',tenant_id:'tenant-default'
                });
                const requirement = await call('/api/v1/requirements','POST',{
                    project_id:project.id,title:'Collaboration UI requirement'
                });
                const task = await call('/api/v1/tasks','POST',{
                    requirement_id:requirement.id,title:'Collaboration UI browser task',
                    assignee_member_ids:[me.id]
                });
                const created = await call('/api/v1/agents','POST',{
                    name:'Collaboration UI Browser Agent',description:'Proposal and message E2E'
                });
                const agentId = created.agent.id;
                const agentToken = created.token;
                const session = await call('/api/v1/tasks/'+task.id+'/collaboration-session');
                const grant = await call('/api/v1/tasks/'+task.id+'/collaboration-grants','POST',{
                    agent_id:agentId,scopes:['session.read','session.message.send','session.proposal.create']
                });
                await call('/api/v1/collaboration-grants/'+grant.id+'/accept','POST',{},agentToken);
                const proposal = await call('/api/v1/tasks/'+task.id+'/collaboration-proposals','POST',{
                    grant_id:grant.id,proposal_type:'HELP_REQUEST',
                    payload:{summary:'Need human review from browser E2E'}
                },agentToken);
                const pendingProposal = await call('/api/v1/tasks/'+task.id+'/collaboration-proposals','POST',{
                    grant_id:grant.id,proposal_type:'HELP_REQUEST',
                    payload:{summary:'Must not be withdrawn after authorization is revoked'}
                },agentToken);
                await call('/api/v1/tasks/'+task.id+'/collaboration-messages','POST',{
                    grant_id:grant.id,message_type:'MESSAGE',content:'Agent collaboration message from browser E2E'
                },agentToken);
                return {projectId:project.id,taskId:task.id,proposalId:proposal.id,pendingProposalId:pendingProposal.id,sessionId:session.id,grantId:grant.id,agentId,agentToken};
            }""")
            page.evaluate("(id) => selectProject(id)", setup["projectId"])
            open_task_with_retry(page, setup["taskId"])
            modal = page.locator("#modalBody")
            expect(modal).to_contain_text("Task 协作空间")
            expect(modal).to_contain_text("Session OPEN")
            expect(modal).to_contain_text("Agent 授权")
            expect(modal).to_contain_text("已生效")
            expect(modal).to_contain_text("读取协作历史")
            expect(modal).to_contain_text("Agent collaboration message from browser E2E")
            expect(modal).to_contain_text("Need human review from browser E2E")
            expect(modal.get_by_role("button", name="接受建议").first).to_be_visible()

            # The Member owner can review and revoke only their own Agent grants
            # from the dedicated inbox, independently of the Task workspace.
            page.evaluate("loadCollaborationGrantInbox()")
            expect(modal).to_contain_text("Collaboration UI Browser Agent")
            expect(modal).to_contain_text("已生效")
            page.evaluate("closeModal()")
            page.evaluate("(id) => openTask(id)", setup["taskId"])
            expect(modal).to_contain_text("Task 协作空间")
            expect(modal).to_contain_text("接受建议")


            page.once("dialog", lambda dialog: dialog.accept("Approved in browser E2E"))
            modal.get_by_role("button", name="接受建议").first.click()
            expect(modal).to_contain_text("已接受", timeout=15000)

            message_input = modal.locator("#taskCollabMessage")
            message_input.fill("Human collaboration message from browser E2E")
            expect(message_input).to_have_value("Human collaboration message from browser E2E")
            # Wait for the actual write request rather than the transient toast: the
            # proposal decision and message composer both refresh this modal async.
            browser_errors = []
            page.on("pageerror", lambda error: browser_errors.append(str(error)))
            button_probe = modal.get_by_test_id("task-collab-send").evaluate("""button => ({
                onclickType: typeof button.onclick,
                onclickSource: button.onclick ? String(button.onclick).slice(0, 240) : null,
                disabled: button.disabled,
                connected: button.isConnected,
                taskId: button.dataset.taskId,
                sendFunctionType: typeof window.sendTaskCollaborationMessage,
                buttonHtml: button.outerHTML
            })""")
            print("COLLAB_SEND_BUTTON_PROBE", button_probe)
            try:
                with page.expect_response(
                    lambda response: "/api/v1/tasks/" + setup["taskId"] + "/collaboration-messages" in response.url
                    and response.request.method == "POST",
                    timeout=8000,
                ) as message_response:
                    modal.get_by_test_id("task-collab-send").click()
                assert message_response.value.status == 200, message_response.value.text()
            except Exception:
                print("COLLAB_SEND_BROWSER_ERRORS", browser_errors)
                print("COLLAB_SEND_AFTER_CLICK", modal.get_by_test_id("task-collab-send").evaluate("""button => ({
                    onclickType: typeof button.onclick, disabled: button.disabled,
                    connected: button.isConnected, inputValue: document.querySelector('#taskCollabMessage')?.value,
                    toast: document.querySelector('#toast')?.textContent
                })"""))
                raise
            expect(modal).to_contain_text("Human collaboration message from browser E2E", timeout=15000)

            # The responsible Member controls the Session from the Task workspace.
            modal.get_by_role("button", name="暂停协作").click()
            expect(modal).to_contain_text("Session PAUSED", timeout=15000)
            expect(modal.locator("#taskCollabMessage")).to_have_count(0)
            modal.get_by_role("button", name="恢复协作").click()
            expect(modal).to_contain_text("Session OPEN", timeout=15000)
            page.once("dialog", lambda dialog: dialog.accept())
            modal.get_by_role("button", name="关闭协作").click()
            expect(modal).to_contain_text("Session CLOSED", timeout=15000)
            expect(modal.get_by_role("button", name="恢复协作")).to_have_count(0)
            expect(modal.get_by_role("button", name="关闭协作")).to_have_count(0)

            # CLOSED is history-readable but rejects Agent messages and proposals,
            # as well as a Member's attempt to authorize another Agent.
            lifecycle = page.evaluate("""async ({taskId,grantId,agentId,agentToken}) => {
                const memberToken=localStorage.getItem('daep.web.access_token');
                const call=async(path,method,body,token) => {
                    const response=await fetch(path,{method,headers:{
                        'Authorization':'Bearer '+token,'Content-Type':'application/json'
                    },body:body===undefined?undefined:JSON.stringify(body)});
                    return {status:response.status,data:await response.json().catch(()=>null)};
                };
                const history=await call('/api/v1/tasks/'+taskId+'/collaboration-messages?grant_id='+grantId,'GET',undefined,agentToken);
                const message=await call('/api/v1/tasks/'+taskId+'/collaboration-messages','POST',{
                    grant_id:grantId,content:'must be rejected after close'
                },agentToken);
                const proposal=await call('/api/v1/tasks/'+taskId+'/collaboration-proposals','POST',{
                    grant_id:grantId,proposal_type:'HELP_REQUEST',payload:{summary:'must be rejected'}
                },agentToken);
                const grant=await call('/api/v1/tasks/'+taskId+'/collaboration-grants','POST',{
                    agent_id:agentId
                },memberToken);
                return {history:history.status,message:message.status,proposal:proposal.status,grant:grant.status};
            }""", {"taskId":setup["taskId"],"grantId":setup["grantId"],"agentId":setup["agentId"],"agentToken":setup["agentToken"]})
            assert lifecycle["history"] == 200, lifecycle
            assert lifecycle["message"] == 409, lifecycle
            assert lifecycle["proposal"] == 409, lifecycle
            assert lifecycle["grant"] == 409, lifecycle
            # Owner revocation from the Task workspace removes history and write access.
            page.on("dialog", lambda dialog: dialog.accept("Owner revoked from browser E2E") if dialog.type == "prompt" else dialog.accept())
            modal.get_by_role("button", name="撤销我的授权").click()
            expect(modal).to_contain_text("已撤销", timeout=15000)
            revoked_access = page.evaluate("""async ({taskId,grantId,agentToken,pendingProposalId}) => {
                const call=async(path,method,body) => {
                    const response=await fetch(path,{method,headers:{
                        'Authorization':'Bearer '+agentToken,'Content-Type':'application/json'
                    },body:body===undefined?undefined:JSON.stringify(body)});
                    return response.status;
                };
                const history=await call('/api/v1/tasks/'+taskId+'/collaboration-messages?grant_id='+grantId,'GET');
                const message=await call('/api/v1/tasks/'+taskId+'/collaboration-messages','POST',{grant_id:grantId,content:'must be rejected after revoke'});
                const proposal=await call('/api/v1/tasks/'+taskId+'/collaboration-proposals','POST',{grant_id:grantId,proposal_type:'HELP_REQUEST',payload:{summary:'must be rejected'}});
                const withdraw=await call('/api/v1/collaboration-proposals/'+pendingProposalId+'/withdraw','POST');
                return {history,message,proposal,withdraw};
            }""", {"taskId":setup["taskId"],"grantId":setup["grantId"],"agentToken":setup["agentToken"],"pendingProposalId":setup["pendingProposalId"]})
            assert revoked_access == {"history":403,"message":403,"proposal":403,"withdraw":403}, revoked_access

            # Validate the durable Member inbox after the Task workspace flow is complete.
            page.evaluate("closeModal(); go('inbox'); loadInbox('ALL')")
            inbox = page.locator("#inbox")
            notice_button = inbox.get_by_role("button", name="标记已读").first
            expect(notice_button).to_be_visible()
            notice_button.click()
            expect(page.locator("#toast")).to_contain_text("消息已标记为已读", timeout=10000)
            page.evaluate("loadInbox('ACKNOWLEDGED')")
            expect(inbox).to_contain_text("已读")
            expect(inbox).to_contain_text("Agent")
        finally:
            browser.close()


def test_workflow_designer_runtime_and_gate_configuration(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        try:
            page.goto(daep_server, wait_until="domcontentloaded")
            page.get_by_test_id("username-input").fill(ADMIN_USERNAME)
            page.get_by_test_id("password-input").fill(ADMIN_PASSWORD)
            page.get_by_test_id("login-submit").click()
            expect(page.get_by_test_id("app-shell")).to_be_visible(timeout=20000)

            setup = page.evaluate("""async () => {
                const token=localStorage.getItem('daep.web.access_token');
                const call=async(path,method='GET',body) => {
                    const response=await fetch(path,{method,headers:{
                        'Authorization':'Bearer '+token,'Content-Type':'application/json'
                    },body:body===undefined?undefined:JSON.stringify(body)});
                    const data=await response.json().catch(()=>null);
                    if(!response.ok)throw new Error(method+' '+path+' => '+response.status+' '+JSON.stringify(data));
                    return data;
                };
                const me=await call('/api/v1/me');
                const project=await call('/api/v1/projects','POST',{
                    name:'Workflow Browser E2E',description:'Isolated Workflow designer acceptance',tenant_id:'tenant-default'
                });
                const requirement=await call('/api/v1/requirements','POST',{
                    project_id:project.id,title:'Workflow browser requirement'
                });
                const task=await call('/api/v1/tasks','POST',{
                    requirement_id:requirement.id,title:'Workflow browser task',assignee_member_ids:[me.id]
                });
                return {projectId:project.id,taskId:task.id};
            }""")
            page.evaluate("(id) => selectProject(id)", setup["projectId"])
            page.locator('#nav button[data-page="governance"]').click()
            expect(page.locator("#governance.page.active")).to_be_visible(timeout=15000)

            page.locator("#governance button").filter(has_text="设计 Workflow").click()
            expect(page.locator("#modalBody .wf-designer")).to_be_visible()
            page.get_by_role("button", name="新增阶段").click()
            page.locator("#wfEditName").fill("集成测试")
            page.locator("#wfEditRole").select_option("reviewer")
            page.locator("#wfEditSla").fill("4")
            page.locator("#modalBody .wf-editor button").filter(has_text="应用阶段设置").click()
            expect(page.locator("#modalBody .wf-stage-card").filter(has_text="集成测试")).to_be_visible()

            with page.expect_response(
                lambda response: response.url.endswith("/api/v1/projects/" + setup["projectId"] + "/workflow")
                and response.request.method == "PUT",
                timeout=10000,
            ) as workflow_response:
                page.get_by_role("button", name="保存 Workflow").click()
            assert workflow_response.value.status == 200, workflow_response.value.text()
            expect(page.get_by_test_id("toast")).to_contain_text("Workflow 已保存", timeout=10000)

            persisted = page.evaluate("""async (projectId) => {
                const token=localStorage.getItem('daep.web.access_token');
                const response=await fetch('/api/v1/projects/'+projectId+'/workflow',{
                    headers:{'Authorization':'Bearer '+token}
                });
                return await response.json();
            }""", setup["projectId"])
            custom = next(stage for stage in persisted["config"]["stages"] if stage["key"] == "CUSTOM_1")
            assert custom["name"] == "集成测试", persisted
            assert custom["approval_role"] == "reviewer", persisted
            assert custom["sla_seconds"] == 14400, persisted
            assert custom["next_keys"] == ["DONE"], persisted

            page.evaluate("(id) => openTask(id)", setup["taskId"])
            modal = page.locator("#modalBody")
            expect(modal).to_contain_text("允许的下一步")
            expect(modal).to_contain_text("执行")
            expect(modal.get_by_role("button", name="进入 执行")).to_be_visible()
            with page.expect_response(
                lambda response: response.url.endswith("/api/v1/tasks/" + setup["taskId"] + "/workflow-transition")
                and response.request.method == "POST",
                timeout=10000,
            ) as transition_response:
                modal.get_by_role("button", name="进入 执行").click()
            assert transition_response.value.status == 200, transition_response.value.text()

            current_task = page.evaluate("""async (taskId) => {
                const token=localStorage.getItem('daep.web.access_token');
                const response=await fetch('/api/v1/tasks/'+taskId,{headers:{'Authorization':'Bearer '+token}});
                return await response.json();
            }""", setup["taskId"])
            assert current_task["status"] == "IN_PROGRESS", current_task

            page.locator("#governance button").filter(has_text="新增门禁").click()
            expect(page.locator("#gateKey")).to_be_visible()
            page.locator("#gateKey").fill("TEST_EVIDENCE")
            page.locator("#gateApplies").select_option("CUSTOM_1")
            page.locator('[data-gate-role="tester"]').check()
            page.locator("#gateEvidence").check()
            with page.expect_response(
                lambda response: "/api/v1/projects/" + setup["projectId"] + "/gates/TEST_EVIDENCE" in response.url
                and response.request.method == "PUT",
                timeout=10000,
            ) as gate_response:
                page.get_by_role("button", name="保存 Gate").click()
            assert gate_response.value.status == 200, gate_response.value.text()
            expect(page.get_by_test_id("toast")).to_contain_text("项目 Gate 已保存", timeout=10000)

            gate_data = page.evaluate("""async (projectId) => {
                const token=localStorage.getItem('daep.web.access_token');
                const response=await fetch('/api/v1/projects/'+projectId+'/gates',{
                    headers:{'Authorization':'Bearer '+token}
                });
                return await response.json();
            }""", setup["projectId"])
            gate = gate_data["gates"]["TEST_EVIDENCE"]["config"]
            assert gate["applies_to"] == "CUSTOM_1", gate
            assert gate["required_roles"] == ["tester"], gate
            assert gate["required_evidence"] is True, gate

            page.locator("#governance button").filter(has_text="设计 Workflow").click()
            blocked_stage = page.locator('.wf-stage-card[data-wf-stage="IN_PROGRESS"]')
            blocked_stage.get_by_role("button", name="删除").click()
            expect(page.get_by_test_id("toast")).to_contain_text("仍有任务处于该阶段", timeout=10000)
        finally:
            browser.close()
