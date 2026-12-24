"""Browser coverage for published workflows with a non-SDLC stage key."""
import json
import os
import uuid

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 for Workflow browser tests", allow_module_level=True)

from playwright.sync_api import expect, sync_playwright
from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


def test_published_workflow_in_execution_center(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_default_timeout(12000)
            login = page.request.post(daep_server + "/api/v1/auth/login", data={
                "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
            })
            assert login.ok
            token = login.json()["access_token"]
            headers = {"Authorization": "Bearer " + token}
            profile = page.request.get(daep_server + "/api/v1/me", headers=headers)
            assert profile.ok, profile.text()
            assignee_id = profile.json()["id"]

            def post(path, **body):
                response = page.request.post(daep_server + "/api/v1" + path, headers=headers, data=body)
                assert response.ok, response.text()
                return response.json()

            title = "Runtime " + uuid.uuid4().hex[:8]
            project = post("/projects", name=title)["id"]
            base = "/projects/" + project
            requirement = post("/requirements", project_id=project, title="Publication")["id"]
            version = post(base + "/workflow-versions", stages=[
                {"key":"GATHER","name":"汇集资料","order":1,"next_keys":["VERIFY"],"node_config":{"node_type":"SYSTEM"}},
                {"key":"VERIFY","name":"核验清单","order":2,"node_config":{"node_type":"SYSTEM"}}
            ])
            task = post("/tasks", title=title, requirement_id=requirement, workflow_version_id=version["id"])
            task_path = "/tasks/" + task["id"]
            task_url = daep_server + "/api/v1" + task_path
            messages_url = task_url + "/collaboration-messages"
            disclaimer = "协作消息用于记录与沟通，不会启动 Agent 或推进工作流。"

            def open_board_task(browser_page):
                browser_page.get_by_role("button", name="项目", exact=True).click()
                browser_page.get_by_role("button", name="工作与看板").click()
                browser_page.get_by_role("heading", name=title, exact=True).click()
                return browser_page.get_by_role("dialog", name=title)

            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(token) + ")")
            page.goto(daep_server, wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(project)
            page.locator(".agenda-row").filter(has_text=title).click()
            page.get_by_test_id("open-handoff-task").click()
            drawer = page.get_by_role("dialog", name=title)
            expect(drawer.get_by_label("分派任务")).to_be_visible()
            drawer.get_by_role("button", name="Agent 交付").click()
            expect(drawer.get_by_text("这项任务暂时没有 Agent 交付。")).to_be_visible()
            drawer.get_by_role("button", name="任务协作空间").click()
            expect(drawer.get_by_text("协作前需要指定一名任务负责人。")).to_be_visible()
            explainer = drawer.get_by_test_id("task-collaboration-explainer")
            expect(explainer).to_have_text(disclaimer)
            held_messages = []

            def hold_messages(route):
                held_messages.append(route)

            page.route(messages_url, hold_messages)
            drawer.get_by_label("分派任务").select_option(assignee_id)
            with page.expect_request(messages_url):
                with page.expect_response(lambda r: r.url == task_url + "/initial-assignee"
                                          and r.request.method == "POST") as assigned:
                    drawer.get_by_role("button", name="确认分派").click()
                assert assigned.value.ok, assigned.value.text()
                assert assigned.value.json()["member_id"] == assignee_id
            expect(explainer).to_be_visible()
            expect(drawer.get_by_text("正在加载…", exact=True)).to_be_visible()
            assert len(held_messages) == 1
            held_messages.pop().continue_()
            page.unroute(messages_url, hold_messages)
            expect(drawer.get_by_text("实时协作消息")).to_be_visible(timeout=12000)
            expect(drawer.get_by_text("暂无会话消息", exact=False)).to_be_visible()
            expect(explainer).to_be_visible()

            # Simulate a stale page's active assignment against the precise real
            # 403 contract asserted below. This does not add server read rights.
            def denied_history(route):
                route.fulfill(status=403, json={"detail": "Only the active human Task assignee can read collaboration history"})

            page.route(messages_url, denied_history)
            drawer.get_by_role("button", name="任务协作空间").click()
            expect(drawer.get_by_test_id("task-collaboration-restriction")).to_contain_text("仅当前唯一、有效的人类任务负责人")
            expect(explainer).to_be_visible()
            expect(drawer.get_by_text("暂无会话消息", exact=False)).to_have_count(0)
            page.unroute(messages_url, denied_history)

            # A failed history read is not an empty history. The notice is shown
            # outside the loading/error branch even if a backend component fails.
            def unavailable_history(route):
                route.fulfill(status=503, json={"detail": "Isolated history unavailable"})

            page.route(messages_url, unavailable_history)
            drawer.get_by_role("button", name="任务协作空间").click()
            expect(drawer.get_by_role("alert")).to_contain_text("HTTP 503")
            expect(explainer).to_be_visible()
            expect(drawer.get_by_text("暂无会话消息", exact=False)).to_have_count(0)
            page.unroute(messages_url, unavailable_history)

            def malformed_history(route):
                route.fulfill(status=200, json={"unexpected": "missing items"})

            page.route(messages_url, malformed_history)
            drawer.get_by_role("button", name="任务协作空间").click()
            expect(drawer.get_by_role("alert")).to_contain_text("消息未读取")
            expect(explainer).to_be_visible()
            expect(drawer.get_by_text("暂无会话消息", exact=False)).to_have_count(0)
            page.unroute(messages_url, malformed_history)
            page.keyboard.press("Escape")
            expect(drawer).to_have_count(0)
            page.get_by_role("button", name="项目", exact=True).click()

            page.get_by_role("button", name="治理与门禁").click()
            page.get_by_role("button", name="打开画布拖拽编排器").click()
            page.get_by_label("已发布版本").select_option(version["id"])
            page.get_by_role("button", name="发布版本", exact=True).click()
            expect(page.get_by_text("工作流 v1 已发布，创建任务时可选用")).to_be_visible()
            designer = page.get_by_role("dialog", name="项目工作流可视化编排器")
            # Publishing a snapshot does not apply the current draft to the project default.
            def discard_draft(warning):
                assert "未保存" in warning.message
                warning.accept()
            page.once("dialog", discard_draft)
            designer.get_by_role("button", name="关闭窗口", exact=True).click()
            expect(designer).to_be_hidden()
            page.get_by_role("button", name="工作与看板", exact=True).click()
            page.get_by_role("button", name="Workflow 执行中心").click()
            page.get_by_role("button", name=title).filter(has_text="Publication").first.click()
            expect(page.get_by_text("工作流 v1 · 可信 TRUSTED")).to_be_visible()
            page.get_by_role("button", name="执行系统步骤").click()
            timeline = page.get_by_text("执行时间线", exact=True).locator("xpath=..")
            expect(timeline.get_by_text("SYSTEM_STEP_COMPLETED", exact=True)).to_be_visible()
            rail = page.get_by_label("实际运行路径")
            rail.get_by_role("button", name="汇集资料").click()
            expect(page.get_by_role("button", name="执行系统步骤")).to_have_count(0)
            rail.get_by_role("button", name="核验清单").click()
            preflight = page.get_by_role("region", name="系统检查点待办")
            expect(preflight).to_contain_text("已进入末尾的系统步骤，Run 尚未完成")
            expect(preflight).to_contain_text("确认任务交付")
            before_system = page.request.post(daep_server + "/api/v1" + task_path + "/workflow-transition",
                                              headers=headers, data={"target_stage": "REVIEW"})
            detail = before_system.json()["detail"]
            assert before_system.status == 409 and detail["code"] == "PUBLISHED_WORKFLOW_REQUIRED", detail
            assert detail["workflow_run_status"] == "ACTIVE" and detail["workflow_run_stage"] == "VERIFY"
            assert "确认任务交付" in detail["message"]
            observer = post("/members", name="Read-only Run observer")
            post(base + "/members", member_id=observer["id"], role="member")
            denied = page.request.post(daep_server + "/api/v1" + task_path + "/workflow-transition",
                headers={"Authorization": "Bearer " + observer["token"]}, data={"target_stage": "DONE"})
            assert denied.status == 403, denied.text()

            # Browser checks both the access decision and the absence of a
            # speculative request (GET session can initialize a real session).
            observer_headers = {"Authorization": "Bearer " + observer["token"]}
            raw_denial = page.request.get(messages_url, headers=observer_headers)
            assert raw_denial.status == 403
            assert raw_denial.json()["detail"] == "Only the active human Task assignee can read collaboration history"
            other = browser.new_page()
            other.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(observer["token"]) + ")")
            other.goto(daep_server, wait_until="domcontentloaded")
            other.get_by_label("切换当前项目").select_option(project)
            denied_requests = []
            other.on("request", lambda r: denied_requests.append(r.url) if r.url.startswith(task_url + "/collaboration-") else None)
            other_drawer = open_board_task(other)
            other_drawer.get_by_role("button", name="任务协作空间").click()
            expect(other_drawer.get_by_test_id("task-collaboration-restriction")).to_contain_text("仅当前唯一、有效的人类任务负责人")
            expect(other_drawer.get_by_test_id("task-collaboration-explainer")).to_have_text(disclaimer)
            expect(other_drawer.get_by_text("暂无会话消息", exact=False)).to_have_count(0)
            assert not denied_requests
            other.close()

            page.get_by_role("button", name="执行系统步骤").click()
            expect(page.locator(".entry[aria-pressed=true]")).to_contain_text("已完成")
            delivery = page.get_by_role("region", name="任务交付状态")
            expect(delivery.get_by_text("运行已完成，任务待交付", exact=True)).to_be_visible()
            after_system = page.request.post(daep_server + "/api/v1" + task_path + "/workflow-transition",
                                             headers=headers, data={"target_stage": "DONE"})
            assert after_system.status == 409
            assert after_system.json()["detail"]["workflow_run_id"] == detail["workflow_run_id"]
            assert after_system.json()["detail"]["workflow_run_status"] == "COMPLETED"
            before = page.request.get(daep_server + "/api/v1" + task_path, headers=headers)
            assert before.ok and before.json()["status"] != "DONE"

            # A real business rejection must remain historical, not become the live preflight.
            run_url = daep_server + "/api/v1" + base + "/workflow-runs/" + detail["workflow_run_id"]
            final_url, check_url = run_url + "/finalize-delivery", run_url + "/delivery-preflight"
            submit = delivery.get_by_role("button", name="确认任务交付", exact=True)
            check = delivery.get_by_role("button", name="重新核对此 Run（只读）")
            requests = []
            page.on("request", lambda r: requests.append((r.method, r.url))
                    if r.url in (final_url, check_url) else None)
            with page.expect_response(lambda r: r.url == final_url) as rejected:
                submit.click()
            assert rejected.value.status == 409
            historical_rejection = "上次提交结果：已拒绝（HTTP 409）：当时未满足本 Run 最新制品的提交及人工审核条件。"
            expect(delivery.get_by_role("alert")).to_have_text(historical_rejection)
            expect(delivery).to_contain_text("当前核对：待核对")
            expect(submit).to_be_disabled()
            check.click()
            expect(delivery).to_contain_text("缺少任务制品")
            assert requests == [("POST", final_url), ("GET", check_url)]

            artifact = post(task_path + "/artifacts", artifact_type="test_report",
                            uri="https://example.invalid/runtime-delivery",
                            metadata={"test_summary": {"total": 2, "passed": 2, "failed": 0}})
            post("/artifact-versions/" + artifact["artifact_version_id"] + "/review",
                 decision="APPROVE", comment="Verified delivery report")
            # Malformed true-ish values must never enable submission or claim a receipt.
            for field in ("reviewer_authorized", "is_current"):
                def malformed_flag(route):
                    actual = route.fetch()
                    assert actual.ok
                    body = actual.json()
                    (body if field == "reviewer_authorized" else body["execution"])[field] = "false"
                    route.fulfill(status=200, json=body)

                page.route(check_url, malformed_flag)
                with page.expect_response(lambda r: r.url == check_url):
                    check.click()
                expect(delivery).to_contain_text("预检响应缺少有效的权限或运行状态")
                expect(submit).to_be_disabled()
                page.unroute(check_url, malformed_flag)
            # The exact same Run now passes a fresh GET; no write, no inferred signature.
            check.click()
            expect(delivery).to_contain_text("当前预检未发现阻塞")
            expect(delivery.get_by_role("alert")).to_have_text(historical_rejection)
            expect(submit).to_be_enabled()
            assert requests[-2:] == [("GET", check_url)] * 2
            # Simulate a lost reply. A recheck never retries the POST.
            before_loss = len(requests)
            page.route(final_url, lambda route: route.abort("timedout"))
            submit.click()
            expect(delivery.get_by_role("alert")).to_contain_text("上次提交结果：结果未知")
            expect(submit).to_be_disabled()
            check.click()
            expect(delivery).to_contain_text("当前预检未发现阻塞")
            assert requests[before_loss:] == [("POST", final_url), ("GET", check_url)]
            page.unroute(final_url)
            with page.expect_response(lambda response: response.url.endswith("/finalize-delivery")
                                      and response.request.method == "POST") as finalized:
                delivery.get_by_role("button", name="确认任务交付", exact=True).click()
            assert finalized.value.ok, finalized.value.text()
            expect(delivery.get_by_text("任务已交付", exact=True)).to_be_visible()
            after = page.request.get(daep_server + "/api/v1" + task_path, headers=headers)
            assert after.ok
            assert after.json()["status"] == "DONE" and after.json()["progress"] == 100
            expect(delivery.get_by_role("button", name="确认任务交付", exact=True)).to_have_count(0)

            page.get_by_role("button", name="队列与监控").click()
            expect(page.get_by_text("Agent 执行队列", exact=True).first).to_be_visible()
            page.get_by_role("button", name="运行轨迹").click()
            expect(rail).to_be_visible()

            # A real DONE task remains readable, but must not open or initialize
            # a collaboration session or offer a new execution grant.
            closed_requests = []
            page.on("request", lambda r: closed_requests.append(r.url) if r.url.startswith(task_url + "/collaboration-") else None)
            finished = open_board_task(page)
            audit = page.request.get(task_url + "/work-timeline", headers=headers)
            assert audit.ok, audit.text()
            assert any(row.get("event_type") == "task.workflow.transitioned" for row in audit.json()["items"])
            event = finished.locator('[data-event-code="task.workflow.transitioned"]')
            expect(event).to_have_text("任务状态已流转")
            expect(event).to_have_attribute("title", "task.workflow.transitioned")
            expect(finished.get_by_text("任务已结束，不能再签发 Agent 执行授权。", exact=True)).to_be_visible()
            expect(finished.get_by_role("button", name="授权 Agent 执行", exact=True)).to_have_count(0)
            finished.get_by_role("button", name="任务协作空间").click()
            expect(finished.get_by_test_id("task-collaboration-explainer")).to_have_text(disclaimer)
            expect(finished.get_by_test_id("task-collaboration-restriction")).to_contain_text("任务已结束，协作空间不可用")
            assert not closed_requests
        finally:
            browser.close()
