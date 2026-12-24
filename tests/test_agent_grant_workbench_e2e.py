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


def test_cross_function_execution_grant_is_visible_in_both_workbench_views(daep_server):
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
                return {
                    ownerToken:ownerMember.token, issuerToken:developer.token,
                    agentName:agent.agent.name, taskTitle:task.title, grantId:grant.id
                };
            }""")

            def open_workbench(page, token):
                page.goto(daep_server, wait_until="domcontentloaded")
                page.evaluate(
                    "(token) => localStorage.setItem('daep.web.access_token', token)",
                    token,
                )
                page.reload(wait_until="networkidle")
                expect(page.get_by_role("button", name="工作台", exact=True)).to_be_visible(timeout=20000)
                page.locator(".grants summary").click()
                expect(page.get_by_role("heading", name=re.compile("我的工作台"))).to_be_visible(timeout=20000)
                expect(page.get_by_text("Execution Grant 授权关系")).to_be_visible(timeout=20000)

            open_workbench(owner, setup["ownerToken"])
            expect(owner.get_by_text("我的 Agent 获得的授权")).to_be_visible()
            expect(owner.get_by_text("BA Owned E2E Agent → Cross-function Grant E2E Task")).to_be_visible()
            expect(owner.get_by_text("我签发的授权")).to_be_visible()
            expect(owner.get_by_text("我尚未签发生效中的任务执行授权。")).to_be_visible()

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
            expect(issuer.get_by_role("dialog", name="Cross-function Grant E2E Task")).to_be_visible()
            issuer.get_by_role("button", name="授权 Agent 执行", exact=True).click()
            grant_dialog = issuer.get_by_role("dialog", name=re.compile("签发 Agent 任务执行授权"))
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
            expect(issuer.get_by_text("我签发的授权")).to_be_visible()
            expect(issuer.get_by_text("BA Owned E2E Agent → Cross-function Grant E2E Task")).to_be_visible()
            expect(issuer.get_by_text("Agent Owner：E2E Business Analyst")).to_be_visible()
            expect(issuer.get_by_text("我的 Agent 获得的授权")).to_be_visible()
            expect(issuer.get_by_text("我的 Agent 暂无生效中的任务执行授权。")).to_be_visible()
        finally:
            browser.close()
