"""Browser coverage for published workflows with a non-SDLC stage key."""
import json
import os
import re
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

            def post(endpoint, **body):
                response = page.request.post(daep_server + "/api/v1" + endpoint, headers=headers, data=body)
                assert response.ok, response.text()
                return response.json()

            title = "Runtime " + uuid.uuid4().hex[:8]
            project = post("/projects", name=title)["id"]
            base = "/projects/" + project
            criterion_id, criterion_text = "playback", "固定窗口回放"
            requirement = post("/requirements", project_id=project, title="Publication",
                               acceptance_criteria=[criterion_text])["id"]
            requirement_path = f"/requirements/{requirement}"
            post(requirement_path + "/acceptance-baseline", repository="JunkingLee/DAEP",
                 commit_sha="a" * 40, path="docs/pilot.md", blob_sha256="b" * 64,
                 criteria=[{"id": criterion_id, "text": criterion_text, "evidence_kind": "DEVICE"}])
            version = post(base + "/workflow-versions", stages=[
                {"key":"GATHER","name":"汇集资料","order":1,"next_keys":["VERIFY"],"node_config":{"node_type":"SYSTEM"}},
                {"key":"VERIFY","name":"核验清单","order":2,"node_config":{"node_type":"SYSTEM"}}
            ])
            task = post("/tasks", title=title, requirement_id=requirement, workflow_version_id=version["id"])
            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(token) + ")")
            page.goto(daep_server, wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(project)
            page.locator(".agenda-row").filter(has_text=title).click()
            drawer = page.get_by_role("dialog", name=title)
            expect(drawer.get_by_label("分派任务")).to_be_visible()
            drawer.get_by_role("button", name="Agent 交付").click()
            expect(drawer.get_by_text("这项任务暂时没有 Agent 交付。")).to_be_visible()
            drawer.get_by_role("button", name="任务协作空间").click()
            expect(drawer.get_by_text("协作前需要指定一名任务负责人。")).to_be_visible()
            drawer.get_by_label("分派任务").select_option(index=1)
            drawer.get_by_role("button", name="确认分派").click()
            expect(drawer.get_by_text("实时协作消息")).to_be_visible(timeout=12000)
            page.keyboard.press("Escape")
            expect(drawer).to_have_count(0)
            page.get_by_role("button", name="项目", exact=True).click()
            page.locator(".more-link").click()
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
            page.locator(".more-link").click()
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
            task_path = "/tasks/" + task["id"]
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

            runs = page.request.get(daep_server + "/api/v1" + base + "/workflow-runs", headers=headers)
            assert runs.ok, runs.text()
            run_id, = [run["id"] for run in runs.json()["items"] if run["task_id"] == task["id"]]
            scope = before.json()["technical_acceptance"]
            scoped = page.request.put(daep_server + "/api/v1" + task_path + "/technical-acceptance-scope",
                headers=headers, data={"baseline_sha256": scope["baseline_sha256"],
                    "criterion_ids": [criterion_id], "reason": "Owns fixed-window playback"})
            assert scoped.ok, scoped.text()
            digest = scoped.json()["scope_sha256"]
            artifact = post(task_path + "/artifacts", artifact_type="test_report",
                            technical_acceptance={"scope_sha256": digest, "run_id": run_id, "checks": [
                                {"criterion_id": criterion_id, "outcome": "PASS", "note": "Fixture check",
                                 "evidence": [{"reference": "https://example.invalid/technical", "sha256": "e"*64}]}]},
                            uri="https://example.invalid/runtime-delivery", commit_sha="9"*40,
                            metadata={"test_summary": {"total": 2, "passed": 2, "failed": 0},
                                      "artifact_sha256": "c" * 64, "workflow_run_id": run_id})
            post("/artifact-versions/" + artifact["artifact_version_id"] + "/review",
                 decision="APPROVE", comment="Verified delivery report",
                 technical_acceptance={"scope_sha256": digest, "confirmed_criterion_ids": [criterion_id]})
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

            # An independent reviewer uses the same browser report used by real QA.
            # The synthetic DEVICE row tests contract wiring, not physical hardware.
            reviewer_username = f"pilot.reviewer.{uuid.uuid4().hex[:8]}"
            reviewer_password = f"isolated-qa-{uuid.uuid4().hex}"
            reviewer = post("/members", name=reviewer_username,
                            username=reviewer_username, password=reviewer_password)
            post(base + "/members", member_id=reviewer["id"], role="reviewer")

            qa_page = browser.new_page()
            qa_page.goto(daep_server, wait_until="networkidle")
            qa_page.locator("#login-username").fill(reviewer_username)
            qa_page.locator("#login-password").fill(reviewer_password)
            qa_page.get_by_role("button", name="登录并进入平台").click()
            switcher = qa_page.get_by_role("combobox", name="切换当前项目")
            expect(switcher.locator(f'option[value="{project}"]')).to_have_count(1, timeout=20000)
            switcher.select_option(project)
            qa_page.get_by_role("button", name="项目", exact=True).click()
            qa_page.get_by_role("button", name="工作与看板").click()
            qa_page.get_by_role("button", name=re.compile("需求列表与验收")).click()

            def open_report():
                row = qa_page.get_by_role("heading", name="Publication", exact=True).locator("xpath=../../..")
                report_url = re.compile(rf"/api/v1/requirements/{requirement}/acceptance-report$")
                with qa_page.expect_response(report_url) as loaded:
                    row.get_by_role("button", name="查看验收报告").click()
                assert loaded.value.ok, loaded.value.text()
                modal = qa_page.get_by_role("dialog")
                expect(modal.get_by_role("heading", name="验收标准核对清单")).to_be_visible()
                expect(modal.get_by_test_id("acceptance-baseline")).to_be_visible()
                return modal, loaded.value.json()["versioned_acceptance"]

            modal, blocked = open_report()
            blockers = modal.get_by_test_id("acceptance-blockers")
            expect(blockers).to_contain_text("EVIDENCE_MISSING")
            expect(modal.get_by_role("button", name="验收通过 (ACCEPT)")).to_be_disabled()
            blocked_snapshot = blocked["candidate"]["snapshot_sha256"]
            modal.get_by_role("button", name="关闭窗口").click()

            post(requirement_path + "/acceptance-evidence", snapshot_sha256=blocked_snapshot, evidence=[{
                "criterion_id": criterion_id, "kind": "DEVICE", "result": "PASS",
                "uri": "https://example.invalid/runtime-delivery/report.json",
                "sha256": "d" * 64, "environment": "isolated-browser-fixture/firmware-fixture",
            }])

            modal, versioned = open_report()
            assert not versioned["blockers"], versioned
            snapshot = versioned["candidate"]["snapshot_sha256"]
            assert re.fullmatch(r"[0-9a-f]{64}", snapshot)
            assert snapshot != blocked_snapshot
            expect(modal.get_by_test_id("acceptance-snapshot")).to_contain_text(snapshot)
            expect(modal.get_by_text("交付提交 " + "9"*40, exact=True)).to_be_visible()
            approve = modal.get_by_role("button", name="验收通过 (ACCEPT)")
            expect(approve).to_be_disabled()
            criterion = modal.get_by_role("checkbox", name=criterion_text)
            expect(criterion).to_have_attribute("data-criterion-id", criterion_id)
            criterion.check()
            expect(approve).to_be_enabled()
            decision_url = re.compile(rf"/api/v1/requirements/{requirement}/acceptance$")
            with qa_page.expect_response(decision_url) as accepted:
                approve.click()
            assert accepted.value.ok, accepted.value.text()
            sent = accepted.value.request.post_data_json
            assert sent["decision"] == "APPROVE"
            assert sent["snapshot_sha256"] == snapshot
            assert sent["verified_criterion_ids"] == [criterion_id]
            assert accepted.value.json()["status"] == "ACCEPTED"
            expect(modal).to_be_hidden()
            report = page.request.get(daep_server + "/api/v1" + requirement_path + "/acceptance-report",
                                      headers=headers)
            assert report.ok, report.text()
            assert report.json()["versioned_acceptance"]["receipt"]["snapshot_sha256"] == snapshot
            assert report.json()["versioned_acceptance"]["receipt"]["decided_by"] == reviewer["id"]
            receipt_id = report.json()["versioned_acceptance"]["receipt"]["event_id"]
            history = page.request.get(daep_server + "/api/v1" + requirement_path + "/acceptance-receipts/" + receipt_id,
                                       headers=headers)
            assert history.ok, history.text()

            # Render the legacy accepted-state shape without changing a real receipt.
            def historical_report(route):
                response = route.fetch()
                payload = response.json()
                state = payload["versioned_acceptance"]
                state.update(candidate=None, receipt=None, blockers=["TECHNICAL_REVIEW_REQUIRED"])
                route.fulfill(response=response, json=payload)

            qa_page.route(re.compile(r"/acceptance-report$"), historical_report)
            modal, _ = open_report()
            readonly = modal.get_by_test_id("acceptance-historical-receipt")
            expect(readonly).to_contain_text("不需要重新签收")
            expect(readonly).to_contain_text(receipt_id)
            expect(readonly).to_contain_text(snapshot)
            expect(modal.get_by_test_id("acceptance-blockers")).to_have_count(0)
            expect(modal.get_by_role("button", name="验收通过 (ACCEPT)")).to_have_count(0)
        finally:
            browser.close()
