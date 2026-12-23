"""Browser acceptance tests against the single Web 2.0 frontend.

Run with DAEP_RUN_BROWSER_E2E=1 and a working Playwright Chromium install.
"""
from __future__ import annotations

import os

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 to run browser acceptance tests", allow_module_level=True)

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import expect, sync_playwright

from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


def login(page, base_url):
    page.goto(base_url, wait_until="networkidle")
    expect(page.locator("#login-username")).to_be_visible()
    page.locator("#login-username").fill(ADMIN_USERNAME)
    page.locator("#login-password").fill(ADMIN_PASSWORD)
    page.get_by_role("button", name="登录并进入平台").click()
    expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible(timeout=20000)


def test_task_collaboration_workspace_apis_are_reachable_from_web2_browser(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        try:
            login(page, daep_server)
            result = page.evaluate("""async () => {
                const token = localStorage.getItem('daep.web.access_token');
                const call = async (path, method='GET', body, bearer=token) => {
                    const headers = {'Authorization':'Bearer '+bearer};
                    if (body !== undefined) headers['Content-Type']='application/json';
                    const response = await fetch(path,{method,headers,body:body===undefined?undefined:JSON.stringify(body)});
                    const data = await response.json();
                    if (!response.ok) throw new Error(method+' '+path+' => '+response.status+' '+JSON.stringify(data));
                    return data;
                };
                const me = await call('/api/v1/me');
                const project = await call('/api/v1/projects','POST',{
                    name:'Web2 Collaboration E2E',description:'Modern frontend collaboration regression'
                });
                const requirement = await call('/api/v1/requirements','POST',{
                    project_id:project.id,title:'Collaboration workflow requirement'
                });
                const task = await call('/api/v1/tasks','POST',{
                    requirement_id:requirement.id,title:'Collaboration workflow task',
                    assignee_member_ids:[me.id]
                });
                const created = await call('/api/v1/agents','POST',{
                    name:'Web2 Collaboration Agent',description:'Browser collaboration regression'
                });
                const session = await call('/api/v1/tasks/'+task.id+'/collaboration-session');
                const grant = await call('/api/v1/tasks/'+task.id+'/collaboration-grants','POST',{
                    agent_id:created.agent.id,scopes:['session.read','session.message.send','session.proposal.create']
                });
                await call('/api/v1/collaboration-grants/'+grant.id+'/accept','POST',{},created.token);
                const message = await call('/api/v1/tasks/'+task.id+'/collaboration-messages','POST',{
                    grant_id:grant.id,message_type:'MESSAGE',content:'Web2 browser collaboration message'
                },created.token);
                const proposal = await call('/api/v1/tasks/'+task.id+'/collaboration-proposals','POST',{
                    grant_id:grant.id,proposal_type:'HELP_REQUEST',
                    payload:{summary:'Human review requested from Web2 browser'}
                },created.token);
                const history = await call('/api/v1/tasks/'+task.id+'/collaboration-messages?grant_id='+grant.id);
                const timeline = await call('/api/v1/tasks/'+task.id+'/work-timeline');
                return {session:session.id,grant:grant.id,message:message.id,proposal:proposal.id,
                    project:project.id,
                    audit:timeline.items.some(x=>x.kind==='event' && x.event_type==='agent.collaboration_message.created'),
                    history:history.items.some(x=>x.id===message.id)};
            }""")
            assert result["session"] and result["grant"] and result["message"] and result["proposal"]
            assert result["history"] is True
            assert result["audit"] is True
            page.reload(wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(result["project"])
            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="工作与看板").click()
            page.get_by_role("heading", name="Collaboration workflow task", exact=True).click()
            drawer = page.get_by_role("dialog", name="Collaboration workflow task")
            event = drawer.locator('[data-event-code="agent.collaboration_message.created"]')
            expect(event).to_have_text("发送协作消息")
            expect(event).to_have_attribute("title", "agent.collaboration_message.created")
        finally:
            browser.close()


def test_workflow_designer_data_is_available_to_web2_browser(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        try:
            login(page, daep_server)
            result = page.evaluate("""async () => {
                const token = localStorage.getItem('daep.web.access_token');
                const call = async (path, method='GET', body) => {
                    const headers = {'Authorization':'Bearer '+token};
                    if (body !== undefined) headers['Content-Type']='application/json';
                    const response = await fetch(path,{method,headers,body:body===undefined?undefined:JSON.stringify(body)});
                    const data = await response.json();
                    if (!response.ok) throw new Error(method+' '+path+' => '+response.status+' '+JSON.stringify(data));
                    return data;
                };
                const project = await call('/api/v1/projects','POST',{name:'Web2 Workflow Designer E2E'});
                const workflow = await call('/api/v1/projects/'+project.id+'/workflow');
                const gates = await call('/api/v1/projects/'+project.id+'/gates');
                return {workflow, gates};
            }""")
            assert result["workflow"] is not None
            assert "gates" in result["gates"]
        finally:
            browser.close()
