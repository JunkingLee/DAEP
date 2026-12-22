"""Regression for saving and reopening the project workflow designer."""
import json
import os
import re
import uuid

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 for Workflow browser tests", allow_module_level=True)

from playwright.sync_api import expect, sync_playwright
from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


def test_workflow_designer_saves_optional_and_named_approvals(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_default_timeout(12000)
            base_url = daep_server + "/api/v1"

            def call(method, endpoint, token=None, body=None):
                headers = {"Authorization": "Bearer " + token} if token else {}
                response = page.request.fetch(base_url + endpoint, method=method, headers=headers, data=body)
                assert response.ok, response.text()
                return response.json()

            admin = call("POST", "/auth/login", body={
                "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
            })["access_token"]
            suffix = uuid.uuid4().hex[:8]
            project = call("POST", "/projects", admin, {"name": f"Workflow save {suffix}"})["id"]
            base = f"/projects/{project}"
            username = f"wf-save-pm-{suffix}"
            password = f"workflow-browser-{suffix}"
            manager = call("POST", "/members", admin, {
                "name": "Workflow project manager", "username": username, "password": password,
            })
            reviewer = call("POST", "/members", admin, {"name": "Workflow designated reviewer"})
            for member, role in ((manager, "manager"), (reviewer, "reviewer")):
                call("POST", base + "/members", admin, {"member_id": member["id"], "role": role})
            token = call("POST", "/auth/login", body={"username": username, "password": password})["access_token"]
            stages = [
                {"key": "READY", "name": "Ready to start", "order": 1, "approval_member_id": reviewer["id"],
                 "next_keys": ["IN_PROGRESS", "REVIEW"], "node_config": {
                     "node_type": "MANUAL", "actor_member_ids": [manager["id"]],
                 }},
                {"key": "IN_PROGRESS", "name": "Work in progress", "order": 2, "approval_member_id": reviewer["id"],
                 "next_keys": ["REVIEW"], "node_config": {"node_type": "MANUAL"}},
                {"key": "REVIEW", "name": "Review check", "order": 3, "next_keys": ["DONE"],
                 "node_config": {"node_type": "MANUAL"}},
                {"key": "DONE", "name": "Finished", "order": 4, "node_config": {"node_type": "SYSTEM"}},
            ]
            call("PUT", base + "/workflow", admin, {"enabled": True, "stages": stages})
            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(token) + ")")
            page.goto(daep_server, wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(project)
            page.get_by_role("button", name="项目", exact=True).click()
            page.locator(".more-link").click()
            page.get_by_role("button", name="治理与门禁").click()

            launch = page.get_by_role("button", name="打开画布拖拽编排器")
            dialog = page.get_by_role("dialog", name="项目工作流可视化编排器")
            mode = dialog.get_by_role("combobox", name="审批方式", exact=True)
            approver = dialog.get_by_role("combobox", name="指定审批人", exact=True)
            stage_list = dialog.get_by_text("节点序列 (4)", exact=True).locator("xpath=following-sibling::div[1]")
            save = dialog.get_by_role("button", name="保存并应用工作流")
            save_url = base_url + base + "/workflow"
            writes = []
            page.on("request", lambda request: writes.append(request)
                    if request.method == "PUT" and request.url == save_url else None)

            launch.click()
            # The first node is selected in the canvas on open; remove its extra edge.
            expect(dialog.get_by_role("heading", name=re.compile("正在编辑：READY"))).to_be_visible()
            expect(mode.locator('option[value="reviewer"]')).to_contain_text("1 人")
            expect(mode.locator('option[value="manager"]')).to_contain_text("1 人")
            expect(mode).to_have_value("member")
            expect(approver).to_have_value(reviewer["id"])
            mode.select_option("reviewer")
            expect(approver).to_be_disabled()
            review_edge = dialog.get_by_role("checkbox", name=re.compile(r"\(REVIEW\)$"))
            expect(review_edge).to_be_checked()
            review_edge.uncheck()
            expect(dialog.get_by_text("有未保存修改", exact=True)).to_be_visible()

            # Use the same designer's list to select subsequent nodes deterministically.
            dialog.get_by_role("button", name="列表排序视图").click()
            stage_list.get_by_text("Work in progress", exact=True).click()
            expect(mode).to_have_value("member")
            mode.select_option("none")
            expect(approver).to_be_disabled()
            stage_list.get_by_text("Review check", exact=True).click()
            mode.select_option("member")
            expect(approver).to_be_enabled()
            expect(approver).to_have_value("")
            save.click()
            expect(dialog.get_by_role("alert").get_by_text("节点「Review check」请选择指定审批人", exact=True)).to_be_visible()
            expect(mode).to_have_attribute("aria-invalid", "true")
            expect(dialog).to_be_visible()
            assert not writes

            approver.select_option(reviewer["id"])
            with page.expect_response(lambda response: response.url == save_url
                                      and response.request.method == "PUT") as saved:
                save.click()
            assert saved.value.ok, saved.value.text()
            assert len(writes) == 1
            sent = {stage["key"]: stage for stage in writes[0].post_data_json["stages"]}
            assert sent["READY"]["next_keys"] == ["IN_PROGRESS"]
            assert sent["READY"]["approval_role"] == "reviewer" and sent["READY"]["approval_member_id"] is None
            assert sent["IN_PROGRESS"]["approval_role"] == "none" and sent["IN_PROGRESS"]["approval_member_id"] is None
            assert sent["REVIEW"]["approval_role"] == "none" and sent["REVIEW"]["approval_member_id"] == reviewer["id"]
            returned = {stage["key"]: stage for stage in saved.value.json()["config"]["stages"]}
            assert returned["READY"]["node_config"]["actor_member_ids"] == [manager["id"]]

            expect(dialog).to_be_hidden()
            expect(page.get_by_text("项目工作流节点与流转规则已更新", exact=True)).to_be_visible()
            launch.click()
            expect(mode).to_have_value("reviewer")
            expect(review_edge).not_to_be_checked()
            expect(dialog.get_by_role("checkbox", name=re.compile(r"\(IN_PROGRESS\)$"))).to_be_checked()
            dialog.get_by_role("button", name="列表排序视图").click()
            stage_list.get_by_text("Work in progress", exact=True).click()
            expect(mode).to_have_value("none")
            expect(approver).to_be_disabled()
            stage_list.get_by_text("Review check", exact=True).click()
            expect(mode).to_have_value("member")
            expect(approver).to_have_value(reviewer["id"])
        finally:
            browser.close()
