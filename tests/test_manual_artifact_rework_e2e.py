"""Confirm explicit manual rework and new delivery without manufacturing Run executions."""
import json
import os
import uuid

import pytest

if os.getenv("DAEP_RUN_BROWSER_E2E") != "1":
    pytest.skip("set DAEP_RUN_BROWSER_E2E=1 for browser tests", allow_module_level=True)

from playwright.sync_api import expect, sync_playwright
from test_agent_management_e2e import ADMIN_PASSWORD, ADMIN_USERNAME, daep_server


def test_manual_rework_links_exact_rejection_to_new_version_in_same_run(daep_server):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_default_timeout(12000)
            api_url = daep_server + "/api/v1"

            def call(method, endpoint, token=None, body=None, status=200):
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                result = page.request.fetch(api_url + endpoint, method=method, headers=headers, data=body)
                assert result.status == status, (endpoint, result.text())
                return result.json()

            admin = call("POST", "/auth/login", body={
                "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
            })["access_token"]
            suffix = uuid.uuid4().hex[:8]
            pid = call("POST", "/projects", admin, {"name": f"Manual rework {suffix}"})["id"]
            base = f"/projects/{pid}"
            dev = call("POST", "/members", admin, {"name": "Assigned rework developer"})
            observer = call("POST", "/members", admin, {"name": "Project observer"})
            for member in (dev, observer):
                call("POST", base + "/members", admin, {"member_id": member["id"], "role": "member"})
            requirement = call("POST", "/requirements", admin, {"project_id": pid, "title": f"Evidence {suffix}"})
            version = call("POST", base + "/workflow-versions", admin, {"stages": [
                {"key": "READY", "name": "Review package", "order": 1,
                 "node_config": {"node_type": "SYSTEM"}},
            ]})
            title = f"Manual rework task {suffix}"
            task = call("POST", "/tasks", admin, {"title": title, "requirement_id": requirement["id"],
                "workflow_version_id": version["id"], "assignee_member_ids": [dev["id"]]})
            other = call("POST", "/tasks", admin, {"title": "Unrelated task", "requirement_id": requirement["id"],
                "assignee_member_ids": [dev["id"]]})
            tid, other_id = task["id"], other["id"]
            task_url = f"/tasks/{tid}"
            run = next(item for item in call("GET", base + "/workflow-runs", admin)["items"] if item["task_id"] == tid)
            center_url = base + f"/workflow-runs/{run['id']}/execution-center"

            agent = call("POST", "/agents", dev["token"], {"name": f"Manual rework Agent {suffix}"})
            call("POST", f"/agents/{agent['agent']['id']}/projects", admin, {
                "project_id": pid, "role": "member", "work_function": "developer",
            })
            grant = call("POST", task_url + "/agent-grants", dev["token"], {"agent_id": agent["agent"]["id"],
                "requested_scope": ["task.read", "task.artifact.submit"]})
            call("POST", f"/agent-grants/{grant['id']}/accept", agent["token"])
            artifact_body = {"artifact_type": "test_report", "uri": "https://example.invalid/manual-rework-a1",
                "metadata": {"test_summary": {"total": 2, "passed": 2, "failed": 0}}}
            a1 = call("POST", task_url + "/artifacts", agent["token"], artifact_body)["artifact_version_id"]
            source = f"/artifact-versions/{a1}"
            operation = source + "/manual-rework"
            request_body = {"responsible_member_id": dev["id"]}
            call("POST", operation, admin, request_body, status=409)
            reason = "补充失败样例对应的可核验报告"
            rejected = call("POST", source + "/review", admin, {"decision": "REJECT", "comment": reason})
            call("POST", operation, observer["token"], request_body, status=403)
            call("POST", operation, agent["token"], request_body, status=403)
            before = call("GET", center_url, admin)
            assert before["manual_artifact_reworks"] == [] and before["agent_executions"] == []
            assert call("GET", task_url + "/artifact-versions", admin)["manual_reworks"] == []

            page.add_init_script("localStorage.setItem('daep.web.access_token', " + json.dumps(admin) + ")")
            page.goto(daep_server, wait_until="domcontentloaded")
            page.get_by_label("切换当前项目").select_option(pid)
            page.get_by_role("button", name="项目", exact=True).click()
            page.get_by_role("button", name="工作与看板").click()
            page.get_by_role("heading", name=title, exact=True).click()
            drawer = page.get_by_role("dialog", name=title)
            drawer.get_by_role("button", name="交付物与质量", exact=False).click()
            open_button = drawer.get_by_role("button", name="登记人工返工", exact=True)
            writes = []
            page.on("request", lambda request: writes.append(request.url)
                    if request.method == "POST" and request.url == api_url + operation else None)
            open_button.click()
            form = drawer.get_by_role("form", name="登记人工返工")
            expect(form.get_by_text(a1, exact=False)).to_be_visible()
            expect(form.get_by_text(reason, exact=False)).to_be_visible()
            confirm = form.get_by_role("button", name="确认登记返工")
            expect(confirm).to_be_disabled()
            form.get_by_label("返工责任人").select_option(dev["id"])
            form.get_by_role("button", name="取消登记").click()
            expect(form).to_be_hidden()
            assert not writes
            open_button.click()
            form.get_by_label("返工责任人").select_option(dev["id"])
            with page.expect_response(lambda response: response.url == api_url + operation
                                      and response.request.method == "POST") as received:
                confirm.click()
            assert received.value.ok, received.value.text()
            work = received.value.json()
            rid = work["id"]
            expect(drawer.get_by_role("region", name="任务人工返工记录").get_by_text(rid, exact=False)).to_be_visible()
            assert len(writes) == 1
            assert work["source_version_id"] == a1 and work["source_review_event_id"] == rejected["event_id"]
            assert work["run_id"] == run["id"] and work["responsible_member_id"] == dev["id"]
            assert call("POST", operation, admin, request_body)["id"] == rid
            call("POST", operation, admin, {"responsible_member_id": observer["id"]}, status=409)
            call("POST", f"/tasks/{other_id}/artifacts", dev["token"],
                 {**artifact_body, "manual_rework_id": rid}, status=409)

            a2 = call("POST", task_url + "/artifacts", agent["token"], {**artifact_body,
                "uri": "https://example.invalid/manual-rework-a2", "manual_rework_id": rid})["artifact_version_id"]
            assert a1 != a2
            call("POST", task_url + "/artifacts", agent["token"],
                 {**artifact_body, "manual_rework_id": rid}, status=409)
            drawer.get_by_role("button", name="关闭窗口").click()
            expect(drawer).to_be_hidden()
            page.get_by_role("heading", name=title, exact=True).click()
            drawer.get_by_role("button", name="交付物与质量", exact=False).click()
            expect(drawer.get_by_role("region", name="任务人工返工记录").get_by_text(a2, exact=False)).to_be_visible()
            result = call("GET", task_url + "/artifact-versions", agent["token"])
            assert [item["review_status"] for item in result["items"]] == ["PENDING", "REJECTED"]
            assert result["manual_reworks"][0]["replacement_version_id"] == a2

            drawer.get_by_role("button", name="关闭窗口").click()
            page.get_by_role("button", name="工作与看板", exact=True).click()
            page.get_by_role("button", name="Workflow 执行中心").click()
            page.get_by_role("button", name=title, exact=False).first.click()
            expect(page.get_by_role("region", name="本 Run 人工返工记录").get_by_text(a2, exact=False)).to_be_visible()
            after = call("GET", center_url, admin)
            assert after["workflow_run"]["current_stage_key"] == before["workflow_run"]["current_stage_key"] == "READY"
            # The UX timeline now shows Task deliveries as read-only facts, separate from Run state.
            assert [item for item in after["timeline"] if item["kind"] != "TASK_ARTIFACT_SUBMITTED"] == [
                item for item in before["timeline"] if item["kind"] != "TASK_ARTIFACT_SUBMITTED"]
            assert any(item["kind"] == "TASK_ARTIFACT_SUBMITTED"
                       and item["payload"]["artifact_version_id"] == a2 for item in after["timeline"])
            assert after["agent_executions"] == []
            audit = call("GET", base + "/audit", admin)["items"]
            assert sum(evt["event_type"] == "artifact.manual_rework.opened" for evt in audit) == 1
            assert sum(evt["event_type"] == "artifact.manual_rework.resubmitted" for evt in audit) == 1
        finally:
            browser.close()
