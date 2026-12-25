"""Browser acceptance tests against the single Web 2.0 frontend.

Run with DAEP_RUN_BROWSER_E2E=1 and a working Playwright Chromium install.
"""
from __future__ import annotations

import os
from uuid import uuid4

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

def test_collaboration_panel_localizes_each_read_and_action_error(daep_server):
    """Use the real task drawer and server; inject only controlled stale/error responses."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        sockets = []
        page.on("websocket", lambda ws: sockets.append(ws))
        try:
            login(page, daep_server)
            api = daep_server + "/api/v1"
            token = page.evaluate("localStorage.getItem('daep.web.access_token')")
            suffix = uuid4().hex[:8]
            title = f"Collaboration matrix {suffix}"

            def call(method, path, data=None, bearer=token):
                response = page.request.fetch(api + path, method=method,
                                              headers={"Authorization": "Bearer " + bearer}, data=data)
                assert response.ok, response.text()
                return response.json()

            me = call("GET", "/me")["id"]
            project = call("POST", "/projects", {"name": title})["id"]
            req = call("POST", "/requirements", {"project_id": project, "title": f"Matrix requirements {suffix}"})["id"]
            task = call("POST", "/tasks", {"requirement_id": req, "title": title,
                                           "assignee_member_ids": [me]})["id"]
            alternate_title = f"Other drawer {suffix}"
            alternate = call("POST", "/tasks", {"requirement_id": req, "title": alternate_title,
                                                "assignee_member_ids": [me]})["id"]
            alternate_messages = f"/tasks/{alternate}/collaboration-messages"
            path = "/tasks/" + task
            session_path = path + "/collaboration-session"
            message_path = path + "/collaboration-messages"
            proposals_path = path + "/collaboration-proposals"
            grants_path = path + "/collaboration-grants"

            def add_agent(tag):
                result = call("POST", "/agents", {"name": f"Matrix {tag} {suffix}"})
                result_id = result["agent"]["id"]
                call("POST", f"/agents/{result_id}/projects", {"project_id": project, "role": "member"})
                return result_id, result["token"], result["agent"]["name"]

            granted, agent_token, granted_name = add_agent("existing")
            next_agent, _, next_name = add_agent("new")
            call("GET", session_path)
            grant = call("POST", grants_path, {"agent_id": granted,
                "scopes": ["session.read", "session.message.send", "session.proposal.create"]})["id"]
            call("POST", f"/collaboration-grants/{grant}/accept", {}, agent_token)
            proposal = call("POST", proposals_path, {"grant_id": grant, "proposal_type": "HELP_REQUEST",
                "payload": {"summary": "Matrix Agent proposal"}}, agent_token)["id"]
            decision_path = f"/collaboration-proposals/{proposal}/decision"
            revoke_path = f"/collaboration-grants/{grant}"

            page.reload(wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(project)
            page.locator(".agenda-row").filter(has=page.get_by_text(title, exact=True)).click()
            page.get_by_test_id("open-handoff-task").click()
            drawer = page.get_by_role("dialog", name=title)
            tab = drawer.get_by_role("button", name="任务协作空间", exact=True)
            explainer = drawer.get_by_test_id("task-collaboration-explainer")
            heading = drawer.get_by_role("heading", name="实时协作消息", exact=True)

            def visit():
                tab.click()
                expect(heading).to_be_visible()

            def request_seen(method, url_path, action, status=None):
                with page.expect_response(lambda response: response.url == api + url_path
                                          and response.request.method == method) as found:
                    action()
                response = found.value
                if status is not None:
                    assert response.status == status, response.text()
                else:
                    assert response.ok, response.text()
                return response

            def write_and_read(method, url_path, read_path, action):
                # A successful write triggers a fresh drawer load. Wait for that
                # data, not the old panel still visible at the POST response.
                with page.expect_response(lambda r: r.url == api + read_path
                                          and r.request.method == "GET") as refreshed:
                    changed = request_seen(method, url_path, action)
                assert refreshed.value.ok, refreshed.value.text()
                expect(heading).to_be_visible()
                return changed.json(), refreshed.value.json()

            def mock_error(method, url_path, status, detail, action):
                url = api + url_path
                marker = uuid4().hex

                def fail(route):
                    if route.request.method == method:
                        route.fulfill(status=status, json={"detail": detail},
                                      headers={"X-Test-Reply": marker})
                    else:
                        route.continue_()

                page.route(url, fail)
                try:
                    # Parallel reads from a previous failed load can still be in
                    # flight. Match this particular controlled response only.
                    with page.expect_response(lambda r: r.url == url and r.request.method == method
                                              and r.headers.get("x-test-reply") == marker) as found:
                        action()
                    assert found.value.status == status, found.value.text()
                finally:
                    page.unroute(url, fail)

            terminal = "Task is not eligible for Agent authorization"
            read_matrix = [
                (session_path, 409, terminal, "任务已结束，协作空间不可用"),
                (message_path, 403, "Only the active human Task assignee can read collaboration history",
                 "仅当前唯一、有效的人类任务负责人"),
                (proposals_path, 409, terminal, "任务已结束，协作空间不可用"),
                (grants_path, 409, "Task is not eligible for collaboration grant inspection",
                 "任务已结束或项目未处于活动状态"),
            ]
            for url, status, detail, expected in read_matrix:
                mock_error("GET", url, status, detail, tab.click)
                expect(drawer.get_by_test_id("task-collaboration-restriction")).to_contain_text(expected)
                expect(explainer).to_be_visible()
                expect(heading).to_have_count(0)
                expect(drawer.get_by_text(detail, exact=False)).to_have_count(0)
            visit()

            def expand(summary):
                element = drawer.get_by_text(summary, exact=True)
                if not element.evaluate("(el) => el.parentElement.open"):
                    element.click()

            session_fold = "高级治理 · 协作会话状态"
            grants_fold = "高级治理 · 协作提案与授权"

            def assert_toast(expected, raw=None):
                expect(page.get_by_text(expected, exact=True)).to_be_visible()
                if raw:
                    expect(page.get_by_text(raw, exact=False)).to_have_count(0)
                expect(explainer).to_be_visible()

            expand(session_fold)
            pause = drawer.get_by_role("button", name="设为 PAUSED", exact=True)
            mock_error("PATCH", session_path, 409, terminal, pause.click)
            assert_toast("任务已结束，不能更新会话状态。", terminal)
            closed = "A closed collaboration Session cannot be reopened"
            mock_error("PATCH", session_path, 409, closed, pause.click)
            assert_toast("协作会话已关闭，不能重新开启。", closed)
            assert request_seen("PATCH", session_path, pause.click).json()["status"] == "PAUSED"
            resume = drawer.get_by_role("button", name="设为 OPEN", exact=True)
            assert request_seen("PATCH", session_path, resume.click).json()["status"] == "OPEN"

            message = drawer.get_by_placeholder("输入协作消息或回复…")
            content = f"Matrix account message {suffix}"
            message.fill(content)
            send = drawer.get_by_role("button", name="发送", exact=True)
            mock_error("POST", message_path, 409, terminal, send.click)
            assert_toast("任务已结束，不能发送协作消息。", terminal)
            mock_error("POST", message_path, 408, "private-upstream-timeout", send.click)
            assert_toast("发送协作消息请求超时，请先刷新确认结果，再决定是否重试。", "private-upstream-timeout")
            expect(message).to_have_value(content)
            request_seen("POST", message_path, send.click)
            expect(drawer.get_by_text(content, exact=True)).to_be_visible()

            expand(grants_fold)
            drawer.get_by_placeholder("提案标题…").fill("Member proposal that must be refused")
            member_submit = drawer.get_by_role("button", name="提交提案", exact=True)
            refusal = request_seen("POST", proposals_path, member_submit.click, 403)
            assert refusal.json()["detail"] == "Agent authentication required to create collaboration proposals"
            assert_toast("当前只允许具有对应授权的 Agent 提交协作提案，成员账号不能从这里提交。")
            refuse_proposal = drawer.get_by_role("button", name="拒绝", exact=True)
            decide_detail = "Collaboration proposal is no longer pending"
            mock_error("POST", decision_path, 409, decide_detail, refuse_proposal.click)
            assert_toast("这条协作提案已不再待处理，请刷新后核对状态。", decide_detail)
            changed, proposals = write_and_read("POST", decision_path, proposals_path, refuse_proposal.click)
            assert changed["status"] == "REJECTED"
            assert any(row["id"] == proposal and row["status"] == "REJECTED" for row in proposals["items"])

            expand(grants_fold)
            target = drawer.locator("select").filter(has=page.locator("option", has_text=next_name))
            grant_button = drawer.get_by_role("button", name="授权协作", exact=True)
            target.select_option(granted)
            duplicate = request_seen("POST", grants_path, grant_button.click, 409)
            assert duplicate.json()["detail"]["grant_id"] == grant
            assert_toast("该 Agent 已有有效协作授权，无需重复授权。")
            target.select_option(next_agent)
            mock_error("POST", grants_path, 409, terminal, grant_button.click)
            assert_toast("任务已结束，不能授予协作权限。", terminal)
            mock_error("POST", grants_path, 500, {"message": "private-unknown-grant-error"}, grant_button.click)
            assert_toast("暂时无法授予协作权限（HTTP 500），请先核对当前状态。", "private-unknown-grant-error")
            _, grant_rows = write_and_read("POST", grants_path, grants_path, grant_button.click)
            assert any(row["agent_id"] == next_agent for row in grant_rows["items"])

            expand(grants_fold)
            existing = drawer.locator("li").filter(has_text=granted_name)
            revoke = existing.get_by_role("button", name="撤销", exact=True)
            revoke_detail = "Only the Agent Owner who authorized this grant can revoke it"
            mock_error("DELETE", revoke_path, 403, revoke_detail, revoke.click)
            assert_toast("只有签发该授权的 Agent 所有人可以撤销。", revoke_detail)

            # A real background notification must not erase this actionable error.
            # The inbox still refreshes and the unread count includes the new message.
            unread_before = call("GET", "/me/notifications?status=ALL&limit=100")["unread_count"]
            notice = f"Toast priority regression {suffix}"
            assert sockets and not sockets[-1].is_closed()
            with page.expect_response(
                lambda r: r.url.startswith(api + "/me/notifications?") and r.request.method == "GET" and r.ok,
                timeout=10000,
            ) as inbox_read:
                with sockets[-1].expect_event(
                    "framereceived", predicate=lambda payload: notice in str(payload), timeout=8000,
                ):
                    call("POST", "/messages", {
                        "recipient_member_id": me, "project_id": project, "title": notice,
                        "content": "Synthetic local notification for the toast priority regression",
                    })
            assert inbox_read.value.ok
            expect(page.locator('.primary-nav button[aria-label="收件箱"] b')).to_have_text(
                str(unread_before + 1), timeout=8000,
            )
            assert_toast("只有签发该授权的 Agent 所有人可以撤销。", revoke_detail)
            changed, grant_rows = write_and_read("DELETE", revoke_path, grants_path, revoke.click)
            assert changed["status"] == "REVOKED"
            assert any(row["id"] == grant and row["status"] == "REVOKED" for row in grant_rows["items"])

            # Hold actual successful replies, not the writes themselves. Switch
            # drawers while A is in flight; A may succeed on the server but must
            # not change B's displayed session or unlock B's pending send.
            held_session, held_send = [], []

            def hold_patch(route):
                if route.request.method == "PATCH":
                    held_session.append(route)
                else:
                    route.continue_()

            def hold_send(route):
                if route.request.method == "POST":
                    held_send.append(route)
                else:
                    route.continue_()

            expand(session_fold)
            page.route(api + session_path, hold_patch)
            with page.expect_request(lambda r: r.url == api + session_path and r.method == "PATCH"):
                drawer.get_by_role("button", name="设为 PAUSED", exact=True).click()
            expect(drawer.get_by_role("button", name="设为 PAUSED", exact=True)).to_be_disabled()
            assert len(held_session) == 1
            original = held_session.pop()
            paused_response = original.fetch()
            assert paused_response.ok, paused_response.text()
            assert paused_response.json()["status"] == "PAUSED"
            assert call("GET", session_path)["status"] == "PAUSED"
            drawer.get_by_role("button", name="关闭窗口").click()
            page.locator(".agenda-row").filter(has=page.get_by_text(alternate_title, exact=True)).click()
            page.get_by_test_id("open-handoff-task").click()
            other = page.get_by_role("dialog", name=alternate_title)
            other.get_by_role("button", name="任务协作空间", exact=True).click()
            expect(other.get_by_role("heading", name="实时协作消息", exact=True)).to_be_visible()
            draft = other.get_by_placeholder("输入协作消息或回复…")
            draft_value = f"Single Enter message {suffix}"
            draft.fill(draft_value)
            page.route(api + alternate_messages, hold_send)
            send_requests = []
            page.on("request", lambda r: send_requests.append(r.url)
                    if r.url == api + alternate_messages and r.method == "POST" else None)
            with page.expect_request(lambda r: r.url == api + alternate_messages and r.method == "POST"):
                draft.press("Enter")
            draft.press("Enter")
            draft.press("Enter")
            expect(other.get_by_role("button", name="发送", exact=True)).to_be_disabled()
            assert len(send_requests) == 1
            assert len(held_send) == 1
            submission = held_send.pop()
            sent_response = submission.fetch()
            assert sent_response.ok, sent_response.text()
            history = call("GET", alternate_messages)["items"]
            assert sum(item["content"] == draft_value for item in history) == 1
            with page.expect_response(lambda r: r.url == api + session_path and r.request.method == "PATCH"):
                original.fulfill(response=paused_response)
            page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            expect(draft).to_have_value(draft_value)
            expect(other.get_by_role("button", name="发送", exact=True)).to_be_disabled()
            expect(page.get_by_text("协作会话已切换为 PAUSED", exact=True)).to_have_count(0)
            b_session = other.locator("details").filter(has=page.get_by_text(session_fold, exact=True))
            b_session.locator("summary").click()
            expect(b_session.get_by_text("OPEN", exact=True)).to_be_visible()
            submission.fulfill(response=sent_response)
            expect(other.get_by_text(draft_value, exact=True)).to_be_visible()
            expect(draft).to_have_value("")
            assert len(send_requests) == 1
        finally:
            browser.close()
